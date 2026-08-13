"""Corpus registry: loading and validating ``corpus/<api-id>/api.yaml``.

The registry draws a line that matters for the research: configuration carries
*how to call* an API, never *what we conclude* about it.

So ``api.yaml`` may say which URL to hit, which parameter sets the page size,
and which query parameter looks like a time filter -- those are inputs an
operator supplies, the same way a person setting up an integration would. It
may not say that pagination is cursor-based, that ``updated_at`` is the
watermark, or that the filter boundary is exclusive. Those are conclusions, and
conclusions only enter the store as claims with evidence.

Coverage axes are declared per API so ``lab coverage`` can report which
behavioural cells the corpus still has empty. Mission section 2: behavioural
diversity is the selection criterion, not vendor count.
"""

from __future__ import annotations

from enum import StrEnum
from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel, ConfigDict, Field, field_validator

from lab.core.artifacts import ArtifactKind
from lab.core.context import Environment, ValidityContext
from lab.runtime.auth import AuthConfig, AuthMode
from lab.runtime.budget import READ_ONLY_METHODS, RequestBudget


class Tier(StrEnum):
    """Mission section 3."""

    A = "A"  # public, low friction
    B = "B"  # public, credentials required
    C = "C"  # customer / consulting
    SIMULATED = "simulated"  # our own controllable provider


class CorpusRole(StrEnum):
    """Mission section 16.

    ``lab`` refuses to run development-time experiments against the evaluation
    corpus without an explicit flag, so the evaluation set cannot silently
    become part of the development set.
    """

    DEVELOPMENT = "development"
    EVALUATION = "evaluation"
    REGRESSION = "regression"
    CUSTOMER = "customer"


class SourceSpec(BaseModel):
    model_config = ConfigDict(frozen=True)

    kind: ArtifactKind
    uri: str
    #: Local file instead of a URL, for hand-authored statements.
    local: bool = False
    media_type: str | None = None


class MutationHook(BaseModel):
    """How to modify a record, for the one experiment that requires it.

    X-02 sub-claim 3 -- does the candidate field actually advance when a record
    changes? -- cannot be answered by reading. Mission section 10 forbids
    mutating a third-party production API, so this is only ever configured for
    sandbox or simulated environments, and ``_check_write_permission`` refuses
    to load a corpus file that says otherwise.
    """

    model_config = ConfigDict(frozen=True)

    method: str = "POST"
    #: ``{id}`` is replaced with the record's identifier value.
    url_template: str
    #: Key within the record holding the identifier to substitute.
    id_field: str = "id"


class CollectionSpec(BaseModel):
    """One collection endpoint the experiments will study.

    Every field here is an *input*: what to call and how to vary the call.
    Nothing here records a conclusion.
    """

    model_config = ConfigDict(frozen=True)

    id: str
    method: str = "GET"
    #: Templated path, matching how the spec names it, so OpenAPI-derived and
    #: runtime-derived claims land on the same subject.
    path: str
    #: The concrete URL to call, with template variables filled in.
    url: str
    #: Parameters sent on every request to this collection, e.g. a fixed sort
    #: order. Recorded in the run manifest so results stay reproducible.
    baseline_params: dict[str, Any] = Field(default_factory=dict)
    #: Name of the parameter controlling page size, when the operator knows it.
    page_size_param: str | None = None
    #: Small on purpose: experiments need several pages, not much data.
    page_size: int = 5
    #: Page size to request when probing for a clamp or an error.
    oversized_page_size: int = 1000
    #: Candidate modification-time filter parameter to probe.
    time_filter_param: str | None = None
    #: Records to sample when testing a watermark. Larger than ``page_size``
    #: on purpose: the filter test needs a *spread* of timestamps, and a page
    #: whose records all share one instant cannot demonstrate exclusion. Still
    #: a single request.
    watermark_sample_size: int = 25
    #: Maximum pages any experiment may walk for this collection.
    max_pages: int = 4
    #: Only permitted for sandbox and simulated environments.
    mutation_hook: MutationHook | None = None

    @field_validator("method")
    @classmethod
    def _upper(cls, v: str) -> str:
        return v.upper()


