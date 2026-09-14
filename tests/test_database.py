"""The mirror: schema, sync, isolation and what telemetry is allowed to keep.

The database is a mirror and never a source. Two properties matter more than the
rest, and both are asserted here rather than trusted:

- **the sync is idempotent**, so it is safe on a cron, safe after every run, and
  safe when somebody types it because they are not sure it worked;
- **nothing in it can hold a credential.** The columns that could — a user's
  password, a destination's config, a telemetry field named ``password`` — are
  checked individually, because "we would never do that" is not a constraint.
"""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml
from sqlalchemy import func, inspect, select

pytest.importorskip("sqlalchemy")

from lab.db.engine import (  # noqa: E402
    UNATTRIBUTED_SLUG,
    create_all,
    engine_for,
    session_scope,
)
from lab.db.models import (  # noqa: E402
    WORKSPACE_SCOPED,
    Api,
    ApiShape,
    AppUser,
    Connection,
    Endpoint,
    InputEvent,
    InputField,
    Observation,
    Project,
    ProjectApi,
    Run,
    SecretRef,
    SourceDataset,
    Sync,
    Workspace,
)
from lab.db.sync import _run_status, sync_workspace  # noqa: E402
from lab.db.telemetry import classify, record_event  # noqa: E402

BASE = "https://api.demo.invalid"

API_YAML = {
    "id": "demo", "provider": "Demo", "name": "Demo API", "tier": "A",
    "base_url": BASE, "allowed_hosts": ["api.demo.invalid", "cdn.demo.invalid"],
    "auth": {"mode": "bearer", "secret_ref": "demo/api-key", "required": True},
    "budget": {"max_requests": 30, "min_interval_seconds": 0.5},
}

ENDPOINTS = [
    {
        "id": "get__things",
        "operation": {"method": "GET", "path": "/things", "server": BASE},
        "parameters": [{"name": "page", "in": "query", "type": "integer"}],
        "responses": [{"status": "200", "media_types": ["application/json"]}],
        "declared": {"pagination": {"value": "page_number", "basis": "documented"}},
        "runtime": {},
    },
    {
        "id": "post__envelope",
        "operation": {"method": "POST", "path": "/envelope", "server": BASE},
        "parameters": [],
        "responses": [{"status": "200", "media_types": ["application/soap+xml"]}],
        "declared": {},
        "runtime": {"headers": {"SOAPAction": "GetRentRoll"}},
    },
]


@pytest.fixture
def workspace(root: Path) -> Path:
    corpus = root / "corpus" / "demo"
    (corpus / "endpoints").mkdir(parents=True)
    (corpus / "api.yaml").write_text(yaml.safe_dump(API_YAML), encoding="utf-8")
    for definition in ENDPOINTS:
        (corpus / "endpoints" / f"{definition['id']}.yaml").write_text(
            yaml.safe_dump(definition), encoding="utf-8"
        )

    (root / "users").mkdir()
    (root / "users" / "ada.yaml").write_text(yaml.safe_dump({
        "id": "ada", "name": "Ada", "role": "admin",
        "password_ref": "env:LAB_PASSWORD_ADA", "email": "ada@example.com",
        "created_at": "2026-01-01T00:00:00+00:00",
        "updated_at": "2026-01-01T00:00:00+00:00",
    }), encoding="utf-8")

    (root / "connections").mkdir(exist_ok=True)
    (root / "connections" / "warehouse.yaml").write_text(yaml.safe_dump({
        "id": "warehouse", "name": "Warehouse", "direction": "destination",
        "type": "snowflake",
        "config": {"account": "AC-1", "user": "LOADER", "database": "LAB"},
        "secret_ref": "env:SNOWFLAKE_PASSWORD",
        "created_at": "2026-01-01T00:00:00+00:00",
        "updated_at": "2026-01-01T00:00:00+00:00",
    }), encoding="utf-8")

    (root / "connections" / "analytics.yaml").write_text(yaml.safe_dump({
        "id": "analytics", "name": "Analytics", "direction": "source",
        "type": "snowflake",
        "config": {"account": "AC-1", "user": "READER", "warehouse": "WH"},
        "secret_ref": "env:SNOWFLAKE_PASSWORD",
        "created_at": "2026-01-01T00:00:00+00:00",
        "updated_at": "2026-01-01T00:00:00+00:00",
    }), encoding="utf-8")

    (root / "datasets").mkdir()
    (root / "datasets" / "customers.yaml").write_text(yaml.safe_dump({
        "id": "customers", "name": "Customers", "connection_id": "analytics",
        "sql": "SELECT C_CUSTKEY FROM CUSTOMER",
        "created_at": "2026-01-01T00:00:00+00:00",
        "updated_at": "2026-01-01T00:00:00+00:00",
    }), encoding="utf-8")

    (root / "projects" / "rent-roll" / "syncs").mkdir(parents=True)
    (root / "projects" / "rent-roll" / "project.yaml").write_text(yaml.safe_dump({
        "id": "rent-roll", "name": "Rent roll", "status": "paused",
        "description": "Yardi and RealPage", "tags": ["billing"],
        "members": [{"api": "demo", "added_at": "2026-01-01T00:00:00+00:00"},
                    {"api": "gone", "added_at": "2026-01-01T00:00:00+00:00"}],
        "destinations": [],
        "created_at": "2026-01-01T00:00:00+00:00",
        "updated_at": "2026-01-02T00:00:00+00:00",
    }), encoding="utf-8")
    (root / "projects" / "rent-roll" / "syncs" / "things.yaml").write_text(
        yaml.safe_dump({
            "id": "things", "name": "Things", "api_id": "demo",
            "endpoint_id": "get__things", "parameters": {"page": "1"},
            "created_at": "2026-01-01T00:00:00+00:00",
            "updated_at": "2026-01-01T00:00:00+00:00",
        }), encoding="utf-8")
    return root


