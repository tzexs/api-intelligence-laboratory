"""Does a sort parameter reorder anything, and is the default order stable?

Two questions, one request each.

The second is the one that matters for ingestion and the one nobody documents:
an offset-paged read over an API with no stable default order silently skips and
duplicates records, and nothing in any response reveals it.

Two identical requests are compared by the recorded body hash. That makes the
test asymmetric, and the asymmetry is worth stating: a difference is real
evidence that *something* moved, while sameness across two calls seconds apart
is very weak evidence of stability. Neither result is reported as a property of
the API.
"""

from __future__ import annotations

from typing import Any

from lab.bench.evidence import Observation, ObservationStatus
from lab.bench.experiments.base import Bench
from lab.bench.experiments.registry import register
from lab.bench.inspect import Structure
from lab.bench.model import EndpointDefinition, is_unknown
from lab.runtime.recorder import Interaction


def _signature(structure: Structure, interaction: Interaction) -> str | None:
    """The recorded body hash, when the response held records at all.

    The hash rather than a structural summary: a reordering leaves the record
    count and the key set untouched, so anything coarser would report "stable"
    for exactly the case this experiment exists to catch. The cost is the
    opposite error — a volatile field makes every response differ — and the
    interpretation below says which way each result can fail.
    """
    if not structure.candidates or interaction.response is None:
        return None
    return interaction.response.body_sha256


def _sort_params(endpoint: EndpointDefinition) -> list[str]:
    declared = endpoint.declared.ordering.value
    if is_unknown(declared) or not isinstance(declared, list):
        return []
    return [str(n) for n in declared]


class OrderingBehaviour:
    id = "ordering"
    title = "Whether ordering is controllable and whether the default is stable"
    hypothesis = "The endpoint returns records in a controllable and repeatable order."
    requires_runtime = True

    def applicable(
        self, endpoint: EndpointDefinition, settings: dict[str, Any] | None = None
    ) -> tuple[bool, str]:
        return True, ""

    def run(self, bench: Bench) -> Observation:
        endpoint = bench.endpoint
        observation = bench.observation(
            self.id,
            self.hypothesis,
            design="repeat probe for default stability; one variation if a sort parameter exists",
        )
        sort_params = _sort_params(endpoint)
        observation.findings["sort_parameters"] = sort_params or "unknown"

        baseline = bench.sample(observation)
        if baseline is None:
            return (
                observation
                if observation.status.value == "blocked"
                else observation.inconclusive("no baseline response")
            )
        if not bench.ok(baseline):
            return observation.inconclusive(
                f"baseline returned HTTP {bench.status_of(baseline)}"
            )

        first_signature = _signature(bench.inspect(baseline), baseline)
        if first_signature is None:
            return observation.inconclusive(
                "the baseline response contains no record candidate, so there is no order "
                "to compare"
            )

        # -- default-order stability: the same request twice -----------------
        repeat_plan = bench.plan()
        repeat = bench.send(repeat_plan, observation)
        findings: dict[str, Any] = {}
        if repeat is not None and bench.ok(repeat):
            second_signature = _signature(bench.inspect(repeat), repeat)
            findings["default_order_repeatable"] = first_signature == second_signature
            if first_signature == second_signature:
                observation.note(
                    "two identical requests returned byte-identical responses. Ordering was "
                    "stable across these two calls; stability under concurrent writes, and "
                    "over a longer interval, is untested"
                )
            else:
                observation.note(
                    "two identical requests returned DIFFERENT responses. Either the order or "
                    "the data changed between them — this probe cannot separate those — and "
                    "an offset-paged read over an unstable order skips and duplicates records"
                )
        else:
            observation.note("the repeat request did not return a comparable response")

        # -- controllability -------------------------------------------------
        if not sort_params:
            findings["ordering_controllable"] = "unknown"
            observation.findings.update(findings)
            observation.note(
                "no parameter is nominated as an ordering control, so controllability was "
                "not tested. Absence of a sort parameter in the specification is not evidence "
                "that order cannot be controlled"
            )
            return observation.finish(ObservationStatus.COMPLETED)

        name = sort_params[0]
        param = endpoint.parameter(name)
        value = (
            param.enum[0]
            if param is not None and isinstance(param.enum, list) and param.enum
            else None
        )
        if value is None:
            findings["ordering_controllable"] = "unknown"
            observation.findings.update(findings)
            observation.note(
                f"parameter {name!r} is nominated as an ordering control but enumerates no "
                f"legal values, so any value sent would be invented"
            )
            return observation.finish(ObservationStatus.COMPLETED)

        sorted_plan = bench.plan().with_query(**{name: value})
        sorted_interaction = bench.send(sorted_plan, observation)
        if sorted_interaction is None or not bench.ok(sorted_interaction):
            findings["ordering_controllable"] = "unknown"
            observation.note(
                f"{name}={value!r} returned HTTP {bench.status_of(sorted_interaction)}"
            )
        else:
            sorted_signature = _signature(bench.inspect(sorted_interaction), sorted_interaction)
            findings["ordering_controllable"] = sorted_signature != first_signature
            observation.note(
                f"{name}={value!r}: response "
                f"{'changed' if sorted_signature != first_signature else 'unchanged'}"
            )

        observation.findings.update(findings)
        return observation.finish(ObservationStatus.COMPLETED)


register(OrderingBehaviour())
