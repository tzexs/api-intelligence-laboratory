"""What structure did the response actually have?

Runs the structural inspector over a response and records the whole candidate
set -- every array site, every columnar group, every positional-tuple site --
rather than the winner. The ranking is reported with it, so an engineer can see
both what the bench would pick and what it is picking *against*.

This is where the corpus's awkward shapes are supposed to show up as awkward,
not as absences: Open-Meteo's parallel arrays under ``hourly``, SMARD's
``[epoch, value]`` pairs, an envelope whose payload key is not called ``data``.
"""

from __future__ import annotations

from typing import Any

from lab.bench.evidence import Observation, ObservationStatus
from lab.bench.experiments.base import Bench
from lab.bench.experiments.registry import register
from lab.bench.model import EndpointDefinition


class ResponseShape:
    id = "shape"
    title = "Structural inspection of the response"
    hypothesis = "The response's structure can be characterised without assuming its shape."
    #: Analysis over a response this run already has, when there is one.
    requires_runtime = False

    def applicable(
        self, endpoint: EndpointDefinition, settings: dict[str, Any] | None = None
    ) -> tuple[bool, str]:
        return True, ""

    def run(self, bench: Bench) -> Observation:
        observation = bench.observation(
            self.id, self.hypothesis, design="structural inspection of a single response"
        )
        interaction = bench.sample(observation)
        if interaction is None:
            return (
                observation
                if observation.status.value == "blocked"
                else observation.inconclusive("no response was available to inspect")
            )

        structure = bench.inspect(interaction)
        observation.findings["structure"] = structure.to_json()
        observation.note(structure.summary())
        for note in structure.notes:
            observation.note(note)

        if structure.columnar:
            observation.note(
                f"COLUMNAR: {len(structure.columnar)} group(s) of parallel arrays. Row identity "
                f"is positional and is asserted by nothing in the payload"
            )
        if structure.positional:
            observation.note(
                f"POSITIONAL: {len(structure.positional)} array(s) of fixed-width tuples. "
                f"Field names cannot be read off the response at all"
            )
        for candidate in structure.candidates[:4]:
            observation.note(
                f"candidate {candidate.path} [{candidate.kind}, n={candidate.count}, "
                f"score={candidate.score}] — {candidate.reason}"
            )

        if structure.parse_state != "json":
            return observation.inconclusive(
                f"the response was not JSON ({structure.parse_state}); structure was not walked"
            )
        return observation.finish(ObservationStatus.COMPLETED)


register(ResponseShape())
