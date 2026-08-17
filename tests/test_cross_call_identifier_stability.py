"""Phase 3.7: do identifier values survive genuinely independent re-observation?

An experiment, in the idiom of Phases 3.2 to 3.6. Every assertion is a
measurement. No production code changed, and Phase 3.6 is not modified.

Phase 3.4 established that an ``Observation`` is a *reading* of a response and
that several readings share one recorded interaction. Phase 3.7 needs a stricter
unit still, because "the same interaction recorded twice", "two calls that
returned the same bytes" and "two independent looks at the endpoint" are three
different things and only the third can answer the research question.

The classification used throughout, and the reason for it:

``SAME_RECORDING``
    one interaction id referenced by several observations. Not two looks at the
    API; two readings of one look.
``SAME_RUN``
    distinct interactions inside one run. Real sends, but issued seconds apart --
    Elexon's NONBM window fired seven of them inside 16 seconds. An identical
    answer across those says almost nothing about persistence.
``CROSS_RUN``
    distinct interactions in separate runs, which in this tree means separate
    invocations minutes to days apart. This is the only class that can carry the
    question.

Independence alone is not sufficient. A cross-run pair whose two responses are
byte-identical cannot distinguish "the identifiers persisted" from "nothing about
the response moved at all", so this experiment additionally requires **at least
two distinct response bodies** before calling a comparison informative.

Applying both filters to the whole corpus leaves **one** endpoint
(:func:`test_only_one_endpoint_can_answer_the_research_question`). That is the
headline, and it is a limitation rather than a result: the laboratory can barely
ask this question of the evidence it has.

On that one endpoint the answer is clean and narrow
(:func:`test_the_one_real_case_identifier_persists_while_every_measure_changes`):
across three runs spanning two days and three different response bodies, all
twenty ``fuelType`` values persisted exactly while every measurement field
changed in every call. The stable identifier is a fuel *category* -- a dimension,
not an entity id -- so the single real observation of identifier persistence is
of the weakest interesting kind.
"""

from __future__ import annotations

import json
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, timedelta
from functools import lru_cache
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import pytest

from lab.bench.inspect import inspect_body
from tests.conftest import REPO_ROOT
from tests.test_identifier_evidence import measure, records_at

# ---------------------------------------------------------------------------
# Independence, as the evidence tree can and cannot establish it
# ---------------------------------------------------------------------------

SAME_RECORDING = "same_recording"
SAME_RUN = "same_run"
CROSS_RUN = "cross_run"

#: Why a candidate comparison could not be used, when it could not.
NO_IDENTIFIER = "no_identifier_path"
SINGLE_CALL = "single_call"
NOT_CROSS_RUN = "not_cross_run"
IDENTICAL_BODY = "identical_response_body"
USABLE = "usable"


@dataclass(frozen=True)
class Call:
    """One recorded send. The unit of independence for this phase."""

    interaction_id: str
    run: str
    context: str
    body_sha256: str | None
    started_at: datetime
    body: Any


@dataclass(frozen=True)
class Comparison:
    """One endpoint + request context, observed more than once.

    ``verdict`` records why a comparison is or is not evidence for this phase, so
    the ones that were excluded stay visible instead of quietly vanishing from
    the sample.
    """

    endpoint: str
    context: str
    calls: int
    runs: int
    distinct_bodies: int
    span: timedelta
    independence: str
    verdict: str

    @property
    def informative(self) -> bool:
        return self.verdict == USABLE


def _jsonl(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text("utf-8").splitlines() if line.strip()]


