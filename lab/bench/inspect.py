"""Structural inspection of a response, without assuming what it contains.

Findings 0003 §6.2 falsified "a record is an object in a list" against this
corpus, and §2.2 recorded the consequence: a complete Open-Meteo response was
read as an empty collection because the only shape the laboratory could see was
a top-level list of objects. This module exists so that failure mode cannot
recur, and so that the shapes that caused it become *tests* rather than special
cases.

The design rule is one sentence: **enumerate candidates with reasons, never pick
one silently.**

:class:`Structure` therefore reports every array site it found, every columnar
group, every positional-tuple site, and a ranked list of candidate record paths
each carrying the reason it was nominated and the reason it is not certain. An
engineer disagreeing with the ranking is a configuration change, not a code
change -- which is the seam Proposal 0002 §0 says the laboratory lacks.

Shapes handled, each of which exists somewhere in the current corpus or is
listed in section 7 of the brief:

===============================  ==========================================
list of objects                  ``[{...}, {...}]``
object containing a list         ``{"items": [...]}``
deep nesting                     ``{"a": {"b": {"c": [...]}}}``
columnar / parallel arrays       ``{"hourly": {"time": [...], "t2m": [...]}}``
positional tuples                ``{"series": [[1690000000, 41.5], ...]}``
envelope                         ``{"count": 9, "next": "...", "results": [...]}``
empty                            ``[]``, ``{}``, no body
non-JSON                         ``text/plain``, CSV, XML
error payloads                   any status >= 400
unexpected                       scalar at the root, mixed-type arrays
===============================  ==========================================
"""

from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass, field
from typing import Any

from lab.core.paths import ROOT, child, element
from lab.extract.responses import detect_type, parse_timestamp
from lab.runtime.recorder import Interaction

#: Depth beyond which we stop descending. Real responses nest deeply enough to
#: matter and not deeply enough to need more than this; a cycle is impossible in
#: parsed JSON but a pathological document is not.
MAX_DEPTH = 24

#: An array must hold at least this many elements before its element shape is
#: treated as characteristic. One element tells you almost nothing about a list.
MIN_ELEMENTS_FOR_SHAPE = 2

#: Sibling arrays must be at least this long before equal lengths are treated as
#: evidence of a columnar layout. Two one-element arrays are equal by accident.
MIN_COLUMNAR_LENGTH = 2


class ParseState:
    JSON = "json"
    EMPTY = "empty"
    NOT_JSON = "not_json"
    #: Valid JSON that exceeded the recorder's body cap and was not stored. A
    #: statement about our storage, not about the response.
    OVERSIZED = "oversized_json"
    NO_RESPONSE = "no_response"


@dataclass
class ArraySite:
    """One place in the document where an array appeared."""

    path: str
    lengths: list[int] = field(default_factory=list)
    #: Histogram of the JSON types of the elements.
    element_types: Counter[str] = field(default_factory=Counter)
    #: Keys seen on object elements, and how often each appeared.
    element_keys: Counter[str] = field(default_factory=Counter)
    #: For arrays-of-arrays: the lengths of the inner arrays.
    inner_lengths: Counter[int] = field(default_factory=Counter)
    #: Per-position types of inner arrays, which is what makes a positional
    #: tuple recognisable as a record rather than as a bag of values.
    positional_types: dict[int, Counter[str]] = field(default_factory=lambda: defaultdict(Counter))

    @property
    def total_elements(self) -> int:
        return sum(self.lengths)

    @property
    def dominant_element_type(self) -> str:
        return self.element_types.most_common(1)[0][0] if self.element_types else "none"

    @property
    def homogeneous(self) -> bool:
        return len(self.element_types) == 1

    @property
    def is_object_list(self) -> bool:
        return self.dominant_element_type == "object" and self.total_elements > 0

    @property
    def is_positional(self) -> bool:
        """Arrays of fixed-length arrays: SMARD's ``[timestamp, value]`` pairs."""
        if self.dominant_element_type != "array" or self.total_elements < MIN_ELEMENTS_FOR_SHAPE:
            return False
        return len(self.inner_lengths) == 1

    @property
    def is_scalar_column(self) -> bool:
        return self.dominant_element_type in {
            "string", "integer", "number", "boolean", "timestamp", "null",
        }

    def positional_signature(self) -> list[str]:
        out: list[str] = []
        for index in sorted(self.positional_types):
            types = self.positional_types[index]
            out.append("|".join(sorted(t for t in types)) or "unknown")
        return out


