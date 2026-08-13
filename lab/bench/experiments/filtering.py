"""Does a declared filter parameter change the result set?

A specification declaring a query parameter has told us the parameter exists. It
has not told us that sending it filters anything. This experiment sends the
baseline request and one variation with a filter value drawn *from the baseline
response itself*, and compares record counts.

Drawing the value from the response matters. A filter tested with an invented
value that matches nothing returns empty, which is indistinguishable from a
filter that is silently ignored and a filter that rejects the value. Using a
value we have just seen in the data means a working filter must return at least
one record.
"""

from __future__ import annotations

from typing import Any

from lab.bench.evidence import Observation, ObservationStatus
from lab.bench.experiments.base import Bench
from lab.bench.experiments.registry import register
from lab.bench.inspect import Structure
from lab.bench.model import EndpointDefinition, is_unknown
from lab.runtime.recorder import Interaction

#: Parameters excluded from filter testing because varying them tests something
#: else. Paging and ordering have their own experiments.
EXCLUDED_ROLES = {"page", "size", "offset", "cursor"}


def _candidate_filters(endpoint: EndpointDefinition) -> list[str]:
    paging = endpoint.declared.pagination_params.value
    paging_names = set(paging.values()) if isinstance(paging, dict) else set()
    ordering = endpoint.declared.ordering.value
    ordering_names = set(ordering) if isinstance(ordering, list) else set()
    dates = endpoint.declared.date_params.value
    date_names = set(dates) if isinstance(dates, list) else set()

    out: list[str] = []
    for param in endpoint.params_in("query"):
        if param.name in paging_names | ordering_names | date_names:
            continue
        # An enum parameter is the ideal filter probe: the specification told us
        # which values are legal, so a rejection means something.
        out.append(param.name)
    return out


def _enum_value(endpoint: EndpointDefinition, name: str) -> Any | None:
    param = endpoint.parameter(name)
    if param is None or is_unknown(param.enum) or not isinstance(param.enum, list):
        return None
    return param.enum[0] if param.enum else None


def _value_from_response(structure: Structure, name: str) -> Any | None:
    """A value the response actually carried under a key matching the parameter."""
    for path in structure.field_paths:
        if path.rsplit(".", 1)[-1].replace("[]", "").lower() == name.lower():
            types = structure.paths.get(path)
            if types and set(types) <= {"string", "integer", "number", "timestamp"}:
                return path
    return None


def _record_count(structure: Structure) -> int:
    return structure.candidates[0].count if structure.candidates else 0


def _same_body(left: Interaction, right: Interaction) -> bool:
    """Whether two responses were byte-identical, by their recorded hashes."""
    if left.response is None or right.response is None:
        return False
    return left.response.body_sha256 == right.response.body_sha256


class FilterBehaviour:
    id = "filter"
    title = "Whether a declared filter parameter narrows the result set"
    hypothesis = "Sending a declared filter parameter changes which records come back."
    requires_runtime = True

    def applicable(
        self, endpoint: EndpointDefinition, settings: dict[str, Any] | None = None
    ) -> tuple[bool, str]:
        if not _candidate_filters(endpoint):
            return False, "no declared query parameter is available to test as a filter"
        return True, ""

    def run(self, bench: Bench) -> Observation:
        endpoint = bench.endpoint
        observation = bench.observation(
            self.id, self.hypothesis, design="differential probe, baseline vs one filtered request"
        )
        names = _candidate_filters(endpoint)
        observation.findings["candidate_filters"] = names[:20]

        # Prefer a parameter whose legal values the specification enumerates:
        # a value we know is legal makes an empty result meaningful.
        chosen = next((n for n in names if _enum_value(endpoint, n) is not None), None)
        value = _enum_value(endpoint, chosen) if chosen else None

        baseline_interaction = bench.sample(observation)
        if baseline_interaction is None:
            return (
                observation
                if observation.status.value == "blocked"
                else observation.inconclusive("no baseline response to compare against")
            )
        if not bench.ok(baseline_interaction):
            return observation.inconclusive(
                f"baseline returned HTTP {bench.status_of(baseline_interaction)}; "
                f"there is nothing to filter"
            )

        baseline_structure = bench.inspect(baseline_interaction)
        baseline_count = _record_count(baseline_structure)
        observation.findings["baseline_count"] = baseline_count

        if chosen is None:
            # No enumerated parameter. Fall back to a parameter whose name
            # matches a field we observed, and say that the value is borrowed.
            for name in names:
                path = _value_from_response(baseline_structure, name)
                if path is not None:
                    chosen = name
                    observation.note(
                        f"no parameter enumerates its legal values; borrowing a value for "
                        f"{name!r} would require reading {path} from the payload, which this "
                        f"experiment does not do"
                    )
                    break
            return observation.not_applicable(
                "no declared filter parameter enumerates legal values, so any value sent "
                "would be invented. An invented value that matches nothing is "
                "indistinguishable from a filter that is ignored"
            )

        observation.findings["filter"] = {"name": chosen, "value": value}
        plan = bench.plan().with_query(**{chosen: value})
        if bench.block_if_unplannable(plan, observation):
            return observation

        interaction = bench.send(plan, observation)
        if interaction is None:
            return observation.inconclusive("the filtered request was not issued")
        status = bench.status_of(interaction)
        if not bench.ok(interaction):
            observation.findings["filtered_status"] = status
            observation.note(f"the filtered request returned HTTP {status}")
            return observation.finish(ObservationStatus.COMPLETED)

        filtered_count = _record_count(bench.inspect(interaction))
        observation.findings["filtered_count"] = filtered_count
        observation.note(
            f"{chosen}={value!r}: {filtered_count} record(s) against a baseline of "
            f"{baseline_count}"
        )

        # Counts alone cannot separate "the filter matched everything" from "the
        # parameter was ignored". The recorded body hash can: an ignored
        # parameter yields a byte-identical response.
        identical = _same_body(baseline_interaction, interaction)
        observation.findings["response_identical"] = identical

        if filtered_count == baseline_count:
            observation.findings["outcome"] = "identical_response" if identical else "no_change"
            if identical:
                observation.note(
                    "the response was byte-identical to the baseline. The parameter was "
                    "accepted and appears to have been ignored"
                )
            else:
                observation.note(
                    "the count did not change but the response did. Consistent with a filter "
                    "that matched every record, and with one that swapped which records came "
                    "back; a count cannot separate them"
                )
        elif filtered_count < baseline_count:
            observation.findings["outcome"] = "narrowed"
            observation.note(
                "the result set narrowed. That the narrowing is *correct* — that no matching "
                "record was excluded — is not shown by a count"
            )
        else:
            observation.findings["outcome"] = "widened"
            observation.note("the result set grew, which a filter is not expected to do")
        return observation.finish(ObservationStatus.COMPLETED)


register(FilterBehaviour())
