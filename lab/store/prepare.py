"""Preparing a listing for use: finding its OpenAPI document, and reading it.

A catalog entry knows where an API's documentation is and nothing about how to
call it. Before it can be offered in the Store somebody has to find the
document the endpoints come from, and read off what the catalog left as
"Varies": how it authenticates, what protocol it speaks, how it paginates,
whether it has webhooks or streams. This module does the finding and the
reading, and it is careful about which of the two it did.

Four places a document is looked for, in this order, and the note on the row
says which one answered:

1. a document this package ships for the listing -- the provider's own copied
   verbatim, or one the maintainers wrote from the documentation, and the note
   says which (:mod:`lab.store.bundled`);
2. apis.guru's index of published documents, matched on the registered domain
   of the listing's URLs *and* on its name -- a provider with forty documents
   is not a match, one of its forty named like the listing is;
3. the listing's own pages: the documentation URL, the links on it that look
   like a specification, the root of a GitHub repository it points at;
4. the well-known paths on its hosts.

Two bases, kept apart on the row (``basis``):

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

Nothing here writes a corpus entry. Finding a document records it -- its
bytes, and its operations as the importer reads them -- on the listing, which
is then on the shelf as *documented* (Proposal 0012); building it into
something callable is a later act, a person's, with the hosts confirmed.

Fetching a description of an API is not calling it, so the client here is a
plain one, outside the runtime's host allowlist and budget -- the same rule
:func:`lab.discover.analysis.fetch_spec` follows.
"""

from __future__ import annotations

import json
import re
import threading
import time
from collections import Counter
from collections.abc import Callable, Iterable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, replace
from html import unescape
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urljoin, urlsplit

import httpx

from lab.bench.shape import format_label
from lab.discover.analysis import MAX_SPEC_BYTES, DiscoveryError, analyse, parse_spec
from lab.extract.heuristics import pagination_from_params
from lab.extract.openapi import HTTP_METHODS
from lab.runtime.auth import AuthMode
from lab.runtime.client import USER_AGENT
from lab.store import bundled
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

#: apis.guru's directory of published OpenAPI documents, keyed by provider
#: domain. Read once per pass; a document it names is somebody else's
#: publication and is read the same way one linked from a documentation page is.
APIS_GURU_INDEX = "https://api.apis.guru/v2/list.json"

#: The formats a document's ``x-origin`` may declare for the provider's own copy
#: to be worth fetching before apis.guru's. Anything else -- a Google discovery
#: document, a Postman collection -- is only readable as the mirror's conversion.
READABLE_ORIGINS: frozenset[str] = frozenset({"swagger", "openapi"})

#: What a listing pointing at ``github.com/<org>/<repo>`` is tried for at the
#: root of that repository.
GITHUB_ROOT_FILES: tuple[str, ...] = (
    "openapi.json", "openapi.yaml", "openapi.yml", "swagger.json", "swagger.yaml",
)

#: Second-level labels under which a registered domain is three labels long
#: (``bcb.gov.br``, ``api.gov.uk``), so ``www.bcb.gov.br`` and ``dadosabertos.
#: bcb.gov.br`` are the same provider and ``gov.br`` is nobody.
_SECOND_LEVEL: frozenset[str] = frozenset({
    "com", "co", "gov", "org", "net", "edu", "ac", "gob", "or", "go", "leg", "jus", "mil",
})

#: Words that name nothing when a listing's name is matched against a
#: document's title: the generic ones, the domain labels, and the words a
#: document's URL is made of.
_STOP_WORDS: frozenset[str] = frozenset({
    "api", "apis", "the", "and", "for", "rest", "web", "platform", "data", "open",
    "service", "services", "com", "org", "net", "gov", "io", "uk", "br", "de", "fr",
    "us", "www", "v1", "v2", "v3", "json", "yaml", "yml", "docs", "doc", "master",
    "main", "raw", "assets", "spec", "specs", "swagger", "openapi", "dist", "blob",
    "tree", "latest", "github", "githubusercontent", "pages", "version", "versions",
    "developer", "developers", "cloud", "public", "official",
})

