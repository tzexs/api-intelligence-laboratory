"""Phase 3.4: what does observing the same endpoint repeatedly actually tell us?

An experiment, in the Phase 3.2 and 3.3 idiom: every assertion is a measurement,
and nothing here is production code or imported by any.

The phase began by looking for repeated observations in the committed evidence
tree and found that the obvious way to count them is wrong, which turned out to
be the most consequential result. An ``Observation`` is one experiment's reading
of a response; several experiments in one run read the *same* recorded
interaction. Counting observations therefore counts readings, not calls, and
inflates every stability figure by roughly 1.6x to 2x across this corpus --
:func:`test_observations_overcount_http_calls_by_up_to_double` measures it.

So the unit of repetition used throughout is the **distinct interaction id**: one
recorded HTTP call. On that unit the corpus is much thinner than it looks, and
the thinness is itself a finding -- Open Charge Map's ``/referencedata``, the
sixteen-candidate case Phase 3.3 could not resolve, was called exactly **once**.

The results that mattered most:

:func:`test_poi_two_stable_candidates_both_documented_stay_ambiguous` -- section
16's case exists in real data. Both candidates appear in every call and both are
documented, so structure, documentation and repetition all agree and none of them
selects.

:func:`test_forecast_variation_is_entirely_explained_by_one_request_parameter` --
the only real candidate variation in the corpus is deterministic. ``$.hourly``
appears in 16 of 17 calls, and the seventeenth is the one call that did not ask
for it. Read without request context that is a 94% stability signal; read with
it, it is 16/16 and 0/1, and stability was never in question.

:func:`test_field_paths_are_data_when_the_api_uses_values_as_keys` -- Frankfurter
returns rates keyed by date, so the same schema yields 35 or 65 field paths
depending on the window requested. Field-path stability measures data churn there,
not schema.

:func:`test_nonbm_is_perfectly_stable_and_perfectly_empty` and
:func:`test_poi_connections_is_perfectly_stable_and_is_not_the_dataset` -- section
12, twice over, from real recordings: maximal stability on a collection that never
held a row, and on a sub-collection of the records rather than the records.
"""

from __future__ import annotations

import json
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import pytest

from lab.bench.inspect import Structure, inspect_body
from lab.bench.registry import load_endpoint
from tests.conftest import REPO_ROOT
from tests.test_documentation_evidence import CORROBORATED, documentary_evidence

# ---------------------------------------------------------------------------
# Reading repeated observations out of the committed evidence tree
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Call:
    """One recorded HTTP call: the unit of repetition for this phase.

    ``context`` is the request path *and* query. Not the query alone -- Frankfurter
    carries its date range in the path, and a query-only context silently merged
    three different requests into one and produced a spurious "the same request
    returned different fields" result. That mistake is preserved as
    :func:`test_request_context_is_not_the_query_string`.
    """

    interaction_id: str
    context: str
    structure: Structure


def _jsonl(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text("utf-8").splitlines() if line.strip()]


def _walk_evidence(api_id: str, endpoint_id: str):
    """Yield ``(interaction_id, interaction)`` per observation slot, duplicates included."""
    base = REPO_ROOT / "evidence" / api_id
    if not base.exists():
        return
    for run in sorted(p for p in base.iterdir() if p.is_dir()):
        interactions = {i["id"]: i for i in _jsonl(run / "interactions.jsonl")}
        for observation in _jsonl(run / "observations.jsonl"):
            if observation.get("endpoint_id") != endpoint_id:
                continue
            for interaction_id in observation.get("interaction_ids") or []:
                interaction = interactions.get(interaction_id)
                if interaction is not None:
                    yield interaction_id, interaction


def _is_usable(interaction: dict[str, Any]) -> bool:
    response = interaction.get("response") or {}
    return response.get("status") == 200 and response.get("json_body") is not None


def observation_slots(api_id: str, endpoint_id: str) -> int:
    """How many *observations* referenced a usable response. The misleading number."""
    return sum(1 for _id, i in _walk_evidence(api_id, endpoint_id) if _is_usable(i))