@dataclass
class ColumnarGroup:
    """Sibling arrays of equal length under one object.

    Open-Meteo's ``hourly`` is the motivating case: ``time`` and
    ``temperature_2m`` are parallel arrays, and the i-th element of each belongs
    to the same logical record. Nothing in the response says so, which is why
    this is reported as a *candidate* with its supporting facts attached.
    """

    parent: str
    columns: list[str]
    length: int
    #: Column whose values parse as timestamps, when exactly one does. A strong
    #: hint at the row key, and still only a hint.
    time_column: str | None = None

    @property
    def confidence_note(self) -> str:
        basis = f"{len(self.columns)} sibling arrays of equal length {self.length}"
        if self.time_column:
            return f"{basis}; '{self.time_column}' parses as timestamps"
        return f"{basis}; no column parses as timestamps"


@dataclass
class RecordCandidate:
    """A place records might live, with the reason it was nominated."""

    path: str
    kind: str
    count: int
    score: int
    reason: str
    #: Why this might be the wrong answer. Present on every candidate, because
    #: an unqualified nomination reads as a finding.
    caveat: str
    keys: list[str] = field(default_factory=list)


@dataclass
class Structure:
    """Everything the inspector saw, and nothing it concluded."""

    parse_state: str
    status: int | None = None
    content_type: str | None = None
    byte_length: int = 0
    top_level_type: str = "none"
    #: Normalised path -> type histogram, for every value in the document.
    paths: dict[str, Counter[str]] = field(default_factory=lambda: defaultdict(Counter))
    field_paths: list[str] = field(default_factory=list)
    arrays: list[ArraySite] = field(default_factory=list)
    columnar: list[ColumnarGroup] = field(default_factory=list)
    positional: list[ArraySite] = field(default_factory=list)
    envelope_keys: list[str] = field(default_factory=list)
    candidates: list[RecordCandidate] = field(default_factory=list)
    #: Keys whose values parse as timestamps. Named "candidate" throughout: a
    #: timestamp is not a watermark, which is the distinction the README opens on.
    timestamp_paths: list[str] = field(default_factory=list)
    text_preview: str | None = None
    notes: list[str] = field(default_factory=list)
    #: Scalar values seen at each path, capped. Kept so identifier-ness can be
    #: computed from the data rather than guessed from a field's name.
    _samples: dict[str, list[Any]] = field(default_factory=lambda: defaultdict(list))

    @property
    def empty(self) -> bool:
        return self.parse_state == ParseState.JSON and not self.field_paths

    def summary(self) -> str:
        if self.parse_state == ParseState.NO_RESPONSE:
            return "no response"
        if self.parse_state == ParseState.NOT_JSON:
            return f"non-JSON body ({self.content_type or 'no content-type'}), {self.byte_length} B"
        if self.parse_state == ParseState.EMPTY:
            return "empty body"
        best = self.candidates[0] if self.candidates else None
        head = f"{self.top_level_type} at root, {len(self.field_paths)} field path(s)"
        if best:
            return f"{head}; best record candidate {best.path} ({best.kind}, n={best.count})"
        return f"{head}; no record candidate"

    def to_json(self) -> dict[str, Any]:
        return {
            "parse_state": self.parse_state,
            "status": self.status,
            "content_type": self.content_type,
            "byte_length": self.byte_length,
            "top_level_type": self.top_level_type,
            "field_path_count": len(self.field_paths),
            "field_paths": self.field_paths[:200],
            "arrays": [
                {
                    "path": a.path,
                    "lengths": a.lengths[:20],
                    "element_types": dict(a.element_types),
                    "element_keys": sorted(a.element_keys)[:40],
                    "positional_signature": a.positional_signature() if a.is_positional else None,
                }
                for a in self.arrays
            ],
            "columnar_groups": [
                {
                    "parent": c.parent,
                    "columns": c.columns,
                    "length": c.length,
                    "time_column": c.time_column,
                    "note": c.confidence_note,
                }
                for c in self.columnar
            ],
            "positional_sites": [a.path for a in self.positional],
            "envelope_keys": self.envelope_keys,
            "record_candidates": [
                {
                    "path": c.path,
                    "kind": c.kind,
                    "count": c.count,
                    "score": c.score,
                    "reason": c.reason,
                    "caveat": c.caveat,
                    "keys": c.keys[:40],
                }
                for c in self.candidates
            ],
            "timestamp_paths": self.timestamp_paths[:50],
            "identifier_paths": self.identifier_paths()[:50],
            "empty_verdict": self.empty_verdict(),
            "notes": self.notes,
        }

    def identifier_paths(self) -> list[str]:
        """Paths whose observed values were unique across the sample.

        Computed from the values, not from the name — a field called ``id``
        that repeats is not an identifier, and a field called ``ref`` that does
        not repeat might be. Uniqueness over one sample is evidence of
        identifier-ness, never proof of it: a small page of records is unique
        by accident all the time.
        """
        out: list[str] = []
        for path, stats in self.paths.items():
            if path == ROOT or "[]" not in path:
                continue
            values = self._samples.get(path) or []
            if len(values) < MIN_ELEMENTS_FOR_SHAPE:
                continue
            types = set(stats) - {"null"}
            if types - {"string", "integer"}:
                continue
            if len(set(map(str, values))) == len(values):
                out.append(path)
        return sorted(out)

    def empty_verdict(self) -> dict[str, Any]:
        """Which kind of "nothing" this is. The distinction is the point.

        "The response is empty" and "the laboratory failed to find records" are
        different findings with different next actions, and collapsing them is
        the Open-Meteo mistake of Findings 0003 §2.2 in a new costume.
        """
        if self.parse_state == ParseState.OVERSIZED:
            return {
                "verdict": "not_inspected",
                "detail": (
                    "the response was valid JSON but larger than the recorder stores, so "
                    "its structure was never walked. Nothing is known about its records "
                    "either way"
                ),
            }
        if self.parse_state != ParseState.JSON:
            return {
                "verdict": "not_applicable",
                "detail": f"the body was not JSON ({self.parse_state}); records were never sought",
            }
        if not self.field_paths:
            return {
                "verdict": "response_is_empty",
                "detail": "the body parsed and contained no fields at all",
            }
        if not self.candidates:
            return {
                "verdict": "no_candidate_found",
                "detail": (
                    "the body carried fields but the inspector nominated no record "
                    "location. This is a limit of the inspector as much as a fact about "
                    "the response — the records may be in a shape it does not recognise"
                ),
            }
        best = self.candidates[0]
        if best.count == 0:
            return {
                "verdict": "provider_returned_no_records",
                "detail": (
                    f"a record location was found at {best.path} and it held 0 records. "
                    f"The endpoint answered; the data for these parameters is absent"
                ),
            }
        return {
            "verdict": "records_found",
            "detail": f"{best.count} record(s) at {best.path}",
        }


