"""Candidate nomination -- the layer AI will eventually occupy.

Mission section 9 draws a boundary: AI proposes structured hypotheses;
deterministic mechanisms and evidence establish operational truth. Milestone 1
uses no AI, but it still needs *something* to nominate which fields are worth
testing, or no experiment would know what to probe.

So this module is deliberately built as the shape of that future layer, filled
in with regexes rather than a model:

    heuristic / AI -> candidate claim (EvidenceKind.INFERRED)
                   -> experiment
                   -> evidence
                   -> operational conclusion

Everything here emits ``INFERRED`` evidence, which the confidence table ranks
at authority 0 -- it can never lift a conclusion on its own, only mark
something as worth an experiment. Swapping these regexes for a language model
changes the quality of the nominations and nothing about the epistemics, which
is the property the mission asks for.

Discovery 01 section 8 is the warning this design answers: ``id`` is not
automatically the primary identifier, and a field called ``updated_at`` is not
automatically a modification time.
"""

from __future__ import annotations

import re

from lab.core.predicates import PaginationStyle, SemanticRole

HEURISTICS_VERSION = "v0"

#: Name shapes that nominate a role. Ordered: first match wins per role family.
_NAME_PATTERNS: tuple[tuple[re.Pattern[str], SemanticRole], ...] = (
    (re.compile(r"^(id|uuid|guid)$", re.I), SemanticRole.IDENTIFIER),
    (re.compile(r"^[a-z0-9]+_(id|uuid)$", re.I), SemanticRole.IDENTIFIER),
    (re.compile(r"^(node_id|external_id|number|key|slug|code)$", re.I), SemanticRole.IDENTIFIER),
    (
        re.compile(r"^(updated_at|updated|modified_at|last_modified|lastmodified|"
                   r"updatedAt|lastModified|modifiedAt|date_modified|mtime|"
                   r"hs_lastmodifieddate|last_updated|changed_at)$", re.I),
        SemanticRole.MODIFICATION_TIME,
    ),
    (
        re.compile(r"^(created_at|created|createdAt|date_created|creation_date|"
                   r"ctime|inserted_at)$", re.I),
        SemanticRole.CREATION_TIME,
    ),
    (
        re.compile(r"^(deleted|is_deleted|archived|is_archived|active|is_active|"
                   r"deleted_at|archived_at|removed)$", re.I),
        SemanticRole.SOFT_DELETE_FLAG,
    ),
    (
        re.compile(r"^(cursor|next_cursor|after|next|continuation_token|page_token|"
                   r"nextPageToken|scroll_id)$", re.I),
        SemanticRole.CURSOR,
    ),
)

#: Description phrasings that constitute the *provider asserting* a role, as
#: opposed to us guessing from a name. These produce DOCUMENTED evidence, which
#: carries real authority; the name patterns above do not.
_DESCRIPTION_PATTERNS: tuple[tuple[re.Pattern[str], SemanticRole], ...] = (
    (
        re.compile(
            r"\b(last\s+(?:modified|updated|changed)|date\s+.{0,20}\b(?:modified|updated|changed)"
            r"|time\s+.{0,20}\b(?:modified|updated|changed)|most\s+recent\s+(?:update|change)"
            r"|when\s+.{0,30}\bwas\s+last\s+(?:updated|modified|changed))",
            re.I,
        ),
        SemanticRole.MODIFICATION_TIME,
    ),
    (
        re.compile(r"\b(date\s+.{0,20}\bcreated|time\s+.{0,20}\bcreated|when\s+.{0,30}"
                   r"\bwas\s+created|creation\s+(?:date|time))", re.I),
        SemanticRole.CREATION_TIME,
    ),
    (
        re.compile(r"\b(unique\s+identifier|primary\s+key|identifier\s+(?:for|of)\s+"
                   r"(?:the|this))", re.I),
        SemanticRole.IDENTIFIER,
    ),
    (
        re.compile(r"\b(soft[\s-]?delete|marked\s+as\s+deleted|archived|tombstone|"
                   r"whether\s+.{0,30}\bdeleted)", re.I),
        SemanticRole.SOFT_DELETE_FLAG,
    ),
)


def role_from_name(field_name: str) -> SemanticRole | None:
    """Nominate a role from a field's name. A guess, and recorded as one."""
    for pattern, role in _NAME_PATTERNS:
        if pattern.match(field_name):
            return role
    return None


