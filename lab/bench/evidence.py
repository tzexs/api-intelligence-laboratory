"""What a run leaves behind.

Layout, one directory per run::

    evidence/<api>/<run-id>/manifest.json        what was run, on what code
    evidence/<api>/<run-id>/interactions.jsonl   every request/response, sanitised
    evidence/<api>/<run-id>/observations.jsonl   what each experiment saw
    evidence/<api>/<run-id>/log.jsonl            the run's event stream

Two things about this that are not incidental.

**Sanitisation is not this module's job.** It happens in
``lab.runtime.recorder``, at the transport layer, on the way in -- so a
credential cannot reach a file even if a caller here is careless. This module
adds one extra pass over the request plan, because a plan is assembled from
operator configuration that never went through the transport.

**An observation is not a conclusion.** ``Observation.findings`` is
deliberately a bag of structured facts about *this run* -- statuses seen, page
counts, field paths present -- and not a verdict about the API. Section 13 of
the brief: observing a cursor parameter work once is not "pagination = cursor".
Turning observations into knowledge is a later layer that does not exist yet,
and the file format is designed so that it can be written against these records
rather than requiring them to be re-collected.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path
from typing import Any

from lab.bench.plan import RequestPlan
from lab.core.redaction import Redactor

EVIDENCE_DIRNAME = "evidence"


#: How a run came to be issued. A closed set, so "cli" and "automation" cannot
#: drift into synonyms for each other.
#: ``sanity_check`` is the small, budgeted batch of Proposal 0016 §4.2 -- a
#: person pressed "Test this API". Its runs are read for a pattern, and the
#: manifest should say that is why they exist.
#: ``saved_request`` is what a manifest written before Proposal 0019 says where
#: a newer one says ``sync``. Evidence is append-only, so the old word stays
#: readable; nothing writes it any more.
ORIGIN_KINDS: frozenset[str] = frozenset(
    {"ad_hoc", "sync", "saved_request", "cli", "automation", "sanity_check"}
)


@dataclass(frozen=True)
class RunOrigin:
    """What caused this run. Provenance of intent, never of content.

    A run does not need one. Four things can issue a request -- a person in the
    workbench, a sync, the CLI, an automated investigation -- and only the
    second has a project and a sync to name. So this is optional everywhere,
    and a manifest without it means *nobody recorded who asked*, which is
    ``unknown`` and specifically not "no project". Runs recorded before this
    existed are in exactly that state and are left alone.

    Attribution is recorded here, at write time, because it cannot be recovered
    later: a run that did not say which project asked for it is unattributed
    forever, and inferring one afterwards would be inventing history.

    ``sync`` is an id, and it is never dereferenced to work out what a run
    sent. What was sent is in this run's own interactions and plans. That is
    what lets a sync be edited or deleted without disturbing a single recorded
    run.
    """

    kind: str = "ad_hoc"
    project: str | None = None
    sync: str | None = None

    def __post_init__(self) -> None:
        if self.kind not in ORIGIN_KINDS:
            raise ValueError(f"unknown origin kind {self.kind!r}; known: {sorted(ORIGIN_KINDS)}")

    @staticmethod
    def cli() -> RunOrigin:
        return RunOrigin(kind="cli")

    @staticmethod
    def ad_hoc(project: str | None = None) -> RunOrigin:
        """A person executing an endpoint directly, perhaps inside a project."""
        return RunOrigin(kind="ad_hoc", project=project)

    @staticmethod
    def from_sync(project: str, sync: str) -> RunOrigin:
        return RunOrigin(kind="sync", project=project, sync=sync)

    def to_json(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "project": self.project,
            "sync": self.sync,
        }


class ObservationStatus(StrEnum):
    """How an experiment ended.

    ``BLOCKED`` and ``NOT_APPLICABLE`` are results, not failures. An endpoint
    that cannot be called for want of a credential, and an endpoint with no date
    parameter to test, have each told us something specific, and losing that
    distinction is exactly the defect Findings 0003 L1 recorded.
    """

    COMPLETED = "completed"
    #: Ran, but the API's behaviour did not let the question be answered.
    INCONCLUSIVE = "inconclusive"
    #: Could not be attempted. ``blocked_reason`` says why.
    BLOCKED = "blocked"
    #: The experiment does not apply to this endpoint.
    NOT_APPLICABLE = "not_applicable"
    #: The experiment itself failed. A bug in the bench, recorded as one.
    ERROR = "error"


def _plan_to_json(plan: RequestPlan, redactor: Redactor) -> dict[str, Any]:
    return {
        "method": plan.method,
        "url": redactor.url(plan.url),
        "query": {k: redactor.text(str(v)) for k, v in sorted(plan.query.items())},
        # Header *names* only. The values are operator configuration and the
        # allowlist that governs recorded headers lives in the redactor, not
        # here; names are enough to explain what a request carried.
        "header_names": sorted(plan.headers),
        "credential": str(plan.credential),
        "provenance": dict(sorted(plan.provenance.items())),
        "target": plan.target,
        "server_source": plan.server_source,
        # Why a POST went out at all, in the operator's words. Recorded
        # because "a guess must never be indistinguishable from a fact": this
        # is an assertion, and a run made on one has to say so.
        "reads_despite_method": redactor.text(plan.reads_despite_method)
        if plan.reads_despite_method else None,
        "blocked": str(plan.blocked) if plan.blocked else None,
        "detail": redactor.text(plan.detail) if plan.detail else None,
    }


@dataclass
class Observation:
    """One experiment's result against one endpoint."""

    experiment: str
    api_id: str
    endpoint_id: str
    endpoint_ref: str
    hypothesis: str
    status: ObservationStatus = ObservationStatus.COMPLETED

    #: Human-readable, in the order they were seen.
    notes: list[str] = field(default_factory=list)
    #: Structured, machine-readable, about this run only.
    findings: dict[str, Any] = field(default_factory=dict)
    #: Every request this experiment issued.
    interaction_ids: list[str] = field(default_factory=list)
    plans: list[dict[str, Any]] = field(default_factory=list)
    blocked_reason: str | None = None
    #: How the experiment was designed, known before the result came back.
    design: str = ""

    started_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    finished_at: datetime | None = None

    def note(self, text: str) -> None:
        self.notes.append(text)

    def record_plan(self, plan: RequestPlan, redactor: Redactor) -> None:
        self.plans.append(_plan_to_json(plan, redactor))

    def block(self, reason: str, detail: str) -> Observation:
        self.status = ObservationStatus.BLOCKED
        self.blocked_reason = reason
        self.note(detail)
        return self.finish()

    def not_applicable(self, detail: str) -> Observation:
        self.status = ObservationStatus.NOT_APPLICABLE
        self.note(detail)
        return self.finish()

    def inconclusive(self, detail: str) -> Observation:
        self.status = ObservationStatus.INCONCLUSIVE
        self.note(detail)
        return self.finish()

    def finish(self, status: ObservationStatus | None = None) -> Observation:
        if status is not None:
            self.status = status
        self.finished_at = datetime.now(UTC)
        return self

    def to_json(self) -> dict[str, Any]:
        return {
            "experiment": self.experiment,
            "api_id": self.api_id,
            "endpoint_id": self.endpoint_id,
            "endpoint_ref": self.endpoint_ref,
            "hypothesis": self.hypothesis,
            "status": str(self.status),
            "blocked_reason": self.blocked_reason,
            "design": self.design,
            "notes": self.notes,
            "findings": self.findings,
            "plans": self.plans,
            "interaction_ids": self.interaction_ids,
            "started_at": self.started_at.isoformat(),
            "finished_at": self.finished_at.isoformat() if self.finished_at else None,
        }


