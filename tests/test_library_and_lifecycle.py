"""Deleting, pausing, editing — and the two libraries an API can be in.

The screens grew actions that change or remove things, and each one has a
boundary worth pinning:

- **pausing** is a lock, not a label. If it only greyed a button out it would be
  worth nothing, so the check lives on the path that spends a request;
- **deleting** stops at evidence. A run recorded what was actually sent and what
  came back; deleting the project that asked for it, or the API it observed,
  cannot make that un-happen;
- **editing** an API keeps everything the form does not model, and refuses
  anything that would not load;
- **publication** is a fact about people, kept beside the corpus rather than in
  it, so an operator editing a URL never looks like the team changing its mind.
"""

from __future__ import annotations

from pathlib import Path

import httpx
import pytest
import respx
import yaml
from fastapi.testclient import TestClient

from lab.bench import evidence as evidence_mod
from lab.library.registry import library_dir
from lab.projects.registry import project_dir
from lab.workbench.app import create_app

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
    # Written by an importer, and not on the settings form. It must survive an
    # edit untouched.
    "sources": [{"kind": "openapi", "uri": "https://demo.invalid/openapi.json"}],
    "coverage": {"pagination": "expected"},
}

ENDPOINT = {
    "id": "get__things",
    "operation": {"method": "GET", "path": "/things", "server": BASE},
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
    (target / "endpoints" / "get__things.yaml").write_text(
        yaml.safe_dump(ENDPOINT), encoding="utf-8"
    )
    return root


@pytest.fixture
def client(corpus: Path) -> TestClient:
    return TestClient(create_app(corpus))


@pytest.fixture
def project(client: TestClient) -> str:
    client.post("/api/projects", json={"name": "Rent roll"})
    client.post("/api/projects/rent-roll/apis", json={"api_id": "demo"})
    return "rent-roll"


def _run_once(client: TestClient, project_id: str | None = None):
    with respx.mock(assert_all_called=False) as router:
        router.get(f"{BASE}/things").mock(
            return_value=httpx.Response(200, json={"items": [{"id": 1}]})
        )
        return client.post(
            "/api/apis/demo/endpoints/get__things/execute",
            json={"experiments": ["basic"], "project": project_id},
        )


# ---------------------------------------------------------------------------
# Pausing
# ---------------------------------------------------------------------------


def test_a_paused_project_sends_nothing(client: TestClient, project: str):
    assert client.put(f"/api/projects/{project}/status",
                      json={"status": "paused"}).json()["status"] == "paused"

    refused = _run_once(client, project)
    assert refused.status_code == 400
    assert "is paused" in refused.json()["error"]
    assert "Nothing was sent" in refused.json()["error"]
    # And nothing was recorded, because nothing happened.
    assert evidence_mod.run_dirs(client.app.state.workbench.root, "demo") == []


def test_pausing_one_project_does_not_lock_the_api_everywhere(
    client: TestClient, project: str
):
    """The lock is on the project, and the same API lives in other projects.

    A request attributed to an active project still runs — otherwise pausing one
    person's investigation would stop everybody else's.
    """
    client.post("/api/projects", json={"name": "Other"})
    client.post("/api/projects/other/apis", json={"api_id": "demo"})
    client.put(f"/api/projects/{project}/status", json={"status": "paused"})

    assert _run_once(client, "other").status_code == 200


def test_an_unknown_status_is_refused(client: TestClient, project: str):
    response = client.put(f"/api/projects/{project}/status", json={"status": "frozen"})
    assert response.status_code == 400
    assert "frozen" in response.json()["error"]


def test_the_row_reports_the_state_it_is_in(client: TestClient, project: str):
    rows = {p["id"]: p for p in client.get("/api/projects").json()["projects"]}
    # An API but nothing saved and nowhere to write.
    assert rows[project]["state"]["id"] == "missing_source_and_destination"

    client.put(f"/api/projects/{project}/status", json={"status": "paused"})
    paused = client.get("/api/projects").json()["projects"][0]["state"]
    # Paused outranks every gap: it is the only one that changes what runs.
    assert paused["id"] == "paused" and paused["tone"] == "bad"


def test_a_project_with_no_api_is_missing_apis(client: TestClient):
    client.post("/api/projects", json={"name": "Empty"})
    row = client.get("/api/projects").json()["projects"][0]
    assert row["state"]["id"] == "missing_apis"
    assert row["state"]["tone"] == "warn"


# ---------------------------------------------------------------------------
# Deleting
# ---------------------------------------------------------------------------


def test_deleting_a_project_keeps_the_runs_it_asked_for(
    client: TestClient, project: str, corpus: Path
):
    assert _run_once(client, project).status_code == 200
    before = len(evidence_mod.run_dirs(corpus, "demo"))
    assert before == 1

    result = client.delete(f"/api/projects/{project}")
    assert result.status_code == 200 and result.json()["deleted"] == project
    assert not project_dir(corpus, project).exists()
    assert client.get("/api/projects").json()["projects"] == []
    # The observation stands. The project was only who asked.
    assert len(evidence_mod.run_dirs(corpus, "demo")) == before


def test_deleting_a_project_takes_its_saved_requests_with_it(
    client: TestClient, project: str, corpus: Path
):
    client.post(f"/api/projects/{project}/requests", json={
        "name": "Things", "api_id": "demo", "endpoint_id": "get__things",
        "request": {},
    })
    client.delete(f"/api/projects/{project}")
    assert not (project_dir(corpus, project)).exists()


def test_deleting_a_project_removes_the_record_and_touches_no_file(
    client: TestClient, project: str, corpus: Path
):
    """What a delete is, now that a project is a row (Proposal 0013 step 3).

    This replaces two tests about a guard that no longer has anything to
    guard. Deleting a project used to remove a directory, and it had to
    distinguish the files Forge API wrote from the ones somebody else did --
    a ``.DS_Store`` Finder left behind was making a complete delete report
    itself as half done. Nothing on disk is the record any more, so the
    delete removes the row and leaves every file exactly where it was,
    whoever wrote it.
    """
    directory = project_dir(corpus, project)
    directory.mkdir(parents=True, exist_ok=True)
    (directory / ".DS_Store").write_bytes(b"\x00")
    (directory / "notes.md").write_text("mine", encoding="utf-8")

    assert client.delete(f"/api/projects/{project}").status_code == 200
    assert client.get(f"/api/projects/{project}").status_code == 400
    assert (directory / "notes.md").read_text("utf-8") == "mine"


def test_deleting_an_api_keeps_its_evidence_and_leaves_the_project_standing(
    client: TestClient, project: str, corpus: Path
):
    assert _run_once(client, project).status_code == 200

    result = client.delete("/api/apis/demo").json()
    assert result["endpoints_removed"] == 1
    assert result["runs_kept"] == 1
    assert not (corpus / "corpus" / "demo" / "api.yaml").exists()
    assert evidence_mod.run_dirs(corpus, "demo")

    # The project keeps the reference, and says what happened to it.
    row = client.get("/api/projects").json()["projects"][0]
    assert [a["state"] for a in row["apis"]] == ["missing"]


def test_deleting_an_api_forgets_its_standing(client: TestClient, corpus: Path):
    client.post("/api/library/demo/submit")
    assert (library_dir(corpus) / "demo.yaml").exists()
    client.delete("/api/apis/demo")
    assert not (library_dir(corpus) / "demo.yaml").exists()


# ---------------------------------------------------------------------------
# Editing an API's own configuration
# ---------------------------------------------------------------------------


def test_editing_keeps_what_the_form_does_not_model(client: TestClient, corpus: Path):
    """An editor that rebuilt the file from a form would delete the provenance."""
    response = client.put("/api/apis/demo", json={
        "name": "Demo API v2",
        "base_url": "https://api.demo.invalid",
        "budget": {"max_requests": 9},
    })
    assert response.status_code == 200
    assert response.json()["name"] == "Demo API v2"

    stored = yaml.safe_load((corpus / "corpus" / "demo" / "api.yaml").read_text("utf-8"))
    assert stored["sources"][0]["uri"] == "https://demo.invalid/openapi.json"
    assert stored["coverage"] == {"pagination": "expected"}
    assert stored["budget"]["max_requests"] == 9


def test_editing_never_touches_the_endpoints(client: TestClient, corpus: Path):
    before = (corpus / "corpus" / "demo" / "endpoints" / "get__things.yaml").read_text()
    client.put("/api/apis/demo", json={"name": "Renamed"})
    after = (corpus / "corpus" / "demo" / "endpoints" / "get__things.yaml").read_text()
    assert before == after
    assert client.get("/api/apis/demo").json()["endpoint_count"] == 1


def test_an_edit_that_would_not_load_is_refused_and_the_old_file_stays(
    client: TestClient, corpus: Path
):
    path = corpus / "corpus" / "demo" / "api.yaml"
    before = path.read_text("utf-8")
    refused = client.put("/api/apis/demo", json={"tier": "Z"})
    assert refused.status_code == 400
    assert path.read_text("utf-8") == before
    assert client.get("/api/apis/demo").json()["tier"] == "A"


def test_emptying_the_host_allowlist_is_refused(client: TestClient):
    refused = client.put("/api/apis/demo", json={"allowed_hosts": []})
    assert refused.status_code == 400
    assert "at least one allowed host" in refused.json()["error"]


def test_setting_a_secret_reference_clears_the_env_var(client: TestClient, corpus: Path):
    """Two references would be two answers to where the credential comes from."""
    path = corpus / "corpus" / "demo" / "api.yaml"
    raw = yaml.safe_load(path.read_text("utf-8"))
    raw["auth"] = {"mode": "bearer", "env_var": "DEMO_TOKEN", "required": True}
    path.write_text(yaml.safe_dump(raw), encoding="utf-8")

    client.put("/api/apis/demo", json={"auth": {"secret_ref": "aws:lab/demo#token"}})
    stored = yaml.safe_load(path.read_text("utf-8"))
    assert stored["auth"]["secret_ref"] == "aws:lab/demo#token"
    assert "env_var" not in stored["auth"]


# ---------------------------------------------------------------------------
# The library and the Store
# ---------------------------------------------------------------------------


def _corpus_ids(rows: list[dict]) -> list[str]:
    """The corpus APIs in a list that also carries the Store's catalog rows."""
    return [a["id"] for a in rows if a["kind"] == "corpus"]


def test_an_api_starts_personal_and_that_is_not_a_gap(client: TestClient):
    library = client.get("/api/library").json()
    assert [a["id"] for a in library["mine"]] == ["demo"]
    # The Store's shelf is the catalog it ships with (Proposal 0012); no corpus
    # API is on it until the owner vouches for one.
    assert _corpus_ids(library["store"]) == []
    # Both shipped catalogs, 528 rows between them: 496 in the survey and 32
    # the verified one alone has, the other 31 of its rows being improvements
    # to survey rows rather than new listings.
    assert len([a for a in library["store"] if a["kind"] == "catalog"]) == 528
    assert _corpus_ids(library["review"]) == []
    assert len([a for a in library["review"] if a["kind"] == "catalog"]) > 400
    assert library["mine"][0]["library"]["state"] == "personal"


def test_submitting_moves_it_to_the_queue_and_approving_to_the_store(
    client: TestClient
):
    assert client.post("/api/library/demo/submit").json()["state"] == "submitted"
    assert _corpus_ids(client.get("/api/library").json()["review"]) == ["demo"]

    approved = client.post("/api/library/demo/approve",
                           json={"note": "hosts checked"}).json()
    assert approved["state"] == "published"
    assert approved["review_note"] == "hosts checked"
    assert _corpus_ids(client.get("/api/library").json()["store"]) == ["demo"]


def test_declining_is_recorded_with_its_reason(client: TestClient):
    client.post("/api/library/demo/submit")
    declined = client.post("/api/library/demo/reject",
                           json={"note": "base URL points at staging"}).json()
    assert declined["state"] == "rejected"
    assert declined["review_note"] == "base URL points at staging"
    # Still perfectly usable in the library of whoever built it.
    assert [a["id"] for a in client.get("/api/library").json()["mine"]] == ["demo"]


def test_reviewing_something_nobody_submitted_is_refused(client: TestClient):
    refused = client.post("/api/library/demo/approve")
    assert refused.status_code == 400
    assert "nothing to review" in refused.json()["error"]


def test_importing_something_that_is_not_in_the_store_is_refused(client: TestClient):
    refused = client.post("/api/library/demo/import")
    assert refused.status_code == 400
    assert "not in the Store" in refused.json()["error"]


def test_publication_lives_beside_the_corpus_not_inside_it(
    client: TestClient, corpus: Path
):
    client.post("/api/library/demo/submit")
    client.post("/api/library/demo/approve")
    api_yaml = (corpus / "corpus" / "demo" / "api.yaml").read_text("utf-8")
    assert "published" not in api_yaml
    stored = yaml.safe_load(
        (library_dir(corpus) / "demo.yaml").read_text("utf-8").split("\n\n", 1)[1]
    )
    assert stored["state"] == "published"


def test_withdrawing_takes_it_off_the_shelf(client: TestClient):
    client.post("/api/library/demo/submit")
    client.post("/api/library/demo/approve")
    assert client.post("/api/library/demo/withdraw").json()["state"] == "personal"
    assert _corpus_ids(client.get("/api/library").json()["store"]) == []
