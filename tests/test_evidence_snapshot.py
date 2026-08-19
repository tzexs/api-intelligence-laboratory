"""The boundary between evidence the research measured and evidence since.

Phases 3.4 to 3.7 assert exact counts over ``evidence/``. The workbench writes
into that same tree every time somebody executes an endpoint -- correctly, since
a product run is evidence exactly as a research run is. Without a boundary, an
afternoon of ordinary product use turns those measurements into failures that
describe nothing.

This file guards the boundary. If it goes, the phases start measuring a moving
target again and the next person to use the workbench finds eight red tests with
no idea why.
"""

from __future__ import annotations

from pathlib import Path

from tests.conftest import REPO_ROOT
from tests.evidence_snapshot import SNAPSHOT_CUTOFF, in_snapshot, snapshot_runs


def test_the_cutoff_separates_research_evidence_from_product_evidence():
    """Named by UTC timestamp, so the boundary is a string comparison."""
    # The last run committed in the Phase 3.2 checkpoint.
    assert in_snapshot("run-20260816T181140Z")
    # Recorded afterwards, by using the product.
    assert not in_snapshot("run-20260818T001236Z")
    assert not in_snapshot(SNAPSHOT_CUTOFF)  # the boundary itself is excluded


def test_snapshot_runs_filters_and_orders(tmp_path: Path):
    for name in ("run-20260101T000000Z", "run-20260816T181140Z",
                 "run-20260818T001236Z", "run-20991231T235959Z"):
        (tmp_path / name).mkdir()
    (tmp_path / "not-a-run.txt").write_text("x", encoding="utf-8")

    kept = [p.name for p in snapshot_runs(tmp_path)]
    assert kept == ["run-20260101T000000Z", "run-20260816T181140Z"]
    assert snapshot_runs(tmp_path / "absent") == []


def test_every_experiment_that_measures_the_tree_reads_the_snapshot():
    """The guard that keeps the boundary from being quietly removed.

    Each of these files asserts counts over ``evidence/``. Reading the directory
    directly is what made product use break them, so reading it directly is what
    this refuses.
    """
    measuring = (
        "test_repeated_runtime_evidence.py",
        "test_structural_containment.py",
        "test_identifier_evidence.py",
        "test_cross_call_identifier_stability.py",
    )
    for name in measuring:
        source = (REPO_ROOT / "tests" / name).read_text("utf-8")
        assert "from tests.evidence_snapshot import" in source, name
        # No unfiltered scan of run directories survives.
        assert "iterdir() if p.is_dir()):" not in source.replace(
            "for api_dir in sorted(p for p in (REPO_ROOT / \"evidence\").iterdir() "
            "if p.is_dir()):", ""), name


def test_the_research_tree_is_not_empty_at_the_cutoff():
    """A cutoff that excluded everything would make every phase vacuously pass."""
    evidence = REPO_ROOT / "evidence"
    if not evidence.exists():  # pragma: no cover - the tree is committed
        return
    total = sum(len(snapshot_runs(api)) for api in evidence.iterdir() if api.is_dir())
    assert total > 150, f"only {total} research runs survive the cutoff"