# ---------------------------------------------------------------------------
# Reading evidence back
# ---------------------------------------------------------------------------


def evidence_root(root: Path) -> Path:
    return root / EVIDENCE_DIRNAME


# The four readers below are the whole surface every caller goes through --
# thirty-odd sites, four functions -- which is why Proposal 0014 could put a
# store behind them without touching any of the callers. Each takes what it
# always took, a directory, and each also takes a
# :class:`~lab.bench.evidence_store.RunRef` for a run that is in a bucket.
# Nothing here decides where evidence lives; `evidence_store.store_for` does.


def _resolve(run: Any) -> tuple[Any, Any]:
    """``(store, ref)`` for a run given either way.

    A ``Path`` is a run on this machine's disk, which is what every caller
    passed before 0014 and what a laptop still passes. A ``RunRef`` carries
    its own store. One function so no reader has to know which it was handed.
    """
    from lab.bench.evidence_store import FilesystemEvidence, RunRef  # noqa: PLC0415

    if isinstance(run, RunRef):
        store = run.store if getattr(run, "store", None) else None
        if store is not None:
            return store, run
        base = run.directory.parent.parent if run.directory else Path()
        return FilesystemEvidence(base.parent, base.name), run
    path = Path(run)
    return (
        FilesystemEvidence(path.parent.parent.parent, path.parent.parent.name),
        RunRef(api_id=path.parent.name, run_id=path.name, directory=path),
    )


def run_dirs(root: Path, api_id: str, store: Any = None) -> list[Any]:
    """Every run for this API, oldest first.

    Returns directories when evidence is on disk, which is what it always
    returned and what every caller treats them as -- ``.name`` is the run id,
    and that is true of a bucket's :class:`RunRef` too.
    """
    if store is not None:
        return store.runs(api_id)
    base = evidence_root(root) / api_id
    if not base.exists():
        return []
    return sorted((p for p in base.iterdir() if p.is_dir()), key=lambda p: p.name)


def latest_run(root: Path, api_id: str, store: Any = None) -> Any | None:
    runs = run_dirs(root, api_id, store)
    return runs[-1] if runs else None


def read_jsonl(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text("utf-8").splitlines() if line.strip()]


def _read_lines(run: Any, filename: str) -> list[dict[str, Any]]:
    if isinstance(run, Path):
        return read_jsonl(run / filename)
    from lab.bench.evidence_store import read_jsonl as read_lines  # noqa: PLC0415

    store, ref = _resolve(run)
    return read_lines(store, ref, filename)


def read_observations(run_dir: Any) -> list[dict[str, Any]]:
    return _read_lines(run_dir, "observations.jsonl")


def read_interactions(run_dir: Any) -> list[dict[str, Any]]:
    return _read_lines(run_dir, "interactions.jsonl")


def read_manifest(run_dir: Any) -> dict[str, Any]:
    if isinstance(run_dir, Path):
        path = run_dir / "manifest.json"
        return json.loads(path.read_text("utf-8")) if path.exists() else {}
    from lab.bench.evidence_store import read_json  # noqa: PLC0415

    store, ref = _resolve(run_dir)
    return read_json(store, ref, "manifest.json")
