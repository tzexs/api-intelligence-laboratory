"""Source comparison -- the measurement behind X-03 and Discovery 01 section 18.

For every (subject, predicate) the laboratory knows anything about, which
*families* of source carried the knowledge, and did they agree?

Discovery 01 section 18 presents a table of which sources are strong for which
knowledge domain. Proposal 0001 section 0.4 treats that table as a
pre-registered prediction rather than a result. This module scores it: for each
knowledge domain, how often did each source family carry the claim, and how
often was it later contradicted by something stronger?
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from enum import StrEnum

from lab.core.evidence import EvidenceKind
from lab.core.predicates import Predicate
from lab.resolve.resolver import Resolution, ResolvedView


class SourceFamily(StrEnum):
    """Coarse grouping of evidence kinds, for cross-source comparison."""

    STATIC = "static"       # specified, documented
    RUNTIME = "runtime"     # observed, experimental
    HUMAN = "human"         # customer, provider
    COMPUTED = "computed"   # derived, inferred


_FAMILY: dict[EvidenceKind, SourceFamily] = {
    EvidenceKind.SPECIFIED: SourceFamily.STATIC,
    EvidenceKind.DOCUMENTED: SourceFamily.STATIC,
    EvidenceKind.OBSERVED: SourceFamily.RUNTIME,
    EvidenceKind.EXPERIMENTAL: SourceFamily.RUNTIME,
    EvidenceKind.CUSTOMER_PROVIDED: SourceFamily.HUMAN,
    EvidenceKind.PROVIDER_PROVIDED: SourceFamily.HUMAN,
    EvidenceKind.DERIVED: SourceFamily.COMPUTED,
    EvidenceKind.INFERRED: SourceFamily.COMPUTED,
}


def family(kind: EvidenceKind) -> SourceFamily:
    return _FAMILY[kind]


class Classification(StrEnum):
    """The four outcomes X-03 requires every predicate to land in."""

    AGREEMENT = "agreement"
    CONTRADICTION = "contradiction"
    STATIC_ONLY = "static_only"
    RUNTIME_ONLY = "runtime_only"
    HUMAN_ONLY = "human_only"
    COMPUTED_ONLY = "computed_only"


@dataclass(frozen=True)
class SourceComparison:
    subject_ref: str
    predicate: Predicate
    classification: Classification
    families: tuple[SourceFamily, ...]
    accepted_value: object
    contradicted_values: tuple[object, ...]
    detail: str


def classify(resolution: Resolution) -> SourceComparison:
    families = sorted(
        {family(k) for g in resolution.groups for k in g.evidence_kinds},
        key=lambda f: f.value,
    )

    contradicted = tuple(
        g.value for g in resolution.groups[1:] if g.value != resolution.value
    )

    if resolution.is_contested and contradicted:
        classification = Classification.CONTRADICTION
        detail = (
            f"accepted {resolution.value!r} over {list(contradicted)!r}; "
            f"{resolution.confidence.rationale}"
        )
    elif len(families) >= 2:
        classification = Classification.AGREEMENT
        detail = f"{len(families)} source families agree on {resolution.value!r}"
    else:
        only = families[0] if families else SourceFamily.COMPUTED
        classification = Classification[f"{only.name}_ONLY"]
        detail = f"only {only} evidence exists for {resolution.value!r}"

    return SourceComparison(
        subject_ref=resolution.subject.ref,
        predicate=resolution.predicate,
        classification=classification,
        families=tuple(families),
        accepted_value=resolution.value,
        contradicted_values=contradicted,
        detail=detail,
    )


def compare_sources(view: ResolvedView) -> list[SourceComparison]:
    """Classify every resolution in the view. Every one lands in exactly one class."""
    out = [classify(r) for r in view.resolutions.values()]
    return sorted(out, key=lambda c: (c.predicate.value, c.subject_ref))


@dataclass(frozen=True)
class DomainScore:
    """How a source family performed for one knowledge domain (predicate)."""

    predicate: Predicate
    family: SourceFamily
    carried: int
    contradicted: int

    @property
    def contradiction_rate(self) -> float:
        return self.contradicted / self.carried if self.carried else 0.0


def score_source_table(view: ResolvedView) -> list[DomainScore]:
    """Score Discovery 01 section 18's prediction against actual evidence.

    ``carried`` counts how often a family supported *any* value for a
    predicate; ``contradicted`` counts how often the value it supported lost to
    a better-evidenced one. A family with a high contradiction rate for a
    domain is one the product should stop trusting there.
    """
    carried: dict[tuple[Predicate, SourceFamily], int] = defaultdict(int)
    lost: dict[tuple[Predicate, SourceFamily], int] = defaultdict(int)

    for res in view.resolutions.values():
        for group in res.groups:
            fams = {family(k) for k in group.evidence_kinds}
            is_loser = res.is_contested and group.value != res.value
            for fam in fams:
                carried[(res.predicate, fam)] += 1
                if is_loser:
                    lost[(res.predicate, fam)] += 1

    return sorted(
        (
            DomainScore(
                predicate=pred,
                family=fam,
                carried=count,
                contradicted=lost.get((pred, fam), 0),
            )
            for (pred, fam), count in carried.items()
        ),
        key=lambda s: (s.predicate.value, s.family.value),
    )
