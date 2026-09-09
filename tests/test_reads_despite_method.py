"""A POST that reads: Proposal 0015 §7 question 3, and its bounds.

Forge API sends GET, HEAD and OPTIONS to any API and nothing else unless the
API's environment is a sandbox or a simulator. That rule is what keeps it from
changing somebody's data, and it is not relaxed here.

What it could not express is a *search*. CasePortal's
``POST /api/1/search/civil-litigation`` returns a page and writes nothing, and
"search returns ids, fetch each id" is the shape of most ingestion work — many
providers spell the search as a POST because the filter does not fit in a
query string. Until this, Forge API could express none of them.

The exception is one endpoint's POST, bought with a written reason. Every test
here pins one of its bounds, because an exception whose limits are not tested
is a permission waiting to widen:

**POST and nothing else.** The claim on any other method refuses to load, so it
cannot be reached from a DELETE at all.

**A reason, not a flag.** Empty is refused by the model; a token gesture is
refused by the service.

**Both gates agree.** The planner permits it and the budget — the last check
before the wire — permits exactly the same thing, so a plan that says it may be
sent cannot meet a refusal at the socket.

**It is recorded.** The plan carries the reason into the evidence, so a run that
sent a POST says on whose word it did.
"""

from __future__ import annotations

from pathlib import Path

import httpx
import pytest
import respx
import yaml
from fastapi.testclient import TestClient

from lab.bench import evidence as evidence_mod
from lab.bench.plan import BlockReason, plan
from lab.bench.registry import load_bench_api
from lab.bench.runner import run_endpoints
from lab.runtime.budget import PolicyViolation, RequestBudget
from lab.workbench.app import create_app

BASE = "https://api.demo.invalid"
SEARCH = "post__search"
REASON = "the search filter does not fit in a query string; it returns a page and writes nothing"

API_YAML = {
    "id": "demo", "provider": "D", "name": "Demo", "tier": "A",
    "base_url": BASE, "allowed_hosts": ["api.demo.invalid"],
    "environment": "production",
    "auth": {"mode": "none", "required": False},
    "budget": {"max_requests": 10, "min_interval_seconds": 0.0},
}


def _corpus(root: Path, *, reason: str | None = None, method: str = "POST") -> None:
    d = root / "corpus" / "demo"
    (d / "endpoints").mkdir(parents=True, exist_ok=True)
    (d / "api.yaml").write_text(yaml.safe_dump(API_YAML))
    runtime: dict = {}
    if reason is not None:
        runtime["reads_despite_method"] = reason
    (d / "endpoints" / f"{SEARCH}.yaml").write_text(yaml.safe_dump({
        "id": SEARCH,
        "operation": {"method": method, "path": "/search", "server": BASE},
        "parameters": [], "declared": {}, "runtime": runtime,
        "responses": [{"status": "200", "media_types": ["application/json"],
                       "schema_paths": ["$.items", "$.items[].id"]}],
    }))


def _plan(root: Path):
    api = load_bench_api(root, "demo")
    endpoint = api.endpoint(SEARCH)
    return plan(endpoint=endpoint, spec=api.spec, config=api.config,
                auth=api.spec.auth.to_config())


# ---------------------------------------------------------------------------
# The bounds
# ---------------------------------------------------------------------------


def test_without_the_claim_a_post_is_refused_as_it_always_was(root: Path):
    _corpus(root)
    assert _plan(root).blocked is BlockReason.METHOD_NOT_ALLOWED


def test_with_the_claim_that_one_post_is_planned(root: Path):
    _corpus(root, reason=REASON)
    p = _plan(root)
    assert p.executable
    assert p.reads_despite_method == REASON


def test_the_claim_cannot_be_made_on_any_other_method(root: Path):
    """The hard bound: unreachable from a DELETE, at load time."""
    from lab.bench.registry import BenchError

    _corpus(root, reason=REASON, method="DELETE")
    with pytest.raises(BenchError, match="Only a POST may be claimed to read"):
        load_bench_api(root, "demo")


def test_an_empty_claim_is_not_a_claim(root: Path):
    from lab.bench.registry import BenchError

    _corpus(root, reason="   ")
    with pytest.raises(BenchError, match="is a reason, not a flag"):
        load_bench_api(root, "demo")


