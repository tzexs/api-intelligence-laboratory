"""Searching and filtering listings. One implementation, both libraries.

The Store and a person's own library are two readings of one set of rows, and
they are searched the same way -- so the query grammar, the filters and the
facets live here, once, as pure functions over plain dictionaries. The routes
hand in rows and query parameters; the interface hands in what somebody typed.

The grammar is deliberately small::

    weather                       a word: matched against the text fields
    "open data"                   a phrase
    region:Europe                 a field, exact after folding accents and case
    category:"Weather / Meteorology"
    in_use:yes  held:no           the two yes/no fields My Library exists for
    -word                         excluded

Fields and words are ANDed; several values of one field are ORed
(``region:Brazil region:Europe``). Query parameters arrive as the same filter
names and are ANDed with whatever the query string said, so a select in the
interface and a typed token cannot disagree about what they mean.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from typing import Any

from lab.store.catalog import fold

#: Fields a word is matched against. Identity and description, never state.
TEXT_FIELDS: tuple[str, ...] = (
    "name", "key", "provider", "region", "category", "url", "documentation_url",
    "api_id", "suggested_project", "difficulty", "notes",
)

#: Fields a ``name:value`` token or a query parameter may name, and the row key
#: each one reads. Closed: an unknown field is refused rather than silently
#: matching nothing, because ``regoin:Europe`` returning an empty Store would
#: read as "the Store has no European APIs".
FILTER_FIELDS: dict[str, str] = {
    # What a listing is on the shelf: ready | documented | described | declined.
    "state": "state",
    "region": "region",
    "category": "category",
    "kind": "kind",
    # `auth_mode`, not `auth`: a corpus row already carries `auth` as the
    # credential view four other screens read, and the filter wants the mode.
    "auth": "auth_mode",
    "protocol": "protocol",
    "difficulty": "difficulty",
    "pricing": "pricing",
    "format": "formats",
    "in_use": "in_use",
    "held": "held",
    "project": "in_use",
    "standing": "standing",
    "api": "api_id",
    # The review queue's two: whether a document was found, and on what basis
    # the cells were filled.
    "preparation": "preparation",
    "basis": "basis",
}

#: What the facet panel counts, in the order it is drawn.
FACET_FIELDS: tuple[str, ...] = (
    "state", "kind", "region", "category", "auth", "protocol", "difficulty", "in_use", "held",
    "standing", "preparation", "basis",
)

#: How rows may be ordered. Each names the row key and whether ``None`` sorts last.
SORT_KEYS: dict[str, str] = {
    "name": "name",
    "operations": "operation_count",
    "region": "region",
    "category": "category",
    "difficulty": "difficulty_level",
    "endpoints": "endpoint_count",
    "added": "held_at",
    "kind": "kind",
}

_TOKEN = re.compile(
    r"""(?P<neg>-)?(?:(?P<field>[a-z_]+):)?(?:"(?P<quoted>[^"]*)"|(?P<word>\S+))""",
    re.IGNORECASE,
)

#: Values that mean yes or no in a yes/no field, after folding.
_YES = frozenset({"yes", "true", "1", "y"})
_NO = frozenset({"no", "false", "0", "n", "none"})


class SearchError(ValueError):
    """A query or a filter that cannot mean anything, said readably."""


@dataclass(frozen=True)
class Query:
    """What somebody asked for, parsed. Empty means everything."""

    words: tuple[str, ...] = ()
    excluded: tuple[str, ...] = ()
    fields: dict[str, tuple[str, ...]] = field(default_factory=dict)
    raw: str = ""

    @property
    def empty(self) -> bool:
        return not (self.words or self.excluded or self.fields)


def parse(text: str | None, filters: Mapping[str, str | None] | None = None) -> Query:
    """The query string and the query parameters, as one :class:`Query`.

    Parameters are ANDed with the string: ``?region=Europe`` and a typed
    ``region:Brazil`` together match nothing, which is the truthful answer to
    asking for two regions at once through two different controls.
    """
    words: list[str] = []
    excluded: list[str] = []
    fields: dict[str, list[str]] = {}

    for match in _TOKEN.finditer(text or ""):
        value = match.group("quoted") if match.group("quoted") is not None else match.group("word")
        value = (value or "").strip()
        name = (match.group("field") or "").lower()
        if name:
            if name not in FILTER_FIELDS:
                raise SearchError(
                    f"{name!r} is not something a listing can be filtered by. "
                    f"Fields: {', '.join(sorted(FILTER_FIELDS))}."
                )
            if value:
                fields.setdefault(name, []).append(value)
            continue
        if not value:
            continue
        if match.group("neg"):
            excluded.append(fold(value))
        else:
            words.append(fold(value))

    for name, value in (filters or {}).items():
        if value is None or not str(value).strip():
            continue
        if name not in FILTER_FIELDS:
            raise SearchError(
                f"{name!r} is not something a listing can be filtered by. "
                f"Fields: {', '.join(sorted(FILTER_FIELDS))}."
            )
        for part in str(value).split(","):
            if part.strip():
                fields.setdefault(name, []).append(part.strip())

    return Query(
        words=tuple(words), excluded=tuple(excluded),
        fields={k: tuple(v) for k, v in fields.items()}, raw=text or "",
    )


