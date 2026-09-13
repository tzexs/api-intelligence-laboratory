"""Reading and writing authentication profiles. The rows are the registry.

Until Proposal 0013 step 2 this module scanned ``profiles/<id>.yaml`` and the
database mirrored it. Now the row is the record, and the file is the shape an
export would write (0010 step 5): the same fields, the same guarantee that no
credential value can live in it, and the thing the file never had -- who made
it, recorded in the same transaction. Attribution matters most here of all
the workspace objects: "who named this credential" is a question somebody
will be asked.

What did not change, because it was the whole point of the file's position:
a profile is workspace-level and referenced by id from saved requests across
every project. Correcting the reference behind it corrects all of them, and
no project can hold a variant the others do not know about.

Two things the row resolves at write time and the file never could: the
``secret_ref`` row for the reference the profile names (created on first
sight, so "which credentials does this workspace use" is one query), and the
``api`` row for a bound API, when the corpus has been mirrored. Both may be
NULL; the strings the profile *says* are the record.

Every function takes a :class:`~lab.db.records.Records` and opens its own
transaction. SQLAlchemy is imported inside the functions: the model imports
without a database.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import yaml

from lab.db.records import Records, reference_row
from lab.profiles.model import AuthProfile, slugify
from lab.runtime.secrets import SecretConfigurationError, default_resolver

log = logging.getLogger("lab.profiles")

#: Where the files were, and where an export goes. Adoption reads from here.
PROFILES_DIRNAME = "profiles"

#: Ids are derived from names; bound the result so a pathological name cannot
#: produce a key -- or, on export, a path -- that something refuses.
MAX_ID_LENGTH = 64

#: The `app_setting` entity under which adoption is recorded.
ENTITY = "auth_profile"

HEADER = """\
# An authentication profile: how *you* authenticate. Reusable, owned by nobody.
#
# EXPORT ONLY. The database is the record (Proposal 0013); this file is what
# it said when it was written, and nothing reads it back.
#
# Not a property of an API — an API's requirement says what the provider
# demands, and that lives in corpus/. Not a property of a project either: the
# same key answers endpoints across several investigations, and a copy per
# project would be one credential turned into several configurations that drift.
#
# `secret_ref` is a REFERENCE. The value is resolved once, at the transport,
# behind the redactor, and never enters this repository, the interface, a
# manifest or the evidence tree. There is no field here a value could occupy.
#
# A type this build cannot execute is still a valid profile. It reports
# "unsupported for execution", which is a different thing from invalid — and a
# very different thing from `none`.
"""


class ProfileError(RuntimeError):
    """A profile operation that cannot be satisfied, stated readably."""


def profiles_dir(root: Path) -> Path:
    return root / PROFILES_DIRNAME


def _check_id(candidate: str) -> str:
    """Refuse an id that is not a plain slug. Ids arrive from URL paths."""
    if not candidate or candidate != slugify(candidate) or len(candidate) > MAX_ID_LENGTH:
        raise ProfileError(f"invalid authentication profile id {candidate!r}")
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


def dump_profile(profile: AuthProfile) -> str:
    """The export form: what a file would say. Nothing reads it."""
    body = yaml.safe_dump(
        _plain(profile.model_dump(mode="python")),
        sort_keys=False, allow_unicode=True, default_flow_style=False,
    )
    return f"{HEADER}\n{body}"


def _check_secret_ref(profile: AuthProfile) -> None:
    """A reference must name a provider this build can use, checked on save.

    The same check ``lab.acquire.registry`` runs on ``api.yaml`` and on a
    target, at the same moment: when the row is written, not when a request is
    finally attempted. A mistyped provider that surfaced at request time would
    read as "no credential" and send somebody to populate a vault Forge API
    never reads.
    """
    if not profile.secret_ref:
        return
    try:
        default_resolver().check(profile.secret_ref)
    except SecretConfigurationError as exc:
        raise ProfileError(f"secret_ref {profile.secret_ref!r}: {exc}") from exc


@dataclass(frozen=True)
class LoadedProfiles:
    """Profiles, plus whatever could not be read. Empty errors, since rows."""

    profiles: tuple[AuthProfile, ...] = ()
    errors: tuple[str, ...] = ()


@dataclass(frozen=True)
class AdoptionReport:
    adopted: int = 0
    errors: tuple[str, ...] = ()


def _model(row: Any) -> AuthProfile:
    return AuthProfile(
        id=row.profile_key,
        name=row.name,
        description=row.description,
        type=row.type,
        parameter=row.parameter,
        scheme=row.scheme or "Bearer",
        scopes=tuple(row.scopes or ()),
        secret_ref=row.secret_ref,
        bound_api=row.bound_api_key,
        tags=tuple(row.tags or ()),
        notes=row.notes,
        created_at=_aware(row.created_at),
        updated_at=_aware(row.updated_at),
    )


def _values(profile: AuthProfile) -> dict[str, Any]:
    """The row's own columns, from the model. The key and the two ids are the caller's."""
    return {
        "name": profile.name,
        "description": profile.description,
        "type": str(profile.type),
        "parameter": profile.parameter,
        "scheme": profile.scheme,
        "scopes": list(profile.scopes),
        "secret_ref": profile.secret_ref,
        "bound_api_key": profile.bound_api,
        "tags": list(profile.tags),
        "notes": profile.notes,
        "created_at": profile.created_at,
        "updated_at": profile.updated_at,
    }


def _audited(profile: AuthProfile) -> dict[str, Any]:
    return _plain(profile.model_dump(mode="python", exclude={"created_at", "updated_at"}))


def _find(session: Any, workspace_id: int, key: str) -> Any:
    from sqlalchemy import select  # noqa: PLC0415

    from lab.db.models import Profile  # noqa: PLC0415

    return session.execute(
        select(Profile).filter_by(workspace_id=workspace_id, profile_key=key)
    ).scalar_one_or_none()


def _bound_api_id(session: Any, workspace_id: int, api_key: str | None) -> int | None:
    """The `api` row for a bound API, if the corpus has been mirrored. May be NULL."""
    if not api_key:
        return None
    from sqlalchemy import select  # noqa: PLC0415

    from lab.db.models import Api  # noqa: PLC0415

    return session.execute(
        select(Api.id).filter_by(workspace_id=workspace_id, api_key=api_key)
    ).scalar_one_or_none()


def _resolve(session: Any, workspace_id: int, row: Any, profile: AuthProfile) -> None:
    """Fill the row from the model, ids included."""
    for name, value in _values(profile).items():
        setattr(row, name, value)
    reference = reference_row(session, workspace_id, profile.secret_ref)
    row.secret_ref_id = reference.id if reference is not None else None
    row.bound_api_id = _bound_api_id(session, workspace_id, profile.bound_api)


def load_profiles(records: Records) -> LoadedProfiles:
    """Every profile in the workspace. No project is involved."""
    from sqlalchemy import select  # noqa: PLC0415

    from lab.db.models import Profile  # noqa: PLC0415

    with records.session() as session:
        rows = session.execute(
            select(Profile)
            .filter_by(workspace_id=records.workspace_id)
            .order_by(Profile.created_at, Profile.profile_key)
        ).scalars().all()
        return LoadedProfiles(profiles=tuple(_model(r) for r in rows))


def load_profile(records: Records, profile_id: str) -> AuthProfile:
    _check_id(profile_id)
    with records.session() as session:
        row = _find(session, records.workspace_id, profile_id)
        if row is None:
            raise ProfileError(f"no authentication profile {profile_id!r}")
        return _model(row)


def create_profile(
    records: Records, profile: AuthProfile, *, actor_key: str | None = None
) -> AuthProfile:
    """A new profile. Refuses an id already in use; never overwrites one.

    The id is derived from the name, so this refuses a *name* that slugifies
    onto an existing profile, and never suffixes: a profile's whole value is
    being *one* configuration that several requests -- across several
    projects -- resolve to. A silent ``ocm-production-2`` would hand somebody a
    second credential configuration while they believed they were editing the
    first, which is precisely the drift moving profiles to the workspace was
    meant to end.
    """
    from sqlalchemy.exc import IntegrityError  # noqa: PLC0415

    from lab.db.audit import CREATED, record_change, resolve_user_id  # noqa: PLC0415
    from lab.db.models import Profile  # noqa: PLC0415

    _check_secret_ref(profile)
    key = _check_id(slugify(profile.name)[:MAX_ID_LENGTH])
    stored = profile.model_copy(update={"id": key})
    try:
        with records.session() as session:
            if _find(session, records.workspace_id, key) is not None:
                raise ProfileError(
                    f"an authentication profile with id {key!r} already exists. Rename "
                    f"this one, or edit the existing profile — nothing here replaces a "
                    f"profile, because saved requests in any project may already "
                    f"resolve to it."
                )
            actor = resolve_user_id(session, actor_key)
            row = Profile(
                workspace_id=records.workspace_id, profile_key=key,
                created_by_id=actor, updated_by_id=actor,
            )
            _resolve(session, records.workspace_id, row, stored)
            session.add(row)
            session.flush()
            record_change(
                session, workspace_id=records.workspace_id, object_type=ENTITY,
                action=CREATED, actor_user_id=actor, actor_key=actor_key,
                object_id=row.id, object_key=key, after=_audited(stored),
            )
    except IntegrityError as exc:
        raise ProfileError(
            f"an authentication profile with id {key!r} already exists."
        ) from exc
    return stored


def update_profile(
    records: Records, profile: AuthProfile, *, actor_key: str | None = None
) -> AuthProfile:
    from lab.db.audit import UPDATED, changed_fields, record_change, resolve_user_id  # noqa: PLC0415

    key = _check_id(profile.id)
    _check_secret_ref(profile)
    with records.session() as session:
        row = _find(session, records.workspace_id, key)
        if row is None:
            raise ProfileError(f"no authentication profile {key!r}")
        before = _audited(_model(row))
        after = _audited(profile)
        _resolve(session, records.workspace_id, row, profile)
        actor = resolve_user_id(session, actor_key)
        row.updated_by_id = actor
        session.flush()
        if changed_fields(before, after):
            record_change(
                session, workspace_id=records.workspace_id, object_type=ENTITY,
                action=UPDATED, actor_user_id=actor, actor_key=actor_key,
                object_id=row.id, object_key=key, before=before, after=after,
            )
    return profile


def delete_profile(
    records: Records, profile_id: str, *, actor_key: str | None = None
) -> None:
    """Remove a profile. Saved requests that named it are left alone.

    They become unresolvable and say so, exactly as one pointing at a vanished
    endpoint does. Rewriting somebody's saved intent as a side effect of
    tidying a list is not a thing this does quietly -- and with profiles
    shared across projects, a silent rewrite would reach work the person
    deleting it never saw.
    """
    from lab.db.audit import DELETED, record_change, resolve_user_id  # noqa: PLC0415

    key = _check_id(profile_id)
    with records.session() as session:
        row = _find(session, records.workspace_id, key)
        if row is None:
            raise ProfileError(f"no authentication profile {key!r}")
        before = _audited(_model(row))
        actor = resolve_user_id(session, actor_key)
        record_change(
            session, workspace_id=records.workspace_id, object_type=ENTITY,
            action=DELETED, actor_user_id=actor, actor_key=actor_key,
            object_id=row.id, object_key=key, before=before,
        )
        session.delete(row)
        session.flush()


def read_files(root: Path) -> LoadedProfiles:
    """The files under ``profiles/``, as the registry read them before the flip.

    Public because adoption and the tests need it. Errors are returned rather
    than raised: one hand-edited file is a repair job on one file.
    """
    base = profiles_dir(root)
    if not base.exists():
        return LoadedProfiles()

    found: list[AuthProfile] = []
    errors: list[str] = []
    for path in sorted(base.glob("*.yaml")):
        try:
            raw = yaml.safe_load(path.read_text("utf-8"))
            if not isinstance(raw, dict):
                raise ValueError("did not parse to a mapping")
            # Files written between Proposals 0004 and 0018 carry a side. The
            # model forbids unknown keys so that a credential value cannot hide
            # in one, and this is not that: it is a field the product stopped
            # reading. Dropped rather than refused, so a workspace's profiles
            # are not lost to a word nothing consults.
            raw.pop("category", None)
            profile = AuthProfile.model_validate(raw)
        except Exception as exc:
            errors.append(f"{path.name}: {exc}")
            continue
        if profile.id != path.stem:
            errors.append(f"{path.name}: id {profile.id!r} does not match the file name")
            continue
        found.append(profile)
    found.sort(key=lambda p: (p.created_at, p.id))
    return LoadedProfiles(profiles=tuple(found), errors=tuple(errors))


def adopt_files(records: Records, root: Path) -> AdoptionReport:
    """Take the workspace's profile files into rows, once. See the connection side."""
    from lab.db.models import Profile  # noqa: PLC0415
    from lab.db.records import adopted, mark_adopted  # noqa: PLC0415

    with records.session() as session:
        if adopted(session, records.workspace_id, ENTITY):
            return AdoptionReport()
        loaded = read_files(root)
        count = 0
        for profile in loaded.profiles:
            row = _find(session, records.workspace_id, profile.id)
            if row is None:
                row = Profile(workspace_id=records.workspace_id, profile_key=profile.id)
                session.add(row)
            _resolve(session, records.workspace_id, row, profile)
            count += 1
        session.flush()
        mark_adopted(
            session, records.workspace_id, ENTITY, note=f"{count} from {profiles_dir(root)}"
        )
    for error in loaded.errors:
        log.warning("profiles: %s was not adopted: %s", root, error)
    return AdoptionReport(adopted=count, errors=loaded.errors)


__all__ = [
    "ENTITY",
    "MAX_ID_LENGTH",
    "PROFILES_DIRNAME",
    "AdoptionReport",
    "LoadedProfiles",
    "ProfileError",
    "adopt_files",
    "create_profile",
    "delete_profile",
    "dump_profile",
    "load_profile",
    "load_profiles",
    "profiles_dir",
    "read_files",
    "update_profile",
]