@pytest.fixture
def engine(root: Path):
    made = engine_for(url=f"sqlite:///{root / 'mirror.db'}")
    create_all(made)
    return made


# ---------------------------------------------------------------------------
# The schema
# ---------------------------------------------------------------------------


def test_every_id_is_a_sequential_integer(engine):
    """Not a UUID, anywhere. Decided once, so no table can differ."""
    inspector = inspect(engine)
    for table in inspector.get_table_names():
        columns = {c["name"]: c for c in inspector.get_columns(table)}
        assert "id" in columns, f"{table} has no id"
        assert "INT" in str(columns["id"]["type"]).upper(), (
            f"{table}.id is {columns['id']['type']}, not an integer"
        )


def test_workspace_id_is_on_the_tables_a_query_starts_from(engine):
    """And deliberately not on the rest — a child cannot disagree with its parent."""
    inspector = inspect(engine)
    for table in WORKSPACE_SCOPED:
        names = {c["name"] for c in inspector.get_columns(table)}
        assert "workspace_id" in names, f"{table} should be workspace-scoped"

    for table in ("endpoint", "endpoint_parameter", "sync",
                  "observation", "interaction", "input_field"):
        names = {c["name"] for c in inspector.get_columns(table)}
        assert "workspace_id" not in names, (
            f"{table} carries workspace_id; it should reach its workspace through "
            f"its parent, so the two cannot disagree"
        )


def test_sqlite_is_made_to_behave_like_the_real_database(engine):
    """Three pragmas, and each one was a bug before it was a setting.

    Foreign keys off meant every ``ON DELETE SET NULL`` was a no-op locally and
    enforced in production. One writer with no wait meant a recorded input event
    could simply vanish when the background mirror happened to hold the write
    lock — which is the kind of silent loss that makes a measurement worthless.
    """
    from sqlalchemy import text

    with engine.connect() as connection:
        assert connection.execute(text("PRAGMA foreign_keys")).scalar_one() == 1
        assert connection.execute(text("PRAGMA journal_mode")).scalar_one() == "wal"
        assert connection.execute(text("PRAGMA busy_timeout")).scalar_one() >= 5000


