"""HTTP routes for the workbench. JSON in, JSON out, plus one static page.

Thin on purpose. Every route is a call into :mod:`lab.workbench.service`, which
is itself a call into ``lab.bench``. Nothing in this module decides anything
about an API, and nothing in it sends a request to one.

Bound to localhost by default. The workbench reads a corpus, spends a request
budget against third-party providers and holds credentials in its process
environment; none of that should be reachable from the network by accident.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from lab.discover import MAX_SPEC_BYTES
from lab.workbench import __version__
from lab.workbench.service import (
    EXPERIMENT_SETTINGS,
    RunRequest,
    Workbench,
    WorkbenchError,
)

STATIC_DIR = Path(__file__).parent / "static"


class RunPayload(BaseModel):
    """What the browser posts to preview or execute."""

    parameters: dict[str, Any] = Field(default_factory=dict)
    headers: dict[str, str] = Field(default_factory=dict)
    accept: str | None = None
    start: str | None = None
    end: str | None = None
    experiments: list[str] = Field(default_factory=list)
    experiment_config: dict[str, dict[str, Any]] = Field(default_factory=dict)
    allow_evaluation: bool = False
    #: Which authentication profile to use. Explicit; never defaulted.
    auth_profile: str | None = None
    #: Which declared connection to use. ``None`` is the API's own configuration.
    target: str | None = None
    #: Attribution, for the run's manifest. Not part of the request: neither
    #: field reaches the planner or changes a value that is sent.
    project: str | None = None
    saved_request: str | None = None

    def to_request(self) -> RunRequest:
        return RunRequest(
            parameters=dict(self.parameters),
            headers=dict(self.headers),
            accept=self.accept,
            start=self.start,
            end=self.end,
            experiments=list(self.experiments),
            experiment_config=dict(self.experiment_config),
            allow_evaluation=self.allow_evaluation,
            target=self.target,
            project=self.project,
            saved_request=self.saved_request,
            auth_profile=self.auth_profile,
        )


class ProjectPayload(BaseModel):
    """A new project. Nothing about an API can be declared here."""

    name: str
    description: str | None = None
    tags: list[str] = []
    notes: str | None = None


class MemberPayload(BaseModel):
    """Adding an API to a project: a reference by corpus id, and nothing else."""

    api_id: str


class AnalyzePayload(BaseModel):
    """A specification to read. Reading it grants nothing at runtime."""

    url: str
    name: str | None = None


class CreateApiPayload(BaseModel):
    """A reviewed proposal. There is no field a secret value could occupy."""

    draft_id: str
    config: dict[str, Any] = Field(default_factory=dict)
    #: Which project to add the new API to, when the flow started inside one.
    project: str | None = None
    #: Endpoint ids to enable. ``None`` means every operation the document
    #: declares — the behaviour before a selection step existed, and what a
    #: client that does not send the field still gets.
    selected_endpoints: list[str] | None = None


class ManualApiPayload(BaseModel):
    """An API described by a person. No document, and no field for a secret."""

    api_id: str
    name: str
    provider: str = "unknown"
    base_url: str
    allowed_hosts: list[str] = Field(default_factory=list)
    tier: str = "C"
    auth_mode: str = "none"
    auth_secret_ref: str | None = None
    auth_header_name: str | None = None
    auth_query_param: str | None = None
    auth_required: bool = False
    max_requests: int = 20
    min_interval_seconds: float = 1.0
    notes: str | None = None
    approved_hosts: bool = False
    project: str | None = None


class ManualEndpointPayload(BaseModel):
    """One endpoint an operator knows and no document describes."""

    method: str = "GET"
    path: str
    #: rest_get | rest_json | soap. Recorded on the definition's runtime notes;
    #: what it changes today is which fields the form asks for.
    protocol: str = "rest_get"
    server: str | None = None
    summary: str | None = None
    description: str | None = None
    soap_action: str | None = None
    headers: dict[str, str] = Field(default_factory=dict)
    body: Any = None
    accept: str = "application/json"
    auth_note: str | None = None


class ProfilePayload(BaseModel):
    """An authentication profile as the browser posts it.

    There is no field a credential value could occupy — the same property the
    stored model has, asserted at the boundary as well as at the model.
    """

    name: str
    type: str = "none"
    #: Which side this profile authenticates: source, destination, or both.
    #: ``both`` is the default so an existing client that does not send the
    #: field keeps creating profiles that work exactly where they did.
    category: str = "both"
    #: The API this profile answers, when it answers only one. A second axis
    #: beside ``category``, not a third value of it — see AuthProfile.bound_api.
    bound_api: str | None = None
    tags: list[str] = Field(default_factory=list)
    description: str | None = None
    parameter: str | None = None
    scheme: str | None = None
    scopes: list[str] = Field(default_factory=list)
    secret_ref: str | None = None
    notes: str | None = None


class DestinationPayload(BaseModel):
    """A destination as the browser posts it.

    ``config`` carries connection *metadata* only — account, warehouse, database,
    schema, role. There is no field a credential could occupy here, exactly as
    there is none on the stored model: the password is reached through
    ``auth_profile_id`` and lives behind a secret reference.
    """

    name: str
    type: str = "http"
    description: str | None = None
    config: dict[str, str] = Field(default_factory=dict)
    auth_profile_id: str | None = None
    notes: str | None = None


class ProjectDestinationPayload(BaseModel):
    """Associating a workspace destination with a project. A reference only."""

    destination_id: str


class RunPlanPayload(BaseModel):
    """How a load should treat what is already in the table.

    ``append`` adds; ``replace`` truncates first, so re-running leaves the table
    holding exactly what this load put there. Nothing else is offered: an
    incremental mode would need a record identity the laboratory has measured it
    cannot yet establish.
    """

    mode: str = "append"


class PlanPayload(BaseModel):
    """An ingestion plan as the browser posts it: two references and a decision.

    No destination configuration and no source configuration. Both sides are ids
    pointing at things the project already has.
    """

    name: str
    saved_request_id: str
    destination_id: str | None = None
    dataset_path: str | None = None
    destination_table: str | None = None
    description: str | None = None
    notes: str | None = None


class SavedRequestPayload(BaseModel):
    """A saved request as the browser posts it.

    ``allow_evaluation`` is deliberately absent, as it is from the stored model:
    a per-act safety decision must not become a persisted standing bypass.
    """

    name: str
    description: str | None = None
    api_id: str | None = None
    endpoint_id: str | None = None
    request: RunPayload = Field(default_factory=RunPayload)


def create_app(root: Path | None = None) -> FastAPI:
    """Build the workbench application over one repository root."""
    workbench = Workbench(root=Path(root).resolve() if root else Path.cwd())

    app = FastAPI(
        title="API Intelligence Workbench",
        version=__version__,
        docs_url="/api/docs",
        openapi_url="/api/openapi.json",
    )
    app.state.workbench = workbench

    @app.exception_handler(WorkbenchError)
    async def _workbench_error(request: Request, exc: WorkbenchError) -> JSONResponse:
        # A refusal is a result the engineer needs to read, not a stack trace.
        return JSONResponse(status_code=400, content={"error": str(exc)})

    # -- catalog -----------------------------------------------------------

    @app.get("/api/health")
    def health() -> dict[str, Any]:
        return {
            "status": "ok",
            "version": __version__,
            "root": str(workbench.root),
            "api_count": len(workbench.api_ids()),
        }

    @app.get("/api/apis")
    def list_apis() -> dict[str, Any]:
        return {"apis": workbench.catalog()}

    @app.get("/api/apis/{api_id}")
    def get_api(api_id: str) -> dict[str, Any]:
        return workbench.api_detail(api_id)

    # -- adding an API the laboratory does not hold yet ---------------------
    #
    # Declared before /api/apis/{api_id} so "analyze" cannot be read as an id.

    @app.post("/api/apis/analyze")
    def analyze_spec(payload: AnalyzePayload) -> dict[str, Any]:
        """Read a specification and propose a configuration. Writes nothing."""
        return workbench.analyse_spec(payload.url, name=payload.name)

    @app.post("/api/apis/analyze/upload")
    async def analyze_upload(request: Request, name: str | None = None) -> dict[str, Any]:
        """Read an uploaded specification. The body is the document's bytes.

        Raw bytes rather than multipart: a ``File`` is a ``Blob``, so the browser
        can post it as the body directly, and the laboratory does not acquire a
        dependency on a form parser to accept one file. The filename is not sent
        and is not wanted — the media type comes from the content, so nothing
        about the uploader's machine reaches the process.

        From the bytes onward this is the same code path as the URL flow.
        """
        declared = request.headers.get("content-length")
        if declared and declared.isdigit() and int(declared) > MAX_SPEC_BYTES:
            raise HTTPException(
                413, f"a specification may not exceed {MAX_SPEC_BYTES:,} bytes"
            )
        return workbench.analyse_upload(await request.body(), name=name)

    @app.post("/api/apis/analyze/{draft_id}/discard")
    def discard_draft(draft_id: str) -> dict[str, Any]:
        return workbench.discard_draft(draft_id)

    @app.get("/api/secrets")
    def list_secrets() -> dict[str, Any]:
        """Every credential reference the workspace declares, and its state.

        An inventory. There is deliberately no POST: a value never enters this
        process through the interface.
        """
        return workbench.secrets()

    @app.post("/api/apis/manual")
    def create_api_manual_route(payload: ManualApiPayload) -> dict[str, Any]:
        """Create an API nobody has a document for. SOAP, or simply undocumented."""
        data = payload.model_dump()
        project = data.pop("project", None)
        return workbench.create_api_manual(data, project)

    @app.post("/api/apis/{api_id}/endpoints")
    def create_endpoint_manual_route(
        api_id: str, payload: ManualEndpointPayload
    ) -> dict[str, Any]:
        """Add one endpoint by hand, to any API."""
        return workbench.create_endpoint_manual(api_id, payload.model_dump())

    @app.post("/api/apis")
    def create_api_route(payload: CreateApiPayload) -> dict[str, Any]:
        """Create the API from a reviewed draft, import it, and add it to a project."""
        return workbench.create_api_from_draft(
            payload.draft_id,
            config=payload.config,
            project=payload.project,
            selected_endpoints=payload.selected_endpoints,
        )

    @app.get("/api/apis/{api_id}/targets")
    def get_targets(api_id: str) -> dict[str, Any]:
        """The connections this API declares. References and states, never values."""
        return {"targets": workbench.targets(api_id)}

    @app.get("/api/apis/{api_id}/overview")
    def get_overview(api_id: str) -> dict[str, Any]:
        return workbench.overview(api_id)

    @app.get("/api/apis/{api_id}/surface")
    def get_surface(api_id: str) -> dict[str, Any]:
        """The documented → … → unresolved funnel, per endpoint and in total."""
        return workbench.surface(api_id)

    @app.get("/api/apis/{api_id}/compare")
    def compare_runs(api_id: str, left: str, right: str) -> dict[str, Any]:
        return workbench.compare(api_id, left, right)

    # -- endpoints ---------------------------------------------------------

    @app.get("/api/apis/{api_id}/endpoints")
    def list_endpoints(
        api_id: str,
        q: str | None = None,
        method: list[str] | None = Query(default=None),
        offset: int = 0,
        limit: int = Query(default=100, le=1000),
    ) -> dict[str, Any]:
        return workbench.endpoints(
            api_id, query=q, methods=method, offset=offset, limit=limit
        )

    @app.get("/api/apis/{api_id}/endpoints/{endpoint_id}")
    def get_endpoint(
        api_id: str, endpoint_id: str, target: str | None = None,
        project: str | None = None,
    ) -> dict[str, Any]:
        return workbench.endpoint_detail(
            api_id, endpoint_id, target_id=target, project_id=project
        )

    @app.get("/api/apis/{api_id}/endpoints/{endpoint_id}/source")
    def get_endpoint_source(api_id: str, endpoint_id: str) -> dict[str, Any]:
        return {"source": workbench.endpoint_source(api_id, endpoint_id)}

    @app.get("/api/apis/{api_id}/endpoints/{endpoint_id}/experiments")
    def get_experiments(api_id: str, endpoint_id: str) -> dict[str, Any]:
        return {
            "experiments": workbench.experiments_for(api_id, endpoint_id),
            "settings_schema": EXPERIMENT_SETTINGS,
        }

    # -- actions -----------------------------------------------------------

    @app.post("/api/apis/{api_id}/endpoints/{endpoint_id}/preview")
    def preview(api_id: str, endpoint_id: str, payload: RunPayload) -> dict[str, Any]:
        """Resolve the request without sending it. No run directory is created."""
        return workbench.preview(api_id, endpoint_id, payload.to_request())

    @app.post("/api/apis/{api_id}/endpoints/{endpoint_id}/execute")
    def execute(api_id: str, endpoint_id: str, payload: RunPayload) -> dict[str, Any]:
        """Send. The only route that spends request budget, via ``lab.bench``."""
        return workbench.execute(api_id, endpoint_id, payload.to_request())

    # -- projects ----------------------------------------------------------
    #
    # A project is navigation context, not a second identity for an API. So
    # there is deliberately no /api/projects/{p}/apis/{a}/endpoints/... family:
    # an endpoint has one URL, whichever project you reached it through, and a
    # link to it stays a link to it.

    # -- authentication profiles -------------------------------------------
    #
    # Workspace-level, deliberately not under /api/projects/{id}. A profile is
    # not owned by a project: the same one answers requests in any number of
    # them, and a project-scoped URL would say otherwise.

    @app.get("/api/profiles")
    def list_profiles() -> dict[str, Any]:
        return workbench.profiles()

    @app.post("/api/profiles")
    def create_profile(payload: ProfilePayload) -> dict[str, Any]:
        return workbench.create_profile(payload.model_dump())

    @app.get("/api/profiles/{profile_id}")
    def get_profile(profile_id: str) -> dict[str, Any]:
        return workbench.profile_detail(profile_id)

    @app.put("/api/profiles/{profile_id}")
    def update_profile(profile_id: str, payload: ProfilePayload) -> dict[str, Any]:
        return workbench.update_profile(profile_id, payload.model_dump())

    @app.delete("/api/profiles/{profile_id}")
    def delete_profile(profile_id: str) -> dict[str, Any]:
        """Remove a profile. Saved requests naming it keep the selection.

        They report it as missing rather than silently going unauthenticated --
        and with profiles shared across projects, that matters more than it did:
        a deletion reaches work the person deleting it may never have seen.
        """
        return workbench.delete_profile(profile_id)

    # -- destinations ------------------------------------------------------
    #
    # Workspace-level, beside profiles and for the same reason: two projects
    # writing to one warehouse must not be able to hold two versions of it. The
    # project-scoped routes below associate a destination with a project; they
    # never define one.

    @app.get("/api/destinations")
    def list_destinations() -> dict[str, Any]:
        return workbench.destinations()

    @app.post("/api/destinations")
    def create_destination(payload: DestinationPayload) -> dict[str, Any]:
        return workbench.create_destination(payload.model_dump())

    @app.get("/api/destinations/{destination_id}")
    def get_destination(destination_id: str) -> dict[str, Any]:
        return workbench.destination_detail(destination_id)

    @app.put("/api/destinations/{destination_id}")
    def update_destination(
        destination_id: str, payload: DestinationPayload
    ) -> dict[str, Any]:
        return workbench.update_destination(destination_id, payload.model_dump())

    @app.delete("/api/destinations/{destination_id}")
    def delete_destination(destination_id: str) -> dict[str, Any]:
        """Remove a destination. Projects and plans naming it keep the reference."""
        return workbench.delete_destination(destination_id)

    @app.post("/api/destinations/{destination_id}/test")
    def test_destination(destination_id: str) -> dict[str, Any]:
        """Contact the destination once, explicitly.

        A POST because it reaches outside the machine. Nothing tests a
        destination as a side effect of creating or editing one -- the same rule
        the source side follows, where a saved request never sends itself.
        """
        return workbench.test_destination(destination_id)

    @app.get("/api/projects")
    def list_projects() -> dict[str, Any]:
        return {"projects": workbench.projects()}

    @app.post("/api/projects")
    def create_project(payload: ProjectPayload) -> dict[str, Any]:
        return workbench.create_project(
            payload.name,
            payload.notes,
            description=payload.description,
            tags=tuple(payload.tags),
        )

    @app.get("/api/projects/{project_id}")
    def get_project(project_id: str) -> dict[str, Any]:
        return workbench.project_detail(project_id)

    @app.post("/api/projects/{project_id}/apis")
    def add_api(project_id: str, payload: MemberPayload) -> dict[str, Any]:
        """Add an API by reference. No part of its definition is copied."""
        return workbench.add_member(project_id, payload.api_id)

    @app.delete("/api/projects/{project_id}/apis/{api_id}")
    def remove_api(project_id: str, api_id: str) -> dict[str, Any]:
        return workbench.remove_member(project_id, api_id)

    @app.get("/api/projects/{project_id}/requests/{request_id}")
    def get_saved_request(project_id: str, request_id: str) -> dict[str, Any]:
        return workbench.saved_request(project_id, request_id)

    @app.post("/api/projects/{project_id}/requests")
    def create_saved_request(
        project_id: str, payload: SavedRequestPayload
    ) -> dict[str, Any]:
        if not payload.api_id or not payload.endpoint_id:
            raise HTTPException(400, "a saved request needs api_id and endpoint_id")
        return workbench.create_saved_request(
            project_id,
            name=payload.name,
            description=payload.description,
            api_id=payload.api_id,
            endpoint_id=payload.endpoint_id,
            request=payload.request.to_request(),
        )

    @app.put("/api/projects/{project_id}/requests/{request_id}")
    def update_saved_request(
        project_id: str, request_id: str, payload: SavedRequestPayload
    ) -> dict[str, Any]:
        """Overwrite a saved request. No recorded run is affected."""
        return workbench.update_saved_request(
            project_id,
            request_id,
            name=payload.name,
            description=payload.description,
            request=payload.request.to_request(),
        )

    @app.delete("/api/projects/{project_id}/requests/{request_id}")
    def delete_saved_request(project_id: str, request_id: str) -> dict[str, Any]:
        return workbench.delete_saved_request(project_id, request_id)

    @app.post("/api/projects/{project_id}/destinations")
    def add_project_destination(
        project_id: str, payload: ProjectDestinationPayload
    ) -> dict[str, Any]:
        """Associate a destination with this project. Nothing is copied."""
        return workbench.add_project_destination(project_id, payload.destination_id)

    @app.delete("/api/projects/{project_id}/destinations/{destination_id}")
    def remove_project_destination(project_id: str, destination_id: str) -> dict[str, Any]:
        """Drop the association. The destination itself is untouched."""
        return workbench.remove_project_destination(project_id, destination_id)

    @app.post("/api/projects/{project_id}/plans")
    def create_plan(project_id: str, payload: PlanPayload) -> dict[str, Any]:
        """Create an ingestion plan, optionally selecting a destination now."""
        return workbench.create_plan(project_id, payload.model_dump())

    @app.put("/api/projects/{project_id}/plans/{plan_id}")
    def update_plan(project_id: str, plan_id: str, payload: PlanPayload) -> dict[str, Any]:
        return workbench.update_plan(project_id, plan_id, payload.model_dump())

    @app.delete("/api/projects/{project_id}/plans/{plan_id}")
    def delete_plan(project_id: str, plan_id: str) -> dict[str, Any]:
        return workbench.delete_plan(project_id, plan_id)

    @app.post("/api/projects/{project_id}/plans/{plan_id}/run")
    def run_plan(
        project_id: str, plan_id: str, payload: RunPlanPayload | None = None
    ) -> dict[str, Any]:
        """Execute the plan's source and load the result into its destination.

        A POST because it spends request budget against a provider AND writes to
        a warehouse. Nothing runs a plan as a side effect of creating or editing
        one -- the same rule the rest of the workbench follows.
        """
        return workbench.run_plan(
            project_id, plan_id, mode=(payload.mode if payload else "append"))

    @app.get("/api/projects/{project_id}/runs")
    def project_runs(project_id: str, limit: int = 50) -> dict[str, Any]:
        """Runs attributed to this project, read out of the evidence tree."""
        return {"runs": workbench.project_runs(project_id, limit=limit)}

    # -- evidence ----------------------------------------------------------

    @app.get("/api/apis/{api_id}/runs")
    def list_runs(
        api_id: str, endpoint: str | None = None, limit: int = 50
    ) -> dict[str, Any]:
        return {"runs": workbench.runs(api_id, endpoint_id=endpoint, limit=limit)}

    @app.get("/api/apis/{api_id}/runs/{run_id}")
    def get_run(api_id: str, run_id: str) -> dict[str, Any]:
        return workbench.run_detail(api_id, run_id)

    # -- the page ----------------------------------------------------------

    #: The page and its assets are never cached.
    #:
    #: A cached shell outlives the server that served it, and the result is the
    #: worst possible failure mode for a local tool: the page renders, every
    #: API call fails, and it reads as "the app is broken" rather than "nothing
    #: is listening on this port". It also means an edit to app.js is visible on
    #: reload, which for a research instrument matters more than a byte of
    #: bandwidth on localhost.
    NO_STORE = {"Cache-Control": "no-store, must-revalidate", "Pragma": "no-cache"}

    if STATIC_DIR.exists():
        app.mount(
            "/static",
            StaticFiles(directory=STATIC_DIR),
            name="static",
        )

        @app.middleware("http")
        async def _no_store(request: Request, call_next):
            response = await call_next(request)
            if request.url.path == "/" or request.url.path.startswith("/static"):
                response.headers.update(NO_STORE)
            return response

        @app.get("/")
        def index() -> FileResponse:
            return FileResponse(STATIC_DIR / "index.html", headers=NO_STORE)

    else:  # pragma: no cover - only if the package is installed without assets

        @app.get("/")
        def index_missing() -> dict[str, str]:
            raise HTTPException(500, "workbench static assets are missing")

    return app


#: Module-level application for ``uvicorn lab.workbench.app:app``.
#:
#: ``bench serve`` sets ``LAB_WORKBENCH_ROOT`` before starting uvicorn, because
#: with ``--reload`` the app is imported in a subprocess whose working directory
#: is not guaranteed to be the repository root.
app = create_app(Path(os.environ["LAB_WORKBENCH_ROOT"]) if os.environ.get(
    "LAB_WORKBENCH_ROOT") else None)
