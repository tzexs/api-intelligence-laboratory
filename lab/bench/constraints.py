"""Cross-parameter rules, checked before a request is spent.

Three kinds, all of them forced by a provider rejecting a request the
specification said was legal. None of them is inferrable from a schema, and
none of them is guessed here: a constraint exists only because someone wrote it
into an endpoint definition, with a basis and usually a link to the run that
demonstrated it.

The checker is advisory by design. A violation is reported and the engineer can
still send -- because a constraint recorded from one observation may be wrong,
and the cheapest way to find out is to violate it and read the response. What
must not happen is spending a request on a combination we already know gets
rejected *without saying so first*.

Two generic checks exist beside the declared ones, both about date pairs:
sending a lower bound with no upper bound, and sending a window wider than a
declared cap. Findings 0006 §6.1 recorded 14 endpoints where the first turned a
well-formed request into a 400 that read like an endpoint fault.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from typing import Any

from lab.bench.model import BenchConfig, Constraint, EndpointDefinition, is_unknown
from lab.bench.plan import END_NAMES, START_NAMES


@dataclass(frozen=True)
class Violation:
    """A rule the request as configured does not satisfy."""

    kind: str
    parameters: tuple[str, ...]
    message: str
    basis: str
    #: ``True`` when sending anyway is known to fail; ``False`` when the rule is
    #: a caution. Nothing here refuses to send either way.
    certain: bool = True
    evidence: str | None = None

    def to_json(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "parameters": list(self.parameters),
            "message": self.message,
            "basis": self.basis,
            "certain": self.certain,
            "evidence": self.evidence,
        }


def _parse_date(value: Any) -> date | None:
    if not isinstance(value, str) or len(value) < 8:
        return None
    text = value.replace("Z", "+00:00")
    try:
        return datetime.fromisoformat(text).date()
    except ValueError:
        try:
            return date.fromisoformat(value[:10])
        except ValueError:
            return None


def _check_declared(constraint: Constraint, sent: dict[str, Any]) -> Violation | None:
    present = [p for p in constraint.parameters if p in sent and sent[p] is not None]

    if constraint.kind == "mutually_exclusive":
        if len(present) > 1:
            return Violation(
                kind=constraint.kind,
                parameters=tuple(present),
                message=(
                    constraint.note
                    or f"{present} cannot be sent together; the provider rejects the combination"
                ),
                basis=constraint.basis,
                evidence=constraint.evidence,
            )
        return None

    if constraint.kind == "required_together":
        if present and len(present) != len(constraint.parameters):
            missing = [p for p in constraint.parameters if p not in present]
            return Violation(
                kind=constraint.kind,
                parameters=tuple(constraint.parameters),
                message=(
                    constraint.note
                    or f"{present} was supplied without {missing}; the provider requires all of "
                    f"{list(constraint.parameters)} together"
                ),
                basis=constraint.basis,
                evidence=constraint.evidence,
            )
        return None

    if constraint.kind == "max_range_days":
        if len(present) < 2 or is_unknown(constraint.value):
            return None
        bounds = [_parse_date(sent[p]) for p in present[:2]]
        if any(b is None for b in bounds):
            return None
        span = abs((bounds[1] - bounds[0]).days)
        cap = int(constraint.value)
        if span > cap:
            return Violation(
                kind=constraint.kind,
                parameters=tuple(present[:2]),
                message=(
                    f"the span between {present[0]} and {present[1]} is {span} days; the "
                    f"provider caps it at {cap}"
                    + (f". {constraint.note}" if constraint.note else "")
                ),
                basis=constraint.basis,
                evidence=constraint.evidence,
            )
    return None


def _check_unpaired_window(
    endpoint: EndpointDefinition, sent: dict[str, Any]
) -> list[Violation]:
    """A lower bound with no upper bound, or the reverse.

    Generic rather than declared: it is derivable from the endpoint's own
    parameter names plus the fact that a bound was sent. Findings 0006 §6.1 —
    an unpaired bound is strictly worse than no filter, because it converts a
    working request into a rejection that looks like the endpoint's fault.
    """
    names = endpoint.declared.date_params.value
    if not isinstance(names, list) or len(names) < 2:
        return []

    lower = {n.lower(): n for n in names}
    starts = [lower[c] for c in START_NAMES if c in lower]
    ends = [lower[c] for c in END_NAMES if c in lower]
    if not starts or not ends:
        # Only one side is recognisable by name. The pair, if there is one, is
        # not something this check can identify -- and saying so is better than
        # inventing a pairing.
        return []

    sent_start = [n for n in starts if n in sent and sent[n] is not None]
    sent_end = [n for n in ends if n in sent and sent[n] is not None]
    if bool(sent_start) == bool(sent_end):
        return []

    supplied = sent_start or sent_end
    missing = ends if sent_start else starts
    return [
        Violation(
            kind="required_together",
            parameters=tuple(supplied + missing),
            message=(
                f"{supplied} was sent without {missing}. An unpaired date bound is usually "
                f"rejected, and the rejection reads as an endpoint fault rather than a "
                f"configuration one. Send both bounds or neither."
            ),
            basis="heuristic",
            certain=False,
        )
    ]


def applicable_constraints(
    endpoint: EndpointDefinition, config: BenchConfig | None = None
) -> list[Constraint]:
    """This endpoint's own rules, plus the API-wide ones that concern it.

    An API-level constraint applies only when the endpoint declares *every*
    parameter it names — otherwise a rule about ``forecast_days`` would attach
    to an operation that has no such parameter and report violations that
    cannot occur.
    """
    out = list(endpoint.constraints)
    if config is None:
        return out
    declared = {p.name for p in endpoint.parameters} | set(endpoint.path_variables)
    own = {(c.kind, c.parameters) for c in out}
    for constraint in config.constraints:
        if (constraint.kind, constraint.parameters) in own:
            continue
        if set(constraint.parameters) <= declared:
            out.append(constraint)
    return out


def check(
    endpoint: EndpointDefinition,
    sent: dict[str, Any],
    config: BenchConfig | None = None,
) -> list[Violation]:
    """Every rule this request violates. Empty means nothing known is broken.

    "Nothing known" is the honest reading: an endpoint with no declared
    constraints and a paired window returns ``[]`` whether it is about to
    succeed or about to fail for a reason nobody has recorded yet.
    """
    out: list[Violation] = []
    for constraint in applicable_constraints(endpoint, config):
        violation = _check_declared(constraint, sent)
        if violation is not None:
            out.append(violation)
    out.extend(_check_unpaired_window(endpoint, sent))
    return out
