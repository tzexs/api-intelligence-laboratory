"""Phase 3.2: when does a candidate become an ingestible dataset?

An experiment. Its output is evidence, and the assertions below are the
measurements — each one records what the *current* system does, so that a later
change to the inspector has to argue with a number rather than with a memory.

Nothing here builds a Dataset model. Where the current code cannot express
something the brief asks about, the test says so in its name and asserts the
absence, rather than inventing the thing it is missing.

The three findings that mattered most, asserted rather than described:

:func:`test_the_score_conflates_three_incommensurable_things` — the ranking adds
depth, name convention and row count into one integer. None of the three is
evidence about what the endpoint is *about*.

:func:`test_cardinality_saturates_so_two_collections_cannot_be_separated` — the
row-count term caps at 20, so a 250-row collection and a 43-row one score
identically. The tie in Open Charge Map's real `referencedata` response is not
bad luck; it is arithmetic.

:func:`test_identical_structure_under_different_endpoint_semantics_is_identical`
— the inspector cannot tell a customer list from a dashboard metric list,
because nothing in the body distinguishes them. That is the boundary.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from lab.bench.inspect import ENVELOPE_KEYS, inspect_body

# ---------------------------------------------------------------------------
# The controlled cases
# ---------------------------------------------------------------------------

CASE_A = {"data": [{"id": 1, "name": "Alice"}, {"id": 2, "name": "Bob"}]}
CASE_B = {"results": [{"id": 1}, {"id": 2}], "metadata": {"page": 1, "total": 2}}
CASE_C = {"data": {"customers": [{"id": 1}, {"id": 2}],
                   "subscriptions": [{"id": 10}, {"id": 20}]}}
CASE_D = {"customer": {"id": 1, "name": "Alice"}}
CASE_E = {"response": {"payload": {"items": [{"id": 1}, {"id": 2}]}}}
CASE_F = {"items": [{"id": 1, "name": "Alice"}],
          "related_items": [{"id": 10, "name": "Subscription"}]}
CASE_G = {"status": "ok", "message": "operation completed", "count": 0}
CASE_H = {"total": 42}
CASE_I = {"data": []}
CASE_J = {"data": [{"id": 1, "value": 100}, {"id": 2, "value": 200}],
          "summary": [{"id": 1, "value": 300}]}

CASES = {
    "A obvious object list": CASE_A,
    "B results + metadata": CASE_B,
    "C multiple collections": CASE_C,
    "D single entity": CASE_D,
    "E deeply nested": CASE_E,
    "F similar siblings": CASE_F,
    "G no dataset": CASE_G,
    "H scalar": CASE_H,
    "I empty collection": CASE_I,
    "J ambiguous lists": CASE_J,
}


def candidates(body):
    return inspect_body(body).candidates


def top(body):
    found = candidates(body)
    return found[0] if found else None


# ---------------------------------------------------------------------------
# Cases A–J: what the inspector actually reports
# ---------------------------------------------------------------------------


def test_case_a_finds_the_obvious_list_but_does_not_call_it_the_dataset():
    found = candidates(CASE_A)
    assert [c.path for c in found] == ["$.data"]
    assert found[0].kind == "object_list"
    assert found[0].count == 2
    # The caveat is the system refusing to promote it, in its own words.
    assert "not evidence that these objects are the records" in found[0].caveat


def test_case_b_does_not_nominate_metadata_but_cannot_say_why_it_did_not():
    """`metadata` is skipped because it is not an array — not because it is meta.

    A metadata block that happened to be a list of objects IS nominated, on
    exactly the same terms as the records. The exclusion in case B is structural
    luck, not an understanding of what metadata is.
    """
    found = candidates(CASE_B)
    assert [c.path for c in found] == ["$.results"]

    metadata_as_a_list = {"results": [{"id": 1}],
                          "metadata": [{"page": 1}, {"page": 2}]}
    both = candidates(metadata_as_a_list)
    assert {c.path for c in both} == {"$.results", "$.metadata"}

    # `results` still wins — but only because its NAME is worth +10, which is
    # ten rows. Measured: the envelope word outranks the extra row by nine.
    by_path = {c.path: c.score for c in both}
    assert by_path["$.results"] - by_path["$.metadata"] == 9

    # Rename them and the ranking inverts, with the data unchanged.
    inverted = candidates({"customers": [{"id": 1}],
                           "data": [{"page": 1}, {"page": 2}]})
    assert inverted[0].path == "$.data"


def test_case_c_reports_both_collections_and_ranks_them_by_nothing_meaningful():
    found = candidates(CASE_C)
    lists = [c for c in found if c.kind == "object_list"]
    assert {c.path for c in lists} == {"$.data.customers", "$.data.subscriptions"}
    # Equal depth, equal count: the scores tie, and the order is the tiebreak
    # on path name. Alphabetical order is not evidence.
    assert len({c.score for c in lists}) == 1
    assert [c.path for c in lists] == sorted(c.path for c in lists)


def test_two_unrelated_collections_of_equal_length_are_nominated_as_one_table():
    """The sharpest finding of the experiment, and it was not predicted.

    Case C's customers and subscriptions happen to have two rows each, so the
    columnar detector nominates their PARENT as a single table: customer 1
    paired with subscription 10 by position, customer 2 with subscription 20.
    Nothing in the response asserts that pairing and nothing would reveal it as
    wrong — which is exactly what the columnar caveat says, fired here on data
    where the pairing is meaningless.

    The trigger is coincidence of length alone. Add one subscription and the
    nomination vanishes.
    """
    found = candidates(CASE_C)
    columnar = [c for c in found if c.kind == "columnar"]
    assert len(columnar) == 1
    assert columnar[0].path == "$.data"
    assert "equal length 2" in columnar[0].reason
    assert "positional across parallel arrays" in columnar[0].caveat

    uneven = {"data": {"customers": [{"id": 1}, {"id": 2}],
                       "subscriptions": [{"id": 10}, {"id": 20}, {"id": 30}]}}
    assert not [c for c in candidates(uneven) if c.kind == "columnar"]


def test_case_d_nominates_a_single_object_at_the_lowest_score_in_the_system():
    """A single entity is a candidate, and the score says how weak the nomination is."""
    found = candidates(CASE_D)
    assert len(found) == 1
    assert found[0].kind == "single_object"
    assert found[0].path == "$"
    assert found[0].score == 40  # every array-shaped candidate outranks it


def test_case_e_finds_the_nested_list_and_penalises_it_for_depth():
    found = candidates(CASE_E)
    assert [c.path for c in found] == ["$.response.payload.items"]
    # Two levels of nesting cost 10 points, which is the only thing depth means
    # here: not "less likely to be the data", just "further down".
    shallow = top({"items": [{"id": 1}, {"id": 2}]})
    assert found[0].score == shallow.score - 10


def test_case_f_cannot_distinguish_an_entity_from_its_related_entities():
    found = candidates(CASE_F)
    assert {c.path for c in found} == {"$.items", "$.related_items"}
    # `items` wins by 10 points — and only because the word is in ENVELOPE_KEYS.
    by_path = {c.path: c.score for c in found}
    assert by_path["$.items"] - by_path["$.related_items"] == 10
    assert "items" in ENVELOPE_KEYS and "related_items" not in ENVELOPE_KEYS


def test_case_g_reports_a_weak_single_object_rather_than_no_dataset():
    """The system does NOT conclude "there is no dataset here".

    It nominates the envelope itself at score 40. That is a limitation worth
    stating plainly: an operation-status response is structurally
    indistinguishable from a one-row entity response.
    """
    found = candidates(CASE_G)
    assert len(found) == 1
    assert found[0].kind == "single_object"
    assert found[0].keys == ["count", "message", "status"]


def test_case_h_does_not_invent_records_from_a_scalar():
    found = candidates(CASE_H)
    assert len(found) == 1
    assert found[0].kind == "single_object"
    assert found[0].count == 1  # one object, not 42 rows
    assert found[0].score == 40


def test_case_i_keeps_an_empty_collection_as_a_shape():
    """Present and empty is not the same fact as absent."""
    found = candidates(CASE_I)
    assert [c.kind for c in found] == ["empty_array"]
    assert found[0].count == 0
    assert "matched nothing look identical" in found[0].caveat
    # And it is distinguishable from a response with no array at all.
    assert candidates({"status": "ok"})[0].kind == "single_object"


def test_case_j_ranks_the_larger_list_first_on_size_alone():
    found = candidates(CASE_J)
    assert [c.path for c in found] == ["$.data", "$.summary"]
    by_path = {c.path: c.score for c in found}
    # +10 for the envelope word, +1 for the extra row. Neither is semantic.
    assert by_path["$.data"] - by_path["$.summary"] == 11


# ---------------------------------------------------------------------------
# What the score is actually made of
# ---------------------------------------------------------------------------


def test_the_score_conflates_three_incommensurable_things():
    """Depth, name convention and row count, added together.

    None of the three is evidence about what the endpoint is about, and adding
    them means a strong signal of one kind is silently tradeable against a weak
    signal of another.
    """
    base = top({"things": [{"id": 1}]}).score

    # 1. name convention alone moves it
    assert top({"data": [{"id": 1}]}).score == base + 10
    # 2. depth alone moves it
    assert top({"a": {"things": [{"id": 1}]}}).score == base - 5
    # 3. row count alone moves it
    assert top({"things": [{"id": i} for i in range(5)]}).score == base + 4

    # And they are interchangeable: a badly-named shallow list ties with a
    # well-named deeper one. The number cannot say which reason it came from.
    assert top({"widgets": [{"id": 1}]}).score == top({"a": {"a": {"data": [{"id": 1}]}}}).score


def test_cardinality_saturates_so_two_collections_cannot_be_separated():
    """The row-count term caps at 20.

    Open Charge Map's real `referencedata` response returns sixteen sibling
    collections; the two largest hold 43 and 250 rows and score identically at
    115. That tie is arithmetic, not bad luck, and no amount of extra data
    breaks it.
    """
    small = top({"things": [{"id": i} for i in range(20)]})
    large = top({"things": [{"id": i} for i in range(2000)]})
    assert small.score == large.score
    assert small.count == 20 and large.count == 2000  # the count itself is kept


def test_ranking_is_not_selection_and_the_top_candidate_can_be_wrong():
    """A single response where the highest score is the metadata."""
    body = {"customers": [{"id": 1}],
            "data": [{"page": 1}, {"page": 2}, {"page": 3}]}
    found = candidates(body)
    assert found[0].path == "$.data"        # wins: envelope word + more rows
    assert found[1].path == "$.customers"   # the entity the endpoint is named for


# ---------------------------------------------------------------------------
# §6 endpoint semantics · §7 documentation · §8 repetition
# ---------------------------------------------------------------------------


def test_identical_structure_under_different_endpoint_semantics_is_identical():
    """GET /customers and GET /dashboard/summary, structurally indistinguishable.

    The inspector sees a body. It is not given the path, the operation id, the
    summary or the schema, so two responses meaning entirely different things
    produce byte-identical findings. Endpoint semantics cannot be *ignored* by
    the inspector — they are not available to it.
    """
    customers = {"data": [{"id": 1}, {"id": 2}]}
    dashboard = {"data": [{"metric": "revenue", "value": 100},
                          {"metric": "cost", "value": 40}]}

    a, b = top(customers), top(dashboard)
    assert (a.path, a.kind, a.count, a.score) == (b.path, b.kind, b.count, b.score)
    assert a.keys != b.keys  # the only difference, and it is not interpreted


def test_documentation_is_not_available_to_the_inspector_at_all():
    """`inspect_body` takes a body. There is nowhere to put documentation.

    Recorded as a limitation rather than fixed: the brief asks how much
    documentation reduces uncertainty, and the answer from this experiment is
    that the current inspection layer cannot receive it, so it reduces nothing
    *here*. Documented field paths exist elsewhere — on the endpoint definition
    — and comparing them is a separate step nothing performs today.
    """
    import inspect as py_inspect

    signature = py_inspect.signature(inspect_body)
    assert list(signature.parameters) == ["body", "status", "content_type", "byte_length"]
    # Nothing about the endpoint, the specification or the documented field
    # paths can reach it, so none of them can reduce uncertainty here.
    for absent in ("endpoint", "spec", "documented", "schema", "operation"):
        assert absent not in signature.parameters


def test_repeated_identical_responses_produce_identical_findings():
    """Repetition adds nothing today.

    Each response is inspected alone. Three pages agreeing that `$.data` holds
    the rows produce three separate, unrelated nominations — the agreement is
    real evidence and the system has nowhere to record it.
    """
    pages = [{"data": [{"id": i}]} for i in range(1, 4)]
    results = [top(p) for p in pages]
    assert len({(r.path, r.kind, r.score) for r in results}) == 1
    # And nothing anywhere counts how many times the nomination recurred.
    assert not any(hasattr(r, attr) for r in results
                   for attr in ("observations", "seen", "occurrences"))


def test_pagination_does_not_strengthen_a_candidate_in_the_current_model():
    """A second page with the same shape is not linked to the first."""
    page1 = top({"data": [{"id": 1}], "next": "cursor-a"})
    page2 = top({"data": [{"id": 2}], "next": "cursor-b"})
    assert page1.score == page2.score
    assert page1.path == page2.path == "$.data"


# ---------------------------------------------------------------------------
# What the current model cannot express (§17: report, do not redesign)
# ---------------------------------------------------------------------------


def test_there_is_no_way_to_record_a_selection():
    """No field marks a candidate as chosen, confirmed, or rejected.

    Reported, not fixed. The brief asks for the smallest representation of a
    selection *if the experiment requires one*; this asserts the current
    absence so the gap is a measurement rather than an impression.
    """
    from lab.bench.inspect import RecordCandidate

    fields = set(RecordCandidate.__dataclass_fields__)
    assert fields == {"path", "kind", "count", "score", "reason", "caveat", "keys"}
    for absent in ("selected", "confirmed", "chosen", "dataset", "confidence"):
        assert absent not in fields


def test_there_is_no_way_to_record_conflicting_evidence():
    """A candidate carries one caveat, not a set of competing signals.

    So "the document says `data`, the runtime suggests `items`" has no
    representation. Both would simply be two candidates with scores, and which
    one documentation supported would be lost.
    """
    from lab.bench.inspect import RecordCandidate

    candidate = RecordCandidate(path="$", kind="object_list", count=1, score=1,
                                reason="r", caveat="c")
    assert isinstance(candidate.caveat, str)
    assert not hasattr(candidate, "evidence")
    assert not hasattr(candidate, "sources")


def test_every_candidate_carries_its_caveat_in_every_case():
    """The one thing the system does unconditionally, across all ten cases."""
    for label, body in CASES.items():
        for candidate in candidates(body):
            assert candidate.caveat, f"{label}: {candidate.path} has no caveat"
            assert candidate.reason, f"{label}: {candidate.path} has no reason"


def test_no_case_produces_zero_candidates_when_the_body_parses():
    """Including case G, where the honest answer might be "none".

    The system always nominates something for a parsed object. Whether that is
    right is the open question; that it is the current behaviour is the
    measurement.
    """
    for label, body in CASES.items():
        assert candidates(body), f"{label} produced no candidate at all"


# ---------------------------------------------------------------------------
# Phase 3.1 must not regress
# ---------------------------------------------------------------------------


def test_the_boundary_still_transports_a_recorded_response(root: Path):
    """Phase 3.1's finding is unchanged: no records[] exists at the boundary."""
    from lab.destinations import SourcePayload

    fields = set(SourcePayload.__dataclass_fields__)
    assert "body" in fields
    for invented in ("records", "dataset", "rows", "candidate"):
        assert invented not in fields


@pytest.mark.parametrize("label", list(CASES))
def test_every_case_is_json_serialisable_as_a_source_payload(label: str):
    """Whatever the inspector concludes, the body still crosses unchanged."""
    body = CASES[label]
    assert json.loads(json.dumps(body)) == body
