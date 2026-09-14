"""HTTP routes for Forge API. JSON in, JSON out, plus one static page.

Thin on purpose. Every route is a call into :mod:`lab.workbench.service`, which
is itself a call into ``lab.bench``. Nothing in this module decides anything
about an API, and nothing in it sends a request to one.

Bound to localhost by default. Forge API reads a corpus, spends a request
budget against third-party providers and holds credentials in its process
environment; none of that should be reachable from the network by accident.
"""

from __future__ import annotations

import json
import os
import threading
import time
from pathlib import Path
from typing import Any
from urllib.parse import quote

from fastapi import FastAPI, HTTPException, Query, Request, Response
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from pydantic import AliasChoices, BaseModel, ConfigDict, Field

from lab.access import (
    SESSION_COOKIE,
    accounts,
    authenticate,
    google,
    invitations,
    mail,
    microsoft,
    tokens,
)
from lab.access import registry as access_mod
from lab.access.mail import LinkStore
from lab.access.model import ROLES, USER
from lab.access.oauth import OAuthUnavailable, StateStore
from lab.access.permissions import platform_capabilities_for
from lab.access.registry import AccessError
from lab.access.session import AuthenticationFailed
from lab.db.records import current_workspace, workspace_for_user
from lab.discover import MAX_SPEC_BYTES
from lab.platform.cache import cache_for
from lab.workbench import __version__
from lab.workbench.service import (
    EXPERIMENT_SETTINGS,
    RunRequest,
    Workbench,
    WorkbenchError,
)

STATIC_DIR = Path(__file__).parent / "static"


def record_event(*args: Any, **kwargs: Any) -> None:
    """Record one input event, if a mirror is configured. Never raises.

    Imported lazily and wrapped here so this module has no import-time
    dependency on SQLAlchemy: Forge API runs with the database extra
    uninstalled, and must.
    """
    try:
        from lab.db.telemetry import record_event as write

        write(*args, **kwargs)
    except Exception:  # pragma: no cover - a mirror must never block the tool
        return


def _telemetry_workspace(app: Any, root: Path) -> int | None:
    """The workspace id for this root, looked up once and remembered.

    ``None`` until somebody runs ``bench db sync`` — an event recorded before
    the workspace exists is still a true event, and attributing it to a
    workspace that has not been mirrored would be inventing one.
    """
    if app.state.telemetry_workspace is not None:
        return app.state.telemetry_workspace
    try:
        from sqlalchemy import select

        from lab.db.engine import session_scope
        from lab.db.models import Workspace

        with session_scope(app.state.telemetry_engine) as session:
            app.state.telemetry_workspace = session.execute(
                select(Workspace.id).filter_by(root_path=str(root))
            ).scalar_one_or_none()
    except Exception:  # pragma: no cover
        app.state.telemetry_workspace = None
    return app.state.telemetry_workspace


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
    #: Which ``api`` connection to call through (Proposal 0018 §3.1). Explicit
    #: too, and exclusive with ``auth_profile``: two answers are refused.
    connection: str | None = None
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
            connection=self.connection,
        )


class WorkspaceNamePayload(BaseModel):
    """What this workspace is called. A name, and nothing that grants anything.

    At module level like every other payload here, and that is not a style
    choice: this file uses `from __future__ import annotations`, so FastAPI
    resolves a route's type hints against the *module* namespace. A model
    defined inside `create_app` cannot be found there, and the symptom is not
    an error -- the parameter is silently treated as a query string, and the
    route answers "field required" for a body that was sent correctly.
    """

    model_config = ConfigDict(extra="forbid")

    name: str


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


class PaymentPayload(BaseModel):
    """What was bought, for whom. Fifty cents, an owner and two seats, by default."""

    slug: str
    owner: str
    seats: int = Field(default=3, ge=1, le=50)
    amount_cents: int = Field(default=50, ge=0)


class InvitePayload(BaseModel):
    """An address and what it becomes. No password: they choose one on arrival."""

    email: str
    role: str = "member"
    days: int = Field(default=14, ge=1, le=90)


class ReadsDespiteMethodPayload(BaseModel):
    """Why this POST reads. ``None`` withdraws the claim."""

    reason: str | None = None


class SanityCheckPayload(BaseModel):
    """How big a batch, and on whose behalf. Nothing about what to send."""

    size: int = Field(default=6, ge=1, le=12)
    target: str | None = None
    project: str | None = None
    auth_profile: str | None = None
    connection: str | None = None


class CheckDraftPayload(BaseModel):
    """The configuration under review, as it stands. Nothing is written."""

    config: dict[str, Any] = Field(default_factory=dict)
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
    documentation_url: str | None = None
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


class BuildListingPayload(BaseModel):
    """A catalog entry described by hand, from the queue.

    The same shape :class:`ManualApiPayload` has, with the fields the queue can
    fill left optional -- id, name, provider, documentation, authentication
    default to what the listing knows -- and the two it cannot fill required
    of the person: the base URL, and (optionally, but usually) the first
    endpoints. No field for a secret, as everywhere.
    """

    api_id: str | None = None
    name: str | None = None
    provider: str | None = None
    base_url: str
    allowed_hosts: list[str] = Field(default_factory=list)
    tier: str = "C"
    auth_mode: str | None = None
    auth_secret_ref: str | None = None
    auth_header_name: str | None = None
    auth_query_param: str | None = None
    auth_required: bool = False
    max_requests: int = 20
    min_interval_seconds: float = 1.0
    documentation_url: str | None = None
    notes: str | None = None
    approved_hosts: bool = False
    endpoints: list[ManualEndpointPayload] = Field(default_factory=list)
    note: str | None = None


class ProfilePayload(BaseModel):
    """An authentication profile as the browser posts it.

    There is no field a credential value could occupy — the same property the
    stored model has, asserted at the boundary as well as at the model.
    """

    name: str
    type: str = "none"
    #: The API this profile answers, when it answers only one. A ``category``
    #: naming a side used to sit beside this, and is ignored if an older client
    #: still sends it — see AuthProfile.bound_api for the one axis that stays.
    bound_api: str | None = None
    tags: list[str] = Field(default_factory=list)
    description: str | None = None
    parameter: str | None = None
    scheme: str | None = None
    scopes: list[str] = Field(default_factory=list)
    secret_ref: str | None = None
    notes: str | None = None


class DestinationPayload(BaseModel):
    """A destination as the browser posts it: a connection that writes.

    The same shape as :class:`ConnectionPayload` without ``direction``, which
    this endpoint pins. Kept as its own model because the project and plan
    screens post here, and because a payload that silently accepted
    ``direction: source`` on ``/api/destinations`` would be a way to create a
    connection nothing can write to from the screen for writing.

    ``secret_ref`` is a reference. ``password`` is the one field a credential
    *value* may occupy, and it is write-only — see :class:`ConnectionPayload`.
    """

    name: str
    type: str = "snowflake"
    description: str | None = None
    config: dict[str, str] = Field(default_factory=dict)
    secret_ref: str | None = None
    #: Write-only. Sealed and held; never returned. See ConnectionPayload.
    password: str | None = None
    notes: str | None = None


class ConnectionPayload(BaseModel):
    """A connection as the browser posts it, either direction.

    ``config`` carries connection *metadata* only — account, user, warehouse,
    database, schema, role. ``secret_ref`` is a reference, resolved once, at
    the transport, behind the redactor.

    ``password`` is the one field on any payload a credential *value* may
    occupy (Proposal 0018 §3.4), and it is write-only: sealed with the
    workspace's key before the row is written, held in a row of its own that
    goes with the connection, and never returned by any route. Leave it out to
    name a reference in ``secret_ref`` instead, which is still the path for
    anybody with a vault, and the one an export carries.
    """

    name: str
    direction: str = "source"
    type: str = "snowflake"
    description: str | None = None
    config: dict[str, str] = Field(default_factory=dict)
    secret_ref: str | None = None
    #: Write-only. Sealed and held; never returned.
    password: str | None = None
    #: Which of an API's operations an ``api`` connection is for, by endpoint
    #: id. Empty means every operation. Ignored for anything but the api kind.
    endpoints: list[str] = Field(default_factory=list)
    notes: str | None = None


class DatasetPayload(BaseModel):
    """A dataset as the browser posts it: a query and a reference."""

    name: str
    connection_id: str
    sql: str = ""
    description: str | None = None
    notes: str | None = None


class PreviewPayload(BaseModel):
    """A preview of SQL that has not been saved yet.

    The flow is write → preview → save, so previewing cannot require a dataset
    to exist. It still names a connection rather than carrying one.
    """

    connection_id: str
    sql: str


class LoginPayload(BaseModel):
    """The one payload in this module that carries a credential value.

    Stated rather than hidden. Everywhere else the rule holds absolutely: a
    credential is named by reference and never typed into Forge API. This is
    Forge API's own door, and proving you know the password is the mechanism
    — there is no reference form of "I am this person".

    What that costs is bounded by shape and by route: the value goes straight
    into :func:`lab.access.session.authenticate`, is compared in constant time
    against whatever the account's ``password_ref`` resolves to, and is dropped.
    It is never stored, never logged, never returned, and never put in a session
    — what the process keeps is a random token unrelated to it.
    """

    model_config = ConfigDict(extra="forbid")

    user: str
    password: str


class AcceptInvitationPayload(BaseModel):
    """What somebody arriving on an invitation link has to supply."""

    password: str
    confirmation: str
    name: str | None = None


class SignUpPayload(BaseModel):
    """Creating an account: an address, a password, and the same password again.

    The second payload in this module that carries a credential value, and for
    the same unavoidable reason as :class:`LoginPayload` — a password somebody
    is inventing cannot be a reference to anywhere, because it does not exist
    anywhere yet. It is hashed on arrival and the plaintext is dropped.

    ``confirmation`` is checked server-side as well as in the browser: a typo
    that only the browser catches is a typo that a script does not.
    """

    model_config = ConfigDict(extra="forbid")

    email: str
    password: str
    confirmation: str
    name: str | None = None
    #: Where the confirmation link should point. The browser knows which address
    #: Forge API was actually reached on.
    origin: str | None = None


class ResendPayload(BaseModel):
    """Which address wants a fresh activation link, and where it should point."""

    model_config = ConfigDict(extra="forbid")

    email: str
    origin: str | None = None


class RolePayload(BaseModel):
    """Which role the signed-in account works as."""

    model_config = ConfigDict(extra="forbid")

    role: str