@lru_cache(maxsize=1)
def _evidence() -> tuple[dict[str, dict[str, Call]], dict[str, int]]:
    """Distinct calls per endpoint, and how many observation slots referenced them."""
    calls: dict[str, dict[str, Call]] = defaultdict(dict)
    slots: dict[str, int] = defaultdict(int)

    for api_dir in sorted(p for p in (REPO_ROOT / "evidence").iterdir() if p.is_dir()):
        for run in sorted(p for p in api_dir.iterdir() if p.is_dir()):
            interactions = {i["id"]: i for i in _jsonl(run / "interactions.jsonl")}
            for observation in _jsonl(run / "observations.jsonl"):
                endpoint_id = observation.get("endpoint_id")
                if not endpoint_id:
                    continue
                key = f"{api_dir.name}/{endpoint_id}"
                for interaction_id in observation.get("interaction_ids") or []:
                    interaction = interactions.get(interaction_id)
                    if interaction is None:
                        continue
                    response = interaction.get("response") or {}
                    if response.get("status") != 200 or response.get("json_body") is None:
                        continue
                    slots[key] += 1
                    if interaction_id in calls[key]:
                        continue
                    parts = urlsplit(interaction["request"]["url"])
                    calls[key][interaction_id] = Call(
                        interaction_id=interaction_id,
                        run=run.name,
                        context=f"{parts.path}?{parts.query}",
                        body_sha256=response.get("body_sha256"),
                        started_at=datetime.fromisoformat(
                            interaction["started_at"].replace("Z", "+00:00")),
                        body=response["json_body"],
                    )
    return dict(calls), dict(slots)


def calls_for(endpoint: str) -> list[Call]:
    calls, _slots = _evidence()
    found = calls.get(endpoint)
    if not found:
        pytest.skip(f"no recorded 200 for {endpoint}")
    return sorted(found.values(), key=lambda c: c.started_at)


def observation_slots(endpoint: str) -> int:
    return _evidence()[1].get(endpoint, 0)


def group_by_context(calls: list[Call]) -> dict[str, list[Call]]:
    grouped: dict[str, list[Call]] = defaultdict(list)
    for call in calls:
        grouped[call.context].append(call)
    return {k: sorted(v, key=lambda c: c.started_at) for k, v in grouped.items()}


def classify(group: list[Call]) -> Comparison:
    """Independence class and usability verdict for one endpoint+context group."""
    runs = {c.run for c in group}
    bodies = {c.body_sha256 for c in group}
    span = group[-1].started_at - group[0].started_at

    if len(group) < 2:
        independence, verdict = SAME_RECORDING, SINGLE_CALL
    elif len(runs) < 2:
        independence, verdict = SAME_RUN, NOT_CROSS_RUN
    else:
        independence = CROSS_RUN
        verdict = IDENTICAL_BODY if len(bodies) < 2 else USABLE

    if verdict == USABLE and not any(
        inspect_body(c.body, status=200).identifier_paths() for c in group
    ):
        verdict = NO_IDENTIFIER

    return Comparison(endpoint="", context=group[0].context, calls=len(group), runs=len(runs),
                      distinct_bodies=len(bodies), span=span,
                      independence=independence, verdict=verdict)


def all_comparisons() -> list[Comparison]:
    calls, _slots = _evidence()
    out: list[Comparison] = []
    for endpoint, per_interaction in sorted(calls.items()):
        for group in group_by_context(list(per_interaction.values())).values():
            comparison = classify(group)
            out.append(Comparison(endpoint=endpoint, context=comparison.context,
                                  calls=comparison.calls, runs=comparison.runs,
                                  distinct_bodies=comparison.distinct_bodies,
                                  span=comparison.span,
                                  independence=comparison.independence,
                                  verdict=comparison.verdict))
    return out


# ---------------------------------------------------------------------------
# Cross-call measurement -- sets and counts only, no score
# ---------------------------------------------------------------------------


def values_at(body: Any, path: str) -> list[Any]:
    """Every value the normalised path addresses, in document order."""
    steps: list[str] = []
    token, rest, index = "", path[1:], 0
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

    current: list[Any] = [body]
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


@dataclass(frozen=True)
class PathHistory:
    """One identifier path's values across a sequence of calls. No score."""

    path: str
    calls: int
    present_in: int
    values_per_call: tuple[int, ...]
    common: int
    union: int
    appeared: tuple[str, ...]
    disappeared: tuple[str, ...]

    @property
    def values_fully_stable(self) -> bool:
        return self.common == self.union and not self.appeared and not self.disappeared