#: The only columns in the whole schema allowed to hold something a person
#: typed, and every one of them passes `lab.db.telemetry.classify` first: enums,
#: hosts, URLs, numbers and references verbatim; free text hashed rather than
#: stored; anything credential-shaped refused outright and recorded as having
#: been present.
#:
#: An allowlist rather than a name pattern, because a pattern is a rule about
#: spelling. This is a rule about which columns exist, and a new one fails the
#: test until somebody adds it here on purpose.
CLASSIFIED_VALUE_COLUMNS: set[tuple[str, str]] = {
    ("input_field", "value"),
    ("change_field", "from_value"),
    ("change_field", "to_value"),
}

#: The columns that hold a secret on purpose, and the case for each. There are
#: two in the entire schema and both are *install* secrets with nowhere else to
#: live — neither is a customer's credential, which is always named rather than
#: copied.
#:
#: `app_setting.value` is the JWT signing secret: per install, shared by every
#: process pointed at the database, never in the repository. The alternative
#: people reach for when a secret regenerates on every restart is a hard-coded
#: default.
#:
#: (`app_user.password_hash` belongs to the same category and is not listed here
#: only because its name does not trip this test. It is a PBKDF2 verifier for a
#: password somebody invented at a sign-up form — a value that exists nowhere
#: else, so there is nothing to name.)
DELIBERATE_SECRET_COLUMNS: set[tuple[str, str]] = {
    ("app_setting", "value"),
}


def test_no_table_has_a_column_a_password_could_live_in(engine):
    """The negative claim all of Forge API rests on, checked mechanically."""
    inspector = inspect(engine)
    seen = set()
    for table in inspector.get_table_names():
        for column in inspector.get_columns(table):
            name = column["name"]
            assert name not in {"password", "secret", "token", "credential"}, (
                f"{table}.{name} is a place a credential could live"
            )
            # `password_ref`, `secret_ref_id`, `token_hash` are all fine: a
            # reference, a foreign key and a digest. A *value* is not, unless it
            # is one of the classified ones.
            if name == "value" or name.endswith("_value"):
                allowed = CLASSIFIED_VALUE_COLUMNS | DELIBERATE_SECRET_COLUMNS
                assert (table, name) in allowed, (
                    f"{table}.{name} holds a value nothing classified. Either "
                    f"run it through `classify` and add it to "
                    f"CLASSIFIED_VALUE_COLUMNS, or write the case for it in "
                    f"DELIBERATE_SECRET_COLUMNS, or do not store it."
                )
                seen.add((table, name))

    assert seen == CLASSIFIED_VALUE_COLUMNS | DELIBERATE_SECRET_COLUMNS, (
        f"the allowlist names columns that no longer exist: "
        f"{CLASSIFIED_VALUE_COLUMNS | DELIBERATE_SECRET_COLUMNS - seen}"
    )


# ---------------------------------------------------------------------------
# The sync
# ---------------------------------------------------------------------------


def test_a_workspace_lands_whole(workspace: Path, engine):
    report = sync_workspace(workspace, engine, organisation="acme")

    assert report.counts["apis"] == 1
    assert report.counts["endpoints"] == 2
    assert report.counts["projects"] == 1
    assert report.errors == []

    with session_scope(engine) as session:
        api = session.execute(select(Api)).scalar_one()
        assert api.api_key == "demo"
        assert api.auth_mode == "bearer"
        assert {h.host for h in api.hosts} == {"api.demo.invalid", "cdn.demo.invalid"}

        shape = session.execute(select(ApiShape)).scalar_one()
        assert shape.protocols == {"rest_get": 1, "soap": 1}
        assert shape.endpoint_count == 2

        project = session.execute(select(Project)).scalar_one()
        assert project.status == "paused"
        assert project.tags == ["billing"]


def test_running_it_twice_changes_nothing(workspace: Path, engine):
    first = sync_workspace(workspace, engine, organisation="acme")
    second = sync_workspace(workspace, engine, organisation="acme")

    assert first.counts["apis"] == second.counts["apis"]
    with session_scope(engine) as session:
        assert session.execute(select(func.count()).select_from(Api)).scalar_one() == 1
        assert session.execute(
            select(func.count()).select_from(Endpoint)
        ).scalar_one() == 2
        # Mirrored workspaces only. `create_all` also seeds the unattributed
        # workspace — the one an event with nothing to attribute it to belongs
        # to — and counting it here would make this assertion about the seed
        # rather than about the sync not duplicating anything.
        assert session.execute(
            select(func.count()).select_from(Workspace)
            .where(Workspace.slug != UNATTRIBUTED_SLUG)
        ).scalar_one() == 1