class ForgotPayload(BaseModel):
    """Who is locked out, and where the link should point.

    ``origin`` comes from the browser because it knows which address this
    Forge API was actually reached on; a link to ``127.0.0.1`` is useless in an
    inbox read on another machine.
    """

    model_config = ConfigDict(extra="forbid")

    user: str
    origin: str | None = None


class UserPayload(BaseModel):
    """An account as the browser posts it. A reference, never a password.

    ``password_ref`` names where the password lives, exactly as an API's
    ``secret_ref`` does. ``extra="forbid"`` so a request carrying ``password``
    is refused rather than silently accepted minus the field it thought it sent.
    """

    model_config = ConfigDict(extra="forbid")

    name: str
    role: str = "user"
    password_ref: str
    #: Matched against what Google returns, and where a sign-in link is sent.
    email: str | None = None
    description: str | None = None
    notes: str | None = None


class ReviewPayload(BaseModel):
    """An admin's judgement on a submitted API, and why.

    ``base_url`` is for approving a catalog entry whose document declares no
    server: where requests go, typed by the owner. Ignored for a corpus API,
    which already has one.
    """

    note: str | None = None
    base_url: str | None = None


class ProjectStatusPayload(BaseModel):
    """``active`` or ``paused``. A lock, checked where sending happens."""

    status: str


class ApiConfigPayload(BaseModel):
    """An API's own settings, as the edit form posts them.

    Only what a person may change about an API: what it is, where it lives, what
    it may contact, what it costs and how it authenticates. Its endpoints are a
    different screen, and everything an importer wrote — sources, collections,
    coverage — is deliberately absent so that editing a URL cannot rewrite the
    provenance of a document somebody fetched.

    ``auth.secret_ref`` is a reference, as everywhere else. There is no field
    here a credential value could occupy.
    """

    name: str | None = None
    provider: str | None = None
    base_url: str | None = None
    documentation_url: str | None = None
    allowed_hosts: list[str] | None = None
    tier: str | None = None
    notes: str | None = None
    auth: dict[str, Any] = Field(default_factory=dict)
    budget: dict[str, Any] = Field(default_factory=dict)


class DeclaredSecretPayload(BaseModel):
    """A credential reference a person wants written down.

    The only write on the secrets screen, and the shape is the whole safety
    argument: ``ref`` is a reference, everything else is a label, and there is no
    field a value could occupy.

    ``extra="forbid"`` rather than FastAPI's default, which is the one place in
    this module it is worth departing from the house style. Ignoring an unknown
    field is the right default for an evolving API and the wrong one here: a
    client posting ``{"value": "…"}`` would get a 200 and a stored declaration,
    and whoever wrote it would believe Forge API now holds their credential.
    Refusing says plainly that it does not.
    """

    model_config = ConfigDict(extra="forbid")

    name: str
    ref: str
    description: str | None = None
    tags: list[str] = Field(default_factory=list)
    notes: str | None = None


class ProjectDestinationPayload(BaseModel):
    """Associating a workspace destination with a project. A reference only."""

    destination_id: str


class ProjectSourcePayload(BaseModel):
    """Which connection a project reads from (Proposal 0018 §3.3). ``None`` clears it."""

    connection_id: str | None = None


class RunPlanPayload(BaseModel):
    """How a load should treat what is already in the table.

    ``append`` adds; ``replace`` truncates first, so re-running leaves the table
    holding exactly what this load put there. Nothing else is offered: an
    incremental mode would need a record identity Forge API has measured it
    cannot yet establish.
    """

    mode: str = "append"


class PlanPayload(BaseModel):
    """A sync as the browser posts it: two references and a decision.

    No destination configuration and no source configuration. Both sides are ids
    pointing at things the project already has.
    """

    name: str
    saved_request_id: str
    destination_id: str | None = None
    #: `dataset_path` until the word meant two things. The old key is still
    #: accepted so a script written against it keeps working; the response and
    #: the interface say `record_path`.
    record_path: str | None = Field(
        default=None, validation_alias=AliasChoices("record_path", "dataset_path")
    )
    destination_table: str | None = None
    description: str | None = None
    notes: str | None = None


class BindingPayload(BaseModel):
    """This parameter, from that field of an earlier step's output."""

    into: str
    from_step: str
    path: str
    note: str | None = None


class StepPayload(BaseModel):
    """One step as the browser posts it: what it runs, by key, and nothing about it."""

    id: str
    kind: str
    runs: str
    for_each: str | None = None
    bindings: list[BindingPayload] = Field(default_factory=list)
    note: str | None = None


class IngestionPlanPayload(BaseModel):
    """An ingestion plan as the browser posts it: ordered steps, by reference.

    Every step names a saved request, a dataset or a connection the project
    already has. No configuration of any of them travels here, for the reason
    none travels in a sync: the thing named owns it.
    """

    name: str
    description: str | None = None
    steps: list[StepPayload] = Field(default_factory=list)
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


def _require_a_database_driver() -> None:
    """Refuse to build an application that cannot answer a request.

    Everything else in ``lab`` imports SQLAlchemy inside the function that needs
    it, so the pipeline runs on an install that has no database at all. The
    workbench is the one place that cannot: every route reaches the database, so
    "optional" is not true here and pretending otherwise produced the least
    useful failure available — ``create_app`` succeeded, uvicorn bound the port,
    the startup log looked clean, and then every request raised
    ``ModuleNotFoundError``. Somebody reads that as the application being broken
    rather than as an install being incomplete.

    Checked when an application is built — which, because this module builds one
    at import for ``uvicorn lab.workbench.app:app``, is also at import. That is
    not a compromise: there is no way to use this module without an application,
    so refusing early and by name beats a ``ModuleNotFoundError`` raised from
    whichever route the reader happened to open first.
    """
    try:
        import sqlalchemy  # noqa: F401, PLC0415
    except ImportError as exc:  # pragma: no cover - depends on install
        raise RuntimeError(
            "the workbench needs SQLAlchemy and it is not installed. A plain "
            "`uv sync` carries it (see the `app` dependency group); a narrower "
            "install needs `uv sync --extra db`."
        ) from exc


def _payment_json(row: Any) -> dict[str, Any]:
    return {
        "id": row.id,
        "organisation_slug": row.organisation_slug,
        "owner_email": row.owner_email,
        "plan_key": row.plan_key,
        "amount_cents": row.amount_cents,
        "currency": row.currency,
        "seat_limit": row.seat_limit,
        "status": row.status,
        "provider": row.provider,
        "created_at": row.created_at.isoformat() if row.created_at else None,
        "paid_at": row.paid_at.isoformat() if row.paid_at else None,
        "organisation_id": row.organisation_id,
    }


