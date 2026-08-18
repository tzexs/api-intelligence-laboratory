"""The slice of ``evidence/`` the research phases measured.

Phases 3.4 to 3.7 are measurements: they assert that Open Charge Map's ``/poi``
was called exactly twice, that 88 endpoints have a recorded 200, that one
comparison in 113 is usable. Every one of those numbers is a statement about a
specific body of recorded evidence -- the tree as it stood at the Phase 3.2
checkpoint, which is committed and does not move.

The tree itself *does* move. The workbench records a run every time somebody
executes an endpoint, into the same ``evidence/<api>/<run>/`` layout, which is
correct: a product run is evidence exactly as a research run is, and sending it
somewhere else would split the record of what this laboratory has called.

Those two facts collide. The experiments read the live directory, so ordinary
product use changes the numbers they were written to pin, and an afternoon of
clicking around turns eight passing measurements into eight failures that
describe nothing.

The fix is to say which evidence an experiment is about, and runs already carry
that: a run directory is named ``run-<UTC timestamp>Z``, so "the evidence the
research measured" is "the runs recorded before the checkpoint". One constant,
and the experiments stop measuring a moving target.

This is deliberately *not* a claim that later evidence is worse. It is newer, and
a measurement pinned to a superset of what it was written against is not the same
measurement. Re-running a phase against a wider snapshot is a real thing to want;
doing it by accident is not.
"""

from __future__ import annotations

from collections.abc import Iterable
from pathlib import Path

#: The boundary. Sits between the last run committed in the Phase 3.2 checkpoint
#: (``run-20260816T181140Z``) and the first recorded by product use afterwards.
#: A run named on or after this is not part of what the research phases measured.
#:
#: Moving this forward is how a phase gets re-run against newer evidence, and it
#: is a deliberate act with a diff: every count in Phases 3.4-3.7 is expected to
#: move with it, and any that does not is worth understanding.
SNAPSHOT_CUTOFF = "run-20260817T000000Z"


def in_snapshot(run: Path | str) -> bool:
    """Whether this run belongs to the evidence the research phases measured."""
    name = run.name if isinstance(run, Path) else str(run)
    return name < SNAPSHOT_CUTOFF


def snapshot_runs(api_dir: Path) -> list[Path]:
    """Run directories under one API, research-era only, in recorded order."""
    if not api_dir.exists():
        return []
    return sorted(p for p in api_dir.iterdir() if p.is_dir() and in_snapshot(p))


def filter_snapshot(runs: Iterable[Path]) -> list[Path]:
    return sorted(p for p in runs if in_snapshot(p))
