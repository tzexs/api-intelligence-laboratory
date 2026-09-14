"""Reading and writing projects. The rows are the registry.

Until Proposal 0013 step 3 this module scanned ``projects/<id>/`` and the
database mirrored it. Now the rows are the record: a project, the APIs and
destinations it references, and the syncs somebody built in it. This is the
bulk of what a person makes here, and the place "who changed this" is asked
most often -- which is why every write is attributed in the same transaction
as the change.

The layout it replaces, kept because adoption reads it and an export writes
it (0010 step 5)::

    projects/<project>/project.yaml + syncs/<id>.yaml

Until Proposal 0019 a sync was two files and two rows -- ``requests/<id>``,
the call, and ``plans/<id>``, where it landed. One thing now; an export that
still has the two directories is read as it was written and adopted as syncs.

**What a project holds is still only references.** Every API named is a
reference to ``corpus/<api>/``, which owns the base URL, the allowlist, the
budget, the auth block, the endpoints and the targets. Nothing about an API is
copied into a project, so the same API belongs to any number of projects and
they cannot disagree about what it is. The rows keep the string a reference
*says* beside the id the database resolved it to, so a reference whose target
has left the corpus is a state to render rather than a row to drop.

**Deleting a project takes its syncs**, which were always its own, and
leaves ``evidence/`` untouched: a run is a record of bytes that were actually
sent, and deleting whoever asked cannot make that un-happen.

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
    Membership,
    Project,
    Sync,
    slugify,
)

log = logging.getLogger("lab.projects")

#: Where the files were, and where an export goes. Adoption reads from here.
PROJECTS_DIRNAME = "projects"
PROJECT_FILENAME = "project.yaml"
SYNCS_DIRNAME = "syncs"
#: What an export wrote before 0019, and what adoption still reads: the call
#: and its landing as two files. Nothing writes these any more.
LEGACY_REQUESTS_DIRNAME = "requests"
LEGACY_PLANS_DIRNAME = "plans"

#: Ids are derived from names, and a name can be anything. Bound the result so a
#: pathological name cannot produce a key -- or, on export, a path -- that
#: something refuses.
MAX_ID_LENGTH = 64
#: Suffixes tried before a derived id is given up on.
MAX_ID_ATTEMPTS = 1000

#: The `app_setting` entity under which adoption is recorded. One marker for
#: the whole tree: a project and its syncs arrive together or not at all.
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

SYNC_HEADER = f"""\
# A sync: one call a person wants made, and where its records land.
#
{EXPORT_ONLY}
# The call is the planner's `caller` layer, persisted -- the top of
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
#
# The landing is `destination_id`, a workspace connection that writes, the
# table it fills, and `record_path`: what the USER confirmed, not what Forge
# API concluded. Phases 3.2-3.7 established that structure, documentation,
# repetition, containment and identifier evidence together still do not decide
# which record candidate someone wants. No destination yet means a draft.
#
# There is no schedule and no run history: a sync runs when somebody runs it.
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


def syncs_dir(root: Path, project_id: str) -> Path:
    return project_dir(root, project_id) / SYNCS_DIRNAME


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

    Suffixing rather than overwriting: two syncs with the same name are a
    normal thing to want, and silently replacing the first would delete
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


def dump_sync(sync: Sync) -> str:
    return _dump(SYNC_HEADER, sync.model_dump(mode="python"))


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
            Membership(
                api=m.api_key, connection=m.connection_key,
                added_at=_aware(m.added_at), notes=m.notes,
            )
            for m in sorted(row.apis, key=lambda m: (m.added_at, m.api_key, m.connection_key or ""))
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


def _sync_model(row: Any) -> Sync:
    window = row.date_window or {}
    return Sync(
        id=row.sync_key,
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
        connection_id=row.connection_key,
        destination_id=row.destination_key,
        record_path=row.record_path,
        destination_table=row.destination_table,
        notes=row.notes,
        created_at=_aware(row.created_at),
        updated_at=_aware(row.updated_at),
    )


