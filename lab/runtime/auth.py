"""Credential handling.

Mission section 10: isolate credentials. ``api.yaml`` holds only the *name* of
an environment variable; the value never enters the repository, and the
redactor is told about it so it cannot reach an artifact either.

Only the schemes milestone 1 needs are implemented. OAuth2 client credentials
is deliberately absent: with no Tier B credentials in scope there is no way to
test it, and an untested auth flow in the laboratory would be a liability
rather than a capability.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from enum import StrEnum

from lab.core.redaction import Redactor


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
    env_var: str | None = None
    header_name: str = "Authorization"
    query_param: str = "api_key"
    scheme: str = "Bearer"

    @property
    def required(self) -> bool:
        return self.mode is not AuthMode.NONE

    def available(self) -> bool:
        """Whether a real credential is present in the environment."""
        if self.mode is AuthMode.NONE:
            return True
        return bool(self.env_var and os.environ.get(self.env_var))

    def secret(self) -> str | None:
        if not self.env_var:
            return None
        return os.environ.get(self.env_var) or None

    def register_with(self, redactor: Redactor) -> None:
        """Teach the redactor this credential so it can never be recorded."""
        redactor.register(self.secret())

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
