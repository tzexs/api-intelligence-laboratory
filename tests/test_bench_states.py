"""Value proposals, cross-parameter constraints, and the execution-state ladder.

The ladder's central property is that ``unknown`` never degrades to ``no``.
Findings 0006 exists because one boolean was standing in for eleven questions,
and "we did not look" was indistinguishable from "it does not work".
"""

from __future__ import annotations

from pathlib import Path

import httpx
import pytest
import respx
import yaml

from lab.bench.constraints import applicable_constraints
from lab.bench.constraints import check as check_constraints
from lab.bench.diagnosis import WORDING, Audience, explain
from lab.bench.model import BenchConfig, Constraint, Parameter
from lab.bench.plan import BlockReason, RequestPlan, plan
from lab.bench.propose import ValueSource, propose
from lab.bench.registry import endpoint_from_dict, load_bench_api
from lab.bench.runner import run_endpoints
from lab.bench.state import Answer, Stage, api_surface, endpoint_state, read_history

BASE = "https://api.demo.invalid"


# ---------------------------------------------------------------------------
# Value proposals
# ---------------------------------------------------------------------------


def _param(**kw) -> Parameter:
    return Parameter.model_validate({"name": "p", "in": "query", **kw})


def test_example_beats_default_beats_enum():
    both = _param(example="from-example", default="from-default", enum=["from-enum"])
    assert propose(both).source is ValueSource.SPEC_EXAMPLE
    assert propose(both).value == "from-example"

    no_example = _param(default="from-default", enum=["from-enum"])
    assert propose(no_example).source is ValueSource.SPEC_DEFAULT

    only_enum = _param(enum=["a", "b"])
    assert propose(only_enum).source is ValueSource.SPEC_ENUM
    assert propose(only_enum).value == "a"


def test_a_date_is_generated_deterministically_not_invented():
    assert propose(_param(type="string", format="date")).source is ValueSource.GENERATED


def test_nothing_documented_yields_unresolved_never_a_guess():
    """The four Elexon operations of Findings 0006 §5 stay blocked, correctly."""
    proposal = propose(_param(type="integer"))
    assert proposal.source is ValueSource.UNRESOLVED
    assert not proposal.resolved
    assert proposal.value is None
    assert "invented" in proposal.note


def test_an_undeclared_path_variable_is_unresolved_and_says_why():
    proposal = propose(None, name="mystery")
    assert not proposal.resolved
    assert "never declares it" in proposal.note


def test_documented_flag_separates_provider_values_from_generated_ones():
    assert propose(_param(example="x")).documented is True
    assert propose(_param(type="string", format="date")).documented is False


# ---------------------------------------------------------------------------
# The planner consuming proposals — Findings 0006 §5
# ---------------------------------------------------------------------------


API_YAML = {
    "id": "demo", "provider": "D", "name": "Demo", "tier": "A",
    "base_url": BASE, "allowed_hosts": ["api.demo.invalid"],
    "auth": {"mode": "none", "required": False},
}


@pytest.fixture
def corpus(root: Path) -> Path:
    d = root / "corpus" / "demo"
    (d / "endpoints").mkdir(parents=True, exist_ok=True)
    (d / "api.yaml").write_text(yaml.safe_dump(API_YAML), encoding="utf-8")
    return root


def _endpoint(**over):
    base = {
        "id": "get__things",
        "operation": {"method": "GET", "path": "/things", "server": BASE},
        "parameters": [],
        "declared": {},
        "runtime": {},
    }
    return endpoint_from_dict({**base, **over}, api_id="demo", path_hint="t.yaml")


def _plan(endpoint, corpus_root, config=None, **kw):
    api = load_bench_api(corpus_root, "demo")
    return plan(endpoint=endpoint, spec=api.spec, config=config or BenchConfig(),
                auth=api.spec.auth.to_config(), **kw)


def test_a_required_parameter_is_filled_from_the_specs_example(corpus: Path):
    endpoint = _endpoint(parameters=[
        {"name": "bmUnit", "in": "query", "required": True, "type": "string",
         "example": "T_MILWW-1"},
    ])
    p = _plan(endpoint, corpus)
    assert p.executable
    assert p.query["bmUnit"] == "T_MILWW-1"
    assert p.provenance["bmUnit"] == "spec_example"


