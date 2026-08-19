"""Credential handling.

Mission section 10: isolate credentials. ``api.yaml`` holds only a *reference*
to a credential -- an environment variable name, or a ``secret_ref`` resolved by
a provider; the value never enters the repository, and the redactor is told
about it before the first request so it cannot reach an artifact either.

Where the value comes from is :mod:`lab.runtime.secrets`. This module keeps the
two questions apart on purpose:

    ``credential()``  is there one?    cheap, cached, NEVER returns the value
    ``secret()``      what is it?      only on the path that sends a request

Only the schemes milestone 1 needs are implemented. OAuth2 client credentials
is deliberately absent: with no Tier B credentials in scope there is no way to
test it, and an untested auth flow in the laboratory would be a liability
rather than a capability.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from lab.core.redaction import Redactor
from lab.runtime.secrets import (
    SecretResolver,
    SecretState,
    SecretStatus,
    SecretUnavailable,
    default_resolver,
)


class AuthMode(StrEnum):
    NONE = "none"
    BEARER = "bearer"
    API_KEY_HEADER = "api_key_header"
    API_KEY_QUERY = "api_key_query"


class CredentialState(StrEnum):
    """Which credential a request should carry.

    Mission section 6 requires studying authentication failure. Proposal 0001
    section 5 constrains how: exactly one deliberately-invalid credential per
    case, never enumeration, never a second guess. These three states are the
    only ones the client can produce, so an accidental credential-guessing loop
    is not expressible.
    """

    VALID = "valid"
    #: A syntactically well-formed but deliberately wrong credential.
    INVALID = "invalid"
    #: No credential at all, to characterise the unauthenticated response.
    ABSENT = "absent"


#: The single invalid credential used for every failure probe. A fixed constant
#: rather than a random string so probes are reproducible and so it is obvious
#: in a recorded interaction that nothing real was ever sent.
INVALID_CREDENTIAL = "lab-invalid-credential-0000000000"


@dataclass(frozen=True)
class AuthConfig:
    mode: AuthMode = AuthMode.NONE
    #: Name of the environment variable holding the secret. Never the secret.
    #: Retained beside ``secret_ref`` because every corpus entry uses it and
    #: because ``$OCM_API_KEY`` is what an operator types into a shell.
    env_var: str | None = None
    #: Provider-addressed reference, e.g. ``ocm/api-key`` or ``env:OCM_API_KEY``.
    #: Not a secret: safe to commit, render and log.
    secret_ref: str | None = None
    header_name: str = "Authorization"
    query_param: str = "api_key"
    scheme: str = "Bearer"
    #: Overridable for tests and future configuration. ``None`` uses the
    #: process-wide resolver, which is what makes the status cache shared across
    #: the many short-lived ``AuthConfig`` instances the corpus model produces.
    resolver: SecretResolver | None = None

    @property
    def required(self) -> bool:
        return self.mode is not AuthMode.NONE

    @property
    def ref(self) -> str | None:
        """The reference this credential lives behind, in provider form.

        ``env_var`` is sugar for an ``env:`` reference, so the two configuration
        styles converge here and nothing downstream has to know which was used.
        """
        if self.secret_ref:
            return self.secret_ref
        if self.env_var:
            return f"env:{self.env_var}"
        return None

    def _resolver(self) -> SecretResolver:
        return self.resolver or default_resolver()

    def credential(self) -> SecretState:
        """Present, absent, or unresolved. Never the value.

        Cheap enough to call while rendering: for a cacheable provider the
        resolver answers from memory, and ``api_surface`` builds one plan per
        endpoint -- 318 of them for Elexon.
        """
        if self.mode is AuthMode.NONE:
            # Not an opinion about a credential: this API declares no
            # authentication, so nothing is looked up. "Authentication is not
            # configured" and "the credential is missing" are different facts
            # and the caller is given both separately.
            return SecretState(
                SecretStatus.ABSENT,
                "this API declares no authentication, so no credential is looked up",
            )
        ref = self.ref
        if ref is None:
            return SecretState(
                SecretStatus.ABSENT,
                "the API declares authentication but names no secret_ref or env_var, so "
                "there is nowhere to look for a credential",
            )
        return self._resolver().status(ref)

    def available(self) -> bool:
        """Whether the credential situation blocks nothing.

        Deliberately *not* "a credential is present": an API needing none is
        satisfied. Callers that must tell ``absent`` from ``unresolved`` read
        :meth:`credential`, and every surface that reports to a human does.
        """
        if self.mode is AuthMode.NONE:
            return True
        return self.credential().status is SecretStatus.PRESENT

    def secret(self) -> str | None:
        """The value, resolved now. Only called from the execution path.

        Non-raising by design. A provider failure with ``required`` auth is
        already a blocked plan, so reaching here means the API is usable without
        a credential -- and sending unauthenticated is then the observation,
        exactly as it is when an environment variable is unset. The run manifest
        records the credential state, so a 403 is never silently attributed to
        the wrong cause.
        """
        if self.mode is AuthMode.NONE:
            return None
        ref = self.ref
        if ref is None:
            return None
        try:
            return self._resolver().resolve(ref)
        except SecretUnavailable:
            return None

    def register_with(self, redactor: Redactor) -> None:
        """Teach the redactor this credential so it can never be recorded.

        Called from ``LabClient.__init__``, i.e. before the client can send
        anything. If that order ever inverts, the first response body echoing a
        key would be written to disk verbatim.
        """
        redactor.register(self.secret())

    def attachment_scheme(self) -> str | None:
        """How a credential is attached, in words, from *configuration alone*.

        Never derived from a header value, and that is the point rather than a
        detail. The recorder used to compute this as the first token of the
        ``Authorization`` header -- which is the RFC scheme for ``bearer``, and
        for ``api_key_header`` with the default header name is **the key
        itself**, written into evidence unredacted. Reading it from the mode,
        the header name and the query parameter -- all of which are public
        configuration already shown in the workbench -- means there is no code
        path where a secret can become this string.
        """
        match self.mode:
            case AuthMode.NONE:
                return None
            case AuthMode.BEARER:
                return self.scheme
            case AuthMode.API_KEY_HEADER:
                return f"api_key_header:{self.header_name}"
            case AuthMode.API_KEY_QUERY:
                return f"api_key_query:{self.query_param}"
            case _:  # pragma: no cover - exhaustive
                return str(self.mode)

    def apply(
        self, state: CredentialState = CredentialState.VALID
    ) -> tuple[dict[str, str], dict[str, str]]:
        """Return ``(headers, query_params)`` for the requested credential state."""
        if self.mode is AuthMode.NONE or state is CredentialState.ABSENT:
            return {}, {}

        value = INVALID_CREDENTIAL if state is CredentialState.INVALID else self.secret()
        if value is None:
            # No credential configured and none requested as invalid: send
            # nothing rather than an empty header, which some APIs treat as a
            # different failure mode and would muddy the observation.
            return {}, {}

        match self.mode:
            case AuthMode.BEARER:
                return {self.header_name: f"{self.scheme} {value}"}, {}
            case AuthMode.API_KEY_HEADER:
                return {self.header_name: value}, {}
            case AuthMode.API_KEY_QUERY:
                return {}, {self.query_param: value}
            case _:  # pragma: no cover - exhaustive
                return {}, {}