def calls(api_id: str, endpoint_id: str) -> list[Call]:
    """Distinct recorded HTTP calls, deduplicated by interaction id."""
    seen: dict[str, Call] = {}
    for interaction_id, interaction in _walk_evidence(api_id, endpoint_id):
        if interaction_id in seen or not _is_usable(interaction):
            continue
        response = interaction["response"]
        parts = urlsplit(interaction["request"]["url"])
        seen[interaction_id] = Call(
            interaction_id=interaction_id,
            context=f"{parts.path}?{parts.query}",
            structure=inspect_body(response["json_body"], status=200),
        )
    if not seen:
        pytest.skip(f"no recorded 200 with a JSON body for {api_id}/{endpoint_id}")
    return list(seen.values())


def documented_paths(api_id: str, endpoint_id: str) -> list[str]:
    path = REPO_ROOT / "corpus" / api_id / "endpoints" / f"{endpoint_id}.yaml"
    if not path.exists():
        pytest.skip(f"{api_id}/{endpoint_id} is not in this corpus")
    return load_endpoint(path, api_id).documented_field_paths()


def distinct_bodies(api_id: str, endpoint_id: str) -> int:
    """Distinct response *bodies*, by the recorder's sha256 of the full bytes."""
    digests = set()
    for interaction_id, interaction in _walk_evidence(api_id, endpoint_id):
        if _is_usable(interaction):
            digests.add((interaction_id, interaction["response"].get("body_sha256")))
    return len({d for _i, d in digests})


# ---------------------------------------------------------------------------
# The aggregation under test -- counts only, by section 20
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class CandidateHistory:
    """One candidate path across repeated calls. No score, no confidence.

    Section 20 permits presence counts and stable/changing field sets and forbids
    turning them into a ranking. Nothing here multiplies, weights or sums: every
    field is either a count, a set, or the raw values seen.
    """

    candidate_path: str
    present: int
    total: int
    kinds: tuple[str, ...]
    scores: tuple[int, ...]
    counts: tuple[int, ...]
    contexts_present: tuple[str, ...]
    #: Field paths beneath this candidate seen in EVERY call where it appeared.
    stable_fields: tuple[str, ...]
    #: Field paths beneath it seen in some calls but not all.
    varying_fields: tuple[str, ...]

    @property
    def always_present(self) -> bool:
        return self.present == self.total

    @property
    def path_is_stable(self) -> bool:
        """True when the candidate kept one kind wherever it appeared."""
        return len(self.kinds) == 1

    @property
    def score_is_stable(self) -> bool:
        return len(self.scores) == 1


def _field_prefix(path: str, kind: str) -> str:
    return f"{path}." if kind in {"columnar", "single_object"} else f"{path}[]."


def history(records: list[Call]) -> dict[str, CandidateHistory]:
    """Aggregate candidates across calls, keyed by candidate path.

    Identity is the path alone (section 10). That is a *choice the data forced*,
    not a conclusion: the alternative -- identity as path plus field set -- would
    make Frankfurter's every response a new candidate, since its field paths carry
    dates. Recorded here so the choice is visible rather than implied.
    """
    total = len(records)
    seen: dict[str, dict[str, Any]] = {}
    field_hits: dict[str, Counter[str]] = {}

    for call in records:
        for candidate in call.structure.candidates:
            entry = seen.setdefault(candidate.path, {
                "present": 0, "kinds": set(), "scores": set(),
                "counts": [], "contexts": [],
            })
            entry["present"] += 1
            entry["kinds"].add(candidate.kind)
            entry["scores"].add(candidate.score)
            entry["counts"].append(candidate.count)
            entry["contexts"].append(call.context)

            prefix = _field_prefix(candidate.path, candidate.kind)
            hits = field_hits.setdefault(candidate.path, Counter())
            for field_path in call.structure.field_paths:
                if field_path.startswith(prefix):
                    hits[field_path] += 1

    out: dict[str, CandidateHistory] = {}
    for path, entry in seen.items():
        hits = field_hits.get(path, Counter())
        present = entry["present"]
        out[path] = CandidateHistory(
            candidate_path=path,
            present=present,
            total=total,
            kinds=tuple(sorted(entry["kinds"])),
            scores=tuple(sorted(entry["scores"])),
            counts=tuple(entry["counts"]),
            contexts_present=tuple(sorted(set(entry["contexts"]))),
            stable_fields=tuple(sorted(p for p, n in hits.items() if n == present)),
            varying_fields=tuple(sorted(p for p, n in hits.items() if n < present)),
        )
    return out


