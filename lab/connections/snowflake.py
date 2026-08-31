"""Reaching a source Connection, once, to find out whether it is there.

The ``Test connection`` step of create → configure → **test** → ready, for the
source side. Open a session, run ``SELECT 1``, close it, and report which of
four things happened. It does not run a person's query — that is
:mod:`lab.datasets.preview`, and keeping them apart is what lets the test mean
"your credentials are right" rather than "your credentials are right and also
your SQL is".

The credential mechanics are in :mod:`lab.warehouse.snowflake` and are shared
with the destination side. What is here is only what differs: which profile
*category* may serve a source, and how each refusal is worded.
"""

from __future__ import annotations

import contextlib
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from lab.connections.model import SNOWFLAKE, Connection
from lab.profiles.model import SOURCE, AuthProfile
from lab.warehouse.snowflake import (
    BLOCKED,
    FAILED,
    OK,
    PROBE,
    UNSUPPORTED,
    USABLE_PROFILE_TYPES,
    CredentialUnavailable,
    credential_for,
    open_session,
)


@dataclass(frozen=True)
class ConnectionTestResult:
    """What happened when we tried. Never carries a credential.

    ``context`` echoes the connection configuration back so an operator can see
    *which* warehouse answered — account, user, and whichever session keys were
    set. It is built from ``connection.config``, which structurally cannot hold
    a secret, plus the profile id, which is a reference.
    """

    status: str
    detail: str
    connection_id: str
    context: dict[str, str] = field(default_factory=dict)
    auth_profile_id: str | None = None

    @property
    def reached(self) -> bool:
        """Whether Snowflake itself answered. Only ``ok`` means it did."""
        return self.status == OK

    def to_json(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "reached": self.reached,
            "detail": self.detail,
            "connection_id": self.connection_id,
            "auth_profile_id": self.auth_profile_id,
            "context": dict(sorted(self.context.items())),
            "probe": PROBE,
        }


def _blocked(
    connection: Connection, detail: str, profile_id: str | None = None
) -> ConnectionTestResult:
    return ConnectionTestResult(
        status=BLOCKED, detail=detail, connection_id=connection.id,
        context={k: v for k, v in sorted(connection.config.items())},
        auth_profile_id=profile_id,
    )


def test_connection(
    connection: Connection,
    profile: AuthProfile | None,
    *,
    resolve_secret: Callable[[str], str | None] | None = None,
    connect: Callable[..., Any] | None = None,
) -> ConnectionTestResult:
    """Open a Snowflake session, run :data:`PROBE`, and report what happened.

    ``connect`` and ``resolve_secret`` are injectable so the whole decision tree
    is testable without a warehouse or a driver.
    """
    if connection.type != SNOWFLAKE:
        return _blocked(
            connection,
            f"{connection.id!r} is a {connection.type!r} connection; "
            f"this tests {SNOWFLAKE!r} only",
        )

    if missing := connection.missing_config:
        return _blocked(
            connection,
            f"not configured yet: {', '.join(missing)} still needed before a "
            f"connection can be attempted",
        )

    if profile is None:
        return _blocked(
            connection,
            "no authentication profile is selected, so there is no credential to "
            "present. This is a configuration gap, not a failure to connect",
        )

    if not profile.usable_for(SOURCE):
        return _blocked(
            connection,
            f"profile {profile.id!r} is declared for the {profile.category!r} side "
            f"and cannot authenticate a source connection",
            profile.id,
        )

    if profile.type not in USABLE_PROFILE_TYPES:
        return _blocked(
            connection,
            f"profile {profile.id!r} is a {profile.type!r} configuration, and "
            f"Snowflake authenticates with a user and a password. Types that fit: "
            f"{sorted(USABLE_PROFILE_TYPES)}",
            profile.id,
        )

    try:
        credential = credential_for(profile, resolve_secret=resolve_secret)
    except CredentialUnavailable as exc:
        return _blocked(connection, str(exc), profile.id)

    redactor = credential.redactor
    context = {k: v for k, v in sorted(connection.config.items())}

    try:
        session = open_session(connection.config, credential, connect=connect)
    except ImportError as exc:
        return ConnectionTestResult(
            status=UNSUPPORTED,
            detail=(
                "the Snowflake driver is not installed in this build, so the "
                "connection could not be attempted. Install the optional extra: "
                f"pip install -e '.[snowflake]' ({redactor.text(str(exc))})"
            ),
            connection_id=connection.id, context=context, auth_profile_id=profile.id,
        )
    except Exception as exc:
        return ConnectionTestResult(
            status=FAILED,
            detail=redactor.text(f"{type(exc).__name__}: {exc}"),
            connection_id=connection.id, context=context, auth_profile_id=profile.id,
        )

    try:
        cursor = session.cursor()
        try:
            cursor.execute(PROBE)
            cursor.fetchone()
        finally:
            cursor.close()
    except Exception as exc:
        return ConnectionTestResult(
            status=FAILED,
            detail=redactor.text(
                f"connected, but {PROBE} failed: {type(exc).__name__}: {exc}"),
            connection_id=connection.id, context=context, auth_profile_id=profile.id,
        )
    finally:
        # A session left open is a real cost on a trial account, and closing is
        # not allowed to change what we report about the connection itself.
        with contextlib.suppress(Exception):
            session.close()

    return ConnectionTestResult(
        status=OK,
        detail=f"connected and {PROBE} returned",
        connection_id=connection.id, context=context, auth_profile_id=profile.id,
    )
