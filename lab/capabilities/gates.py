"""Capability gates -- the laboratory's primary instrument.

Discovery 01 section 22 and OQ-04 ask when a claim is strong enough to enable a
capability. Proposal 0001 section 0.3 makes that the measurement rather than a
later design exercise.

A gate is a declarative, versioned requirement set. Evaluating it against a
resolved view returns either readiness, or **the exact list of unsatisfied
requirements** -- and that list is the answer to the mission's central
question. "What is the minimum knowledge required before we can safely generate
an ingestion plan" stops being a matter of opinion and becomes: the minimal
requirement set that gates every API in the corpus, measured.

Each requirement also declares *who could ever satisfy it*
(``Satisfiability``). Requirements that no parser and no safe read-only
experiment can settle are precisely the mission section 21 question "what
requires customer confirmation", answered with data instead of intuition.

The gates below will be wrong. Watching how they had to change as each API was
added is the finding.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any

from lab.core.claims import Subject
from lab.core.evidence import EvidenceKind
from lab.core.paths import segments
from lab.core.predicates import DeletionObservability, Predicate, SemanticRole
from lab.resolve.confidence import Confidence
from lab.resolve.resolver import ResolutionStatus, ResolvedView

GATES_VERSION = "v0"


class Satisfiability(StrEnum):
    """Who or what could ever satisfy a requirement.

    This is the classification the product team needs: it partitions required
    knowledge into what can be automated, what needs a safe experiment, and
    what a human must supply.
    """

    #: A deterministic parser over an acquired artifact can settle it.
    STATIC = "static"
    #: A safe, read-only runtime experiment can settle it.
    EXPERIMENT = "experiment"
    #: Only an experiment that mutates data can settle it -- available in a
    #: sandbox or against the mock provider, never against production.
    MUTATING_EXPERIMENT = "mutating_experiment"
    #: No experiment we are permitted to run can settle it. Requires the
    #: customer or the provider. Mission section 21, question 5.
    HUMAN = "human"


# ---------------------------------------------------------------------------
# Subject selection
# ---------------------------------------------------------------------------


class Selector(ABC):
    """Picks the subjects a requirement applies to, given a collection."""

    @abstractmethod
    def select(self, view: ResolvedView, collection: Subject) -> list[Subject]: ...

    @abstractmethod
    def describe(self) -> str: ...


@dataclass(frozen=True)
class TheCollection(Selector):
    def select(self, view: ResolvedView, collection: Subject) -> list[Subject]:
        return [collection]

    def describe(self) -> str:
        return "the collection"


@dataclass(frozen=True)
class FieldWithRole(Selector):
    """Fields whose resolved semantic role is ``role``.

    Note what this does *not* do: it does not look for a field named
    ``updated_at``. A field earns the role by evidence, so an API that calls it
    ``lastModified``, ``hs_lastmodifieddate`` or ``mtime`` is handled by the
    same gate, and an API with a field literally named ``updated_at`` that
    turns out to mean something else is correctly excluded.
    """

    role: SemanticRole

    def select(self, view: ResolvedView, collection: Subject) -> list[Subject]:
        """Candidates, shallowest first.

        Depth ordering is load-bearing, not cosmetic. A GitHub issue embeds a
        milestone, a repository and an app, and every one of them has its own
        ``updated_at``. A naming heuristic cannot tell a record's own
        modification time from a nested entity's, so without an ordering the
        gate reports on whichever path sorts first alphabetically -- typically
        ``$[].milestone.updated_at``, which is the wrong field and would make
        a catastrophic watermark.

        Shallower fields are evaluated first because a record's own attributes
        sit directly on the record. Deeper candidates are still considered if
        the shallow ones fail, so nothing is silently discarded.
        """
        candidates: list[tuple[int, int, str, Subject]] = []
        for subject in view.fields_under(collection):
            res = view.get(subject, Predicate.FIELD_SEMANTIC_ROLE)
            if res is None:
                continue
            matching = [g for g in res.groups if str(g.value) == str(self.role)]
            if not matching:
                continue
            depth = len(segments(subject.local_ref))
            strength = max(int(g.confidence.level) for g in matching)
            candidates.append((depth, -strength, subject.ref, subject))
        return [c[3] for c in sorted(candidates)]

    def describe(self) -> str:
        return f"a field with candidate role '{self.role}'"


# ---------------------------------------------------------------------------
# Value expectations
# ---------------------------------------------------------------------------


class Expectation(ABC):
    @abstractmethod
    def holds(self, value: Any) -> bool: ...

    @abstractmethod
    def describe(self) -> str: ...


@dataclass(frozen=True)
class AnyValue(Expectation):
    """The value must merely be known.

    Used where *either* answer is actionable but ignorance is not. Knowing that
    ordering is NOT stable is fine -- you plan around it. Not knowing is what
    breaks an ingestion.
    """

    def holds(self, value: Any) -> bool:
        return value is not None

    def describe(self) -> str:
        return "known (either value)"


@dataclass(frozen=True)
class Equals(Expectation):
    expected: Any

    def holds(self, value: Any) -> bool:
        return str(value) == str(self.expected)

    def describe(self) -> str:
        return f"= {self.expected}"


@dataclass(frozen=True)
class NotIn(Expectation):
    forbidden: tuple[Any, ...]

    def holds(self, value: Any) -> bool:
        return value is not None and str(value) not in {str(f) for f in self.forbidden}

    def describe(self) -> str:
        return f"not one of {[str(f) for f in self.forbidden]}"


# ---------------------------------------------------------------------------
# Requirements
# ---------------------------------------------------------------------------


class Unsatisfied(StrEnum):
    """Why a requirement failed. The distinctions matter for what to do next."""

    NO_SUBJECT = "no_subject"
    NO_CLAIM = "no_claim"
    CONFIDENCE_TOO_LOW = "confidence_too_low"
    EVIDENCE_KIND_MISSING = "evidence_kind_missing"
    VALUE_MISMATCH = "value_mismatch"
    DISPUTED = "disputed"


@dataclass(frozen=True)
class Requirement:
    """One thing that must be known before a capability is safe."""

    id: str
    description: str
    predicate: Predicate
    selector: Selector
    expectation: Expectation = field(default_factory=AnyValue)
    min_confidence: Confidence = Confidence.HIGH
    #: At least one supporting evidence item must be of one of these kinds.
    #: This is how "documented is not good enough here" is stated.
    required_evidence: frozenset[EvidenceKind] | None = None
    satisfiability: Satisfiability = Satisfiability.EXPERIMENT
    #: Free-text: what would actually settle this, shown to a human.
    remedy: str = ""
    #: Requirements sharing a group must be satisfied by the *same* subject.
    #:
    #: Without this, a gate can be opened by stitching together requirements
    #: met by different fields: "some field is a demonstrated modification
    #: time" and "some field has a working filter" and "some field is never
    #: null" -- each true of a *different* field, and the conclusion "this
    #: collection can be incrementally synchronised" false. The six IN-*
    #: requirements are all about one watermark, so they share a group.
    subject_group: str | None = None


@dataclass(frozen=True)
class RequirementReport:
    requirement: Requirement
    satisfied: bool
    subject: Subject | None
    reason: Unsatisfied | None
    detail: str

    @property
    def id(self) -> str:  # pragma: no cover - display only
        return self.requirement.id


@dataclass(frozen=True)
class CapabilityGate:
    name: str
    version: str
    description: str
    requirements: tuple[Requirement, ...]
    #: Gates that must also pass. Keeps requirement sets non-redundant and
    #: makes the dependency between capabilities explicit.
    requires: tuple[str, ...] = ()


# ---------------------------------------------------------------------------
# Gate definitions, v0
# ---------------------------------------------------------------------------

FULL_LOAD = CapabilityGate(
    name="full_load",
    version=GATES_VERSION,
    description="Read every record of a collection exactly once.",
    requirements=(
        Requirement(
            id="FL-1",
            description="The collection endpoint actually responds successfully",
            predicate=Predicate.OPERATION_REACHABLE,
            selector=TheCollection(),
            expectation=Equals(True),
            min_confidence=Confidence.HIGH,
            required_evidence=frozenset({EvidenceKind.OBSERVED, EvidenceKind.EXPERIMENTAL}),
            satisfiability=Satisfiability.EXPERIMENT,
            remedy="Call the endpoint once and record the status code.",
        ),
        Requirement(
            id="FL-2",
            description="The pagination mechanism is known",
            predicate=Predicate.COLLECTION_PAGINATION_STYLE,
            selector=TheCollection(),
            expectation=NotIn(("unknown",)),
            min_confidence=Confidence.HIGH,
            required_evidence=frozenset({EvidenceKind.OBSERVED, EvidenceKind.EXPERIMENTAL}),
            satisfiability=Satisfiability.EXPERIMENT,
            remedy="Page the collection and observe how the next page is addressed.",
        ),
        Requirement(
            id="FL-3",
            description="The termination condition is known, so extraction can stop correctly",
            predicate=Predicate.COLLECTION_PAGINATION_TERMINATION,
            selector=TheCollection(),
            min_confidence=Confidence.HIGH,
            required_evidence=frozenset({EvidenceKind.OBSERVED, EvidenceKind.EXPERIMENTAL}),
            satisfiability=Satisfiability.EXPERIMENT,
            remedy="Page to the end of a bounded collection and record the final signal.",
        ),
        Requirement(
            id="FL-4",
            description="Records carry a stable identifier, so duplicates can be detected",
            predicate=Predicate.FIELD_SEMANTIC_ROLE,
            selector=FieldWithRole(SemanticRole.IDENTIFIER),
            expectation=Equals(SemanticRole.IDENTIFIER),
            min_confidence=Confidence.MEDIUM,
            satisfiability=Satisfiability.EXPERIMENT,
            remedy="Check candidate id fields for uniqueness across all observed pages.",
        ),
        Requirement(
            id="FL-5",
            description=(
                "Whether ordering is stable across pages is known -- unstable ordering "
                "silently duplicates and drops records at page boundaries"
            ),
            predicate=Predicate.ORDERING_GUARANTEED,
            selector=TheCollection(),
            expectation=AnyValue(),
            min_confidence=Confidence.MEDIUM,
            required_evidence=frozenset({EvidenceKind.OBSERVED, EvidenceKind.EXPERIMENTAL}),
            satisfiability=Satisfiability.EXPERIMENT,
            remedy="Page the same collection twice and compare id sequences.",
        ),
    ),
)

INCREMENTAL_SYNC = CapabilityGate(
    name="incremental_sync",
    version=GATES_VERSION,
    description="Read only records changed since the last run, without loss.",
    requires=("full_load",),
    requirements=(
        Requirement(
            id="IN-1",
            subject_group="watermark",
            description="A field is a candidate modification timestamp",
            predicate=Predicate.FIELD_SEMANTIC_ROLE,
            selector=FieldWithRole(SemanticRole.MODIFICATION_TIME),
            expectation=Equals(SemanticRole.MODIFICATION_TIME),
            min_confidence=Confidence.LOW,
            satisfiability=Satisfiability.STATIC,
            remedy="Look for a date-time field described as a last-modified time.",
        ),
        Requirement(
            id="IN-2",
            subject_group="watermark",
            description="That field really parses as a timestamp in live responses",
            predicate=Predicate.FIELD_TYPE,
            selector=FieldWithRole(SemanticRole.MODIFICATION_TIME),
            expectation=Equals("timestamp"),
            min_confidence=Confidence.HIGH,
            required_evidence=frozenset({EvidenceKind.OBSERVED, EvidenceKind.EXPERIMENTAL}),
            satisfiability=Satisfiability.EXPERIMENT,
            remedy="Parse the field across observed records; record precision and timezone.",
        ),
        Requirement(
            id="IN-3",
            subject_group="watermark",
            description=(
                "The field DEMONSTRABLY advances when a record is modified -- not merely "
                "described as doing so"
            ),
            predicate=Predicate.FIELD_SEMANTIC_ROLE,
            selector=FieldWithRole(SemanticRole.MODIFICATION_TIME),
            expectation=Equals(SemanticRole.MODIFICATION_TIME),
            min_confidence=Confidence.VERY_HIGH,
            # The whole point: documentation and passive observation cannot
            # satisfy this, by construction of the confidence table.
            required_evidence=frozenset({EvidenceKind.EXPERIMENTAL}),
            satisfiability=Satisfiability.MUTATING_EXPERIMENT,
            remedy=(
                "Mutate a record in a sandbox and observe the field advance. Against a "
                "read-only production API this is unprovable and must be confirmed by "
                "the provider or the customer."
            ),
        ),
        Requirement(
            id="IN-4",
            subject_group="watermark",
            description="A server-side filter on that field exists and actually filters",
            predicate=Predicate.FILTER_SUPPORTED,
            selector=FieldWithRole(SemanticRole.MODIFICATION_TIME),
            expectation=Equals(True),
            min_confidence=Confidence.HIGH,
            required_evidence=frozenset({EvidenceKind.EXPERIMENTAL}),
            satisfiability=Satisfiability.EXPERIMENT,
            remedy="Compare filtered and unfiltered result sets for a known boundary value.",
        ),
        Requirement(
            id="IN-5",
            subject_group="watermark",
            description=(
                "The filter boundary is known to be inclusive or exclusive -- guessing "
                "either re-reads or silently skips records at the watermark"
            ),
            predicate=Predicate.FILTER_BOUNDARY_INCLUSIVE,
            selector=FieldWithRole(SemanticRole.MODIFICATION_TIME),
            expectation=AnyValue(),
            min_confidence=Confidence.HIGH,
            required_evidence=frozenset({EvidenceKind.EXPERIMENTAL}),
            satisfiability=Satisfiability.EXPERIMENT,
            remedy=(
                "Query at exactly an observed timestamp and one unit below it; "
                "compare membership."
            ),
        ),
        Requirement(
            id="IN-6",
            subject_group="watermark",
            description=(
                "The watermark field is never null -- a nullable watermark drops records "
                "from every incremental run without error"
            ),
            predicate=Predicate.FIELD_NULLABLE,
            selector=FieldWithRole(SemanticRole.MODIFICATION_TIME),
            expectation=Equals(False),
            min_confidence=Confidence.MEDIUM,
            satisfiability=Satisfiability.EXPERIMENT,
            remedy="Check the field's presence and nullity across all observed records.",
        ),
    ),
)

DELETION_DETECTION = CapabilityGate(
    name="deletion_detection",
    version=GATES_VERSION,
    description="Learn that a record was deleted, rather than inferring it from absence.",
    requires=("full_load",),
    requirements=(
        Requirement(
            id="DL-1",
            description="How deletions become observable is known",
            predicate=Predicate.DELETION_OBSERVABILITY,
            selector=TheCollection(),
            expectation=NotIn(
                (
                    DeletionObservability.NOT_OBSERVABLE,
                    DeletionObservability.HARD_DELETE_UNOBSERVABLE,
                )
            ),
            min_confidence=Confidence.HIGH,
            satisfiability=Satisfiability.HUMAN,
            remedy=(
                "No read-only experiment can prove that deletions are observable, because "
                "absence of a tombstone is indistinguishable from absence of a deletion. "
                "Requires provider documentation or customer confirmation."
            ),
        ),
    ),
)

GATES: dict[str, CapabilityGate] = {
    g.name: g for g in (FULL_LOAD, INCREMENTAL_SYNC, DELETION_DETECTION)
}


def check_requirement(
    requirement: Requirement, view: ResolvedView, collection: Subject
) -> RequirementReport:
    """Evaluate one requirement, reporting precisely why it failed."""
    subjects = requirement.selector.select(view, collection)
    if not subjects:
        return RequirementReport(
            requirement=requirement,
            satisfied=False,
            subject=None,
            reason=Unsatisfied.NO_SUBJECT,
            detail=f"no subject matched {requirement.selector.describe()}",
        )

    best: RequirementReport | None = None
    for subject in subjects:
        report = check_subject(requirement, view, subject)
        if report.satisfied:
            return report
        if best is None or _severity(report.reason) < _severity(best.reason):
            best = report
    assert best is not None
    return best


def check_subject(
    requirement: Requirement, view: ResolvedView, subject: Subject
) -> RequirementReport:
    res = view.get(subject, requirement.predicate)
    if res is None or res.status is ResolutionStatus.UNKNOWN:
        return RequirementReport(
            requirement=requirement,
            satisfied=False,
            subject=subject,
            reason=Unsatisfied.NO_CLAIM,
            detail=f"nothing is claimed about {requirement.predicate} for {subject.ref}",
        )

    # Find the value group that satisfies the expectation, if any. Checking
    # groups rather than only the accepted value matters when sources disagree:
    # we want to say "the right answer is present but contradicted", not
    # "unknown".
    matching = [g for g in res.groups if requirement.expectation.holds(g.value)]
    if not matching:
        return RequirementReport(
            requirement=requirement,
            satisfied=False,
            subject=subject,
            reason=Unsatisfied.VALUE_MISMATCH,
            detail=(
                f"{requirement.predicate} resolved to {res.value!r}, "
                f"required {requirement.expectation.describe()}"
            ),
        )

    group = max(matching, key=lambda g: int(g.confidence.level))

    if requirement.required_evidence is not None:
        present = set(group.evidence_kinds) & requirement.required_evidence
        if not present:
            have = ", ".join(sorted({str(k) for k in group.evidence_kinds})) or "none"
            need = ", ".join(sorted(str(k) for k in requirement.required_evidence))
            return RequirementReport(
                requirement=requirement,
                satisfied=False,
                subject=subject,
                reason=Unsatisfied.EVIDENCE_KIND_MISSING,
                detail=f"supported only by [{have}]; requires one of [{need}]",
            )

    if group.status is ResolutionStatus.DISPUTED:
        return RequirementReport(
            requirement=requirement,
            satisfied=False,
            subject=subject,
            reason=Unsatisfied.DISPUTED,
            detail=(
                f"sources disagree with indistinguishable evidence strength: "
                f"{[g.value for g in res.groups]}"
            ),
        )

    if group.confidence.level < requirement.min_confidence:
        return RequirementReport(
            requirement=requirement,
            satisfied=False,
            subject=subject,
            reason=Unsatisfied.CONFIDENCE_TOO_LOW,
            detail=(
                f"confidence {group.confidence.level} < required "
                f"{requirement.min_confidence} ({group.confidence.rationale})"
            ),
        )

    return RequirementReport(
        requirement=requirement,
        satisfied=True,
        subject=subject,
        reason=None,
        detail=f"{group.value!r} at {group.confidence.level} ({group.confidence.rationale})",
    )


def _severity(reason: Unsatisfied | None) -> int:
    """Order failure reasons so the most informative one is reported.

    "We have the right answer but not strong enough evidence" is more useful
    than "no such subject", so it wins when several subjects fail differently.
    """
    order = {
        Unsatisfied.CONFIDENCE_TOO_LOW: 0,
        Unsatisfied.EVIDENCE_KIND_MISSING: 1,
        Unsatisfied.DISPUTED: 2,
        Unsatisfied.VALUE_MISMATCH: 3,
        Unsatisfied.NO_CLAIM: 4,
        Unsatisfied.NO_SUBJECT: 5,
    }
    return order.get(reason, 9) if reason is not None else -1
