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


#: Every authentication configuration a person can describe here. Wider than
#: what the transport can execute, deliberately: a requirement discovered in
#: phase 1 that we cannot satisfy is still worth writing down, and refusing to
#: let somebody record "this API wants OAuth2 and here is the reference to our
#: token" would push that knowledge out of the product entirely.
PROFILE_TYPES: frozenset[str] = frozenset(
    {
        "none",
        "api_key_header",
        "api_key_query",
        "bearer",
        "basic",
        "oauth2",
        "openid_connect",
        "mtls",
        # The three below were forced by real partner integrations, none of
        # which fits any of the eight above. See Proposal 0004 §C6.
        #
        # AppFolio. `oauth2` is a bare marker with no grant, no token endpoint
        # and no execution; this one is a token fetch, a cache and a refresh
        # margin, and calling both "oauth2" would make a configuration that
        # works and one that cannot look alike.
        "oauth2_client_credentials",
        # MRI. The username is `client_id/client_database/ws_user_id/partner_key`
        # -- an ordered list of parts joined by a separator, with the empty ones
        # dropped. A single `username` field cannot hold that, which is why this
        # is its own type rather than a flavour of `basic`.
        "basic_composite",
        # Yardi and RealPage. The credential travels *inside the request body*,
        # not in a header. Representable so the requirement can be recorded;
        # deliberately not executable until the placeholder design is reviewed,
        # because it is the one type that needs a secret to reach request
        # content, and `AuthProfile` structurally has no field a value can sit
        # in -- nor should it.
        "body_credential",
    }
)

#: The subset ``lab.runtime.auth.AuthMode`` can actually put on a request.
#: Everything else is configurable and reports ``unsupported for execution`` --
#: which is a different state from ``invalid`` and from ``none``.
EXECUTABLE_PROFILE_TYPES: frozenset[str] = frozenset(
    {"none", "api_key_header", "api_key_query", "bearer"}
)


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
    def executable(self) -> bool:
        """Whether this build's transport can attach this. Not whether it is valid."""
        return self.type in EXECUTABLE_PROFILE_TYPES

    @property
    def unsupported_detail(self) -> str | None:
        if self.executable:
            return None
        return (
            f"{self.type} is configured and preserved, but this build's transport cannot "
            f"present it. The profile is valid; only its execution is unavailable."
        )

    def to_candidate(self) -> Any:
        """This profile as a matching candidate. Structural, never a credential.

        Returns ``None`` for ``none``: there is nothing to offer, which is a
        different answer from offering something that does not fit.
        """
        from lab.bench.security import AuthCandidate

        scopes = frozenset(self.scopes) if self.scopes else None
        match self.type:
            case "none":
                return None
            case "api_key_header":
                return AuthCandidate(
                    type="apiKey", location="header", parameter=self.parameter
                )
            case "api_key_query":
                return AuthCandidate(
                    type="apiKey", location="query", parameter=self.parameter
                )
            case "bearer":
                return AuthCandidate(type="http", http_scheme=self.scheme.lower())
            case "basic":
                return AuthCandidate(type="http", http_scheme="basic")
            case "oauth2":
                return AuthCandidate(type="oauth2", scopes=scopes)
            case "openid_connect":
                return AuthCandidate(type="openIdConnect", scopes=scopes)
            case "mtls":
                return AuthCandidate(type="mutualTLS")
            case "oauth2_client_credentials":
                return AuthCandidate(type="oauth2", scopes=scopes)
            case "basic_composite":
                # Still HTTP Basic on the wire. What differs is how the username
                # is assembled, which is a configuration question and not a
                # matching one -- an endpoint requiring `http/basic` is
                # satisfied by this exactly as it is by `basic`.
                return AuthCandidate(type="http", http_scheme="basic")
            case "body_credential":
                # No scheme a specification can express: the credential is not
                # presented in a header at all. `unknown` rather than a guess,
                # so matching reports "cannot tell" instead of a false fit.
                return AuthCandidate(type="unknown")
        return None  # pragma: no cover - exhaustive above

    def to_auth_config(self) -> Any:
        """This profile as something the transport understands, or ``None``.

        ``None`` for every type the transport cannot attach. The caller blocks on
        that honestly rather than silently degrading to an unauthenticated
        request, which would make an unsupported mechanism indistinguishable
        from an endpoint that needs no credential.
        """
        from lab.runtime.auth import AuthConfig, AuthMode

        match self.type:
            case "none":
                return AuthConfig(mode=AuthMode.NONE)
            case "api_key_header":
                return AuthConfig(
                    mode=AuthMode.API_KEY_HEADER,
                    header_name=self.parameter or "Authorization",
                    secret_ref=self.secret_ref,
                )
            case "api_key_query":
                return AuthConfig(
                    mode=AuthMode.API_KEY_QUERY,
                    query_param=self.parameter or "api_key",
                    secret_ref=self.secret_ref,
                )
            case "bearer":
                return AuthConfig(
                    mode=AuthMode.BEARER, scheme=self.scheme, secret_ref=self.secret_ref
                )
        return None

    def touched(self, **updates: Any) -> AuthProfile:
        return self.model_copy(update={**updates, "updated_at": now()})