def test_what_the_corpus_no_longer_has_is_forgotten(workspace: Path, engine):
    """A mirror that only ever adds is a confident wrong answer, not a mirror.

    What is left to mirror is the corpus, which is still files. Every workspace
    object is a row now (Proposal 0013), and the pruning that used to apply to
    them is what the next test asserts is gone.
    """
    import shutil

    sync_workspace(workspace, engine, organisation="acme")
    with session_scope(engine) as session:
        assert session.execute(select(func.count()).select_from(Api)).scalar_one() == 1

    shutil.rmtree(workspace / "corpus" / "demo")
    report = sync_workspace(workspace, engine, organisation="acme")

    assert report.counts.get("apis_removed") == 1
    with session_scope(engine) as session:
        assert session.execute(select(func.count()).select_from(Api)).scalar_one() == 0


def test_a_project_whose_files_are_gone_is_not_forgotten(workspace: Path, engine):
    """The row is the record; the files were adopted once and are never read again.

    Deleting the directory a project was adopted from used to delete the row.
    Now it is the only copy, and a mirror that pruned by file would be deleting
    somebody's project because a working note went missing.
    """
    import shutil

    sync_workspace(workspace, engine, organisation="acme")
    shutil.rmtree(workspace / "projects" / "rent-roll")

    report = sync_workspace(workspace, engine, organisation="acme")
    assert "projects_removed" not in report.counts
    assert report.counts["projects"] == 1
    with session_scope(engine) as session:
        assert session.execute(select(func.count()).select_from(Project)).scalar_one() == 1


def test_deleting_an_api_does_not_delete_what_it_did(workspace: Path, engine):
    """Evidence outlives the things that produced it. Runs are never pruned."""
    import shutil

    run_dir = workspace / "evidence" / "demo" / "run-20260101T000000Z"
    run_dir.mkdir(parents=True)
    (run_dir / "manifest.json").write_text(
        '{"started_at": "2026-01-01T00:00:00+00:00", "request_count": 1, "bench": {}}',
        encoding="utf-8",
    )
    sync_workspace(workspace, engine, organisation="acme")

    shutil.rmtree(workspace / "corpus" / "demo")
    report = sync_workspace(workspace, engine, organisation="acme")

    assert report.counts.get("apis_removed") == 1
    with session_scope(engine) as session:
        assert session.execute(select(func.count()).select_from(Api)).scalar_one() == 0
        # The run stands, and its `api_id` is now NULL: unattributed, which is a
        # true statement about the past.
        run = session.execute(select(Run)).scalar_one()
        assert run.api_key == "demo" and run.api_id is None


def test_an_edit_on_disk_is_reflected_rather_than_duplicated(workspace: Path, engine):
    sync_workspace(workspace, engine, organisation="acme")
    path = workspace / "corpus" / "demo" / "api.yaml"
    path.write_text(yaml.safe_dump({**API_YAML, "name": "Demo API v2"}), encoding="utf-8")
    sync_workspace(workspace, engine, organisation="acme")

    with session_scope(engine) as session:
        api = session.execute(select(Api)).scalar_one()
        assert api.name == "Demo API v2"


def test_unknown_pagination_is_null_and_not_a_string(workspace: Path, engine):
    """NULL means "nobody has established it", which is not "no pagination"."""
    sync_workspace(workspace, engine, organisation="acme")
    with session_scope(engine) as session:
        styles = dict(session.execute(
            select(Endpoint.endpoint_key, Endpoint.pagination_style)
        ).all())
    assert styles["get__things"] == "page_number"
    assert styles["post__envelope"] is None


def test_a_dangling_membership_keeps_its_key_and_loses_its_link(
    workspace: Path, engine
):
    sync_workspace(workspace, engine, organisation="acme")
    with session_scope(engine) as session:
        rows = {r.api_key: r for r in session.execute(select(ProjectApi)).scalars()}
    assert rows["demo"].api_id is not None
    # The API is not in the corpus; the reference survives as a fact about the
    # project rather than being dropped.
    assert rows["gone"].api_id is None


