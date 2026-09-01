"""Does one organisation's query actually refuse to see another's rows?

`tests/test_database.py` asserts *where* ``workspace_id`` lives. Nothing asserted
that the isolation it is there for holds, and it could not: that fixture is
SQLite, which has no row-level security and enforces none of this. So the one
property the whole tenancy decision rests on was the one property never checked,
and the policies would have executed for the first time in production.

This module checks it against a real PostgreSQL, and is skipped without one::

    docker compose up -d postgres
    LAB_TEST_POSTGRES_URL='postgresql+psycopg://lab:lab@localhost:55432/lab_test' \
      uv run pytest tests/test_tenancy.py

See [Proposal 0007](../docs/proposals/0007-tenancy-and-company-operations.md) for
what these four assertions are the whole point of.
"""

from __future__ import annotations

import os

import pytest
from sqlalchemy import select, text

pytest.importorskip("sqlalchemy")

from sqlalchemy.engine import make_url  # noqa: E402

from lab.db.engine import (  # noqa: E402
    bypasses_row_level_security,
    create_all,
    engine_for,
    session_scope,
    supports_row_level_security,
)
from lab.db.models import WORKSPACE_SCOPED, Api, Organisation, Workspace  # noqa: E402

URL = os.environ.get("LAB_TEST_POSTGRES_URL")

pytestmark = pytest.mark.skipif(
    not URL,
    reason="needs a PostgreSQL; see compose.yaml and set LAB_TEST_POSTGRES_URL",
)


#: What a deployment has to grant the application role. Written out rather than
#: left to ALTER DEFAULT PRIVILEGES, because the fixture recreates the schema and
#: because this list is the answer to "what does the app role actually need".
APP_GRANTS = (
    "GRANT USAGE ON SCHEMA public TO app",
    "GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO app",
    "GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO app",
)


@pytest.fixture
def two_tenants():
    """Two organisations, one workspace and one API each, in one database.

    Two engines, and the split is the point. ``owner`` runs the DDL, exactly as
    a migration would. ``app`` is what the application connects as — a role with
    neither SUPERUSER nor BYPASSRLS — and every assertion below is made through
    it. Asserting through the owner would prove nothing: it would pass on a
    database with no policies at all.
    """
    owner = engine_for(url=URL)
    with owner.begin() as connection:
        connection.execute(text("DROP SCHEMA public CASCADE; CREATE SCHEMA public"))
    create_all(owner)
    with owner.begin() as connection:
        for grant in APP_GRANTS:
            connection.execute(text(grant))

    # `render_as_string(hide_password=False)`, not `str()`: SQLAlchemy masks the
    # password in a URL's repr, and a masked password is a login failure.
    app = engine_for(url=make_url(URL).set(
        username="app", password="app"
    ).render_as_string(hide_password=False))

    ids = {}
    # Two transactions per tenant, for the same reason `sync_workspace` needs
    # two: `organisation` and `workspace` carry no policy, but `api` does, and a
    # policy with no `WITH CHECK` of its own uses `USING` for writes. A row can
    # only be inserted into the workspace the session is scoped to — so the
    # workspace has to exist and be named before the API can be written.
    for slug in ("acme", "globex"):
        with session_scope(app) as session:
            org = Organisation(name=slug.title(), slug=slug)
            session.add(org)
            session.flush()
            workspace = Workspace(organisation_id=org.id, name=slug, slug=f"{slug}-ws")
            session.add(workspace)
            session.flush()
            ids[slug] = workspace.id
        with session_scope(app, ids[slug]) as session:
            session.add(Api(
                workspace_id=ids[slug], api_key=f"{slug}-api",
                name=f"{slug} API", base_url="https://api.invalid",
            ))
    return app, ids


def test_the_database_can_enforce_it_at_all(two_tenants):
    """The guard on every assertion below.

    A superuser or a BYPASSRLS role ignores every policy, so the rest of this
    module would pass against a database with no isolation whatsoever. Checking
    it here means these tests cannot quietly become decorative.
    """
    engine, _ = two_tenants
    assert supports_row_level_security(engine), "meaningless without PostgreSQL"
    assert not bypasses_row_level_security(engine), (
        "the test connects as a role that bypasses row-level security, so every "
        "assertion below would pass without any isolation at all"
    )