def role_from_description(description: str | None) -> SemanticRole | None:
    """Extract a role the provider's own prose asserts.

    This is the only place a role can be claimed without an experiment, and it
    is still only enough to make a field a *candidate* -- gate IN-3 requires a
    demonstration regardless of how clearly the documentation is written.
    """
    if not description:
        return None
    for pattern, role in _DESCRIPTION_PATTERNS:
        if pattern.search(description):
            return role
    return None


#: Query parameter names that suggest a modification-time filter. Used to
#: decide what X-02 should probe, never to conclude that filtering works.
_FILTER_PARAM_PATTERN = re.compile(
    r"^(since|updated_since|updated_after|modified_since|modified_after|"
    r"if_modified_since|start_time|start_date|from|after_date|changed_since|"
    r"updatedAfter|lastmodifieddate)$",
    re.I,
)


def is_candidate_time_filter(param_name: str) -> bool:
    return bool(_FILTER_PARAM_PATTERN.match(param_name))


#: Response keys that suggest pagination machinery. Used to decide what to
#: probe; the actual mechanism is settled by X-01.
_PAGINATION_KEYS: dict[str, str] = {
    "next": "next_url_or_cursor",
    "next_url": "next_url_or_cursor",
    "next_page": "next_url_or_cursor",
    "nextPageToken": "cursor",
    "next_cursor": "cursor",
    "cursor": "cursor",
    "after": "cursor",
    "continuation_token": "continuation_token",
    "offset": "offset",
    "page": "page_number",
    "page_number": "page_number",
    "has_more": "termination_flag",
    "hasMore": "termination_flag",
    "has_next": "termination_flag",
    "total": "total_count",
    "total_count": "total_count",
    "count": "total_count",
    "totalResults": "total_count",
}


def pagination_hint(key: str) -> str | None:
    return _PAGINATION_KEYS.get(key)


#: Query-parameter names that suggest a pagination style. Ordered by how
#: specific the signal is: a ``cursor`` parameter is a strong hint, ``limit``
#: alone is nearly meaningless.
_PAGINATION_PARAMS: tuple[tuple[frozenset[str], PaginationStyle], ...] = (
    (frozenset({"cursor", "starting_after", "ending_before", "after", "before"}),
     PaginationStyle.CURSOR),
    (frozenset({"continuation_token", "continuationtoken", "pagetoken", "page_token",
                "nextpagetoken", "scroll_id"}), PaginationStyle.CONTINUATION_TOKEN),
    (frozenset({"offset", "skip", "start", "start_index"}), PaginationStyle.OFFSET),
    (frozenset({"page", "page_number", "pagenumber", "p"}), PaginationStyle.PAGE_NUMBER),
)


def pagination_from_params(param_names: list[str]) -> PaginationStyle | None:
    """Guess a pagination style from declared query parameters.

    A guess, emitted as ``INFERRED``. Parameter names are suggestive and
    routinely misleading -- GitHub accepts ``page`` while its real mechanism is
    the Link header, and the mock provider accepts ``offset`` and ignores it.
    Both cases are exactly why this can never outrank an observation.
    """
    lowered = {p.lower() for p in param_names}
    for names, style in _PAGINATION_PARAMS:
        if lowered & names:
            return style
    return None


#: Prose that constitutes the provider *stating* a pagination mechanism. Unlike
#: parameter names, this is the documentation making an assertion, so it
#: produces DOCUMENTED evidence and carries real (if modest) authority.
_PAGINATION_PROSE: tuple[tuple[re.Pattern[str], PaginationStyle], ...] = (
    (re.compile(r"\b(cursor|starting_after|next_cursor)\b", re.I), PaginationStyle.CURSOR),
    (re.compile(r"\bcontinuation\s+token|\bpage\s+token\b", re.I),
     PaginationStyle.CONTINUATION_TOKEN),
    (re.compile(r"\blink\s+header\b", re.I), PaginationStyle.LINK_HEADER),
    (re.compile(r"\boffset\b", re.I), PaginationStyle.OFFSET),
    (re.compile(r"\bpage\s+(?:number|parameter)\b", re.I), PaginationStyle.PAGE_NUMBER),
)


def pagination_from_description(description: str | None) -> PaginationStyle | None:
    """Extract a pagination style the provider's prose asserts."""
    if not description:
        return None
    for pattern, style in _PAGINATION_PROSE:
        if pattern.search(description):
            return style
    return None
