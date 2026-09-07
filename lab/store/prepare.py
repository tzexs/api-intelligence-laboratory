"""Preparing a listing for use: finding its OpenAPI document, and reading it.

A catalog entry knows where an API's documentation is and nothing about how to
call it. Before it can be offered in the Store somebody has to find the
document the endpoints come from, and read off what the catalog left as
"Varies": how it authenticates, what protocol it speaks, how it paginates,
whether it has webhooks or streams. This module does the finding and the
reading, and it is careful about which of the two it did.

Two sources, two bases, kept apart on the row (``basis``):

``documented``
    An OpenAPI document was found and parsed. Authentication comes from its
    security schemes, formats from its response media types, pagination from
    the names of its query parameters (the corpus's own heuristic, with the same
    name), webhooks and streaming from what it declares. This is what the
    provider wrote down.
``heuristic``
    No document, but the documentation page could be read, and it uses words.
    "API key", "OAuth", "cursor", "webhook" on a page are hints and are recorded
    as hints. A page shared by fifty listings -- an open-data portal -- is not
    read at all: whatever it says is about the portal and not about any one of
    the fifty.

Nothing here writes a corpus entry. Finding a document is a proposal; the
application's owner approves it from the review screen, and that approval is
what imports the endpoints.

Fetching a description of an API is not calling it, so the client here is a
plain one, outside the runtime's host allowlist and budget -- the same rule
:func:`lab.discover.analysis.fetch_spec` follows.
"""

from __future__ import annotations

import re
import threading
from collections import Counter
from collections.abc import Callable, Iterable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, replace
from html import unescape
from pathlib import Path
from typing import Any
from urllib.parse import urljoin, urlsplit

import httpx

from lab.bench.shape import format_label
from lab.discover.analysis import MAX_SPEC_BYTES, DiscoveryError, analyse, parse_spec
from lab.extract.heuristics import pagination_from_params
from lab.extract.openapi import HTTP_METHODS
from lab.runtime.client import USER_AGENT
from lab.store.catalog import fold

DOCUMENTED = "documented"
HEURISTIC = "heuristic"

FOUND = "found"
NOT_FOUND = "not_found"
ERROR = "error"

#: Where OpenAPI documents are conventionally served, tried on the origin of the
#: listing's URL and of its documentation. The order is the order of how often
#: each one is real.
WELL_KNOWN_PATHS: tuple[str, ...] = (
    "/openapi.json", "/openapi.yaml", "/swagger.json", "/v3/api-docs", "/api-docs",
    "/swagger/v1/swagger.json", "/api/openapi.json", "/api/swagger.json",
)

#: How many URLs one listing is allowed to cost. Enough for the seeds, the
#: links a documentation page carries, and the well-known paths; a bound rather
#: than a crawl.
MAX_CANDIDATES = 14
#: How many links off one documentation page are followed.
MAX_PAGE_LINKS = 6
MAX_PAGE_BYTES = 3 * 1024 * 1024

#: Media types that mean a response is a stream rather than a document.
STREAMING_MEDIA: frozenset[str] = frozenset({
    "text/event-stream", "application/x-ndjson", "application/stream+json",
    "application/json-seq",
})

_LINK = re.compile(
    r"""(?:href|src|url|spec-url|specUrl|data-url|data-spec-url)\s*[=:]\s*["']([^"'\s<>]+)["']""",
    re.IGNORECASE,
)
_SPECISH = re.compile(
    r"(openapi|swagger|api-docs|apidocs|\.ya?ml(\?|$)|\.json(\?|$))", re.IGNORECASE
)
_TAG = re.compile(r"<[^>]+>")
_SCRIPT = re.compile(r"<(script|style)[^>]*>.*?</\1>", re.IGNORECASE | re.DOTALL)

