"""The destination spike: send what a source produced somewhere else, once.

This is a laboratory instrument, not a product feature. Its job is to make the
Source → Destination boundary *concrete* so we can look at it, and the most
valuable thing it produces is not the delivery — it is the shape of
:class:`SourcePayload`, which is the first time anything in this laboratory has
had to say what crosses that line.

**What crosses, and why it is not "records".**

A run leaves two kinds of artefact behind. An :class:`~lab.runtime.recorder.Interaction`
is a recorded request/response pair, and the laboratory asserts it
unconditionally: this is what was sent, this came back, here is its sha256. An
``Observation`` carries ``record_candidates`` — and every candidate is,
verbatim from ``lab.bench.inspect``, "a place records *might* live", each with a
``caveat`` naming why it might be the wrong answer.

So there are no records to send. There are candidates, deliberately unresolved,
because resolving them is a conclusion the laboratory refuses to reach from a
schema alone. The smallest thing that can cross this boundary without inventing
a finding is therefore *the recorded response*, and that is what
:class:`SourcePayload` carries.

That is the experiment's result, not its limitation. It says the destination
boundary is exactly where "which candidate is the data?" stops being
deferrable — and that whoever answers it is doing so on somebody's behalf.

**No new transport.** ``LabClient`` already sends an arbitrary method with a
body, applies an ``AuthConfig``, registers the secret with the redactor before
the client exists, enforces a host allowlist and a request budget, and records
the interaction. A destination write needs all of that and nothing more, so it
gets a client of its own describing the *destination's* envelope rather than the
source API's. There is no connector base class here, and no factory.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from lab.destinations.model import Destination
from lab.runtime.budget import BudgetExhausted, PolicyViolation
from lab.runtime.client import LabClient
from lab.runtime.recorder import Interaction

#: The experiment id every destination write is recorded under, so a run
#: directory holding both halves stays readable: source interactions carry the
#: experiment that issued them, these carry this.
DELIVERY_EXPERIMENT = "destination"


@dataclass(frozen=True)
class SourcePayload:
    """One thing the source produced, exactly as it was recorded.

    A recorded *response*, not a record and not a batch of them. Everything here
    is copied off an interaction the runtime already wrote; nothing is derived,
    reshaped or selected, because every one of those would be a decision this
    experiment exists to expose rather than to make.

    ``body`` is the parsed body as the recorder stored it, which means it has
    already been through the redactor.
    """

    api_id: str
    run_id: str
    interaction_id: str
    url: str
    status: int | None
    body: Any
    body_sha256: str | None
    endpoint_id: str | None = None

    @staticmethod
    def from_interaction(
        interaction: Interaction, *, endpoint_id: str | None = None
    ) -> SourcePayload:
        response = interaction.response
        return SourcePayload(
            api_id=interaction.api_id,
            run_id=interaction.run_id,
            interaction_id=interaction.id,
            url=interaction.request.url,
            status=response.status if response else None,
            body=response.json_body if response else None,
            body_sha256=response.body_sha256 if response else None,
            endpoint_id=endpoint_id,
        )

    def to_json(self) -> dict[str, Any]:
        """The envelope actually sent. Provenance, then the payload.

        The receiver is told where this came from, because a destination that
        cannot say which run produced a row cannot be reconciled against the
        evidence tree afterwards.
        """
        return {
            "source": {
                "api_id": self.api_id,
                "run_id": self.run_id,
                "interaction_id": self.interaction_id,
                "endpoint_id": self.endpoint_id,
                "url": self.url,
                "status": self.status,
                "body_sha256": self.body_sha256,
            },
            "body": self.body,
        }


@dataclass(frozen=True)
class DeliveryFailure:
    payload: SourcePayload
    status: int | None
    detail: str


@dataclass
class DeliveryResult:
    """What happened at the destination. Never merged with what happened at the source.

    ``delivered`` and ``failed`` are counted separately and reported separately.
    A single boolean here is the failure mode §16 of the brief is about: an
    execution that extracted successfully and delivered nothing must not be able
    to describe itself as successful.
    """

    destination_id: str
    attempted: int = 0
    delivered: int = 0
    failures: list[DeliveryFailure] = field(default_factory=list)
    interaction_ids: list[str] = field(default_factory=list)
    #: Set when the attempt stopped early -- a budget exhausted, a host refused.
    aborted: str | None = None

    @property
    def ok(self) -> bool:
        """Every attempted payload landed, and at least one was attempted.

        Zero attempts is not success. An execution that found nothing to deliver
        has not delivered anything, and calling that "ok" is how a broken
        extraction becomes a green pipeline.
        """
        return self.attempted > 0 and not self.failures and self.aborted is None

    @property
    def state(self) -> str:
        if self.aborted:
            return "aborted"
        if self.attempted == 0:
            return "nothing_to_deliver"
        if self.failures:
            return "partial" if self.delivered else "failed"
        return "delivered"

    def to_json(self) -> dict[str, Any]:
        return {
            "destination_id": self.destination_id,
            "state": self.state,
            "ok": self.ok,
            "attempted": self.attempted,
            "delivered": self.delivered,
            "failed": len(self.failures),
            "aborted": self.aborted,
            "interaction_ids": list(self.interaction_ids),
            "failures": [
                {
                    "interaction_id": f.payload.interaction_id,
                    "status": f.status,
                    "detail": f.detail,
                }
                for f in self.failures
            ],
        }


def deliver(
    *,
    destination: Destination,
    payloads: list[SourcePayload],
    client: LabClient,
) -> DeliveryResult:
    """Send each payload to the destination, one request each.

    One request per recorded response, deliberately: batching is a decision
    about ordering, atomicity and partial failure that this experiment has no
    evidence to make yet, and doing it now would hide exactly the question §5 of
    the brief is asking.

    Nothing is retried. A failed payload is recorded as failed and the rest are
    still attempted, so the result can say *which* ones landed -- which is the
    fact a retry policy would eventually need and does not exist yet.
    """
    url = str(destination.config.get("url") or "").strip()
    result = DeliveryResult(destination_id=destination.id)
    if not url:
        result.aborted = "the destination declares no url"
        return result

    for payload in payloads:
        result.attempted += 1
        try:
            interaction = client.request(
                "POST", url,
                json_body=payload.to_json(),
                experiment_id=DELIVERY_EXPERIMENT,
            )
        except (BudgetExhausted, PolicyViolation) as exc:
            # The envelope refused before anything was sent. Not a delivery
            # failure -- nothing was attempted at the destination -- so it is
            # reported as an abort, and the count of what did land stands.
            result.attempted -= 1
            result.aborted = str(exc)
            break

        result.interaction_ids.append(interaction.id)
        status = interaction.response.status if interaction.response else None
        if interaction.transport_error is not None:
            result.failures.append(
                DeliveryFailure(payload, None, interaction.transport_error)
            )
        elif status is None or not (200 <= status < 300):
            result.failures.append(
                DeliveryFailure(
                    payload, status,
                    f"the destination answered HTTP {status}",
                )
            )
        else:
            result.delivered += 1

    return result
