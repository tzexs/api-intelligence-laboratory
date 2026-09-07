"""Reading and writing connections. The rows are the registry.

Until Proposal 0013 this module scanned ``connections/<id>.yaml`` and the
database mirrored it. Now the row is the record, and the file is the shape an
export would write (0010 step 5, not built yet): the same fields, the same
guarantee that no credential can live in it, and one thing the file never
had -- who made it, recorded in the same transaction as the change.

What did not change, because it was the whole point of the file's position:
a connection is workspace-level and referenced by id from every dataset built
on it. Correcting the credential behind it corrects every query at once, and
no dataset can hold a variant the others do not know about.

**A deleted connection takes its datasets with it.** The owner's decision
(0013 §5): a dataset is a query *on a connection*, and the database cascades.
The service names what will go before the click and what went after it.

**Adoption is once.** :func:`adopt_files` reads the files a workspace had
before the flip into rows, one time, and records that it did. A file that
appears afterwards is a working note, not the record: re-reading it on every
sync would resurrect a connection somebody deleted in the interface.

Every function takes a :class:`~lab.db.records.Records` and opens its own
transaction, the way :mod:`lab.store.registry` does. SQLAlchemy is imported
inside the functions: the model and the probe import without a database.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import yaml

from lab.connections.model import Connection, slugify
from lab.db.records import Records

log = logging.getLogger("lab.connections")

#: Where the files were, and where an export goes. Adoption reads from here.
CONNECTIONS_DIRNAME = "connections"

#: Ids are derived from names; bound the result so a pathological name cannot
#: produce a key -- or, on export, a path -- that something refuses.
MAX_ID_LENGTH = 64

#: The `app_setting` entity under which adoption is recorded.
ENTITY = "connection"

HEADER = """\
# A connection: how Forge API reaches a system, in one direction or the other.
#
# EXPORT ONLY. The database is the record (Proposal 0013); this file is what
# it said when it was written, and nothing reads it back.
#
# `direction` is source or destination. `secret_ref` NAMES where the password
# lives; it is never the password. No credential value lives here and there is
# no field one could occupy — the reference is resolved once, at the moment of
# connecting, behind the redactor.
"""


class ConnectionError_(RuntimeError):
    """A connection operation that cannot be satisfied, stated readably.

    Trailing underscore because ``ConnectionError`` is a builtin, and shadowing
    it in a module that talks about connections failing is a way to write an
    ``except ConnectionError`` somewhere that silently means the wrong one.
    Exported as :class:`lab.connections.ConnectionError_`.
    """


def connections_dir(root: Path) -> Path:
    return root / CONNECTIONS_DIRNAME


def _check_id(candidate: str) -> str:
    """Refuse an id that is not a plain slug.

    Ids reach this module from URL paths. A key is not a path any more, but an
    export is, and one rule at the boundary beats two.
    """
    if not candidate or candidate != slugify(candidate) or len(candidate) > MAX_ID_LENGTH:
        raise ConnectionError_(f"invalid connection id {candidate!r}")
    return candidate


def _plain(value: Any) -> Any:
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


def dump_connection(connection: Connection) -> str:
    """The export form: what a file would say. Nothing reads it."""
    body = yaml.safe_dump(
        _plain(connection.model_dump(mode="python")),
        sort_keys=False, allow_unicode=True, default_flow_style=False,
    )
    return f"{HEADER}\n{body}"


@dataclass(frozen=True)
class LoadedConnections:
    """Connections, plus whatever could not be read.

    ``errors`` was the hand-edited files a directory scan could not parse. A
    row cannot fail to parse, so it is empty now, and kept so the interface's
    listing has one shape before and after the flip.
    """

    connections: tuple[Connection, ...] = ()
    errors: tuple[str, ...] = ()


@dataclass(frozen=True)
class AdoptionReport:
    adopted: int = 0
    errors: tuple[str, ...] = ()


def _model(row: Any) -> Connection:
    return Connection(
        id=row.connection_key,
        name=row.name,
        description=row.description,
        direction=row.direction,
        type=row.type,
        config=dict(row.config or {}),
        secret_ref=row.secret_ref,
        notes=row.notes,
        created_at=_aware(row.created_at),
        updated_at=_aware(row.updated_at),
    )


def _values(connection: Connection) -> dict[str, Any]:
    """The row's columns, from the model. The key is set by the caller."""
    return {
        "name": connection.name,
        "description": connection.description,
        "direction": connection.direction,
        "type": connection.type,
        "config": dict(connection.config),
        "secret_ref": connection.secret_ref,
        "notes": connection.notes,
        "created_at": connection.created_at,
        "updated_at": connection.updated_at,
    }