#: What a documentation page says, when it says it in words. Folded (lowercase,
#: no accents) before matching, so the Portuguese and French pages behind a
#: third of the catalog match on the same terms as the English ones.
_AUTH_HINTS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("api_key", ("x-api-key", "api key", "api-key", "apikey", "chave de api", "chave da api",
                 "cle api", "cle d'api")),
    ("oauth2", ("oauth",)),
    ("bearer", ("bearer", "jwt")),
    ("basic", ("basic auth", "http basic", "autenticacao basica")),
)
_PROTOCOL_HINTS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("graphql", ("graphql",)),
    ("soap", ("soap", "wsdl")),
    ("sparql", ("sparql",)),
    ("odata", ("odata",)),
    ("sdmx", ("sdmx",)),
    ("ogc", ("wfs", "wms", "ogc api")),
    ("grpc", ("grpc",)),
)
_PAGINATION_HINTS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("cursor", ("cursor", "next_token", "page_token", "nextpagetoken", "continuation token")),
    ("offset", ("offset",)),
    ("page_number", ("per_page", "page_size", "pagesize", "page=", "pagina=", "numero da pagina",
                     "page number")),
)
_WEBHOOK_HINTS = ("webhook",)
_STREAMING_HINTS = ("server-sent events", "event-stream", "websocket", "streaming")
_REST = re.compile(r"\brest(ful)?\b")


@dataclass(frozen=True)
class Facts:
    """What was learned about an API, and on what basis. ``None`` is unknown."""

    basis: str
    auth: str | None = None
    protocol: str | None = None
    pagination: str | None = None
    formats: tuple[str, ...] | None = None
    webhooks: bool | None = None
    streaming: bool | None = None
    #: Only when the basis is a document: what it calls itself, how much it
    #: declares, and where it says the API is served.
    title: str | None = None
    operations: int | None = None
    servers: tuple[str, ...] = ()

    @property
    def empty(self) -> bool:
        return all(
            getattr(self, name) is None
            for name in ("auth", "protocol", "pagination", "formats", "webhooks", "streaming")
        )

    def to_json(self) -> dict[str, Any]:
        return {
            "basis": self.basis, "auth": self.auth, "protocol": self.protocol,
            "pagination": self.pagination,
            "formats": list(self.formats) if self.formats else None,
            "webhooks": self.webhooks, "streaming": self.streaming, "title": self.title,
            "operations": self.operations, "servers": list(self.servers),
        }


@dataclass(frozen=True)
class Discovery:
    """One listing's preparation: what was found, where, and what was tried."""

    status: str
    spec_url: str | None
    note: str
    facts: Facts | None
    tried: tuple[str, ...] = ()

    def to_json(self) -> dict[str, Any]:
        return {
            "status": self.status, "spec_url": self.spec_url, "note": self.note,
            "facts": self.facts.to_json() if self.facts else None, "tried": list(self.tried),
        }


# ---------------------------------------------------------------------------
# Reading a document
# ---------------------------------------------------------------------------


def _auth_of(analysis: Any) -> str | None:
    """The mode this build would use, or the scheme's own name when it cannot.

    An empty scheme list stays unknown: the document did not say, and "no
    security schemes declared" is not "no authentication".
    """
    schemes = list(analysis.schemes)
    if not schemes:
        return None
    for scheme in schemes:
        if scheme.mode is not None:
            return str(scheme.mode)
    first = schemes[0]
    if first.type == "http":
        return first.scheme or "http"
    if first.type in ("oauth2", "openIdConnect"):
        return "oauth2"
    return first.type.lower() or None


def facts_from_spec(doc: Any, spec_url: str | None) -> Facts:
    """Everything a listing's cells can say, read out of one OpenAPI document."""
    analysis = analyse(doc, spec_url=spec_url)
    raw = doc.raw
    params: set[str] = set()
    media: set[str] = set()
    callbacks = False

    for item in (raw.get("paths") or {}).values():
        item = doc.resolve(item)
        if not isinstance(item, dict):
            continue
        shared = [doc.resolve(p) for p in (item.get("parameters") or [])]
        for method, operation in item.items():
            if str(method).lower() not in HTTP_METHODS:
                continue
            operation = doc.resolve(operation)
            if not isinstance(operation, dict):
                continue
            for parameter in shared + [doc.resolve(p) for p in (operation.get("parameters") or [])]:
                if isinstance(parameter, dict) and parameter.get("in") == "query":
                    params.add(str(parameter.get("name") or ""))
            if operation.get("callbacks"):
                callbacks = True
            for produced in operation.get("produces") or ():
                media.add(str(produced))
            for response in (operation.get("responses") or {}).values():
                response = doc.resolve(response)
                if isinstance(response, dict):
                    media.update(str(m) for m in (response.get("content") or {}))
    media.update(str(m) for m in (raw.get("produces") or ()))

    style = pagination_from_params(sorted(p for p in params if p))
    formats = sorted({format_label(m) for m in media if m}) or None
    lowered = {m.lower().split(";", 1)[0] for m in media}
    return Facts(
        basis=DOCUMENTED,
        auth=_auth_of(analysis),
        protocol="rest",
        pagination=(getattr(style, "value", None) or str(style)) if style else None,
        formats=tuple(formats) if formats else None,
        webhooks=True if (raw.get("webhooks") or callbacks) else None,
        streaming=True if lowered & STREAMING_MEDIA else None,
        title=analysis.title,
        operations=analysis.operation_count,
        servers=tuple(analysis.servers),
    )


