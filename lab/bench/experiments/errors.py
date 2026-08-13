"""What does failure look like here?

Sends one request with a deliberately invalid value for a parameter the
specification describes, and records what came back: the status, whether the
body was structured, which keys it carried, whether a ``Retry-After`` was
present. An ingestion process needs to tell "you asked wrongly" from "try again
later" from "you are locked out", and every API spells those differently.

Only *values* are corrupted, never methods or paths, and only on parameters the
specification declares -- so the request stays a well-formed read of a real
endpoint. Nothing here probes for vulnerabilities.
"""

from __future__ import annotations

from typing import Any

from lab.bench.evidence import Observation, ObservationStatus
from lab.bench.experiments.base import Bench
from lab.bench.experiments.registry import register
from lab.bench.model import EndpointDefinition, is_unknown

#: A value no sane parameter accepts, and which is obviously ours in a log.
INVALID_VALUE = "lab-invalid-value-0000"


def _pick_parameter(endpoint: EndpointDefinition):
    """A declared query parameter whose type makes an invalid value obvious.

    Prefers a typed parameter: sending a string where an integer is declared is
    unambiguously invalid, whereas a junk value for an untyped free-text filter
    might legitimately return an empty result set rather than an error.
    """
    query = [p for p in endpoint.params_in("query")]
    for wanted in ("integer", "number", "boolean"):
        for param in query:
            if param.type == wanted:
                return param
    for param in query:
        if not is_unknown(param.enum):
            return param
    return query[0] if query else None


class ErrorBehaviour:
    id = "errors"
    title = "Shape of an error response"
    hypothesis = "The endpoint reports an invalid parameter value distinguishably."
    requires_runtime = True

    def applicable(
        self, endpoint: EndpointDefinition, settings: dict[str, Any] | None = None
    ) -> tuple[bool, str]:
        if _pick_parameter(endpoint) is None:
            return False, "no declared query parameter to send an invalid value for"
        return True, ""

    def run(self, bench: Bench) -> Observation:
        observation = bench.observation(
            self.id,
            self.hypothesis,
            design="one request with one deliberately invalid parameter value",
        )
        if (status := bench.dead_end()) is not None:
            return observation.inconclusive(
                f"every request to this endpoint in this run returned HTTP {status}. Spending "
                f"more of the budget re-establishing that is not an experiment"
            )
        param = _pick_parameter(bench.endpoint)
        if param is None:
            return observation.not_applicable("no declared query parameter")

        observation.findings["parameter"] = param.name
        observation.findings["declared_type"] = param.type

        plan = bench.plan().with_query(**{param.name: INVALID_VALUE})
        if bench.block_if_unplannable(plan, observation):
            return observation

        interaction = bench.send(plan, observation)
        if interaction is None:
            return observation.inconclusive("no request was issued")
        if interaction.response is None:
            observation.findings["transport_error"] = interaction.transport_error
            return observation.inconclusive("no response came back")

        response = interaction.response
        body = response.json_body
        keys = sorted(body)[:12] if isinstance(body, dict) else []
        observation.findings.update(
            {
                "status": response.status,
                "structured": isinstance(body, dict),
                "body_keys": keys,
                "content_type": response.content_type,
                "retry_after_present": "retry-after" in {k.lower() for k in response.headers},
                "parse_error": response.parse_error,
            }
        )
        observation.note(
            f"sent {param.name}={INVALID_VALUE!r} (declared type {param.type}): "
            f"HTTP {response.status}, body {'structured' if keys else 'unstructured'} {keys}"
        )
        if 200 <= response.status < 300:
            observation.note(
                "the endpoint accepted an invalid value with a success status. Whether it "
                "ignored the parameter, coerced it, or returned an empty result is not "
                "distinguishable from this single observation"
            )
        return observation.finish(ObservationStatus.COMPLETED)


register(ErrorBehaviour())