def _audited(connection: Connection) -> dict[str, Any]:
    """What the change log compares. Timestamps move on every write and say nothing."""
    return _plain(connection.model_dump(mode="python", exclude={"created_at", "updated_at"}))


def _find(session: Any, workspace_id: int, key: str) -> Any:
    from sqlalchemy import select  # noqa: PLC0415

    from lab.db.models import Connection as Row  # noqa: PLC0415

    return session.execute(
        select(Row).filter_by(workspace_id=workspace_id, connection_key=key)
    ).scalar_one_or_none()


def load_connections(records: Records) -> LoadedConnections:
    """Every connection in the workspace. No project is involved."""
    from sqlalchemy import select  # noqa: PLC0415

    from lab.db.models import Connection as Row  # noqa: PLC0415

    with records.session() as session:
        rows = session.execute(
            select(Row)
            .filter_by(workspace_id=records.workspace_id)
            .order_by(Row.created_at, Row.connection_key)
        ).scalars().all()
        return LoadedConnections(connections=tuple(_model(r) for r in rows))


def load_connection(records: Records, connection_id: str) -> Connection:
    _check_id(connection_id)
    with records.session() as session:
        row = _find(session, records.workspace_id, connection_id)
        if row is None:
            raise ConnectionError_(f"no connection {connection_id!r}")
        return _model(row)


def create_connection(
    records: Records, connection: Connection, *, actor_key: str | None = None
) -> Connection:
    """A new row under the key derived from the name. Never a suffixed variant.

    Datasets reference a connection by id, so a silently suffixed duplicate
    would produce a second credential configuration somebody believes they are
    editing -- and their datasets would go on using the first one.
    """
    from sqlalchemy.exc import IntegrityError  # noqa: PLC0415

    from lab.db.audit import CREATED, record_change, resolve_user_id  # noqa: PLC0415
    from lab.db.models import Connection as Row  # noqa: PLC0415

    key = _check_id(slugify(connection.name)[:MAX_ID_LENGTH])
    stored = connection.model_copy(update={"id": key})
    try:
        with records.session() as session:
            if _find(session, records.workspace_id, key) is not None:
                raise ConnectionError_(
                    f"a connection with id {key!r} already exists. Rename this one, or "
                    f"edit the existing connection — nothing here replaces one."
                )
            actor = resolve_user_id(session, actor_key)
            row = Row(
                workspace_id=records.workspace_id, connection_key=key,
                created_by_id=actor, updated_by_id=actor, **_values(stored),
            )
            session.add(row)
            session.flush()
            record_change(
                session, workspace_id=records.workspace_id, object_type=ENTITY,
                action=CREATED, actor_user_id=actor, actor_key=actor_key,
                object_id=row.id, object_key=key, after=_audited(stored),
            )
    except IntegrityError as exc:
        # Two requests, one key, and the pre-check saw neither: the constraint
        # is the backstop, and it says the same thing.
        raise ConnectionError_(f"a connection with id {key!r} already exists.") from exc
    return stored


def update_connection(
    records: Records, connection: Connection, *, actor_key: str | None = None
) -> Connection:
    from lab.db.audit import UPDATED, changed_fields, record_change, resolve_user_id  # noqa: PLC0415

    key = _check_id(connection.id)
    with records.session() as session:
        row = _find(session, records.workspace_id, key)
        if row is None:
            raise ConnectionError_(f"no connection {key!r}")
        before = _audited(_model(row))
        after = _audited(connection)
        for name, value in _values(connection).items():
            setattr(row, name, value)
        actor = resolve_user_id(session, actor_key)
        row.updated_by_id = actor
        session.flush()
        if changed_fields(before, after):
            record_change(
                session, workspace_id=records.workspace_id, object_type=ENTITY,
                action=UPDATED, actor_user_id=actor, actor_key=actor_key,
                object_id=row.id, object_key=key, before=before, after=after,
            )
    return connection


