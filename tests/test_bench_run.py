"""End to end, against a controllable provider.

Real requests, no network: ``respx`` intercepts at the transport, so the client,
the budget, the rate limiter, the recorder and the redactor all run exactly as
they do against a real API. That matters because the safety properties under
test here -- that a credential cannot reach an evidence file, that the budget is
shared across experiments -- are properties of that stack, not of a mock.
"""

from __future__ import annotations

import json
from pathlib import Path

import httpx
import pytest
import respx
import yaml

from lab.bench.evidence import (
    ObservationStatus,
    read_interactions,
    read_manifest,
    read_observations,
)
from lab.bench.registry import load_bench_api
from lab.bench.runner import EvaluationCorpusGuard, run_endpoints

BASE = "https://api.demo.invalid"

API_YAML = {
    "id": "demo",
    "provider": "Demo",
    "name": "Demo API",
    "tier": "B",
    "base_url": BASE,
    "allowed_hosts": ["api.demo.invalid"],
    "auth": {"mode": "bearer", "env_var": "DEMO_TOKEN", "required": False},
    "budget": {"max_requests": 30, "min_interval_seconds": 0.0},
}

ENDPOINT = {
    "id": "get__things",
    "operation": {"method": "GET", "path": "/things", "server": BASE},
    "parameters": [
        {"name": "page", "in": "query", "required": False, "type": "integer"},
        {"name": "pageSize", "in": "query", "required": False, "type": "integer"},
        {
            "name": "status",
            "in": "query",
            "required": False,
            "type": "string",
            "enum": ["active", "archived"],
        },
    ],
    "responses": [{"status": "200", "media_types": ["application/json"],
                   "schema_paths": ["$.items", "$.items[].id", "$.items[].updated_at"]}],
    "declared": {
        "pagination": {"value": "page_number", "basis": "heuristic", "note": "from names"},
        "pagination_params": {"value": {"page": "page", "size": "pageSize"},
                              "basis": "heuristic", "note": "from names"},
        "filters": {"value": ["status"], "basis": "spec"},
    },
}


def _corpus(root: Path, **api_overrides) -> None:
    target = root / "corpus" / "demo"
    (target / "endpoints").mkdir(parents=True, exist_ok=True)
    (target / "api.yaml").write_text(
        yaml.safe_dump({**API_YAML, **api_overrides}), encoding="utf-8"
    )
    (target / "endpoints" / "get__things.yaml").write_text(
        yaml.safe_dump(ENDPOINT), encoding="utf-8"
    )


def _page(page: int) -> dict:
    return {
        "total": 6,
        "items": [
            {"id": (page - 1) * 2 + n, "updated_at": f"2026-08-0{page}T00:00:0{n}Z"}
            for n in range(2)
        ],
    }


@pytest.fixture
def mocked():
    with respx.mock(assert_all_called=False) as router:
        router.get(f"{BASE}/things").mock(
            side_effect=lambda request: httpx.Response(
                200, json=_page(int(dict(request.url.params).get("page", 1)))
            )
        )
        yield router


# ---------------------------------------------------------------------------


def test_a_full_run_produces_evidence_for_every_experiment(root: Path, mocked):
    _corpus(root)
    api = load_bench_api(root, "demo")
    outcome = run_endpoints(api=api, endpoints=list(api.endpoints))

    assert outcome.run_dir.exists()
    assert outcome.run_dir.parent.parent.name == "evidence"

    observations = read_observations(outcome.run_dir)
    assert {o["experiment"] for o in observations} == {
        "basic", "auth", "shape", "schema", "errors",
        "pagination", "filter", "window", "ordering", "incremental",
    }
    # Every observation names the endpoint it is about and how it ended.
    assert all(o["endpoint_id"] == "get__things" for o in observations)
    assert all(o["status"] for o in observations)


def test_the_shape_experiment_finds_the_records(root: Path, mocked):
    _corpus(root)
    api = load_bench_api(root, "demo")
    outcome = run_endpoints(api=api, endpoints=list(api.endpoints), experiment_ids=["shape"])

    shape = outcome.observations[0]
    assert shape.status is ObservationStatus.COMPLETED
    best = shape.findings["structure"]["record_candidates"][0]
    assert best["path"] == "$.items"
    assert best["kind"] == "object_list"
    assert best["caveat"]


def test_pagination_reports_that_pages_differ_without_claiming_a_contract(root: Path, mocked):
    _corpus(root)
    api = load_bench_api(root, "demo")
    outcome = run_endpoints(api=api, endpoints=list(api.endpoints), experiment_ids=["pagination"])

    observation = outcome.observations[0]
    assert observation.findings["outcome"] == "pages_differ"
    assert observation.findings["nominated_style"]["basis"] == "heuristic"
    assert any("does NOT establish" in note for note in observation.notes)


