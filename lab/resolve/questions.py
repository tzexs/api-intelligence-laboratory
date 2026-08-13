"""Open questions: unsatisfied requirement -> a question someone must answer.

Discovery 01 section 21 and mission section 15 both want the system to
recognise when it does not know something. A question here is not generated
because a field was missing from a schema -- it is generated because a
*capability* is blocked, and it carries what kind of answer would unblock it.

The split by ``Satisfiability`` is the product-relevant output:

- ``STATIC`` / ``EXPERIMENT`` questions are automation backlog.
- ``MUTATING_EXPERIMENT`` questions are answerable only where we have write
  access, so in production they become human questions.
- ``HUMAN`` questions are the automation boundary, measured rather than assumed.
"""

from __future__ import annotations

from dataclasses import dataclass

from lab.capabilities.gates import Satisfiability, Unsatisfied
from lab.capabilities.readiness import GateResult
from lab.core.context import Environment


@dataclass(frozen=True)
class OpenQuestion:
    id: str
    capability: str
    collection_ref: str
    question: str
    why_it_matters: str
    how_to_answer: str
    addressed_to: Satisfiability
    blocking_requirement: str

    @property
    def needs_human(self) -> bool:
        return self.addressed_to is Satisfiability.HUMAN


def questions_from(result: GateResult, environment: Environment) -> list[OpenQuestion]:
    """Turn a gate's unsatisfied requirements into answerable questions."""
    out: list[OpenQuestion] = []
    for report in result.missing:
        req = report.requirement
        addressed = req.satisfiability

        # A mutating experiment is only available where we are permitted to
        # write. Everywhere else the same requirement becomes a human question
        # -- which is exactly why X-02 sub-claim 3 is the decisive one.
        if addressed is Satisfiability.MUTATING_EXPERIMENT and environment not in (
            Environment.SANDBOX,
            Environment.SIMULATED,
        ):
            addressed = Satisfiability.HUMAN

        subject = report.subject.ref if report.subject else result.collection.ref
        out.append(
            OpenQuestion(
                id=f"{result.capability}:{req.id}:{result.collection.ref}",
                capability=result.capability,
                collection_ref=result.collection.ref,
                question=_phrase(report.reason, req.description, subject),
                why_it_matters=(
                    f"'{result.capability}' cannot be planned safely without it "
                    f"({report.detail})"
                ),
                how_to_answer=req.remedy or "unspecified",
                addressed_to=addressed,
                blocking_requirement=req.id,
            )
        )
    return out


def _phrase(reason: Unsatisfied | None, description: str, subject: str) -> str:
    match reason:
        case Unsatisfied.NO_SUBJECT:
            return f"For {subject}: no candidate found. {description}?"
        case Unsatisfied.NO_CLAIM:
            return f"For {subject}: nothing is known. {description}?"
        case Unsatisfied.CONFIDENCE_TOO_LOW:
            return f"For {subject}: can you confirm -- {description}?"
        case Unsatisfied.EVIDENCE_KIND_MISSING:
            return (
                f"For {subject}: we have only weaker evidence. Can this be demonstrated "
                f"rather than asserted -- {description}?"
            )
        case Unsatisfied.VALUE_MISMATCH:
            return f"For {subject}: the observed answer blocks this capability. {description}?"
        case Unsatisfied.DISPUTED:
            return f"For {subject}: sources disagree and we cannot break the tie. {description}?"
        case _:
            return f"For {subject}: {description}?"