def path_histories(group: list[Call]) -> dict[str, PathHistory]:
    """Identifier paths across the group, with per-call value sets compared."""
    per_call = [set(inspect_body(c.body, status=200).identifier_paths()) for c in group]
    union_paths = set().union(*per_call) if per_call else set()

    out: dict[str, PathHistory] = {}
    for path in sorted(union_paths):
        seen_in = [n for n, paths in enumerate(per_call) if path in paths]
        value_sets = [{str(v) for v in values_at(c.body, path)} for c in group]
        counts = tuple(len(values_at(c.body, path)) for c in group)
        common = set.intersection(*value_sets) if value_sets else set()
        union = set().union(*value_sets) if value_sets else set()
        first, last = value_sets[0], value_sets[-1]
        out[path] = PathHistory(
            path=path, calls=len(group), present_in=len(seen_in),
            values_per_call=counts, common=len(common), union=len(union),
            appeared=tuple(sorted(last - first)), disappeared=tuple(sorted(first - last)),
        )
    return out


# ---------------------------------------------------------------------------
# The methodological review, asserted
# ---------------------------------------------------------------------------


def test_all_recorded_evidence_is_production_and_uncached():
    """Two preconditions for treating any of this as runtime evidence.

    Every run in the evidence tree ran against ``production``, so the isolation
    rule -- simulated evidence must never support a conclusion about a real API --
    is satisfied by construction here rather than by filtering. And the runtime
    has no cache, replay or offline path, so a recorded interaction is a send that
    actually happened.
    """
    environments = set()
    for api_dir in sorted(p for p in (REPO_ROOT / "evidence").iterdir() if p.is_dir()):
        for run in sorted(p for p in api_dir.iterdir() if p.is_dir()):
            manifest = run / "manifest.json"
            if manifest.exists():
                environments.add(json.loads(manifest.read_text("utf-8")).get("environment"))
    assert environments == {"production"}

    client = (REPO_ROOT / "lab" / "runtime" / "client.py").read_text("utf-8")
    for replay_word in ("cassette", "replay", "from_disk", "cache.get", "offline"):
        assert replay_word not in client


def test_the_three_kinds_of_repetition_are_all_present_and_distinguished():
    """The distinction Phase 3.7 rests on, measured on real endpoints.

    One example of each, so the classification is grounded rather than asserted:
    ``/referencedata`` was called once and read twice; NONBM fired seven sends
    inside one run in sixteen seconds; ``/poi`` was called in two runs three days
    apart.
    """
    referencedata = calls_for("open_charge_map/get__referencedata")
    assert len(referencedata) == 1
    assert observation_slots("open_charge_map/get__referencedata") == 2
    assert classify(referencedata).independence == SAME_RECORDING

    nonbm = group_by_context(calls_for("elexon/get__datasets_NONBM"))
    busiest = max(nonbm.values(), key=len)
    same_run = classify(busiest)
    assert same_run.calls == 7 and same_run.runs == 1
    assert same_run.independence == SAME_RUN
    assert same_run.span < timedelta(seconds=30)  # sixteen seconds apart

    poi = classify(calls_for("open_charge_map/get__poi"))
    assert poi.independence == CROSS_RUN
    assert poi.runs == 2
    assert poi.span > timedelta(days=3)


def test_cross_run_independence_is_not_enough_on_its_own():
    """A three-day gap and a byte-identical answer. Real, and uninformative.

    ``/poi`` is the cleanest independence in the corpus by elapsed time and its
    two responses share one ``body_sha256``. That is consistent with the data not
    changing and equally consistent with a cached or edge-served response, and the
    evidence tree cannot tell those apart. So it is excluded from the stability
    findings rather than counted as five stable identifiers.
    """
    poi = classify(calls_for("open_charge_map/get__poi"))
    assert poi.independence == CROSS_RUN
    assert poi.distinct_bodies == 1
    assert poi.verdict == IDENTICAL_BODY
    assert not poi.informative

    # It does have identifiers, so it is excluded for the body reason alone.
    structure = inspect_body(calls_for("open_charge_map/get__poi")[0].body, status=200)
    assert len(structure.identifier_paths()) == 8


