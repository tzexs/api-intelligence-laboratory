"""Phase 3.5: when one candidate lives inside another, does that mean anything?

An experiment, in the idiom of Phases 3.2 to 3.4: every assertion is a
measurement, nothing here is production code, and nothing production imports it.

Containment needs no new representation. ``RecordCandidate.path`` already spells
the relation out -- ``$.data`` and ``$.data[].outageProfile`` are a parent and a
collection inside its records, and that is legible from the strings. So is a
three-level chain, and so is the difference between containment and sibling
collections. :func:`record_containment` and :func:`field_containment` are the whole
of the new machinery: two prefix tests, no graph, no hierarchy model, no score.

What the corpus says, before any interpretation:

:func:`test_containment_is_universal_among_real_multi_candidate_cases_and_rare_overall`
-- 3 of 88 recorded endpoints produce more than one candidate, and all 3 contain
one. Containment is not a corner case; multi-candidate responses are.

:func:`test_a_nested_dataset_and_nested_metadata_are_structurally_identical` -- the
central negative result. ``$.data[].items`` and ``$.data[].metadata`` are the same
relation, the same kind, the same cardinality and the same depth. The only thing
separating them is the ENVELOPE_KEYS name bonus that Phase 3.2 already showed is
not evidence. Containment alone cannot say what a nested collection is *for*.

:func:`test_identifier_evidence_separates_the_two_real_nested_candidates` -- the
central positive result, and it comes from machinery that already existed.
``Structure.identifier_paths`` computes uniqueness from values, and it finds
``$[].Connections[].ID`` under Open Charge Map's nested collection and *nothing*
under Elexon's. One nested collection has its own identity; the other has none.

:func:`test_the_columnar_parent_is_a_container_and_is_the_wrong_answer` --
containment does not favour the outer candidate. In Phase 3.2's columnar false
positive the outer candidate is the container and the bogus one.

:func:`test_referencedata_is_thirteen_sibling_datasets_and_the_question_is_wrong`
-- section 22, from real data. One response, thirteen documented sibling
collections, no containment between any of them, and all of them legitimate.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest

from lab.bench.inspect import Structure, inspect_body
from lab.bench.registry import load_endpoint
from tests.conftest import REPO_ROOT
from tests.evidence_snapshot import snapshot_runs
from tests.test_documentation_evidence import CORROBORATED, documentary_evidence

# ---------------------------------------------------------------------------
# The relation under test -- two prefix predicates, by section 8 and 24
# ---------------------------------------------------------------------------

#: ``inner`` lives inside the *records* of ``outer``: one row of ``outer`` holds a
#: collection. ``$.data`` -> ``$.data[].outageProfile``.
RECORD = "record"
#: ``inner`` lives under ``outer`` as an object field, without ``outer`` having
#: records of its own. Produced only by columnar candidates, whose path names an
#: object rather than an array.
FIELD = "field"


def record_containment(outer: str, inner: str) -> bool:
    return inner != outer and inner.startswith(f"{outer}[]")


def field_containment(outer: str, inner: str) -> bool:
    return (inner != outer
            and inner.startswith(f"{outer}.")
            and not record_containment(outer, inner))


@dataclass(frozen=True)
class Containment:
    """One containment relation between two candidates. Never a score.

    ``levels`` counts the array boundaries crossed from outer to inner, which is
    what makes a grandchild distinguishable from a child without a hierarchy
    model: ``$.MetadataGroups`` to ``$.MetadataGroups[].MetadataFields`` is one,
    and to ``...[].MetadataFieldOptions`` is two.
    """

    outer: str
    inner: str
    relation: str
    levels: int


def containments(structure: Structure) -> list[Containment]:
    """Every containment relation among a structure's candidates.

    Transitive relations are included rather than derived, because the path
    strings state them directly -- ``A contains C`` is as readable as
    ``A contains B``, and reconstructing it from a chain would be building the
    hierarchy model section 19 asks us not to build.
    """
    found: list[Containment] = []
    paths = [c.path for c in structure.candidates]
    for outer in paths:
        for inner in paths:
            if record_containment(outer, inner):
                levels = inner[len(outer):].count("[]")
                found.append(Containment(outer, inner, RECORD, levels))
            elif field_containment(outer, inner):
                found.append(Containment(outer, inner, FIELD, 0))
    return sorted(found, key=lambda c: (c.outer, c.inner))


def siblings(structure: Structure) -> list[tuple[str, str]]:
    """Candidate pairs with no containment either way."""
    paths = [c.path for c in structure.candidates]
    return sorted(
        (a, b) for i, a in enumerate(paths) for b in paths[i + 1:]
        if not record_containment(a, b) and not record_containment(b, a)
        and not field_containment(a, b) and not field_containment(b, a)
    )


def identifiers_directly_inside(structure: Structure, candidate_path: str) -> list[str]:
    """Identifier paths on the immediate records of this candidate.

    Reuses :meth:`Structure.identifier_paths`, which derives uniqueness from
    observed *values* rather than from field names -- exactly the property that
    makes it usable here, since a nested collection called ``Connections`` and one
    called ``outageProfile`` tell you nothing by their names.
    """
    depth = candidate_path.count("[]") + 1
    return [p for p in structure.identifier_paths()
            if p.startswith(f"{candidate_path}[].") and p.count("[]") == depth]


# ---------------------------------------------------------------------------
# Reading the corpus -- read-only, no network
# ---------------------------------------------------------------------------


def _jsonl(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text("utf-8").splitlines() if line.strip()]


def recorded_bodies() -> dict[str, dict[str, Any]]:
    """``api/endpoint`` -> ``interaction id`` -> body, for every recorded 200."""
    out: dict[str, dict[str, Any]] = {}
    for api_dir in sorted(p for p in (REPO_ROOT / "evidence").iterdir() if p.is_dir()):
        for run in snapshot_runs(api_dir):
            interactions = {i["id"]: i for i in _jsonl(run / "interactions.jsonl")}
            for observation in _jsonl(run / "observations.jsonl"):
                endpoint_id = observation.get("endpoint_id")
                if not endpoint_id:
                    continue
                for interaction_id in observation.get("interaction_ids") or []:
                    interaction = interactions.get(interaction_id)
                    response = (interaction or {}).get("response") or {}
                    if response.get("status") == 200 and response.get("json_body") is not None:
                        out.setdefault(f"{api_dir.name}/{endpoint_id}", {}).setdefault(
                            interaction_id, response["json_body"]
                        )
    return out


def real_structure(api_id: str, endpoint_id: str) -> Structure:
    bodies = recorded_bodies().get(f"{api_id}/{endpoint_id}")
    if not bodies:
        pytest.skip(f"no recorded 200 for {api_id}/{endpoint_id}")
    return inspect_body(next(iter(bodies.values())), status=200)


def real_body(api_id: str, endpoint_id: str) -> Any:
    bodies = recorded_bodies().get(f"{api_id}/{endpoint_id}")
    if not bodies:
        pytest.skip(f"no recorded 200 for {api_id}/{endpoint_id}")
    return next(iter(bodies.values()))


def documented(api_id: str, endpoint_id: str) -> list[str]:
    path = REPO_ROOT / "corpus" / api_id / "endpoints" / f"{endpoint_id}.yaml"
    if not path.exists():
        pytest.skip(f"{api_id}/{endpoint_id} is not in this corpus")
    return load_endpoint(path, api_id).documented_field_paths()


# ---------------------------------------------------------------------------
# Section 28.1 -- how common is containment?
# ---------------------------------------------------------------------------


def test_containment_is_universal_among_real_multi_candidate_cases_and_rare_overall():
    """Two numbers that frame everything else.

    88 endpoints have a recorded 200 body. 85 of them produce exactly one
    candidate, so there is nothing to disambiguate. Of the 3 that produce rivals,
    **all 3** contain one -- and not one real response in the corpus produces two
    candidates that are merely siblings without also containing something.

    So containment is not an occasional shape. In this corpus it is what a
    multi-candidate response *is*.
    """
    bodies = recorded_bodies()
    assert len(bodies) == 88

    single, multi, with_containment = [], [], []
    for key, per_call in sorted(bodies.items()):
        structure = inspect_body(next(iter(per_call.values())), status=200)
        (single if len(structure.candidates) < 2 else multi).append(key)
        if len(structure.candidates) >= 2 and containments(structure):
            with_containment.append(key)

    assert len(single) == 85
    assert multi == ["elexon/get__remit",
                     "open_charge_map/get__poi",
                     "open_charge_map/get__referencedata"]
    assert with_containment == multi


def test_every_real_containment_relation_in_the_corpus():
    """The complete inventory, named. Four relations across three endpoints."""
    inventory = {}
    for key, per_call in sorted(recorded_bodies().items()):
        structure = inspect_body(next(iter(per_call.values())), status=200)
        found = containments(structure)
        if found:
            inventory[key] = [(c.outer, c.inner, c.relation, c.levels) for c in found]

    assert inventory == {
        "elexon/get__remit": [
            ("$.data", "$.data[].outageProfile", RECORD, 1),
        ],
        "open_charge_map/get__poi": [
            ("$", "$[].Connections", RECORD, 1),
        ],
        "open_charge_map/get__referencedata": [
            ("$.MetadataGroups", "$.MetadataGroups[].MetadataFields", RECORD, 1),
            ("$.MetadataGroups",
             "$.MetadataGroups[].MetadataFields[].MetadataFieldOptions", RECORD, 2),
            ("$.MetadataGroups[].MetadataFields",
             "$.MetadataGroups[].MetadataFields[].MetadataFieldOptions", RECORD, 1),
        ],
    }
    # Every one is RECORD containment. No real response produced a FIELD relation.
    assert {r for rows in inventory.values() for *_, r, _lv in rows} == {RECORD}


def test_multi_level_containment_is_readable_from_paths_alone():
    """Section 19. A contains B, B contains C, and A contains C -- all three.

    Derived directly from the path strings with no chain-walking, which is the
    evidence that the existing representation is sufficient and no hierarchy model
    is needed.
    """
    structure = real_structure("open_charge_map", "get__referencedata")
    relations = {(c.outer, c.inner): c.levels for c in containments(structure)}

    a = "$.MetadataGroups"
    b = "$.MetadataGroups[].MetadataFields"
    c = "$.MetadataGroups[].MetadataFields[].MetadataFieldOptions"

    assert relations[(a, b)] == 1
    assert relations[(b, c)] == 1
    assert relations[(a, c)] == 2  # stated by the path, not reconstructed
    assert (c, a) not in relations and (b, a) not in relations  # asymmetric


# ---------------------------------------------------------------------------
# Sections 9, 10 -- what containment can and cannot distinguish
# ---------------------------------------------------------------------------

NESTED_ITEMS = {"data": [{"id": 1, "items": [{"k": "a"}, {"k": "b"}]},
                         {"id": 2, "items": [{"k": "c"}, {"k": "d"}]}]}
NESTED_METADATA = {"data": [{"id": 1, "metadata": [{"k": "a"}, {"k": "b"}]},
                            {"id": 2, "metadata": [{"k": "c"}, {"k": "d"}]}]}


def test_a_nested_dataset_and_nested_metadata_are_structurally_identical():
    """Section 9's decisive question, answered negatively.

    ``$.data[].items`` and ``$.data[].metadata`` are the same relation at the same
    depth with the same cardinality and the same kind. Containment cannot tell a
    nested dataset from a nested metadata block, because there is nothing
    structural between them to tell.

    The scores differ by exactly ten, and that ten is the ENVELOPE_KEYS bonus for
    the word "items" -- the naming signal Phase 3.2 measured and refused to trust.
    """
    items, metadata = inspect_body(NESTED_ITEMS), inspect_body(NESTED_METADATA)

    shape = [(c.relation, c.levels) for c in containments(items)]
    assert shape == [(c.relation, c.levels) for c in containments(metadata)]
    assert shape == [(RECORD, 1)]

    inner_items = items.candidates[1]
    inner_metadata = metadata.candidates[1]
    assert (inner_items.kind, inner_items.count) == (inner_metadata.kind, inner_metadata.count)
    assert inner_items.score - inner_metadata.score == 10
    assert inner_items.path.endswith("items") and inner_metadata.path.endswith("metadata")


def test_path_containment_is_not_semantic_containment():
    """Section 10, asserted so the distinction cannot erode.

    The relation is computed from two strings. It says a collection sits inside
    another collection's records. It does not say the outer owns the inner, that
    the inner is subordinate, or that either is what anyone wants to ingest.
    """
    structure = inspect_body(NESTED_METADATA)
    relation = containments(structure)[0]

    fields = set(Containment.__dataclass_fields__)
    assert fields == {"outer", "inner", "relation", "levels"}
    for absent in ("owns", "primary", "subordinate", "score", "confidence", "role"):
        assert absent not in fields
    # Derived from the strings alone: no body was consulted to establish it.
    assert record_containment(relation.outer, relation.inner)
    assert record_containment("$.anything", "$.anything[].at_all")


def test_siblings_are_not_containment():
    """Section 9. Two collections under one parent contain nothing of each other."""
    structure = inspect_body({"customers": [{"id": 1}, {"id": 2}],
                              "subscriptions": [{"id": 10}, {"id": 20}, {"id": 30}]})
    assert [c.kind for c in structure.candidates] == ["object_list", "object_list"]
    assert containments(structure) == []
    assert siblings(structure) == [("$.subscriptions", "$.customers")]


# ---------------------------------------------------------------------------
# Sections 11, 12, 13 -- the two real cases
# ---------------------------------------------------------------------------


def test_real_open_charge_map_poi_outer_records_and_nested_connectors():
    """Section 12. ``$`` is charging locations; ``$[].Connections`` is their connectors.

    Read from the body rather than assumed: each outer record carries ``ID``,
    ``UUID``, ``AddressInfo`` and ``OperatorID`` -- a charging point. Each inner
    record carries ``PowerKW``, ``Amps``, ``Voltage`` and ``ConnectionTypeID`` -- a
    physical connector at that point.

    Both are genuine collections. Both are documented. Which one a customer wants
    depends on whether they are building a map or analysing charging capacity.
    """
    body = real_body("open_charge_map", "get__poi")
    structure = real_structure("open_charge_map", "get__poi")

    assert [c.path for c in structure.candidates] == ["$", "$[].Connections"]
    assert [(c.outer, c.inner, c.levels) for c in containments(structure)] == [
        ("$", "$[].Connections", 1)
    ]

    outer_record, inner_record = body[0], body[0]["Connections"][0]
    assert {"ID", "UUID", "AddressInfo", "OperatorID"} <= set(outer_record)
    assert {"PowerKW", "Amps", "Voltage", "ConnectionTypeID"} <= set(inner_record)

    # Five locations, one connector each: the inner count is not a per-record count.
    assert len(body) == 5
    assert [len(p["Connections"]) for p in body] == [1, 1, 1, 1, 1]


def test_real_elexon_remit_nested_profile_is_a_time_series_of_its_parent():
    """Section 13. ``$.data`` is outage events; ``outageProfile`` is one event's shape.

    Each inner record is ``{startTime, endTime, capacity}``. It carries no
    identifier of any kind and no reference to the event it belongs to, and it is
    present on **one of the four** records in this response -- fourteen entries on
    one event and none on the other three.
    """
    body = real_body("elexon", "get__remit")
    structure = real_structure("elexon", "get__remit")

    assert [c.path for c in structure.candidates] == ["$.data", "$.data[].outageProfile"]
    assert [(c.outer, c.inner, c.levels) for c in containments(structure)] == [
        ("$.data", "$.data[].outageProfile", 1)
    ]

    assert [len(r.get("outageProfile") or []) for r in body["data"]] == [0, 0, 0, 14]
    profile = next(r for r in body["data"] if r.get("outageProfile"))["outageProfile"]
    assert {k for entry in profile for k in entry} == {"startTime", "endTime", "capacity"}

    # The candidate's count is the total across records, not a per-record figure.
    assert structure.candidates[1].count == 14
    assert structure.candidates[0].count == 4


def test_neither_real_nested_collection_carries_a_reference_to_its_parent():
    """The finding with the clearest consequence for an ingestion plan.

    A connector row names no charging point. An outage-profile row names no outage
    event. So a nested collection cannot be ingested as an independent table
    without the parent key being *synthesised from the containment itself* -- the
    relation is not decoration on the response, it is the only thing that would
    make the child rows joinable.
    """
    poi = real_body("open_charge_map", "get__poi")
    remit = real_body("elexon", "get__remit")

    connector = poi[0]["Connections"][0]
    parent_ids = {p["ID"] for p in poi}
    assert not any(v in parent_ids for v in connector.values() if isinstance(v, int))
    assert not [k for k in connector if "poi" in k.lower() or "parent" in k.lower()]

    entry = next(r for r in remit["data"] if r.get("outageProfile"))["outageProfile"][0]
    assert set(entry) == {"startTime", "endTime", "capacity"}
    assert not [k for k in entry if "id" in k.lower() or "mrid" in k.lower()]


def test_identifier_evidence_separates_the_two_real_nested_candidates():
    """Containment treats them alike; existing identifier evidence does not.

    ``Structure.identifier_paths`` derives uniqueness from observed values, and it
    finds ``$[].Connections[].ID`` under Open Charge Map's nested collection and
    nothing at all under Elexon's. One nested collection has its own identity and
    lacks only a foreign key; the other has no identity and cannot exist apart
    from its parent row.

    This is the sharpest discrimination found in the phase, and it required no new
    machinery -- only asking an existing method a question about a nested path.

    The caveat is the one its own docstring states: uniqueness over one small
    sample is evidence of identifier-ness, never proof. Five connector IDs are five
    values.
    """
    poi = real_structure("open_charge_map", "get__poi")
    remit = real_structure("elexon", "get__remit")

    assert identifiers_directly_inside(poi, "$[].Connections") == ["$[].Connections[].ID"]
    assert identifiers_directly_inside(remit, "$.data[].outageProfile") == []

    # Both outer candidates have identifiers, so the asymmetry is in the children.
    assert "$[].ID" in identifiers_directly_inside(poi, "$")
    assert "$.data[].mrid" in identifiers_directly_inside(remit, "$.data")

    # And the sample is small enough that this is evidence, not proof.
    assert len(real_body("open_charge_map", "get__poi")) == 5


# ---------------------------------------------------------------------------
# Sections 14, 15 -- counterexamples
# ---------------------------------------------------------------------------


def test_the_inspector_never_nominates_a_wrapper_alongside_what_it_wraps():
    """Section 14's first counterexample class does not exist in this model.

    ``{"response": {"customers": [...]}}`` produces **one** candidate. The root
    object is nominated only when nothing else is -- ``_rank_candidates`` reaches
    the single-object branch only ``if not candidates`` -- so an object wrapper and
    the collection inside it never compete.

    The consequence for this phase: "outer candidate is a wrapper" cannot arise as
    a containment relation between two *record* candidates. It is not that the
    corpus lacks the case; the inspector cannot express it.
    """
    wrapped = inspect_body({"response": {"customers": [{"id": 1}, {"id": 2}]}})
    assert [c.path for c in wrapped.candidates] == ["$.response.customers"]
    assert containments(wrapped) == []

    deeper = inspect_body({"a": {"b": {"c": [{"id": 1}, {"id": 2}]}}})
    assert [c.path for c in deeper.candidates] == ["$.a.b.c"]


def test_the_columnar_parent_is_a_container_and_is_the_wrong_answer():
    """Section 18 and section 14: containment does not favour the outer candidate.

    The one relation kind where an object-shaped candidate contains collections is
    columnar -- and Phase 3.2 established that this exact candidate is a false
    positive, pairing unrelated customers with unrelated subscriptions by position.

    So the only FIELD containment the laboratory can produce has the container as
    the wrong answer, while every RECORD containment in the real corpus has the
    container as the plausible one. One rule over both would be wrong half the
    time, on a sample of two.
    """
    structure = inspect_body({"data": {"customers": [{"id": 1}, {"id": 2}],
                                       "subscriptions": [{"id": 10}, {"id": 20}]}})
    columnar = next(c for c in structure.candidates if c.kind == "columnar")
    assert columnar.path == "$.data"

    relations = containments(structure)
    assert [(c.outer, c.inner, c.relation) for c in relations] == [
        ("$.data", "$.data.customers", FIELD),
        ("$.data", "$.data.subscriptions", FIELD),
    ]
    # The container is the Phase 3.2 false positive, and it is outranked by both
    # of the things it contains.
    assert columnar.score == 85
    assert all(c.score == 92 for c in structure.candidates if c.kind == "object_list")


#: SYNTHETIC. Section 15 case D: the nested collection is the intended payload.
#: The outer "records" are a one-row query echo; the rows are inside it.
NESTED_IS_THE_PAYLOAD = {
    "result": [{"query": "uk", "generated": "2026-08-16",
                "stations": [{"id": 1, "name": "A"}, {"id": 2, "name": "B"},
                             {"id": 3, "name": "C"}]}]
}
DOC_NESTED_IS_THE_PAYLOAD = [
    "$.result", "$.result[]", "$.result[].query", "$.result[].generated",
    "$.result[].stations", "$.result[].stations[]",
    "$.result[].stations[].id", "$.result[].stations[].name",
]


def test_synthetic_nested_candidate_is_the_intended_dataset():
    """Section 26.16, mandatory. Containment points the wrong way here.

    The outer candidate is a single query-echo row. The inner candidate holds the
    three stations anyone would want to ingest. Containment reports exactly the
    relation it reports for Open Charge Map -- outer contains inner -- and here the
    inner is the answer.

    Structure also gets it wrong: the outer scores higher, because depth costs the
    inner five points and the outer is nearer the root.
    """
    structure = inspect_body(NESTED_IS_THE_PAYLOAD)
    assert [c.path for c in structure.candidates] == ["$.result", "$.result[].stations"]
    assert [(c.outer, c.inner, c.relation, c.levels) for c in containments(structure)] == [
        ("$.result", "$.result[].stations", RECORD, 1)
    ]

    outer, inner = structure.candidates
    assert (outer.count, inner.count) == (1, 3)
    assert outer.score > inner.score  # structure prefers the wrapper

    # Identifier evidence points at the inner one -- the outer row has no id.
    assert identifiers_directly_inside(structure, "$.result[].stations") == [
        "$.result[].stations[].id", "$.result[].stations[].name",
    ]
    assert identifiers_directly_inside(structure, "$.result") == []


def test_documentation_does_not_rescue_the_nested_payload_case():
    """Section 16. Documentation declares both, exactly as it does for the real cases.

    A complete specification describes the wrapper *and* the payload, so it
    corroborates both candidates and adds nothing to the choice -- the same result
    Phase 3.3 measured on ``/poi``, now on a case where the outer is wrong.
    """
    structure = inspect_body(NESTED_IS_THE_PAYLOAD)
    supported = [e.candidate_path
                 for e in documentary_evidence(structure, DOC_NESTED_IS_THE_PAYLOAD)
                 if e.verdict == CORROBORATED]
    assert sorted(supported) == ["$.result", "$.result[].stations"]


#: SYNTHETIC. Section 15 case A: outer dataset with a nested child collection.
OUTER_WITH_CHILD = {"customers": [{"id": 1, "orders": [{"id": 10}, {"id": 11}]},
                                  {"id": 2, "orders": [{"id": 12}, {"id": 13}]}]}


def test_synthetic_outer_dataset_with_nested_child_collection():
    """Section 15 case A, and the shape that makes the phase's problem visible.

    Structurally this is byte-for-byte the same relation as
    :func:`test_synthetic_nested_candidate_is_the_intended_dataset`: one record
    candidate containing another at one level. There the inner was the answer.
    Here the outer is. Nothing in the relation distinguishes them.
    """
    structure = inspect_body(OUTER_WITH_CHILD)
    assert [c.path for c in structure.candidates] == ["$.customers", "$.customers[].orders"]

    relation = containments(structure)[0]
    payload_case = containments(inspect_body(NESTED_IS_THE_PAYLOAD))[0]
    assert (relation.relation, relation.levels) == (payload_case.relation, payload_case.levels)

    # Here identifier evidence finds ids on *both* sides, so it does not separate
    # them either -- its usefulness on the real Elexon case was the absence of one.
    assert identifiers_directly_inside(structure, "$.customers") == ["$.customers[].id"]
    assert identifiers_directly_inside(structure, "$.customers[].orders") == [
        "$.customers[].orders[].id"
    ]


def test_referencedata_is_thirteen_sibling_datasets_and_the_question_is_wrong():
    """Sections 22 and 23, from real data. The most product-relevant result.

    Open Charge Map ``/referencedata`` returns thirteen top-level collections --
    countries, operators, connection types, usage types and so on. None contains
    another. Eleven are documented. Every one is a legitimate reference table that
    a customer might want in their warehouse, and most would want several.

    "Which candidate is the dataset?" has no correct answer here, and containment
    is silent because there is no containment to read.
    """
    structure = real_structure("open_charge_map", "get__referencedata")
    assert len(structure.candidates) == 16

    top_level = [c.path for c in structure.candidates
                 if c.path.count(".") == 1 and "[]" not in c.path]
    assert len(top_level) == 13
    assert {"$.Countries", "$.Operators", "$.ConnectionTypes", "$.UsageTypes"} <= set(top_level)

    # No containment among them: they are siblings, all of them.
    contained = {c.inner for c in containments(structure)} | {
        c.outer for c in containments(structure)}
    assert not (set(top_level) - {"$.MetadataGroups"}) & contained

    supported = {e.candidate_path for e in documentary_evidence(
        structure, documented("open_charge_map", "get__referencedata"))
        if e.verdict == CORROBORATED}
    assert len(supported) == 11


# ---------------------------------------------------------------------------
# Section 20 -- empty, optional and absent nested collections
# ---------------------------------------------------------------------------


def test_the_real_elexon_nested_collection_is_present_on_one_record_in_four():
    """Section 20, from real data rather than a fixture.

    ``outageProfile`` exists on one of four REMIT events. The candidate is
    nominated all the same, because the inspector aggregates the array sites across
    records -- so a collection present on 25% of rows and one present on all of
    them produce the same candidate with no way to tell them apart.
    """
    body = real_body("elexon", "get__remit")
    structure = real_structure("elexon", "get__remit")

    per_record = [len(r.get("outageProfile") or []) for r in body["data"]]
    assert per_record == [0, 0, 0, 14]
    assert sum(1 for n in per_record if n) == 1

    inner = structure.candidates[1]
    assert inner.count == 14  # the total, with the 3/4 absence invisible in it
    assert containments(structure)[0].inner == inner.path


def test_an_empty_nested_collection_still_shows_the_containment():
    """Section 20. Present and empty keeps the relation observable."""
    structure = inspect_body({"data": [{"id": 1, "children": []},
                                       {"id": 2, "children": []}]})
    inner = next(c for c in structure.candidates if c.path == "$.data[].children")
    assert inner.kind == "empty_array" and inner.count == 0
    assert [(c.outer, c.inner) for c in containments(structure)] == [
        ("$.data", "$.data[].children")
    ]


def test_an_absent_nested_collection_makes_the_containment_unobservable():
    """Section 20, and the limitation it demands be recorded explicitly.

    Remove the key entirely and the candidate vanishes, so the relation vanishes
    with it. Structural absence in one response is not evidence that the
    relationship does not exist -- the Elexon records that returned no
    ``outageProfile`` are the same endpoint as the one that returned fourteen.
    """
    absent = inspect_body({"data": [{"id": 1}, {"id": 2}]})
    assert [c.path for c in absent.candidates] == ["$.data"]
    assert containments(absent) == []

    present = inspect_body({"data": [{"id": 1, "children": [{"c": 1}, {"c": 2}]},
                                     {"id": 2}]})
    assert [(c.outer, c.inner) for c in containments(present)] == [
        ("$.data", "$.data[].children")
    ]
    # One record carrying it is enough to make the relation visible; zero is not,
    # and the two responses come from the same endpoint.


# ---------------------------------------------------------------------------
# Sections 16, 17 -- containment against the earlier evidence types
# ---------------------------------------------------------------------------


def test_documentation_already_encoded_the_containment_nobody_read():
    """Section 16. Containment is not a new evidence *source*.

    Both real specifications declare the nested array and its fields in the same
    notation, so the relation was legible from documentation alone before any
    response was fetched. What Phase 3.5 adds is not information -- it is the first
    thing that computes a relation both existing sources already carried.
    """
    for api_id, endpoint_id, outer, inner in (
        ("open_charge_map", "get__poi", "$", "$[].Connections"),
        ("elexon", "get__remit", "$.data", "$.data[].outageProfile"),
    ):
        declared = set(documented(api_id, endpoint_id))
        assert f"{outer}[]" in declared
        assert f"{inner}[]" in declared
        assert any(p.startswith(f"{inner}[].") for p in declared)
        # The same prefix predicate works on documented paths unchanged.
        assert record_containment(outer, inner)


def test_containment_does_not_reduce_the_ambiguity_documentation_left():
    """Section 16, measured. Both candidates stay plausible on both real cases."""
    for api_id, endpoint_id in (("open_charge_map", "get__poi"),
                                ("elexon", "get__remit")):
        structure = real_structure(api_id, endpoint_id)
        supported = {e.candidate_path
                     for e in documentary_evidence(structure, documented(api_id, endpoint_id))
                     if e.verdict == CORROBORATED}
        assert len(supported) == 2

        related = containments(structure)
        assert len(related) == 1
        # Both members of the relation are documented, so containment removes
        # neither. It describes them; it does not choose between them.
        assert {related[0].outer, related[0].inner} == supported


def test_containment_persists_across_repeated_observations_where_they_exist():
    """Section 17. The relation is as stable as the candidates that carry it.

    Open Charge Map ``/poi`` was called twice and both calls show the relation.
    That is the whole of the available evidence: the other two containment
    endpoints were called once each, so persistence could not be tested on them.
    """
    per_call = recorded_bodies()["open_charge_map/get__poi"]
    assert len(per_call) == 2
    seen = {tuple((c.outer, c.inner, c.levels) for c in containments(inspect_body(b, status=200)))
            for b in per_call.values()}
    assert seen == {(("$", "$[].Connections", 1),)}

    for key in ("elexon/get__remit", "open_charge_map/get__referencedata"):
        assert len(recorded_bodies()[key]) == 1  # persistence untestable here


# ---------------------------------------------------------------------------
# Sections 26.17-19 -- earlier phases intact
# ---------------------------------------------------------------------------


def test_phase_3_2_and_3_3_and_3_4_behaviour_is_unchanged():
    """No production change, and the earlier measurements still hold."""
    import inspect as py_inspect

    from lab.bench.inspect import RecordCandidate

    assert list(py_inspect.signature(inspect_body).parameters) == [
        "body", "status", "content_type", "byte_length"
    ]
    fields = set(RecordCandidate.__dataclass_fields__)
    assert fields == {"path", "kind", "count", "score", "reason", "caveat", "keys"}
    for absent in ("contains", "contained_by", "parent", "children", "depth"):
        assert absent not in fields

    # Phase 3.2: cardinality still saturates.
    small = inspect_body({"things": [{"id": i} for i in range(20)]}).candidates[0]
    large = inspect_body({"things": [{"id": i} for i in range(2000)]}).candidates[0]
    assert small.score == large.score

    # Phase 3.3: documentation still corroborates both /poi candidates.
    poi = real_structure("open_charge_map", "get__poi")
    assert len([e for e in documentary_evidence(poi, documented("open_charge_map", "get__poi"))
                if e.verdict == CORROBORATED]) == 2


def test_phase_3_1_destination_boundary_is_still_untouched():
    """Containment invented no records[] either."""
    from lab.destinations import SourcePayload

    fields = set(SourcePayload.__dataclass_fields__)
    assert "body" in fields
    for invented in ("records", "dataset", "rows", "candidate", "containment", "parent"):
        assert invented not in fields