# ---------------------------------------------------------------------------
# Section 7 -- what repetition the repository actually contains
# ---------------------------------------------------------------------------


def test_observations_overcount_http_calls_by_up_to_double():
    """The methodological finding the rest of the phase depends on.

    Several experiments in one run read the same recorded interaction, so an
    observation count is a count of *readings*. Measured on the endpoints this
    phase uses, the inflation runs from 1.6x to 2.0x -- and on ``/referencedata``
    it turns a single HTTP call into "two observations".
    """
    measured = {}
    for api_id, endpoint_id in (("open_charge_map", "get__poi"),
                                ("open_charge_map", "get__referencedata"),
                                ("smard", "get__chart_data_filter_region_index_resolution_json"),
                                ("elexon", "get__datasets_NONBM"),
                                ("open_meteo", "get__v1_forecast")):
        measured[endpoint_id] = (observation_slots(api_id, endpoint_id),
                                 len(calls(api_id, endpoint_id)))

    assert measured == {
        "get__poi": (4, 2),
        "get__referencedata": (2, 1),
        "get__chart_data_filter_region_index_resolution_json": (15, 10),
        "get__datasets_NONBM": (16, 10),
        "get__v1_forecast": (28, 17),
    }
    for slots, distinct in measured.values():
        assert slots > distinct


def test_the_case_that_most_needed_repetition_was_called_once():
    """Open Charge Map ``/referencedata``: one HTTP call, sixteen candidates.

    Phase 3.3 left eleven equally-documented candidates here. Repeated runtime
    evidence cannot reduce that, and not because repetition is weak -- because
    there is none. The endpoint most in need of the evidence this phase studies is
    the endpoint the corpus has the least of it for.
    """
    records = calls("open_charge_map", "get__referencedata")
    assert len(records) == 1
    assert observation_slots("open_charge_map", "get__referencedata") == 2

    histories = history(records)
    assert len(histories) == 16
    assert {h.present for h in histories.values()} == {1}
    assert {h.total for h in histories.values()} == {1}
    # Every candidate is trivially "100% stable", which is what n=1 always says.
    assert all(h.always_present for h in histories.values())


def test_no_recorded_page_with_a_body_exists_anywhere_in_the_corpus():
    """Section 14 cannot be answered from real data. Asserted, not asserted around.

    Six pagination observations exist. Four are ``not_applicable`` -- no paging
    parameter is nominated or configured. The two that ran were against Open Charge
    Map ``/poi`` and both pages returned HTTP 403. So the corpus contains zero
    recorded pages carrying a body, and every pagination claim in this file is
    made against a clearly-labelled synthetic fixture.
    """
    pagination: list[dict[str, Any]] = []
    for api_dir in sorted(p for p in (REPO_ROOT / "evidence").iterdir() if p.is_dir()):
        for run in sorted(p for p in api_dir.iterdir() if p.is_dir()):
            interactions = {i["id"]: i for i in _jsonl(run / "interactions.jsonl")}
            for observation in _jsonl(run / "observations.jsonl"):
                if observation.get("experiment") != "pagination":
                    continue
                pagination.append(observation)
                for interaction_id in observation.get("interaction_ids") or []:
                    interaction = interactions.get(interaction_id) or {}
                    assert not _is_usable(interaction), "a real page body now exists"

    assert len(pagination) == 6
    assert Counter(o["status"] for o in pagination) == {
        "not_applicable": 4, "completed": 1, "inconclusive": 1,
    }


# ---------------------------------------------------------------------------
# Sections 11, 12 -- stability, and stability that means nothing
# ---------------------------------------------------------------------------


def test_smard_is_the_most_repeated_endpoint_and_repetition_adds_nothing():
    """Section 24.1. Ten calls, one candidate, one body.

    The strongest stability signal in the corpus, on an endpoint whose single
    candidate is the root object at the *lowest score the inspector can assign*.
    Ten identical confirmations of a weak nomination is still a weak nomination.
    """
    records = calls("smard", "get__chart_data_filter_region_index_resolution_json")
    assert len(records) == 10
    assert distinct_bodies("smard", "get__chart_data_filter_region_index_resolution_json") == 1

    histories = history(records)
    assert list(histories) == ["$"]
    only = histories["$"]
    assert (only.present, only.total) == (10, 10)
    assert only.kinds == ("single_object",)
    assert only.scores == (40,)  # the floor, ten times over
    assert only.varying_fields == ()


