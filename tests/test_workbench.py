"""The Workbench, tested through its HTTP surface.

The single most important test in this file is
:func:`test_execute_goes_through_the_bench_and_not_around_it`. Everything else
is behaviour; that one is the architectural claim. If the workbench ever grew
its own HTTP client, every safety property the laboratory enforces in
``lab/runtime`` -- budget, host allowlist, method allowlist, rate limiting,
redaction, recording -- would silently become conditional on the UI remembering
to be careful. The test asserts that a request the *bench* would refuse is still
refused when it originates in the workbench.
"""

from __future__ import annotations

import json
from pathlib import Path

import httpx
import pytest
import respx
import yaml
from fastapi.testclient import TestClient

from lab.bench import evidence as evidence_mod
from lab.workbench.app import create_app
from lab.workbench.service import Workbench, WorkbenchError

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
    "source": {"kind": "openapi", "artifact_id": "src_demo", "pointer": "#/paths/~1things/get"},
    "operation": {
        "method": "GET",
        "path": "/things",
        "server": BASE,
        "summary": "List things",
        "operation_id": "listThings",
        "tags": ["core"],
    },
    "parameters": [
        {"name": "region", "in": "query", "required": True, "type": "string"},
        {"name": "page", "in": "query", "required": False, "type": "integer"},
        {"name": "pageSize", "in": "query", "required": False, "type": "integer"},
        {"name": "since", "in": "query", "type": "string", "format": "date-time"},
        {"name": "flavour", "in": "query", "type": "string", "enum": ["sweet", "sour"]},
        {"name": "maybeDate", "in": "query", "type": "string"},
    ],
    "responses": [
        {
            "status": "200",
            "media_types": ["application/json"],
            "schema_paths": ["$.items", "$.items[].id"],
        }
    ],
    "declared": {
        "date_params": {"value": ["since"], "basis": "spec", "note": "format date-time"},
        "pagination": {"value": "page_number", "basis": "heuristic", "note": "from names"},
        "pagination_params": {
            "value": {"page": "page", "size": "pageSize"},
            "basis": "heuristic",
            "note": "from names",
        },
    },
    "runtime": {"parameters": {"region": "eu"}},
}

PATH_ENDPOINT = {
    "id": "get__things_id",
    "operation": {"method": "GET", "path": "/things/{thingId}", "server": BASE},
    "parameters": [
        {"name": "thingId", "in": "path", "required": True, "type": "string"},
    ],
    "responses": [],
    "declared": {},
    "runtime": {},
}

WRITE_ENDPOINT = {
    "id": "post__things",
    "operation": {"method": "POST", "path": "/things", "server": BASE},
    "parameters": [],
    "responses": [],
    "declared": {},
    "runtime": {},
}

MANUAL_ENDPOINT = {
    "id": "get__handwritten",
    "source": {"kind": "manual", "uri": "https://docs.demo.invalid/guide"},
    "operation": {"method": "GET", "path": "/handwritten", "server": BASE},
    "parameters": [{"name": "q", "in": "query"}],
    "body": "unknown",
    "responses": [],
    "declared": {
        "pagination": "unknown",
        "filters": "unknown",
    },
    "runtime": {},
}


@pytest.fixture
def corpus(root: Path) -> Path:
    """A corpus on disk, written the way an engineer would write it."""
    target = root / "corpus" / "demo"
    (target / "endpoints").mkdir(parents=True, exist_ok=True)
    (target / "api.yaml").write_text(yaml.safe_dump(API_YAML), encoding="utf-8")
    for definition in (ENDPOINT, PATH_ENDPOINT, WRITE_ENDPOINT, MANUAL_ENDPOINT):
        (target / "endpoints" / f"{definition['id']}.yaml").write_text(
            yaml.safe_dump(definition), encoding="utf-8"
        )
    (target / "bench.yaml").write_text(
        yaml.safe_dump({"default_parameters": {"pageSize": 5}}), encoding="utf-8"
    )
    return root


@pytest.fixture
def client(corpus: Path) -> TestClient:
    return TestClient(create_app(corpus))


def _page(n: int) -> dict:
    return {"total": 6, "items": [{"id": (n - 1) * 2 + i} for i in range(2)]}


@pytest.fixture
def upstream():
    with respx.mock(assert_all_called=False) as router:
        router.get(f"{BASE}/things").mock(
            side_effect=lambda request: httpx.Response(
                200, json=_page(int(dict(request.url.params).get("page", 1)))
            )
        )
        yield router


# ---------------------------------------------------------------------------
# The architectural claim
# ---------------------------------------------------------------------------


