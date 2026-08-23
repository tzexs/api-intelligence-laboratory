"""A credential this workspace intends to use, named and never held.

The smallest model in the laboratory, and the one with the strongest negative
claim: **there is no field here a secret value could occupy**, and
``extra="forbid"`` means a hand edit cannot add one. A file that parses is a file
with no credential in it, which is what makes ``secrets/*.yaml`` committable.

What it *is* is a reference plus the words that make it findable::

    id: yardi-soap-password
    name: Yardi SOAP password
    ref: aws:prod/lab/yardi#password

The reference is validated at construction against the providers this build
implements, so a typo in ``azrue:`` fails when the file is written rather than
when a run is finally attempted -- the same rule the corpus loader applies to an
``api.yaml``, and for the same reason: an unknown provider must never be able to
degrade into "no credential here".
"""

from __future__ import annotations

import re
from datetime import UTC, datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator

from lab.runtime.secrets import SecretConfigurationError, SecretRef
from lab.runtime.secrets.registry import known_providers

#: Ids are derived from names; bound the result so a pathological name cannot
#: produce a path the filesystem refuses.
MAX_ID_LENGTH = 64


def now() -> datetime:
    return datetime.now(UTC)


def slugify(name: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", str(name).strip().lower()).strip("-")
    return slug or "untitled"


class DeclaredSecret(BaseModel):
    """One credential reference the workspace has written down.

    Declaring one grants nothing. It does not create a secret in a store, it
    does not fetch one, and it does not authorise a request: an API or a profile
    still has to name the reference for anything to be sent. What it does is let
    an operator record a decision -- "the Yardi password is this reference" --
    and immediately see whether this machine can reach it.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    id: str
    #: What a person calls it. Free text, and never used to resolve anything.
    name: str
    #: ``[provider:]path``. The only form of a credential this file may hold.
    ref: str
    description: str | None = None
    #: Free strings for filtering a list, with the rule projects' tags follow:
    #: **nothing may ever resolve by tag.** A tag must never select a credential.
    tags: tuple[str, ...] = ()
    notes: str | None = None

    created_at: datetime = Field(default_factory=now)
    updated_at: datetime = Field(default_factory=now)

    @field_validator("ref")
    @classmethod
    def _usable_reference(cls, value: str) -> str:
        """A reference this build can actually route. Checked at write time.

        Deliberately strict about the provider and deliberately silent about the
        path: the path grammar belongs to the provider that owns it, and a rule
        here would be this module guessing at AWS's addressing.
        """
        text = (value or "").strip()
        if not text:
            raise ValueError("a declared secret needs a reference")
        try:
            parsed = SecretRef.parse(text)
        except SecretConfigurationError as exc:
            raise ValueError(str(exc)) from exc
        if parsed.provider not in known_providers():
            raise ValueError(
                f"unknown secret provider {parsed.provider!r}. Implemented: "
                f"{', '.join(known_providers())}. A reference with no provider "
                f"prefix is an environment variable."
            )
        return text

    @field_validator("tags", mode="before")
    @classmethod
    def _clean_tags(cls, v: Any) -> Any:
        if v is None:
            return ()
        if isinstance(v, str):
            v = [v]
        seen: set[str] = set()
        out: list[str] = []
        for tag in v:
            cleaned = str(tag).strip()
            if not cleaned or cleaned.lower() in seen:
                continue
            seen.add(cleaned.lower())
            out.append(cleaned)
        return tuple(out)

    @property
    def provider(self) -> str:
        """Which store this reference addresses. Derived, never stored twice."""
        return SecretRef.parse(self.ref).provider

    def touched(self, **updates: Any) -> DeclaredSecret:
        return self.model_copy(update={**updates, "updated_at": now()})
