"""Normalised record paths.

A claim about ``updated_at`` derived from OpenAPI and a claim about
``updated_at`` derived from a live response must land on the *same* subject, or
the two sources can never be compared and Discovery 01 section 50 Experiment 1
is unrunnable.

That requires one path notation that both a schema walker and a response walker
can produce:

    $                     the record root
    $.name                an object key
    $.results[]           an array, collapsed -- element index is not identity
    $.results[].name      a key inside array elements

Array indices are deliberately collapsed to ``[]``. ``results[0].name`` and
``results[7].name`` are the same field; treating them as distinct subjects
would make every claim about a list field unmergeable across pages.
"""

from __future__ import annotations

ROOT = "$"


def child(path: str, key: str) -> str:
    """Path of object key ``key`` within ``path``."""
    return f"{path}.{key}"


def element(path: str) -> str:
    """Path of the elements of the array at ``path``."""
    return f"{path}[]"


def segments(path: str) -> list[str]:
    """Split a normalised path into its key segments, dropping ``[]`` markers.

    ``$.results[].name`` -> ``["results", "name"]``
    """
    if not path.startswith(ROOT):
        raise ValueError(f"not a normalised record path: {path!r}")
    body = path[len(ROOT) :]
    out: list[str] = []
    for raw in body.split("."):
        if not raw:
            continue
        out.append(raw.replace("[]", ""))
    return [s for s in out if s]


def leaf(path: str) -> str:
    """Final key of a path, or ``""`` for the root."""
    segs = segments(path)
    return segs[-1] if segs else ""


def is_inside_array(path: str) -> bool:
    """Whether the path addresses something within a collapsed array."""
    return "[]" in path
