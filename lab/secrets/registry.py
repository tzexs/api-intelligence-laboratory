"""Reading and writing declared secret references. The rows are the registry.

``secrets/<id>.yaml`` until Proposal 0013 step 2; a row in ``secret_ref``
since. That table already held one row per reference *anything* named -- an
``api.yaml``, a target, a profile -- created on first sight by the mirror. A
declaration is the same row with ``secret_key`` set: the moment somebody
writes down "the Yardi password is this reference", the row the corpus may
already have for it gains a name, a description and an author, and a
reference merely seen keeps ``secret_key`` NULL. One reference is one row,
which is the invariant a workspace-level registry exists to keep.

Deleting a declaration removes the *note*, never the credential, and never
the row while an API or a profile still names the reference -- the row goes
back to being merely seen. The value lives in AWS, Azure, GCP, Databricks,
Snowflake or a shell, and nothing in this module can reach any of them.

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

from lab.db.records import Records
from lab.secrets.model import MAX_ID_LENGTH, DeclaredSecret, slugify

log = logging.getLogger("lab.secrets")

#: Where the files were, and where an export goes. Adoption reads from here.
SECRETS_DIRNAME = "secrets"

#: The `app_setting` entity under which adoption is recorded, and the
#: `change_event.object_type` a declaration is logged under.
ENTITY = "secret_ref"

HEADER = """\
# A declared credential reference. NOT a credential.
#
# EXPORT ONLY. The database is the record (Proposal 0013); this file is what
# it said when it was written, and nothing reads it back.
#
# Everything in this file is safe to commit, render and log: a reference names
# where a value lives and is never the value. Forge API has no route that
# accepts one — `POST /api/secrets` takes this shape and nothing else.
#
# To put a value somewhere this reference can reach, use the store's own tool:
# `aws secretsmanager put-secret-value`, `az keyvault secret set`, `gcloud
# secrets versions add`, `databricks secrets put`, `CREATE SECRET`, or an
# `export` in the shell that starts the process.
"""


class SecretRegistryError(RuntimeError):
    """A declared-secret operation that cannot be satisfied, stated readably."""


def secrets_dir(root: Path) -> Path:
    return root / SECRETS_DIRNAME


def _check_id(candidate: str) -> str:
    """Refuse an id that is not a plain slug. Ids arrive from URL paths."""
    if not candidate or candidate != slugify(candidate) or len(candidate) > MAX_ID_LENGTH:
        raise SecretRegistryError(f"invalid secret id {candidate!r}")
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


def dump_secret(secret: DeclaredSecret) -> str:
    """The export form: what a file would say. Nothing reads it."""
    body = yaml.safe_dump(
        _plain(secret.model_dump(mode="python")),
        sort_keys=False, allow_unicode=True, default_flow_style=False,
    )
    return f"{HEADER}\n{body}"


@dataclass(frozen=True)
class LoadedSecrets:
    """Declared references, plus whatever could not be read. Empty errors, since rows."""

    secrets: tuple[DeclaredSecret, ...] = ()
    errors: tuple[str, ...] = ()


@dataclass(frozen=True)
class AdoptionReport:
    adopted: int = 0
    errors: tuple[str, ...] = ()


def _model(row: Any) -> DeclaredSecret:
    return DeclaredSecret(
        id=row.secret_key,
        name=row.name or row.reference,
        ref=row.reference,
        description=row.description,
        tags=tuple(row.tags or ()),
        notes=row.notes,
        created_at=_aware(row.created_at),
        updated_at=_aware(row.updated_at),
    )


def _declare(row: Any, secret: DeclaredSecret, key: str) -> None:
    """Write the declaration onto a reference row. The reference itself is the caller's."""
    row.secret_key = key
    row.name = secret.name
    row.provider = secret.provider
    row.description = secret.description
    row.tags = list(secret.tags)
    row.notes = secret.notes
    row.created_at = secret.created_at
    row.updated_at = secret.updated_at


def _audited(secret: DeclaredSecret) -> dict[str, Any]:
    return _plain(secret.model_dump(mode="python", exclude={"created_at", "updated_at"}))


def _by_key(session: Any, workspace_id: int, key: str) -> Any:
    from sqlalchemy import select  # noqa: PLC0415

    from lab.db.models import SecretRef  # noqa: PLC0415

    return session.execute(
        select(SecretRef).filter_by(workspace_id=workspace_id, secret_key=key)
    ).scalar_one_or_none()


def _by_reference(session: Any, workspace_id: int, reference: str) -> Any:
    from sqlalchemy import select  # noqa: PLC0415

    from lab.db.models import SecretRef  # noqa: PLC0415

    return session.execute(
        select(SecretRef).filter_by(workspace_id=workspace_id, reference=reference)
    ).scalar_one_or_none()