def test_execute_goes_through_the_bench_and_not_around_it(client: TestClient, corpus: Path):
    """A request the bench refuses must still be refused from the workbench.

    ``POST`` against a production environment is refused by the corpus loader's
    safety policy, which lives in ``lab/runtime`` and ``lab/acquire``. If the
    workbench had its own client it would happily send this.
    """
    with respx.mock(assert_all_called=False) as router:
        route = router.post(f"{BASE}/things").mock(return_value=httpx.Response(201))
        response = client.post(
            "/api/apis/demo/endpoints/post__things/execute", json={"experiments": ["basic"]}
        )
        assert not route.called, "the workbench sent a request the laboratory forbids"

    observation = response.json()["observations"][0]
    assert observation["status"] == "blocked"
    assert observation["blocked_reason"] == "method_not_allowed"


def test_execute_writes_the_evidence_format_the_cli_writes(
    client: TestClient, corpus: Path, upstream
):
    """One evidence tree, one format, whichever surface produced the run."""
    body = client.post(
        "/api/apis/demo/endpoints/get__things/execute", json={"experiments": ["basic"]}
    ).json()

    run_dir = corpus / "evidence" / "demo" / body["run_id"]
    assert run_dir.is_dir()
    assert {p.name for p in run_dir.iterdir()} >= {
        "manifest.json", "interactions.jsonl", "observations.jsonl", "log.jsonl"
    }
    # Readable by the bench's own reader, not just by the workbench.
    assert evidence_mod.read_observations(run_dir)
    assert evidence_mod.read_interactions(run_dir)


def test_the_workbench_package_contains_no_http_client(client: TestClient):
    """A structural check, because a future edit is what this guards against."""
    import lab.workbench.app as app_mod
    import lab.workbench.service as service_mod

    for module in (app_mod, service_mod):
        source = Path(module.__file__).read_text("utf-8")
        for forbidden in ("httpx.Client", "httpx.get", "requests.", "urlopen", "http.client"):
            assert forbidden not in source, (
                f"{module.__name__} references {forbidden!r}: the workbench must reach APIs "
                f"only through lab.bench, which owns the safety policy"
            )


def test_the_budget_is_the_apis_budget(client: TestClient, corpus: Path, upstream):
    (corpus / "corpus" / "demo" / "api.yaml").write_text(
        yaml.safe_dump({**API_YAML, "budget": {"max_requests": 1, "min_interval_seconds": 0.0}}),
        encoding="utf-8",
    )
    body = client.post(
        "/api/apis/demo/endpoints/get__things/execute",
        json={"experiments": ["basic", "auth", "errors"]},
    ).json()
    assert body["requests_spent"] <= 1


# ---------------------------------------------------------------------------
# Catalog and endpoint browsing
# ---------------------------------------------------------------------------


def test_catalog_is_derived_from_the_corpus(client: TestClient):
    apis = client.get("/api/apis").json()["apis"]
    demo = next(a for a in apis if a["id"] == "demo")
    assert demo["endpoint_count"] == 4
    assert demo["base_url"] == BASE
    assert demo["auth"]["credential"]["env_var"] == "DEMO_TOKEN"
    assert demo["auth"]["credential"]["secret_ref"] == "env:DEMO_TOKEN"
    assert demo["methods"] == {"GET": 3, "POST": 1}


def test_endpoint_listing_pages(client: TestClient):
    body = client.get("/api/apis/demo/endpoints?limit=2").json()
    assert body["total"] == 4
    assert body["matched"] == 4
    assert len(body["endpoints"]) == 2

    rest = client.get("/api/apis/demo/endpoints?limit=2&offset=2").json()
    assert len(rest["endpoints"]) == 2
    assert {e["id"] for e in body["endpoints"]} & {e["id"] for e in rest["endpoints"]} == set()


@pytest.mark.parametrize(
    "query,expected",
    [
        ("things", {"get__things", "get__things_id", "post__things"}),
        ("/handwritten", {"get__handwritten"}),
        ("listThings", {"get__things"}),
        ("core", {"get__things"}),          # by tag
        ("List things", {"get__things"}),   # by summary
        ("nothing-matches-this", set()),
    ],
)
def test_endpoint_search(client: TestClient, query: str, expected: set[str]):
    body = client.get("/api/apis/demo/endpoints", params={"q": query}).json()
    assert {e["id"] for e in body["endpoints"]} == expected


def test_method_filter(client: TestClient):
    body = client.get("/api/apis/demo/endpoints", params={"method": "POST"}).json()
    assert {e["id"] for e in body["endpoints"]} == {"post__things"}


def test_unknown_api_and_endpoint_are_refused_readably(client: TestClient):
    assert client.get("/api/apis/nope/endpoints").status_code == 400
    body = client.get("/api/apis/demo/endpoints/nope").json()
    assert "no endpoint" in body["error"]


# ---------------------------------------------------------------------------
# Endpoint detail: unknown stays unknown, interpretation stays labelled
# ---------------------------------------------------------------------------


