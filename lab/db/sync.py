"""Reading a filesystem workspace into the tables.

One direction, always: files are the record, tables are the mirror. Nothing here
writes a file, and nothing in Forge API reads a row to decide anything — so
a database that is empty, stale or absent changes what we can *ask*, never what
the instrument does.

Idempotent by construction. Every row is matched on its natural key
(``workspace_id`` + the slug the filesystem already uses) and updated in place,
so running the sync twice is the same as running it once. That is what makes it
safe to attach to a cron, to a post-run hook, or to a person typing ``bench db
sync`` when they wonder whether something landed.

**Runs are append-only.** A run directory never changes after it is written, so a
run already in the table is skipped rather than re-read — which is what keeps the
sync from getting slower every time somebody executes an endpoint.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from lab.access import registry as access_mod
from lab.bench import evidence as evidence_mod
from lab.bench.registry import BenchError, load_bench_api
from lab.bench.shape import api_shape, pagination_of, protocol_of, response_formats
from lab.connections import registry as connections_mod
from lab.datasets import registry as datasets_mod
from lab.db.engine import session_scope
from lab.db.models import (
    Api,
    ApiHost,
    ApiShape,
    AppUser,
    Connection,
    Endpoint,
    EndpointParameter,
    Observation,
    Organisation,
    Plan,
    Profile,
    Project,
    ProjectApi,
    ProjectDestination,
    Run,
    SavedRequest,
    SecretRef,
    SourceDataset,
    Workspace,
)
from lab.library import registry as library_mod
from lab.profiles import registry as profiles_mod
from lab.projects import registry as projects_mod
from lab.secrets import registry as declared_mod


@dataclass
class SyncReport:
    """What the sync did, in the terms somebody would ask about."""

    workspace: str = ""
    counts: dict[str, int] = field(default_factory=dict)
    skipped_runs: int = 0
    errors: list[str] = field(default_factory=list)

    def record(self, name: str, n: int = 1) -> None:
        self.counts[name] = self.counts.get(name, 0) + n

    def to_json(self) -> dict[str, Any]:
        return {
            "workspace": self.workspace,
            "counts": dict(sorted(self.counts.items())),
            "skipped_runs": self.skipped_runs,
            "errors": list(self.errors),
        }


def _iso(value: Any) -> datetime | None:
    if isinstance(value, datetime):
        return value
    if not value:
        return None
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None


def _upsert(session: Any, model: Any, keys: dict[str, Any], values: dict[str, Any]):
    """Find by natural key or create, then update. The whole idempotency story."""
    from sqlalchemy import select  # noqa: PLC0415

    statement = select(model).filter_by(**keys)
    row = session.execute(statement).scalar_one_or_none()
    if row is None:
        row = model(**keys, **values)
        session.add(row)
    else:
        for name, value in values.items():
            setattr(row, name, value)
    session.flush()
    return row


def sync_workspace(
    root: Path, engine: Any, *, organisation: str = "local", name: str | None = None
) -> SyncReport:
    """Mirror one filesystem workspace into the database.

    ``organisation`` and ``name`` exist because a workspace on disk has no
    opinion about whose it is: a directory is not a tenant. Until the product
    has real organisations, both default to something obviously local rather
    than to something that looks like a customer.

    Runs in **two** transactions, for the reason spelled out inline: the
    workspace has to exist before anything can be written into it under an
    enforced isolation policy.
    """
    root = Path(root).resolve()
    report = SyncReport(workspace=name or root.name)

    # Two transactions, and the split is required rather than tidy. Once
    # row-level security is enforced, a policy with no `WITH CHECK` of its own
    # uses its `USING` clause for writes, so a session may only insert rows into
    # the workspace it is scoped to — and this function has to *create* that
    # workspace before it can scope to it. `organisation` and `workspace` carry
    # no policy (neither is in WORKSPACE_SCOPED), so the first transaction is
    # allowed to be unscoped; everything after it is not.
    with session_scope(engine) as bootstrap:
        org = _upsert(
            bootstrap, Organisation, {"slug": organisation},
            {"name": organisation.replace("-", " ").title()},
        )
        workspace = _upsert(
            bootstrap, Workspace, {"slug": f"{organisation}-{root.name}"},
            {
                "organisation_id": org.id,
                "name": name or root.name,
                "root_path": str(root),
            },
        )
        organisation_id, workspace_id = org.id, workspace.id

    with session_scope(engine, workspace_id) as session:
        org = session.get(Organisation, organisation_id)
        workspace = session.get(Workspace, workspace_id)

        _sync_users(session, root, org, report)
        secrets = _sync_secrets(session, root, workspace, report)
        apis = _sync_apis(session, root, workspace, secrets, report)
        _sync_store(session, root, apis, report)
        profiles = _sync_profiles(session, root, workspace, secrets, apis, report)
        connections = _sync_connections(session, root, workspace, report)
        projects = _sync_projects(session, root, workspace, apis, connections, report)
        _sync_runs(session, root, workspace, apis, report)
        _prune(session, workspace, apis, profiles, connections, projects, report)

    return report


def _prune(
    session: Any, workspace: Any, apis: dict[str, Any], profiles: dict[str, Any],
    connections: dict[str, Any], projects: dict[str, Any], report: SyncReport,
) -> None:
    """Forget what the filesystem no longer has.

    A mirror that only ever adds is not a mirror — delete a project and the
    database would go on reporting it forever, which is worse than not having
    the row at all: it is a confident wrong answer.

    **Runs are never pruned**, and that is not an oversight. Evidence outlives
    the things that produced it: a run recorded what was actually sent, and
    deleting the project that asked for it cannot make that un-happen. Those runs
    become unattributed, which the schema already represents.
    """
    from sqlalchemy import delete, select

    from lab.db.models import Api, Connection, Profile, Project

    for model, seen, label in (
        (Api, set(apis), "apis"),
        (Profile, set(profiles), "profiles"),
        # Datasets are not pruned separately: they hang off a connection with
        # `ondelete="CASCADE"`, so a connection leaving takes its datasets with
        # it — which is the same rule the service enforces on the files.
        (Connection, set(connections), "connections"),
        (Project, set(projects), "projects"),
    ):
        key_column = {
            Api: Api.api_key, Profile: Profile.profile_key,
            Connection: Connection.connection_key, Project: Project.project_key,
        }[model]
        stored = set(session.execute(
            select(key_column).filter_by(workspace_id=workspace.id)
        ).scalars())
        gone = stored - seen
        if not gone:
            continue
        session.execute(
            delete(model).where(
                model.workspace_id == workspace.id, key_column.in_(gone)
            )
        )
        report.record(f"{label}_removed", len(gone))


# ---------------------------------------------------------------------------
# People and references
# ---------------------------------------------------------------------------


def _sync_users(session: Any, root: Path, org: Any, report: SyncReport) -> None:
    loaded = access_mod.load_users(root)
    report.errors.extend(f"users: {e}" for e in loaded.errors)
    for user in loaded.users:
        _upsert(
            session, AppUser,
            {"organisation_id": org.id, "user_key": user.id},
            {
                "name": user.name,
                "email": user.email,
                "role": user.role,
                # A reference. There is no column here a password could go in.
                "password_ref": user.password_ref,
                "created_at": user.created_at,
                "updated_at": user.updated_at,
            },
        )
        report.record("users")


def _sync_secrets(
    session: Any, root: Path, workspace: Any, report: SyncReport
) -> dict[str, Any]:
    """Declared references, plus every reference the corpus and profiles name."""
    loaded = declared_mod.load_secrets(root)
    report.errors.extend(f"secrets: {e}" for e in loaded.errors)
    rows: dict[str, Any] = {}
    for declared in loaded.secrets:
        rows[declared.ref] = _upsert(
            session, SecretRef,
            {"workspace_id": workspace.id, "reference": declared.ref},
            {"provider": declared.provider, "name": declared.name},
        )
        report.record("secret_refs")
    return rows


def _reference(session: Any, workspace: Any, rows: dict[str, Any], raw: str | None):
    """A reference row for something the corpus names, created on first sight."""
    if not raw:
        return None
    if raw not in rows:
        provider = raw.split(":", 1)[0] if ":" in raw else "env"
        rows[raw] = _upsert(
            session, SecretRef,
            {"workspace_id": workspace.id, "reference": raw},
            {"provider": provider, "name": None},
        )
    return rows[raw]


# ---------------------------------------------------------------------------
# The corpus
# ---------------------------------------------------------------------------


def _sync_apis(
    session: Any, root: Path, workspace: Any, secrets: dict[str, Any],
    report: SyncReport,
) -> dict[str, Any]:
    corpus = root / "corpus"
    if not corpus.exists():
        return {}

    library = library_mod.load_library(root).by_id()
    rows: dict[str, Any] = {}
    for directory in sorted(p for p in corpus.iterdir() if p.is_dir()):
        api_key = directory.name
        if not (directory / "api.yaml").exists():
            continue
        try:
            # The loader takes the workspace root and finds `corpus/` itself.
            api = load_bench_api(root, api_key)
        except BenchError as exc:
            report.errors.append(f"{api_key}: {exc}")
            continue

        spec = api.spec
        auth = spec.auth
        reference = auth.secret_ref or (f"env:{auth.env_var}" if auth.env_var else None)
        entry = library.get(api_key)
        row = _upsert(
            session, Api,
            {"workspace_id": workspace.id, "api_key": api_key},
            {
                "name": spec.name,
                "provider": spec.provider,
                "base_url": spec.base_url,
                "documentation_url": spec.documentation_url,
                "tier": str(spec.tier),
                "environment": str(spec.environment),
                "auth_mode": str(auth.mode),
                "auth_required": bool(auth.required),
                "auth_secret_ref_id": getattr(
                    _reference(session, workspace, secrets, reference), "id", None
                ),
                "budget_max_requests": spec.budget.max_requests,
                "budget_min_interval_seconds": spec.budget.min_interval_seconds,
                "library_state": entry.state if entry else "personal",
                "updated_at": datetime.now(UTC),
            },
        )
        rows[api_key] = row
        report.record("apis")

        _sync_hosts(session, row, spec.allowed_hosts, report)
        _sync_endpoints(session, row, api, report)
        shape = api_shape(api)
        _upsert(
            session, ApiShape, {"api_id": row.id},
            {
                "endpoint_count": len(api.endpoints),
                "protocols": {p["name"]: p["count"] for p in shape["protocols"]},
                "pagination": {p["name"]: p["count"] for p in shape["pagination"]},
                "response_formats": {
                    p["name"]: p["count"] for p in shape["response_formats"]
                },
                "refreshed_at": datetime.now(UTC),
            },
        )
    return rows


def _sync_store(
    session: Any, root: Path, apis: dict[str, Any], report: SyncReport
) -> None:
    """The Store's mirror of the library files.

    A `corpus` listing per API the team has vouched for, and a holding per
    member a file declares from before holdings had a table. Catalog listings
    are not touched: for those the row is the record and there is no file to
    mirror. ``api.store_listing_id`` is filled from the result, which is how the
    mirror answers "which of these came from the Store".

    An API whose file no longer says `published` -- withdrawn, or gone from the
    corpus -- has its listing unpublished rather than deleted, so a holding that
    points at it keeps pointing at something.
    """
    from sqlalchemy import select  # noqa: PLC0415
    from sqlalchemy.exc import IntegrityError  # noqa: PLC0415

    from lab.db.models import LibraryEntry, StoreListing  # noqa: PLC0415
    from lab.library.model import PUBLISHED  # noqa: PLC0415
    from lab.store.registry import CORPUS, ORIGIN_FILE  # noqa: PLC0415

    library = library_mod.load_library(root).by_id()
    published = {
        api_key: entry for api_key, entry in library.items()
        if entry.state == PUBLISHED and api_key in apis
    }
    existing = {
        row.api_key: row
        for row in session.execute(
            select(StoreListing).where(StoreListing.source == CORPUS)
        ).scalars()
    }
    taken_keys = set(session.execute(select(StoreListing.listing_key)).scalars())
    moment = datetime.now(UTC)

    def ranked(counts: dict[str, int] | None) -> list[str]:
        """Shape names, most common first, `unknown` left out: it is not a value."""
        return [
            name for name, _ in sorted((counts or {}).items(), key=lambda kv: -kv[1])
            if name != "unknown"
        ]

    for api_key, entry in published.items():
        api_row = apis[api_key]
        shape = api_row.shape
        protocols = ranked(shape.protocols) if shape else []
        formats = ranked(shape.response_formats) if shape else []
        pagination = ranked(shape.pagination) if shape else []
        values = {
            "name": api_row.name,
            "provider": api_row.provider,
            "url": api_row.base_url,
            "documentation_url": api_row.documentation_url,
            "auth": api_row.auth_mode,
            "protocol": protocols[0] if protocols else None,
            "formats": formats or None,
            "pagination": pagination[0] if pagination else None,
            "published": True,
            "updated_at": moment,
        }
        row = existing.get(api_key)
        if row is None:
            key, n = api_key, 2
            while key in taken_keys:
                key, n = f"{api_key}-{n}", n + 1
            taken_keys.add(key)
            # A savepoint, because the request that approved this API may be
            # writing the same row on its own thread right now. Losing that
            # race must cost this pass one insert, not the whole mirror.
            try:
                with session.begin_nested():
                    row = StoreListing(
                        listing_key=key, api_key=api_key, source=CORPUS,
                        created_at=moment, **values,
                    )
                    session.add(row)
                    session.flush()
            except IntegrityError:
                row = session.execute(
                    select(StoreListing).filter_by(api_key=api_key)
                ).scalar_one()
            existing[api_key] = row
        else:
            for column, value in values.items():
                setattr(row, column, value)
        api_row.store_listing_id = row.id
        report.record("store_listings")

        for member in entry.members:
            held = session.execute(
                select(LibraryEntry).filter_by(listing_id=row.id, holder_key=member)
            ).scalar_one_or_none()
            if held is None:
                session.add(LibraryEntry(
                    listing_id=row.id, holder_key=member, origin=ORIGIN_FILE,
                    user_id=session.execute(
                        select(AppUser.id).filter_by(user_key=member)
                    ).scalars().first(),
                ))
                report.record("library_entries")

    for api_key, row in existing.items():
        if api_key not in published and row.published:
            row.published = False
            row.updated_at = moment
            report.record("store_listings_withdrawn")


def _sync_hosts(session: Any, api_row: Any, hosts: tuple[str, ...], report: SyncReport):
    for host in hosts:
        _upsert(session, ApiHost, {"api_id": api_row.id, "host": host}, {})
        report.record("api_hosts")


def _sync_endpoints(session: Any, api_row: Any, api: Any, report: SyncReport) -> None:
    for endpoint in api.endpoints:
        style, basis = pagination_of(endpoint)
        row = _upsert(
            session, Endpoint,
            {"api_id": api_row.id, "endpoint_key": endpoint.id},
            {
                "method": endpoint.operation.method,
                "path": endpoint.operation.path,
                "protocol": protocol_of(endpoint),
                "summary": endpoint.operation.summary,
                # NULL means unknown, which is not "no pagination".
                "pagination_style": None if style == "unknown" else style,
                "pagination_basis": basis,
                "response_formats": response_formats(endpoint),
                "enabled": endpoint.runtime.enabled,
                "updated_at": datetime.now(UTC),
            },
        )
        report.record("endpoints")
        for parameter in endpoint.parameters:
            required = parameter.required
            _upsert(
                session, EndpointParameter,
                {"endpoint_id": row.id, "name": parameter.name},
                {
                    "location": None if _unknown(parameter.location) else str(parameter.location),
                    "type": None if _unknown(parameter.type) else str(parameter.type),
                    # Three states, not two: unknown stays NULL.
                    "required": None if _unknown(required) else bool(required),
                    "basis": None,
                },
            )
            report.record("parameters")


def _unknown(value: Any) -> bool:
    return value is None or str(value) == "unknown"


# ---------------------------------------------------------------------------
# Profiles, connections, projects
# ---------------------------------------------------------------------------


def _sync_profiles(
    session: Any, root: Path, workspace: Any, secrets: dict[str, Any],
    apis: dict[str, Any], report: SyncReport,
) -> dict[str, Any]:
    loaded = profiles_mod.load_profiles(root)
    report.errors.extend(f"profiles: {e}" for e in loaded.errors)
    rows: dict[str, Any] = {}
    for profile in loaded.profiles:
        bound = apis.get(profile.bound_api) if profile.bound_api else None
        rows[profile.id] = _upsert(
            session, Profile,
            {"workspace_id": workspace.id, "profile_key": profile.id},
            {
                "name": profile.name,
                "type": str(profile.type),
                "category": str(profile.category),
                "bound_api_id": getattr(bound, "id", None),
                "secret_ref_id": getattr(
                    _reference(session, workspace, secrets, profile.secret_ref),
                    "id", None,
                ),
                "created_at": profile.created_at,
            },
        )
        report.record("profiles")
    return rows


def _sync_connections(
    session: Any, root: Path, workspace: Any, report: SyncReport,
) -> dict[str, Any]:
    """Source connections, and the datasets on each.

    Datasets are synced here rather than in a pass of their own because they are
    reached through their connection: the natural key is (connection, slug), so
    there is no point at which a dataset row exists without one.
    """
    loaded = connections_mod.load_connections(root)
    report.errors.extend(f"connections: {e}" for e in loaded.errors)
    rows: dict[str, Any] = {}
    for connection in loaded.connections:
        row = _upsert(
            session, Connection,
            {"workspace_id": workspace.id, "connection_key": connection.id},
            {
                "name": connection.name,
                "direction": connection.direction,
                "type": connection.type,
                # Connection metadata, and the credential named by reference —
                # which is what the file holds, and all it can hold.
                "config": dict(connection.config),
                "secret_ref": connection.secret_ref,
                "created_at": connection.created_at,
            },
        )
        rows[connection.id] = row
        report.record("connections")

        for dataset in datasets_mod.datasets_on_connection(root, connection.id):
            _upsert(
                session, SourceDataset,
                {"connection_id": row.id, "dataset_key": dataset.id},
                {
                    "name": dataset.name,
                    "sql": dataset.sql,
                    "description": dataset.description,
                    "created_at": dataset.created_at,
                },
            )
            report.record("datasets")

    # A dataset whose connection is gone cannot be reached by the loop above, so
    # the errors from the dataset directory are reported here rather than lost.
    report.errors.extend(
        f"datasets: {e}" for e in datasets_mod.load_datasets(root).errors
    )
    return rows


def _sync_projects(
    session: Any, root: Path, workspace: Any, apis: dict[str, Any],
    destinations: dict[str, Any], report: SyncReport,
) -> dict[str, Any]:
    rows: dict[str, Any] = {}
    for project_key in projects_mod.project_ids(root):
        try:
            project = projects_mod.load_project(root, project_key)
        except projects_mod.ProjectError as exc:
            report.errors.append(f"{project_key}: {exc}")
            continue

        row = _upsert(
            session, Project,
            {"workspace_id": workspace.id, "project_key": project.id},
            {
                "name": project.name,
                "status": project.status,
                "description": project.description,
                "tags": list(project.tags),
                "created_at": project.created_at,
                "updated_at": project.updated_at,
            },
        )
        rows[project.id] = row
        report.record("projects")

        for member in project.members:
            api_row = apis.get(member.api)
            _upsert(
                session, ProjectApi,
                {"project_id": row.id, "api_key": member.api},
                # NULL when the API has left the corpus: a dangling reference is
                # a state to render, not a row to drop.
                {"api_id": getattr(api_row, "id", None), "added_at": member.added_at},
            )
            report.record("project_apis")

        for reference in project.destinations:
            destination = destinations.get(reference.destination)
            _upsert(
                session, ProjectDestination,
                {"project_id": row.id, "destination_key": reference.destination},
                {
                    "destination_id": getattr(destination, "id", None),
                    "added_at": reference.added_at,
                },
            )
            report.record("project_destinations")

        loaded = projects_mod.load_requests(root, project_key)
        report.errors.extend(f"{project_key}: {e}" for e in loaded.errors)
        requests: dict[str, Any] = {}
        for request in loaded.requests:
            api_row = apis.get(request.api_id)
            endpoint_row = _endpoint_row(session, api_row, request.endpoint_id)
            requests[request.id] = _upsert(
                session, SavedRequest,
                {"project_id": row.id, "request_key": request.id},
                {
                    "name": request.name,
                    "api_key": request.api_id,
                    "endpoint_key": request.endpoint_id,
                    "endpoint_id": getattr(endpoint_row, "id", None),
                    "parameters": dict(request.parameters),
                    "headers": dict(request.headers),
                    "accept": request.accept,
                    "created_at": request.created_at,
                    "updated_at": request.updated_at,
                },
            )
            report.record("saved_requests")

        plans = projects_mod.load_plans(root, project_key)
        report.errors.extend(f"{project_key}: {e}" for e in plans.errors)
        for plan in plans.plans:
            _upsert(
                session, Plan,
                {"project_id": row.id, "plan_key": plan.id},
                {
                    "name": plan.name,
                    "saved_request_id": getattr(
                        requests.get(plan.saved_request_id), "id", None
                    ),
                    "destination_id": getattr(
                        destinations.get(plan.destination_id or ""), "id", None
                    ),
                    "record_path": plan.record_path,
                    "destination_table": plan.destination_table,
                    "created_at": plan.created_at,
                },
            )
            report.record("plans")

    return rows


def _endpoint_row(session: Any, api_row: Any, endpoint_key: str):
    if api_row is None:
        return None
    from sqlalchemy import select  # noqa: PLC0415

    return session.execute(
        select(Endpoint).filter_by(api_id=api_row.id, endpoint_key=endpoint_key)
    ).scalar_one_or_none()


# ---------------------------------------------------------------------------
# Evidence
# ---------------------------------------------------------------------------


def _run_status(manifest: dict[str, Any]) -> str:
    """How a run ended, from what the manifest actually records.

    Three answers, and the middle one is the reason this is a function rather
    than a column default:

    ``failed``
        No ``finished_at``. The recorder writes that field last, so its absence
        means the process did not reach the end — a crash, a kill, a machine
        that went away.
    ``cancelled``
        ``aborted``. The budget was exhausted and the run stopped early. **Not a
        failure**: it is the safety mechanism working, and Proposal 0005 makes
        the same distinction one level down so that a budget stop does not read
        as an API error.
    ``succeeded``
        The run did its job. Whether the API answered usefully is a different
        question, and it is answered by ``observation.outcome`` — a run that
        recorded four refusals still ran.

    Runs written before ``aborted`` existed have no such key, and read as
    ``succeeded`` if they finished. That is the same answer they had before this
    function existed, so nothing is retroactively claimed.
    """
    if not manifest.get("finished_at"):
        return "failed"
    if manifest.get("aborted"):
        return "cancelled"
    return "succeeded"


def _sync_runs(
    session: Any, root: Path, workspace: Any, apis: dict[str, Any], report: SyncReport
) -> None:
    """Runs and their observations. Already-synced runs are skipped.

    A run directory never changes once written, so re-reading one would be work
    with no possible new answer — and a sync that got slower with every
    execution would stop being run at all.
    """
    from sqlalchemy import select  # noqa: PLC0415

    evidence = root / "evidence"
    if not evidence.exists():
        return

    known = {
        (api_key, run_key)
        for api_key, run_key in session.execute(
            select(Run.api_key, Run.run_key).filter_by(workspace_id=workspace.id)
        ).all()
    }

    for directory in sorted(p for p in evidence.iterdir() if p.is_dir()):
        api_key = directory.name
        api_row = apis.get(api_key)
        for run_dir in evidence_mod.run_dirs(root, api_key):
            if (api_key, run_dir.name) in known:
                report.skipped_runs += 1
                continue

            manifest = evidence_mod.read_manifest(run_dir)
            bench = manifest.get("bench") or {}
            origin = bench.get("origin") or {}
            run_row = Run(
                workspace_id=workspace.id,
                api_id=getattr(api_row, "id", None),
                api_key=api_key,
                project_key=origin.get("project"),
                saved_request_key=origin.get("saved_request"),
                run_key=run_dir.name,
                dry_run=bool(bench.get("dry_run", False)),
                status=_run_status(manifest),
                # Nothing schedules a run yet, and every run in the evidence
                # tree was started by a person at a terminal or a browser. Said
                # explicitly rather than left to the column default, for the
                # same reason `status` is.
                trigger="manual",
                request_count=int(manifest.get("request_count") or 0),
                started_at=_iso(manifest.get("started_at")),
                finished_at=_iso(manifest.get("finished_at")),
            )
            session.add(run_row)
            session.flush()
            report.record("runs")

            for observation in evidence_mod.read_observations(run_dir):
                session.add(Observation(
                    run_id=run_row.id,
                    endpoint_key=observation.get("endpoint_id"),
                    experiment=observation.get("experiment"),
                    outcome=observation.get("status"),
                    findings=observation.get("findings"),
                ))
                report.record("observations")

    # Attribution, once the projects are in: a run names its project by slug,
    # and the row points at it when that project still exists.
    session.flush()
    for run_row in session.execute(
        select(Run).filter_by(workspace_id=workspace.id)
    ).scalars():
        if run_row.project_key and run_row.project_id is None:
            project = session.execute(
                select(Project).filter_by(
                    workspace_id=workspace.id, project_key=run_row.project_key
                )
            ).scalar_one_or_none()
            run_row.project_id = getattr(project, "id", None)


__all__ = ["SyncReport", "sync_workspace"]