def test_an_ignored_paging_parameter_is_reported_as_identical_pages(root: Path):
    """The failure mode that reads as success and loops forever."""
    _corpus(root)
    with respx.mock(assert_all_called=False) as router:
        router.get(f"{BASE}/things").mock(return_value=httpx.Response(200, json=_page(1)))
        api = load_bench_api(root, "demo")
        outcome = run_endpoints(
            api=api, endpoints=list(api.endpoints), experiment_ids=["pagination"]
        )

    assert outcome.observations[0].findings["outcome"] == "pages_identical"


def test_an_ignored_filter_is_told_apart_from_one_that_matched_everything(root: Path):
    """Equal counts are ambiguous. Byte-identical responses are not."""
    _corpus(root)
    with respx.mock(assert_all_called=False) as router:
        router.get(f"{BASE}/things").mock(return_value=httpx.Response(200, json=_page(1)))
        api = load_bench_api(root, "demo")
        outcome = run_endpoints(
            api=api, endpoints=list(api.endpoints), experiment_ids=["filter"]
        )

    observation = outcome.observations[0]
    assert observation.findings["outcome"] == "identical_response"
    assert observation.findings["response_identical"] is True
    assert any("appears to have been ignored" in n for n in observation.notes)


def test_a_filter_that_changes_the_records_is_not_called_ignored(root: Path):
    _corpus(root)
    seen: list[int] = []

    def vary(request):
        seen.append(len(seen))
        return httpx.Response(200, json=_page(len(seen)))

    with respx.mock(assert_all_called=False) as router:
        router.get(f"{BASE}/things").mock(side_effect=vary)
        api = load_bench_api(root, "demo")
        outcome = run_endpoints(
            api=api, endpoints=list(api.endpoints), experiment_ids=["filter"]
        )

    observation = outcome.observations[0]
    assert observation.findings["response_identical"] is False
    assert observation.findings["outcome"] == "no_change"
    assert any("cannot separate them" in n for n in observation.notes)


def test_the_budget_is_shared_across_experiments_and_aborts_the_run(root: Path, mocked):
    _corpus(root, budget={"max_requests": 2, "min_interval_seconds": 0.0})
    api = load_bench_api(root, "demo")
    outcome = run_endpoints(api=api, endpoints=list(api.endpoints))

    assert outcome.requests_spent <= 2
    assert outcome.aborted or any(
        o.findings.get("budget_exhausted") for o in outcome.observations
    )


def test_a_run_against_the_evaluation_corpus_is_refused_by_default(root: Path):
    _corpus(root, role="evaluation")
    api = load_bench_api(root, "demo")
    with pytest.raises(EvaluationCorpusGuard):
        run_endpoints(api=api, endpoints=list(api.endpoints))


def test_a_dry_run_sends_nothing_and_still_records_the_plan(root: Path):
    _corpus(root)
    api = load_bench_api(root, "demo")
    with respx.mock(assert_all_called=False) as router:
        route = router.get(f"{BASE}/things").mock(return_value=httpx.Response(200, json={}))
        outcome = run_endpoints(api=api, endpoints=list(api.endpoints), dry_run=True)
        assert not route.called

    assert outcome.requests_spent == 0
    observation = read_observations(outcome.run_dir)[0]
    assert observation["experiment"] == "plan"
    assert observation["plans"][0]["url"].startswith(BASE)


# ---------------------------------------------------------------------------
# Secrets
# ---------------------------------------------------------------------------


SECRET = "tok_live_do_not_record_me_0000"


def test_no_credential_reaches_any_evidence_file(root: Path, mocked, monkeypatch):
    """The requirement that has no acceptable failure mode."""
    monkeypatch.setenv("DEMO_TOKEN", SECRET)
    _corpus(root, auth={"mode": "bearer", "env_var": "DEMO_TOKEN", "required": True})
    api = load_bench_api(root, "demo")
    outcome = run_endpoints(api=api, endpoints=list(api.endpoints))

    assert outcome.requests_spent > 0, "the run must actually have sent authenticated requests"
    for path in sorted(outcome.run_dir.iterdir()):
        assert SECRET not in path.read_text("utf-8"), f"credential leaked into {path.name}"

    # And the fact that a credential *was* attached is still recorded, because
    # without it a 200 and a 401 cannot be interpreted.
    interactions = read_interactions(outcome.run_dir)
    assert any(i["request"]["auth_present"] for i in interactions)


def test_a_credential_in_a_query_parameter_is_redacted_too(root: Path, mocked, monkeypatch):
    monkeypatch.setenv("DEMO_TOKEN", SECRET)
    _corpus(
        root,
        auth={
            "mode": "api_key_query",
            "env_var": "DEMO_TOKEN",
            "query_param": "apikey",
            "required": True,
        },
    )
    api = load_bench_api(root, "demo")
    outcome = run_endpoints(api=api, endpoints=list(api.endpoints), experiment_ids=["basic"])

    for path in sorted(outcome.run_dir.iterdir()):
        assert SECRET not in path.read_text("utf-8")