def _sync_values(sync: Sync) -> dict[str, Any]:
    return {
        "name": sync.name,
        "description": sync.description,
        "api_key": sync.api_id,
        "endpoint_key": sync.endpoint_id,
        "target_key": sync.target_id,
        "connection_key": sync.connection_id,
        "parameters": dict(sync.parameters),
        "headers": dict(sync.headers),
        "accept": sync.accept,
        "body": sync.body,
        "date_window": {"start": sync.date_window.start, "end": sync.date_window.end},
        "experiments": list(sync.experiments),
        "experiment_config": _plain(dict(sync.experiment_config)),
        "destination_key": sync.destination_id,
        "record_path": sync.record_path,
        "destination_table": sync.destination_table,
        "notes": sync.notes,
        "created_at": sync.created_at,
        "updated_at": sync.updated_at,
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


def _find_sync(session: Any, project_row: Any, key: str) -> Any:
    from sqlalchemy import select  # noqa: PLC0415

    from lab.db.models import Sync as Row  # noqa: PLC0415

    return session.execute(
        select(Row).filter_by(project_id=project_row.id, sync_key=key)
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


def _endpoint_id(session: Any, api_row_id: int | None, endpoint_key: str) -> int | None:
    if api_row_id is None:
        return None
    from sqlalchemy import select  # noqa: PLC0415

    from lab.db.models import Endpoint  # noqa: PLC0415

    return session.execute(
        select(Endpoint.id).filter_by(api_id=api_row_id, endpoint_key=endpoint_key)
    ).scalar_one_or_none()


def _resolve_sync(session: Any, workspace_id: int, row: Any, sync: Sync) -> None:
    for name, value in _sync_values(sync).items():
        setattr(row, name, value)
    api_row_id = _api_id(session, workspace_id, sync.api_id)
    row.endpoint_id = _endpoint_id(session, api_row_id, sync.endpoint_id)
    row.connection_id = _connection_id(session, workspace_id, sync.connection_id)
    row.destination_id = _connection_id(session, workspace_id, sync.destination_id)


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
class LoadedSyncs:
    """Syncs, plus whatever could not be read. Empty errors, since rows."""

    syncs: tuple[Sync, ...] = ()
    errors: tuple[str, ...] = ()


def load_syncs(records: Records, project_id: str) -> LoadedSyncs:
    from sqlalchemy import select  # noqa: PLC0415

    from lab.db.models import Sync as Row  # noqa: PLC0415

    with records.session() as session:
        project = _project_or_refuse(session, records.workspace_id, project_id)
        rows = session.execute(
            select(Row).filter_by(project_id=project.id)
            .order_by(Row.created_at, Row.sync_key)
        ).scalars().all()
        return LoadedSyncs(syncs=tuple(_sync_model(r) for r in rows))


def load_sync(records: Records, project_id: str, sync_id: str) -> Sync:
    _check_id(sync_id, label="sync")
    with records.session() as session:
        project = _project_or_refuse(session, records.workspace_id, project_id)
        row = _find_sync(session, project, sync_id)
        if row is None:
            raise ProjectError(f"project {project_id!r} has no sync {sync_id!r}")
        return _sync_model(row)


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

    An id collision raises rather than suffixing, unlike a sync:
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

        wanted = {m.key: m for m in project.members}
        for existing in list(row.apis):
            key = existing.connection_key or f"api:{existing.api_key}"
            if key not in wanted:
                session.delete(existing)
            else:
                member = wanted.pop(key)
                existing.added_at = member.added_at
                existing.notes = member.notes
                existing.api_id = _api_id(session, records.workspace_id, member.api)
                existing.connection_id = _connection_id(
                    session, records.workspace_id, member.connection
                )
        # Deletions first, then additions: a membership that resolves an
        # unresolved one of the same API leaves and arrives in one save, and
        # the unique key on the connection must see the old row go first.
        session.flush()
        for member in wanted.values():
            session.add(ProjectApi(
                project_id=row.id, api_key=member.api, connection_key=member.connection,
                added_at=member.added_at, notes=member.notes,
                api_id=_api_id(session, records.workspace_id, member.api),
                connection_id=_connection_id(session, records.workspace_id, member.connection),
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
    """Remove a project: its memberships and its syncs.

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
    records: Records, project_id: str, api_id: str, connection_id: str | None = None, *,
    actor_key: str | None = None,
) -> Project:
    """Add a membership of ``api_id`` to a project, through ``connection_id``
    when one is given. Idempotent, and never a copy.

    Whether either exists is not checked here. A project may legitimately
    outlive an API's presence or a connection's -- and reporting a dangling
    reference as ``missing`` is the interface's job, which it can only do if
    the reference is allowed to exist. Which connection a membership should
    take when none is given is the service's question (0019 §3.5).
    """
    project = load_project(records, project_id)
    return save_project(
        records, project.with_member(api_id, connection_id), actor_key=actor_key
    )


def remove_member(
    records: Records, project_id: str, ref: str, *, actor_key: str | None = None
) -> Project:
    """Remove the membership ``ref`` names: a connection id, or the API id of
    one that has no connection yet."""
    project = load_project(records, project_id)
    if project.member(ref) is None:
        raise ProjectError(f"{ref!r} is not a member of project {project_id!r}")
    return save_project(records, project.without_member(ref), actor_key=actor_key)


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


def create_sync(
    records: Records, project_id: str, sync: Sync, *,
    actor_key: str | None = None,
) -> Sync:
    """Persist a new sync, deriving a free id from its name.

    Suffixes rather than refusing, unlike a project: two syncs moving the
    same call to different tables are a normal thing to want, and they will
    often be named alike.
    """
    from sqlalchemy import select  # noqa: PLC0415

    from lab.db.audit import CREATED, record_change, resolve_user_id  # noqa: PLC0415
    from lab.db.models import Sync as Row  # noqa: PLC0415

    with records.session() as session:
        project = _project_or_refuse(session, records.workspace_id, project_id)
        taken = set(session.execute(
            select(Row.sync_key).filter_by(project_id=project.id)
        ).scalars())
        key = _check_id(
            _unique_id(slugify(sync.name)[:MAX_ID_LENGTH], taken), label="sync"
        )
        stored = sync.model_copy(update={"id": key})
        actor = resolve_user_id(session, actor_key)
        row = Row(
            project_id=project.id, sync_key=key,
            created_by_id=actor, updated_by_id=actor,
        )
        _resolve_sync(session, records.workspace_id, row, stored)
        session.add(row)
        session.flush()
        record_change(
            session, workspace_id=records.workspace_id, object_type="sync",
            action=CREATED, actor_user_id=actor, actor_key=actor_key,
            object_id=row.id, object_key=f"{project_id}/{key}", after=_audited(stored),
        )
    return stored


def update_sync(
    records: Records, project_id: str, sync: Sync, *,
    actor_key: str | None = None,
) -> Sync:
    """Overwrite an existing sync in place.

    Editing a sync cannot disturb a single recorded run. A run stores the
    request it actually sent, in its own evidence directory; the origin it
    records is provenance of intent, never a pointer dereferenced to
    reconstruct what happened.
    """
    from lab.db.audit import (  # noqa: PLC0415
        UPDATED,
        changed_fields,
        record_change,
        resolve_user_id,
    )

    key = _check_id(sync.id, label="sync")
    with records.session() as session:
        project = _project_or_refuse(session, records.workspace_id, project_id)
        row = _find_sync(session, project, key)
        if row is None:
            raise ProjectError(f"project {project_id!r} has no sync {sync.id!r}")
        before = _audited(_sync_model(row))
        _resolve_sync(session, records.workspace_id, row, sync)
        actor = resolve_user_id(session, actor_key)
        row.updated_by_id = actor
        session.flush()
        after = _audited(sync)
        if changed_fields(before, after):
            record_change(
                session, workspace_id=records.workspace_id,
                object_type="sync", action=UPDATED, actor_user_id=actor,
                actor_key=actor_key, object_id=row.id,
                object_key=f"{project_id}/{key}", before=before, after=after,
            )
    return sync


def delete_sync(
    records: Records, project_id: str, sync_id: str, *, actor_key: str | None = None
) -> None:
    from lab.db.audit import DELETED, record_change, resolve_user_id  # noqa: PLC0415

    key = _check_id(sync_id, label="sync")
    with records.session() as session:
        project = _project_or_refuse(session, records.workspace_id, project_id)
        row = _find_sync(session, project, key)
        if row is None:
            raise ProjectError(f"project {project_id!r} has no sync {sync_id!r}")
        before = _audited(_sync_model(row))
        actor = resolve_user_id(session, actor_key)
        record_change(
            session, workspace_id=records.workspace_id, object_type="sync",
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
    """One project as it was on disk: itself and its syncs.

    A tree written before 0019 had ``requests/`` and ``plans/`` instead of
    ``syncs/``. It is read the way it was written and joined here: each plan
    becomes a sync carrying its request's call, and a request no plan named
    becomes a draft sync under its own key -- the same rule the migration
    applied to the rows.
    """

    project: Project
    syncs: tuple[Sync, ...] = ()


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

    def _read_dir(directory: Path, label: str) -> tuple[dict[str, Any], ...]:
        if not directory.exists():
            return ()
        found: list[dict[str, Any]] = []
        for item in sorted(directory.glob("*.yaml")):
            try:
                body = yaml.safe_load(item.read_text("utf-8"))
                if not isinstance(body, dict):
                    raise ValueError("did not parse to a mapping")
            except Exception as exc:
                errors.append(f"{project_id}/{label}/{item.name}: {exc}")
                continue
            if body.get("id") != item.stem:
                errors.append(
                    f"{project_id}/{label}/{item.name}: id {body.get('id')!r} does not "
                    f"match the file name"
                )
                continue
            found.append(body)
        return tuple(found)

    def _validate(body: dict[str, Any], label: str) -> Sync | None:
        try:
            return Sync.model_validate(body)
        except Exception as exc:
            errors.append(f"{project_id}/{label}/{body.get('id')}.yaml: {exc}")
            return None

    syncs: list[Sync] = [
        parsed
        for body in _read_dir(syncs_dir(root, project_id), SYNCS_DIRNAME)
        if (parsed := _validate(body, SYNCS_DIRNAME)) is not None
    ]

    # The shape before 0019: the call and its landing as two files.
    requests = {
        body["id"]: body
        for body in _read_dir(
            project_dir(root, project_id) / LEGACY_REQUESTS_DIRNAME, LEGACY_REQUESTS_DIRNAME
        )
    }
    named: set[str] = set()
    for plan in _read_dir(project_dir(root, project_id) / LEGACY_PLANS_DIRNAME,
                          LEGACY_PLANS_DIRNAME):
        request = requests.get(plan.get("saved_request_id"))
        if request is None:
            errors.append(
                f"{project_id}/{LEGACY_PLANS_DIRNAME}/{plan['id']}.yaml: no saved request "
                f"{plan.get('saved_request_id')!r}; not read"
            )
            continue
        named.add(request["id"])
        joined = {
            **{k: v for k, v in request.items() if k not in ("id", "name", "description",
                                                              "created_at", "updated_at")},
            **{k: v for k, v in plan.items() if k != "saved_request_id"},
        }
        if (parsed := _validate(joined, LEGACY_PLANS_DIRNAME)) is not None:
            syncs.append(parsed)
    for key, request in requests.items():
        if key in named:
            continue
        if (parsed := _validate(request, LEGACY_REQUESTS_DIRNAME)) is not None:
            syncs.append(parsed)

    syncs.sort(key=lambda s: (s.created_at, s.id))
    return ReadProject(project=project, syncs=tuple(syncs))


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

    Run after connections, so a destination reference and a sync's connection
    resolve to rows.
    """
    from lab.db.models import Project as ProjectRow  # noqa: PLC0415
    from lab.db.models import ProjectApi, ProjectDestination  # noqa: PLC0415
    from lab.db.models import Sync as SyncRow  # noqa: PLC0415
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

            seen = {m.connection_key or f"api:{m.api_key}" for m in row.apis}
            for member in project.members:
                if member.key in seen:
                    continue
                session.add(ProjectApi(
                    project_id=row.id, api_key=member.api, connection_key=member.connection,
                    added_at=member.added_at, notes=member.notes,
                    api_id=_api_id(session, records.workspace_id, member.api),
                    connection_id=_connection_id(
                        session, records.workspace_id, member.connection
                    ),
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

            for sync in tree.syncs:
                sync_row = _find_sync(session, row, sync.id)
                if sync_row is None:
                    sync_row = SyncRow(project_id=row.id, sync_key=sync.id)
                    session.add(sync_row)
                _resolve_sync(session, records.workspace_id, sync_row, sync)
            session.flush()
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
    for sync in load_syncs(records, project_id).syncs:
        _write(syncs_dir(root, project.id) / f"{sync.id}.yaml", dump_sync(sync))
    # Imported here: `ingestion` builds on this module, so it cannot be a
    # top-level import in it.
    from lab.projects.ingestion import export_ingestion_plans  # noqa: PLC0415

    export_ingestion_plans(records, root, project_id)
    with suppress(OSError):
        _clear_os_litter(target)
    return target


__all__ = [
    "ENTITY",
    "LEGACY_PLANS_DIRNAME",
    "LEGACY_REQUESTS_DIRNAME",
    "MAX_ID_ATTEMPTS",
    "MAX_ID_LENGTH",
    "OS_LITTER",
    "PROJECTS_DIRNAME",
    "PROJECT_FILENAME",
    "SYNCS_DIRNAME",
    "AdoptionReport",
    "LoadedSyncs",
    "ProjectError",
    "ReadProject",
    "add_destination",
    "add_member",
    "adopt_files",
    "create_project",
    "create_sync",
    "delete_project",
    "delete_sync",
    "dump_project",
    "dump_sync",
    "export_project",
    "load_project",
    "load_sync",
    "load_syncs",
    "project_dir",
    "project_ids",
    "projects_root",
    "read_files",
    "remove_destination",
    "remove_member",
    "save_project",
    "set_source",
    "syncs_dir",
    "update_sync",
]
