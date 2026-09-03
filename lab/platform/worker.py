"""The run lifecycle: queued, claimed, finished.

The queue hands out ids. This is what makes an id mean something — the three
transitions a run can make, and the guarantee that a run is claimed exactly
once even when two workers ask at the same moment.

**The database is the record and the queue is a hint.** A run is `queued`
because its row says so, not because Redis is holding its id. That ordering is
what makes the system recoverable: losing Redis loses the pointer, and
:func:`requeue_stranded` finds the rows again. The reverse — a queue holding
work no row describes — could not be recovered from at all.

**Claiming is a conditional UPDATE, not a read-then-write.** Two workers popping
different ids is the common case; two workers racing on the same id is the one
that has to be impossible. ``UPDATE ... WHERE status = 'queued'`` returning zero
rows is how the loser finds out, and it costs one statement.

Nothing here sends a request. The runner already knows how to do that safely,
under a budget, allowlisted and redacted; a second implementation of the safety
policy is the thing worth not having.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from lab.platform.queue import FAILED, QUEUED, RUNNING, SUCCEEDED


def now() -> datetime:
    return datetime.now(UTC)


def enqueue(session: Any, queue: Any, run: Any) -> int:
    """Mark a run queued, write it, and hand its id to the queue.

    The row is flushed before the push, so the id the queue carries always
    describes a row that exists. Pushing first would let a worker claim an id
    the database has never heard of.
    """
    run.status = QUEUED
    run.queued_at = now()
    session.add(run)
    session.flush()
    queue.push(int(run.id))
    return int(run.id)


def claim(session: Any, queue: Any) -> Any | None:
    """Take the next run, or ``None``. Exactly one caller can win any given id.

    Skips ids whose row is no longer queued rather than stopping at the first
    one: a cancelled run leaves its id in the queue, and a worker that gave up
    on finding work because of one stale entry would be a worker that stops for
    good.
    """
    from sqlalchemy import update  # noqa: PLC0415

    from lab.db.models import Run  # noqa: PLC0415

    while (run_id := queue.claim()) is not None:
        taken = session.execute(
            update(Run)
            .where(Run.id == run_id, Run.status == QUEUED)
            .values(status=RUNNING, started_at=now())
        ).rowcount
        if taken:
            return session.get(Run, run_id)
    return None


def finish(session: Any, run: Any, *, error: str | None = None) -> None:
    """Close a run out. ``error`` is what decides which way, not a flag.

    A caller that had to pass both a status and an error could pass a status of
    succeeded and an error, and something would have to decide which was true.
    """
    run.status = FAILED if error else SUCCEEDED
    run.error = (error or None) and str(error)[:2000]
    run.finished_at = now()
    session.add(run)


def requeue_stranded(session: Any, queue: Any, *, older_than_seconds: int = 900) -> int:
    """Put back the runs a worker took and never finished. Returns how many.

    A worker that dies mid-run leaves its row `running` forever, and no queue
    entry to find it by. This is the sweep that notices — and the reason the row
    is the record rather than the queue.

    Deliberately time-based rather than heartbeat-based: a heartbeat is a second
    thing that can be wrong, and fifteen minutes of a stuck run is cheaper than
    a lease protocol nobody has needed yet.
    """
    from datetime import timedelta  # noqa: PLC0415

    from sqlalchemy import select  # noqa: PLC0415

    from lab.db.models import Run  # noqa: PLC0415

    cutoff = now() - timedelta(seconds=older_than_seconds)
    stranded = list(session.execute(
        select(Run).where(Run.status == RUNNING, Run.started_at < cutoff)
    ).scalars())
    for run in stranded:
        run.status = QUEUED
        run.queued_at = now()
        run.started_at = None
        queue.push(int(run.id))
    return len(stranded)


def describe(run: Any) -> str:
    """What a worker should say it is about to do, in one line."""
    what = run.plan_key or run.saved_request_key or run.api_key or "?"
    return f"run {run.run_key} · {what} · trigger={run.trigger}"


__all__ = ["claim", "describe", "enqueue", "finish", "now", "requeue_stranded"]
