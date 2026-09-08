"""Deterministic OpenAPI extraction.

Discovery 01 section 20: an OpenAPI document saying ``GET /customers`` exists is
a statement a parser can establish directly. No AI, no interpretation.

Everything this module emits is ``SPECIFIED`` evidence, except candidate
semantic roles, which are split by how they were obtained:

- a role asserted by the provider's own ``description`` prose -> ``DOCUMENTED``
- a role guessed from a field's *name* -> ``INFERRED``, authority 0

That split is the whole point. It is what lets the corpus later answer "how
often was the documentation right?" separately from "how often was our naming
heuristic right?" -- and the second question is the one that tells us what an
AI layer would actually be worth.

Note what is *not* emitted: ``operation.reachable``. A document cannot
establish that an endpoint responds. Only a request can.
"""

from __future__ import annotations

import json
from typing import Any

import yaml

from lab.core.claims import Subject
from lab.core.context import ValidityContext
from lab.core.evidence import EvidenceKind
from lab.core.paths import ROOT, child, element
from lab.core.predicates import FieldType, Predicate
from lab.extract.base import Emitter, ExtractionResult
from lab.extract.heuristics import (
    HEURISTICS_VERSION,
    pagination_from_description,
    pagination_from_params,
    role_from_description,
    role_from_name,
)

EXTRACTOR = "openapi"
EXTRACTOR_VERSION = "v0"

HTTP_METHODS = ("get", "put", "post", "delete", "options", "head", "patch", "trace")

#: Guard against $ref cycles, which are legal and common in real specs.
MAX_SCHEMA_DEPTH = 12


class OpenAPIDocument:
    """A parsed spec with local ``$ref`` resolution."""

    def __init__(self, raw: dict[str, Any]) -> None:
        self.raw = raw

    @staticmethod
    def parse(data: bytes) -> OpenAPIDocument:
        text = data.decode("utf-8")
        try:
            raw = json.loads(text)
        except json.JSONDecodeError:
            raw = yaml.safe_load(text)
        if not isinstance(raw, dict):
            raise ValueError("OpenAPI document did not parse to an object")
        return OpenAPIDocument(raw)

    @property
    def version(self) -> str | None:
        info = self.raw.get("info")
        return info.get("version") if isinstance(info, dict) else None

    @property
    def openapi_version(self) -> str:
        return str(self.raw.get("openapi") or self.raw.get("swagger") or "unknown")

    @property
    def servers(self) -> list[str]:
        out = []
        for server in self.raw.get("servers", []) or []:
            if isinstance(server, dict) and server.get("url"):
                out.append(str(server["url"]))
        if not out and self.raw.get("host"):  # Swagger 2.0
            schemes = self.raw.get("schemes") or ["https"]
            base = self.raw.get("basePath", "")
            out.append(f"{schemes[0]}://{self.raw['host']}{base}")
        return out

    def resolve(self, node: Any, depth: int = 0) -> Any:
        """Follow a local ``$ref``. Remote refs are reported, never fetched."""
        if not isinstance(node, dict) or "$ref" not in node or depth > MAX_SCHEMA_DEPTH:
            return node
        ref = node["$ref"]
        if not isinstance(ref, str) or not ref.startswith("#/"):
            return {"x-unresolved-ref": ref}
        target: Any = self.raw
        for part in ref[2:].split("/"):
            part = part.replace("~1", "/").replace("~0", "~")
            if isinstance(target, dict) and part in target:
                target = target[part]
            else:
                return {"x-unresolved-ref": ref}
        return self.resolve(target, depth + 1)


def _schema_type(schema: dict[str, Any]) -> FieldType:
    raw = schema.get("type")
    fmt = schema.get("format")
    types = [raw] if isinstance(raw, str) else list(raw or [])
    concrete = [t for t in types if t != "null"]
    primary = concrete[0] if concrete else None

    if primary == "string" and fmt in ("date-time", "date"):
        return FieldType.TIMESTAMP
    match primary:
        case "string":
            return FieldType.STRING
        case "integer":
            return FieldType.INTEGER
        case "number":
            return FieldType.NUMBER
        case "boolean":
            return FieldType.BOOLEAN
        case "object":
            return FieldType.OBJECT
        case "array":
            return FieldType.ARRAY
        case _:
            if "properties" in schema:
                return FieldType.OBJECT
            if "items" in schema:
                return FieldType.ARRAY
            return FieldType.UNKNOWN


