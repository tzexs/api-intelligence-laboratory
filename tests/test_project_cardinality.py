"""A project writes to one destination and reads from at most one source.

Proposal 0018 §3.3, stage 4. The narrowing is a rule about *adding*, never
about loading: a project written before it may reference two destinations,
and the answer to that is a state on the screen -- keep one, remove the
others -- not a project that refuses to open. The source side is new, one
slot, and a slot is replaced rather than appended to.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import inspect

from lab.db.engine import engine_for
from lab.db.migrate import upgrade
from lab.db.records import Records
from lab.projects import registry as projects_mod
from lab.projects.model import DestinationRef, Project
from lab.workbench.app import create_app

SNOWFLAKE_CONFIG = {"account": "ab12345.eu-west-1", "user": "READER",
                    "warehouse": "COMPUTE_WH", "database": "RAW", "schema": "PUBLIC"}


@pytest.fixture
def client(root: Path) -> TestClient:
    return TestClient(create_app(root))


@pytest.fixture
def project(client: TestClient) -> str:
    client.post("/api/projects", json={"name": "Loads"})
    return "loads"


def connection(client: TestClient, name: str, direction: str = "source", **fields: Any) -> str:
    payload = {"name": name, "direction": direction, "type": "snowflake",
               "config": dict(SNOWFLAKE_CONFIG), "secret_ref": "env:PW", **fields}
    response = client.post("/api/connections", json=payload)
    assert response.status_code == 200, response.text
    return response.json()["id"]


# ---------------------------------------------------------------------------
# One destination
# ---------------------------------------------------------------------------


def test_a_second_destination_is_refused_by_name(client: TestClient, project: str):
    first = connection(client, "Warehouse A", "destination")
    second = connection(client, "Warehouse B", "destination")

    view = client.post(f"/api/projects/{project}/destinations",
                       json={"destination_id": first}).json()
    assert view["destination"]["destination_id"] == first
    assert view["destination_conflict"] is None

    refused = client.post(f"/api/projects/{project}/destinations",
                          json={"destination_id": second})
    assert refused.status_code == 400
    assert first in refused.json()["error"] and second in refused.json()["error"]
    assert "remove it first" in refused.json()["error"]

    again = client.post(f"/api/projects/{project}/destinations",
                        json={"destination_id": first}).json()
    assert [d["destination_id"] for d in again["destinations"]] == [first]


def test_replacing_is_remove_then_add(client: TestClient, project: str):
    first = connection(client, "Warehouse A", "destination")
    second = connection(client, "Warehouse B", "destination")
    client.post(f"/api/projects/{project}/destinations", json={"destination_id": first})
    client.delete(f"/api/projects/{project}/destinations/{first}")
    view = client.post(f"/api/projects/{project}/destinations",
                       json={"destination_id": second}).json()
    assert view["destination"]["destination_id"] == second


def test_a_project_from_before_the_narrowing_keeps_both_and_says_so(
    client: TestClient, project: str, root: Path
):
    """Refusing to load it would take somebody's work off every screen."""
    first = connection(client, "Warehouse A", "destination")
    second = connection(client, "Warehouse B", "destination")
    third = connection(client, "Warehouse C", "destination")
    records = Records.local(root)
    loaded = projects_mod.load_project(records, project)
    # Written the way a file from before the stage would have been read.
    projects_mod.save_project(records, loaded.model_copy(update={
        "destinations": (DestinationRef(destination=first), DestinationRef(destination=second)),
    }))

    view = client.get(f"/api/projects/{project}").json()
    assert [d["destination_id"] for d in view["destinations"]] == [first, second]
    assert [d["extra"] for d in view["destinations"]] == [False, True]
    assert view["destination"]["destination_id"] == first
    assert view["destination_conflict"]["count"] == 2
    assert "Keep one" in view["destination_conflict"]["detail"]

    refused = client.post(f"/api/projects/{project}/destinations",
                          json={"destination_id": third})
    assert refused.status_code == 400

    resolved = client.delete(f"/api/projects/{project}/destinations/{second}").json()
    assert resolved["destination_conflict"] is None
    assert resolved["destination"]["destination_id"] == first


def test_the_model_refuses_a_second_but_loads_two():
    two = Project(id="p", name="P", destinations=(
        DestinationRef(destination="a"), DestinationRef(destination="b")))
    assert two.destination == "a"
    assert [d.destination for d in two.extra_destinations] == ["b"]
    with pytest.raises(ValueError, match="one destination"):
        Project(id="p", name="P", destinations=(DestinationRef(destination="a"),)) \
            .with_destination("b")


# ---------------------------------------------------------------------------
# At most one source
# ---------------------------------------------------------------------------


def test_a_project_reads_from_one_connection_and_the_slot_is_replaced(
    client: TestClient, project: str, root: Path
):
    first = connection(client, "Lake A")
    second = connection(client, "Lake B")

    assert client.get(f"/api/projects/{project}").json()["source"] is None
    view = client.put(f"/api/projects/{project}/source", json={"connection_id": first}).json()
    assert view["source"]["connection_id"] == first
    assert view["source"]["state"] == "available"

    view = client.put(f"/api/projects/{project}/source", json={"connection_id": second}).json()
    assert view["source"]["connection_id"] == second

    stored = projects_mod.load_project(Records.local(root), project)
    assert stored.source == second
    exported = projects_mod.dump_project(stored)
    assert f"source: {second}" in exported

    cleared = client.put(f"/api/projects/{project}/source", json={"connection_id": None}).json()
    assert cleared["source"] is None


def test_only_a_connection_that_reads_can_be_a_source(client: TestClient, project: str):
    writer = connection(client, "Warehouse", "destination")
    refused = client.put(f"/api/projects/{project}/source", json={"connection_id": writer})
    assert refused.status_code == 400
    assert "reads from a source" in refused.json()["error"]

    caller = client.post("/api/connections", json={
        "name": "Demo Key", "direction": "api", "type": "api",
        "config": {"api": "demo", "auth": "none"}}).json()["id"]
    refused = client.put(f"/api/projects/{project}/source", json={"connection_id": caller})
    assert refused.status_code == 400

    missing = client.put(f"/api/projects/{project}/source", json={"connection_id": "nope"})
    assert missing.status_code == 400


def test_a_source_that_vanishes_is_a_state_not_a_repair(client: TestClient, project: str):
    lake = connection(client, "Lake A")
    client.put(f"/api/projects/{project}/source", json={"connection_id": lake})
    client.delete(f"/api/connections/{lake}")

    view = client.get(f"/api/projects/{project}").json()
    assert view["source"]["connection_id"] == lake
    assert view["source"]["state"] == "missing"
    assert "keeps the reference" in view["source"]["detail"]


# ---------------------------------------------------------------------------
# The table
# ---------------------------------------------------------------------------


def test_the_migration_adds_the_source_columns(root: Path):
    url = f"sqlite:///{(root / 'cardinality.sqlite3').resolve()}"
    upgrade(url, "head")
    engine = engine_for(url=url)
    columns = {c["name"] for c in inspect(engine).get_columns("project")}
    engine.dispose()
    assert {"source_connection_key", "source_connection_id"} <= columns
