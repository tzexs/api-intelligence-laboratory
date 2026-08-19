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

from typing import Any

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


def resolve(document: Any, path: str) -> list[Any]:
    """Every value a normalised path addresses, in document order.

    The inverse of the walkers that produce these paths, and it lives here for
    the same reason they share the notation: a path written by the schema
    walker, a path written by the response walker and a path a person confirmed
    in an ingestion plan all have to mean the same thing, and one function is
    how that stays true.

    ``[]`` fans out. ``$.data[]`` on ``{"data": [1, 2]}`` is ``[1, 2]``, not
    ``[[1, 2]]`` -- which is what makes it the right shape for "the records this
    plan moves". A path that addresses nothing returns ``[]``; that is an empty
    result, not an error, because a collection present and empty is a fact the
    laboratory has been careful about since Findings 0003.
    """
    if not path.startswith(ROOT):
        raise ValueError(f"not a normalised record path: {path!r}")

    steps: list[str] = []
    token, rest, index = "", path[len(ROOT) :], 0
    while index < len(rest):
        if rest[index] == ".":
            if token:
                steps.append(token)
            token, index = "", index + 1
        elif rest.startswith("[]", index):
            if token:
                steps.append(token)
            token, index = "", index + 2
            steps.append("[]")
        else:
            token, index = token + rest[index], index + 1
    if token:
        steps.append(token)

    current: list[Any] = [document]
    for step in steps:
        following: list[Any] = []
        for value in current:
            if step == "[]":
                if isinstance(value, list):
                    following.extend(value)
            elif isinstance(value, dict) and step in value:
                following.append(value[step])
        current = following
    return current


def records_at(document: Any, path: str) -> list[Any]:
    """The records a candidate path names, whether or not it ends in ``[]``.

    A person confirming a dataset writes ``$.data``, meaning "the rows in
    there", not ``$.data[]``. Both are accepted and mean the same thing, because
    making somebody remember which one the field wanted would be a trap rather
    than a distinction.

    A path resolving to a single object yields one record. That is a real
    shape -- a single-resource endpoint returns one row -- and reporting it as
    none would be the Open-Meteo mistake of Findings 0003 §2.2 again.
    """
    out: list[Any] = []
    for value in resolve(document, path):
        if isinstance(value, list):
            out.extend(value)
        else:
            out.append(value)
    return out