def test_the_mirror_holds_references_and_not_values(workspace: Path, engine):
    sync_workspace(workspace, engine, organisation="acme")
    with session_scope(engine) as session:
        user = session.execute(select(AppUser)).scalar_one()
        assert user.password_ref == "env:LAB_PASSWORD_ADA"
        assert not hasattr(user, "password")

        reference = session.execute(
            select(SecretRef).filter_by(reference="demo/api-key")
        ).scalar_one()
        assert reference.provider == "env"

        writing = session.execute(
            select(Connection).filter_by(direction="destination")
        ).scalar_one()
        assert writing.config == {
            "account": "AC-1", "user": "LOADER", "database": "LAB",
        }
        assert "password" not in writing.config
        # The credential is named, never held — the same property the file has.
        assert writing.secret_ref == "env:SNOWFLAKE_PASSWORD"
        assert not hasattr(writing, "password")


def test_a_sync_stores_the_caller_layer_and_where_it_lands(workspace: Path, engine):
    """One row for the call and its landing (Proposal 0019 §3.1), and neither
    half is a copy of what it points at."""
    sync_workspace(workspace, engine, organisation="acme")
    with session_scope(engine) as session:
        saved = session.execute(select(Sync)).scalar_one()
    assert saved.parameters == {"page": "1"}
    assert saved.endpoint_key == "get__things"
    # It points at the endpoint; it does not copy it.
    assert saved.endpoint_id is not None
    # The file named no destination, so the sync is a draft: the landing
    # half is empty rather than invented.
    assert saved.destination_key is None and saved.destination_id is None


def test_runs_are_append_only_and_synced_once(workspace: Path, engine):
    run_dir = workspace / "evidence" / "demo" / "run-20260101T000000Z"
    run_dir.mkdir(parents=True)
    (run_dir / "manifest.json").write_text(
        '{"started_at": "2026-01-01T00:00:00+00:00", "request_count": 3, '
        '"bench": {"dry_run": false, "origin": {"project": "rent-roll"}}}',
        encoding="utf-8",
    )
    (run_dir / "observations.jsonl").write_text(
        '{"endpoint_id": "get__things", "experiment": "basic", "status": "completed"}\n',
        encoding="utf-8",
    )

    first = sync_workspace(workspace, engine, organisation="acme")
    assert first.counts["runs"] == 1
    assert first.counts["observations"] == 1

    second = sync_workspace(workspace, engine, organisation="acme")
    assert "runs" not in second.counts
    assert second.skipped_runs == 1

    with session_scope(engine) as session:
        run = session.execute(select(Run)).scalar_one()
        assert run.request_count == 3
        # Attributed to the project that asked for it.
        assert run.project_id is not None
        assert session.execute(
            select(func.count()).select_from(Observation)
        ).scalar_one() == 1


def test_the_questions_this_database_exists_for(workspace: Path, engine):
    """Which protocols, which auth modes — one GROUP BY, not a scan of files."""
    sync_workspace(workspace, engine, organisation="acme")
    with session_scope(engine) as session:
        protocols = dict(session.execute(
            select(Endpoint.protocol, func.count()).group_by(Endpoint.protocol)
        ).all())
        modes = dict(session.execute(
            select(Api.auth_mode, func.count()).group_by(Api.auth_mode)
        ).all())
    assert protocols == {"rest_get": 1, "soap": 1}
    assert modes == {"bearer": 1}


# ---------------------------------------------------------------------------
# Telemetry
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(("field", "value", "expected"), [
    ("auth_mode", "api_key_header", "enum"),
    ("max_requests", 20, "number"),
    ("base_url", "https://api.demo.invalid/v1", "url"),
    ("host", "api.demo.invalid", "host"),
    ("secret_ref", "aws:prod/lab/ocm#api_key", "reference"),
    ("password_ref", "env:LAB_PASSWORD_ADA", "reference"),
    ("notes", "Ring Marta about the sandbox key", "free_text"),
    ("password", "hunter2", "refused"),
    ("client_secret", "abc123", "refused"),
    ("api_key", "abc123", "refused"),
    ("authorization", "Bearer abc", "refused"),
])
def test_what_a_field_is_decides_whether_it_is_kept(field, value, expected):
    value_class, kept, digest = classify(field, value)
    assert value_class == expected
    if expected == "free_text":
        assert kept is None and digest is not None
    elif expected == "refused":
        # Neither stored nor hashed: a digest of a password is still a
        # password-shaped thing to attack, and no question needs one.
        assert kept is None and digest is None
    else:
        assert kept is not None


