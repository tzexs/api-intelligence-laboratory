"""Do the date parameters bound a window, and how does the boundary behave?

Two requests over adjacent, non-overlapping windows. Three things are learnable
from that and each is recorded separately:

1. whether the two windows return *different* records at all -- a date parameter
   that is accepted and ignored returns the same thing twice;
2. whether either window is empty, which is a fact about the data as much as
   about the filter;
3. whether the counts are plausible for the window widths.

What is deliberately *not* attempted is boundary inclusivity. Deciding whether a
record exactly at the boundary instant appears in the earlier window, the later
one, both or neither requires a record whose timestamp is exactly the boundary,
and manufacturing that condition against a production API is not possible. The
observation says so rather than guessing, because getting inclusivity wrong is
the failure that silently loses one instant's records on every incremental run.
"""

from __future__ import annotations

from typing import Any

from lab.bench.evidence import Observation, ObservationStatus
from lab.bench.experiments.base import Bench
from lab.bench.experiments.registry import register
from lab.bench.inspect import Structure
from lab.bench.model import EndpointDefinition, is_unknown
from lab.bench.plan import DateWindow, resolve_window

#: Days per window. Short enough to keep responses small, long enough that a
#: sparse dataset still has a chance of containing something.
WINDOW_DAYS = 1


def _record_count(structure: Structure) -> int:
    return structure.candidates[0].count if structure.candidates else 0


class DateWindowBehaviour:
    id = "window"
    title = "Whether the date parameters bound a moving window"
    hypothesis = "The declared date parameters select records by time."
    requires_runtime = True

    def applicable(
        self, endpoint: EndpointDefinition, settings: dict[str, Any] | None = None
    ) -> tuple[bool, str]:
        names = endpoint.declared.date_params.value
        if is_unknown(names) or not names:
            return False, "the endpoint declares no date or time parameter"
        return True, ""

    def run(self, bench: Bench) -> Observation:
        endpoint = bench.endpoint
        observation = bench.observation(
            self.id,
            self.hypothesis,
            design="differential probe, two adjacent non-overlapping windows",
        )
        if (status := bench.dead_end()) is not None:
            return observation.inconclusive(
                f"every request to this endpoint in this run returned HTTP {status}. Spending "
                f"more of the budget re-establishing that is not an experiment"
            )
        declared = endpoint.declared.date_params
        observation.findings["declared_date_params"] = {
            "value": declared.value,
            "basis": declared.basis,
        }
        if declared.basis == "heuristic":
            observation.note(
                "the date parameters were nominated from their names, not from a declared "
                "date format. They may not be temporal at all"
            )

        first = DateWindow.recent(days=WINDOW_DAYS)
        second = first.shift(-WINDOW_DAYS - 1)
        counts: dict[str, int | str] = {}
        hashes: dict[str, str | None] = {}

        for label, window in (("recent", first), ("earlier", second)):
            start, end = window.as_iso()
            values, names = resolve_window(endpoint, bench.config, start=start, end=end)
            if not values:
                return observation.not_applicable(
                    "the declared date parameters could not be mapped to a start/end pair"
                )
            observation.findings.setdefault("windows", {})[label] = {
                "parameters": values,
                "paired_as": names,
            }
            plan = bench.plan(start=start, end=end)
            if bench.block_if_unplannable(plan, observation):
                return observation
            interaction = bench.send(plan, observation)
            if interaction is None:
                return observation.inconclusive(f"the {label} window request was not issued")
            if not bench.ok(interaction):
                counts[label] = f"HTTP {bench.status_of(interaction)}"
                observation.note(f"{label} window {start}..{end}: {counts[label]}")
                continue
            structure = bench.inspect(interaction)
            counts[label] = _record_count(structure)
            hashes[label] = (
                interaction.response.body_sha256 if interaction.response else None
            )
            observation.note(
                f"{label} window {start}..{end}: {counts[label]} record(s), "
                f"{structure.byte_length} B"
            )

        observation.findings["counts"] = counts
        if len(counts) < 2 or any(isinstance(v, str) for v in counts.values()):
            return observation.inconclusive(
                "at least one window did not return a readable response"
            )

        recent, earlier = counts["recent"], counts["earlier"]
        if recent == 0 and earlier == 0:
            observation.findings["outcome"] = "both_empty"
            observation.note(
                "both windows were empty. That is a fact about the data in this period as "
                "much as about the filter, and does not show the parameter works or does not"
            )
        elif recent == earlier:
            # Equal counts are ambiguous; equal *bodies* are not. Two different
            # time windows returning byte-identical payloads is the signature of
            # a parameter that was accepted and ignored.
            identical = (
                hashes.get("recent") is not None
                and hashes["recent"] == hashes.get("earlier")
            )
            observation.findings["response_identical"] = identical
            observation.findings["outcome"] = (
                "identical_response" if identical else "identical_counts"
            )
            if identical:
                observation.note(
                    "the two windows returned byte-identical responses. The date parameters "
                    "were accepted and appear to have been ignored — an incremental read "
                    "built on them would re-read the same records forever"
                )
            else:
                observation.note(
                    "the two windows returned the same number of records but different "
                    "content. Consistent with a working filter over evenly distributed data; "
                    "the counts alone would not have shown that"
                )
        else:
            observation.findings["outcome"] = "counts_differ"
            observation.note(
                "the windows returned different counts, so the parameters changed the result. "
                "Whether the boundary is inclusive or exclusive is NOT shown by this and "
                "cannot be, without a record whose timestamp is exactly the boundary"
            )

        observation.findings["boundary_inclusivity"] = "not_tested"
        return observation.finish(ObservationStatus.COMPLETED)


register(DateWindowBehaviour())