def test_an_optional_parameters_example_is_offered_not_sent(corpus: Path):
    """Silently adding a filter nobody asked for narrows every baseline call."""
    endpoint = _endpoint(parameters=[
        {"name": "flavour", "in": "query", "required": False, "type": "string",
         "example": "sweet"},
    ])
    p = _plan(endpoint, corpus)
    assert p.executable
    assert "flavour" not in p.query


def test_operator_configuration_still_beats_a_spec_example(corpus: Path):
    endpoint = _endpoint(
        parameters=[{"name": "bmUnit", "in": "query", "required": True,
                     "type": "string", "example": "T_MILWW-1"}],
        runtime={"parameters": {"bmUnit": "MINE"}},
    )
    p = _plan(endpoint, corpus)
    assert p.query["bmUnit"] == "MINE"
    assert p.provenance["bmUnit"] == "endpoint"

    p2 = _plan(endpoint, corpus, overrides={"bmUnit": "CALLER"})
    assert p2.query["bmUnit"] == "CALLER"
    assert p2.provenance["bmUnit"] == "caller"


def test_a_required_parameter_with_nothing_documented_still_blocks(corpus: Path):
    endpoint = _endpoint(parameters=[
        {"name": "year", "in": "query", "required": True, "type": "integer"},
    ])
    p = _plan(endpoint, corpus)
    assert p.blocked is BlockReason.MISSING_REQUIRED_PARAMETER
    assert "no example, default or enum" in p.detail


def test_a_path_variable_is_filled_from_its_example(corpus: Path):
    endpoint = _endpoint(
        operation={"method": "GET", "path": "/things/{bidOffer}", "server": BASE},
        parameters=[{"name": "bidOffer", "in": "path", "required": True,
                     "type": "string", "example": "bid"}],
    )
    p = _plan(endpoint, corpus)
    assert p.executable
    assert p.url.endswith("/things/bid")


# ---------------------------------------------------------------------------
# Dependencies — Findings 0006 §7
# ---------------------------------------------------------------------------


def test_a_declared_dependency_blocks_differently_from_a_missing_parameter(corpus: Path):
    endpoint = _endpoint(
        operation={"method": "GET", "path": "/series/{timestamp}", "server": BASE},
        parameters=[],
        dependencies=[{
            "parameter": "timestamp",
            "source_endpoint": "get__index",
            "source_path": "$.timestamps[]",
            "basis": "operator",
            "note": "only the index endpoint enumerates legal values",
        }],
    )
    p = _plan(endpoint, corpus)
    assert p.blocked is BlockReason.UNRESOLVED_DEPENDENCY
    assert "get__index" in p.detail
    assert "$.timestamps[]" in p.detail
    # And the engineer can still supply it by hand.
    assert _plan(endpoint, corpus, overrides={"timestamp": "123"}).executable


def test_an_undeclared_missing_path_variable_keeps_the_plain_reason(corpus: Path):
    endpoint = _endpoint(
        operation={"method": "GET", "path": "/series/{timestamp}", "server": BASE},
    )
    assert _plan(endpoint, corpus).blocked is BlockReason.UNRESOLVED_PATH_VARIABLE


# ---------------------------------------------------------------------------
# Cross-parameter constraints — Findings 0005 §3.1, 0006 §6
# ---------------------------------------------------------------------------


def test_mutual_exclusion_is_detected_before_sending():
    endpoint = _endpoint(
        parameters=[{"name": n, "in": "query"} for n in
                    ("forecast_days", "start_date", "end_date")],
        constraints=[{
            "kind": "mutually_exclusive",
            "parameters": ["forecast_days", "start_date", "end_date"],
            "basis": "observed",
            "note": "HTTP 400 from the provider",
        }],
    )
    clean = check_constraints(endpoint, {"start_date": "2026-01-01"})
    assert clean == []

    bad = check_constraints(
        endpoint, {"forecast_days": 7, "start_date": "2026-01-01"})
    assert len(bad) == 1
    assert bad[0].kind == "mutually_exclusive"
    assert bad[0].basis == "observed"
    assert bad[0].certain is True


