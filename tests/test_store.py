"""The store's invariants. These are the ones the whole design rests on."""

from __future__ import annotations

from pathlib import Path

import pytest

from lab.core.claims import Claim, Subject
from lab.core.context import ValidityContext
from lab.core.evidence import EvidenceKind
from lab.core.predicates import PaginationStyle, Predicate
from lab.core.store import VOLATILE_FIELDS, KnowledgeStore, StoreIntegrityError
from tests.conftest import make_artifact, make_claim, make_evidence


def test_ids_are_deterministic_across_processes():
    """Same content, same id -- otherwise nothing else here works."""
    ev = make_evidence()
    a = make_claim(ev)
    b = make_claim(ev)
    assert a.id == b.id
    assert ev.id == make_evidence().id


def test_evidence_identity_excludes_timestamp():
    """Re-deriving evidence later must not create a second record."""
    first = make_evidence(note="same note")
    second = make_evidence(note="same note")
    assert first.id == second.id
    assert "observed_at" in VOLATILE_FIELDS


def test_re_adding_identical_content_is_a_noop(store: KnowledgeStore):
    ev = make_evidence()
    store.add_evidence(ev)
    store.add_claim(make_claim(ev))
    store.add_evidence(make_evidence())
    store.add_claim(make_claim(ev))
    assert len(store.claims) == 1
    assert len(store.evidence) == 1


def test_claim_cannot_cite_absent_evidence(store: KnowledgeStore):
    ev = make_evidence()
    with pytest.raises(StoreIntegrityError, match="not in the store"):
        store.add_claim(make_claim(ev))


def test_claim_without_evidence_is_refused():
    with pytest.raises(ValueError, match="opinion"):
        Claim.build(
            api_id="demo",
            subject=Subject.api("demo"),
            predicate=Predicate.OPERATION_EXISTS,
            value=True,
            evidence_ids=[],
            context=ValidityContext(api_id="demo"),
            asserter="test",
        )


def test_serialisation_is_order_independent(root: Path):
    """The file must depend on the set of records, never on discovery order."""
    ev = make_evidence()
    claims = [
        make_claim(ev, subject=Subject.collection("GET", f"/r{i}")) for i in range(6)
    ]

    forward = KnowledgeStore(root / "a", "demo")
    forward.add_evidence(ev)
    for claim in claims:
        forward.add_claim(claim)
    forward.commit()

    backward = KnowledgeStore(root / "b", "demo")
    backward.add_evidence(ev)
    for claim in reversed(claims):
        backward.add_claim(claim)
    backward.commit()

    a = (root / "a" / "knowledge" / "demo" / "claims.jsonl").read_text()
    b = (root / "b" / "knowledge" / "demo" / "claims.jsonl").read_text()
    assert a == b


def test_round_trip_through_disk_preserves_everything(root: Path):
    store = KnowledgeStore(root, "demo")
    artifact = store.add_artifact(make_artifact(root))
    ev = make_evidence(artifact_id=artifact.id)
    store.add_evidence(ev)
    claim = store.add_claim(make_claim(ev, value=PaginationStyle.CURSOR))
    store.commit()

    reloaded = KnowledgeStore(root, "demo")
    assert len(reloaded.claims) == 1
    assert reloaded.claims.get(claim.id) is not None
    assert reloaded.verify() == []


def test_verify_detects_altered_artifact_bytes(root: Path):
    store = KnowledgeStore(root, "demo")
    artifact = make_artifact(root, data=b'{"openapi":"3.0.0"}')
    store.add_artifact(artifact)
    store.commit()

    (root / artifact.stored_path).write_bytes(b'{"openapi":"3.0.1"}')
    problems = KnowledgeStore(root, "demo").verify()
    assert any("altered" in p for p in problems)


def test_closed_value_space_rejects_unknown_value():
    ev = make_evidence()
    with pytest.raises(ValueError, match="closed value space"):
        make_claim(ev, value="sort-of-cursor")


def test_nothing_derived_is_persisted():
    """Proposal 0001 section 0.2: no confidence, no resolution, ever stored."""
    forbidden = {"confidence", "resolution", "status", "trust", "accepted"}
    for model in (Claim,):
        fields = set(model.model_fields)
        assert not (fields & forbidden), f"{model.__name__} stores derived state: {fields & forbidden}"


def test_evidence_cannot_claim_runtime_authority_without_an_interaction():
    """A document can never masquerade as an observation."""
    with pytest.raises(ValueError, match="requires an interaction"):
        make_evidence(EvidenceKind.OBSERVED)
    with pytest.raises(ValueError, match="requires an interaction"):
        make_evidence(EvidenceKind.EXPERIMENTAL)
