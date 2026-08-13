"""The read model, and the two actions that are not reads.

Everything here either *reads* something the laboratory already stores, or
delegates to ``lab.bench.runner.run_endpoints``. There is deliberately no third
category. In particular there is no HTTP client, no second planner, and no
second evidence format.

Two rules shape the shapes returned.

**Interpretation travels with the value.** Anywhere the workbench shows a fact
about an API it also shows how that fact was arrived at -- ``spec``,
``documented``, ``heuristic``, ``operator``, ``observed``, or ``unknown``. The
UI renders the basis; it does not decide it. Findings 0003 recorded what
happens when a guess and a transcription become indistinguishable downstream,
and a dashboard is an unusually effective way to lose the difference.

**Absence is a value.** ``unknown`` is rendered as ``unknown``, never as
``none``, ``false`` or an empty cell. "No runtime evidence was collected" and
"pagination is none" are different states and the UI must not merge them.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from lab.bench import evidence as evidence_mod
from lab.bench.experiments import EXPERIMENTS
from lab.bench.model import Declared, EndpointDefinition, is_unknown
from lab.bench.plan import credential_note
from lab.bench.plan import plan as build_plan
from lab.bench.registry import BenchApi, BenchError, load_bench_api
from lab.bench.runner import EvaluationCorpusGuard, RunOutcome, run_endpoints
from lab.bench.serialize import dump_endpoint
from lab.core.store import KnowledgeStore

#: Header names the workbench refuses to accept from the browser.
#:
#: Not a hardening measure against a hostile user -- they own the machine. It
#: exists because a credential typed into a text box is a credential the
#: redactor was never told about, so it would be recorded verbatim into the
#: evidence tree and committed. Credentials reach a request one way: an
#: environment variable named in ``api.yaml``, registered with the redactor
#: before the first byte is sent.
REFUSED_HEADERS: frozenset[str] = frozenset(
    {
        "authorization",
        "proxy-authorization",
        "cookie",
        "set-cookie",
        "x-api-key",
        "api-key",
        "apikey",
        "x-auth-token",
        "x-access-token",
        "x-secret",
        "x-secret-key",
        "private-token",
        "x-amz-security-token",
        "authentication",
    }
)


class WorkbenchError(RuntimeError):
    """A request the workbench refuses or cannot satisfy."""


def refused_header_reason(name: str) -> str | None:
    """Why this header cannot be set from the UI, or ``None`` if it can."""
    if name.strip().lower() in REFUSED_HEADERS:
        return (
            f"{name!r} carries credentials. The workbench never accepts a secret as text: "
            f"it would be recorded into evidence unredacted, because the redactor only knows "
            f"about values it was given from the environment. Set the credential in the "
            f"environment variable named in corpus/<api>/api.yaml instead."
        )
    return None


# ---------------------------------------------------------------------------
# Loading
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Workbench:
    """One repository root, viewed as a workbench."""

    root: Path

    # -- corpus ------------------------------------------------------------

    def api_ids(self) -> list[str]:
        base = self.root / "corpus"
        if not base.exists():
            return []
        return sorted(
            p.name
            for p in base.iterdir()
            if p.is_dir() and (p / "api.yaml").exists()
        )

    def api(self, api_id: str) -> BenchApi:
        try:
            return load_bench_api(self.root, api_id)
        except BenchError as exc:
            raise WorkbenchError(str(exc)) from exc

    def endpoint(self, api_id: str, endpoint_id: str) -> tuple[BenchApi, EndpointDefinition]:
        api = self.api(api_id)
        try:
            return api, api.endpoint(endpoint_id)
        except BenchError as exc:
            raise WorkbenchError(str(exc)) from exc

    # -- catalog -----------------------------------------------------------

    def catalog(self) -> list[dict[str, Any]]:
        """Every API, derived from the corpus. No second source of truth."""
        out: list[dict[str, Any]] = []
        for api_id in self.api_ids():
            try:
                api = self.api(api_id)
            except WorkbenchError as exc:
                out.append({"id": api_id, "error": str(exc), "endpoint_count": 0})
                continue
            out.append(self._catalog_entry(api))
        return out

    def api_detail(self, api_id: str) -> dict[str, Any]:
        return self._catalog_entry(self.api(api_id))

    def _catalog_entry(self, api: BenchApi) -> dict[str, Any]:
        spec = api.spec
        auth = spec.auth.to_config()
        methods: dict[str, int] = {}
        for endpoint in api.endpoints:
            method = endpoint.operation.method
            methods[method] = methods.get(method, 0) + 1

        runs = evidence_mod.run_dirs(self.root, spec.id)
        return {
            "id": spec.id,
            "name": spec.name,
            "provider": spec.provider,
            "tier": str(spec.tier),
            "role": str(spec.role),
            "environment": str(spec.environment),
            "base_url": spec.base_url,
            "documentation_url": spec.documentation_url,
            "endpoint_count": len(api.endpoints),
            "runnable_count": len(api.runnable()),
            "methods": dict(sorted(methods.items())),
            "specifications": self._specifications(spec.id),
            "auth": {
                "mode": str(spec.auth.mode),
                "env_var": spec.auth.env_var,
                "required": spec.auth.required,
                "credential_present": auth.available(),
                "note": credential_note(spec, auth),
            },
            "budget": {
                "max_requests": spec.budget.max_requests,
                "min_interval_seconds": spec.budget.min_interval_seconds,
            },
            "allowed_hosts": list(spec.allowed_hosts),
            "allowed_methods": sorted(spec.allowed_methods()),
            "run_count": len(runs),
            "last_run": runs[-1].name if runs else None,
            "notes": " ".join(spec.notes.split()) if spec.notes else None,
        }

    def _specifications(self, api_id: str) -> list[dict[str, Any]]:
        """Every acquired specification artifact, with provenance.

        An API is not one document. OCPI publishes one per module and role;
        Open-Meteo has nine. The workbench presents them as one surface and
        keeps each endpoint's origin addressable, which is why this is a list
        rather than a single ``spec_version`` field.
        """
        store = KnowledgeStore(self.root, api_id)
        out = []
        for artifact in sorted(store.artifacts, key=lambda a: (a.fetched_at, a.id)):
            out.append(
                {
                    "artifact_id": artifact.id,
                    "kind": str(artifact.kind),
                    "uri": artifact.uri,
                    "byte_length": artifact.byte_length,
                    "sha256": artifact.sha256,
                    "declared_version": artifact.declared_version,
                    "fetched_at": artifact.fetched_at.isoformat(),
                }
            )
        return out

    # -- endpoints ---------------------------------------------------------

    def endpoints(
        self,
        api_id: str,
        *,
        query: str | None = None,
        methods: list[str] | None = None,
        offset: int = 0,
        limit: int = 100,
    ) -> dict[str, Any]:
        """A page of endpoints. Paged because Elexon has 318 of them."""
        api = self.api(api_id)
        wanted = {m.upper() for m in methods or []}

        matches = [
            e
            for e in api.search(query)
            if not wanted or e.operation.method in wanted
        ]
        window = matches[offset : offset + limit] if limit else matches[offset:]

        return {
            "api_id": api_id,
            "total": len(api.endpoints),
            "matched": len(matches),
            "offset": offset,
            "limit": limit,
            "methods_available": sorted({e.operation.method for e in api.endpoints}),
            "endpoints": [self._endpoint_summary(api, e) for e in window],
        }

    def _endpoint_summary(self, api: BenchApi, endpoint: EndpointDefinition) -> dict[str, Any]:
        return {
            "id": endpoint.id,
            "method": endpoint.operation.method,
            "path": endpoint.operation.path,
            "summary": endpoint.operation.summary,
            "operation_id": endpoint.operation.operation_id,
            "tags": list(endpoint.operation.tags),
            "disabled": api.is_disabled(endpoint),
            "source_kind": endpoint.source.kind,
            "artifact_id": endpoint.source.artifact_id,
            "path_variables": endpoint.path_variables,
            "parameter_count": len(endpoint.parameters),
        }

    def endpoint_detail(self, api_id: str, endpoint_id: str) -> dict[str, Any]:
        api, endpoint = self.endpoint(api_id, endpoint_id)
        spec = api.spec
        auth = spec.auth.to_config()

        return {
            "api": {
                "id": spec.id,
                "name": spec.name,
                "base_url": spec.base_url,
                "allowed_methods": sorted(spec.allowed_methods()),
                "auth": {
                    "mode": str(spec.auth.mode),
                    "env_var": spec.auth.env_var,
                    "required": spec.auth.required,
                    "credential_present": auth.available(),
                    "note": credential_note(spec, auth),
                },
            },
            "id": endpoint.id,
            "ref": endpoint.ref,
            "operation": {
                "method": endpoint.operation.method,
                "path": endpoint.operation.path,
                "server": endpoint.operation.server,
                "operation_id": endpoint.operation.operation_id,
                "summary": endpoint.operation.summary,
                "description": endpoint.operation.description,
                "tags": list(endpoint.operation.tags),
                "deprecated": endpoint.operation.deprecated,
            },
            "source": {
                "kind": endpoint.source.kind,
                "artifact_id": endpoint.source.artifact_id,
                "uri": endpoint.source.uri,
                "pointer": endpoint.source.pointer,
                "importer": endpoint.source.importer,
            },
            "path_variables": endpoint.path_variables,
            "parameters": [
                self._parameter(api, endpoint, p) for p in endpoint.parameters
            ],
            "unlisted_path_variables": [
                {
                    "name": v,
                    "location": "path",
                    "required": True,
                    "type": "unknown",
                    "note": (
                        "the path is templated on this variable but the specification does "
                        "not declare it as a parameter"
                    ),
                    "configured": self._configured_value(api, endpoint, v),
                }
                for v in endpoint.path_variables
                if endpoint.parameter(v) is None
            ],
            "body": self._body(endpoint),
            "responses": [
                {
                    "status": r.status,
                    "description": r.description,
                    "media_types": list(r.media_types),
                    "schema_pointer": r.schema_pointer,
                    "schema_path_count": len(r.schema_paths),
                    "schema_paths": list(r.schema_paths[:200]),
                }
                for r in endpoint.responses
            ],
            "declared": {
                field: self._interpreted(getattr(endpoint.declared, field))
                for field in Declared.model_fields
            },
            "runtime": {
                "enabled": endpoint.runtime.enabled,
                "accept": endpoint.runtime.accept,
                "parameters": dict(endpoint.runtime.parameters),
                "headers": dict(endpoint.runtime.headers),
                "experiments": dict(endpoint.runtime.experiments),
                "notes": endpoint.runtime.notes,
            },
            "bench_defaults": {
                "parameters": dict(api.config.default_parameters),
                "headers": dict(api.config.default_headers),
                "date_window": dict(api.config.date_window),
            },
            "disabled": api.is_disabled(endpoint),
            "experiments": self.experiments_for(api_id, endpoint_id),
        }

    def _parameter(
        self, api: BenchApi, endpoint: EndpointDefinition, param: Any
    ) -> dict[str, Any]:
        """One parameter, plus how the workbench should offer to edit it.

        ``temporal`` is where §7 of the brief lands: a date editor is only
        offered when something *said* the parameter is temporal, and the basis
        is carried alongside so the UI can show it. A name containing "date" is
        not, on its own, a reason to render a calendar and silently send an
        ISO string to a parameter that wanted an integer.
        """
        return {
            "name": param.name,
            "location": param.location,
            "required": param.required,
            "type": param.type,
            "format": param.format,
            "enum": param.enum,
            "default": param.default,
            "example": param.example,
            "style": param.style,
            "explode": param.explode,
            "description": param.description,
            "pointer": param.pointer,
            "temporal": self._temporal(endpoint, param),
            "configured": self._configured_value(api, endpoint, param.name),
        }

    def _temporal(self, endpoint: EndpointDefinition, param: Any) -> dict[str, Any]:
        """Whether to offer a date editor, and on whose authority."""
        if param.format == "date-time":
            return {
                "is_temporal": True,
                "kind": "date-time",
                "basis": "spec",
                "note": "the specification declares format: date-time",
            }
        if param.format == "date":
            return {
                "is_temporal": True,
                "kind": "date",
                "basis": "spec",
                "note": "the specification declares format: date",
            }

        declared = endpoint.declared.date_params
        names = declared.value if isinstance(declared.value, list) else []
        if param.name in names:
            return {
                "is_temporal": True,
                "kind": "date",
                "basis": declared.basis,
                "note": declared.note,
            }
        return {
            "is_temporal": False,
            "kind": None,
            "basis": "absent",
            "note": "nothing declares this parameter temporal",
        }

    def _configured_value(
        self, api: BenchApi, endpoint: EndpointDefinition, name: str
    ) -> dict[str, Any] | None:
        """The value the planner would use, and where it comes from.

        Mirrors the planner's precedence rather than re-implementing a
        different one: endpoint file beats bench.yaml beats the specification's
        own default. The caller's own input sits above all of these and is
        supplied per request, so it does not appear here.
        """
        if name in endpoint.runtime.parameters:
            return {"value": endpoint.runtime.parameters[name], "source": "endpoint"}
        if name in api.config.default_parameters:
            return {"value": api.config.default_parameters[name], "source": "bench.yaml"}
        param = endpoint.parameter(name)
        if param is not None and not is_unknown(param.default):
            return {"value": param.default, "source": "spec_default"}
        return None

    def _body(self, endpoint: EndpointDefinition) -> dict[str, Any]:
        if is_unknown(endpoint.body) or isinstance(endpoint.body, str):
            return {"declared": False, "note": "the specification declares no request body"}
        return {
            "declared": True,
            "required": endpoint.body.required,
            "media_types": list(endpoint.body.media_types),
            "schema_pointer": endpoint.body.schema_pointer,
            "example": endpoint.body.example,
        }

    @staticmethod
    def _interpreted(value: Any) -> dict[str, Any]:
        """An ``Interpreted`` flattened for JSON, with ``unknown`` preserved."""
        return {
            "known": value.known,
            "value": value.value if value.known else "unknown",
            "basis": value.basis,
            "note": value.note,
            "pointer": value.pointer,
        }

    def endpoint_source(self, api_id: str, endpoint_id: str) -> str:
        """The definition file as written on disk."""
        _, endpoint = self.endpoint(api_id, endpoint_id)
        path = (
            self.root / "corpus" / api_id / "endpoints" / f"{endpoint.id}.yaml"
        )
        if path.exists():
            return path.read_text("utf-8")
        return dump_endpoint(endpoint)

    # -- experiments -------------------------------------------------------

    def experiments_for(
        self,
        api_id: str,
        endpoint_id: str,
        experiment_config: dict[str, dict[str, Any]] | None = None,
    ) -> list[dict[str, Any]]:
        """Which experiments apply to this endpoint, and why or why not."""
        api, endpoint = self.endpoint(api_id, endpoint_id)
        auth = api.spec.auth.to_config()
        supplied = experiment_config or {}

        out = []
        for experiment in EXPERIMENTS.values():
            settings: dict[str, Any] = {}
            settings.update(api.config.experiments.get(experiment.id) or {})
            settings.update(endpoint.runtime.experiments.get(experiment.id) or {})
            settings.update(supplied.get(experiment.id) or {})

            applicable, reason = experiment.applicable(endpoint, settings)
            out.append(
                {
                    "id": experiment.id,
                    "title": experiment.title,
                    "hypothesis": experiment.hypothesis,
                    "requires_runtime": experiment.requires_runtime,
                    "applicable": applicable,
                    "reason": reason or "applies to this endpoint",
                    "settings": settings,
                    "settings_schema": EXPERIMENT_SETTINGS.get(experiment.id, []),
                    "estimated_requests": EXPERIMENT_REQUEST_COST.get(experiment.id, 1),
                    "needs_credential": (
                        api.spec.auth.required and not auth.available()
                    ),
                }
            )
        return out

    # -- actions -----------------------------------------------------------

    def preview(self, api_id: str, endpoint_id: str, request: RunRequest) -> dict[str, Any]:
        """The request that would be sent. Sends nothing.

        Uses ``lab.bench.plan`` directly rather than going through the runner,
        because a preview must not create a run directory: a dry run the
        engineer fired ten times while adjusting a parameter would leave ten
        empty runs in the evidence tree and make the history useless.
        """
        api, endpoint = self.endpoint(api_id, endpoint_id)
        request.reject_refused_headers()

        plan = build_plan(
            endpoint=endpoint,
            spec=api.spec,
            config=api.config,
            auth=api.spec.auth.to_config(),
            overrides=request.parameters,
            start=request.start,
            end=request.end,
            accept=request.accept,
            extra_headers=request.headers,
        )
        return _plan_json(plan, api)

    def execute(self, api_id: str, endpoint_id: str, request: RunRequest) -> dict[str, Any]:
        """Run the selected experiments. The only path to a real request."""
        api, endpoint = self.endpoint(api_id, endpoint_id)
        request.reject_refused_headers()

        unknown = [e for e in request.experiments if e not in EXPERIMENTS]
        if unknown:
            raise WorkbenchError(
                f"unknown experiment(s) {unknown}; known: {', '.join(EXPERIMENTS)}"
            )

        try:
            outcome = run_endpoints(
                api=api,
                endpoints=[endpoint],
                experiment_ids=request.experiments or ["basic", "shape"],
                overrides=request.parameters,
                start=request.start,
                end=request.end,
                accept=request.accept,
                extra_headers=request.headers,
                experiment_config=request.experiment_config,
                allow_evaluation_corpus=request.allow_evaluation,
            )
        except EvaluationCorpusGuard as exc:
            raise WorkbenchError(str(exc)) from exc

        return self.run_detail(api_id, outcome.run_dir.name, outcome=outcome)

    # -- evidence ----------------------------------------------------------

    def runs(
        self, api_id: str, *, endpoint_id: str | None = None, limit: int = 50
    ) -> list[dict[str, Any]]:
        """Run history, newest first, optionally for one endpoint."""
        out: list[dict[str, Any]] = []
        for run_dir in reversed(evidence_mod.run_dirs(self.root, api_id)):
            observations = evidence_mod.read_observations(run_dir)
            if endpoint_id is not None:
                observations = [
                    o for o in observations if o.get("endpoint_id") == endpoint_id
                ]
                if not observations:
                    continue
            manifest = evidence_mod.read_manifest(run_dir)
            statuses = [
                f.get("status")
                for o in observations
                if isinstance(f := o.get("findings"), dict) and f.get("status")
            ]
            out.append(
                {
                    "run_id": run_dir.name,
                    "started_at": manifest.get("started_at"),
                    "endpoints": sorted({o.get("endpoint_id") for o in observations}),
                    "experiments": [o.get("experiment") for o in observations],
                    "statuses": sorted({str(s) for s in statuses}),
                    "observation_count": len(observations),
                    "request_count": manifest.get("request_count", 0),
                    "dry_run": (manifest.get("bench") or {}).get("dry_run", False),
                    "outcomes": {
                        status: len([o for o in observations if o.get("status") == status])
                        for status in sorted({o.get("status") for o in observations})
                    },
                }
            )
            if len(out) >= limit:
                break
        return out

    def run_detail(
        self, api_id: str, run_id: str, *, outcome: RunOutcome | None = None
    ) -> dict[str, Any]:
        """One run: its manifest, observations and interactions, as stored."""
        run_dir = self.root / evidence_mod.EVIDENCE_DIRNAME / api_id / run_id
        if not run_dir.exists():
            raise WorkbenchError(f"no run {run_id!r} for {api_id}")

        interactions = evidence_mod.read_interactions(run_dir)
        return {
            "api_id": api_id,
            "run_id": run_id,
            "manifest": evidence_mod.read_manifest(run_dir),
            "observations": evidence_mod.read_observations(run_dir),
            "interactions": [_interaction_json(i) for i in interactions],
            "requests_spent": outcome.requests_spent if outcome else len(interactions),
            "request_budget": outcome.request_budget if outcome else None,
            "aborted": outcome.aborted if outcome else False,
            "evidence_path": str(run_dir.relative_to(self.root)),
        }

    def overview(self, api_id: str) -> dict[str, Any]:
        """Counts and links, not conclusions.

        Everything here is either a count of things that happened or a value
        read from an endpoint definition with its basis attached. Nothing is
        summarised into a claim about the API: "pagination: unknown, no runtime
        evidence" is the honest cell, and inventing "pagination: none" for the
        sake of a tidier dashboard is exactly the failure §27 names.
        """
        api = self.api(api_id)
        run_dirs = evidence_mod.run_dirs(self.root, api_id)

        investigated: set[str] = set()
        shapes: dict[str, int] = {}
        statuses: dict[str, int] = {}
        experiments_run: dict[str, int] = {}
        outcomes: dict[str, int] = {}
        blocked_reasons: dict[str, int] = {}
        request_count = 0

        for run_dir in run_dirs:
            request_count += len(evidence_mod.read_interactions(run_dir))
            for observation in evidence_mod.read_observations(run_dir):
                endpoint_id = observation.get("endpoint_id")
                if endpoint_id:
                    investigated.add(endpoint_id)
                name = observation.get("experiment", "?")
                experiments_run[name] = experiments_run.get(name, 0) + 1
                status = observation.get("status", "?")
                outcomes[status] = outcomes.get(status, 0) + 1
                if reason := observation.get("blocked_reason"):
                    blocked_reasons[reason] = blocked_reasons.get(reason, 0) + 1

                findings = observation.get("findings") or {}
                if (http := findings.get("status")) is not None:
                    statuses[str(http)] = statuses.get(str(http), 0) + 1
                structure = findings.get("structure") or {}
                for candidate in structure.get("record_candidates") or []:
                    kind = candidate.get("kind")
                    if kind:
                        shapes[kind] = shapes.get(kind, 0) + 1
                        break  # top candidate only

        auth = api.spec.auth.to_config()
        return {
            "api_id": api_id,
            "endpoint_count": len(api.endpoints),
            "investigated_count": len(investigated),
            "run_count": len(run_dirs),
            "request_count": request_count,
            "last_run": run_dirs[-1].name if run_dirs else None,
            "observed_shapes": dict(sorted(shapes.items(), key=lambda kv: -kv[1])),
            "observed_statuses": dict(sorted(statuses.items())),
            "experiments_run": dict(sorted(experiments_run.items())),
            "observation_outcomes": dict(sorted(outcomes.items())),
            "blocked_reasons": dict(sorted(blocked_reasons.items())),
            "credential": {
                "env_var": api.spec.auth.env_var,
                "present": auth.available(),
                "note": credential_note(api.spec, auth),
            },
            # Declared behaviour, counted across endpoints, with the basis kept.
            # A count of what documents claim -- not a conclusion about the API.
            "declared_summary": self._declared_summary(api),
        }

    def _declared_summary(self, api: BenchApi) -> dict[str, Any]:
        summary: dict[str, dict[str, int]] = {}
        for field in Declared.model_fields:
            counts: dict[str, int] = {}
            for endpoint in api.endpoints:
                value = getattr(endpoint.declared, field)
                key = "unknown" if not value.known else f"{value.basis}"
                counts[key] = counts.get(key, 0) + 1
            summary[field] = dict(sorted(counts.items()))
        return summary


# ---------------------------------------------------------------------------
# The request the UI sends
# ---------------------------------------------------------------------------


@dataclass
class RunRequest:
    """What the engineer filled in. Validated before it reaches the bench."""

    parameters: dict[str, Any]
    headers: dict[str, str]
    accept: str | None = None
    start: str | None = None
    end: str | None = None
    experiments: list[str] | None = None
    experiment_config: dict[str, dict[str, Any]] | None = None
    allow_evaluation: bool = False

    def __post_init__(self) -> None:
        self.parameters = {
            k: v for k, v in (self.parameters or {}).items() if k and v != ""
        }
        self.headers = {k: v for k, v in (self.headers or {}).items() if k and v != ""}
        self.experiments = list(self.experiments or [])
        self.experiment_config = {
            k: {kk: vv for kk, vv in (v or {}).items() if vv not in (None, "")}
            for k, v in (self.experiment_config or {}).items()
        }

    def reject_refused_headers(self) -> None:
        for name in self.headers:
            if (reason := refused_header_reason(name)) is not None:
                raise WorkbenchError(reason)


# ---------------------------------------------------------------------------
# Serialisation helpers
# ---------------------------------------------------------------------------


def _plan_json(plan: Any, api: BenchApi) -> dict[str, Any]:
    """A plan, with the URL as it would be sent and secrets never in it.

    Credentials are applied at the transport, not here, so a planned URL cannot
    contain one. The preview says *whether* a credential will be attached and
    which environment variable it comes from, which is what an engineer needs
    to interpret a 401 without ever seeing the value.
    """
    auth = api.spec.auth.to_config()
    query = "&".join(f"{k}={v}" for k, v in sorted(plan.query.items()))
    return {
        "executable": plan.executable,
        "method": plan.method,
        "url": plan.url,
        "full_url": f"{plan.url}?{query}" if query else plan.url,
        "query": {k: str(v) for k, v in sorted(plan.query.items())},
        "headers": dict(sorted(plan.headers.items())),
        "body": plan.body,
        "provenance": dict(sorted(plan.provenance.items())),
        "blocked": str(plan.blocked) if plan.blocked else None,
        "detail": plan.detail,
        "credential": {
            "will_attach": api.spec.auth.mode != "none" and auth.available(),
            "mode": str(api.spec.auth.mode),
            "env_var": api.spec.auth.env_var,
            "note": credential_note(api.spec, auth),
        },
    }


def _interaction_json(raw: dict[str, Any]) -> dict[str, Any]:
    """A recorded interaction, trimmed for display.

    Read straight from ``interactions.jsonl``, which the recorder already wrote
    through the redactor. Nothing here re-derives or re-formats a header or a
    URL, so there is no second place for a secret to slip through.
    """
    response = raw.get("response") or {}
    body = response.get("json_body")
    preview: str | None = None
    if body is not None:
        text = json.dumps(body, indent=2, ensure_ascii=False, default=str)
        preview = text if len(text) <= 200_000 else text[:200_000] + "\n… truncated"
    return {
        "id": raw.get("id"),
        "sequence": raw.get("sequence"),
        "experiment_id": raw.get("experiment_id"),
        "started_at": raw.get("started_at"),
        "transport_error": raw.get("transport_error"),
        "request": {
            "method": (raw.get("request") or {}).get("method"),
            "url": (raw.get("request") or {}).get("url"),
            "headers": (raw.get("request") or {}).get("headers") or {},
            "auth_present": (raw.get("request") or {}).get("auth_present"),
            "auth_scheme": (raw.get("request") or {}).get("auth_scheme"),
        },
        "response": (
            {
                "status": response.get("status"),
                "elapsed_ms": response.get("elapsed_ms"),
                "byte_length": response.get("byte_length"),
                "content_type": response.get("content_type"),
                "headers": response.get("headers") or {},
                "body_sha256": response.get("body_sha256"),
                "parse_error": response.get("parse_error"),
                "text_preview": response.get("text_preview"),
                "truncated": response.get("truncated"),
                "json_text": preview,
            }
            if raw.get("response")
            else None
        ),
    }


# ---------------------------------------------------------------------------
# What each experiment lets an engineer configure
# ---------------------------------------------------------------------------

#: Declarative, so the UI renders a form without knowing what any experiment
#: does. An experiment with no entry simply gets no settings form; adding one
#: later is a line here, not a change to the UI.
EXPERIMENT_SETTINGS: dict[str, list[dict[str, Any]]] = {
    "pagination": [
        {
            "name": "page",
            "label": "page-number parameter",
            "help": "Name of the parameter that selects a page. Leave blank to use the "
            "specification's nomination.",
        },
        {
            "name": "size",
            "label": "page-size parameter",
            "help": "Name of the parameter that sets how many records come back.",
        },
        {
            "name": "offset",
            "label": "offset parameter",
            "help": "Name of the parameter that skips records, if paging is offset-based.",
        },
        {
            "name": "cursor",
            "label": "cursor parameter",
            "help": "Name of the cursor parameter. A cursor's second page needs a token "
            "from the first response, which no specification states the location of.",
        },
    ],
}

#: Roughly how many requests each experiment spends, for the budget warning the
#: UI shows before an engineer commits to a run. Approximate on purpose: the
#: real cap is the budget in api.yaml, enforced in lab/runtime.
EXPERIMENT_REQUEST_COST: dict[str, int] = {
    "basic": 1,
    "auth": 3,
    "shape": 0,
    "schema": 0,
    "errors": 1,
    "pagination": 2,
    "filter": 1,
    "window": 2,
    "ordering": 2,
    "incremental": 0,
}
