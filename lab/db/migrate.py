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
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from lab.db.engine import DatabaseUnavailable

#: Where the revisions are — beside this file, so an installed package carries
#: them and no working directory has to be right.
MIGRATIONS = Path(__file__).parent / "migrations"


def alembic_config(url: str | None = None) -> Any:
    """An Alembic ``Config`` that needs no ``alembic.ini``.

    ``url`` is optional because reading the revision graph needs none; running
    anything against a database does, and ``env.py`` refuses without one.
    """
    try:
        from alembic.config import Config  # noqa: PLC0415
    except ImportError as exc:  # pragma: no cover - depends on install
        raise DatabaseUnavailable(
            "the database extra is not installed: pip install -e '.[db]'"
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


__all__ = [
    "MIGRATIONS",
    "alembic_config",
    "current_revision",
    "has_tables",
    "head_revision",
    "stamp",
    "upgrade",
]
