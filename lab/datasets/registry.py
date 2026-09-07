"""Reading and writing datasets. The rows are the registry.

``datasets/<id>.yaml`` beside ``connections/`` until Proposal 0013; a row in
``dataset`` since, for the reasons :mod:`lab.connections.registry` gives. The
level is the same and so is the reason for it: a dataset is workspace-level
because a pipeline in any project will want to read from it.

A dataset is a query *on a connection*. The row holds the connection's id,
the connection must exist when the dataset is written, and when the
connection is deleted the dataset goes with it -- the owner's decision (0013
§5), enforced by the database's cascade and said out loud by the service.

Every function takes a :class:`~lab.db.records.Records` and opens its own
transaction. SQLAlchemy is imported inside the functions.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import yaml

from lab.datasets.model import Dataset, slugify
from lab.db.records import Records

log = logging.getLogger("lab.datasets")

#: Where the files were, and where an export goes. Adoption reads from here.
DATASETS_DIRNAME = "datasets"

MAX_ID_LENGTH = 64

#: The `app_setting` entity under which adoption is recorded.
ENTITY = "dataset"

HEADER = """\
# A dataset: one saved SQL query, and the connection it runs on.
#
# EXPORT ONLY. The database is the record (Proposal 0013); this file is what
# it said when it was written, and nothing reads it back.
#
# `connection_id` is a reference. No credential and no connection configuration
# is copied here — correcting the connection corrects every dataset on it.
"""


class DatasetError(RuntimeError):
    """A dataset operation that cannot be satisfied, stated readably."""


def datasets_dir(root: Path) -> Path:
    return root / DATASETS_DIRNAME


def _check_id(candidate: str) -> str:
    """Refuse an id that is not a plain slug. Ids arrive from URL paths."""
    if not candidate or candidate != slugify(candidate) or len(candidate) > MAX_ID_LENGTH:
        raise DatasetError(f"invalid dataset id {candidate!r}")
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


def dump_dataset(dataset: Dataset) -> str:
    """The export form: what a file would say. Nothing reads it."""
    body = yaml.safe_dump(
        _plain(dataset.model_dump(mode="python")),
        sort_keys=False, allow_unicode=True, default_flow_style=False,
    )
    return f"{HEADER}\n{body}"


@dataclass(frozen=True)
class LoadedDatasets:
    """Datasets, plus whatever could not be read. Empty errors, since rows."""

    datasets: tuple[Dataset, ...] = ()
    errors: tuple[str, ...] = ()


@dataclass(frozen=True)
class AdoptionReport:
    adopted: int = 0
    errors: tuple[str, ...] = ()


def _model(row: Any) -> Dataset:
    return Dataset(
        id=row.dataset_key,
        name=row.name,
        description=row.description,
        connection_id=row.connection.connection_key,
        sql=row.sql,
        notes=row.notes,
        created_at=_aware(row.created_at),
        updated_at=_aware(row.updated_at),
    )


def _values(dataset: Dataset) -> dict[str, Any]:
    """The row's columns, from the model. Key and connection id are the caller's."""
    return {
        "name": dataset.name,
        "description": dataset.description,
        "sql": dataset.sql,
        "notes": dataset.notes,
        "created_at": dataset.created_at,
        "updated_at": dataset.updated_at,
    }


def _audited(dataset: Dataset) -> dict[str, Any]:
    return _plain(dataset.model_dump(mode="python", exclude={"created_at", "updated_at"}))


def _find(session: Any, workspace_id: int, key: str) -> Any:
    from sqlalchemy import select  # noqa: PLC0415

    from lab.db.models import SourceDataset  # noqa: PLC0415

    return session.execute(
        select(SourceDataset).filter_by(workspace_id=workspace_id, dataset_key=key)
    ).scalar_one_or_none()


def _connection_row_id(session: Any, workspace_id: int, connection_key: str) -> int:
    """The connection's id. A dataset on a connection that is not there is refused."""
    from sqlalchemy import select  # noqa: PLC0415

    from lab.db.models import Connection  # noqa: PLC0415

    found = session.execute(
        select(Connection.id).filter_by(workspace_id=workspace_id, connection_key=connection_key)
    ).scalar_one_or_none()
    if found is None:
        raise DatasetError(f"no connection {connection_key!r}")
    return int(found)


