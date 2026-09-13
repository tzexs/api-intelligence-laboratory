"""Authentication profiles: how a person authenticates, reusable everywhere.

A profile is deliberately owned by *nobody*. It is not a property of an API --
an API's requirement says what the provider demands, and that lives in the
corpus. It is not a property of a project either: the same corporate API key
answers endpoints across several investigations, and copying it per project
would make one credential into several configurations that drift.

So it sits at the top level, beside ``corpus/`` and ``projects/``, and is
referenced by id from the saved requests that select it, across every project.

A profile is for an API, and only for an API. It used to carry a ``category``
saying which *side* it authenticated -- ``source``, ``destination`` or
``both`` -- from the time a warehouse reached its password through a profile
too. A warehouse has no scheme to describe: it wants a user, which is in the
connection's ``config``, and a password, which the connection names itself
(:attr:`~lab.connections.model.Connection.secret_ref`). Once nothing on the
destination side read a profile, ``usable_for`` was checked nowhere and the
field could only ever answer yes -- and a field that can never answer no
enforces nothing. Proposal 0018 stage 1 removed it rather than narrowing it.
The one axis a profile keeps is how *far* it reaches:
:attr:`AuthProfile.bound_api`.

**No secret value can live here.** ``extra="forbid"`` and the absence of any
value-shaped field are structural; ``secret_ref`` is a reference, resolved once
at the transport, behind the redactor.
"""

from __future__ import annotations

import re
from datetime import UTC, datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator

from lab.connections.scheme import EXECUTABLE_SCHEME_TYPES, SCHEME_TYPES, Scheme


def now() -> datetime:
    return datetime.now(UTC)


def slugify(name: str) -> str:
    """A filesystem-safe id from a human name.

    The same rule projects use. Duplicated as a three-line function rather than
    imported from ``lab.projects``, because a profile depending on the project
    package is exactly the ownership this phase removed.
    """
    slug = re.sub(r"[^a-z0-9]+", "-", name.strip().lower()).strip("-")
    return slug or "untitled"


#: The scheme vocabulary is the connection's now (Proposal 0018 §3.1, stage
#: 3): an ``api`` connection carries what a profile carried. Both names stay
#: until stage 5 removes the profile, and they are one set so the two cannot
#: drift while both exist.
PROFILE_TYPES: frozenset[str] = SCHEME_TYPES
EXECUTABLE_PROFILE_TYPES: frozenset[str] = EXECUTABLE_SCHEME_TYPES


class AuthProfile(BaseModel):
    """An authentication configuration a person holds, across the workspace.

    Not a property of any API. A profile describes *how the user authenticates*,
    an endpoint's :class:`~lab.bench.model.SecurityRequirement` describes *what
    the provider demands*, and whether one satisfies the other is decided by the
    matching function phase 1 already has. That separation is why one profile
    can serve several APIs without being copied per API.

    **No secret value can live here.** ``extra="forbid"`` means a hand-written
    file carrying ``secret``, ``token`` or ``password`` fails at load rather
    than putting a credential in the repository; the only credential-shaped
    field is ``secret_ref``, which is a reference and is safe to commit, render
    and log. Resolving it happens once, at the transport, behind the redactor.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    id: str
    name: str
    description: str | None = None
    type: str = "none"

    #: The header or query parameter the key travels in, for the api_key types.
    parameter: str | None = None
    #: The word before the token for ``bearer``. Not always "Bearer": OCPI sends
    #: ``Authorization: Token …``, and calling that bearer would make a mismatch
    #: look like a match.
    scheme: str = "Bearer"
    #: Scopes this configuration is known to carry, for oauth2 and OIDC. Empty
    #: means *undeclared*, which the matcher treats as unknown rather than as
    #: "none" -- a requirement naming scopes cannot be declared satisfied by a
    #: configuration whose scopes nobody stated.
    scopes: tuple[str, ...] = ()
    #: Where the credential lives, in provider form. Never the credential.
    secret_ref: str | None = None

    #: The API this profile answers, when it answers only one. ``None`` means
    #: workspace-wide.
    #:
    #: The one axis a profile has. Which *side* it authenticated used to be a
    #: second one (``category``, Proposal 0004 §1) and went with Proposal 0018
    #: stage 1, once the destination side stopped referencing profiles at all;
    #: how *far* a profile reaches is a different question and is still asked.
    #:
    #: Open Charge Map's key answers Open Charge Map and nothing else. That is
    #: this field: see :meth:`answers_api`.
    bound_api: str | None = None

    #: Free strings, for filtering a list. Same rule as a project's:
    #: **nothing may ever resolve by tag.** A tag must never decide which
    #: profile answers a request -- that is what :attr:`bound_api` is for.
    tags: tuple[str, ...] = ()

    notes: str | None = None

    created_at: datetime = Field(default_factory=now)
    updated_at: datetime = Field(default_factory=now)

    @field_validator("type")
    @classmethod
    def _known_type(cls, v: str) -> str:
        if v not in PROFILE_TYPES:
            raise ValueError(f"unknown profile type {v!r}; known: {sorted(PROFILE_TYPES)}")
        return v

    @field_validator("tags", mode="before")
    @classmethod
    def _clean_tags(cls, v: Any) -> Any:
        """Strip, drop blanks, de-duplicate case-insensitively, keep order."""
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

    def answers_api(self, api_id: str | None) -> bool:
        """Whether this profile may be offered for a request against ``api_id``.

        An unbound profile answers anything. A bound one answers only its own
        API -- and answers *nothing* when the caller names no API at all, since
        "which API is this for?" being unknown is not a reason to offer a
        credential that only works for one.
        """
        if self.bound_api is None:
            return True
        return api_id is not None and self.bound_api == api_id

    @property
    def scheme_(self) -> Scheme:
        """The shape this profile presents, as the connection carries it."""
        return Scheme(
            type=self.type, parameter=self.parameter, scheme=self.scheme,
            scopes=self.scopes,
        )

    @property
    def executable(self) -> bool:
        """Whether this build's transport can attach this. Not whether it is valid."""
        return self.scheme_.executable

    @property
    def unsupported_detail(self) -> str | None:
        return self.scheme_.unsupported_detail

    def to_candidate(self) -> Any:
        """This profile as a matching candidate. Structural, never a credential."""
        return self.scheme_.to_candidate()

    def to_auth_config(self) -> Any:
        """This profile as something the transport understands, or ``None``."""
        return self.scheme_.to_auth_config(self.secret_ref)

    def touched(self, **updates: Any) -> AuthProfile:
        return self.model_copy(update={**updates, "updated_at": now()})