#: One writer at a time. A pass fetches on eight threads and the fetching is
#: what takes the time; the writing is a few rows per listing -- except that a
#: document's operations are thousands of rows, and eight threads writing
#: thousands of rows each is how SQLite says "database is locked" to the
#: seventh of them. So the network runs in parallel and the database does not.
_WRITE_LOCK = threading.Lock()

#: How many URLs one listing is allowed to cost. Enough for the seeds, the
#: links a documentation page carries, what the index names, and the well-known
#: paths; a bound rather than a crawl.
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
    """One listing's preparation: what was found, where, and what was tried.

    ``data`` and ``media_type`` are the document's bytes when one was found,
    carried so the reading can be recorded without a second fetch. Not part of
    the JSON: the bytes go to the database, the summary goes to the screen.
    """

    status: str
    spec_url: str | None
    note: str
    facts: Facts | None
    tried: tuple[str, ...] = ()
    data: bytes | None = None
    media_type: str = ""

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
    auth = _auth_of(analysis)
    if auth is None and raw.get("security") == [] and not analysis.schemes:
        # A document that declares no scheme and an *explicitly empty* top-level
        # security requirement has said something: nothing is needed. One that
        # simply omits both has not, and stays unknown.
        auth = str(AuthMode.NONE)
    return Facts(
        basis=DOCUMENTED,
        auth=auth,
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


def _with(note: str, remarks: Iterable[str]) -> str:
    extra = [r for r in remarks if r]
    return note + ("; " + "; ".join(extra) if extra else "")


# ---------------------------------------------------------------------------
# Looking a document up before searching for it
# ---------------------------------------------------------------------------


def registered_domain(host: str | None) -> str | None:
    """``developer.twilio.com`` is ``twilio.com``; ``www.bcb.gov.br`` is ``bcb.gov.br``."""
    if not host:
        return None
    labels = host.lower().strip(".").split(".")
    if len(labels) < 2:
        return None
    if len(labels) >= 3 and labels[-2] in _SECOND_LEVEL:
        return ".".join(labels[-3:])
    return ".".join(labels[-2:])


def name_words(text: str | None) -> set[str]:
    """The words of a name that could identify an API. Folded; nothing generic."""
    return {
        w for w in re.findall(r"[a-z0-9]+", fold(text or ""))
        if len(w) > 2 and w not in _STOP_WORDS
    }


@dataclass(frozen=True)
class IndexEntry:
    """One document apis.guru lists: whose it is, what it is called, where it is."""

    key: str
    domain: str
    service: str
    title: str | None
    #: apis.guru's own copy, always an OpenAPI document.
    mirror: str | None
    #: The provider's own URL, when it is in a format this build reads.
    origin: str | None

    def words(self) -> set[str]:
        """What this document is named: its title, its service, its origin's URL.

        The origin's host is read without the provider's own domain labels, so
        ``queimadas.dgi.inpe.br`` contributes ``queimadas`` and not ``inpe`` --
        the provider matched on the domain already, and every one of its
        documents would otherwise match every one of its listings.
        """
        found = name_words(self.title) | name_words(self.service.replace("_", " "))
        if self.origin:
            parts = urlsplit(self.origin)
            skip = set((registered_domain(parts.hostname) or "").split("."))
            found |= name_words(" ".join(
                label for label in (parts.hostname or "").split(".") if label not in skip
            ))
            found |= name_words(unquote(parts.path))
        return found

    def candidates(self) -> list[str]:
        """The provider's copy first, then apis.guru's. Either is the document."""
        return _dedupe([self.origin, self.mirror])

    def own(self) -> list[str]:
        """The provider's own copy, when the index names one this build reads."""
        return _dedupe([self.origin])

    def copies(self) -> list[str]:
        """apis.guru's copy: a third party's, tried after the provider's own paths."""
        return _dedupe([self.mirror])


def parse_index(raw: dict[str, Any]) -> dict[str, list[IndexEntry]]:
    """apis.guru's ``list.json`` by provider domain, the preferred version of each."""
    out: dict[str, list[IndexEntry]] = {}
    for key, entry in raw.items():
        if not isinstance(entry, dict):
            continue
        domain, _, service = str(key).partition(":")
        versions = entry.get("versions") or {}
        if not isinstance(versions, dict) or not versions:
            continue
        preferred = entry.get("preferred")
        version = (
            versions.get(preferred) if preferred in versions else next(iter(versions.values()))
        )
        if not isinstance(version, dict):
            continue
        info = version.get("info") or {}
        origin: str | None = None
        for item in info.get("x-origin") or []:
            if not isinstance(item, dict):
                continue
            url = str(item.get("url") or "")
            if (str(item.get("format") or "").lower() in READABLE_ORIGINS
                    and url.startswith(("http://", "https://"))):
                origin = url
                break
        mirror = version.get("swaggerUrl") or version.get("swaggerYamlUrl")
        out.setdefault(domain, []).append(IndexEntry(
            key=str(key), domain=domain, service=service,
            title=str(info.get("title") or "").strip() or None,
            mirror=str(mirror) if mirror else None, origin=origin,
        ))
    return out


def index_lookup(
    index: dict[str, list[IndexEntry]], name: str | None, urls: Iterable[str | None],
) -> tuple[list[IndexEntry], str | None]:
    """The one document the index lists for this listing, or why none was taken.

    Matched twice. The registered domain of the listing's URLs says which
    provider; the listing's name says which of the provider's documents, and it
    has to say it -- a provider with one document that is not named like the
    listing is not a match either (``google.com`` lists one document, and it is
    not the Maps API). Two documents named like the listing is an ambiguity,
    reported and not resolved: picking one would be a guess dressed as a find.
    Precision over yield, because a found document is one click from the shelf.
    """
    domains = sorted({
        d for d in (registered_domain(urlsplit(u).hostname) for u in urls if u) if d
    })
    entries: list[IndexEntry] = []
    for domain in domains:
        for entry in index.get(domain, []):
            if entry not in entries:
                entries.append(entry)
    if not entries:
        return [], None
    words = name_words(name)
    hits = [e for e in entries if words & e.words()]
    if len(hits) > 1:
        # The provider's own name is on every one of its documents; among
        # several, only the listing's other words can tell them apart. "Twilio
        # Messaging" is one of Twilio's forty-four; "Twilio API" is none of them.
        labels = {label for domain in domains for label in domain.split(".")}
        distinct = words - labels
        hits = [e for e in entries if distinct & e.words()] if distinct else []
    where = ", ".join(domains)
    if len(hits) == 1:
        return hits, None
    if not hits:
        titles = "; ".join(f"{e.key}: {e.title or 'untitled'}" for e in entries[:3])
        more = f" and {len(entries) - 3} more" if len(entries) > 3 else ""
        return [], (
            f"apis.guru lists {len(entries)} document(s) for {where} ({titles}{more}), "
            f"none named like this listing"
        )
    named = ", ".join(h.key for h in hits[:4])
    return [], (
        f"apis.guru lists {len(hits)} documents for {where} named like this listing "
        f"({named}); none taken, because choosing would be a guess"
    )


def github_candidates(url: str | None) -> list[str]:
    """The conventional names at the root of a GitHub repository a listing points at."""
    parts = urlsplit(url or "")
    if parts.hostname not in ("github.com", "www.github.com"):
        return []
    segments = [s for s in parts.path.split("/") if s]
    if len(segments) < 2 or segments[0] in (
        "orgs", "topics", "search", "marketplace", "features", "settings", "login", "sponsors",
    ):
        return []
    org, repo = segments[0], segments[1].removesuffix(".git")
    return [
        f"https://raw.githubusercontent.com/{org}/{repo}/HEAD/{name}"
        for name in GITHUB_ROOT_FILES
    ]


def found_note(doc: Any, facts: Facts) -> str:
    """What a found document is, in the words the queue shows."""
    note = (
        f"OpenAPI {doc.openapi_version}: "
        f"{facts.title or 'untitled'}, {facts.operations} operation(s)"
    )
    if facts.servers:
        note += f", served at {', '.join(facts.servers[:3])}"
    else:
        note += ", and it declares no servers"
    return note


# ---------------------------------------------------------------------------
# The probe
# ---------------------------------------------------------------------------


class Probe:
    """One client and one cache for a whole preparation pass.

    Cached by URL, because the catalog names the same portal for dozens of
    listings and the portal should be asked once. Safe to share across the
    threads :func:`prepare_all` runs, which is why the cache has a lock.
    """

    def __init__(
        self, client: httpx.Client | None = None, *, timeout: float = 10.0,
        index_url: str | None = APIS_GURU_INDEX,
    ) -> None:
        self._owned = client is None
        self._client = client or httpx.Client(
            timeout=timeout, headers={"User-Agent": USER_AGENT}, follow_redirects=True,
        )
        #: The most one URL may take in all. The client's timeout is per read,
        #: and a host that sends a byte every few seconds never trips it; a
        #: pass over the catalog then waits on that one host forever. Six
        #: reads' worth, and no less than a minute for a large document.
        self._deadline = max(60.0, timeout * 6)
        self._cache: dict[str, tuple[bytes | None, str, str | None]] = {}
        self._lock = threading.Lock()
        self._index_url = index_url
        self._index: dict[str, list[IndexEntry]] | None = None
        self._index_note: str | None = None

    def close(self) -> None:
        if self._owned:
            self._client.close()

    def fetch(self, url: str) -> tuple[bytes | None, str, str | None]:
        """``(bytes, media_type, error)``. Bytes are ``None`` exactly when error is not."""
        with self._lock:
            if url in self._cache:
                return self._cache[url]
        try:
            with self._client.stream("GET", url) as response:
                if response.status_code >= 400:
                    result: tuple[bytes | None, str, str | None] = (
                        None, "", f"HTTP {response.status_code}"
                    )
                else:
                    media = (
                        response.headers.get("content-type", "").split(";")[0].strip().lower()
                    )
                    result = (self._read(response, url), media, None)
        except httpx.HTTPError as exc:
            result = (None, "", type(exc).__name__)
        with self._lock:
            self._cache[url] = result
        return result

    def index(self) -> dict[str, list[IndexEntry]]:
        """apis.guru's list, read once per probe and kept. Empty when it cannot be.

        Empty is not an error for the pass: the listing's own pages are still
        searched, and the note on a row nothing was found for says the index
        was unreachable, so "not listed" and "could not ask" stay apart.
        """
        with self._lock:
            if self._index is not None:
                return self._index
        index: dict[str, list[IndexEntry]] = {}
        note: str | None = None
        if self._index_url:
            data, _media, error = self.fetch(self._index_url)
            if data is None:
                note = f"apis.guru could not be read ({error})"
            else:
                try:
                    index = parse_index(json.loads(data.decode("utf-8")))
                except (ValueError, UnicodeDecodeError, AttributeError) as exc:
                    note = f"apis.guru's list could not be read ({type(exc).__name__})"
        with self._lock:
            self._index = index
            self._index_note = note
        return index

    def _read(self, response: Any, url: str) -> bytes:
        """The body, up to the size cap, within the deadline. Raises on a stall."""
        started = time.monotonic()
        chunks: list[bytes] = []
        size = 0
        for chunk in response.iter_bytes():
            chunks.append(chunk)
            size += len(chunk)
            if size >= MAX_SPEC_BYTES:
                break
            if time.monotonic() - started > self._deadline:
                raise httpx.ReadTimeout(
                    f"{url} gave no complete answer within {self._deadline:.0f} s",
                    request=response.request,
                )
        return b"".join(chunks)[:MAX_SPEC_BYTES]

    def read_named(self, url: str) -> Discovery | None:
        """The document a row already names, read as it is. ``None`` if it is not one.

        A fresh database seeds thirty-six rows that name their document from
        the catalog file; reading that URL is one fetch, searching for it again
        is up to fourteen. When the named URL no longer answers with a
        document, the search runs as if nothing had been named.
        """
        data, media, _error = self.fetch(url)
        if data is None or not _looks_like_document(data, media):
            return None
        try:
            doc = parse_spec(data)
        except DiscoveryError:
            return None
        facts = facts_from_spec(doc, url)
        note = found_note(doc, facts) + "; named on the row, read as it is"
        return Discovery(FOUND, url, note, facts, (url,), data=data, media_type=media)

    def discover(
        self, url: str | None, documentation_url: str | None, *, name: str | None = None,
        read_page: bool = True, shared: bool = False,
    ) -> Discovery:
        """Find the document, or say what was tried and read the page instead.

        ``name`` is the listing's, and it is what lets a document be looked up
        rather than searched for: apis.guru is asked for the listing's provider
        and answers with a document named like the listing, or with nothing.
        A repository the listing points at is tried at its root too. The order
        is whose word comes first: the listing's own pages, then the provider's
        own copy the index names, then the repository root and the well-known
        paths on the provider's hosts, and apis.guru's mirror last -- a third
        party's copy is the document only when the provider's own cannot be
        had (Notion's openapi.json at a well-known path beats apis.guru's
        conversion of Notion's Postman collection).

        ``shared`` is the portal case: the documentation URL is one that several
        listings point at, so a document found there -- or on that host's
        well-known paths -- describes the portal and not any one of them. Such a
        document is reported, by title, and **not** recorded as this listing's:
        building "Banco Central Pix" out of the open-data portal's own API would
        be an API with the wrong name on it, which is worse than no API. A
        document the index named for this listing is not the portal's: it was
        matched on the listing's name, and it is kept.
        """
        seeds = _dedupe([documentation_url, url])
        candidates = list(seeds)
        # Where a candidate came from when it was not the listing's own pages;
        # said in the note beside the document it finds.
        via: dict[str, str] = {}
        remarks: list[str] = []
        entries: list[IndexEntry] = []
        if name:
            entries, why = index_lookup(self.index(), name, seeds)
            for entry in entries:
                for candidate in entry.own():
                    if candidate not in candidates:
                        candidates.append(candidate)
                        via[candidate] = f"listed by apis.guru as {entry.key}"
            if why:
                remarks.append(why)
            if self._index_note and not entries:
                remarks.append(self._index_note)
        for seed in seeds:
            for candidate in github_candidates(seed):
                if candidate not in candidates:
                    candidates.append(candidate)
                    via[candidate] = "at the root of the repository the listing points at"
        for origin in _dedupe(_origin(s) for s in seeds):
            candidates.extend(origin + path for path in WELL_KNOWN_PATHS)
        for entry in entries:
            for candidate in entry.copies():
                if candidate not in candidates:
                    candidates.append(candidate)
                    via[candidate] = f"apis.guru's copy, listed as {entry.key}"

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
                    if shared and candidate not in via:
                        note = (
                            f"the document at {candidate} is the portal's "
                            f"({facts.title or 'untitled'}), shared with other listings; "
                            f"not recorded as this API's"
                        )
                        return Discovery(
                            NOT_FOUND, None, _with(note, remarks), None, tuple(tried)
                        )
                    note = found_note(doc, facts)
                    if candidate in via:
                        note += f"; {via[candidate]}"
                    return Discovery(
                        FOUND, candidate, note, facts, tuple(tried), data=data, media_type=media,
                    )
                continue
            if b"<" in data[:512]:
                if candidate in seeds and page is None:
                    page = page_text(data[:MAX_PAGE_BYTES])
                links = [link for link in page_links(candidate, data) if link not in candidates]
                candidates[index:index] = links

        facts = facts_from_page(page) if (read_page and page) else None
        if answered == 0:
            note = f"nothing answered at {len(tried)} URL(s)"
            return Discovery(ERROR, None, _with(note, remarks), None, tuple(tried))
        note = f"no OpenAPI document at {len(tried)} URL(s) tried"
        if facts is not None:
            note += "; the documentation page was read for hints"
        elif page is not None and not read_page:
            note += "; the documentation page is shared with other listings and was not read"
        return Discovery(NOT_FOUND, None, _with(note, remarks), facts, tuple(tried))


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
    shipped = bundled.bundled_for(key)
    if shipped is not None:
        # A document this package ships. It is a document and the cells say
        # so; whose word it is goes in the note -- the provider's own, or the
        # maintainers' reading of the documentation -- because that is what
        # the owner approving it needs to know.
        found = bundled_discovery(shipped)
    else:
        owned = probe is None
        probe = probe or Probe()
        try:
            named = row.get("spec_url")
            found = None
            if named and not bundled.is_bundled(named):
                found = probe.read_named(named)
            if found is None:
                portal = row.get("documentation_url") in (shared or set())
                found = probe.discover(
                    row.get("url"), row.get("documentation_url"), name=row.get("name"),
                    read_page=not portal, shared=portal,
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
    with _WRITE_LOCK:
        store_mod.record_preparation(
            engine, key, status=found.status, spec_url=found.spec_url, note=note,
            facts=found.facts,
        )
        record_reading(engine, key, found)
        return {**store_mod.listing(engine, key), "discovery": found.to_json()}


def record_reading(engine: Any, key: str, found: Discovery) -> dict[str, Any] | None:
    """What a discovery leaves in `store_document` and `store_operation`.

    A document found is read into rows -- replacing an earlier reading when the
    bytes changed. A pass that answered and concluded there is none removes
    the reading; a pass that could reach nothing keeps it, the same rule
    :func:`lab.store.registry.record_preparation` follows for the cells.
    """
    from lab.store import documents as documents_mod  # noqa: PLC0415
    from lab.store import registry as store_mod  # noqa: PLC0415

    if found.status == FOUND and found.data is not None and found.spec_url:
        doc = parse_spec(found.data)
        facts, operations = documents_mod.read_document(
            doc, key=key, uri=found.spec_url, data=found.data, media_type=found.media_type,
        )
        return store_mod.record_document(
            engine, key, data=found.data, facts=facts, operations=operations,
        )
    if found.status == NOT_FOUND:
        store_mod.drop_document(engine, key)
    return None


def read_shipped_documents(engine: Any, keys: Iterable[str]) -> int:
    """Read the documents this package ships for the keys given. No network.

    What a seed does after writing the rows, so a fresh database has the
    shipped listings as `documented` before anybody opens the Store. Returns
    how many were read; a key with no shipped document is skipped.
    """
    from lab.store import registry as store_mod  # noqa: PLC0415

    read = 0
    for key in keys:
        shipped = bundled.bundled_for(key)
        if shipped is None:
            continue
        found = bundled_discovery(shipped)
        if store_mod.listing(engine, key) is None:
            continue
        record_reading(engine, key, found)
        read += 1
    return read


def bundled_discovery(uri: str) -> Discovery:
    """What preparing a listing concludes when this package ships its document."""
    data, media = bundled.read_spec(uri)
    doc = parse_spec(data)
    facts = facts_from_spec(doc, None)
    # Whose word the cells are, in the note, because that is what the person
    # approving the listing is vouching for. The two shipped kinds get
    # different sentences on purpose: one is the provider's own document and
    # the other is the maintainers' reading of the documentation, and an
    # approver who cannot tell them apart is approving the wrong thing.
    record = bundled.provenance(uri)
    if record.get("origin") == bundled.PROVIDER and record.get("url"):
        whose = (
            f"; the provider's own document, fetched from {record['url']} on "
            f"{record.get('fetched', 'an unrecorded date')} and shipped verbatim with "
            f"the catalog ({uri})"
        )
    else:
        whose = (
            f"; written by hand by the platform's maintainers from the documentation and "
            f"shipped with the catalog ({uri}) — not the provider's own document"
        )
    return Discovery(FOUND, uri, found_note(doc, facts) + whose, facts, (uri,),
                     data=data, media_type=media)


def prepare_all(
    engine: Any, *, keys: Iterable[str] | None = None, workers: int = 8,
    progress: Callable[[dict[str, Any]], None] | None = None, timeout: float = 10.0,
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
    probe = Probe(timeout=timeout)

    def one(row: dict[str, Any]) -> dict[str, Any]:
        try:
            result = prepare_listing(engine, row["key"], probe=probe, shared=shared)
        except Exception as exc:  # noqa: BLE001 - one listing's failure is its own row
            with _WRITE_LOCK:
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
    "APIS_GURU_INDEX",
    "DOCUMENTED",
    "ERROR",
    "FOUND",
    "GITHUB_ROOT_FILES",
    "HEURISTIC",
    "MAX_CANDIDATES",
    "NOT_FOUND",
    "WELL_KNOWN_PATHS",
    "Discovery",
    "Facts",
    "IndexEntry",
    "Probe",
    "bundled_discovery",
    "facts_from_page",
    "facts_from_spec",
    "found_note",
    "github_candidates",
    "index_lookup",
    "name_words",
    "page_links",
    "page_text",
    "parse_index",
    "prepare_all",
    "prepare_listing",
    "read_shipped_documents",
    "record_reading",
    "registered_domain",
    "shared_documentation",
    "write_catalog",
]
