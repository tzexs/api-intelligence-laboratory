"""Proposal 0013, step 1 of 0010: a connection and a dataset are rows.

What the flip has to keep true, each pinned because the file model had it and
losing it would be noticed late:

**Nothing is written to disk.** A connection made through the interface is a
row and no ``connections/`` directory appears.

**Who did it is recorded**, in the same transaction, when somebody is signed
in -- the one thing the file never had.

**A deleted connection takes its datasets with it** -- the owner's decision,
enforced by ``ON DELETE CASCADE`` rather than by the service remembering to.

**Adoption is once.** The files a workspace had are taken in on first use,
and never read again: a file removed afterwards removes nothing, and a row
deleted in the interface is not resurrected by the file it came from.

**The migration fills what it adds.** A database the mirror wrote before this
revision comes out of ``bench db upgrade`` with every dataset knowing its
workspace and its connection's key.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
import yaml
from fastapi.testclient import TestClient
from sqlalchemy import inspect, select, text

from lab.connections import Connection
from lab.connections import registry as connections_mod
from lab.datasets import Dataset
from lab.datasets import registry as datasets_mod
from lab.db.engine import engine_for, session_scope
from lab.db.migrate import upgrade
from lab.db.models import ChangeEvent, SourceDataset
from lab.db.models import Connection as ConnectionRow
from lab.db.records import Records
from lab.workbench.app import create_app

SNOWFLAKE_CONFIG = {"account": "ab12345.eu-west-1", "user": "READER",
                    "warehouse": "COMPUTE_WH", "database": "RAW", "schema": "PUBLIC"}
QUERY = "SELECT C_CUSTKEY FROM CUSTOMER"


@pytest.fixture
def client(root: Path) -> TestClient:
    return TestClient(create_app(root))


def _connection_payload(name: str = "Analytics") -> dict:
    return {"name": name, "type": "snowflake", "config": dict(SNOWFLAKE_CONFIG),
            "secret_ref": "env:SNOWFLAKE_PASSWORD"}


def _sign_up_and_in(client: TestClient, address: str = "ada@example.com") -> None:
    body = client.post("/api/auth/signup", json={
        "email": address, "password": "a-long-enough-password",
        "confirmation": "a-long-enough-password",
    }).json()
    client.get(f"/api/auth/confirm?token={body['confirm_url'].split('token=')[1]}")
    assert client.post("/api/auth/login", json={
        "user": address, "password": "a-long-enough-password",
    }).status_code == 200


# ---------------------------------------------------------------------------
# Rows, not files
# ---------------------------------------------------------------------------


def test_a_connection_made_in_the_interface_is_a_row_and_no_file(
    client: TestClient, root: Path
):
    created = client.post("/api/connections", json=_connection_payload()).json()
    assert created["id"] == "analytics"

    assert not (root / "connections").exists()
    with session_scope(engine_for(root)) as session:
        row = session.execute(
            select(ConnectionRow).filter_by(connection_key="analytics")
        ).scalar_one()
        assert row.config == SNOWFLAKE_CONFIG
        assert row.secret_ref == "env:SNOWFLAKE_PASSWORD"
        assert row.description is None
        assert row.updated_at is not None


def test_a_signed_in_person_is_recorded_as_the_author(client: TestClient, root: Path):
    """Attribution over an editable file was a fiction (0010 §1). Over a row it is not."""
    _sign_up_and_in(client)
    created = client.post("/api/connections", json=_connection_payload()).json()
    client.put(f"/api/connections/{created['id']}", json={
        **_connection_payload(), "description": "the warehouse we read from",
    })

    with session_scope(engine_for(root)) as session:
        row = session.execute(
            select(ConnectionRow).filter_by(connection_key="analytics")
        ).scalar_one()
        assert row.created_by_id is not None
        assert row.updated_by_id == row.created_by_id

        events = session.execute(
            select(ChangeEvent).filter_by(object_type="connection").order_by(ChangeEvent.id)
        ).scalars().all()
        assert [e.action for e in events] == ["created", "updated"]
        assert all(e.actor_user_id == row.created_by_id for e in events)
        assert events[-1].object_key == "analytics"


def test_the_local_operator_is_recorded_as_nobody(client: TestClient, root: Path):
    """No account, no author — and said as NULL rather than invented."""
    client.post("/api/connections", json=_connection_payload())
    with session_scope(engine_for(root)) as session:
        row = session.execute(select(ConnectionRow)).scalar_one()
        assert row.created_by_id is None
        event = session.execute(select(ChangeEvent)).scalar_one()
        assert event.actor_user_id is None
        assert event.actor_key is None


# ---------------------------------------------------------------------------
# A dataset is a query on a connection
# ---------------------------------------------------------------------------


def test_a_dataset_goes_with_its_connection(root: Path):
    records = Records.local(root)
    connections_mod.create_connection(records, Connection(
        id="pending", name="Analytics", config=dict(SNOWFLAKE_CONFIG)))
    datasets_mod.create_dataset(records, Dataset(
        id="pending", name="Customers", connection_id="analytics", sql=QUERY))
    assert [d.id for d in datasets_mod.datasets_on_connection(records, "analytics")] == [
        "customers"
    ]

    connections_mod.delete_connection(records, "analytics")

    with pytest.raises(datasets_mod.DatasetError, match="no dataset"):
        datasets_mod.load_dataset(records, "customers")
    with session_scope(records.engine, records.workspace_id) as session:
        assert session.execute(select(SourceDataset)).scalar_one_or_none() is None
    assert datasets_mod.datasets_on_connection(records, "analytics") == ()


def test_a_dataset_cannot_name_a_connection_that_is_not_there(root: Path):
    """Refused at write time: a query with nothing to run on is a note."""
    records = Records.local(root)
    with pytest.raises(datasets_mod.DatasetError, match="no connection 'nope'"):
        datasets_mod.create_dataset(records, Dataset(
            id="pending", name="Customers", connection_id="nope", sql=QUERY))


# ---------------------------------------------------------------------------
# Adoption is once
# ---------------------------------------------------------------------------


def _write_files(root: Path) -> None:
    (root / "connections").mkdir()
    (root / "connections" / "analytics.yaml").write_text(yaml.safe_dump({
        "id": "analytics", "name": "Analytics", "direction": "source",
        "type": "snowflake", "config": dict(SNOWFLAKE_CONFIG),
        "secret_ref": "env:SNOWFLAKE_PASSWORD", "description": "from a file",
        "created_at": "2026-01-01T00:00:00+00:00",
        "updated_at": "2026-01-01T00:00:00+00:00",
    }), encoding="utf-8")
    (root / "datasets").mkdir()
    (root / "datasets" / "customers.yaml").write_text(yaml.safe_dump({
        "id": "customers", "name": "Customers", "connection_id": "analytics",
        "sql": QUERY,
        "created_at": "2026-01-01T00:00:00+00:00",
        "updated_at": "2026-01-01T00:00:00+00:00",
    }), encoding="utf-8")


def test_the_files_a_workspace_had_are_adopted_on_first_use(root: Path):
    _write_files(root)
    client = TestClient(create_app(root))

    listing = client.get("/api/connections").json()
    assert [c["id"] for c in listing["connections"]] == ["analytics"]
    assert listing["connections"][0]["description"] == "from a file"
    assert listing["connections"][0]["dataset_ids"] == ["customers"]
    assert client.get("/api/datasets/customers").json()["connection"]["state"] == "ok"


def test_a_file_is_never_read_again_after_adoption(root: Path):
    """Once. Removing the file removes nothing; deleting the row is final."""
    _write_files(root)
    client = TestClient(create_app(root))
    assert client.get("/api/connections/analytics").status_code == 200

    (root / "connections" / "analytics.yaml").unlink()
    (root / "datasets" / "customers.yaml").unlink()
    assert client.get("/api/connections/analytics").status_code == 200
    assert client.get("/api/datasets/customers").status_code == 200

    # And the other direction: a row deleted in the interface stays deleted
    # even though a file with its name is back on disk and a new process
    # opens the workspace.
    client.delete("/api/datasets/customers")
    client.delete("/api/connections/analytics")
    (root / "connections").rmdir()
    (root / "datasets").rmdir()
    _write_files(root)
    reopened = TestClient(create_app(root))
    assert reopened.get("/api/connections").json()["connections"] == []
    assert reopened.get("/api/datasets").json()["datasets"] == []


# ---------------------------------------------------------------------------
# The migration fills what it adds
# ---------------------------------------------------------------------------


def test_the_revision_fills_the_new_dataset_columns_from_the_connection(root: Path):
    """A mirror's rows become a record's rows without anybody re-syncing."""
    url = f"sqlite:///{(root / 'before.sqlite3').resolve()}"
    upgrade(url, "4d312f65b5bf")

    engine = engine_for(url=url)
    with engine.begin() as connection:
        connection.execute(text(
            "INSERT INTO organisation (id, name, slug, created_at) "
            "VALUES (1, 'Acme', 'acme', '2026-01-01 00:00:00')"
        ))
        connection.execute(text(
            "INSERT INTO workspace (id, organisation_id, name, slug, created_at) "
            "VALUES (7, 1, 'Lab', 'acme-lab', '2026-01-01 00:00:00')"
        ))
        connection.execute(text(
            "INSERT INTO connection (id, workspace_id, connection_key, name, direction, "
            "type, config, secret_ref, created_at) VALUES (3, 7, 'analytics', 'Analytics', "
            "'source', 'snowflake', '{}', 'env:PW', '2026-01-01 00:00:00')"
        ))
        connection.execute(text(
            "INSERT INTO dataset (id, connection_id, dataset_key, name, sql, created_at) "
            "VALUES (5, 3, 'customers', 'Customers', 'SELECT 1', '2026-01-01 00:00:00')"
        ))
    engine.dispose()

    upgrade(url, "head")

    engine = engine_for(url=url)
    with engine.connect() as connection:
        row = connection.execute(text(
            "SELECT workspace_id, connection_id, updated_at FROM dataset WHERE id = 5"
        )).one()
        assert tuple(row)[:2] == (7, 3)
        assert row.updated_at is not None
        assert connection.execute(text(
            "SELECT updated_at FROM connection WHERE id = 3"
        )).scalar_one() is not None

        # The cascade survived the table rebuild SQLite does in batch mode.
        connection.execute(text("PRAGMA foreign_keys=ON"))
        connection.execute(text("DELETE FROM connection WHERE id = 3"))
        assert connection.execute(text(
            "SELECT count(*) FROM dataset WHERE id = 5"
        )).scalar_one() == 0
    engine.dispose()


def test_the_step_two_revision_fills_a_profile_from_what_it_references(root: Path):
    """A mirrored profile knows its reference and its API by id only; the
    record needs them as strings, and the revision reads them back."""
    url = f"sqlite:///{(root / 'before2.sqlite3').resolve()}"
    upgrade(url, "b7d2e4f8a1c3")

    engine = engine_for(url=url)
    with engine.begin() as connection:
        connection.execute(text(
            "INSERT INTO organisation (id, name, slug, created_at) "
            "VALUES (1, 'Acme', 'acme', '2026-01-01 00:00:00')"
        ))
        connection.execute(text(
            "INSERT INTO workspace (id, organisation_id, name, slug, created_at) "
            "VALUES (7, 1, 'Lab', 'acme-lab', '2026-01-01 00:00:00')"
        ))
        connection.execute(text(
            "INSERT INTO secret_ref (id, workspace_id, reference, provider, name, "
            "created_at) VALUES (2, 7, 'env:OCM_API_KEY', 'env', 'OCM key', "
            "'2026-01-01 00:00:00')"
        ))
        connection.execute(text(
            "INSERT INTO api (id, workspace_id, api_key, name, base_url, auth_mode, "
            "auth_required, library_state, created_at, updated_at) VALUES "
            "(4, 7, 'ocm', 'OCM', 'https://ocm.invalid', 'none', 0, 'personal', "
            "'2026-01-01 00:00:00', '2026-01-01 00:00:00')"
        ))
        connection.execute(text(
            "INSERT INTO auth_profile (id, workspace_id, profile_key, name, type, "
            "category, bound_api_id, secret_ref_id, created_at) VALUES "
            "(9, 7, 'ocm-production', 'OCM production', 'api_key_header', 'source', "
            "4, 2, '2026-01-01 00:00:00')"
        ))
        # And one that answers no API and nothing names: it has no connection
        # to become, and stage 5 writes it to the change log instead.
        connection.execute(text(
            "INSERT INTO auth_profile (id, workspace_id, profile_key, name, type, "
            "category, bound_api_id, secret_ref_id, created_at) VALUES "
            "(10, 7, 'idle-key', 'Idle key', 'bearer', 'both', "
            "NULL, 2, '2026-01-01 00:00:00')"
        ))
    engine.dispose()

    upgrade(url, "c4e8b1d7a9f2")

    engine = engine_for(url=url)
    with engine.connect() as connection:
        row = connection.execute(text(
            "SELECT secret_ref, bound_api_key, scheme, updated_at "
            "FROM auth_profile WHERE id = 9"
        )).one()
        assert tuple(row)[:3] == ("env:OCM_API_KEY", "ocm", "Bearer")
        assert row.updated_at is not None
        # A reference the mirror wrote is not a declaration until somebody
        # declares it: the new column is NULL, the row is merely seen.
        assert connection.execute(text(
            "SELECT secret_key FROM secret_ref WHERE id = 2"
        )).scalar_one() is None
    engine.dispose()

    # And to head: Proposal 0018 stage 5 turns the profile, bound to `ocm`,
    # into an api connection for `ocm`, and the table goes.
    upgrade(url, "head")
    engine = engine_for(url=url)
    with engine.connect() as connection:
        made = connection.execute(text(
            "SELECT connection_key, direction, type, config, secret_ref "
            "FROM connection WHERE workspace_id = 7"
        )).one()  # one: the idle profile became no connection
        assert (made.connection_key, made.direction, made.type) == ("ocm-production-ocm", "api", "api")
        config = made.config if isinstance(made.config, dict) else json.loads(made.config)
        assert config == {"api": "ocm", "auth": "api_key_header"}
        assert made.secret_ref == "env:OCM_API_KEY"
        assert "auth_profile" not in inspect(engine).get_table_names()
        # The idle one is on the record, field by field, reference kept as one.
        event = connection.execute(text(
            "SELECT id, action FROM change_event WHERE object_type = 'auth_profile' "
            "AND object_key = 'idle-key'"
        )).one()
        assert event.action == "deleted"
        rows = connection.execute(text(
            "SELECT field, from_value, from_hash FROM change_field WHERE event_id = :id"
        ), {"id": event.id}).all()
        fields = {r.field: r for r in rows}
        # Classified as the audit trail classifies: the reference and the
        # enum-shaped values as themselves, free text as a digest only.
        assert fields["secret_ref"].from_value == "env:OCM_API_KEY"
        assert fields["type"].from_value == "bearer"
        assert fields["id"].from_value == "idle-key"
        assert fields["name"].from_value is None and fields["name"].from_hash is not None
    engine.dispose()


def test_the_0018_revision_keeps_a_destination_profile_as_a_profile(root: Path):
    """The side goes; the row stays, and nothing about it changes but the word.

    A profile that said ``destination`` was never read by the destination
    side, which names its own reference. After the drop it is a profile like
    every other, with the type and the reference it always had.
    """
    from sqlalchemy import inspect

    url = f"sqlite:///{(root / 'before0018.sqlite3').resolve()}"
    upgrade(url, "b8d4f0a2c6e1")

    engine = engine_for(url=url)
    with engine.begin() as connection:
        connection.execute(text(
            "INSERT INTO organisation (id, name, slug, created_at) "
            "VALUES (1, 'Acme', 'acme', '2026-01-01 00:00:00')"
        ))
        connection.execute(text(
            "INSERT INTO workspace (id, organisation_id, name, slug, created_at) "
            "VALUES (7, 1, 'Lab', 'acme-lab', '2026-01-01 00:00:00')"
        ))
        connection.execute(text(
            "INSERT INTO auth_profile (id, workspace_id, profile_key, name, type, "
            "category, scheme, secret_ref, created_at, updated_at) VALUES "
            "(9, 7, 'wh-login', 'WH Login', 'basic', 'destination', 'Bearer', "
            "'env:WH_PASSWORD', '2026-01-01 00:00:00', '2026-01-01 00:00:00')"
        ))
    engine.dispose()

    upgrade(url, "dac41eeeb270")

    engine = engine_for(url=url)
    columns = {c["name"] for c in inspect(engine).get_columns("auth_profile")}
    assert "category" not in columns
    with engine.connect() as connection:
        row = connection.execute(text(
            "SELECT profile_key, type, secret_ref FROM auth_profile WHERE id = 9"
        )).one()
        assert tuple(row) == ("wh-login", "basic", "env:WH_PASSWORD")
    engine.dispose()


# ---------------------------------------------------------------------------
# Step 3: a project, its saved requests and its plans
# ---------------------------------------------------------------------------


def _project_files(root: Path) -> None:
    """One project tree as a workspace had it before the flip."""
    from lab.projects import registry as projects_mod
    from lab.projects.model import IngestionPlan, Project, SavedRequest

    base = root / "projects" / "rent-roll"
    (base / "requests").mkdir(parents=True)
    (base / "plans").mkdir(parents=True)
    (base / "project.yaml").write_text(projects_mod.dump_project(Project(
        id="rent-roll", name="Rent roll", notes="kept from the file",
    ).with_member("demo").with_destination("analytics")), encoding="utf-8")
    (base / "requests" / "things.yaml").write_text(projects_mod.dump_request(
        SavedRequest(id="things", name="Things", api_id="demo",
                     endpoint_id="get__things", parameters={"page": 2}),
    ), encoding="utf-8")
    (base / "plans" / "nightly.yaml").write_text(projects_mod.dump_plan(IngestionPlan(
        id="nightly", name="Nightly", saved_request_id="things",
        destination_id="analytics", record_path="$.data",
    )), encoding="utf-8")


def test_a_project_tree_is_adopted_once_and_the_files_stop_mattering(root: Path):
    from lab.projects import registry as projects_mod

    _project_files(root)
    records = Records.local(root)
    report = projects_mod.adopt_files(records, root)
    assert (report.adopted, report.errors) == (1, ())

    project = projects_mod.load_project(records, "rent-roll")
    assert project.notes == "kept from the file"
    assert [m.api for m in project.members] == ["demo"]
    assert [d.destination for d in project.destinations] == ["analytics"]
    assert projects_mod.load_request(records, "rent-roll", "things").parameters == {"page": 2}
    assert projects_mod.load_plan(records, "rent-roll", "nightly").record_path == "$.data"

    # Once. The files are never read again, in either direction.
    import shutil

    shutil.rmtree(root / "projects")
    assert projects_mod.adopt_files(records, root).adopted == 0
    assert projects_mod.project_ids(records) == ["rent-roll"]


def test_deleting_a_project_takes_its_requests_and_plans(root: Path):
    from sqlalchemy import func, select

    from lab.db.models import Plan, ProjectApi, ProjectDestination
    from lab.db.models import SavedRequest as RequestRow
    from lab.projects import registry as projects_mod

    _project_files(root)
    records = Records.local(root)
    projects_mod.adopt_files(records, root)
    projects_mod.delete_project(records, "rent-roll")

    with records.session() as session:
        for model in (RequestRow, Plan, ProjectApi, ProjectDestination):
            assert session.execute(
                select(func.count()).select_from(model)).scalar_one() == 0


def test_a_plan_cannot_name_a_saved_request_that_is_not_there(root: Path):
    from lab.projects import registry as projects_mod
    from lab.projects.model import IngestionPlan

    records = Records.local(root)
    projects_mod.create_project(records, "Rent roll")
    with pytest.raises(projects_mod.ProjectError, match="no saved request"):
        projects_mod.create_plan(records, "rent-roll", IngestionPlan(
            id="pending", name="Nightly", saved_request_id="nope"))


def test_a_project_write_is_attributed_to_whoever_signed_in(
    client: TestClient, root: Path
):
    from sqlalchemy import select

    from lab.db.models import ChangeEvent
    from lab.db.models import Project as ProjectRow

    _sign_up_and_in(client)
    client.post("/api/projects", json={"name": "Rent roll"})
    client.put("/api/projects/rent-roll/status", json={"status": "paused"})

    with session_scope(engine_for(root)) as session:
        row = session.execute(
            select(ProjectRow).filter_by(project_key="rent-roll")).scalar_one()
        assert row.created_by_id is not None
        events = session.execute(
            select(ChangeEvent).filter_by(object_type="project").order_by(ChangeEvent.id)
        ).scalars().all()
        assert [e.action for e in events] == ["created", "updated"]
        assert all(e.actor_user_id == row.created_by_id for e in events)


def test_the_step_three_revision_fills_a_plan_from_what_it_references(root: Path):
    """A mirrored plan knows its source by id only; the record needs the key."""
    url = f"sqlite:///{(root / 'before3.sqlite3').resolve()}"
    upgrade(url, "c4e8b1d7a9f2")

    engine = engine_for(url=url)
    with engine.begin() as connection:
        connection.execute(text(
            "INSERT INTO organisation (id, name, slug, created_at) "
            "VALUES (1, 'Acme', 'acme', '2026-01-01 00:00:00')"
        ))
        connection.execute(text(
            "INSERT INTO workspace (id, organisation_id, name, slug, created_at) "
            "VALUES (7, 1, 'Lab', 'acme-lab', '2026-01-01 00:00:00')"
        ))
        connection.execute(text(
            "INSERT INTO project (id, workspace_id, project_key, name, status, "
            "created_at, updated_at) VALUES (2, 7, 'rent-roll', 'Rent roll', 'active', "
            "'2026-01-01 00:00:00', '2026-01-01 00:00:00')"
        ))
        connection.execute(text(
            "INSERT INTO saved_request (id, project_id, request_key, name, api_key, "
            "endpoint_key, created_at, updated_at) VALUES (3, 2, 'things', 'Things', "
            "'demo', 'get__things', '2026-01-01 00:00:00', '2026-01-01 00:00:00')"
        ))
        connection.execute(text(
            "INSERT INTO plan (id, project_id, plan_key, name, saved_request_id, "
            "record_path, created_at) VALUES (4, 2, 'nightly', 'Nightly', 3, '$.data', "
            "'2026-01-01 00:00:00')"
        ))
    engine.dispose()

    upgrade(url, "head")

    engine = engine_for(url=url)
    with engine.connect() as connection:
        row = connection.execute(text(
            "SELECT saved_request_key, destination_key, updated_at FROM plan WHERE id = 4"
        )).one()
        assert (row.saved_request_key, row.destination_key) == ("things", None)
        assert row.updated_at is not None
        assert connection.execute(text(
            "SELECT experiments FROM saved_request WHERE id = 3"
        )).scalar_one() == '["basic"]'
    engine.dispose()
