"""Reading and writing projects. The rows are the registry.

Until Proposal 0013 step 3 this module scanned ``projects/<id>/`` and the
database mirrored it. Now the rows are the record: a project, the APIs and
destinations it references, the requests somebody saved in it and the plans
built on those. This is the bulk of what a person makes here, and the place
"who changed this" is asked most often -- which is why every write is
attributed in the same transaction as the change.

The layout it replaces, kept because adoption reads it and an export writes
it (0010 step 5)::

    projects/<project>/project.yaml + requests/<id>.yaml + plans/<id>.yaml

**What a project holds is still only references.** Every API named is a
reference to ``corpus/<api>/``, which owns the base URL, the allowlist, the
budget, the auth block, the endpoints and the targets. Nothing about an API is
copied into a project, so the same API belongs to any number of projects and
they cannot disagree about what it is. The rows keep the string a reference
*says* beside the id the database resolved it to, so a reference whose target
has left the corpus is a state to render rather than a row to drop.

**Deleting a project takes its requests and plans**, which were always its
own, and leaves ``evidence/`` untouched: a run is a record of bytes that were
actually sent, and deleting whoever asked cannot make that un-happen.

Every function takes a :class:`~lab.db.records.Records` and opens its own
transaction. SQLAlchemy is imported inside the functions: the model imports
without a database.
"""

from __future__ import annotations

import logging
from contextlib import suppress
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import yaml

from lab.db.records import Records
from lab.projects.model import (
    DateWindow,
    DestinationRef,
    IngestionPlan,
    Membership,
    Project,
    SavedRequest,
    slugify,
)

log = logging.getLogger("lab.projects")

#: Where the files were, and where an export goes. Adoption reads from here.
PROJECTS_DIRNAME = "projects"
PROJECT_FILENAME = "project.yaml"
REQUESTS_DIRNAME = "requests"
PLANS_DIRNAME = "plans"

#: Ids are derived from names, and a name can be anything. Bound the result so a
#: pathological name cannot produce a key -- or, on export, a path -- that
#: something refuses.
MAX_ID_LENGTH = 64
#: Suffixes tried before a derived id is given up on.
MAX_ID_ATTEMPTS = 1000

#: The `app_setting` entity under which adoption is recorded. One marker for
#: the whole tree: a project, its requests and its plans arrive together or
#: not at all.
ENTITY = "project"

EXPORT_ONLY = """\
# EXPORT ONLY. The database is the record (Proposal 0013); this file is what
# it said when it was written, and nothing reads it back.
#"""

PROJECT_HEADER = f"""\
# A project: one investigation's organisation. Created through Forge API.
#
{EXPORT_ONLY}
# This file holds membership and nothing else. Every API named here is a
# REFERENCE to corpus/<api>/, which owns the base URL, the host allowlist, the
# budget, the auth block, the endpoints and the targets. Nothing about an API is
# copied into a project, so the same API can belong to any number of projects
# and they cannot disagree about what it is.
"""

REQUEST_HEADER = f"""\
# A saved request: one question a person wants to ask an endpoint.
#
{EXPORT_ONLY}
# This is the planner's `caller` layer, persisted -- the top of
#
#     spec_default < bench.yaml < target < endpoint runtime < caller
#
# so it holds ONLY what was overridden. `parameters: {{}}` is valid and common:
# whatever bench.yaml already pins is inherited rather than copied, and stays
# correct when that default is corrected.
#
# It does not hold the method, the path, the URL, the base URL, the parameter
# schema, the constraints, the target definition, a secret reference or a
# secret. Those belong to the API. It also cannot hold allow_evaluation: that is
# a per-act safety decision, and a persisted one would be a permanent bypass.
"""

PLAN_HEADER = f"""\
# A sync: a source, a destination, and the dataset a person chose.
#
{EXPORT_ONLY}
# Two references and one decision. `saved_request_id` points at a request in
# this project; `destination_id` points at a workspace connection that writes.
# Neither configuration is copied here -- no account, no warehouse, no
# credential, and no field one could occupy.
#
# `record_path` is what the USER confirmed, not what Forge API concluded.
# Phases 3.2-3.7 established that structure, documentation, repetition,
# containment and identifier evidence together still do not decide which record
# candidate someone wants.
#
# There is no schedule, no write mode and no run history: this plan is not
# executable, by design.
"""


class ProjectError(RuntimeError):
    """A project operation that cannot be satisfied, stated readably."""


# ---------------------------------------------------------------------------
# Paths — where an export goes, and where adoption reads
# ---------------------------------------------------------------------------


def projects_root(root: Path) -> Path:
    return root / PROJECTS_DIRNAME


def project_dir(root: Path, project_id: str) -> Path:
    return projects_root(root) / project_id


def requests_dir(root: Path, project_id: str) -> Path:
    return project_dir(root, project_id) / REQUESTS_DIRNAME


def plans_dir(root: Path, project_id: str) -> Path:
    return project_dir(root, project_id) / PLANS_DIRNAME


