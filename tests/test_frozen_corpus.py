"""Development Corpus v0.1 is a regression baseline.

Mission section 16 wants previously-solved cases to keep working. This is the
cheapest possible version of that: the frozen APIs' claim sets are pinned by
digest, so any change to an extractor, a heuristic, or the claim identity
function shows up here rather than silently rewriting what Findings 0001 was
derived from.

When one of these fails, the fix is *not* to update the lock file reflexively.
It is to decide whether the change was intended, and if so to record what moved
and why -- the diff in conclusions is the interesting part.
"""

from __future__ import annotations

import hashlib
import json

import pytest

from lab.core.store import KnowledgeStore
from tests.conftest import REPO_ROOT

LOCK_PATH = REPO_ROOT / "docs" / "corpus" / "development-v0.1.lock.json"


def _lock() -> dict:
    if not LOCK_PATH.exists():  # pragma: no cover - lock is committed
        pytest.skip("development-v0.1.lock.json is absent")
    return json.loads(LOCK_PATH.read_text("utf-8"))


def _claim_digest(store: KnowledgeStore) -> str:
    return hashlib.sha256(
        "\n".join(sorted(c.id for c in store.claims)).encode()
    ).hexdigest()


# NOTE: the claim-set digest check that used to live here has moved to
# tests/test_baseline.py, which pins four layers (claims, resolution,
# capability, questions) against the *current* baseline rather than one layer
# against v0.1. v0.1 stays on disk untouched as the milestone-1 record, and the
# check below is the part no later baseline can replace: that the acquired
# bytes underneath those conclusions are still the same bytes.


@pytest.mark.parametrize("api_id", ["github", "pokeapi", "mock_provider"])
def test_frozen_source_artifacts_still_hash(api_id: str):
    """The bytes a frozen conclusion rests on must still be the same bytes."""
    lock = _lock()
    if api_id not in lock:  # pragma: no cover
        pytest.skip(f"{api_id} not in the lock file")
    store = KnowledgeStore(REPO_ROOT, api_id)
    if len(store.artifacts) == 0:  # pragma: no cover
        pytest.skip(f"{api_id} has no stored artifacts in this checkout")

    held = {a.id: a.sha256 for a in store.artifacts}
    for pinned in lock[api_id]["artifacts"]:
        assert held.get(pinned["id"]) == pinned["sha256"], (
            f"{api_id}: artifact {pinned['id']} ({pinned['uri']}) is missing or "
            f"its content changed"
        )
