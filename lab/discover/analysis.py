"""Reading a specification Forge API does not hold yet, and proposing a
configuration from it.

This is the layer that lets a person add an API without knowing that
``api.yaml`` exists. It reads an OpenAPI document and produces two things:

**An analysis** -- what the document actually says. Every field here is either
transcribed or absent. Nothing is invented: a specification that declares no
servers produces an empty ``servers`` tuple, not a guessed one.

**A proposal** -- a configuration a person can review. Every value carries the
:class:`Origin` it was arrived at, because the difference between "the document
said this" and "Forge API picked a default" is exactly the difference a
person needs in order to know which fields deserve their attention.

Two rules it does not get to break.

**Analysis is not authorisation.** Fetching a specification and being allowed to
call an API are separate acts. The specification's own host is deliberately
*not* proposed as an allowed host: acquisition runs outside the runtime
allowlist already (``lab.acquire.fetch`` uses a plain client), so adding it
would widen the execution boundary for no reason. ``allowed_hosts`` is proposed
from the servers the document declares, and from nothing else.

**There is one OpenAPI parser.** :class:`~lab.extract.openapi.OpenAPIDocument`
already reads JSON and YAML, OpenAPI 3.x and Swagger 2.0. Nothing here reparses
a document.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urlsplit

import httpx

from lab.extract.openapi import HTTP_METHODS, OpenAPIDocument
from lab.runtime.auth import AuthMode
from lab.runtime.client import USER_AGENT
from lab.runtime.secrets.env import variable_name

#: Specifications larger than this are refused. GitHub's is ~13 MB and is the
#: largest the corpus holds; the cap is generous enough for anything real and
#: small enough that a mistyped URL pointing at a video cannot fill the disk.
MAX_SPEC_BYTES = 32 * 1024 * 1024

#: A new API's request budget. Deliberately small: an API nobody has
#: investigated yet is one whose rate limits are unknown, and the honest default
#: is the one that cannot cause harm while somebody finds out.
DEFAULT_MAX_REQUESTS = 20
DEFAULT_MIN_INTERVAL_SECONDS = 1.0


class DiscoveryError(RuntimeError):
    """A specification that cannot be fetched, parsed or used, said readably."""


# ---------------------------------------------------------------------------
# How a proposed value was arrived at
# ---------------------------------------------------------------------------


#: Four origins, kept apart because §4 of the brief asks for defaults to be
#: visible as defaults. Merging ``detected`` and ``default`` would let
#: Forge API's guess about a request budget look like something the provider
#: published.
ORIGINS: frozenset[str] = frozenset(
    {
        # Transcribed from the specification.
        "detected",
        # Derived from something detected -- a host read out of a server URL.
        "proposed",
        # Forge API's own default. The document said nothing.
        "default",
        # A person typed it.
        "user",
    }
)


@dataclass(frozen=True)
class Proposed:
    """One configuration value, and how it was arrived at."""

    value: Any
    origin: str
    note: str | None = None

    def __post_init__(self) -> None:
        if self.origin not in ORIGINS:
            raise ValueError(f"unknown origin {self.origin!r}; known: {sorted(ORIGINS)}")

    def to_json(self) -> dict[str, Any]:
        return {"value": self.value, "origin": self.origin, "note": self.note}


# ---------------------------------------------------------------------------
# Authentication
# ---------------------------------------------------------------------------


#: Whether a declared security scheme can be executed by this build.
#:
#: ``AuthMode`` has four members, so ``basic``, ``oauth2`` and ``openIdConnect``
#: are not representable. That is reported rather than worked around: an API
#: whose only scheme is OAuth2 is still created, still documented and still
#: executable *unauthenticated*, which is a real observation -- the same state
#: Open Charge Map is in with ``required: false``. Silently pretending we could
#: authenticate would be the worse answer.
SUPPORT_SUPPORTED = "supported"
SUPPORT_UNSUPPORTED = "unsupported"
SUPPORT_AMBIGUOUS = "ambiguous"


@dataclass(frozen=True)
class SecurityScheme:
    """One ``securitySchemes`` entry, classified for execution."""

    name: str
    type: str
    support: str
    detail: str
    location: str | None = None
    parameter: str | None = None
    scheme: str | None = None
    mode: AuthMode | None = None

    def to_json(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "type": self.type,
            "support": self.support,
            "detail": self.detail,
            "location": self.location,
            "parameter": self.parameter,
            "scheme": self.scheme,
            "mode": str(self.mode) if self.mode else None,
        }


def _classify(name: str, raw: dict[str, Any]) -> SecurityScheme:
    stype = str(raw.get("type") or "").strip()
    location = raw.get("in")
    parameter = raw.get("name")
    scheme = str(raw.get("scheme") or "").lower() or None

    if stype == "apiKey":
        if location == "header":
            return SecurityScheme(
                name=name, type=stype, location=location, parameter=parameter,
                support=SUPPORT_SUPPORTED, mode=AuthMode.API_KEY_HEADER,
                detail=f"an API key sent in the {parameter!r} header",
            )
        if location == "query":
            return SecurityScheme(
                name=name, type=stype, location=location, parameter=parameter,
                support=SUPPORT_SUPPORTED, mode=AuthMode.API_KEY_QUERY,
                detail=f"an API key sent as the {parameter!r} query parameter",
            )
        return SecurityScheme(
            name=name, type=stype, location=location, parameter=parameter,
            support=SUPPORT_UNSUPPORTED,
            detail=(
                f"an API key in {location!r}, which this build cannot attach "
                f"(header and query are the two it can)"
            ),
        )

    if stype == "http":
        if scheme == "bearer":
            return SecurityScheme(
                name=name, type=stype, scheme=scheme, support=SUPPORT_SUPPORTED,
                mode=AuthMode.BEARER, detail="a bearer token in the Authorization header",
            )
        return SecurityScheme(
            name=name, type=stype, scheme=scheme, support=SUPPORT_UNSUPPORTED,
            detail=(
                f"HTTP {scheme or 'unspecified'} authentication, which this build "
                f"cannot attach"
            ),
        )

    if stype in ("oauth2", "openIdConnect"):
        return SecurityScheme(
            name=name, type=stype, support=SUPPORT_UNSUPPORTED,
            detail=(
                f"{stype}, which needs a token-acquisition flow this build does not have. "
                f"The API can still be created and called unauthenticated; whatever it "
                f"answers is the observation."
            ),
        )

    return SecurityScheme(
        name=name, type=stype or "unknown", support=SUPPORT_AMBIGUOUS,
        detail=(
            f"the document declares a security scheme of type {stype or 'unknown'!r}, "
            f"which is not one this build recognises"
        ),
    )


def security_schemes(doc: OpenAPIDocument) -> list[SecurityScheme]:
    """Every declared scheme, classified. Empty when the document declares none.

    Empty is not "no authentication": it is "the document did not say", and the
    two are kept apart by the caller rather than merged here.
    """
    components = doc.raw.get("components") or {}
    raw = components.get("securitySchemes") or doc.raw.get("securityDefinitions") or {}
    if not isinstance(raw, dict):
        return []
    out = []
    for name, entry in raw.items():
        resolved = doc.resolve(entry)
        if isinstance(resolved, dict):
            out.append(_classify(str(name), resolved))
    return out


# ---------------------------------------------------------------------------
# The analysis
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class SpecAnalysis:
    """What the document says. Transcription only."""

    openapi_version: str
    title: str | None
    description: str | None
    api_version: str | None
    servers: tuple[str, ...]
    path_count: int
    operation_count: int
    methods: dict[str, int] = field(default_factory=dict)
    schemes: tuple[SecurityScheme, ...] = ()
    warnings: tuple[str, ...] = ()

    def to_json(self) -> dict[str, Any]:
        return {
            "openapi_version": self.openapi_version,
            "title": self.title,
            "description": self.description,
            "api_version": self.api_version,
            "servers": list(self.servers),
            "path_count": self.path_count,
            "operation_count": self.operation_count,
            "methods": dict(self.methods),
            "security_schemes": [s.to_json() for s in self.schemes],
            "warnings": list(self.warnings),
        }


def _absolute_servers(servers: list[str], spec_url: str | None) -> tuple[list[str], list[str]]:
    """Resolve relative server URLs against where the document was served from.

    OpenAPI permits ``servers: [{url: /api/v3}]``, and it means "relative to the
    document's own location" -- Swagger's own Petstore description is written
    that way. Left unresolved it yields no host at all, so the API would be
    unconfigurable for a reason that looks like a bug in the specification.

    Resolving it does mean the API's host can turn out to be the host the
    specification came from. That is the document saying so, not Forge API
    widening anything: it is reported as a note, shown in the proposal, and
    still has to be approved before it reaches an allowlist.
    """
    notes: list[str] = []
    out: list[str] = []
    origin = ""
    if spec_url:
        parts = urlsplit(spec_url)
        if parts.scheme and parts.netloc:
            origin = f"{parts.scheme}://{parts.netloc}"

    for server in servers:
        if server.startswith(("http://", "https://")):
            out.append(server)
            continue
        if not origin:
            notes.append(
                f"the document declares the relative server {server!r} and there is no "
                f"specification URL to resolve it against; supply a base URL"
            )
            continue
        resolved = origin + "/" + server.lstrip("/")
        out.append(resolved.rstrip("/"))
        notes.append(
            f"the document declares the relative server {server!r}, resolved against "
            f"the specification's own location to {resolved.rstrip('/')}"
        )
    return out, notes


def analyse(doc: OpenAPIDocument, *, spec_url: str | None = None) -> SpecAnalysis:
    """Read a parsed specification. Nothing here fetches, writes or guesses.

    ``spec_url`` is used only to resolve relative server URLs, which OpenAPI
    defines as relative to the document's own location.
    """
    info = doc.raw.get("info") if isinstance(doc.raw.get("info"), dict) else {}
    paths = doc.raw.get("paths")
    paths = paths if isinstance(paths, dict) else {}

    methods: dict[str, int] = {}
    operations = 0
    for item in paths.values():
        resolved = doc.resolve(item)
        if not isinstance(resolved, dict):
            continue
        for method in HTTP_METHODS:
            if isinstance(resolved.get(method), dict):
                operations += 1
                methods[method.upper()] = methods.get(method.upper(), 0) + 1

    servers, warnings = _absolute_servers(doc.servers, spec_url)
    if not paths:
        warnings.append(
            "the document declares no paths, so there would be no endpoints to import"
        )
    if not doc.servers:
        warnings.append(
            "the document declares no servers, so the base URL cannot be read from it "
            "and has to be supplied"
        )
    if doc.openapi_version == "unknown":
        warnings.append(
            "the document declares neither 'openapi' nor 'swagger', so its version is "
            "unknown; it is being read on the assumption that it is one of them"
        )

    return SpecAnalysis(
        openapi_version=doc.openapi_version,
        title=info.get("title"),
        description=info.get("description"),
        api_version=info.get("version"),
        servers=tuple(servers),
        path_count=len(paths),
        operation_count=operations,
        methods=dict(sorted(methods.items())),
        schemes=tuple(security_schemes(doc)),
        warnings=tuple(warnings),
    )


# ---------------------------------------------------------------------------
# The proposal
# ---------------------------------------------------------------------------


def api_slug(name: str) -> str:
    """A corpus id from a display name.

    Underscores, not hyphens: every id in the corpus is snake_case
    (``open_charge_map``, ``mock_provider``), and ``lab.projects.slugify`` --
    which produces kebab-case for project ids -- is deliberately not reused
    here. Two id conventions in one repository is one too many, and the corpus
    had its first.
    """
    import re

    slug = re.sub(r"[^a-z0-9]+", "_", str(name).strip().lower()).strip("_")
    # "API" ends most OpenAPI titles and adds nothing to an identifier inside
    # Forge API, where everything is an API. Only this one: stripping "service"
    # or "rest" too turns "REST service" into "rest", which is somebody's actual
    # subject being deleted for tidiness. The id is editable in the UI anyway.
    if slug.endswith("_api") and len(slug) > 4:
        slug = slug[:-4]
    return slug or "untitled"


def free_api_id(root: Any, candidate: str) -> str:
    """``candidate``, or ``candidate_2``… Never an id already in the corpus.

    Suffixing rather than overwriting. An existing API is somebody's
    configuration and quite possibly the subject of recorded runs; replacing it
    because a new specification happened to have the same title would destroy
    both.
    """
    base = api_slug(candidate)
    corpus = root / "corpus"
    taken = {p.name for p in corpus.iterdir()} if corpus.exists() else set()
    if base not in taken:
        return base
    for n in range(2, 1000):
        if (nxt := f"{base}_{n}") not in taken:
            return nxt
    raise DiscoveryError(f"could not derive a free api id from {base!r}")


def _hosts_of(urls: tuple[str, ...]) -> list[str]:
    out: list[str] = []
    for url in urls:
        host = urlsplit(url).hostname
        if host and host not in out:
            out.append(host)
    return out


@dataclass(frozen=True)
class ApiProposal:
    """A configuration for review. Every value says where it came from."""

    api_id: Proposed
    name: Proposed
    provider: Proposed
    base_url: Proposed
    allowed_hosts: Proposed
    tier: Proposed
    auth: dict[str, Any]
    budget: dict[str, Proposed]
    servers: tuple[str, ...] = ()

    def to_json(self) -> dict[str, Any]:
        return {
            "api_id": self.api_id.to_json(),
            "name": self.name.to_json(),
            "provider": self.provider.to_json(),
            "base_url": self.base_url.to_json(),
            "allowed_hosts": self.allowed_hosts.to_json(),
            "tier": self.tier.to_json(),
            "auth": self.auth,
            "budget": {k: v.to_json() for k, v in self.budget.items()},
            "servers": list(self.servers),
        }


def _auth_proposal(analysis: SpecAnalysis, api_id: str) -> dict[str, Any]:
    """What to propose for the ``auth`` block, and why.

    A scheme this build can attach becomes a real proposal, with a credential
    *reference* and never a value. Anything else is reported as detected and
    unsupported, and the proposal falls back to ``none`` -- which does not mean
    the API is open, it means we will call it unauthenticated and record what
    comes back.
    """
    supported = [s for s in analysis.schemes if s.support == SUPPORT_SUPPORTED]
    detected = [s.to_json() for s in analysis.schemes]

    if not analysis.schemes:
        return {
            "mode": Proposed(str(AuthMode.NONE), "detected",
                             "the document declares no security schemes").to_json(),
            "required": Proposed(False, "detected", None).to_json(),
            "secret_ref": Proposed(None, "detected", None).to_json(),
            "header_name": Proposed(None, "default", None).to_json(),
            "query_param": Proposed(None, "default", None).to_json(),
            "detected_schemes": detected,
            "executable": True,
            "note": "no credential is needed to call this API as documented",
        }

    if not supported:
        names = ", ".join(f"{s.name} ({s.type})" for s in analysis.schemes)
        return {
            "mode": Proposed(str(AuthMode.NONE), "proposed",
                             f"detected {names}, which this build cannot attach").to_json(),
            "required": Proposed(False, "proposed", None).to_json(),
            "secret_ref": Proposed(None, "proposed", None).to_json(),
            "header_name": Proposed(None, "default", None).to_json(),
            "query_param": Proposed(None, "default", None).to_json(),
            "detected_schemes": detected,
            "executable": False,
            "note": (
                f"This API declares {names}. This build has no way to obtain that "
                f"credential, so requests will be sent unauthenticated and whatever the "
                f"provider answers is the observation. Documentation, parameters and "
                f"preview all work regardless."
            ),
        }

    chosen = supported[0]
    ref = f"{api_id}/api-key" if chosen.mode is not AuthMode.BEARER else f"{api_id}/token"
    return {
        "mode": Proposed(str(chosen.mode), "detected", chosen.detail).to_json(),
        # `required: false` on purpose. An API we have no key for is still worth
        # calling: the unauthenticated response is a recorded result, and
        # refusing to send would throw away the only observation available.
        "required": Proposed(False, "default",
                             "so the API can be characterised before a key exists").to_json(),
        "secret_ref": Proposed(ref, "proposed",
                               f"resolved from ${variable_name(ref)}").to_json(),
        "header_name": Proposed(
            chosen.parameter if chosen.mode is AuthMode.API_KEY_HEADER else "Authorization",
            "detected" if chosen.mode is AuthMode.API_KEY_HEADER else "default", None,
        ).to_json(),
        "query_param": Proposed(
            chosen.parameter if chosen.mode is AuthMode.API_KEY_QUERY else None,
            "detected" if chosen.mode is AuthMode.API_KEY_QUERY else "default", None,
        ).to_json(),
        "detected_schemes": detected,
        "executable": True,
        "env_var": variable_name(ref),
        "note": (
            f"The credential is named by reference. Its value is read from "
            f"${variable_name(ref)} at request time and never enters this repository, "
            f"the interface or the evidence tree."
        ),
    }


def propose(analysis: SpecAnalysis, *, api_id: str, name: str) -> ApiProposal:
    """A reviewable configuration. Nothing here is applied."""
    servers = analysis.servers
    base_url = servers[0] if servers else ""
    hosts = _hosts_of(servers)

    return ApiProposal(
        api_id=Proposed(api_id, "proposed", "derived from the name; edit it if you like"),
        name=Proposed(
            name,
            "detected" if analysis.title and name == analysis.title else "user",
            "the specification's info.title" if analysis.title == name else None,
        ),
        provider=Proposed(
            analysis.title or name, "detected" if analysis.title else "user", None
        ),
        base_url=Proposed(
            base_url,
            "detected" if base_url else "default",
            ("the first server the document declares" if base_url
             else "the document declares no servers; supply one"),
        ),
        # From the servers, and from the servers only. The specification's own
        # host is NOT included: acquiring a document and being permitted to call
        # a host are different acts, and acquisition does not consult this list.
        allowed_hosts=Proposed(
            hosts,
            "proposed" if hosts else "default",
            ("read from the declared server(s); nothing else may be contacted at runtime"
             if hosts else "no servers declared, so no host could be derived"),
        ),
        tier=Proposed(
            "B" if any(s.support == "supported" for s in analysis.schemes) else "A",
            "proposed",
            "B when the document declares a credential this build can attach, else A",
        ),
        auth=_auth_proposal(analysis, api_id),
        budget={
            "max_requests": Proposed(
                DEFAULT_MAX_REQUESTS, "default",
                "Forge API's default for an API whose limits are unknown",
            ),
            "min_interval_seconds": Proposed(
                DEFAULT_MIN_INTERVAL_SECONDS, "default",
                "a minimum gap between requests, enforced by the runtime",
            ),
        },
        servers=servers,
    )


# ---------------------------------------------------------------------------
# Fetching a document we do not hold yet
# ---------------------------------------------------------------------------


def _fetch_failure(url: str, host: str, exc: httpx.HTTPError) -> str:
    """A fetch that failed, said for the person who typed the URL.

    ``[Errno 8] nodename nor servname provided, or not known`` is the operating
    system talking, and the person reading it wanted to know whether they
    misspelt the host. Each branch names the one thing to check; the original
    text stays at the end, because sometimes it is the answer.
    """
    if isinstance(exc, httpx.HTTPStatusError):
        status = exc.response.status_code
        if status == 404:
            return (
                f"{host} answers, but nothing is at {url} (404). The document is "
                f"somewhere else on that host, or under another name -- check the "
                f"provider's documentation for the exact path."
            )
        if status in (401, 403):
            return (
                f"{host} refuses to hand over the document ({status}). This "
                f"specification is not public; whoever publishes the API has to "
                f"provide it, or a copy of it can be uploaded here instead."
            )
        return f"{host} answered {status} for the document instead of the document itself."
    if isinstance(exc, httpx.ConnectError):
        text = str(exc)
        if "nodename nor servname" in text or "Name or service not known" in text \
                or "getaddrinfo" in text or "Errno 8" in text:
            return (
                f"the host {host!r} does not exist: the name does not resolve. Check "
                f"the spelling of the URL, or whether this API is reachable from this "
                f"machine at all. ({text})"
            )
        return (
            f"{host} exists but refused the connection. The API may be down, or "
            f"reachable only from inside its network. ({text})"
        )
    if isinstance(exc, httpx.TimeoutException):
        return (
            f"{host} did not answer within 30 seconds. Try again; if it keeps "
            f"happening, the host is unreachable from here."
        )
    return f"could not fetch {url}: {exc}"


def fetch_spec(url: str, *, client: httpx.Client | None = None) -> tuple[bytes, str]:
    """Retrieve a specification for analysis. Returns ``(bytes, media_type)``.

    Deliberately *not* the runtime client. Acquiring a description of an API is
    not calling it: it spends no request budget, it consults no host allowlist,
    and it must work for the very common case of a specification published on a
    different domain from the API (Nager.Date and Frankfurter both do this).

    That separation is the reason §3 of the brief matters -- fetching this
    document grants nothing at runtime, and the host it came from is never
    proposed as an allowed host.
    """
    parsed = urlsplit(url.strip())
    if parsed.scheme not in ("http", "https"):
        raise DiscoveryError(
            f"{url!r} is not an http(s) URL. A specification is fetched over HTTP; "
            f"other schemes are not read."
        )
    if not parsed.hostname:
        raise DiscoveryError(f"{url!r} has no host")

    owned = client is None
    client = client or httpx.Client(
        timeout=30.0, headers={"User-Agent": USER_AGENT}, follow_redirects=True
    )
    try:
        response = client.get(url)
        response.raise_for_status()
        data = response.content
        media_type = response.headers.get("content-type", "application/json").split(";")[0]
    except httpx.HTTPError as exc:
        raise DiscoveryError(_fetch_failure(url, parsed.hostname, exc)) from exc
    finally:
        if owned:
            client.close()

    if len(data) > MAX_SPEC_BYTES:
        raise DiscoveryError(
            f"the document at {url} is {len(data):,} bytes, over the "
            f"{MAX_SPEC_BYTES:,} byte limit for a specification"
        )
    if not data:
        raise DiscoveryError(f"{url} returned an empty document")
    return data, media_type


def sniff_media_type(data: bytes) -> str:
    """JSON or YAML, decided by the bytes themselves.

    Used for an uploaded document, where the media type has to come from
    somewhere and the two candidates are the filename or the content. It is the
    content, deliberately: the file's name is the one piece of the user's own
    machine that would otherwise reach Forge API, and nothing here needs
    it. A specification uploaded as ``spec.txt`` is read exactly as one uploaded
    as ``spec.json``, which is also the more useful behaviour.

    The result is part of the content-addressed path, so it must be a function
    of the bytes alone or a later ``lab acquire`` would compute a different one.
    """
    try:
        json.loads(data.decode("utf-8"))
    except (json.JSONDecodeError, UnicodeDecodeError):
        return "application/yaml"
    return "application/json"


def parse_spec(data: bytes) -> OpenAPIDocument:
    """Parse, through Forge API's one OpenAPI reader.

    Raises :class:`DiscoveryError` for anything that is not a usable document,
    including one that parses but declares no operations -- importing it would
    produce an API with no endpoints, which is a worse outcome than a refusal
    that says why.
    """
    try:
        doc = OpenAPIDocument.parse(data)
    except UnicodeDecodeError as exc:
        raise DiscoveryError(
            "the document is not text, so it is not an OpenAPI specification"
        ) from exc
    except Exception as exc:
        raise DiscoveryError(f"the document is not valid JSON or YAML: {exc}") from exc

    if not isinstance(doc.raw.get("paths"), dict) or not doc.raw.get("paths"):
        raise DiscoveryError(
            "the document parsed, but declares no 'paths'. An OpenAPI description "
            "without operations cannot produce endpoints."
        )
    if doc.openapi_version == "unknown":
        raise DiscoveryError(
            "the document declares neither 'openapi' nor 'swagger', so it is not an "
            "OpenAPI specification this build can read."
        )
    return doc


def enumerate_operations(doc: OpenAPIDocument) -> list[dict[str, Any]]:
    """Every operation the document declares, in document order.

    The ids are produced by the same :func:`lab.bench.model.slugify` the
    importer uses, so a selection made against this list addresses exactly the
    endpoint files the import will write. Deriving them a second way here would
    be two answers to "what is this endpoint called", and the disagreement would
    only show up as a selection that silently matched nothing.

    Read for the review step, which needs the list before anything is created.
    :func:`analyse` counts operations because that is all the summary needs;
    this names them.
    """
    from lab.bench.model import slugify

    paths = doc.raw.get("paths")
    paths = paths if isinstance(paths, dict) else {}

    out: list[dict[str, Any]] = []
    for path, item in paths.items():
        resolved = doc.resolve(item)
        if not isinstance(resolved, dict):
            continue
        for method in HTTP_METHODS:
            operation = resolved.get(method)
            if not isinstance(operation, dict):
                continue
            out.append(
                {
                    "id": slugify(method, str(path)),
                    "method": method.upper(),
                    "path": str(path),
                    "summary": operation.get("summary") or operation.get("description"),
                    "deprecated": bool(operation.get("deprecated", False)),
                }
            )
    return out
