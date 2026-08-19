"""The response shapes that broke the milestone-1 pipeline, as tests.

Findings 0003 §2.2 recorded a complete Open-Meteo response being read as an
empty collection, and §6.2 falsified "a record is an object in a list" against
this corpus. Each of those is a case below. The point of the tests is not that
the inspector picks the right answer -- it is that it *enumerates* the answer
with its reason, and never silently reports "no records" for a response that
plainly has some.
"""

from __future__ import annotations

from lab.bench.inspect import ParseState, compare_to_schema, inspect_body

# ---------------------------------------------------------------------------
# The four structural families that exist in the current corpus
# ---------------------------------------------------------------------------


def test_list_of_objects_is_the_top_candidate():
    body = [{"id": 1, "name": "a"}, {"id": 2, "name": "b"}]
    structure = inspect_body(body)

    best = structure.candidates[0]
    assert best.kind == "object_list"
    assert best.path == "$"
    assert best.count == 2
    assert "id" in best.keys
    # Every candidate carries a caveat: an unqualified nomination reads as a
    # finding, and this one is a convention rather than a fact.
    assert best.caveat


def test_object_containing_a_list():
    body = {"count": 2, "next": None, "results": [{"id": 1}, {"id": 2}]}
    structure = inspect_body(body)

    best = structure.candidates[0]
    assert best.kind == "object_list"
    assert best.path == "$.results"
    assert structure.envelope_keys == ["count", "next"]
    assert any("envelope-shaped" in note for note in structure.notes)


def test_columnar_parallel_arrays_are_found_not_missed():
    """Open-Meteo. The response that Findings 0003 read as empty."""
    body = {
        "latitude": 52.52,
        "hourly": {
            "time": ["2026-08-09T00:00", "2026-08-09T01:00", "2026-08-09T02:00"],
            "temperature_2m": [17.1, 16.8, 16.4],
        },
    }
    structure = inspect_body(body)

    assert structure.columnar, "parallel arrays under one object were not detected"
    group = structure.columnar[0]
    assert group.parent == "$.hourly"
    assert group.columns == ["temperature_2m", "time"]
    assert group.length == 3
    assert group.time_column == "time"

    best = structure.candidates[0]
    assert best.kind == "columnar"
    assert best.count == 3
    # The risk has to travel with the nomination: alignment is asserted by
    # nothing in the payload, and a misalignment is undetectable from it.
    assert "positional" in best.caveat


def test_positional_tuples_are_found_and_their_field_names_are_not_invented():
    """SMARD. ``[[epoch, value], ...]`` with no key anywhere."""
    body = {"meta": {}, "series": [[1786312800000, 41.5], [1786316400000, None]]}
    structure = inspect_body(body)

    assert [site.path for site in structure.positional] == ["$.series"]
    best = structure.candidates[0]
    assert best.kind == "positional_tuple"
    assert best.count == 2
    assert best.keys == ["[0]", "[1]"]
    assert "positions have no names" in best.caveat
    # Position 1 held a number and a null: reported as both, not collapsed.
    assert "null|number" in best.reason


def test_empty_array_is_not_the_same_as_no_records():
    """Elexon. ``{"data": []}`` must not read as a single object."""
    structure = inspect_body({"data": []})

    best = structure.candidates[0]
    assert best.kind == "empty_array"
    assert best.path == "$.data"
    assert best.count == 0


def test_deeply_nested_records_are_reached():
    body = {"a": {"b": {"c": {"items": [{"x": 1}, {"x": 2}, {"x": 3}]}}}}
    structure = inspect_body(body)

    assert structure.candidates[0].path == "$.a.b.c.items"
    assert structure.candidates[0].count == 3


def test_single_object_is_a_candidate_rather_than_nothing():
    """A single-resource endpoint returns one record, not zero."""
    structure = inspect_body({"id": 7, "name": "thing"})

    assert structure.candidates[0].kind == "single_object"
    assert structure.candidates[0].count == 1
    assert "single resource" in structure.candidates[0].caveat


