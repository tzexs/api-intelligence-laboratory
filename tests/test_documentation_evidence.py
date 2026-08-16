"""Phase 3.3: can documented schema paths say which candidate is the dataset?

An experiment, in the Phase 3.2 idiom: every assertion is a *measurement* of what
the current system does, so a later change has to argue with a number.

Nothing here is production code and nothing here is imported by production code.
The laboratory already owns both halves of the comparison --
:meth:`EndpointDefinition.documented_field_paths` produces documented paths and
:func:`inspect_body` produces observed ones, both in ``lab.core.paths``
notation -- so this file adds no parser, no resolver, no schema representation
and no score. It adds one relation nothing computes today:

    a RecordCandidate names an array PATH; documentation names FIELD paths.
    ``$.data`` and ``$.data[].id`` are already comparable. Nothing compares them.

:func:`documentary_evidence` is that relation and is deliberately verdict-shaped
rather than numeric (brief section 14): documentation is recorded *beside* the
structural score, never added to it, because Phase 3.2 measured what happens when
incommensurable signals are summed.

The three findings that mattered most, asserted rather than described:

:func:`test_real_referencedata_documentation_reduces_sixteen_to_eleven` -- on real
Open Charge Map data, documentation eliminates five of sixteen candidates and
leaves eleven, four of which remain tied at the top structural score. Ambiguity
falls; it does not resolve.

:func:`test_documentation_exposes_the_false_columnar_when_it_declares_one_array`
and :func:`test_documentation_cannot_refute_the_false_columnar_when_both_are_declared`
-- documentation refutes the Phase 3.2 columnar false positive only when it
happens to omit one of the two arrays. When both are documented it corroborates
the pairing, because a schema declares *structure* and row identity is not
structure.

:func:`test_the_documented_record_location_being_absent_is_not_distinguishable`
-- when documentation and runtime disagree about where the records live, the
existing comparison flattens "the record location is missing" and "an optional
field is missing" into one undifferentiated list.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest

from lab.bench.inspect import RecordCandidate, Structure, compare_to_schema, inspect_body
from lab.bench.registry import load_endpoint
from tests.conftest import REPO_ROOT

# ---------------------------------------------------------------------------
# The relation under test -- experiment-local, by section 21 and 24
# ---------------------------------------------------------------------------

#: Documentation corroborates the shape the candidate claims.
CORROBORATED = "corroborated"
#: The path is documented, but not at the shape the candidate claims -- declared
#: without an array marker, or without any field beneath it. Not the same fact as
#: silence, and specifically not a refutation.
DECLARED_WITHOUT_SHAPE = "declared_without_shape"
#: Documentation says nothing about this path at all.
UNDOCUMENTED = "undocumented"


@dataclass(frozen=True)
class DocumentaryEvidence:
    """What documentation says about one candidate. Never a score.

    Carries the paths the verdict was reached from, so the verdict is auditable
    rather than asserted -- the same reason ``RecordCandidate`` carries a reason
    and a caveat.
    """

    candidate_path: str
    kind: str
    verdict: str
    #: The documented path(s) that establish the shape, when any do.
    shape_paths: tuple[str, ...]
    documented_fields: tuple[str, ...]
    observed_fields: tuple[str, ...]

    @property
    def agreeing_fields(self) -> tuple[str, ...]:
        return tuple(sorted(set(self.documented_fields) & set(self.observed_fields)))


def _under(paths: set[str], prefix: str) -> tuple[str, ...]:
    return tuple(sorted(p for p in paths if p.startswith(prefix)))


def documentary_evidence(
    structure: Structure, documented_paths: list[str]
) -> list[DocumentaryEvidence]:
    """Per candidate, what the documentation declares at that candidate's shape.

    The rule differs by kind because the kinds claim different things, and a
    single blunt prefix test would score them against a claim they never made:

    ``object_list`` / ``empty_array``
        claims an array at ``P`` holding objects. Documentation corroborates when
        it declares ``P[]`` *and* at least one ``P[].field``.
    ``columnar``
        claims that two or more sibling arrays under ``P`` are parallel columns
        of one table. Documentation corroborates when it declares two or more
        ``P.column[]``. One is not enough: one array is not a parallel pair.
    ``positional_tuple``
        claims an array of fixed-width arrays. Documentation corroborates when it
        declares ``P[][]``.
    ``single_object``
        claims the object at ``P`` is the record. Documentation corroborates when
        it declares any field directly beneath ``P``.

    Note the asymmetry this cannot avoid: ``$`` is never itself a documented path
    -- neither the schema walker nor the response walker emits the root -- so a
    root candidate is judged only on what lies beneath it.
    """
    documented = set(documented_paths)
    observed = set(structure.field_paths)
    out: list[DocumentaryEvidence] = []

    for candidate in structure.candidates:
        path = candidate.path
        element = f"{path}[]"
        field_prefix = f"{element}."

        if candidate.kind == "columnar":
            declared = tuple(
                f"{path}.{column}[]"
                for column in candidate.keys
                if f"{path}.{column}[]" in documented
            )
            doc_fields = tuple(sorted(declared))
            obs_fields = tuple(sorted(f"{path}.{c}[]" for c in candidate.keys))
            if len(declared) >= 2:
                verdict = CORROBORATED
            elif declared or path in documented:
                verdict = DECLARED_WITHOUT_SHAPE
            else:
                verdict = UNDOCUMENTED
            out.append(
                DocumentaryEvidence(path, candidate.kind, verdict, declared, doc_fields, obs_fields)
            )
            continue

        if candidate.kind == "single_object":
            prefix = f"{path}." if path != "$" else "$."
            doc_fields = _under(documented, prefix)
            obs_fields = _under(observed, prefix)
            verdict = CORROBORATED if doc_fields else UNDOCUMENTED
            out.append(
                DocumentaryEvidence(path, candidate.kind, verdict, doc_fields[:1],
                                    doc_fields, obs_fields)
            )
            continue

        if candidate.kind == "positional_tuple":
            inner = f"{element}[]"
            doc_fields = _under(documented, inner)
            obs_fields = _under(observed, inner)
            if inner in documented:
                verdict = CORROBORATED
            elif element in documented or path in documented:
                verdict = DECLARED_WITHOUT_SHAPE
            else:
                verdict = UNDOCUMENTED
            shape = (inner,) if inner in documented else ()
            out.append(
                DocumentaryEvidence(path, candidate.kind, verdict, shape, doc_fields, obs_fields)
            )
            continue

        # object_list and empty_array
        doc_fields = _under(documented, field_prefix)
        obs_fields = _under(observed, field_prefix)
        if element in documented and doc_fields:
            verdict = CORROBORATED
            shape = (element,)
        elif element in documented or path in documented:
            verdict = DECLARED_WITHOUT_SHAPE
            shape = (element,) if element in documented else (path,)
        else:
            verdict = UNDOCUMENTED
            shape = ()
        out.append(
            DocumentaryEvidence(path, candidate.kind, verdict, shape, doc_fields, obs_fields)
        )

    return out


def corroborated(structure: Structure, documented: list[str]) -> list[str]:
    return [e.candidate_path for e in documentary_evidence(structure, documented)
            if e.verdict == CORROBORATED]


def top_tier(structure: Structure) -> list[str]:
    """Candidates the structural score cannot separate from the winner.

    ``inspect_body`` itself uses "within 10" as the threshold at which it warns
    that choosing needs a human, so the same threshold is used here rather than a
    new one invented for the experiment.
    """
    if not structure.candidates:
        return []
    best = structure.candidates[0].score
    return [c.path for c in structure.candidates if best - c.score <= 10]


# ---------------------------------------------------------------------------
# Section 12 -- the Phase 3.2 cases, now with documentation
# ---------------------------------------------------------------------------

CASE_A = {"data": [{"id": 1, "name": "Alice"}, {"id": 2, "name": "Bob"}]}
CASE_C = {"data": {"customers": [{"id": 1}, {"id": 2}],
                   "subscriptions": [{"id": 10}, {"id": 20}]}}
CASE_F = {"items": [{"id": 1, "name": "Alice"}],
          "related_items": [{"id": 10, "name": "Subscription"}]}
CASE_J = {"data": [{"id": 1, "value": 100}, {"id": 2, "value": 200}],
          "summary": [{"id": 1, "value": 300}]}

DOC_A = ["$.data", "$.data[]", "$.data[].id", "$.data[].name"]
DOC_C_CUSTOMERS_ONLY = ["$.data", "$.data.customers", "$.data.customers[]",
                        "$.data.customers[].id"]
DOC_C_BOTH = DOC_C_CUSTOMERS_ONLY + ["$.data.subscriptions", "$.data.subscriptions[]",
                                     "$.data.subscriptions[].id"]
DOC_F_RELATED_ONLY = ["$.related_items", "$.related_items[]",
                      "$.related_items[].id", "$.related_items[].name"]
DOC_J_SUMMARY_ONLY = ["$.summary", "$.summary[]", "$.summary[].id", "$.summary[].value"]


def test_case_a_documentation_corroborates_the_only_candidate():
    """Section 15. The agreement is real, and it selects nothing that was contested."""
    structure = inspect_body(CASE_A)
    assert [c.path for c in structure.candidates] == ["$.data"]

    evidence = documentary_evidence(structure, DOC_A)
    assert len(evidence) == 1
    assert evidence[0].verdict == CORROBORATED
    assert evidence[0].shape_paths == ("$.data[]",)
    assert evidence[0].documented_fields == ("$.data[].id", "$.data[].name")
    assert evidence[0].agreeing_fields == ("$.data[].id", "$.data[].name")

    # Ambiguity was already 1. Documentation confirmed a candidate that had no
    # rival, which is the weakest possible demonstration of its value and worth
    # recording as such: agreement is not the same as disambiguation.
    assert len(top_tier(structure)) == 1
    assert corroborated(structure, DOC_A) == ["$.data"]


def test_case_c_documentation_names_one_of_two_structurally_tied_collections():
    """Section 12 case C, section 16. The tie Phase 3.2 measured is broken.

    ``customers`` and ``subscriptions`` score identically -- Phase 3.2 asserted
    that the order between them is alphabetical, which is not evidence.
    Documentation that declares only ``customers`` separates them.
    """
    structure = inspect_body(CASE_C)
    lists = [c for c in structure.candidates if c.kind == "object_list"]
    assert {c.path for c in lists} == {"$.data.customers", "$.data.subscriptions"}
    assert len({c.score for c in lists}) == 1  # the Phase 3.2 tie, unchanged

    by_path = {e.candidate_path: e for e in documentary_evidence(structure, DOC_C_CUSTOMERS_ONLY)}
    assert by_path["$.data.customers"].verdict == CORROBORATED
    assert by_path["$.data.subscriptions"].verdict == UNDOCUMENTED

    # Measured: three candidates before, one corroborated after.
    assert len(structure.candidates) == 3
    assert corroborated(structure, DOC_C_CUSTOMERS_ONLY) == ["$.data.customers"]


def test_documentation_exposes_the_false_columnar_when_it_declares_one_array():
    """Section 12 case C, section 26.3. The Phase 3.2 false positive, refuted.

    The columnar candidate at ``$.data`` pairs customer 1 with subscription 10 by
    position. Documentation that declares only ``$.data.customers[]`` declares one
    array where the columnar claim needs two, so the claim is not corroborated --
    and the refutation is structural rather than a heuristic added to hide it.
    """
    structure = inspect_body(CASE_C)
    columnar = [c for c in structure.candidates if c.kind == "columnar"]
    assert len(columnar) == 1 and columnar[0].path == "$.data"

    evidence = {e.candidate_path: e for e in documentary_evidence(structure, DOC_C_CUSTOMERS_ONLY)}
    assert evidence["$.data"].verdict == DECLARED_WITHOUT_SHAPE
    assert evidence["$.data"].shape_paths == ("$.data.customers[]",)
    assert "$.data" not in corroborated(structure, DOC_C_CUSTOMERS_ONLY)

    # The candidate is not removed. It is still nominated, still scored 85, and
    # documentation sits beside that number rather than inside it.
    assert columnar[0].score == 85


def test_documentation_cannot_refute_the_false_columnar_when_both_are_declared():
    """The limit of documentary evidence, and the most important measurement here.

    Document both collections -- which is what a real specification for this
    response would do -- and the columnar pairing is *corroborated*: two declared
    sibling arrays under one object is exactly the shape the candidate claims.

    A schema declares structure. That customers[i] and subscriptions[i] are one
    row is a statement about row identity, and no schema path can carry it. So
    documentation refutes this false positive only by accident of omission.
    """
    structure = inspect_body(CASE_C)
    evidence = {e.candidate_path: e for e in documentary_evidence(structure, DOC_C_BOTH)}

    assert evidence["$.data"].verdict == CORROBORATED
    assert evidence["$.data"].shape_paths == ("$.data.customers[]", "$.data.subscriptions[]")

    # And now documentation corroborates all three candidates, so ambiguity is
    # back where it started -- worse, the false pairing is now supported.
    assert set(corroborated(structure, DOC_C_BOTH)) == {
        "$.data", "$.data.customers", "$.data.subscriptions"
    }


def test_case_f_documentation_outranks_the_envelope_word():
    """Section 12 case F. Documentation contradicts the name-based ranking.

    Phase 3.2 measured that ``items`` beats ``related_items`` by ten points for no
    reason but the word. Document ``related_items`` alone and the two forms of
    evidence point opposite ways -- which the experiment can now state, because
    they are kept apart.
    """
    structure = inspect_body(CASE_F)
    ranked = [c.path for c in structure.candidates]
    assert ranked == ["$.items", "$.related_items"]  # Phase 3.2 ranking, unchanged

    evidence = {e.candidate_path: e for e in documentary_evidence(structure, DOC_F_RELATED_ONLY)}
    assert evidence["$.items"].verdict == UNDOCUMENTED
    assert evidence["$.related_items"].verdict == CORROBORATED

    # The structural winner and the documented candidate are different candidates.
    assert structure.candidates[0].path == "$.items"
    assert corroborated(structure, DOC_F_RELATED_ONLY) == ["$.related_items"]
    # Nothing resolved the disagreement. Both statements are true and they
    # disagree, which is a result, not a defect.
    assert structure.candidates[0].path not in corroborated(structure, DOC_F_RELATED_ONLY)


def test_case_j_documentation_names_the_lower_ranked_list():
    """Section 12 case J. The same disagreement, on cardinality rather than name."""
    structure = inspect_body(CASE_J)
    assert [c.path for c in structure.candidates] == ["$.data", "$.summary"]

    evidence = {e.candidate_path: e for e in documentary_evidence(structure, DOC_J_SUMMARY_ONLY)}
    assert evidence["$.data"].verdict == UNDOCUMENTED
    assert evidence["$.summary"].verdict == CORROBORATED
    assert corroborated(structure, DOC_J_SUMMARY_ONLY) == ["$.summary"]


# ---------------------------------------------------------------------------
# Sections 17-19 -- where documentation stops helping
# ---------------------------------------------------------------------------


def test_documentation_matching_every_candidate_reduces_nothing():
    """Section 17. Documentation is evidence; it is not necessarily *discriminating*."""
    structure = inspect_body(CASE_J)
    everything = (DOC_J_SUMMARY_ONLY
                  + ["$.data", "$.data[]", "$.data[].id", "$.data[].value"])

    assert set(corroborated(structure, everything)) == {"$.data", "$.summary"}
    assert len(corroborated(structure, everything)) == len(structure.candidates)
    # Same number of plausible candidates before and after. The measurement is
    # zero, and zero is the finding.


def test_documentation_matching_no_candidate_leaves_the_ranking_untouched():
    """Section 26.5. Documented paths that address nothing the response contained."""
    structure = inspect_body(CASE_J)
    elsewhere = ["$.records", "$.records[]", "$.records[].id"]

    evidence = documentary_evidence(structure, elsewhere)
    assert {e.verdict for e in evidence} == {UNDOCUMENTED}
    assert corroborated(structure, elsewhere) == []
    # And the structural ranking is byte-identical to the undocumented run.
    assert [c.score for c in structure.candidates] == [
        c.score for c in inspect_body(CASE_J).candidates
    ]


def test_a_candidate_without_documentation_is_unchanged_by_its_absence():
    """Section 18. The informational value of documentation, measured as a difference.

    The same response, inspected with and without a specification, produces the
    same candidates with the same scores. Everything documentation contributes is
    in the separate verdict -- which is the point of keeping it separate.
    """
    structure = inspect_body(CASE_A)
    with_doc = documentary_evidence(structure, DOC_A)
    without_doc = documentary_evidence(structure, [])

    # 100 base, -5 for one level of depth, +2 rows, +10 for the envelope word.
    assert [c.score for c in structure.candidates] == [107]
    assert with_doc[0].verdict == CORROBORATED
    assert without_doc[0].verdict == UNDOCUMENTED
    assert with_doc[0].candidate_path == without_doc[0].candidate_path
    # The observed side is identical; only the documented side moved.
    assert without_doc[0].documented_fields == ()
    assert with_doc[0].observed_fields == without_doc[0].observed_fields


def test_documentation_and_runtime_disagreeing_about_the_record_location():
    """Section 19, section 26.8. Documented ``$.data``, runtime ``$.results``."""
    body = {"results": [{"id": 1}]}
    structure = inspect_body(body)
    documented = ["$.data", "$.data[]", "$.data[].id"]

    assert [c.path for c in structure.candidates] == ["$.results"]
    evidence = documentary_evidence(structure, documented)
    assert evidence[0].verdict == UNDOCUMENTED
    assert corroborated(structure, documented) == []

    # The runtime nominates a location the specification does not mention, and the
    # specification names a location the runtime did not produce. Both halves are
    # visible; neither is called an error.
    comparison = compare_to_schema(structure, documented)
    assert comparison["in_both"] == []
    assert comparison["agreement_ratio"] == 0.0


def test_the_documented_record_location_being_absent_is_not_distinguishable():
    """Section 19, section 29.9. The representational limit, asserted.

    ``compare_to_schema`` returns one flat ``documented_not_observed`` list. A
    missing *record location* and a missing *optional field* land in it
    identically, so "the specification is describing a different response" and
    "this sample omitted an optional field" have the same representation.
    """
    missing_location = compare_to_schema(
        inspect_body({"results": [{"id": 1}]}), ["$.data", "$.data[]", "$.data[].id"]
    )
    missing_optional = compare_to_schema(
        inspect_body({"data": [{"id": 1}]}), ["$.data", "$.data[]", "$.data[].id",
                                              "$.data[].nickname"]
    )

    assert missing_location["documented_not_observed"] == ["$.data", "$.data[]", "$.data[].id"]
    assert missing_optional["documented_not_observed"] == ["$.data[].nickname"]

    # Both are `list[str]`, with no field marking which kind of absence this is,
    # and no severity, status or conflict anywhere in the returned mapping.
    assert set(missing_location) == set(missing_optional)
    for absent in ("conflict", "severity", "verdict", "kind", "drift", "status"):
        assert absent not in missing_location

    # The distinction is *derivable* -- one absence includes the element path
    # itself, the other does not -- but nothing in the repository derives it.
    assert "$.data[]" in missing_location["documented_not_observed"]
    assert "$.data[]" not in missing_optional["documented_not_observed"]


# ---------------------------------------------------------------------------
# Section 20 -- real recorded responses against real specifications
# ---------------------------------------------------------------------------


def _jsonl(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text("utf-8").splitlines() if line.strip()]


def real_structures(api_id: str, endpoint_id: str) -> tuple[list[Structure], list[str]]:
    """Every recorded 200 for this endpoint, with its documented paths.

    Reads the committed evidence tree and corpus. Writes nothing, and calls
    nothing over the network -- the responses were recorded by earlier phases.
    """
    endpoint_file = REPO_ROOT / "corpus" / api_id / "endpoints" / f"{endpoint_id}.yaml"
    if not endpoint_file.exists():
        pytest.skip(f"{api_id}/{endpoint_id} is not in this corpus")
    documented = load_endpoint(endpoint_file, api_id).documented_field_paths()

    api_evidence = REPO_ROOT / "evidence" / api_id
    if not api_evidence.exists():
        pytest.skip(f"no recorded evidence for {api_id}")

    structures: list[Structure] = []
    for run in sorted(p for p in api_evidence.iterdir() if p.is_dir()):
        interactions = {i["id"]: i for i in _jsonl(run / "interactions.jsonl")}
        for observation in _jsonl(run / "observations.jsonl"):
            if observation.get("endpoint_id") != endpoint_id:
                continue
            for interaction_id in observation.get("interaction_ids") or []:
                response = (interactions.get(interaction_id) or {}).get("response") or {}
                if response.get("status") == 200 and response.get("json_body") is not None:
                    structures.append(inspect_body(response["json_body"], status=200))
    if not structures:
        pytest.skip(f"no recorded 200 with a JSON body for {api_id}/{endpoint_id}")
    return structures, documented


def real_case(api_id: str, endpoint_id: str) -> tuple[Structure, list[str]]:
    """The first recorded 200, which is the sample any single-response step sees."""
    structures, documented = real_structures(api_id, endpoint_id)
    return structures[0], documented


def test_real_referencedata_documentation_reduces_sixteen_to_eleven():
    """Open Charge Map ``/referencedata``: the Phase 3.2 saturation case, documented.

    Sixteen candidates. Documentation corroborates eleven, leaves two declared
    without a usable shape, and says nothing about three. Ambiguity falls by five
    candidates and the four-way tie at the top score survives intact -- every one
    of the top four is documented, so documentation cannot break the tie that
    Phase 3.2 showed arithmetic cannot break either.
    """
    structure, documented = real_case("open_charge_map", "get__referencedata")
    assert len(structure.candidates) == 16
    assert len(documented) == 104

    evidence = documentary_evidence(structure, documented)
    verdicts = [e.verdict for e in evidence]
    assert verdicts.count(CORROBORATED) == 11
    assert verdicts.count(DECLARED_WITHOUT_SHAPE) == 2
    assert verdicts.count(UNDOCUMENTED) == 3

    # The tie Phase 3.2 attributed to cardinality saturation, unchanged: four
    # collections of 43, 250, 58 and 982 rows all score 115.
    tied = [c for c in structure.candidates if c.score == 115]
    assert {c.path for c in tied} == {"$.ConnectionTypes", "$.Countries",
                                      "$.DataProviders", "$.Operators"}
    assert {c.count for c in tied} == {43, 250, 58, 982}

    # And documentation corroborates all four of them.
    supported = set(corroborated(structure, documented))
    assert {c.path for c in tied} <= supported

    # Net effect on the decision: 16 plausible -> 11 plausible, still no selection.
    assert len(supported) == 11


def test_real_referencedata_undocumented_candidates_are_the_nested_ones():
    """What documentation actually removed, named rather than counted.

    The three candidates no specification addresses are all *nested* collections
    the walker found inside other collections. Documentation's contribution here
    is to say the response's top-level collections are the declared surface --
    which is real evidence, and is not the same as naming one of them.
    """
    structure, documented = real_case("open_charge_map", "get__referencedata")
    silent = [e.candidate_path for e in documentary_evidence(structure, documented)
              if e.verdict == UNDOCUMENTED]

    assert silent == ["$.MetadataGroups[].MetadataFields",
                      "$.ChargePoint.Connections",
                      "$.MetadataGroups[].MetadataFields[].MetadataFieldOptions"]
    assert all("[]." in p or p.count(".") > 1 for p in silent)


def test_real_poi_documentation_corroborates_both_candidates():
    """Open Charge Map ``/poi``: documentation agrees with the winner and the rival.

    ``$`` is the records array and ``$[].Connections`` is a sub-collection of each
    record. Both are genuinely documented, so documentation removes neither -- the
    thing that separates them is 181 documented fields against 30, a quantity the
    experiment measures and deliberately does not turn into a score.
    """
    structure, documented = real_case("open_charge_map", "get__poi")
    assert [c.path for c in structure.candidates] == ["$", "$[].Connections"]

    evidence = {e.candidate_path: e for e in documentary_evidence(structure, documented)}
    assert evidence["$"].verdict == CORROBORATED
    assert evidence["$[].Connections"].verdict == CORROBORATED
    assert len(corroborated(structure, documented)) == 2

    assert len(evidence["$"].documented_fields) == 181
    assert len(evidence["$[].Connections"].documented_fields) == 30
    # 62 documented fields on the winning candidate never appeared in the sample.
    assert len(evidence["$"].agreeing_fields) == 119


def test_real_remit_documentation_corroborates_a_nested_sub_collection():
    """Elexon ``/remit``: the rival candidate is a real documented collection.

    ``$.data[].outageProfile`` is not a spurious nomination -- the specification
    declares it, with three fields. Documentation confirms both candidates are
    real collections and says nothing about which one the endpoint is *about*.
    """
    structure, documented = real_case("elexon", "get__remit")
    assert [c.path for c in structure.candidates] == ["$.data", "$.data[].outageProfile"]

    evidence = {e.candidate_path: e for e in documentary_evidence(structure, documented)}
    assert evidence["$.data"].verdict == CORROBORATED
    assert evidence["$.data[].outageProfile"].verdict == CORROBORATED
    assert len(evidence["$.data"].documented_fields) == 33
    assert len(evidence["$.data[].outageProfile"].documented_fields) == 3
    assert len(corroborated(structure, documented)) == 2


def test_real_open_meteo_columnar_is_corroborated_on_the_one_true_columnar_case():
    """Open-Meteo ``/v1/forecast``: documentation supports a *correct* columnar read.

    This is the case the synthetic columnar false positive should be compared
    against. Open-Meteo's ``hourly`` block really is a parallel-array table, the
    response carried two columns, and the specification declares both -- so the
    same rule that withholds support from the bogus customers/subscriptions
    pairing corroborates this one.

    That is the useful half of the result. The useless half is in the next test.
    """
    structure, documented = real_case("open_meteo", "get__v1_forecast")
    columnar = [c for c in structure.candidates if c.kind == "columnar"]
    assert [c.path for c in columnar] == ["$.hourly"]
    assert columnar[0].keys == ["temperature_2m", "time"]

    evidence = {e.candidate_path: e for e in documentary_evidence(structure, documented)}
    assert evidence["$.hourly"].verdict == CORROBORATED
    assert evidence["$.hourly"].shape_paths == ("$.hourly.temperature_2m[]", "$.hourly.time[]")

    # 356 hourly column arrays declared; two returned. Corroboration of the shape
    # says nothing whatever about which columns a caller will get.
    declared_columns = [p for p in documented if p.startswith("$.hourly.") and p.endswith("[]")]
    assert len(declared_columns) == 356


def test_real_open_meteo_same_endpoint_same_documentation_different_candidates():
    """The finding that most limits documentary evidence, found in real recordings.

    ``/v1/ensemble`` was recorded twice. One response carried an ``hourly`` block
    and produced a columnar candidate at score 95; the other carried only the
    metadata header and produced a single-object candidate at score 40. The
    documentation is the same file in both cases.

    So documentation is a property of the *endpoint* while candidates are a
    property of the *response*, and the parameters sent decide which candidates
    exist at all. A documented path can be corroborated by one call and
    unmentionable in the next without anything having changed about the API.
    """
    structures, documented = real_structures("open_meteo", "get__v1_ensemble")
    shapes = {tuple((c.path, c.kind, c.score) for c in s.candidates) for s in structures}
    assert shapes == {
        (("$", "single_object", 40),),
        (("$.hourly", "columnar", 95),),
    }

    verdicts = set()
    for structure in structures:
        verdicts |= {e.verdict for e in documentary_evidence(structure, documented)}
    # The metadata-only response's root object is corroborated -- its scalar
    # fields are all declared -- and the columnar response's block is not, because
    # this specification declares only `$.hourly.time[]` and one array is not a
    # parallel pair. The better response gets the weaker verdict.
    assert verdicts == {CORROBORATED, DECLARED_WITHOUT_SHAPE}

    columnar_case = next(s for s in structures if s.candidates[0].kind == "columnar")
    evidence = documentary_evidence(columnar_case, documented)[0]
    assert evidence.verdict == DECLARED_WITHOUT_SHAPE
    assert evidence.shape_paths == ("$.hourly.time[]",)


def test_real_open_meteo_forecast_documents_far_more_than_it_returns():
    """Documented paths outnumber observed ones by more than an order of magnitude.

    1,266 declared field paths against a response that carried far fewer. Absence
    from a sample is the normal case, not the exceptional one -- which is why
    "documented but not observed" cannot be read as drift without more evidence.
    """
    structure, documented = real_case("open_meteo", "get__v1_forecast")
    comparison = compare_to_schema(structure, documented)

    assert comparison["documented_count"] == 1266
    assert comparison["observed_count"] < 100
    assert comparison["agreement_ratio"] < 0.1
    # Nothing here is a defect, and the existing function is careful not to say so.
    assert len(comparison["documented_not_observed"]) > len(comparison["in_both"])


# ---------------------------------------------------------------------------
# Section 22 -- the three views, side by side
# ---------------------------------------------------------------------------


def test_structure_alone_documentation_alone_and_both_are_three_different_answers():
    """Section 22, on the case where they disagree.

    Structure says ``$.items``. Documentation says ``$.related_items``. Their
    intersection is empty -- and an empty intersection is a *result*: it says no
    candidate is supported by both kinds of evidence, which is precisely when a
    human is needed and precisely what a summed score would have hidden.
    """
    structure = inspect_body(CASE_F)

    structural = [top_tier(structure)[0]]
    documentary = corroborated(structure, DOC_F_RELATED_ONLY)
    both = [p for p in structural if p in documentary]

    assert structural == ["$.items"]
    assert documentary == ["$.related_items"]
    assert both == []


def test_the_combination_is_a_pair_of_verdicts_and_never_a_number():
    """Section 14. No arithmetic anywhere in the documentary layer."""
    structure = inspect_body(CASE_A)
    evidence = documentary_evidence(structure, DOC_A)

    fields = set(DocumentaryEvidence.__dataclass_fields__)
    assert fields == {"candidate_path", "kind", "verdict", "shape_paths",
                      "documented_fields", "observed_fields"}
    for numeric in ("score", "bonus", "weight", "confidence", "rank"):
        assert numeric not in fields
    assert isinstance(evidence[0].verdict, str)
    assert evidence[0].verdict in {CORROBORATED, DECLARED_WITHOUT_SHAPE, UNDOCUMENTED}


def test_documentation_never_alters_a_structural_score_anywhere():
    """The guard that keeps sections 14 and 22 honest as the experiment grows."""
    for body, documented in ((CASE_A, DOC_A), (CASE_C, DOC_C_BOTH),
                             (CASE_F, DOC_F_RELATED_ONLY), (CASE_J, DOC_J_SUMMARY_ONLY)):
        baseline = inspect_body(body)
        after = inspect_body(body)
        documentary_evidence(after, documented)
        assert [(c.path, c.score) for c in after.candidates] == \
               [(c.path, c.score) for c in baseline.candidates]


# ---------------------------------------------------------------------------
# Section 21 -- can the existing evidence structures carry this?
# ---------------------------------------------------------------------------


def test_an_observation_can_already_carry_per_candidate_documentary_evidence():
    """Section 21. ``findings`` is an untyped bag, so no new Evidence Model is needed.

    Recorded as a measurement because it answers the brief's question directly:
    nothing had to be added to ``Observation`` for it to hold this, and the result
    survives the JSON round trip the evidence tree performs.
    """
    from lab.bench.evidence import Observation, ObservationStatus

    structure = inspect_body(CASE_C)
    observation = Observation(
        experiment="phase-3.3-probe", api_id="demo", endpoint_id="demo",
        endpoint_ref="demo.yaml", hypothesis="documentation names the dataset",
    )
    observation.findings["documentary_evidence"] = [
        {"candidate": e.candidate_path, "kind": e.kind, "verdict": e.verdict,
         "shape_paths": list(e.shape_paths), "documented_fields": list(e.documented_fields)}
        for e in documentary_evidence(structure, DOC_C_CUSTOMERS_ONLY)
    ]
    observation.finish(ObservationStatus.COMPLETED)

    round_tripped = json.loads(json.dumps(observation.to_json()))
    carried = round_tripped["findings"]["documentary_evidence"]
    assert [c["verdict"] for c in carried] == [CORROBORATED, UNDOCUMENTED,
                                               DECLARED_WITHOUT_SHAPE]
    assert carried[0]["candidate"] == "$.data.customers"


def test_the_record_candidate_model_still_cannot_hold_this_evidence():
    """Phase 3.2's absence, re-measured rather than assumed to persist.

    ``RecordCandidate`` gained no field. The documentary verdict lives beside it,
    in the experiment, which is why nothing in production changed.
    """
    fields = set(RecordCandidate.__dataclass_fields__)
    assert fields == {"path", "kind", "count", "score", "reason", "caveat", "keys"}
    for absent in ("documented", "evidence", "sources", "verdict", "selected"):
        assert absent not in fields


# ---------------------------------------------------------------------------
# Section 23 -- classifying the cases
# ---------------------------------------------------------------------------


def classify(structure: Structure, documented: list[str]) -> str:
    """The four classes of section 23, computed from the two evidence dimensions.

    ``likely_safe_to_automate`` is deliberately the *conservative* reading of
    "no meaningful competing candidate": the documented candidate must also be
    the structural winner with no rival within the inspector's own closeness
    threshold. A case where documentation alone breaks a structural tie is
    therefore classified ``still_ambiguous`` -- not because that is known to be
    the right answer, but because deciding it is the open question this phase
    exists to expose rather than to settle. See
    :func:`test_documentation_breaking_a_structural_tie_is_the_open_question`.
    """
    if not structure.candidates or not documented:
        return "insufficient_evidence"
    supported = corroborated(structure, documented)
    if not supported:
        return "conflicting_evidence"
    if len(supported) > 1:
        return "still_ambiguous"
    if supported[0] != structure.candidates[0].path:
        return "conflicting_evidence"
    rivals = [c for c in structure.candidates[1:]
              if structure.candidates[0].score - c.score <= 10]
    return "still_ambiguous" if rivals else "likely_safe_to_automate"


@pytest.mark.parametrize(
    ("label", "body", "documented", "expected"),
    [
        ("A obvious, documented", CASE_A, DOC_A, "likely_safe_to_automate"),
        ("C one collection documented", CASE_C, DOC_C_CUSTOMERS_ONLY, "still_ambiguous"),
        ("C both documented", CASE_C, DOC_C_BOTH, "still_ambiguous"),
        ("F documentation contradicts the name", CASE_F, DOC_F_RELATED_ONLY,
         "conflicting_evidence"),
        ("J documentation contradicts the size", CASE_J, DOC_J_SUMMARY_ONLY,
         "conflicting_evidence"),
        ("J undocumented", CASE_J, [], "insufficient_evidence"),
    ],
)
def test_the_four_classes_are_reachable_and_only_one_is_automatable(
    label: str, body: dict, documented: list[str], expected: str
):
    assert classify(inspect_body(body), documented) == expected, label


def test_documentation_breaking_a_structural_tie_is_the_open_question():
    """The case the classification deliberately refuses to call.

    In case C, ``customers`` and ``subscriptions`` are structurally inseparable --
    Phase 3.2 measured the tie -- and documentation corroborates exactly one of
    them. Every ingredient of a decision is present:

      * one candidate is documented and the other is not;
      * the documented one is also the (arbitrarily ordered) structural winner;
      * the undocumented one remains a perfectly plausible list of objects.

    Whether that is enough to select without a human is precisely what Phase 3.3
    cannot answer from structure, because the corroborating evidence and the
    competing evidence are of different kinds and this experiment refuses to
    convert them into one number. Asserted so the question is a fixture rather
    than a remark.
    """
    structure = inspect_body(CASE_C)
    supported = corroborated(structure, DOC_C_CUSTOMERS_ONLY)

    assert supported == ["$.data.customers"]
    assert structure.candidates[0].path == "$.data.customers"
    rival = next(c for c in structure.candidates if c.path == "$.data.subscriptions")
    assert rival.score == structure.candidates[0].score  # inseparable, still
    assert rival.kind == "object_list"                   # and still plausible

    assert classify(structure, DOC_C_CUSTOMERS_ONLY) == "still_ambiguous"


def test_every_real_endpoint_with_rival_candidates_stays_ambiguous():
    """Section 23, on real data. Documentation resolves none of the contested cases.

    All three real endpoints that produced more than one candidate remain
    ambiguous after documentation is applied, and they fail for two different
    reasons: Open Charge Map's ``/referencedata`` because eleven candidates are
    equally documented, ``/poi`` and Elexon's ``/remit`` because both of their
    candidates are genuinely declared collections.
    """
    for api_id, endpoint_id in (("open_charge_map", "get__referencedata"),
                                ("open_charge_map", "get__poi"),
                                ("elexon", "get__remit")):
        structure, documented = real_case(api_id, endpoint_id)
        assert len(structure.candidates) > 1, endpoint_id
        assert classify(structure, documented) == "still_ambiguous", endpoint_id


def test_the_one_real_endpoint_that_reaches_the_automatable_class_has_no_rival():
    """And the automatable class is reachable on real data -- by having one candidate.

    Open-Meteo's ``/v1/forecast`` classifies as safe. Worth being precise about
    why: not because documentation resolved a contest, but because the response
    had a single candidate and documentation corroborated it. The corroboration
    added confirmation, not discrimination -- which is the same shape of result as
    synthetic case A, now on a real API.

    Note the agreement ratio is near zero at the same time: 1,266 declared paths
    against 15 observed. Whole-response agreement and per-candidate shape
    corroboration are different measurements and disagree sharply here.
    """
    structure, documented = real_case("open_meteo", "get__v1_forecast")
    assert len(structure.candidates) == 1
    assert classify(structure, documented) == "likely_safe_to_automate"

    comparison = compare_to_schema(structure, documented)
    assert comparison["agreement_ratio"] < 0.02
    assert corroborated(structure, documented) == ["$.hourly"]


# ---------------------------------------------------------------------------
# Sections 26.9 and 26.10 -- the earlier phases must remain intact
# ---------------------------------------------------------------------------


def test_phase_3_2_ranking_behaviour_is_still_measurable_and_unchanged():
    """The Phase 3.2 measurements, re-asserted from this file.

    If a later change to the inspector moves these, this experiment's conclusions
    move with them, so they are pinned here as well as in the Phase 3.2 file.
    """
    assert inspect_body({"data": [{"id": 1}]}).candidates[0].score - \
           inspect_body({"things": [{"id": 1}]}).candidates[0].score == 10

    small = inspect_body({"things": [{"id": i} for i in range(20)]}).candidates[0]
    large = inspect_body({"things": [{"id": i} for i in range(2000)]}).candidates[0]
    assert small.score == large.score  # cardinality still saturates

    assert inspect_body(CASE_C).candidates[0].kind in {"columnar", "object_list"}
    assert [c.kind for c in inspect_body(CASE_C).candidates].count("columnar") == 1


def test_inspect_body_still_takes_no_documentation_parameter():
    """Section 24: production is unchanged, and this is how that stays visible.

    Phase 3.2 asserted this signature as a limitation. Phase 3.3 asserts it as a
    *decision*: documentation was joined to candidates outside the inspector, so
    the inspector still receives only a body.
    """
    import inspect as py_inspect

    signature = py_inspect.signature(inspect_body)
    assert list(signature.parameters) == ["body", "status", "content_type", "byte_length"]


def test_phase_3_1_destination_boundary_is_untouched():
    """Section 26.10. Still a transported response, with no records[] invented."""
    from lab.destinations import SourcePayload

    fields = set(SourcePayload.__dataclass_fields__)
    assert "body" in fields
    for invented in ("records", "dataset", "rows", "candidate", "documented"):
        assert invented not in fields
