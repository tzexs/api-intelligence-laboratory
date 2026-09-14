"""Projects and syncs through the Workbench's HTTP surface.

Two claims matter more than the rest.

:func:`test_a_sync_wins_the_precedence_and_changes_nothing_below_it` is the
resolution claim. A sync's call is the planner's ``caller`` layer and must
behave exactly as a value typed by hand does -- above the endpoint file, above
bench.yaml, above the specification's default -- and it must not become a
fifth thing with rules of its own.

:func:`test_editing_or_deleting_a_sync_leaves_recorded_runs_alone` is the
immutability claim. A run records what it sent; the sync id in its origin is
provenance of intent and is never dereferenced. That is what makes it safe
for a mutable, deletable artifact to be the origin of a permanent one.

A sync saved from the endpoint page names no destination yet: it is a draft
(Proposal 0019 §3.1), and everything here holds for a draft as much as for a
sync that lands.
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
from lab.db.records import Records
from lab.projects import registry as projects_mod
from lab.workbench.app import create_app


def _stored_project(corpus: Path, project_id: str) -> dict:
    """What the project row says, read through the export a person would diff."""
    project = projects_mod.load_project(Records.local(corpus), project_id)
    return yaml.safe_load(projects_mod.dump_project(project).split("\n\n", 1)[1])


def _stored_sync(corpus: Path, project_id: str, sync_id: str) -> dict:
    """The same, for a sync."""
    sync = projects_mod.load_sync(Records.local(corpus), project_id, sync_id)
    return yaml.safe_load(projects_mod.dump_sync(sync).split("\n\n", 1)[1])

BASE = "https://api.demo.invalid"

API_YAML = {
    "id": "demo",
    "provider": "Demo",
    "name": "Demo API",
    "tier": "A",
    "base_url": BASE,
    "allowed_hosts": ["api.demo.invalid"],
    "auth": {"mode": "none", "required": False},
    "budget": {"max_requests": 30, "min_interval_seconds": 0.0},
}

ENDPOINT = {
    "id": "get__things",
    "operation": {"method": "GET", "path": "/things", "server": BASE},
    "parameters": [
        # One of each precedence layer below `caller`, so a single request can
        # demonstrate all four being overridden and none of them being copied.
        {"name": "format", "in": "query", "type": "string", "default": "xml"},
        {"name": "region", "in": "query", "type": "string"},
        {"name": "shape", "in": "query", "type": "string"},
    ],
    "responses": [],
    "declared": {},
    "runtime": {"parameters": {"shape": "from-endpoint-file"}},
}

SECOND_ENDPOINT = {
    "id": "get__others",
    "operation": {"method": "GET", "path": "/others", "server": BASE},
    "parameters": [],
    "responses": [],
    "declared": {},
    "runtime": {},
}


@pytest.fixture
def corpus(root: Path) -> Path:
    target = root / "corpus" / "demo"
    (target / "endpoints").mkdir(parents=True, exist_ok=True)
    (target / "api.yaml").write_text(yaml.safe_dump(API_YAML), encoding="utf-8")
    for definition in (ENDPOINT, SECOND_ENDPOINT):
        (target / "endpoints" / f"{definition['id']}.yaml").write_text(
            yaml.safe_dump(definition), encoding="utf-8"
        )
    (target / "bench.yaml").write_text(
        yaml.safe_dump({"default_parameters": {"region": "from-bench-yaml"}}),
        encoding="utf-8",
    )
    return root


@pytest.fixture
def client(corpus: Path) -> TestClient:
    return TestClient(create_app(corpus))


@pytest.fixture
def upstream():
    with respx.mock(assert_all_called=False) as router:
        router.get(f"{BASE}/things").mock(
            return_value=httpx.Response(200, json={"items": [{"id": 1}]})
        )
        yield router


@pytest.fixture
def project(client: TestClient) -> str:
    client.post("/api/projects", json={"name": "My API Tests"})
    client.post("/api/projects/my-api-tests/apis", json={"api_id": "demo"})
    return "my-api-tests"


def _save(client: TestClient, project_id: str, **request) -> dict:
    """Save a call as a sync, the way the endpoint page does: no destination yet."""
    response = client.post(
        f"/api/projects/{project_id}/syncs",
        json={
            "name": request.pop("name", "Current Generation"),
            "api_id": request.pop("api_id", "demo"),
            "endpoint_id": request.pop("endpoint_id", "get__things"),
            "request": request,
        },
    )
    assert response.status_code == 200, response.text
    return response.json()


# ---------------------------------------------------------------------------
# Projects
# ---------------------------------------------------------------------------


def test_create_a_project_and_open_it(client: TestClient):
    created = client.post("/api/projects", json={"name": "My API Tests"})
    assert created.status_code == 200
    assert created.json()["id"] == "my-api-tests"

    listed = client.get("/api/projects").json()["projects"]
    assert [p["id"] for p in listed] == ["my-api-tests"]
    assert listed[0]["api_count"] == 0
    assert listed[0]["sync_count"] == 0


def test_a_project_starts_empty_and_that_is_not_an_error(client: TestClient):
    client.post("/api/projects", json={"name": "Empty"})
    detail = client.get("/api/projects/empty").json()
    assert detail["members"] == []
    assert detail["syncs"] == []


def test_add_api_stores_a_reference_and_the_counts_come_from_the_corpus(
    client: TestClient, corpus: Path
):
    client.post("/api/projects", json={"name": "My API Tests"})
    detail = client.post(
        "/api/projects/my-api-tests/apis", json={"api_id": "demo"}
    ).json()

    member = detail["members"][0]
    assert member["api_id"] == "demo"
    assert member["state"] == "available"
    # Counts are read from the corpus on every request, never stored in the
    # project. Adding an endpoint on disk changes them with no project edit.
    assert member["endpoint_count"] == 2
    assert member["name"] == "Demo API"
    # `demo` declares no authentication, so the project calls it through a
    # connection of scheme `none`, made and named after the API (0019 §3.5).
    assert member["connection_id"] == "demo-api"
    assert member["connection"]["type"] == "none"
    assert client.get("/api/connections/demo-api").json()["config"] == {
        "api": "demo", "auth": "none"}

    stored = _stored_project(corpus, "my-api-tests")
    assert stored["members"] == [
        {"api": "demo", "connection": "demo-api",
         "added_at": stored["members"][0]["added_at"], "notes": None}
    ]


def test_adding_an_api_twice_does_not_duplicate_the_membership(client: TestClient):
    client.post("/api/projects", json={"name": "My API Tests"})
    client.post("/api/projects/my-api-tests/apis", json={"api_id": "demo"})
    detail = client.post(
        "/api/projects/my-api-tests/apis", json={"api_id": "demo"}
    ).json()
    assert len(detail["members"]) == 1


def test_adding_an_unknown_api_is_refused(client: TestClient):
    client.post("/api/projects", json={"name": "My API Tests"})
    response = client.post("/api/projects/my-api-tests/apis", json={"api_id": "nope"})
    assert response.status_code == 400
    assert "nope" in response.json()["error"]


def test_removing_an_api_leaves_the_project(client: TestClient, project: str):
    detail = client.delete(f"/api/projects/{project}/apis/demo").json()
    assert detail["members"] == []


def test_a_membership_whose_api_left_the_corpus_reads_as_missing(
    client: TestClient, corpus: Path, project: str
):
    """Missing, not gone and not "not imported" -- three different next actions."""
    (corpus / "corpus" / "demo" / "api.yaml").unlink()
    member = client.get(f"/api/projects/{project}").json()["members"][0]
    assert member["state"] == "missing"
    assert "demo" in member["detail"]


def test_an_api_with_no_endpoints_reads_as_not_imported(
    client: TestClient, corpus: Path, project: str
):
    for path in (corpus / "corpus" / "demo" / "endpoints").glob("*.yaml"):
        path.unlink()
    member = client.get(f"/api/projects/{project}").json()["members"][0]
    assert member["state"] == "not_imported"
    assert "import" in member["detail"]


def test_an_unknown_project_is_refused_readably(client: TestClient):
    response = client.get("/api/projects/nope")
    assert response.status_code == 400
    assert "nope" in response.json()["error"]


# ---------------------------------------------------------------------------
# Syncs
# ---------------------------------------------------------------------------


def test_save_a_sync_and_find_it_in_the_project(client: TestClient, project: str):
    saved = _save(client, project, parameters={"format": "csv"})
    assert saved["id"] == "current-generation"
    assert saved["state"] == "ok"
    assert saved["endpoint_ref"] == "GET /things"
    # Saved from the endpoint page, so nowhere to land yet: a draft, said so.
    assert saved["draft"] is True
    assert saved["destination"]["state"] == "unset"

    detail = client.get(f"/api/projects/{project}").json()
    assert [r["name"] for r in detail["syncs"]] == ["Current Generation"]
    assert detail["syncs"][0]["parameters"] == {"format": "csv"}


def test_a_sync_stores_only_what_was_overridden(
    client: TestClient, corpus: Path, project: str
):
    """The delta rule, at the storage layer.

    `format` has a specification default, `region` comes from bench.yaml and
    `shape` from the endpoint file. Overriding only `shape` must store only
    `shape` -- the other two stay where they are defined and keep tracking
    their sources.
    """
    _save(client, project, parameters={"shape": "from-caller"})
    stored = _stored_sync(corpus, project, "current-generation")
    assert stored["parameters"] == {"shape": "from-caller"}


def test_an_empty_sync_is_valid_and_inherits_everything(
    client: TestClient, project: str
):
    saved = _save(client, project, parameters={})
    assert saved["parameters"] == {}

    preview = client.post(
        "/api/apis/demo/endpoints/get__things/preview", json={"parameters": {}}
    ).json()
    # Nothing was overridden, so every value still comes from below the caller.
    assert preview["query"] == {
        "format": "xml", "region": "from-bench-yaml", "shape": "from-endpoint-file"
    }


def test_several_syncs_can_address_one_endpoint(client: TestClient, project: str):
    a = _save(client, project, name="As JSON", parameters={"format": "json"})
    b = _save(client, project, name="As CSV", parameters={"format": "csv"}, accept="text/csv")
    assert a["id"] != b["id"]
    assert a["endpoint_id"] == b["endpoint_id"] == "get__things"

    detail = client.get(f"/api/projects/{project}").json()
    assert len(detail["syncs"]) == 2


def test_update_a_sync_s_call(client: TestClient, project: str):
    """The endpoint page sends the call and nothing else. What it does not
    send -- the name, the landing -- keeps its value."""
    saved = _save(client, project, parameters={"format": "json"})
    updated = client.put(
        f"/api/projects/{project}/syncs/{saved['id']}",
        json={"request": {"parameters": {"format": "csv"}}},
    ).json()
    assert updated["parameters"] == {"format": "csv"}
    assert updated["name"] == "Current Generation"
    assert len(client.get(f"/api/projects/{project}").json()["syncs"]) == 1


def test_delete_a_sync(client: TestClient, project: str):
    saved = _save(client, project)
    detail = client.delete(f"/api/projects/{project}/syncs/{saved['id']}").json()
    assert detail["syncs"] == []


def test_a_sync_pointing_at_a_vanished_endpoint_is_reported_not_dropped(
    client: TestClient, corpus: Path, project: str
):
    """The intent survives the endpoint disappearing. It is never auto-repaired."""
    saved = _save(client, project)
    (corpus / "corpus" / "demo" / "endpoints" / "get__things.yaml").unlink()

    reopened = client.get(f"/api/projects/{project}/syncs/{saved['id']}").json()
    assert reopened["state"] == "endpoint_missing"
    assert reopened["name"] == "Current Generation"
    assert reopened["parameters"] == saved["parameters"]
    # And it cannot run until the call resolves again: the first gap named.
    assert reopened["ready_to_run"] is False
    assert reopened["missing"][0] == "a call that resolves"


def test_a_sync_cannot_be_created_for_an_endpoint_that_does_not_exist(
    client: TestClient, project: str
):
    response = client.post(
        f"/api/projects/{project}/syncs",
        json={"name": "Nope", "api_id": "demo", "endpoint_id": "get__nothing",
              "request": {}},
    )
    assert response.status_code == 400


def test_credential_headers_are_refused_at_save_time(client: TestClient, project: str):
    response = client.post(
        f"/api/projects/{project}/syncs",
        json={
            "name": "Leaky", "api_id": "demo", "endpoint_id": "get__things",
            "request": {"headers": {"Authorization": "Bearer sekrit-value"}},
        },
    )
    assert response.status_code == 400
    assert "carries credentials" in response.json()["error"]


def test_allow_evaluation_is_not_persisted_even_when_posted(
    client: TestClient, corpus: Path, project: str
):
    """The guard cannot be armed permanently by saving a sync.

    The payload accepts it because the same shape is used to execute, where it
    is a legitimate per-act decision. What must not happen is it surviving into
    the record.
    """
    _save(client, project, allow_evaluation=True)
    stored = _stored_sync(corpus, project, "current-generation")
    assert "allow_evaluation" not in stored


# ---------------------------------------------------------------------------
# Resolution: a sync's call is the caller layer, and only that
# ---------------------------------------------------------------------------


def test_a_sync_wins_the_precedence_and_changes_nothing_below_it(
    client: TestClient, project: str
):
    """spec_default < bench.yaml < endpoint runtime < caller, unchanged.

    The sync's values are replayed through the same preview route a
    hand-typed value goes through, because they are the same layer. If this ever
    needed its own resolution path, the abstraction would have leaked.
    """
    saved = _save(client, project, parameters={"format": "csv", "region": "from-caller"})

    preview = client.post(
        "/api/apis/demo/endpoints/get__things/preview",
        json={"parameters": saved["parameters"]},
    ).json()

    assert preview["query"] == {
        "format": "csv",              # beat the specification default
        "region": "from-caller",      # beat bench.yaml
        "shape": "from-endpoint-file",  # untouched: the sync said nothing
    }
    assert preview["provenance"]["format"] == "caller"
    assert preview["provenance"]["region"] == "caller"
    assert preview["provenance"]["shape"] == "endpoint"


def test_previewing_a_sync_creates_no_run(
    client: TestClient, corpus: Path, project: str
):
    saved = _save(client, project, parameters={"format": "csv"})
    client.post(
        "/api/apis/demo/endpoints/get__things/preview",
        json={"parameters": saved["parameters"], "project": project,
              "sync": saved["id"]},
    )
    assert not evidence_mod.run_dirs(corpus, "demo")


# ---------------------------------------------------------------------------
# Run provenance
# ---------------------------------------------------------------------------


def _manifest(root: Path) -> dict:
    run_dir = evidence_mod.run_dirs(root, "demo")[-1]
    return json.loads((run_dir / "manifest.json").read_text("utf-8"))


def test_an_ad_hoc_execution_records_that_it_was_ad_hoc(
    client: TestClient, corpus: Path, upstream
):
    client.post(
        "/api/apis/demo/endpoints/get__things/execute", json={"experiments": ["basic"]}
    )
    assert _manifest(corpus)["bench"]["origin"] == {
        "kind": "ad_hoc", "project": None, "sync": None
    }


def test_executing_a_sync_records_project_and_sync(
    client: TestClient, corpus: Path, project: str, upstream
):
    saved = _save(client, project, parameters={"format": "csv"})
    client.post(
        "/api/apis/demo/endpoints/get__things/execute",
        json={
            "parameters": saved["parameters"],
            "experiments": ["basic"],
            "project": project,
            "sync": saved["id"],
        },
    )
    assert _manifest(corpus)["bench"]["origin"] == {
        "kind": "sync",
        "project": "my-api-tests",
        "sync": "current-generation",
    }


def test_origin_does_not_reach_the_request(
    client: TestClient, corpus: Path, project: str, upstream
):
    """Attribution is metadata. It must not become a parameter or a header."""
    saved = _save(client, project)
    client.post(
        "/api/apis/demo/endpoints/get__things/execute",
        json={"experiments": ["basic"], "project": project, "sync": saved["id"]},
    )
    run_dir = evidence_mod.run_dirs(corpus, "demo")[-1]
    sent = evidence_mod.read_interactions(run_dir)[0]["request"]
    assert "my-api-tests" not in sent["url"]
    assert not any("my-api-tests" in v for v in sent["headers"].values())


def test_a_run_without_an_origin_stays_readable(client: TestClient, corpus: Path, upstream):
    """Runs recorded before origins existed say nothing, which is unknown.

    Not "no project": nobody recorded who asked, and inventing an answer later
    would be fabricating history.
    """
    client.post(
        "/api/apis/demo/endpoints/get__things/execute", json={"experiments": ["basic"]}
    )
    run_dir = evidence_mod.run_dirs(corpus, "demo")[-1]
    manifest = json.loads((run_dir / "manifest.json").read_text("utf-8"))
    del manifest["bench"]["origin"]
    (run_dir / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")

    runs = client.get("/api/apis/demo/runs").json()["runs"]
    assert len(runs) == 1  # still listed, still openable
    assert client.get(f"/api/apis/demo/runs/{run_dir.name}").status_code == 200


def test_project_activity_lists_only_runs_attributed_to_it(
    client: TestClient, corpus: Path, project: str, upstream
):
    saved = _save(client, project)
    client.post(  # attributed
        "/api/apis/demo/endpoints/get__things/execute",
        json={"experiments": ["basic"], "project": project, "sync": saved["id"]},
    )
    client.post(  # not attributed to any project
        "/api/apis/demo/endpoints/get__things/execute", json={"experiments": ["basic"]}
    )

    runs = client.get(f"/api/projects/{project}/runs").json()["runs"]
    assert len(runs) == 1
    assert runs[0]["origin"]["sync"] == saved["id"]
    # Evidence itself stays whole and partitioned by API, not by project.
    assert len(evidence_mod.run_dirs(corpus, "demo")) == 2


def test_editing_or_deleting_a_sync_leaves_recorded_runs_alone(
    client: TestClient, corpus: Path, project: str, upstream
):
    """The immutability claim.

    A run stores what it sent. The origin names the sync but is never
    dereferenced to reconstruct it, so a mutable artifact can safely be the
    origin of a permanent one.
    """
    saved = _save(client, project, parameters={"format": "csv"})
    client.post(
        "/api/apis/demo/endpoints/get__things/execute",
        json={"parameters": saved["parameters"], "experiments": ["basic"],
              "project": project, "sync": saved["id"]},
    )
    run_dir = evidence_mod.run_dirs(corpus, "demo")[-1]
    before = (run_dir / "manifest.json").read_text("utf-8")
    interactions_before = (run_dir / "interactions.jsonl").read_text("utf-8")
    assert "format=csv" in json.loads(interactions_before.splitlines()[0])["request"]["url"]

    client.put(
        f"/api/projects/{project}/syncs/{saved['id']}",
        json={"name": "Renamed", "request": {"parameters": {"format": "json"}}},
    )
    client.delete(f"/api/projects/{project}/syncs/{saved['id']}")

    assert (run_dir / "manifest.json").read_text("utf-8") == before
    assert (run_dir / "interactions.jsonl").read_text("utf-8") == interactions_before


def test_the_sync_survives_a_restart(client: TestClient, corpus: Path, project: str):
    """Persistence is the point: this is a product, not browser state."""
    _save(client, project, parameters={"format": "csv"})

    fresh = TestClient(create_app(corpus))  # a new process would see exactly this
    detail = fresh.get(f"/api/projects/{project}").json()
    assert [m["api_id"] for m in detail["members"]] == ["demo"]
    assert detail["syncs"][0]["parameters"] == {"format": "csv"}
