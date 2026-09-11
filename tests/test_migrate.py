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

The first start migrates rather than ``create_all``, and the suite pays for it:
about thirty seconds across a few hundred application boots, 0.18 s each where
``create_all`` took 0.03. Accepted on 2026-09-06 as the price of one path. If it
grows, the escape is a fixture that copies an already-migrated file into each
test root, not a second way to build a schema.
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest
from typer.testing import CliRunner

pytest.importorskip("alembic")

from sqlalchemy import inspect  # noqa: E402

from lab.bench.cli import app  # noqa: E402
from lab.db.engine import create_all, engine_for  # noqa: E402
from lab.db.migrate import (  # noqa: E402
    BASELINE,
    MIGRATIONS,
    SchemaOutOfDate,
    alembic_config,
    current_revision,
    downgrade,
    ensure_schema,
    has_tables,
    head_revision,
    upgrade,
)
from lab.workbench.app import create_app  # noqa: E402

POSTGRES = os.environ.get("LAB_TEST_POSTGRES_URL")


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


def test_a_database_that_create_all_built_is_refused_and_told_to_stamp(tmp_path: Path):
    """Every database that existed before the chain was built by `create_all`.

    It has the tables and no revision, and a bare `upgrade` would try to create
    what is there. Refusing by name, with the next step in the message, is the
    difference between a supported path and an Alembic traceback — and the
    message says whether `stamp head` would be the truth, because autogenerate
    can count the differences.
    """
    create_all(engine_for(tmp_path))

    refused = _db("upgrade", "--root", str(tmp_path))

    assert refused.exit_code == 1
    assert "bench db stamp head" in refused.output
    assert "matches the current models" in refused.output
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


def test_downgrade_walks_all_the_way_back_and_up_again(tmp_path: Path):
    """A downgrade nobody runs is one that does not work.

    The first one in this chain dropped foreign keys by a name it had never
    given them, on every dialect, and nothing noticed because nothing ran it.
    CI does the same round trip on PostgreSQL.
    """
    url = f"sqlite:///{tmp_path / 'round.db'}"
    upgrade(url)
    engine = engine_for(url=url)

    downgrade(url)

    assert current_revision(engine) is None
    assert not has_tables(engine)
    upgrade(url)
    assert current_revision(engine) == head_revision()


def test_init_creates_from_nothing_and_refuses_anything_else(tmp_path: Path):
    first = _db("init", "--root", str(tmp_path))

    assert first.exit_code == 0, first.output
    assert "head" in first.output
    assert current_revision(engine_for(tmp_path)) == head_revision()

    again = _db("init", "--root", str(tmp_path))
    assert again.exit_code == 1
    assert "not empty" in again.output


# ---------------------------------------------------------------------------
# One path to a schema: what the application does at start
# ---------------------------------------------------------------------------


def test_the_application_migrates_an_empty_database_at_start(tmp_path: Path):
    """`create_all` used to run here. Now the first start is a migration."""
    create_app(tmp_path)

    assert current_revision(engine_for(tmp_path)) == head_revision()


def test_the_application_brings_a_laptop_file_forward(tmp_path: Path):
    """A SQLite file is a mirror: being behind is corrected, not refused."""
    upgrade(f"sqlite:///{tmp_path / 'workbench.db'}", BASELINE)

    create_app(tmp_path)

    assert current_revision(engine_for(tmp_path)) == head_revision()


def test_the_application_stamps_a_laptop_file_that_matches_the_models(tmp_path: Path):
    """Tables, no revision, and nothing between the schema and the models.

    Every laptop file from before the chain that was kept current by
    `create_all` looks like this. Stamping it head records a fact autogenerate
    just verified, so the first start after this change is not a refusal.
    """
    create_all(engine_for(tmp_path))

    app = create_app(tmp_path)

    assert app.state.schema.action == "stamped"
    assert current_revision(engine_for(tmp_path)) == head_revision()


def test_the_application_refuses_a_laptop_file_that_does_not_match(tmp_path: Path):
    """Tables, no revision, and a schema from some other day.

    Stamping this head would be a guess dressed as a fact, and every later
    migration would then skip a change the file never received. The message
    counts the differences so nobody has to take that on trust.
    """
    from sqlalchemy import text

    url = f"sqlite:///{tmp_path / 'workbench.db'}"
    upgrade(url, BASELINE)
    engine = engine_for(url=url)
    with engine.begin() as connection:
        connection.execute(text("DROP TABLE alembic_version"))

    with pytest.raises(SchemaOutOfDate) as refused:
        create_app(tmp_path)

    message = str(refused.value)
    assert "differs from the current models" in message
    assert "stamping it head would be a lie" in message
    assert "move the file aside" in message
    assert current_revision(engine) is None


