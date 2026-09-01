"""A person who uses Forge API. Never their password.

The same negative claim every other model in Forge API makes, applied to
the one credential Forge API owns rather than borrows: there is no field
here a password could occupy, and ``extra="forbid"`` means a hand edit cannot
add one. What the file holds is ``password_ref`` -- a reference, exactly like an
API's ``secret_ref``, resolved at the moment of comparison and never before.

Two roles, and adding a third is a decision, not a configuration change:
``ROLES`` is closed for the same reason ``DESTINATION_TYPES`` is, so "what can
this build authorise?" has a truthful answer at all times.
"""

from __future__ import annotations

import re
from datetime import UTC, datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator

from lab.runtime.secrets import SecretConfigurationError, SecretRef
from lab.runtime.secrets.registry import known_providers

#: Reads the workspace. Runs nothing.
VIEWER = "viewer"
#: Edits configuration, and may plan a request — which sends nothing.
MEMBER = "member"
#: Also executes against real APIs and writes to destinations. This is what the
#: old ``user`` role could already do, which is why that is what it becomes:
#: demoting everybody would be a permission change disguised as a rename.
OPERATOR = "operator"
#: Also declares secret references, connects destinations, and manages members.
ADMIN = "admin"
#: Organisation level. The only role that may credential an API into the Store,
#: where anybody can take it.
OWNER = "owner"

#: Closed and ordered by capability. Kept in step with
#: :data:`lab.db.models.WORKSPACE_ROLES` by ``tests/test_permissions.py``.
ROLES: frozenset[str] = frozenset({VIEWER, MEMBER, OPERATOR, ADMIN, OWNER})

#: The role a plain account gets, and what ``user`` meant before this vocabulary
#: existed. Referenced by name so the rename has one home.
USER = OPERATOR

MAX_ID_LENGTH = 64


def now() -> datetime:
    return datetime.now(UTC)


def slugify(name: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", str(name).strip().lower()).strip("-")
    return slug or "someone"


class User(BaseModel):
    """An account, described by everything except the thing that proves it."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    id: str
    name: str
    role: str = USER
    #: Where this person's password lives. A reference; see the package
    #: docstring on why Forge API's own credential follows the same rule as
    #: every credential it borrows.
    password_ref: str
    #: The address Google must return for this person, and where a sign-in link
    #: is sent. Not a credential and not a second identity: it is matched, never
    #: trusted on its own, and an account without one simply cannot use either
    #: of those two doors.
    email: str | None = None
    description: str | None = None
    notes: str | None = None

    created_at: datetime = Field(default_factory=now)
    updated_at: datetime = Field(default_factory=now)

    @property
    def is_admin(self) -> bool:
        return self.role == ADMIN

    @field_validator("role")
    @classmethod
    def _known_role(cls, value: str) -> str:
        if value not in ROLES:
            raise ValueError(
                f"unknown role {value!r}; known: {sorted(ROLES)}. A role is added "
                f"when the product needs one, so this list stays an honest answer "
                f"to what this build can authorise."
            )
        return value

    @field_validator("email")
    @classmethod
    def _lowercase_email(cls, value: str | None) -> str | None:
        """Stored lowercase, because it is matched rather than displayed.

        Google returns a lowercase address; an account written by hand with a
        capital letter would silently never match, which is the kind of failure
        that gets diagnosed as "Google sign-in is broken".
        """
        cleaned = (value or "").strip().lower()
        if not cleaned:
            return None
        if "@" not in cleaned:
            raise ValueError(f"{value!r} is not an email address")
        return cleaned

    @field_validator("password_ref")
    @classmethod
    def _usable_reference(cls, value: str) -> str:
        text = (value or "").strip()
        if not text:
            raise ValueError(
                "a user needs a password reference — where the password lives, "
                "never the password. For example env:LAB_PASSWORD_ADA."
            )
        try:
            parsed = SecretRef.parse(text)
        except SecretConfigurationError as exc:
            raise ValueError(str(exc)) from exc
        if parsed.provider not in known_providers():
            raise ValueError(
                f"unknown secret provider {parsed.provider!r}. Implemented: "
                f"{', '.join(known_providers())}."
            )
        return text

    def to_json(self) -> dict[str, Any]:
        """Safe everywhere, by construction: there is no value in this object."""
        return {
            "id": self.id,
            "name": self.name,
            "role": self.role,
            "is_admin": self.is_admin,
            "password_ref": self.password_ref,
            "email": self.email,
            "description": self.description,
            "notes": self.notes,
            "created_at": self.created_at.isoformat(),
            "updated_at": self.updated_at.isoformat(),
        }

    def touched(self, **updates: Any) -> User:
        return self.model_copy(update={**updates, "updated_at": now()})
