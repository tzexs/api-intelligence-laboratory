"""Confidence, derived -- never stored.

Discovery 01 section 43 Risk 2 rejects a decorative ``confidence = 0.87``: you
cannot say why it is 0.87, what evidence produced it, or what action is safe at
that number. So confidence here is an ordinal level plus a written rationale,
computed from the evidence, and recomputed on every read.

Discovery 01 section 29 is the load-bearing requirement: there is **no**
universal ordering such as ``observed > documented > customer``, because the
correct ordering is claim-specific. Observing a field in a response is strong
evidence the field exists, and almost no evidence about what it means.

That asymmetry is encoded in ``_AUTHORITY``: per predicate, how much authority
each kind of evidence carries. The table is a pre-registered prediction. When
the corpus contradicts a row, the row changes and the change is a finding.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import IntEnum

from lab.core.evidence import NON_AUTHORITATIVE_KINDS, EvidenceKind
from lab.core.predicates import Predicate


class Confidence(IntEnum):
    """Ordinal confidence. IntEnum so gates can compare with ``>=``."""

    VERY_LOW = 1
    LOW = 2
    MEDIUM = 3
    HIGH = 4
    VERY_HIGH = 5

    def __str__(self) -> str:  # pragma: no cover - display only
        return self.name.lower()


#: Authority a kind of evidence carries by default, on a 0-5 scale.
#: INFERRED is 0: mission section 9 -- AI output is a candidate hypothesis, so
#: it can never lift a conclusion on its own, only suggest one worth testing.
_DEFAULT_AUTHORITY: dict[EvidenceKind, int] = {
    EvidenceKind.INFERRED: 0,
    EvidenceKind.DOCUMENTED: 2,
    EvidenceKind.CUSTOMER_PROVIDED: 2,
    EvidenceKind.SPECIFIED: 3,
    EvidenceKind.PROVIDER_PROVIDED: 3,
    EvidenceKind.DERIVED: 3,
    EvidenceKind.OBSERVED: 4,
    EvidenceKind.EXPERIMENTAL: 5,
}

#: Per-predicate overrides. Each entry states a hypothesis about which sources
#: are actually trustworthy for that kind of knowledge, and each is a row of
#: Discovery 01 section 18 that the corpus can now score.
_AUTHORITY: dict[Predicate, dict[EvidenceKind, int]] = {
    # A spec asserting an operation exists is nearly as good as calling it;
    # calling it successfully is definitive.
    Predicate.OPERATION_EXISTS: {EvidenceKind.SPECIFIED: 4, EvidenceKind.OBSERVED: 5},
    # Reachability is a runtime property. A document cannot establish it at
    # all: this is the sharpest documented-versus-observed distinction we have.
    Predicate.OPERATION_REACHABLE: {
        EvidenceKind.SPECIFIED: 1,
        EvidenceKind.DOCUMENTED: 1,
        EvidenceKind.OBSERVED: 5,
    },
    # Seeing a field tells you it exists. Nothing more.
    Predicate.FIELD_EXISTS: {EvidenceKind.OBSERVED: 5, EvidenceKind.SPECIFIED: 4},
    # The critical row. Discovery 01 section 11 / mission section 6: a field's
    # *meaning* is not established by observing it, however many times. Only a
    # controlled mutation can raise "this is the modification time" above the
    # level of a plausible guess -- so OBSERVED is demoted to the same rank as
    # documentation, and only EXPERIMENTAL reaches the top.
    Predicate.FIELD_SEMANTIC_ROLE: {
        EvidenceKind.OBSERVED: 2,
        EvidenceKind.SPECIFIED: 2,
        EvidenceKind.DOCUMENTED: 2,
        EvidenceKind.DERIVED: 3,
        EvidenceKind.CUSTOMER_PROVIDED: 3,
        EvidenceKind.PROVIDER_PROVIDED: 4,
        EvidenceKind.EXPERIMENTAL: 5,
    },
    # Discovery 01 section 9: pagination is typically under-described by specs
    # and settled by behaviour.
    Predicate.COLLECTION_PAGINATION_STYLE: {
        EvidenceKind.SPECIFIED: 2,
        EvidenceKind.DOCUMENTED: 2,
        EvidenceKind.OBSERVED: 5,
    },
    Predicate.COLLECTION_PAGINATION_TERMINATION: {
        EvidenceKind.SPECIFIED: 2,
        EvidenceKind.OBSERVED: 4,
        EvidenceKind.EXPERIMENTAL: 5,
    },
    # A documented maximum page size is frequently wrong or silently clamped;
    # only probing settles it.
    Predicate.COLLECTION_MAX_PAGE_SIZE: {
        EvidenceKind.SPECIFIED: 2,
        EvidenceKind.DOCUMENTED: 2,
        EvidenceKind.EXPERIMENTAL: 5,
    },
    # A parameter being accepted is not proof it filters. Only an experiment
    # comparing filtered and unfiltered result sets establishes that.
    Predicate.FILTER_SUPPORTED: {
        EvidenceKind.SPECIFIED: 2,
        EvidenceKind.OBSERVED: 3,
        EvidenceKind.EXPERIMENTAL: 5,
    },
    # Boundary inclusivity is only ever established by a differential probe.
    Predicate.FILTER_BOUNDARY_INCLUSIVE: {
        EvidenceKind.SPECIFIED: 1,
        EvidenceKind.DOCUMENTED: 1,
        EvidenceKind.OBSERVED: 2,
        EvidenceKind.EXPERIMENTAL: 5,
    },
    # Discovery 01 section 34: a single 429 is not a rate limit model.
    Predicate.RATELIMIT_SIGNAL: {EvidenceKind.OBSERVED: 4, EvidenceKind.DOCUMENTED: 3},
    # Discovery 01 section 12: absence of an observable deletion mechanism is
    # a conclusion that documentation genuinely can support, because the
    # provider is the authority on whether one exists.
    Predicate.DELETION_OBSERVABILITY: {
        EvidenceKind.DOCUMENTED: 3,
        EvidenceKind.PROVIDER_PROVIDED: 4,
        EvidenceKind.OBSERVED: 4,
        EvidenceKind.EXPERIMENTAL: 5,
    },
}

#: Authority rank -> baseline confidence before adjustment.
_RANK_TO_CONFIDENCE: dict[int, Confidence] = {
    0: Confidence.VERY_LOW,
    1: Confidence.VERY_LOW,
    2: Confidence.LOW,
    3: Confidence.MEDIUM,
    4: Confidence.HIGH,
    5: Confidence.VERY_HIGH,
}


def authority(predicate: Predicate, kind: EvidenceKind) -> int:
    """Authority rank of ``kind`` for ``predicate``."""
    return _AUTHORITY.get(predicate, {}).get(kind, _DEFAULT_AUTHORITY[kind])


@dataclass(frozen=True)
class ConfidenceAssessment:
    """A confidence level together with the reasoning that produced it."""

    level: Confidence
    rationale: str
    strongest_kind: EvidenceKind | None
    supporting_kinds: tuple[EvidenceKind, ...]
    contradicting_kinds: tuple[EvidenceKind, ...]

    def explain(self) -> str:  # pragma: no cover - display only
        return f"{self.level}: {self.rationale}"


def assess(
    predicate: Predicate,
    supporting: list[EvidenceKind],
    contradicting: list[EvidenceKind],
) -> ConfidenceAssessment:
    """Derive a confidence level for one value of one (subject, predicate).

    The rules, in order, each with a stated reason:

    1. **Baseline is the strongest single kind of supporting evidence.** Weak
       evidence does not accumulate into strong evidence; ten sightings of a
       field still say nothing about its meaning.
    2. **+1 for independent corroboration** -- two or more *distinct* kinds
       agreeing. Distinctness matters: two runs of the same probe are one kind
       of evidence observed twice, not two kinds.
    3. **-1 for a *credible* contradiction**, capped at MEDIUM while one
       stands. Discovery 01 section 28: an unresolved conflict is a reason to
       be less sure, not a tie to be silently broken.

       "Credible" means within one authority rank of the strongest support.
       A materially weaker source disagreeing is not grounds for doubt --
       deciding that is precisely what the per-predicate authority table is
       for. A naming heuristic guessing "offset" does not make a direct
       observation of cursor pagination uncertain; it makes the heuristic
       wrong. The disagreement is still recorded and still reported as a
       contradiction, it simply does not lower confidence.
    4. **Non-authoritative evidence alone caps at VERY_LOW.** Mission section
       9: AI output is a hypothesis to test, not a conclusion.
    """
    if not supporting:
        return ConfidenceAssessment(
            level=Confidence.VERY_LOW,
            rationale="no supporting evidence",
            strongest_kind=None,
            supporting_kinds=(),
            contradicting_kinds=tuple(sorted(set(contradicting))),
        )

    distinct = sorted(set(supporting), key=lambda k: authority(predicate, k), reverse=True)
    strongest = distinct[0]
    rank = authority(predicate, strongest)
    level = _RANK_TO_CONFIDENCE[rank]
    reasons = [f"strongest support is {strongest} (authority {rank} for {predicate})"]

    if len(distinct) >= 2:
        level = Confidence(min(int(level) + 1, int(Confidence.VERY_HIGH)))
        reasons.append(f"corroborated by {len(distinct)} independent evidence kinds")

    credible = [k for k in set(contradicting) if authority(predicate, k) >= rank - 1]
    if credible:
        level = Confidence(max(int(level) - 1, int(Confidence.VERY_LOW)))
        level = Confidence(min(int(level), int(Confidence.MEDIUM)))
        kinds = ", ".join(sorted({str(k) for k in credible}))
        reasons.append(f"capped at medium: credibly contradicted by {kinds}")
    elif contradicting:
        kinds = ", ".join(sorted({str(k) for k in set(contradicting)}))
        reasons.append(
            f"contradicted by {kinds}, which carries materially less authority for this "
            f"predicate; recorded but not treated as grounds for doubt"
        )

    if all(k in NON_AUTHORITATIVE_KINDS for k in distinct):
        level = Confidence.VERY_LOW
        reasons.append("all support is non-authoritative (hypothesis only)")

    return ConfidenceAssessment(
        level=level,
        rationale="; ".join(reasons),
        strongest_kind=strongest,
        supporting_kinds=tuple(distinct),
        contradicting_kinds=tuple(sorted(set(contradicting))),
    )
