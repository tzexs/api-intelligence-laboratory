"""Reading and writing accounts. The filesystem is the registry.

    users/<id>.yaml             who may sign in, and as what
    secrets/<id>.yaml           references, never values
    destinations/<id>.yaml      where data lands
    profiles/<id>.yaml          how you authenticate to somebody else

Same mechanism as its neighbours: a directory scan, no index, whole-file writes.

**Deleting the last user turns authentication off.** That is stated rather than
prevented, because the alternative -- refusing to delete the last account -- is
how somebody ends up locked out of a tool running on their own laptop with no
way back in. The workbench says which state it is in on every screen.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

import yaml

from lab.access.model import MAX_ID_LENGTH, User, slugify

USERS_DIRNAME = "users"

HEADER = """\
# An account. NOT a password.
#
# `password_ref` names where this person's password lives — an environment
# variable, or a vault. The value is read at the moment somebody signs in,
# compared, and dropped. It is never written here, and there is no field in this
# file it could occupy.
#
# To set one: export LAB_PASSWORD_<NAME>='…' before starting the workbench, or
# put it in the store the reference points at.
"""


class AccessError(RuntimeError):
    """An account operation that cannot be satisfied, stated readably."""


def users_dir(root: Path) -> Path:
    return root / USERS_DIRNAME


def _check_id(candidate: str) -> str:
    """Refuse an id that is not a plain slug. Ids arrive from URL paths."""
    if not candidate or candidate != slugify(candidate) or len(candidate) > MAX_ID_LENGTH:
        raise AccessError(f"invalid user id {candidate!r}")
    return candidate


def _plain(value: Any) -> Any:
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, dict):
        return {k: _plain(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_plain(v) for v in value]
    return value


def dump_user(user: User) -> str:
    body = yaml.safe_dump(
        _plain(user.model_dump(mode="python")),
        sort_keys=False, allow_unicode=True, default_flow_style=False,
    )
    return f"{HEADER}\n{body}"


@dataclass(frozen=True)
class LoadedUsers:
    """Accounts, plus whichever files could not be read.

    Errors are returned rather than raised -- with one consequence worth being
    explicit about: a users directory whose only file is broken loads as *no
    users*, which turns authentication off. So the workbench reports the error
    on every screen rather than quietly opening the door.
    """

    users: tuple[User, ...] = ()
    errors: tuple[str, ...] = ()

    @property
    def enabled(self) -> bool:
        """Whether authentication is on. One declared account is enough."""
        return bool(self.users)


def load_users(root: Path) -> LoadedUsers:
    base = users_dir(root)
    if not base.exists():
        return LoadedUsers()

    found: list[User] = []
    errors: list[str] = []
    for path in sorted(base.glob("*.yaml")):
        try:
            raw = yaml.safe_load(path.read_text("utf-8"))
            if not isinstance(raw, dict):
                raise ValueError("did not parse to a mapping")
            user = User.model_validate(raw)
        except Exception as exc:
            errors.append(f"{path.name}: {exc}")
            continue
        if user.id != path.stem:
            errors.append(f"{path.name}: id {user.id!r} does not match the file name")
            continue
        found.append(user)
    found.sort(key=lambda u: (u.created_at, u.id))
    return LoadedUsers(users=tuple(found), errors=tuple(errors))


def load_user(root: Path, user_id: str) -> User:
    _check_id(user_id)
    for user in load_users(root).users:
        if user.id == user_id:
            return user
    raise AccessError(f"no user {user_id!r}")


def user_by_email(root: Path, email: str) -> User:
    """The account for an address. Used by Google sign-in and by sign-in links.

    A missing match is an error rather than a quiet "create them an account":
    letting any verified Google address in would make the account list decorative
    — an admin decides who may sign in, and Google only proves who is knocking.
    """
    wanted = (email or "").strip().lower()
    for user in load_users(root).users:
        if user.email and user.email == wanted:
            return user
    raise AccessError(
        f"no account in this workbench has the address {wanted!r}. Signing in with "
        f"Google matches an account somebody already declared; it never creates one."
    )


def create_user(root: Path, user: User) -> User:
    taken = {u.id for u in load_users(root).users}
    user_id = _check_id(slugify(user.name)[:MAX_ID_LENGTH])
    if user_id in taken:
        raise AccessError(
            f"a user with id {user_id!r} already exists. Rename this one, or edit "
            f"the existing account — nothing here replaces one."
        )
    stored = user.model_copy(update={"id": user_id})
    path = users_dir(root) / f"{user_id}.yaml"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(dump_user(stored), encoding="utf-8")
    return stored


def update_user(root: Path, user: User) -> User:
    path = users_dir(root) / f"{_check_id(user.id)}.yaml"
    if not path.exists():
        raise AccessError(f"no user {user.id!r}")
    path.write_text(dump_user(user), encoding="utf-8")
    return user


def delete_user(root: Path, user_id: str) -> None:
    """Remove an account. The password, wherever it lives, is untouched."""
    path = users_dir(root) / f"{_check_id(user_id)}.yaml"
    if not path.exists():
        raise AccessError(f"no user {user_id!r}")
    path.unlink()
