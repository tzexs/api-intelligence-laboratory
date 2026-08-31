"""A Connection: credentials for a system data can be read *out* of.

The source-side counterpart of :class:`~lab.destinations.model.Destination`, and
deliberately its mirror image rather than its generalisation. Both describe "a
system, some connection metadata, and a credential named by reference", and the
two were not merged into one type because they answer different questions and
will diverge: a destination needs a table to write into, a connection needs a
warehouse to run a query on, and neither field belongs on the other.

``snowflake`` is the first and so far only type. The abstraction that lets a
second one arrive is exactly the one the destination side already uses: a closed
:data:`CONNECTION_TYPES` set plus a per-type branch in the config validator. So
"which systems does this support?" has a truthful answer at all times rather
than a hopeful one, and adding Postgres means adding a member and a branch —
not implementing an interface somebody guessed at while there was one
implementation to guess from.

**No credential value can live here.** ``extra="forbid"`` and the absence of any
value-shaped field are structural: a hand-written file carrying ``password``
fails at load rather than putting a secret in the repository. The password is
reached through ``auth_profile_id`` → the profile's ``secret_ref``, resolved
once at the transport, behind the redactor.
"""

from __future__ import annotations

import re
from datetime import UTC, datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

SNOWFLAKE = "snowflake"

#: What a connection can be. One member, honestly. See the module docstring for
#: why this is a closed set rather than a plugin registry.
CONNECTION_TYPES: frozenset[str] = frozenset({SNOWFLAKE})

#: The minimum before a session can be *opened*. ``account`` and ``user``
#: identify who connects where; the password comes from the referenced profile.
SNOWFLAKE_REQUIRED: tuple[str, ...] = ("account", "user")

#: Session context, none of which ``SELECT 1`` needs.
SNOWFLAKE_OPTIONAL: tuple[str, ...] = ("warehouse", "database", "schema", "role")

SNOWFLAKE_KEYS: frozenset[str] = frozenset(SNOWFLAKE_REQUIRED + SNOWFLAKE_OPTIONAL)

#: The extra thing a *query* needs that a connection test does not.
#:
#: This is the one place the source side genuinely differs from the destination
#: side, and it is worth a separate predicate rather than a stricter
#: :data:`SNOWFLAKE_REQUIRED`. ``SELECT 1`` runs without a warehouse; a dataset's
#: query does not, because there is nothing to execute it on. Folding the two
#: together would either refuse to save a connection that tests fine, or offer a
#: preview that always fails with a message about compute the person never chose.
SNOWFLAKE_QUERY_REQUIRED: tuple[str, ...] = ("warehouse",)


def now() -> datetime:
    return datetime.now(UTC)


def slugify(name: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", str(name).strip().lower()).strip("-")
    return slug or "untitled"


class Connection(BaseModel):
    """Access to a system, described once and reused by every dataset on it."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    id: str
    name: str
    description: str | None = None
    type: str = SNOWFLAKE
    #: Connection metadata. Never a credential — see the module docstring.
    config: dict[str, Any] = Field(default_factory=dict)
    #: The workspace profile that authenticates here, by id. ``None`` means none
    #: was chosen; nothing is inherited and nothing is defaulted.
    auth_profile_id: str | None = None
    notes: str | None = None

    created_at: datetime = Field(default_factory=now)
    updated_at: datetime = Field(default_factory=now)

    @field_validator("type")
    @classmethod
    def _known_type(cls, v: str) -> str:
        if v not in CONNECTION_TYPES:
            raise ValueError(
                f"unknown connection type {v!r}; known: {sorted(CONNECTION_TYPES)}. "
                f"A type is added when an integration needs it, so this list stays "
                f"an honest answer to what is supported."
            )
        return v

    @model_validator(mode="after")
    def _typed_config(self) -> Connection:
        """Per-type config checks, without a per-type model.

        An unknown key is a typo worth catching rather than an extension worth
        preserving: for a type we have integrated, the keys are known.
        """
        if self.type != SNOWFLAKE:
            return self

        unknown = sorted(set(self.config) - SNOWFLAKE_KEYS)
        if unknown:
            raise ValueError(
                f"unknown snowflake config key(s) {unknown}; known: {sorted(SNOWFLAKE_KEYS)}. "
                f"Credentials are not configuration: the password comes from the "
                f"referenced auth profile's secret_ref."
            )
        for key in self.config:
            if not isinstance(self.config[key], str) or not self.config[key].strip():
                raise ValueError(f"snowflake config {key!r} must be a non-empty string")
        return self

    @property
    def missing_config(self) -> tuple[str, ...]:
        """Required keys this connection has not been given yet.

        A *state to render*, not an error to raise. Half-configured is a real
        stage of create → configure → test → ready, and refusing to persist it
        would make the interface lose a person's work between two things they
        knew.
        """
        if self.type != SNOWFLAKE:
            return ()
        return tuple(k for k in SNOWFLAKE_REQUIRED if not self.config.get(k))

    @property
    def missing_for_query(self) -> tuple[str, ...]:
        """What is still needed before a query could run. Superset of the above."""
        if self.type != SNOWFLAKE:
            return ()
        return self.missing_config + tuple(
            k for k in SNOWFLAKE_QUERY_REQUIRED if not self.config.get(k)
        )

    @property
    def ready_to_test(self) -> bool:
        return not self.missing_config and self.auth_profile_id is not None

    @property
    def ready_to_query(self) -> bool:
        return not self.missing_for_query and self.auth_profile_id is not None

    def touched(self, **updates: Any) -> Connection:
        return self.model_copy(update={**updates, "updated_at": now()})
