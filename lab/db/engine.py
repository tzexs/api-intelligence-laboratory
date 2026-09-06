"""Connecting, and scoping every session to exactly one workspace.

Two jobs, and the second is the important one.

**Where the database is.** ``LAB_DATABASE_URL`` when set; otherwise a SQLite
file beside the workspace. Absent configuration is not an error: nothing in
Forge API requires a database, so :func:`configured` answers "is there one" and
every caller is expected to work without.

**Who may see what.** :func:`session_scope` opens a transaction bound to one
workspace. On PostgreSQL it sets ``app.workspace_id`` and row-level security
does the filtering, which means a query that forgets the ``WHERE`` returns
nothing rather than everything — the failure mode points the safe way. SQLite has
no such thing, and this module says so out loud rather than letting somebody
believe a laptop file is enforcing tenancy.
"""

from __future__ import annotations

import os
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from lab.db.models import CONSOLE_READABLE, WORKSPACE_SCOPED, Base

#: SQLite file name, when no URL is configured. Beside the workspace it mirrors,
#: because that is the thing it is a mirror *of*.
DEFAULT_FILENAME = "workbench.db"


class DatabaseUnavailable(RuntimeError):
    """No database, or one that cannot be reached. Never silently ignored."""


def database_url(root: Path | None = None) -> str | None:
    """Where the database is, or ``None`` if this build has not been told."""
    configured_url = os.environ.get("LAB_DATABASE_URL")
    if configured_url:
        return configured_url
    if root is not None:
        return f"sqlite:///{(Path(root) / DEFAULT_FILENAME).resolve()}"
    return None


def configured(root: Path | None = None) -> bool:
    return database_url(root) is not None


def engine_for(root: Path | None = None, *, url: str | None = None, echo: bool = False):
    """An engine, or an explicit refusal.

    ``future=True`` semantics are the default in SQLAlchemy 2; what is worth
    setting here is ``pool_pre_ping``, so a connection that died while the
    workbench sat idle is discovered and replaced rather than raising in the
    middle of somebody's sync.
    """
    try:
        from sqlalchemy import create_engine  # noqa: PLC0415
    except ImportError as exc:  # pragma: no cover - depends on install
        raise DatabaseUnavailable(
            "SQLAlchemy is not installed: run `uv sync` (the app group carries it)"
        ) from exc

    target = url or database_url(root)
    if not target:
        raise DatabaseUnavailable(
            "no database is configured. Set LAB_DATABASE_URL, or pass a workspace "
            "root to use a SQLite file beside it."
        )
    made = create_engine(target, echo=echo, pool_pre_ping=True, future=True)

    if made.dialect.name == "sqlite":
        from sqlalchemy import event  # noqa: PLC0415

        @event.listens_for(made, "connect")
        def _sqlite_pragmas(connection, _record):  # pragma: no cover - driver
            """Three settings that make SQLite behave like the real database.

            ``foreign_keys`` — off by default, per connection, which means every
            ``ON DELETE SET NULL`` in the models is silently a no-op on a laptop
            and enforced in production. The worst possible split, because what
            differs is what happens to *evidence* when the thing that produced
            it is deleted.

            ``journal_mode=WAL`` and ``busy_timeout`` — SQLite takes one writer
            at a time, and this process has two: a request recording what
            somebody typed, and the background thread mirroring the workspace.
            Without these the loser of that race fails instantly and the write
            is simply gone; a swallowed telemetry insert is exactly the kind of
            silent loss that makes a measurement untrustworthy. With them it
            waits its turn.
            """
            cursor = connection.cursor()
            cursor.execute("PRAGMA foreign_keys=ON")
            cursor.execute("PRAGMA journal_mode=WAL")
            cursor.execute("PRAGMA busy_timeout=10000")
            cursor.close()

    return made


def supports_row_level_security(engine: Any) -> bool:
    """Whether isolation can be enforced by the database rather than by us."""
    return engine.dialect.name == "postgresql"


