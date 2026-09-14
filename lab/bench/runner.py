"""Orchestration: one run, one API, one budget, one evidence directory.

The budget is shared across every endpoint and every experiment in the run, so a
run cannot exceed its cap by spreading work around. That matters most where the
allowance is smallest, and it is the reason ``--all`` over a 318-operation
specification stops cleanly and says how far it got instead of hammering a
provider.

Nothing here knows anything about a specific API. The loop is: load the
endpoint, ask each experiment whether it applies, run the ones that do, write
what happened.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from lab.acquire.registry import CorpusRole
from lab.bench.evidence import EVIDENCE_DIRNAME, Observation, ObservationStatus, RunOrigin
from lab.bench.experiments import EXPERIMENTS
from lab.bench.experiments.base import Bench
from lab.bench.model import EndpointDefinition, TargetSpec
from lab.bench.plan import credential_note
from lab.bench.registry import BenchApi
from lab.core.redaction import Redactor
from lab.runtime.auth import AuthConfig
from lab.runtime.budget import BudgetExhausted
from lab.runtime.client import LabClient
from lab.runtime.recorder import Recorder


class EvaluationCorpusGuard(RuntimeError):
    """The evaluation corpus is not touched by development runs by accident."""


@dataclass
class RunOutcome:
    api_id: str
    run_id: str
    run_dir: Path
    observations: list[Observation] = field(default_factory=list)
    requests_spent: int = 0
    request_budget: int = 0
    aborted: bool = False

    def by_status(self, status: ObservationStatus) -> list[Observation]:
        return [o for o in self.observations if o.status is status]


def _selected_experiments(experiment_ids: list[str] | None) -> list[Any]:
    if not experiment_ids:
        return list(EXPERIMENTS.values())
    unknown = [e for e in experiment_ids if e not in EXPERIMENTS]
    if unknown:
        raise KeyError(f"unknown experiment(s) {unknown}; known: {', '.join(EXPERIMENTS)}")
    return [EXPERIMENTS[e] for e in experiment_ids]


def run_endpoints(
    *,
    api: BenchApi,
    endpoints: list[EndpointDefinition],
    experiment_ids: list[str] | None = None,
    overrides: dict[str, Any] | None = None,
    start: str | None = None,
    end: str | None = None,
    accept: str | None = None,
    extra_headers: dict[str, str] | None = None,
    experiment_config: dict[str, dict[str, Any]] | None = None,
    run_id: str | None = None,
    allow_evaluation_corpus: bool = False,
    dry_run: bool = False,
    target: TargetSpec | None = None,
    origin: RunOrigin | None = None,
    auth: AuthConfig | None = None,
    auth_required: bool | None = None,
    auth_label: str | None = None,
    evidence_store: Any = None,
) -> RunOutcome:
    """Run the selected experiments over the selected endpoints.

    ``target`` selects one of the API's declared connections. It reaches the
    credential, the root of the URL and the per-connection defaults, and it is
    written into the manifest -- two runs of the same endpoint against two peers
    are only tellable apart if each says which peer it addressed.

    ``origin`` records *who asked*. Optional, because a run is a complete record
    without it and because every run made before it existed has none. Omitting
    it writes no key at all rather than a null one, so "nobody recorded the
    origin" stays readable as unknown instead of as a claim about there being no
    project.
    """
    spec = api.spec
    if spec.role is CorpusRole.EVALUATION and not allow_evaluation_corpus:
        raise EvaluationCorpusGuard(
            f"{spec.id} is in the evaluation corpus. Pass --allow-evaluation to run against it "
            f"deliberately."
        )

    experiments = _selected_experiments(experiment_ids)
    redactor = Redactor()
    # The connection's credential, not necessarily the API's. Registered with
    # the redactor here, which is before the client exists and therefore before
    # anything can be sent or written.
    # The caller may supply the configuration instead of the API's own. That is
    # how a selected credential -- an api connection -- reaches the transport:
    # the product layer resolves it to an `AuthConfig`, and the runner never
    # learns what a connection is. Registration with the redactor happens here
    # either way,
    # which is before the client exists and therefore before anything can be
    # sent or written.
    auth = auth or api.auth_for(target)
    auth.register_with(redactor)

    recorder = Recorder(
        root=api.root,
        api_id=spec.id,
        environment=spec.environment,
        redactor=redactor,
        run_id=run_id,
        base_dir=api.root / EVIDENCE_DIRNAME,
        # Where the finished run goes as well as to disk (Proposal 0014).
        # `store_for` is the filesystem unless a bucket is configured, so a
        # laptop passes something that does nothing.
        store=evidence_store,
    )
    budget = spec.to_budget()
    outcome = RunOutcome(
        api_id=spec.id,
        run_id=recorder.run_id,
        run_dir=recorder.dir,
        request_budget=budget.max_requests,
    )

    recorder.log(
        "run_start",
        api_id=spec.id,
        environment=str(spec.environment),
        endpoints=[e.id for e in endpoints],
        experiments=[e.id for e in experiments],
        budget=budget.snapshot(),
        credentials=credential_note(spec, auth),
        target=target.id if target else None,
        dry_run=dry_run,
    )

    with LabClient(
        api_id=spec.id,
        environment=spec.environment,
        budget=budget,
        recorder=recorder,
        redactor=redactor,
        auth=auth,
    ) as client:
        for endpoint in endpoints:
            bench = Bench(
                endpoint=endpoint,
                spec=spec,
                config=api.config,
                auth=auth,
                client=client,
                recorder=recorder,
                overrides=dict(overrides or {}),
                start=start,
                end=end,
                accept=accept,
                extra_headers=dict(extra_headers or {}),
                experiment_config=dict(experiment_config or {}),
                target=target,
                auth_required=auth_required,
            )

            if dry_run:
                # Plan without sending. The point is to see the request the
                # bench *would* build, including every blocker, before spending
                # a single call against a provider.
                plan = bench.plan()
                observation = bench.observation(
                    "plan", "The request the bench would send", design="no request issued"
                )
                observation.record_plan(plan, redactor)
                observation.note(plan.describe())
                observation.findings["executable"] = plan.executable
                if plan.blocked:
                    observation.block(str(plan.blocked), plan.detail or "")
                else:
                    observation.finish(ObservationStatus.COMPLETED)
                outcome.observations.append(observation)
                recorder.append_jsonl("observations.jsonl", observation.to_json())
                continue

            for experiment in experiments:
                applicable, reason = experiment.applicable(
                    endpoint, bench.settings_for(experiment.id)
                )
                if not applicable:
                    observation = bench.observation(experiment.id, experiment.hypothesis)
                    observation.not_applicable(reason)
                    outcome.observations.append(observation)
                    recorder.append_jsonl("observations.jsonl", observation.to_json())
                    continue

                if experiment.requires_runtime and budget.remaining <= 0:
                    outcome.aborted = True
                    recorder.log(
                        "run_aborted", reason="budget exhausted", experiment=experiment.id
                    )
                    break

                recorder.log(
                    "experiment_start", experiment=experiment.id, endpoint=endpoint.id
                )
                try:
                    observation = experiment.run(bench)
                except BudgetExhausted as exc:
                    outcome.aborted = True
                    observation = bench.observation(experiment.id, experiment.hypothesis)
                    observation.note(str(exc))
                    observation.finish(ObservationStatus.INCONCLUSIVE)
                except Exception as exc:  # a bug in the bench is recorded as one
                    observation = bench.observation(experiment.id, experiment.hypothesis)
                    observation.note(f"{type(exc).__name__}: {exc}")
                    observation.finish(ObservationStatus.ERROR)
                    recorder.log(
                        "experiment_error",
                        experiment=experiment.id,
                        endpoint=endpoint.id,
                        error=f"{type(exc).__name__}: {exc}",
                    )

                outcome.observations.append(observation)
                recorder.append_jsonl("observations.jsonl", observation.to_json())
                recorder.log(
                    "experiment_end",
                    experiment=experiment.id,
                    endpoint=endpoint.id,
                    status=str(observation.status),
                    requests=len(observation.interaction_ids),
                    budget_remaining=budget.remaining,
                )
                if outcome.aborted:
                    break
            if outcome.aborted:
                break

        recorder.finalise(
            budget.snapshot(), [e.id for e in experiments], aborted=outcome.aborted
        )

    # The manifest the recorder writes describes the run; this adds what the
    # bench specifically needs to reproduce it.
    manifest_path = recorder.dir / "manifest.json"
    manifest = json.loads(manifest_path.read_text("utf-8"))
    manifest["bench"] = {
        "endpoints": [e.id for e in endpoints],
        "experiments": [e.id for e in experiments],
        "overrides": {k: str(v) for k, v in (overrides or {}).items()},
        "date_window": {"start": start, "end": end},
        "accept": accept,
        # Which connection this run addressed, and where it pointed. Names and
        # a URL: a target holds a secret REFERENCE, never a secret.
        "target": target.id if target else None,
        "target_base_url": target.base_url if target else None,
        # Names only. Values are operator input that never went through the
        # transport's redaction, so they do not go into a stored manifest.
        "extra_header_names": sorted(extra_headers or {}),
        "experiment_config": {k: dict(v) for k, v in (experiment_config or {}).items()},
        "credentials": credential_note(spec, auth),
        # Which authentication configuration was used, by name. A label, chosen
        # by the caller -- the runner does not know what a connection is. Names
        # and a reference; the value is not here and has nowhere here to be.
        "credential": auth_label,
        "dry_run": dry_run,
        "written_at": datetime.now(UTC).isoformat(),
    }
    # Beside `target` and `credentials`, because it is the same category of
    # fact: provenance of the operator's intent, not an observation about the
    # API. Written only when there is one -- an absent key reads as "nobody
    # recorded who asked", which is what every run predating this says.
    if origin is not None:
        manifest["bench"]["origin"] = origin.to_json()
    manifest_path.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")

    outcome.requests_spent = budget.spent
    return outcome
