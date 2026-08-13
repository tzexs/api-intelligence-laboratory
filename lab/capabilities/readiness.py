"""Gate evaluation: resolved view x gate -> ready, or exactly what is missing."""

from __future__ import annotations

from dataclasses import dataclass

from lab.capabilities.gates import (
    GATES,
    CapabilityGate,
    RequirementReport,
    Satisfiability,
    check_requirement,
)
from lab.core.claims import Subject
from lab.resolve.resolver import ResolvedView


@dataclass(frozen=True)
class GateResult:
    capability: str
    version: str
    collection: Subject
    ready: bool
    reports: tuple[RequirementReport, ...]
    #: Gates this one depends on that did not pass.
    blocked_by: tuple[str, ...] = ()

    @property
    def satisfied(self) -> list[RequirementReport]:
        return [r for r in self.reports if r.satisfied]

    @property
    def missing(self) -> list[RequirementReport]:
        """The unsatisfied requirements. Proposal 0001 section 0.3: this list
        is the answer to the mission's central question."""
        return [r for r in self.reports if not r.satisfied]

    @property
    def coverage(self) -> float:
        if not self.reports:
            return 1.0
        return len(self.satisfied) / len(self.reports)

    def missing_by_satisfiability(self) -> dict[Satisfiability, list[RequirementReport]]:
        out: dict[Satisfiability, list[RequirementReport]] = {}
        for report in self.missing:
            out.setdefault(report.requirement.satisfiability, []).append(report)
        return out


def evaluate_gate(
    gate: CapabilityGate, view: ResolvedView, collection: Subject
) -> GateResult:
    """Evaluate one gate. Dependencies are evaluated first and reported."""
    blocked: list[str] = []
    for dep_name in gate.requires:
        dep = GATES.get(dep_name)
        if dep is None:  # pragma: no cover - registry typo guard
            raise KeyError(f"{gate.name} requires unknown gate {dep_name!r}")
        if not evaluate_gate(dep, view, collection).ready:
            blocked.append(dep_name)

    ungrouped = [r for r in gate.requirements if r.subject_group is None]
    reports = [check_requirement(req, view, collection) for req in ungrouped]

    groups: dict[str, list] = {}
    for requirement in gate.requirements:
        if requirement.subject_group is not None:
            groups.setdefault(requirement.subject_group, []).append(requirement)
    for members in groups.values():
        reports.extend(_check_group(members, view, collection))

    order = {r.id: i for i, r in enumerate(gate.requirements)}
    reports.sort(key=lambda r: order[r.requirement.id])
    ready = all(r.satisfied for r in reports) and not blocked

    return GateResult(
        capability=gate.name,
        version=gate.version,
        collection=collection,
        ready=ready,
        reports=tuple(reports),
        blocked_by=tuple(blocked),
    )


def _check_group(
    members: list, view: ResolvedView, collection: Subject
) -> list[RequirementReport]:
    """Evaluate requirements that must all hold of the *same* subject.

    Checking each independently is unsound: "some field is a demonstrated
    modification time", "some field has a working filter" and "some field is
    never null" can all be true of three different fields while the collection
    has no usable watermark at all. So candidates are tried whole -- a subject
    only counts if it satisfies every member of the group.

    When no candidate satisfies all of them, the reports from the *most
    promising* candidate are returned, so the failure describes one coherent
    field rather than a mixture.
    """
    from lab.capabilities.gates import check_subject

    candidates = members[0].selector.select(view, collection)
    if not candidates:
        return [check_requirement(req, view, collection) for req in members]

    best: list[RequirementReport] | None = None
    for subject in candidates:
        attempt = [check_subject(req, view, subject) for req in members]
        if all(r.satisfied for r in attempt):
            return attempt
        if best is None or sum(r.satisfied for r in attempt) > sum(r.satisfied for r in best):
            best = attempt
    assert best is not None
    return best


def evaluate_all(view: ResolvedView, collection: Subject) -> list[GateResult]:
    """Evaluate every registered gate against one collection."""
    return [evaluate_gate(g, view, collection) for g in GATES.values()]


@dataclass(frozen=True)
class RequirementFrequency:
    """How often a requirement blocked a collection, across the corpus.

    This is the measurement Proposal 0001 section 0.3 promises: the
    requirements that gate *every* API are the candidate Minimum Safe Ingestion
    Knowledge, and the ones that only ever fail as ``HUMAN`` are the automation
    boundary.
    """

    requirement_id: str
    description: str
    satisfiability: Satisfiability
    blocked: int
    evaluated: int

    @property
    def block_rate(self) -> float:
        return self.blocked / self.evaluated if self.evaluated else 0.0


def requirement_frequencies(results: list[GateResult]) -> list[RequirementFrequency]:
    """Aggregate gate results into per-requirement block rates."""
    blocked: dict[str, int] = {}
    total: dict[str, int] = {}
    meta: dict[str, RequirementReport] = {}
    for result in results:
        for report in result.reports:
            rid = report.requirement.id
            total[rid] = total.get(rid, 0) + 1
            if not report.satisfied:
                blocked[rid] = blocked.get(rid, 0) + 1
            meta.setdefault(rid, report)

    out = [
        RequirementFrequency(
            requirement_id=rid,
            description=meta[rid].requirement.description,
            satisfiability=meta[rid].requirement.satisfiability,
            blocked=blocked.get(rid, 0),
            evaluated=total[rid],
        )
        for rid in sorted(total)
    ]
    return sorted(out, key=lambda f: (-f.block_rate, f.requirement_id))
