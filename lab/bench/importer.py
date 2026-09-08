"""Specification to endpoint definitions.

The point of this module is that nobody hand-writes 318 endpoint files. It
reads an artifact that ``lab acquire`` already fetched and hashed, enumerates
*every* operation, and writes one definition per operation with a JSON Pointer
back to where each fact came from.

Three properties are load-bearing:

**It re-uses the acquired artifact.** The source is looked up in
``knowledge/<api>/artifacts.jsonl`` and read off disk. Nothing is downloaded, so
the definitions rest on exactly the bytes whose provenance is already recorded.

**It transcribes, and separately guesses.** Method, path, parameter names,
types, required flags, response media types and status codes are copied. The
``declared`` block is where interpretation goes, and every entry there names its
basis -- ``spec`` when the specification stated it outright, ``heuristic`` when
this module inferred it from names or formats. A heuristic entry is a nomination
for testing, never a finding.

**It never destroys operator input.** Re-importing preserves each file's
``runtime`` block. Editing a path parameter is not undone by re-reading a spec.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from lab.acquire.registry import ApiSpec
from lab.bench.model import (
    UNKNOWN,
    Declared,
    EndpointDefinition,
    EndpointRuntime,
    Interpreted,
    Operation,
    Parameter,
    RequestBody,
    ResponseSpec,
    SourceRef,
    slugify,
)
from lab.bench.registry import ENDPOINTS_DIRNAME, load_endpoint
from lab.bench.security import DiscoveryContext, OpenApiInput
from lab.bench.security import discover as discover_security
from lab.bench.serialize import dump_endpoint
from lab.core.artifacts import ArtifactKind, SourceArtifact
from lab.core.paths import ROOT, child, element
from lab.core.store import KnowledgeStore
from lab.extract.openapi import HTTP_METHODS, MAX_SCHEMA_DEPTH, OpenAPIDocument

IMPORTER = "openapi/v1"

#: Parameter names that *look* like paging controls. Used only to nominate,
#: never to conclude -- everything derived from this lands with basis
#: ``heuristic`` and has to survive the pagination experiment to mean anything.
PAGE_NUMBER_NAMES = {"page", "pagenumber", "page_number", "pageno", "p"}
PAGE_SIZE_NAMES = {"per_page", "perpage", "pagesize", "page_size", "limit", "count", "maxresults",
                   "max_results", "size", "top"}
OFFSET_NAMES = {"offset", "skip", "start", "startindex", "start_index", "from_index"}
CURSOR_NAMES = {"cursor", "after", "before", "next", "next_token", "nexttoken",
                "continuation", "continuationtoken", "continuation_token", "page_token",
                "pagetoken", "marker"}
SORT_NAMES = {"sort", "sortby", "sort_by", "order", "orderby", "order_by", "ordering",
              "sort_order", "sortorder", "direction"}

#: Names that suggest a time filter. Combined with declared format, never alone.
DATE_NAME_HINTS = ("date", "time", "from", "to", "since", "until", "start", "end", "modified",
                   "updated", "before", "after", "period")


def _escape(token: str) -> str:
    return str(token).replace("~", "~0").replace("/", "~1")


# ---------------------------------------------------------------------------
# Schema walking (paths only)
# ---------------------------------------------------------------------------


def _schema_paths(
    doc: OpenAPIDocument, schema: Any, depth: int = 0, path: str = ROOT,
    seen: frozenset[str] = frozenset(),
) -> list[str]:
    """Field paths a response schema declares, in ``lab.core.paths`` notation.

    Shared notation with the runtime inspector on purpose: comparing what the
    document declares against what a response contained is one of the questions
    the bench exists to make answerable, and it is only cheap if both sides
    speak the same path language.

    ``seen`` is the set of ``$ref`` targets already expanded on the way here,
    and it is what makes this terminate cheaply on a real document. A schema
    that contains itself is ordinary -- Telegram's ``Message`` has a
    ``reply_to_message`` that is a ``Message`` -- and the depth cap alone does
    not save you from one: each level multiplies by the number of properties
    and ``anyOf`` branches, so twelve levels of a self-referential object is
    not a long walk, it is an unbounded one. Bundling Telegram's document made
    a seed take longer than any timeout in the project.

    So a ref already on this branch stops here, and the field is reported
    without its subtree. That is the honest answer as well as the fast one:
    the subtree is the shape being described, and the paths under it repeat
    forever. The depth cap stays for the schemas that nest deeply without ever
    repeating a ref.
    """
    if depth > MAX_SCHEMA_DEPTH:
        return []
    ref = schema.get("$ref") if isinstance(schema, dict) else None
    if isinstance(ref, str):
        if ref in seen:
            return [] if path == ROOT else [path]
        seen = seen | {ref}
    schema = doc.resolve(schema)
    if not isinstance(schema, dict):
        return []

    out: list[str] = []
    if path != ROOT:
        out.append(path)

    for composite in ("allOf", "oneOf", "anyOf"):
        for branch in schema.get(composite) or []:
            out.extend(_schema_paths(doc, branch, depth + 1, path, seen))

    if "items" in schema:
        out.extend(_schema_paths(doc, schema["items"], depth + 1, element(path), seen))

    properties = schema.get("properties")
    if isinstance(properties, dict):
        for name, sub in properties.items():
            out.extend(_schema_paths(doc, sub, depth + 1, child(path, str(name)), seen))

    # ``dict.fromkeys`` rather than ``set``: order is part of the file's
    # stability, and oneOf branches legitimately repeat paths.
    return list(dict.fromkeys(out))


def _type_of(schema: dict[str, Any]) -> str:
    raw = schema.get("type")
    if isinstance(raw, str):
        return raw
    if isinstance(raw, list):
        concrete = [t for t in raw if t != "null"]
        if concrete:
            return "|".join(str(t) for t in concrete)
    if "properties" in schema:
        return "object"
    if "items" in schema:
        return "array"
    return UNKNOWN


# ---------------------------------------------------------------------------
# Operation extraction
# ---------------------------------------------------------------------------


def _parameters(
    doc: OpenAPIDocument, raw_params: list[Any], base_pointer: str
) -> list[Parameter]:
    out: list[Parameter] = []
    for index, raw in enumerate(raw_params):
        param = doc.resolve(raw)
        if not isinstance(param, dict):
            continue
        name = str(param.get("name") or "")
        if not name:
            continue
        schema = doc.resolve(param.get("schema"))
        schema = schema if isinstance(schema, dict) else {}
        # Swagger 2.0 keeps type/format/enum on the parameter itself.
        flat = {**{k: v for k, v in param.items() if k in ("type", "format", "enum")}, **schema}
        out.append(
            Parameter(
                name=name,
                location=str(param.get("in") or UNKNOWN),
                required=bool(param["required"]) if "required" in param else UNKNOWN,
                type=_type_of(flat) if flat else UNKNOWN,
                format=str(flat["format"]) if flat.get("format") else UNKNOWN,
                enum=list(flat["enum"]) if isinstance(flat.get("enum"), list) else UNKNOWN,
                default=flat.get("default", UNKNOWN),
                example=param.get("example", flat.get("example", UNKNOWN)),
                style=str(param["style"]) if param.get("style") else UNKNOWN,
                explode=bool(param["explode"]) if "explode" in param else UNKNOWN,
                description=param.get("description"),
                pointer=f"{base_pointer}/parameters/{index}",
            )
        )
    return out


def _request_body(doc: OpenAPIDocument, operation: dict[str, Any], base_pointer: str):
    raw = operation.get("requestBody")
    if raw is None:
        return UNKNOWN
    body = doc.resolve(raw)
    if not isinstance(body, dict):
        return UNKNOWN
    content = body.get("content")
    media_types = sorted(content) if isinstance(content, dict) else []
    pointer = None
    example: Any = UNKNOWN
    if media_types and isinstance(content, dict):
        first = content[media_types[0]]
        if isinstance(first, dict):
            if "schema" in first:
                pointer = f"{base_pointer}/requestBody/content/{_escape(media_types[0])}/schema"
            example = first.get("example", UNKNOWN)
    return RequestBody(
        required=bool(body["required"]) if "required" in body else UNKNOWN,
        media_types=media_types,
        schema_pointer=pointer,
        example=example,
    )


def _responses(
    doc: OpenAPIDocument, operation: dict[str, Any], base_pointer: str
) -> list[ResponseSpec]:
    raw = operation.get("responses")
    if not isinstance(raw, dict):
        return []
    out: list[ResponseSpec] = []
    for status, entry in raw.items():
        response = doc.resolve(entry)
        if not isinstance(response, dict):
            continue
        content = response.get("content")
        media_types = sorted(content) if isinstance(content, dict) else []
        pointer: str | None = None
        paths: list[str] = []
        example: Any = UNKNOWN

        schema: Any = None
        if isinstance(content, dict):
            fallback = media_types[0] if media_types else None
            preferred = next((m for m in media_types if "json" in m.lower()), fallback)
            if preferred and isinstance(content.get(preferred), dict):
                entry_body = content[preferred]
                schema = entry_body.get("schema")
                example = entry_body.get("example", UNKNOWN)
                if schema is not None:
                    pointer = (
                        f"{base_pointer}/responses/{_escape(status)}/content/"
                        f"{_escape(preferred)}/schema"
                    )
        elif "schema" in response:  # Swagger 2.0
            schema = response["schema"]
            pointer = f"{base_pointer}/responses/{_escape(status)}/schema"
            media_types = ["application/json"]

        if schema is not None:
            paths = _schema_paths(doc, schema)

        out.append(
            ResponseSpec(
                status=str(status),
                description=response.get("description"),
                media_types=media_types,
                schema_pointer=pointer,
                schema_paths=paths,
                example=example,
            )
        )
    out.sort(key=lambda r: (not r.status.startswith("2"), r.status))
    return out


# ---------------------------------------------------------------------------
# The declared block: interpretation, labelled as such
# ---------------------------------------------------------------------------


def _declared_pagination(
    params: list[Parameter], base_pointer: str
) -> tuple[Interpreted, Interpreted]:
    """Nominate a paging style from parameter names.

    Returns ``(style, params)``, both with basis ``heuristic`` whenever they say
    anything at all. This is exactly the case section 13 of the brief warns
    about: a specification that offers a ``cursor`` parameter has documented a
    parameter, not a pagination contract. The style recorded here is a candidate
    the ``pagination`` experiment is supposed to try to falsify.
    """
    query = {p.name.lower(): p.name for p in params if p.location == "query"}
    found: dict[str, str] = {}
    for role, names in (
        ("page", PAGE_NUMBER_NAMES),
        ("size", PAGE_SIZE_NAMES),
        ("offset", OFFSET_NAMES),
        ("cursor", CURSOR_NAMES),
    ):
        for lower, original in query.items():
            if lower in names:
                found.setdefault(role, original)

    if not found:
        return Interpreted.absent("no parameter name matched a known paging convention"), (
            Interpreted.absent()
        )

    if "cursor" in found:
        style = "cursor"
    elif "offset" in found:
        style = "offset"
    elif "page" in found:
        style = "page_number"
    else:
        style = "size_only"

    note = (
        f"nominated from parameter name(s) {sorted(found.values())}; the specification "
        f"declares the parameters, not the contract. Requires the pagination experiment."
    )
    pointer = f"{base_pointer}/parameters"
    return (
        Interpreted(value=style, basis="heuristic", note=note, pointer=pointer),
        Interpreted(value=found, basis="heuristic", note=note, pointer=pointer),
    )


def _declared_dates(params: list[Parameter], base_pointer: str) -> Interpreted:
    """Parameters that carry a date or time.

    A declared ``format: date``/``date-time`` is the specification saying so, so
    that path is basis ``spec``. A name that merely looks temporal is a guess.

    Path parameters count. Frankfurter puts its window in the *path* --
    ``/{start_date}..{end_date}`` -- and restricting this to query parameters
    made a fully specified date range read as "no parameter declares a date
    format". The planner already substitutes path variables from the same value
    map, so nothing downstream needed to change once the date was seen.
    """
    by_format = [
        p.name
        for p in params
        if p.format in ("date", "date-time") and p.location in ("query", "path")
    ]
    if by_format:
        return Interpreted(
            value=sorted(by_format),
            basis="spec",
            note="declared format: date or date-time",
            pointer=f"{base_pointer}/parameters",
        )
    by_name = [
        p.name
        for p in params
        if p.location == "query" and any(h in p.name.lower() for h in DATE_NAME_HINTS)
    ]
    if by_name:
        return Interpreted(
            value=sorted(by_name),
            basis="heuristic",
            note=(
                "nominated from parameter names only; no date format is declared, so these "
                "may not be temporal at all"
            ),
            pointer=f"{base_pointer}/parameters",
        )
    return Interpreted.absent("no parameter declares a date format or has a temporal name")


def _declared_ordering(params: list[Parameter], base_pointer: str) -> Interpreted:
    names = [p.name for p in params if p.location == "query" and p.name.lower() in SORT_NAMES]
    if not names:
        return Interpreted.absent("no parameter name matched a known ordering convention")
    return Interpreted(
        value=sorted(names),
        basis="heuristic",
        note="nominated from parameter names; the effect on result order is untested",
        pointer=f"{base_pointer}/parameters",
    )


def _declared_auth(
    doc: OpenAPIDocument, operation: dict[str, Any], base_pointer: str
) -> Interpreted:
    """What the specification says this operation requires.

    Operation-level ``security`` wins over the document default, and an empty
    list means "explicitly no auth" rather than "unspecified" -- a distinction
    OpenAPI makes and that matters for deciding whether a 401 is a surprise.
    """
    if "security" in operation:
        requirements = operation["security"]
        pointer = f"{base_pointer}/security"
    elif "security" in doc.raw:
        requirements = doc.raw["security"]
        pointer = "#/security"
    else:
        return Interpreted.absent("the specification declares no security requirement")

    if isinstance(requirements, list) and not requirements:
        return Interpreted(
            value="none",
            basis="spec",
            note="empty security array: explicitly no authentication",
            pointer=pointer,
        )

    schemes: list[str] = []
    for requirement in requirements or []:
        if isinstance(requirement, dict):
            schemes.extend(requirement)
    if not schemes:
        return Interpreted.absent("security requirement present but names no scheme")

    components = doc.raw.get("components") or {}
    defined = components.get("securitySchemes") or doc.raw.get("securityDefinitions") or {}
    detail: dict[str, Any] = {}
    for name in dict.fromkeys(schemes):
        scheme = doc.resolve(defined.get(name)) if isinstance(defined, dict) else None
        if isinstance(scheme, dict):
            detail[name] = {
                "type": scheme.get("type", UNKNOWN),
                "in": scheme.get("in", UNKNOWN),
                "name": scheme.get("name", UNKNOWN),
                "scheme": scheme.get("scheme", UNKNOWN),
            }
        else:
            detail[name] = UNKNOWN
    return Interpreted(
        value=detail,
        basis="spec",
        note=f"operation requires security scheme(s) {sorted(dict.fromkeys(schemes))}",
        pointer=pointer,
    )


def _declared_shape(responses: list[ResponseSpec]) -> Interpreted:
    """What the success schema's *top level* is, and nothing more.

    Only ever ``array``, ``object`` or unknown. The bench does not decide from a
    schema where the records are: Findings 0003 §6.2 falsified "a record is an
    object in a list" against this very corpus, and re-introducing the guess in
    the importer would put it back underneath everything.
    """
    success = next((r for r in responses if r.status.startswith("2")), None)
    if success is None or not success.schema_paths:
        return Interpreted.absent("no success response schema in the specification")
    top_level_array = any(p.startswith("$[]") for p in success.schema_paths)
    return Interpreted(
        value="array_at_root" if top_level_array else "object_at_root",
        basis="spec",
        note=(
            f"{len(success.schema_paths)} field path(s) declared; top level only — where the "
            f"records are is not decided here"
        ),
        pointer=success.schema_pointer,
    )


# ---------------------------------------------------------------------------
# Import
# ---------------------------------------------------------------------------


@dataclass
class ImportReport:
    api_id: str
    #: Every specification artifact read. An API may declare several: OCPI
    #: publishes one file per module and role, and importing only the newest
    #: would silently drop most of its surface.
    artifact_ids: list[str] = field(default_factory=list)
    written: list[str] = field(default_factory=list)
    unchanged: list[str] = field(default_factory=list)
    preserved_runtime: list[str] = field(default_factory=list)
    skipped: list[str] = field(default_factory=list)

    @property
    def total(self) -> int:
        return len(self.written) + len(self.unchanged)


def _spec_artifacts(store: KnowledgeStore) -> list[SourceArtifact]:
    """Every acquired OpenAPI artifact for this API, oldest first.

    All of them, not the newest: an API's surface is frequently split across
    several documents. OCPI publishes one file per module and role, and
    Open-Meteo has nine specifications for what is nominally one API. Reading
    only one would drop most of the surface while reporting success.
    """
    return sorted(
        (a for a in store.artifacts if a.kind is ArtifactKind.OPENAPI),
        key=lambda a: (a.fetched_at, a.id),
    )


def _server(doc: OpenAPIDocument, spec: ApiSpec) -> str:
    """Base URL for the operations, preferring what the document itself says.

    ``api.yaml`` carries a corpus-level base URL that is not always the API
    root: Elexon's is ``https://data.elexon.co.uk`` while its operations live
    under ``/bmrs/api/v1``. When the specification names a server, that is the
    better answer; when it names none (Open-Meteo), the corpus value is all
    there is.
    """
    servers = doc.servers
    if not servers:
        return spec.base_url
    server = servers[0]
    if server.startswith("/"):
        return spec.base_url.rstrip("/") + server
    if not server.startswith("http"):
        return f"https://{server}"
    return server


def build_definitions(
    *,
    doc: OpenAPIDocument,
    spec: ApiSpec,
    artifact: SourceArtifact | None,
    only_paths: list[str] | None = None,
    used_ids: dict[str, str] | None = None,
    server: str | None = None,
) -> list[EndpointDefinition]:
    """Every operation in the document, as endpoint definitions.

    ``used_ids`` is shared across documents when an API has several
    specifications, so an id claimed by one document cannot be reclaimed by
    another and silently overwrite its file.

    ``server`` overrides which root the operations are given. It exists because
    a document may declare several, and choosing among them has to actually
    take effect: ``operation.server`` outranks ``api.yaml``'s ``base_url`` in
    the planner, so an operator who picked the second server and got the first
    written into all 24 endpoint files would have their choice silently
    reversed -- base URL saying sandbox while every request went to production.
    """
    server = server or _server(doc, spec)
    paths = doc.raw.get("paths")
    if not isinstance(paths, dict):
        return []

    out: list[EndpointDefinition] = []
    used_ids = used_ids if used_ids is not None else {}

    for raw_path, path_item in paths.items():
        if only_paths is not None and raw_path not in only_paths:
            continue
        resolved_item = doc.resolve(path_item)
        if not isinstance(resolved_item, dict):
            continue
        shared = resolved_item.get("parameters") or []
        for method in HTTP_METHODS:
            operation = resolved_item.get(method)
            if not isinstance(operation, dict):
                continue

            base_pointer = f"#/paths/{_escape(raw_path)}/{method}"
            params = _parameters(doc, list(shared) + list(operation.get("parameters") or []),
                                 base_pointer)
            responses = _responses(doc, operation, base_pointer)
            style, page_params = _declared_pagination(params, base_pointer)

            endpoint_id = slugify(method, str(raw_path))
            if endpoint_id in used_ids:
                # Two different operations slugified alike. Disambiguate rather
                # than let one silently overwrite the other's file.
                digest = hashlib.sha256(f"{method} {raw_path}".encode()).hexdigest()[:6]
                endpoint_id = f"{endpoint_id}__{digest}"
            used_ids[endpoint_id] = f"{method.upper()} {raw_path}"

            # Asked through the source-agnostic seam rather than read here, so
            # a second source of requirements is a module rather than an edit to
            # the importer.
            security = discover_security(
                DiscoveryContext(
                    api_id=spec.id,
                    method=method.upper(),
                    path=str(raw_path),
                    inputs={
                        "openapi": OpenApiInput(
                            document=doc, operation=operation, base_pointer=base_pointer
                        )
                    },
                )
            )

            filters = [p.name for p in params if p.location == "query"]
            out.append(
                EndpointDefinition(
                    id=endpoint_id,
                    api_id=spec.id,
                    source=SourceRef(
                        kind="openapi",
                        artifact_id=artifact.id if artifact else None,
                        uri=artifact.uri if artifact else None,
                        pointer=base_pointer,
                        importer=IMPORTER,
                    ),
                    operation=Operation(
                        method=method.upper(),
                        path=str(raw_path),
                        server=server,
                        operation_id=str(operation.get("operationId") or UNKNOWN),
                        summary=operation.get("summary"),
                        description=operation.get("description"),
                        tags=[str(t) for t in operation.get("tags") or []],
                        deprecated=bool(operation["deprecated"])
                        if "deprecated" in operation
                        else UNKNOWN,
                    ),
                    parameters=tuple(params),
                    body=_request_body(doc, operation, base_pointer),
                    responses=tuple(responses),
                    declared=Declared(
                        pagination=style,
                        pagination_params=page_params,
                        ordering=_declared_ordering(params, base_pointer),
                        filters=(
                            Interpreted(
                                value=sorted(filters),
                                basis="spec",
                                note="every declared query parameter; filtering effect untested",
                                pointer=f"{base_pointer}/parameters",
                            )
                            if filters
                            else Interpreted.absent("no query parameters are declared")
                        ),
                        date_params=_declared_dates(params, base_pointer),
                        authentication=_declared_auth(doc, operation, base_pointer),
                        error_statuses=(
                            Interpreted(
                                value=[r.status for r in responses if not r.status.startswith("2")],
                                basis="spec",
                                note="statuses the specification documents",
                                pointer=f"{base_pointer}/responses",
                            )
                            if any(not r.status.startswith("2") for r in responses)
                            else Interpreted.absent("no error responses are documented")
                        ),
                        response_shape=_declared_shape(responses),
                    ),
                    security=security,
                )
            )
    return out


def import_openapi(
    *,
    root: Path,
    spec: ApiSpec,
    only_paths: list[str] | None = None,
    artifact_id: str | None = None,
    server: str | None = None,
) -> ImportReport:
    """Write ``corpus/<api>/endpoints/*.yaml`` from an acquired specification.

    ``server`` overrides the root every operation is given; see
    :func:`build_definitions`.
    """
    report = ImportReport(api_id=spec.id)
    store = KnowledgeStore(root, spec.id)

    if artifact_id:
        one = store.artifacts.get(artifact_id)
        artifacts = [one] if one else []
    else:
        artifacts = _spec_artifacts(store)
    if not artifacts:
        raise FileNotFoundError(
            f"{spec.id}: no acquired OpenAPI artifact. Run 'lab acquire {spec.id}' first — the "
            f"bench never re-downloads a source that acquisition is responsible for."
        )

    definitions: list[EndpointDefinition] = []
    used_ids: dict[str, str] = {}
    for artifact in artifacts:
        if not artifact.verify(root):
            raise ValueError(
                f"{spec.id}: artifact {artifact.id} no longer matches its recorded sha256. "
                f"Definitions built from it would not be traceable."
            )
        report.artifact_ids.append(artifact.id)
        try:
            doc = OpenAPIDocument.parse(artifact.read(root))
        except Exception as exc:
            report.skipped.append(f"{artifact.id} ({artifact.uri}) did not parse: {exc}")
            continue
        found = build_definitions(
            doc=doc,
            spec=spec,
            artifact=artifact,
            only_paths=only_paths,
            used_ids=used_ids,
            server=server,
        )
        if not found:
            report.skipped.append(
                f"{artifact.id} ({artifact.uri}) declares no operations under 'paths'"
            )
        definitions.extend(found)

    if not definitions:
        return report

    target = root / "corpus" / spec.id / ENDPOINTS_DIRNAME
    target.mkdir(parents=True, exist_ok=True)

    for definition in definitions:
        path = target / f"{definition.id}.yaml"
        if path.exists():
            try:
                existing = load_endpoint(path, spec.id)
            except Exception:  # a hand-broken file should not lose its edits
                report.skipped.append(f"{definition.id}: existing file did not parse; left alone")
                continue
            # Operator input survives a re-import. `runtime` is what to send;
            # `constraints` and `dependencies` are what an engineer or an
            # observed rejection taught us, and no specification can regenerate
            # either -- losing them on re-read would discard exactly the
            # knowledge that cost a request to obtain.
            carried: dict[str, object] = {}
            if existing.runtime != EndpointRuntime():
                carried["runtime"] = existing.runtime
            if existing.constraints:
                carried["constraints"] = existing.constraints
            if existing.dependencies:
                carried["dependencies"] = existing.dependencies

            # `security` merges per record, which nothing else here does.
            # Constraints are preserved wholesale because no specification can
            # regenerate any of them; security is the other way round for the
            # documentary ones and the same for the rest. Keeping everything
            # would mean a fix to this importer never reaching existing files;
            # keeping nothing would discard an operator's assertion and an
            # observation that cost a request to obtain.
            kept = tuple(
                s for s in existing.security if s.basis not in ("spec", "documented")
            )
            if kept:
                carried["security"] = (*definition.security, *kept)
            if carried:
                definition = definition.model_copy(update=carried)
                report.preserved_runtime.append(definition.id)

        text = dump_endpoint(definition)
        if path.exists() and path.read_text("utf-8") == text:
            report.unchanged.append(definition.id)
            continue
        path.write_text(text, encoding="utf-8")
        report.written.append(definition.id)

    return report


# ---------------------------------------------------------------------------
# Manual definitions
# ---------------------------------------------------------------------------


MANUAL_TEMPLATE = """\
# Hand-written endpoint definition.
#
# Use this when there is no machine-readable specification. Fill in only what a
# source actually states; leave everything else as `unknown`. An `unknown` is a
# research question. A wrong guess here is a wrong answer everywhere downstream.
id: {endpoint_id}
source:
  kind: manual
  uri: {uri}
  pointer: null
operation:
  method: {method}
  path: {path}
  server: {server}
  operation_id: unknown
parameters: []
body: unknown
responses: []
declared:
  pagination: unknown
  pagination_params: unknown
  ordering: unknown
  filters: unknown
  date_params: unknown
  authentication: unknown
  error_statuses: unknown
  response_shape: unknown
runtime:
  enabled: true
  parameters: {{}}
  accept: application/json
"""


def scaffold_manual(
    *, root: Path, api_id: str, method: str, path: str, server: str, uri: str | None = None
) -> Path:
    """Write a blank definition for an API with no structured specification."""
    endpoint_id = slugify(method, path)
    target = root / "corpus" / api_id / ENDPOINTS_DIRNAME
    target.mkdir(parents=True, exist_ok=True)
    file_path = target / f"{endpoint_id}.yaml"
    if file_path.exists():
        raise FileExistsError(f"{file_path} already exists")
    file_path.write_text(
        MANUAL_TEMPLATE.format(
            endpoint_id=endpoint_id,
            method=method.upper(),
            path=path,
            server=server,
            uri=uri or "null",
        ),
        encoding="utf-8",
    )
    return file_path


