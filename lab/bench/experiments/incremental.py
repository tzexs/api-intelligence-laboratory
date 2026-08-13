"""Which observed fields could *possibly* serve as an incremental watermark?

This experiment nominates. It does not conclude, and the distinction is the one
the README opens on:

    the field `updated_at` exists
      ≠ `updated_at` represents modification time
        ≠ `updated_at` is safe to use as an incremental watermark

Everything here establishes the first. A field that is a timestamp, is present
on every record, and is never null is a *candidate*; demonstrating that it
actually advances when a record changes requires modifying a record, which
cannot be done against a third-party production API. The finding says which
requirement each candidate satisfies and which is untestable here, so that a
later reader cannot mistake a nomination for a validation.

No requests of its own: it reads a response the run already has.
"""

from __future__ import annotations

from typing import Any

from lab.bench.evidence import Observation, ObservationStatus
from lab.bench.experiments.base import Bench
from lab.bench.experiments.registry import register
from lab.bench.inspect import Structure
from lab.bench.model import EndpointDefinition

#: Name fragments that suggest modification time specifically, as opposed to
#: creation time or an arbitrary event time. Ranking only.
MODIFICATION_HINTS = ("updated", "modified", "changed", "lastmod", "last_mod", "edited")
CREATION_HINTS = ("created", "inserted", "added", "published", "issued")


def _rank(path: str) -> tuple[int, str]:
    leaf = path.rsplit(".", 1)[-1].replace("[]", "").lower()
    if any(h in leaf for h in MODIFICATION_HINTS):
        return 2, "the field name suggests modification time"
    if any(h in leaf for h in CREATION_HINTS):
        return 0, "the field name suggests CREATION time, which never advances on update"
    return 1, "the field is a timestamp but its name says nothing about what it tracks"


def _candidates(structure: Structure) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for path in structure.timestamp_paths:
        types = structure.paths.get(path)
        if types is None:
            continue
        occurrences = sum(types.values())
        nulls = types.get("null", 0)
        score, reason = _rank(path)
        out.append(
            {
                "path": path,
                "score": score,
                "reason": reason,
                "occurrences": occurrences,
                "null_occurrences": nulls,
                "types": dict(types),
                # Spelled out so nobody has to remember what was and was not shown.
                "satisfied": ["is_a_timestamp", "was_present_in_this_sample"],
                "not_shown": [
                    "advances_when_a_record_changes",
                    "is_set_by_the_server_not_the_client",
                    "is_monotonic_across_records",
                    "boundary_inclusivity_of_the_matching_filter",
                ],
            }
        )
    out.sort(key=lambda c: (-c["score"], c["path"]))
    return out


class IncrementalCandidates:
    id = "incremental"
    title = "Fields that could serve as an incremental watermark"
    hypothesis = "The response carries a timestamp field that could track modification time."
    requires_runtime = False

    def applicable(
        self, endpoint: EndpointDefinition, settings: dict[str, Any] | None = None
    ) -> tuple[bool, str]:
        return True, ""

    def run(self, bench: Bench) -> Observation:
        observation = bench.observation(
            self.id,
            self.hypothesis,
            design="nomination from observed field types and names; no validation is possible here",
        )
        interaction = bench.sample(observation)
        if interaction is None:
            return (
                observation
                if observation.status.value == "blocked"
                else observation.inconclusive("no response was available to inspect")
            )
        if not bench.ok(interaction):
            return observation.inconclusive(
                f"the response was HTTP {bench.status_of(interaction)}; no fields to nominate from"
            )

        structure = bench.inspect(interaction)
        candidates = _candidates(structure)
        observation.findings["candidates"] = candidates[:20]
        observation.findings["candidate_count"] = len(candidates)

        # A declared filter parameter that looks temporal is the other half of
        # an incremental read: a watermark with nothing to send it to is useless.
        date_params = bench.endpoint.declared.date_params
        observation.findings["date_filter_parameters"] = (
            {"value": date_params.value, "basis": date_params.basis}
            if date_params.known
            else "unknown"
        )

        if not candidates:
            observation.note(
                "no field in the sample parsed as a timestamp. Note that epoch integers are "
                "NOT treated as timestamps here: an integer in a plausible epoch range is more "
                "often an id, and a false nomination is worse than none"
            )
            return observation.finish(ObservationStatus.COMPLETED)

        for candidate in candidates[:5]:
            observation.note(
                f"candidate {candidate['path']} — {candidate['reason']}; seen "
                f"{candidate['occurrences']} time(s), {candidate['null_occurrences']} null"
            )
        observation.note(
            "these are NOMINATIONS. Whether any of them advances when a record is modified "
            "cannot be shown without modifying a record, which the laboratory does not do "
            "against a third-party production API"
        )
        if not date_params.known:
            observation.note(
                "no temporal filter parameter is declared, so even a valid watermark could "
                "not be pushed to the server: an incremental read would have to filter "
                "client-side over a full load"
            )
        return observation.finish(ObservationStatus.COMPLETED)


register(IncrementalCandidates())