def test_endpoint_detail_preserves_unknown(client: TestClient):
    d = client.get("/api/apis/demo/endpoints/get__handwritten").json()
    q = next(p for p in d["parameters"] if p["name"] == "q")
    # The hand-written file says nothing about these. They must not become
    # false / none / empty on the way to the browser.
    assert q["required"] == "unknown"
    assert q["type"] == "unknown"
    assert q["format"] == "unknown"
    assert d["declared"]["pagination"]["value"] == "unknown"
    assert d["declared"]["pagination"]["known"] is False


def test_declared_behaviour_carries_its_basis(client: TestClient):
    d = client.get("/api/apis/demo/endpoints/get__things").json()
    assert d["declared"]["pagination"]["basis"] == "heuristic"
    assert d["declared"]["date_params"]["basis"] == "spec"
    # A guess and a transcription must not be indistinguishable.
    assert d["declared"]["pagination"]["basis"] != d["declared"]["date_params"]["basis"]


def test_temporal_detection_reports_its_basis_and_refuses_to_guess(client: TestClient):
    d = client.get("/api/apis/demo/endpoints/get__things").json()
    by_name = {p["name"]: p for p in d["parameters"]}

    declared = by_name["since"]["temporal"]
    assert declared["is_temporal"] is True
    assert declared["basis"] == "spec"

    # `maybeDate` contains "Date" and nothing declares it temporal. A name is
    # not a reason to render a calendar and send an ISO string.
    guessed = by_name["maybeDate"]["temporal"]
    assert guessed["is_temporal"] is False
    assert guessed["basis"] == "absent"


def test_effective_values_mirror_the_planner_precedence(client: TestClient):
    d = client.get("/api/apis/demo/endpoints/get__things").json()
    by_name = {p["name"]: p for p in d["parameters"]}
    assert by_name["region"]["configured"] == {"value": "eu", "source": "endpoint"}
    assert by_name["pageSize"]["configured"] == {"value": 5, "source": "bench.yaml"}
    assert by_name["flavour"]["configured"] is None


def test_manual_endpoints_are_first_class(client: TestClient):
    d = client.get("/api/apis/demo/endpoints/get__handwritten").json()
    assert d["source"]["kind"] == "manual"
    assert d["source"]["uri"] == "https://docs.demo.invalid/guide"
    assert d["source"]["pointer"] is None
    # And it is executable like any other.
    assert client.post(
        "/api/apis/demo/endpoints/get__handwritten/preview", json={}
    ).json()["executable"]


def test_endpoint_source_is_the_file_on_disk(client: TestClient):
    body = client.get("/api/apis/demo/endpoints/get__things/source").json()
    assert "get__things" in body["source"]
    assert yaml.safe_load(body["source"])["operation"]["path"] == "/things"


# ---------------------------------------------------------------------------
# Preview and dry run
# ---------------------------------------------------------------------------


def test_preview_sends_nothing_and_creates_no_run(client: TestClient, corpus: Path):
    with respx.mock(assert_all_called=False) as router:
        route = router.get(f"{BASE}/things").mock(return_value=httpx.Response(200, json={}))
        body = client.post(
            "/api/apis/demo/endpoints/get__things/preview", json={"parameters": {"page": 3}}
        ).json()
        assert not route.called

    assert body["executable"]
    assert body["query"]["page"] == "3"
    assert body["provenance"]["page"] == "caller"
    # A preview must not litter the evidence tree: an engineer adjusting a
    # parameter ten times would otherwise leave ten empty runs behind.
    assert not (corpus / "evidence").exists()


def test_preview_shows_where_every_value_came_from(client: TestClient):
    body = client.post("/api/apis/demo/endpoints/get__things/preview", json={}).json()
    assert body["provenance"]["region"] == "endpoint"
    assert body["provenance"]["pageSize"] == "bench.yaml"
    assert body["provenance"]["since"] == "date_window"


def test_preview_reports_a_blocker_with_the_request_it_would_have_sent(client: TestClient):
    body = client.post("/api/apis/demo/endpoints/get__things_id/preview", json={}).json()
    assert body["executable"] is False
    assert body["blocked"] == "unresolved_path_variable"
    assert "thingId" in body["detail"]
    assert body["url"].endswith("/things/{thingId}")

    supplied = client.post(
        "/api/apis/demo/endpoints/get__things_id/preview",
        json={"parameters": {"thingId": "abc"}},
    ).json()
    assert supplied["executable"]
    assert supplied["url"].endswith("/things/abc")


# ---------------------------------------------------------------------------
# Credentials and secrets
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "header", ["Authorization", "authorization", "X-API-Key", "Cookie", "apikey"]
)
def test_credential_headers_are_refused(client: TestClient, header: str):
    response = client.post(
        "/api/apis/demo/endpoints/get__things/preview",
        json={"headers": {header: "s3cret"}},
    )
    assert response.status_code == 400
    assert "credentials" in response.json()["error"]


def test_a_benign_header_is_accepted(client: TestClient):
    body = client.post(
        "/api/apis/demo/endpoints/get__things/preview",
        json={"headers": {"X-Trace-Id": "abc123"}},
    ).json()
    assert body["headers"]["X-Trace-Id"] == "abc123"