def test_only_one_endpoint_can_answer_the_research_question():
    """The central limitation, counted.

    Across every endpoint and request context in the corpus, exactly one
    comparison is cross-run, carries identifier paths and returned more than one
    distinct body. Every other repeated observation fails at least one of the
    three requirements.
    """
    comparisons = all_comparisons()
    usable = [c for c in comparisons if c.informative]

    assert [c.endpoint for c in usable] == ["elexon/get__generation_outturn_current"]
    assert (usable[0].calls, usable[0].runs, usable[0].distinct_bodies) == (3, 3, 3)
    assert usable[0].span > timedelta(days=2)

    reasons = defaultdict(int)
    independence = defaultdict(int)
    for comparison in comparisons:
        reasons[comparison.verdict] += 1
        independence[comparison.independence] += 1

    # 113 endpoint-and-context comparisons exist. One of them is usable.
    assert len(comparisons) == 113
    assert dict(reasons) == {SINGLE_CALL: 92, IDENTICAL_BODY: 11,
                             NO_IDENTIFIER: 5, NOT_CROSS_RUN: 4, USABLE: 1}
    assert dict(independence) == {SAME_RECORDING: 92, CROSS_RUN: 17, SAME_RUN: 4}


def test_the_best_independence_in_the_corpus_has_no_identifiers_at_all():
    """Open-Meteo ``/v1/forecast``: five runs, four distinct bodies, nothing to compare.

    By every independence measure this is the richest repeated observation
    available -- and it is columnar, so ``identifier_paths`` returns nothing and
    the endpoint contributes zero evidence to this phase.
    """
    groups = group_by_context(calls_for("open_meteo/get__v1_forecast"))
    best = max(groups.values(), key=lambda g: len({c.run for c in g}))
    comparison = classify(best)

    assert comparison.independence == CROSS_RUN
    assert (comparison.calls, comparison.runs, comparison.distinct_bodies) == (5, 5, 4)
    assert comparison.span > timedelta(hours=15)
    assert comparison.verdict == NO_IDENTIFIER
    assert all(inspect_body(c.body, status=200).identifier_paths() == [] for c in best)


# ---------------------------------------------------------------------------
# The one real case
# ---------------------------------------------------------------------------


OUTTURN = "elexon/get__generation_outturn_current"


def usable_group() -> list[Call]:
    groups = group_by_context(calls_for(OUTTURN))
    return next(g for g in groups.values() if classify(g).informative)


def test_the_one_real_case_identifier_persists_while_every_measure_changes():
    """Three independent looks, two days apart, three different bodies.

    All twenty ``fuelType`` values are present in every call -- nothing appeared,
    nothing disappeared, nothing was reused under a different value. Every other
    field in the record differs across all three.

    This is the only place in the corpus where identifier persistence is
    observable at all, and it is a clean observation: identity held while the
    payload moved.
    """
    group = usable_group()
    assert len(group) == 3
    assert len({c.run for c in group}) == 3
    assert len({c.body_sha256 for c in group}) == 3
    assert group[-1].started_at - group[0].started_at > timedelta(days=2)

    histories = path_histories(group)
    assert list(histories) == ["$[].fuelType"]
    fuel = histories["$[].fuelType"]

    assert fuel.present_in == 3
    assert fuel.values_per_call == (20, 20, 20)
    assert (fuel.common, fuel.union) == (20, 20)
    assert fuel.appeared == () and fuel.disappeared == ()
    assert fuel.values_fully_stable

    # And what moved: every measurement, in every call.
    measurements = ("currentUsage", "currentPercentage", "halfHourUsage",
                    "halfHourPercentage", "twentyFourHourUsage", "twentyFourHourPercentage")
    for field in measurements:
        assert len({tuple(r[field] for r in c.body) for c in group}) == 3, field
    assert len({tuple(r["dataset"] for r in c.body) for c in group}) == 1


def test_the_only_stable_identifier_observed_is_a_dimension_not_an_entity_id():
    """The qualification that keeps the result honest.

    ``fuelType`` is BIOMASS, CCGT, COAL and so on: a closed vocabulary of fuel
    categories, and the natural key of a "generation by fuel type" row. It is
    stable because the categories are fixed, not because an entity was tracked.

    So the single real observation of cross-call identifier persistence says
    nothing about whether a *generated* identifier would persist, which is the
    case ingestion actually depends on.
    """
    group = usable_group()
    fuels = {r["fuelType"] for r in group[0].body}

    assert {"BIOMASS", "CCGT", "COAL", "NUCLEAR"} <= fuels
    assert len(fuels) == 20
    assert all(isinstance(f, str) and f.isupper() for f in fuels)

    # Every row is one category, and the categories are the whole population.
    assert len(group[0].body) == len(fuels)
    ground_truth = measure(group[0].body)
    assert ground_truth["fuelType"].complete_and_unique
    # No generated-looking id exists anywhere on these records.
    assert not [f for f in ground_truth if f.lower().endswith("id")]


