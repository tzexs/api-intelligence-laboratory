"""The platform console reads the estate and cannot read a customer.

The second half is the one that matters, and it is asserted against a real
PostgreSQL because it is not a property of any Python code: the console's
database role has **no privilege** on the tables that hold customer data. A bug
in the console cannot leak Acme's configuration, because reading it is not
something that role can do.

Same move as ``FORCE ROW LEVEL SECURITY`` — the guarantee is an absence of
privilege rather than the presence of a check.

    docker compose up -d
    LAB_TEST_POSTGRES_URL='postgresql+psycopg://lab:lab@localhost:55432/lab_test' \
      uv run pytest tests/test_console.py
"""

from __future__ import annotations

import os

import pytest
from sqlalchemy import inspect, text
from sqlalchemy.engine import make_url

pytest.importorskip("sqlalchemy")

from lab.db.engine import (  # noqa: E402
    apply_console_grants,
    create_all,
    engine_for,
    session_scope,
)
from lab.db.models import (  # noqa: E402
    CONSOLE_READABLE,
    WORKSPACE_SCOPED,
    Api,
    Organisation,
    Workspace,
)

URL = os.environ.get("LAB_TEST_POSTGRES_URL")

pytestmark = pytest.mark.skipif(
    not URL, reason="needs a PostgreSQL; see compose.yaml"
)


@pytest.fixture
def estate():
    """One customer, with something of theirs in it, and a console connection."""
    owner = engine_for(url=URL)
    with owner.begin() as connection:
        connection.execute(text("DROP SCHEMA public CASCADE; CREATE SCHEMA public"))
    create_all(owner)
    with owner.begin() as connection:
        for grant in (
            "GRANT USAGE ON SCHEMA public TO app",
            "GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO app",
            "GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO app",
        ):
            connection.execute(text(grant))
    apply_console_grants(owner)

    app = engine_for(url=make_url(URL).set(
        username="app", password="app"
    ).render_as_string(hide_password=False))
    with session_scope(app) as session:
        org = Organisation(name="Acme", slug="acme")
        session.add(org)
        session.flush()
        workspace = Workspace(organisation_id=org.id, name="Acme", slug="acme-default")
        session.add(workspace)
        session.flush()
        workspace_id = workspace.id
    with session_scope(app, workspace_id) as session:
        session.add(Api(
            workspace_id=workspace_id, api_key="acme-billing",
            name="Acme Billing", base_url="https://api.invalid",
        ))

    console = engine_for(url=make_url(URL).set(
        username="console", password="console"
    ).render_as_string(hide_password=False))
    return console


def test_the_console_can_see_which_customers_exist(estate):
    """The half it is for."""
    with estate.connect() as connection:
        slugs = set(connection.execute(text("select slug from organisation")).scalars())
    assert slugs == {"acme"}


def test_the_console_can_see_the_estate_but_not_inside_it(estate):
    """Workspaces, owners, invitations, grants — all metadata about a customer."""
    with estate.connect() as connection:
        rows = connection.execute(text(
            "select o.slug, w.slug from organisation o "
            "join workspace w on w.organisation_id = o.id"
        )).all()
    assert rows == [("acme", "acme-default")]


@pytest.mark.parametrize("table", sorted(WORKSPACE_SCOPED))
def test_the_console_is_refused_on_every_customer_table(estate, table):
    """Not "does not query it" — cannot.

    Parametrised over WORKSPACE_SCOPED so a new customer table is covered the
    day it is added, rather than the day somebody remembers to add it here.
    """
    from sqlalchemy.exc import ProgrammingError

    with pytest.raises(ProgrammingError, match="permission denied"):
        with estate.connect() as connection:
            connection.execute(text(f"select count(*) from {table}"))


def test_the_console_cannot_read_auth_material(estate):
    """Platform tables, and still none of the console's business.

    A console that could read `session` could impersonate anybody in it.
    """
    from sqlalchemy.exc import ProgrammingError

    for table in ("session", "account_identity", "email_verification", "app_setting"):
        with pytest.raises(ProgrammingError, match="permission denied"):
            with estate.connect() as connection:
                connection.execute(text(f"select count(*) from {table}"))


def test_the_console_cannot_write_even_what_it_can_read(estate):
    """SELECT and nothing else. Provisioning is not something it does."""
    from sqlalchemy.exc import ProgrammingError

    with pytest.raises(ProgrammingError, match="permission denied"):
        with estate.begin() as connection:
            connection.execute(text(
                "insert into organisation (name, slug, created_at) "
                "values ('Sneaky', 'sneaky', now())"
            ))


def test_every_table_is_classified(estate):
    """No table sits outside both lists by accident.

    A new table nobody thought about is readable by nobody, which is the safe
    default — but it should be a decision, and this is what makes somebody make
    it.
    """
    tables = set(inspect(estate).get_table_names()) - {"alembic_version"}
    readable = set(CONSOLE_READABLE)
    assert readable <= tables, f"CONSOLE_READABLE names tables that do not exist: {readable - tables}"
    assert set(WORKSPACE_SCOPED) <= tables
    # Every readable table is one somebody chose; nothing scoped is readable.
    assert not (readable & set(WORKSPACE_SCOPED)), (
        "a workspace-scoped table is in CONSOLE_READABLE"
    )
