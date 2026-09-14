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
# Step 3: a project and its syncs
# ---------------------------------------------------------------------------


STAMP_TEXT = "2026-01-01T00:00:00+00:00"


def _project_files(root: Path) -> None:
    """One project tree as a workspace had it before Proposal 0019.

    Written by hand in the shape an export had then -- a ``requests/`` file
    for the call and a ``plans/`` file for where it lands -- because nothing
    writes that shape any more, and adoption still has to read it.
    """
    from lab.projects import registry as projects_mod
    from lab.projects.model import Project

    base = root / "projects" / "rent-roll"
    (base / "requests").mkdir(parents=True)
    (base / "plans").mkdir(parents=True)
    (base / "project.yaml").write_text(projects_mod.dump_project(Project(
        id="rent-roll", name="Rent roll", notes="kept from the file",
    ).with_member("demo").with_destination("analytics")), encoding="utf-8")
    (base / "requests" / "things.yaml").write_text(yaml.safe_dump({
        "id": "things", "name": "Things", "api_id": "demo",
        "endpoint_id": "get__things", "parameters": {"page": 2},
        "created_at": STAMP_TEXT, "updated_at": STAMP_TEXT,
    }), encoding="utf-8")
    (base / "plans" / "nightly.yaml").write_text(yaml.safe_dump({
        "id": "nightly", "name": "Nightly", "saved_request_id": "things",
        "destination_id": "analytics", "record_path": "$.data",
        "created_at": STAMP_TEXT, "updated_at": STAMP_TEXT,
    }), encoding="utf-8")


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
    # The plan took its request's call, under the plan's own key, and the
    # request it named did not also become a draft: one act, one sync.
    (sync,) = projects_mod.load_syncs(records, "rent-roll").syncs
    assert sync.id == "nightly"
    assert sync.parameters == {"page": 2}
    assert (sync.destination_id, sync.record_path) == ("analytics", "$.data")

    # Once. The files are never read again, in either direction.
    import shutil

    shutil.rmtree(root / "projects")
    assert projects_mod.adopt_files(records, root).adopted == 0
    assert projects_mod.project_ids(records) == ["rent-roll"]


def test_a_request_no_plan_named_is_adopted_as_a_draft_sync(root: Path):
    """Proposal 0019 §7.2: the call survives under its own key, with nowhere to land yet."""
    from lab.projects import registry as projects_mod

    _project_files(root)
    (root / "projects" / "rent-roll" / "requests" / "others.yaml").write_text(yaml.safe_dump({
        "id": "others", "name": "Others", "api_id": "demo", "endpoint_id": "get__others",
        "created_at": STAMP_TEXT, "updated_at": STAMP_TEXT,
    }), encoding="utf-8")
    records = Records.local(root)
    assert projects_mod.adopt_files(records, root).errors == ()

    draft = projects_mod.load_sync(records, "rent-roll", "others")
    assert draft.endpoint_id == "get__others"
    assert draft.lands is False
    assert {s.id for s in projects_mod.load_syncs(records, "rent-roll").syncs} == {
        "nightly", "others"}


def test_a_plan_whose_request_is_gone_is_named_at_adoption_not_invented(root: Path):
    """A sync IS the call, so a landing with no call is not a sync.

    The only place that gap can still appear is a tree written before 0019,
    and there it is reported -- file named, request named -- rather than
    filled in with a call nobody chose. The rest of the project arrives.
    """
    from lab.projects import registry as projects_mod

    _project_files(root)
    (root / "projects" / "rent-roll" / "plans" / "ghost.yaml").write_text(yaml.safe_dump({
        "id": "ghost", "name": "Ghost", "saved_request_id": "gone",
        "destination_id": "analytics", "record_path": "$.data",
        "created_at": STAMP_TEXT, "updated_at": STAMP_TEXT,
    }), encoding="utf-8")
    records = Records.local(root)
    report = projects_mod.adopt_files(records, root)

    assert report.adopted == 1
    (error,) = report.errors
    assert "plans/ghost.yaml" in error and "'gone'" in error
    assert [s.id for s in projects_mod.load_syncs(records, "rent-roll").syncs] == ["nightly"]