def _is_nullable(schema: dict[str, Any]) -> bool | None:
    """``True``/``False`` when the spec says; ``None`` when it does not.

    Returning ``None`` rather than defaulting to ``False`` matters: mission
    section 18 lists "null vs absent" as an edge case, and a spec that is silent
    about nullability has told us nothing, not told us "not nullable".
    """
    if schema.get("nullable") is True:
        return True
    raw = schema.get("type")
    if isinstance(raw, list):
        return "null" in raw
    if "nullable" in schema:
        return bool(schema["nullable"])
    return None


def _merge_composites(doc: OpenAPIDocument, schema: dict[str, Any]) -> dict[str, Any]:
    """Flatten ``allOf`` so composed schemas contribute their properties.

    ``oneOf``/``anyOf`` are deliberately *not* merged: a field that exists in
    only one branch does not exist unconditionally, and pretending otherwise
    would manufacture claims the document does not support. The branches are
    reported as skipped instead.
    """
    if "allOf" not in schema:
        return schema
    merged: dict[str, Any] = {k: v for k, v in schema.items() if k != "allOf"}
    properties: dict[str, Any] = dict(merged.get("properties", {}))
    required: list[str] = list(merged.get("required", []))
    for part in schema.get("allOf", []):
        resolved = doc.resolve(part)
        if not isinstance(resolved, dict):
            continue
        resolved = _merge_composites(doc, resolved)
        properties.update(resolved.get("properties", {}) or {})
        required.extend(resolved.get("required", []) or [])
        for key in ("type", "format", "items", "nullable", "description"):
            if key not in merged and key in resolved:
                merged[key] = resolved[key]
    if properties:
        merged["properties"] = properties
    if required:
        merged["required"] = sorted(set(required))
    return merged


def _walk_schema(
    doc: OpenAPIDocument,
    schema: Any,
    path: str,
    pointer: str,
    out: list[tuple[str, str, dict[str, Any], bool]],
    depth: int = 0,
    required: bool = False,
    seen: frozenset[str] = frozenset(),
) -> None:
    """Collect ``(record_path, pointer, schema, required)`` for every field.

    ``seen`` carries the ``$ref`` targets already expanded on this branch, and
    stops a schema that contains itself. See ``lab.bench.importer._schema_paths``
    for why the depth cap is not enough on its own: a self-referential object
    costs a multiple per level, not an addition, and real documents have them.
    A repeated ref reports the field and stops, because everything below it is
    the shape already being described.
    """
    if depth > MAX_SCHEMA_DEPTH:
        return
    ref = schema.get("$ref") if isinstance(schema, dict) else None
    if isinstance(ref, str):
        if ref in seen:
            # The field is real and its type is known, so both are reported;
            # only the walk below it stops. Resolving one level and not
            # recursing is what makes that possible -- claiming the field
            # exists but has an unknown type would be a worse answer than the
            # document gives.
            repeated = doc.resolve(schema)
            if path != ROOT and isinstance(repeated, dict):
                out.append((path, pointer, repeated, required))
            return
        seen = seen | {ref}
    schema = doc.resolve(schema)
    if not isinstance(schema, dict):
        return
    schema = _merge_composites(doc, schema)

    if path != ROOT:
        out.append((path, pointer, schema, required))

    ftype = _schema_type(schema)
    if ftype is FieldType.ARRAY:
        items = schema.get("items")
        if items is not None:
            _walk_schema(
                doc, items, element(path), f"{pointer}/items", out, depth + 1,
                required, seen,
            )
        return

    properties = schema.get("properties")
    if isinstance(properties, dict):
        required_names = set(schema.get("required", []) or [])
        for name, sub in properties.items():
            escaped = str(name).replace("~", "~0").replace("/", "~1")
            _walk_schema(
                doc,
                sub,
                child(path, str(name)),
                f"{pointer}/properties/{escaped}",
                out,
                depth + 1,
                str(name) in required_names,
                seen,
            )


def _success_response_schema(
    doc: OpenAPIDocument, operation: dict[str, Any]
) -> tuple[Any, str] | None:
    responses = operation.get("responses")
    if not isinstance(responses, dict):
        return None
    for status in ("200", 200, "2XX", "201", "default"):
        response = responses.get(status)
        if response is None:
            continue
        response = doc.resolve(response)
        if not isinstance(response, dict):
            continue
        content = response.get("content")
        if isinstance(content, dict):
            for media_type in ("application/json", "application/vnd.github+json"):
                entry = content.get(media_type)
                if isinstance(entry, dict) and "schema" in entry:
                    esc = media_type.replace("~", "~0").replace("/", "~1")
                    return entry["schema"], (
                        f"#/paths/{{p}}/responses/{status}/content/{esc}/schema"
                    )
            for media_type, entry in content.items():
                if isinstance(entry, dict) and "schema" in entry:
                    esc = str(media_type).replace("~", "~0").replace("/", "~1")
                    return entry["schema"], (
                        f"#/paths/{{p}}/responses/{status}/content/{esc}/schema"
                    )
        if "schema" in response:  # Swagger 2.0
            return response["schema"], f"#/paths/{{p}}/responses/{status}/schema"
    return None


