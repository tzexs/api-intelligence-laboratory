"""The run lifecycle, and the one race it has to lose correctly.

Two workers popping different ids is the ordinary case. Two workers racing on
the same id is the case that has to be impossible, and it is the reason claiming
is a conditional UPDATE rather than a read followed by a write.
"""

from __future__ import annotations

import pytest
from sqlalchemy import select

pytest.importorskip("sqlalchemy")

from lab.db.engine import create_all, engine_for, session_scope  # noqa: E402
from lab.db.models import Organisation, Run, Workspace  # noqa: E402
from lab.platform.queue import (  # noqa: E402
    FAILED,
    QUEUED,
    RUNNING,
    SUCCEEDED,
    InProcessQueue,
)
from lab.platform.worker import (  # noqa: E402
    claim,
    describe,
    enqueue,
    finish,
    now,
    requeue_stranded,
)


@pytest.fixture
def workspace(tmp_path):
    engine = engine_for(tmp_path)
    create_all(engine)
    with session_scope(engine) as session:
        org = Organisation(name="Acme", slug="acme")
        session.add(org)
        session.flush()
        row = Workspace(organisation_id=org.id, name="acme", slug="acme-ws")
        session.add(row)
        session.flush()
        return engine, row.id


def _run(workspace_id: int, key: str = "run-1", **kw) -> Run:
    return Run(
        workspace_id=workspace_id, api_key="github", run_key=key,
        trigger="scheduled", **kw,
    )


def test_a_queued_run_says_so_before_the_queue_knows(workspace):
    """The row is the record; the queue is a hint.

    Flushed before the push, so an id in the queue always describes a row that
    exists. Pushing first would let a worker claim an id the database has never
    heard of.
    """
    engine, wid = workspace
    queue = InProcessQueue()
    with session_scope(engine, wid) as session:
        run_id = enqueue(session, queue, _run(wid))
    assert queue.depth() == 1
    with session_scope(engine, wid) as session:
        stored = session.get(Run, run_id)
        assert stored.status == QUEUED
        assert stored.queued_at is not None
        assert stored.started_at is None


def test_claiming_moves_it_to_running(workspace):
    engine, wid = workspace
    queue = InProcessQueue()
    with session_scope(engine, wid) as session:
        enqueue(session, queue, _run(wid))
    with session_scope(engine, wid) as session:
        taken = claim(session, queue)
        assert taken is not None
        assert taken.status == RUNNING
        assert taken.started_at is not None


def test_only_one_claim_can_win(workspace):
    """The race, made to happen on purpose.

    Both workers are handed the same id — the second one's UPDATE matches no
    row, because the first already moved it off `queued`.
    """
    engine, wid = workspace
    queue = InProcessQueue()
    with session_scope(engine, wid) as session:
        run_id = enqueue(session, queue, _run(wid))

    # The same id in the queue twice is exactly what a redelivery looks like.
    queue.push(run_id)

    with session_scope(engine, wid) as session:
        first = claim(session, queue)
        assert first is not None
    with session_scope(engine, wid) as session:
        assert claim(session, queue) is None, "the same run was claimed twice"


def test_a_stale_id_does_not_stop_the_worker(workspace):
    """A cancelled run leaves its id behind. Work after it still gets found."""
    engine, wid = workspace
    queue = InProcessQueue()
    queue.push(999_999)  # no such row
    with session_scope(engine, wid) as session:
        real = enqueue(session, queue, _run(wid, "run-real"))
    with session_scope(engine, wid) as session:
        taken = claim(session, queue)
        assert taken is not None and taken.id == real


def test_an_empty_queue_claims_nothing(workspace):
    engine, wid = workspace
    with session_scope(engine, wid) as session:
        assert claim(session, InProcessQueue()) is None


