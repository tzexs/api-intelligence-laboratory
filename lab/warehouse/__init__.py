"""Reaching a warehouse. Shared by whichever side of an integration needs one.

A warehouse is a destination when data lands in it and a source when data is
read out of it, and the *credential mechanics* are identical in both directions:
resolve a reference, register the value with a redactor before the driver can
quote it, open a session. That part lives here once, so there is one
implementation of the rule that a password never reaches a log or a response.

What does **not** live here is anything entity-shaped. Which configuration keys
are required, which profile types fit, and what a refusal should say are
properties of the thing being connected, and they stay with it.
"""

from lab.warehouse.snowflake import (
    BLOCKED,
    FAILED,
    OK,
    PROBE,
    UNSUPPORTED,
    USABLE_PROFILE_TYPES,
    Credential,
    CredentialUnavailable,
    credential_for,
    open_session,
)

__all__ = [
    "BLOCKED",
    "FAILED",
    "OK",
    "PROBE",
    "UNSUPPORTED",
    "USABLE_PROFILE_TYPES",
    "Credential",
    "CredentialUnavailable",
    "credential_for",
    "open_session",
]