def test_the_preview_never_contains_the_credential(
    client: TestClient, monkeypatch, corpus: Path
):
    monkeypatch.setenv("DEMO_TOKEN", "tok_live_never_show_me")
    body = client.post("/api/apis/demo/endpoints/get__things/preview", json={}).json()
    assert "tok_live_never_show_me" not in json.dumps(body)
    # But the engineer is told a credential *will* be attached, which is what
    # they need to interpret a 401 without ever seeing the value.
    assert body["credential"]["will_attach"] is True
    assert body["credential"]["env_var"] == "DEMO_TOKEN"


def test_no_credential_reaches_the_evidence_written_by_a_workbench_run(
    client: TestClient, corpus: Path, upstream, monkeypatch
):
    monkeypatch.setenv("DEMO_TOKEN", "tok_live_never_show_me")
    body = client.post(
        "/api/apis/demo/endpoints/get__things/execute", json={"experiments": ["basic", "auth"]}
    ).json()

    run_dir = corpus / "evidence" / "demo" / body["run_id"]
    for path in run_dir.iterdir():
        assert "tok_live_never_show_me" not in path.read_text("utf-8")
    assert "tok_live_never_show_me" not in json.dumps(body)
    assert any(i["request"]["auth_present"] for i in body["interactions"])


def test_a_missing_credential_blocks_runtime_but_not_inspection(
    client: TestClient, corpus: Path, monkeypatch
):
    monkeypatch.delenv("DEMO_TOKEN", raising=False)
    (corpus / "corpus" / "demo" / "api.yaml").write_text(
        yaml.safe_dump({
            **API_YAML,
            "auth": {"mode": "bearer", "env_var": "DEMO_TOKEN", "required": True},
        }),
        encoding="utf-8",
    )

    with respx.mock(assert_all_called=False) as router:
        route = router.get(f"{BASE}/things").mock(return_value=httpx.Response(200, json={}))
        run = client.post(
            "/api/apis/demo/endpoints/get__things/execute", json={"experiments": ["basic"]}
        ).json()
        assert not route.called

    assert run["observations"][0]["blocked_reason"] == "missing_credentials"

    # Everything that does not need the credential still works.
    detail = client.get("/api/apis/demo/endpoints/get__things").json()
    # `absent`, specifically -- not a false boolean that would also be produced
    # by a secret provider that failed to answer. See tests/test_secrets.py.
    assert detail["api"]["auth"]["credential"]["status"] == "absent"
    assert detail["api"]["auth"]["authentication"]["required"] is True
    assert len(detail["parameters"]) == 6
    preview = client.post("/api/apis/demo/endpoints/get__things/preview", json={}).json()
    assert preview["blocked"] == "missing_credentials"
    assert preview["url"], "a blocked preview must still show what would have been called"


# ---------------------------------------------------------------------------
# Experiments
# ---------------------------------------------------------------------------


def test_experiment_discovery_explains_applicability(client: TestClient):
    body = client.get("/api/apis/demo/endpoints/get__things/experiments").json()
    by_id = {x["id"]: x for x in body["experiments"]}
    assert set(by_id) >= {"basic", "auth", "shape", "pagination", "window"}
    assert by_id["pagination"]["applicable"] is True
    assert by_id["basic"]["reason"]
    # Analysis experiments cost nothing: they read a response the run has.
    assert by_id["shape"]["requires_runtime"] is False


def test_an_inapplicable_experiment_says_why(client: TestClient):
    body = client.get("/api/apis/demo/endpoints/get__things_id/experiments").json()
    window = next(x for x in body["experiments"] if x["id"] == "window")
    assert window["applicable"] is False
    assert "date" in window["reason"]


def test_operator_settings_can_make_an_experiment_applicable(corpus: Path):
    """The engineer supplies what the specification omitted, without a file edit."""
    workbench = Workbench(corpus)
    before = {x["id"]: x for x in workbench.experiments_for("demo", "get__things_id")}
    assert before["pagination"]["applicable"] is False

    after = {
        x["id"]: x
        for x in workbench.experiments_for(
            "demo", "get__things_id", {"pagination": {"page": "p", "size": "n"}}
        )
    }
    assert after["pagination"]["applicable"] is True


def test_operator_supplied_paging_is_recorded_as_operator_not_documented(
    client: TestClient, upstream
):
    body = client.post(
        "/api/apis/demo/endpoints/get__things/execute",
        json={
            "experiments": ["pagination"],
            "experiment_config": {"pagination": {"page": "page", "size": "pageSize"}},
        },
    ).json()
    observation = body["observations"][0]
    assert observation["findings"]["parameter_basis"] == "operator"
    assert any("supplied by the operator" in n for n in observation["notes"])