# ---------------------------------------------------------------------------
# Walking
# ---------------------------------------------------------------------------


def _walk(value: Any, path: str, structure: Structure, sites: dict[str, ArraySite],
          depth: int = 0) -> None:
    if depth > MAX_DEPTH:
        structure.notes.append(f"stopped descending at {path}: deeper than {MAX_DEPTH}")
        return

    vtype = detect_type(value).value
    structure.paths[path][vtype] += 1
    if path != ROOT:
        if path not in structure.field_paths:
            structure.field_paths.append(path)
        if vtype == "timestamp" and path not in structure.timestamp_paths:
            structure.timestamp_paths.append(path)
        if not isinstance(value, (dict, list)) and len(structure._samples[path]) < 200:
            structure._samples[path].append(value)

    if isinstance(value, dict):
        for key, sub in value.items():
            _walk(sub, child(path, str(key)), structure, sites, depth + 1)
        return

    if isinstance(value, list):
        site = sites.setdefault(path, ArraySite(path=path))
        site.lengths.append(len(value))
        for item in value:
            item_type = detect_type(item).value
            site.element_types[item_type] += 1
            if isinstance(item, dict):
                for key in item:
                    site.element_keys[str(key)] += 1
            elif isinstance(item, list):
                site.inner_lengths[len(item)] += 1
                for index, cell in enumerate(item):
                    site.positional_types[index][detect_type(cell).value] += 1
            _walk(item, element(path), structure, sites, depth + 1)