def test_deleting_a_project_takes_its_syncs(root: Path):
    from sqlalchemy import func, select

    from lab.db.models import ProjectApi, ProjectDestination
    from lab.db.models import Sync as SyncRow
    from lab.projects import registry as projects_mod

    _project_files(root)
    records = Records.local(root)
    projects_mod.adopt_files(records, root)
    projects_mod.delete_project(records, "rent-roll")

    with records.session() as session:
        for model in (SyncRow, ProjectApi, ProjectDestination):
            assert session.execute(
                select(func.count()).select_from(model)).scalar_one() == 0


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
    """A mirrored plan knows its source by id only; the record needs the key.

    And at head the plan is a sync that carries the call itself (Proposal
    0019): the key the step-three revision filled is what the 0019 revision
    joins on, so a plan mirrored before either comes out as one whole sync.
    """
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
            "SELECT sync_key, api_key, endpoint_key, destination_key, record_path, "
            "experiments, updated_at FROM sync WHERE id = 4"
        )).one()
        assert (row.sync_key, row.api_key, row.endpoint_key) == (
            "nightly", "demo", "get__things")
        assert (row.destination_key, row.record_path) == (None, "$.data")
        assert row.updated_at is not None
        # Step three filled `experiments` on the request; 0019 moved it here.
        assert row.experiments == '["basic"]'
        # One sync: the request the plan named did not also become a draft.
        assert connection.execute(text("SELECT count(*) FROM sync")).scalar_one() == 1
    assert "saved_request" not in inspect(engine).get_table_names()
    engine.dispose()


# ---------------------------------------------------------------------------
# Proposal 0019 stage 1: the saved request folds into the sync
# ---------------------------------------------------------------------------


def _typed_tables():
    """The columns the 0019 test writes and reads, typed so timestamps and JSON
    go through SQLAlchemy rather than as text. Lightweight ``sa.table`` objects
    rather than the models: the models describe head, and this writes the
    shape before it."""
    import sqlalchemy as sa

    id_ = sa.Integer
    stamp = sa.DateTime(timezone=True)
    return {
        "organisation": sa.table(
            "organisation", sa.column("id", id_), sa.column("name", sa.Text),
            sa.column("slug", sa.String), sa.column("created_at", stamp),
        ),
        "workspace": sa.table(
            "workspace", sa.column("id", id_), sa.column("organisation_id", id_),
            sa.column("name", sa.Text), sa.column("slug", sa.String),
            sa.column("created_at", stamp),
        ),
        "project": sa.table(
            "project", sa.column("id", id_), sa.column("workspace_id", id_),
            sa.column("project_key", sa.String), sa.column("name", sa.Text),
            sa.column("status", sa.String), sa.column("created_at", stamp),
            sa.column("updated_at", stamp),
        ),
        "connection": sa.table(
            "connection", sa.column("id", id_), sa.column("workspace_id", id_),
            sa.column("connection_key", sa.String), sa.column("name", sa.Text),
            sa.column("direction", sa.String), sa.column("type", sa.String),
            sa.column("config", sa.JSON), sa.column("created_at", stamp),
            sa.column("updated_at", stamp),
        ),
        "saved_request": sa.table(
            "saved_request", sa.column("id", id_), sa.column("project_id", id_),
            sa.column("request_key", sa.String), sa.column("name", sa.Text),
            sa.column("api_key", sa.String), sa.column("endpoint_key", sa.String),
            sa.column("connection_key", sa.String), sa.column("connection_id", id_),
            sa.column("parameters", sa.JSON), sa.column("experiments", sa.JSON),
            sa.column("created_at", stamp), sa.column("updated_at", stamp),
        ),
        "plan": sa.table(
            "plan", sa.column("id", id_), sa.column("project_id", id_),
            sa.column("plan_key", sa.String), sa.column("name", sa.Text),
            sa.column("saved_request_id", id_), sa.column("saved_request_key", sa.String),
            sa.column("destination_key", sa.String), sa.column("destination_id", id_),
            sa.column("record_path", sa.Text), sa.column("destination_table", sa.Text),
            sa.column("created_at", stamp), sa.column("updated_at", stamp),
        ),
        "sync": sa.table(
            "sync", sa.column("id", id_), sa.column("project_id", id_),
            sa.column("sync_key", sa.String), sa.column("name", sa.Text),
            sa.column("api_key", sa.String), sa.column("endpoint_key", sa.String),
            sa.column("connection_key", sa.String), sa.column("connection_id", id_),
            sa.column("parameters", sa.JSON), sa.column("experiments", sa.JSON),
            sa.column("destination_key", sa.String), sa.column("destination_id", id_),
            sa.column("record_path", sa.Text), sa.column("destination_table", sa.Text),
            sa.column("created_at", stamp), sa.column("updated_at", stamp),
        ),
        "ingestion_plan": sa.table(
            "ingestion_plan", sa.column("id", id_), sa.column("project_id", id_),
            sa.column("plan_key", sa.String), sa.column("name", sa.Text),
            sa.column("created_at", stamp), sa.column("updated_at", stamp),
        ),
        "ingestion_step": sa.table(
            "ingestion_step", sa.column("id", id_), sa.column("plan_id", id_),
            sa.column("step_key", sa.String), sa.column("position", sa.Integer),
            sa.column("kind", sa.String), sa.column("runs_key", sa.String),
            sa.column("saved_request_id", id_), sa.column("sync_id", id_),
        ),
        "run": sa.table(
            "run", sa.column("id", id_), sa.column("workspace_id", id_),
            sa.column("api_key", sa.String), sa.column("run_key", sa.String),
            sa.column("dry_run", sa.Boolean), sa.column("request_count", sa.Integer),
            sa.column("status", sa.String), sa.column("trigger", sa.String),
            sa.column("plan_key", sa.String), sa.column("saved_request_key", sa.String),
            sa.column("sync_key", sa.String),
        ),
    }