def bypasses_row_level_security(engine: Any) -> bool:
    """Whether the connecting role ignores row security no matter what we write.

    There are three exemptions from row-level security and ``FORCE`` only closes
    one of them:

    ``owner``
        Closed by ``FORCE ROW LEVEL SECURITY``, which
        :func:`apply_row_level_security` sets.
    ``SUPERUSER``
        **Not closeable.** A superuser ignores every policy on every table.
    ``BYPASSRLS``
        **Not closeable.** Same.

    So the most careless connection string possible — the cluster's bootstrap
    superuser, which is what most quick-start instructions hand you — has no
    isolation at all, however carefully the policies were written. Nothing in
    the schema can detect that; only asking the database can, which is what this
    does. Callers are expected to say so out loud rather than assume.
    """
    if not supports_row_level_security(engine):
        return False
    from sqlalchemy import text  # noqa: PLC0415

    with engine.connect() as connection:
        row = connection.execute(text(
            "select rolsuper or rolbypassrls from pg_roles "
            "where rolname = current_user"
        )).scalar()
    return bool(row)


#: The workspace an event belongs to when nothing else does.
#:
#: ``input_event.workspace_id`` is the column row-level security filters on, and
#: an isolation column cannot be NULL: ``NULL = 42`` is NULL rather than false,
#: so a NULL-workspace row is invisible to every scoped query and — once the
#: policy is enforced — rejected on insert too. The alternative, a policy branch
#: for ``workspace_id IS NULL``, makes those rows visible to *every* tenant,
#: which is only safe if they can never carry tenant data. They can: an event
#: recorded before ``bench db sync`` has run still holds the URL somebody typed.
#:
#: So "unattributed" is a workspace rather than an absence. That is deliberately
#: a different idiom from ``run.project_id``, where NULL does mean unattributed —
#: the difference is that this column is the one tenancy is enforced on.
UNATTRIBUTED_SLUG = "system-unattributed"

#: Looked up once per engine. Every recorded event would otherwise pay a SELECT.
_unattributed: dict[str, int] = {}


def ensure_unattributed_workspace(engine: Any) -> int:
    """Create the unattributed workspace if it is not there, and return its id."""
    from sqlalchemy import select  # noqa: PLC0415

    from lab.db.models import Workspace  # noqa: PLC0415

    with session_scope(engine) as session:
        found = session.execute(
            select(Workspace.id).filter_by(slug=UNATTRIBUTED_SLUG)
        ).scalar_one_or_none()
        if found is not None:
            return int(found)
        row = Workspace(name="Unattributed", slug=UNATTRIBUTED_SLUG)
        session.add(row)
        session.flush()
        return int(row.id)


def unattributed_workspace_id(engine: Any) -> int:
    key = str(engine.url)
    if key not in _unattributed:
        _unattributed[key] = ensure_unattributed_workspace(engine)
    return _unattributed[key]


def create_all(engine: Any) -> None:
    """Create the tables, and on PostgreSQL the policies that isolate them.

    A test fixture now, and the thing the baseline revision was taken from. It
    was ``bench db init`` and the workbench's first start until the migration
    chain existed; both go through :func:`lab.db.migrate.ensure_schema` today,
    because this adds a missing table and says nothing about a changed column.
    Kept so tests/test_tenancy.py can assert the two paths still agree about
    isolation, which autogenerate cannot see.
    """
    Base.metadata.create_all(engine)
    ensure_unattributed_workspace(engine)
    if supports_row_level_security(engine):
        apply_row_level_security(engine)