def test_an_unknown_experiment_is_refused(client: TestClient):
    response = client.post(
        "/api/apis/demo/endpoints/get__things/execute", json={"experiments": ["telepathy"]}
    )
    assert response.status_code == 400
    assert "unknown experiment" in response.json()["error"]


# ---------------------------------------------------------------------------
# Evidence and history
# ---------------------------------------------------------------------------


def test_run_history_is_per_endpoint(client: TestClient, upstream):
    client.post("/api/apis/demo/endpoints/get__things/execute", json={"experiments": ["basic"]})
    client.post(
        "/api/apis/demo/endpoints/get__handwritten/execute", json={"experiments": ["basic"]}
    )

    scoped = client.get("/api/apis/demo/runs", params={"endpoint": "get__things"}).json()["runs"]
    assert len(scoped) == 1
    assert scoped[0]["endpoints"] == ["get__things"]

    everything = client.get("/api/apis/demo/runs").json()["runs"]
    assert len(everything) == 2


def test_two_runs_in_the_same_second_do_not_share_a_directory(client: TestClient, upstream):
    """Regression: colliding run ids silently corrupted evidence.

    ``observations.jsonl`` is appended to while ``finalise`` rewrites
    ``interactions.jsonl``, so a shared directory ended up holding two runs'
    observations and one run's interactions -- an observation citing an
    interaction id that no longer existed anywhere.
    """
    first = client.post(
        "/api/apis/demo/endpoints/get__things/execute", json={"experiments": ["basic"]}
    ).json()
    second = client.post(
        "/api/apis/demo/endpoints/get__things/execute", json={"experiments": ["basic"]}
    ).json()

    assert first["run_id"] != second["run_id"]
    for run in (first, second):
        detail = client.get(f"/api/apis/demo/runs/{run['run_id']}").json()
        assert len(detail["observations"]) == 1
        assert len(detail["interactions"]) == 1
        cited = {i for o in detail["observations"] for i in o["interaction_ids"]}
        held = {i["id"] for i in detail["interactions"]}
        assert cited <= held, "an observation cites an interaction that is not in its run"


def test_a_run_can_be_reopened_with_its_evidence(client: TestClient, upstream):
    created = client.post(
        "/api/apis/demo/endpoints/get__things/execute", json={"experiments": ["basic", "shape"]}
    ).json()
    reopened = client.get(f"/api/apis/demo/runs/{created['run_id']}").json()

    assert reopened["run_id"] == created["run_id"]
    assert len(reopened["observations"]) == 2
    assert reopened["manifest"]["bench"]["endpoints"] == ["get__things"]
    assert reopened["evidence_path"].startswith("evidence/demo/")


def test_the_response_body_reaches_the_ui_for_inspection(client: TestClient, upstream):
    body = client.post(
        "/api/apis/demo/endpoints/get__things/execute", json={"experiments": ["basic"]}
    ).json()
    response = body["interactions"][0]["response"]
    assert response["status"] == 200
    assert json.loads(response["json_text"])["items"]
    assert response["body_sha256"]


def test_the_structure_the_inspector_found_reaches_the_ui(client: TestClient, upstream):
    body = client.post(
        "/api/apis/demo/endpoints/get__things/execute", json={"experiments": ["basic", "shape"]}
    ).json()
    shape = next(o for o in body["observations"] if o["experiment"] == "shape")
    best = shape["findings"]["structure"]["record_candidates"][0]
    assert best["path"] == "$.items"
    assert best["kind"] == "object_list"
    # The caveat travels with the nomination, or the UI would render a guess
    # as a finding.
    assert best["caveat"]


def test_missing_run_is_refused_readably(client: TestClient):
    assert client.get("/api/apis/demo/runs/run-nope").json()["error"].startswith("no run")


# ---------------------------------------------------------------------------
# Overview
# ---------------------------------------------------------------------------


def test_overview_counts_observations_without_concluding_anything(
    client: TestClient, upstream
):
    client.post(
        "/api/apis/demo/endpoints/get__things/execute", json={"experiments": ["basic", "shape"]}
    )
    body = client.get("/api/apis/demo/overview").json()

    assert body["endpoint_count"] == 4
    assert body["investigated_count"] == 1
    assert body["run_count"] == 1
    assert body["observed_statuses"] == {"200": 1}
    assert body["observed_shapes"] == {"object_list": 1}
    # The declared summary counts BASES, not values: it says how many endpoints
    # have a claim and on whose authority, never what the API "does".
    assert body["declared_summary"]["pagination"]["heuristic"] == 1
    assert body["declared_summary"]["pagination"]["unknown"] == 3


def test_overview_of_an_uninvestigated_api_is_empty_not_conclusive(client: TestClient):
    body = client.get("/api/apis/demo/overview").json()
    assert body["run_count"] == 0
    assert body["observed_shapes"] == {}
    assert body["observed_statuses"] == {}


# ---------------------------------------------------------------------------
# Multiple specifications
# ---------------------------------------------------------------------------