# ---------------------------------------------------------------------------
# Reading a page
# ---------------------------------------------------------------------------


def page_text(data: bytes) -> str:
    """The words on an HTML page, folded. Scripts and styles are not words."""
    text = data.decode("utf-8", errors="replace")
    text = _SCRIPT.sub(" ", text)
    text = _TAG.sub(" ", text)
    return fold(unescape(text))


def _first_hint(text: str, hints: Iterable[tuple[str, tuple[str, ...]]]) -> str | None:
    for value, needles in hints:
        if any(needle in text for needle in needles):
            return value
    return None


def facts_from_page(text: str) -> Facts | None:
    """What a documentation page says in words. Hints, recorded as hints."""
    protocol = _first_hint(text, _PROTOCOL_HINTS)
    if protocol is None and _REST.search(text):
        protocol = "rest"
    facts = Facts(
        basis=HEURISTIC,
        auth=_first_hint(text, _AUTH_HINTS),
        protocol=protocol,
        pagination=_first_hint(text, _PAGINATION_HINTS),
        webhooks=True if any(h in text for h in _WEBHOOK_HINTS) else None,
        streaming=True if any(h in text for h in _STREAMING_HINTS) else None,
    )
    return None if facts.empty else facts


def page_links(base: str, data: bytes) -> list[str]:
    """Links on a page that look like they lead to a specification."""
    text = data.decode("utf-8", errors="replace")
    out: list[str] = []
    for match in _LINK.finditer(text):
        target = unescape(match.group(1)).strip()
        if not target or target.startswith(("#", "mailto:", "javascript:", "data:")):
            continue
        if not _SPECISH.search(target):
            continue
        resolved = urljoin(base, target)
        if urlsplit(resolved).scheme in ("http", "https") and resolved not in out:
            out.append(resolved)
        if len(out) >= MAX_PAGE_LINKS:
            break
    return out


def _looks_like_document(data: bytes, media_type: str) -> bool:
    head = data.lstrip()[:2048]
    if head.startswith((b"{", b"[")):
        return True
    lowered = head.lower()
    if b"openapi" in lowered or b"swagger" in lowered:
        return not head.startswith(b"<")
    return "json" in media_type or "yaml" in media_type


def _origin(url: str | None) -> str | None:
    if not url:
        return None
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.netloc:
        return None
    return f"{parts.scheme}://{parts.netloc}"


def _dedupe(values: Iterable[str | None]) -> list[str]:
    out: list[str] = []
    for value in values:
        if value and value not in out:
            out.append(value)
    return out


# ---------------------------------------------------------------------------
# The probe
# ---------------------------------------------------------------------------