def test_recording_an_event_keeps_the_shape_and_drops_the_secret(engine):
    record_event(
        engine,
        surface="apis.manual",
        action="submitted",
        object_type="apis",
        outcome="error",
        error="the allowed hosts have not been approved",
        duration_ms=4200,
        fields={
            "api_id": "yardi",
            "base_url": "https://www.yardiasp.com",
            "auth_mode": "basic",
            "auth_secret_ref": "env:YARDI_PASSWORD",
            "password": "hunter2",
            "notes": "the envelope carries the credential",
        },
    )

    with session_scope(engine) as session:
        event = session.execute(select(InputEvent)).scalar_one()
        assert event.surface == "apis.manual"
        assert event.outcome == "error"
        assert "have not been approved" in event.error

        fields = {f.field: f for f in session.execute(select(InputField)).scalars()}
        assert fields["auth_mode"].value == "basic"
        assert fields["base_url"].value == "https://www.yardiasp.com"
        assert fields["auth_secret_ref"].value == "env:YARDI_PASSWORD"
        assert fields["password"].value is None and fields["password"].value_hash is None
        assert fields["notes"].value is None and fields["notes"].value_hash is not None

    # And the value never appears anywhere in the database, by any route.
    with session_scope(engine) as session:
        every_value = [
            f.value for f in session.execute(select(InputField)).scalars()
        ]
        assert "hunter2" not in every_value


def test_an_event_is_attributed_to_the_account_that_caused_it(engine):
    """Both stores' identifiers resolve, or the trail says nothing about who."""
    from lab.db.models import AppUser

    with session_scope(engine) as session:
        session.add(AppUser(
            user_key="ada", name="Ada", email="ada@example.com",
            password_ref="env:P_ADA",
        ))

    record_event(engine, user_key="db:1", surface="projects", action="submitted")
    record_event(engine, user_key="ada", surface="projects", action="submitted")
    record_event(engine, user_key="nobody-here", surface="projects", action="submitted")

    with session_scope(engine) as session:
        attributed = [
            e.user_id for e in session.execute(select(InputEvent)).scalars()
        ]
    # The database key, the declared key, and one that resolves to nobody —
    # which is recorded as unattributed rather than dropped.
    assert attributed == [1, 1, None]


def test_telemetry_never_raises_at_the_call_site():
    """A mirror that can break a create flow is worse than no mirror."""
    assert record_event(None, surface="x", action="submitted") is None
    assert record_event("not an engine", surface="x", action="submitted") is None


# ---------------------------------------------------------------------------
# The source side
# ---------------------------------------------------------------------------


def test_the_files_a_workspace_had_are_adopted_into_rows_once(workspace: Path, engine):
    """Proposal 0013: connection and dataset are rows, and the files are history.

    A workspace that had them as files before the flip gets them taken in on
    the first sync — attributed to nobody, because nobody was being recorded
    when the files were written — and the report says so. Neither carries a
    credential, for the same reason the file never could.
    """
    report = sync_workspace(workspace, engine, organisation="acme")
    # Two: the source the datasets run on, and the destination beside it.
    assert report.counts["connections_adopted"] == 2
    assert report.counts["datasets_adopted"] == 1
    assert report.counts["connections"] == 2
    assert report.counts["datasets"] == 1

    with session_scope(engine) as session:
        connection = session.execute(
            select(Connection).filter_by(connection_key="analytics")).scalar_one()
        assert connection.connection_key == "analytics"
        assert connection.config == {"account": "AC-1", "user": "READER",
                                     "warehouse": "WH"}
        # Connection metadata only. There is no column a password could sit in.
        assert "password" not in connection.config
        assert connection.created_by_id is None

        dataset = session.execute(select(SourceDataset)).scalar_one()
        assert dataset.dataset_key == "customers"
        assert dataset.connection_id == connection.id
        assert dataset.workspace_id == connection.workspace_id
        assert dataset.sql == "SELECT C_CUSTKEY FROM CUSTOMER"