def test_nonbm_is_perfectly_stable_and_perfectly_empty():
    """Section 12, from real data. Maximal stability, zero rows, four date windows.

    Elexon's NONBM dataset was called ten times across four different date ranges
    and answered ``{"data": []}`` every time. ``$.data`` is present in 10/10 calls
    and held a record in none of them.

    So perfect presence stability is compatible with never having observed a single
    record -- which settles, negatively, whether presence alone can indicate an
    ingestible dataset.
    """
    records = calls("elexon", "get__datasets_NONBM")
    assert len(records) == 10
    assert len({c.context for c in records}) == 4  # four distinct date windows

    only = history(records)["$.data"]
    assert (only.present, only.total) == (10, 10)
    assert only.kinds == ("empty_array",)
    assert set(only.counts) == {0}
    assert only.stable_fields == ()  # nothing beneath it was ever seen

    # And documentation corroborates nothing here either: with no element observed,
    # there is no observed shape for the specification to agree with.
    assert only.always_present


def test_poi_connections_is_perfectly_stable_and_is_not_the_dataset():
    """Section 12 again, and the sharper version.

    ``$[].Connections`` is present in every call, documented, structurally
    plausible and non-empty -- and it is the connectors belonging to each charging
    point, not the charging points. It is a sub-collection *of the records*.

    Every signal this laboratory has says "stable, documented, plausible". The one
    thing that would say "auxiliary" is that it lives inside the other candidate,
    which the histories record and nothing interprets.
    """
    records = calls("open_charge_map", "get__poi")
    histories = history(records)
    connections = histories["$[].Connections"]

    assert (connections.present, connections.total) == (2, 2)
    assert connections.always_present and connections.path_is_stable
    assert connections.score_is_stable and connections.scores == (95,)
    assert set(connections.counts) == {5}
    # Nested inside the rival candidate, which is the only structural signal that
    # distinguishes them and is not part of any stability measure.
    assert connections.candidate_path.startswith("$[]")
    assert "$" in histories


def test_score_stability_is_not_candidate_stability():
    """Elexon ``/generation/outturn/current``: same candidate, two different scores.

    Five calls, five distinct bodies, one candidate present in all five -- scored
    120 three times and 101 twice. The 19-point swing is the cardinality term
    responding to 20 rows versus 1.

    So the structural score is a property of the *sample*, not of the candidate,
    and any scheme that compared scores across observations would be comparing
    how much data happened to come back.
    """
    records = calls("elexon", "get__generation_outturn_current")
    assert len(records) == 5
    assert distinct_bodies("elexon", "get__generation_outturn_current") == 5

    root = history(records)["$"]
    assert (root.present, root.total) == (5, 5)
    assert root.path_is_stable and root.kinds == ("object_list",)
    assert not root.score_is_stable
    assert root.scores == (101, 120)
    assert set(root.counts) == {1, 20}
    # The fields, by contrast, never moved.
    assert root.varying_fields == ()
    assert len(root.stable_fields) == 8


# ---------------------------------------------------------------------------
# Sections 13, 17, 18 -- variation, appearance, disappearance
# ---------------------------------------------------------------------------


def test_forecast_variation_is_entirely_explained_by_one_request_parameter():
    """Sections 13, 17 and 18 in one real case, and the reason context matters.

    Seventeen calls to Open-Meteo ``/v1/forecast`` over six request contexts.
    ``$.hourly`` appears in sixteen; ``$`` appears in one; they never co-occur.

    Counted without context that reads as "94% stable" and "a 6% transient". With
    context it is exactly deterministic: every call that sent ``hourly=`` got the
    columnar block, the one call that did not got the metadata header. There is no
    transience to explain -- the parameter decides.
    """
    records = calls("open_meteo", "get__v1_forecast")
    assert len(records) == 17
    histories = history(records)

    hourly, root = histories["$.hourly"], histories["$"]
    assert (hourly.present, hourly.total) == (16, 17)
    assert (root.present, root.total) == (1, 17)
    assert hourly.present + root.present == len(records)  # mutually exclusive

    # Partitioned by whether the request asked for hourly data, both are total.
    asked = [c for c in records if "hourly=" in c.context]
    not_asked = [c for c in records if "hourly=" not in c.context]
    assert (len(asked), len(not_asked)) == (16, 1)
    assert history(asked)["$.hourly"].always_present
    assert list(history(not_asked)) == ["$"]

    # Sixteen distinct bodies among seventeen calls, so this is not one response
    # recorded repeatedly -- the shape held across genuinely different payloads.
    assert distinct_bodies("open_meteo", "get__v1_forecast") == 16