def test_a_scoped_query_sees_only_its_own_rows(two_tenants):
    """The whole tenancy decision, in one assertion."""
    engine, ids = two_tenants
    with session_scope(engine, ids["acme"]) as session:
        keys = set(session.execute(select(Api.api_key)).scalars())
    assert keys == {"acme-api"}, f"acme's query saw {keys}"


def test_a_query_that_forgets_the_workspace_sees_nothing(two_tenants):
    """The failure mode has to point the safe way.

    A session that never set ``app.workspace_id`` has not said whose data it
    wants, and the answer to that is nothing — never everything.
    """
    engine, _ = two_tenants
    with session_scope(engine) as session:
        keys = set(session.execute(select(Api.api_key)).scalars())
    assert keys == set(), f"an unscoped query returned {keys}"


def test_naming_another_workspace_does_not_reach_it(two_tenants):
    """Guessing an id gets you nothing, which is why sequential ids are safe."""
    engine, ids = two_tenants
    with session_scope(engine, ids["acme"]) as session:
        rows = session.execute(
            select(Api.api_key).where(Api.workspace_id == ids["globex"])
        ).scalars().all()
    assert rows == [], f"acme reached into globex and got {rows}"


def test_a_row_cannot_be_written_into_another_workspace(two_tenants):
    """`USING` doubles as `WITH CHECK`, so the policy refuses writes too.

    Reading is the half people test. This is the other half: a session scoped to
    acme cannot plant a row in globex, however wrong the `workspace_id` it hands
    over. Without it, isolation would stop one tenant seeing another's data and
    not stop one tenant *creating* it.
    """
    from sqlalchemy.exc import DatabaseError

    engine, ids = two_tenants
    with pytest.raises(DatabaseError):
        with session_scope(engine, ids["acme"]) as session:
            session.add(Api(
                workspace_id=ids["globex"], api_key="planted",
                name="planted", base_url="https://api.invalid",
            ))


def test_unattributed_telemetry_still_lands(two_tenants):
    """An event with no workspace is recorded, not silently dropped.

    `record_event` swallows every failure, so a policy that refused these would
    not raise anywhere — telemetry would simply stop, and nobody would find out
    from the logs. That is the failure this asserts against.
    """
    from lab.db.engine import unattributed_workspace_id
    from lab.db.models import InputEvent
    from lab.db.telemetry import record_event

    engine, _ = two_tenants
    event_id = record_event(
        engine, workspace_id=None, surface="add_api", action="submitted",
        fields={"base_url": "https://api.invalid"},
    )
    assert event_id is not None, "the event was swallowed"

    with session_scope(engine, unattributed_workspace_id(engine)) as session:
        stored = session.get(InputEvent, event_id)
        assert stored is not None
        assert stored.workspace_id == unattributed_workspace_id(engine)


def test_the_migrations_produce_the_same_isolation_as_create_all():
    """The two ways to build this database have to agree.

    `bench db init` calls `create_all`, which applies the policies. Production
    runs `alembic upgrade head`, which is a different code path and cannot see
    them — autogenerate compares tables and columns, not row security. A gap
    here means the database nobody builds locally is the one with no isolation,
    and everything would look right until it was a breach.
    """
    from alembic import command
    from alembic.config import Config
    from sqlalchemy import text

    owner = engine_for(url=URL)
    with owner.begin() as connection:
        connection.execute(text("DROP SCHEMA public CASCADE; CREATE SCHEMA public"))

    config = Config("alembic.ini")
    config.set_main_option("script_location", "lab/db/migrations")
    config.cmd_opts = type("O", (), {"x": [f"url={URL}"]})()
    command.upgrade(config, "head")

    with owner.connect() as connection:
        forced = set(connection.execute(text(
            "select relname from pg_class where relrowsecurity and relforcerowsecurity"
        )).scalars())

    assert forced == set(WORKSPACE_SCOPED), (
        f"migrated schema protects {sorted(forced)}, but WORKSPACE_SCOPED is "
        f"{sorted(WORKSPACE_SCOPED)} — missing: {sorted(set(WORKSPACE_SCOPED) - forced)}"
    )
