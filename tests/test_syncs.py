"""Every sync in the workspace, on one screen, whichever project owns it.

The owner's point: the Ingestion Plan only ever works through syncs, and
until now the only way to a sync was through its project. This is the other
door -- the same rows, resolved the same way, listed together. Creating one
still starts by choosing the project, because the two references a sync
holds (a saved request, a destination) are the project's.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
import yaml
from fastapi.testclient import TestClient

from lab.workbench.app import create_app

BASE = "https://api.demo.invalid"
API_YAML = {
    "id": "demo", "provider": "Demo", "name": "Demo API", "tier": "B",
    "base_url": BASE, "allowed_hosts": ["api.demo.invalid"],
    "auth": {"mode": "none", "required": False},
    "budget": {"max_requests": 30, "min_interval_seconds": 0.0},
}
ENDPOINT = {
    "id": "get__things",
    "operation": {"method": "GET", "path": "/things", "server": BASE},
    "parameters": [], "responses": [], "declared": {}, "runtime": {}, "security": [],
}
SNOWFLAKE_CONFIG = {"account": "ab12345.eu-west-1", "user": "READER",
                    "warehouse": "COMPUTE_WH", "database": "RAW", "schema": "PUBLIC"}


@pytest.fixture
def corpus(root: Path) -> Path:
    target = root / "corpus" / "demo"
    (target / "endpoints").mkdir(parents=True)
    (target / "api.yaml").write_text(yaml.safe_dump(API_YAML), encoding="utf-8")
    (target / "endpoints" / "get__things.yaml").write_text(
        yaml.safe_dump(ENDPOINT), encoding="utf-8")
    return root


@pytest.fixture
def client(corpus: Path) -> TestClient:
    return TestClient(create_app(corpus))


def project_with_a_request(client: TestClient, name: str) -> str:
    project_id = client.post("/api/projects", json={"name": name}).json()["id"]
    client.post(f"/api/projects/{project_id}/apis", json={"api_id": "demo"})
    client.post(f"/api/projects/{project_id}/requests", json={
        "name": "Things", "api_id": "demo", "endpoint_id": "get__things", "request": {}})
    return project_id


def destination(client: TestClient, name: str) -> str:
    response = client.post("/api/destinations", json={
        "name": name, "type": "snowflake", "config": dict(SNOWFLAKE_CONFIG),
        "secret_ref": "env:PW"})
    assert response.status_code == 200, response.text
    return response.json()["id"]


def sync(client: TestClient, project_id: str, name: str, **fields: Any) -> dict[str, Any]:
    body = {"name": name, "saved_request_id": "things", **fields}
    response = client.post(f"/api/projects/{project_id}/plans", json=body)
    assert response.status_code == 200, response.text
    return response.json()


def test_an_empty_workspace_lists_nothing_and_says_where_a_sync_could_go(client: TestClient):
    listing = client.get("/api/syncs").json()
    assert listing == {"syncs": [], "projects": []}

    project_with_a_request(client, "Alpha")
    client.post("/api/projects", json={"name": "Empty"})
    listing = client.get("/api/syncs").json()
    assert listing["syncs"] == []
    assert [(p["id"], p["saved_request_count"]) for p in listing["projects"]] == [
        ("alpha", 1), ("empty", 0)]


def test_syncs_from_every_project_are_listed_together_with_their_project(
    client: TestClient
):
    alpha = project_with_a_request(client, "Alpha")
    beta = project_with_a_request(client, "Beta")
    warehouse = destination(client, "Warehouse")
    client.post(f"/api/projects/{alpha}/destinations", json={"destination_id": warehouse})
    sync(client, alpha, "Nightly", destination_id=warehouse, record_path="$.data",
         destination_table="RAW.PUBLIC.THINGS")
    sync(client, beta, "Someday")

    listing = client.get("/api/syncs").json()
    assert [(s["project_id"], s["id"], s["ready_to_run"]) for s in listing["syncs"]] == [
        ("alpha", "nightly", True), ("beta", "someday", False)]
    nightly, someday = listing["syncs"]
    assert nightly["project_name"] == "Alpha"
    assert nightly["destination"]["name"] == "Warehouse"
    assert nightly["source"]["endpoint_id"] == "get__things"
    assert "a destination" in someday["missing"]
    assert next(p for p in listing["projects"] if p["id"] == "alpha")["destination_id"] == warehouse


def test_the_listing_follows_the_project_s_own_routes(client: TestClient):
    """One record, two doors: what the project route deletes, this stops listing."""
    alpha = project_with_a_request(client, "Alpha")
    sync(client, alpha, "Nightly")
    assert [s["id"] for s in client.get("/api/syncs").json()["syncs"]] == ["nightly"]

    client.delete(f"/api/projects/{alpha}/plans/nightly")
    assert client.get("/api/syncs").json()["syncs"] == []


def test_the_listing_is_read_only(client: TestClient):
    """A sync is made through its project, because the references it holds are the project's."""
    assert client.post("/api/syncs", json={"name": "x"}).status_code in (404, 405)
