"""The execution-state ladder: eleven questions, answered separately.

Findings 0006 exists because one boolean was doing the work of eleven. "259
Elexon operations are executable" was true of the planner and false of the API:
of a 50-operation sample, 74% returned data, 18% answered with an empty
payload, 4% redirected and 4% failed — and Open Charge Map's three "executable"
endpoints could not return data at all.

So this module refuses to produce a single verdict. It produces a ladder, each
rung answered ``yes`` / ``no`` / ``unknown``, where **unknown means nobody has
checked** rather than no. The distinctions it is built to preserve:

    the endpoint does not work
    ≠ we never acquired the specification
    ≠ we never supplied the parameter
    ≠ the credential is missing
    ≠ the provider returned no data

Nothing here concludes anything about an API. Every rung is either a fact about
our own configuration or a fact about a recorded response.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path
from typing import Any

from lab.bench import evidence as evidence_mod
from lab.bench.diagnosis import explain
from lab.bench.model import EndpointDefinition
from lab.bench.plan import BlockReason, credential_view, plan
from lab.bench.registry import BenchApi
from lab.core.artifacts import ArtifactKind
from lab.core.store import KnowledgeStore


class Stage(StrEnum):
    """The eleven states, in the order an endpoint passes through them."""

    DOCUMENTED = "documented"
    ACQUIRED = "acquired"
    IMPORTED = "imported"
    REQUEST_CONSTRUCTIBLE = "request_constructible"
    REQUEST_BLOCKED = "request_blocked"
    REQUEST_SENT = "request_sent"
    HTTP_SUCCESS = "http_success"
    DATA_RETURNED = "data_returned"
    DATA_EMPTY = "data_empty"
    STRUCTURE_UNDERSTOOD = "response_structurally_understood"
    UNRESOLVED = "unresolved"


class Answer(StrEnum):
    YES = "yes"
    NO = "no"
    #: Nobody has checked. Never rendered as "no".
    UNKNOWN = "unknown"


#: One line of explanation per rung, shown in the UI beside the answer so the
#: ladder is readable without this file.
STAGE_MEANING: dict[str, str] = {
    "documented": "a source describes this operation",
    "acquired": "the describing document is in the corpus, hashed",
    "imported": "an endpoint definition exists for it",
    "request_constructible": "the planner can build a complete request",
    "request_blocked": "the planner refuses, and names the reason",
    "request_sent": "a request has actually been issued at least once",
    "http_success": "some request returned 2xx",
    "data_returned": "a 2xx response carried at least one record candidate",
    "data_empty": "a 2xx response carried a payload with no records",
    "response_structurally_understood": "the inspector characterised the body",
    "unresolved": "something is unaccounted for; the detail says what",
}


@dataclass
class Rung:
    stage: Stage
    answer: Answer
    detail: str = ""

    def to_json(self) -> dict[str, Any]:
        return {
            "stage": str(self.stage),
            "answer": str(self.answer),
            "detail": self.detail,
            "meaning": STAGE_MEANING[str(self.stage)],
        }


@dataclass
class EndpointState:
    endpoint_id: str
    ref: str
    rungs: list[Rung] = field(default_factory=list)
    block_reason: str | None = None
    #: What the blocker is about -- the parameter, the variable, the host. Read
    #: off the plan rather than parsed back out of the detail sentence.
    block_subjects: tuple[str, ...] = ()
    latest_run: str | None = None
    run_count: int = 0

    def answer(self, stage: Stage) -> Answer:
        for r in self.rungs:
            if r.stage is stage:
                return r.answer
        return Answer.UNKNOWN

    @property
    def headline(self) -> str:
        """The furthest rung reached, for a one-line summary.

        A summary, not a verdict: it is derived from the ladder and the ladder
        remains available beside it. Callers that need to act on a state read
        the rung they care about.
        """
        if self.answer(Stage.DATA_RETURNED) is Answer.YES:
            return "data_returned"
        if self.answer(Stage.DATA_EMPTY) is Answer.YES:
            return "data_empty"
        if self.answer(Stage.HTTP_SUCCESS) is Answer.YES:
            return "http_success"
        if self.answer(Stage.REQUEST_SENT) is Answer.YES:
            return "request_failed"
        if self.answer(Stage.REQUEST_BLOCKED) is Answer.YES:
            return f"blocked:{self.block_reason}"
        if self.answer(Stage.REQUEST_CONSTRUCTIBLE) is Answer.YES:
            return "constructible_untried"
        return "imported"

    def to_json(self) -> dict[str, Any]:
        return {
            "endpoint_id": self.endpoint_id,
            "ref": self.ref,
            "headline": self.headline,
            "block_reason": self.block_reason,
            "block_subjects": list(self.block_subjects),
            # The slug said out loud. A screen that shows `block_reason` alone is
            # asking its reader to already know the vocabulary of this codebase.
            "diagnosis": (
                explain(self.block_reason, self.block_subjects).to_json()
                if self.block_reason
                else None
            ),
            "latest_run": self.latest_run,
            "run_count": self.run_count,
            "rungs": [r.to_json() for r in self.rungs],
        }


# ---------------------------------------------------------------------------
# Reading what actually happened
# ---------------------------------------------------------------------------


@dataclass
class RuntimeHistory:
    """What the evidence tree records about one endpoint. Facts only."""

    runs: list[str] = field(default_factory=list)
    statuses: set[int] = field(default_factory=set)
    sent: bool = False
    any_2xx: bool = False
    records_seen: int | None = None
    empty_seen: bool = False
    structure_states: set[str] = field(default_factory=set)
    blocked_reasons: set[str] = field(default_factory=set)


def read_history(root: Path, api_id: str) -> dict[str, RuntimeHistory]:
    """Every endpoint's runtime history, in one pass over the evidence tree."""
    out: dict[str, RuntimeHistory] = {}
    for run_dir in evidence_mod.run_dirs(root, api_id):
        interactions = {
            i.get("id"): i for i in evidence_mod.read_interactions(run_dir)
        }
        for obs in evidence_mod.read_observations(run_dir):
            endpoint_id = obs.get("endpoint_id")
            if not endpoint_id:
                continue
            h = out.setdefault(endpoint_id, RuntimeHistory())
            if run_dir.name not in h.runs:
                h.runs.append(run_dir.name)
            if reason := obs.get("blocked_reason"):
                h.blocked_reasons.add(reason)

            for interaction_id in obs.get("interaction_ids") or []:
                interaction = interactions.get(interaction_id)
                if interaction is None:
                    continue
                h.sent = True
                response = interaction.get("response") or {}
                status = response.get("status")
                if isinstance(status, int):
                    h.statuses.add(status)
                    if 200 <= status < 300:
                        h.any_2xx = True

            structure = (obs.get("findings") or {}).get("structure")
            if structure:
                h.structure_states.add(structure.get("parse_state", "unknown"))
                candidates = structure.get("record_candidates") or []
                if candidates:
                    top = candidates[0]
                    count = top.get("count", 0)
                    h.records_seen = max(h.records_seen or 0, count)
                    if count == 0:
                        h.empty_seen = True
                elif structure.get("parse_state") == "json":
                    h.empty_seen = True
    return out


