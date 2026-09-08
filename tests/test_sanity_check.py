"""Proposal 0016 §4.2: diagnose by the pattern, not by one request.

Real requests, no network: respx intercepts at the transport, so the sample
goes through the planner, the allowlist, the budget and the recorder exactly
as a run from the screen does. Each test is one row of the table in
``lab/bench/sanity.py``, and each row was a real case before it was a rule.
"""

from __future__ import annotations

from pathlib import Path

import httpx
import pytest
import respx
import yaml
from fastapi.testclient import TestClient

from lab.bench import evidence as evidence_mod
from lab.bench import sanity
from lab.bench.registry import load_bench_api
from lab.bench.runner import run_endpoints
from lab.workbench.app import create_app

BASE = "https://api.demo.invalid"
API_YAML = {
    "id": "demo", "provider": "Demo", "name": "Demo API", "tier": "B",
    "base_url": BASE, "allowed_hosts": ["api.demo.invalid"],
    "auth": {"mode": "none", "required": False},
    "budget": {"max_requests": 30, "min_interval_seconds": 0.0},
}
PATHS = ("/things", "/people", "/places", "/events")


def _corpus(root: Path, *, paths=PATHS, unfillable=False, **api_overrides) -> None:
    """``unfillable`` gives every endpoint a required parameter nothing can fill."""
    target = root / "corpus" / "demo"
    (target / "endpoints").mkdir(parents=True, exist_ok=True)
    (target / "api.yaml").write_text(yaml.safe_dump({**API_YAML, **api_overrides}))
    parameters = (
        [{"name": "day", "in": "query", "required": True, "type": "string"}]
        if unfillable else []
    )
    for path in paths:
        name = path.strip("/").replace("/", "_")
        (target / "endpoints" / f"get__{name}.yaml").write_text(yaml.safe_dump({
            "id": f"get__{name}",
            "operation": {"method": "GET", "path": path, "server": BASE},
            "parameters": parameters, "declared": {}, "runtime": {},
        }))
    # One write, to show the sample prefers reads.
    (target / "endpoints" / "post__things.yaml").write_text(yaml.safe_dump({
        "id": "post__things",
        "operation": {"method": "POST", "path": "/things", "server": BASE},
        "parameters": [], "declared": {}, "runtime": {},
    }))


def _verdict(root: Path, size: int = 6) -> tuple[sanity.Verdict, list[sanity.Evidence]]:
    api = load_bench_api(root, "demo")
    sample = sanity.choose_sample(api, size=size)
    outcome = run_endpoints(api=api, endpoints=sample, experiment_ids=["basic"])
    evidence = sanity.evidence_from(
        outcome.observations, evidence_mod.read_interactions(outcome.run_dir), api)
    return sanity.read_pattern(api, evidence), evidence


@pytest.fixture
def mocked():
    with respx.mock(assert_all_called=False) as router:
        yield router


# ---------------------------------------------------------------------------
# The sample
# ---------------------------------------------------------------------------


def test_the_sample_is_reads_first_spread_over_prefixes_and_within_budget(root: Path):
    _corpus(root, budget={"max_requests": 3, "min_interval_seconds": 0.0})
    api = load_bench_api(root, "demo")
    sample = sanity.choose_sample(api, size=6)
    assert len(sample) == 3, "the API's budget is a hard cap"
    assert all(e.operation.method == "GET" for e in sample)
    assert len({sanity._first_segment(e.operation.path) for e in sample}) == 3


def test_a_missing_credential_does_not_keep_an_endpoint_out_of_the_sample(root: Path):
    """The unauthenticated probe is the observation Findings 0006 §4.1 needed."""
    _corpus(root, auth={"mode": "bearer", "secret_ref": "env:DEMO_NOPE", "required": True})
    api = load_bench_api(root, "demo")
    assert len(sanity.choose_sample(api, size=2)) == 2


# ---------------------------------------------------------------------------
# The rules
# ---------------------------------------------------------------------------


def test_every_404_is_the_base_url_not_the_parameters(root: Path, mocked):
    _corpus(root)
    mocked.route(host="api.demo.invalid").mock(return_value=httpx.Response(404, json={}))
    verdict, evidence = _verdict(root)
    assert verdict.kind == "base_url_wrong"
    assert verdict.audience_label == "whoever publishes this API"
    assert "4 wrong paths is the base URL" in verdict.sentence
    assert {e.status for e in evidence} == {404}