def test_several_specifications_are_one_surface_with_provenance_kept(
    corpus: Path, client: TestClient
):
    """OCPI's shape: one API, several documents, provenance per endpoint."""
    from lab.core.store import KnowledgeStore
    from tests.conftest import make_artifact

    store = KnowledgeStore(corpus, "demo")
    first = make_artifact(corpus, "demo", b'{"openapi":"3.0.0","paths":{}}')
    store.add_artifact(first)
    store.commit()

    body = client.get("/api/apis/demo").json()
    assert len(body["specifications"]) == 1
    assert body["specifications"][0]["artifact_id"] == first.id
    assert body["specifications"][0]["sha256"]

    detail = client.get("/api/apis/demo/endpoints/get__things").json()
    assert detail["source"]["artifact_id"] == "src_demo"
    assert detail["source"]["pointer"] == "#/paths/~1things/get"


# ---------------------------------------------------------------------------
# The page itself
# ---------------------------------------------------------------------------


def test_the_page_and_its_assets_are_served(client: TestClient):
    page = client.get("/")
    assert page.status_code == 200
    assert "API Intelligence" in page.text
    for asset in ("/static/app.js", "/static/styles.css"):
        assert client.get(asset).status_code == 200


def test_the_page_is_never_cached(client: TestClient):
    """A cached shell outlives its server and reads as a broken application.

    The failure it produces is genuinely misleading: the page renders, every
    API call fails against a port with nothing behind it, and the user
    concludes the tool is broken rather than that they are looking at a
    different port than the one the server printed.
    """
    for path in ("/", "/static/app.js", "/static/styles.css"):
        headers = client.get(path).headers
        assert "no-store" in headers.get("cache-control", ""), path


def test_health_reports_the_root_it_is_reading(client: TestClient, corpus: Path):
    body = client.get("/api/health").json()
    assert body["status"] == "ok"
    assert body["root"] == str(corpus)


def test_service_errors_become_readable_json_not_stack_traces(client: TestClient):
    response = client.get("/api/apis/does-not-exist")
    assert response.status_code == 400
    assert "unknown API" in response.json()["error"]


def test_refused_header_reason_is_specific(corpus: Path):
    from lab.workbench.service import refused_header_reason

    assert refused_header_reason("X-Trace-Id") is None
    reason = refused_header_reason("Authorization")
    assert reason and "environment variable" in reason


def test_workbench_error_is_raised_not_swallowed(corpus: Path):
    workbench = Workbench(corpus)
    with pytest.raises(WorkbenchError):
        workbench.endpoint_detail("demo", "no-such-endpoint")


# ---------------------------------------------------------------------------
# Phase: execution states, proposals, constraints, surface audit
# ---------------------------------------------------------------------------


def test_the_endpoint_exposes_the_full_state_ladder(client: TestClient):
    body = client.get("/api/apis/demo/endpoints/get__things").json()
    stages = [r["stage"] for r in body["state"]["rungs"]]
    assert stages == [
        "documented", "acquired", "imported",
        "request_constructible", "request_blocked",
        "request_sent", "http_success", "data_returned", "data_empty",
        "response_structurally_understood", "unresolved",
    ]
    # Never checked is never rendered as a failure.
    assert {r["answer"] for r in body["state"]["rungs"]} <= {"yes", "no", "unknown"}
    assert all(r["meaning"] for r in body["state"]["rungs"])


def test_every_parameter_carries_a_proposal_with_its_basis(client: TestClient):
    body = client.get("/api/apis/demo/endpoints/get__things").json()
    by_name = {p["name"]: p for p in body["parameters"]}

    # required + operator-configured -> sent, attributed to the endpoint file
    assert by_name["region"]["proposal"]["will_send"] is True
    assert by_name["region"]["proposal"]["source"] == "endpoint"

    # optional with an enum -> offered, not sent
    flavour = by_name["flavour"]["proposal"]
    assert flavour["will_send"] is False
    assert flavour["source"] == "spec_enum"
    assert flavour["value"] == "sweet"

    # bench.yaml default
    assert by_name["pageSize"]["proposal"]["source"] == "bench.yaml"


def test_a_parameter_nothing_documents_proposes_unresolved(client: TestClient):
    body = client.get("/api/apis/demo/endpoints/get__handwritten").json()
    proposal = next(p for p in body["parameters"] if p["name"] == "q")["proposal"]
    assert proposal["value"] == "unresolved"
    assert proposal["source"] == "unresolved"
    assert proposal["will_send"] is False