def create_app(root: Path | None = None) -> FastAPI:
    """Build the Forge API application over one repository root."""
    _require_a_database_driver()
    workbench = Workbench(root=Path(root).resolve() if root else Path.cwd())

    # The schema, settled before anything reads it. An empty database is
    # migrated to head; a laptop file that is behind is brought forward in
    # place; a deployment that is behind is refused here, by name, rather than
    # on whichever route first touches the missing column. Deliberately outside
    # `secret_for`'s fallback: that one turns any database error into a
    # per-process secret, and a refused schema must not become one.
    from lab.db.engine import database_url, engine_for  # noqa: PLC0415
    from lab.db.migrate import settle  # noqa: PLC0415

    settling = engine_for(workbench.root)
    try:
        schema = settle(settling, database_url(workbench.root))
    finally:
        settling.dispose()

    app = FastAPI(
        title="Forge API",
        version=__version__,
        docs_url="/api/docs",
        openapi_url="/api/openapi.json",
    )
    app.state.workbench = workbench
    app.state.schema = schema
    #: Pending Google sign-ins and outstanding sign-in links. On this application
    #: rather than in a module global, so two instances in one process -- which
    #: is what the test suite is -- cannot see each other's; and in memory,
    #: because both are credentials with a short life that should not survive
    #: the process that issued them.
    app.state.oauth_states = StateStore()
    app.state.links = LinkStore()
    #: The JWT signing secret for this install, and where sign-outs are written.
    #: A token is valid until it expires — the trade a stateless session makes —
    #: so signing out has to be recorded somewhere every process that verifies
    #: tokens can read. That is the cache seam: Redis where one is configured,
    #: so a sign-out survives a restart and is seen by the other process behind
    #: the load balancer; memory where not, which loses the list with the
    #: process and is only honest for one process on one laptop.
    app.state.jwt_secret = tokens.secret_for(workbench.root)
    app.state.cache = cache_for()

    @app.exception_handler(WorkbenchError)
    async def _workbench_error(request: Request, exc: WorkbenchError) -> JSONResponse:
        # A refusal is a result the engineer needs to read, not a stack trace.
        # Stashed on the request so the telemetry middleware can record the
        # sentence the person actually saw — our own error text is the thing
        # most likely to be sending somebody in circles, and we cannot fix what
        # we do not measure.
        request.state.error_message = str(exc)
        return JSONResponse(status_code=400, content={"error": str(exc)})

    # -- telemetry ----------------------------------------------------------
    #
    # Off unless LAB_DATABASE_URL names a database. Not "off unless SQLite is
    # missing": the default SQLite path exists for the mirror a person asks for
    # explicitly, and recording every keystroke into a file nobody asked for
    # would be a surprise. See `lab/db/telemetry.py` for what is kept.

    app.state.telemetry_engine = None
    app.state.telemetry_workspace = None
    app.state.mirror_pending = False
    # The mirror follows the database's existence rather than a flag: if
    # `LAB_DATABASE_URL` names one, or a `workbench.db` is already sitting
    # beside the workspace because somebody ran `bench db init` or signed up,
    # then this install has a database and everything written here belongs in
    # it. An installation that has never seen one behaves exactly as it did before
    # any of this existed.
    if os.environ.get("LAB_DATABASE_URL") or (workbench.root / "workbench.db").exists():
        try:
            from lab.db.engine import engine_for

            app.state.telemetry_engine = engine_for(workbench.root)
        except Exception:  # pragma: no cover - a mirror must never block the tool
            app.state.telemetry_engine = None

    def _mirror_soon() -> None:
        """Push the workspace into the database, off the request's thread.

        Every write here lands in the files first — they are the record — and
        this is what stops the database being a snapshot of last Tuesday. The
        sync is idempotent, so a burst of edits collapses into one pass: the
        flag says "something changed", and the thread that is already running
        will pick it up.

        Off-thread and swallowed, because a mirror that can slow down or break a
        create flow is worse than a mirror that is a second behind.
        """
        if app.state.telemetry_engine is None or app.state.mirror_pending:
            return
        app.state.mirror_pending = True

        def run() -> None:
            try:
                from lab.db.sync import sync_workspace

                sync_workspace(workbench.root, app.state.telemetry_engine)
            except Exception:  # pragma: no cover - never blocks the instrument
                pass
            finally:
                app.state.mirror_pending = False

        threading.Thread(target=run, daemon=True, name="lab-db-mirror").start()

    #: Bodies we do not read. An uploaded specification is megabytes of somebody
    #: else's document, and the auth routes are the one place a password exists.
    NO_BODY = ("/api/auth/", "/api/apis/analyze/upload")
    MAX_BODY = 64 * 1024

    def _caller_capabilities(request: Request) -> frozenset[Any]:
        """Everything the caller may do here, from every source there is.

        With no account anywhere, this returns everything. That is not a
        loophole left ajar: it is the same person who could edit the YAML by
        hand, so refusing them in the browser protects nothing and would only
        mean shipping a default password. The checks begin the moment the first
        account exists.
        """
        from lab.access.permissions import capabilities_in  # noqa: PLC0415

        if not authentication_required():
            return capabilities_in(unauthenticated_operator=True)

        user = signed_in(request)
        if user is None:
            return frozenset()
        return capabilities_in(
            role=getattr(user, "role", None),
            staff_grant=_staff_grant_for(user, request),
        )

    def _platform_capabilities(request: Request) -> frozenset[Any]:
        """What the caller may do to the platform, the local-operator door included."""
        if not authentication_required():
            return platform_capabilities_for(None, unauthenticated_operator=True)
        user = signed_in(request)
        return platform_capabilities_for(getattr(user, "platform_role", None) if user else None)

    def _staff_grant_for(user: Any, request: Request) -> Any:
        """A live grant letting this platform employee read this workspace.

        Returns None for everybody who is not staff, which is everybody, so the
        cost of the exception is one attribute check on the common path. Nothing
        here bypasses row-level security — a grant decides which workspace a
        session may be scoped to, and the policy still runs on every row.
        """
        if getattr(user, "platform_role", None) is None:
            return None
        engine = app.state.telemetry_engine
        workspace_id = _telemetry_workspace(app, workbench.root)
        if engine is None or workspace_id is None:
            return None
        try:
            from sqlalchemy import select  # noqa: PLC0415

            from lab.db.engine import session_scope  # noqa: PLC0415
            from lab.db.models import StaffGrant  # noqa: PLC0415

            with session_scope(engine) as session:
                return session.execute(
                    select(StaffGrant)
                    .filter_by(user_id=int(getattr(user, "db_id", 0) or 0),
                               workspace_id=workspace_id)
                    .order_by(StaffGrant.expires_at.desc())
                ).scalars().first()
        except Exception:  # pragma: no cover - a lookup failure grants nothing
            return None

    @app.middleware("http")
    async def _authorisation(request: Request, call_next):
        """One check, before the route, from the table in `authorisation.py`.

        Registered before the telemetry middleware so telemetry wraps it and a
        refusal is recorded like any other event. "Which of our own sentences
        sends people in circles" is exactly the question `input_event.error`
        exists for, and a 403 nobody logged cannot answer it.
        """
        from lab.access.permissions import (  # noqa: PLC0415
            Capability,
            PlatformCapability,
        )
        from lab.workbench.authorisation import capability_for  # noqa: PLC0415

        needed = capability_for(request.method, request.url.path)
        if needed is None:
            return await call_next(request)

        if isinstance(needed, PlatformCapability):
            # Deliberately not `_caller_capabilities`. The "one local operator"
            # door is about this workspace, not about the estate of them: an
            # installation with no accounts is somebody on their own laptop, and
            # there is no estate for them to administer. A platform route is
            # answered by a platform role or by nobody — with one exception,
            # and `platform_capabilities_for` names it: the Store on that laptop
            # is the local operator's to curate.
            if needed in _platform_capabilities(request):
                return await call_next(request)
            if signed_in(request) is None:
                return JSONResponse({"detail": "sign in first"}, status_code=401)
            if needed is PlatformCapability.CURATE_STORE:
                return JSONResponse(
                    {"detail": (
                        "deciding what the Store offers is the application owner's act. "
                        "The Store is offered to every organisation on this installation, "
                        "so a workspace admin cannot credential an API into it; "
                        "`bench db platform-admin <email>` names the owner."
                    )},
                    status_code=403,
                )
            return JSONResponse(
                {"detail": "this is the platform console, and you work for a customer."},
                status_code=403,
            )

        held = _caller_capabilities(request)
        if needed in held:
            return await call_next(request)

        if not held and authentication_required():
            return JSONResponse({"detail": "sign in first"}, status_code=401)

        # Named by capability rather than by role, because the role is our word
        # for it and the capability is the thing they were trying to do.
        detail = {
            Capability.EXECUTE: (
                "sending this request is an operator action. It spends the "
                "request budget and reaches a third party's production system."
            ),
            Capability.MANAGE_SECRETS: (
                "declaring a credential reference is an admin action."
            ),
            Capability.MANAGE_CONNECTIONS: (
                "connecting a warehouse or a destination is an admin action."
            ),
            Capability.MANAGE_MEMBERS: "managing members is an admin action.",
            Capability.MANAGE_ORGANISATION: (
                "this is an owner action: it changes who has access to the "
                "organisation itself, not what is inside it."
            ),
        }.get(needed, f"this action requires {needed}.")
        return JSONResponse({"detail": detail}, status_code=403)

    @app.middleware("http")
    async def _telemetry(request: Request, call_next):
        engine = app.state.telemetry_engine
        writing = request.method in {"POST", "PUT", "DELETE"}
        path = request.url.path
        if engine is None or not writing or not path.startswith("/api/"):
            return await call_next(request)

        fields: dict[str, Any] = {}
        if not path.startswith(NO_BODY):
            length = int(request.headers.get("content-length") or 0)
            if "json" in request.headers.get("content-type", "") and length <= MAX_BODY:
                raw = await request.body()

                # Starlette's streaming body is consumed once. Re-injecting it
                # is what lets the route read the same request afterwards.
                async def receive():
                    return {"type": "http.request", "body": raw, "more_body": False}

                request._receive = receive
                try:
                    parsed = json.loads(raw or b"{}")
                    if isinstance(parsed, dict):
                        fields = parsed
                except ValueError:
                    fields = {}

        started = time.monotonic()
        response = await call_next(request)
        elapsed = int((time.monotonic() - started) * 1000)

        user = signed_in(request)
        segments = [s for s in path.removeprefix("/api/").split("/") if s]
        record_event(
            engine,
            workspace_id=_telemetry_workspace(app, workbench.root),
            # `key` for a database account, `id` for a declared one — the same
            # rule the session follows.
            user_key=(getattr(user, "key", None) or user.id) if user else None,
            surface=".".join(segments[:2])[:48] or "api",
            action={"POST": "submitted", "PUT": "updated", "DELETE": "deleted"}[
                request.method
            ],
            object_type=segments[0] if segments else None,
            object_key=segments[1] if len(segments) > 1 else None,
            outcome="ok" if response.status_code < 400 else "error",
            error=getattr(request.state, "error_message", None),
            duration_ms=elapsed,
            fields=fields,
        )
        # A write that succeeded changed the workspace, so the mirror is stale
        # until it catches up. Nothing waits for it.
        if response.status_code < 400:
            _mirror_soon()
        return response

    # -- who is asking ------------------------------------------------------
    #
    # Authentication is on exactly when an account exists. With none declared
    # Forge API is what it has always been: one local operator on their own
    # machine, every route open. That is not a loophole left ajar -- it is the
    # honest description of the tool, and requiring a login before anybody has an
    # account would only mean shipping a default password.

    #: Reachable with no session, and each one for a reason. ``/api/health``
    #: answers "is anything listening"; everything under ``/api/auth/`` is how
    #: you *get* a session — a sign-in route behind the sign-in requirement is a
    #: locked door with the key inside; and the page itself must load in order to
    #: render the login form.
    OPEN_PATHS = frozenset({"/api/health"})
    OPEN_PREFIX = "/api/auth/"

    def signed_in(request: Request):
        """The account for this request's token, or ``None``.

        The cookie is a signed JWT: the subject is verified cryptographically
        before anything else happens, and *then* the account is read. The token
        says who claims to be asking; the account store says what they may do —
        a role baked into a cookie an hour ago is not authority.

        Two stores, one token. An account somebody signed up for lives in the
        database with the key ``db:<id>``; an account declared as a file keeps
        the id it has always had. Neither has to know the other exists.
        """
        try:
            claims = tokens.verify(
                request.cookies.get(SESSION_COOKIE),
                secret=app.state.jwt_secret,
                is_revoked=app.state.cache.is_revoked,
            )
        except tokens.TokenInvalid:
            return None

        subject = str(claims.get("sub") or "")
        if subject.startswith("db:"):
            return accounts.load(workbench.root, subject)
        try:
            return access_mod.load_user(workbench.root, subject)
        except AccessError:
            return None

    def authentication_required() -> bool:
        """Whether anybody has to sign in. True as soon as one account exists.

        Either store counts. The question is "is there somebody whose
        installation this is", and an account in the database answers it exactly as a
        declared file does.
        """
        if access_mod.load_users(workbench.root).enabled:
            return True
        return bool(accounts.accounts(workbench.root))

    def require_admin(request: Request):
        """The caller, if they may manage who signs in.

        With authentication off there is one local operator and they are it --
        the same person who could edit ``users/*.yaml`` by hand. With accounts
        declared, the role is what decides. Credentialing an API into the Store
        used to go through here too; it is a platform act now, and the route
        table (`lab.workbench.authorisation`) is what gates it.
        """
        if not authentication_required():
            return None
        user = signed_in(request)
        if user is None:
            raise HTTPException(401, "sign in first")
        if not user.is_admin:
            raise HTTPException(403, "managing who may sign in is an admin action.")
        return user

    @app.middleware("http")
    async def _workspace(request: Request, call_next):
        """Bind this request to the signed-in person's workspace.

        The last thing between one installation and two tenants (Proposal 0013
        §7, question 1). Everything a customer owns has been rows since step 4
        and the row-level policies have been enforced since Proposal 0007, but
        the workspace was still derived from the directory name -- so two
        accounts on one deployment shared one, and the isolation had nothing to
        isolate.

        Set here rather than passed, because the service reads it from seventy
        places and an argument is seventy chances to forget. Reset in a
        ``finally`` on the token this returns: middleware runs in a task whose
        context outlives the request under some servers, and a workspace left
        set is the next request reading the wrong rows.

        With nobody signed in nothing is set, and the service falls back to the
        workspace for this directory -- the laptop, unchanged.
        """
        token = None
        user = signed_in(request) if request.url.path.startswith("/api/") else None
        if user is not None:
            try:
                token = current_workspace.set(
                    workspace_for_user(
                        app.state.workbench._store_engine(),  # noqa: SLF001
                        app.state.workbench.root,
                        user,
                    )
                )
            except Exception:  # pragma: no cover - never blocks a request
                # An installation with no database, or one that cannot be
                # reached, behaves exactly as it did before this existed.
                token = None
        try:
            return await call_next(request)
        finally:
            if token is not None:
                current_workspace.reset(token)

    @app.middleware("http")
    async def _authentication(request: Request, call_next):
        path = request.url.path
        # `signed_in` and not `sessions.user_for`: the second resolves declared
        # accounts only, so a session belonging to an account somebody signed up
        # for looked unknown here — and `user_for` *drops* a session it cannot
        # resolve, so every request after a sign-up quietly logged the person
        # back out. One resolver, used everywhere, is the fix and the rule.
        if (
            path.startswith("/api/")
            and path not in OPEN_PATHS
            and not path.startswith(OPEN_PREFIX)
            and authentication_required()
            and signed_in(request) is None
        ):
            return JSONResponse(
                status_code=401,
                content={"error": "Forge API has accounts here; sign in to use it."},
            )
        return await call_next(request)

    @app.get("/api/auth/me")
    def whoami(request: Request) -> dict[str, Any]:
        """Whether authentication is on, and who this browser is signed in as."""
        user = signed_in(request)
        return {
            "required": authentication_required(),
            "user": user.to_json() if user else None,
            # With no accounts there is one local operator with every privilege.
            # Said explicitly so the interface does not have to infer it.
            "is_admin": user.is_admin if user else True,
            # What this person may actually do, resolved once by the same
            # function the middleware uses. The interface asks rather than
            # deriving it from a role name: a button that is drawn and then
            # refused is a worse answer than a button that says why it is off,
            # and two implementations of "may they" would drift on the first
            # role anybody adds.
            "capabilities": sorted(_caller_capabilities(request)),
            "platform_role": getattr(user, "platform_role", None) if user else None,
            # Resolved by the same function the middleware refuses with, so the
            # Review tab and the routes behind it cannot disagree about who the
            # application's owner is.
            "platform_capabilities": sorted(_platform_capabilities(request)),
            # Which doors this build can offer. All of them are configuration of
            # the machine, not of the workspace, so the interface asks rather
            # than showing a button that cannot work.
            "google": google.configured(),
            "microsoft": microsoft.configured(),
            "email": mail.configured(),
            # Signing up needs somewhere to put the account.
            "signup": accounts.available(workbench.root),
        }

    @app.post("/api/auth/login")
    def login(payload: LoginPayload, response: Response) -> dict[str, Any]:
        """Sign in. The password is compared and dropped; see LoginPayload.

        Two stores, tried in the order that matches how somebody got here: an
        address goes to the database, where accounts people signed up for live;
        anything else is a declared account, whose password is a reference to a
        vault or a shell. An installation with only one of the two behaves exactly
        as it did before the other existed.
        """
        user = None
        first_error: Exception | None = None

        # The database first, whatever was typed: it takes an address *or* a
        # short name, so "thiago" and "thiago@example.com" both reach the same
        # account. A declared account is tried afterwards, which is what keeps a
        # installation without the database extra working exactly as it did.
        if accounts.available(workbench.root):
            try:
                user = accounts.sign_in(
                    workbench.root, payload.user, payload.password
                )
            except AccessError as exc:
                first_error = exc

        if user is None:
            try:
                user = authenticate(workbench.root, payload.user, payload.password)
            except (AuthenticationFailed, AccessError) as exc:
                raise HTTPException(401, str(first_error or exc)) from exc
        _sign_in(response, user)
        return {"user": user.to_json()}

    @app.post("/api/auth/logout")
    def logout(request: Request, response: Response) -> dict[str, Any]:
        """Sign out: revoke this token, and drop the cookie carrying it.

        Both, because either alone is half a sign-out. Dropping the cookie
        leaves a token that still verifies if it was copied; revoking without
        dropping leaves the browser sending something dead on every request.
        """
        try:
            claims = tokens.verify(
                request.cookies.get(SESSION_COOKIE), secret=app.state.jwt_secret
            )
            app.state.cache.revoke(claims["jti"])
        except tokens.TokenInvalid:
            pass
        response.delete_cookie(SESSION_COOKIE, path="/")
        return {"signed_out": True}

    @app.post("/api/auth/role")
    def switch_role(request: Request, payload: RolePayload) -> dict[str, Any]:
        """Change the signed-in account's own role.

        A deliberate affordance for building the product, and it is worth being
        honest about what it is: in a finished system a person does not promote
        themselves, an admin does it for them. Today there is one operator
        validating both halves of an interface that does not exist yet, and
        making them edit a YAML file to see the other half would cost more than
        the rule protects.

        It is narrow on purpose — you may change *your own* role and nothing
        else — and the route is the seam to close when the product has real
        organisations in it.
        """
        user = signed_in(request)
        if user is None:
            raise HTTPException(
                400,
                "there is no account to change. Forge API has none declared here, "
                "so the interface previews a role locally instead.",
            )
        # `user` is what this role was called before the vocabulary existed and
        # what an older interface still sends; it means operator. Anything else
        # outside the vocabulary is refused here, because a role the model does
        # not know is a row the account store cannot load -- which signed one
        # person out of their own account until the row was repaired by hand.
        role = USER if payload.role == "user" else payload.role
        if role not in ROLES:
            raise HTTPException(
                400, f"unknown role {payload.role!r}; known: {sorted(ROLES)}"
            )
        if getattr(user, "key", "").startswith("db:"):
            return accounts.set_role(workbench.root, user.key, role).to_json()
        return workbench.update_user(user.id, {**user.model_dump(), "role": role})

    # -- the other two doors ------------------------------------------------
    #
    # Google, and a one-time link by email. Both end in the same place: a
    # session for an account somebody already declared. Neither creates an
    # account, and neither teaches this process a password.

    def _sign_in(response: Response, user) -> None:
        """Issue the signed token this browser will carry.

        `key` for a database account, `id` for a declared one — the subject is
        whichever it is, so neither account store learns that the other exists.
        """
        response.set_cookie(
            SESSION_COOKIE,
            tokens.issue(
                getattr(user, "key", None) or user.id,
                secret=app.state.jwt_secret,
                role=getattr(user, "role", "user"),
                email=getattr(user, "email", None),
            ),
            httponly=True, samesite="lax", secure=False, path="/",
        )

    def _redirect_uri(request: Request, provider: str) -> str:
        """Where the provider sends the browser back. Derived, never configured.

        Built from the request's own base URL so that an installation started on a
        different port still works, and so there is no setting whose only use
        would be pointing the callback somewhere else.
        """
        return f"{str(request.base_url).rstrip('/')}/api/auth/{provider}/callback"

    #: The providers this build can offer, by the id the routes use.
    PROVIDERS = {"google": google, "microsoft": microsoft}

    @app.post("/api/auth/signup")
    def sign_up(payload: SignUpPayload) -> dict[str, Any]:
        """Create an account, and email the link that confirms the address.

        The account exists immediately and cannot sign in until the link is
        followed: an unverified address is a claim, not an identity. If email is
        not configured on this machine the refusal says so rather than leaving
        somebody waiting for a message that was never sent.
        """
        if not accounts.available(workbench.root):
            raise HTTPException(
                400,
                "signing up needs the database extra: uv sync, then "
                "restart. Accounts live in the database.",
            )
        try:
            account, token = accounts.sign_up(
                workbench.root, payload.email, payload.password, payload.confirmation,
                name=payload.name,
            )
        except accounts.SignUpRefused as exc:
            raise HTTPException(400, str(exc)) from exc
        return _deliver_activation(account, token, payload.origin)

    def _deliver_activation(account, token: str, origin: str | None) -> dict[str, Any]:
        """Email the activation link, or hand it back when this machine cannot.

        The account is real either way. Saying "check your email" when no email
        was sent is the worst possible answer, so on a machine with no SMTP the
        link comes back in the response — on a local install, this *is* the
        activation step — and the database records which of the two happened.
        """
        base = (origin or "http://127.0.0.1:8765").rstrip("/")
        link = f"{base}/api/auth/confirm?token={token}"
        try:
            mail.send_confirmation(account.email, account.name, link)
        except mail.MailUnavailable as exc:
            return {
                "email": account.email, "sent": False,
                "detail": (
                    f"the account exists, but no email could be sent ({exc}). Activate "
                    f"it with this link: {link}"
                ),
                "confirm_url": link,
            }
        accounts.mark_confirmation_sent(workbench.root, token)
        return {
            "email": account.email, "sent": True,
            "detail": (
                f"an activation link is on its way to {account.email}. Follow it to "
                f"confirm the address, then sign in."
            ),
            "confirm_url": None,
        }

    @app.post("/api/auth/resend")
    def resend_activation(payload: ResendPayload) -> dict[str, Any]:
        """A fresh activation link for an address that has not confirmed yet.

        The first link expired or never arrived, and signing up again is
        refused because the address already has an account. Every earlier link
        stops working when this one is issued.
        """
        if not accounts.available(workbench.root):
            raise HTTPException(400, "accounts live in the database, and this install has none")
        try:
            account, token = accounts.resend_confirmation(workbench.root, payload.email)
        except accounts.SignUpRefused as exc:
            raise HTTPException(400, str(exc)) from exc
        return _deliver_activation(account, token, payload.origin)

    @app.get("/api/auth/confirm")
    def confirm_email(token: str | None = None):
        """Spend a confirmation link and land on the portal, ready to sign in."""
        try:
            account = accounts.confirm(workbench.root, token or "")
        except AccessError as exc:
            return RedirectResponse(
                "/#/signin?error=" + quote(str(exc)), status_code=303
            )
        return RedirectResponse(
            "/#/signin?confirmed=" + quote(account.email), status_code=303
        )

    @app.get("/api/auth/{provider}/start")
    def provider_start(provider: str, request: Request):
        """Send the browser to Google or Outlook. Nothing secret is in the URL."""
        module = PROVIDERS.get(provider)
        if module is None:
            raise HTTPException(404, f"unknown sign-in provider {provider!r}")
        redirect_uri = _redirect_uri(request, provider)
        try:
            url = module.authorization_url(
                app.state.oauth_states.issue(redirect_uri, provider), redirect_uri
            )
        except OAuthUnavailable as exc:
            raise HTTPException(400, str(exc)) from exc
        return RedirectResponse(url, status_code=307)

    @app.get("/api/auth/{provider}/callback")
    def provider_callback(
        provider: str, request: Request, code: str | None = None,
        state: str | None = None, error: str | None = None,
    ):
        """Come back from the provider, and sign in — creating the account if new.

        Every failure lands on the portal with a message rather than a bare JSON
        error: the browser is *here*, mid sign-in, and a raw payload is a dead
        end for the one person who most needs a next step.
        """
        def refuse(message: str):
            return RedirectResponse(f"/#/signin?error={quote(message)}", status_code=303)

        module = PROVIDERS.get(provider)
        if module is None:
            return refuse(f"unknown sign-in provider {provider!r}")
        label = module.MICROSOFT.label if provider == "microsoft" else "Google"

        if error:
            return refuse(f"{label} returned {error!r}. Nobody was signed in.")
        found = app.state.oauth_states.take_full(state)
        if found is None or found[1] != provider:
            return refuse("that sign-in has expired or was already used. Start again.")
        redirect_uri = found[0]
        if not code:
            return refuse(f"{label} sent no authorization code.")

        try:
            identity = module.exchange(code, redirect_uri)
        except OAuthUnavailable as exc:
            return refuse(str(exc))
        if not identity.verified:
            return refuse(
                f"{label} has not verified {identity.email}, so it cannot be used "
                f"to sign in."
            )

        # Linking happens here, and only here: `sign_in_with_provider` attaches
        # the address to the account that already has it. There is no separate
        # "link your Google account" step, because there is nothing for a person
        # to decide — somebody who signs up with their work address and then
        # arrives through that same work account is one person, and asking them
        # to confirm it is asking them to do the join by hand.

        # The database is the account store. Falling back to the declared files
        # keeps an installation without the database extra working exactly as it did.
        if accounts.available(workbench.root):
            account = accounts.sign_in_with_provider(
                workbench.root, identity.email, provider=provider, name=identity.name
            )
            response = RedirectResponse("/#/home", status_code=303)
            _sign_in(response, account)
            return response

        try:
            user = access_mod.user_by_email(workbench.root, identity.email)
        except AccessError as exc:
            return refuse(str(exc))
        response = RedirectResponse("/#/home", status_code=303)
        _sign_in(response, user)
        return response

    @app.post("/api/auth/forgot")
    def forgot_password(payload: ForgotPayload) -> dict[str, Any]:
        """Email a one-time sign-in link. There is no password to reset.

        Said plainly rather than dressed up as a reset: Forge API stores no
        password, so there is nothing here to overwrite. The link signs the
        person in; changing the password happens where the password lives.
        """
        try:
            user = (
                access_mod.user_by_email(workbench.root, payload.user)
                if "@" in payload.user
                else access_mod.load_user(workbench.root, payload.user)
            )
        except AccessError as exc:
            raise HTTPException(404, str(exc)) from exc

        token = app.state.links.issue(user.id)
        link = str(request_base(payload)) + f"/api/auth/link?token={token}"
        try:
            address = mail.send_sign_in_link(user, link)
        except mail.MailUnavailable as exc:
            raise HTTPException(400, str(exc)) from exc
        return {
            "sent_to": address,
            "detail": (
                f"a one-time sign-in link is on its way to {address}. It works once "
                f"and expires shortly. There is no password to reset — the value "
                f"lives at {user.password_ref}."
            ),
        }

    def request_base(payload: ForgotPayload) -> str:
        """The origin the link should point at.

        Taken from the payload rather than from the request because the browser
        knows which address a person actually reached Forge API on, and a
        link to ``127.0.0.1`` is useless in an inbox on another machine.
        """
        return (payload.origin or "http://127.0.0.1:8765").rstrip("/")

    @app.get("/api/auth/link")
    def sign_in_link(token: str | None = None):
        """Spend a one-time link. Signs in, once, and never twice."""
        user_id = app.state.links.take(token)
        if user_id is None:
            return RedirectResponse(
                "/#/signin?error=" + quote(
                    "that link has expired or was already used. Ask for another."
                ),
                status_code=303,
            )
        try:
            user = access_mod.load_user(workbench.root, user_id)
        except AccessError as exc:
            return RedirectResponse(
                "/#/signin?error=" + quote(str(exc)), status_code=303
            )
        response = RedirectResponse("/#/home", status_code=303)
        _sign_in(response, user)
        return response

    @app.get("/api/account")
    def my_account(request: Request) -> dict[str, Any]:
        """Your own account: who you are, and which doors open it."""
        user = signed_in(request)
        key = getattr(user, "key", "") if user else ""
        return {
            "user": user.to_json() if user else None,
            "identities": accounts.identities(workbench.root, key) if key else [],
            "providers": [
                {
                    "id": name,
                    "label": "Microsoft" if name == "microsoft" else "Google",
                    "configured": module.configured(),
                    # What to paste into the provider's console. Derived from the
                    # address this request actually arrived on, because that is
                    # what the callback will use — showing it removes the one
                    # setup step people get wrong, and gets it wrong invisibly:
                    # a mismatch here fails at the provider with a message about
                    # a URI nobody can see.
                    "redirect_uri": _redirect_uri(request, name),
                    "client_id_env": module.MICROSOFT.client_id_env
                    if name == "microsoft" else module.GOOGLE.client_id_env,
                }
                for name, module in PROVIDERS.items()
            ],
            # A database account can have a password; a declared one's password
            # lives in a vault and is not ours to change.
            "database_account": key.startswith("db:"),
        }

    # -- accounts -----------------------------------------------------------

    @app.get("/api/users")
    def list_users() -> dict[str, Any]:
        return workbench.access()

    @app.post("/api/users")
    def create_user(request: Request, payload: UserPayload) -> dict[str, Any]:
        """Declare an account. Takes a password reference, never a password.

        Open while no account exists, which is how the first admin is created:
        somebody with write access to this directory could add the file by hand
        anyway, and a bootstrap that required an account to create an account
        would have no first step. From the second account onward it is an admin
        action, like every other change to who may sign in.
        """
        require_admin(request)
        return workbench.create_user(payload.model_dump())

    @app.get("/api/users/seats")
    def seats(request: Request) -> dict[str, Any]:
        """Who holds a seat in this organisation, and the invitations still open."""
        require_admin(request)
        return workbench.seats()

    @app.post("/api/users/invite")
    def invite_member(request: Request, payload: InvitePayload) -> dict[str, Any]:
        """Invite somebody into this workspace, if a seat is left (Proposal 0017 §2).

        Returns the token once. It is not mailed and not stored: the person
        who invited hands it over, as `bench db tenant create` has always
        asked its operator to.
        """
        require_admin(request)
        return workbench.invite_member(
            payload.email, payload.role, user=signed_in(request), days=payload.days
        )

    @app.put("/api/users/{user_id}")
    def update_user(request: Request, user_id: str, payload: UserPayload):
        require_admin(request)
        return workbench.update_user(user_id, payload.model_dump())

    @app.delete("/api/users/{user_id}")
    def delete_user(request: Request, user_id: str) -> dict[str, Any]:
        """Remove an account. Its tokens stop resolving to anybody immediately.

        There is nothing to revoke by hand: ``signed_in`` reads the account
        after verifying the token, so a token whose subject no longer exists
        resolves to nobody on the very next request. That is the property worth
        having — a deleted account cannot be used, whatever is in the cookie.
        """
        require_admin(request)
        return workbench.delete_user(user_id)

    # -- the library and the Store ------------------------------------------

    @app.get("/api/library")
    def library(request: Request) -> dict[str, Any]:
        """My library, the Store, and what is waiting to be reviewed. Unfiltered."""
        return workbench.library(signed_in(request))

    def _search_arguments(request: Request) -> dict[str, Any]:
        """``q``, ``sort`` and the filter fields, from the query string.

        Read off the request rather than declared one parameter at a time, so
        the fields a listing can be filtered by are named in one place —
        ``lab.store.search.FILTER_FIELDS`` — and an unknown one is refused
        there, readably, rather than ignored here.
        """
        params = dict(request.query_params)
        return {
            "query": params.pop("q", None),
            "sort": params.pop("sort", None),
            "filters": params,
        }

    @app.get("/api/library/mine")
    def my_library(request: Request) -> dict[str, Any]:
        """What you hold, searched. `in_use` on each row is which projects use it.

        ``?q=weather region:Europe&in_use=no&sort=name``. The grammar is the
        Store's; My Library adds the one question the Store cannot answer —
        whether an API you hold is actually used by a project yet.
        """
        return workbench.my_library(signed_in(request), **_search_arguments(request))

    @app.get("/api/store")
    def store(request: Request) -> dict[str, Any]:
        """What the Store offers, searched. Each row says whether you hold it."""
        return workbench.store(signed_in(request), **_search_arguments(request))

    @app.get("/api/store/{listing_key}")
    def store_listing(listing_key: str, request: Request) -> dict[str, Any]:
        """One listing: everything the Store knows about it, and who holds it."""
        return workbench.listing_detail(listing_key, signed_in(request))

    @app.post("/api/store/{listing_key}/take")
    def take_listing(listing_key: str, request: Request) -> dict[str, Any]:
        """The button. Puts the listing in your library; copies nothing, sends nothing."""
        return workbench.take_listing(listing_key, signed_in(request))

    @app.post("/api/store/{listing_key}/release")
    def release_listing(listing_key: str, request: Request) -> dict[str, Any]:
        """Take it back out of your library. The Store and everybody else are untouched."""
        return workbench.release_listing(listing_key, signed_in(request))

    # -- invitations --------------------------------------------------------
    #
    # Open, and they have to be: somebody arriving on an invitation link has no
    # account yet, so requiring one would close the only door into a tenant that
    # was just provisioned for them. The token is the credential, and it is
    # matched against a digest — the raw value exists in one inbox and nowhere
    # in this system.

    @app.get("/api/invitations/{token}")
    def read_invitation(token: str) -> dict[str, Any]:
        """What this link is for, so the page can say so before asking anything."""
        offer = invitations.describe(workbench.root, token)
        if offer is None:
            # Deliberately the same answer a spent link gets. Distinguishing
            # "never existed" from "already used" helps somebody guessing more
            # than it helps somebody holding a real link.
            raise HTTPException(404, "this invitation link is not one we issued")
        return offer.to_json()

    @app.post("/api/invitations/{token}/accept")
    def accept_invitation(token: str, payload: AcceptInvitationPayload) -> dict[str, Any]:
        """Arrive as the person the invitation was addressed to.

        The address is the invitation's, never the caller's choice: the token is
        a bearer credential for one seat, and a forwarded link must not become a
        second way into the organisation.
        """
        if not accounts.available(workbench.root):
            raise HTTPException(
                400,
                "accepting an invitation needs the database extra: "
                "uv sync, then restart.",
            )
        try:
            account = invitations.accept(
                workbench.root, token,
                password=payload.password, confirmation=payload.confirmation,
                name=payload.name,
            )
        except invitations.InvitationRefused as exc:
            raise HTTPException(400, str(exc)) from exc
        except accounts.SignUpRefused as exc:
            raise HTTPException(400, str(exc)) from exc

        return {
            "email": account.email,
            "detail": f"welcome, {account.name}. You can sign in now.",
        }

    # -- the platform console ----------------------------------------------
    #
    # Metadata about customers, never customers' data. Enforced twice and the
    # second one is the one that holds: these handlers query platform tables
    # only, and the database role a console deployment connects as has no
    # privilege on any workspace-scoped table at all — see
    # `lab.db.engine.apply_console_grants` and `tests/test_console.py`.
    #
    # Read-only. Provisioning a tenant and granting somebody access are writes
    # with consequences, and they stay on the CLI where a shell is the gate.
    # When there is a reason to put them on a screen there will also be a
    # confirmation flow worth designing.

    def _platform_engine():
        engine = app.state.telemetry_engine
        if engine is None:
            raise HTTPException(503, "the console needs a database; none is configured")
        return engine

    @app.get("/api/platform/organisations")
    def platform_organisations() -> dict[str, Any]:
        """Which customers exist, and how much of the estate each one is."""
        from sqlalchemy import func, select

        from lab.db.engine import session_scope
        from lab.db.models import Organisation, Workspace, WorkspaceMember

        with session_scope(_platform_engine()) as session:
            rows = session.execute(
                select(
                    Organisation.slug, Organisation.name, Organisation.created_at,
                    func.count(func.distinct(Workspace.id)),
                    func.count(func.distinct(WorkspaceMember.id)),
                )
                .join(Workspace, Workspace.organisation_id == Organisation.id, isouter=True)
                .join(
                    WorkspaceMember,
                    WorkspaceMember.workspace_id == Workspace.id,
                    isouter=True,
                )
                .group_by(Organisation.slug, Organisation.name, Organisation.created_at)
                .order_by(Organisation.slug)
            ).all()

        return {"organisations": [
            {
                "slug": slug, "name": name,
                "created_at": created.isoformat() if created else None,
                "workspaces": int(workspaces), "members": int(members),
            }
            for slug, name, created, workspaces, members in rows
        ]}

    @app.get("/api/platform/payments")
    def platform_payments() -> dict[str, Any]:
        """Every payment, pending and paid, with the organisation it made."""
        from sqlalchemy import select

        from lab.db.engine import session_scope
        from lab.db.models import Payment

        with session_scope(_platform_engine()) as session:
            rows = session.execute(select(Payment).order_by(Payment.id.desc())).scalars().all()
            return {"payments": [_payment_json(r) for r in rows]}

    @app.post("/api/platform/payments")
    def platform_payment_create(payload: PaymentPayload) -> dict[str, Any]:
        """Record a payment as pending: what a checkout session will do, by hand."""
        from lab.db.engine import session_scope
        from lab.db.models import Payment

        with session_scope(_platform_engine()) as session:
            row = Payment(
                organisation_slug=payload.slug.strip().lower(),
                owner_email=payload.owner.strip().lower(),
                plan_key="trial", amount_cents=payload.amount_cents,
                seat_limit=payload.seats,
            )
            session.add(row)
            session.flush()
            return _payment_json(row)

    @app.post("/api/platform/payments/{payment_id}/mark-paid")
    def platform_payment_mark_paid(payment_id: int, request: Request) -> dict[str, Any]:
        """Do what the webhook will: mark it paid, and provision the tenant.

        The same `provision` as `bench db tenant create` and `payment
        mark-paid`. The owner's invitation token comes back once, in this
        response, and is not stored -- hand it over.
        """
        from datetime import UTC, datetime

        from lab.access import tenants
        from lab.db.engine import session_scope
        from lab.db.models import PAYMENT_PAID, PAYMENT_PENDING, Payment

        user = signed_in(request)
        actor = getattr(user, "id", None) or "local-operator"
        with session_scope(_platform_engine()) as session:
            row = session.get(Payment, payment_id)
            if row is None:
                raise HTTPException(404, f"no payment {payment_id}")
            if row.status != PAYMENT_PENDING:
                raise HTTPException(409, f"payment {payment_id} is already {row.status}")
            try:
                made = tenants.provision(
                    session, slug=row.organisation_slug, owner=row.owner_email,
                    actor=str(actor), seat_limit=row.seat_limit,
                )
            except tenants.TenantError as exc:
                raise HTTPException(409, str(exc)) from exc
            row.status = PAYMENT_PAID
            row.paid_at = datetime.now(UTC)
            row.organisation_id = made.organisation_id
            session.flush()
            return {
                **_payment_json(row),
                "workspace": made.workspace_slug,
                "owner_invitation": {
                    "email": made.owner_email,
                    "token": made.token,
                    "accept_path": f"/api/invitations/{made.token}",
                    "expires_at": made.expires_at.isoformat(),
                },
            }

    @app.get("/api/platform/access")
    def platform_access() -> dict[str, Any]:
        """Who has been let into which customer, until when, and why.

        The reason the grant carries a reason: this list is the thing somebody
        reviews, and a grant nobody had to justify is a grant nobody will.
        """
        from sqlalchemy import select

        from lab.access.permissions import grant_is_live
        from lab.db.engine import session_scope
        from lab.db.models import AppUser, StaffGrant, Workspace

        with session_scope(_platform_engine()) as session:
            rows = session.execute(
                select(StaffGrant, AppUser.email, Workspace.slug)
                .join(AppUser, AppUser.id == StaffGrant.user_id, isouter=True)
                .join(Workspace, Workspace.id == StaffGrant.workspace_id, isouter=True)
                .order_by(StaffGrant.expires_at.desc())
            ).all()
            grants = [
                {
                    "email": email, "workspace": workspace, "level": grant.level,
                    "reason": grant.reason,
                    "expires_at": grant.expires_at.isoformat(),
                    "live": grant_is_live(grant),
                }
                for grant, email, workspace in rows
            ]

        return {"grants": grants, "live": sum(1 for g in grants if g["live"])}

    @app.post("/api/library/{api_id}/submit")
    def submit_api(api_id: str, request: Request, payload: ReviewPayload | None = None):
        return workbench.submit_api(
            api_id, signed_in(request), payload.note if payload else None
        )

    @app.post("/api/library/{api_id}/approve")
    def approve_api(api_id: str, request: Request, payload: ReviewPayload | None = None):
        """Credential an API into the Store. The application owner's act; the
        route table gates it, so nothing here has to."""
        return workbench.review_api(
            api_id, approve=True, user=signed_in(request),
            note=payload.note if payload else None,
        )

    @app.post("/api/library/{api_id}/reject")
    def reject_api(api_id: str, request: Request, payload: ReviewPayload | None = None):
        """Decline a submission, with the reason the submitter will read."""
        return workbench.review_api(
            api_id, approve=False, user=signed_in(request),
            note=payload.note if payload else None,
        )

    # -- the review queue: what the Store could offer, decided by its owner --

    @app.get("/api/library/review")
    def review_queue(request: Request) -> dict[str, Any]:
        """Everything waiting on the owner: submitted corpus APIs, catalog entries
        not yet approved, and vouched APIs with no endpoints to call. Searched
        the way the other two tabs are; ``standing:declined`` shows what was
        declined."""
        return workbench.review(signed_in(request), **_search_arguments(request))

    @app.post("/api/store/{listing_key}/prepare")
    def prepare_listing(listing_key: str) -> dict[str, Any]:
        """Find the listing's OpenAPI document and read what it says. Writes no
        corpus entry; the approval does that."""
        return workbench.prepare_listing(listing_key)

    @app.post("/api/store/{listing_key}/approve")
    def approve_listing(
        listing_key: str, request: Request, payload: ReviewPayload | None = None,
    ) -> dict[str, Any]:
        """Build the API from the document that was found, vouch for it, and put
        it in the Store. The hosts the document declares are what the owner
        approves by pressing this."""
        return workbench.approve_listing(
            listing_key, signed_in(request), note=payload.note if payload else None,
            base_url=payload.base_url if payload else None,
        )

    @app.post("/api/store/{listing_key}/decline")
    def decline_listing(
        listing_key: str, request: Request, payload: ReviewPayload | None = None,
    ) -> dict[str, Any]:
        """Not this one. Kept as a state with its reason, not deleted."""
        return workbench.decline_listing(
            listing_key, signed_in(request), note=payload.note if payload else None,
        )

    @app.get("/api/store/{listing_key}/build")
    def build_prefill(listing_key: str) -> dict[str, Any]:
        """What describing this catalog entry by hand starts from: every field the
        queue can fill, each with its basis. The base URL is never one of them."""
        return workbench.build_prefill(listing_key)

    @app.post("/api/store/{listing_key}/build")
    def build_listing(
        listing_key: str, request: Request, payload: BuildListingPayload,
    ) -> dict[str, Any]:
        """Build the entry from what the owner typed -- the base URL, the hosts, the
        first endpoints -- vouch for it, and make the listing its. The hosts are
        the owner's word, approved by pressing this."""
        data = payload.model_dump()
        endpoints = data.pop("endpoints", [])
        note = data.pop("note", None)
        return workbench.build_listing(
            listing_key, data, signed_in(request), endpoints=endpoints, note=note,
        )

    @app.post("/api/library/{api_id}/withdraw")
    def withdraw_api(api_id: str, request: Request) -> dict[str, Any]:
        return workbench.withdraw_api(api_id, signed_in(request))

    @app.post("/api/library/{api_id}/import")
    def import_api(api_id: str, request: Request) -> dict[str, Any]:
        """Take a published API into your own library. Copies nothing."""
        return workbench.import_api(api_id, signed_in(request))

    # -- catalog -----------------------------------------------------------

    @app.get("/api/health")
    def health() -> dict[str, Any]:
        return {
            "status": "ok",
            "version": __version__,
            "root": str(workbench.root),
            "api_count": len(workbench.api_ids()),
        }

    @app.get("/api/home")
    def home() -> dict[str, Any]:
        """The workspace in one payload: counts, what needs attention, recent runs.

        Assembled from the same calls the area screens use — see
        ``Workbench.home`` — so this route cannot hold an opinion about the
        workspace that the screen owning that fact would disagree with.
        """
        return workbench.home()

    @app.get("/api/apis")
    def list_apis() -> dict[str, Any]:
        return {"apis": workbench.catalog()}

    @app.get("/api/apis/{api_id}")
    def get_api(api_id: str) -> dict[str, Any]:
        return workbench.api_detail(api_id)

    @app.put("/api/apis/{api_id}")
    def update_api(api_id: str, payload: ApiConfigPayload) -> dict[str, Any]:
        """Edit the API's own configuration. Its endpoints are not touched."""
        return workbench.update_api_config(
            api_id, payload.model_dump(exclude_none=True)
        )

    @app.delete("/api/apis/{api_id}")
    def delete_api(api_id: str, request: Request) -> dict[str, Any]:
        """Remove the API's definitions. Recorded runs are kept."""
        return workbench.delete_api(api_id, user=signed_in(request))

    # -- adding an API Forge API does not hold yet -------------------------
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
        can post it as the body directly, and Forge API does not acquire a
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

    @app.post("/api/apis/analyze/{draft_id}/check")
    def check_draft(draft_id: str, payload: CheckDraftPayload) -> dict[str, Any]:
        """What this configuration would leave unsendable. Creates nothing, sends nothing.

        Proposal 0016 §8. The same import Create would run, into a scratch
        directory that is discarded, read by the same funnel the API screen
        uses -- so the review screen can say, before the button, what the API
        screen would say a second after it.
        """
        return workbench.check_draft(
            draft_id, config=payload.config,
            selected_endpoints=payload.selected_endpoints,
        )

    @app.post("/api/apis/analyze/{draft_id}/discard")
    def discard_draft(draft_id: str) -> dict[str, Any]:
        return workbench.discard_draft(draft_id)

    @app.get("/api/secrets")
    def list_secrets() -> dict[str, Any]:
        """Every credential reference the workspace declares, and its state.

        An inventory. The POST beside it takes a *reference* and has no field a
        value could occupy — see :class:`DeclaredSecretPayload`. A credential
        value never enters this process through the interface.
        """
        return workbench.secrets()

    @app.post("/api/secrets")
    def declare_secret(payload: DeclaredSecretPayload, request: Request) -> dict[str, Any]:
        """Write down a reference. Creates nothing in any store."""
        return workbench.create_declared_secret(
            payload.model_dump(), user=signed_in(request)
        )

    @app.get("/api/secrets/browse")
    def browse_secrets(
        provider: str, scope: str = ""
    ) -> dict[str, Any]:
        """What a store holds, by name.

        A GET because it reads, and it reads *names*: every provider implements
        this on its store's own list API, none of which returns secret material.
        Declared before ``/api/secrets/{secret_id}`` so ``browse`` cannot be read
        as an id.
        """
        return workbench.browse_secrets(provider, scope)

    @app.delete("/api/secrets/{secret_id}")
    def undeclare_secret(secret_id: str, request: Request) -> dict[str, Any]:
        """Remove the declaration. Nothing is deleted from any store."""
        return workbench.delete_declared_secret(secret_id, user=signed_in(request))

    @app.post("/api/apis/manual")
    def create_api_manual_route(
        payload: ManualApiPayload, request: Request
    ) -> dict[str, Any]:
        """Create an API nobody has a document for. SOAP, or simply undocumented."""
        data = payload.model_dump()
        project = data.pop("project", None)
        return workbench.create_api_manual(data, project, user=signed_in(request))

    @app.post("/api/apis/{api_id}/endpoints")
    def create_endpoint_manual_route(
        api_id: str, payload: ManualEndpointPayload
    ) -> dict[str, Any]:
        """Add one endpoint by hand, to any API."""
        return workbench.create_endpoint_manual(api_id, payload.model_dump())

    @app.post("/api/apis")
    def create_api_route(payload: CreateApiPayload, request: Request) -> dict[str, Any]:
        """Create the API from a reviewed draft, import it, and add it to a project."""
        return workbench.create_api_from_draft(
            payload.draft_id,
            config=payload.config,
            project=payload.project,
            selected_endpoints=payload.selected_endpoints,
            user=signed_in(request),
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

    @app.post("/api/apis/{api_id}/test")
    def sanity_check(api_id: str, payload: SanityCheckPayload | None = None) -> dict[str, Any]:
        """Send a small batch and read the pattern across it (Proposal 0016 §4.2).

        A POST that spends budget: at most a handful of requests, each one
        through the planner, the allowlist, the budget and the recorder like
        any other. What comes back is a conclusion with its evidence under it
        -- never a green tick.
        """
        payload = payload or SanityCheckPayload()
        return workbench.sanity_check(
            api_id, size=payload.size, target=payload.target,
            project=payload.project, auth_profile=payload.auth_profile,
            connection=payload.connection,
        )

    @app.put("/api/apis/{api_id}/endpoints/{endpoint_id}/reads-despite-method")
    def declare_reads_despite_method(
        api_id: str, endpoint_id: str, payload: ReadsDespiteMethodPayload, request: Request
    ) -> dict[str, Any]:
        """Record that this endpoint's POST is a search, in the operator's words.

        The narrow exception of Proposal 0015 §7 question 3. One endpoint's
        POST, a written reason, and nothing else: the definition refuses the
        claim on any other method, and the ban on write methods against a
        production API is untouched. Send a null reason to withdraw it.
        """
        return workbench.declare_reads_despite_method(
            api_id, endpoint_id, payload.reason, user=signed_in(request)
        )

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
    def create_profile(payload: ProfilePayload, request: Request) -> dict[str, Any]:
        return workbench.create_profile(payload.model_dump(), user=signed_in(request))

    @app.get("/api/profiles/{profile_id}")
    def get_profile(profile_id: str) -> dict[str, Any]:
        return workbench.profile_detail(profile_id)

    @app.put("/api/profiles/{profile_id}")
    def update_profile(
        profile_id: str, payload: ProfilePayload, request: Request
    ) -> dict[str, Any]:
        return workbench.update_profile(
            profile_id, payload.model_dump(), user=signed_in(request)
        )

    @app.delete("/api/profiles/{profile_id}")
    def delete_profile(profile_id: str, request: Request) -> dict[str, Any]:
        """Remove a profile. Saved requests naming it keep the selection.

        They report it as missing rather than silently going unauthenticated --
        and with profiles shared across projects, that matters more than it did:
        a deletion reaches work the person deleting it may never have seen.
        """
        return workbench.delete_profile(profile_id, user=signed_in(request))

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
    def create_destination(payload: DestinationPayload, request: Request) -> dict[str, Any]:
        return workbench.create_destination(payload.model_dump(), user=signed_in(request))

    @app.get("/api/destinations/{destination_id}")
    def get_destination(destination_id: str) -> dict[str, Any]:
        return workbench.destination_detail(destination_id)

    @app.put("/api/destinations/{destination_id}")
    def update_destination(
        destination_id: str, payload: DestinationPayload, request: Request
    ) -> dict[str, Any]:
        return workbench.update_destination(
            destination_id, payload.model_dump(), user=signed_in(request)
        )

    @app.delete("/api/destinations/{destination_id}")
    def delete_destination(destination_id: str, request: Request) -> dict[str, Any]:
        """Remove a destination. Projects and plans naming it keep the reference."""
        return workbench.delete_destination(destination_id, user=signed_in(request))

    @app.post("/api/destinations/{destination_id}/test")
    def test_destination(destination_id: str) -> dict[str, Any]:
        """Contact the destination once, explicitly.

        A POST because it reaches outside the machine. Nothing tests a
        destination as a side effect of creating or editing one -- the same rule
        the source side follows, where a saved request never sends itself.
        """
        return workbench.test_destination(destination_id)

    # -- connections and datasets ------------------------------------------
    #
    # The source side. Both are workspace-level, both are referenced rather than
    # copied, and both carry a draft route -- `/test` and `/preview` without an
    # id -- because the flows they serve reach those steps *before* saving.

    @app.get("/api/connections")
    def list_connections(direction: str | None = None) -> dict[str, Any]:
        """Every connection, or one direction's worth.

        ``?direction=source`` is what a dataset's picker asks for: a query reads,
        so a destination is not a candidate to run it on.
        """
        return workbench.connections(direction)

    @app.post("/api/connections")
    def create_connection(payload: ConnectionPayload, request: Request) -> dict[str, Any]:
        return workbench.create_connection(payload.model_dump(), user=signed_in(request))

    @app.post("/api/connections/test")
    def test_connection_draft(payload: ConnectionPayload) -> dict[str, Any]:
        """Contact a connection that has not been saved yet.

        Declared before the ``{connection_id}`` routes so that ``test`` is not
        captured as an id. A referenced password comes from wherever the
        reference points, as it does for a saved connection; a typed one is
        presented to the probe once, from the draft, and stored nowhere.
        """
        return workbench.test_connection_draft(payload.model_dump())

    @app.get("/api/connections/{connection_id}")
    def get_connection(connection_id: str) -> dict[str, Any]:
        return workbench.connection_detail(connection_id)

    @app.put("/api/connections/{connection_id}")
    def update_connection(
        connection_id: str, payload: ConnectionPayload, request: Request
    ) -> dict[str, Any]:
        return workbench.update_connection(
            connection_id, payload.model_dump(), user=signed_in(request)
        )

    @app.delete("/api/connections/{connection_id}")
    def delete_connection(connection_id: str, request: Request) -> dict[str, Any]:
        """Remove a connection, and the datasets that ran on it.

        The same rule a destination follows. The response carries
        ``deleted_datasets``, so the interface can say what went rather than
        letting somebody find out later -- see ``Workbench.delete_connection``
        for how the policy got here.
        """
        return workbench.delete_connection(connection_id, user=signed_in(request))

    @app.post("/api/connections/{connection_id}/test")
    def test_connection(connection_id: str) -> dict[str, Any]:
        """Contact the connection once, explicitly. Never a side effect of a save."""
        return workbench.test_connection(connection_id)

    @app.get("/api/datasets")
    def list_datasets(connection_id: str | None = None) -> dict[str, Any]:
        return workbench.datasets(connection_id)

    @app.post("/api/datasets")
    def create_dataset(payload: DatasetPayload, request: Request) -> dict[str, Any]:
        return workbench.create_dataset(payload.model_dump(), user=signed_in(request))

    @app.post("/api/datasets/preview")
    def preview_draft(payload: PreviewPayload) -> dict[str, Any]:
        """Run unsaved SQL against a connection, capped at 100 rows.

        Before ``{dataset_id}`` for the same reason the connection draft test is:
        ``preview`` must not be read as an id.
        """
        return workbench.preview_draft(payload.connection_id, payload.sql)

    @app.get("/api/datasets/{dataset_id}")
    def get_dataset(dataset_id: str) -> dict[str, Any]:
        return workbench.dataset_detail(dataset_id)

    @app.put("/api/datasets/{dataset_id}")
    def update_dataset(
        dataset_id: str, payload: DatasetPayload, request: Request
    ) -> dict[str, Any]:
        return workbench.update_dataset(
            dataset_id, payload.model_dump(), user=signed_in(request)
        )

    @app.delete("/api/datasets/{dataset_id}")
    def delete_dataset(dataset_id: str, request: Request) -> dict[str, Any]:
        return workbench.delete_dataset(dataset_id, user=signed_in(request))

    @app.post("/api/datasets/{dataset_id}/preview")
    def preview_dataset(dataset_id: str) -> dict[str, Any]:
        """Run a saved dataset's query, capped at 100 rows."""
        return workbench.preview_dataset(dataset_id)

    @app.get("/api/workspaces")
    def list_workspaces(request: Request) -> dict[str, Any]:
        """Which workspaces this person may enter, and which one they are in.

        The picker at the top of the column. A membership is what lets somebody
        in (Proposal 0013 §5.4); with no account it is the one workspace this
        directory has, which is the honest answer on a laptop.
        """
        return workbench.workspaces(user=signed_in(request))

    @app.put("/api/workspaces/current")
    def rename_workspace(
        payload: WorkspaceNamePayload, request: Request
    ) -> dict[str, Any]:
        """Name this workspace. A name grants nothing -- see the service."""
        return workbench.rename_workspace(payload.name, user=signed_in(request))

    @app.get("/api/projects")
    def list_projects() -> dict[str, Any]:
        return {"projects": workbench.projects()}

    @app.post("/api/projects")
    def create_project(payload: ProjectPayload, request: Request) -> dict[str, Any]:
        return workbench.create_project(
            payload.name,
            payload.notes,
            description=payload.description,
            tags=tuple(payload.tags),
            user=signed_in(request),
        )

    @app.get("/api/projects/{project_id}")
    def get_project(project_id: str) -> dict[str, Any]:
        return workbench.project_detail(project_id)

    @app.put("/api/projects/{project_id}/status")
    def set_project_status(
        project_id: str, payload: ProjectStatusPayload, request: Request
    ) -> dict[str, Any]:
        """Lock or unlock a project.

        ``paused`` is enforced on the path that spends a request, not here: see
        ``Workbench._refuse_if_paused``. This route only records the decision.
        """
        return workbench.set_project_status(
            project_id, payload.status, user=signed_in(request)
        )

    @app.delete("/api/projects/{project_id}")
    def delete_project(project_id: str, request: Request) -> dict[str, Any]:
        """Remove a project, its saved requests and its plans. Runs are kept."""
        return workbench.delete_project(project_id, user=signed_in(request))

    @app.post("/api/projects/{project_id}/apis")
    def add_api(project_id: str, payload: MemberPayload, request: Request) -> dict[str, Any]:
        """Add an API by reference. No part of its definition is copied.

        The caller is passed along because using an API in a project is
        holding it: one the Store offers lands in their library as well.
        """
        return workbench.add_member(project_id, payload.api_id, signed_in(request))

    @app.delete("/api/projects/{project_id}/apis/{api_id}")
    def remove_api(project_id: str, api_id: str, request: Request) -> dict[str, Any]:
        return workbench.remove_member(project_id, api_id, user=signed_in(request))

    @app.get("/api/projects/{project_id}/requests/{request_id}")
    def get_saved_request(project_id: str, request_id: str) -> dict[str, Any]:
        return workbench.saved_request(project_id, request_id)

    @app.post("/api/projects/{project_id}/requests")
    def create_saved_request(
        project_id: str, payload: SavedRequestPayload, request: Request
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
            user=signed_in(request),
        )

    @app.put("/api/projects/{project_id}/requests/{request_id}")
    def update_saved_request(
        project_id: str, request_id: str, payload: SavedRequestPayload,
        request: Request,
    ) -> dict[str, Any]:
        """Overwrite a saved request. No recorded run is affected."""
        return workbench.update_saved_request(
            project_id,
            request_id,
            name=payload.name,
            description=payload.description,
            request=payload.request.to_request(),
            user=signed_in(request),
        )

    @app.delete("/api/projects/{project_id}/requests/{request_id}")
    def delete_saved_request(
        project_id: str, request_id: str, request: Request
    ) -> dict[str, Any]:
        return workbench.delete_saved_request(
            project_id, request_id, user=signed_in(request)
        )

    @app.post("/api/projects/{project_id}/destinations")
    def add_project_destination(
        project_id: str, payload: ProjectDestinationPayload, request: Request
    ) -> dict[str, Any]:
        """Associate a destination with this project. Nothing is copied."""
        return workbench.add_project_destination(
            project_id, payload.destination_id, user=signed_in(request)
        )

    @app.delete("/api/projects/{project_id}/destinations/{destination_id}")
    def remove_project_destination(
        project_id: str, destination_id: str, request: Request
    ) -> dict[str, Any]:
        """Drop the association. The destination itself is untouched."""
        return workbench.remove_project_destination(
            project_id, destination_id, user=signed_in(request)
        )

    @app.put("/api/projects/{project_id}/source")
    def set_project_source(
        project_id: str, payload: ProjectSourcePayload, request: Request
    ) -> dict[str, Any]:
        """Point the project at the one connection it reads from, or at none."""
        return workbench.set_project_source(
            project_id, payload.connection_id, user=signed_in(request)
        )

    @app.post("/api/projects/{project_id}/plans")
    def create_plan(
        project_id: str, payload: PlanPayload, request: Request
    ) -> dict[str, Any]:
        """Create a sync, optionally selecting a destination now."""
        return workbench.create_plan(
            project_id, payload.model_dump(), user=signed_in(request)
        )

    @app.put("/api/projects/{project_id}/plans/{plan_id}")
    def update_plan(
        project_id: str, plan_id: str, payload: PlanPayload, request: Request
    ) -> dict[str, Any]:
        return workbench.update_plan(
            project_id, plan_id, payload.model_dump(), user=signed_in(request)
        )

    @app.delete("/api/projects/{project_id}/plans/{plan_id}")
    def delete_plan(
        project_id: str, plan_id: str, request: Request
    ) -> dict[str, Any]:
        return workbench.delete_plan(project_id, plan_id, user=signed_in(request))

    @app.post("/api/projects/{project_id}/plans/{plan_id}/run")
    def run_plan(
        project_id: str, plan_id: str, payload: RunPlanPayload | None = None
    ) -> dict[str, Any]:
        """Execute the plan's source and load the result into its destination.

        A POST because it spends request budget against a provider AND writes to
        a warehouse. Nothing runs a plan as a side effect of creating or editing
        one -- the same rule the rest of Forge API follows.
        """
        return workbench.run_plan(
            project_id, plan_id, mode=(payload.mode if payload else "append"))

    # -- ingestion plans (Proposal 0015, stage 1) --------------------------
    #
    # No run route, on purpose. 0015 §6 makes execution its own stage and its
    # own proposal; until then a plan can be written and read and nothing else.

    @app.get("/api/projects/{project_id}/ingestion-plans/{plan_id}")
    def get_ingestion_plan(project_id: str, plan_id: str) -> dict[str, Any]:
        return workbench.ingestion_plan(project_id, plan_id)

    @app.post("/api/projects/{project_id}/ingestion-plans")
    def create_ingestion_plan(
        project_id: str, payload: IngestionPlanPayload, request: Request
    ) -> dict[str, Any]:
        """Create a plan. Every step's target has to exist already."""
        return workbench.create_ingestion_plan(
            project_id, payload.model_dump(), user=signed_in(request)
        )

    @app.post("/api/projects/{project_id}/ingestion-plans/example")
    def seed_example_plan(project_id: str, request: Request) -> dict[str, Any]:
        """Seed the CasePortal chain of Proposal 0017 §4 into this project."""
        return workbench.seed_example_plan(project_id, user=signed_in(request))

    @app.post("/api/projects/{project_id}/ingestion-plans/{plan_id}/resolve")
    def resolve_ingestion_plan(project_id: str, plan_id: str) -> dict[str, Any]:
        """What the plan would send, step by step. Sends nothing (0015 stage 4)."""
        return workbench.resolve_ingestion_plan(project_id, plan_id)

    @app.put("/api/projects/{project_id}/ingestion-plans/{plan_id}")
    def update_ingestion_plan(
        project_id: str, plan_id: str, payload: IngestionPlanPayload, request: Request
    ) -> dict[str, Any]:
        return workbench.update_ingestion_plan(
            project_id, plan_id, payload.model_dump(), user=signed_in(request)
        )

    @app.delete("/api/projects/{project_id}/ingestion-plans/{plan_id}")
    def delete_ingestion_plan(
        project_id: str, plan_id: str, request: Request
    ) -> dict[str, Any]:
        return workbench.delete_ingestion_plan(
            project_id, plan_id, user=signed_in(request)
        )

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
            raise HTTPException(500, "Forge API static assets are missing")

    return app


#: Module-level application for ``uvicorn lab.workbench.app:app``.
#:
#: ``bench serve`` sets ``LAB_WORKBENCH_ROOT`` before starting uvicorn, because
#: with ``--reload`` the app is imported in a subprocess whose working directory
#: is not guaranteed to be the repository root.
app = create_app(Path(os.environ["LAB_WORKBENCH_ROOT"]) if os.environ.get(
    "LAB_WORKBENCH_ROOT") else None)
