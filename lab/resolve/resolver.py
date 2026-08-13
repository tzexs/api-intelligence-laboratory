"""Resolution: claims + context -> what we currently believe.

This is a pure function. It reads the immutable claim set and writes nothing.
Consequences, each of which closes an open question from Discovery 01:

- section 28, never overwrite contradicted claims: overwriting is impossible.
- section 30, temporal validity: pass an earlier ``as_of`` to reconstruct what
  the laboratory believed then.
- OQ-02, how claims are resolved: here, per predicate, in versioned code that
  can be unit-tested against constructed conflicts.
- Proposal 0001 section 4.3: simulated evidence cannot support a conclusion
  about a real API, because ``ValidityContext.matches`` requires the
  environment to match exactly and ``mock_provider`` claims are all asserted in
  ``simulated``.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from enum import StrEnum
from typing import Any

from lab.core.claims import Claim, Subject, SubjectType
from lab.core.context import ResolutionContext
from lab.core.evidence import Evidence, EvidenceKind
from lab.core.ids import canonical_json
from lab.core.predicates import Predicate
from lab.resolve.confidence import Confidence, ConfidenceAssessment, assess, authority

RESOLVER_VERSION = "v0"

#: Predicates where several distinct values coexist without contradicting each
#: other. An API can emit more than one rate-limit signal and more than one
#: error shape; those are additive observations, not competing answers.
SET_VALUED: frozenset[Predicate] = frozenset(
    {Predicate.RATELIMIT_SIGNAL, Predicate.ERROR_TAXONOMY}
)

#: Values that record an *absence of observation* rather than a competing
#: answer, and must therefore not be treated as contradicting a real one.
#:
#: ``field.type = null`` is the only member so far, and it earns its place from
#: evidence: all six of GitHub's ``field.type`` contradictions were
#: ``['null', <type>]`` pairs -- 35% of every contradiction we had recorded
#: about that API.
#:
#: ``ObservedShape.observed_type`` returns ``null`` only when *every* sampled
#: value was null, which says nothing about the field's type and everything
#: about its nullability. Treating it as a rival to the declared type
#: manufactured a conflict, capped confidence at medium, and inflated the
#: measured error rate of specifications in Findings 0001 section 3.
#:
#: Nothing is lost by absorbing it: the response extractor already emits
#: ``field.nullable = true`` from the same observation, so the fact is recorded
#: under the predicate it actually belongs to. The absorbed claim itself stays
#: in the store, immutable and traceable as ever.
ABSORBED_VALUES: dict[Predicate, frozenset[str]] = {
    Predicate.FIELD_TYPE: frozenset({"null"}),
}


class ResolutionStatus(StrEnum):
    """Discovery 01 section 21's resolution dimension, derived not stored."""

    #: No claim at all. Distinct from a claim that something is absent.
    UNKNOWN = "unknown"
    #: Supported by evidence, but not strongly enough to act on.
    SUPPORTED = "supported"
    #: The current best answer.
    ACCEPTED = "accepted"
    #: A value that lost to a better-evidenced competing value.
    CONTRADICTED = "contradicted"
    #: Competing values with indistinguishable evidence strength. Deliberately
    #: not broken by a tiebreak: an unresolved conflict is information.
    DISPUTED = "disputed"


@dataclass(frozen=True)
class ValueGroup:
    """All claims asserting one particular value."""

    value: Any
    claims: tuple[Claim, ...]
    evidence_kinds: tuple[EvidenceKind, ...]
    status: ResolutionStatus
    confidence: ConfidenceAssessment

    @property
    def sources(self) -> str:  # pragma: no cover - display only
        return ", ".join(sorted({str(k) for k in self.evidence_kinds}))


@dataclass(frozen=True)
class Resolution:
    """What we believe about one (subject, predicate), and why."""

    subject: Subject
    predicate: Predicate
    status: ResolutionStatus
    value: Any | None
    confidence: ConfidenceAssessment
    groups: tuple[ValueGroup, ...]

    @property
    def is_contested(self) -> bool:
        return len(self.groups) > 1

    @property
    def values(self) -> list[Any]:
        """Every asserted value, strongest first. Set-valued predicates use this."""
        return [g.value for g in self.groups]

    def supporting_claims(self) -> list[Claim]:
        return [c for g in self.groups if g.status is not ResolutionStatus.CONTRADICTED
                for c in g.claims]


@dataclass(frozen=True)
class ResolvedView:
    """The resolved API model for one context. Derived; never persisted."""

    context: ResolutionContext
    resolutions: dict[tuple[str, str], Resolution]
    #: Claims excluded because their context did not match the query, kept so
    #: reports can say "we know this, but about a different environment".
    out_of_context: tuple[Claim, ...]

    def get(self, subject: Subject, predicate: Predicate) -> Resolution | None:
        return self.resolutions.get((subject.ref, str(predicate)))

    def value(self, subject: Subject, predicate: Predicate, default: Any = None) -> Any:
        res = self.get(subject, predicate)
        if res is None or res.status is ResolutionStatus.UNKNOWN:
            return default
        return res.value

    def by_predicate(self, predicate: Predicate) -> list[Resolution]:
        return [r for r in self.resolutions.values() if r.predicate is predicate]

    def subjects(self, subject_type: SubjectType) -> list[Subject]:
        seen: dict[str, Subject] = {}
        for res in self.resolutions.values():
            if res.subject.type is subject_type:
                seen[res.subject.ref] = res.subject
        return [seen[k] for k in sorted(seen)]

    def fields_under(self, collection: Subject) -> list[Subject]:
        """Field subjects belonging to ``collection``'s operation."""
        prefix = f"{collection.operation_ref}::"
        seen: dict[str, Subject] = {}
        for res in self.resolutions.values():
            s = res.subject
            if s.type is SubjectType.FIELD and s.ref.startswith(prefix):
                seen[s.ref] = s
        return [seen[k] for k in sorted(seen)]

    def contested(self) -> list[Resolution]:
        """Every (subject, predicate) where sources disagree."""
        return [r for r in self.resolutions.values() if r.is_contested]


