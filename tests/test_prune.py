"""`bench db prune`: the retention policy on `input_field`, as a command.

Proposal 0005 asked how long the typed values are kept and weighed forever,
twelve months and ninety days. Twelve months, then only the counts, was decided
on 2026-09-06; this is what makes it true. The events stay — surface, action,
outcome, when — and the fields of events older than the cutoff go.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from typer.testing import CliRunner

pytest.importorskip("sqlalchemy")

from sqlalchemy import func, select, update  # noqa: E402

from lab.bench.cli import app  # noqa: E402
from lab.db.engine import engine_for, session_scope, unattributed_workspace_id  # noqa: E402
from lab.db.migrate import upgrade  # noqa: E402
from lab.db.models import InputEvent, InputField  # noqa: E402
from lab.db.telemetry import record_event  # noqa: E402


@pytest.fixture
def engine(tmp_path: Path):
    upgrade(f"sqlite:///{tmp_path / 'workbench.db'}")
    return engine_for(tmp_path)


def _prune(root: Path, *args: str):
    return CliRunner().invoke(app, ["db", "prune", *args, "--root", str(root)])


def _counts(engine) -> tuple[int, int]:
    with session_scope(engine) as session:
        events = session.execute(select(func.count()).select_from(InputEvent)).scalar_one()
        fields = session.execute(select(func.count()).select_from(InputField)).scalar_one()
    return events, fields


def _record(engine, *, days_ago: int, **fields) -> int:
    event_id = record_event(engine, surface="apis", action="create", fields=fields)
    assert event_id is not None
    with session_scope(engine, unattributed_workspace_id(engine)) as session:
        session.execute(
            update(InputEvent).where(InputEvent.id == event_id)
            .values(at=datetime.now(UTC) - timedelta(days=days_ago))
        )
    return event_id


def test_the_count_comes_first_and_deletes_nothing(tmp_path: Path, engine):
    _record(engine, days_ago=400, base_url="https://old.example", auth_mode="bearer")
    _record(engine, days_ago=3, base_url="https://new.example")
    before = _counts(engine)

    result = _prune(tmp_path)

    assert result.exit_code == 0, result.output
    assert "2 field(s) would go" in result.output
    assert "nothing was deleted" in result.output
    assert _counts(engine) == before


def test_apply_removes_the_old_values_and_keeps_every_event(tmp_path: Path, engine):
    old = _record(engine, days_ago=400, base_url="https://old.example", auth_mode="bearer")
    new = _record(engine, days_ago=3, base_url="https://new.example")

    result = _prune(tmp_path, "--apply")

    assert result.exit_code == 0, result.output
    assert "2 field(s) deleted" in result.output
    assert _counts(engine) == (2, 1)
    with session_scope(engine) as session:
        remaining = session.execute(select(InputField.event_id)).scalars().all()
        assert remaining == [new]
        assert session.get(InputEvent, old) is not None  # how often, how many: still answerable


def test_the_cutoff_is_a_choice(tmp_path: Path, engine):
    _record(engine, days_ago=40, base_url="https://forty.example")

    assert "0 field(s) would go" in _prune(tmp_path).output
    assert "1 field(s) would go" in _prune(tmp_path, "--older-than", "30").output