def _find_columnar(value: Any, path: str, structure: Structure, depth: int = 0) -> None:
    """Objects whose array-valued keys all have the same length."""
    if depth > MAX_DEPTH or not isinstance(value, (dict, list)):
        return
    if isinstance(value, list):
        for item in value[:5]:  # a columnar block inside a list is rare but legal
            _find_columnar(item, element(path), structure, depth + 1)
        return

    arrays = {k: v for k, v in value.items() if isinstance(v, list)}
    if len(arrays) >= 2:
        lengths = {len(v) for v in arrays.values()}
        if len(lengths) == 1:
            length = lengths.pop()
            if length >= MIN_COLUMNAR_LENGTH:
                time_columns = [
                    k
                    for k, v in arrays.items()
                    if v and all(isinstance(x, str) and parse_timestamp(x) for x in v[:10])
                ]
                structure.columnar.append(
                    ColumnarGroup(
                        parent=path,
                        columns=sorted(arrays),
                        length=length,
                        time_column=time_columns[0] if len(time_columns) == 1 else None,
                    )
                )
    for key, sub in value.items():
        _find_columnar(sub, child(path, str(key)), structure, depth + 1)


# ---------------------------------------------------------------------------
# Candidate ranking
# ---------------------------------------------------------------------------

#: Keys that conventionally wrap a payload. Used to *explain* a nomination, and
#: worth a small bonus only -- a key called ``data`` is a naming convention, and
#: several APIs in this corpus put the payload somewhere else entirely.
ENVELOPE_KEYS = {"data", "results", "result", "items", "records", "rows", "entries",
                 "content", "payload", "values", "list", "elements", "features",
                 "series", "collection", "response"}

#: Keys that conventionally carry metadata rather than records.
META_KEYS = {"count", "total", "total_count", "totalcount", "next", "previous", "prev",
             "page", "pages", "offset", "limit", "size", "cursor", "has_more", "hasmore",
             "links", "meta", "metadata", "pagination", "status", "code", "message",
             "errors", "error", "warnings", "took", "generationtime_ms"}