def load_datasets(records: Records) -> LoadedDatasets:
    from sqlalchemy import select  # noqa: PLC0415

    from lab.db.models import SourceDataset  # noqa: PLC0415

    with records.session() as session:
        rows = session.execute(
            select(SourceDataset)
            .filter_by(workspace_id=records.workspace_id)
            .order_by(SourceDataset.created_at, SourceDataset.dataset_key)
        ).scalars().all()
        return LoadedDatasets(datasets=tuple(_model(r) for r in rows))


def load_dataset(records: Records, dataset_id: str) -> Dataset:
    _check_id(dataset_id)
    with records.session() as session:
        row = _find(session, records.workspace_id, dataset_id)
        if row is None:
            raise DatasetError(f"no dataset {dataset_id!r}")
        return _model(row)


def datasets_on_connection(records: Records, connection_id: str) -> tuple[Dataset, ...]:
    """Every dataset that runs on ``connection_id``.

    The question the delete warning is built on -- which datasets go with
    this connection -- and empty, rather than an error, for a connection that
    is not there.
    """
    from sqlalchemy import select  # noqa: PLC0415

    from lab.db.models import Connection, SourceDataset  # noqa: PLC0415

    with records.session() as session:
        rows = session.execute(
            select(SourceDataset)
            .join(Connection, SourceDataset.connection_id == Connection.id)
            .where(
                SourceDataset.workspace_id == records.workspace_id,
                Connection.connection_key == connection_id,
            )
            .order_by(SourceDataset.created_at, SourceDataset.dataset_key)
        ).scalars().all()
        return tuple(_model(r) for r in rows)


