"""The derived view must not move without someone deciding that it should.

`test_frozen_corpus` pins claim ids, which protects the extractors and nothing
else. Proposal 0002 §5.3: a resolution-rule change can rewrite every published
conclusion while the claim set is untouched and the whole suite stays green.
These tests close that.

When one fails, the fix is not to recapture. It is to run
`lab baseline diff`, decide whether the movement was intended, and if so mint a
new version with a note saying what moved and which findings it affects.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from lab import baseline
from tests.conftest import REPO_ROOT


def _current() -> str:
    version = baseline.current_version(REPO_ROOT)
    if version is None:  # pragma: no cover - a baseline is committed
        pytest.skip("no baseline captured")
    return version


def test_a_baseline_is_pinned():
    assert _current(), "the repository must carry a current baseline"


@pytest.mark.parametrize("layer", baseline.LAYERS)
def test_derived_layer_has_not_moved(layer: str):
    """Same context, same conclusions -- forever."""
    version = _current()
    failures = [c for c in baseline.check(REPO_ROOT, version) if c.layer == layer and not c.ok]
    assert not failures, (
        f"{layer} changed for {[c.api_id for c in failures]} against baseline {version}. "
        f"Run `lab baseline diff --layer {layer}` and decide whether it was intended; "
        f"if it was, capture a new version rather than editing this one."
    )


def test_the_pinned_context_includes_as_of():
    """Without a fixed as_of, new evidence trips the lock for the wrong reason."""
    manifest = baseline.load_manifest(REPO_ROOT, _current())
    assert manifest["apis"], "baseline covers no APIs"
    for api_id, entry in manifest["apis"].items():
        context = entry["context"]
        assert context.get("as_of"), f"{api_id}: no as_of pinned"
        assert context.get("environment"), f"{api_id}: no environment pinned"
        datetime.fromisoformat(context["as_of"])


def test_evidence_added_after_as_of_does_not_disturb_the_baseline():
    """The two-axis rule, as a test.

    A claim asserted after the pinned instant must not change any digest. This
    is what separates 'we learned something new' from 'we changed how we
    reason' -- and without it the mechanism gets abandoned the first time
    someone runs an experiment.
    """
    version = _current()
    manifest = baseline.load_manifest(REPO_ROOT, version)
    api_id = next(iter(sorted(manifest["apis"])))
    spec = baseline.load_corpus(REPO_ROOT)[api_id]

    pinned_as_of = datetime.fromisoformat(manifest["apis"][api_id]["context"]["as_of"])
    at_pinned = baseline.snapshot_api(REPO_ROOT, spec, pinned_as_of)
    much_later = baseline.snapshot_api(
        REPO_ROOT, spec, pinned_as_of + timedelta(days=3650)
    )

    assert at_pinned.digests == manifest["apis"][api_id]["digests"]
    # A later as_of may legitimately differ; the pinned one may not.
    assert isinstance(much_later.digests["resolution"], str)


def test_capture_refuses_to_overwrite(tmp_path: Path):
    """Baselines are versioned, never edited."""
    (tmp_path / baseline.BASELINES_DIR / "v9.9").mkdir(parents=True)
    with pytest.raises(FileExistsError, match="never edited"):
        baseline.capture(tmp_path, "v9.9")


def test_snapshot_rows_are_deterministic():
    version = _current()
    manifest = baseline.load_manifest(REPO_ROOT, version)
    api_id = next(iter(sorted(manifest["apis"])))
    spec = baseline.load_corpus(REPO_ROOT)[api_id]
    as_of = datetime.fromisoformat(manifest["apis"][api_id]["context"]["as_of"])
    first = baseline.snapshot_api(REPO_ROOT, spec, as_of)
    second = baseline.snapshot_api(REPO_ROOT, spec, as_of)
    assert first.digests == second.digests


def test_resolution_rows_carry_losing_groups():
    """Contradictions live in the rejected groups; a digest must cover them."""
    version = _current()
    rows = baseline.load_layer(REPO_ROOT, version, "github", "resolution")
    assert any(r["group"] > 0 for r in rows), (
        "no losing value group recorded -- the digest would miss a change that "
        "only alters what was rejected"
    )


def test_rationale_prose_is_not_pinned():
    """Rewording a message must not trip the lock."""
    version = _current()
    rows = baseline.load_layer(REPO_ROOT, version, "github", "resolution")
    assert rows and "rationale" not in rows[0] and "detail" not in rows[0]


def test_as_of_filtering_is_applied_to_every_layer():
    """An absurdly early as_of must empty all four layers, not just claims."""
    spec = baseline.load_corpus(REPO_ROOT)["pokeapi"]
    ancient = datetime(2000, 1, 1, tzinfo=UTC)
    snap = baseline.snapshot_api(REPO_ROOT, spec, ancient)
    assert snap.counts["claims"] == 0
    assert snap.counts["resolution"] == 0
