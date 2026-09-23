"""The read model, and the two actions that are not reads.

Everything here either *reads* something Forge API already stores, or
delegates to ``lab.bench.runner.run_endpoints``. There is deliberately no third
category. In particular there is no HTTP client, no second planner, and no
second evidence format.

Two rules shape the shapes returned.

**Interpretation travels with the value.** Anywhere Forge API shows a fact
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
import secrets
from collections.abc import Sequence
from contextlib import suppress
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import yaml

from lab.access import registry as access_mod
from lab.access.model import ROLES, User
from lab.access.registry import AccessError
from lab.apis import materialise as materialise_mod
from lab.apis import registry as apis_mod
from lab.bench import evidence as evidence_mod
from lab.bench import registry as bench_mod
from lab.bench import sanity as sanity_mod
from lab.bench.constraints import applicable_constraints
from lab.bench.constraints import check as check_constraints
from lab.bench.diagnosis import explain
from lab.bench.evidence import RunOrigin
from lab.bench.experiments import EXPERIMENTS
from lab.bench.model import (
    UNKNOWN,
    Declared,
    EndpointDefinition,
    EndpointRuntime,
    Interpreted,
    Operation,
    SourceRef,
    is_unknown,
)
from lab.bench.model import slugify as bench_slugify
from lab.bench.plan import credential_view
from lab.bench.plan import plan as build_plan
from lab.bench.propose import ValueSource, propose
from lab.bench.registry import BenchApi, BenchError, load_bench_api
from lab.bench.runner import EvaluationCorpusGuard, RunOutcome, run_endpoints
from lab.bench.security import AuthCandidate, Match, best_match
from lab.bench.serialize import dump_endpoint
from lab.bench.shape import api_shape
from lab.bench.state import api_surface, endpoint_state, read_history
from lab.connections import CONNECTION_TYPES, Connection, ConnectionError_
from lab.connections import load as load_mod
from lab.connections import probe as connection_probe
from lab.connections import registry as connections_mod
from lab.connections.model import (
    DESTINATION,
    DIRECTIONS,
    SNOWFLAKE,
    SNOWFLAKE_KEYS,
    SNOWFLAKE_QUERY_REQUIRED,
    SNOWFLAKE_REQUIRED,
    SOURCE,
)
from lab.connections.scheme import Scheme
from lab.core.paths import records_at
from lab.core.redaction import (
    CREDENTIAL_HEADER_NAMES,
    REDACTED,
    credential_header_reason,
)
from lab.core.store import KnowledgeStore
from lab.datasets import Dataset, DatasetError, normalised_sql
from lab.datasets import registry as datasets_mod
from lab.datasets.preview import PREVIEW_LIMIT
from lab.datasets.preview import preview as run_preview
from lab.db.records import Records, current_workspace, ensure_local_workspace
from lab.discover import (
    MAX_SPEC_BYTES,
    ApiConfig,
    DiscoveryError,
    analyse,
    api_slug,
    create_api,
    create_api_manually,
    enumerate_operations,
    fetch_spec,
    free_api_id,
    parse_spec,
    sniff_media_type,
)

# Aliased: `lab.bench.propose.propose` offers a value for one parameter, this
# one proposes a whole API's configuration. Two very different things that a
# bare `propose` in this module would make look like one.
from lab.discover import propose as propose_api_config
from lab.library import registry as library_mod
from lab.library.model import PERSONAL, PUBLISHED, REJECTED, SUBMITTED, LibraryEntry
from lab.library.registry import LibraryError
from lab.projects import registry as projects_mod
from lab.projects import tasks as tasks_mod
from lab.projects.model import PROJECT_STATUSES, DateWindow, Membership, Project, Sync
from lab.projects.registry import ProjectError
from lab.runtime.auth import AuthConfig, AuthMode
from lab.runtime.secrets import SecretStatus

# The workspace's *declared* credential references, and what a store holds.
# Both are made of names: this module can read an inventory and browse a vault,
# and still has no route to a value -- which `tests/test_secrets.py` asserts
# structurally rather than trusting.
from lab.secrets import catalog as secret_catalog_mod
from lab.secrets import held as held_mod
from lab.secrets import registry as declared_mod
from lab.secrets.model import DeclaredSecret
from lab.secrets.registry import SecretRegistryError
from lab.store import build as store_build
from lab.store import bundled as store_bundled
from lab.store import prepare as store_prepare
from lab.store import registry as store_mod
from lab.store import search as store_search
from lab.store.registry import StoreError
from lab.store.search import SearchError
from lab.warehouse import catalog as warehouse_catalog

#: What a listing is, as the shelf sorts it (Proposal 0012 §2). Computed on the
#: row from the corpus, the document rows and the owner's decision; never
#: stored, so it cannot disagree with what it is computed from.
STATE_READY = "ready"
STATE_DOCUMENTED = "documented"
STATE_DESCRIBED = "described"
STATE_DECLINED = "declined"

#: Header names Forge API refuses to accept from the browser.
#:
#: Not a hardening measure against a hostile user -- they own the machine. It
#: exists because a credential typed into a text box is a credential the
#: redactor was never told about, so it would be recorded verbatim into the
#: evidence tree and committed. Credentials reach a request one way: a reference
#: in ``api.yaml``, registered with the redactor before the first byte is sent.
#:
#: The set itself lives in ``lab.core.redaction`` beside the capture allowlists,
#: because ``lab.projects`` applies the same policy to a saved request written
#: by hand and two copies of a safety rule is one too many.
REFUSED_HEADERS: frozenset[str] = CREDENTIAL_HEADER_NAMES


class WorkbenchError(RuntimeError):
    """A request Forge API refuses or cannot satisfy."""


def refused_header_reason(name: str) -> str | None:
    """Why this header cannot be set from the UI, or ``None`` if it can."""
    return credential_header_reason(name)


# ---------------------------------------------------------------------------
# Loading
# ---------------------------------------------------------------------------


#: What the API settings form may change, and nothing else.
#:
#: Everything an *importer* wrote is absent: ``sources``, ``collections``,
#: ``study_paths``, ``coverage``. Those record what was acquired and what the
#: research expects, and a person editing a base URL must not be able to
#: silently rewrite the provenance of a document somebody fetched. ``auth`` and
#: ``budget`` are edited too, as nested blocks — see ``update_api_config``.
EDITABLE_API_KEYS: frozenset[str] = frozenset({
    "name", "provider", "base_url", "documentation_url", "allowed_hosts",
    "tier", "notes",
})

#: How long an unfinished "New API" draft is kept. It holds a fetched
#: specification and its analysis while a person reviews the proposal, and it is
#: discarded on create, on cancel, or when this expires.
DRAFT_TTL_SECONDS = 30 * 60


@dataclass(frozen=True)
class SpecDraft:
    """A fetched specification, awaiting confirmation. Never written to disk.

    In memory on purpose. It is a step in a wizard, not a record of anything:
    persisting it would invent a staging area whose lifecycle nobody asked for,
    and whose contents would be an unvalidated specification sitting in a
    repository that treats everything on disk as a fact.

    It holds the bytes so that the document reviewed and the document imported
    are the same retrieval, not two.
    """

    id: str
    #: The URL it was fetched from, or ``None`` when it was uploaded. Nothing
    #: about the uploader's own filesystem is held here or anywhere else.
    uri: str | None
    data: bytes
    media_type: str
    analysis: Any
    proposal: Any
    created_at: datetime
    #: Every operation the document declares, as ``{id, method, path, summary}``.
    #: Enumerated at analysis time so the review step can offer a choice, and
    #: carried on the draft so the list reviewed and the list imported come from
    #: one reading of one document.
    operations: tuple[dict[str, Any], ...] = ()


@dataclass(frozen=True)
class SelectedCredential:
    """What a request chose to authenticate with: an api connection.

    ``kind`` stays, because the plan view, the authentication view and the run
    manifest read a kind, an id, a name and a scheme rather than a connection,
    and a target's own credential is another kind they read the same way.
    """

    kind: str
    id: str
    name: str
    scheme: Scheme

    @property
    def type(self) -> str:
        return self.scheme.type

    def to_candidate(self) -> Any:
        return self.scheme.to_candidate()


@dataclass(frozen=True)
class Workbench:
    """One repository root, viewed as a workbench."""

    root: Path

    def __post_init__(self) -> None:
        # A typed password is read through this workbench's rows (Proposal
        # 0018 §3.4). Pointed here, at construction, so `held:` resolves
        # wherever any reference does -- the probe, a preview, a status pill --
        # with no second path for a value to take.
        held_mod.install(self._records)

    #: Unfinished "New API" drafts, keyed by id. Bounded by TTL, and scoped to
    #: this workbench rather than module-global so two applications in one
    #: process -- which is what the tests are -- cannot see each other's.
    drafts: dict[str, SpecDraft] = field(default_factory=dict)
    #: The database the Store lives in, opened on first use and kept: the
    #: library screens ask it on every keystroke of a search, and an engine per
    #: question would be a connection pool per question. A dict because this
    #: dataclass is frozen and `drafts` set the precedent -- the object is fixed,
    #: what it holds is not.
    _db: dict[str, Any] = field(default_factory=dict, repr=False, compare=False)

    # -- corpus ------------------------------------------------------------

    def api_ids(self) -> list[str]:
        """Every API this workspace can open: the corpus, plus its own.

        Two sources and one namespace, which is safe because they are
        exclusive -- an API is a corpus entry or a workspace row, never both
        (Proposal 0013 step 4), and ``apis_mod.create_api`` refuses a key the
        corpus already owns.
        """
        base = self.root / "corpus"
        found = {
            p.name
            for p in (base.iterdir() if base.exists() else ())
            if p.is_dir() and (p / "api.yaml").exists()
        }
        return sorted(found | set(apis_mod.api_keys(self._records())))

    def api(self, api_id: str) -> BenchApi:
        """One API, however it is stored. The runner sees a directory either way.

        A corpus entry is read where it sits. A workspace API is written out
        as a directory first (Proposal 0010 §3) and read from there, so the
        planner, the budget, the recorder and every experiment keep the single
        way of reading an API they have always had.
        """
        root = self.root
        if not (self.root / "corpus" / api_id / "api.yaml").exists():
            root = materialise_mod.materialised(
                self._records(), api_id, sources_from=self.root
            ) or self.root
        try:
            api = load_bench_api(root, api_id)
        except BenchError as exc:
            raise WorkbenchError(str(exc)) from exc
        if root is self.root or root == self.root:
            return api
        # Evidence belongs to the workspace, not to the directory the
        # definition was written into: `api.root` is what the recorder uses as
        # its base, and a run whose record landed in a temporary directory
        # would be a run nobody could read afterwards.
        return replace(api, root=self.root)


    # -- where an API's files are, whichever kind it is --------------------


    def _stage_api(self, build, *, user: Any = None):
        """Create an API in a scratch workspace, then keep it as rows.

        Proposal 0013 step 4. ``build`` is one of ``lab.discover.create``'s
        two entry points, which write a corpus directory and validate it by
        loading it -- and that validation is the reason this stages rather
        than writes rows directly. **The corpus loader is still the validator:**
        an API created here passes exactly the checks a hand-written entry
        does, because it is written as one first.

        What is kept from the scratch workspace is the definition, as rows,
        and the acquisition artefacts, which are moved into this workspace
        where every other one lives. The scratch directory then goes, so
        nothing about a customer's API is left beside the research corpus.
        """
        import shutil  # noqa: PLC0415
        import tempfile  # noqa: PLC0415

        with tempfile.TemporaryDirectory(prefix="forge-api-new-") as scratch:
            stage = Path(scratch)
            result = build(stage)
            api_id = result.api_id
            staged = apis_mod.read_files(stage, {api_id})
            if not staged.apis:
                raise WorkbenchError(
                    f"{api_id} was created but produced no definition to keep"
                )
            record = staged.apis[0]
            try:
                apis_mod.create_api(
                    self._records(), record, root=self.root,
                    actor_key=self._holder_key(user),
                )
            except apis_mod.ApiRecordError as exc:
                # A refused id is the person's mistake, not a fault: it reads
                # the same as the corpus refusing a duplicate directory did.
                raise WorkbenchError(str(exc)) from exc
            # The acquisition record -- the bytes of an uploaded document, and
            # the knowledge store's note of having read them -- is evidence and
            # belongs to the workspace. It moves; the definition does not.
            for relative in (f"corpus/{api_id}/sources", f"knowledge/{api_id}"):
                source = stage / relative
                if not source.exists():
                    continue
                target = self.root / relative
                target.parent.mkdir(parents=True, exist_ok=True)
                if target.exists():
                    shutil.rmtree(target, ignore_errors=True)
                shutil.move(str(source), str(target))
        return result

    def _api_exists(self, api_id: str) -> bool:
        """Whether this workspace can open the API at all. Either kind counts."""
        if (self.root / "corpus" / api_id / "api.yaml").exists():
            return True
        return apis_mod.origin_of(self._records(), api_id) == apis_mod.WORKSPACE

    def _api_files(self, api_id: str) -> Path:
        """The directory this API's documents live in, opened for editing.

        A corpus entry is edited where it sits, exactly as before. A workspace
        API is written out (Proposal 0010 §3) and edited in that directory,
        and :meth:`_keep_api_files` reads it back into its row afterwards. Two
        methods rather than one block, because every name containing an API id
        is refused in this module and the obvious one for a block contains
        ``nager`` -- see ``tests/test_workbench.py``.

        Yields the API's own directory, because that is what an editor wants;
        ``Workbench.api`` returns the workspace root instead, because that is
        what the loader wants.
        """
        # What makes a directory a corpus entry is its `api.yaml`, not its
        # existence: a workspace API keeps its acquisition artefacts under
        # `corpus/<id>/sources/`, so the directory is there for one of those
        # too and testing for it would send every editor to the wrong place.
        corpus_dir = self.root / "corpus" / api_id
        if (corpus_dir / "api.yaml").exists():
            return corpus_dir
        staged = materialise_mod.materialised(
            self._records(), api_id, sources_from=self.root
        )
        if staged is None:
            raise WorkbenchError(f"no API {api_id!r} in this workspace")
        return staged / "corpus" / api_id

    def _keep_api_files(self, api_id: str, directory: Path) -> None:
        """Read an edited directory back into its row. A corpus entry is left alone.

        Called after an editor has finished and not raised: a half-written
        definition must not reach the record, and the corpus loader running
        over the directory is what says it is whole.
        """
        if (self.root / "corpus" / api_id / "api.yaml").exists():
            return
        records = self._records()
        spec = yaml.safe_load((directory / "api.yaml").read_text("utf-8"))
        endpoints = {}
        endpoints_dir = directory / "endpoints"
        if endpoints_dir.exists():
            for path in sorted(endpoints_dir.glob("*.yaml")):
                document = yaml.safe_load(path.read_text("utf-8"))
                endpoints[document.get("id") or path.stem] = document
        bench_path = directory / bench_mod.BENCH_CONFIG_FILENAME
        bench = (
            yaml.safe_load(bench_path.read_text("utf-8")) if bench_path.exists() else None
        )
        apis_mod.update_api(
            records,
            apis_mod.ApiRecord(
                key=api_id, spec=spec, endpoints=endpoints, bench=bench or None
            ),
        )
        # The stamp no longer describes what the row says.
        materialise_mod.forget(records, api_id)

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

    def targets(self, api_id: str) -> list[dict[str, Any]]:
        return self._targets(self.api(api_id))

    def api_detail(self, api_id: str) -> dict[str, Any]:
        return self._catalog_entry(self.api(api_id))

    def _catalog_entry(self, api: BenchApi) -> dict[str, Any]:
        spec = api.spec
        methods: dict[str, int] = {}
        for endpoint in api.endpoints:
            method = endpoint.operation.method
            methods[method] = methods.get(method, 0) + 1

        runs = evidence_mod.run_dirs(self.root, spec.id)
        return {
            "id": spec.id,
            "name": spec.name,
            "provider": spec.provider,
            # What the API declares about authenticating (0019 §3.5): the
            # shape an api connection for it starts from. Never a value.
            "declared_scheme": _declared_scheme(spec.auth),
            "tier": str(spec.tier),
            "role": str(spec.role),
            "environment": str(spec.environment),
            "base_url": spec.base_url,
            "documentation_url": spec.documentation_url,
            "endpoint_count": len(api.endpoints),
            "runnable_count": len(api.runnable()),
            "methods": dict(sorted(methods.items())),
            # How this API is actually called, aggregated over its endpoints. A
            # list of APIs is read to decide which one to open, and "318
            # endpoints" says nothing about whether opening it means SOAP
            # envelopes or a GET with a key in a header.
            "shape": api_shape(api),
            "specifications": self._specifications(spec.id),
            "targets": self._targets(api),
            "auth": self._credential(api),
            # Where a credential would travel, as configured. Beside `auth`
            # rather than inside it: `credential_view` is the shape four screens
            # share, and it answers "is there a credential and can we reach it".
            # These three answer "where would it go", which only the settings
            # form asks — and none of them is a value.
            "auth_placement": {
                "header_name": spec.auth.header_name,
                "query_param": spec.auth.query_param,
                "scheme": spec.auth.scheme,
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
            # Whose API this is, and whether the team has vouched for it. Read
            # from `library/`, never from `api.yaml`: publication is a fact about
            # people, and an operator editing a URL must not look like the team
            # changing its endorsement.
            "library": library_mod.entry_for(self.root, spec.id).to_json(),
        }

    def _credential(self, api: BenchApi, target: Any = None) -> dict[str, Any]:
        """The credential situation, tri-state, with the value structurally absent.

        Delegates to ``lab.bench.plan.credential_view`` rather than assembling
        its own, so what the workbench shows and what the planner acts on cannot
        drift -- the same reason the parameter proposals go through
        ``lab.bench.propose``. Forge API never sees a secret value: the only
        object it is handed is a status, a reason and a reference.
        """
        view = credential_view(api.spec, api.auth_for(target))
        if target is not None and target.auth is not None:
            # A connection with its own credential: say so, or an operator
            # reading `present` has no way to know which key it refers to.
            view["authentication"]["configured"] = True
            view["authentication"]["required"] = target.auth.required
            view["authentication"]["mode"] = str(target.auth.mode)
            view["authentication"]["from_target"] = target.id
        return view

    def _targets(self, api: BenchApi) -> list[dict[str, Any]]:
        """Every connection this API declares, with its credential state.

        A target is configuration, so everything here is safe to render: a base
        URL, a reference, and a status. There is no field a secret could occupy,
        which is the same property the credential view has and for the same
        reason.
        """
        return [
            {
                "id": t.id,
                "base_url": t.base_url,
                "default_headers": dict(t.default_headers),
                "default_parameters": {k: str(v) for k, v in t.default_parameters.items()},
                "notes": t.notes,
                "auth": self._credential(api, t),
            }
            for t in api.targets
        ]

    def _specifications(self, api_id: str) -> list[dict[str, Any]]:
        """Every acquired specification artifact, with provenance.

        An API is not one document. OCPI publishes one per module and role;
        Open-Meteo has nine. Forge API presents them as one surface and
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
            # A compact signal per row, so 318 endpoints can be scanned for the
            # ones whose authentication needs attention.
            "security_state": self._security(api, endpoint)["state"],
        }

    def endpoint_detail(
        self, api_id: str, endpoint_id: str, target_id: str | None = None,
        project_id: str | None = None,
    ) -> dict[str, Any]:
        api, endpoint = self.endpoint(api_id, endpoint_id)
        spec = api.spec
        target = self._target(api, target_id)

        return {
            "api": {
                "id": spec.id,
                "name": spec.name,
                "base_url": spec.base_url,
                "allowed_methods": sorted(spec.allowed_methods()),
                "auth": self._credential(api, target),
                "targets": self._targets(api),
            },
            # Which connection this view describes, and the root it resolves to
            # for THIS endpoint -- which is not always the target's own base URL,
            # because an operator override on the endpoint still outranks it.
            "target": self._effective_target(api, endpoint, target),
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
                    "format": "unknown",
                    "enum": "unknown",
                    "default": "unknown",
                    "example": "unknown",
                    "note": (
                        "the path is templated on this variable but the specification does "
                        "not declare it as a parameter"
                    ),
                    "temporal": {"is_temporal": False, "kind": None, "basis": "absent",
                                 "note": "nothing declares this variable temporal"},
                    "configured": self._configured_value(api, endpoint, v),
                    "proposal": self._proposal(api, endpoint, None, v),
                    "dependency": (
                        {
                            "source_endpoint": dep.source_endpoint,
                            "source_path": dep.source_path,
                            "basis": dep.basis,
                            "note": dep.note,
                        }
                        if (dep := endpoint.dependency_for(v))
                        else None
                    ),
                }
                for v in endpoint.path_variables
                if endpoint.parameter(v) is None
            ],
            "constraints": [
                {
                    "kind": c.kind,
                    "parameters": list(c.parameters),
                    "value": c.value,
                    "basis": c.basis,
                    "note": c.note,
                    "evidence": c.evidence,
                }
                for c in applicable_constraints(endpoint, api.config)
            ],
            "security": self._security(api, endpoint),
            # Which api connections could answer this endpoint, and why each
            # one does or does not. A query parameter rather than a path
            # segment: the project is context, and the endpoint keeps one URL
            # whichever project you reached it through.
            "credentials": self._credentials_for_endpoint(api, endpoint, project_id, target),
            "dependencies": [
                {
                    "parameter": d.parameter,
                    "source_endpoint": d.source_endpoint,
                    "source_path": d.source_path,
                    "basis": d.basis,
                    "note": d.note,
                }
                for d in endpoint.dependencies
            ],
            "state": endpoint_state(
                api, endpoint, read_history(self.root, api_id).get(endpoint.id)
            ).to_json(),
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
                name: self._interpreted(getattr(endpoint.declared, name))
                for name in Declared.model_fields
            },
            "runtime": {
                "enabled": endpoint.runtime.enabled,
                "accept": endpoint.runtime.accept,
                "parameters": dict(endpoint.runtime.parameters),
                "headers": dict(endpoint.runtime.headers),
                "experiments": dict(endpoint.runtime.experiments),
                "reads_despite_method": endpoint.runtime.reads_despite_method,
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

    def _credentials_for_endpoint(
        self, api: BenchApi, endpoint: EndpointDefinition, project_id: str | None,
        target: Any,
    ) -> dict[str, Any]:
        """Every api connection that covers this endpoint, each with its verdict.

        Runs the phase 1 matcher once per connection. Nothing is ranked and
        nothing is pre-selected: which credential answers this question is a
        decision, and offering a default here would be the inherited chain we
        are avoiding. A connection is offered only where its selection reaches
        (Proposal 0018 §3.2): the right API, and this endpoint among the
        operations it is for -- or every operation, when it selects none. The
        same check is made again when the request is sent.
        """
        blocked = (
            f"target {target.id!r} provides its own authentication, so a credential "
            f"cannot also be selected for this request"
            if target is not None and target.auth is not None
            else None
        )
        if not project_id:
            return {"project": None, "blocked_by_target": blocked, "offered": [],
                    "default": None, "detail": None}

        # The project's connections for this API (0019 §3.5), not the
        # workspace's: a project calls an API through what it imported.
        project = self.project(project_id)
        out = []
        for connection_id in project.connections_for(api.id):
            try:
                connection = connections_mod.load_connection(self._records(), connection_id)
            except ConnectionError_:
                continue
            if not connection.is_api or connection.api_id != api.id:
                continue
            if not connection.covers(endpoint.id):
                continue
            scheme = connection.scheme
            auth = self._connection_auth(connection)
            out.append(
                {
                    "kind": "connection",
                    "id": connection.id,
                    "name": connection.name,
                    "description": connection.description,
                    "type": scheme.type,
                    "api": connection.api_id,
                    "endpoints": list(connection.endpoints),
                    "parameter": scheme.parameter,
                    "scheme": scheme.scheme,
                    "scopes": list(scheme.scopes),
                    "secret_ref": connection.secret_ref,
                    "executable": scheme.executable,
                    "unsupported_detail": scheme.unsupported_detail,
                    "credential": auth["credential"] or {
                        "status": "not_required",
                        "detail": "this scheme presents no credential",
                        "ref": None,
                    },
                    "match": self._verdict_for(endpoint, scheme.to_candidate()),
                    "selectable": scheme.executable and blocked is None,
                }
            )
        default, detail = self._default_connection(project, api.id, endpoint.id)
        return {
            "project": project_id, "blocked_by_target": blocked, "offered": out,
            # The one the call goes through when nobody chooses: exactly one
            # of the project's connections is for this operation. Otherwise
            # why not, in the sentence the run would refuse with.
            "default": default if blocked is None else None,
            "detail": detail,
        }

    @staticmethod
    def _verdict_for(endpoint: EndpointDefinition, candidate: Any) -> dict[str, Any]:
        """The best this candidate does against the endpoint's requirements.

        No requirement discovered is not "compatible": nothing is known about
        what this endpoint wants, and the candidate may still be the right
        answer. That is `unknown`, and it is said as such.
        """
        verdicts = [best_match(r, candidate) for r in endpoint.security]
        if not verdicts:
            return {"verdict": "unknown",
                    "detail": "no source has said what this endpoint requires"}
        return min(
            verdicts,
            key=lambda v: {
                Match.COMPATIBLE: 0, Match.UNKNOWN: 1,
                Match.UNSUPPORTED: 2, Match.INCOMPATIBLE: 3,
            }[v.verdict],
        ).to_json()

    def _security(self, api: BenchApi, endpoint: EndpointDefinition) -> dict[str, Any]:
        """What this endpoint requires, per source, and whether we could meet it.

        Read-only in this phase. The verdict is computed against the API's own
        configured authentication, which is the only candidate that exists yet;
        an Authentication Profile will produce the same structure and this will
        not learn about it.

        ``state`` distinguishes six things a boolean cannot: nobody said
        anything, a source said nothing is needed, we can satisfy it, we cannot
        attach the mechanism at all, we could attach something but it does not
        fit, and we cannot tell.
        """
        candidate = AuthCandidate.from_auth_spec(api.spec.auth)

        records = []
        for requirement in endpoint.security:
            verdict = best_match(requirement, candidate)
            records.append(
                {
                    "basis": requirement.basis,
                    "note": requirement.note,
                    "pointer": requirement.pointer,
                    "evidence": requirement.evidence,
                    "requires_nothing": requirement.requires_nothing,
                    "alternatives": [
                        {
                            "schemes": [
                                {
                                    "id": s.id,
                                    "type": s.type,
                                    "location": s.location,
                                    "parameter": s.parameter,
                                    "http_scheme": s.http_scheme,
                                    "bearer_format": s.bearer_format,
                                    "scopes": list(s.scopes),
                                    "flows": list(s.flows),
                                    "openid_connect_url": s.openid_connect_url,
                                    "support": s.support,
                                    "detail": s.detail,
                                    "render": s.render(),
                                }
                                for s in alt.schemes
                            ]
                        }
                        for alt in requirement.alternatives
                    ],
                    "match": verdict.to_json(),
                }
            )

        if not records:
            state = "unknown"
        elif any(r["requires_nothing"] for r in records):
            state = "none_declared"
        else:
            verdicts = {r["match"]["verdict"] for r in records}
            state = (
                "satisfiable" if "compatible" in verdicts
                else "unsupported" if "unsupported" in verdicts
                else "ambiguous" if "unknown" in verdicts
                else "unsatisfied"
            )

        return {
            "state": state,
            "requirements": records,
            # What the API's own configuration offers, structurally. Never a
            # credential, never a reference to one.
            "candidate": (
                {
                    "type": candidate.type,
                    "location": candidate.location,
                    "parameter": candidate.parameter,
                    "http_scheme": candidate.http_scheme,
                }
                if candidate
                else None
            ),
        }

    def _target(self, api: BenchApi, target_id: str | None) -> Any:
        try:
            return api.target(target_id)
        except BenchError as exc:
            raise WorkbenchError(str(exc)) from exc

    def _effective_target(
        self, api: BenchApi, endpoint: EndpointDefinition, target: Any
    ) -> dict[str, Any]:
        """The connection in force, and the root the planner will actually use.

        Computed by asking the planner rather than by re-deriving the
        precedence: a UI that shows a different base URL than the request
        carries is worse than one that shows none.
        """
        plan = build_plan(
            endpoint=endpoint,
            spec=api.spec,
            config=api.config,
            auth=api.auth_for(target),
            target=target,
        )
        return {
            "selected": target.id if target else None,
            "available": [t.id for t in api.targets],
            "base_url": plan.url,
            "server_source": plan.server_source,
        }

    def _proposal(
        self, api: BenchApi, endpoint: EndpointDefinition, param: Any, name: str
    ) -> dict[str, Any]:
        """What Forge API will send, or offer to send, and on whose word.

        Exactly the planner's own precedence, evaluated through the planner's
        own proposal function — so the value shown in the form is the value the
        request carries. A UI that computed this separately would drift, and a
        UI that shows a different value than it sends is worse than one that
        shows none.
        """
        configured = self._configured_value(api, endpoint, name)
        if configured is not None:
            return {
                "value": configured["value"],
                "source": configured["source"],
                "will_send": True,
                "note": f"configured in {configured['source']}",
            }

        offer = propose(param, name=name)
        required = bool(param and param.is_required) or name in endpoint.path_variables
        return {
            "value": offer.value if offer.resolved else "unresolved",
            "source": str(offer.source),
            # Required parameters take the proposal automatically, because
            # without one there is no request. Optional ones are offered and
            # not sent: quietly adding a filter nobody asked for narrows every
            # baseline call, and an empty result caused by our own unrequested
            # parameter is indistinguishable from an endpoint with no data.
            "will_send": bool(required and offer.resolved
                              and offer.source is not ValueSource.GENERATED),
            "note": offer.note,
            "documented": offer.documented,
        }

    def _parameter(
        self, api: BenchApi, endpoint: EndpointDefinition, param: Any
    ) -> dict[str, Any]:
        """One parameter, plus how Forge API should offer to edit it.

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
            "proposal": self._proposal(api, endpoint, param, param.name),
            "dependency": (
                {
                    "source_endpoint": dep.source_endpoint,
                    "source_path": dep.source_path,
                    "basis": dep.basis,
                    "note": dep.note,
                }
                if (dep := endpoint.dependency_for(param.name))
                else None
            ),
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
        credential = self._credential(api)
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
                        api.spec.auth.required
                        and credential["credential"]["status"] != str(SecretStatus.PRESENT)
                    ),
                    "credential_status": credential["credential"]["status"],
                }
            )
        return out

    # -- actions -----------------------------------------------------------

    def _authentication_view(
        self, api: BenchApi, endpoint: EndpointDefinition, selected: SelectedCredential | None,
        selected_auth: Any, target: Any,
    ) -> dict[str, Any]:
        """What will authenticate this request, and whether it fits the endpoint.

        Answers the seven questions the endpoint screen has to answer: what the
        endpoint demands, which configuration is acting, whether they match,
        which credential, where it goes, and — through ``placement`` — what the
        request will literally carry.
        """
        auth = selected_auth or api.auth_for(target)
        acting = (
            {"kind": selected.kind, "id": selected.id, "name": selected.name,
             "type": selected.type}
            if selected
            else {"kind": "target", "id": target.id, "name": f"target {target.id}",
                  "type": str(target.auth.mode)}
            if target is not None and target.auth is not None
            else {"kind": "api", "id": api.spec.id, "name": f"{api.spec.name} default",
                  "type": str(api.spec.auth.mode)}
        )
        candidate = (
            selected.to_candidate() if selected else AuthCandidate.from_auth_spec(api.spec.auth)
        )
        verdicts = [
            {**best_match(r, candidate).to_json(), "basis": r.basis}
            for r in endpoint.security
        ]
        return {
            "acting": acting,
            "selected_credential": selected.id if selected else None,
            "requirement_state": self._security(api, endpoint)["state"],
            "verdicts": verdicts,
            "credential": credential_view(api.spec, auth),
            "placement": _credential_placement(auth),
        }

    def _resolve_credential(
        self, request: RunRequest, target: Any, *,
        api_id: str | None = None, endpoint_id: str | None = None,
    ) -> tuple[SelectedCredential | None, Any, bool | None]:
        """The selected connection, its ``AuthConfig``, and whether to require it.

        Returns ``(None, None, None)`` when nothing was selected, which is the
        behaviour that existed before a credential could be chosen — the API's
        own configuration acts, untouched. Two states, not a chain: there is no
        project default and no API default for a credential.

        A target that carries its own credential and a selected connection are
        refused *together*, rather than ranked. Both are legitimate answers to
        "which credential", and picking one silently is how a partner's request
        ends up authenticated as somebody else. And a connection is refused
        where its selection does not reach -- the wrong API, or an endpoint
        outside the operations it is for (Proposal 0018 §3.2) -- which is the
        check a profile's binding never had.
        """
        if not request.connection:
            return None, None, None
        if not request.project:
            raise WorkbenchError(
                "an api connection is selected on a project's request, and this "
                "request names no project"
            )
        if target is not None and target.auth is not None:
            raise WorkbenchError(
                f"target {target.id!r} provides its own authentication, so an api "
                f"connection cannot also be selected for this request. Clear one of "
                f"them — Forge API will not choose, because both are real answers to "
                f"which credential this connection should carry."
            )
        connection = self._connection_model(request.connection)
        if not connection.is_api:
            raise WorkbenchError(
                f"{connection.id!r} is a {connection.direction!r} connection; a "
                f"request calls through an api connection, and data neither reads "
                f"from nor writes to an API"
            )
        # A project calls an API through what it imported (0019 §3.5). A
        # connection of the workspace that this project did not import is not
        # a credential this project holds.
        if not self.project(request.project).has_connection(connection.id):
            raise WorkbenchError(
                f"connection {connection.id!r} is not one of project "
                f"{request.project!r}'s. Add it under APIs before a call goes through it"
            )
        if api_id is not None and connection.api_id != api_id:
            raise WorkbenchError(
                f"connection {connection.id!r} is for the API {connection.api_id!r}, "
                f"and this request is against {api_id!r}"
            )
        if endpoint_id is not None and not connection.covers(endpoint_id):
            raise WorkbenchError(
                f"connection {connection.id!r} is for {len(connection.endpoints)} "
                f"operation(s) of {connection.api_id!r}, and {endpoint_id!r} is not "
                f"among them. Widen the selection on the connection, or choose "
                f"another credential."
            )
        scheme = connection.scheme
        selected = SelectedCredential(
            kind="connection", id=connection.id, name=connection.name, scheme=scheme,
        )
        config = scheme.to_auth_config(connection.secret_ref)
        if config is None:
            raise WorkbenchError(
                f"the connection {selected.name!r} is {selected.type}, which this "
                f"build's transport cannot present. The configuration is valid and is "
                f"kept; only executing it is unavailable."
            )
        # Selecting a credential is a person saying "authenticate this request",
        # so a missing one blocks even where the API calls auth optional.
        return selected, config, selected.type != "none"

    def preview(self, api_id: str, endpoint_id: str, request: RunRequest) -> dict[str, Any]:
        """The request that would be sent. Sends nothing.

        Uses ``lab.bench.plan`` directly rather than going through the runner,
        because a preview must not create a run directory: a dry run the
        engineer fired ten times while adjusting a parameter would leave ten
        empty runs in the evidence tree and make the history useless.
        """
        api, endpoint = self.endpoint(api_id, endpoint_id)
        request.reject_refused_headers()
        target = self._target(api, request.target)
        # A preview shows what would go: the project's connection when there
        # is one for this call, and the API's own configuration when there is
        # none or several -- the page says which.
        self._settle_connection(request, api_id, endpoint_id, refuse=False)
        selected, selected_auth, auth_required = self._resolve_credential(
            request, target, api_id=api_id, endpoint_id=endpoint_id,
        )

        plan = build_plan(
            endpoint=endpoint,
            spec=api.spec,
            config=api.config,
            auth=selected_auth or api.auth_for(target),
            overrides=request.parameters,
            start=request.start,
            end=request.end,
            accept=request.accept,
            extra_headers=request.headers,
            target=target,
            auth_required=auth_required,
        )
        out = _plan_json(plan, api, target, auth=selected_auth, selected=selected)
        out["authentication"] = self._authentication_view(
            api, endpoint, selected, selected_auth, target
        )
        # Advisory, never refusing. A constraint recorded from one observation
        # can be wrong, and the cheapest way to find out is to violate it and
        # read the response. What must not happen is spending a request on a
        # combination we already know is rejected without saying so first.
        out["violations"] = [
            v.to_json() for v in check_constraints(endpoint, plan.query, api.config)
        ]
        return out

    def _refuse_if_paused(self, project_id: str | None) -> None:
        """A paused project sends nothing. Checked here, where sending happens.

        Not at the button, and not in the browser. A lock enforced by the screen
        that offers the action is a lock that a second screen, a saved link or a
        future scheduler walks straight past -- so the check sits on the one path
        that spends a request, and everything upstream of it inherits the
        guarantee for free.
        """
        if not project_id:
            return
        try:
            project = projects_mod.load_project(self._records(), project_id)
        except ProjectError:
            # An origin naming a project that is gone is unattributed, which is
            # not a lock. The run itself is unaffected.
            return
        if project.paused:
            raise WorkbenchError(
                f"project {project.name!r} is paused, so nothing may be sent on its "
                f"behalf. Nothing was sent. Set it back to active to run again."
            )

    def execute(self, api_id: str, endpoint_id: str, request: RunRequest) -> dict[str, Any]:
        """Run the selected experiments. The only path to a real request."""
        self._refuse_if_paused(request.project)
        api, endpoint = self.endpoint(api_id, endpoint_id)
        request.reject_refused_headers()
        target = self._target(api, request.target)
        # Inside a project a call goes through the project's connection for
        # the API (0019 §3.5). None, or several and no choice: refused, with
        # the reason -- never sent bare.
        self._settle_connection(request, api_id, endpoint_id, refuse=True)
        selected, selected_auth, auth_required = self._resolve_credential(
            request, target, api_id=api_id, endpoint_id=endpoint_id,
        )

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
                target=target,
                origin=request.origin(),
                auth=selected_auth,
                auth_required=auth_required,
                auth_label=selected.id if selected else None,
                evidence_store=self._evidence(),
            )
        except EvaluationCorpusGuard as exc:
            raise WorkbenchError(str(exc)) from exc

        return self.run_detail(api_id, outcome.run_dir.name, outcome=outcome)

    # -- the sanity check (Proposal 0016 §4.2) ------------------------------

    def sanity_check(
        self,
        api_id: str,
        *,
        size: int = sanity_mod.SAMPLE_SIZE,
        target: str | None = None,
        project: str | None = None,
        connection: str | None = None,
    ) -> dict[str, Any]:
        """Send a small batch and say what the pattern across it means.

        Everything that sends goes through ``run_endpoints`` -- the planner,
        the allowlist, the budget, the redactor and the recorder, exactly as a
        run from the endpoint screen. The only things this adds are the choice
        of sample and the reading of the result, and neither of those sends.
        """
        self._refuse_if_paused(project)
        api = self.api(api_id)
        request = RunRequest(
            parameters={}, headers={}, experiments=["basic"], target=target,
            project=project, connection=connection,
        )
        target_spec = self._target(api, request.target)
        self._settle_connection(request, api_id, None, refuse=False)
        selected, selected_auth, auth_required = self._resolve_credential(
            request, target_spec, api_id=api_id,
        )
        auth = selected_auth or api.spec.auth.to_config()

        sample = sanity_mod.choose_sample(api, size=size, auth=auth)
        if not sample:
            # Nothing constructible: the verdict is the block reasons, in the
            # same words as everywhere else, and no request is spent.
            surface = api_surface(self.root, api)
            verdict = sanity_mod.Verdict(
                kind="nothing_sent", tone="bad",
                sentence=(
                    "Nothing was sent: no endpoint of this API can be built into a "
                    "request as it is configured."
                ),
                fix="The block reasons below say what is missing and whom to ask.",
                audience=sanity_mod.Audience.OPERATOR,
                blocked_diagnosis=tuple(surface["blocked_diagnosis"]),
            )
            return {
                "api_id": api_id, "run_id": None, "sample_size": 0,
                "requests_spent": 0, "verdict": verdict.to_json(), "evidence": [],
            }

        try:
            outcome = run_endpoints(
                api=api,
                endpoints=sample,
                experiment_ids=["basic"],
                target=target_spec,
                origin=RunOrigin(kind="sanity_check", project=project),
                auth=selected_auth,
                auth_required=auth_required,
                auth_label=selected.id if selected else None,
                evidence_store=self._evidence(),
            )
        except EvaluationCorpusGuard as exc:
            raise WorkbenchError(str(exc)) from exc

        evidence = sanity_mod.evidence_from(
            outcome.observations, evidence_mod.read_interactions(outcome.run_dir), api
        )
        verdict = sanity_mod.read_pattern(api, evidence)
        return {
            "api_id": api_id,
            "run_id": outcome.run_dir.name,
            "sample_size": len(sample),
            "requests_spent": outcome.requests_spent,
            "verdict": verdict.to_json(),
            "evidence": [e.to_json() for e in evidence],
        }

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

    def surface(self, api_id: str) -> dict[str, Any]:
        """The funnel of Findings 0006, computed live from the corpus and evidence.

        Its job is to keep five different reasons for "no data" apart:
        the endpoint does not work; we never acquired the specification; we
        never supplied the parameter; the credential is missing; the provider
        returned nothing. Every one of those is a different next action.
        """
        return api_surface(self.root, self.api(api_id))

    def compare(self, api_id: str, left_id: str, right_id: str) -> dict[str, Any]:
        """Two runs, differenced along every axis that can move.

        Bodies are compared by their recorded sha256, never by record count.
        Two pages of equal length holding entirely different records are what
        paging *is*, and a count-based comparison calls them identical —
        Findings 0005 §4 records that mistake being made and caught.
        """
        left = self.run_detail(api_id, left_id)
        right = self.run_detail(api_id, right_id)

        def index(run: dict[str, Any]) -> dict[str, dict[str, Any]]:
            return {
                f"{i.get('experiment_id')}:{i.get('sequence')}": i
                for i in run["interactions"]
            }

        li, ri = index(left), index(right)
        rows = []
        for key in sorted(set(li) | set(ri)):
            a, b = li.get(key), ri.get(key)

            def facet(i: dict[str, Any] | None) -> dict[str, Any]:
                if i is None:
                    return {"present": False}
                r = i.get("response") or {}
                url = i["request"].get("url") or ""
                base, _, query = url.partition("?")
                return {
                    "present": True,
                    "url": base,
                    "query": dict(
                        sorted(
                            tuple(p.split("=", 1)) if "=" in p else (p, "")
                            for p in query.split("&") if p
                        )
                    ),
                    "headers": i["request"].get("headers") or {},
                    "status": r.get("status"),
                    "bytes": r.get("byte_length"),
                    "content_type": r.get("content_type"),
                    "body_sha256": r.get("body_sha256"),
                    "response_headers": r.get("headers") or {},
                }

            fa, fb = facet(a), facet(b)
            params = sorted(set(fa.get("query", {})) | set(fb.get("query", {})))
            rows.append({
                "key": key,
                "left": fa,
                "right": fb,
                "differs": {
                    "url": fa.get("url") != fb.get("url"),
                    "parameters": {
                        p: {"left": fa.get("query", {}).get(p),
                            "right": fb.get("query", {}).get(p)}
                        for p in params
                        if fa.get("query", {}).get(p) != fb.get("query", {}).get(p)
                    },
                    "status": fa.get("status") != fb.get("status"),
                    "body": fa.get("body_sha256") != fb.get("body_sha256"),
                    "response_headers": sorted(
                        k for k in set(fa.get("response_headers", {}))
                        | set(fb.get("response_headers", {}))
                        if fa.get("response_headers", {}).get(k)
                        != fb.get("response_headers", {}).get(k)
                    ),
                },
            })

        def structures(run: dict[str, Any]) -> dict[str, Any]:
            out = {}
            for o in run["observations"]:
                s = (o.get("findings") or {}).get("structure")
                if s:
                    best = (s.get("record_candidates") or [{}])[0]
                    out[o["experiment"]] = {
                        "parse_state": s.get("parse_state"),
                        "top_candidate": best.get("path"),
                        "kind": best.get("kind"),
                        "records": best.get("count"),
                    }
            return out

        return {
            "api_id": api_id,
            "left": {"run_id": left_id, "manifest": left["manifest"].get("bench", {})},
            "right": {"run_id": right_id, "manifest": right["manifest"].get("bench", {})},
            "interactions": rows,
            "structure": {"left": structures(left), "right": structures(right)},
            "observations": {
                "left": [
                    {"experiment": o["experiment"], "status": o["status"],
                     "blocked_reason": o.get("blocked_reason")}
                    for o in left["observations"]
                ],
                "right": [
                    {"experiment": o["experiment"], "status": o["status"],
                     "blocked_reason": o.get("blocked_reason")}
                    for o in right["observations"]
                ],
            },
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
        blocked_endpoints: dict[str, list[str]] = {}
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
                    seen = blocked_endpoints.setdefault(reason, [])
                    if endpoint_id and endpoint_id not in seen:
                        seen.append(endpoint_id)

                findings = observation.get("findings") or {}
                if (http := findings.get("status")) is not None:
                    statuses[str(http)] = statuses.get(str(http), 0) + 1
                structure = findings.get("structure") or {}
                for candidate in structure.get("record_candidates") or []:
                    kind = candidate.get("kind")
                    if kind:
                        shapes[kind] = shapes.get(kind, 0) + 1
                        break  # top candidate only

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
            # The same wording as the API screen, against the endpoints that
            # actually stopped. An observation records the reason and not what it
            # was about, so these sentences name no parameter -- the endpoint page
            # does, because the planner is still there to ask.
            "blocked_diagnosis": [
                {
                    **explain(reason).to_json(),
                    "count": count,
                    "endpoints": blocked_endpoints.get(reason, []),
                }
                for reason, count in sorted(
                    blocked_reasons.items(), key=lambda kv: (-kv[1], kv[0])
                )
            ],
            "credential": self._credential(api),
            # Declared behaviour, counted across endpoints, with the basis kept.
            # A count of what documents claim -- not a conclusion about the API.
            "declared_summary": self._declared_summary(api),
        }

    def _declared_summary(self, api: BenchApi) -> dict[str, Any]:
        summary: dict[str, dict[str, int]] = {}
        for name in Declared.model_fields:
            counts: dict[str, int] = {}
            for endpoint in api.endpoints:
                value = getattr(endpoint.declared, name)
                key = "unknown" if not value.known else f"{value.basis}"
                counts[key] = counts.get(key, 0) + 1
            summary[name] = dict(sorted(counts.items()))
        return summary

    # -- projects ----------------------------------------------------------
    #
    # The only part of Forge API that writes configuration. Everything it
    # writes is the user's own organisation: a project references APIs and never
    # describes one, and a saved request holds the planner's `caller` layer and
    # never a copy of an endpoint. Nothing here can reach the corpus.

    def _cached_api(self, api_id: str, cache: dict[str, Any]) -> Any:
        """One :class:`BenchApi` per api_id for the duration of one call.

        Not a cache across calls: an engineer editing an endpoint file expects
        the next reload to show it, and an instance that had to be restarted to
        notice a corpus edit would be a worse instrument than a slow one.

        Within a single call it matters a great deal. Elexon is 318 endpoint
        files, and a project view that resolved each membership and each saved
        request independently would re-read all of them once per row.
        """
        if api_id not in cache:
            try:
                cache[api_id] = self.api(api_id)
            except WorkbenchError as exc:
                cache[api_id] = exc
        value = cache[api_id]
        if isinstance(value, WorkbenchError):
            raise value
        return value

    def projects(self, cache: dict[str, Any] | None = None) -> list[dict[str, Any]]:
        """Every project, with the counts the entry screen shows.

        ``cache`` is the per-call :class:`BenchApi` cache, accepted from outside
        so the home screen -- which reads the corpus for its own counts -- does
        not make every project re-read the same 318 endpoint files.
        """
        out: list[dict[str, Any]] = []
        cache = cache if cache is not None else {}
        for project_id in projects_mod.project_ids(self._records()):
            try:
                project = projects_mod.load_project(self._records(), project_id)
            except ProjectError as exc:
                out.append({"id": project_id, "name": project_id, "error": str(exc)})
                continue
            members = [self._member(m, cache) for m in project.members]
            syncs = projects_mod.load_syncs(self._records(), project_id).syncs
            out.append(
                {
                    "id": project.id,
                    "name": project.name,
                    "description": project.description,
                    "tags": list(project.tags),
                    "notes": project.notes,
                    "status": project.status,
                    "state": _project_state(project, members, syncs),
                    # Which APIs, not just how many. A count answers "is this
                    # project empty"; the names answer "is this the project I am
                    # looking for", which is the question a list is read to
                    # settle. Resolved through the same `_member` call the
                    # project screen uses, so a dangling reference is a state
                    # here too rather than a name that quietly disappears.
                    "apis": [
                        {"api_id": m["api_id"], "name": m["name"], "state": m["state"]}
                        for m in members
                    ],
                    "api_count": len(members),
                    "endpoint_count": sum(m["endpoint_count"] for m in members),
                    "run_count": sum(m["run_count"] for m in members),
                    "sync_count": len(syncs),
                    "destination_count": len(project.destinations),
                    "created_at": project.created_at.isoformat(),
                    "updated_at": project.updated_at.isoformat(),
                }
            )
        return out

    def set_project_status(
        self, project_id: str, status: str, user: Any = None
    ) -> dict[str, Any]:
        """Lock or unlock a project. The lock is checked where sending happens.

        Pausing is not a label on a list. ``execute`` and ``run_sync`` both refuse
        for a paused project, so the guarantee holds for anything that runs on
        the project's behalf -- including a scheduler that does not exist yet,
        because the check lives with the thing being stopped rather than with the
        thing doing the asking.
        """
        if status not in PROJECT_STATUSES:
            raise WorkbenchError(
                f"unknown project status {status!r}; known: {sorted(PROJECT_STATUSES)}"
            )
        project = self.project(project_id)
        stored = projects_mod.save_project(
            self._records(),
            project.model_copy(update={"status": status, "updated_at": datetime.now(UTC)}),
            actor_key=self._holder_key(user),
        )
        return {"id": stored.id, "status": stored.status}

    def delete_project(self, project_id: str, user: Any = None) -> dict[str, Any]:
        """Remove a project and its syncs. Runs are kept.

        Evidence is not the project's to delete: a run recorded what was actually
        sent and what actually came back, and the project was only who asked.
        Those runs become unattributed, which is a true statement about the past.
        """
        self.project(project_id)
        try:
            projects_mod.delete_project(
                self._records(), project_id, actor_key=self._holder_key(user)
            )
        except ProjectError as exc:
            raise WorkbenchError(str(exc)) from exc
        return {"deleted": project_id}

    def project(self, project_id: str) -> Project:
        try:
            return projects_mod.load_project(self._records(), project_id)
        except ProjectError as exc:
            raise WorkbenchError(str(exc)) from exc

    def project_detail(self, project_id: str) -> dict[str, Any]:
        """One project: both sides of the integration, and what it cannot resolve.

        ``members`` is the source side and ``destinations`` is the other; the
        project is what associates them, which is the whole reason both appear
        on one payload. Neither is owned here -- an API lives in ``corpus/`` and
        a destination in ``destinations/`` -- so what is stored is a reference
        and what is returned is that reference resolved to a state.
        """
        project = self.project(project_id)
        loaded = projects_mod.load_syncs(self._records(), project_id)
        tasks = tasks_mod.load_tasks(self._records(), project_id)
        cache: dict[str, Any] = {}
        members = [self._member(m, cache) for m in project.members]
        syncs = [self._sync(project_id, r, project, cache) for r in loaded.syncs]
        task_rows = [self._task(project_id, t, project) for t in tasks.tasks]
        return {
            "id": project.id,
            "name": project.name,
            "description": project.description,
            "tags": list(project.tags),
            "notes": project.notes,
            "status": project.status,
            "state": _project_state(project, members, loaded.syncs),
            "created_at": project.created_at.isoformat(),
            "updated_at": project.updated_at.isoformat(),
            "members": members,
            # Every sync, drafts included: a call saved from the endpoint page
            # with no destination yet is a sync that is not ready, and said so.
            "syncs": syncs,
            # The destination side of this project, by reference. Same ownership
            # as a profile and same rendering as a membership. One (Proposal
            # 0018 §3.3): the first is the destination, any others are from
            # before the narrowing and are marked for the screen to resolve.
            "destinations": [
                {**self._project_destination(d.destination),
                 "added_at": d.added_at.isoformat(), "notes": d.notes,
                 "extra": index > 0}
                for index, d in enumerate(project.destinations)
            ],
            "destination": (
                self._project_destination(project.destination)
                if project.destination else None
            ),
            "destination_conflict": (
                {
                    "count": len(project.destinations),
                    "detail": (
                        f"this project references {len(project.destinations)} "
                        f"destinations from before a project wrote to one. Keep one "
                        f"and remove the others; nothing is added until then."
                    ),
                }
                if project.extra_destinations else None
            ),
            # The source side (0018 §3.3): at most one connection this project
            # reads from. `None` is a project with no source side.
            "source": self._project_source(project.source) if project.source else None,
            # The tasks (0019 §3.2): the chains of syncs the ingestion plan
            # is made of.
            "tasks": task_rows,
            "task_errors": list(tasks.errors),
            # The ingestion plan (0019 §3.3). Not a row: the project has one,
            # and it is these tasks in order, with every sync no task runs
            # drawn as a task of one step (the owner's first answer).
            "plan": self._plan(tasks.tasks, task_rows, loaded.syncs, syncs),
            # A row that could not be read is named rather than hidden, so the
            # one thing to repair is visible from the screen you would repair it on.
            "sync_errors": list(loaded.errors),
        }

    def _project_destination(self, destination_id: str) -> dict[str, Any]:
        """One destination reference, resolved. ``missing`` is a state, not an error."""
        try:
            destination = connections_mod.load_connection(self._records(), destination_id)
        except ConnectionError_:
            return {
                "destination_id": destination_id,
                "name": destination_id,
                "type": None,
                "state": "missing",
                "detail": (
                    f"no destination {destination_id!r} in this workspace. The "
                    f"project keeps the reference"
                ),
            }
        return {**self._destination(destination),
                "destination_id": destination.id, "state": "available"}

    def _project_source(self, connection_id: str) -> dict[str, Any]:
        """The project's source connection, resolved. Three states, never two."""
        try:
            connection = connections_mod.load_connection(self._records(), connection_id)
        except ConnectionError_:
            return {
                "connection_id": connection_id, "name": connection_id, "type": None,
                "direction": None, "state": "missing",
                "detail": (
                    f"no connection {connection_id!r} in this workspace. The project "
                    f"keeps the reference"
                ),
            }
        view = {**self._connection(connection), "connection_id": connection.id}
        if not connection.reads:
            return {
                **view, "state": "wrong_direction",
                "detail": (
                    f"{connection.id!r} is a {connection.direction!r} connection; a "
                    f"project reads from a source. Choose one that reads."
                ),
            }
        return {**view, "state": "available", "detail": None}

    def set_project_source(
        self, project_id: str, connection_id: str | None, user: Any = None
    ) -> dict[str, Any]:
        """Point a project at the connection it reads from, or at none.

        Checked here, where a sentence can be said: the connection has to
        exist and read. A saved reference that later stops resolving is a
        state the view renders, not a reason to refuse the project.
        """
        self.project(project_id)
        if connection_id:
            connection = self._connection_model(connection_id)
            if not connection.reads:
                raise WorkbenchError(
                    f"{connection.id!r} is a {connection.direction!r} connection; a "
                    f"project reads from a source connection, and this is not one."
                )
        try:
            projects_mod.set_source(
                self._records(), project_id, connection_id or None,
                actor_key=self._holder_key(user),
            )
        except ProjectError as exc:
            raise WorkbenchError(str(exc)) from exc
        return self.project_detail(project_id)

    def _member(
        self, member: Membership, cache: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        """One membership: the API, resolved against the corpus, and the
        connection it is called through (0019 §3.5). States, never collapsed.

        ``missing`` is a rendered state rather than an error: a project holds a
        reference, and a reference is allowed to dangle. Collapsing it into
        "not imported" would send someone to run an importer for an API that is
        not there at all. ``no_connection`` is the membership that still needs
        an API connection -- the key goes on the connection, and until there
        is one nothing is sent through this membership.
        """
        api_id = member.api
        base = {
            "api_id": api_id, "name": api_id, "endpoint_count": 0, "run_count": 0,
            "connection_id": member.connection, "connection": None,
            "added_at": member.added_at.isoformat(), "notes": member.notes,
        }
        if not self._api_exists(api_id):
            return {**base, "state": "missing",
                    "detail": f"no API {api_id!r} in Forge API"}
        try:
            api = self._cached_api(api_id, cache if cache is not None else {})
        except WorkbenchError as exc:
            return {**base, "state": "invalid", "detail": str(exc)}
        runs = evidence_mod.run_dirs(self.root, api_id)
        out = {
            **base,
            "name": api.spec.name,
            "provider": api.spec.provider,
            "base_url": api.spec.base_url,
            "endpoint_count": len(api.endpoints),
            "run_count": len(runs),
            "targets": [t.id for t in api.targets],
            "auth": self._credential(api),
        }
        if not api.endpoints:
            return {
                **out, "state": "not_imported",
                "detail": "no endpoint definitions yet; the specification has not been imported",
            }
        if member.connection is None:
            return {
                **out, "state": "no_connection",
                "detail": (
                    f"this project calls {api_id!r} through no connection yet. Add an "
                    f"API connection for it: the scheme and the key go on the connection"
                ),
            }
        try:
            connection = connections_mod.load_connection(self._records(), member.connection)
        except ConnectionError_:
            return {
                **out, "state": "connection_missing",
                "detail": (
                    f"the connection {member.connection!r} this project called "
                    f"{api_id!r} through is no longer in the workspace. The reference "
                    f"is kept; add or choose another"
                ),
            }
        if not connection.is_api or connection.api_id != api_id:
            return {
                **out, "state": "connection_missing",
                "detail": (
                    f"connection {member.connection!r} is not an api connection for "
                    f"{api_id!r}"
                ),
            }
        scheme = connection.scheme
        out["connection"] = {
            "id": connection.id,
            "name": connection.name,
            "type": scheme.type,
            "parameter": scheme.parameter,
            "scheme": scheme.scheme,
            "scopes": list(scheme.scopes),
            "endpoints": list(connection.endpoints),
            "executable": scheme.executable,
            "credential": self._connection_auth(connection),
        }
        return {**out, "state": "available", "detail": None}

    # -- destinations -------------------------------------------------------
    #
    # Workspace-level, exactly like profiles, and surfaced *through* a project
    # because that is where a person uses one. The project stores a reference;
    # the account, warehouse and credential reference stay in one file so two
    # projects pointing at one warehouse cannot hold two versions of it.

    def _destination(self, connection: Connection) -> dict[str, Any]:
        """A destination as the interface sees it: a connection that writes.

        Kept as its own view rather than folded into ``_connection`` because the
        project and plan screens address destinations by that name and expect
        ``destination_id``. The *data* is one thing now; only the vocabulary at
        this boundary is still two.
        """
        return {
            **self._connection(connection),
            "destination_id": connection.id,
        }

    def destinations(self) -> dict[str, Any]:
        """Every connection that writes. The destination half of the workspace."""
        loaded = connections_mod.load_connections(self._records())
        writing = [c for c in loaded.connections if c.direction == DESTINATION]
        return {
            "destinations": [self._destination(c) for c in writing],
            "errors": list(loaded.errors),
            "types": sorted(CONNECTION_TYPES),
            # Every system this build can reach, described: which keys, what the
            # secret is, whether the driver is installed. The interface builds
            # its forms from this rather than knowing any system by name.
            "warehouses": warehouse_catalog(),
            "snowflake_keys": sorted(SNOWFLAKE_KEYS),
            "snowflake_required": list(SNOWFLAKE_REQUIRED),
        }

    def destination_detail(self, destination_id: str) -> dict[str, Any]:
        return self._destination(self._destination_model(destination_id))

    def _destination_model(self, destination_id: str) -> Connection:
        connection = self._connection_model(destination_id)
        if connection.direction != DESTINATION:
            raise WorkbenchError(
                f"{destination_id!r} is a {connection.direction!r} connection; "
                f"data cannot be written to it"
            )
        return connection

    def create_destination(
        self, config: dict[str, Any], user: Any = None
    ) -> dict[str, Any]:
        try:
            created = connections_mod.create_connection(
                self._records(), self._to_destination("pending", config),
                actor_key=self._holder_key(user), held_password=self._typed(config),
            )
        except (ConnectionError_, ValueError) as exc:
            raise WorkbenchError(str(exc)) from exc
        return self._destination(created)

    def update_destination(
        self, destination_id: str, config: dict[str, Any], user: Any = None
    ) -> dict[str, Any]:
        existing = self._destination_model(destination_id)
        try:
            updated = connections_mod.update_connection(
                self._records(),
                self._to_destination(existing.id, config, created_at=existing.created_at),
                actor_key=self._holder_key(user), held_password=self._typed(config),
            )
        except (ConnectionError_, ValueError) as exc:
            raise WorkbenchError(str(exc)) from exc
        return self._destination(updated)

    def delete_destination(self, destination_id: str, user: Any = None) -> dict[str, Any]:
        """Remove a destination. Projects and syncs naming it keep the reference.

        They report it as missing rather than losing the selection, for the same
        reason a sync survives a deleted connection: the intent outlives the
        configuration it pointed at.
        """
        try:
            connections_mod.delete_connection(
                self._records(), destination_id, actor_key=self._holder_key(user)
            )
        except ConnectionError_ as exc:
            raise WorkbenchError(str(exc)) from exc
        return self.destinations()

    @staticmethod
    def _to_destination(
        destination_id: str, config: dict[str, Any], created_at: Any = None
    ) -> Connection:
        name = str(config.get("name") or "").strip()
        if not name:
            raise WorkbenchError("a destination needs a name")
        raw = config.get("config") or {}
        if not isinstance(raw, dict):
            raise WorkbenchError("destination config must be a mapping")
        fields: dict[str, Any] = {
            "id": destination_id,
            "name": name,
            "description": config.get("description") or None,
            "direction": DESTINATION,
            "type": str(config.get("type") or SNOWFLAKE),
            "config": {k: str(v).strip() for k, v in raw.items() if str(v).strip()},
            "secret_ref": (str(config.get("secret_ref") or "").strip() or None),
            "notes": config.get("notes") or None,
        }
        if created_at is not None:
            fields["created_at"] = created_at
        return Connection(**fields)

    def test_destination(self, destination_id: str) -> dict[str, Any]:
        """Contact the destination, once, and report which of four things happened.

        Explicit: nothing here runs because a destination was created or edited.
        The create → configure → **test** → ready lifecycle keeps the outbound
        call as its own act, which is the same rule the source side follows.
        """
        destination = self._destination_model(destination_id)
        if destination.warehouse is None:
            raise WorkbenchError(
                f"connection testing needs a warehouse connection; "
                f"{destination.id!r} is {destination.type!r}"
            )
        return connection_probe.test_connection(destination).to_json()

    # -- connections and datasets -------------------------------------------
    #
    # The source side of the same shape the destinations block above implements,
    # and split into two entities for a reason worth keeping in view:
    #
    #   Connection   how to reach a system.  Credentials, by reference.
    #   Dataset      one saved query on it.  No credential, no connection config.
    #
    # A connection is reusable and a dataset is not a copy of one, so correcting
    # an account identifier corrects every query built on it.

    def _connection_auth(self, connection: Connection) -> dict[str, Any]:
        """The credential state behind a connection, reported without a vault read.

        The connection names its own reference now, so there is no profile to
        resolve first and no profile *type* that could be the wrong one. What is
        left is the same tri-state a secret reference reports anywhere else:
        available, absent, or unresolved.

        Deliberately does not read the value. Reaching a secret provider once per
        row on every list is how a listing screen becomes slow and, worse, how a
        credential gets read for no reason.
        """
        if not connection.secret_ref:
            if not connection.needs_secret:
                # A scheme of none, a managed identity, application-default
                # credentials: nothing to present, and nothing missing.
                return {
                    "secret_ref": None,
                    "state": "ok",
                    "detail": "this connection presents no secret of its own",
                    "credential": None,
                }
            return {
                "secret_ref": None,
                "state": "none",
                "detail": (
                    "no credential reference is set, so there is nothing to "
                    "present when connecting"
                ),
                "credential": None,
            }

        state = AuthConfig(
            secret_ref=connection.secret_ref, mode=AuthMode.BEARER
        ).credential()
        return {
            "secret_ref": connection.secret_ref,
            "state": "ok",
            "detail": connection.secret_ref,
            "credential": {**state.to_json(), "ref": connection.secret_ref},
        }

    def _connection(self, connection: Connection) -> dict[str, Any]:
        """One connection as the interface sees it. Never a credential value."""
        auth = self._connection_auth(connection)
        datasets = datasets_mod.datasets_on_connection(self._records(), connection.id)
        return {
            "id": connection.id,
            "name": connection.name,
            "description": connection.description,
            "direction": connection.direction,
            "type": connection.type,
            "config": dict(sorted(connection.config.items())),
            "secret_ref": connection.secret_ref,
            # Whether the credential was typed here and is held, sealed, or is
            # a reference to somewhere else. A fact about the reference, so the
            # form can offer to keep or replace what it cannot show.
            "password_held": held_mod.is_held(connection.secret_ref),
            "auth": auth,
            # The api kind (Proposal 0018 §3.1): which API, what the scheme
            # sends, and which operations this credential is for.
            "api": connection.api_id,
            "endpoints": list(connection.endpoints),
            "sends": connection.scheme.sends() if connection.scheme else None,
            "executable": connection.scheme.executable if connection.scheme else None,
            "notes": connection.notes,
            "missing_config": list(connection.missing_config),
            "missing_for_query": list(connection.missing_for_query),
            "ready_to_test": connection.ready_to_test and auth["state"] == "ok",
            "ready_to_query": connection.ready_to_query and auth["state"] == "ok",
            # Surfaced on the connection because it is what the delete refusal
            # is about, and a person should be able to see the obstacle before
            # they meet it.
            "dataset_ids": [d.id for d in datasets],
            "dataset_count": len(datasets),
            "created_at": connection.created_at.isoformat(),
            "updated_at": connection.updated_at.isoformat(),
        }

    def connections(self, direction: str | None = None) -> dict[str, Any]:
        """Every connection in the workspace, or one direction's worth."""
        loaded = connections_mod.load_connections(self._records())
        found = [
            c for c in loaded.connections
            if direction is None or c.direction == direction
        ]
        return {
            "connections": [self._connection(c) for c in found],
            "errors": list(loaded.errors),
            "types": sorted(CONNECTION_TYPES),
            # Every system this build can reach, described: which keys, what the
            # secret is, whether the driver is installed. The interface builds
            # its forms from this rather than knowing any system by name.
            "warehouses": warehouse_catalog(),
            "directions": sorted(DIRECTIONS),
            "snowflake_keys": sorted(SNOWFLAKE_KEYS),
            "snowflake_required": list(SNOWFLAKE_REQUIRED),
            "snowflake_query_required": list(SNOWFLAKE_QUERY_REQUIRED),
        }

    def connection_detail(self, connection_id: str) -> dict[str, Any]:
        return self._connection(self._connection_model(connection_id))

    def _connection_model(self, connection_id: str) -> Connection:
        try:
            return connections_mod.load_connection(self._records(), connection_id)
        except ConnectionError_ as exc:
            raise WorkbenchError(str(exc)) from exc

    @staticmethod
    def _typed(config: dict[str, Any]) -> str | None:
        """The password typed on the form, if one was. Read once, passed on, not kept."""
        value = config.get("password")
        return value if isinstance(value, str) and value else None

    def create_connection(
        self, config: dict[str, Any], user: Any = None
    ) -> dict[str, Any]:
        try:
            created = connections_mod.create_connection(
                self._records(), self._to_connection("pending", config),
                actor_key=self._holder_key(user), held_password=self._typed(config),
            )
        except (ConnectionError_, ValueError) as exc:
            raise WorkbenchError(str(exc)) from exc
        return self._connection(created)

    def update_connection(
        self, connection_id: str, config: dict[str, Any], user: Any = None
    ) -> dict[str, Any]:
        existing = self._connection_model(connection_id)
        try:
            updated = connections_mod.update_connection(
                self._records(),
                self._to_connection(existing.id, config, created_at=existing.created_at),
                actor_key=self._holder_key(user), held_password=self._typed(config),
            )
        except (ConnectionError_, ValueError) as exc:
            raise WorkbenchError(str(exc)) from exc
        return self._connection(updated)

    def delete_connection(self, connection_id: str, user: Any = None) -> dict[str, Any]:
        """Remove a connection, and every dataset that ran on it.

        **Cascaded**, by the owner's decision (Proposal 0013 §5, 2026-09-07).
        This policy has been each of the three things it could be. It began as
        a refusal — a connection with datasets could not be deleted — which made
        a connection typed with the wrong username impossible to remove from
        the screen where somebody had just noticed the mistake. It became a
        dangling reference, on the argument that a dataset's SQL is authored
        work and configuration can be typed again. The owner read that the
        other way: a dataset is a query *on a connection*, and without one it
        is a note that would still be offered as a pipeline source.

        What survives from the earlier rounds is the saying of it. The
        interface names the datasets before the click (``dataset_ids`` on the
        connection) and this response names what went, so nobody discovers it
        later.
        """
        connection = self._connection_model(connection_id)
        going = datasets_mod.datasets_on_connection(self._records(), connection.id)
        try:
            connections_mod.delete_connection(
                self._records(), connection.id, actor_key=self._holder_key(user)
            )
        except ConnectionError_ as exc:
            raise WorkbenchError(str(exc)) from exc
        return {
            **self.connections(),
            "deleted_datasets": [{"id": d.id, "name": d.name} for d in going],
        }

    @staticmethod
    def _to_connection(
        connection_id: str, config: dict[str, Any], created_at: Any = None
    ) -> Connection:
        name = str(config.get("name") or "").strip()
        if not name:
            raise WorkbenchError("a connection needs a name")
        raw = config.get("config") or {}
        if not isinstance(raw, dict):
            raise WorkbenchError("connection config must be a mapping")
        fields: dict[str, Any] = {
            "id": connection_id,
            "name": name,
            "description": config.get("description") or None,
            "direction": str(config.get("direction") or SOURCE),
            "type": str(config.get("type") or SNOWFLAKE),
            "config": {k: str(v).strip() for k, v in raw.items() if str(v).strip()},
            "secret_ref": (str(config.get("secret_ref") or "").strip() or None),
            "endpoints": tuple(config.get("endpoints") or ()),
            "notes": config.get("notes") or None,
        }
        if created_at is not None:
            fields["created_at"] = created_at
        return Connection(**fields)

    def test_connection(self, connection_id: str) -> dict[str, Any]:
        """Contact a saved connection, once, on an explicit request."""
        return connection_probe.test_connection(
            self._connection_model(connection_id)
        ).to_json()

    def test_connection_draft(self, config: dict[str, Any]) -> dict[str, Any]:
        """Contact a connection that has not been saved yet.

        The flow is fill in → **test** → save, so the test has to work on
        something that does not exist yet. A referenced password comes from
        wherever the reference points, exactly as for a saved connection. A
        typed one (Proposal 0018 §3.4) is handed to the probe from the draft,
        once, under the draft reference: it is sealed by nothing, stored
        nowhere, and registered with the probe's redactor before any driver
        sees it -- the same guarantee a saved password has.
        """
        try:
            connection = self._to_connection("draft", config)
        except (ValueError, WorkbenchError) as exc:
            raise WorkbenchError(str(exc)) from exc
        typed = self._typed(config)
        if typed is None:
            return connection_probe.test_connection(connection).to_json()
        draft = connection.model_copy(update={"secret_ref": held_mod.DRAFT_REFERENCE})
        return connection_probe.test_connection(
            draft, resolve_secret=lambda _ref: typed
        ).to_json()

    # -- datasets -----------------------------------------------------------

    def _dataset(self, dataset: Dataset) -> dict[str, Any]:
        """One dataset, with its connection reference resolved to a state.

        The connection is not copied in. A reference that stopped resolving is a
        state to render — the dataset keeps its query and says what it is
        missing, rather than being repaired or hidden.
        """
        connection_state: dict[str, Any] = {
            "state": "missing",
            "detail": (
                f"connection {dataset.connection_id!r} is no longer in the workspace"
            ),
            "name": None,
            "ready_to_query": False,
        }
        try:
            connection = connections_mod.load_connection(self._records(), dataset.connection_id)
        except ConnectionError_:
            connection = None

        if connection is not None:
            auth = self._connection_auth(connection)
            ready = connection.ready_to_query and auth["state"] == "ok"
            connection_state = {
                "state": "ok" if ready else "not_ready",
                "detail": (
                    connection.name
                    if ready
                    else (
                        f"{connection.name} cannot run a query yet: "
                        + (
                            ", ".join(connection.missing_for_query)
                            if connection.missing_for_query
                            else auth["detail"]
                        )
                    )
                ),
                "name": connection.name,
                "type": connection.type,
                "ready_to_query": ready,
            }

        return {
            "id": dataset.id,
            "name": dataset.name,
            "description": dataset.description,
            "connection_id": dataset.connection_id,
            "connection": connection_state,
            "sql": dataset.sql,
            "notes": dataset.notes,
            "can_preview": connection_state["ready_to_query"],
            "created_at": dataset.created_at.isoformat(),
            "updated_at": dataset.updated_at.isoformat(),
        }

    def syncs(self) -> dict[str, Any]:
        """Every sync in the workspace, whichever project owns it.

        A sync belongs to a project -- one call through one of that project's
        APIs, landing in that project's destination -- and until now the only
        way to one was through its project. This is the other door: the same
        rows, resolved the same way (:meth:`_sync`), listed together so "what
        moves where, tonight" is one screen. Creating one still starts by
        choosing the project, because the references a sync holds are the
        project's; the projects that can hold one are listed here so the
        choice is made from what exists.
        """
        out: list[dict[str, Any]] = []
        candidates: list[dict[str, Any]] = []
        for project_id in projects_mod.project_ids(self._records()):
            try:
                project = projects_mod.load_project(self._records(), project_id)
            except ProjectError:
                continue
            syncs = projects_mod.load_syncs(self._records(), project_id).syncs
            candidates.append({
                "id": project.id, "name": project.name, "status": project.status,
                "sync_count": len(syncs),
                "api_count": len(project.members),
                "destination_id": project.destination,
            })
            cache: dict[str, Any] = {}
            for sync in syncs:
                out.append({
                    **self._sync(project_id, sync, project, cache),
                    "project_id": project.id,
                    "project_name": project.name,
                    "project_status": project.status,
                })
        out.sort(key=lambda s: (s["project_name"], s["name"]))
        return {"syncs": out, "projects": candidates}

    def datasets(self, connection_id: str | None = None) -> dict[str, Any]:
        loaded = datasets_mod.load_datasets(self._records())
        found = [
            d for d in loaded.datasets
            if connection_id is None or d.connection_id == connection_id
        ]
        return {
            "datasets": [self._dataset(d) for d in found],
            "errors": list(loaded.errors),
            "preview_limit": PREVIEW_LIMIT,
        }

    def dataset_detail(self, dataset_id: str) -> dict[str, Any]:
        return self._dataset(self._dataset_model(dataset_id))

    def _dataset_model(self, dataset_id: str) -> Dataset:
        try:
            return datasets_mod.load_dataset(self._records(), dataset_id)
        except DatasetError as exc:
            raise WorkbenchError(str(exc)) from exc

    def create_dataset(self, config: dict[str, Any], user: Any = None) -> dict[str, Any]:
        try:
            created = datasets_mod.create_dataset(
                self._records(), self._to_dataset("pending", config),
                actor_key=self._holder_key(user),
            )
        except (DatasetError, ValueError) as exc:
            raise WorkbenchError(str(exc)) from exc
        return self._dataset(created)

    def update_dataset(
        self, dataset_id: str, config: dict[str, Any], user: Any = None
    ) -> dict[str, Any]:
        existing = self._dataset_model(dataset_id)
        try:
            updated = datasets_mod.update_dataset(
                self._records(),
                self._to_dataset(existing.id, config, created_at=existing.created_at),
                actor_key=self._holder_key(user),
            )
        except (DatasetError, ValueError) as exc:
            raise WorkbenchError(str(exc)) from exc
        return self._dataset(updated)

    def delete_dataset(self, dataset_id: str, user: Any = None) -> dict[str, Any]:
        try:
            datasets_mod.delete_dataset(
                self._records(), dataset_id, actor_key=self._holder_key(user)
            )
        except DatasetError as exc:
            raise WorkbenchError(str(exc)) from exc
        return self.datasets()

    def _to_dataset(
        self, dataset_id: str, config: dict[str, Any], created_at: Any = None
    ) -> Dataset:
        name = str(config.get("name") or "").strip()
        if not name:
            raise WorkbenchError("a dataset needs a name")
        connection_id = str(config.get("connection_id") or "").strip()
        if not connection_id:
            raise WorkbenchError("a dataset needs a connection to run on")
        # Checked at write time rather than rendered as a gap later: unlike a
        # connection that was deleted afterwards, a reference that never
        # resolved is a mistake being made now, and it is cheaper to refuse it
        # than to store it and explain it on every screen from here on.
        self._connection_model(connection_id)

        fields: dict[str, Any] = {
            "id": dataset_id,
            "name": name,
            "description": config.get("description") or None,
            "connection_id": connection_id,
            "sql": config.get("sql") or "",
            "notes": config.get("notes") or None,
        }
        if created_at is not None:
            fields["created_at"] = created_at
        return Dataset(**fields)

    def preview_dataset(self, dataset_id: str) -> dict[str, Any]:
        """Run a saved dataset's query and return at most 100 rows."""
        dataset = self._dataset_model(dataset_id)
        return run_preview(
            self._connection_model(dataset.connection_id),
            dataset.sql,
            tag=dataset.id,
        ).to_json()

    def preview_draft(self, connection_id: str, sql: str) -> dict[str, Any]:
        """Run SQL that has not been saved as a dataset yet.

        Step three of write → **preview** → save, so it cannot require a saved
        dataset. The SQL is normalised through the same validator the model
        uses, which is what keeps a draft preview and a saved one subject to one
        rule rather than two.
        """
        connection = self._connection_model(str(connection_id or "").strip())
        try:
            statement = normalised_sql(sql)
        except ValueError as exc:
            raise WorkbenchError(str(exc)) from exc
        return run_preview(connection, statement).to_json()

    # -- syncs ---------------------------------------------------------------
    #
    # One call a person wants made, and where its records land (Proposal 0019
    # §3.1). The call was a "saved request" and the landing a "plan" -- called
    # a sync on the screen -- until 0019 stage 1. One row now, one serialiser,
    # and one set of routes.

    def _sync(
        self, project_id: str, sync: Sync, project: Project,
        cache: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """One sync, with every pointer resolved to a state.

        Never repaired and never dropped. An endpoint that has gone is reported
        as such, with the sync intact, because the value in it is the person's
        intent and that survives the endpoint disappearing. The same for the
        destination: deleting a person's sync because a warehouse was removed
        would be repairing a list by destroying work.
        """
        cache = cache if cache is not None else {}
        state, detail = "ok", None
        endpoint_ref: str | None = None
        if not self._api_exists(sync.api_id):
            state, detail = "api_missing", f"no API {sync.api_id!r} in this workspace"
        else:
            try:
                api = self._cached_api(sync.api_id, cache)
                endpoint_ref = api.endpoint(sync.endpoint_id).ref
            except (WorkbenchError, BenchError) as exc:
                state, detail = "endpoint_missing", str(exc)

        if state == "ok" and sync.target_id:
            api = self._cached_api(sync.api_id, cache)
            if sync.target_id not in {t.id for t in api.targets}:
                # Never silently fall back to the API's own configuration: that
                # would send a request built for one peer to a different host
                # with a different credential.
                state = "target_missing"
                detail = (
                    f"{sync.api_id} no longer declares target {sync.target_id!r}. "
                    f"This sync will not be sent against a different connection by "
                    f"default; choose one deliberately."
                )
        connection_name: str | None = None
        if state == "ok" and not sync.connection_id:
            # A sync calls through a connection (0019 §3.5). One saved before
            # that rule, or whose project has none for its API, is a state
            # to render and not a call to send bare.
            state = "connection_missing"
            detail = (
                f"this sync names no connection to call {sync.api_id!r} through. "
                f"Open the call and choose one under Credential, or add an API "
                f"connection for {sync.api_id!r} to the project"
            )
        if state == "ok" and sync.connection_id:
            try:
                connection = connections_mod.load_connection(
                    self._records(), sync.connection_id
                )
            except ConnectionError_:
                connection = None
            if connection is not None:
                connection_name = connection.name
            if connection is None:
                # Kept, and said, for the reason a vanished destination is.
                state = "connection_missing"
                detail = (
                    f"this sync calls through the connection {sync.connection_id!r}, "
                    f"which no longer exists in this workspace. The selection is "
                    f"kept; choose a credential before running."
                )
            elif not connection.covers(sync.endpoint_id):
                state = "outside_selection"
                detail = (
                    f"connection {sync.connection_id!r} is no longer for "
                    f"{sync.endpoint_id!r}: the operations it is for were narrowed. "
                    f"Widen them on the connection, or choose another credential."
                )

        if state == "ok" and not project.has(sync.api_id):
            state = "not_a_member"
            detail = f"{sync.api_id} is no longer an API in this project"

        destination = self._sync_destination(sync, project)

        # What a person still has to link before running is worth answering
        # here rather than after they press the button: the interface can then
        # say what is missing instead of refusing an action that looked
        # available. Whether the credential actually resolves is deliberately
        # NOT checked: it is a property of this machine rather than of the
        # sync, and answering it would mean reading the secret provider on
        # every project view. A sync with everything linked is ready; a run
        # with no credential reports `blocked` and sends nothing.
        missing: list[str] = []
        if state != "ok":
            missing.append("a call that resolves")
        if sync.destination_id is None:
            missing.append("a destination")
        elif destination.get("state") != "ok":
            missing.append("a destination that resolves")
        if not sync.record_path:
            missing.append("a confirmed record path")
        if not sync.destination_table:
            missing.append("a destination table")

        return {
            "id": sync.id,
            "name": sync.name,
            "description": sync.description,
            "project_id": project_id,
            "api_id": sync.api_id,
            "endpoint_id": sync.endpoint_id,
            "endpoint_ref": endpoint_ref,
            "target_id": sync.target_id,
            "parameters": dict(sync.parameters),
            "headers": dict(sync.headers),
            "accept": sync.accept,
            "body": sync.body,
            "date_window": {
                "start": sync.date_window.start,
                "end": sync.date_window.end,
            },
            "experiments": list(sync.experiments),
            "experiment_config": {k: dict(v) for k, v in sync.experiment_config.items()},
            "connection_id": sync.connection_id,
            "connection_name": connection_name,
            "destination_id": sync.destination_id,
            "record_path": sync.record_path,
            "destination_table": sync.destination_table,
            "notes": sync.notes,
            "destination": destination,
            "state": state,
            "detail": detail,
            "draft": sync.destination_id is None,
            "missing": missing,
            "ready_to_run": not missing,
            "created_at": sync.created_at.isoformat(),
            "updated_at": sync.updated_at.isoformat(),
        }

    def _sync_destination(self, sync: Sync, project: Project) -> dict[str, Any]:
        """The landing half of a sync, resolved to a state."""
        destination: dict[str, Any] = {"destination_id": sync.destination_id}
        if sync.destination_id is None:
            destination |= {"state": "unset", "detail": "no destination selected yet"}
        elif not project.has_destination(sync.destination_id):
            destination |= {
                "state": "not_in_project",
                "detail": (
                    f"{sync.destination_id!r} is not one of this project's destinations"
                ),
            }
        else:
            try:
                found = connections_mod.load_connection(self._records(), sync.destination_id)
                destination |= {"state": "ok", "name": found.name, "type": found.type}
            except ConnectionError_:
                destination |= {
                    "state": "missing",
                    "detail": (
                        f"destination {sync.destination_id!r} is no longer in the "
                        f"workspace. The reference is kept rather than cleared"
                    ),
                }
        return destination

    def sync(self, project_id: str, sync_id: str) -> dict[str, Any]:
        project = self.project(project_id)
        try:
            sync = projects_mod.load_sync(self._records(), project_id, sync_id)
        except ProjectError as exc:
            raise WorkbenchError(str(exc)) from exc
        return self._sync(project_id, sync, project)

    def create_sync(
        self, project_id: str, *, name: str, api_id: str, endpoint_id: str,
        request: RunRequest | None = None, connection_id: str | None = None,
        description: str | None = None,
        destination_id: str | None = None, destination_table: str | None = None,
        record_path: str | None = None, notes: str | None = None, user: Any = None,
    ) -> dict[str, Any]:
        """Persist a call under a name, and where it lands if that is known.

        What is stored is exactly what was typed. The effective request is
        resolved by the planner every time, from the four layers below this
        one, so a default corrected in ``bench.yaml`` corrects this sync too
        instead of leaving a stale copy behind. ``request`` may be absent: a
        sync made from the Syncs screen starts with no overrides, and its
        values are filled in on the endpoint page.
        """
        if not name.strip():
            raise WorkbenchError("a sync needs a name")
        project = self.project(project_id)
        self.endpoint(api_id, endpoint_id)  # refuses a pointer that does not resolve
        self._check_destination_choice(project, destination_id or None)
        # The call goes through a connection (0019 §3.5): the one sent, else
        # the project's one for this operation, else this is refused.
        if request is None:
            request = RunRequest(parameters={}, headers={}, project=project_id,
                                 connection=connection_id)
        elif connection_id and not request.connection:
            request.connection = connection_id
        request.project = project_id
        self._settle_connection(request, api_id, endpoint_id, refuse=True)
        if request.connection:
            connection = self._connection_model(request.connection)
            if not connection.is_api or connection.api_id != api_id:
                raise WorkbenchError(
                    f"connection {request.connection!r} is not an api connection for "
                    f"{api_id!r}"
                )
            if not connection.covers(endpoint_id):
                raise WorkbenchError(
                    f"connection {request.connection!r} is not for {endpoint_id!r}. "
                    f"Widen the selection on the connection, or choose another"
                )
        sync = self._to_sync(
            sync_id="pending", name=name, description=description, api_id=api_id,
            endpoint_id=endpoint_id, request=request, destination_id=destination_id,
            destination_table=destination_table, record_path=record_path, notes=notes,
        )
        try:
            stored = projects_mod.create_sync(
                self._records(), project_id, sync, actor_key=self._holder_key(user)
            )
        except (ProjectError, ValueError) as exc:
            raise WorkbenchError(str(exc)) from exc
        return self._sync(project_id, stored, project)

    #: The fields an update may carry. The call's pointers -- which API, which
    #: endpoint -- are not among them: a sync of a different endpoint is a
    #: different sync, made from that endpoint's page.
    SYNC_FIELDS: frozenset[str] = frozenset({
        "name", "description", "destination_id", "destination_table", "record_path", "notes",
    })

    def update_sync(
        self, project_id: str, sync_id: str, *, request: RunRequest | None = None,
        user: Any = None, **changes: Any,
    ) -> dict[str, Any]:
        """Change a sync in place. What is not sent is not changed.

        Two screens edit a sync: the endpoint page, which sends the call
        (``request``) and perhaps a name, and the sync form, which sends where
        it lands. Neither has to repeat what the other owns, so a field that is
        absent keeps its value. No recorded run is affected.
        """
        unknown = set(changes) - self.SYNC_FIELDS
        if unknown:
            raise WorkbenchError(f"a sync has no field {sorted(unknown)[0]!r}")
        project = self.project(project_id)
        try:
            existing = projects_mod.load_sync(self._records(), project_id, sync_id)
        except ProjectError as exc:
            raise WorkbenchError(str(exc)) from exc
        if "name" in changes and not str(changes["name"] or "").strip():
            raise WorkbenchError("a sync needs a name")
        merged = {
            field: changes.get(field, getattr(existing, field)) for field in self.SYNC_FIELDS
        }
        self._check_destination_choice(project, merged["destination_id"] or None)
        sync = self._to_sync(
            sync_id=existing.id, api_id=existing.api_id, endpoint_id=existing.endpoint_id,
            request=request, existing=existing, created_at=existing.created_at, **merged,
        )
        try:
            stored = projects_mod.update_sync(
                self._records(), project_id, sync, actor_key=self._holder_key(user)
            )
        except (ProjectError, ValueError) as exc:
            raise WorkbenchError(str(exc)) from exc
        return self._sync(project_id, stored, project)

    def delete_sync(self, project_id: str, sync_id: str, user: Any = None) -> dict[str, Any]:
        """Remove a sync. Recorded runs are untouched.

        A run stores what it actually sent; the sync id in its origin is
        provenance of intent and is never dereferenced. So deleting one cannot
        change a single byte of evidence.
        """
        try:
            projects_mod.delete_sync(
                self._records(), project_id, sync_id, actor_key=self._holder_key(user)
            )
        except ProjectError as exc:
            raise WorkbenchError(str(exc)) from exc
        return self.project_detail(project_id)

    @staticmethod
    def _to_sync(
        *, sync_id: str, name: str, api_id: str, endpoint_id: str,
        request: RunRequest | None, description: str | None,
        destination_id: str | None, destination_table: str | None,
        record_path: str | None, notes: str | None, existing: Sync | None = None,
        created_at: Any = None,
    ) -> Sync:
        """What the screens sent, as the thing that gets persisted.

        Two fields of ``RunRequest`` deliberately do not survive the trip.
        ``allow_evaluation`` is a per-act safety decision guarding the
        evaluation corpus, and a persisted one would be a standing bypass of it
        -- the model has no field for it, so this is structural rather than a
        line that could be deleted. ``target`` does survive, because which
        connection a question addresses is part of the question.

        With no ``request``, the call is the existing sync's, or empty: every
        override inherited, which is a valid and common sync.
        """
        call: dict[str, Any]
        if request is not None:
            request.reject_refused_headers()
            if request.connection is None and existing is not None:
                # The endpoint page sends the call it shows; a sync that has
                # a connection keeps it unless another was chosen.
                request.connection = existing.connection_id
            call = {
                "target_id": request.target,
                "parameters": dict(request.parameters),
                "headers": dict(request.headers),
                "accept": request.accept,
                "date_window": DateWindow(start=request.start, end=request.end),
                "experiments": tuple(request.experiments or ()),
                "experiment_config": {
                    k: dict(v) for k, v in (request.experiment_config or {}).items()
                },
                # Which api connection answers this endpoint's requirement, for
                # this call. A reference out of the project; never the
                # configuration and never a credential.
                "connection_id": request.connection,
            }
        elif existing is not None:
            call = {
                "target_id": existing.target_id,
                "parameters": dict(existing.parameters),
                "headers": dict(existing.headers),
                "accept": existing.accept,
                "body": existing.body,
                "date_window": existing.date_window,
                "experiments": existing.experiments,
                "experiment_config": dict(existing.experiment_config),
                "connection_id": existing.connection_id,
            }
        else:
            call = {}
        fields: dict[str, Any] = {
            "id": sync_id,
            "name": str(name).strip(),
            "description": description or None,
            "api_id": api_id,
            "endpoint_id": endpoint_id,
            **call,
            "destination_id": destination_id or None,
            "destination_table": (destination_table or "").strip() or None,
            "record_path": (record_path or "").strip() or None,
            "notes": notes or None,
        }
        if created_at is not None:
            fields["created_at"] = created_at
        return Sync(**fields)

    def run_sync(
        self, project_id: str, sync_id: str, *, mode: str = load_mod.APPEND
    ) -> dict[str, Any]:
        """Make the sync's call and load the result into its destination.

        The whole pipeline, in the only shape the evidence so far supports: one
        request, one extraction, one write, on an explicit request. Every step
        reuses what already exists -- the call goes through ``execute``, which
        means budget, host allowlist, redactor and recorder exactly as any other
        run; the extraction is ``lab.core.paths``; the write is
        ``lab.connections.load.load``.

        What it deliberately is not: incremental, scheduled, retried or
        deduplicated. Phases 3.4-3.7 measured that the evidence needed to do
        those correctly is not available yet, and a load that guesses record
        identity silently duplicates or drops rows.
        """
        project = self.project(project_id)
        # Before anything is read, planned or connected to. A sync run spends a
        # request *and* writes to a warehouse, which is exactly the pair of
        # consequences the lock exists to prevent.
        self._refuse_if_paused(project_id)
        try:
            sync = projects_mod.load_sync(self._records(), project_id, sync_id)
        except ProjectError as exc:
            raise WorkbenchError(str(exc)) from exc

        # Everything the sync needs before anything leaves the machine. Refused
        # up front rather than after a request has been spent.
        if not sync.destination_id:
            raise WorkbenchError(
                f"sync {sync.id!r} has no destination selected, so there is nowhere "
                f"to load into"
            )
        if not project.has_destination(sync.destination_id):
            raise WorkbenchError(
                f"{sync.destination_id!r} is not a destination of project {project_id!r}"
            )
        if not sync.record_path:
            raise WorkbenchError(
                f"sync {sync.id!r} has no record path confirmed. Which records to "
                f"move is your decision, and Forge API will not guess it"
            )
        if not sync.destination_table:
            raise WorkbenchError(f"sync {sync.id!r} names no destination table")

        destination = self._destination_model(sync.destination_id)

        run = self.execute(sync.api_id, sync.endpoint_id, RunRequest(
            parameters=dict(sync.parameters),
            headers=dict(sync.headers),
            accept=sync.accept,
            start=sync.date_window.start,
            end=sync.date_window.end,
            # Only the experiment that fetches the body. A sync is a load, not
            # an investigation, and spending the budget on probes nobody asked
            # for would make running one more expensive than it is.
            experiments=["basic"],
            target=sync.target_id,
            project=project_id,
            sync=sync.id,
            connection=sync.connection_id,
        ))

        # Read back from interactions.jsonl rather than from the run payload:
        # that payload is a *display* projection, which carries a formatted
        # preview string instead of the parsed body. The recorded interaction is
        # the source of truth for what came back -- the same bytes the evidence
        # tree holds, already through the redactor.
        run_dir = self.root / evidence_mod.EVIDENCE_DIRNAME / run["api_id"] / run["run_id"]
        usable = [
            i for i in evidence_mod.read_interactions(run_dir)
            if (i.get("response") or {}).get("json_body") is not None
        ]
        if not usable:
            return {
                "sync_id": sync.id, "run_id": run["run_id"], "api_id": run["api_id"],
                "load": {
                    "status": load_mod.BLOCKED,
                    "loaded": False,
                    "detail": _nothing_to_extract(
                        evidence_mod.read_interactions(run_dir),
                        evidence_mod.read_manifest(run_dir),
                    ),
                    "rows_offered": 0, "rows_loaded": 0,
                    "table": sync.destination_table, "mode": mode,
                },
                "evidence_path": run["evidence_path"],
            }

        interaction = usable[0]
        records = records_at(interaction["response"]["json_body"], sync.record_path)

        result = load_mod.load(
            destination, records,
            table=sync.destination_table,
            mode=mode,
            source_api=sync.api_id,
            source_endpoint=sync.endpoint_id,
            run_id=run["run_id"],
            interaction_id=interaction.get("id"),
            dataset_path=sync.record_path,
        )
        return {
            "sync_id": sync.id,
            "run_id": run["run_id"],
            "api_id": run["api_id"],
            "load": result.to_json(),
            "evidence_path": run["evidence_path"],
        }

    # -- tasks (Proposal 0015 built them; 0019 §3.2 named them) -------------

    def _task(self, project_id: str, task: tasks_mod.Task, project: Project) -> dict[str, Any]:
        """One task, every step's target resolved to a state.

        Same rule as a sync's references: nothing is copied in, and a target
        deleted after the task was made is a state to render -- the picture
        of 0015 §4 shows a line ending in nothing -- not a reason to delete
        somebody's task.
        """
        steps = []
        for step in task.steps:
            runs: dict[str, Any] = {"kind": step.kind, "key": step.runs}
            if step.kind == tasks_mod.SYNC:
                try:
                    sync = projects_mod.load_sync(self._records(), project_id, step.runs)
                    runs |= {
                        "state": "ok", "name": sync.name,
                        "api_id": sync.api_id, "endpoint_id": sync.endpoint_id,
                    }
                except ProjectError:
                    runs |= {
                        "state": "missing",
                        "detail": f"no sync {step.runs!r} in this project",
                    }
            else:
                if tasks_mod.dataset_exists(self._records(), step.runs):
                    runs["state"] = "ok"
                else:
                    runs |= {"state": "missing", "detail": f"no dataset {step.runs!r}"}
            steps.append({
                "id": step.id,
                "runs": runs,
                "for_each": step.for_each,
                "loops": step.loops,
                "bindings": [b.model_dump(mode="python") for b in step.bindings],
                "note": step.note,
            })
        return {
            "id": task.id,
            "name": task.name,
            "description": task.description,
            "notes": task.notes,
            "steps": steps,
            "created_at": task.created_at.isoformat(),
            "updated_at": task.updated_at.isoformat(),
        }

    @staticmethod
    def _plan(
        tasks: Sequence[tasks_mod.Task], task_rows: list[dict[str, Any]],
        syncs: Sequence[Sync], sync_rows: list[dict[str, Any]],
    ) -> list[dict[str, Any]]:
        """The project's ingestion plan: its tasks, in the order they were made.

        One per project and nothing to create (0019 §3.3): the plan *is* the
        tasks. A sync that no task runs is a task of one step -- the owner's
        first answer -- so it is drawn as one here rather than left off a
        list that claims to be everything the project would ingest. Such an
        entry has no task id; ``alone`` says so, and ``sync_id`` says which
        sync it is, so the screen can open the call or start a chain from it.

        Creation order, tasks and lone syncs together: the plan has no
        schedule and no run yet (0015 §5), and until something runs it, the
        order somebody would set is a promise the application could not keep.
        """
        entries: list[tuple[Any, int, dict[str, Any]]] = []
        used: set[str] = set()
        for task, row in zip(tasks, task_rows, strict=True):
            for step in task.steps:
                if step.kind == tasks_mod.SYNC:
                    used.add(step.runs)
            entries.append((task.created_at, 0, {**row, "alone": False, "sync_id": None}))
        for sync, row in zip(syncs, sync_rows, strict=True):
            if sync.id in used:
                continue
            entries.append((sync.created_at, 1, {
                "id": None,
                "alone": True,
                "sync_id": sync.id,
                "name": sync.name,
                "description": sync.description,
                "notes": None,
                "steps": [{
                    "id": sync.id,
                    "runs": {
                        "kind": tasks_mod.SYNC, "key": sync.id, "state": "ok",
                        "name": sync.name, "api_id": sync.api_id,
                        "endpoint_id": sync.endpoint_id,
                    },
                    "for_each": None,
                    "loops": False,
                    "bindings": [],
                    "note": None,
                }],
                # What the sync itself still needs, so the plan says it where
                # the sync is drawn rather than only on the Syncs tab.
                "draft": row["draft"],
                "missing": list(row["missing"]),
                "ready_to_run": row["ready_to_run"],
                "state": row["state"],
                "detail": row["detail"],
                "created_at": row["created_at"],
                "updated_at": row["updated_at"],
            }))
        entries.sort(key=lambda e: (e[0], e[1], e[2]["name"]))
        return [entry for _, _, entry in entries]

    def task(self, project_id: str, task_id: str) -> dict[str, Any]:
        project = self.project(project_id)
        try:
            task = tasks_mod.load_task(self._records(), project_id, task_id)
        except ProjectError as exc:
            raise WorkbenchError(str(exc)) from exc
        return self._task(project_id, task, project)

    def create_task(
        self, project_id: str, config: dict[str, Any], user: Any = None
    ) -> dict[str, Any]:
        project = self.project(project_id)
        task = self._to_task("pending", config)
        try:
            created = tasks_mod.create_task(
                self._records(), project_id, task, actor_key=self._holder_key(user)
            )
        except (ProjectError, ValueError) as exc:
            raise WorkbenchError(str(exc)) from exc
        return self._task(project_id, created, project)

    def update_task(
        self, project_id: str, task_id: str, config: dict[str, Any], user: Any = None
    ) -> dict[str, Any]:
        project = self.project(project_id)
        try:
            existing = tasks_mod.load_task(self._records(), project_id, task_id)
        except ProjectError as exc:
            raise WorkbenchError(str(exc)) from exc
        task = self._to_task(existing.id, config, created_at=existing.created_at)
        try:
            updated = tasks_mod.update_task(
                self._records(), project_id, task, actor_key=self._holder_key(user)
            )
        except (ProjectError, ValueError) as exc:
            raise WorkbenchError(str(exc)) from exc
        return self._task(project_id, updated, project)

    def delete_task(
        self, project_id: str, task_id: str, user: Any = None
    ) -> dict[str, Any]:
        try:
            tasks_mod.delete_task(
                self._records(), project_id, task_id, actor_key=self._holder_key(user)
            )
        except ProjectError as exc:
            raise WorkbenchError(str(exc)) from exc
        return self.project_detail(project_id)

    def seed_example_task(self, project_id: str, user: Any = None) -> dict[str, Any]:
        """The CasePortal chain, into this project, from a button (0017 §4)."""
        project = self.project(project_id)
        example = tasks_mod.EXAMPLE_API
        if self._api_exists(example) and not project.has(example):
            self.add_member(project_id, api_id=example, user=user)
        try:
            tasks_mod.seed_case_portal(self._records(), project_id)
        except (ProjectError, ValueError) as exc:
            raise WorkbenchError(str(exc)) from exc
        return self.project_detail(project_id)

    def resolve_task(self, project_id: str, task_id: str) -> dict[str, Any]:
        """What a task would send, step by step, without sending it (0015 stage 4).

        The existing preview, over a task rather than a request. A bound
        parameter is filled with a placeholder naming the step and the field it
        comes from, so the URL shows *where* a value lands before any value
        exists; a binding that points at a field the earlier step's document
        does not declare is said out loud, because that is the failure this
        whole feature invites and it should be visible before a request is.

        Nothing is counted that cannot be: how many records a loop will follow
        is unknown until the step before it runs, and the only true number is
        the budget it will run into.
        """
        self.project(project_id)  # refuse an unknown project before anything else
        try:
            plan = tasks_mod.load_task(self._records(), project_id, task_id)
        except ProjectError as exc:
            raise WorkbenchError(str(exc)) from exc

        cache: dict[str, Any] = {}
        # Each sync step's endpoint, once resolved, for the steps after it to
        # check their bindings against.
        endpoints_by_step: dict[str, Any] = {}
        steps: list[dict[str, Any]] = []
        problems: list[str] = []

        for position, step in enumerate(plan.steps):
            out: dict[str, Any] = {
                "id": step.id, "kind": step.kind, "runs": step.runs,
                "for_each": None, "bindings": [], "preview": None, "note": step.note,
            }
            source = endpoints_by_step.get(plan.steps[position - 1].id) if position else None

            if step.for_each is not None:
                declared = _declares_path(source, step.for_each) if source else None
                out["for_each"] = {
                    "path": step.for_each,
                    "of_step": plan.steps[position - 1].id,
                    # `None` when the earlier step is not a sync, or did not
                    # resolve: nothing to check against, which is not "wrong".
                    "documented": declared,
                }
                if declared is False:
                    problems.append(
                        f"step {step.id!r} loops over {step.for_each}, which the document "
                        f"of step {plan.steps[position - 1].id!r} does not declare"
                    )

            if step.kind != tasks_mod.SYNC:
                out["preview"] = {
                    "state": "not_resolved",
                    "detail": (
                        "a dataset step runs a query; it builds no request to show, "
                        "and running one is its own proposal"
                    ),
                }
                steps.append(out)
                continue

            try:
                request = projects_mod.load_sync(self._records(), project_id, step.runs)
                api = self._cached_api(request.api_id, cache)
                endpoint = api.endpoint(request.endpoint_id)
            except (ProjectError, WorkbenchError, BenchError) as exc:
                out["preview"] = {"state": "missing", "detail": str(exc)}
                problems.append(f"step {step.id!r} cannot be resolved: {exc}")
                steps.append(out)
                continue
            endpoints_by_step[step.id] = endpoint

            parameter_names = {p.name for p in endpoint.parameters} | set(endpoint.path_variables)
            overrides = dict(request.parameters)
            for binding in step.bindings:
                from_endpoint = endpoints_by_step.get(binding.from_step)
                documented = _declares_path(from_endpoint, binding.path) if from_endpoint else None
                known = binding.into in parameter_names
                out["bindings"].append({
                    "into": binding.into, "from_step": binding.from_step, "path": binding.path,
                    "parameter_known": known, "documented": documented,
                })
                if not known:
                    problems.append(
                        f"step {step.id!r} binds {binding.into!r}, which is not a parameter "
                        f"of {endpoint.ref}"
                    )
                if documented is False:
                    problems.append(
                        f"step {step.id!r} reads {binding.path} from step "
                        f"{binding.from_step!r}, whose document does not declare that field"
                    )
                # The placeholder is the value: the URL then shows where it
                # lands, and the planner stops refusing for want of it.
                overrides[binding.into] = f"{{{binding.from_step}:{binding.path}}}"

            preview = self.preview(request.api_id, request.endpoint_id, RunRequest(
                parameters=overrides, headers=dict(request.headers), accept=request.accept,
                start=request.date_window.start, end=request.date_window.end,
                target=request.target_id, project=project_id, sync=request.id,
                connection=request.connection_id,
            ))
            out["preview"] = {
                "state": "blocked" if preview["blocked"] else "ok",
                "method": preview["method"], "url": preview["url"],
                "full_url": preview["full_url"], "query": preview["query"],
                "blocked": preview["blocked"], "diagnosis": preview.get("diagnosis"),
                "api_id": request.api_id, "endpoint_id": request.endpoint_id,
            }
            if preview["blocked"]:
                said = preview.get("diagnosis") or {}
                problems.append(
                    f"step {step.id!r} would not send: {said.get('sentence') or preview['blocked']}"
                )
            steps.append(out)

        budget = None
        for step in steps:
            api_id = (step.get("preview") or {}).get("api_id")
            if api_id and api_id in cache:
                budget = cache[api_id].spec.budget.max_requests
                break
        return {
            "task_id": plan.id,
            "name": plan.name,
            "steps": steps,
            "problems": problems,
            "sendable": not problems,
            "loops": [s["id"] for s in steps if s["for_each"]],
            "budget_note": (
                f"a looping step runs once per record, and a run stops at the API's "
                f"budget of {budget} requests -- so at most {max(0, budget - 1)} records "
                f"can be followed in one run"
                if budget is not None and any(s["for_each"] for s in steps) else None
            ),
        }

    @staticmethod
    def _to_task(
        task_id: str, config: dict[str, Any], created_at: Any = None
    ) -> tasks_mod.Task:
        """The browser's payload as a task, or the model's own reason it is not one."""
        name = str(config.get("name") or "").strip()
        if not name:
            raise WorkbenchError("a task needs a name")
        fields: dict[str, Any] = {
            "id": task_id,
            "name": name,
            "description": config.get("description") or None,
            "notes": config.get("notes") or None,
            "steps": tuple(config.get("steps") or ()),
        }
        if created_at is not None:
            fields["created_at"] = created_at
        try:
            return tasks_mod.Task(**fields)
        except ValueError as exc:
            raise WorkbenchError(_plain_validation_message(exc)) from exc

    def _check_destination_choice(self, project: Project, destination_id: str | None) -> None:
        """A sync may only choose a destination its project has associated.

        Refused at write time rather than rendered afterwards, unlike a dangling
        reference: choosing from another project's warehouse is not a state that
        can arise by deletion, so allowing it would only let a mistake through.
        """
        if destination_id is None:
            return
        if not project.has_destination(destination_id):
            raise WorkbenchError(
                f"{destination_id!r} is not a destination of project {project.id!r}. "
                f"Add it to the project before a sync can select it"
            )

    def add_project_destination(
        self, project_id: str, destination_id: str, user: Any = None
    ) -> dict[str, Any]:
        self.project(project_id)
        try:
            projects_mod.add_destination(
                self._records(), project_id, destination_id,
                actor_key=self._holder_key(user),
            )
        except ProjectError as exc:
            raise WorkbenchError(str(exc)) from exc
        return self.project_detail(project_id)

    def remove_project_destination(
        self, project_id: str, destination_id: str, user: Any = None
    ) -> dict[str, Any]:
        try:
            projects_mod.remove_destination(
                self._records(), project_id, destination_id,
                actor_key=self._holder_key(user),
            )
        except ProjectError as exc:
            raise WorkbenchError(str(exc)) from exc
        return self.project_detail(project_id)

    def create_project(
        self,
        name: str,
        notes: str | None = None,
        *,
        description: str | None = None,
        tags: tuple[str, ...] = (),
        user: Any = None,
    ) -> dict[str, Any]:
        try:
            project = projects_mod.create_project(
                self._records(), name, description=description, tags=tags, notes=notes,
                actor_key=self._holder_key(user),
            )
        except ProjectError as exc:
            raise WorkbenchError(str(exc)) from exc
        return self.project_detail(project.id)

    def add_member(
        self, project_id: str, *, connection_id: str | None = None,
        api_id: str | None = None, user: Any = None,
    ) -> dict[str, Any]:
        """Add an API connection to a project, or an API by way of one (0019 §3.5).

        By connection: it must exist and be an ``api`` connection; the API is
        the connection's. By API, the convenience the library's *add* button
        keeps: the workspace's connection for that API when there is exactly
        one; when the API declares no authentication and there is none, a
        connection of scheme ``none`` is made and named after the API, because
        there is nothing to get wrong; when it declares a key and there is
        none, the membership is added without a connection and says so --
        which header or parameter carries the key is the person's to say, on
        the connection; when there are several, the choice is refused here
        and made under APIs. A reference; nothing is copied.

        Using an API in a project is holding it, so an API the Store offers is
        put in the caller's library as a side effect, marked as having come in
        through a project. A convenience, and it fails quietly: the membership
        is the act somebody asked for, and it does not depend on the Store.
        """
        project = self.project(project_id)
        if connection_id is not None:
            connection = self._connection_model(connection_id)
            if not connection.is_api or not connection.api_id:
                raise WorkbenchError(
                    f"{connection_id!r} is a {connection.direction!r} connection; a "
                    f"project calls an API through an api connection"
                )
            api_id = connection.api_id
        elif api_id is None:
            raise WorkbenchError("a membership needs a connection_id or an api_id")
        else:
            if not self._api_exists(api_id):
                raise WorkbenchError(f"unknown API {api_id!r}: nothing here has one")
            if not project.has(api_id):
                connection_id = self._connection_for_new_member(api_id, user)
        try:
            projects_mod.add_member(
                self._records(), project_id, api_id, connection_id,
                actor_key=self._holder_key(user),
            )
        except ProjectError as exc:
            raise WorkbenchError(str(exc)) from exc
        if connection_id is not None:
            self._adopt_syncs_without_a_connection(project_id, api_id, connection_id, user)
        with suppress(Exception):
            if self._library_entry(api_id).state == PUBLISHED:
                self.take_listing(api_id, user, origin=store_mod.ORIGIN_PROJECT)
        return self.project_detail(project_id)

    def _adopt_syncs_without_a_connection(
        self, project_id: str, api_id: str, connection_id: str, user: Any
    ) -> None:
        """A sync of this API that names no connection calls through the one
        just added, when it is for the sync's operation.

        The rule the stage-2 migration applied, applied again at the moment
        the connection arrives: a sync saved before the project had one is
        exactly what the person is fixing by adding it, and leaving those
        syncs `connection_missing` would make them fix each by hand.
        """
        try:
            connection = self._connection_model(connection_id)
        except WorkbenchError:
            return
        for sync in projects_mod.load_syncs(self._records(), project_id).syncs:
            if sync.api_id != api_id or sync.connection_id is not None:
                continue
            if not connection.covers(sync.endpoint_id):
                continue
            with suppress(ProjectError, ValueError):
                projects_mod.update_sync(
                    self._records(), project_id,
                    sync.touched(connection_id=connection_id),
                    actor_key=self._holder_key(user),
                )

    def _connection_for_new_member(self, api_id: str, user: Any) -> str | None:
        """The connection a membership added by API takes, or ``None`` for one
        that has to wait for a person. See :meth:`add_member`."""
        found = [
            c for c in connections_mod.load_connections(self._records()).connections
            if c.is_api and c.api_id == api_id
        ]
        if len(found) == 1:
            return found[0].id
        if found:
            raise WorkbenchError(
                f"{api_id!r} has {len(found)} connections here "
                f"({', '.join(c.id for c in found)}); choose which one this project "
                f"calls it through under APIs"
            )
        api = self.api(api_id)
        if api.spec.auth.mode != AuthMode.NONE:
            return None
        try:
            made = connections_mod.create_connection(
                self._records(),
                Connection(
                    id="pending", name=api.spec.name, direction="api", type="api",
                    config={"api": api_id, "auth": "none"},
                    description=f"{api_id} declares no authentication; made when it "
                                f"was added to a project",
                ),
                actor_key=self._holder_key(user),
            )
        except (ConnectionError_, ValueError):
            return None
        return made.id

    def remove_member(self, project_id: str, ref: str, user: Any = None) -> dict[str, Any]:
        """Remove the membership ``ref`` names: a connection id, or the API id
        of one that has no connection yet."""
        try:
            projects_mod.remove_member(
                self._records(), project_id, ref, actor_key=self._holder_key(user)
            )
        except ProjectError as exc:
            raise WorkbenchError(str(exc)) from exc
        return self.project_detail(project_id)

    def _default_connection(
        self, project: Project, api_id: str, endpoint_id: str | None
    ) -> tuple[str | None, str | None]:
        """The connection a call in ``project`` goes through when nobody chose
        one, or why there is not one (0019 §3.5).

        Exactly one of the project's connections for the API that is for the
        operation: that one. None, or several: ``None`` and the sentence that
        says which, because a choice among several is a person's and a
        missing one is a thing to add, and neither is a fallback to send bare.
        """
        if not project.has(api_id):
            return None, (
                f"project {project.id!r} does not call {api_id!r}. Add an API "
                f"connection for it under APIs"
            )
        ids = project.connections_for(api_id)
        if not ids:
            return None, (
                f"project {project.id!r} calls {api_id!r} through no connection yet. "
                f"Add an API connection for it under APIs: the scheme and the key go "
                f"on the connection"
            )
        covering: list[str] = []
        for connection_id in ids:
            try:
                connection = connections_mod.load_connection(self._records(), connection_id)
            except ConnectionError_:
                continue
            if not connection.is_api or connection.api_id != api_id:
                continue
            if endpoint_id is not None and not connection.covers(endpoint_id):
                continue
            if connection.scheme.executable:
                covering.append(connection.id)
        if len(covering) == 1:
            return covering[0], None
        if not covering:
            return None, (
                f"none of the connections project {project.id!r} calls {api_id!r} "
                f"through ({', '.join(ids)}) is for {endpoint_id!r}. Widen one, or add "
                f"another under APIs"
            )
        return None, (
            f"project {project.id!r} calls {api_id!r} through {len(covering)} "
            f"connections ({', '.join(covering)}); choose one under Credential"
        )

    def _settle_connection(
        self, request: RunRequest, api_id: str, endpoint_id: str | None, *, refuse: bool
    ) -> None:
        """Give a project's call the connection it goes through when nobody
        chose one. With ``refuse``, a call that has none is not sent."""
        if request.connection or not request.project:
            return
        project = self.project(request.project)
        chosen, problem = self._default_connection(project, api_id, endpoint_id)
        if chosen is not None:
            request.connection = chosen
        elif refuse and problem:
            raise WorkbenchError(problem)

    # -- adding an API Forge API does not hold yet --------------------
    #
    # Two steps, and the split is the point. `analyse_spec` reads a document and
    # proposes; `create_api_from_draft` writes. Nothing between fetching a
    # specification and a person confirming the configuration touches the
    # corpus, and fetching one grants nothing at runtime.

    def _prune_drafts(self) -> None:
        cutoff = datetime.now(UTC) - timedelta(seconds=DRAFT_TTL_SECONDS)
        for draft_id in [k for k, v in self.drafts.items() if v.created_at < cutoff]:
            del self.drafts[draft_id]

    def _draft_from(
        self, data: bytes, *, media_type: str, uri: str | None, name: str | None
    ) -> dict[str, Any]:
        """Read bytes, propose a configuration, and hold them as a draft.

        The convergence point. A URL and an upload differ only in how the bytes
        were obtained; from here down there is one implementation, so nothing
        about analysis, proposal, review or creation can behave differently
        depending on where a document came from.

        ``uri`` is the URL it was fetched from, or ``None`` for an upload. It is
        the only thing that still distinguishes them, and it exists because a
        fetched document has somewhere to be fetched from again and an uploaded
        one does not.
        """
        try:
            doc = parse_spec(data)
        except DiscoveryError as exc:
            raise WorkbenchError(str(exc)) from exc

        analysis = analyse(doc, spec_url=uri)
        operations = tuple(enumerate_operations(doc))
        display_name = (name or "").strip() or analysis.title or "Untitled API"
        try:
            api_id = free_api_id(self.root, display_name)
        except DiscoveryError as exc:
            raise WorkbenchError(str(exc)) from exc
        proposal = propose_api_config(analysis, api_id=api_id, name=display_name)

        draft = SpecDraft(
            id=secrets.token_urlsafe(12),
            uri=uri,
            data=data,
            media_type=media_type,
            analysis=analysis,
            proposal=proposal,
            created_at=datetime.now(UTC),
            operations=operations,
        )
        self.drafts[draft.id] = draft

        return {
            "draft_id": draft.id,
            # Null for an upload. The interface says "uploaded document" rather
            # than naming a file, because the file's name never left the browser.
            "spec_uri": draft.uri,
            "byte_length": len(data),
            "media_type": media_type,
            "analysis": analysis.to_json(),
            "proposal": proposal.to_json(),
            "operations": [dict(op) for op in operations],
        }

    def analyse_spec(self, url: str, *, name: str | None = None) -> dict[str, Any]:
        """Fetch a specification, read it, and propose a configuration.

        Writes nothing. The result is a draft id plus everything a person needs
        to decide: what the document declares, what is proposed from it, and
        which values are Forge API's defaults rather than the provider's.
        """
        self._prune_drafts()
        try:
            data, media_type = fetch_spec(url)
        except DiscoveryError as exc:
            raise WorkbenchError(str(exc)) from exc
        return self._draft_from(
            data, media_type=media_type, uri=url.strip(), name=name
        )

    def analyse_upload(self, data: bytes, *, name: str | None = None) -> dict[str, Any]:
        """Read an uploaded specification. Exactly the same path, minus the fetch.

        The media type is sniffed from the bytes rather than taken from a
        filename, so nothing about the uploader's machine is needed to read the
        document — and nothing about it can therefore end up recorded.
        """
        self._prune_drafts()
        if not data:
            raise WorkbenchError("the uploaded file is empty")
        if len(data) > MAX_SPEC_BYTES:
            raise WorkbenchError(
                f"the uploaded file is {len(data):,} bytes, over the "
                f"{MAX_SPEC_BYTES:,} byte limit for a specification"
            )
        return self._draft_from(
            data, media_type=sniff_media_type(data), uri=None, name=name
        )

    def discard_draft(self, draft_id: str) -> dict[str, Any]:
        self.drafts.pop(draft_id, None)
        return {"discarded": draft_id}

    def create_api_from_draft(
        self,
        draft_id: str,
        *,
        config: dict[str, Any],
        project: str | None = None,
        selected_endpoints: list[str] | None = None,
        user: Any = None,
    ) -> dict[str, Any]:
        """Create the API from a reviewed proposal, and add it to a project.

        Membership is added *last* and only on success. A project pointing at an
        API that failed halfway through creation is precisely the state §6 of
        the brief rules out, and ordering is the cheapest way to make it
        unreachable.
        """
        self._prune_drafts()
        draft = self.drafts.get(draft_id)
        if draft is None:
            raise WorkbenchError(
                "this draft has expired or was already used. Analyse the specification "
                "again — nothing was created."
            )
        if project is not None:
            self.project(project)  # refuse an unknown project before writing

        # The security boundary is confirmed by a person, not defaulted into
        # existence. Without this the flow would turn "somebody pasted a URL"
        # into "Forge API may call these hosts", which is the exact
        # conversion §3 exists to prevent.
        if not config.get("approved_hosts"):
            raise WorkbenchError(
                "the allowed hosts have not been approved. Nothing is created until the "
                "hosts this API may contact at runtime are confirmed."
            )

        api_config = self._api_config_from_draft(draft, config)
        server = config.get("server") or api_config.base_url
        try:
            result = self._stage_api(lambda stage: create_api(
                root=stage,
                config=api_config,
                spec_bytes=draft.data,
                spec_uri=draft.uri,
                media_type=draft.media_type,
                server=server,
            ), user=user)
        except DiscoveryError as exc:
            raise WorkbenchError(str(exc)) from exc

        disabled = self._write_endpoint_selection(
            result.api_id, draft.operations, selected_endpoints
        )
        self.drafts.pop(draft_id, None)

        added_to: str | None = None
        if project is not None:
            # Through the same door the APIs tab uses, so the new API enters
            # the project the way §3.5 says: through the connection it can
            # have -- a `none` one made for an API that declares no
            # authentication, a membership still needing one otherwise.
            self.add_member(project, api_id=result.api_id, user=user)
            added_to = project

        return {
            "api_id": result.api_id,
            "name": result.name,
            "endpoint_count": result.endpoint_count,
            "artifact_id": result.artifact_id,
            "spec_uri": result.spec_uri,
            "server": result.server,
            "warnings": result.warnings,
            "project": added_to,
            "disabled_count": len(disabled),
            "api": self._catalog_entry(self.api(result.api_id)),
            # What the API screen would say a second from now, said here. The
            # person has just pressed Create; the next thing they want to know
            # is what will not send, and why, and they should not have to go
            # and look for it (Proposal 0016 §8.2).
            "diagnosis": self._surface_diagnosis(self.surface(result.api_id)),
        }

    @staticmethod
    def _api_config_from_draft(draft: SpecDraft, config: dict[str, Any]) -> ApiConfig:
        """A reviewed proposal as the configuration it means. One reading, two callers."""
        hosts = tuple(
            h.strip() for h in (config.get("allowed_hosts") or []) if str(h).strip()
        )
        try:
            return ApiConfig(
                api_id=api_slug(str(config.get("api_id") or draft.proposal.api_id.value)),
                name=str(config.get("name") or draft.proposal.name.value),
                provider=str(config.get("provider") or draft.proposal.provider.value),
                base_url=str(config.get("base_url") or "").strip(),
                allowed_hosts=hosts,
                tier=str(config.get("tier") or draft.proposal.tier.value),
                auth_mode=str(config.get("auth_mode") or "none"),
                auth_secret_ref=(config.get("auth_secret_ref") or None),
                auth_header_name=(config.get("auth_header_name") or None),
                auth_query_param=(config.get("auth_query_param") or None),
                auth_required=bool(config.get("auth_required", False)),
                max_requests=int(config.get("max_requests") or 20),
                min_interval_seconds=float(config.get("min_interval_seconds") or 1.0),
                api_version=draft.analysis.api_version,
                notes=(config.get("notes") or None),
            )
        except (TypeError, ValueError) as exc:
            raise WorkbenchError(f"the configuration is not usable: {exc}") from exc

    # -- saying what is wrong before the API exists (Proposal 0016 §8) ------

    def check_draft(
        self,
        draft_id: str,
        *,
        config: dict[str, Any],
        selected_endpoints: list[str] | None = None,
    ) -> dict[str, Any]:
        """What this configuration would leave unsendable, before Create is pressed.

        Two halves, and neither sends a request.

        The **surface** is §8.2: the same import Create would run, into a
        scratch directory that is thrown away, and the same funnel the API
        screen computes over it -- so the sentences on the review screen and
        the sentences on the API screen a second later are one computation.

        The **findings** are §8.3: inconsistencies between the fields on the
        review screen, decidable from the screen alone, each of which would
        otherwise become a block reason after creation instead of a sentence
        before it.

        The hosts need not be approved to check. Checking is reading; approving
        is the person's act, and it stays theirs.
        """
        import tempfile  # noqa: PLC0415

        self._prune_drafts()
        draft = self.drafts.get(draft_id)
        if draft is None:
            raise WorkbenchError(
                "this draft has expired or was already used. Analyse the specification "
                "again — nothing was created."
            )
        api_config = self._api_config_from_draft(draft, config)
        server = config.get("server") or api_config.base_url
        findings = self._consistency_findings(api_config, draft)

        surface: dict[str, Any] | None = None
        blocked_by_config = any(f["tone"] == "blocked" for f in findings)
        if not blocked_by_config:
            with tempfile.TemporaryDirectory(prefix="forge-api-check-") as scratch:
                stage = Path(scratch)
                try:
                    create_api(
                        root=stage, config=api_config, spec_bytes=draft.data,
                        spec_uri=draft.uri, media_type=draft.media_type, server=server,
                    )
                    staged = load_bench_api(stage, api_config.api_id)
                except (DiscoveryError, BenchError) as exc:
                    raise WorkbenchError(str(exc)) from exc
                surface = self._surface_diagnosis(api_surface(
                    stage, staged,
                    only=set(selected_endpoints) if selected_endpoints is not None else None,
                ))

        return {
            "draft_id": draft_id,
            "findings": findings,
            "surface": surface,
            "sentence": (
                "This configuration cannot be created as it is; see below."
                if blocked_by_config
                else (surface or {}).get("sentence", "")
            ),
        }

    @staticmethod
    def _surface_diagnosis(surface: dict[str, Any]) -> dict[str, Any]:
        """The part of a funnel a person about to press Create needs, with a sentence."""
        total = surface["imported"]
        blocked = surface["blocked"]
        if not total:
            sentence = "No endpoints would be created, so nothing can be said about sending."
        elif not blocked:
            sentence = (
                f"With this configuration, every one of the {total} endpoints can be "
                f"sent. Whether the provider answers is the test's question, not this one."
            )
        else:
            sentence = (
                f"With this configuration, {blocked} of {total} endpoints will not be "
                f"sendable."
            )
        return {
            "sentence": sentence,
            "imported": total,
            "constructible": surface["constructible"],
            "blocked": blocked,
            "blocked_diagnosis": surface["blocked_diagnosis"],
        }

    @staticmethod
    def _consistency_findings(
        api_config: ApiConfig, draft: SpecDraft | None
    ) -> list[dict[str, Any]]:
        """§8.3: the fields on the review screen, read against each other.

        Every finding is the shape ``lab.bench.diagnosis`` renders -- a
        sentence, a fix, who can fix it -- and every one is a flag. None of
        them repairs anything: the person edits the field, Forge API does not.
        """
        from urllib.parse import urlsplit  # noqa: PLC0415

        from lab.bench.diagnosis import AUDIENCE_LABEL, Audience  # noqa: PLC0415
        from lab.discover.analysis import SUPPORT_SUPPORTED  # noqa: PLC0415

        def finding(reason: str, tone: str, sentence: str, fix: str,
                    audience: Audience = Audience.OPERATOR) -> dict[str, Any]:
            return {
                "reason": reason, "tone": tone, "sentence": sentence, "fix": fix,
                "audience": str(audience), "audience_label": AUDIENCE_LABEL[audience],
                "subjects": [],
            }

        out: list[dict[str, Any]] = []
        parts = urlsplit(api_config.base_url) if api_config.base_url else None
        base_host = (parts.netloc or "").lower() if parts else ""

        # -- the base URL itself --------------------------------------------
        if not api_config.base_url:
            out.append(finding(
                "base_url_missing", "blocked",
                "There is no base URL, so every endpoint would block with no address "
                "to send to.",
                "Supply the root of the API. The document did not say where it lives, "
                "so this is a question for whoever publishes it.",
                Audience.PROVIDER,
            ))
        elif parts is not None and (parts.scheme not in ("http", "https") or not base_host):
            out.append(finding(
                "base_url_malformed", "blocked",
                f"The base URL {api_config.base_url!r} has no scheme or no host, so the "
                f"planner would refuse every endpoint with no_server.",
                "Write it in full: https://host/path.",
            ))

        # -- the base URL against the allowed hosts ------------------------
        hosts = {h.lower() for h in api_config.allowed_hosts}
        if base_host and hosts and base_host not in hosts:
            out.append(finding(
                "base_url_not_allowed", "blocked",
                f"The base URL points at {base_host}, which is not among the hosts you "
                f"are approving ({', '.join(sorted(hosts))}). Every endpoint would block "
                f"with host_not_allowed.",
                "Either is fine; both cannot be. Add the host to the allowed list, or "
                "point the base URL at one of them.",
            ))
        if base_host and not hosts:
            out.append(finding(
                "no_allowed_hosts", "blocked",
                "No host is allowed, so no request could be sent anywhere.",
                f"Approve {base_host} if that is where the API answers.",
            ))

        # -- the document's own host as the base URL -----------------------
        if draft is not None and draft.uri and base_host and not draft.analysis.servers:
            spec_host = (urlsplit(draft.uri).netloc or "").lower()
            if spec_host and spec_host == base_host:
                out.append(finding(
                    "base_url_from_document_host", "warn",
                    f"The document declares no servers, and the base URL is {base_host} — "
                    f"the host the document itself was fetched from. If that host serves "
                    f"documentation rather than the API, every request will 404.",
                    "Check the provider's documentation for the API's root. This is "
                    "flagged, not refused: some providers do serve both from one host.",
                    Audience.PROVIDER,
                ))

        # -- authentication -------------------------------------------------
        if api_config.auth_mode != str(AuthMode.NONE):
            auth = AuthConfig(
                mode=AuthMode(api_config.auth_mode),
                secret_ref=api_config.auth_secret_ref,
                header_name=api_config.auth_header_name or "Authorization",
                query_param=api_config.auth_query_param or "api_key",
            )
            state = auth.credential()
            if state.status is SecretStatus.ABSENT:
                out.append(finding(
                    "credential_absent", "warn",
                    f"This API will require a credential, and nothing is stored at "
                    f"{auth.ref or 'the reference it names'}. Until one is, every "
                    f"endpoint will block with missing_credentials.",
                    "You can create the API now and add the key afterwards; nothing "
                    "sends until then. If you do not hold the key, this is a request to "
                    "whoever owns the account with the provider.",
                ))
            elif state.status is SecretStatus.UNRESOLVED:
                out.append(finding(
                    "credential_unresolved", "warn",
                    f"Whether a credential exists at {auth.ref or 'the reference'} could "
                    f"not be determined — the credential store did not answer. That is "
                    f"unknown, not absent.",
                    "Ask whoever runs the secret store why it cannot be reached. Do not "
                    "add a key on the strength of this message: one may already be there.",
                    Audience.PLATFORM,
                ))
        elif draft is not None and draft.analysis.schemes and not any(
            s.support == SUPPORT_SUPPORTED for s in draft.analysis.schemes
        ):
            names = ", ".join(f"{s.name} ({s.type})" for s in draft.analysis.schemes)
            out.append(finding(
                "scheme_unsupported", "warn",
                f"The document declares authentication this build cannot present "
                f"({names}), so requests will be sent without a credential.",
                "A 401 or 403 on every endpoint in the test is then the expected "
                "result, not a bug. Whoever holds the account may be able to issue a "
                "token this build can carry as a header.",
                Audience.ACCOUNT,
            ))

        return out

    # -- home ---------------------------------------------------------------

    def run_history(self, days: int = 30) -> list[dict[str, Any]]:
        """Runs per day, oldest first, with how each ended.

        Read from the `run` rows rather than from the evidence tree: the rows
        are what the mirror keeps and what a second replica can see, and
        counting directories would answer for one machine.

        Every day in the window is returned, including the empty ones. A chart
        that skipped them would draw a busy fortnight and a quiet one as the
        same picture, which is the opposite of what somebody opens it for.
        """
        from datetime import timedelta  # noqa: PLC0415

        today = datetime.now(UTC).date()
        window = [today - timedelta(days=n) for n in range(days - 1, -1, -1)]
        buckets = {day: {"ok": 0, "failed": 0} for day in window}

        try:
            from sqlalchemy import select  # noqa: PLC0415

            from lab.db.models import Run  # noqa: PLC0415

            records = self._records()
            with records.session() as session:
                rows = session.execute(
                    select(Run.started_at, Run.status)
                    .filter_by(workspace_id=records.workspace_id)
                ).all()
        except Exception:  # pragma: no cover - a chart must not break the screen
            rows = []

        for started_at, status in rows:
            if started_at is None:
                continue
            day = started_at.date()
            bucket = buckets.get(day)
            if bucket is None:
                continue
            bucket["failed" if status in {"failed", "cancelled"} else "ok"] += 1

        return [
            {"date": day.isoformat(), "ok": counts["ok"], "failed": counts["failed"]}
            for day, counts in ((d, buckets[d]) for d in window)
        ]

    def workspace_summary(self) -> dict[str, Any]:
        """Which workspace this is, and what kind of place it is.

        ``platform`` is the distinction the interface needs and the schema
        already had: power over the estate is a property of the *account*
        (``platform_role``), never of a workspace. A workspace does not become
        privileged by being named one — see `lab.access.permissions`, where the
        two capability sets are deliberately separate enums so that one cannot
        satisfy the other.
        """
        from sqlalchemy import select  # noqa: PLC0415

        from lab.db.models import Workspace  # noqa: PLC0415

        try:
            records = self._records()
            with records.session() as session:
                row = session.execute(
                    select(Workspace).filter_by(id=records.workspace_id)
                ).scalar_one_or_none()
            if row is None:
                return {"id": None, "name": self.root.name, "slug": None}
            return {"id": row.id, "name": row.name, "slug": row.slug}
        except Exception:  # pragma: no cover - no database configured
            return {"id": None, "name": self.root.name, "slug": None}

    def rename_workspace(self, name: str, user: Any = None) -> dict[str, Any]:
        """Give this workspace a name a person chose.

        The default is the directory it was found in, which is honest and
        reads badly: "storage-scaling-strategy-d8a22f" tells somebody what
        folder they are in rather than what they are working on.

        **A name grants nothing.** It is tempting to read a well-named
        workspace as a privileged one -- and the schema refuses that on
        purpose: what somebody may do to the *estate* of workspaces is a
        ``platform_role`` on their account, and `lab.access.permissions` keeps
        the two capability sets in separate enums precisely so that one cannot
        satisfy the other. Naming a workspace "Central Command" makes it no
        more powerful than naming it "test".
        """
        from sqlalchemy import select  # noqa: PLC0415

        from lab.db.audit import UPDATED, record_change, resolve_user_id  # noqa: PLC0415
        from lab.db.models import Workspace  # noqa: PLC0415

        wanted = str(name or "").strip()
        if not wanted:
            raise WorkbenchError("a workspace needs a name")
        if len(wanted) > 120:
            raise WorkbenchError("a workspace name is at most 120 characters")

        records = self._records()
        with records.session() as session:
            row = session.execute(
                select(Workspace).filter_by(id=records.workspace_id)
            ).scalar_one_or_none()
            if row is None:
                raise WorkbenchError("this workspace is not in the database")
            before, row.name = row.name, wanted
            actor = resolve_user_id(session, self._holder_key(user))
            session.flush()
            if before != wanted:
                record_change(
                    session, workspace_id=records.workspace_id,
                    object_type="workspace", action=UPDATED, actor_user_id=actor,
                    actor_key=self._holder_key(user), object_id=row.id,
                    object_key=row.slug, before={"name": before},
                    after={"name": wanted},
                )
        return self.workspace_summary()

    def workspaces(self, user: Any = None) -> dict[str, Any]:
        """Every workspace this person may enter, and which one they are in.

        A membership is what lets somebody in (Proposal 0013 §5.4), so this is
        that list. With no account it is the one workspace this directory has,
        which is the honest answer for a laptop rather than an empty picker.
        """
        from sqlalchemy import select  # noqa: PLC0415

        from lab.db.audit import resolve_user_id  # noqa: PLC0415
        from lab.db.models import Workspace, WorkspaceMember  # noqa: PLC0415

        records = self._records()
        current = records.workspace_id
        with records.session() as session:
            actor = resolve_user_id(session, self._holder_key(user))
            if actor is None:
                rows = session.execute(
                    select(Workspace).filter_by(id=current)
                ).scalars().all()
            else:
                rows = session.execute(
                    select(Workspace)
                    .join(WorkspaceMember, WorkspaceMember.workspace_id == Workspace.id)
                    .filter(WorkspaceMember.user_id == actor)
                    .order_by(Workspace.name)
                ).scalars().all()
        return {
            "current": current,
            "workspaces": [
                {"id": w.id, "name": w.name, "slug": w.slug, "current": w.id == current}
                for w in rows
            ],
        }

    def home(self) -> dict[str, Any]:
        """The workspace in one screen: what exists, what is wrong, what happened.

        Three questions, in that order, and the middle one is why this screen is
        worth building at all.

        *What exists* is a set of counts, and on its own it is a dashboard --
        pleasant and not very useful. *What is wrong* is the part that changes
        what somebody does next: a credential the machine cannot reach, a
        destination half configured, a project pointing at an API that is no
        longer in the corpus. Every one of those is invisible from the area
        screens until you open the exact row it lives on, and each is a run that
        will fail later rather than a mistake that is caught now.

        And it is scoped to what somebody actually committed to. An API sitting
        in the workspace that no project references is inventory, not an
        outstanding task, and flagging it turns the middle question back into a
        dashboard: a list nobody reads because most of it was never anybody's
        work. Credentials, connections and project load errors are not scoped
        this way, because each of those is already something somebody set up.

        Nothing here is a new fact. Every item is read through the same call the
        area that owns it uses -- ``projects``, ``catalog``, ``secrets``,
        destinations, profiles -- so this screen cannot develop its own opinion
        about the workspace, and a state repaired elsewhere disappears from here
        without anything being told.

        And it costs one corpus read: the :class:`BenchApi` cache is threaded
        through ``projects`` and the catalog loop, because a landing page that
        parsed Elexon's 318 endpoint files twice would be the slowest screen in
        the instrument.
        """
        cache: dict[str, Any] = {}
        projects = self.projects(cache=cache)
        loaded_connections = connections_mod.load_connections(self._records())
        # The home screen counts the writing half, which is what "destinations"
        # meant before the two merged.
        destinations = [
            c for c in loaded_connections.connections if c.direction == DESTINATION
        ]
        inventory = self.secrets()

        attention: list[dict[str, Any]] = []

        def flag(severity: str, title: str, detail: str, view: str, **where: Any) -> None:
            attention.append(
                {"severity": severity, "title": title, "detail": detail,
                 "view": view, **where}
            )

        # -- the corpus ------------------------------------------------------
        #
        # Counted over every API in the workspace; *flagged* only for the ones a
        # project references. Taking ten APIs from the Store to look at later is
        # not ten pieces of outstanding work, and a screen that says it is teaches
        # people to stop reading it. What nobody put in a project is inventory,
        # and the Inventory strip below is where inventory is counted.
        referenced: dict[str, list[str]] = {}
        for project in projects:
            for member in project.get("apis", []):
                referenced.setdefault(member["api_id"], []).append(project["name"])

        endpoint_total = 0
        run_total = 0
        apis: list[dict[str, Any]] = []
        for api_id in self.api_ids():
            try:
                api = self._cached_api(api_id, cache)
            except WorkbenchError as exc:
                if api_id in referenced:
                    flag("blocked", f"{api_id} does not load", str(exc),
                         "apis", api_id=api_id)
                apis.append({"id": api_id, "error": str(exc)})
                continue
            runs = evidence_mod.run_dirs(self.root, api_id)
            endpoint_total += len(api.endpoints)
            run_total += len(runs)
            credential = self._credential(api)
            apis.append({
                "id": api_id,
                "name": api.spec.name,
                "provider": api.spec.provider,
                "endpoint_count": len(api.endpoints),
                "run_count": len(runs),
                "auth": credential,
            })
            if not api.endpoints and (users := referenced.get(api_id)):
                flag("warn", f"{api.spec.name} has no endpoints",
                     f"the specification has not been imported yet, so nothing in "
                     f"this API can be called. Referenced by: {', '.join(users)}.",
                     "apis", api_id=api_id)

        # -- credentials -----------------------------------------------------
        #
        # Two states, two different next actions, and the whole reason the
        # tri-state exists: `absent` sends somebody to create a secret,
        # `unresolved` sends them to fix a credential, a network or an SDK.
        def committed(row: dict[str, Any]) -> bool:
            # A reference somebody declared or a connection somebody made is
            # theirs. One that only an unused API names is inventory, like the
            # API -- the Store put it here, and nobody has asked for it yet.
            for u in row["used_by"]:
                if u["kind"] in ("connection", "declared"):
                    return True
                if u["kind"] in ("api", "target") and u["name"].split(" · ")[0] in referenced:
                    return True
            return False

        for row in inventory["secrets"]:
            if not committed(row):
                continue
            used = ", ".join(f"{u['kind']} {u['name']}" for u in row["used_by"][:3])
            if row["status"] == str(SecretStatus.ABSENT):
                flag("blocked", f"no credential at {row['ref']}",
                     f"{row['detail']} Used by: {used or 'nothing yet'}.", "secrets",
                     ref=row["ref"])
            elif row["status"] == str(SecretStatus.UNRESOLVED):
                flag("warn", f"{row['ref']} could not be checked",
                     f"{row['detail']} Used by: {used or 'nothing yet'}.", "secrets",
                     ref=row["ref"])
            if row.get("redaction_risk"):
                flag("blocked", f"{row['ref']} is too short to redact",
                     "the value behind this reference is shorter than the redactor "
                     "will register, so it would be written into evidence verbatim",
                     "secrets", ref=row["ref"])

        # -- connections, projects -------------------------------------------
        # Both directions, not only the writing half: a source that cannot run a
        # query blocks every dataset on it, which is exactly the kind of thing
        # this screen exists to surface before somebody discovers it mid-run.
        for connection in loaded_connections.connections:
            if missing := connection.missing_config:
                flag("warn", f"{connection.name} is not configured",
                     f"still needed before a connection can be attempted: "
                     f"{', '.join(missing)}", "connections",
                     connection_id=connection.id)
            elif not connection.secret_ref:
                flag("warn", f"{connection.name} has no credential",
                     "names no password reference, so there is nothing to present "
                     "when connecting", "connections", connection_id=connection.id)

        for project in projects:
            if project.get("error"):
                flag("blocked", f"{project['name']} does not load",
                     project["error"], "projects", project_id=project["id"])
                continue
            for member in project.get("apis", []):
                if member["state"] in {"missing", "invalid"}:
                    flag("warn", f"{project['name']} references {member['api_id']}",
                         f"that API is {member['state']} in Forge API; the "
                         f"project keeps the reference", "projects",
                         project_id=project["id"])

        for label, errors, view in (
            ("A connection file could not be read", loaded_connections.errors,
             "connections"),
            ("A declared secret file could not be read", inventory["errors"], "secrets"),
        ):
            for error in errors:
                flag("blocked", label, error, view)

        return {
            "root": str(self.root),
            "counts": {
                "projects": len([p for p in projects if not p.get("error")]),
                "apis": len(apis),
                "endpoints": endpoint_total,
                "runs": run_total,
                "syncs": sum(p.get("sync_count", 0) for p in projects),
                # Both halves and the writing half. `destinations` stays because
                # it answers a question somebody still asks — how much of this
                # workspace can be written to — and it is not the same number as
                # how many systems Forge API can reach.
                "connections": len(loaded_connections.connections),
                "destinations": len(destinations),
                "secrets": len(inventory["secrets"]),
                "declared_secrets": len(inventory["declared"]),
            },
            # What has actually been happening, by day. A count is orientation;
            # a shape is a question — a flat week after a busy one is something
            # somebody wants to know, and no number on this screen said it.
            "activity": self.run_history(),
            "workspace": self.workspace_summary(),
            "credentials": {
                state: len([r for r in inventory["secrets"] if r["status"] == state])
                for state in (str(s) for s in SecretStatus)
            },
            # Ordered so what blocks a run is above what merely needs attention,
            # and stable within a severity: this list is read top-down, and a
            # redraw that reshuffles it makes it unreadable.
            "attention": sorted(attention, key=lambda a: (a["severity"] != "blocked",)),
            "recent_runs": self.recent_runs(limit=8),
            "projects": projects,
            "apis": apis,
        }

    def recent_runs(self, *, limit: int = 8, per_api: int = 8) -> list[dict[str, Any]]:
        """The newest runs across every API, with who asked for each.

        Read out of the evidence tree, like ``project_runs``, and bounded twice:
        the newest ``per_api`` directories per API are considered at all, and the
        merged list is cut to ``limit``. A landing page must not get slower every
        time somebody runs something.
        """
        rows: list[dict[str, Any]] = []
        for api_id in self.api_ids():
            for run_dir in evidence_mod.run_dirs(self.root, api_id)[-per_api:]:
                manifest = evidence_mod.read_manifest(run_dir)
                bench = manifest.get("bench") or {}
                origin = bench.get("origin") or {}
                rows.append({
                    "api_id": api_id,
                    "run_id": run_dir.name,
                    "started_at": manifest.get("started_at"),
                    "request_count": manifest.get("request_count", 0),
                    "dry_run": bench.get("dry_run", False),
                    # A run recorded before origins existed carries none. That is
                    # unknown, and rendered as unknown -- not as "nobody".
                    "project": origin.get("project"),
                    # `saved_request` is the word a manifest written before
                    # 0019 uses for the same thing.
                    "sync": origin.get("sync") or origin.get("saved_request"),
                })
        rows.sort(key=lambda r: (r["started_at"] or "", r["run_id"]), reverse=True)
        return rows[:limit]

    # -- accounts and roles -------------------------------------------------
    #
    # Forge API reads accounts and writes them; it never reads a password.
    # Signing in lives in `lab.access.session`, which is the only module that
    # resolves the reference an account names -- the same separation the rest of
    # this file keeps for an API's credential.

    def access(self) -> dict[str, Any]:
        """Who may sign in, and whether signing in is required at all.

        ``enabled`` is derived rather than configured: authentication is on
        exactly when an account exists. A flag beside the accounts could disagree
        with them, and the disagreement that matters -- flag off, accounts
        present -- is an open door somebody believes is shut.
        """
        loaded = access_mod.load_users(self.root)
        return {
            "enabled": loaded.enabled,
            "users": [
                {
                    **u.to_json(),
                    # Whether this machine can reach the password *right now*,
                    # through the same status call every credential surface uses.
                    # Without it, "I declared an account and cannot sign in" is
                    # invisible: the account is fine and the environment is not,
                    # and only one of those two is worth looking at.
                    "credential": AuthConfig(
                        secret_ref=u.password_ref, mode=AuthMode.BEARER
                    ).credential().to_json(),
                }
                for u in loaded.users
            ],
            "roles": sorted(ROLES),
            "errors": list(loaded.errors),
        }

    # -- seats and invitations (Proposal 0017 §2) --------------------------

    def _organisation_of_workspace(self, session: Any) -> tuple[int, int]:
        """This request's workspace and the organisation it belongs to."""
        from lab.db.models import Workspace  # noqa: PLC0415

        workspace_id = self._records().workspace_id
        workspace = session.get(Workspace, workspace_id)
        if workspace is None or workspace.organisation_id is None:
            raise WorkbenchError("this workspace belongs to no organisation, so it has no seats")
        return workspace.organisation_id, workspace_id

    def seats(self) -> dict[str, Any]:
        """Who holds a seat here, and the invitations still open."""
        from sqlalchemy import select  # noqa: PLC0415

        from lab.access import tenants  # noqa: PLC0415
        from lab.db.models import Invitation  # noqa: PLC0415

        with self._records().session() as session:
            organisation_id, _ = self._organisation_of_workspace(session)
            seating = tenants.seats(session, organisation_id)
            pending = [
                {
                    "email": i.email, "role": i.role,
                    "expires_at": i.expires_at.isoformat(),
                    "created_at": i.created_at.isoformat(),
                }
                for i in session.execute(
                    select(Invitation)
                    .filter_by(organisation_id=organisation_id, accepted_at=None)
                    .order_by(Invitation.created_at)
                ).scalars()
            ]
        return {**seating.to_json(), "invitations": pending}

    def invite_member(
        self, email: str, role: str, *, user: Any = None, days: int = 14
    ) -> dict[str, Any]:
        """A seat spoken for, or a sentence saying there is none.

        The token comes back to the caller once, as `tenant create` prints it,
        and is not stored: whoever invited hands it over. Sending it is the
        mail step of Proposal 0016 §7.3, not this.
        """
        from lab.access import tenants  # noqa: PLC0415

        with self._records().session() as session:
            organisation_id, workspace_id = self._organisation_of_workspace(session)
            try:
                invited = tenants.invite(
                    session, organisation_id=organisation_id, workspace_id=workspace_id,
                    email=email, role=role,
                    invited_by_id=_db_user_id(user), actor=self._holder_key(user), days=days,
                )
            except tenants.TenantError as exc:
                raise WorkbenchError(str(exc)) from exc
            seating = tenants.seats(session, organisation_id).to_json()
        return {
            "email": invited.email,
            "role": invited.role,
            "expires_at": invited.expires_at.isoformat(),
            # Once. It is a bearer credential for one seat; hand it to that person.
            "token": invited.token,
            "accept_path": f"/api/invitations/{invited.token}",
            "seats": seating,
        }

    def create_user(self, config: dict[str, Any]) -> dict[str, Any]:
        """Declare an account. Takes a password *reference*, never a password."""
        try:
            user = User(
                id="pending",
                name=str(config.get("name") or "").strip(),
                role=str(config.get("role") or "user"),
                password_ref=str(config.get("password_ref") or "").strip(),
                email=(config.get("email") or None),
                description=(config.get("description") or None),
                notes=(config.get("notes") or None),
            )
        except Exception as exc:
            raise WorkbenchError(str(exc)) from exc
        if not user.name:
            raise WorkbenchError("an account needs a name")
        try:
            return access_mod.create_user(self.root, user).to_json()
        except AccessError as exc:
            raise WorkbenchError(str(exc)) from exc

    def update_user(self, user_id: str, config: dict[str, Any]) -> dict[str, Any]:
        try:
            existing = access_mod.load_user(self.root, user_id)
            updated = existing.touched(
                name=str(config.get("name") or existing.name).strip(),
                role=str(config.get("role") or existing.role),
                password_ref=str(
                    config.get("password_ref") or existing.password_ref
                ).strip(),
                email=(config.get("email") or None),
                description=(config.get("description") or None),
                notes=(config.get("notes") or None),
            )
            return access_mod.update_user(self.root, updated).to_json()
        except AccessError as exc:
            raise WorkbenchError(str(exc)) from exc
        except Exception as exc:
            raise WorkbenchError(str(exc)) from exc

    def delete_user(self, user_id: str) -> dict[str, Any]:
        """Remove an account. Deleting the last one turns authentication off.

        Said plainly in the response rather than prevented. Refusing to delete
        the last account is how somebody gets locked out of a tool running on
        their own laptop, and Forge API states which mode it is in on every
        screen anyway.
        """
        try:
            access_mod.delete_user(self.root, user_id)
        except AccessError as exc:
            raise WorkbenchError(str(exc)) from exc
        remaining = access_mod.load_users(self.root)
        return {
            "deleted": user_id,
            "enabled": remaining.enabled,
            "detail": (
                None if remaining.enabled
                else "that was the last account, so authentication is off again and "
                     "Forge API is a single-operator local tool."
            ),
        }

    # -- the library and the Store ------------------------------------------

    def _library_entry(self, api_id: str) -> LibraryEntry:
        try:
            return library_mod.entry_for(self.root, api_id)
        except LibraryError as exc:
            raise WorkbenchError(str(exc)) from exc

    # -- the Store, and who holds what --------------------------------------
    #
    # Two kinds of row share every screen here. A *corpus* row is an API that is
    # actually in `corpus/` -- endpoints, budget, host allowlist -- and whose
    # standing lives in `library/<id>.yaml`, the file being the record as it
    # always was. A *catalog* row is an entry of a curated catalog: a name, a
    # region, where the documentation is, and nothing a request could be sent
    # to. The Store offers both; a library holds both; the search grammar in
    # `lab.store.search` reads both by the same keys.
    #
    # Holdings are rows, and the row is the record. It is the first thing in
    # this service written to the database and nowhere else, because it is the
    # first thing a person does here that is not about a file (Proposal 0010).

    def _store_engine(self) -> Any:
        """The database the Store lives in, settled and seeded, once per workbench."""
        if "engine" not in self._db:
            from lab.db.migrate import settled_engine  # noqa: PLC0415

            self._db["engine"] = settled_engine(self.root)
        store_mod.ensure_seeded(self._db["engine"])
        return self._db["engine"]

    def _evidence(self) -> Any:
        """Where a run's files go, and where they are read from.

        The filesystem unless ``LAB_S3_BUCKET`` is set (Proposal 0014), in
        which case a run is uploaded whole when it closes and read back from
        the bucket -- with the disk underneath, so a workspace that has runs
        from before the bucket existed does not lose them.

        Keyed by the workspace slug rather than the directory, for the reason
        every other key in this system is: two tenants must not share a prefix.
        """
        from lab.bench import evidence_store as evidence_store_mod  # noqa: PLC0415

        records = self._records()
        if "evidence" not in self._db or self._db.get("evidence_for") != records.workspace_id:
            from sqlalchemy import select  # noqa: PLC0415

            from lab.db.models import Workspace  # noqa: PLC0415

            with records.session() as session:
                slug = session.execute(
                    select(Workspace.slug).filter_by(id=records.workspace_id)
                ).scalar_one_or_none()
            self._db["evidence"] = evidence_store_mod.store_for(self.root, workspace=slug)
            self._db["evidence_for"] = records.workspace_id
        return self._db["evidence"]

    def _records(self) -> Records:
        """The rows this request is about: **whose** workspace, not which directory.

        The workspace comes from whoever is signed in
        (:data:`lab.db.records.current_workspace`, set per request by the
        middleware in ``lab.workbench.app``). With nobody signed in it is the
        one the mirror has always written for this directory, which is what a
        laptop wants and what every command-line path gets.

        That distinction is the whole of it. Until this, one installation was
        one workspace whatever the browser said, so two accounts on one
        deployment read each other's projects — the row-level policies were
        right and there was only ever one value to scope to. Now there are two.

        The local workspace's files are adopted once, on first use, and only
        the local one: adoption is a migration of what is on this machine's
        disk, and a person who signs in later has no directory of their own to
        take in.
        """
        engine = self._store_engine()
        if "records" not in self._db:
            local = Records(engine, ensure_local_workspace(engine, self.root))
            # Declarations first, so a reference lands on the row that carries
            # its declaration; connections before datasets, so a dataset's
            # connection is a row when it is written.
            declared_mod.adopt_files(local, self.root)
            connections_mod.adopt_files(local, self.root)
            datasets_mod.adopt_files(local, self.root)
            apis_mod.adopt_files(local, self.root)
            projects_mod.adopt_files(local, self.root)
            self._db["records"] = local

        local = self._db["records"]
        chosen = current_workspace.get()
        if chosen is None or chosen == local.workspace_id:
            return local
        return Records(engine, chosen)

    @staticmethod
    def _holder_key(user: Any) -> str | None:
        """The subject a holding is written under. ``None`` is the local operator.

        ``key`` for an account somebody signed up for (``db:<id>``), the declared
        id for one written as a file -- the same rule the session token and the
        telemetry follow, so one person is one string everywhere.
        """
        if user is None:
            return None
        return getattr(user, "key", None) or str(user.id)

    @staticmethod
    def _holds(
        entry: LibraryEntry, *, offered: bool, holding: dict[str, Any] | None, user_id: Any,
    ) -> bool:
        """Whether this API is in this person's library.

        A holding row settles it. Failing that, the file: the owner and the
        members hold it. Failing that, the rule from before the Store existed --
        an API nobody owns is the workspace's and so is everybody's, and the
        local operator holds everything on disk -- **unless the API is offered in
        the Store.** An offered API is the Store's to hand out, and it is yours
        when you took it, which is the whole difference between a shelf and a
        pile.
        """
        if holding is not None:
            return True
        if entry.owner is not None and user_id == entry.owner:
            return True
        if user_id is not None and str(user_id) in entry.members:
            return True
        if offered:
            return False
        return entry.owner is None or user_id is None

    def _in_use(self) -> dict[str, list[str]]:
        """Which projects reference each API. The project files are the record of that."""
        used: dict[str, list[str]] = {}
        for project_id in projects_mod.project_ids(self._records()):
            try:
                project = projects_mod.load_project(self._records(), project_id)
            except ProjectError:
                continue
            for member in project.members:
                used.setdefault(member.api, []).append(project_id)
        return {api_id: sorted(ids) for api_id, ids in used.items()}

    @staticmethod
    def _corpus_listing_values(api: BenchApi) -> dict[str, Any]:
        """What a corpus API tells the Store about itself. Read from the spec, nothing invented."""
        spec = api.spec
        shape = api_shape(api)
        protocols = [p["name"] for p in shape["protocols"] if p["name"] != UNKNOWN]
        formats = [p["name"] for p in shape["response_formats"] if p["name"] != UNKNOWN]
        pagination = [p["name"] for p in shape["pagination"] if p["name"] != UNKNOWN]
        return {
            "name": spec.name,
            "provider": spec.provider,
            "url": spec.base_url,
            "documentation_url": spec.documentation_url,
            "auth": str(spec.auth.mode),
            "protocol": protocols[0] if protocols else None,
            "formats": formats or None,
            "pagination": pagination[0] if pagination else None,
            "notes": " ".join(spec.notes.split()) if spec.notes else None,
        }

    def _corpus_signature(self, api_id: str) -> tuple[int | None, ...]:
        """What would have to change on disk for a corpus API's row to change.

        The four things a library row is derived from: the API's own file, its
        bench defaults, the endpoints directory (which moves when a definition
        is added or removed) and the evidence tree (which moves when a run
        lands). Modification times, so the check is four ``stat`` calls and no
        parsing.
        """
        base = self.root / "corpus" / api_id

        def stamp(path: Path) -> int | None:
            try:
                return path.stat().st_mtime_ns
            except OSError:
                return None

        return (
            stamp(base / "api.yaml"), stamp(base / "bench.yaml"), stamp(base / "endpoints"),
            stamp(self.root / "evidence" / api_id),
        )

    def _corpus_api(self, api_id: str) -> BenchApi:
        """One API from the corpus, parsed once per version of its files.

        A search that fires on every keystroke cannot re-read three hundred
        endpoint files each time, and the library screens are that search. The
        parsed :class:`BenchApi` is kept on the workbench and reused while the
        signature above stands; the moment a file moves it is parsed again. What
        is derived from it -- credential state, run counts -- is recomputed on
        every call, because those change without any corpus file changing.
        """
        kept = self._db.setdefault("corpus", {})
        signature = self._corpus_signature(api_id)
        cached = kept.get(api_id)
        if cached is not None and cached[0] == signature:
            return cached[1]
        api = self.api(api_id)
        kept[api_id] = (signature, api)
        return api

    def _offer_corpus_api(self, api_id: str) -> dict[str, Any]:
        """The listing row for a corpus API the team has vouched for, written if missing.

        The file is the record of the vouching; the row is its mirror, and the
        mirror runs off the request's thread. Somebody who approves an API and
        takes it in the same breath must not be told it is not there.
        """
        if api_id not in self.api_ids():
            raise WorkbenchError(f"nothing in the Store is {api_id!r}")
        entry = self._library_entry(api_id)
        if entry.state != PUBLISHED:
            raise WorkbenchError(
                f"{api_id!r} is not in the Store, so there is nothing to import. "
                f"Only an API an admin has credentialed can be taken from it."
            )
        return store_mod.ensure_corpus_listing(
            self._store_engine(), api_id, **self._corpus_listing_values(self.api(api_id))
        )

    def _library_rows(self, user: Any) -> dict[str, Any]:
        """Every API the Store or a library could show, one row each, built once.

        Read three ways -- what I hold, what the Store offers, what is waiting
        for review -- from the one list, so a screen cannot show an API as held
        in one panel and not in another. A corpus row carries everything the
        catalog entry does, so every screen that already reads that shape keeps
        working; a catalog row carries what the catalog knew. The keys the
        search grammar reads (``kind``, ``region``, ``category``, ``auth_mode``,
        ``protocol``, ``difficulty``, ``in_use``, ``held``) are on both.
        """
        engine = self._store_engine()
        holder = self._holder_key(user)
        user_id = user.id if user is not None else None
        held = store_mod.holdings(engine, holder)
        holder_counts = store_mod.holder_counts(engine)
        corpus_listings = store_mod.corpus_listings(engine)
        documents = store_mod.documents(engine)
        in_use = self._in_use()
        entries = library_mod.load_library(self.root)
        by_id = entries.by_id()

        rows: list[dict[str, Any]] = []
        for api_id in self.api_ids():
            entry = by_id.get(api_id) or LibraryEntry(api_id=api_id)
            listing = corpus_listings.get(api_id)
            # Vouched for is the file's word; ready is the corpus's. The Store
            # offers what is both -- an API somebody stood behind that can be
            # called today -- and the review queue holds the vouched-for API
            # whose endpoints nobody has imported, because a shelf with a name
            # and nothing behind it is the thing the Store must not show.
            vouched = entry.state == PUBLISHED
            described = False
            try:
                api = self._corpus_api(api_id)
                base = self._catalog_entry(api)
                facts = self._corpus_listing_values(api)
                # Described by hand when every endpoint is: `source.kind: manual`
                # is the endpoint writer's mark, and an API whose surface is all
                # operator assertions has no document's word on its row.
                described = bool(api.endpoints) and all(
                    e.source.kind == "manual" for e in api.endpoints
                )
            except WorkbenchError as exc:
                base = {
                    "id": api_id, "name": api_id, "error": str(exc),
                    "endpoint_count": 0, "run_count": 0,
                }
                facts = {"name": api_id}
            ready = bool(base.get("endpoint_count"))
            offered = vouched and ready
            holding = held.get(listing["id"]) if listing else None
            if entry.state == SUBMITTED:
                queue = "submitted"
            elif vouched and not ready:
                queue = "needs endpoints"
            else:
                queue = None
            rows.append({
                **base,
                "library": entry.to_json(),
                "listing": listing,
                "listing_id": listing["id"] if listing else None,
                "key": listing["key"] if listing else api_id,
                "kind": store_mod.CORPUS,
                "api_id": api_id,
                # A corpus API knows nothing about a region or a category unless
                # it came in through the catalog; the corpus describes how to
                # call it, not where it is from.
                "region": listing["region"] if listing else None,
                "category": listing["category"] if listing else None,
                "url": facts.get("url"),
                "documentation_url": facts.get("documentation_url"),
                "auth_mode": facts.get("auth"),
                "protocol": facts.get("protocol"),
                "formats": facts.get("formats"),
                "pagination": facts.get("pagination"),
                "pricing": listing["pricing"] if listing else None,
                "rate_limit": listing["rate_limit"] if listing else None,
                "webhooks": listing["webhooks"] if listing else None,
                "streaming": listing["streaming"] if listing else None,
                "suggested_project": listing["suggested_project"] if listing else None,
                "difficulty": listing["difficulty"] if listing else None,
                "difficulty_level": listing["difficulty_level"] if listing else None,
                # What is read off imported endpoints is documented by definition;
                # what an operator typed, with no document behind it, is theirs.
                "basis": (
                    (store_mod.OPERATOR if described else store_mod.DOCUMENTED) if ready
                    else (listing or {}).get("basis")
                ),
                "spec_url": (listing or {}).get("spec_url"),
                "preparation": (listing or {}).get("preparation"),
                "preparation_note": (listing or {}).get("preparation_note"),
                "declined_at": None,
                "review_note": entry.review_note,
                "ready": ready,
                "vouched": vouched,
                "offered": offered,
                # What the shelf sorts by (Proposal 0012 §2): a corpus row is
                # callable, or it is a name with nothing behind it yet.
                "state": STATE_READY if ready else STATE_DESCRIBED,
                "document": None,
                "operation_count": None,
                "standing": entry.state,
                "queue": queue,
                "in_review": queue is not None,
                "held": self._holds(
                    entry, offered=vouched, holding=holding, user_id=user_id
                ),
                "held_at": holding["added_at"] if holding else None,
                "held_origin": holding["origin"] if holding else None,
                "holders": holder_counts.get(listing["id"], 0) if listing else 0,
                "in_use": in_use.get(api_id, []),
            })

        for listing in store_mod.listings(engine, published_only=False):
            if listing["kind"] != store_mod.CATALOG:
                continue
            holding = held.get(listing["id"])
            declined = listing["declined_at"] is not None
            document = documents.get(listing["id"])
            if declined:
                standing = "declined"
            elif listing["preparation"] == store_mod.FOUND and listing["spec_url"]:
                standing = "prepared"
            else:
                standing = "candidate"
            # The shelf is the catalog (Proposal 0012): every entry is on it
            # unless the owner declined it, and its state says what it is --
            # documented when its document has been read into rows, described
            # when only the catalog's word is known. What needs the owner is
            # an entry with nothing read yet: prepare it, build it, decline it.
            if declined:
                state = STATE_DECLINED
            elif document is not None:
                state = STATE_DOCUMENTED
            else:
                state = STATE_DESCRIBED
            needs_owner = not declined and document is None
            rows.append({
                **listing,
                # A string handle in `id`, like every other row on these screens.
                # The integer is beside it for the one caller that wants it.
                "id": listing["key"],
                "listing_id": listing["id"],
                "listing": listing,
                "library": None,
                "auth_mode": listing["auth"],
                "endpoint_count": None,
                "run_count": None,
                # Never callable as itself: nothing here has a host anybody
                # confirmed. Building it -- by approval today, by taking it
                # once stage (c) of 0012 exists -- is what makes it `ready`.
                "ready": False,
                "vouched": False,
                "offered": bool(listing["published"]) and not declined,
                "state": state,
                "document": document,
                "operation_count": document["operation_count"] if document else None,
                "standing": standing,
                "queue": standing if needs_owner else None,
                "in_review": needs_owner,
                "held": holding is not None,
                "held_at": holding["added_at"] if holding else None,
                "held_origin": holding["origin"] if holding else None,
                "holders": holder_counts.get(listing["id"], 0),
                "in_use": [],
            })

        return {"rows": rows, "errors": list(entries.errors)}

    def library(self, user: User | None = None) -> dict[str, Any]:
        """Both libraries, and the queue between them.

        One payload rather than three routes, because the three lists are three
        readings of one set: what I hold, what the team has vouched for, and what
        is waiting for somebody to decide. Splitting them would let a screen show
        an API as published in one panel and pending in another. The Store and My
        Library also have filtered readings -- :meth:`store` and
        :meth:`my_library` -- built from the same rows.
        """
        data = self._library_rows(user)
        rows = data["rows"]
        mine = [row for row in rows if row["held"]]
        store = [row for row in rows if row["offered"]]
        review = [row for row in rows if row["in_review"]]
        return {
            "mine": mine,
            "store": store,
            "review": review,
            "errors": data["errors"],
            "counts": {"mine": len(mine), "store": len(store), "review": len(review)},
        }

    def _searched(
        self, rows: list[dict[str, Any]], *, query: str | None,
        filters: dict[str, Any] | None, sort: str | None,
    ) -> dict[str, Any]:
        try:
            return store_search.apply(rows, query=query, filters=filters, sort=sort)
        except SearchError as exc:
            raise WorkbenchError(str(exc)) from exc

    def store(
        self, user: Any = None, *, query: str | None = None,
        filters: dict[str, Any] | None = None, sort: str | None = None,
    ) -> dict[str, Any]:
        """What the Store offers, searched. Every row says whether *you* hold it."""
        data = self._library_rows(user)
        result = self._searched(
            [row for row in data["rows"] if row["offered"]],
            query=query, filters=filters, sort=sort,
        )
        return {
            "listings": result["rows"], "matched": result["matched"],
            "total": result["total"], "facets": result["facets"], "query": result["query"],
            "errors": data["errors"],
        }

    def listings(
        self, user: Any = None, *, query: str | None = None,
        filters: dict[str, Any] | None = None, sort: str | None = None,
    ) -> dict[str, Any]:
        """Every listing the Store knows, offered or not, searched. For the shell."""
        data = self._library_rows(user)
        result = self._searched(data["rows"], query=query, filters=filters, sort=sort)
        return {
            "rows": result["rows"], "matched": result["matched"],
            "total": result["total"], "facets": result["facets"], "query": result["query"],
            "errors": data["errors"],
        }

    def my_library(
        self, user: Any = None, *, query: str | None = None,
        filters: dict[str, Any] | None = None, sort: str | None = None,
    ) -> dict[str, Any]:
        """What you hold, searched. ``in_use`` on each row is which projects use it."""
        data = self._library_rows(user)
        result = self._searched(
            [row for row in data["rows"] if row["held"]],
            query=query, filters=filters, sort=sort,
        )
        return {
            "apis": result["rows"], "matched": result["matched"],
            "total": result["total"], "facets": result["facets"], "query": result["query"],
            "errors": data["errors"],
        }

    def review(
        self, user: Any = None, *, query: str | None = None,
        filters: dict[str, Any] | None = None, sort: str | None = None,
    ) -> dict[str, Any]:
        """What is waiting on the application's owner, searched.

        Three kinds of row: a corpus API somebody submitted, a vouched-for
        corpus API with no endpoints to call, and a catalog entry with nothing
        read yet -- no document found, or one named and not read. An entry
        whose document was read is on the shelf as `documented` and needs
        nobody. Declined entries are out of the queue unless asked for by name
        (``standing:declined``), because the queue is the list of what still
        needs a decision.
        """
        data = self._library_rows(user)
        asked = f"{query or ''} {(filters or {}).get('standing') or ''}".lower()
        show_declined = "declined" in asked
        rows = [
            row for row in data["rows"]
            if row["in_review"] or (show_declined and row["standing"] == "declined")
        ]
        result = self._searched(rows, query=query, filters=filters, sort=sort)
        return {
            "rows": result["rows"], "matched": result["matched"],
            "total": result["total"], "facets": result["facets"], "query": result["query"],
            "errors": data["errors"],
        }

    def prepare_listing(self, key: str) -> dict[str, Any]:
        """Find the listing's OpenAPI document and read what it says. Writes no corpus entry."""
        try:
            prepared = store_prepare.prepare_listing(self._store_engine(), key)
        except StoreError as exc:
            raise WorkbenchError(str(exc)) from exc
        return {**self.listing_detail(key), "discovery": prepared.get("discovery")}

    def approve_listing(
        self, key: str, user: Any, *, note: str | None = None, base_url: str | None = None,
    ) -> dict[str, Any]:
        """Build the API from the document that was found, vouch for it, offer it.

        The owner's act, and the one place a catalog entry becomes something a
        request can be sent to. The hosts are the servers the document
        declares, approved by the person pressing this -- the same confirmation
        the New API screen asks for, given here by the reviewer who can see
        them on the queue. A corpus API named by key or by id goes through the
        review the library files already have.

        ``base_url`` is the owner's word on where requests go, for a document
        that declares no server -- four of the first catalog's thirty-six -- or
        declares one that is not the API's, the way a third party's copy can
        (``localhost``). Typed, never derived, and said so on the API.
        """
        engine = self._store_engine()
        listing = store_mod.listing(engine, key)
        if listing is None:
            if key in self.api_ids():
                return self.review_api(key, approve=True, user=user, note=note)
            raise WorkbenchError(f"nothing in the Store or its queue is {key!r}")
        if listing["kind"] == store_mod.CORPUS and listing["api_id"]:
            return self.review_api(listing["api_id"], approve=True, user=user, note=note)
        if listing["preparation"] != store_mod.FOUND or not listing["spec_url"]:
            raise WorkbenchError(
                f"{listing['name']} has no OpenAPI document to build from. Prepare it "
                f"first, or add it by hand from its documentation "
                f"({listing.get('documentation_url') or 'no URL'})."
            )

        # A document this package ships is read off the disk and recorded as a
        # local source: `lab acquire` re-fetches from a URL, and the point of
        # shipping one is that no fetch happens. The note on the API says whose
        # word it is -- the provider's own copy, or the maintainers' reading of
        # the documentation.
        shipped = store_bundled.is_bundled(listing["spec_url"])
        try:
            data, media_type = store_bundled.read_spec(listing["spec_url"])
            doc = parse_spec(data)
        except DiscoveryError as exc:
            raise WorkbenchError(f"{listing['name']}: {exc}") from exc
        analysis = analyse(doc, spec_url=None if shipped else listing["spec_url"])
        try:
            # From the key rather than the name: the key already has its
            # accents folded, and `Météo-France API` would otherwise become an
            # id with underscores where the letters were.
            api_id = free_api_id(self.root, listing["key"].replace("-", " "))
        except DiscoveryError as exc:
            raise WorkbenchError(str(exc)) from exc
        proposal = propose_api_config(analysis, api_id=api_id, name=listing["name"])
        typed = str(base_url or "").strip()
        if typed:
            from urllib.parse import urlsplit  # noqa: PLC0415

            parts = urlsplit(typed)
            if parts.scheme not in ("http", "https") or not parts.hostname:
                raise WorkbenchError(
                    f"{typed!r} is not an http(s) URL with a host, so it cannot be where "
                    f"{listing['name']} is served"
                )
            base_url, hosts = typed, (parts.hostname,)
        else:
            base_url = str(proposal.base_url.value or "").strip()
            hosts = tuple(
                str(h).strip() for h in (proposal.allowed_hosts.value or []) if str(h).strip()
            )
        if not base_url or not hosts:
            raise WorkbenchError(
                f"the document at {listing['spec_url']} declares no servers, so there is "
                f"no base URL and no host to allow. Approve {listing['name']} with the base "
                f"URL its documentation gives (the prompt on the review screen, or "
                f"`bench store approve {key} --base-url URL`), or build it by hand."
            )

        def proposed(block: dict[str, Any], name: str, default: Any = None) -> Any:
            value = (block.get(name) or {})
            value = value.get("value") if isinstance(value, dict) else getattr(value, "value", None)
            return default if value is None else value

        auth = proposal.auth
        try:
            config = ApiConfig(
                api_id=api_id,
                name=listing["name"],
                provider=str(proposal.provider.value or listing.get("provider") or "unknown"),
                base_url=base_url,
                allowed_hosts=hosts,
                tier=str(proposal.tier.value or "A"),
                auth_mode=str(proposed(auth, "mode", "none")),
                auth_secret_ref=proposed(auth, "secret_ref"),
                auth_header_name=proposed(auth, "header_name"),
                auth_query_param=proposed(auth, "query_param"),
                auth_required=bool(proposed(auth, "required", False)),
                max_requests=int(proposed(proposal.budget, "max_requests", 20)),
                min_interval_seconds=float(
                    proposed(proposal.budget, "min_interval_seconds", 1.0)
                ),
                documentation_url=listing.get("documentation_url"),
                api_version=analysis.api_version,
                notes=(
                    f"Built from the Store's catalog entry {key}"
                    + (f" ({listing['region']}, {listing['category']})."
                       if listing.get("region") and listing.get("category") else ".")
                    + (
                        f" The document is one Forge API's maintainers wrote by hand from "
                        f"the provider's documentation ({listing['spec_url']}), not the "
                        f"provider's own."
                        if shipped else ""
                    )
                    + (
                        f" The base URL ({typed}) was typed by the owner: the document "
                        + ("declares no server." if not analysis.servers
                           else f"declares {', '.join(analysis.servers[:2])}, which is not "
                                f"where this API is served.")
                        if typed else ""
                    )
                ),
            )
            result = self._stage_api(lambda stage: create_api(
                root=stage, config=config, spec_bytes=data,
                spec_uri=None if shipped else listing["spec_url"], media_type=media_type,
                server=base_url,
            ))
        except (DiscoveryError, TypeError, ValueError) as exc:
            raise WorkbenchError(f"{listing['name']} could not be built: {exc}") from exc

        library_mod.save_entry(self.root, LibraryEntry(
            api_id=result.api_id, state=PUBLISHED, owner=None,
            reviewed_by=self._holder_key(user), reviewed_at=datetime.now(UTC),
            review_note=note or f"Approved from the Store's catalog ({key}).",
        ))
        store_mod.approve_listing(engine, key, api_key=result.api_id, note=note)
        store_mod.ensure_corpus_listing(
            engine, result.api_id, **self._corpus_listing_values(self.api(result.api_id))
        )
        return self.listing_detail(key, user)

    def decline_listing(
        self, key: str, user: Any, *, note: str | None = None,
    ) -> dict[str, Any]:
        """Not this one. A corpus submission is rejected the way it always was;
        a catalog entry is marked declined, with the reason, and leaves the queue."""
        engine = self._store_engine()
        listing = store_mod.listing(engine, key)
        if listing is None:
            if key in self.api_ids():
                return self.review_api(key, approve=False, user=user, note=note)
            raise WorkbenchError(f"nothing in the Store or its queue is {key!r}")
        if listing["kind"] == store_mod.CORPUS and listing["api_id"]:
            return self.review_api(listing["api_id"], approve=False, user=user, note=note)
        store_mod.decline_listing(engine, key, note=note)
        return self.listing_detail(key, user)

    def listing_detail(self, key: str, user: Any = None) -> dict[str, Any]:
        """One listing, everything known about it, who holds it, what its document says."""
        data = self._library_rows(user)
        engine = self._store_engine()
        for row in data["rows"]:
            if row["key"] == key or row.get("api_id") == key:
                listing_id = row.get("listing_id")
                return {
                    **row,
                    "holder_list": store_mod.holders(engine, listing_id) if listing_id else [],
                    # The operations the document declares, as the importer
                    # read them: method, path, summary, what it says about
                    # pagination. Not their definitions, which the shelf does
                    # not need and which are what building the API writes out.
                    "operations": (
                        store_mod.operations(engine, listing_id)
                        if listing_id and row.get("document") else []
                    ),
                }
        raise WorkbenchError(f"nothing in the Store or in a library is {key!r}")

    def take_listing(
        self, key: str, user: Any, *, origin: str = store_mod.ORIGIN_STORE,
    ) -> dict[str, Any]:
        """Put a listing in the caller's library. The button on the Store.

        A catalog listing is taken as it is. A corpus API is taken by its listing
        key or by its corpus id, and the row is written first if the mirror has
        not got to it -- the file already says the team vouched for it.
        """
        engine = self._store_engine()
        listing = store_mod.listing(engine, key) or self._offer_corpus_api(key)
        try:
            result = store_mod.take(
                engine, listing_key=listing["key"], holder_key=self._holder_key(user),
                origin=origin,
            )
        except StoreError as exc:
            raise WorkbenchError(str(exc)) from exc
        name = listing["name"]
        if result["already"]:
            detail = f"{name} was already in your library."
        elif listing["kind"] == store_mod.CATALOG:
            detail = (
                f"{name} is in your library now, as documentation: nothing can be called "
                f"until it is built."
            )
        else:
            detail = f"{name} is in your library now."
        return {**result, "detail": detail}

    def release_listing(self, key: str, user: Any) -> dict[str, Any]:
        """Take a listing out of the caller's library. Nothing else moves.

        The listing stays in the Store, everybody else keeps theirs, and a project
        that references the API keeps the reference: this is about your own
        shelf. The row that recorded the taking is gone; the input event that
        recorded the request is not, so "what did people bring in" still has
        its history.
        """
        engine = self._store_engine()
        listing = store_mod.listing(engine, key) or store_mod.listing_for_api(engine, key)
        if listing is None:
            raise WorkbenchError(f"nothing in the Store is {key!r}")
        try:
            removed = store_mod.release(
                engine, listing_key=listing["key"], holder_key=self._holder_key(user)
            )
        except StoreError as exc:
            raise WorkbenchError(str(exc)) from exc
        return {
            "released": removed, "key": listing["key"],
            "detail": (
                f"{listing['name']} is out of your library. It is still in the Store."
                if removed else f"{listing['name']} was not in your library."
            ),
        }

    def submit_api(self, api_id: str, user: User | None, note: str | None = None):
        """Offer an API to the Store. Anybody may ask; nobody self-approves."""
        self.api(api_id)
        entry = self._library_entry(api_id)
        if entry.state == PUBLISHED:
            raise WorkbenchError(f"{api_id!r} is already in the Store")
        stored = library_mod.save_entry(self.root, entry.touched(
            state=SUBMITTED,
            owner=entry.owner or (user.id if user else None),
            submitted_by=(user.id if user else None),
            submitted_at=datetime.now(UTC),
            review_note=None,
        ))
        return stored.to_json()

    def review_api(
        self, api_id: str, *, approve: bool, user: User | None, note: str | None = None
    ) -> dict[str, Any]:
        """Credential an API into the Store, or decline it with a reason.

        The one action a ``user`` cannot take, and the reason the role exists:
        publication is the team saying this configuration is what it claims to
        be. The route enforces the role; this method records the judgement.

        A refusal is recorded rather than silently reverting to ``personal``,
        because the person who submitted it needs the answer and the reason more
        than the queue needs to be short.
        """
        api = self.api(api_id)
        entry = self._library_entry(api_id)
        if entry.state != SUBMITTED:
            raise WorkbenchError(
                f"{api_id!r} is {entry.state!r}, not submitted, so there is nothing "
                f"to review"
            )
        if approve and not api.endpoints:
            # The Store offers what can be called. Vouching for a name with no
            # endpoints behind it would put a shelf with nothing on it in front
            # of every organisation on the installation.
            raise WorkbenchError(
                f"{api_id!r} has no endpoint definitions, so there would be nothing to "
                f"call. Import them first (bench import {api_id}), then approve it."
            )
        stored = library_mod.save_entry(self.root, entry.touched(
            state=PUBLISHED if approve else REJECTED,
            reviewed_by=(user.id if user else None),
            reviewed_at=datetime.now(UTC),
            review_note=note,
        ))
        if approve:
            # The file is the record of the vouching; the Store's row is what
            # lets it be searched and held beside the catalog. Written here as
            # well as by the mirror so the shelf is right on the next request.
            store_mod.ensure_corpus_listing(
                self._store_engine(), api_id,
                **self._corpus_listing_values(self.api(api_id)),
            )
        return stored.to_json()

    def withdraw_api(self, api_id: str, user: User | None) -> dict[str, Any]:
        """Take an API back out of the Store, or cancel a submission.

        Anyone who imported it keeps it. Withdrawing says "stop offering this",
        not "reach into other people's libraries and remove it" -- the second
        would make an import something that can disappear underneath somebody
        mid-integration. The listing row stays too, unpublished, so a holding
        that points at it keeps pointing at something.
        """
        entry = self._library_entry(api_id)
        if entry.state == PERSONAL:
            raise WorkbenchError(f"{api_id!r} is not offered to the Store")
        stored = library_mod.save_entry(self.root, entry.touched(
            state=PERSONAL, review_note=None,
        ))
        store_mod.retire_corpus_listing(self._store_engine(), api_id)
        return stored.to_json()

    def import_api(self, api_id: str, user: User | None) -> dict[str, Any]:
        """Take a published API into your own library. Copies nothing.

        The API stays exactly where it is, in ``corpus/``, defined once. What is
        recorded is that this person holds it -- the same reference-not-a-copy
        rule a project follows, one level up. The older name for
        :meth:`take_listing`, kept because links carry it.
        """
        self.api(api_id)
        return self.take_listing(api_id, user)

    # -- secrets -----------------------------------------------------------

    def secrets(self) -> dict[str, Any]:
        """Every credential reference the workspace declares, and its state.

        Deliberately an *inventory*, not a store. Nothing here accepts a value
        and there is no field one could be typed into: the invariant all of
        Forge API rests on is that a credential is named here and lives
        somewhere else. What this answers is the question an operator actually
        has -- "which of the credentials this workspace needs can this machine
        reach?" -- which is a property of the machine, not of the corpus.

        Status is read through ``AuthConfig.credential()``, the same seam the
        endpoint and profile screens use. That is not incidental: the resolver
        itself is deliberately out of this package's reach, because a module
        that can call ``resolve`` is a module that can obtain a value, and
        ``tests/test_secrets.py`` asserts structurally that this one cannot.

        The three states are the point. ``absent`` means the store answered and
        there is nothing there; ``unresolved`` means we could not ask. Sending
        somebody to populate a vault entry that already exists is the failure
        that distinction prevents.
        """
        rows: dict[str, dict[str, Any]] = {}

        def note(raw: str | None, kind: str, name: str) -> None:
            if not raw:
                return
            row = rows.get(raw)
            if row is None:
                state = AuthConfig(secret_ref=raw, mode=AuthMode.BEARER).credential()
                row = rows[raw] = {**state.to_json(), "ref": raw, "used_by": []}
            row["used_by"].append({"kind": kind, "name": name})

        for api_id in self.api_ids():
            try:
                bench_api = self.api(api_id)
            except WorkbenchError:
                continue
            auth = bench_api.spec.auth
            if auth.env_var:
                note(f"env:{auth.env_var}", "api", api_id)
            note(auth.secret_ref, "api", api_id)
            for target in bench_api.targets:
                if not target.auth:
                    continue
                label = f"{api_id} · {target.id}"
                if target.auth.env_var:
                    note(f"env:{target.auth.env_var}", "target", label)
                note(target.auth.secret_ref, "target", label)

        # Connections name credentials too -- a warehouse password, an api
        # connection's key -- and since Proposal 0018 they are the only
        # workspace object that does. A held password shows as what it is.
        for connection in connections_mod.load_connections(self._records()).connections:
            note(connection.secret_ref, "connection", connection.name)

        # Declared references: the ones a person wrote down before anything used
        # them. They belong in the same inventory as the ones the corpus names --
        # the question "can this machine reach it?" is identical -- so they are
        # noted the same way and then marked, rather than listed separately.
        loaded = declared_mod.load_secrets(self._records())
        for declared in loaded.secrets:
            note(declared.ref, "declared", declared.name)

        return {
            "secrets": sorted(
                rows.values(), key=lambda r: (r.get("provider") or "", r["ref"])
            ),
            # Typed passwords (Proposal 0018 §3.4): how many this workspace
            # holds, and whether the key that seals them can be reached from
            # here. The key is a reference like every other row on this
            # screen; what differs is that without it there is nothing to
            # type into, which is how a workspace refuses typed passwords.
            "held": {
                "count": held_mod.count(self._records()),
                "key_ref": held_mod.key_reference(),
                "key": held_mod.key_state().to_json(),
                "variable": held_mod.KEY_REF_VARIABLE,
            },
            "declared": [
                {
                    "id": d.id,
                    "name": d.name,
                    "ref": d.ref,
                    "provider": d.provider,
                    "description": d.description,
                    "tags": list(d.tags),
                    "notes": d.notes,
                    "created_at": d.created_at.isoformat(),
                    "updated_at": d.updated_at.isoformat(),
                }
                for d in loaded.secrets
            ],
            "errors": list(loaded.errors),
            "providers": secret_catalog_mod.provider_catalog(),
        }

    def create_declared_secret(
        self, config: dict[str, Any], user: Any = None
    ) -> dict[str, Any]:
        """Write down a reference. Nothing is created in any store.

        The one write on the secrets screen, and it is worth being exact about
        what it writes: a name for a place a credential lives. It does not put a
        value anywhere, it cannot, and there is no field on the payload one could
        travel in -- ``DeclaredSecret`` forbids extras, so a request carrying
        ``value`` is refused at the model rather than ignored at the boundary.
        """
        try:
            secret = DeclaredSecret(
                id="pending",
                name=str(config.get("name") or "").strip(),
                ref=str(config.get("ref") or "").strip(),
                description=(config.get("description") or None),
                tags=tuple(config.get("tags") or ()),
                notes=(config.get("notes") or None),
            )
        except Exception as exc:
            raise WorkbenchError(str(exc)) from exc
        if not secret.name:
            raise WorkbenchError("a declared secret needs a name")
        try:
            stored = declared_mod.create_secret(
                self._records(), secret, actor_key=self._holder_key(user)
            )
        except SecretRegistryError as exc:
            raise WorkbenchError(str(exc)) from exc
        return {"id": stored.id, "name": stored.name, "ref": stored.ref}

    def delete_declared_secret(self, secret_id: str, user: Any = None) -> dict[str, Any]:
        """Forget the note. The credential itself is untouched, wherever it lives."""
        try:
            declared_mod.delete_secret(
                self._records(), secret_id, actor_key=self._holder_key(user)
            )
        except SecretRegistryError as exc:
            raise WorkbenchError(str(exc)) from exc
        return {"deleted": secret_id}

    def browse_secrets(self, provider: str, scope: str = "") -> dict[str, Any]:
        """What a store holds, by name. Never a value; see ``lab.secrets.catalog``.

        A refusal is raised rather than returned as an empty list, so "the vault
        is unreachable" can never be rendered as "the vault is empty" -- the same
        distinction ``unresolved`` and ``absent`` draw for a single reference.
        """
        try:
            return secret_catalog_mod.browse(provider, scope).to_json()
        except secret_catalog_mod.SecretCatalogError as exc:
            raise WorkbenchError(str(exc)) from exc

    # -- APIs described by hand --------------------------------------------

    def create_api_manual(
        self, config: dict[str, Any], project: str | None = None, user: Any = None
    ) -> dict[str, Any]:
        """Create an API from an operator's description rather than a document."""
        if project is not None:
            self.project(project)
        if not config.get("approved_hosts"):
            raise WorkbenchError(
                "the allowed hosts have not been approved. Nothing is created until the "
                "hosts this API may contact at runtime are confirmed."
            )
        hosts = tuple(
            h.strip() for h in (config.get("allowed_hosts") or []) if str(h).strip()
        )
        try:
            api_config = ApiConfig(
                api_id=api_slug(str(config.get("api_id") or "")),
                name=str(config.get("name") or "").strip(),
                provider=str(config.get("provider") or "unknown"),
                base_url=str(config.get("base_url") or "").strip(),
                allowed_hosts=hosts,
                tier=str(config.get("tier") or "C"),
                auth_mode=str(config.get("auth_mode") or "none"),
                auth_secret_ref=(config.get("auth_secret_ref") or None),
                auth_header_name=(config.get("auth_header_name") or None),
                auth_query_param=(config.get("auth_query_param") or None),
                auth_required=bool(config.get("auth_required", False)),
                max_requests=int(config.get("max_requests") or 20),
                min_interval_seconds=float(config.get("min_interval_seconds") or 1.0),
                documentation_url=(config.get("documentation_url") or None),
                notes=(config.get("notes") or None),
            )
        except (TypeError, ValueError) as exc:
            raise WorkbenchError(f"the configuration is not usable: {exc}") from exc

        try:
            result = self._stage_api(
                lambda stage: create_api_manually(root=stage, config=api_config),
                user=user,
            )
        except DiscoveryError as exc:
            raise WorkbenchError(str(exc)) from exc

        added_to: str | None = None
        if project is not None:
            # Through the same door the APIs tab uses, so the new API enters
            # the project the way §3.5 says: through the connection it can
            # have -- a `none` one made for an API that declares no
            # authentication, a membership still needing one otherwise.
            self.add_member(project, api_id=result.api_id, user=user)
            added_to = project

        return {
            "api_id": result.api_id,
            "name": result.name,
            "endpoint_count": 0,
            "warnings": result.warnings,
            "project": added_to,
            "api": self._catalog_entry(self.api(result.api_id)),
        }

    # -- a catalog entry, built by hand from the queue -----------------------

    def build_prefill(self, key: str) -> dict[str, Any]:
        """What describing this catalog entry by hand starts from, each value with its basis.

        Everything the queue knows travels: the name, the documentation, the
        authentication a pass read off a document or a page, beside where it
        came from. Two things never do -- the base URL, because the catalog's
        website is where people read about an API and not where requests go,
        and the endpoints, because a listing has none. A person types both.
        """
        engine = self._store_engine()
        listing = store_mod.listing(engine, key)
        if listing is None:
            raise WorkbenchError(f"nothing in the Store or its queue is {key!r}")
        if listing["kind"] == store_mod.CORPUS and listing["api_id"]:
            raise WorkbenchError(
                f"{listing['name']} is already built, as {listing['api_id']!r}. Open its "
                f"endpoints instead."
            )
        try:
            api_id = free_api_id(self.root, key.replace("-", " "))
        except DiscoveryError as exc:
            raise WorkbenchError(str(exc)) from exc
        return store_build.prefill(listing, api_id)

    def build_listing(
        self, key: str, config: dict[str, Any], user: Any, *,
        endpoints: list[dict[str, Any]] | None = None, note: str | None = None,
    ) -> dict[str, Any]:
        """Build a catalog entry by hand, vouch for it, and make the listing its.

        The owner's act, and the second way a catalog entry becomes something a
        request can be sent to. What :meth:`approve_listing` reads off a
        document this reads off a person: the base URL and the hosts are
        theirs, approved by them, and every endpoint is an operator assertion
        (``source.kind: manual``) through the same writer the endpoint screen
        uses. The listing keeps its catalog columns and now names the API, the
        way an approval does. With an endpoint it is on the shelf; without one
        it waits in the queue as "needs endpoints", which is a real state and
        the one `github` and `pokeapi` are in.

        Everything typed is checked before anything is written, so a slip in
        the third endpoint cannot leave an API with two and no listing.
        """
        engine = self._store_engine()
        starting = self.build_prefill(key)
        try:
            wanted = store_build.endpoint_requests(endpoints)
        except store_build.BuildError as exc:
            raise WorkbenchError(str(exc)) from exc
        auth = starting["auth"]
        merged = {
            "api_id": starting["api_id"],
            "name": starting["name"],
            "provider": starting["provider"],
            "documentation_url": starting["documentation_url"],
            "notes": starting["notes"],
            "auth_mode": auth["mode"],
            "auth_secret_ref": auth["secret_ref"],
            "auth_header_name": auth["header_name"],
            "auth_query_param": auth["query_param"],
            **{k: v for k, v in config.items() if v not in (None, "", [])},
        }
        created = self.create_api_manual(merged, None)
        api_id = created["api_id"]
        written = [self.create_endpoint_manual(api_id, request) for request in wanted]

        library_mod.save_entry(self.root, LibraryEntry(
            api_id=api_id, state=PUBLISHED, owner=None,
            reviewed_by=self._holder_key(user), reviewed_at=datetime.now(UTC),
            review_note=note or f"Built by hand from the Store's catalog entry ({key}).",
        ))
        store_mod.approve_listing(engine, key, api_key=api_id, note=note)
        store_mod.ensure_corpus_listing(
            engine, api_id, **self._corpus_listing_values(self.api(api_id))
        )
        return {
            **self.listing_detail(key, user),
            "created": {
                "api_id": api_id,
                "endpoints": written,
                "warnings": created["warnings"],
            },
        }

    def update_api_config(self, api_id: str, config: dict[str, Any]) -> dict[str, Any]:
        """Edit an API's own configuration in place. Endpoints are not touched.

        This is the *settings* of an API -- what it is, where it lives, what it
        may contact, what it costs, how it authenticates -- and not its request
        surface. Opening "Edit" onto the endpoint explorer, which is what the
        interface used to do, answers a different question from the one somebody
        asks when they click it.

        Two properties matter more than the field list:

        **Unknown keys survive.** The file is read, the editable subset is
        replaced, and everything else -- ``sources``, ``collections``,
        ``coverage`` -- is written back untouched. An editor that rebuilt the
        document from a form would quietly delete whatever the form does not
        model.

        **The corpus loader is the validator.** The candidate is written, loaded
        through exactly the checks a hand-written entry gets, and the original
        text is restored if it does not load. A half-valid ``api.yaml`` is worse
        than a refused edit: it takes the API out of every list it appears in.
        """
        if not self._api_exists(api_id):
            raise WorkbenchError(f"no API {api_id!r} in this workspace")
        api_dir = self._api_files(api_id)
        edited = self._edit_api_yaml(api_id, api_dir / "api.yaml", config)
        self._keep_api_files(api_id, api_dir)
        return edited

    def _edit_api_yaml(
        self, api_id: str, path: Path, config: dict[str, Any]
    ) -> dict[str, Any]:
        original = path.read_text("utf-8")
        raw = yaml.safe_load(original)
        if not isinstance(raw, dict):
            raise WorkbenchError(f"{api_id}/api.yaml did not parse to a mapping")

        for key in EDITABLE_API_KEYS:
            if key not in config:
                continue
            value = config[key]
            if key == "allowed_hosts":
                hosts = [str(h).strip() for h in (value or []) if str(h).strip()]
                if not hosts:
                    raise WorkbenchError(
                        "an API needs at least one allowed host. The allowlist is what "
                        "stops a wrong base URL from becoming a request to somewhere "
                        "nobody approved."
                    )
                raw["allowed_hosts"] = hosts
            elif isinstance(value, str) and not value.strip():
                raw[key] = None if key in {"documentation_url", "notes"} else raw.get(key)
            else:
                raw[key] = value

        auth = dict(raw.get("auth") or {})
        incoming_auth = config.get("auth") or {}
        for key in ("mode", "header_name", "query_param", "scheme"):
            if key in incoming_auth and str(incoming_auth[key] or "").strip():
                auth[key] = str(incoming_auth[key]).strip()
        if "required" in incoming_auth:
            auth["required"] = bool(incoming_auth["required"])
        if "secret_ref" in incoming_auth:
            reference = str(incoming_auth["secret_ref"] or "").strip()
            # Setting one clears the other: `env_var` and `secret_ref` are two
            # answers to where the credential comes from, and the corpus refuses
            # to hold both. Editing must not be the way that rule gets broken.
            auth["secret_ref"] = reference or None
            if reference:
                auth.pop("env_var", None)
            if not reference:
                auth.pop("secret_ref", None)
        if auth:
            raw["auth"] = {k: v for k, v in auth.items() if v is not None or k == "required"}

        budget = dict(raw.get("budget") or {})
        incoming_budget = config.get("budget") or {}
        try:
            if "max_requests" in incoming_budget:
                budget["max_requests"] = int(incoming_budget["max_requests"])
            if "min_interval_seconds" in incoming_budget:
                budget["min_interval_seconds"] = float(
                    incoming_budget["min_interval_seconds"]
                )
        except (TypeError, ValueError) as exc:
            raise WorkbenchError(f"the budget is not usable: {exc}") from exc
        if budget:
            raw["budget"] = budget

        candidate = yaml.safe_dump(
            raw, sort_keys=False, allow_unicode=True, default_flow_style=False
        )
        header = original.split("id:", 1)[0] if original.lstrip().startswith("#") else ""
        path.write_text(header + candidate, encoding="utf-8")
        try:
            return self._catalog_entry(self.api(api_id))
        except WorkbenchError:
            path.write_text(original, encoding="utf-8")
            raise

    def delete_api(self, api_id: str, user: Any = None) -> dict[str, Any]:
        """Remove an API's definitions. Recorded runs are kept.

        ``corpus/<api>/`` is what Forge API *says* about an API; ``evidence/
        <api>/`` is what actually happened when it was called. Deleting the first
        is an editorial act and reversible by re-importing; deleting the second
        would destroy observations, which is not a tidy-up.

        Projects referencing it keep the reference and render it as ``missing``,
        which is a state this interface already draws — the same rule that lets a
        project outlive an API it was pointed at.
        """
        target = self.root / "corpus" / api_id
        if not (target / "api.yaml").exists():
            # A workspace API (Proposal 0013 step 4): rows, so the delete is
            # one, and its endpoints go with it. Everything after this point --
            # the library entry, the Store listing, the runs that are kept --
            # is the same for both kinds, and is why this returns through the
            # same tail rather than early.
            records = self._records()
            if apis_mod.origin_of(records, api_id) != apis_mod.WORKSPACE:
                raise WorkbenchError(f"no API {api_id!r} in this workspace")
            removed = len(apis_mod.load_api_record(records, api_id).endpoints)
            apis_mod.delete_api(records, api_id, actor_key=self._holder_key(user))
            materialise_mod.forget(records, api_id)
            return self._forget_api_standing(api_id, removed)

        removed = 0
        endpoints = target / "endpoints"
        if endpoints.exists():
            for path in endpoints.glob("*.yaml"):
                path.unlink()
                removed += 1
            projects_mod._clear_os_litter(endpoints)
            with suppress(OSError):
                endpoints.rmdir()
        for name in ("api.yaml", "bench.yaml"):
            path = target / name
            if path.exists():
                path.unlink()
        if target.exists():
            # `.DS_Store` and friends. Removing what an operating system left
            # behind is not the same as removing somebody's work, and reporting
            # it as a leftover would make every delete on a Mac look half-done.
            projects_mod._clear_os_litter(target)
        leftovers = sorted(p.name for p in target.iterdir()) if target.exists() else []
        if not leftovers:
            target.rmdir()
        return self._forget_api_standing(api_id, removed, leftovers=leftovers)

    def _forget_api_standing(
        self, api_id: str, removed: int, *, leftovers: list[str] | None = None
    ) -> dict[str, Any]:
        """What a delete leaves behind, and what it takes with it.

        The standing goes: an approval is about an API, and keeping a published
        record for something that is gone would leave the Store offering a
        shelf with nothing on it. The listing row is unpublished rather than
        dropped, so whoever took it keeps the record of having done so. The
        runs stay, and are counted, because a run recorded what actually
        happened.
        """
        library_mod.delete_entry(self.root, api_id)
        with suppress(Exception):
            store_mod.retire_corpus_listing(self._store_engine(), api_id)

        leftovers = leftovers or []
        runs = len(evidence_mod.run_dirs(self.root, api_id))
        return {
            "deleted": api_id,
            "endpoints_removed": removed,
            "runs_kept": runs,
            "leftovers": leftovers,
            "detail": (
                f"{api_id} is out of the corpus. {runs} recorded run(s) are kept — a run "
                f"is what happened, not what we say about the API. Projects that "
                f"reference it now show it as missing."
            ),
        }

    def create_endpoint_manual(self, api_id: str, config: dict[str, Any]) -> dict[str, Any]:
        """Write one endpoint definition from an operator's description.

        Produces exactly the object a parser produces, with ``basis: operator``
        throughout. That is what ``BASES`` has an ``operator`` member for, and
        what ``EndpointRuntime`` means by "the engineer's half of the file" --
        nothing new is modelled here, a path is opened to a shape the model
        already had.
        """
        api_name = self.api(api_id).spec.name
        method = str(config.get("method") or "GET").upper()
        path = str(config.get("path") or "").strip()
        if not path.startswith("/"):
            raise WorkbenchError("the path has to start with '/'")

        endpoint_id = bench_slugify(method, path)
        api_dir = self._api_files(api_id)
        written = self._write_manual_endpoint(
            api_id, api_name, api_dir, endpoint_id, method, path, config
        )
        self._keep_api_files(api_id, api_dir)
        return written

    def _write_manual_endpoint(
        self, api_id: str, api_name: str, api_dir: Path, endpoint_id: str,
        method: str, path: str, config: dict[str, Any],
    ) -> dict[str, Any]:
        target = api_dir / "endpoints" / f"{endpoint_id}.yaml"
        if target.exists():
            raise WorkbenchError(
                f"{method} {path} already exists on this API as {endpoint_id!r}. "
                f"Edit it rather than adding it twice."
            )

        protocol = str(config.get("protocol") or "rest_get")
        headers = {
            str(k): str(v) for k, v in (config.get("headers") or {}).items() if str(k).strip()
        }
        # SOAPAction is a header, and it is the one a SOAP endpoint cannot be
        # called without. Kept as an explicit field in the form and folded in
        # here, rather than asking an operator to remember the header's name.
        soap_action = str(config.get("soap_action") or "").strip()
        if soap_action:
            headers["SOAPAction"] = soap_action

        definition = EndpointDefinition(
            id=endpoint_id,
            api_id=api_id,
            source=SourceRef(kind="manual"),
            operation=Operation(
                method=method,
                path=path,
                server=str(config.get("server") or "").strip() or UNKNOWN,
                summary=(config.get("summary") or None),
                description=(config.get("description") or None),
            ),
            declared=Declared(
                authentication=Interpreted(
                    value=str(config.get("auth_note") or "").strip() or UNKNOWN,
                    basis="operator" if config.get("auth_note") else "absent",
                ),
            ),
            runtime=EndpointRuntime(
                headers=headers,
                body=config.get("body") or None,
                accept=str(config.get("accept") or "application/json"),
                notes=(
                    f"Described by hand. protocol={protocol}."
                    + (f" SOAPAction={soap_action}." if soap_action else "")
                ),
            ),
        )
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(dump_endpoint(definition), encoding="utf-8")
        return {
            "api_id": api_id,
            "endpoint_id": endpoint_id,
            "method": method,
            "path": path,
            "protocol": protocol,
            "name": api_name,
        }

    def _write_endpoint_selection(
        self,
        api_id: str,
        operations: tuple[dict[str, Any], ...],
        selected: list[str] | None,
    ) -> tuple[str, ...]:
        """Record the unselected operations as ``bench.yaml``'s ``disabled``.

        Everything the document declares is still imported. That is deliberate
        and it is the whole reason this writes a *disable list* rather than
        filtering the import: Findings 0006 reports the gap between what a
        provider documents and what the corpus holds, and discarding the
        operations nobody picked would destroy the denominator that measurement
        needs. `BenchConfig.disabled` already exists for exactly this — "large
        specifications contain plenty of operations nobody intends to call".

        A re-import therefore does not resurrect what was deselected: the
        endpoint files come back, and this file goes on saying they are off.
        """
        if selected is None:
            return ()
        wanted = set(selected)
        disabled = tuple(
            op["id"] for op in operations if op["id"] not in wanted
        )
        if not disabled:
            return ()

        api_dir = self._api_files(api_id)
        merged = self._write_disabled(api_dir, disabled)
        self._keep_api_files(api_id, api_dir)
        return merged

    def declare_reads_despite_method(
        self, api_id: str, endpoint_id: str, reason: str | None, user: Any = None
    ) -> dict[str, Any]:
        """Record, or withdraw, an operator's claim that this POST is a search.

        The narrow exception of 0015 §7 question 3. It buys one endpoint's POST
        and nothing else: the definition refuses the claim on any other method,
        so the field cannot be reached from a DELETE, and the API-level ban on
        write methods against production is untouched.

        Written into the endpoint's own file, through the same read-edit-reload
        path every other definition edit takes -- the corpus loader is the
        validator, so a claim the model refuses leaves the file as it was.
        """
        api, endpoint = self.endpoint(api_id, endpoint_id)
        said = (reason or "").strip()
        if said and endpoint.operation.method.upper() != "POST":
            raise WorkbenchError(
                f"{endpoint_id} is a {endpoint.operation.method.upper()}. Only a POST "
                f"may be claimed to read — a search that does not fit in a query "
                f"string. Every other non-read method stays refused."
            )
        if said and len(said) < 12:
            # Not a length rule for its own sake: a reason nobody can review is
            # the failure this field exists to avoid, and "ok" is not a reason.
            raise WorkbenchError(
                "say why this POST reads, in a sentence somebody reviewing this "
                "later could weigh. Nothing here can check the claim, which is "
                "exactly why it is written down."
            )

        api_dir = self._api_files(api_id)
        path = api_dir / "endpoints" / f"{endpoint_id}.yaml"
        if not path.exists():
            raise WorkbenchError(f"{api_id} has no endpoint file for {endpoint_id!r}")
        original = path.read_text("utf-8")
        raw = yaml.safe_load(original)
        if not isinstance(raw, dict):
            raise WorkbenchError(f"{api_id}/{endpoint_id}.yaml did not parse to a mapping")
        runtime = dict(raw.get("runtime") or {})
        if said:
            runtime["reads_despite_method"] = said
        else:
            runtime.pop("reads_despite_method", None)
        raw["runtime"] = runtime
        path.write_text(
            yaml.safe_dump(raw, sort_keys=False, allow_unicode=True), encoding="utf-8"
        )
        try:
            self._keep_api_files(api_id, api_dir)
            _, reloaded = self.endpoint(api_id, endpoint_id)
        except Exception as exc:
            path.write_text(original, encoding="utf-8")
            self._keep_api_files(api_id, api_dir)
            raise WorkbenchError(f"the claim was not recorded: {exc}") from exc

        from lab.db.audit import UPDATED, record_change, resolve_user_id  # noqa: PLC0415

        with self._records().session() as session:
            actor_key = self._holder_key(user)
            record_change(
                session, workspace_id=self._records().workspace_id,
                object_type="endpoint", action=UPDATED,
                actor_user_id=resolve_user_id(session, actor_key), actor_key=actor_key,
                object_key=f"{api_id}/{endpoint_id}",
                after={"reads_despite_method": reloaded.runtime.reads_despite_method},
            )
        return self.endpoint_detail(api_id, endpoint_id)

    def _write_disabled(self, api_dir: Path, disabled: tuple[str, ...]) -> tuple[str, ...]:
        path = api_dir / bench_mod.BENCH_CONFIG_FILENAME
        existing = bench_mod.load_bench_config(api_dir)
        merged = tuple(dict.fromkeys((*existing.disabled, *disabled)))
        raw = existing.model_dump(mode="python", exclude_defaults=True)
        raw["disabled"] = list(merged)
        path.write_text(
            "# Per-API investigation defaults.\n"
            "#\n"
            "# `disabled` holds the operations that were not selected when this API\n"
            "# was imported. They are still on disk, and still counted by the surface\n"
            "# audit -- what a provider documents is a fact whether or not we called\n"
            "# it. This file records that nobody chose them.\n\n"
            + yaml.safe_dump(raw, sort_keys=False, allow_unicode=True),
            encoding="utf-8",
        )
        return merged

    def project_runs(self, project_id: str, *, limit: int = 50) -> list[dict[str, Any]]:
        """Runs this project asked for, newest first.

        Read out of the evidence tree by origin rather than out of a per-project
        index: an index would be a second source of truth that can disagree with
        the runs themselves. Evidence stays partitioned by API -- a run observed
        an API, and the project is only who asked.

        A run recorded before origins existed carries none, which is unknown and
        not "no project", so it is simply not attributed here.
        """
        project = self.project(project_id)
        rows: list[dict[str, Any]] = []
        for member in project.members:
            for run_dir in evidence_mod.run_dirs(self.root, member.api):
                manifest = evidence_mod.read_manifest(run_dir)
                origin = (manifest.get("bench") or {}).get("origin") or {}
                if origin.get("project") != project_id:
                    continue
                observations = evidence_mod.read_observations(run_dir)
                rows.append(
                    {
                        "api_id": member.api,
                        "run_id": run_dir.name,
                        "started_at": manifest.get("started_at"),
                        "origin": origin,
                        "endpoints": sorted(
                            {o.get("endpoint_id") for o in observations if o.get("endpoint_id")}
                        ),
                        "request_count": manifest.get("request_count", 0),
                        "outcomes": {
                            status: len([o for o in observations if o.get("status") == status])
                            for status in sorted({o.get("status") for o in observations})
                        },
                    }
                )
        rows.sort(key=lambda r: (r["started_at"] or "", r["run_id"]), reverse=True)
        return rows[:limit]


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
    #: Which of the API's declared connections to use. ``None`` means the API's
    #: own configuration, which is what every API had before targets existed.
    target: str | None = None
    #: Who asked. Attribution only -- neither field reaches the planner, changes
    #: a value, or relaxes a guard. They exist so the run can record its origin,
    #: which is not recoverable after the fact.
    project: str | None = None
    sync: str | None = None
    #: Which ``api`` connection to call through (Proposal 0018 §3.1). Explicit:
    #: nothing fills this in on the caller's behalf, and leaving it unset is
    #: exactly the behaviour that existed before a credential could be chosen.
    connection: str | None = None

    def origin(self) -> RunOrigin:
        """How this execution should describe itself in the manifest."""
        if self.project and self.sync:
            return RunOrigin.from_sync(self.project, self.sync)
        return RunOrigin.ad_hoc(self.project)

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


#: What a project's row says about it, and what each answer means.
#:
#: One of these is a decision and the rest are observations, which is why
#: ``paused`` outranks everything: a project with no destination that somebody
#: has deliberately locked is *locked*, and reporting the gap instead would hide
#: the only state that changes what Forge API will do.
#:
#: The three "missing" answers are the three halves of a working integration --
#: something to call it with, and somewhere to put the result -- and they are
#: kept apart because each sends a person to a different screen. ``tone`` is what
#: the interface colours by: ``ok`` runs, ``bad`` is stopped on purpose, ``warn``
#: is unfinished.
_PROJECT_STATES: dict[str, tuple[str, str]] = {
    "active": ("Active", "ok"),
    "paused": ("Paused", "bad"),
    "missing_apis": ("Missing APIs", "warn"),
    "missing_source": ("Missing Source", "warn"),
    "missing_destination": ("Missing Destination", "warn"),
    "missing_source_and_destination": ("Missing Source and Destination", "warn"),
}


def _declared_scheme(auth: Any) -> dict[str, Any]:
    """An API's own auth block as a connection scheme: type, where the key
    goes, the bearer word, and the reference it names. Never a value."""
    mode = str(auth.mode)
    parameter = None
    if mode == "api_key_header":
        parameter = auth.header_name
    elif mode == "api_key_query":
        parameter = auth.query_param
    return {
        "type": mode,
        "parameter": parameter,
        "scheme": auth.scheme if mode == "bearer" else None,
        "required": bool(auth.required),
        "secret_ref": auth.secret_ref or (f"env:{auth.env_var}" if auth.env_var else None),
    }


def _nothing_to_extract(interactions: Any, manifest: dict[str, Any]) -> str:
    """Why a sync had nothing to extract: the cause before the effect.

    "No JSON body" is what happened to the extractor; what happened to the
    person is that the API said 403 to a call that carried no key. The
    recorded interaction has the status and the content type, and the
    manifest says whether a credential was presented, so the sentence can
    name those and say where the fix is.
    """
    first = next(iter(interactions), None)
    if first is None:
        return "no request was recorded, so there was nothing to extract. Nothing was written"
    response = first.get("response") or {}
    status = response.get("status")
    headers = {str(k).lower(): v for k, v in (response.get("headers") or {}).items()}
    kind = headers.get("content-type")
    said = f"the API answered {status}" if status is not None else "the API answered"
    said += f" ({kind})" if kind else ""
    said += " with no JSON body, so there was nothing to extract"
    if status in (401, 403) and not (manifest.get("bench") or {}).get("credential"):
        said += (
            "; the call presented no credential — open the call and choose one under "
            "Credential"
        )
    return said + ". Nothing was written"


def _project_state(
    project: Project, members: list[dict[str, Any]], syncs: tuple[Any, ...]
) -> dict[str, Any]:
    """The project's state, derived from what it holds -- except when it is locked.

    "Source" here is a call to make, not an API: a project can reference
    Yardi and still have nothing to run, and those are two different gaps with
    two different next actions. ``Missing APIs`` is the emptier case -- no API
    at all -- and it is reported first because adding a sync is not possible
    until an API is there.

    A membership pointing at an API that has left the corpus is *not* folded in
    here. It is already rendered per row as ``missing``, and calling the project
    "Missing APIs" when it holds three would be a worse sentence than the one the
    row already tells.
    """
    if project.paused:
        state = "paused"
    elif not members:
        state = "missing_apis"
    else:
        no_source = not syncs
        no_destination = not project.destinations
        state = {
            (True, True): "missing_source_and_destination",
            (True, False): "missing_source",
            (False, True): "missing_destination",
            (False, False): "active",
        }[(no_source, no_destination)]

    label, tone = _PROJECT_STATES[state]
    return {"id": state, "label": label, "tone": tone}


def _credential_placement(auth: AuthConfig) -> dict[str, Any]:
    """Where the credential will be attached, rendered with a literal placeholder.

    Derived from the *configuration* — mode, header name, query parameter,
    scheme — and never from a resolved value. Nothing here obtains a credential,
    and nothing here may: the preview has to be safe to render on a machine
    where the credential exists, which is precisely the machine where a mistake
    would matter. ``tests/test_secrets.py`` enforces that structurally over this
    whole module.

    Forge API has made the opposite mistake once already. ``attachment_scheme``
    records it: deriving the scheme from the header's *value* wrote a bare API
    key into evidence as though it were the scheme's name. Same trap, one layer
    up, so the rule is the same.
    """
    match auth.mode:
        case AuthMode.API_KEY_HEADER:
            return {"kind": "header", "name": auth.header_name,
                    "rendered": f"{auth.header_name}: {REDACTED}"}
        case AuthMode.API_KEY_QUERY:
            return {"kind": "query", "name": auth.query_param,
                    "rendered": f"{auth.query_param}={REDACTED}"}
        case AuthMode.BEARER:
            return {"kind": "header", "name": auth.header_name,
                    "rendered": f"{auth.header_name}: {auth.scheme} {REDACTED}"}
    return {"kind": None, "name": None,
            "rendered": "no credential is attached to this request"}


def _db_user_id(user: Any) -> int | None:
    """The `app_user` row id behind a signed-in account, when it has one.

    Accounts made through sign-up carry ``db:<id>``; a file-declared account
    has no row, and the invitation then records nobody -- which is true.
    """
    key = getattr(user, "id", None)
    if isinstance(key, str) and key.startswith("db:") and key[3:].isdigit():
        return int(key[3:])
    return None


def _declares_path(endpoint: Any, path: str) -> bool:
    """Whether a documented 2xx response of ``endpoint`` declares ``path``.

    A document is allowed to be incomplete, so a ``False`` here is a warning
    and never a refusal: the field may well be in the real response. It is
    said because a binding to a field nobody documented is the likeliest
    typo, and the cheapest one to catch before a request is spent.
    """
    for response in getattr(endpoint, "responses", ()):
        if str(response.status).startswith("2") and path in response.schema_paths:
            return True
    return False


def _plain_validation_message(exc: ValueError) -> str:
    """The validator's own sentence, out of pydantic's report of it.

    A ``ValidationError`` wraps every ``ValueError`` a validator raised in a
    location, a type and a URL. The person reading the screen wants the
    sentence; the rest is for whoever is debugging the model.
    """
    errors = getattr(exc, "errors", None)
    if errors is None:
        return str(exc)
    messages = []
    for error in errors():
        message = str(error.get("msg", ""))
        # pydantic prefixes a validator's ValueError with "Value error, ".
        messages.append(message.removeprefix("Value error, "))
    return "; ".join(m for m in messages if m) or str(exc)


def _plan_json(
    plan: Any, api: BenchApi, target: Any = None, *,
    auth: AuthConfig | None = None, selected: Any = None,
) -> dict[str, Any]:
    """A plan, with the URL as it would be sent and secrets never in it.

    Credentials are applied at the transport, not here, so a planned URL cannot
    contain one. The preview says *whether* a credential will be attached and
    which reference it comes from, which is what an engineer needs to interpret
    a 401 without ever seeing the value.
    """
    auth = auth or api.auth_for(target)
    query = "&".join(f"{k}={v}" for k, v in sorted(plan.query.items()))
    credential = credential_view(api.spec, auth)
    if selected is not None:
        # A selected credential replaces the API's block whole rather than merging with it,
        # the same way a target's does: "which fields inherit?" is a question
        # with no good answer.
        credential["authentication"]["configured"] = selected.type != "none"
        credential["authentication"]["required"] = selected.type != "none"
        credential["authentication"]["mode"] = selected.type
        credential["authentication"]["from_credential"] = selected.id
    elif target is not None and target.auth is not None:
        credential["authentication"]["required"] = target.auth.required
        credential["authentication"]["mode"] = str(target.auth.mode)
        credential["authentication"]["from_target"] = target.id
    return {
        "executable": plan.executable,
        # Which connection built this request, and which layer supplied the root
        # of its URL. Both are on the plan itself, so what the preview shows and
        # what the run records cannot disagree.
        "target": plan.target,
        "server_source": plan.server_source,
        "method": plan.method,
        "url": plan.url,
        "full_url": f"{plan.url}?{query}" if query else plan.url,
        "query": {k: str(v) for k, v in sorted(plan.query.items())},
        "headers": dict(sorted(plan.headers.items())),
        "body": plan.body,
        "provenance": dict(sorted(plan.provenance.items())),
        # Where the credential goes, with a literal placeholder. Never a value:
        # see `_credential_placement`.
        "credential_placement": _credential_placement(auth),
        "blocked": str(plan.blocked) if plan.blocked else None,
        "detail": plan.detail,
        # `detail` is written for somebody who knows this codebase; `diagnosis`
        # is written for somebody who has to go and ask another team. The
        # preview is exactly where the second reader is standing.
        "diagnosis": diag.to_json() if (diag := plan.diagnose()) else None,
        "credential": {
            **credential,
            # A credential whose state is `unresolved` will not be attached --
            # there is nothing to attach -- but that is not the same fact as
            # `absent`, so the status travels beside the boolean rather than
            # being flattened into it.
            "will_attach": (
                credential["authentication"]["configured"]
                and credential["credential"]["status"] == str(SecretStatus.PRESENT)
            ),
            "env_var": api.auth_spec_for(target).env_var,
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