def test_the_budget_honours_the_claim_for_post_and_for_nothing_else():
    """The last gate before the wire agrees with the planner, and no further."""
    budget = RequestBudget(allowed_hosts=frozenset({"api.demo.invalid"}))
    with pytest.raises(PolicyViolation):
        budget.check("POST", f"{BASE}/search")
    budget.check("POST", f"{BASE}/search", reads_despite_method=REASON)
    # A claim buys a read that looks like a write. Never a write.
    for method in ("DELETE", "PUT", "PATCH"):
        with pytest.raises(PolicyViolation):
            budget.check(method, f"{BASE}/search", reads_despite_method=REASON)


def test_the_api_level_ban_on_write_methods_is_untouched(root: Path):
    """This exception is per endpoint; `write_methods` in api.yaml is not it."""
    from lab.bench.registry import BenchError

    _corpus(root, reason=REASON)
    d = root / "corpus" / "demo"
    d.joinpath("api.yaml").write_text(
        yaml.safe_dump({**API_YAML, "write_methods": ["POST"]}))
    with pytest.raises(BenchError, match="permitted only against sandbox or simulated"):
        load_bench_api(root, "demo")


# ---------------------------------------------------------------------------
# It reaches the wire, and the evidence
# ---------------------------------------------------------------------------


def test_the_post_is_sent_and_the_run_records_on_whose_word(root: Path):
    _corpus(root, reason=REASON)
    with respx.mock(assert_all_called=False) as router:
        router.post(f"{BASE}/search").mock(
            return_value=httpx.Response(200, json={"items": [{"id": 1}]}))
        api = load_bench_api(root, "demo")
        outcome = run_endpoints(api=api, endpoints=list(api.endpoints),
                                experiment_ids=["basic"])
        assert router.calls.call_count == 1

    observations = evidence_mod.read_observations(outcome.run_dir)
    assert observations[0]["findings"]["status"] == 200
    # The assertion travels into the evidence: a run that sent a POST says why.
    assert observations[0]["plans"][0]["reads_despite_method"] == REASON


def test_a_re_import_does_not_lose_the_claim(root: Path):
    """It is runtime, which is the half a re-read of the document preserves."""
    from lab.bench.serialize import dump_endpoint

    _corpus(root, reason=REASON)
    api = load_bench_api(root, "demo")
    written = dump_endpoint(api.endpoint(SEARCH))
    assert yaml.safe_load(written)["runtime"]["reads_despite_method"] == REASON


# ---------------------------------------------------------------------------
# From the platform
# ---------------------------------------------------------------------------


def test_the_endpoint_screen_records_and_withdraws_the_claim(root: Path):
    _corpus(root)
    client = TestClient(create_app(root))
    url = f"/api/apis/demo/endpoints/{SEARCH}/reads-despite-method"

    before = client.get(f"/api/apis/demo/endpoints/{SEARCH}").json()
    assert before["runtime"]["reads_despite_method"] is None
    assert before["state"]["block_reason"] == "method_not_allowed"
    # And the diagnosis for a POST offers the way out rather than a dead end.
    assert "say so on this endpoint" in before["state"]["diagnosis"]["fix"]
    assert before["state"]["diagnosis"]["audience_label"] == "you"

    said = client.put(url, json={"reason": REASON})
    assert said.status_code == 200, said.text
    assert said.json()["runtime"]["reads_despite_method"] == REASON
    assert said.json()["state"]["block_reason"] is None

    withdrawn = client.put(url, json={"reason": None})
    assert withdrawn.json()["runtime"]["reads_despite_method"] is None
    assert withdrawn.json()["state"]["block_reason"] == "method_not_allowed"


def test_a_token_gesture_is_refused_and_the_file_is_left_alone(root: Path):
    _corpus(root)
    client = TestClient(create_app(root))
    refused = client.put(
        f"/api/apis/demo/endpoints/{SEARCH}/reads-despite-method", json={"reason": "ok"})
    assert refused.status_code >= 400
    assert "in a sentence somebody reviewing this later could weigh" in refused.text
    assert client.get(
        f"/api/apis/demo/endpoints/{SEARCH}").json()["runtime"]["reads_despite_method"] is None
