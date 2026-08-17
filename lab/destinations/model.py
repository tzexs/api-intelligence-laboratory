"""Where ingested data is meant to land. The smallest thing that is not nothing.

Deliberately almost empty. A destination has an identity, a type, some
configuration and — the part this phase exists to establish — an
:class:`~lab.profiles.model.AuthProfile` *reference*, the same kind a saved
request holds. That is the whole claim being staked:

    one profile answers a source API and a destination alike

If it turns out during the first real integration that a warehouse's credential
is shaped unlike an API's, that is the moment to find out, and splitting the
type before then would have decided it blind.

There is no connector here, no schema for any particular platform, and no
execution. ``config`` is an open mapping precisely because nobody has earned the
right to name its keys yet: the first real destination will, and until then a
typed schema would be a guess wearing a type annotation.
"""

from __future__ import annotations

import re
from datetime import UTC, datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

#: What a destination can be. Open in spirit, closed in code: a member is added
#: when an integration needs it, so "which destinations does this support?" has
#: a truthful answer at all times rather than a hopeful one.
#:
#: ``snowflake`` is the second member and the first warehouse. Databricks,
#: BigQuery and the rest are deliberately absent: naming a type this build
#: cannot reach would make the list a wish rather than an answer.
SNOWFLAKE = "snowflake"

DESTINATION_TYPES: frozenset[str] = frozenset({"http", SNOWFLAKE})

#: The minimum a Snowflake connection needs before it can be attempted, and no
#: more. ``account`` and ``user`` identify *who connects where*; the password
#: comes from the referenced auth profile's ``secret_ref`` and never from here.
SNOWFLAKE_REQUIRED: tuple[str, ...] = ("account", "user")

#: Session context. Optional because ``SELECT 1`` -- which is all the connection
#: test does -- needs none of it, and requiring a warehouse to save a
#: half-configured destination would stop a person recording what they know.
SNOWFLAKE_OPTIONAL: tuple[str, ...] = ("warehouse", "database", "schema", "role")

SNOWFLAKE_KEYS: frozenset[str] = frozenset(SNOWFLAKE_REQUIRED + SNOWFLAKE_OPTIONAL)


def now() -> datetime:
    return datetime.now(UTC)


def slugify(name: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", str(name).strip().lower()).strip("-")
    return slug or "untitled"


class Destination(BaseModel):
    """A place data can be sent, described but not yet reachable.

    ``extra="forbid"`` and no value-shaped field, for the same reason a profile
    has none: this file is committed and shareable, and a credential belongs
    behind a reference resolved at the transport.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    id: str
    name: str
    description: str | None = None
    type: str = "http"
    #: Whatever the type needs. Untyped on purpose — see the module docstring.
    config: dict[str, Any] = Field(default_factory=dict)
    #: The workspace profile that authenticates writes here, by id. ``None``
    #: means none was chosen; nothing is inherited and nothing is defaulted,
    #: exactly as on a saved request.
    auth_profile_id: str | None = None
    notes: str | None = None

    created_at: datetime = Field(default_factory=now)
    updated_at: datetime = Field(default_factory=now)

    @field_validator("type")
    @classmethod
    def _known_type(cls, v: str) -> str:
        if v not in DESTINATION_TYPES:
            raise ValueError(
                f"unknown destination type {v!r}; known: {sorted(DESTINATION_TYPES)}. "
                f"A type is added when an integration needs it, so this list stays "
                f"an honest answer to what is supported."
            )
        return v

    @model_validator(mode="after")
    def _typed_config(self) -> Destination:
        """Per-type config checks, without a per-type model.

        ``config`` stays an open mapping -- the module docstring's reason still
        holds for every type nobody has integrated yet. What changes for a type
        we *have* integrated is that its keys are known, so an unknown key is a
        typo worth catching rather than an extension worth preserving.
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
        """Required keys this destination has not been given yet.

        A *state to render*, not an error to raise. Half-configured is a real
        stage of the create -> configure -> test -> ready lifecycle, and refusing
        to persist it would make the interface lose a person's work between two
        things they knew.
        """
        if self.type != SNOWFLAKE:
            return ()
        return tuple(k for k in SNOWFLAKE_REQUIRED if not self.config.get(k))

    @property
    def ready_to_test(self) -> bool:
        return not self.missing_config and self.auth_profile_id is not None

    def touched(self, **updates: Any) -> Destination:
        return self.model_copy(update={**updates, "updated_at": now()})