def _still_named(session: Any, row: Any) -> bool:
    """Whether an API or a connection still names this reference.

    A connection names its reference as a string (Proposal 0018: it is the
    one workspace object that carries a credential reference), so the match
    is on the reference itself rather than on a resolved id.
    """
    from sqlalchemy import exists, or_, select  # noqa: PLC0415

    from lab.db.models import Api, Connection  # noqa: PLC0415

    return bool(session.execute(select(or_(
        exists().where(
            Connection.workspace_id == row.workspace_id,
            Connection.secret_ref == row.reference,
        ),
        exists().where(Api.auth_secret_ref_id == row.id),
    ))).scalar_one())


def load_secrets(records: Records) -> LoadedSecrets:
    """Every declared reference in the workspace. Nothing is contacted."""
    from sqlalchemy import select  # noqa: PLC0415

    from lab.db.models import SecretRef  # noqa: PLC0415

    with records.session() as session:
        rows = session.execute(
            select(SecretRef)
            .filter_by(workspace_id=records.workspace_id)
            .where(SecretRef.secret_key.is_not(None))
            .order_by(SecretRef.created_at, SecretRef.secret_key)
        ).scalars().all()
        return LoadedSecrets(secrets=tuple(_model(r) for r in rows))


def load_secret(records: Records, secret_id: str) -> DeclaredSecret:
    _check_id(secret_id)
    with records.session() as session:
        row = _by_key(session, records.workspace_id, secret_id)
        if row is None:
            raise SecretRegistryError(f"no declared secret {secret_id!r}")
        return _model(row)


def create_secret(
    records: Records, secret: DeclaredSecret, *, actor_key: str | None = None
) -> DeclaredSecret:
    """Write down a reference. Duplicate ids and duplicate references refuse.

    The second check is the one worth stating. Two declarations of one
    reference are two names for one credential, and they will eventually
    disagree about what it is for -- which is precisely the ambiguity a
    single workspace-level registry exists to remove. A reference the corpus
    already names, and nobody has declared, is not a duplicate: it is the row
    this declaration lands on.
    """
    from sqlalchemy.exc import IntegrityError  # noqa: PLC0415

    from lab.db.audit import CREATED, record_change, resolve_user_id  # noqa: PLC0415
    from lab.db.models import SecretRef  # noqa: PLC0415

    key = _check_id(slugify(secret.name)[:MAX_ID_LENGTH])
    stored = secret.model_copy(update={"id": key})
    try:
        with records.session() as session:
            if _by_key(session, records.workspace_id, key) is not None:
                raise SecretRegistryError(
                    f"a declared secret with id {key!r} already exists. Rename this "
                    f"one, or edit the existing declaration — nothing here replaces one."
                )
            row = _by_reference(session, records.workspace_id, stored.ref)
            if row is not None and row.secret_key is not None:
                raise SecretRegistryError(
                    f"{stored.ref!r} is already declared, as {row.name!r}. One "
                    f"reference is one credential: a second name for it would be a "
                    f"second answer to where that credential comes from."
                )
            actor = resolve_user_id(session, actor_key)
            if row is None:
                row = SecretRef(
                    workspace_id=records.workspace_id, reference=stored.ref,
                    provider=stored.provider, created_by_id=actor,
                )
                session.add(row)
            _declare(row, stored, key)
            row.updated_by_id = actor
            if row.created_by_id is None:
                row.created_by_id = actor
            session.flush()
            record_change(
                session, workspace_id=records.workspace_id, object_type=ENTITY,
                action=CREATED, actor_user_id=actor, actor_key=actor_key,
                object_id=row.id, object_key=key, after=_audited(stored),
            )
    except IntegrityError as exc:
        raise SecretRegistryError(
            f"a declared secret with id {key!r} already exists."
        ) from exc
    return stored


def update_secret(
    records: Records, secret: DeclaredSecret, *, actor_key: str | None = None
) -> DeclaredSecret:
    """Change a declaration. Moving it onto a reference somebody else declared refuses."""
    from lab.db.audit import UPDATED, changed_fields, record_change, resolve_user_id  # noqa: PLC0415

    key = _check_id(secret.id)
    with records.session() as session:
        row = _by_key(session, records.workspace_id, key)
        if row is None:
            raise SecretRegistryError(f"no declared secret {key!r}")
        before = _audited(_model(row))
        clash = _by_reference(session, records.workspace_id, secret.ref)
        if clash is not None and clash.id != row.id:
            if clash.secret_key is not None:
                raise SecretRegistryError(
                    f"{secret.ref!r} is already declared, as {clash.name!r}"
                )
            # The reference moved onto a row the corpus made. That row is the
            # declaration now; the old one stays only while something names it.
            if _still_named(session, row):
                _undeclare(row)
            else:
                session.delete(row)
            session.flush()
            row = clash
        row.reference = secret.ref
        _declare(row, secret, key)
        actor = resolve_user_id(session, actor_key)
        row.updated_by_id = actor
        session.flush()
        after = _audited(secret)
        if changed_fields(before, after):
            record_change(
                session, workspace_id=records.workspace_id, object_type=ENTITY,
                action=UPDATED, actor_user_id=actor, actor_key=actor_key,
                object_id=row.id, object_key=key, before=before, after=after,
            )
    return secret


