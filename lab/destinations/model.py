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

from pydantic import BaseModel, ConfigDict, Field, field_validator

#: What a destination can be. Open in spirit, closed in code: a member is added
#: when an integration needs it, so "which destinations does this support?" has
#: a truthful answer at all times rather than a hopeful one.
DESTINATION_TYPES: frozenset[str] = frozenset({"http"})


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

    def touched(self, **updates: Any) -> Destination:
        return self.model_copy(update={**updates, "updated_at": now()})
