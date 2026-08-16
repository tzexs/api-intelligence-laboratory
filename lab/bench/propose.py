"""Where a parameter's value comes from, and on whose authority.

One function, used by both the planner and the workbench, so the value an
engineer sees proposed in the form is the value the request will actually
carry. Two implementations of this rule would drift, and a UI that shows a
different value than it sends is worse than a UI that shows nothing.

The proposal order for *documented* sources is::

    example  ->  default  ->  enum  ->  deterministic generation  ->  unresolved

``example`` first because it is the value the provider chose to illustrate the
parameter with, and Findings 0006 §5 found 55 Elexon operations blocked purely
because the planner never read one. ``unresolved`` last and explicitly: a
parameter nothing documents produces no value at all rather than a guess.

Operator input sits above every documented source and is applied by the planner,
not here. This module only answers "what does the documentation offer?".
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Any

from lab.bench.model import Parameter, is_unknown


class ValueSource(StrEnum):
    """Every way a value can reach a request. Closed, and ordered by authority.

    Kept separate from ``lab.bench.model.BASES``: that vocabulary grades what a
    *document claims about behaviour*, this one records where a *value* came
    from. Merging them would let "the provider documented this pagination style"
    and "the provider suggested this parameter value" share a label.
    """

    #: The engineer, in this request. Beats everything.
    CALLER = "caller"
    #: ``runtime.parameters`` in the endpoint definition file.
    ENDPOINT = "endpoint"
    #: ``default_parameters`` in the API's bench.yaml.
    BENCH_CONFIG = "bench.yaml"
    #: A coherent start/end pair generated from a date window.
    DATE_WINDOW = "date_window"
    #: The specification's own ``example`` for this parameter.
    SPEC_EXAMPLE = "spec_example"
    #: The specification's declared ``default``.
    SPEC_DEFAULT = "spec_default"
    #: The first member of the specification's ``enum``.
    SPEC_ENUM = "spec_enum"
    #: Derived deterministically, e.g. a date from the run's window.
    GENERATED = "generated"
    #: Nothing offers a value. Not a value -- the absence of one.
    UNRESOLVED = "unresolved"


#: Sources whose values the *provider* published, as opposed to ones we chose.
DOCUMENTED_SOURCES = frozenset(
    {ValueSource.SPEC_EXAMPLE, ValueSource.SPEC_DEFAULT, ValueSource.SPEC_ENUM}
)


@dataclass(frozen=True)
class Proposal:
    """A value the documentation offers for one parameter, and why."""

    parameter: str
    value: Any = None
    source: ValueSource = ValueSource.UNRESOLVED
    note: str = ""

    @property
    def resolved(self) -> bool:
        return self.source is not ValueSource.UNRESOLVED

    @property
    def documented(self) -> bool:
        return self.source in DOCUMENTED_SOURCES

    def to_json(self) -> dict[str, Any]:
        return {
            "parameter": self.parameter,
            "value": self.value if self.resolved else "unresolved",
            "source": str(self.source),
            "documented": self.documented,
            "resolved": self.resolved,
            "note": self.note,
        }


def propose(param: Parameter | None, *, name: str | None = None) -> Proposal:
    """What the specification offers for this parameter, in precedence order.

    Deliberately does *not* fabricate. A required string parameter with no
    example, no default and no enum returns ``UNRESOLVED`` -- because any value
    invented here would be sent as though it meant something, and an empty
    result caused by a made-up filter is indistinguishable from an endpoint
    with no data. Findings 0006 §5 records four Elexon operations in exactly
    this state; they stay blocked, and that is the correct outcome.
    """
    label = name or (param.name if param else "?")
    if param is None:
        return Proposal(
            parameter=label,
            note="the path is templated on this variable but the specification never declares it",
        )

    if not is_unknown(param.example):
        return Proposal(
            parameter=label,
            value=param.example,
            source=ValueSource.SPEC_EXAMPLE,
            note="the specification's own example for this parameter",
        )
    if not is_unknown(param.default):
        return Proposal(
            parameter=label,
            value=param.default,
            source=ValueSource.SPEC_DEFAULT,
            note="the specification's declared default",
        )
    if isinstance(param.enum, list) and param.enum:
        return Proposal(
            parameter=label,
            value=param.enum[0],
            source=ValueSource.SPEC_ENUM,
            note=f"first of {len(param.enum)} enumerated legal value(s)",
        )
    if param.format in ("date", "date-time"):
        # The only generation this module performs, and it is deterministic
        # given the run's window. Anything else would be invention.
        return Proposal(
            parameter=label,
            source=ValueSource.GENERATED,
            note="a date the run's window can supply deterministically",
        )
    return Proposal(
        parameter=label,
        note=(
            f"no example, default or enum for a {param.type} parameter; "
            f"any value sent would be invented"
        ),
    )


def proposals_for(parameters: tuple[Parameter, ...] | list[Parameter]) -> dict[str, Proposal]:
    return {p.name: propose(p) for p in parameters}