# ---------------------------------------------------------------------------
# Responses that are not records at all
# ---------------------------------------------------------------------------


def test_empty_body_says_so_and_nominates_nothing():
    structure = inspect_body({})

    assert structure.empty
    assert structure.candidates == []
    assert any("no record candidate" in n for n in structure.notes)
    assert any("empty result set" in n for n in structure.notes)


def test_a_scalar_at_the_root_does_not_crash_or_invent_records():
    structure = inspect_body(42)

    assert structure.top_level_type == "integer"
    assert structure.candidates == []


def test_mixed_type_array_is_not_reported_as_a_record_list():
    structure = inspect_body([1, "two", {"three": 3}])

    site = structure.arrays[0]
    assert not site.homogeneous
    # One object among scalars does not make this a list of records.
    assert not site.is_object_list


def test_close_candidates_are_flagged_rather_than_silently_ranked():
    body = {"alpha": [{"id": 1}, {"id": 2}], "beta": [{"id": 3}, {"id": 4}]}
    structure = inspect_body(body)

    assert len(structure.candidates) >= 2
    assert any("close" in note for note in structure.notes)


# ---------------------------------------------------------------------------
# Schema comparison reports a difference, never a verdict
# ---------------------------------------------------------------------------


def test_schema_comparison_reports_both_directions():
    structure = inspect_body({"id": 1, "extra": "undocumented"})
    result = compare_to_schema(structure, ["$.id", "$.missing"])

    assert result["in_both"] == ["$.id"]
    assert result["documented_not_observed"] == ["$.missing"]
    assert result["observed_not_documented"] == ["$.extra"]
    assert 0 < result["agreement_ratio"] < 1


def test_schema_comparison_of_nothing_against_nothing_is_none_not_zero():
    """Zero agreement and no data to agree about are different facts."""
    result = compare_to_schema(inspect_body({}), [])
    assert result["agreement_ratio"] is None


def test_parse_state_is_reported_for_non_json():
    structure = inspect_body({"ok": True}, content_type="application/json")
    assert structure.parse_state == ParseState.JSON


def test_a_204_is_an_answer_and_an_empty_200_is_not():
    """Nager.Date returns 204 to mean "no". That is content, not its absence."""
    from lab.bench.inspect import inspect_interaction
    from tests.test_bench_inspect_helpers import interaction_with

    no_content = inspect_interaction(interaction_with(status=204, body=b""))
    assert any("documented answer" in note for note in no_content.notes)

    empty_ok = inspect_interaction(interaction_with(status=200, body=b""))
    assert any("promised content and sent none" in note for note in empty_ok.notes)


def test_valid_json_dropped_for_size_is_not_reported_as_non_json():
    """"We chose not to store it" is not "we could not understand it"."""
    from lab.bench.inspect import ParseState, inspect_interaction
    from tests.test_bench_inspect_helpers import interaction_with

    big = b'[' + b','.join(b'{"id":%d}' % i for i in range(200_000)) + b']'
    structure = inspect_interaction(interaction_with(status=200, body=big))

    assert structure.parse_state == ParseState.OVERSIZED
    assert structure.empty_verdict()["verdict"] == "not_inspected"
    assert "laboratory limit" in " ".join(structure.notes)
    # And it must not be confused with a provider that returned nothing.
    assert structure.empty_verdict()["verdict"] != "provider_returned_no_records"


def test_a_genuinely_non_json_body_still_reports_as_such():
    from lab.bench.inspect import ParseState, inspect_interaction
    from tests.test_bench_inspect_helpers import interaction_with

    s = inspect_interaction(
        interaction_with(status=403, body=b"API key required", content_type="text/plain"))
    assert s.parse_state == ParseState.NOT_JSON
    assert s.empty_verdict()["verdict"] == "not_applicable"