def test_a_date_range_cap_is_detected():
    endpoint = _endpoint(
        parameters=[{"name": n, "in": "query"} for n in ("snapshotAt", "until")],
        constraints=[{
            "kind": "max_range_days", "parameters": ["snapshotAt", "until"],
            "value": 31, "basis": "observed",
        }],
    )
    ok = check_constraints(endpoint, {"snapshotAt": "2026-08-01", "until": "2026-08-10"})
    assert ok == []
    bad = check_constraints(endpoint, {"snapshotAt": "2022-09-01", "until": "2026-08-11"})
    assert bad and bad[0].kind == "max_range_days"
    assert "caps it at 31" in bad[0].message


def test_an_unpaired_date_bound_is_flagged_generically():
    """Findings 0006 §6.1 — 14 endpoints sent a lower bound with no upper bound."""
    endpoint = _endpoint(
        parameters=[
            {"name": "from", "in": "query", "format": "date-time"},
            {"name": "to", "in": "query", "format": "date-time"},
        ],
        declared={"date_params": {"value": ["from", "to"], "basis": "spec"}},
    )
    assert check_constraints(endpoint, {"from": "2026-01-01", "to": "2026-01-02"}) == []
    unpaired = check_constraints(endpoint, {"from": "2026-01-01"})
    assert len(unpaired) == 1
    assert unpaired[0].certain is False, "a heuristic pairing must not claim certainty"


def test_the_planner_sends_neither_bound_rather_than_half_a_window(corpus: Path):
    """An unpaired bound is strictly worse than no filter: it 400s."""
    endpoint = _endpoint(
        parameters=[
            {"name": "measurementDateTimeFrom", "in": "query", "format": "date-time"},
            {"name": "measurementDateTimeTo", "in": "query", "format": "date-time"},
        ],
        declared={
            "date_params": {
                "value": ["measurementDateTimeFrom", "measurementDateTimeTo"],
                "basis": "spec",
            }
        },
    )
    p = _plan(endpoint, corpus)
    assert p.executable
    assert "measurementDateTimeFrom" not in p.query
    assert "measurementDateTimeTo" not in p.query


def test_an_api_wide_constraint_applies_only_where_the_parameters_exist():
    config = BenchConfig(constraints=(
        Constraint(kind="mutually_exclusive",
                   parameters=("forecast_days", "start_date"), basis="observed"),
    ))
    concerned = _endpoint(parameters=[
        {"name": "forecast_days", "in": "query"}, {"name": "start_date", "in": "query"}])
    unconcerned = _endpoint(parameters=[{"name": "latitude", "in": "query"}])

    assert len(applicable_constraints(concerned, config)) == 1
    assert applicable_constraints(unconcerned, config) == []


# ---------------------------------------------------------------------------
# The execution-state ladder
# ---------------------------------------------------------------------------


def _write(root: Path, definition: dict) -> None:
    (root / "corpus" / "demo" / "endpoints" / f"{definition['id']}.yaml").write_text(
        yaml.safe_dump(definition), encoding="utf-8")


def test_untried_endpoints_report_unknown_not_no(corpus: Path):
    """The distinction the whole module exists for."""
    _write(corpus, {
        "id": "get__things",
        "source": {"kind": "openapi", "artifact_id": "src_x"},
        "operation": {"method": "GET", "path": "/things", "server": BASE},
        "parameters": [], "declared": {}, "runtime": {},
    })
    api = load_bench_api(corpus, "demo")
    state = endpoint_state(api, api.endpoint("get__things"))

    assert state.answer(Stage.REQUEST_CONSTRUCTIBLE) is Answer.YES
    for stage in (Stage.REQUEST_SENT, Stage.HTTP_SUCCESS, Stage.DATA_RETURNED):
        assert state.answer(stage) is Answer.UNKNOWN, stage
    assert state.headline == "constructible_untried"