def test_request_context_explains_the_phase_3_6_path_instability():
    """A refinement of a Phase 3.6 measurement, not a correction of it.

    Phase 3.6 measured that this endpoint reports ``$[].fuelType`` on its 20-row
    calls and nothing on its 1-row calls, and recorded that identifier evidence is
    a property of the sample. Phase 3.7's finer grouping says *why*: the one-row
    calls carry ``fuelType=WIND``, a filter. They are a different request context.

    Within a context the identifier path set does not move. Across contexts it
    does, which is Phase 3.4's rule about observation identity reappearing.
    """
    groups = group_by_context(calls_for(OUTTURN))
    assert len(groups) == 2

    unfiltered = [g for k, g in groups.items() if "fuelType=" not in k]
    filtered = [g for k, g in groups.items() if "fuelType=WIND" in k]
    assert len(unfiltered) == 1 and len(filtered) == 1

    assert [len(c.body) for c in unfiltered[0]] == [20, 20, 20]
    assert [len(c.body) for c in filtered[0]] == [1, 1]

    assert list(path_histories(unfiltered[0])) == ["$[].fuelType"]
    assert list(path_histories(filtered[0])) == []  # one row: below the two-value minimum
    # Phase 3.6's observation is unchanged; only its attribution is sharpened.


# ---------------------------------------------------------------------------
# The cross-run comparisons that are independent but uninformative
# ---------------------------------------------------------------------------


def test_every_other_cross_run_comparison_returned_an_identical_body():
    """Six more cross-run comparisons carry identifiers, and all repeat one body.

    They are reported rather than dropped, because "we looked twice and the bytes
    were the same" is a real observation -- it is simply not evidence about
    identifier persistence, since nothing in the response moved.
    """
    informative, identical = [], []
    for comparison in all_comparisons():
        if comparison.independence != CROSS_RUN:
            continue
        if comparison.verdict == USABLE:
            informative.append(comparison.endpoint)
        elif comparison.verdict == IDENTICAL_BODY:
            group = next(g for g in group_by_context(calls_for(comparison.endpoint)).values()
                         if g[0].context == comparison.context)
            if any(inspect_body(c.body, status=200).identifier_paths() for c in group):
                identical.append(comparison.endpoint)

    assert informative == [OUTTURN]
    assert sorted(identical) == [
        "elexon/get__balancing_dynamic_dynamicParameters_all",
        "elexon/get__datasets_ATL_stream",
        "elexon/get__forecast_demand_daily_evolution",
        "nager_date/get__api_v3_AvailableCountries",
        "open_charge_map/get__poi",
        "smard/get__chart_data_filter_region_index_resolution_json",
    ]


def test_in_every_usable_and_identical_comparison_nothing_appeared_or_disappeared():
    """Questions 4, 5, 6 and 7, answered with zeroes across the whole corpus.

    Not one identifier value appeared, disappeared or changed in any cross-run
    comparison the corpus contains. Six of the seven comparisons could not have
    shown a change -- the bytes were identical -- so the zero is mostly a
    restatement of that, and the seventh is a single genuine observation.
    """
    checked = 0
    for comparison in all_comparisons():
        if comparison.independence != CROSS_RUN:
            continue
        group = next(g for g in group_by_context(calls_for(comparison.endpoint)).values()
                     if g[0].context == comparison.context)
        for history in path_histories(group).values():
            checked += 1
            assert history.appeared == (), (comparison.endpoint, history.path)
            assert history.disappeared == (), (comparison.endpoint, history.path)
            assert history.present_in == history.calls, (comparison.endpoint, history.path)
    assert checked == 17  # identifier paths compared across the 17 cross-run groups