def extract(
    *,
    doc: OpenAPIDocument,
    api_id: str,
    artifact_id: str,
    context: ValidityContext,
    only_paths: list[str] | None = None,
) -> ExtractionResult:
    """Extract claims from an OpenAPI document.

    ``only_paths`` restricts extraction to the operations the corpus actually
    studies. Real specs are enormous -- GitHub's is roughly a thousand
    operations -- and extracting all of them would bury the handful under study
    in noise without adding evidence about anything we intend to test.
    """
    em = Emitter(
        api_id=api_id,
        context=context,
        extractor=EXTRACTOR,
        extractor_version=EXTRACTOR_VERSION,
        default_kind=EvidenceKind.SPECIFIED,
        artifact_id=artifact_id,
    )

    _extract_security_schemes(doc, em)

    paths = doc.raw.get("paths")
    if not isinstance(paths, dict):
        em.skip("document has no 'paths' object")
        return em.result

    for raw_path, path_item in paths.items():
        if only_paths is not None and raw_path not in only_paths:
            continue
        path_item = doc.resolve(path_item)
        if not isinstance(path_item, dict):
            continue
        shared_params = path_item.get("parameters", []) or []
        for method in HTTP_METHODS:
            operation = path_item.get(method)
            if not isinstance(operation, dict):
                continue
            _extract_operation(
                doc=doc,
                em=em,
                method=method.upper(),
                path=str(raw_path),
                operation=operation,
                shared_params=shared_params,
            )

    return em.result


def _extract_security_schemes(doc: OpenAPIDocument, em: Emitter) -> None:
    components = doc.raw.get("components") or {}
    schemes = components.get("securitySchemes") or doc.raw.get("securityDefinitions") or {}
    if not isinstance(schemes, dict):
        return
    subject = Subject.api(em.api_id)
    for name, scheme in schemes.items():
        scheme = doc.resolve(scheme)
        if not isinstance(scheme, dict):
            continue
        stype = str(scheme.get("type", "unknown"))
        pointer = f"#/components/securitySchemes/{name}"
        em.emit(
            subject=subject,
            predicate=Predicate.AUTH_SCHEME_REQUIRED,
            value=stype if stype != "http" else f"http/{scheme.get('scheme', 'unknown')}",
            pointer=pointer,
            note=f"security scheme {name!r} declared as {stype}",
        )
        location = scheme.get("in") or ("header" if stype in ("http", "oauth2") else None)
        if location:
            em.emit(
                subject=subject,
                predicate=Predicate.AUTH_CREDENTIAL_LOCATION,
                value=f"{location}:{scheme.get('name', 'Authorization')}",
                pointer=pointer,
                note=f"credential carried in {location}",
            )