def test_a_2xx_nobody_inspected_is_uncounted_not_empty(corpus: Path, root: Path):
    _write(corpus, {
        "id": "get__things",
        "source": {"kind": "openapi", "artifact_id": "src_x"},
        "operation": {"method": "GET", "path": "/things", "server": BASE},
        "parameters": [], "declared": {}, "runtime": {},
    })
    api = load_bench_api(corpus, "demo")
    with respx.mock(assert_all_called=False) as router:
        router.get(f"{BASE}/things").mock(return_value=httpx.Response(200, json={"a": 1}))
        run_endpoints(api=api, endpoints=list(api.endpoints), experiment_ids=["basic"])

    state = endpoint_state(api, api.endpoint("get__things"),
                           read_history(root, "demo").get("get__things"))
    assert state.answer(Stage.HTTP_SUCCESS) is Answer.YES
    # `basic` does not inspect. Reporting "no data" here would be the bug.
    assert state.answer(Stage.DATA_RETURNED) is Answer.UNKNOWN
    assert state.answer(Stage.DATA_EMPTY) is Answer.UNKNOWN
    assert "never counted" in [r.detail for r in state.rungs if
                               r.stage is Stage.DATA_RETURNED][0]


def test_an_inspected_empty_payload_is_reported_as_empty(corpus: Path, root: Path):
    _write(corpus, {
        "id": "get__things",
        "source": {"kind": "openapi", "artifact_id": "src_x"},
        "operation": {"method": "GET", "path": "/things", "server": BASE},
        "parameters": [], "declared": {}, "runtime": {},
    })
    api = load_bench_api(corpus, "demo")
    with respx.mock(assert_all_called=False) as router:
        router.get(f"{BASE}/things").mock(return_value=httpx.Response(200, json={"data": []}))
        run_endpoints(api=api, endpoints=list(api.endpoints),
                      experiment_ids=["basic", "shape"])

    state = endpoint_state(api, api.endpoint("get__things"),
                           read_history(root, "demo").get("get__things"))
    assert state.answer(Stage.DATA_RETURNED) is Answer.NO
    assert state.answer(Stage.DATA_EMPTY) is Answer.YES
    assert state.headline == "data_empty"


def test_a_blocked_endpoint_never_claims_to_have_failed(corpus: Path):
    _write(corpus, {
        "id": "get__thing_id",
        "source": {"kind": "openapi", "artifact_id": "src_x"},
        "operation": {"method": "GET", "path": "/things/{id}", "server": BASE},
        "parameters": [], "declared": {}, "runtime": {},
    })
    api = load_bench_api(corpus, "demo")
    state = endpoint_state(api, api.endpoint("get__thing_id"))
    assert state.answer(Stage.REQUEST_BLOCKED) is Answer.YES
    assert state.answer(Stage.HTTP_SUCCESS) is Answer.UNKNOWN
    assert state.headline.startswith("blocked:")


def test_the_surface_funnel_keeps_the_five_reasons_apart(corpus: Path):
    for defn in (
        {"id": "a", "operation": {"method": "GET", "path": "/a", "server": BASE}},
        {"id": "b", "operation": {"method": "GET", "path": "/b/{x}", "server": BASE}},
        {"id": "c", "operation": {"method": "POST", "path": "/c", "server": BASE}},
    ):
        _write(corpus, {**defn, "source": {"kind": "openapi", "artifact_id": "src_x"},
                        "parameters": [], "declared": {}, "runtime": {}})

    surface = api_surface(corpus, load_bench_api(corpus, "demo"))
    assert surface["imported"] == 3
    assert surface["constructible"] == 1
    assert surface["blocked"] == 2
    assert set(surface["blocked_by_reason"]) == {
        "unresolved_path_variable", "method_not_allowed"}
    assert surface["never_requested"] == 3
    assert surface["returned_data"] == 0


def test_an_acquisition_gap_is_reported_not_hidden(corpus: Path):
    """"We never fetched the specification" is not "the endpoint does not work"."""
    _write(corpus, {"id": "a", "source": {"kind": "openapi", "artifact_id": "src_x"},
                    "operation": {"method": "GET", "path": "/a", "server": BASE},
                    "parameters": [], "declared": {}, "runtime": {}})
    (corpus / "corpus" / "demo" / "bench.yaml").write_text(
        yaml.safe_dump({"expected_documented": 9,
                        "acquisition_note": "eight specifications not acquired"}),
        encoding="utf-8")

    surface = api_surface(corpus, load_bench_api(corpus, "demo"))
    assert surface["documented"] == 9
    assert surface["acquired"] == 1
    assert surface["acquisition_gap"] == 8
    assert "not acquired" in surface["acquisition_gap_note"]