# ---------------------------------------------------------------------------
# Building the ladder
# ---------------------------------------------------------------------------


def endpoint_state(
    api: BenchApi,
    endpoint: EndpointDefinition,
    history: RuntimeHistory | None = None,
) -> EndpointState:
    """The full ladder for one endpoint."""
    history = history or RuntimeHistory()
    state = EndpointState(
        endpoint_id=endpoint.id,
        ref=endpoint.ref,
        latest_run=history.runs[-1] if history.runs else None,
        run_count=len(history.runs),
    )
    add = state.rungs.append

    # -- documentary lifecycle --------------------------------------------
    add(Rung(Stage.DOCUMENTED, Answer.YES, f"source kind: {endpoint.source.kind}"))
    add(Rung(
        Stage.ACQUIRED,
        Answer.YES if endpoint.source.artifact_id else Answer.NO,
        endpoint.source.artifact_id or "no acquired artifact backs this definition",
    ))
    add(Rung(Stage.IMPORTED, Answer.YES, f"definition id {endpoint.id}"))

    # -- can we build a request? ------------------------------------------
    p = plan(
        endpoint=endpoint,
        spec=api.spec,
        config=api.config,
        auth=api.spec.auth.to_config(),
    )
    state.block_reason = str(p.blocked) if p.blocked else None
    state.block_subjects = p.subjects
    add(Rung(
        Stage.REQUEST_CONSTRUCTIBLE,
        Answer.YES if p.executable else Answer.NO,
        p.describe() if p.executable else "",
    ))
    add(Rung(
        Stage.REQUEST_BLOCKED,
        Answer.NO if p.executable else Answer.YES,
        p.detail or "",
    ))

    # -- what actually happened -------------------------------------------
    # UNKNOWN, not NO, when nothing was tried. "We have not looked" and "it does
    # not work" are the two states this whole module exists to keep apart.
    if not history.sent:
        for stage in (
            Stage.REQUEST_SENT,
            Stage.HTTP_SUCCESS,
            Stage.DATA_RETURNED,
            Stage.DATA_EMPTY,
            Stage.STRUCTURE_UNDERSTOOD,
        ):
            add(Rung(stage, Answer.UNKNOWN, "no request has been issued for this endpoint"))
    else:
        statuses = ", ".join(str(s) for s in sorted(history.statuses)) or "none recorded"
        add(Rung(Stage.REQUEST_SENT, Answer.YES,
                 f"{len(history.runs)} run(s); statuses seen: {statuses}"))
        add(Rung(
            Stage.HTTP_SUCCESS,
            Answer.YES if history.any_2xx else Answer.NO,
            f"statuses seen: {statuses}",
        ))
        if not history.any_2xx:
            for stage in (Stage.DATA_RETURNED, Stage.DATA_EMPTY):
                add(Rung(stage, Answer.NO, "no 2xx response to read a payload from"))
        elif history.records_seen is None:
            # 2xx came back and nobody looked inside it. Reporting "no data"
            # here would be the precise mistake this module exists to prevent:
            # "we did not count" is not "there was nothing".
            for stage in (Stage.DATA_RETURNED, Stage.DATA_EMPTY):
                add(Rung(
                    stage, Answer.UNKNOWN,
                    "a 2xx response was received but no structural inspection has run "
                    "against it, so records were never counted. Run the shape experiment.",
                ))
        else:
            got = history.records_seen
            add(Rung(
                Stage.DATA_RETURNED,
                Answer.YES if got > 0 else Answer.NO,
                f"best record candidate held {got} record(s)",
            ))
            add(Rung(
                Stage.DATA_EMPTY,
                Answer.YES if got == 0 else Answer.NO,
                "a 2xx response carried a payload with no records" if got == 0 else "",
            ))
        if history.structure_states:
            understood = history.structure_states & {"json"}
            add(Rung(
                Stage.STRUCTURE_UNDERSTOOD,
                Answer.YES if understood else Answer.NO,
                f"parse states seen: {', '.join(sorted(history.structure_states))}",
            ))
        else:
            add(Rung(
                Stage.STRUCTURE_UNDERSTOOD, Answer.UNKNOWN,
                "the shape experiment has not run against this endpoint",
            ))

    # -- anything unaccounted for -----------------------------------------
    unresolved = ""
    if p.executable and history.sent and not history.any_2xx:
        unresolved = (
            f"the request builds and was sent, and no attempt returned 2xx "
            f"(statuses: {sorted(history.statuses)}). Cause not established."
        )
    elif p.blocked is BlockReason.UNRESOLVED_DEPENDENCY:
        unresolved = p.detail or "a value must come from another endpoint"
    elif p.blocked is BlockReason.CREDENTIAL_UNRESOLVED:
        # Genuinely unaccounted for: not "the credential is missing" but "we
        # could not find out". The rung exists for exactly this shape of gap.
        unresolved = p.detail or "the credential's state could not be determined"
    add(Rung(
        Stage.UNRESOLVED,
        Answer.YES if unresolved else Answer.NO,
        unresolved,
    ))
    return state