class BudgetSpec(BaseModel):
    model_config = ConfigDict(frozen=True)

    max_requests: int = 40
    min_interval_seconds: float = 1.0
    max_retry_after_seconds: float = 30.0
    max_retries: int = 2


class AuthSpec(BaseModel):
    model_config = ConfigDict(frozen=True)

    mode: AuthMode = AuthMode.NONE
    env_var: str | None = None
    header_name: str = "Authorization"
    query_param: str = "api_key"
    scheme: str = "Bearer"
    #: When false, the API is usable without credentials and the laboratory
    #: proceeds unauthenticated rather than failing. GitHub unauthenticated is
    #: the motivating case: 60 requests/hour, but entirely workable.
    required: bool = True

    def to_config(self) -> AuthConfig:
        return AuthConfig(
            mode=self.mode,
            env_var=self.env_var,
            header_name=self.header_name,
            query_param=self.query_param,
            scheme=self.scheme,
        )


class ApiSpec(BaseModel):
    """One API's complete corpus definition."""

    model_config = ConfigDict(frozen=True)

    id: str
    provider: str
    name: str
    tier: Tier
    role: CorpusRole = CorpusRole.DEVELOPMENT
    environment: Environment = Environment.PRODUCTION
    api_version: str | None = None
    base_url: str
    documentation_url: str | None = None
    allowed_hosts: tuple[str, ...]
    #: Non-read-only methods this API permits. Only ever non-empty for sandbox
    #: and simulated environments; enforced in ``_check_write_permission``.
    write_methods: tuple[str, ...] = ()
    auth: AuthSpec = Field(default_factory=AuthSpec)
    budget: BudgetSpec = Field(default_factory=BudgetSpec)
    sources: tuple[SourceSpec, ...] = ()
    collections: tuple[CollectionSpec, ...] = ()
    #: Restrict OpenAPI extraction to the operations under study.
    study_paths: tuple[str, ...] = ()
    #: Behavioural cells this API is expected to fill, for ``lab coverage``.
    coverage: dict[str, str] = Field(default_factory=dict)
    notes: str | None = None

    def validity_context(self) -> ValidityContext:
        return ValidityContext(
            api_id=self.id,
            api_version=self.api_version,
            environment=self.environment,
        )

    def allowed_methods(self) -> frozenset[str]:
        return READ_ONLY_METHODS | {m.upper() for m in self.write_methods}

    def to_budget(self) -> RequestBudget:
        return RequestBudget(
            max_requests=self.budget.max_requests,
            allowed_hosts=frozenset(self.allowed_hosts),
            allowed_methods=self.allowed_methods(),
            min_interval_seconds=self.budget.min_interval_seconds,
            max_retry_after_seconds=self.budget.max_retry_after_seconds,
            max_retries=self.budget.max_retries,
        )

    def collection(self, collection_id: str) -> CollectionSpec:
        for spec in self.collections:
            if spec.id == collection_id:
                return spec
        raise KeyError(f"{self.id} has no collection {collection_id!r}")


class CorpusError(ValueError):
    pass


