"""Endpoint definitions to YAML, deterministically.

Written by hand rather than via ``model_dump`` for two reasons that matter more
than the code it costs.

**Key order is meaningful.** These files are read by people. ``operation``
before ``parameters`` before ``responses`` before ``declared`` before
``runtime`` is the order an engineer needs when deciding what to send; an
alphabetical dump would bury the method under ``body``.

**Empty is not the same as unknown.** ``model_dump`` would render both as
something falsy. Here, a field no source specified is emitted as the literal
``unknown``, and a field a source specified as empty is emitted as ``[]``.

The output is stable, so re-importing an unchanged specification produces a
byte-identical file and ``git diff`` shows only what actually moved.
"""

from __future__ import annotations

from typing import Any

import yaml

from lab.bench.model import (
    UNKNOWN,
    Declared,
    EndpointDefinition,
    EndpointRuntime,
    Interpreted,
    Parameter,
    RequestBody,
    ResponseSpec,
    is_unknown,
)

#: Longest description kept in a definition file. Full prose stays in the
#: acquired artifact, which the ``pointer`` addresses; the copy here exists to
#: be read at a glance, and Elexon has descriptions thousands of characters long.
MAX_DESCRIPTION = 400


def _trim(text: str | None) -> str | None:
    if text is None:
        return None
    flat = " ".join(str(text).split())
    if not flat:
        return None
    return flat if len(flat) <= MAX_DESCRIPTION else flat[: MAX_DESCRIPTION - 1] + "…"


def _interpreted_to_dict(value: Interpreted) -> Any:
    if not value.known and value.note is None:
        return UNKNOWN
    out: dict[str, Any] = {"value": value.value, "basis": value.basis}
    if value.note:
        out["note"] = _trim(value.note)
    if value.pointer:
        out["pointer"] = value.pointer
    return out


def _parameter_to_dict(param: Parameter) -> dict[str, Any]:
    out: dict[str, Any] = {
        "name": param.name,
        "in": param.location,
        "required": param.required,
        "type": param.type,
    }
    for key in ("format", "enum", "default", "example", "style", "explode"):
        value = getattr(param, key)
        if not is_unknown(value):
            out[key] = value
    if param.description:
        out["description"] = _trim(param.description)
    if param.pointer:
        out["pointer"] = param.pointer
    return out


def _response_to_dict(response: ResponseSpec) -> dict[str, Any]:
    out: dict[str, Any] = {"status": response.status}
    if response.description:
        out["description"] = _trim(response.description)
    out["media_types"] = list(response.media_types)
    if response.schema_pointer:
        out["schema_pointer"] = response.schema_pointer
    if response.schema_paths:
        out["schema_paths"] = list(response.schema_paths)
    if not is_unknown(response.example):
        out["example"] = response.example
    return out


def _body_to_dict(body: RequestBody | str) -> Any:
    if is_unknown(body) or isinstance(body, str):
        return UNKNOWN
    out: dict[str, Any] = {
        "required": body.required,
        "media_types": list(body.media_types),
    }
    if body.schema_pointer:
        out["schema_pointer"] = body.schema_pointer
    if not is_unknown(body.example):
        out["example"] = body.example
    return out


def _runtime_to_dict(runtime: EndpointRuntime) -> dict[str, Any]:
    out: dict[str, Any] = {
        "enabled": runtime.enabled,
        "parameters": dict(runtime.parameters),
    }
    if runtime.headers:
        out["headers"] = dict(runtime.headers)
    if runtime.body is not None:
        out["body"] = runtime.body
    out["accept"] = runtime.accept
    if runtime.experiments:
        out["experiments"] = dict(runtime.experiments)
    if runtime.notes:
        # Collapsed to one line: a block scalar written by hand round-trips
        # through the dumper with a trailing blank, so an unchanged file would
        # otherwise report as changed on every import.
        out["notes"] = " ".join(runtime.notes.split())
    return out


def endpoint_to_dict(defn: EndpointDefinition) -> dict[str, Any]:
    operation: dict[str, Any] = {
        "method": defn.operation.method,
        "path": defn.operation.path,
        "server": defn.operation.server,
        "operation_id": defn.operation.operation_id,
    }
    if defn.operation.summary:
        operation["summary"] = _trim(defn.operation.summary)
    if defn.operation.description:
        operation["description"] = _trim(defn.operation.description)
    if defn.operation.tags:
        operation["tags"] = list(defn.operation.tags)
    if not is_unknown(defn.operation.deprecated):
        operation["deprecated"] = defn.operation.deprecated

    source: dict[str, Any] = {"kind": defn.source.kind}
    for key in ("artifact_id", "uri", "pointer", "importer"):
        value = getattr(defn.source, key)
        if value:
            source[key] = value

    return {
        "id": defn.id,
        "source": source,
        "operation": operation,
        "parameters": [_parameter_to_dict(p) for p in defn.parameters],
        "body": _body_to_dict(defn.body),
        "responses": [_response_to_dict(r) for r in defn.responses],
        "declared": {
            field: _interpreted_to_dict(getattr(defn.declared, field))
            for field in Declared.model_fields
        },
        "runtime": _runtime_to_dict(defn.runtime),
    }


HEADER = """\
# Generated endpoint definition. This file is CONFIGURATION FOR BUILDING A
# REQUEST, not a conclusion about the API.
#
#   `unknown`        no source specified this. Not a default, not `false`.
#   declared.*       what a DOCUMENT claims. Never what was observed.
#   runtime.*        yours to edit. Re-importing the spec preserves this block.
"""


def dump_endpoint(defn: EndpointDefinition) -> str:
    body = yaml.safe_dump(
        endpoint_to_dict(defn),
        sort_keys=False,
        allow_unicode=True,
        default_flow_style=False,
        width=100,
    )
    return HEADER + body