def test_a_candidate_seen_once_and_a_candidate_that_disappeared_are_the_same_event():
    """Sections 17 and 18. Two questions, one measurement, no way to separate them.

    In the forecast history, ``$`` was seen once and ``$.hourly`` was absent once.
    Those are the same call described from two directions. Occurrence count alone
    offers nothing to distinguish "transient", "conditional", "optional" or
    "parameter-dependent" -- only the request context did, and the context is not
    part of the count.
    """
    records = calls("open_meteo", "get__v1_forecast")
    histories = history(records)

    appeared_once = [h for h in histories.values() if h.present == 1]
    disappeared_once = [h for h in histories.values() if h.total - h.present == 1]
    assert [h.candidate_path for h in appeared_once] == ["$"]
    assert [h.candidate_path for h in disappeared_once] == ["$.hourly"]

    # Both descriptions are of call number seventeen, and the counts alone cannot
    # say that the two facts are one fact.
    assert len(histories["$"].contexts_present) == 1
    assert histories["$"].contexts_present[0] not in histories["$.hourly"].contexts_present


# ---------------------------------------------------------------------------
# Section 10 -- candidate identity, and what field stability measures
# ---------------------------------------------------------------------------


def test_field_paths_are_data_when_the_api_uses_values_as_keys():
    """Frankfurter: the same schema produces 35 or 65 field paths.

    ``/v1/<from>..<to>`` returns ``{"rates": {"2026-08-07": {"AUD": ...}}}``, so
    every date in the window becomes an object key and every key becomes a field
    path. A two-day window yields 35 paths and a four-day window 65, with no schema
    difference whatever.

    Field-path stability is therefore not a schema measurement in general. On this
    endpoint it measures how much data came back, which is the same defect
    :func:`test_score_stability_is_not_candidate_stability` finds in the score.
    """
    records = calls("frankfurter", "get__start_date_end_date")
    assert len(records) == 4

    sizes = sorted(len(c.structure.field_paths) for c in records)
    assert sizes == [35, 65, 65, 65]

    # Every call nominates the same single candidate at the same score.
    histories = history(records)
    assert list(histories) == ["$"]
    assert histories["$"].scores == (40,)
    assert histories["$"].always_present

    # And the "varying" fields are dates, not fields.
    varying = histories["$"].varying_fields
    assert varying, "expected the date-keyed paths to differ across windows"
    assert all(part.startswith("$.rates.20") for part in varying)


def test_request_context_is_not_the_query_string():
    """The mistake this phase made first, preserved as a measurement.

    Frankfurter carries its date range in the URL *path* and only ``base=EUR`` in
    the query. Grouping by query string alone merges three different requests into
    one context and manufactures a "the same request returned different fields"
    finding that does not exist.
    """
    records = calls("frankfurter", "get__start_date_end_date")

    by_query = {c.context.split("?", 1)[1] for c in records}
    by_path_and_query = {c.context for c in records}
    assert by_query == {"base=EUR"}          # one apparent context
    assert len(by_path_and_query) == 3       # three real ones

    # Under the correct context, nothing varies within a context.
    for context in by_path_and_query:
        same = [c for c in records if c.context == context]
        assert len({frozenset(c.structure.field_paths) for c in same}) == 1


def test_candidate_identity_by_path_alone_is_a_choice_the_data_forced():
    """Section 10, answered as far as the corpus allows and no further.

    Identity as *path plus field set* is defensible in principle and unusable here:
    Frankfurter would produce a fresh candidate per window. Identity as path alone
    keeps the histories aggregable and cannot distinguish "same candidate, schema
    varied" from "same candidate, data varied" -- which is exactly the distinction
    the next test's synthetic fixture needs and the corpus cannot supply.
    """
    records = calls("frankfurter", "get__start_date_end_date")
    by_path = history(records)
    assert list(by_path) == ["$"]

    by_path_and_fields = {
        (c.structure.candidates[0].path, frozenset(c.structure.field_paths))
        for c in records
    }
    # One candidate by path; three by path-and-fields, one per date window.
    assert len(by_path_and_fields) == 3