# ---------------------------------------------------------------------------
# Saying what is missing — Proposal 0016 §4.1
#
# The reader of these sentences is frequently not the person who can fix the
# problem, so every test here checks one of two things: that the sentence names
# the thing rather than its class, and that it names whom to ask.
# ---------------------------------------------------------------------------


def test_a_block_reason_names_the_parameter_not_its_class():
    said = explain("missing_required_parameter", ("settlementDate",))
    assert "settlementDate" in said.sentence
    assert "missing_required_parameter" not in said.sentence


def test_every_block_reason_has_a_sentence_and_a_recipient():
    """A blocker the planner can emit and the screen cannot explain is a bug."""
    for reason in BlockReason:
        said = explain(str(reason))
        assert said.sentence and said.fix
        assert said.audience_label
        assert str(reason) not in said.sentence, reason


def test_a_reason_that_names_subjects_says_what_they_are():
    """"3 parameters" is wrong about three HTTP verbs.

    A screen summarising a list too long to print needs a noun for it, and a
    reader who catches the wrong one stops trusting the sentence above it.
    """
    for reason, wording in WORDING.items():
        if wording.named:
            assert wording.subject_noun != "subjects", reason
    assert explain("method_not_allowed", ("DELETE",)).subject_noun == "methods"
    assert explain("missing_required_parameter", ("day",)).subject_noun == "parameters"


def test_an_unreachable_vault_is_never_phrased_as_an_absence():
    """Findings 0007's rule, carried up into English.

    "There is no key" and "we could not look" send a reader to two different
    people, and the second must not be written as the first.
    """
    said = explain("credential_unresolved", ("secret://demo/key",))
    assert "unknown" in said.sentence
    assert "secret://demo/key" in said.sentence
    assert said.audience is not Audience.OPERATOR

    absent = explain("missing_credentials", ("secret://demo/key",))
    assert absent.audience is Audience.OPERATOR
    assert absent.sentence != said.sentence


def test_a_reason_with_no_wording_reads_badly_rather_than_crashing():
    said = explain("a_blocker_nobody_wrote_words_for")
    assert said.sentence
    assert said.audience is Audience.PLATFORM


def test_a_long_list_of_subjects_is_named_then_counted():
    said = explain("missing_required_parameter", tuple("abcdefg"))
    assert "a, b, c, d and 3 more" in said.sentence


def test_the_plan_carries_what_the_blocker_is_about(corpus: Path):
    """The parameter name travels on the plan, not only inside the prose."""
    blocked = _plan(_endpoint(parameters=[
        {"name": "settlementDate", "in": "query", "required": True},
    ]), corpus)
    assert blocked.blocked is BlockReason.MISSING_REQUIRED_PARAMETER
    assert blocked.subjects == ("settlementDate",)
    assert "settlementDate" in blocked.diagnose().sentence

    path_var = _plan(_endpoint(
        operation={"method": "GET", "path": "/things/{id}", "server": BASE}), corpus)
    assert path_var.subjects == ("id",)

    refused = _plan(
        _endpoint(operation={"method": "DELETE", "path": "/things", "server": BASE}),
        corpus)
    assert refused.blocked is BlockReason.METHOD_NOT_ALLOWED
    assert refused.subjects == ("DELETE",)


def test_a_dependency_names_the_endpoint_to_run_not_the_parameter(corpus: Path):
    """§4.1: this reason's whole job is naming what somebody has to run first."""
    dependent = _plan(_endpoint(
        operation={"method": "GET", "path": "/things/{id}", "server": BASE},
        dependencies=[
            {"parameter": "id", "source_endpoint": "get__things",
             "source_path": "$.items[0].id"},
        ]), corpus)
    assert dependent.blocked is BlockReason.UNRESOLVED_DEPENDENCY
    assert dependent.subjects == ("get__things",)
    assert "get__things" in dependent.diagnose().sentence


def test_an_executable_plan_has_nothing_to_diagnose(corpus: Path):
    assert _plan(_endpoint(), corpus).diagnose() is None