def _check_write_permission(spec: ApiSpec) -> None:
    """Mission section 10: no destructive operations against real providers.

    Write methods are refused outright for production environments. This is the
    single most important safety rule in the laboratory, so it is checked at
    load time -- an unsafe corpus file cannot be loaded, let alone executed.
    """
    safe = spec.environment in (Environment.SANDBOX, Environment.SIMULATED)
    if spec.write_methods and not safe:
        raise CorpusError(
            f"{spec.id}: write_methods {list(spec.write_methods)} declared for a "
            f"'{spec.environment}' environment. Non-read-only methods are permitted only "
            f"against sandbox or simulated environments."
        )
    for collection in spec.collections:
        if collection.mutation_hook is None:
            continue
        if not safe:
            raise CorpusError(
                f"{spec.id}/{collection.id}: a mutation_hook is declared for a "
                f"'{spec.environment}' environment. Modifying records is permitted only "
                f"against sandbox or simulated environments."
            )
        if collection.mutation_hook.method.upper() not in spec.allowed_methods():
            raise CorpusError(
                f"{spec.id}/{collection.id}: mutation_hook uses "
                f"{collection.mutation_hook.method.upper()}, which is not in write_methods "
                f"{list(spec.write_methods)}"
            )


def _check_hosts(spec: ApiSpec) -> None:
    from urllib.parse import urlsplit

    hosts = set(spec.allowed_hosts)
    targets = [("base_url", spec.base_url)] + [
        (f"collection {c.id}", c.url) for c in spec.collections
    ]
    for label, url in targets:
        host = urlsplit(url).hostname
        if host and host not in hosts:
            raise CorpusError(
                f"{spec.id}: {label} points at host {host!r}, which is not in "
                f"allowed_hosts {sorted(hosts)}. Requests would fail closed at runtime; "
                f"fix the allowlist deliberately rather than discovering this mid-run."
            )


def load_api(path: Path) -> ApiSpec:
    raw = yaml.safe_load(path.read_text("utf-8"))
    if not isinstance(raw, dict):
        raise CorpusError(f"{path}: did not parse to a mapping")
    try:
        spec = ApiSpec.model_validate(raw)
    except Exception as exc:
        raise CorpusError(f"{path}: {exc}") from exc
    _check_write_permission(spec)
    _check_hosts(spec)
    return spec


def load_corpus(root: Path) -> dict[str, ApiSpec]:
    """Load every ``corpus/*/api.yaml`` under ``root``."""
    base = root / "corpus"
    out: dict[str, ApiSpec] = {}
    if not base.exists():
        return out
    for api_dir in sorted(base.iterdir()):
        config = api_dir / "api.yaml"
        if not config.exists():
            continue
        spec = load_api(config)
        if spec.id != api_dir.name:
            raise CorpusError(
                f"{config}: id {spec.id!r} does not match directory name {api_dir.name!r}"
            )
        out[spec.id] = spec
    return out


#: The behavioural axes the corpus is selected to span. Mission section 2.
COVERAGE_AXES: dict[str, tuple[str, ...]] = {
    "auth": ("none", "api_key", "bearer", "oauth2", "scopes"),
    "pagination": (
        "none",
        "page_number",
        "offset",
        "cursor",
        "continuation_token",
        "next_url",
        "link_header",
    ),
    "incremental": (
        "timestamp_filter",
        "id_based",
        "change_feed",
        "none_available",
    ),
    "deletion": (
        "hard_unobservable",
        "soft_delete_flag",
        "tombstone",
        "deletion_feed",
        "not_observable",
    ),
    "rate_limit": ("headers", "retry_after", "none_signalled"),
    "spec": ("strong_openapi", "weak_openapi", "no_openapi", "postman_only"),
    "errors": ("structured", "unstructured", "http_only"),
}


def coverage_report(corpus: dict[str, ApiSpec]) -> dict[str, dict[str, list[str]]]:
    """Which APIs fill which behavioural cell, and which cells are empty."""
    report: dict[str, dict[str, list[str]]] = {}
    for axis, cells in COVERAGE_AXES.items():
        report[axis] = {cell: [] for cell in cells}
        for spec in corpus.values():
            declared = spec.coverage.get(axis)
            if declared is None:
                continue
            for cell in str(declared).split(","):
                cell = cell.strip()
                if cell in report[axis]:
                    report[axis][cell].append(spec.id)
                elif cell:
                    report[axis].setdefault(cell, []).append(spec.id)
    return report