def apply_row_level_security(engine: Any) -> None:
    """One policy per workspace-scoped table. PostgreSQL only.

    ``app.workspace_id`` is set per transaction by :func:`session_scope`. A
    session that never sets it sees nothing at all, which is the correct
    behaviour for a query that has not said whose data it wants.

    **``FORCE``, not just ``ENABLE``, and that word is the whole thing.**
    ``ENABLE ROW LEVEL SECURITY`` exempts the table's *owner* from its own
    policies. An installation whose application connects with the role that ran
    ``bench db init`` — which is the obvious way to deploy this, and what a
    single ``LAB_DATABASE_URL`` invites — would therefore have every policy
    silently do nothing, and one customer would read another's rows. ``FORCE``
    removes the exemption, so a deployment that gets the roles wrong still fails
    closed.

    **``FORCE`` is necessary and not sufficient.** It closes the owner exemption
    and cannot touch the other two: a ``SUPERUSER`` or a ``BYPASSRLS`` role
    ignores every policy here, and no DDL can prevent that. The application must
    therefore connect as a role with neither — see
    :func:`bypasses_row_level_security`, which asks, and ``bench db init``, which
    says so in red when the answer is yes.

    The policy has no ``WITH CHECK`` of its own, so PostgreSQL uses ``USING`` for
    writes too: a session may only insert rows into the workspace it is scoped
    to. That is why :func:`~lab.db.sync.sync_workspace` opens a scoped
    transaction and why telemetry resolves :data:`UNATTRIBUTED_SLUG` before
    writing — both would otherwise be refused rather than leak.
    """
    from sqlalchemy import text  # noqa: PLC0415

    with engine.begin() as connection:
        for table in WORKSPACE_SCOPED:
            connection.execute(text(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY"))
            connection.execute(text(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY"))
            connection.execute(text(f"DROP POLICY IF EXISTS {table}_isolation ON {table}"))
            connection.execute(text(
                f"CREATE POLICY {table}_isolation ON {table} USING "
                f"(workspace_id = NULLIF(current_setting('app.workspace_id', true), '')"
                f"::bigint)"
            ))


def apply_console_grants(engine: Any, role: str = "console") -> None:
    """Give the console role SELECT on the estate, and nothing anywhere else.

    Revokes first, so running this after a table is added does not silently
    leave a grant somebody got from ``ALL TABLES`` earlier. The revoke is the
    important half: a console that gains read on a customer table by accident
    is exactly the failure this is built to make impossible, and a grant that
    only ever adds cannot prevent it.

    PostgreSQL only. On SQLite there are no roles, and the CLI says so out loud
    rather than letting anybody believe a laptop file is enforcing this.
    """
    from sqlalchemy import text  # noqa: PLC0415

    with engine.begin() as connection:
        connection.execute(text(f"REVOKE ALL ON ALL TABLES IN SCHEMA public FROM {role}"))
        connection.execute(text(f"GRANT USAGE ON SCHEMA public TO {role}"))
        for table in CONSOLE_READABLE:
            connection.execute(text(f"GRANT SELECT ON {table} TO {role}"))


@contextmanager
def session_scope(engine: Any, workspace_id: int | None = None) -> Iterator[Any]:
    """A transaction, bound to one workspace, committed or rolled back.

    The workspace is set on the *transaction* (``SET LOCAL``) rather than on the
    connection, so a pooled connection handed to the next request cannot carry
    somebody else's tenancy with it. That is the whole difference between an
    isolation rule and an isolation bug.
    """
    from sqlalchemy import text  # noqa: PLC0415
    from sqlalchemy.orm import Session as OrmSession  # noqa: PLC0415

    # `expire_on_commit=False` so a row read inside the block is still readable
    # after it: this is a mirror, callers routinely commit and then render what
    # they just wrote, and the alternative is a DetachedInstanceError raised by
    # the act of looking at a value that is already in memory.
    session = OrmSession(engine, future=True, expire_on_commit=False)
    try:
        if workspace_id is not None and supports_row_level_security(engine):
            session.execute(
                text("SELECT set_config('app.workspace_id', :value, true)"),
                {"value": str(workspace_id)},
            )
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()
