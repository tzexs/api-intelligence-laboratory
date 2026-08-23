"""Connecting, and scoping every session to exactly one workspace.

Two jobs, and the second is the important one.

**Where the database is.** ``LAB_DATABASE_URL`` when set; otherwise a SQLite
file beside the workspace. Absent configuration is not an error: nothing in the
laboratory requires a database, so :func:`configured` answers "is there one" and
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

from lab.db.models import WORKSPACE_SCOPED, Base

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
            "the database extra is not installed: pip install -e '.[db]'"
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


def create_all(engine: Any) -> None:
    """Create the tables, and on PostgreSQL the policies that isolate them.

    Deliberately not a migration tool. The schema is still moving; the moment it
    stops, this becomes the first Alembic revision and this function becomes a
    test fixture. Saying that here is better than shipping a migration directory
    that nobody has run twice.
    """
    Base.metadata.create_all(engine)
    if supports_row_level_security(engine):
        apply_row_level_security(engine)


def apply_row_level_security(engine: Any) -> None:
    """One policy per workspace-scoped table. PostgreSQL only.

    ``app.workspace_id`` is set per transaction by :func:`session_scope`. A
    session that never sets it sees nothing at all, which is the correct
    behaviour for a query that has not said whose data it wants.
    """
    from sqlalchemy import text  # noqa: PLC0415

    with engine.begin() as connection:
        for table in WORKSPACE_SCOPED:
            connection.execute(text(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY"))
            connection.execute(text(f"DROP POLICY IF EXISTS {table}_isolation ON {table}"))
            connection.execute(text(
                f"CREATE POLICY {table}_isolation ON {table} USING "
                f"(workspace_id = NULLIF(current_setting('app.workspace_id', true), '')"
                f"::bigint)"
            ))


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
