"""Handing a run to somebody else to execute.

The point is not throughput. It is that ``bench run`` and the workbench both
execute inline today, so an API that takes ninety seconds to answer is ninety
seconds of a blocked request — and a scheduled run has nowhere to be scheduled
*to*. The queue is what makes `run.status` mean something: `queued` and
`running` become different facts, and a run that never started is representable.

**The record stays in PostgreSQL.** Redis holds the pending ids; the truth about
a run is its row. That ordering matters: if Redis is lost, the queue is empty
and the rows are still there to be re-enqueued. The reverse — the queue knowing
about work the database has never heard of — would be unrecoverable.

**Nothing here executes anything.** It hands out ids. The worker that claims one
and runs it lives with the runner, which already knows how to execute safely,
under a budget, allowlisted and redacted. Putting execution in the queue module
would be a second implementation of the safety policy.
"""

from __future__ import annotations

from collections import deque
from typing import Any

QUEUED = "queued"
RUNNING = "running"
SUCCEEDED = "succeeded"
FAILED = "failed"
CANCELLED = "cancelled"

#: The states a run can be in. `succeeded` is the default on the column because
#: every run recorded before the queue existed was over by the time it was
#: written — see `Run.status`.
STATUSES: frozenset[str] = frozenset({QUEUED, RUNNING, SUCCEEDED, FAILED, CANCELLED})

#: One list, named once. A second name for the same queue is how a worker ends
#: up waiting on work nobody is producing.
KEY = "forge:runs:queued"


class Queue:
    """Push an id, pop an id, say how many are waiting."""

    def push(self, run_id: int) -> None: ...
    def claim(self) -> int | None: ...
    def depth(self) -> int: ...
    def describe(self) -> str: ...


class InProcessQueue(Queue):
    """A deque. What runs when there is no Redis.

    Honest rather than useful: it exists so the code path is the same with and
    without Redis, and so tests do not need a server. A single process that
    restarts loses what it was holding, which is exactly why the run rows are
    the record and this is not.
    """

    def __init__(self) -> None:
        self._pending: deque[int] = deque()

    def push(self, run_id: int) -> None:
        self._pending.append(int(run_id))

    def claim(self) -> int | None:
        return self._pending.popleft() if self._pending else None

    def depth(self) -> int:
        return len(self._pending)

    def describe(self) -> str:
        return "in-process (nothing survives a restart; the run rows do)"


class RedisQueue(Queue):
    """A Redis list. Shared by every worker pointed at the same instance."""

    def __init__(self, cache: Any) -> None:
        # Takes the cache rather than a URL so there is one connection and one
        # place that decides where Redis is.
        self._client = cache._client  # noqa: SLF001 - same package, one owner
        self._label = cache.describe()

    def push(self, run_id: int) -> None:
        self._client.rpush(KEY, int(run_id))

    def claim(self) -> int | None:
        found = self._client.lpop(KEY)
        return int(found) if found is not None else None

    def depth(self) -> int:
        return int(self._client.llen(KEY))

    def describe(self) -> str:
        return f"{self._label}, list {KEY}"


def queue_for(cache: Any | None = None) -> Queue:
    """A Redis queue when the cache is Redis, an in-process one otherwise."""
    from lab.platform.cache import RedisCache, cache_for  # noqa: PLC0415

    cache = cache if cache is not None else cache_for()
    if isinstance(cache, RedisCache):
        return RedisQueue(cache)
    return InProcessQueue()


__all__ = [
    "CANCELLED", "FAILED", "KEY", "QUEUED", "RUNNING", "STATUSES", "SUCCEEDED",
    "InProcessQueue", "Queue", "RedisQueue", "queue_for",
]