# ---------------------------------------------------------------------------
# Sections 15, 16 -- documentation plus repetition
# ---------------------------------------------------------------------------


def test_poi_two_stable_candidates_both_documented_stay_ambiguous():
    """Section 16's case, found in real data. The headline result of the phase.

    Open Charge Map ``/poi``: two candidates, each present in every call, each
    corroborated by the specification, each a structurally plausible object list.
    Structure ranks them ten points apart -- inside the inspector's own "needs a
    human" threshold. Documentation corroborates both, as Phase 3.3 measured.
    Repetition confirms both.

    Three independent forms of evidence, all agreeing, and the ambiguity is exactly
    what it was before any of them were consulted.
    """
    records = calls("open_charge_map", "get__poi")
    documented = documented_paths("open_charge_map", "get__poi")
    histories = history(records)

    assert set(histories) == {"$", "$[].Connections"}
    for candidate_history in histories.values():
        assert candidate_history.always_present
        assert candidate_history.path_is_stable and candidate_history.score_is_stable
        assert candidate_history.varying_fields == ()

    supported = [e.candidate_path for e in documentary_evidence(records[0].structure, documented)
                 if e.verdict == CORROBORATED]
    assert sorted(supported) == ["$", "$[].Connections"]

    ranked = records[0].structure.candidates
    assert ranked[0].score - ranked[1].score == 10  # within the closeness threshold

    # Structure: 2 plausible. Documentation: 2 plausible. Repetition: 2 plausible.
    assert len(ranked) == len(supported) == len(histories) == 2


def test_repetition_adds_no_discrimination_where_documentation_left_ambiguity():
    """Section 15, measured across every real endpoint that had rival candidates.

    Phase 3.3 found three real endpoints where documentation left more than one
    candidate plausible. Adding repeated runtime evidence changes the count on none
    of them: two were called too few times to say anything, and on the one with
    genuine repetition every rival is equally stable.
    """
    outcomes = {}
    for api_id, endpoint_id in (("open_charge_map", "get__referencedata"),
                                ("open_charge_map", "get__poi"),
                                ("elexon", "get__remit")):
        records = calls(api_id, endpoint_id)
        histories = history(records)
        documented = documented_paths(api_id, endpoint_id)
        supported = {e.candidate_path
                     for e in documentary_evidence(records[0].structure, documented)
                     if e.verdict == CORROBORATED}
        always = {h.candidate_path for h in histories.values() if h.always_present}
        outcomes[endpoint_id] = (len(records), len(supported), len(supported & always))

    # (calls, corroborated by documentation, corroborated AND always present)
    assert outcomes == {
        "get__referencedata": (1, 11, 11),
        "get__poi": (2, 2, 2),
        "get__remit": (1, 2, 2),
    }
    # In every case the intersection equals the documentary set: repetition
    # eliminated nothing anywhere.
    for _calls, supported, both in outcomes.values():
        assert both == supported


# ---------------------------------------------------------------------------
# Synthetic fixtures -- section 22. Clearly labelled; no real-world claim.
# ---------------------------------------------------------------------------

#: SYNTHETIC. Three pages of one logical request, consistent record location.
SYNTHETIC_PAGES_CONSISTENT = [
    {"data": [{"id": 1}, {"id": 2}], "next": "p2"},
    {"data": [{"id": 3}, {"id": 4}], "next": "p3"},
    {"data": [{"id": 5}], "next": None},
]

#: SYNTHETIC. The same request where page 2 answers in a different shape.
SYNTHETIC_PAGES_INCONSISTENT = [
    {"data": [{"id": 1}, {"id": 2}], "next": "p2"},
    {"metadata": [{"page": 2}, {"total": 5}], "next": "p3"},
    {"data": [{"id": 5}], "next": None},
]

#: SYNTHETIC. A stable candidate whose element schema gains an optional field.
SYNTHETIC_OPTIONAL_FIELD = [
    {"data": [{"id": 1, "name": "a"}, {"id": 2, "name": "b"}]},
    {"data": [{"id": 3, "name": "c"}, {"id": 4, "name": "d"}]},
    {"data": [{"id": 5, "name": "e", "status": "new"}]},
    {"data": [{"id": 6, "name": "f", "status": "new"}]},
]


