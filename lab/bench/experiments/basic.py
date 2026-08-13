"""Does this endpoint answer at all, and with what?

The cheapest possible experiment, and the one everything else depends on. It
sends the configured request once and records the outcome, whatever it is: a
200, a 403, a timeout, an HTML error page. Each is a fact about the endpoint.
"""

from __future__ import annotations

from typing import Any

from lab.bench.evidence import Observation, ObservationStatus
from lab.bench.experiments.base import Bench
from lab.bench.experiments.registry import register
from lab.bench.model import EndpointDefinition

#: Response headers repeated into the finding because they are read directly.
#: The full recorded header set is in the interaction; this is a convenience.
HEADERS_OF_INTEREST = ("content-type", "link", "etag", "last-modified", "retry-after",
                       "x-ratelimit-remaining", "ratelimit-remaining", "deprecation", "sunset")


class BasicRequest:
    id = "basic"
    title = "Send the configured request once"
    hypothesis = "The endpoint is reachable and answers the request we can build for it."
    requires_runtime = True

    def applicable(
        self, endpoint: EndpointDefinition, settings: dict[str, Any] | None = None
    ) -> tuple[bool, str]:
        return True, ""

    def run(self, bench: Bench) -> Observation:
        observation = bench.observation(
            self.id, self.hypothesis, design="single request, no variation"
        )
        plan = bench.plan()
        if bench.block_if_unplannable(plan, observation):
            return observation

        interaction = bench.send(plan, observation)
        if interaction is None:
            return observation.inconclusive("no request was issued")

        if interaction.response is None:
            observation.findings["transport_error"] = interaction.transport_error
            return observation.finish(ObservationStatus.COMPLETED)

        response = interaction.response
        observation.findings.update(
            {
                "status": response.status,
                "content_type": response.content_type,
                "byte_length": response.byte_length,
                "elapsed_ms": round(response.elapsed_ms, 1),
                "parsed_as_json": response.json_body is not None,
                "parse_error": response.parse_error,
                "headers": {
                    k: v
                    for k, v in response.headers.items()
                    if k.lower() in HEADERS_OF_INTEREST
                },
            }
        )
        observation.note(
            f"HTTP {response.status} in {response.elapsed_ms:.0f} ms, "
            f"{response.byte_length} B, content-type {response.content_type!r}"
        )
        if response.status >= 400:
            observation.note(
                "an error status is a recorded outcome, not a failed run: the endpoint "
                "remains in the corpus and its documentation remains investigable"
            )
        return observation.finish(ObservationStatus.COMPLETED)


register(BasicRequest())