def test_the_invalid_credential_probe_never_sends_a_real_one(root: Path, mocked, monkeypatch):
    monkeypatch.setenv("DEMO_TOKEN", SECRET)
    _corpus(root, auth={"mode": "bearer", "env_var": "DEMO_TOKEN", "required": True})
    api = load_bench_api(root, "demo")
    run_endpoints(api=api, endpoints=list(api.endpoints), experiment_ids=["auth"])

    sent = [str(call.request.headers.get("authorization", "")) for call in mocked.calls]
    # Exactly one deliberately-invalid credential, a fixed constant, never a
    # generated guess -- so nothing here can resemble enumeration.
    invalid = [h for h in sent if "lab-invalid-credential" in h]
    assert len(invalid) == 1
    assert len(set(invalid)) == 1


# ---------------------------------------------------------------------------
# Blocked is a result
# ---------------------------------------------------------------------------


def test_a_missing_credential_blocks_without_removing_the_endpoint(root: Path, monkeypatch):
    monkeypatch.delenv("DEMO_TOKEN", raising=False)
    _corpus(root, auth={"mode": "bearer", "env_var": "DEMO_TOKEN", "required": True})
    api = load_bench_api(root, "demo")

    with respx.mock(assert_all_called=False) as router:
        route = router.get(f"{BASE}/things").mock(return_value=httpx.Response(200, json={}))
        outcome = run_endpoints(
            api=api, endpoints=list(api.endpoints), experiment_ids=["basic"]
        )
        assert not route.called

    observation = outcome.observations[0]
    assert observation.status is ObservationStatus.BLOCKED
    assert observation.blocked_reason == "missing_credentials"
    # The endpoint is still there, still documented, still inspectable.
    assert len(load_bench_api(root, "demo").endpoints) == 1
    # And the evidence still says what we would have called.
    assert observation.plans[0]["url"].startswith(BASE)


def test_the_manifest_records_what_would_be_needed_to_reproduce_the_run(root: Path, mocked):
    _corpus(root)
    api = load_bench_api(root, "demo")
    outcome = run_endpoints(
        api=api,
        endpoints=list(api.endpoints),
        experiment_ids=["basic"],
        start="2026-01-01",
        end="2026-01-02",
    )

    manifest = read_manifest(outcome.run_dir)
    assert manifest["bench"]["endpoints"] == ["get__things"]
    assert manifest["bench"]["date_window"] == {"start": "2026-01-01", "end": "2026-01-02"}
    assert manifest["bench"]["credentials"]
    assert "code_revision" in manifest


def test_an_experiment_that_raises_is_recorded_as_an_error_not_swallowed(
    root: Path, mocked, monkeypatch
):
    from lab.bench.experiments import EXPERIMENTS

    def explode(bench):
        raise RuntimeError("deliberate")

    monkeypatch.setattr(EXPERIMENTS["basic"], "run", explode)
    _corpus(root)
    api = load_bench_api(root, "demo")
    outcome = run_endpoints(api=api, endpoints=list(api.endpoints), experiment_ids=["basic"])

    observation = outcome.observations[0]
    assert observation.status is ObservationStatus.ERROR
    assert "deliberate" in observation.notes[0]


def test_a_non_json_body_is_characterised_rather_than_raised(root: Path):
    _corpus(root)
    with respx.mock(assert_all_called=False) as router:
        router.get(f"{BASE}/things").mock(
            return_value=httpx.Response(
                403, text="API key required", headers={"content-type": "text/plain"}
            )
        )
        api = load_bench_api(root, "demo")
        outcome = run_endpoints(
            api=api, endpoints=list(api.endpoints), experiment_ids=["basic", "shape"]
        )

    basic, shape = outcome.observations
    assert basic.status is ObservationStatus.COMPLETED
    assert basic.findings["status"] == 403
    assert shape.status is ObservationStatus.INCONCLUSIVE
    assert shape.findings["structure"]["parse_state"] == "not_json"


def test_evidence_is_written_outside_the_milestone_one_runs_tree(root: Path, mocked):
    """`lab report` reads every directory under runs/<api>/. Do not share it."""
    _corpus(root)
    api = load_bench_api(root, "demo")
    outcome = run_endpoints(api=api, endpoints=list(api.endpoints), experiment_ids=["basic"])

    assert (root / "evidence" / "demo").exists()
    assert not (root / "runs").exists()
    assert json.loads((outcome.run_dir / "manifest.json").read_text("utf-8"))["api_id"] == "demo"