# ---------------------------------------------------------------------------
# The API-level funnel
# ---------------------------------------------------------------------------


def api_surface(
    root: Path, api: BenchApi, *, only: set[str] | None = None
) -> dict[str, Any]:
    """The funnel Findings 0006 reports, computed live.

    ``only`` narrows the funnel to a set of endpoint ids. It exists for the
    review screen of Proposal 0016 §8, which runs this over a staged import
    before the API is created and wants the answer for the operations the
    person selected, not for the ones they were about to leave disabled.

    ``documented`` is the honest hard case. Forge API can only count what
    it acquired, so a provider publishing specifications we never fetched is
    invisible here unless the corpus says so. ``expected_documented`` in
    ``bench.yaml`` is how an operator records "we know there are more", and the
    gap between it and ``acquired`` is reported rather than hidden.
    """
    store = KnowledgeStore(root, api.id)
    artifacts = [a for a in store.artifacts if a.kind is ArtifactKind.OPENAPI]
    history = read_history(root, api.id)

    states = [
        endpoint_state(api, e, history.get(e.id))
        for e in api.endpoints
        if only is None or e.id in only
    ]

    def count(stage: Stage, answer: Answer) -> int:
        return sum(1 for s in states if s.answer(stage) is answer)

    # Two shapes of the same fact. The histogram is what a machine counts; the
    # diagnosis is what a person reads, and it survives only because the subject
    # and the endpoint travel up here with the reason. A count on its own tells
    # somebody that 59 endpoints are stuck and nothing about which parameter, on
    # which endpoint, or whom to ask -- which is the whole complaint.
    blocked_by_reason: dict[str, int] = {}
    subjects_by_reason: dict[str, list[str]] = {}
    endpoints_by_reason: dict[str, list[str]] = {}
    for s in states:
        if s.answer(Stage.REQUEST_BLOCKED) is Answer.YES and s.block_reason:
            blocked_by_reason[s.block_reason] = blocked_by_reason.get(s.block_reason, 0) + 1
            known = subjects_by_reason.setdefault(s.block_reason, [])
            known.extend(x for x in s.block_subjects if x not in known)
            endpoints_by_reason.setdefault(s.block_reason, []).append(s.endpoint_id)

    expected = api.config.expected_documented
    # Over a selection, the funnel is the selection's: "1 of 318" would be
    # true of the document and false of what the person is about to create.
    acquired_ops = len(api.endpoints) if only is None else len(states)

    return {
        "api_id": api.id,
        "documented": expected if expected is not None else acquired_ops,
        "documented_basis": (
            "operator-declared in bench.yaml (expected_documented)"
            if expected is not None
            else "counted from acquired specifications; the provider may publish more"
        ),
        "acquisition_gap": (
            max(0, expected - acquired_ops) if expected is not None else 0
        ),
        "acquisition_gap_note": api.config.acquisition_note,
        "acquired_artifacts": len(artifacts),
        "acquired": acquired_ops,
        "imported": len(states),
        "constructible": count(Stage.REQUEST_CONSTRUCTIBLE, Answer.YES),
        "blocked": count(Stage.REQUEST_BLOCKED, Answer.YES),
        "blocked_by_reason": dict(sorted(blocked_by_reason.items())),
        # Ordered by how much of the API each blocker accounts for, because the
        # reason holding 59 endpoints is the one worth acting on first.
        "blocked_diagnosis": [
            {
                **explain(reason, tuple(subjects_by_reason.get(reason, ()))).to_json(),
                "count": count,
                # Every endpoint, uncut, beside the full subject list `explain`
                # already carries. The sentence names a handful; a reader who
                # wants the rest should not have to run anything to get them.
                "endpoints": endpoints_by_reason.get(reason, []),
            }
            for reason, count in sorted(
                blocked_by_reason.items(), key=lambda kv: (-kv[1], kv[0])
            )
        ],
        "requested": count(Stage.REQUEST_SENT, Answer.YES),
        "never_requested": count(Stage.REQUEST_SENT, Answer.UNKNOWN),
        "http_success": count(Stage.HTTP_SUCCESS, Answer.YES),
        "returned_data": count(Stage.DATA_RETURNED, Answer.YES),
        "returned_empty": count(Stage.DATA_EMPTY, Answer.YES),
        #: Answered 2xx and nobody inspected the payload. Counted separately so
        #: it can never be read as "returned nothing".
        "data_uncounted": count(Stage.DATA_RETURNED, Answer.UNKNOWN),
        "structurally_understood": count(Stage.STRUCTURE_UNDERSTOOD, Answer.YES),
        "unresolved": count(Stage.UNRESOLVED, Answer.YES),
        "credential": credential_view(api.spec, api.spec.auth.to_config()),
        "endpoints": [s.to_json() for s in states],
    }