def _before_0019(url: str) -> None:
    """Every shape a workspace's rows could be in the day before 0019.

    Project 2 holds, on the request side, ``things`` (one plan), ``orphan``
    (no plan), ``shared`` (two plans) and ``nightly`` (no plan, and its key is
    already a plan's); on the plan side ``nightly``, ``alpha-load`` and
    ``beta-load`` over the two requests, and ``ghost`` over a request that is
    gone. One task step names ``shared``, another ``orphan``. Three runs: one
    from a plan, one from a request only, one from neither.
    """
    from datetime import UTC, datetime

    tables = _typed_tables()
    at = datetime(2026, 1, 1, tzinfo=UTC)
    engine = engine_for(url=url)
    with engine.begin() as connection:
        connection.execute(tables["organisation"].insert().values(
            id=1, name="Acme", slug="acme", created_at=at))
        connection.execute(tables["workspace"].insert().values(
            id=7, organisation_id=1, name="Lab", slug="acme-lab", created_at=at))
        connection.execute(tables["project"].insert().values(
            id=2, workspace_id=7, project_key="rent-roll", name="Rent roll",
            status="active", created_at=at, updated_at=at))
        connection.execute(tables["connection"].insert().values([
            {"id": 5, "workspace_id": 7, "connection_key": "demo-key", "name": "Demo key",
             "direction": "api", "type": "api", "config": {"api": "demo"},
             "created_at": at, "updated_at": at},
            {"id": 12, "workspace_id": 7, "connection_key": "warehouse", "name": "Warehouse",
             "direction": "destination", "type": "snowflake", "config": {"account": "a"},
             "created_at": at, "updated_at": at},
        ]))
        # One statement per row: the rows differ in which columns they carry,
        # and a multi-row VALUES needs every row to name the same columns.
        for row in [
            {"id": 3, "project_id": 2, "request_key": "things", "name": "Things",
             "api_key": "demo", "endpoint_key": "get__things",
             "connection_key": "demo-key", "connection_id": 5,
             "parameters": {"page": 2}, "experiments": ["basic"],
             "created_at": at, "updated_at": at},
            {"id": 6, "project_id": 2, "request_key": "orphan", "name": "Orphan",
             "api_key": "demo", "endpoint_key": "get__others",
             "created_at": at, "updated_at": at},
            {"id": 7, "project_id": 2, "request_key": "shared", "name": "Shared",
             "api_key": "demo", "endpoint_key": "get__others",
             "parameters": {"page": 3}, "created_at": at, "updated_at": at},
            {"id": 11, "project_id": 2, "request_key": "nightly", "name": "Nightly call",
             "api_key": "demo", "endpoint_key": "get__things",
             "created_at": at, "updated_at": at},
        ]:
            connection.execute(tables["saved_request"].insert().values(**row))
        connection.execute(tables["plan"].insert().values([
            {"id": 4, "project_id": 2, "plan_key": "nightly", "name": "Nightly",
             "saved_request_id": 3, "saved_request_key": "things",
             "destination_key": "warehouse", "destination_id": 12,
             "record_path": "$.data", "destination_table": "RAW.PUBLIC.THINGS",
             "created_at": at, "updated_at": at},
            {"id": 8, "project_id": 2, "plan_key": "alpha-load", "name": "Alpha load",
             "saved_request_id": 7, "saved_request_key": "shared",
             "destination_key": "warehouse", "destination_id": 12,
             "record_path": "$.a", "destination_table": "A",
             "created_at": at, "updated_at": at},
            {"id": 9, "project_id": 2, "plan_key": "beta-load", "name": "Beta load",
             "saved_request_id": 7, "saved_request_key": "shared",
             "destination_key": "warehouse", "destination_id": 12,
             "record_path": "$.b", "destination_table": "B",
             "created_at": at, "updated_at": at},
            {"id": 10, "project_id": 2, "plan_key": "ghost", "name": "Ghost",
             "saved_request_id": None, "saved_request_key": "gone",
             "destination_key": "warehouse", "destination_id": 12,
             "record_path": "$.x", "destination_table": "X",
             "created_at": at, "updated_at": at},
        ]))
        connection.execute(tables["ingestion_plan"].insert().values(
            id=20, project_id=2, plan_key="chain", name="Chain",
            created_at=at, updated_at=at))
        connection.execute(tables["ingestion_step"].insert().values([
            {"id": 21, "plan_id": 20, "step_key": "s", "position": 0, "kind": "request",
             "runs_key": "shared", "saved_request_id": 7},
            {"id": 22, "plan_id": 20, "step_key": "t", "position": 1, "kind": "request",
             "runs_key": "orphan", "saved_request_id": 6},
        ]))
        connection.execute(tables["run"].insert().values([
            {"id": 30, "workspace_id": 7, "api_key": "demo", "run_key": "run-a",
             "dry_run": False, "request_count": 1, "status": "succeeded",
             "trigger": "manual", "plan_key": "nightly", "saved_request_key": "things"},
            {"id": 31, "workspace_id": 7, "api_key": "demo", "run_key": "run-b",
             "dry_run": False, "request_count": 1, "status": "succeeded",
             "trigger": "manual", "plan_key": None, "saved_request_key": "orphan"},
            {"id": 32, "workspace_id": 7, "api_key": "demo", "run_key": "run-c",
             "dry_run": False, "request_count": 1, "status": "succeeded",
             "trigger": "manual", "plan_key": None, "saved_request_key": None},
        ]))
    engine.dispose()