def test_syncing_the_source_side_twice_changes_nothing(workspace: Path, engine):
    sync_workspace(workspace, engine, organisation="acme")
    again = sync_workspace(workspace, engine, organisation="acme")

    # Adoption happened once; the second pass had nothing to take in.
    assert "connections_adopted" not in again.counts
    assert "datasets_adopted" not in again.counts
    with session_scope(engine) as session:
        assert session.execute(
            select(func.count()).select_from(Connection)).scalar_one() == 2
        assert session.execute(
            select(func.count()).select_from(SourceDataset)).scalar_one() == 1


def test_a_file_removed_after_adoption_removes_nothing(workspace: Path, engine):
    """The row is the record; once adopted, the files are never read again.

    This inverts what the mirror did: a connection file removed by hand used
    to take its row and its datasets out of the database. Now the row is the
    only copy, and a mirror that pruned by file would be deleting it — and a
    file that reappeared would resurrect a connection somebody deleted in the
    interface. So neither direction is read.
    """
    sync_workspace(workspace, engine, organisation="acme")
    (workspace / "connections" / "analytics.yaml").unlink()
    (workspace / "datasets" / "customers.yaml").unlink()

    report = sync_workspace(workspace, engine, organisation="acme")
    assert "connections_removed" not in report.counts
    assert report.counts["connections"] == 2
    assert report.counts["datasets"] == 1


# ---------------------------------------------------------------------------
# How a run ended
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("manifest", "expected"),
    [
        ({"finished_at": "2026-09-01T00:00:00Z"}, "succeeded"),
        # `finished_at` is written last, so its absence means the process never
        # reached the end.
        ({}, "failed"),
        ({"finished_at": None}, "failed"),
        # The budget stopping a run is the safety mechanism working, not an
        # error. Proposal 0005 makes the same distinction one level down.
        ({"finished_at": "2026-09-01T00:00:00Z", "aborted": True}, "cancelled"),
        # Written before `aborted` existed: the same answer it always had.
        ({"finished_at": "2026-09-01T00:00:00Z", "aborted": False}, "succeeded"),
    ],
)
def test_a_runs_status_comes_from_what_the_manifest_records(manifest, expected):
    """Explicit, because the column default said `succeeded` for everything.

    A run that crashed before writing its manifest and a run that finished
    cleanly both arrived in the table as `succeeded`, which is a confident wrong
    answer rather than a missing one.
    """
    assert _run_status(manifest) == expected


def test_a_synced_run_does_not_take_the_column_default(workspace: Path, engine):
    """The bug this closes, against a real sync of three different endings.

    Before this, all three arrived as `succeeded` — the column default — so a
    run that crashed before writing its manifest was recorded as having worked.
    A confident wrong answer rather than a missing one.
    """
    endings = {
        "run-20260101T000001Z": '"finished_at": "2026-01-01T00:00:02+00:00"',
        "run-20260101T000002Z": '"notes": null',  # never finished
        "run-20260101T000003Z": (
            '"finished_at": "2026-01-01T00:00:04+00:00", "aborted": true'
        ),
    }
    for run_key, ending in endings.items():
        run_dir = workspace / "evidence" / "demo" / run_key
        run_dir.mkdir(parents=True)
        (run_dir / "manifest.json").write_text(
            '{"started_at": "2026-01-01T00:00:00+00:00", "request_count": 1, '
            f'{ending}, "bench": {{"dry_run": false}}}}',
            encoding="utf-8",
        )

    sync_workspace(workspace, engine, organisation="acme")

    with session_scope(engine) as session:
        stored = {
            run.run_key: (run.status, run.trigger)
            for run in session.execute(select(Run)).scalars()
        }
    assert stored == {
        "run-20260101T000001Z": ("succeeded", "manual"),
        "run-20260101T000002Z": ("failed", "manual"),
        "run-20260101T000003Z": ("cancelled", "manual"),
    }
