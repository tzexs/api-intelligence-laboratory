"""Experiment orchestration.

One run = one API, one recorder, one budget, one immutable ``runs/`` directory.
The budget is shared across every experiment in the run, so a run cannot exceed
its cap by splitting work across probes -- which matters most exactly where the
allowance is smallest, such as GitHub's 60 requests/hour unauthenticated.

Mission section 16: development-time runs refuse to touch the evaluation corpus
unless explicitly told to, so the evaluation set cannot drift into the
development set by accident.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from lab.acquire.registry import ApiSpec, CorpusRole
from lab.core.redaction import Redactor
from lab.core.store import KnowledgeStore
from lab.experiments.probes.multisource import MultiSourceRepresentation
from lab.experiments.probes.pagination import PaginationContract
from lab.experiments.probes.watermark import WatermarkValidity
from lab.experiments.spec import (
    Experiment,
    ExperimentContext,
    ExperimentResult,
    ExperimentStatus,
)
from lab.runtime.budget import BudgetExhausted
from lab.runtime.client import LabClient
from lab.runtime.recorder import Recorder

#: Registered experiments, in execution order. X-03 runs last because it reads
#: what the others wrote.
EXPERIMENTS: dict[str, Experiment] = {
    PaginationContract.id: PaginationContract(),
    WatermarkValidity.id: WatermarkValidity(),
    MultiSourceRepresentation.id: MultiSourceRepresentation(),
}


class EvaluationCorpusGuard(RuntimeError):
    """Mission section 16: raised rather than quietly contaminating the split."""


@dataclass
class RunOutcome:
    api_id: str
    run_id: str
    results: list[ExperimentResult]
    requests_spent: int
    request_budget: int
    aborted: bool = False

    @property
    def run_dir(self) -> str:
        return f"runs/{self.api_id}/{self.run_id}"


def _needs_runtime(experiment: Experiment) -> bool:
    return getattr(experiment, "requires_runtime", True)


def run_api(
    *,
    root: Path,
    spec: ApiSpec,
    experiment_ids: list[str] | None = None,
    collection_ids: list[str] | None = None,
    allow_evaluation_corpus: bool = False,
    run_id: str | None = None,
) -> RunOutcome:
    """Execute the selected experiments against one API."""
    if spec.role is CorpusRole.EVALUATION and not allow_evaluation_corpus:
        raise EvaluationCorpusGuard(
            f"{spec.id} is in the evaluation corpus. Running development experiments against "
            f"it would let the evaluation set become part of the development set. Pass "
            f"--allow-evaluation to do this deliberately."
        )

    selected = experiment_ids or list(EXPERIMENTS)
    unknown = [e for e in selected if e not in EXPERIMENTS]
    if unknown:
        raise KeyError(f"unknown experiment(s): {unknown}; known: {sorted(EXPERIMENTS)}")

    collections = [
        c for c in spec.collections if collection_ids is None or c.id in collection_ids
    ]
    if not collections:
        raise ValueError(f"{spec.id} has no matching collections to study")

    redactor = Redactor()
    auth = spec.auth.to_config()
    auth.register_with(redactor)
    if spec.auth.required and not auth.available():
        raise RuntimeError(
            f"{spec.id} requires credentials in ${spec.auth.env_var}, which is not set"
        )

    store = KnowledgeStore(root, spec.id)
    recorder = Recorder(
        root=root,
        api_id=spec.id,
        environment=spec.environment,
        redactor=redactor,
        run_id=run_id,
    )
    budget = spec.to_budget()

    results: list[ExperimentResult] = []
    aborted = False

    recorder.log(
        "run_start",
        api_id=spec.id,
        environment=str(spec.environment),
        experiments=selected,
        collections=[c.id for c in collections],
        budget=budget.snapshot(),
        authenticated=auth.available() and auth.required,
    )

    with LabClient(
        api_id=spec.id,
        environment=spec.environment,
        budget=budget,
        recorder=recorder,
        redactor=redactor,
        auth=auth,
    ) as client:
        for collection in collections:
            for experiment_id in selected:
                experiment = EXPERIMENTS[experiment_id]
                applicable, reason = experiment.applicable(spec, collection)
                ctx = ExperimentContext(
                    api=spec,
                    collection=collection,
                    client=client,
                    store=store,
                    recorder=recorder,
                    validity=spec.validity_context(),
                )
                if not applicable:
                    skipped = ctx.result(experiment_id, experiment.title)
                    skipped.notes = reason
                    results.append(skipped.finish(ExperimentStatus.SKIPPED))
                    continue

                if _needs_runtime(experiment) and budget.remaining <= 0:
                    aborted = True
                    recorder.log("run_aborted", reason="budget exhausted", experiment=experiment_id)
                    break

                recorder.log("experiment_start", experiment=experiment_id, collection=collection.id)
                try:
                    result = experiment.run(ctx)
                except BudgetExhausted as exc:
                    aborted = True
                    result = ctx.result(experiment_id, experiment.title)
                    result.notes = str(exc)
                    result.finish(ExperimentStatus.ABORTED)
                results.append(result)
                recorder.append_jsonl("experiments.jsonl", result.to_json())
                recorder.log(
                    "experiment_end",
                    experiment=experiment_id,
                    collection=collection.id,
                    status=str(result.status),
                    claims=len(result.claim_ids),
                    requests=len(result.interaction_ids),
                    budget_remaining=budget.remaining,
                )
                if aborted:
                    break
            if aborted:
                break

        store.commit()
        recorder.finalise(budget.snapshot(), selected, aborted=aborted)

    return RunOutcome(
        api_id=spec.id,
        run_id=recorder.run_id,
        results=results,
        requests_spent=budget.spent,
        request_budget=budget.max_requests,
        aborted=aborted,
    )


def describe_experiments() -> list[tuple[str, str, bool]]:
    return [
        (exp_id, exp.title, _needs_runtime(exp))
        for exp_id, exp in EXPERIMENTS.items()
    ]