def test_the_0019_revision_folds_the_saved_request_into_the_sync(root: Path):
    """One row for the call and its landing, and every shape a workspace's rows
    could have been in goes where Proposal 0019 §7 said it would.

    A plan takes its request's call under the plan's key; a request no plan
    named becomes a draft under its own key, suffixed only if that key is
    taken; a request two plans shared is copied into both, and a task step
    that named the request names the first of those syncs by key; a plan
    whose request was already gone is written to the change log and dropped;
    a run keeps one key for the sync it was from or for. Then the way back.
    """
    import sqlalchemy as sa

    from lab.db.migrate import downgrade

    url = f"sqlite:///{(root / 'before0019.sqlite3').resolve()}"
    upgrade(url, "02f30fd8f45b")
    _before_0019(url)

    # To this revision, not head: the stages after it rename the step table.
    upgrade(url, "1541d6ab67e4")

    tables = _typed_tables()
    sync_t, step_t, run_t = tables["sync"], tables["ingestion_step"], tables["run"]
    engine = engine_for(url=url)
    names = inspect(engine).get_table_names()
    assert "sync" in names and "saved_request" not in names and "plan" not in names
    with engine.connect() as connection:
        syncs = {
            row["sync_key"]: row
            for row in connection.execute(sa.select(sync_t)).mappings().all()
        }
        assert set(syncs) == {"nightly", "orphan", "alpha-load", "beta-load", "nightly-2"}

        # The plan's row, under the plan's key, now carrying the request's call.
        nightly = syncs["nightly"]
        assert nightly["id"] == 4
        assert (nightly["api_key"], nightly["endpoint_key"]) == ("demo", "get__things")
        assert nightly["parameters"] == {"page": 2}
        assert (nightly["connection_key"], nightly["connection_id"]) == ("demo-key", 5)
        assert (nightly["destination_key"], nightly["destination_id"]) == ("warehouse", 12)
        assert nightly["record_path"] == "$.data"

        # A request no plan named: a draft, under the request's key.
        orphan = syncs["orphan"]
        assert orphan["name"] == "Orphan" and orphan["endpoint_key"] == "get__others"
        assert orphan["destination_key"] is None and orphan["destination_id"] is None
        assert orphan["record_path"] is None and orphan["destination_table"] is None

        # A request whose own key a plan already had: the same draft, suffixed.
        assert syncs["nightly-2"]["name"] == "Nightly call"
        assert syncs["nightly-2"]["destination_key"] is None

        # A request two plans shared: each sync has its own copy of the call.
        for key in ("alpha-load", "beta-load"):
            assert syncs[key]["endpoint_key"] == "get__others"
            assert syncs[key]["parameters"] == {"page": 3}
        assert syncs["alpha-load"]["record_path"] == "$.a"
        assert syncs["beta-load"]["record_path"] == "$.b"

        # A step that named the request names the first of those syncs by key,
        # and one that named a request nobody planned names its draft.
        # Named columns: the typed table declares both `saved_request_id` and
        # `sync_id`, and at this point only one of them exists.
        steps = {
            row["id"]: row
            for row in connection.execute(sa.select(
                step_t.c.id, step_t.c.kind, step_t.c.runs_key, step_t.c.sync_id
            )).mappings().all()
        }
        assert (steps[21]["kind"], steps[21]["runs_key"], steps[21]["sync_id"]) == (
            "sync", "alpha-load", 8)
        assert (steps[22]["kind"], steps[22]["runs_key"], steps[22]["sync_id"]) == (
            "sync", "orphan", orphan["id"])

        # A plan whose request was gone had no call to make: on the record,
        # field by field, and not a row.
        event = connection.execute(text(
            "SELECT id, action, workspace_id FROM change_event "
            "WHERE object_type = 'sync' AND object_key = 'ghost'"
        )).one()
        assert (event.action, event.workspace_id) == ("deleted", 7)
        fields = {
            r.field: r for r in connection.execute(text(
                "SELECT field, from_value, from_hash FROM change_field WHERE event_id = :id"
            ), {"id": event.id}).all()
        }
        assert {"id", "name", "saved_request_id", "destination_id", "record_path",
                "destination_table"} <= set(fields)
        assert fields["id"].from_value == "ghost"
        assert fields["saved_request_id"].from_value == "gone"

        # One key on a run: the plan's when it had one, else the request's.
        runs = {
            row["id"]: row["sync_key"]
            for row in connection.execute(sa.select(run_t.c.id, run_t.c.sync_key)).mappings()
        }
        assert runs == {30: "nightly", 31: "orphan", 32: None}
    columns = {c["name"] for c in inspect(engine).get_columns("run")}
    assert "sync_key" in columns and not {"plan_key", "saved_request_key"} & columns
    columns = {c["name"] for c in inspect(engine).get_columns("ingestion_step")}
    assert "sync_id" in columns and "saved_request_id" not in columns
    engine.dispose()

    # And back: one request per sync, under the sync's key, and a plan
    # pointing at it -- so the day-before shape can be read again.
    downgrade(url, "02f30fd8f45b")

    request_t, plan_t = tables["saved_request"], tables["plan"]
    engine = engine_for(url=url)
    names = inspect(engine).get_table_names()
    assert {"saved_request", "plan"} <= set(names) and "sync" not in names
    with engine.connect() as connection:
        requests = {
            row["request_key"]: row
            for row in connection.execute(sa.select(request_t)).mappings().all()
        }
        plans = {
            row["plan_key"]: row
            for row in connection.execute(sa.select(plan_t)).mappings().all()
        }
        assert set(requests) == set(plans) == {
            "nightly", "orphan", "alpha-load", "beta-load", "nightly-2"}
        for key, plan in plans.items():
            assert plan["saved_request_key"] == key
            assert plan["saved_request_id"] == requests[key]["id"]
        assert requests["nightly"]["parameters"] == {"page": 2}
        assert requests["nightly"]["connection_key"] == "demo-key"
        assert plans["nightly"]["record_path"] == "$.data"

        step = connection.execute(
            sa.select(step_t.c.kind, step_t.c.runs_key, step_t.c.saved_request_id)
            .where(step_t.c.id == 21)).mappings().one()
        assert (step["kind"], step["runs_key"]) == ("request", "alpha-load")
        assert step["saved_request_id"] == requests["alpha-load"]["id"]

        run = connection.execute(
            sa.select(run_t.c.plan_key, run_t.c.saved_request_key).where(run_t.c.id == 30)
        ).one()
        assert tuple(run) == ("nightly", "nightly")
    engine.dispose()