class Probe:
    """One client and one cache for a whole preparation pass.

    Cached by URL, because the catalog names the same portal for dozens of
    listings and the portal should be asked once. Safe to share across the
    threads :func:`prepare_all` runs, which is why the cache has a lock.
    """

    def __init__(self, client: httpx.Client | None = None, *, timeout: float = 10.0) -> None:
        self._owned = client is None
        self._client = client or httpx.Client(
            timeout=timeout, headers={"User-Agent": USER_AGENT}, follow_redirects=True,
        )
        self._cache: dict[str, tuple[bytes | None, str, str | None]] = {}
        self._lock = threading.Lock()

    def close(self) -> None:
        if self._owned:
            self._client.close()

    def fetch(self, url: str) -> tuple[bytes | None, str, str | None]:
        """``(bytes, media_type, error)``. Bytes are ``None`` exactly when error is not."""
        with self._lock:
            if url in self._cache:
                return self._cache[url]
        try:
            response = self._client.get(url)
            if response.status_code >= 400:
                result: tuple[bytes | None, str, str | None] = (
                    None, "", f"HTTP {response.status_code}"
                )
            else:
                media = response.headers.get("content-type", "").split(";")[0].strip().lower()
                data = response.content[:MAX_SPEC_BYTES]
                result = (data, media, None)
        except httpx.HTTPError as exc:
            result = (None, "", type(exc).__name__)
        with self._lock:
            self._cache[url] = result
        return result

    def discover(
        self, url: str | None, documentation_url: str | None, *, read_page: bool = True,
        shared: bool = False,
    ) -> Discovery:
        """Find the document, or say what was tried and read the page instead.

        ``shared`` is the portal case: the documentation URL is one that several
        listings point at, so a document found there -- or on that host's
        well-known paths -- describes the portal and not any one of them. Such a
        document is reported, by title, and **not** recorded as this listing's:
        building "Banco Central Pix" out of the open-data portal's own API would
        be an API with the wrong name on it, which is worse than no API.
        """
        seeds = _dedupe([documentation_url, url])
        candidates = list(seeds)
        for origin in _dedupe(_origin(s) for s in seeds):
            candidates.extend(origin + path for path in WELL_KNOWN_PATHS)

        tried: list[str] = []
        answered = 0
        page: str | None = None
        index = 0
        while index < len(candidates) and len(tried) < MAX_CANDIDATES:
            candidate = candidates[index]
            index += 1
            if candidate in tried:
                continue
            tried.append(candidate)
            data, media, error = self.fetch(candidate)
            if data is None:
                continue
            answered += 1
            if _looks_like_document(data, media):
                try:
                    doc = parse_spec(data)
                except DiscoveryError:
                    doc = None
                if doc is not None:
                    facts = facts_from_spec(doc, candidate)
                    if shared:
                        note = (
                            f"the document at {candidate} is the portal's "
                            f"({facts.title or 'untitled'}), shared with other listings; "
                            f"not recorded as this API's"
                        )
                        return Discovery(NOT_FOUND, None, note, None, tuple(tried))
                    note = (
                        f"OpenAPI {doc.openapi_version}: "
                        f"{facts.title or 'untitled'}, {facts.operations} operation(s)"
                    )
                    if facts.servers:
                        note += f", served at {', '.join(facts.servers[:3])}"
                    else:
                        note += ", and it declares no servers"
                    return Discovery(FOUND, candidate, note, facts, tuple(tried))
                continue
            if b"<" in data[:512]:
                if candidate in seeds and page is None:
                    page = page_text(data[:MAX_PAGE_BYTES])
                links = [link for link in page_links(candidate, data) if link not in candidates]
                candidates[index:index] = links

        facts = facts_from_page(page) if (read_page and page) else None
        if answered == 0:
            note = f"nothing answered at {len(tried)} URL(s)"
            return Discovery(ERROR, None, note, None, tuple(tried))
        note = f"no OpenAPI document at {len(tried)} URL(s) tried"
        if facts is not None:
            note += "; the documentation page was read for hints"
        elif page is not None and not read_page:
            note += "; the documentation page is shared with other listings and was not read"
        return Discovery(NOT_FOUND, None, note, facts, tuple(tried))


# ---------------------------------------------------------------------------
# Preparing listings
# ---------------------------------------------------------------------------


def shared_documentation(rows: Iterable[dict[str, Any]]) -> set[str]:
    """Documentation URLs more than one listing points at: portals, not pages."""
    counts = Counter(r.get("documentation_url") for r in rows if r.get("documentation_url"))
    return {url for url, n in counts.items() if n > 1}


