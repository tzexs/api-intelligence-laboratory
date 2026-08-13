"""Does the paging the specification hints at actually page?

The specification nominated a style from parameter names. This experiment tries
to falsify it: request page one and page two, and compare. Four outcomes matter
and they are all different:

- the pages differ           -> the parameter moved a window
- the pages are identical    -> the parameter was accepted and ignored
- page two is empty          -> we ran off the end, or the parameter broke it
- page two errors            -> the parameter is not what its name suggests

None of these establishes a pagination contract on its own. Two differing pages
show that *something* changed with the parameter, which is a long way from
knowing that walking it terminates, that it does not skip, and that it does not
repeat under concurrent writes. The finding records exactly the distinction
that was demonstrated and no more.
"""

from __future__ import annotations

from typing import Any

from lab.bench.evidence import Observation, ObservationStatus
from lab.bench.experiments.base import Bench
from lab.bench.experiments.registry import register
from lab.bench.inspect import Structure
from lab.bench.model import EndpointDefinition
from lab.runtime.recorder import Interaction

#: Pages requested. Two is enough to demonstrate movement or its absence, and a
#: third would spend budget on a question this experiment cannot answer anyway.
PAGES = 2

#: Small on purpose: experiments need several pages, not much data.
PAGE_SIZE = 5


#: Roles the pagination experiment knows how to vary. Anything else in the
#: settings block is ignored rather than sent, so a typo cannot become a query
#: parameter nobody intended.
PAGE_ROLES = ("page", "size", "offset", "cursor")


def _page_params(
    endpoint: EndpointDefinition, settings: dict[str, Any] | None = None
) -> dict[str, str]:
    """Which parameter plays which paging role.

    Operator settings win over the name heuristic. An engineer who knows the
    contract should not have to argue with a guess -- and when they supply one,
    the observation records that the mapping was theirs.
    """
    supplied = {
        role: str(value)
        for role, value in (settings or {}).items()
        if role in PAGE_ROLES and isinstance(value, str) and value
    }
    if supplied:
        return supplied
    declared = endpoint.declared.pagination_params.value
    if isinstance(declared, dict) and declared:
        return {str(k): str(v) for k, v in declared.items()}
    return {}


def _fingerprint(structure: Structure, interaction: Interaction) -> dict[str, Any]:
    """What identifies a page without keeping its contents.

    The discriminator is the recorded ``body_sha256``, not the record count. Two
    pages of the same length holding entirely different records are *common* --
    that is what a page is -- and a count-based comparison calls them identical.
    Reporting "the parameter was ignored" when it was not is the most expensive
    mistake this experiment can make, because it points an engineer at a
    non-existent bug and away from a real read.

    The trade is the opposite error: a response carrying a request id or a
    generation timestamp differs on every call, so a hash difference alone does
    not prove the *records* changed. Both facts are recorded and the
    interpretation says which one it rests on.
    """
    best = structure.candidates[0] if structure.candidates else None
    return {
        "body_sha256": interaction.response.body_sha256 if interaction.response else None,
        "record_path": best.path if best else None,
        "record_kind": best.kind if best else None,
        "count": best.count if best else 0,
        "field_paths": len(structure.field_paths),
        "byte_length": structure.byte_length,
    }


