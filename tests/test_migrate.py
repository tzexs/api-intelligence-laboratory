"""``bench db upgrade``: the migrations, with a supported way to apply them.

Before this command the repository shipped an Alembic chain and no path to it
that did not mean knowing the working directory, the environment variable and
the tool. Everything here runs on SQLite, because the claim is about the command
and not the dialect; that the migrated schema matches ``create_all`` on
PostgreSQL, row-level security included, is tests/test_tenancy.py's claim.

Running on SQLite is itself a claim nothing had made: CI applies the chain to
PostgreSQL only, and the first time it was pointed at a laptop file it stopped
at revision e22928a0731f with "Constraint must have a name" — batch mode needs
the foreign keys autogenerate had left anonymous. ``env.py`` promised one
revision for both; this file is what holds it to that.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from typer.testing import CliRunner

pytest.importorskip("alembic")

from sqlalchemy import inspect  # noqa: E402

from lab.bench.cli import app  # noqa: E402
from lab.db.engine import create_all, engine_for  # noqa: E402
from lab.db.migrate import MIGRATIONS, alembic_config, current_revision, head_revision  # noqa: E402


def _db(*args: str):
    return CliRunner().invoke(app, ["db", *args])


def test_upgrade_takes_an_empty_database_to_head(tmp_path: Path, monkeypatch):
    # From a directory with no alembic.ini in sight: the command has to carry
    # its own configuration, or an installed package could never run it.
    monkeypatch.chdir(tmp_path)

    result = _db("upgrade", "--root", str(tmp_path))

    assert result.exit_code == 0, result.output
    engine = engine_for(tmp_path)
    assert current_revision(engine) == head_revision()
    assert "app_user" in inspect(engine).get_table_names()
    assert "(head)" in result.output
    assert "an empty database" in result.output


def test_upgrade_is_idempotent(tmp_path: Path):
    assert _db("upgrade", "--root", str(tmp_path)).exit_code == 0

    again = _db("upgrade", "--root", str(tmp_path))

    assert again.exit_code == 0, again.output
    assert "nothing was run" in again.output


def test_upgrade_resolves_the_database_like_every_other_command(tmp_path: Path, monkeypatch):
    """`LAB_DATABASE_URL` wins over the file beside the workspace. One rule, everywhere."""
    named = tmp_path / "elsewhere.sqlite"
    monkeypatch.setenv("LAB_DATABASE_URL", f"sqlite:///{named}")

    assert _db("upgrade", "--root", str(tmp_path)).exit_code == 0

    assert named.exists()
    assert not (tmp_path / "workbench.db").exists()


def test_a_database_that_init_built_is_refused_and_told_to_stamp(tmp_path: Path):
    """Every database that exists today was built by `create_all`.

    It has the tables and no revision, and a bare `upgrade` would try to create
    what is there. Refusing by name, with the next step in the message, is the
    difference between a supported path and an Alembic traceback.
    """
    create_all(engine_for(tmp_path))

    refused = _db("upgrade", "--root", str(tmp_path))

    assert refused.exit_code == 1
    assert "bench db stamp head" in refused.output
    assert current_revision(engine_for(tmp_path)) is None  # nothing was touched

    stamped = _db("stamp", "head", "--root", str(tmp_path))
    assert stamped.exit_code == 0, stamped.output
    assert current_revision(engine_for(tmp_path)) == head_revision()

    accepted = _db("upgrade", "--root", str(tmp_path))
    assert accepted.exit_code == 0, accepted.output
    assert "nothing was run" in accepted.output


def test_the_revisions_travel_with_the_package():
    """`alembic.ini` says `%(here)s/lab/db/migrations`; the package says the same thing without an ini."""
    assert MIGRATIONS.is_dir()
    assert alembic_config().get_main_option("script_location") == str(MIGRATIONS)
    assert len(head_revision()) == 12
