"""Capability gates -- especially the ones documentation must never satisfy."""

from __future__ import annotations

from lab.capabilities.gates import (
    GATES,
    FieldWithRole,
    Satisfiability,
    Unsatisfied,
    check_requirement,
)
from lab.capabilities.readiness import evaluate_gate
from lab.core.claims import Subject
from lab.core.context import Environment, ResolutionContext
from lab.core.evidence import EvidenceKind
from lab.core.predicates import PaginationStyle, Predicate, SemanticRole
from lab.resolve.questions import questions_from
from lab.resolve.resolver import resolve
from tests.conftest import make_claim, make_evidence

COLLECTION = Subject.collection("GET", "/things")
WATERMARK = Subject.field("GET", "/things", "$[].updated_at")


def _view(entries):
    claims, evidence = [], {}
    for subject, predicate, value, kind in entries:
        ev = (
            make_evidence(kind, interaction_id=f"i{len(evidence)}", experiment_id="X")
            if kind in (EvidenceKind.OBSERVED, EvidenceKind.EXPERIMENTAL)
            else make_evidence(kind, pointer=f"#/{len(evidence)}")
        )
        evidence[ev.id] = ev
        claims.append(make_claim(ev, subject=subject, predicate=predicate, value=value))
    return resolve(claims, evidence, ResolutionContext(api_id="demo"))


FULL_LOAD_EVIDENCE = [
    (COLLECTION, Predicate.OPERATION_REACHABLE, True, EvidenceKind.OBSERVED),
    (COLLECTION, Predicate.COLLECTION_PAGINATION_STYLE, PaginationStyle.CURSOR, EvidenceKind.OBSERVED),
    (COLLECTION, Predicate.COLLECTION_PAGINATION_TERMINATION, "next null", EvidenceKind.EXPERIMENTAL),
    (Subject.field("GET", "/things", "$[].id"), Predicate.FIELD_SEMANTIC_ROLE,
     SemanticRole.IDENTIFIER, EvidenceKind.DERIVED),
    (COLLECTION, Predicate.ORDERING_GUARANTEED, True, EvidenceKind.EXPERIMENTAL),
]


def test_full_load_opens_on_runtime_evidence():
    result = evaluate_gate(GATES["full_load"], _view(FULL_LOAD_EVIDENCE), COLLECTION)
    assert result.ready, [r.detail for r in result.missing]


def test_full_load_will_not_open_on_specification_alone():
    """A document cannot establish that an endpoint responds."""
    spec_only = [(s, p, v, EvidenceKind.SPECIFIED) for s, p, v, _ in FULL_LOAD_EVIDENCE]
    result = evaluate_gate(GATES["full_load"], _view(spec_only), COLLECTION)
    assert not result.ready
    reasons = {r.reason for r in result.missing}
    assert Unsatisfied.EVIDENCE_KIND_MISSING in reasons


def test_incremental_sync_cannot_be_opened_by_documentation():
    """The core claim of the whole design, as a test.

    Every sub-claim is asserted by the provider's documentation as clearly as
    documentation can assert anything. The gate must still refuse, because IN-3
    requires a demonstration.
    """
    documented = FULL_LOAD_EVIDENCE + [
        (WATERMARK, Predicate.FIELD_SEMANTIC_ROLE, SemanticRole.MODIFICATION_TIME,
         EvidenceKind.DOCUMENTED),
        (WATERMARK, Predicate.FIELD_TYPE, "timestamp", EvidenceKind.DOCUMENTED),
        (WATERMARK, Predicate.FILTER_SUPPORTED, True, EvidenceKind.DOCUMENTED),
        (WATERMARK, Predicate.FILTER_BOUNDARY_INCLUSIVE, True, EvidenceKind.DOCUMENTED),
        (WATERMARK, Predicate.FIELD_NULLABLE, False, EvidenceKind.DOCUMENTED),
    ]
    result = evaluate_gate(GATES["incremental_sync"], _view(documented), COLLECTION)
    assert not result.ready
    blocked = {r.requirement.id for r in result.missing}
    assert "IN-3" in blocked, "documentation must never satisfy the demonstration requirement"


def test_incremental_sync_opens_only_with_a_mutation_demonstration():
    proven = FULL_LOAD_EVIDENCE + [
        (WATERMARK, Predicate.FIELD_SEMANTIC_ROLE, SemanticRole.MODIFICATION_TIME,
         EvidenceKind.EXPERIMENTAL),
        (WATERMARK, Predicate.FIELD_TYPE, "timestamp", EvidenceKind.OBSERVED),
        (WATERMARK, Predicate.FILTER_SUPPORTED, True, EvidenceKind.EXPERIMENTAL),
        (WATERMARK, Predicate.FILTER_BOUNDARY_INCLUSIVE, False, EvidenceKind.EXPERIMENTAL),
        (WATERMARK, Predicate.FIELD_NULLABLE, False, EvidenceKind.OBSERVED),
    ]
    result = evaluate_gate(GATES["incremental_sync"], _view(proven), COLLECTION)
    assert result.ready, [f"{r.requirement.id}: {r.detail}" for r in result.missing]