# ---------------------------------------------------------------------------
# 0019 stage 2: a project calls an API through a connection it imported
# ---------------------------------------------------------------------------


def _stage_2_tables():
    """The columns the stage-2 test writes and reads, typed."""
    import sqlalchemy as sa

    id_ = sa.Integer
    stamp = sa.DateTime(timezone=True)
    base = _typed_tables()
    return {
        **base,
        "api": sa.table(
            "api", sa.column("id", id_), sa.column("workspace_id", id_),
            sa.column("api_key", sa.String), sa.column("origin", sa.String),
            sa.column("name", sa.Text), sa.column("base_url", sa.Text),
            sa.column("auth_mode", sa.String), sa.column("auth_required", sa.Boolean),
            sa.column("library_state", sa.String),
            sa.column("created_at", stamp), sa.column("updated_at", stamp),
        ),
        "project_api": sa.table(
            "project_api", sa.column("id", id_), sa.column("project_id", id_),
            sa.column("api_key", sa.String), sa.column("api_id", id_),
            sa.column("connection_key", sa.String), sa.column("connection_id", id_),
            sa.column("added_at", stamp),
        ),
    }


def _before_stage_2(url: str) -> None:
    """Every shape a membership could be in the day before 0019 stage 2.

    Project 2 calls four APIs: ``open`` declares no authentication and the
    workspace has no connection for it; ``keyed`` declares a key and has none;
    ``two`` has two connections; ``lone`` has one. Two syncs have no
    connection: one calls ``lone``, one calls ``keyed``.
    """
    from datetime import UTC, datetime

    tables = _stage_2_tables()
    at = datetime(2026, 1, 1, tzinfo=UTC)
    engine = engine_for(url=url)
    with engine.begin() as connection:
        connection.execute(tables["organisation"].insert().values(
            id=1, name="Acme", slug="acme", created_at=at))
        connection.execute(tables["workspace"].insert().values(
            id=7, organisation_id=1, name="Lab", slug="acme-lab", created_at=at))
        connection.execute(tables["project"].insert().values(
            id=2, workspace_id=7, project_key="rent-roll", name="Rent roll",
            status="active", created_at=at, updated_at=at))
        for n, (key, mode) in enumerate(
            [("open", "none"), ("keyed", "api_key_query"), ("two", "none"), ("lone", "none"),
             ("snake_case", "none")],
            start=1,
        ):
            connection.execute(tables["api"].insert().values(
                id=n, workspace_id=7, api_key=key, origin="corpus", name=f"{key.title()} API",
                base_url=f"https://{key}.invalid", auth_mode=mode, auth_required=False,
                library_state="personal", created_at=at, updated_at=at))
        for n, (key, api) in enumerate(
            [("two-a", "two"), ("two-b", "two"), ("lone-key", "lone")], start=5
        ):
            connection.execute(tables["connection"].insert().values(
                id=n, workspace_id=7, connection_key=key, name=key, direction="api",
                type="api", config={"api": api, "auth": "none"}, created_at=at,
                updated_at=at))
        for n, key in enumerate(["open", "keyed", "two", "lone", "snake_case"], start=10):
            connection.execute(tables["project_api"].insert().values(
                id=n, project_id=2, api_key=key, api_id=n - 9, added_at=at))
        for n, (key, api) in enumerate([("s1", "lone"), ("s2", "keyed")], start=20):
            connection.execute(tables["sync"].insert().values(
                id=n, project_id=2, sync_key=key, name=key, api_key=api,
                endpoint_key="get__x", parameters={}, experiments=["basic"],
                created_at=at, updated_at=at))
    engine.dispose()