def test_preview_reports_constraint_violations_without_refusing(
    corpus: Path, client: TestClient
):
    (corpus / "corpus" / "demo" / "endpoints" / "get__things.yaml").write_text(
        yaml.safe_dump({**ENDPOINT, "constraints": [{
            "kind": "mutually_exclusive",
            "parameters": ["page", "pageSize"],
            "basis": "observed",
            "note": "the provider rejects both together",
        }]}),
        encoding="utf-8",
    )
    body = client.post(
        "/api/apis/demo/endpoints/get__things/preview",
        json={"parameters": {"page": 1, "pageSize": 5}},
    ).json()

    assert body["executable"] is True, "a violation must warn, never block"
    assert len(body["violations"]) == 1
    assert body["violations"][0]["kind"] == "mutually_exclusive"
    assert body["violations"][0]["basis"] == "observed"


def test_a_clean_request_reports_no_violations(client: TestClient):
    body = client.post("/api/apis/demo/endpoints/get__things/preview", json={}).json()
    assert body["violations"] == []


def test_the_surface_endpoint_reports_the_funnel(client: TestClient):
    body = client.get("/api/apis/demo/surface").json()
    for key in ("documented", "acquired", "imported", "constructible", "blocked",
                "requested", "http_success", "returned_data", "returned_empty",
                "data_uncounted", "structurally_understood", "unresolved"):
        assert key in body, key
    assert body["documented_basis"]
    assert len(body["endpoints"]) == body["imported"]


def test_the_surface_distinguishes_blocked_reasons(client: TestClient):
    body = client.get("/api/apis/demo/surface").json()
    assert body["blocked_by_reason"]["method_not_allowed"] == 1
    assert body["blocked_by_reason"]["unresolved_path_variable"] == 1


def test_dependencies_reach_the_ui_and_can_be_supplied_by_hand(
    corpus: Path, client: TestClient
):
    (corpus / "corpus" / "demo" / "endpoints" / "get__things_id.yaml").write_text(
        yaml.safe_dump({**PATH_ENDPOINT, "dependencies": [{
            "parameter": "thingId",
            "source_endpoint": "get__things",
            "source_path": "$.items[].id",
            "basis": "operator",
            "note": "only a listing supplies legal ids",
        }]}),
        encoding="utf-8",
    )
    detail = client.get("/api/apis/demo/endpoints/get__things_id").json()
    assert detail["dependencies"][0]["source_endpoint"] == "get__things"
    assert detail["state"]["block_reason"] == "unresolved_dependency"

    blocked = client.post(
        "/api/apis/demo/endpoints/get__things_id/preview", json={}).json()
    assert blocked["blocked"] == "unresolved_dependency"
    assert "get__things" in blocked["detail"]

    supplied = client.post(
        "/api/apis/demo/endpoints/get__things_id/preview",
        json={"parameters": {"thingId": "abc"}}).json()
    assert supplied["executable"] is True


def test_run_comparison_uses_body_hashes(client: TestClient, corpus: Path):
    with respx.mock(assert_all_called=False) as router:
        router.get(f"{BASE}/things").mock(
            side_effect=lambda request: httpx.Response(
                200, json=_page(int(dict(request.url.params).get("page", 1)))))
        first = client.post("/api/apis/demo/endpoints/get__things/execute",
                            json={"experiments": ["basic"],
                                  "parameters": {"page": 1}}).json()
        second = client.post("/api/apis/demo/endpoints/get__things/execute",
                             json={"experiments": ["basic"],
                                   "parameters": {"page": 2}}).json()

    body = client.get("/api/apis/demo/compare",
                      params={"left": first["run_id"], "right": second["run_id"]}).json()
    row = body["interactions"][0]
    assert row["differs"]["body"] is True
    assert row["differs"]["parameters"]["page"] == {"left": "1", "right": "2"}
    assert row["differs"]["status"] is False
    assert row["left"]["body_sha256"] != row["right"]["body_sha256"]


def test_identical_runs_compare_as_identical(client: TestClient, upstream):
    a = client.post("/api/apis/demo/endpoints/get__things/execute",
                    json={"experiments": ["basic"]}).json()
    b = client.post("/api/apis/demo/endpoints/get__things/execute",
                    json={"experiments": ["basic"]}).json()
    body = client.get("/api/apis/demo/compare",
                      params={"left": a["run_id"], "right": b["run_id"]}).json()
    assert body["interactions"][0]["differs"]["body"] is False


def test_the_response_distinguishes_empty_from_not_found(client: TestClient, corpus: Path):
    """"The response is empty" and "we found no records" are different findings."""
    with respx.mock(assert_all_called=False) as router:
        router.get(f"{BASE}/things").mock(
            return_value=httpx.Response(200, json={"data": []}))
        body = client.post("/api/apis/demo/endpoints/get__things/execute",
                           json={"experiments": ["basic", "shape"]}).json()

    shape = next(o for o in body["observations"] if o["experiment"] == "shape")
    verdict = shape["findings"]["structure"]["empty_verdict"]
    assert verdict["verdict"] == "provider_returned_no_records"
    assert "The endpoint answered" in verdict["detail"]
    assert "the data for these parameters is absent" in verdict["detail"]