def delete_connection(
    records: Records, connection_id: str, *, actor_key: str | None = None
) -> None:
    """Remove a connection, and with it every dataset on it.

    The mechanism, not the policy: the cascade is the database's, and the
    decision that a dataset goes with its connection is the owner's (Proposal
    0013 §5). The service is where it is *said* -- which datasets will go,
    before the click, and which went, after. See ``Workbench.delete_connection``.
    """
    from lab.db.audit import DELETED, record_change, resolve_user_id  # noqa: PLC0415

    key = _check_id(connection_id)
    with records.session() as session:
        row = _find(session, records.workspace_id, key)
        if row is None:
            raise ConnectionError_(f"no connection {key!r}")
        before = _audited(_model(row))
        actor = resolve_user_id(session, actor_key)
        record_change(
            session, workspace_id=records.workspace_id, object_type=ENTITY,
            action=DELETED, actor_user_id=actor, actor_key=actor_key,
            object_id=row.id, object_key=key, before=before,
        )
        session.delete(row)
        session.flush()


def read_files(root: Path) -> LoadedConnections:
    """The files under ``connections/``, as the registry read them before the flip.

    Public because adoption and the tests need it; not what anything else
    should call. Errors are returned rather than raised: one hand-edited file
    is a repair job on one file.
    """
    base = connections_dir(root)
    if not base.exists():
        return LoadedConnections()

    found: list[Connection] = []
    errors: list[str] = []
    for path in sorted(base.glob("*.yaml")):
        try:
            raw = yaml.safe_load(path.read_text("utf-8"))
            if not isinstance(raw, dict):
                raise ValueError("did not parse to a mapping")
            connection = Connection.model_validate(raw)
        except Exception as exc:
            errors.append(f"{path.name}: {exc}")
            continue
        if connection.id != path.stem:
            errors.append(f"{path.name}: id {connection.id!r} does not match the file name")
            continue
        found.append(connection)
    found.sort(key=lambda c: (c.created_at, c.id))
    return LoadedConnections(connections=tuple(found), errors=tuple(errors))


def adopt_files(records: Records, root: Path) -> AdoptionReport:
    """Take the workspace's files into rows, once, and record that it happened.

    The migration of Proposal 0010 §6 for a workspace that had connections as
    files. A row the mirror already wrote for a file is brought up to what
    the file says -- the file was the record until this moment -- and a file
    with no row becomes one, attributed to nobody, because nobody was being
    recorded when it was written. After this the files are never read again.
    """
    from lab.db.models import Connection as Row  # noqa: PLC0415
    from lab.db.records import adopted, mark_adopted  # noqa: PLC0415

    with records.session() as session:
        if adopted(session, records.workspace_id, ENTITY):
            return AdoptionReport()
        loaded = read_files(root)
        count = 0
        for connection in loaded.connections:
            row = _find(session, records.workspace_id, connection.id)
            if row is None:
                row = Row(workspace_id=records.workspace_id, connection_key=connection.id)
                session.add(row)
            for name, value in _values(connection).items():
                setattr(row, name, value)
            count += 1
        session.flush()
        mark_adopted(
            session, records.workspace_id, ENTITY,
            note=f"{count} from {connections_dir(root)}",
        )
    for error in loaded.errors:
        log.warning("connections: %s was not adopted: %s", root, error)
    return AdoptionReport(adopted=count, errors=loaded.errors)


__all__ = [
    "CONNECTIONS_DIRNAME",
    "ENTITY",
    "MAX_ID_LENGTH",
    "AdoptionReport",
    "ConnectionError_",
    "LoadedConnections",
    "adopt_files",
    "connections_dir",
    "create_connection",
    "delete_connection",
    "dump_connection",
    "load_connection",
    "load_connections",
    "read_files",
    "update_connection",
]