def test_the_error_decides_the_status(workspace):
    """Not a flag beside a status, which could disagree with itself."""
    engine, wid = workspace
    with session_scope(engine, wid) as session:
        ok, bad = _run(wid, "run-ok"), _run(wid, "run-bad")
        session.add_all([ok, bad])
        session.flush()
        finish(session, ok)
        finish(session, bad, error="connection timeout")
        assert (ok.status, ok.error) == (SUCCEEDED, None)
        assert bad.status == FAILED
        assert bad.error == "connection timeout"
        assert ok.finished_at and bad.finished_at


def test_a_worker_that_died_gets_its_run_put_back(workspace):
    """Nothing else would ever notice.

    A row left `running` has no queue entry to find it by, which is why the row
    being the record rather than the queue is load-bearing rather than tidy.
    """
    engine, wid = workspace
    queue = InProcessQueue()
    with session_scope(engine, wid) as session:
        stranded = _run(wid, "run-stranded")
        stranded.status = RUNNING
        stranded.started_at = now().replace(year=2020)
        session.add(stranded)

    with session_scope(engine, wid) as session:
        assert requeue_stranded(session, queue) == 1
    assert queue.depth() == 1
    with session_scope(engine, wid) as session:
        back = session.execute(
            select(Run).filter_by(run_key="run-stranded")
        ).scalar_one()
        assert back.status == QUEUED
        assert back.started_at is None


def test_a_run_that_only_just_started_is_left_alone(workspace):
    """The sweep must not take work away from a worker that is doing it."""
    engine, wid = workspace
    queue = InProcessQueue()
    with session_scope(engine, wid) as session:
        busy = _run(wid, "run-busy")
        busy.status = RUNNING
        busy.started_at = now()
        session.add(busy)
    with session_scope(engine, wid) as session:
        assert requeue_stranded(session, queue) == 0
    assert queue.depth() == 0


def test_describe_says_what_it_is_about_to_do(workspace):
    engine, wid = workspace
    line = describe(_run(wid, "run-x", plan_key="nightly-load"))
    assert "run-x" in line and "nightly-load" in line and "scheduled" in line


# ---------------------------------------------------------------------------
# The command a container runs — Proposal 0013 step 7
# ---------------------------------------------------------------------------


def test_once_drains_what_is_there_and_stops(tmp_path, monkeypatch):
    """What `--once` has always promised, and what it now alone does."""
    from typer.testing import CliRunner

    from lab.bench.cli import app

    monkeypatch.setenv("LAB_WORKBENCH_ROOT", str(tmp_path))
    url = f"sqlite:///{(tmp_path / 'w.sqlite3').resolve()}"
    create_all(engine_for(tmp_path, url=url))

    result = CliRunner().invoke(
        app, ["queue", "work", "--once", "--root", str(tmp_path), "--url", url])
    assert result.exit_code == 0, result.output
    assert "0 run(s) this pass" in result.output


def test_without_once_an_idle_worker_waits_rather_than_exiting(tmp_path, monkeypatch):
    """The defect a container found: it drained and stopped either way.

    A worker that exits a second after starting looks healthy doing it, and the
    run that arrives a minute later waits for a platform to notice nothing is
    running. Idle means wait and look again; only `--once` returns.
    """
    import threading

    from typer.testing import CliRunner

    from lab.bench.cli import app

    monkeypatch.setenv("LAB_WORKBENCH_ROOT", str(tmp_path))
    url = f"sqlite:///{(tmp_path / 'w.sqlite3').resolve()}"
    create_all(engine_for(tmp_path, url=url))

    done = threading.Event()

    def run() -> None:
        CliRunner().invoke(
            app, ["queue", "work", "--poll", "0.05", "--root", str(tmp_path),
                  "--url", url])
        done.set()

    worker = threading.Thread(target=run, daemon=True)
    worker.start()
    # Long enough for several idle passes. If it returns, it stopped when it
    # should have waited — which is exactly the bug this pins.
    assert not done.wait(1.5), "the worker returned while idle instead of waiting"
