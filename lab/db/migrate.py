"""The migrations, runnable from Python — which is what makes ``bench db upgrade`` exist.

``alembic upgrade head`` from a shell needs three things lined up, and nothing
checks any of them: a working directory holding ``alembic.ini``,
``LAB_DATABASE_URL`` in the environment, and Alembic on the path. An installed
package has none of them by default, so the operator with a database that
already holds rows — the one person who must not run ``create_all`` — was left
to reconstruct the incantation. This module is the same Alembic, pointed at the
same revisions, resolving the database the way every other command does.

**Not a second place to configure the database.** :func:`alembic_config` hands
the URL to ``env.py`` through ``config.attributes``; the shell path keeps
working unchanged, and a database is still named in one place.

**One path to a schema.** :func:`ensure_schema` is what the application, the
account store and ``bench db init`` all call, and it does one of three things:
brings an empty database to head, leaves a current one alone, or refuses. The
refusals are the point. ``create_all`` used to run at every start and on every
account operation, on PostgreSQL as much as on a laptop file, adding whatever
table the models had grown and saying nothing about a column that had changed
— so a deployment's schema was whatever the last process to start happened to
believe. Now a database that is behind, or that was built before the chain
existed, is named as such and the command that fixes it is in the message. A
laptop file is the one exception: it is a mirror, so being behind is corrected
in place rather than refused.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from lab.db.engine import DatabaseUnavailable, bypasses_row_level_security

log = logging.getLogger("lab.db")

#: Where the revisions are — beside this file, so an installed package carries
#: them and no working directory has to be right.
MIGRATIONS = Path(__file__).parent / "migrations"

#: The first revision: the schema as `bench db init` produced it the day the
#: chain began. Named so a test can build "a database from that day".
BASELINE = "e0b7bfd6e264"


def alembic_config(url: str | None = None) -> Any:
    """An Alembic ``Config`` that needs no ``alembic.ini``.

    ``url`` is optional because reading the revision graph needs none; running
    anything against a database does, and ``env.py`` refuses without one.
    """
    try:
        from alembic.config import Config  # noqa: PLC0415
    except ImportError as exc:  # pragma: no cover - depends on install
        raise DatabaseUnavailable(
            "SQLAlchemy is not installed: run `uv sync` (the app group carries it)"
        ) from exc
    config = Config()
    config.set_main_option("script_location", str(MIGRATIONS))
    if url:
        config.attributes["url"] = url
    return config


def head_revision() -> str:
    """The one revision a migrated database should be at.

    Refuses if the chain has branched: two heads means two people added a
    revision without seeing each other's, and ``upgrade head`` would refuse
    anyway. Better to say so by name than to let Alembic say it by traceback.
    """
    from alembic.script import ScriptDirectory  # noqa: PLC0415

    heads = ScriptDirectory.from_config(alembic_config()).get_heads()
    if len(heads) != 1:
        raise RuntimeError(
            f"the migration chain has {len(heads)} heads ({', '.join(heads)}); "
            "merge them before upgrading anything"
        )
    return heads[0]


def current_revision(engine: Any) -> str | None:
    """Where this database is, or ``None`` when Alembic has never touched it."""
    from alembic.runtime.migration import MigrationContext  # noqa: PLC0415

    with engine.connect() as connection:
        heads = MigrationContext.configure(connection).get_current_heads()
    return ", ".join(heads) or None


def has_tables(engine: Any) -> bool:
    """Whether anything is in there — the question ``upgrade`` has to ask first.

    A database ``create_all`` built has every table and no revision. Alembic
    would read that as empty and try to create what exists, so the two states
    "nothing yet" and "built another way" have to be told apart before running.
    """
    from sqlalchemy import inspect  # noqa: PLC0415

    return bool(set(inspect(engine).get_table_names()) - {"alembic_version"})


def upgrade(url: str, revision: str = "head") -> None:
    """Run every revision between where the database is and ``revision``."""
    from alembic import command  # noqa: PLC0415

    command.upgrade(alembic_config(url), revision)


def stamp(url: str, revision: str = "head") -> None:
    """Record that the database is at ``revision`` without running anything."""
    from alembic import command  # noqa: PLC0415

    command.stamp(alembic_config(url), revision)


def downgrade(url: str, revision: str = "base") -> None:
    """Walk the chain backwards. CI's business, mostly: a downgrade nobody has
    run is a downgrade that does not work, and the first one here did not."""
    from alembic import command  # noqa: PLC0415

    command.downgrade(alembic_config(url), revision)


# ---------------------------------------------------------------------------
# One path to a schema
# ---------------------------------------------------------------------------

EMPTY = "empty"
CURRENT = "current"
BEHIND = "behind"
UNVERSIONED = "unversioned"
UNKNOWN = "unknown"


@dataclass(frozen=True)
class SchemaState:
    """What a database looked like, and what :func:`ensure_schema` did about it."""

    dialect: str
    head: str
    #: Revision before anything ran; ``None`` when Alembic had never touched it.
    revision: str | None
    #: Whether any table besides ``alembic_version`` existed.
    populated: bool
    #: One of the five states above.
    status: str
    #: What was done: ``"created"``, ``"upgraded"``, ``"stamped"`` or ``"nothing"``.
    action: str = "nothing"
    #: Set on PostgreSQL when the connecting role ignores every policy.
    bypasses_isolation: bool = False
    #: For an unversioned database only: how many ways its schema differs from
    #: the current models, by autogenerate's comparison. Zero means stamping it
    #: head records a fact; anything else means it would record a guess.
    differences: int | None = None

    def describe(self) -> str:
        head = f"head {self.head}"
        if self.action == "created":
            return f"created at {head}"
        if self.action == "upgraded":
            return f"upgraded {self.revision} -> {head}"
        if self.action == "stamped":
            return f"stamped at {head}: no revision, and the schema matched the models"
        if self.status == CURRENT:
            return f"at {head}"
        if self.status == UNVERSIONED:
            return f"no revision, {self.differences} difference(s) from the models, {head}"
        return f"{self.status} ({self.revision or 'no revision'}), {head}"


class SchemaOutOfDate(DatabaseUnavailable):
    """The database exists and is not at head, and this process may not fix it."""


def inspect_schema(engine: Any) -> SchemaState:
    """Where a database stands relative to the code, without touching it."""
    from alembic.script import ScriptDirectory  # noqa: PLC0415
    from alembic.script.revision import ResolutionError  # noqa: PLC0415

    head = head_revision()
    revision = current_revision(engine)
    populated = has_tables(engine)
    if revision == head:
        status = CURRENT
    elif revision is None:
        status = UNVERSIONED if populated else EMPTY
    else:
        try:
            ScriptDirectory.from_config(alembic_config()).get_revision(revision)
            status = BEHIND
        except ResolutionError:
            status = UNKNOWN
    return SchemaState(
        dialect=engine.dialect.name,
        head=head,
        revision=revision,
        populated=populated,
        status=status,
        bypasses_isolation=bypasses_row_level_security(engine),
        differences=differences(engine) if status == UNVERSIONED else None,
    )


def differences(engine: Any) -> int:
    """How far a schema is from the models — what `alembic check` counts.

    Reflection against the metadata, which on PostgreSQL is exactly the CI
    gate and on SQLite turns out to be clean too: a fresh ``create_all`` file
    and a fresh migrated one both come back at zero, which is what makes it
    safe to stamp the first as the second.
    """
    from alembic.autogenerate import compare_metadata  # noqa: PLC0415
    from alembic.runtime.migration import MigrationContext  # noqa: PLC0415

    from lab.db.models import Base  # noqa: PLC0415

    with engine.connect() as connection:
        context = MigrationContext.configure(
            connection, opts={"compare_type": True, "render_as_batch": True}
        )
        return len(compare_metadata(context, Base.metadata))


def unversioned_advice(state: SchemaState, url: str) -> str:
    """What to do about tables with no revision, said once for every caller."""
    shown = _shown(url)
    sqlite = state.dialect == "sqlite"
    opening = (
        f"{shown} has tables and no migration revision: it was built by `create_all`, "
        "before the migrations existed."
    )
    if state.differences == 0:
        return (
            f"{opening} Its schema matches the current models, so `bench db stamp head` "
            "records a fact rather than a guess; run that, then `bench db upgrade`."
        )
    aside = (
        "It is a mirror: move the file aside and the next start rebuilds it at head "
        "(accounts and telemetry in it are lost)."
        if sqlite
        else "Find the revision its schema does match, record it with `bench db stamp "
        "<revision>`, and then `bench db upgrade`."
    )
    return (
        f"{opening} Its schema differs from the current models in {state.differences} "
        f"place(s), so stamping it head would be a lie. {aside}"
    )


def ensure_schema(engine: Any, url: str) -> SchemaState:
    """Bring an empty database to head; refuse to serve one that is out of date.

    ============  ==============================  ===============================
    state         SQLite                          PostgreSQL
    ============  ==============================  ===============================
    empty         migrated to head                migrated to head
    current       nothing                         nothing
    behind        migrated to head                refused: ``bench db upgrade``
    unversioned   stamped if it matches the       refused: ``bench db stamp``,
                  models, else refused: move it   and whether head is the truth
    unknown       refused: newer code made it     refused, the same
    ============  ==============================  ===============================

    A laptop file is corrected in place because it is a mirror: nothing in it
    is the record. A deployment is refused because the process that noticed
    the gap is not the one that should close it — that is an operator running
    a migration on purpose, once, and reading what it says. The one write a
    laptop file gets without asking is a stamp, and only when autogenerate
    finds nothing between its schema and the models: that records a fact.
    """
    from dataclasses import replace  # noqa: PLC0415

    state = inspect_schema(engine)
    sqlite = state.dialect == "sqlite"
    shown = _shown(url)

    if state.status == EMPTY:
        upgrade(url)
        return replace(state, action="created")
    if state.status == CURRENT:
        return state
    if state.status == BEHIND and sqlite:
        upgrade(url)
        return replace(state, action="upgraded")
    if state.status == BEHIND:
        raise SchemaOutOfDate(
            f"{shown} is at revision {state.revision} and the code expects "
            f"{state.head}. Run `bench db upgrade`; this process will not "
            "migrate a deployment on its own."
        )
    if state.status == UNVERSIONED and sqlite and state.differences == 0:
        stamp(url)
        return replace(state, action="stamped")
    if state.status == UNVERSIONED:
        raise SchemaOutOfDate(unversioned_advice(state, url))
    raise SchemaOutOfDate(
        f"{shown} is at revision {state.revision}, which this code does not know. "
        "It was made by newer code: check out the branch that made it, or "
        + ("move the file aside." if sqlite else "point LAB_DATABASE_URL elsewhere.")
    )


#: URLs this process has already settled. Once is enough: the check is a query
#: and the migration is not, and the account store asks on every operation.
_SETTLED: dict[str, SchemaState] = {}


def _schema_is_there(engine: Any) -> bool:
    """Whether this database actually has the schema. One catalogue lookup."""
    from sqlalchemy import inspect  # noqa: PLC0415

    try:
        return inspect(engine).has_table("app_setting")
    except Exception:  # pragma: no cover - an unreachable database is unsettled
        return False


def settle(engine: Any, url: str) -> SchemaState:
    """`ensure_schema`, once per database per process.

    The memo is keyed by the URL, and for SQLite a URL is a *path* -- which
    names a place, not a database. Delete the file and make another one there
    and the memo still says settled, so the new file never gets its schema and
    the next query fails on a missing table, a long way from the cause. So the
    memo is confirmed against the database before it is trusted: one lookup in
    the catalogue, against a connection that is about to be used anyway.
    """
    state = _SETTLED.get(url)
    if state is not None and not _schema_is_there(engine):
        state = None
        _SETTLED.pop(url, None)
    if state is None:
        state = ensure_schema(engine, url)
        _SETTLED[url] = state
        if state.bypasses_isolation:
            log.warning(
                "%s: the connecting role is a SUPERUSER or has BYPASSRLS, so the "
                "row-level security policies do not apply to it. Connect as a role "
                "with neither.",
                _shown(url),
            )
    return state


def settled_engine(root: Path):
    """The workspace's database with its schema settled, for code that writes rows.

    What :func:`lab.access.accounts.engine` did inline, named once so the
    account store and the Store's registry cannot drift on how a database is
    reached: ``LAB_DATABASE_URL`` when set, the SQLite file beside the workspace
    otherwise, and :func:`settle` once per process.
    """
    from lab.db.engine import database_url, engine_for  # noqa: PLC0415

    made = engine_for(root)
    settle(made, database_url(root))
    return made


def _shown(url: str) -> str:
    """The URL without its password. A message is a log line too."""
    from sqlalchemy.engine import make_url  # noqa: PLC0415

    return make_url(url).render_as_string(hide_password=True)


__all__ = [
    "BASELINE",
    "BEHIND",
    "CURRENT",
    "EMPTY",
    "MIGRATIONS",
    "UNKNOWN",
    "UNVERSIONED",
    "SchemaOutOfDate",
    "SchemaState",
    "alembic_config",
    "current_revision",
    "differences",
    "downgrade",
    "ensure_schema",
    "has_tables",
    "head_revision",
    "inspect_schema",
    "settle",
    "settled_engine",
    "stamp",
    "unversioned_advice",
    "upgrade",
]
