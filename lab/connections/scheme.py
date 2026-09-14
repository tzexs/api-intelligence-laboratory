"""How a request to an API is authenticated: the scheme, apart from the credential.

A scheme is the *shape* of authentication -- which header or query parameter
carries the key, which word precedes a bearer token, which scopes a grant
covers. It is public configuration, safe to commit, render and log, and it is
kept apart on purpose from two neighbours: the credential, which is a
reference resolved once behind the redactor, and what the provider demands,
which is an endpoint's :class:`~lab.bench.model.SecurityRequirement` in the
corpus. Whether one satisfies the other is the matcher's question, and nothing
here answers it.

This is the vocabulary the authentication profile carried until Proposal 0018
turned every profile into an ``api`` connection (stage 5). It lives beside the
connection because that is where it belongs: an ``api`` connection's ``config``
names a scheme by these types, and :class:`Scheme` is what it becomes.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

#: Every authentication shape a person can describe here. Wider than what the
#: transport can execute, deliberately: a requirement discovered in phase 1
#: that we cannot satisfy is still worth writing down, and refusing to let
#: somebody record "this API wants OAuth2 and here is the reference to our
#: token" would push that knowledge out of the product entirely.
SCHEME_TYPES: frozenset[str] = frozenset(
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
        # content, and no model here has a field a value can sit in -- nor
        # should it.
        "body_credential",
    }
)

#: The subset ``lab.runtime.auth.AuthMode`` can actually put on a request.
#: Everything else is configurable and reports ``unsupported for execution`` --
#: which is a different state from ``invalid`` and from ``none``.
EXECUTABLE_SCHEME_TYPES: frozenset[str] = frozenset(
    {"none", "api_key_header", "api_key_query", "bearer"}
)

#: Shapes that present no secret of their own. ``none`` sends nothing; ``mtls``
#: is a certificate the transport would hold, not a value a reference resolves.
SECRETLESS_SCHEME_TYPES: frozenset[str] = frozenset({"none", "mtls"})


@dataclass(frozen=True)
class Scheme:
    """One authentication shape. Structural, and never a credential."""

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

    def __post_init__(self) -> None:
        if self.type not in SCHEME_TYPES:
            raise ValueError(
                f"unknown authentication scheme {self.type!r}; known: {sorted(SCHEME_TYPES)}"
            )

    @property
    def executable(self) -> bool:
        """Whether this build's transport can attach this. Not whether it is valid."""
        return self.type in EXECUTABLE_SCHEME_TYPES

    @property
    def needs_secret(self) -> bool:
        return self.type not in SECRETLESS_SCHEME_TYPES

    @property
    def unsupported_detail(self) -> str | None:
        if self.executable:
            return None
        return (
            f"{self.type} is configured and preserved, but this build's transport cannot "
            f"present it. The configuration is valid; only its execution is unavailable."
        )

    def sends(self) -> str | None:
        """Where the credential goes, in words, from configuration alone."""
        match self.type:
            case "api_key_header":
                return f"{self.parameter or 'Authorization'} header"
            case "api_key_query":
                return f"{self.parameter or 'api_key'} query"
            case "bearer":
                return f"Authorization: {self.scheme}"
        return None

    def to_candidate(self) -> Any:
        """This shape as a matching candidate. Structural, never a credential.

        Returns ``None`` for ``none``: there is nothing to offer, which is a
        different answer from offering something that does not fit.
        """
        from lab.bench.security import AuthCandidate  # noqa: PLC0415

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

    def to_auth_config(self, secret_ref: str | None) -> Any:
        """This shape as something the transport understands, or ``None``.

        ``None`` for every type the transport cannot attach. The caller blocks on
        that honestly rather than silently degrading to an unauthenticated
        request, which would make an unsupported mechanism indistinguishable
        from an endpoint that needs no credential.
        """
        from lab.runtime.auth import AuthConfig, AuthMode  # noqa: PLC0415

        match self.type:
            case "none":
                return AuthConfig(mode=AuthMode.NONE)
            case "api_key_header":
                return AuthConfig(
                    mode=AuthMode.API_KEY_HEADER,
                    header_name=self.parameter or "Authorization",
                    secret_ref=secret_ref,
                )
            case "api_key_query":
                return AuthConfig(
                    mode=AuthMode.API_KEY_QUERY,
                    query_param=self.parameter or "api_key",
                    secret_ref=secret_ref,
                )
            case "bearer":
                return AuthConfig(
                    mode=AuthMode.BEARER, scheme=self.scheme, secret_ref=secret_ref
                )
        return None


__all__ = ["EXECUTABLE_SCHEME_TYPES", "SCHEME_TYPES", "SECRETLESS_SCHEME_TYPES", "Scheme"]