def create_dataset(
    records: Records, dataset: Dataset, *, actor_key: str | None = None
) -> Dataset:
    from sqlalchemy.exc import IntegrityError  # noqa: PLC0415

    from lab.db.audit import CREATED, record_change, resolve_user_id  # noqa: PLC0415
    from lab.db.models import SourceDataset  # noqa: PLC0415

    key = _check_id(slugify(dataset.name)[:MAX_ID_LENGTH])
    stored = dataset.model_copy(update={"id": key})
    try:
        with records.session() as session:
            if _find(session, records.workspace_id, key) is not None:
                raise DatasetError(
                    f"a dataset with id {key!r} already exists. Rename this one, or edit "
                    f"the existing dataset — nothing here replaces one."
                )
            actor = resolve_user_id(session, actor_key)
            row = SourceDataset(
                workspace_id=records.workspace_id, dataset_key=key,
                connection_id=_connection_row_id(
                    session, records.workspace_id, stored.connection_id
                ),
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
        raise DatasetError(f"a dataset with id {key!r} already exists.") from exc
    return stored


def update_dataset(
    records: Records, dataset: Dataset, *, actor_key: str | None = None
) -> Dataset:
    from lab.db.audit import UPDATED, changed_fields, record_change, resolve_user_id  # noqa: PLC0415

    key = _check_id(dataset.id)
    with records.session() as session:
        row = _find(session, records.workspace_id, key)
        if row is None:
            raise DatasetError(f"no dataset {key!r}")
        before = _audited(_model(row))
        after = _audited(dataset)
        for name, value in _values(dataset).items():
            setattr(row, name, value)
        row.connection_id = _connection_row_id(
            session, records.workspace_id, dataset.connection_id
        )
        actor = resolve_user_id(session, actor_key)
        row.updated_by_id = actor
        session.flush()
        if changed_fields(before, after):
            record_change(
                session, workspace_id=records.workspace_id, object_type=ENTITY,
                action=UPDATED, actor_user_id=actor, actor_key=actor_key,
                object_id=row.id, object_key=key, before=before, after=after,
            )
    return dataset


def delete_dataset(
    records: Records, dataset_id: str, *, actor_key: str | None = None
) -> None:
    from lab.db.audit import DELETED, record_change, resolve_user_id  # noqa: PLC0415

    key = _check_id(dataset_id)
    with records.session() as session:
        row = _find(session, records.workspace_id, key)
        if row is None:
            raise DatasetError(f"no dataset {key!r}")
        before = _audited(_model(row))
        actor = resolve_user_id(session, actor_key)
        record_change(
            session, workspace_id=records.workspace_id, object_type=ENTITY,
            action=DELETED, actor_user_id=actor, actor_key=actor_key,
            object_id=row.id, object_key=key, before=before,
        )
        session.delete(row)
        session.flush()


def read_files(root: Path) -> LoadedDatasets:
    """The files under ``datasets/``, as the registry read them before the flip."""
    base = datasets_dir(root)
    if not base.exists():
        return LoadedDatasets()

    found: list[Dataset] = []
    errors: list[str] = []
    for path in sorted(base.glob("*.yaml")):
        try:
            raw = yaml.safe_load(path.read_text("utf-8"))
            if not isinstance(raw, dict):
                raise ValueError("did not parse to a mapping")
            dataset = Dataset.model_validate(raw)
        except Exception as exc:
            errors.append(f"{path.name}: {exc}")
            continue
        if dataset.id != path.stem:
            errors.append(f"{path.name}: id {dataset.id!r} does not match the file name")
            continue
        found.append(dataset)
    found.sort(key=lambda d: (d.created_at, d.id))
    return LoadedDatasets(datasets=tuple(found), errors=tuple(errors))


def adopt_files(records: Records, root: Path) -> AdoptionReport:
    """Take the workspace's dataset files into rows, once. See the connection side.

    Run after the connections were adopted, so a dataset's reference resolves
    to a row. A file naming a connection that no file and no row describes
    cannot become a row -- a dataset is a query on a connection -- and is
    reported rather than silently dropped.
    """
    from lab.db.models import SourceDataset  # noqa: PLC0415
    from lab.db.records import adopted, mark_adopted  # noqa: PLC0415

    errors: list[str] = []
    with records.session() as session:
        if adopted(session, records.workspace_id, ENTITY):
            return AdoptionReport()
        loaded = read_files(root)
        errors.extend(loaded.errors)
        count = 0
        for dataset in loaded.datasets:
            try:
                connection_id = _connection_row_id(
                    session, records.workspace_id, dataset.connection_id
                )
            except DatasetError as exc:
                errors.append(f"{dataset.id}.yaml: {exc}; not adopted")
                continue
            row = _find(session, records.workspace_id, dataset.id)
            if row is None:
                row = SourceDataset(workspace_id=records.workspace_id, dataset_key=dataset.id)
                session.add(row)
            for name, value in _values(dataset).items():
                setattr(row, name, value)
            row.connection_id = connection_id
            count += 1
        session.flush()
        mark_adopted(
            session, records.workspace_id, ENTITY, note=f"{count} from {datasets_dir(root)}"
        )
    for error in errors:
        log.warning("datasets: %s was not adopted: %s", root, error)
    return AdoptionReport(adopted=count, errors=tuple(errors))


__all__ = [
    "DATASETS_DIRNAME",
    "ENTITY",
    "MAX_ID_LENGTH",
    "AdoptionReport",
    "DatasetError",
    "LoadedDatasets",
    "adopt_files",
    "create_dataset",
    "datasets_dir",
    "datasets_on_connection",
    "delete_dataset",
    "dump_dataset",
    "load_dataset",
    "load_datasets",
    "read_files",
    "update_dataset",
]