def _rank_candidates(structure: Structure, sites: dict[str, ArraySite]) -> list[RecordCandidate]:
    candidates: list[RecordCandidate] = []

    for site in sites.values():
        depth_penalty = site.path.count(".") + site.path.count("[]")

        if site.is_object_list:
            score = 100 - depth_penalty * 5 + min(site.total_elements, 20)
            leaf = site.path.rsplit(".", 1)[-1].replace("[]", "")
            if leaf.lower() in ENVELOPE_KEYS:
                score += 10
            candidates.append(
                RecordCandidate(
                    path=site.path,
                    kind="object_list",
                    count=site.total_elements,
                    score=score,
                    reason=(
                        f"array of {site.total_elements} object(s) with "
                        f"{len(site.element_keys)} distinct key(s)"
                    ),
                    caveat=(
                        "a list of objects is the conventional record shape; it is not "
                        "evidence that these objects are the records this endpoint is about"
                    ),
                    keys=sorted(site.element_keys),
                )
            )

        elif site.total_elements == 0:
            # An array that is present and empty is NOT the same fact as no
            # array at all. Elexon returns `{"data": []}` for a window with no
            # settlement data; reporting that as "an object at the root" would
            # lose the only structural thing the response actually told us --
            # that this endpoint has a records key, and it was empty this time.
            candidates.append(
                RecordCandidate(
                    path=site.path,
                    kind="empty_array",
                    count=0,
                    score=60 - depth_penalty * 5,
                    reason=f"array present at {site.path} and empty in this response",
                    caveat=(
                        "an empty result set and a request that matched nothing look identical "
                        "here. Whether the parameters sent excluded everything, or there is "
                        "genuinely no data for them, is not distinguishable from one response"
                    ),
                )
            )

        elif site.is_positional:
            width = next(iter(site.inner_lengths))
            candidates.append(
                RecordCandidate(
                    path=site.path,
                    kind="positional_tuple",
                    count=site.total_elements,
                    score=85 - depth_penalty * 5 + min(site.total_elements, 20),
                    reason=(
                        f"{site.total_elements} inner array(s), all of width {width}; "
                        f"per-position types {site.positional_signature()}"
                    ),
                    caveat=(
                        "positions have no names. Field identity here depends entirely on "
                        "documentation or on convention, and cannot be read off the response"
                    ),
                    keys=[f"[{i}]" for i in range(width)],
                )
            )

    for group in structure.columnar:
        candidates.append(
            RecordCandidate(
                path=group.parent,
                kind="columnar",
                count=group.length,
                score=90 - (group.parent.count(".") * 5) + (10 if group.time_column else 0),
                reason=group.confidence_note,
                caveat=(
                    "row identity is positional across parallel arrays and is asserted by "
                    "nothing in the response. If the arrays are not aligned, every derived "
                    "row is wrong and nothing in the payload would reveal it"
                ),
                keys=list(group.columns),
            )
        )

    # A bare object at the root with no arrays at all is still a candidate: a
    # single-resource endpoint returns one record, and reporting "no records"
    # for it would be the Open-Meteo mistake in a different costume.
    if not candidates and structure.top_level_type == "object" and structure.field_paths:
        top_keys = [p[2:] for p in structure.field_paths if p.startswith("$.") and "." not in p[2:]]
        candidates.append(
            RecordCandidate(
                path=ROOT,
                kind="single_object",
                count=1,
                score=40,
                reason=f"object at the root with {len(top_keys)} key(s) and no array anywhere",
                caveat=(
                    "could equally be a single resource, an envelope whose payload was empty, "
                    "or an error body that returned HTTP 200"
                ),
                keys=sorted(top_keys),
            )
        )

    candidates.sort(key=lambda c: (-c.score, c.path))
    return candidates


# ---------------------------------------------------------------------------
# Entry points
# ---------------------------------------------------------------------------


def inspect_body(
    body: Any,
    *,
    status: int | None = None,
    content_type: str | None = None,
    byte_length: int = 0,
) -> Structure:
    """Inspect an already-parsed JSON body."""
    structure = Structure(
        parse_state=ParseState.JSON,
        status=status,
        content_type=content_type,
        byte_length=byte_length,
        top_level_type=detect_type(body).value,
    )
    sites: dict[str, ArraySite] = {}
    _walk(body, ROOT, structure, sites)
    _find_columnar(body, ROOT, structure)

    structure.arrays = [sites[p] for p in sorted(sites)]
    structure.positional = [s for s in structure.arrays if s.is_positional]

    if isinstance(body, dict):
        array_keys = {k for k, v in body.items() if isinstance(v, list)}
        scalar_keys = {k for k, v in body.items() if not isinstance(v, (list, dict))}
        if array_keys and scalar_keys:
            structure.envelope_keys = sorted(scalar_keys)
            known_meta = sorted(k for k in scalar_keys if k.lower() in META_KEYS)
            if known_meta:
                structure.notes.append(
                    f"envelope-shaped: array key(s) {sorted(array_keys)} alongside "
                    f"metadata-looking key(s) {known_meta}"
                )

    structure.candidates = _rank_candidates(structure, sites)

    if structure.empty:
        structure.notes.append(
            "the body parsed but contained no fields. Distinguish an empty result set from "
            "an endpoint that ignores the parameters sent before reading anything into this"
        )
    if not structure.candidates:
        structure.notes.append(
            "no record candidate. This is a result, not a failure: the response may carry "
            "no records at all"
        )
    elif len(structure.candidates) > 1:
        top = structure.candidates[0]
        rival = structure.candidates[1]
        if top.score - rival.score <= 10:
            structure.notes.append(
                f"the top two record candidates are close ({top.path} score {top.score} vs "
                f"{rival.path} score {rival.score}). Choosing between them needs a human or a "
                f"second observation"
            )
    return structure