def _undeclare(row: Any) -> None:
    row.secret_key = None
    row.name = None
    row.description = None
    row.tags = None
    row.notes = None
    row.updated_at = None


def delete_secret(
    records: Records, secret_id: str, *, actor_key: str | None = None
) -> None:
    """Remove the declaration. The credential itself is untouched.

    Nothing follows the reference to a store, and an API or profile that
    names it keeps working exactly as before -- the declaration was a note
    about a reference, never the thing that made it resolvable. The row
    stays, merely seen, for as long as something names it.
    """
    from lab.db.audit import DELETED, record_change, resolve_user_id  # noqa: PLC0415

    key = _check_id(secret_id)
    with records.session() as session:
        row = _by_key(session, records.workspace_id, key)
        if row is None:
            raise SecretRegistryError(f"no declared secret {key!r}")
        before = _audited(_model(row))
        actor = resolve_user_id(session, actor_key)
        record_change(
            session, workspace_id=records.workspace_id, object_type=ENTITY,
            action=DELETED, actor_user_id=actor, actor_key=actor_key,
            object_id=row.id, object_key=key, before=before,
        )
        if _still_named(session, row):
            _undeclare(row)
            row.updated_by_id = actor
        else:
            session.delete(row)
        session.flush()


def read_files(root: Path) -> LoadedSecrets:
    """The files under ``secrets/``, as the registry read them before the flip."""
    base = secrets_dir(root)
    if not base.exists():
        return LoadedSecrets()

    found: list[DeclaredSecret] = []
    errors: list[str] = []
    for path in sorted(base.glob("*.yaml")):
        try:
            raw = yaml.safe_load(path.read_text("utf-8"))
            if not isinstance(raw, dict):
                raise ValueError("did not parse to a mapping")
            secret = DeclaredSecret.model_validate(raw)
        except Exception as exc:
            errors.append(f"{path.name}: {exc}")
            continue
        if secret.id != path.stem:
            errors.append(f"{path.name}: id {secret.id!r} does not match the file name")
            continue
        found.append(secret)
    found.sort(key=lambda s: (s.created_at, s.id))
    return LoadedSecrets(secrets=tuple(found), errors=tuple(errors))


def adopt_files(records: Records, root: Path) -> AdoptionReport:
    """Take the workspace's declaration files into rows, once.

    Run before the profiles are adopted, so a profile's reference lands on a
    row that already carries its declaration. A file declaring a reference
    that another declaration already holds is reported rather than allowed to
    make two names for one credential.
    """
    from lab.db.models import SecretRef  # noqa: PLC0415
    from lab.db.records import adopted, mark_adopted  # noqa: PLC0415

    errors: list[str] = []
    with records.session() as session:
        if adopted(session, records.workspace_id, ENTITY):
            return AdoptionReport()
        loaded = read_files(root)
        errors.extend(loaded.errors)
        count = 0
        for secret in loaded.secrets:
            row = _by_reference(session, records.workspace_id, secret.ref)
            if row is not None and row.secret_key not in (None, secret.id):
                errors.append(
                    f"{secret.id}.yaml: {secret.ref!r} is already declared as "
                    f"{row.secret_key!r}; not adopted"
                )
                continue
            if row is None:
                row = SecretRef(
                    workspace_id=records.workspace_id, reference=secret.ref,
                    provider=secret.provider,
                )
                session.add(row)
            _declare(row, secret, secret.id)
            count += 1
        session.flush()
        mark_adopted(
            session, records.workspace_id, ENTITY, note=f"{count} from {secrets_dir(root)}"
        )
    for error in errors:
        log.warning("secrets: %s was not adopted: %s", root, error)
    return AdoptionReport(adopted=count, errors=tuple(errors))


__all__ = [
    "ENTITY",
    "SECRETS_DIRNAME",
    "AdoptionReport",
    "LoadedSecrets",
    "SecretRegistryError",
    "adopt_files",
    "create_secret",
    "delete_secret",
    "dump_secret",
    "load_secret",
    "load_secrets",
    "read_files",
    "secrets_dir",
    "update_secret",
]