def test_nested_and_parent_scoped_identifiers_are_stable_only_in_identical_bodies():
    """Questions 9, 10 and 11, and why each is unanswered.

    The nested case (``$[].Connections[].ID``) and the parent-scoped case
    (``settlementPeriod``) are both cross-run and both byte-identical, so their
    stability is the stability of an unchanged response. The composite key that
    Phase 3.6 identified as the true key -- ``(settlementDate, settlementPeriod)``
    -- has no representation to compare across calls in the first place.
    """
    poi = classify(calls_for("open_charge_map/get__poi"))
    assert poi.verdict == IDENTICAL_BODY
    poi_group = calls_for("open_charge_map/get__poi")
    nested = path_histories(poi_group)["$[].Connections[].ID"]
    assert nested.values_fully_stable and poi.distinct_bodies == 1

    atl = group_by_context(calls_for("elexon/get__datasets_ATL_stream"))
    group = max(atl.values(), key=lambda g: len({c.run for c in g}))
    assert classify(group).verdict == IDENTICAL_BODY
    scoped = path_histories(group)["$[].settlementPeriod"]
    assert scoped.values_fully_stable

    # The composite key is visible in the data and nowhere in the measurements.
    rows = records_at(group[0].body, "$")
    assert len({(r["settlementDate"], r["settlementPeriod"]) for r in rows}) == len(rows)
    assert all("," not in path for path in path_histories(group))


def test_identifier_coverage_does_not_move_across_any_cross_run_comparison():
    """Question 8. Coverage is constant wherever it could be compared."""
    moved = []
    for comparison in all_comparisons():
        if comparison.independence != CROSS_RUN:
            continue
        group = next(g for g in group_by_context(calls_for(comparison.endpoint)).values()
                     if g[0].context == comparison.context)
        for path in path_histories(group):
            if not path.endswith("]") and path.count("[]") == 1:
                field = path.split("[].", 1)[1]
                candidate = path.split("[].", 1)[0]
                coverages = set()
                for call in group:
                    stats = measure(records_at(call.body, candidate)).get(field)
                    if stats:
                        coverages.add(round(stats.coverage, 6))
                if len(coverages) > 1:
                    moved.append((comparison.endpoint, path))
    assert moved == []


# ---------------------------------------------------------------------------
# SYNTHETIC -- the shapes the corpus cannot supply
# ---------------------------------------------------------------------------

#: SYNTHETIC. Two independent calls where every id changed and a natural key did
#: not. Not a claim that any API in this corpus behaves this way.
SYNTHETIC_CHANGED = [
    {"rows": [{"id": 1, "sku": "A-100"}, {"id": 2, "sku": "B-200"}]},
    {"rows": [{"id": 77, "sku": "A-100"}, {"id": 78, "sku": "B-200"}]},
]

#: SYNTHETIC. One row retired and one added between calls.
SYNTHETIC_CHURN = [
    {"rows": [{"id": 1}, {"id": 2}, {"id": 3}]},
    {"rows": [{"id": 2}, {"id": 3}, {"id": 4}]},
]

#: SYNTHETIC. An identifier path present in one call and absent in the next.
SYNTHETIC_PATH_DROPS = [
    {"rows": [{"id": 1, "ref": "r1"}, {"id": 2, "ref": "r2"}]},
    {"rows": [{"id": 3, "ref": "r9"}, {"id": 4, "ref": "r9"}]},
]


def synthetic(bodies: list[dict]) -> list[Call]:
    base = datetime.fromisoformat("2026-01-01T00:00:00+00:00")
    return [Call(interaction_id=f"synthetic-{n}", run=f"synthetic-run-{n}",
                 context="/synthetic?", body_sha256=f"synthetic-{n}",
                 started_at=base + timedelta(days=n), body=body)
            for n, body in enumerate(bodies)]


def test_synthetic_a_changed_identifier_is_measurable_but_absent_from_the_corpus():
    """SYNTHETIC. The measurement works; the corpus has no instance of it.

    Every ``id`` is replaced between calls while every ``sku`` persists. The
    measurement separates them cleanly -- which establishes that the zeroes above
    are a fact about this evidence, not an artefact of the method.
    """
    group = synthetic(SYNTHETIC_CHANGED)
    histories = path_histories(group)

    ids = histories["$.rows[].id"]
    assert ids.common == 0 and ids.union == 4
    assert ids.appeared == ("77", "78") and ids.disappeared == ("1", "2")
    assert not ids.values_fully_stable

    skus = histories["$.rows[].sku"]
    assert skus.values_fully_stable
    assert (skus.common, skus.union) == (2, 2)


