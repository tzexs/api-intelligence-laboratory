"""The experiment record.

Mission section 5 specifies exactly what an experiment must contain, and this
module is that specification as a type. Two notes on how it reconciles with
Proposal 0001 section 0.2, which forbids storing confidence.

**``evidence_strength`` is not a belief.** It describes the *design* of the
experiment -- "differential probe, n=2", "single observation" -- which is a
property of the procedure, known before the result comes back. What the
laboratory believes as a consequence stays derived, computed from the evidence
kinds of the claims the experiment emitted.

**Results are written to ``runs/``, not to ``knowledge/``.** An experiment
result is a record of an event, like an interaction. The claims it produces are
what enter the knowledge store, and they cite the experiment by id.

Mission section 11: every field here exists so a reader can reconstruct what was
called, under what configuration, when, and why the conclusion followed.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import StrEnum
from typing import Any, Protocol

from lab.acquire.registry import ApiSpec, CollectionSpec
from lab.core.context import Environment, ValidityContext
from lab.core.store import KnowledgeStore
from lab.extract.base import ExtractionResult
from lab.runtime.client import LabClient
from lab.runtime.recorder import Recorder


class ExperimentStatus(StrEnum):
    COMPLETED = "completed"
    #: Ran, but the API's behaviour did not let the hypothesis be tested.
    #: A real result, not a failure -- PokeAPI having no timestamp at all is
    #: the answer to X-02, not an absence of one.
    INCONCLUSIVE = "inconclusive"
    #: Stopped early: budget, rate limit, or policy.
    ABORTED = "aborted"
    #: Not applicable to this API/collection.
    SKIPPED = "skipped"


@dataclass
class ExperimentResult:
    """Mission section 5's required record."""

    experiment_id: str
    api_id: str
    api_version: str | None
    environment: Environment
    collection_id: str
    hypothesis: str
    status: ExperimentStatus = ExperimentStatus.COMPLETED

    #: What was supplied to the experiment.
    inputs: dict[str, Any] = field(default_factory=dict)
    #: Configuration active during the run, so it can be reproduced.
    configuration: dict[str, Any] = field(default_factory=dict)

    expected: str = ""
    actual: str = ""
    #: Individual things seen, in order. The raw material of the conclusion.
    observations: list[str] = field(default_factory=list)
    interpretation: str = ""
    #: Headers that mattered to the conclusion, quoted.
    relevant_headers: dict[str, str] = field(default_factory=dict)

    #: Provenance: which requests, which claims.
    interaction_ids: list[str] = field(default_factory=list)
    claim_ids: list[str] = field(default_factory=list)

    #: A property of the experimental design, not of our belief.
    evidence_strength: str = ""
    notes: str | None = None

    started_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    finished_at: datetime | None = None

    def observe(self, text: str) -> None:
        self.observations.append(text)

    def finish(self, status: ExperimentStatus | None = None) -> ExperimentResult:
        if status is not None:
            self.status = status
        self.finished_at = datetime.now(UTC)
        return self

    def to_json(self) -> dict[str, Any]:
        return {
            "experiment_id": self.experiment_id,
            "api_id": self.api_id,
            "api_version": self.api_version,
            "environment": str(self.environment),
            "collection_id": self.collection_id,
            "hypothesis": self.hypothesis,
            "status": str(self.status),
            "inputs": self.inputs,
            "configuration": self.configuration,
            "expected": self.expected,
            "actual": self.actual,
            "observations": self.observations,
            "interpretation": self.interpretation,
            "relevant_headers": self.relevant_headers,
            "interaction_ids": self.interaction_ids,
            "claim_ids": self.claim_ids,
            "evidence_strength": self.evidence_strength,
            "notes": self.notes,
            "started_at": self.started_at.isoformat(),
            "finished_at": self.finished_at.isoformat() if self.finished_at else None,
        }


@dataclass
class ExperimentContext:
    """Everything an experiment is allowed to touch."""

    api: ApiSpec
    collection: CollectionSpec
    client: LabClient
    store: KnowledgeStore
    recorder: Recorder
    validity: ValidityContext

    def result(self, experiment_id: str, hypothesis: str) -> ExperimentResult:
        return ExperimentResult(
            experiment_id=experiment_id,
            api_id=self.api.id,
            api_version=self.api.api_version,
            environment=self.api.environment,
            collection_id=self.collection.id,
            hypothesis=hypothesis,
            configuration={
                "base_url": self.api.base_url,
                "collection_url": self.collection.url,
                "baseline_params": self.collection.baseline_params,
                "page_size": self.collection.page_size,
                "page_size_param": self.collection.page_size_param,
                "time_filter_param": self.collection.time_filter_param,
                "max_pages": self.collection.max_pages,
                "budget": self.client.budget.snapshot(),
            },
        )

    def commit(self, extraction: ExtractionResult, result: ExperimentResult) -> None:
        extraction.commit_to(self.store)
        result.claim_ids.extend(c.id for c in extraction.claims)


class Experiment(Protocol):
    """An experiment is a callable with an id and an applicability test."""

    id: str
    title: str

    def applicable(self, api: ApiSpec, collection: CollectionSpec) -> tuple[bool, str]:
        """Return ``(applicable, reason)``."""
        ...

    def run(self, ctx: ExperimentContext) -> ExperimentResult: ...