def test_the_0019_stage_2_revision_gives_every_membership_a_connection_it_can(root: Path):
    """The workspace's connection when there is one; the first by key when
    there are several; a `none` connection made and named after an API that
    declares no authentication; nothing guessed for one that declares a key.
    A sync without a connection takes its project's. Then the way back: one
    membership per (project, API) again, the first by key kept.
    """
    import sqlalchemy as sa

    from lab.db.migrate import downgrade

    url = f"sqlite:///{(root / 'before-stage-2.sqlite3').resolve()}"
    upgrade(url, "1541d6ab67e4")
    _before_stage_2(url)
    upgrade(url, "head")

    tables = _stage_2_tables()
    member_t, conn_t, sync_t = tables["project_api"], tables["connection"], tables["sync"]
    engine = engine_for(url=url)
    with engine.connect() as connection:
        members = {
            row["api_key"]: row for row in connection.execute(
                sa.select(member_t.c.api_key, member_t.c.connection_key, member_t.c.connection_id)
            ).mappings().all()
        }
        assert members["lone"]["connection_key"] == "lone-key"
        assert members["lone"]["connection_id"] == 7
        assert members["two"]["connection_key"] == "two-a"
        assert members["keyed"]["connection_key"] is None
        assert members["keyed"]["connection_id"] is None
        assert members["open"]["connection_key"] == "open"
        # A connection id is a slug, whatever the API key looks like.
        assert members["snake_case"]["connection_key"] == "snake-case"
        made = connection.execute(
            sa.select(conn_t.c.name, conn_t.c.direction, conn_t.c.type, conn_t.c.config)
            .where(conn_t.c.connection_key == "open")
        ).mappings().one()
        assert (made["name"], made["direction"], made["type"]) == ("Open API", "api", "api")
        assert made["config"] == {"api": "open", "auth": "none"}

        syncs = {
            row["sync_key"]: row["connection_key"] for row in connection.execute(
                sa.select(sync_t.c.sync_key, sync_t.c.connection_key)
            ).mappings()
        }
        assert syncs == {"s1": "lone-key", "s2": None}

        # A second connection for one API is a second membership.
        from datetime import UTC, datetime

        connection.execute(member_t.insert().values(
            id=30, project_id=2, api_key="two", api_id=3, connection_key="two-b",
            connection_id=6, added_at=datetime(2026, 1, 2, tzinfo=UTC)))
        connection.commit()
    names = {c["name"] for c in inspect(engine).get_unique_constraints("project_api")}
    assert names == {"uq_project_api_connection"}
    engine.dispose()

    downgrade(url, "1541d6ab67e4")
    engine = engine_for(url=url)
    columns = {c["name"] for c in inspect(engine).get_columns("project_api")}
    assert not {"connection_key", "connection_id"} & columns
    with engine.connect() as connection:
        of_two = connection.execute(text(
            "SELECT count(*) FROM project_api WHERE api_key = 'two'")).scalar()
        assert of_two == 1
    names = {c["name"] for c in inspect(engine).get_unique_constraints("project_api")}
    assert names == {"uq_project_api_key"}
    engine.dispose()