def prepare_listing(
    engine: Any, key: str, *, probe: Probe | None = None, shared: set[str] | None = None,
) -> dict[str, Any]:
    """Prepare one listing and record the outcome on its row."""
    from lab.store import registry as store_mod  # noqa: PLC0415

    row = store_mod.listing(engine, key)
    if row is None:
        raise store_mod.StoreError(f"nothing in the Store is {key!r}")
    owned = probe is None
    probe = probe or Probe()
    try:
        portal = row.get("documentation_url") in (shared or set())
        found = probe.discover(
            row.get("url"), row.get("documentation_url"), read_page=not portal, shared=portal,
        )
    finally:
        if owned:
            probe.close()
    note = found.note
    if found.status == FOUND and found.facts and found.facts.title:
        # A document on the right host with the wrong name on it is the thing
        # the owner most needs to notice before approving. Said in the note,
        # beside the title, rather than decided here.
        words = {w for w in fold(row["name"]).split() if len(w) > 3 and w != "api"}
        title = fold(found.facts.title)
        if words and not any(w in title for w in words):
            note += " — the title does not mention this listing's name"
    store_mod.record_preparation(
        engine, key, status=found.status, spec_url=found.spec_url, note=note,
        facts=found.facts,
    )
    return {**store_mod.listing(engine, key), "discovery": found.to_json()}


def prepare_all(
    engine: Any, *, keys: Iterable[str] | None = None, workers: int = 8,
    progress: Callable[[dict[str, Any]], None] | None = None,
) -> list[dict[str, Any]]:
    """Prepare every catalog listing, or the ones named. Threads, one probe."""
    from lab.store import registry as store_mod  # noqa: PLC0415

    rows = [
        r for r in store_mod.listings(engine, published_only=False)
        if r["kind"] == store_mod.CATALOG
    ]
    wanted = set(keys) if keys is not None else None
    if wanted is not None:
        rows = [r for r in rows if r["key"] in wanted]
    shared = shared_documentation(rows)
    probe = Probe()

    def one(row: dict[str, Any]) -> dict[str, Any]:
        try:
            result = prepare_listing(engine, row["key"], probe=probe, shared=shared)
        except Exception as exc:  # noqa: BLE001 - one listing's failure is its own row
            store_mod.record_preparation(
                engine, row["key"], status=ERROR, spec_url=None,
                note=f"{type(exc).__name__}: {exc}", facts=None,
            )
            result = {**store_mod.listing(engine, row["key"]), "discovery": None}
        if progress is not None:
            progress(result)
        return result

    try:
        with ThreadPoolExecutor(max_workers=max(1, workers)) as pool:
            return list(pool.map(one, rows))
    finally:
        probe.close()


def write_catalog(engine: Any, path: Path) -> int:
    """Put what preparation found back into the catalog file. Returns rows changed.

    The file is the reviewable record of what the platform knows about each API,
    so a preparation pass that only wrote rows would be lost on the next fresh
    database. Cells the file already had are kept unless the row knows better --
    and a row that has been prepared knows better about the document: its
    ``spec_url`` and ``basis`` replace the file's, so a document an earlier pass
    named and a later pass found to be the portal's leaves the file too.
    """
    from lab.store import registry as store_mod  # noqa: PLC0415
    from lab.store.catalog import load_catalog, render_catalog  # noqa: PLC0415

    catalog = load_catalog(path)
    rows = {
        r["key"]: r for r in store_mod.listings(engine, published_only=False)
    }
    updated = []
    changed = 0
    for entry in catalog.entries:
        row = rows.get(entry.key)
        if row is None:
            updated.append(entry)
            continue
        prepared = row.get("prepared_at") is not None
        fresh = replace(
            entry,
            auth=row["auth"] or entry.auth,
            protocol=row["protocol"] or entry.protocol,
            pagination=row["pagination"] or entry.pagination,
            formats=tuple(row["formats"]) if row["formats"] else entry.formats,
            webhooks=row["webhooks"] if row["webhooks"] is not None else entry.webhooks,
            streaming=row["streaming"] if row["streaming"] is not None else entry.streaming,
            spec_url=row["spec_url"] if prepared else (row["spec_url"] or entry.spec_url),
            basis=row["basis"] if prepared else (row["basis"] or entry.basis),
        )
        if fresh != entry:
            changed += 1
        updated.append(fresh)
    path.write_text(render_catalog(path.read_text("utf-8"), updated), encoding="utf-8")
    return changed


__all__ = [
    "DOCUMENTED",
    "ERROR",
    "FOUND",
    "HEURISTIC",
    "MAX_CANDIDATES",
    "NOT_FOUND",
    "WELL_KNOWN_PATHS",
    "Discovery",
    "Facts",
    "Probe",
    "facts_from_page",
    "facts_from_spec",
    "page_links",
    "page_text",
    "prepare_all",
    "prepare_listing",
    "shared_documentation",
    "write_catalog",
]