def _extract_operation(
    *,
    doc: OpenAPIDocument,
    em: Emitter,
    method: str,
    path: str,
    operation: dict[str, Any],
    shared_params: list[Any],
) -> None:
    escaped_path = path.replace("~", "~0").replace("/", "~1")
    base_pointer = f"#/paths/{escaped_path}/{method.lower()}"
    op_subject = Subject.operation(method, path)

    em.emit(
        subject=op_subject,
        predicate=Predicate.OPERATION_EXISTS,
        value=True,
        pointer=base_pointer,
        note=operation.get("summary") or operation.get("operationId"),
    )

    # -- pagination, as far as a document can indicate it -------------------
    # Two distinct signals, kept distinct because they carry different weight:
    # what the provider's prose *asserts*, and what we *guess* from parameter
    # names. Conflating them would let a naming convention masquerade as
    # documentation. Neither can outrank an observation.
    collection_subject = Subject.collection(method, path)
    all_params = list(shared_params) + list(operation.get("parameters", []) or [])
    param_names = [
        str(doc.resolve(p).get("name", ""))
        for p in all_params
        if isinstance(doc.resolve(p), dict) and doc.resolve(p).get("in") == "query"
    ]

    prose_style = pagination_from_description(
        " ".join(str(operation.get(k) or "") for k in ("description", "summary"))
    )
    if prose_style is not None:
        em.emit(
            subject=collection_subject,
            predicate=Predicate.COLLECTION_PAGINATION_STYLE,
            value=prose_style,
            pointer=f"{base_pointer}/description",
            kind=EvidenceKind.DOCUMENTED,
            note=f"operation description asserts: {str(operation.get('description'))[:200]}",
        )

    param_style = pagination_from_params(param_names)
    if param_style is not None and param_style != prose_style:
        em.emit(
            subject=collection_subject,
            predicate=Predicate.COLLECTION_PAGINATION_STYLE,
            value=param_style,
            pointer=f"{base_pointer}/parameters",
            kind=EvidenceKind.INFERRED,
            note=(
                f"nominated by parameter-name heuristic {HEURISTICS_VERSION} from "
                f"{sorted(param_names)}; requires validation"
            ),
        )

    # -- parameters --------------------------------------------------------
    for index, param in enumerate(all_params):
        param = doc.resolve(param)
        if not isinstance(param, dict):
            continue
        name = str(param.get("name", ""))
        if not name:
            continue
        param_subject = Subject.parameter(method, path, name)
        pointer = f"{base_pointer}/parameters/{index}"
        # A declared query parameter is evidence that filtering is *offered*.
        # Confidence for FILTER_SUPPORTED ranks SPECIFIED at authority 2, so
        # this can never satisfy gate IN-4 on its own -- an experiment must
        # show the parameter changes the result set.
        if param.get("in") == "query":
            em.emit(
                subject=param_subject,
                predicate=Predicate.FILTER_SUPPORTED,
                value=True,
                pointer=pointer,
                note=f"query parameter {name!r} is declared: {param.get('description') or ''}"[
                    :300
                ],
            )
        schema = doc.resolve(param.get("schema") or {})
        if isinstance(schema, dict) and "maximum" in schema and name.lower() in (
            "per_page",
            "limit",
            "page_size",
            "pagesize",
            "count",
        ):
            em.emit(
                subject=collection_subject,
                predicate=Predicate.COLLECTION_MAX_PAGE_SIZE,
                value=schema["maximum"],
                pointer=f"{pointer}/schema/maximum",
                note=f"declared maximum for {name!r}",
            )

    # -- response schema ---------------------------------------------------
    found = _success_response_schema(doc, operation)
    if found is None:
        em.skip(f"{method} {path}: no JSON success response schema")
        return
    schema, pointer_template = found
    response_pointer = pointer_template.replace("{p}", f"{escaped_path}/{method.lower()}")

    fields: list[tuple[str, str, dict[str, Any], bool]] = []
    _walk_schema(doc, schema, ROOT, response_pointer, fields)

    if any(key in doc.resolve(schema) for key in ("oneOf", "anyOf")):
        em.skip(
            f"{method} {path}: response uses oneOf/anyOf; conditional branches not "
            f"flattened, so fields present in only one branch are not claimed"
        )

    for record_path, pointer, field_schema, required in fields:
        field_subject = Subject.field(method, path, record_path)
        name = record_path.rsplit(".", 1)[-1].replace("[]", "")

        em.emit(
            subject=field_subject,
            predicate=Predicate.FIELD_EXISTS,
            value=True,
            pointer=pointer,
            note=f"declared in response schema; required={required}",
        )
        em.emit(
            subject=field_subject,
            predicate=Predicate.FIELD_TYPE,
            value=_schema_type(field_schema),
            pointer=pointer,
            note=f"type={field_schema.get('type')} format={field_schema.get('format')}",
        )
        nullable = _is_nullable(field_schema)
        if nullable is not None:
            em.emit(
                subject=field_subject,
                predicate=Predicate.FIELD_NULLABLE,
                value=nullable,
                pointer=pointer,
                note="declared nullability",
            )

        description = field_schema.get("description")
        documented_role = role_from_description(description)
        if documented_role is not None:
            # The provider's own prose asserts a meaning. Real authority.
            em.emit(
                subject=field_subject,
                predicate=Predicate.FIELD_SEMANTIC_ROLE,
                value=documented_role,
                pointer=pointer,
                kind=EvidenceKind.DOCUMENTED,
                note=f"description asserts role: {str(description)[:200]}",
            )

        guessed_role = role_from_name(name)
        if guessed_role is not None and guessed_role != documented_role:
            # A guess from a name, recorded as a guess. Authority 0.
            em.emit(
                subject=field_subject,
                predicate=Predicate.FIELD_SEMANTIC_ROLE,
                value=guessed_role,
                pointer=pointer,
                kind=EvidenceKind.INFERRED,
                note=(
                    f"nominated by naming heuristic {HEURISTICS_VERSION} from field name "
                    f"{name!r}; requires validation"
                ),
            )
