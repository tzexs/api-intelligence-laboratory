"""How an API is called, derived from its endpoints.

Protocol, pagination and response format, counted across an API's operations.
It lives here rather than in the workbench because three things now ask the same
question and must get the same answer: the API list, the settings screen, and
the database sync that records what kinds of APIs people integrate. A second
derivation would eventually disagree with the first, and the disagreement would
be invisible — two screens, two numbers, no error.

Nothing here is stored on the corpus entry. It is computed from the endpoint
definitions every time, because it *is* the endpoint definitions: caching it in
``api.yaml`` would create a value that goes stale the moment somebody adds an
operation by hand.
"""

from __future__ import annotations

import re
from typing import Any

from lab.bench.model import EndpointDefinition, is_unknown

#: An endpoint described by hand records ``protocol=<x>`` in its runtime notes.
#: What a person stated outranks anything inferred from a method and a header --
#: the same precedence the rest of the laboratory gives `operator` over
#: `heuristic`.
_PROTOCOL_NOTE = re.compile(r"protocol=([a-z_]+)")


def protocol_of(endpoint: EndpointDefinition) -> str:
    """``soap`` · ``rest_json`` · ``rest_get`` · the method, lowercased.

    Never ``unknown``: every endpoint has a method and a path, so how it is
    called is something the corpus does know. That is why this is a derivation
    rather than an ``Interpreted`` — there is no absence to represent.
    """
    runtime = endpoint.runtime
    if (note := runtime.notes) and (found := _PROTOCOL_NOTE.search(note)):
        return found.group(1)
    if any(name.lower() == "soapaction" for name in runtime.headers):
        return "soap"
    method = (endpoint.operation.method or "").upper()
    if method == "GET":
        return "rest_get"
    if method in {"POST", "PUT", "PATCH"}:
        return "rest_json"
    return method.lower() or "unknown"


def format_label(media: str) -> str:
    """``application/soap+xml`` → ``xml``. The family, not the media type."""
    lowered = (media or "").lower()
    for token in ("json", "xml", "csv", "html", "text"):
        if token in lowered:
            return token
    return lowered.split(";", 1)[0] or "unknown"


def response_formats(endpoint: EndpointDefinition) -> list[str]:
    """What this endpoint can answer in, by family. Falls back to its Accept."""
    media = [m for response in endpoint.responses for m in response.media_types]
    if media:
        return sorted({format_label(m) for m in media})
    return [format_label(endpoint.runtime.accept)]


def pagination_of(endpoint: EndpointDefinition) -> tuple[str, str | None]:
    """``(style, basis)``, where ``unknown`` is a style and not a missing value.

    An endpoint whose definition declares no pagination is not an endpoint
    without pagination. The basis travels with it so a guess from a parameter
    name and a statement in a document never look alike.
    """
    declared = endpoint.declared.pagination
    if is_unknown(declared.value):
        return "unknown", None
    return str(declared.value), declared.basis


def api_shape(api: Any) -> dict[str, Any]:
    """Counts per shape, most common first.

    Counts rather than a single winning value, because an API is routinely more
    than one shape: Elexon serves JSON and XML from the same operations, and a
    provider that speaks SOAP for two operations and REST for six is a fact a
    single label would hide.
    """
    protocols: dict[str, int] = {}
    pagination: dict[str, int] = {}
    formats: dict[str, int] = {}

    for endpoint in api.endpoints:
        protocol = protocol_of(endpoint)
        protocols[protocol] = protocols.get(protocol, 0) + 1

        style, _ = pagination_of(endpoint)
        pagination[style] = pagination.get(style, 0) + 1

        for label in response_formats(endpoint):
            formats[label] = formats.get(label, 0) + 1

    def ranked(counts: dict[str, int]) -> list[dict[str, Any]]:
        # Most common first, then alphabetically, so a redraw of an unchanged
        # corpus cannot reorder the row.
        return [
            {"name": name, "count": count}
            for name, count in sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))
        ]

    return {
        "protocols": ranked(protocols),
        "pagination": ranked(pagination),
        "response_formats": ranked(formats),
    }


__all__ = [
    "api_shape",
    "format_label",
    "pagination_of",
    "protocol_of",
    "response_formats",
]