def test_every_403_with_the_same_body_means_it_authenticates(root: Path, mocked):
    """Open Charge Map declared no credential; every probe said otherwise."""
    _corpus(root)
    mocked.route(host="api.demo.invalid").mock(
        return_value=httpx.Response(403, json={"error": "API key required"}))
    verdict, _ = _verdict(root)
    assert verdict.kind == "authenticates"
    assert "whatever the document says" in verdict.sentence
    assert verdict.evidence_note == "same body on every refusal"
    assert verdict.audience_label == "whoever holds the account with this provider"


def test_one_400_among_answers_is_that_endpoints_parameters(root: Path, mocked):
    _corpus(root)
    mocked.get(f"{BASE}/people").mock(return_value=httpx.Response(400, json={"error": "x"}))
    mocked.route(host="api.demo.invalid").mock(
        return_value=httpx.Response(200, json={"items": [{"id": 1}, {"id": 2}]}))
    verdict, _ = _verdict(root)
    assert verdict.kind == "endpoint_specific"
    assert "GET /people → 400" in verdict.sentence
    assert "The base URL is right" in verdict.sentence


def test_200_with_html_is_a_web_page_not_the_api(root: Path, mocked):
    """Nager.Date's document URL answered an HTML shell with HTTP 200."""
    _corpus(root)
    mocked.route(host="api.demo.invalid").mock(return_value=httpx.Response(
        200, text="<!doctype html><html><body>Docs</body></html>",
        headers={"content-type": "text/html; charset=utf-8"}))
    verdict, _ = _verdict(root)
    assert verdict.kind == "not_the_api"
    assert "web page, not the API" in verdict.sentence


def test_json_with_no_records_is_a_question_for_a_person(root: Path, mocked):
    _corpus(root)
    mocked.route(host="api.demo.invalid").mock(
        return_value=httpx.Response(200, json={"status": "ok", "version": "2"}))
    verdict, _ = _verdict(root)
    assert verdict.kind == "records_not_located"
    assert verdict.audience_label == "you"


def test_answers_with_records_is_not_a_green_tick(root: Path, mocked):
    _corpus(root)
    mocked.route(host="api.demo.invalid").mock(
        return_value=httpx.Response(200, json={"items": [{"id": 1}, {"id": 2}]}))
    verdict, evidence = _verdict(root, size=2)
    assert verdict.kind == "answers"
    assert "Nothing here says the data is right" in verdict.fix
    assert "the other endpoints were not tried" in verdict.evidence_note
    assert all(e.records for e in evidence)


def test_no_response_at_all_is_below_the_http_layer(root: Path, mocked):
    _corpus(root)
    mocked.route(host="api.demo.invalid").mock(side_effect=httpx.ConnectError("boom"))
    verdict, evidence = _verdict(root)
    assert verdict.kind == "unreachable"
    assert "failed before any response" in verdict.sentence
    assert all(e.status is None for e in evidence)


def test_everything_blocked_sends_nothing_and_says_why(root: Path, mocked):
    """A parameter nothing can fill, everywhere: the planner refuses, nothing leaves."""
    _corpus(root, unfillable=True)
    api = load_bench_api(root, "demo")
    assert sanity.choose_sample(api) == []
    assert not mocked.calls


# ---------------------------------------------------------------------------
# Over HTTP, through the service
# ---------------------------------------------------------------------------


def test_the_route_records_a_run_with_its_own_origin(root: Path, mocked):
    _corpus(root)
    mocked.route(host="api.demo.invalid").mock(return_value=httpx.Response(404, json={}))
    client = TestClient(create_app(root))
    body = client.post("/api/apis/demo/test", json={"size": 3}).json()
    assert body["verdict"]["kind"] == "base_url_wrong"
    assert body["sample_size"] == 3
    assert body["requests_spent"] == 3
    assert [e["status"] for e in body["evidence"]] == [404, 404, 404]

    run_dir = root / "evidence" / "demo" / body["run_id"]
    manifest = evidence_mod.read_manifest(run_dir)
    assert manifest["bench"]["origin"]["kind"] == "sanity_check"


def test_the_route_says_when_nothing_can_be_built(root: Path, mocked):
    _corpus(root, unfillable=True)
    client = TestClient(create_app(root))
    body = client.post("/api/apis/demo/test").json()
    assert body["verdict"]["kind"] == "nothing_sent"
    assert body["requests_spent"] == 0
    # Two reasons -- the write refused by policy is the other -- and the one
    # holding four endpoints comes first.
    said = body["verdict"]["blocked_diagnosis"][0]
    assert said["reason"] == "missing_required_parameter"
    assert said["count"] == 4
    assert "day" in said["sentence"]
    assert not mocked.calls