@pytest.mark.skipif(not POSTGRES, reason="needs a PostgreSQL; see compose.yaml")
def test_a_deployment_that_is_behind_is_refused_rather_than_migrated():
    """The process that notices the gap is not the one that should close it."""
    from sqlalchemy import text

    owner = engine_for(url=POSTGRES)
    with owner.begin() as connection:
        connection.execute(text("DROP SCHEMA public CASCADE; CREATE SCHEMA public"))
    upgrade(POSTGRES, BASELINE)

    with pytest.raises(SchemaOutOfDate) as refused:
        ensure_schema(owner, POSTGRES)

    assert "bench db upgrade" in str(refused.value)
    assert current_revision(owner) == BASELINE
    assert "lab:***@" in str(refused.value) or "***" in str(refused.value)


@pytest.mark.skipif(not POSTGRES, reason="needs a PostgreSQL; see compose.yaml")
def test_a_deployment_without_a_revision_is_told_whether_head_is_the_truth():
    """`create_all` on PostgreSQL, yesterday. Refused — and told the stamp is safe."""
    from sqlalchemy import text

    owner = engine_for(url=POSTGRES)
    with owner.begin() as connection:
        connection.execute(text("DROP SCHEMA public CASCADE; CREATE SCHEMA public"))
    create_all(owner)

    with pytest.raises(SchemaOutOfDate) as refused:
        ensure_schema(owner, POSTGRES)

    message = str(refused.value)
    assert "matches the current models" in message
    assert "bench db stamp head" in message
    assert current_revision(owner) is None


def test_a_second_database_at_a_path_already_settled_gets_its_schema_too(tmp_path):
    """The schema memo names a path, and a path is not a database.

    `settle` runs `ensure_schema` once per database per process, remembering
    which it has done by URL -- and for SQLite a URL is a file path. Delete the
    file and make another one in its place and the memo still says settled, so
    the new file never gets its tables. The failure surfaces later, as a
    missing table in whatever query happens to run first, a long way from the
    cause.

    Not hypothetical: pytest numbers its temporary directories by counting the
    ones that exist, so a policy of removing them hands a later test a path an
    earlier test used -- which is how ten unrelated tests began failing
    together with no shared explanation.
    """
    from sqlalchemy import inspect

    from lab.db.engine import database_url
    from lab.db.migrate import _SETTLED, settled_engine

    engine = settled_engine(tmp_path)
    assert inspect(engine).has_table("app_setting")

    # The file is gone; the memo is not. Reached for directly because that is
    # the condition under test -- going through the filesystem would only be
    # testing that two files can share a name.
    engine.dispose()
    for leftover in tmp_path.glob("workbench.db*"):
        leftover.unlink()
    assert database_url(tmp_path) in _SETTLED

    again = settled_engine(tmp_path)
    assert inspect(again).has_table("app_setting"), (
        "the memo answered for a database that no longer exists"
    )


def test_revision_answers_where_a_database_is_and_whether_that_is_head(tmp_path: Path):
    """`bench db revision` is a question, not a change.

    The worker container asks it with `--quiet` before claiming a run: a worker
    that started against a half-migrated database would take work it cannot
    execute. Only the web role migrates, so this had to be askable without
    being able to answer by migrating.
    """
    url = f"sqlite:///{(tmp_path / 'w.sqlite3').resolve()}"

    empty = _db("revision", "--url", url)
    assert empty.exit_code == 1, empty.output
    assert "empty" in empty.output
    assert _db("revision", "--quiet", "--url", url).exit_code == 1

    assert _db("upgrade", "--url", url).exit_code == 0

    at_head = _db("revision", "--url", url)
    assert at_head.exit_code == 0, at_head.output
    assert "the schema is where the code expects it" in at_head.output
    assert _db("revision", "--quiet", "--url", url).exit_code == 0
    # Quiet means quiet: the exit code is the whole answer.
    assert _db("revision", "--quiet", "--url", url).output.strip() == ""


def test_serve_says_whether_isolation_applies_to_this_connection():
    """The property a multi-tenant deployment rests on, where the eye already is.

    It is logged as a warning too, but a warning in a stream nobody reads is a
    weak place for the one thing no amount of application code can detect from
    the inside — and the connection string most quick-start instructions hand
    you is exactly the one that breaks it.
    """
    from lab.bench.cli import isolation_line

    assert isolation_line(False) == "row-level security applies to this connection"

    said = isolation_line(True)
    # Loud, and it names both ways a role can be exempt: FORCE closes the owner
    # exemption and neither of these, which is why asking the database is the
    # only way to know.
    assert "NOT ENFORCED" in said
    assert "SUPERUSER" in said and "BYPASSRLS" in said