class PaginationBehaviour:
    id = "pagination"
    title = "Whether the nominated paging parameters move a window"
    hypothesis = "The parameters named like paging controls change which records come back."
    requires_runtime = True

    def applicable(
        self, endpoint: EndpointDefinition, settings: dict[str, Any] | None = None
    ) -> tuple[bool, str]:
        if not _page_params(endpoint, settings):
            return False, (
                "no parameter is nominated as a paging control. Supply one — page, size, "
                "offset or cursor — to test this endpoint anyway."
            )
        return True, ""

    def run(self, bench: Bench) -> Observation:
        endpoint = bench.endpoint
        observation = bench.observation(
            self.id,
            self.hypothesis,
            design=f"differential probe, n={PAGES} pages",
        )
        if (status := bench.dead_end()) is not None:
            return observation.inconclusive(
                f"every request to this endpoint in this run returned HTTP {status}. Spending "
                f"more of the budget re-establishing that is not an experiment"
            )
        settings = bench.settings_for(self.id)
        params = _page_params(endpoint, settings)
        if not params:
            return observation.not_applicable("no paging parameter to vary")

        operator_supplied = any(settings.get(role) for role in PAGE_ROLES)
        declared = endpoint.declared.pagination
        observation.findings["nominated_style"] = (
            {"value": declared.value, "basis": declared.basis} if declared.known else "unknown"
        )
        observation.findings["parameters"] = params
        observation.findings["parameter_basis"] = (
            "operator" if operator_supplied else "heuristic"
        )
        if operator_supplied:
            observation.note(
                f"the paging parameter mapping {params} was supplied by the operator, not read "
                f"from the specification"
            )
        else:
            observation.note(
                f"the specification declares parameters {sorted(params.values())}; whether they "
                f"page is what this experiment tests"
            )

        size_param = params.get("size")
        page_param = params.get("page")
        offset_param = params.get("offset")
        cursor_param = params.get("cursor")

        if cursor_param and not (page_param or offset_param):
            # A cursor's second page needs a token the first response has to
            # provide, and where that token lives is not knowable from the
            # specification. Say so rather than guessing at a key name.
            observation.findings["cursor_parameter"] = cursor_param
            return observation.not_applicable(
                f"paging is nominated as cursor-based on parameter {cursor_param!r}. The token "
                f"for page two can only come from page one's body, and no source states where "
                f"it lives. Configure it under runtime.experiments.pagination to test this."
            )

        base = bench.plan()
        if size_param:
            base = base.with_query(**{size_param: PAGE_SIZE})
        if bench.block_if_unplannable(base, observation):
            return observation

        fingerprints: list[dict[str, Any]] = []
        for index in range(PAGES):
            if page_param:
                # Page numbering starts at 0 for some APIs and 1 for others,
                # and the specification rarely says. Starting at 1 is the more
                # common convention; the value used is recorded either way.
                variation = base.with_query(**{page_param: index + 1})
            elif offset_param:
                variation = base.with_query(**{offset_param: index * PAGE_SIZE})
            else:
                variation = base.with_query(**{size_param: PAGE_SIZE * (index + 1)})

            interaction = bench.send(variation, observation)
            if interaction is None:
                break
            if not bench.ok(interaction):
                observation.note(f"page {index + 1}: HTTP {bench.status_of(interaction)}")
                fingerprints.append({"error_status": bench.status_of(interaction)})
                continue
            structure = bench.inspect(interaction)
            fingerprint = _fingerprint(structure, interaction)
            fingerprints.append(fingerprint)
            observation.note(
                f"page {index + 1}: {fingerprint['count']} record(s) at "
                f"{fingerprint['record_path']}, {fingerprint['byte_length']} B"
            )

        observation.findings["pages"] = fingerprints
        if len(fingerprints) < PAGES:
            return observation.inconclusive(
                f"only {len(fingerprints)} of {PAGES} pages were retrieved"
            )

        first, second = fingerprints[0], fingerprints[1]
        if "error_status" in second:
            observation.findings["outcome"] = "second_page_errored"
            return observation.finish(ObservationStatus.COMPLETED)
        if second.get("count") == 0:
            observation.findings["outcome"] = "second_page_empty"
            observation.note(
                "page two was empty. That is consistent with running off the end of a short "
                "collection and with the parameter breaking the query; this probe cannot "
                "distinguish them"
            )
            return observation.finish(ObservationStatus.COMPLETED)
        if first["body_sha256"] == second["body_sha256"]:
            observation.findings["outcome"] = "pages_identical"
            observation.note(
                "the two responses were byte-identical. The parameter was accepted and "
                "ignored — the failure mode that reads as success and loops forever"
            )
            return observation.finish(ObservationStatus.COMPLETED)

        observation.findings["outcome"] = "pages_differ"
        observation.note(
            "the two responses differ, so the parameter changed something. This does NOT "
            "establish that a full walk terminates, that it skips nothing, or that it repeats "
            "nothing"
        )
        if first["count"] == second["count"]:
            observation.note(
                f"both pages carried {first['count']} record(s). Equal counts with different "
                f"bodies is what real paging looks like — and is also what a volatile field "
                f"such as a request id or a generation timestamp looks like"
            )
        return observation.finish(ObservationStatus.COMPLETED)


register(PaginationBehaviour())
