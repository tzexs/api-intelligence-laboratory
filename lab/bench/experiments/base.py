"""What an experiment is allowed to touch.

:class:`Bench` is the whole surface. An experiment can plan a request, send one,
inspect what came back, and write an observation. It cannot reach the API's
identity, its corpus entry, or another experiment's results, so an experiment
that behaves differently for one provider would have to be given that
information explicitly -- which makes the coupling visible in a diff instead of
buried in a conditional.
"""

from __future__ import annotations

from dataclasses import dataclass
from dataclasses import field as dc_field
from typing import Any, Protocol

from lab.acquire.registry import ApiSpec
from lab.bench.evidence import Observation, ObservationStatus
from lab.bench.inspect import Structure, inspect_interaction
from lab.bench.model import BenchConfig, EndpointDefinition, TargetSpec
from lab.bench.plan import RequestPlan
from lab.bench.plan import plan as build_plan
from lab.runtime.auth import AuthConfig, CredentialState
from lab.runtime.budget import BudgetExhausted
from lab.runtime.client import LabClient
from lab.runtime.recorder import Interaction, Recorder


class ExperimentError(RuntimeError):
    """The experiment could not run. Recorded as ERROR, never swallowed."""


@dataclass
class Bench:
    """One endpoint, ready to be interrogated."""

    endpoint: EndpointDefinition
    spec: ApiSpec
    config: BenchConfig
    auth: AuthConfig
    client: LabClient
    recorder: Recorder
    #: Caller-supplied parameter overrides, and the date window if one was given.
    overrides: dict[str, Any]
    start: str | None = None
    end: str | None = None
    #: Accept header for this run, when the caller varied it.
    accept: str | None = None
    #: Extra request headers supplied for this run. The caller is responsible
    #: for having refused credential-bearing names; see ``plan``.
    extra_headers: dict[str, str] = dc_field(default_factory=dict)
    #: Per-experiment settings supplied for this run, keyed by experiment id.
    #: Highest precedence, above the endpoint file and bench.yaml, because it is
    #: the engineer acting now.
    experiment_config: dict[str, dict[str, Any]] = dc_field(default_factory=dict)
    #: The connection this run addresses, or ``None`` for the API's own
    #: configuration. Every plan the experiments build inherits it, so an
    #: experiment cannot accidentally probe a different peer than the run
    #: selected.
    target: TargetSpec | None = None
    #: Whether the caller has stated that this request must be authenticated.
    #: ``None`` leaves the decision where it was before: the target's auth block,
    #: or the API's. Set when a person selected an authentication profile, so a
    #: profile whose credential turns out to be absent blocks rather than
    #: silently sending the request unauthenticated.
    auth_required: bool | None = None
    #: Every interaction already issued against this endpoint in this run. Lets
    #: an analysis experiment read an existing response instead of spending
    #: another request on an identical one -- which is the difference between a
    #: full experiment set costing 15 requests and costing 20.
    history: list[Interaction] = dc_field(default_factory=list)

    # -- planning ----------------------------------------------------------

    def plan(self, **kwargs: Any) -> RequestPlan:
        """The baseline request for this endpoint.

        Keyword arguments override the run's settings, so an experiment that
        needs its own date window can ask for one without the run-level window
        colliding with it.
        """
        settings: dict[str, Any] = {
            "overrides": self.overrides,
            "start": self.start,
            "end": self.end,
            "accept": self.accept,
            "extra_headers": self.extra_headers,
            "target": self.target,
            "auth_required": self.auth_required,
        }
        settings.update(kwargs)
        return build_plan(
            endpoint=self.endpoint,
            spec=self.spec,
            config=self.config,
            auth=self.auth,
            **settings,
        )

    def settings_for(self, experiment_id: str) -> dict[str, Any]:
        """This experiment's configuration, lowest precedence first.

        ``bench.yaml`` < the endpoint file < this run. An experiment reads its
        settings through here rather than off the endpoint directly, so a value
        an engineer types in Forge API reaches it without a file edit -- and
        so the precedence is defined in one place instead of once per
        experiment.
        """
        merged: dict[str, Any] = {}
        merged.update(self.config.experiments.get(experiment_id) or {})
        merged.update(self.endpoint.runtime.experiments.get(experiment_id) or {})
        merged.update(self.experiment_config.get(experiment_id) or {})
        return merged

    # -- executing ---------------------------------------------------------

    def send(self, plan: RequestPlan, observation: Observation) -> Interaction | None:
        """Send one planned request and attach it to the observation.

        Returns ``None`` when the plan is not executable or the budget ran out.
        Budget exhaustion is a boundary the run set for itself, so it ends the
        experiment quietly rather than raising through it -- but it is noted, so
        a thin result is never mistaken for a thorough one.
        """
        observation.record_plan(plan, self.recorder.redactor)
        if not plan.executable:
            return None
        try:
            interaction = self.client.request(
                plan.method,
                plan.url,
                params=plan.query or None,
                headers=plan.headers,
                json_body=plan.body,
                credential=plan.credential,
                experiment_id=observation.experiment,
                reads_despite_method=plan.reads_despite_method,
            )
        except BudgetExhausted as exc:
            observation.note(f"stopped early: {exc}")
            observation.findings["budget_exhausted"] = True
            return None
        observation.interaction_ids.append(interaction.id)
        self.history.append(interaction)
        return interaction

    def sample(self, observation: Observation) -> Interaction | None:
        """A response for this endpoint to analyse, reusing one if we have it.

        Analysis experiments need *a* response, not a fresh one. Re-sending the
        same request would spend budget to learn nothing, and against an API
        with a 60-request hour that cost is not theoretical.

        A successful response is preferred. Failing that, an endpoint that has
        answered the same error to every request in this run is reused rather
        than asked again: Open Charge Map without a key answers 403 to
        everything, and ``basic`` followed by ``shape`` was spending two
        requests to receive the identical 403 twice. The reused interaction is
        returned rather than refused, because characterising the error body is
        a real observation -- the ``not_json``/``text/plain``/403 shape in
        Findings 0005 §2 is exactly this case -- and every caller already
        branches on :meth:`ok` before drawing any conclusion from it.
        """
        for interaction in self.history:
            if self.ok(interaction):
                return self._reuse(interaction, observation, "")
        if self.history and (status := self.dead_end()) is not None:
            return self._reuse(
                self.history[-1],
                observation,
                f"; every request to this endpoint in this run returned HTTP {status}, so "
                f"another identical one would only spend budget to observe it again",
            )
        plan = self.plan()
        if self.block_if_unplannable(plan, observation):
            return None
        return self.send(plan, observation)

    def _reuse(
        self, interaction: Interaction, observation: Observation, why: str
    ) -> Interaction:
        observation.note(f"reusing interaction {interaction.id} from earlier in this run{why}")
        if interaction.id not in observation.interaction_ids:
            observation.interaction_ids.append(interaction.id)
        return interaction

    def inspect(self, interaction: Interaction) -> Structure:
        return inspect_interaction(interaction)

    def dead_end(self) -> int | None:
        """The status every request to this endpoint has returned, if it failed.

        Open Charge Map without a key answers 403 to everything. Without this,
        each differential probe re-discovers that independently and a run spends
        thirteen requests establishing one fact. Returns the status only when
        the run has actually tried and every attempt failed the same way, so a
        transient error does not silently curtail an investigation.

        Deliberately not a general "did the baseline work" flag: an experiment
        is entitled to provoke a failure. It answers the narrower question of
        whether this endpoint has ever answered anything.
        """
        if not self.history:
            return None
        statuses = {self.status_of(i) for i in self.history}
        if len(statuses) != 1:
            return None
        status = statuses.pop()
        return status if status is not None and status >= 400 else None

    # -- recording ---------------------------------------------------------

    def observation(self, experiment_id: str, hypothesis: str, design: str = "") -> Observation:
        return Observation(
            experiment=experiment_id,
            api_id=self.spec.id,
            endpoint_id=self.endpoint.id,
            endpoint_ref=self.endpoint.ref,
            hypothesis=hypothesis,
            design=design,
        )

    # -- helpers every experiment would otherwise reimplement ---------------

    def status_of(self, interaction: Interaction | None) -> int | None:
        return interaction.response.status if interaction and interaction.response else None

    def ok(self, interaction: Interaction | None) -> bool:
        status = self.status_of(interaction)
        return status is not None and 200 <= status < 300

    def block_if_unplannable(self, plan: RequestPlan, observation: Observation) -> bool:
        """Record a blocked observation when the request cannot be built.

        Returns ``True`` when the experiment should stop. The endpoint stays in
        the corpus either way; section 5 of the brief is explicit that a missing
        credential is a result, not a disappearance.
        """
        if plan.executable:
            return False
        observation.record_plan(plan, self.recorder.redactor)
        observation.block(str(plan.blocked), plan.detail or "no detail")
        return True


class Experiment(Protocol):
    """Identity, applicability, and a run method. Nothing else."""

    id: str
    title: str
    hypothesis: str
    #: Whether the experiment needs to send requests. Offline experiments still
    #: run when the API is unreachable, which is how a blocked API keeps
    #: producing documentary findings.
    requires_runtime: bool

    def applicable(
        self, endpoint: EndpointDefinition, settings: dict[str, Any] | None = None
    ) -> tuple[bool, str]:
        """Whether this experiment can say anything about this endpoint.

        ``settings`` is the merged configuration the run would use, so an
        experiment that is inapplicable on the specification alone can become
        applicable once an engineer supplies what the document omitted -- and
        Forge API can show that transition instead of a flat "no".
        """
        ...

    def run(self, bench: Bench) -> Observation: ...


__all__ = [
    "Bench",
    "CredentialState",
    "Experiment",
    "ExperimentError",
    "Observation",
    "ObservationStatus",
]