def test_identifiers_and_timestamps_reach_the_ui(client: TestClient, upstream):
    body = client.post("/api/apis/demo/endpoints/get__things/execute",
                       json={"experiments": ["basic", "shape"]}).json()
    structure = next(o for o in body["observations"]
                     if o["experiment"] == "shape")["findings"]["structure"]
    assert structure["identifier_paths"] == ["$.items[].id"]
    assert "timestamp_paths" in structure


# ---------------------------------------------------------------------------
# The generic-API guarantee
# ---------------------------------------------------------------------------


def test_a_previously_unseen_api_needs_no_workbench_code(root: Path):
    """The claim the whole design rests on.

    A corpus entry, an endpoint definition, and nothing else. If any part of the
    workbench had to learn about this API, this test would need editing — which
    is exactly the signal it exists to produce.
    """
    other = root / "corpus" / "brandnew"
    (other / "endpoints").mkdir(parents=True, exist_ok=True)
    (other / "api.yaml").write_text(yaml.safe_dump({
        "id": "brandnew",
        "provider": "Nobody",
        "name": "An API this codebase has never seen",
        "tier": "A",
        "base_url": "https://api.brandnew.invalid",
        "allowed_hosts": ["api.brandnew.invalid"],
        "auth": {"mode": "none", "required": False},
    }), encoding="utf-8")
    (other / "endpoints" / "get__widgets.yaml").write_text(yaml.safe_dump({
        "id": "get__widgets",
        "source": {"kind": "openapi", "artifact_id": "src_new"},
        "operation": {"method": "GET", "path": "/widgets/{kind}",
                      "server": "https://api.brandnew.invalid"},
        "parameters": [
            {"name": "kind", "in": "path", "required": True, "type": "string",
             "example": "sprocket"},
            {"name": "limit", "in": "query", "required": False, "type": "integer",
             "default": 10},
        ],
        "responses": [{"status": "200", "media_types": ["application/json"],
                       "schema_paths": ["$.rows", "$.rows[].id"]}],
        "declared": {},
        "runtime": {},
    }), encoding="utf-8")

    client = TestClient(create_app(root))

    # catalog
    assert "brandnew" in {a["id"] for a in client.get("/api/apis").json()["apis"]}
    # explorer + search
    assert client.get("/api/apis/brandnew/endpoints",
                      params={"q": "widgets"}).json()["matched"] == 1
    # detail, with the spec example proposed for the path variable
    detail = client.get("/api/apis/brandnew/endpoints/get__widgets").json()
    kind = next(p for p in detail["parameters"] if p["name"] == "kind")
    assert kind["proposal"]["source"] == "spec_example"
    assert kind["proposal"]["will_send"] is True
    # the state ladder
    assert detail["state"]["headline"] == "constructible_untried"
    # preview substitutes the path variable
    preview = client.post(
        "/api/apis/brandnew/endpoints/get__widgets/preview", json={}).json()
    assert preview["executable"] is True
    assert preview["url"].endswith("/widgets/sprocket")
    # surface funnel
    surface = client.get("/api/apis/brandnew/surface").json()
    assert surface["imported"] == 1 and surface["constructible"] == 1
    # and a real execution, through the bench
    with respx.mock(assert_all_called=False) as router:
        router.get("https://api.brandnew.invalid/widgets/sprocket").mock(
            return_value=httpx.Response(200, json={"rows": [{"id": 1}, {"id": 2}]}))
        run = client.post("/api/apis/brandnew/endpoints/get__widgets/execute",
                          json={"experiments": ["basic", "shape"]}).json()
    shape = next(o for o in run["observations"] if o["experiment"] == "shape")
    best = shape["findings"]["structure"]["record_candidates"][0]
    assert best["path"] == "$.rows"
    assert shape["findings"]["structure"]["identifier_paths"] == ["$.rows[].id"]


def test_no_api_identifier_appears_in_workbench_code():
    """Coupling arrives one convenient conditional at a time.

    Comments and docstrings are excluded on purpose: naming Elexon as the reason
    endpoint listing is paged, or Open-Meteo as the reason a columnar shape is
    handled, is exactly the kind of motivation that should stay written down.
    What must not exist is an API name the *code* can branch on.
    """
    import io
    import tokenize

    import lab.workbench.app as app_mod
    import lab.workbench.service as service_mod

    names = ("elexon", "open_meteo", "smard", "open_charge_map", "openchargemap",
             "frankfurter", "nager", "ocpi", "openmeteo")

    for module in (app_mod, service_mod):
        source = Path(module.__file__).read_text("utf-8")
        code = " ".join(
            tok.string
            for tok in tokenize.generate_tokens(io.StringIO(source).readline)
            if tok.type not in (tokenize.COMMENT, tokenize.STRING)
        ).lower()
        for name in names:
            assert name not in code, (
                f"{module.__name__} references {name!r} in executable code: the "
                f"workbench must not know which APIs exist"
            )
