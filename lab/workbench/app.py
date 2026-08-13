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
        )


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

    @app.get("/api/apis/{api_id}/overview")
    def get_overview(api_id: str) -> dict[str, Any]:
        return workbench.overview(api_id)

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
    def get_endpoint(api_id: str, endpoint_id: str) -> dict[str, Any]:
        return workbench.endpoint_detail(api_id, endpoint_id)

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