def inspect_interaction(interaction: Interaction) -> Structure:
    """Inspect a recorded interaction, whatever came back.

    Never raises. A timeout, a 403 with an HTML body and a CSV payload are all
    things the bench exists to characterise, so each produces a
    :class:`Structure` describing what it was rather than an exception.
    """
    response = interaction.response
    if response is None:
        structure = Structure(parse_state=ParseState.NO_RESPONSE)
        structure.notes.append(
            f"no response: {interaction.transport_error or 'transport failure, no detail'}"
        )
        return structure

    if response.json_body is not None:
        return inspect_body(
            response.json_body,
            status=response.status,
            content_type=response.content_type,
            byte_length=response.byte_length,
        )

    state = ParseState.EMPTY if response.byte_length == 0 else ParseState.NOT_JSON
    structure = Structure(
        parse_state=state,
        status=response.status,
        content_type=response.content_type,
        byte_length=response.byte_length,
        text_preview=response.text_preview,
    )
    if state == ParseState.NOT_JSON and response.truncated and not response.parse_error:
        # The body parsed as JSON and was then dropped for size. Reporting that
        # as "not JSON" would blame the provider for our own storage cap, and
        # would put a 25 MB well-formed response in the same bucket as an HTML
        # error page. The distinction is: we chose not to keep it.
        structure.parse_state = ParseState.OVERSIZED
        structure.notes.append(
            f"the response was valid JSON of {response.byte_length:,} bytes and exceeded "
            f"the recorder's body cap, so the parsed body was not stored. Its sha256 is "
            f"of the full bytes and the request is reproducible; the structure was not "
            f"inspected. This is a laboratory limit, not a property of the response."
        )
    elif state == ParseState.NOT_JSON:
        structure.notes.append(
            f"body did not parse as JSON ({response.parse_error}); "
            f"content-type was {response.content_type!r}"
        )
        if response.truncated:
            structure.notes.append(
                "the body was truncated before recording; its sha256 is of the full bytes"
            )
    elif response.status == 204:
        # 204 No Content is an answer, not a missing one. Nager.Date returns it
        # from IsTodayPublicHoliday to mean "no". Filing that alongside a
        # truncated or failed body would lose the distinction between an API
        # that told us something and one that told us nothing.
        structure.notes.append(
            "HTTP 204 No Content: an empty body is the documented answer here, not a "
            "failure to return one"
        )
    else:
        structure.notes.append(
            f"empty body with HTTP {response.status}. An empty 200 is not the same as a 204: "
            f"this endpoint promised content and sent none"
        )
    return structure


def compare_to_schema(structure: Structure, documented_paths: list[str]) -> dict[str, Any]:
    """Documented field paths against observed ones, reported as a difference.

    No verdict. "Documented but not observed" is not a defect in the API -- an
    optional field simply may not have appeared in this sample -- and "observed
    but not documented" is not proof the specification is wrong. Both are
    questions worth carrying forward, and the count of each is what makes the
    corpus able to answer "how often was the documentation right?" later.
    """
    documented = set(documented_paths)
    observed = set(structure.field_paths)
    return {
        "documented_count": len(documented),
        "observed_count": len(observed),
        "in_both": sorted(documented & observed)[:200],
        "documented_not_observed": sorted(documented - observed)[:200],
        "observed_not_documented": sorted(observed - documented)[:200],
        "agreement_ratio": (
            round(len(documented & observed) / len(documented | observed), 4)
            if (documented | observed)
            else None
        ),
    }