def test_a_nullable_watermark_blocks_incremental_sync():
    entries = FULL_LOAD_EVIDENCE + [
        (WATERMARK, Predicate.FIELD_SEMANTIC_ROLE, SemanticRole.MODIFICATION_TIME,
         EvidenceKind.EXPERIMENTAL),
        (WATERMARK, Predicate.FIELD_TYPE, "timestamp", EvidenceKind.OBSERVED),
        (WATERMARK, Predicate.FILTER_SUPPORTED, True, EvidenceKind.EXPERIMENTAL),
        (WATERMARK, Predicate.FILTER_BOUNDARY_INCLUSIVE, False, EvidenceKind.EXPERIMENTAL),
        (WATERMARK, Predicate.FIELD_NULLABLE, True, EvidenceKind.OBSERVED),
    ]
    result = evaluate_gate(GATES["incremental_sync"], _view(entries), COLLECTION)
    assert not result.ready
    assert "IN-6" in {r.requirement.id for r in result.missing}


def test_a_gate_cannot_be_opened_by_stitching_together_different_fields():
    """Every IN-* requirement true, but of two different fields.

    `updated_at` was demonstrated to advance on modification; `synced_at` has a
    working filter and is never null. Neither field is a usable watermark, and
    the gate must not report that the collection can be incrementally synced.
    """
    other = Subject.field("GET", "/things", "$[].synced_at")
    entries = FULL_LOAD_EVIDENCE + [
        # Field A: role demonstrated, nothing else.
        (WATERMARK, Predicate.FIELD_SEMANTIC_ROLE, SemanticRole.MODIFICATION_TIME,
         EvidenceKind.EXPERIMENTAL),
        # Field B: everything else, role only guessed.
        (other, Predicate.FIELD_SEMANTIC_ROLE, SemanticRole.MODIFICATION_TIME,
         EvidenceKind.INFERRED),
        (other, Predicate.FIELD_TYPE, "timestamp", EvidenceKind.OBSERVED),
        (other, Predicate.FILTER_SUPPORTED, True, EvidenceKind.EXPERIMENTAL),
        (other, Predicate.FILTER_BOUNDARY_INCLUSIVE, False, EvidenceKind.EXPERIMENTAL),
        (other, Predicate.FIELD_NULLABLE, False, EvidenceKind.OBSERVED),
    ]
    result = evaluate_gate(GATES["incremental_sync"], _view(entries), COLLECTION)
    assert not result.ready

    # And the failure must describe one coherent field, not a mixture.
    subjects = {r.subject.ref for r in result.reports if r.subject is not None}
    assert len(subjects) == 1, f"reports mix subjects: {subjects}"


def test_gate_dependencies_are_reported():
    entries = [
        (WATERMARK, Predicate.FIELD_SEMANTIC_ROLE, SemanticRole.MODIFICATION_TIME,
         EvidenceKind.EXPERIMENTAL),
    ]
    result = evaluate_gate(GATES["incremental_sync"], _view(entries), COLLECTION)
    assert "full_load" in result.blocked_by


def test_field_with_role_prefers_the_records_own_field():
    """A nested entity's updated_at must not be picked ahead of the record's."""
    nested = Subject.field("GET", "/things", "$[].milestone.updated_at")
    view = _view(
        [
            (nested, Predicate.FIELD_SEMANTIC_ROLE, SemanticRole.MODIFICATION_TIME,
             EvidenceKind.INFERRED),
            (WATERMARK, Predicate.FIELD_SEMANTIC_ROLE, SemanticRole.MODIFICATION_TIME,
             EvidenceKind.DOCUMENTED),
        ]
    )
    selected = FieldWithRole(SemanticRole.MODIFICATION_TIME).select(view, COLLECTION)
    assert selected[0].ref == WATERMARK.ref


def test_deletion_detection_is_flagged_as_needing_a_human():
    view = _view(FULL_LOAD_EVIDENCE)
    result = evaluate_gate(GATES["deletion_detection"], view, COLLECTION)
    questions = questions_from(result, Environment.PRODUCTION)
    assert questions and all(q.needs_human for q in questions)


def test_mutating_requirements_become_human_questions_in_production():
    """Same requirement, different answerer, depending on where we are."""
    view = _view(FULL_LOAD_EVIDENCE)
    result = evaluate_gate(GATES["incremental_sync"], view, COLLECTION)

    in_prod = {q.blocking_requirement: q.addressed_to for q in questions_from(result, Environment.PRODUCTION)}
    in_sim = {q.blocking_requirement: q.addressed_to for q in questions_from(result, Environment.SIMULATED)}
    assert in_prod["IN-3"] is Satisfiability.HUMAN
    assert in_sim["IN-3"] is Satisfiability.MUTATING_EXPERIMENT


def test_missing_subject_is_distinguished_from_missing_claim():
    empty = _view([])
    requirement = GATES["incremental_sync"].requirements[0]
    report = check_requirement(requirement, empty, COLLECTION)
    assert report.reason is Unsatisfied.NO_SUBJECT