def test_the_surface_names_which_parameter_on_which_endpoint(corpus: Path):
    """Proposal 0016 §3: the planner knew; the aggregate used to throw it away."""
    _write(corpus, {
        "id": "get__weekly", "source": {"kind": "openapi", "artifact_id": "src_x"},
        "operation": {"method": "GET", "path": "/weekly", "server": BASE},
        "parameters": [{"name": "settlementDate", "in": "query", "required": True}],
        "declared": {}, "runtime": {},
    })
    _write(corpus, {
        "id": "get__monthly", "source": {"kind": "openapi", "artifact_id": "src_x"},
        "operation": {"method": "GET", "path": "/monthly", "server": BASE},
        "parameters": [{"name": "settlementPeriod", "in": "query", "required": True}],
        "declared": {}, "runtime": {},
    })

    surface = api_surface(corpus, load_bench_api(corpus, "demo"))
    # The histogram is untouched; the sentences travel beside it.
    assert surface["blocked_by_reason"] == {"missing_required_parameter": 2}

    (said,) = surface["blocked_diagnosis"]
    assert said["count"] == 2
    assert sorted(said["subjects"]) == ["settlementDate", "settlementPeriod"]
    assert sorted(said["endpoints"]) == ["get__monthly", "get__weekly"]
    assert "settlementDate" in said["sentence"]
    assert said["audience_label"]


def test_the_loudest_blocker_is_reported_first(corpus: Path):
    """The reason holding most of the API is the one worth acting on first."""
    for i in range(3):
        _write(corpus, {
            "id": f"get__p{i}", "source": {"kind": "openapi", "artifact_id": "src_x"},
            "operation": {"method": "GET", "path": f"/p{i}/{{id}}", "server": BASE},
            "parameters": [], "declared": {}, "runtime": {},
        })
    _write(corpus, {
        "id": "del__thing", "source": {"kind": "openapi", "artifact_id": "src_x"},
        "operation": {"method": "DELETE", "path": "/thing", "server": BASE},
        "parameters": [], "declared": {}, "runtime": {},
    })

    surface = api_surface(corpus, load_bench_api(corpus, "demo"))
    assert [d["reason"] for d in surface["blocked_diagnosis"]] == [
        "unresolved_path_variable", "method_not_allowed"]
    assert [d["count"] for d in surface["blocked_diagnosis"]] == [3, 1]


def test_an_endpoint_state_says_its_blocker_out_loud(corpus: Path):
    _write(corpus, {
        "id": "get__thing", "source": {"kind": "openapi", "artifact_id": "src_x"},
        "operation": {"method": "GET", "path": "/thing", "server": BASE},
        "parameters": [{"name": "day", "in": "query", "required": True}],
        "declared": {}, "runtime": {},
    })
    api = load_bench_api(corpus, "demo")
    row = endpoint_state(api, api.endpoint("get__thing")).to_json()
    assert row["block_subjects"] == ["day"]
    assert "day" in row["diagnosis"]["sentence"]
    assert row["diagnosis"]["reason"] == "missing_required_parameter"


def test_an_unblocked_endpoint_carries_no_diagnosis(corpus: Path):
    _write(corpus, {
        "id": "get__fine", "source": {"kind": "openapi", "artifact_id": "src_x"},
        "operation": {"method": "GET", "path": "/fine", "server": BASE},
        "parameters": [], "declared": {}, "runtime": {},
    })
    api = load_bench_api(corpus, "demo")
    row = endpoint_state(api, api.endpoint("get__fine")).to_json()
    assert row["diagnosis"] is None
    assert row["block_subjects"] == []


def test_a_lifted_credential_block_takes_its_subject_with_it(corpus: Path):
    """A plan that stops being blocked must stop naming what blocked it.

    ``with_credential`` clears the blocker so an unauthenticated probe can still
    be sent. A subject left behind would have the preview naming a credential
    reference as the reason for a request it is about to make.
    """
    from lab.runtime.auth import CredentialState

    blocked = RequestPlan(
        endpoint_id="e", method="GET", url=BASE,
        blocked=BlockReason.MISSING_CREDENTIALS, detail="absent",
        subjects=("secret://demo/key",))
    assert blocked.with_credential(CredentialState.ABSENT).subjects == ()
    # Every other blocker survives, and so does its subject.
    other = RequestPlan(
        endpoint_id="e", method="GET", url=BASE,
        blocked=BlockReason.MISSING_REQUIRED_PARAMETER, subjects=("day",))
    assert other.with_credential(CredentialState.ABSENT).subjects == ("day",)
