"""Simulated evidence must never support a conclusion about a real API.

Proposal 0001 section 4.3 made this the condition on which the mock provider was
approved. It is the single most important correctness property in the
laboratory: if it fails, every conclusion about every real API is suspect,
because a fact invented for an experiment could be underwriting it.
"""

from __future__ import annotations

from lab.capabilities.readiness import evaluate_all
from lab.core.claims import Subject
from lab.core.context import Environment, ResolutionContext
from lab.core.evidence import EvidenceKind
from lab.core.predicates import PaginationStyle, Predicate
from lab.resolve.resolver import resolve
from tests.conftest import make_claim, make_evidence


def test_simulated_claims_do_not_answer_production_questions():
    ev = make_evidence(
        EvidenceKind.EXPERIMENTAL, interaction_id="i1", experiment_id="X-01"
    )
    claim = make_claim(ev, value=PaginationStyle.CURSOR, environment=Environment.SIMULATED)

    view = resolve(
        [claim],
        {ev.id: ev},
        ResolutionContext(api_id="demo", environment=Environment.PRODUCTION),
    )
    assert view.resolutions == {}
    # Retained, not discarded: we still know it, about a different environment.
    assert len(view.out_of_context) == 1


def test_simulated_claims_do_answer_simulated_questions():
    ev = make_evidence(
        EvidenceKind.EXPERIMENTAL, interaction_id="i1", experiment_id="X-01"
    )
    claim = make_claim(ev, value=PaginationStyle.CURSOR, environment=Environment.SIMULATED)

    view = resolve(
        [claim],
        {ev.id: ev},
        ResolutionContext(api_id="demo", environment=Environment.SIMULATED),
    )
    assert view.value(Subject.collection("GET", "/things"), Predicate.COLLECTION_PAGINATION_STYLE) == "cursor"


def test_simulated_evidence_cannot_open_a_production_gate():
    """The end-to-end version: no gate opens on simulated evidence alone."""
    claims, evidence = [], {}
    for predicate, value in (
        (Predicate.OPERATION_REACHABLE, True),
        (Predicate.COLLECTION_PAGINATION_STYLE, PaginationStyle.CURSOR),
        (Predicate.COLLECTION_PAGINATION_TERMINATION, "next null"),
        (Predicate.ORDERING_GUARANTEED, True),
    ):
        ev = make_evidence(
            EvidenceKind.EXPERIMENTAL,
            interaction_id=f"i-{predicate}",
            experiment_id="X-01",
        )
        evidence[ev.id] = ev
        claims.append(
            make_claim(
                ev, predicate=predicate, value=value, environment=Environment.SIMULATED
            )
        )

    production = resolve(
        claims, evidence, ResolutionContext(api_id="demo", environment=Environment.PRODUCTION)
    )
    subject = Subject.collection("GET", "/things")
    assert all(not result.ready for result in evaluate_all(production, subject))


def test_sandbox_and_production_are_also_separate():
    ev = make_evidence(EvidenceKind.OBSERVED, interaction_id="i1")
    claim = make_claim(ev, environment=Environment.SANDBOX)
    view = resolve(
        [claim], {ev.id: ev},
        ResolutionContext(api_id="demo", environment=Environment.PRODUCTION),
    )
    assert view.resolutions == {}


def test_a_versioned_claim_does_not_answer_a_different_version():
    """Discovery 01 section 30: a fact can be true for v1 and false for v2."""
    ev = make_evidence()
    claim = make_claim(ev, api_version="v1")
    v2 = resolve(
        [claim], {ev.id: ev},
        ResolutionContext(api_id="demo", api_version="v2"),
    )
    assert v2.resolutions == {}
    v1 = resolve(
        [claim], {ev.id: ev},
        ResolutionContext(api_id="demo", api_version="v1"),
    )
    assert v1.resolutions != {}