def synthetic(bodies: list[dict], context: str = "/synthetic?") -> list[Call]:
    return [Call(interaction_id=f"synthetic-{n}", context=context,
                 structure=inspect_body(body))
            for n, body in enumerate(bodies)]


def test_synthetic_pagination_consistency_confirms_a_location_it_cannot_validate():
    """Section 14, on a fixture, because the corpus has no page bodies.

    Three consistent pages put ``$.data`` at 3/3. That is a real fact about where
    the rows were, and it is the same fact the first page already stated -- pages
    two and three added confirmation, not discrimination, because no rival
    candidate existed to be eliminated.
    """
    records = synthetic(SYNTHETIC_PAGES_CONSISTENT)
    histories = history(records)

    assert list(histories) == ["$.data"]
    assert (histories["$.data"].present, histories["$.data"].total) == (3, 3)
    assert histories["$.data"].counts == (2, 2, 1)  # cardinality varies, path does not
    assert histories["$.data"].scores == (106, 107)  # and so does the score


def test_synthetic_pagination_inconsistency_is_visible_but_uninterpreted():
    """Section 14. A page that answers in a different shape shows up as absence.

    ``$.data`` drops to 2/3 and ``$.metadata`` appears at 1/3. The history records
    both, and offers nothing to say whether page two was an error, a different
    response contract, or a genuinely empty page reported differently.
    """
    records = synthetic(SYNTHETIC_PAGES_INCONSISTENT)
    histories = history(records)

    assert histories["$.data"].present == 2
    assert histories["$.metadata"].present == 1
    assert histories["$.data"].total == histories["$.metadata"].total == 3
    # Identical in form to the forecast case, where the cause was a parameter and
    # entirely benign. The shape of the evidence does not carry the difference.
    assert histories["$.metadata"].kinds == ("object_list",)


def test_synthetic_stable_path_with_changing_fields():
    """Section 24.3. The case the corpus cannot supply: schema variation, not data.

    ``$.data`` is present in 4/4 calls. ``id`` and ``name`` appear in all four;
    ``status`` appears in two. This is what the corpus would need in order to
    distinguish an optional field from a schema change, and it does not have it --
    Frankfurter's variation is dates-as-keys, and every other endpoint's field set
    is constant wherever its candidate appears.
    """
    records = synthetic(SYNTHETIC_OPTIONAL_FIELD)
    only = history(records)["$.data"]

    assert (only.present, only.total) == (4, 4)
    assert only.stable_fields == ("$.data[].id", "$.data[].name")
    assert only.varying_fields == ("$.data[].status",)

    # 2/4 is all the evidence there is. Optional-by-design, newly-added, or
    # conditional on the rows returned are indistinguishable at this resolution.
    assert only.path_is_stable


def test_no_real_endpoint_shows_field_variation_that_is_not_data():
    """Why the fixture above was necessary, asserted over the whole corpus.

    Nine of twenty-five repeatedly-called endpoints show field-path variation.
    Eight are Open-Meteo, where the variation is a request parameter deciding
    whether a whole block exists. The ninth is Frankfurter, where it is dates used
    as keys. None is an optional field appearing on some records and not others.
    """
    # One pass over the whole evidence tree: endpoint -> interaction id -> body.
    bodies: dict[str, dict[str, Any]] = {}
    for api_dir in sorted(p for p in (REPO_ROOT / "evidence").iterdir() if p.is_dir()):
        for run in sorted(p for p in api_dir.iterdir() if p.is_dir()):
            interactions = {i["id"]: i for i in _jsonl(run / "interactions.jsonl")}
            for observation in _jsonl(run / "observations.jsonl"):
                endpoint_id = observation.get("endpoint_id")
                if not endpoint_id:
                    continue
                for interaction_id in observation.get("interaction_ids") or []:
                    interaction = interactions.get(interaction_id)
                    if interaction is None or not _is_usable(interaction):
                        continue
                    key = f"{api_dir.name}/{endpoint_id}"
                    bodies.setdefault(key, {}).setdefault(
                        interaction_id, interaction["response"]["json_body"]
                    )

    varying = [
        key for key, per_call in bodies.items()
        if len(per_call) >= 2
        and len({frozenset(inspect_body(b, status=200).field_paths)
                 for b in per_call.values()}) > 1
    ]
    assert len([k for k, v in bodies.items() if len(v) >= 2]) == 25
    assert sorted(varying) == [
        "frankfurter/get__date",
        "frankfurter/get__start_date_end_date",
        "open_meteo/get__v1_air_quality",
        "open_meteo/get__v1_archive",
        "open_meteo/get__v1_climate",
        "open_meteo/get__v1_ensemble",
        "open_meteo/get__v1_flood",
        "open_meteo/get__v1_forecast",
        "open_meteo/get__v1_marine",
    ]


