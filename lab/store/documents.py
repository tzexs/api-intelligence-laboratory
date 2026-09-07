"""Reading a listing's OpenAPI document into rows: the importer's own reading.

Proposal 0012 §3: what a preparation pass reads out of a provider's document
is rows in the database, not files in a pull request -- and a row should be
the file the importer would have written, so that building the API later is a
matter of writing the rows out, not of reading the document a second way.
There is one reader of documents in this repository,
:func:`lab.bench.importer.build_definitions`, and this module runs it against
a transient spec: an id derived from the listing's key, the first server the
document declares. Nothing is written by this module; :mod:`lab.store.registry`
records what it returns.

A document that declares no server leaves every operation's ``server`` as
``unknown``. The transient spec needs *some* base URL to exist, and the one it
is given is a sentinel that never reaches a row: it is replaced before the
definition is returned. The alternative -- a plausible-looking URL derived from
the documentation page -- is the guess this repository is built to refuse.
"""

from __future__ import annotations

import hashlib
from typing import Any
from urllib.parse import urlsplit

from lab.bench.importer import build_definitions
from lab.bench.model import UNKNOWN, EndpointDefinition
from lab.bench.serialize import endpoint_to_dict
from lab.discover.analysis import analyse, api_slug
from lab.extract.openapi import OpenAPIDocument

#: A base URL for the transient spec when the document declares no server. It
#: is never recorded: every definition built under it has its server replaced
#: by ``unknown`` before it leaves this module.
_NO_SERVER = "https://no-server.declared.invalid"


def _plain(value: Any) -> Any:
    """JSON-safe: the serializer's dicts carry tuples and enums in places."""
    if isinstance(value, dict):
        return {str(k): _plain(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_plain(v) for v in value]
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value
    return str(value)


def _with_unknown_server(definition: EndpointDefinition) -> EndpointDefinition:
    operation = definition.operation.model_copy(update={"server": UNKNOWN})
    return definition.model_copy(update={"operation": operation})


def _pagination(raw: dict[str, Any]) -> tuple[str | None, str | None]:
    """The declared pagination style and its basis, off the serialized definition."""
    declared = raw.get("declared") or {}
    pagination = declared.get("pagination")
    if isinstance(pagination, dict):
        value = pagination.get("value")
        basis = pagination.get("basis")
        if value in (None, UNKNOWN, "unknown"):
            return None, None
        return str(value), (str(basis) if basis else None)
    if isinstance(pagination, str) and pagination not in (UNKNOWN, "unknown"):
        return pagination, None
    return None, None


def _response_formats(raw: dict[str, Any]) -> list[str]:
    out: list[str] = []
    for response in raw.get("responses") or []:
        if not isinstance(response, dict):
            continue
        for key in ("media_type", "content_type", "format"):
            value = response.get(key)
            if isinstance(value, str) and value and value not in out:
                out.append(value)
        for media in response.get("media_types") or []:
            if isinstance(media, str) and media not in out:
                out.append(media)
    return out


def operation_row(definition: EndpointDefinition) -> dict[str, Any]:
    """One operation as the `store_operation` table holds it."""
    raw = _plain(endpoint_to_dict(definition))
    style, basis = _pagination(raw)
    deprecated = definition.operation.deprecated
    return {
        "operation_key": definition.id,
        "method": definition.operation.method,
        "path": definition.operation.path,
        "summary": definition.operation.summary or None,
        "tags": list(definition.operation.tags) or None,
        "deprecated": None if deprecated in (UNKNOWN, "unknown") else bool(deprecated),
        "parameter_count": len(definition.parameters),
        "pagination_style": style,
        "pagination_basis": basis,
        "response_formats": _response_formats(raw) or None,
        "definition": raw,
    }


def read_document(
    doc: OpenAPIDocument, *, key: str, uri: str | None, data: bytes, media_type: str,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """``(document facts, operation rows)`` for one listing's document.

    ``uri`` is where the bytes came from; a bundled name is not a URL and is
    not handed to the analysis as one, so relative servers are not resolved
    against it.
    """
    from lab.acquire.registry import ApiSpec  # noqa: PLC0415
    from lab.store.bundled import is_bundled  # noqa: PLC0415

    analysis = analyse(doc, spec_url=None if (uri is None or is_bundled(uri)) else uri)
    servers = list(analysis.servers)
    server = servers[0] if servers else None
    api_id = api_slug(key.replace("-", " "))
    host = urlsplit(server).hostname if server else None
    spec = ApiSpec(
        id=api_id, provider=analysis.title or "unknown", name=analysis.title or key,
        tier="A", base_url=server or _NO_SERVER,
        allowed_hosts=(host,) if host else (),
    )
    definitions = build_definitions(
        doc=doc, spec=spec, artifact=None, server=server or _NO_SERVER,
    )
    rows = [
        operation_row(_with_unknown_server(d) if server is None else d) for d in definitions
    ]
    facts = {
        "uri": uri,
        "media_type": media_type,
        "sha256": hashlib.sha256(data).hexdigest(),
        "byte_length": len(data),
        "title": analysis.title,
        "openapi_version": analysis.openapi_version,
        "api_version": analysis.api_version,
        "servers": servers,
        "operation_count": len(rows),
    }
    return facts, rows


__all__ = ["operation_row", "read_document"]