def test_synthetic_partial_churn_is_distinguishable_from_full_replacement():
    """SYNTHETIC. One retired, one added, two carried over."""
    history = path_histories(synthetic(SYNTHETIC_CHURN))["$.rows[].id"]
    assert (history.common, history.union) == (2, 4)
    assert history.appeared == ("4",)
    assert history.disappeared == ("1",)


def test_synthetic_an_identifier_path_that_stops_qualifying_between_calls():
    """SYNTHETIC. Question 5, at the level of the path rather than the value.

    ``ref`` is unique in the first call and repeats in the second, so it is an
    identifier path in one observation and not in the next. Nothing like this
    occurs in the corpus: within a request context, every identifier path present
    in one call is present in all of them.
    """
    group = synthetic(SYNTHETIC_PATH_DROPS)
    per_call = [set(inspect_body(c.body, status=200).identifier_paths()) for c in group]
    assert "$.rows[].ref" in per_call[0]
    assert "$.rows[].ref" not in per_call[1]

    history = path_histories(group)["$.rows[].ref"]
    assert history.present_in == 1 and history.calls == 2
    # Contrast with every real cross-run group, where present_in == calls.


def test_the_history_carries_no_score_and_synthetic_evidence_stays_separate():
    """Research boundaries: counts and sets only, and no mixing of fixtures.

    The corpus-wide findings above are computed from :func:`all_comparisons`,
    which reads the evidence tree alone. Synthetic calls are constructed here and
    never enter it.
    """
    fields = set(PathHistory.__dataclass_fields__)
    assert fields == {"path", "calls", "present_in", "values_per_call",
                      "common", "union", "appeared", "disappeared"}
    for forbidden in ("score", "confidence", "probability", "weight", "stability_ratio"):
        assert forbidden not in fields

    assert all(not c.endpoint.startswith("synthetic") for c in all_comparisons())
    assert all(c.run.startswith("synthetic-run") for c in synthetic(SYNTHETIC_CHURN))


# ---------------------------------------------------------------------------
# Earlier phases intact
# ---------------------------------------------------------------------------


def test_phases_3_1_to_3_6_behaviour_is_unchanged():
    """No production code changed, and every earlier measurement still holds."""
    import inspect as py_inspect

    from lab.bench.inspect import RecordCandidate
    from lab.destinations import SourcePayload
    from tests.test_documentation_evidence import CORROBORATED, documentary_evidence
    from tests.test_identifier_evidence import claimed_for, documented
    from tests.test_structural_containment import containments

    assert list(py_inspect.signature(inspect_body).parameters) == [
        "body", "status", "content_type", "byte_length"]
    assert set(RecordCandidate.__dataclass_fields__) == {
        "path", "kind", "count", "score", "reason", "caveat", "keys"}
    for invented in ("records", "dataset", "rows", "candidate", "stability"):
        assert invented not in set(SourcePayload.__dataclass_fields__)

    poi = inspect_body(calls_for("open_charge_map/get__poi")[0].body, status=200)
    # 3.2: cardinality still saturates.
    assert (inspect_body({"t": [{"i": n} for n in range(20)]}).candidates[0].score
            == inspect_body({"t": [{"i": n} for n in range(2000)]}).candidates[0].score)
    # 3.3: documentation still corroborates both candidates.
    assert len([e for e in documentary_evidence(poi, documented("open_charge_map", "get__poi"))
                if e.verdict == CORROBORATED]) == 2
    # 3.4: still two distinct recorded calls.
    assert len(calls_for("open_charge_map/get__poi")) == 2
    # 3.5: the containment relation is unchanged.
    assert [(c.outer, c.inner) for c in containments(poi)] == [("$", "$[].Connections")]
    # 3.6: both candidates still carry identifiers.
    assert claimed_for(poi, "$") and claimed_for(poi, "$[].Connections")