def _text_of(row: Mapping[str, Any]) -> str:
    parts = [str(row.get(name) or "") for name in TEXT_FIELDS]
    used = row.get("in_use") or []
    parts.extend(str(p) for p in used)
    return fold(" ".join(parts))


def _value_matches(row: Mapping[str, Any], field_name: str, wanted: str) -> bool:
    key = FILTER_FIELDS[field_name]
    have = row.get(key)
    folded = fold(wanted)

    if field_name in {"in_use", "held"} and folded in _YES | _NO:
        truth = bool(have) if field_name == "in_use" else bool(row.get("held"))
        return truth if folded in _YES else not truth
    if field_name == "project":
        return folded in {fold(p) for p in (have or [])}
    if have is None:
        return folded in {"unknown", "none", "null", "?"}
    if isinstance(have, bool):
        return folded in (_YES if have else _NO)
    if isinstance(have, (list, tuple)):
        return folded in {fold(v) for v in have}
    text = fold(have)
    if field_name in {"difficulty"} and folded.isdigit():
        level = row.get("difficulty_level")
        return level is not None and str(level) == folded
    return text == folded or text.startswith(folded + " ")


def matches(row: Mapping[str, Any], query: Query) -> bool:
    """Whether one row answers the query. Every word, every field, no exclusion."""
    if query.empty:
        return True
    haystack = _text_of(row) if (query.words or query.excluded) else ""
    if any(word not in haystack for word in query.words):
        return False
    if any(word in haystack for word in query.excluded):
        return False
    for name, values in query.fields.items():
        if not any(_value_matches(row, name, v) for v in values):
            return False
    return True


def facets(rows: Iterable[Mapping[str, Any]], names: Iterable[str] = FACET_FIELDS):
    """``{field: [{value, count}, ...]}``, most common first, over the rows given.

    ``None`` is counted as ``unknown`` rather than dropped: the number of listings
    whose authentication nobody has established is a fact the panel should show,
    and hiding it would make the known values look like the whole set.
    """
    counts: dict[str, dict[str, int]] = {name: {} for name in names}
    for row in rows:
        for name in names:
            key = FILTER_FIELDS.get(name, name)
            value = row.get(key)
            if name in {"in_use", "held"}:
                labels = ["yes" if value else "no"]
            elif isinstance(value, (list, tuple)):
                labels = [str(v) for v in value] or ["unknown"]
            elif value is None or value == "":
                labels = ["unknown"]
            else:
                labels = [str(value)]
            bucket = counts[name]
            for label in labels:
                bucket[label] = bucket.get(label, 0) + 1
    return {
        name: [
            {"value": value, "count": count}
            for value, count in sorted(bucket.items(), key=lambda kv: (-kv[1], fold(kv[0])))
        ]
        for name, bucket in counts.items()
    }


def sort_rows(rows: list[dict[str, Any]], sort: str | None) -> list[dict[str, Any]]:
    """Ordered by one of :data:`SORT_KEYS`; ``-name`` reverses. Unknown last, always."""
    if not sort:
        sort = "name"
    reverse = sort.startswith("-")
    name = sort.lstrip("-")
    if name not in SORT_KEYS:
        raise SearchError(
            f"{name!r} is not an order listings can be put in. "
            f"One of: {', '.join(sorted(SORT_KEYS))}."
        )
    key = SORT_KEYS[name]

    def rank(row: Mapping[str, Any]):
        value = row.get(key)
        missing = value is None or value == ""
        if isinstance(value, str):
            value = fold(value)
        # `missing` first so unknown sorts after everything known in either
        # direction; the name second so a tie is stable across redraws.
        return (missing, value if not missing else 0, fold(row.get("name") or ""))

    ordered = sorted(rows, key=rank)
    if reverse:
        known = [r for r in ordered if not (r.get(key) is None or r.get(key) == "")]
        unknown = [r for r in ordered if r.get(key) is None or r.get(key) == ""]
        return list(reversed(known)) + unknown
    return ordered


def apply(
    rows: list[dict[str, Any]], *, query: str | None = None,
    filters: Mapping[str, str | None] | None = None, sort: str | None = None,
) -> dict[str, Any]:
    """Filter, count and order in one call, with the facets over the whole set.

    Facets are computed over *every* row rather than the matched ones, so a
    select in the interface keeps offering the values a person could switch to.
    """
    parsed = parse(query, filters)
    matched = [row for row in rows if matches(row, parsed)]
    return {
        "rows": sort_rows(matched, sort),
        "matched": len(matched),
        "total": len(rows),
        "facets": facets(rows),
        "query": {
            "text": parsed.raw,
            "words": list(parsed.words),
            "excluded": list(parsed.excluded),
            "fields": {k: list(v) for k, v in parsed.fields.items()},
        },
    }


__all__ = [
    "FACET_FIELDS",
    "FILTER_FIELDS",
    "SORT_KEYS",
    "TEXT_FIELDS",
    "Query",
    "SearchError",
    "apply",
    "facets",
    "matches",
    "parse",
    "sort_rows",
]
