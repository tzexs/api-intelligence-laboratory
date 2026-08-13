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


def run_dirs(root: Path, api_id: str) -> list[Path]:
    base = evidence_root(root) / api_id
    if not base.exists():
        return []
    return sorted((p for p in base.iterdir() if p.is_dir()), key=lambda p: p.name)


def latest_run(root: Path, api_id: str) -> Path | None:
    runs = run_dirs(root, api_id)
    return runs[-1] if runs else None


def read_jsonl(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text("utf-8").splitlines() if line.strip()]


def read_observations(run_dir: Path) -> list[dict[str, Any]]:
    return read_jsonl(run_dir / "observations.jsonl")


def read_interactions(run_dir: Path) -> list[dict[str, Any]]:
    return read_jsonl(run_dir / "interactions.jsonl")


def read_manifest(run_dir: Path) -> dict[str, Any]:
    path = run_dir / "manifest.json"
    return json.loads(path.read_text("utf-8")) if path.exists() else {}