def resolve(
    claims: list[Claim],
    evidence_by_id: dict[str, Evidence],
    context: ResolutionContext,
) -> ResolvedView:
    """Resolve ``claims`` into a view of what is believed in ``context``."""
    in_scope: list[Claim] = []
    excluded: list[Claim] = []
    for claim in claims:
        if claim.asserted_at > context.as_of:
            excluded.append(claim)
        elif claim.context.matches(context):
            in_scope.append(claim)
        else:
            excluded.append(claim)

    grouped: dict[tuple[str, str], list[Claim]] = defaultdict(list)
    subjects: dict[str, Subject] = {}
    for claim in in_scope:
        grouped[claim.key].append(claim)
        subjects[claim.subject.ref] = claim.subject

    resolutions: dict[tuple[str, str], Resolution] = {}
    for key, group in grouped.items():
        subject_ref, predicate_str = key
        predicate = Predicate(predicate_str)
        resolutions[key] = _resolve_one(
            subject=subjects[subject_ref],
            predicate=predicate,
            claims=group,
            evidence_by_id=evidence_by_id,
        )

    return ResolvedView(
        context=context,
        resolutions=resolutions,
        out_of_context=tuple(excluded),
    )


def _resolve_one(
    *,
    subject: Subject,
    predicate: Predicate,
    claims: list[Claim],
    evidence_by_id: dict[str, Evidence],
) -> Resolution:
    by_value: dict[str, list[Claim]] = defaultdict(list)
    for claim in claims:
        by_value[canonical_json(claim.value)].append(claim)

    # Absorb non-answers, but only while a real answer survives: if every
    # sample was null, "null" is all we know and it must still be reported.
    absorbed = ABSORBED_VALUES.get(predicate, frozenset())
    if absorbed and len(by_value) > 1:
        kept = {
            key: group
            for key, group in by_value.items()
            if str(group[0].value) not in absorbed
        }
        if kept:
            by_value = defaultdict(list, kept)

    kinds_by_value: dict[str, list[EvidenceKind]] = {}
    for vkey, vclaims in by_value.items():
        kinds: list[EvidenceKind] = []
        for claim in vclaims:
            for eid in claim.evidence_ids:
                ev = evidence_by_id.get(eid)
                if ev is not None:
                    kinds.append(ev.kind)
        kinds_by_value[vkey] = kinds

    def strength(vkey: str) -> int:
        kinds = kinds_by_value[vkey]
        return max((authority(predicate, k) for k in kinds), default=-1)

    ordered = sorted(by_value, key=lambda v: (strength(v), len(by_value[v])), reverse=True)
    set_valued = predicate in SET_VALUED

    groups: list[ValueGroup] = []
    for rank, vkey in enumerate(ordered):
        vclaims = by_value[vkey]
        supporting = kinds_by_value[vkey]
        if set_valued:
            contradicting: list[EvidenceKind] = []
        else:
            contradicting = [
                k for other in ordered if other != vkey for k in kinds_by_value[other]
            ]
        conf = assess(predicate, supporting, contradicting)

        if set_valued:
            status = _status_from_confidence(conf.level)
        elif rank == 0:
            tied = len(ordered) > 1 and strength(ordered[1]) == strength(vkey)
            status = ResolutionStatus.DISPUTED if tied else _status_from_confidence(conf.level)
        else:
            tied = strength(vkey) == strength(ordered[0])
            status = ResolutionStatus.DISPUTED if tied else ResolutionStatus.CONTRADICTED

        groups.append(
            ValueGroup(
                value=vclaims[0].value,
                claims=tuple(sorted(vclaims, key=lambda c: c.id)),
                evidence_kinds=tuple(supporting),
                status=status,
                confidence=conf,
            )
        )

    top = groups[0]
    if set_valued:
        overall_status = top.status
        overall_value = [g.value for g in groups]
        overall_conf = top.confidence
    else:
        overall_status = top.status
        overall_value = top.value if top.status is not ResolutionStatus.DISPUTED else None
        overall_conf = top.confidence

    return Resolution(
        subject=subject,
        predicate=predicate,
        status=overall_status,
        value=overall_value,
        confidence=overall_conf,
        groups=tuple(groups),
    )


def _status_from_confidence(level: Confidence) -> ResolutionStatus:
    """Accepted at HIGH or better; merely supported below that.

    The threshold is intentionally blunt. What makes a conclusion *actionable*
    is not this status but the capability gate that consumes it, which states
    its own bar per requirement. This status exists for reporting.
    """
    return ResolutionStatus.ACCEPTED if level >= Confidence.HIGH else ResolutionStatus.SUPPORTED