# ---------------------------------------------------------------------------
# 0019 stage 3: the chain is a task, and every sync writes
# ---------------------------------------------------------------------------


def test_the_0019_stage_3_revision_names_the_chain_a_task_and_drops_the_write_step(root: Path):
    """`ingestion_plan` is `task`, `ingestion_step` is `task_step`, a write
    step is on the record under its task and gone, the other steps keep
    their order, a connection whose id is not a slug is repaired with its
    references, and the way back restores the tables."""
    import sqlalchemy as sa

    from lab.db.migrate import downgrade

    url = f"sqlite:///{(root / 'before-stage-3.sqlite3').resolve()}"
    upgrade(url, "9f28e270bcd4")
    _before_stage_2(url)  # a workspace, a project, its syncs; no chain yet
    id_ = sa.Integer
    plan_t = sa.table("ingestion_plan", sa.column("id", id_), sa.column("project_id", id_),
                      sa.column("plan_key", sa.String), sa.column("name", sa.Text),
                      sa.column("created_at", sa.DateTime(timezone=True)),
                      sa.column("updated_at", sa.DateTime(timezone=True)))
    step_t = sa.table("ingestion_step", sa.column("id", id_), sa.column("plan_id", id_),
                      sa.column("step_key", sa.String), sa.column("position", sa.Integer),
                      sa.column("kind", sa.String), sa.column("runs_key", sa.String),
                      sa.column("sync_id", id_), sa.column("connection_id", id_))
    from datetime import UTC, datetime

    at = datetime(2026, 1, 1, tzinfo=UTC)
    engine = engine_for(url=url)
    with engine.begin() as connection:
        # What the stage-2 revision made before it learned to slug: a
        # connection called `nager_date`, and a membership and a sync through it.
        connection.execute(_stage_2_tables()["connection"].insert().values(
            id=9, workspace_id=7, connection_key="nager_date", name="Nager", direction="api",
            type="api", config={"api": "lone", "auth": "none"}, created_at=at, updated_at=at))
        connection.execute(text(
            "UPDATE project_api SET connection_key = 'nager_date', connection_id = 9 "
            "WHERE api_key = 'lone'"))
        connection.execute(text(
            "UPDATE sync SET connection_key = 'nager_date', connection_id = 9 "
            "WHERE sync_key = 's1'"))
        connection.execute(plan_t.insert().values(
            id=40, project_id=2, plan_key="chain", name="Chain", created_at=at, updated_at=at))
        connection.execute(step_t.insert().values([
            {"id": 41, "plan_id": 40, "step_key": "search", "position": 0, "kind": "sync",
             "runs_key": "s1", "sync_id": 20, "connection_id": None},
            {"id": 42, "plan_id": 40, "step_key": "land", "position": 1, "kind": "write",
             "runs_key": "lone-key", "sync_id": None, "connection_id": 7},
            {"id": 43, "plan_id": 40, "step_key": "detail", "position": 2, "kind": "sync",
             "runs_key": "s2", "sync_id": 21, "connection_id": None},
        ]))
    engine.dispose()

    upgrade(url, "774f53681fde")

    engine = engine_for(url=url)
    names = set(inspect(engine).get_table_names())
    assert {"task", "task_step", "step_binding"} <= names
    assert not {"ingestion_plan", "ingestion_step"} & names
    columns = {c["name"] for c in inspect(engine).get_columns("task_step")}
    assert "task_id" in columns and "connection_id" not in columns
    with engine.connect() as connection:
        steps = connection.execute(text(
            "SELECT step_key, position, kind FROM task_step ORDER BY position")).all()
        assert [tuple(r) for r in steps] == [("search", 0, "sync"), ("detail", 2, "sync")]
        assert connection.execute(text("SELECT task_key FROM task")).scalar() == "chain"
        event = connection.execute(text(
            "SELECT id, action, object_key FROM change_event "
            "WHERE object_type = 'task' AND object_key = 'rent-roll/chain'")).one()
        assert event.action == "updated"
        field = connection.execute(text(
            "SELECT field FROM change_field WHERE event_id = :id"), {"id": event.id}).scalar()
        assert field == "write_step"
        # The repair: the slug, and every reference to it.
        assert connection.execute(text(
            "SELECT connection_key FROM connection WHERE id = 9")).scalar() == "nager-date"
        assert connection.execute(text(
            "SELECT connection_key FROM project_api WHERE api_key = 'lone'")).scalar() == "nager-date"
        assert connection.execute(text(
            "SELECT connection_key FROM sync WHERE sync_key = 's1'")).scalar() == "nager-date"
    engine.dispose()

    downgrade(url, "9f28e270bcd4")
    engine = engine_for(url=url)
    names = set(inspect(engine).get_table_names())
    assert {"ingestion_plan", "ingestion_step"} <= names and "task" not in names
    columns = {c["name"] for c in inspect(engine).get_columns("ingestion_step")}
    assert {"plan_id", "connection_id"} <= columns
    engine.dispose()