# ---------------------------------------------------------------------------
# Section 19 -- can the existing structures carry this?
# ---------------------------------------------------------------------------


def test_an_observation_can_already_carry_a_candidate_history():
    """Section 19. ``findings`` is an untyped bag, so again no new model is needed.

    But note what the record cannot say: an ``Observation`` belongs to one run
    against one endpoint, so a history spanning eight runs has no natural home in
    any single one of them. It serialises fine and it belongs nowhere.
    """
    from lab.bench.evidence import Observation, ObservationStatus

    records = synthetic(SYNTHETIC_OPTIONAL_FIELD)
    observation = Observation(
        experiment="phase-3.4-probe", api_id="demo", endpoint_id="demo",
        endpoint_ref="demo.yaml", hypothesis="the record location persists",
    )
    observation.findings["candidate_history"] = [
        {"candidate": h.candidate_path, "present": h.present, "total": h.total,
         "kinds": list(h.kinds), "scores": list(h.scores),
         "stable_fields": list(h.stable_fields), "varying_fields": list(h.varying_fields)}
        for h in history(records).values()
    ]
    observation.finish(ObservationStatus.COMPLETED)

    carried = json.loads(json.dumps(observation.to_json()))["findings"]["candidate_history"]
    assert carried[0]["present"] == 4 and carried[0]["total"] == 4
    assert carried[0]["varying_fields"] == ["$.data[].status"]

    # The limitation, stated as a measurement: the fields that would scope a
    # history to a set of runs do not exist on the record that would carry it.
    assert set(observation.to_json()) >= {"experiment", "api_id", "endpoint_id"}
    for absent in ("runs", "interaction_span", "observed_over", "history_of"):
        assert absent not in observation.to_json()


def test_the_history_carries_no_score_and_no_confidence():
    """Section 20. Counts, sets and raw values only."""
    fields = set(CandidateHistory.__dataclass_fields__)
    assert fields == {"candidate_path", "present", "total", "kinds", "scores",
                      "counts", "contexts_present", "stable_fields", "varying_fields"}
    for forbidden in ("confidence", "probability", "weight", "rank", "likelihood", "prior"):
        assert forbidden not in fields

    only = history(synthetic(SYNTHETIC_OPTIONAL_FIELD))["$.data"]
    assert isinstance(only.present, int) and isinstance(only.total, int)
    # `scores` is the set of structural scores SEEN, never an aggregate of them.
    assert only.scores == tuple(sorted(set(only.scores)))


# ---------------------------------------------------------------------------
# Sections 24.11 and 24.12 -- earlier phases intact
# ---------------------------------------------------------------------------


def test_phase_3_2_and_3_3_behaviour_is_unchanged():
    """The inspector still takes a body, and candidates still carry no new field."""
    import inspect as py_inspect

    from lab.bench.inspect import RecordCandidate

    signature = py_inspect.signature(inspect_body)
    assert list(signature.parameters) == ["body", "status", "content_type", "byte_length"]

    fields = set(RecordCandidate.__dataclass_fields__)
    assert fields == {"path", "kind", "count", "score", "reason", "caveat", "keys"}
    for absent in ("history", "present", "occurrences", "seen", "stability"):
        assert absent not in fields

    # Phase 3.2's measurements, still true.
    small = inspect_body({"things": [{"id": i} for i in range(20)]}).candidates[0]
    large = inspect_body({"things": [{"id": i} for i in range(2000)]}).candidates[0]
    assert small.score == large.score


def test_phase_3_1_destination_boundary_is_still_untouched():
    """Section 24. Repetition invented no records[] either."""
    from lab.destinations import SourcePayload

    fields = set(SourcePayload.__dataclass_fields__)
    assert "body" in fields
    for invented in ("records", "dataset", "rows", "candidate", "history"):
        assert invented not in fields
