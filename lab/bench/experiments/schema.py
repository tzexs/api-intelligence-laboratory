"""Documented field paths against observed field paths.

A difference, not a judgement. A path the specification declares and the sample
did not contain may be optional and simply absent from these records; a path the
response carried and the specification omits may be undocumented or may be an
extension. Both are recorded with counts, and neither is called an error.

The value of doing this per endpoint across a whole corpus is the aggregate:
"how often was the documentation right?" is answerable from these numbers and
not from any single one of them.
"""

from __future__ import annotations

from typing import Any

from lab.bench.evidence import Observation, ObservationStatus
from lab.bench.experiments.base import Bench
from lab.bench.experiments.registry import register
from lab.bench.inspect import compare_to_schema
from lab.bench.model import EndpointDefinition

#: Paths listed individually in the finding before it is truncated. The full
#: sets are recoverable from the recorded interaction and the artifact.
SAMPLE_SIZE = 25


class SchemaAgreement:
    id = "schema"
    title = "Documented schema against observed fields"
    hypothesis = "The response contains the fields its specification declares."
    requires_runtime = False

    def applicable(
        self, endpoint: EndpointDefinition, settings: dict[str, Any] | None = None
    ) -> tuple[bool, str]:
        if not endpoint.documented_field_paths():
            return False, "the specification declares no success response schema to compare with"
        return True, ""

    def run(self, bench: Bench) -> Observation:
        observation = bench.observation(
            self.id,
            self.hypothesis,
            design="set difference between declared schema paths and observed paths, n=1 response",
        )
        documented = bench.endpoint.documented_field_paths()
        observation.findings["documented_count"] = len(documented)

        interaction = bench.sample(observation)
        if interaction is None:
            return (
                observation
                if observation.status.value == "blocked"
                else observation.inconclusive("no response was available to compare against")
            )

        structure = bench.inspect(interaction)
        if structure.parse_state != "json":
            return observation.inconclusive(
                f"the response was not JSON ({structure.parse_state}); no field paths to compare"
            )

        comparison = compare_to_schema(structure, documented)
        observation.findings["comparison"] = {
            **comparison,
            "documented_not_observed": comparison["documented_not_observed"][:SAMPLE_SIZE],
            "observed_not_documented": comparison["observed_not_documented"][:SAMPLE_SIZE],
        }
        observation.note(
            f"{len(comparison['in_both'])} path(s) in both, "
            f"{len(comparison['documented_not_observed'])} documented but not observed, "
            f"{len(comparison['observed_not_documented'])} observed but not documented"
        )
        observation.note(
            "a documented path that did not appear may simply be optional in this sample; "
            "an observed path the specification omits may be an undocumented extension. "
            "Neither is a defect established by one response"
        )
        return observation.finish(ObservationStatus.COMPLETED)


register(SchemaAgreement())