def _check_id(candidate: str, *, label: str) -> str:
    """Refuse an id that is not a plain slug.

    Ids reach this module from URL paths. A key is not a path any more, but an
    export is, and one rule at the boundary beats two.
    """
    if not candidate or candidate != slugify(candidate) or len(candidate) > MAX_ID_LENGTH:
        raise ProjectError(f"invalid {label} id {candidate!r}")
    return candidate


def _unique_id(base: str, taken: set[str]) -> str:
    """``base``, or ``base-2``, ``base-3``… Never an id already in use.

    Suffixing rather than overwriting: two saved requests with the same name are
    a normal thing to want, and silently replacing the first would delete
    somebody's work to save them a decision.
    """
    if base not in taken:
        return base
    for n in range(2, MAX_ID_ATTEMPTS):
        candidate = f"{base}-{n}"
        if candidate not in taken:
            return candidate
    raise ProjectError(f"could not derive a free id from {base!r}")


# ---------------------------------------------------------------------------
# Serialising — the export form. Nothing reads it back.
# ---------------------------------------------------------------------------


def _plain(value: Any) -> Any:
    """A pydantic value as YAML-safe primitives, timestamps as ISO strings."""
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, dict):
        return {k: _plain(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_plain(v) for v in value]
    return value


def _aware(value: datetime | None) -> datetime:
    """SQLite hands a timezone-aware column back naive. It was written as UTC."""
    if value is None:
        return datetime.now(UTC)
    return value if value.tzinfo is not None else value.replace(tzinfo=UTC)


def _dump(header: str, payload: dict[str, Any]) -> str:
    body = yaml.safe_dump(
        _plain(payload), sort_keys=False, allow_unicode=True, default_flow_style=False
    )
    return f"{header}\n{body}"


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def dump_project(project: Project) -> str:
    return _dump(PROJECT_HEADER, project.model_dump(mode="python"))


def dump_request(request: SavedRequest) -> str:
    return _dump(REQUEST_HEADER, request.model_dump(mode="python"))


def dump_plan(plan: IngestionPlan) -> str:
    return _dump(PLAN_HEADER, plan.model_dump(mode="python"))


#: Files an operating system leaves in a directory without being asked.
#: Removing them is not the same as removing somebody's work. Kept here
#: because the corpus writer next door has the same problem with the same
#: files, and one list beats two.
OS_LITTER: frozenset[str] = frozenset({".DS_Store", "Thumbs.db", "desktop.ini"})


def _clear_os_litter(directory: Path) -> None:
    for path in directory.iterdir():
        if path.name in OS_LITTER and path.is_file():
            path.unlink()


# ---------------------------------------------------------------------------
# Rows in, models out
# ---------------------------------------------------------------------------


def _project_model(row: Any) -> Project:
    return Project(
        id=row.project_key,
        name=row.name,
        status=row.status,
        description=row.description,
        tags=tuple(row.tags or ()),
        notes=row.notes,
        members=tuple(
            Membership(api=m.api_key, added_at=_aware(m.added_at), notes=m.notes)
            for m in sorted(row.apis, key=lambda m: (m.added_at, m.api_key))
        ),
        destinations=tuple(
            DestinationRef(
                destination=d.destination_key, added_at=_aware(d.added_at), notes=d.notes
            )
            for d in sorted(row.destinations, key=lambda d: (d.added_at, d.destination_key))
        ),
        source=row.source_connection_key,
        created_at=_aware(row.created_at),
        updated_at=_aware(row.updated_at),
    )


def _project_values(project: Project) -> dict[str, Any]:
    return {
        "name": project.name,
        "status": project.status,
        "description": project.description,
        "tags": list(project.tags),
        "notes": project.notes,
        "source_connection_key": project.source,
        "created_at": project.created_at,
        "updated_at": project.updated_at,
    }


def _request_model(row: Any) -> SavedRequest:
    window = row.date_window or {}
    return SavedRequest(
        id=row.request_key,
        name=row.name,
        description=row.description,
        api_id=row.api_key,
        endpoint_id=row.endpoint_key,
        target_id=row.target_key,
        parameters=dict(row.parameters or {}),
        headers=dict(row.headers or {}),
        accept=row.accept,
        body=row.body,
        date_window=DateWindow(start=window.get("start"), end=window.get("end")),
        experiments=tuple(row.experiments or ()),
        experiment_config=dict(row.experiment_config or {}),
        auth_profile_id=row.auth_profile_key,
        connection_id=row.connection_key,
        created_at=_aware(row.created_at),
        updated_at=_aware(row.updated_at),
    )


def _request_values(request: SavedRequest) -> dict[str, Any]:
    return {
        "name": request.name,
        "description": request.description,
        "api_key": request.api_id,
        "endpoint_key": request.endpoint_id,
        "target_key": request.target_id,
        "auth_profile_key": request.auth_profile_id,
        "connection_key": request.connection_id,
        "parameters": dict(request.parameters),
        "headers": dict(request.headers),
        "accept": request.accept,
        "body": request.body,
        "date_window": {"start": request.date_window.start, "end": request.date_window.end},
        "experiments": list(request.experiments),
        "experiment_config": _plain(dict(request.experiment_config)),
        "created_at": request.created_at,
        "updated_at": request.updated_at,
    }


def _plan_model(row: Any) -> IngestionPlan:
    return IngestionPlan(
        id=row.plan_key,
        name=row.name,
        description=row.description,
        saved_request_id=row.saved_request_key,
        destination_id=row.destination_key,
        record_path=row.record_path,
        destination_table=row.destination_table,
        notes=row.notes,
        created_at=_aware(row.created_at),
        updated_at=_aware(row.updated_at),
    )


def _plan_values(plan: IngestionPlan) -> dict[str, Any]:
    return {
        "name": plan.name,
        "description": plan.description,
        "saved_request_key": plan.saved_request_id,
        "destination_key": plan.destination_id,
        "record_path": plan.record_path,
        "destination_table": plan.destination_table,
        "notes": plan.notes,
        "created_at": plan.created_at,
        "updated_at": plan.updated_at,
    }


def _audited(model: Any) -> dict[str, Any]:
    return _plain(model.model_dump(mode="python", exclude={"created_at", "updated_at"}))


# ---------------------------------------------------------------------------
# Finding rows, and resolving what a reference names
# ---------------------------------------------------------------------------


def _find_project(session: Any, workspace_id: int, key: str) -> Any:
    from sqlalchemy import select  # noqa: PLC0415

    from lab.db.models import Project as Row  # noqa: PLC0415

    return session.execute(
        select(Row).filter_by(workspace_id=workspace_id, project_key=key)
    ).scalar_one_or_none()


def _project_or_refuse(session: Any, workspace_id: int, key: str) -> Any:
    row = _find_project(session, workspace_id, _check_id(key, label="project"))
    if row is None:
        from sqlalchemy import select  # noqa: PLC0415

        from lab.db.models import Project as Row  # noqa: PLC0415

        known = ", ".join(sorted(session.execute(
            select(Row.project_key).filter_by(workspace_id=workspace_id)
        ).scalars())) or "none"
        raise ProjectError(f"unknown project {key!r}; known: {known}")
    return row


def _find_request(session: Any, project_row: Any, key: str) -> Any:
    from sqlalchemy import select  # noqa: PLC0415

    from lab.db.models import SavedRequest as Row  # noqa: PLC0415

    return session.execute(
        select(Row).filter_by(project_id=project_row.id, request_key=key)
    ).scalar_one_or_none()


def _find_plan(session: Any, project_row: Any, key: str) -> Any:
    from sqlalchemy import select  # noqa: PLC0415

    from lab.db.models import Plan as Row  # noqa: PLC0415

    return session.execute(
        select(Row).filter_by(project_id=project_row.id, plan_key=key)
    ).scalar_one_or_none()


def _api_id(session: Any, workspace_id: int, api_key: str | None) -> int | None:
    if not api_key:
        return None
    from sqlalchemy import select  # noqa: PLC0415

    from lab.db.models import Api  # noqa: PLC0415

    return session.execute(
        select(Api.id).filter_by(workspace_id=workspace_id, api_key=api_key)
    ).scalar_one_or_none()


def _connection_id(session: Any, workspace_id: int, key: str | None) -> int | None:
    if not key:
        return None
    from sqlalchemy import select  # noqa: PLC0415

    from lab.db.models import Connection  # noqa: PLC0415

    return session.execute(
        select(Connection.id).filter_by(workspace_id=workspace_id, connection_key=key)
    ).scalar_one_or_none()


def _profile_id(session: Any, workspace_id: int, key: str | None) -> int | None:
    if not key:
        return None
    from sqlalchemy import select  # noqa: PLC0415

    from lab.db.models import Profile  # noqa: PLC0415

    return session.execute(
        select(Profile.id).filter_by(workspace_id=workspace_id, profile_key=key)
    ).scalar_one_or_none()


def _endpoint_id(session: Any, api_row_id: int | None, endpoint_key: str) -> int | None:
    if api_row_id is None:
        return None
    from sqlalchemy import select  # noqa: PLC0415

    from lab.db.models import Endpoint  # noqa: PLC0415

    return session.execute(
        select(Endpoint.id).filter_by(api_id=api_row_id, endpoint_key=endpoint_key)
    ).scalar_one_or_none()


def _resolve_request(session: Any, workspace_id: int, row: Any, request: SavedRequest) -> None:
    for name, value in _request_values(request).items():
        setattr(row, name, value)
    api_row_id = _api_id(session, workspace_id, request.api_id)
    row.endpoint_id = _endpoint_id(session, api_row_id, request.endpoint_id)
    row.auth_profile_id = _profile_id(session, workspace_id, request.auth_profile_id)
    row.connection_id = _connection_id(session, workspace_id, request.connection_id)


def _resolve_plan(session: Any, workspace_id: int, row: Any, plan: IngestionPlan,
                  project_row: Any) -> None:
    for name, value in _plan_values(plan).items():
        setattr(row, name, value)
    source = _find_request(session, project_row, plan.saved_request_id)
    row.saved_request_id = getattr(source, "id", None)
    row.destination_id = _connection_id(session, workspace_id, plan.destination_id)


# ---------------------------------------------------------------------------
# Reading
# ---------------------------------------------------------------------------


def project_ids(records: Records) -> list[str]:
    """Every project in the workspace."""
    from sqlalchemy import select  # noqa: PLC0415

    from lab.db.models import Project as Row  # noqa: PLC0415

    with records.session() as session:
        return sorted(session.execute(
            select(Row.project_key).filter_by(workspace_id=records.workspace_id)
        ).scalars())


def load_project(records: Records, project_id: str) -> Project:
    with records.session() as session:
        return _project_model(
            _project_or_refuse(session, records.workspace_id, project_id)
        )


@dataclass(frozen=True)
class LoadedRequests:
    """Saved requests, plus whatever could not be read. Empty errors, since rows."""

    requests: tuple[SavedRequest, ...] = ()
    errors: tuple[str, ...] = ()


def load_requests(records: Records, project_id: str) -> LoadedRequests:
    from sqlalchemy import select  # noqa: PLC0415

    from lab.db.models import SavedRequest as Row  # noqa: PLC0415

    with records.session() as session:
        project = _project_or_refuse(session, records.workspace_id, project_id)
        rows = session.execute(
            select(Row).filter_by(project_id=project.id)
            .order_by(Row.created_at, Row.request_key)
        ).scalars().all()
        return LoadedRequests(requests=tuple(_request_model(r) for r in rows))


def load_request(records: Records, project_id: str, request_id: str) -> SavedRequest:
    _check_id(request_id, label="saved request")
    with records.session() as session:
        project = _project_or_refuse(session, records.workspace_id, project_id)
        row = _find_request(session, project, request_id)
        if row is None:
            raise ProjectError(
                f"project {project_id!r} has no saved request {request_id!r}"
            )
        return _request_model(row)


@dataclass(frozen=True)
class LoadedPlans:
    """Ingestion plans, plus whatever could not be read. Empty errors, since rows."""

    plans: tuple[IngestionPlan, ...] = ()
    errors: tuple[str, ...] = ()


def load_plans(records: Records, project_id: str) -> LoadedPlans:
    from sqlalchemy import select  # noqa: PLC0415

    from lab.db.models import Plan as Row  # noqa: PLC0415

    with records.session() as session:
        project = _project_or_refuse(session, records.workspace_id, project_id)
        rows = session.execute(
            select(Row).filter_by(project_id=project.id)
            .order_by(Row.created_at, Row.plan_key)
        ).scalars().all()
        return LoadedPlans(plans=tuple(_plan_model(r) for r in rows))


def load_plan(records: Records, project_id: str, plan_id: str) -> IngestionPlan:
    _check_id(plan_id, label="sync")
    with records.session() as session:
        project = _project_or_refuse(session, records.workspace_id, project_id)
        row = _find_plan(session, project, plan_id)
        if row is None:
            raise ProjectError(
                f"project {project_id!r} has no sync {plan_id!r}"
            )
        return _plan_model(row)


# ---------------------------------------------------------------------------
# Writing
# ---------------------------------------------------------------------------


def create_project(
    records: Records,
    name: str,
    *,
    description: str | None = None,
    tags: tuple[str, ...] | list[str] | None = None,
    notes: str | None = None,
    actor_key: str | None = None,
) -> Project:
    """A new project. Refuses to reuse an existing id.

    An id collision raises rather than suffixing, unlike a saved request:
    creating a project is a deliberate, infrequent act, and "My API Tests" and
    "my-api-tests-2" sitting side by side is far more likely to be a mistake
    than an intention.
    """
    from sqlalchemy.exc import IntegrityError  # noqa: PLC0415

    from lab.db.audit import CREATED, record_change, resolve_user_id  # noqa: PLC0415
    from lab.db.models import Project as Row  # noqa: PLC0415

    if not name.strip():
        raise ProjectError("a project needs a name")
    key = _check_id(slugify(name)[:MAX_ID_LENGTH], label="project")
    project = Project(
        id=key,
        name=name.strip(),
        description=(description or "").strip() or None,
        tags=tuple(tags or ()),
        notes=notes,
    )
    try:
        with records.session() as session:
            if _find_project(session, records.workspace_id, key) is not None:
                raise ProjectError(f"a project with id {key!r} already exists")
            actor = resolve_user_id(session, actor_key)
            row = Row(
                workspace_id=records.workspace_id, project_key=key,
                created_by_id=actor, updated_by_id=actor, **_project_values(project),
            )
            session.add(row)
            session.flush()
            record_change(
                session, workspace_id=records.workspace_id, object_type=ENTITY,
                action=CREATED, actor_user_id=actor, actor_key=actor_key,
                object_id=row.id, object_key=key, after=_audited(project),
            )
    except IntegrityError as exc:
        raise ProjectError(f"a project with id {key!r} already exists") from exc
    return project


def save_project(
    records: Records, project: Project, *, actor_key: str | None = None
) -> Project:
    """Write a project back: its own fields, its members and its destinations.

    The membership lists are replaced rather than merged, because the model is
    what the caller decided and a merge would make a removal impossible to
    express. The rows for references that survive keep their ``added_at``,
    which is what the model carries.
    """
    from lab.db.audit import (  # noqa: PLC0415
        UPDATED,
        changed_fields,
        record_change,
        resolve_user_id,
    )
    from lab.db.models import ProjectApi, ProjectDestination  # noqa: PLC0415

    with records.session() as session:
        row = _project_or_refuse(session, records.workspace_id, project.id)
        before = _audited(_project_model(row))
        for name, value in _project_values(project).items():
            setattr(row, name, value)

        wanted = {m.api: m for m in project.members}
        for existing in list(row.apis):
            if existing.api_key not in wanted:
                session.delete(existing)
            else:
                member = wanted.pop(existing.api_key)
                existing.added_at = member.added_at
                existing.notes = member.notes
                existing.api_id = _api_id(session, records.workspace_id, member.api)
        for member in wanted.values():
            session.add(ProjectApi(
                project_id=row.id, api_key=member.api, added_at=member.added_at,
                notes=member.notes,
                api_id=_api_id(session, records.workspace_id, member.api),
            ))

        chosen = {d.destination: d for d in project.destinations}
        for existing in list(row.destinations):
            if existing.destination_key not in chosen:
                session.delete(existing)
            else:
                reference = chosen.pop(existing.destination_key)
                existing.added_at = reference.added_at
                existing.notes = reference.notes
                existing.destination_id = _connection_id(
                    session, records.workspace_id, reference.destination
                )
        for reference in chosen.values():
            session.add(ProjectDestination(
                project_id=row.id, destination_key=reference.destination,
                added_at=reference.added_at, notes=reference.notes,
                destination_id=_connection_id(
                    session, records.workspace_id, reference.destination
                ),
            ))
        row.source_connection_id = _connection_id(
            session, records.workspace_id, project.source
        )

        actor = resolve_user_id(session, actor_key)
        row.updated_by_id = actor
        session.flush()
        after = _audited(project)
        if changed_fields(before, after):
            record_change(
                session, workspace_id=records.workspace_id, object_type=ENTITY,
                action=UPDATED, actor_user_id=actor, actor_key=actor_key,
                object_id=row.id, object_key=project.id, before=before, after=after,
            )
    return project


def delete_project(
    records: Records, project_id: str, *, actor_key: str | None = None
) -> None:
    """Remove a project: its memberships, its saved requests and its plans.

    What it deliberately does not touch is ``evidence/``. A run is a record of
    something that actually happened -- bytes that were actually sent and
    actually came back -- and the project is only who asked for it. Deleting the
    asker cannot make the request un-happen, and an instrument that erased its own
    observations because somebody tidied a list would be worth very little.

    Those runs become unattributed, which the interface renders as ``unknown``
    rather than as "nobody": the origin they carry names a project that is gone,
    and that is a true statement about the past.
    """
    from lab.db.audit import DELETED, record_change, resolve_user_id  # noqa: PLC0415

    with records.session() as session:
        row = _project_or_refuse(session, records.workspace_id, project_id)
        before = _audited(_project_model(row))
        actor = resolve_user_id(session, actor_key)
        record_change(
            session, workspace_id=records.workspace_id, object_type=ENTITY,
            action=DELETED, actor_user_id=actor, actor_key=actor_key,
            object_id=row.id, object_key=project_id, before=before,
        )
        session.delete(row)
        session.flush()


def add_member(
    records: Records, project_id: str, api_id: str, *, actor_key: str | None = None
) -> Project:
    """Add an API to a project. Idempotent, and never a copy.

    Whether ``api_id`` exists in the corpus is not checked here. A project may
    legitimately outlive an API's presence -- and reporting a dangling reference
    as ``missing`` is the interface's job, which it can only do if the reference
    is allowed to exist.
    """
    project = load_project(records, project_id)
    return save_project(records, project.with_member(api_id), actor_key=actor_key)


def remove_member(
    records: Records, project_id: str, api_id: str, *, actor_key: str | None = None
) -> Project:
    project = load_project(records, project_id)
    if not project.has(api_id):
        raise ProjectError(f"{api_id!r} is not a member of project {project_id!r}")
    return save_project(records, project.without_member(api_id), actor_key=actor_key)


def add_destination(
    records: Records, project_id: str, destination_id: str, *,
    actor_key: str | None = None,
) -> Project:
    """Associate a workspace destination with a project. Idempotent, never a copy.

    Whether ``destination_id`` exists is not checked here, for the reason
    :func:`add_member` does not check an api_id: a dangling reference is a state
    the interface renders, and it can only do that if the reference may exist.
    """
    project = load_project(records, project_id)
    try:
        widened = project.with_destination(destination_id)
    except ValueError as exc:
        raise ProjectError(str(exc)) from exc
    return save_project(records, widened, actor_key=actor_key)


def set_source(
    records: Records, project_id: str, connection_id: str | None, *,
    actor_key: str | None = None,
) -> Project:
    """Point a project at the connection it reads from, or at nothing.

    At most one (Proposal 0018 §3.3), so setting is replacing. Not checked
    here for the reason :func:`add_destination` does not check: a dangling
    reference is a state the interface renders.
    """
    project = load_project(records, project_id)
    return save_project(records, project.with_source(connection_id), actor_key=actor_key)


def remove_destination(
    records: Records, project_id: str, destination_id: str, *,
    actor_key: str | None = None,
) -> Project:
    project = load_project(records, project_id)
    if not project.has_destination(destination_id):
        raise ProjectError(
            f"{destination_id!r} is not a destination of project {project_id!r}"
        )
    return save_project(
        records, project.without_destination(destination_id), actor_key=actor_key
    )


def create_request(
    records: Records, project_id: str, request: SavedRequest, *,
    actor_key: str | None = None,
) -> SavedRequest:
    """Persist a new saved request, deriving a free id from its name."""
    from sqlalchemy import select  # noqa: PLC0415

    from lab.db.audit import CREATED, record_change, resolve_user_id  # noqa: PLC0415
    from lab.db.models import SavedRequest as Row  # noqa: PLC0415

    with records.session() as session:
        project = _project_or_refuse(session, records.workspace_id, project_id)
        taken = set(session.execute(
            select(Row.request_key).filter_by(project_id=project.id)
        ).scalars())
        key = _check_id(
            _unique_id(slugify(request.name)[:MAX_ID_LENGTH], taken),
            label="saved request",
        )
        stored = request.model_copy(update={"id": key})
        actor = resolve_user_id(session, actor_key)
        row = Row(
            project_id=project.id, request_key=key,
            created_by_id=actor, updated_by_id=actor,
        )
        _resolve_request(session, records.workspace_id, row, stored)
        session.add(row)
        session.flush()
        record_change(
            session, workspace_id=records.workspace_id, object_type="saved_request",
            action=CREATED, actor_user_id=actor, actor_key=actor_key,
            object_id=row.id, object_key=f"{project_id}/{key}", after=_audited(stored),
        )
    return stored


def update_request(
    records: Records, project_id: str, request: SavedRequest, *,
    actor_key: str | None = None,
) -> SavedRequest:
    """Overwrite an existing saved request in place.

    Editing a saved request cannot disturb a single recorded run. A run stores
    the request it actually sent, in its own evidence directory; the origin it
    records is provenance of intent, never a pointer dereferenced to reconstruct
    what happened.
    """
    from lab.db.audit import (  # noqa: PLC0415
        UPDATED,
        changed_fields,
        record_change,
        resolve_user_id,
    )

    key = _check_id(request.id, label="saved request")
    with records.session() as session:
        project = _project_or_refuse(session, records.workspace_id, project_id)
        row = _find_request(session, project, key)
        if row is None:
            raise ProjectError(
                f"project {project_id!r} has no saved request {request.id!r}"
            )
        before = _audited(_request_model(row))
        _resolve_request(session, records.workspace_id, row, request)
        actor = resolve_user_id(session, actor_key)
        row.updated_by_id = actor
        session.flush()
        after = _audited(request)
        if changed_fields(before, after):
            record_change(
                session, workspace_id=records.workspace_id,
                object_type="saved_request", action=UPDATED, actor_user_id=actor,
                actor_key=actor_key, object_id=row.id,
                object_key=f"{project_id}/{key}", before=before, after=after,
            )
    return request


def delete_request(
    records: Records, project_id: str, request_id: str, *, actor_key: str | None = None
) -> None:
    from lab.db.audit import DELETED, record_change, resolve_user_id  # noqa: PLC0415

    key = _check_id(request_id, label="saved request")
    with records.session() as session:
        project = _project_or_refuse(session, records.workspace_id, project_id)
        row = _find_request(session, project, key)
        if row is None:
            raise ProjectError(
                f"project {project_id!r} has no saved request {request_id!r}"
            )
        before = _audited(_request_model(row))
        actor = resolve_user_id(session, actor_key)
        record_change(
            session, workspace_id=records.workspace_id, object_type="saved_request",
            action=DELETED, actor_user_id=actor, actor_key=actor_key,
            object_id=row.id, object_key=f"{project_id}/{key}", before=before,
        )
        session.delete(row)
        session.flush()


def create_plan(
    records: Records, project_id: str, plan: IngestionPlan, *,
    actor_key: str | None = None,
) -> IngestionPlan:
    """Persist a new plan, deriving a free id from its name.

    Suffixes rather than refusing, like a saved request and unlike a project:
    two syncs moving the same source to different warehouses are a normal thing
    to want, and they will often be named alike.

    The source is required to exist. A plan whose saved request is unknown could
    never be resolved into anything, and accepting it would move the failure from
    the moment of creation -- where the person can fix it -- to some later read.
    """
    from sqlalchemy import select  # noqa: PLC0415

    from lab.db.audit import CREATED, record_change, resolve_user_id  # noqa: PLC0415
    from lab.db.models import Plan as Row  # noqa: PLC0415

    with records.session() as session:
        project = _project_or_refuse(session, records.workspace_id, project_id)
        if _find_request(session, project, plan.saved_request_id) is None:
            raise ProjectError(
                f"project {project_id!r} has no saved request "
                f"{plan.saved_request_id!r} to use as the source of this plan"
            )
        taken = set(session.execute(
            select(Row.plan_key).filter_by(project_id=project.id)
        ).scalars())
        key = _check_id(
            _unique_id(slugify(plan.name)[:MAX_ID_LENGTH], taken), label="sync"
        )
        stored = plan.model_copy(update={"id": key})
        actor = resolve_user_id(session, actor_key)
        row = Row(
            project_id=project.id, plan_key=key,
            created_by_id=actor, updated_by_id=actor,
        )
        _resolve_plan(session, records.workspace_id, row, stored, project)
        session.add(row)
        session.flush()
        record_change(
            session, workspace_id=records.workspace_id, object_type="plan",
            action=CREATED, actor_user_id=actor, actor_key=actor_key,
            object_id=row.id, object_key=f"{project_id}/{key}", after=_audited(stored),
        )
    return stored


def update_plan(
    records: Records, project_id: str, plan: IngestionPlan, *,
    actor_key: str | None = None,
) -> IngestionPlan:
    from lab.db.audit import (  # noqa: PLC0415
        UPDATED,
        changed_fields,
        record_change,
        resolve_user_id,
    )

    key = _check_id(plan.id, label="sync")
    with records.session() as session:
        project = _project_or_refuse(session, records.workspace_id, project_id)
        row = _find_plan(session, project, key)
        if row is None:
            raise ProjectError(
                f"project {project_id!r} has no sync {plan.id!r}"
            )
        before = _audited(_plan_model(row))
        _resolve_plan(session, records.workspace_id, row, plan, project)
        actor = resolve_user_id(session, actor_key)
        row.updated_by_id = actor
        session.flush()
        after = _audited(plan)
        if changed_fields(before, after):
            record_change(
                session, workspace_id=records.workspace_id, object_type="plan",
                action=UPDATED, actor_user_id=actor, actor_key=actor_key,
                object_id=row.id, object_key=f"{project_id}/{key}",
                before=before, after=after,
            )
    return plan


def delete_plan(
    records: Records, project_id: str, plan_id: str, *, actor_key: str | None = None
) -> None:
    from lab.db.audit import DELETED, record_change, resolve_user_id  # noqa: PLC0415

    key = _check_id(plan_id, label="sync")
    with records.session() as session:
        project = _project_or_refuse(session, records.workspace_id, project_id)
        row = _find_plan(session, project, key)
        if row is None:
            raise ProjectError(
                f"project {project_id!r} has no sync {plan_id!r}"
            )
        before = _audited(_plan_model(row))
        actor = resolve_user_id(session, actor_key)
        record_change(
            session, workspace_id=records.workspace_id, object_type="plan",
            action=DELETED, actor_user_id=actor, actor_key=actor_key,
            object_id=row.id, object_key=f"{project_id}/{key}", before=before,
        )
        session.delete(row)
        session.flush()


# ---------------------------------------------------------------------------
# The files a workspace had before the flip
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class ReadProject:
    """One project as it was on disk: itself, its requests and its plans."""

    project: Project
    requests: tuple[SavedRequest, ...] = ()
    plans: tuple[IngestionPlan, ...] = ()


@dataclass(frozen=True)
class AdoptionReport:
    adopted: int = 0
    errors: tuple[str, ...] = ()


def _read_one(root: Path, project_id: str, errors: list[str]) -> ReadProject | None:
    path = project_dir(root, project_id) / PROJECT_FILENAME
    try:
        raw = yaml.safe_load(path.read_text("utf-8"))
        if not isinstance(raw, dict):
            raise ValueError("did not parse to a mapping")
        project = Project.model_validate(raw)
    except Exception as exc:
        errors.append(f"{project_id}: {exc}")
        return None
    if project.id != project_id:
        errors.append(
            f"{project_id}: id {project.id!r} does not match the directory name"
        )
        return None

    def _read_dir(directory: Path, model: Any, label: str) -> tuple[Any, ...]:
        if not directory.exists():
            return ()
        found: list[Any] = []
        for item in sorted(directory.glob("*.yaml")):
            try:
                body = yaml.safe_load(item.read_text("utf-8"))
                if not isinstance(body, dict):
                    raise ValueError("did not parse to a mapping")
                parsed = model.model_validate(body)
            except Exception as exc:
                errors.append(f"{project_id}/{label}/{item.name}: {exc}")
                continue
            if parsed.id != item.stem:
                errors.append(
                    f"{project_id}/{label}/{item.name}: id {parsed.id!r} does not "
                    f"match the file name"
                )
                continue
            found.append(parsed)
        found.sort(key=lambda p: (p.created_at, p.id))
        return tuple(found)

    return ReadProject(
        project=project,
        requests=_read_dir(requests_dir(root, project_id), SavedRequest, REQUESTS_DIRNAME),
        plans=_read_dir(plans_dir(root, project_id), IngestionPlan, PLANS_DIRNAME),
    )


def read_files(root: Path) -> tuple[tuple[ReadProject, ...], tuple[str, ...]]:
    """Every project tree under ``projects/``, as the registry read it before the flip.

    Public because adoption and the tests need it. Errors are returned rather
    than raised: one hand-edited file is a repair job on one file, and making
    it fail the whole listing would remove the screen somebody would use to
    find out which file it was.
    """
    base = projects_root(root)
    if not base.exists():
        return (), ()
    errors: list[str] = []
    found: list[ReadProject] = []
    for directory in sorted(base.iterdir()):
        if not directory.is_dir() or not (directory / PROJECT_FILENAME).exists():
            continue
        one = _read_one(root, directory.name, errors)
        if one is not None:
            found.append(one)
    return tuple(found), tuple(errors)


def adopt_files(records: Records, root: Path) -> AdoptionReport:
    """Take the workspace's project trees into rows, once.

    Run after connections and profiles, so a destination reference and a
    request's profile resolve to rows. A plan whose saved request is missing
    from the files is reported rather than adopted: the registry refuses one
    at creation, and adoption must not be the door that lets one in.
    """
    from lab.db.models import Plan, ProjectApi, ProjectDestination  # noqa: PLC0415
    from lab.db.models import Project as ProjectRow  # noqa: PLC0415
    from lab.db.models import SavedRequest as RequestRow  # noqa: PLC0415
    from lab.db.records import adopted, mark_adopted  # noqa: PLC0415

    with records.session() as session:
        if adopted(session, records.workspace_id, ENTITY):
            return AdoptionReport()
        trees, read_errors = read_files(root)
        errors = list(read_errors)
        count = 0
        for tree in trees:
            project = tree.project
            row = _find_project(session, records.workspace_id, project.id)
            if row is None:
                row = ProjectRow(
                    workspace_id=records.workspace_id, project_key=project.id
                )
                session.add(row)
            for name, value in _project_values(project).items():
                setattr(row, name, value)
            session.flush()

            seen_apis = {m.api_key for m in row.apis}
            for member in project.members:
                if member.api in seen_apis:
                    continue
                session.add(ProjectApi(
                    project_id=row.id, api_key=member.api, added_at=member.added_at,
                    notes=member.notes,
                    api_id=_api_id(session, records.workspace_id, member.api),
                ))
            seen_destinations = {d.destination_key for d in row.destinations}
            for reference in project.destinations:
                if reference.destination in seen_destinations:
                    continue
                session.add(ProjectDestination(
                    project_id=row.id, destination_key=reference.destination,
                    added_at=reference.added_at, notes=reference.notes,
                    destination_id=_connection_id(
                        session, records.workspace_id, reference.destination
                    ),
                ))

            for request in tree.requests:
                request_row = _find_request(session, row, request.id)
                if request_row is None:
                    request_row = RequestRow(project_id=row.id, request_key=request.id)
                    session.add(request_row)
                _resolve_request(session, records.workspace_id, request_row, request)
            session.flush()

            for plan in tree.plans:
                if _find_request(session, row, plan.saved_request_id) is None:
                    errors.append(
                        f"{project.id}/plans/{plan.id}.yaml: no saved request "
                        f"{plan.saved_request_id!r}; not adopted"
                    )
                    continue
                plan_row = _find_plan(session, row, plan.id)
                if plan_row is None:
                    plan_row = Plan(project_id=row.id, plan_key=plan.id)
                    session.add(plan_row)
                _resolve_plan(session, records.workspace_id, plan_row, plan, row)
            count += 1
        session.flush()
        mark_adopted(
            session, records.workspace_id, ENTITY,
            note=f"{count} from {projects_root(root)}",
        )
    for error in errors:
        log.warning("projects: %s was not adopted: %s", root, error)
    return AdoptionReport(adopted=count, errors=tuple(errors))


def export_project(records: Records, root: Path, project_id: str) -> Path:
    """Write one project tree out as YAML. Nothing reads it back.

    The escape hatch of 0010 §4 for this entity, in the shape ``dump_*``
    already had: a person can read and diff what the rows say. It is
    export-only, and the header of every file it writes says so.
    """
    project = load_project(records, project_id)
    target = project_dir(root, project.id)
    _write(target / PROJECT_FILENAME, dump_project(project))
    for request in load_requests(records, project_id).requests:
        _write(requests_dir(root, project.id) / f"{request.id}.yaml", dump_request(request))
    for plan in load_plans(records, project_id).plans:
        _write(plans_dir(root, project.id) / f"{plan.id}.yaml", dump_plan(plan))
    # Imported here: `ingestion` builds on this module, so it cannot be a
    # top-level import in it.
    from lab.projects.ingestion import export_ingestion_plans  # noqa: PLC0415

    export_ingestion_plans(records, root, project_id)
    with suppress(OSError):
        _clear_os_litter(target)
    return target


__all__ = [
    "ENTITY",
    "MAX_ID_ATTEMPTS",
    "MAX_ID_LENGTH",
    "OS_LITTER",
    "PLANS_DIRNAME",
    "PROJECTS_DIRNAME",
    "PROJECT_FILENAME",
    "REQUESTS_DIRNAME",
    "AdoptionReport",
    "LoadedPlans",
    "LoadedRequests",
    "ProjectError",
    "ReadProject",
    "add_destination",
    "add_member",
    "adopt_files",
    "create_plan",
    "create_project",
    "create_request",
    "delete_plan",
    "delete_project",
    "delete_request",
    "dump_plan",
    "dump_project",
    "dump_request",
    "export_project",
    "load_plan",
    "load_plans",
    "load_project",
    "load_request",
    "load_requests",
    "plans_dir",
    "project_dir",
    "project_ids",
    "projects_root",
    "read_files",
    "remove_destination",
    "remove_member",
    "requests_dir",
    "save_project",
    "update_plan",
    "update_request",
]
