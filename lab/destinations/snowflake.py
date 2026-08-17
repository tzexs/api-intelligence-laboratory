"""Reaching a Snowflake destination, once, to find out whether it is there.

The first destination the laboratory can actually contact. Its whole job is the
``Test Connection`` step of the create → configure → **test** → ready lifecycle:
open a session, run ``SELECT 1``, close it, and report which of four things
happened. It does not create tables, write rows, or hold a pool open.

**Why this is not routed through ``lab.runtime``.** Every HTTP request in the
laboratory goes through ``LabClient`` because that is where the host allowlist,
the request budget, the rate limiter, the recorder and the redactor live.
Snowflake does not speak HTTP to us -- it speaks its own driver protocol -- so
that path cannot carry it. What the driver does *not* get to skip is the part
that matters:

- the password is never configuration. It is resolved from the referenced
  profile's ``secret_ref``, once, here, at the moment of connecting;
- it is registered with a :class:`~lab.core.redaction.Redactor` **before** the
  driver is imported, so any exception text the driver produces is scrubbed
  before it reaches a caller, a log or an API response;
- nothing derived from the value is returned. The result carries the account,
  the user and the session context, which are configuration, and never the
  credential.

**Four outcomes, not two.** ``ok`` and ``failed`` are the obvious pair.
``blocked`` means the laboratory declined to try -- no profile, no secret,
missing configuration -- which is a statement about us, not about Snowflake.
``unsupported`` means the driver is not installed, which is a statement about
this build. Collapsing either into ``failed`` would report "your warehouse is
unreachable" about a warehouse nobody contacted.

The driver is an optional extra (``pip install -e '.[snowflake]'``). It is
imported inside the function so that every other part of the laboratory --
including the whole test suite -- runs without it.
"""

from __future__ import annotations

import contextlib
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from lab.core.redaction import Redactor
from lab.destinations.model import SNOWFLAKE, Destination
from lab.profiles.model import DESTINATION, AuthProfile

#: What the test is allowed to run. A literal, not a parameter: this function
#: exists to prove a session can be opened, and anything else would make it a
#: query interface nobody asked for.
PROBE = "SELECT 1"

OK = "ok"
FAILED = "failed"
BLOCKED = "blocked"
UNSUPPORTED = "unsupported"


@dataclass(frozen=True)
class SnowflakeTestResult:
    """What happened when we tried. Never carries a credential.

    ``context`` echoes the connection configuration back so an operator can see
    *which* warehouse answered -- account, user, and whichever session keys were
    set. It is built from ``destination.config``, which structurally cannot hold
    a secret, plus the profile id, which is a reference.
    """

    status: str
    detail: str
    destination_id: str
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
            "destination_id": self.destination_id,
            "auth_profile_id": self.auth_profile_id,
            "context": dict(sorted(self.context.items())),
            "probe": PROBE,
        }


def _blocked(destination: Destination, detail: str, profile_id: str | None = None):
    return SnowflakeTestResult(
        status=BLOCKED, detail=detail, destination_id=destination.id,
        context={k: v for k, v in sorted(destination.config.items())},
        auth_profile_id=profile_id,
    )


def _default_connect(**parameters: Any) -> Any:  # pragma: no cover - needs the driver
    import snowflake.connector  # noqa: PLC0415  (optional extra, imported on use)

    return snowflake.connector.connect(**parameters)


def test_connection(
    destination: Destination,
    profile: AuthProfile | None,
    *,
    resolve_secret: Callable[[str], str | None] | None = None,
    connect: Callable[..., Any] | None = None,
) -> SnowflakeTestResult:
    """Open a Snowflake session, run :data:`PROBE`, and report what happened.

    ``connect`` and ``resolve_secret`` are injectable so the whole decision tree
    is testable without a warehouse or a driver. The default ``connect`` imports
    the optional driver; the default ``resolve_secret`` uses the laboratory's
    own resolver, which is the same one an API request goes through.
    """
    if destination.type != SNOWFLAKE:
        return _blocked(
            destination,
            f"{destination.id!r} is a {destination.type!r} destination; "
            f"this tests {SNOWFLAKE!r} only",
        )

    if missing := destination.missing_config:
        return _blocked(
            destination,
            f"not configured yet: {', '.join(missing)} still needed before a "
            f"connection can be attempted",
        )

    if profile is None:
        return _blocked(
            destination,
            "no authentication profile is selected, so there is no credential to "
            "present. This is a configuration gap, not a failure to connect",
        )

    if not profile.usable_for(DESTINATION):
        return _blocked(
            destination,
            f"profile {profile.id!r} is declared for the {profile.category!r} side "
            f"and cannot authenticate a destination",
            profile.id,
        )

    if not profile.secret_ref:
        return _blocked(
            destination,
            f"profile {profile.id!r} names no secret_ref, so no password can be "
            f"resolved for it",
            profile.id,
        )

    resolver = resolve_secret
    if resolver is None:  # pragma: no cover - exercised via injection in tests
        from lab.runtime.secrets import default_resolver

        resolver = default_resolver().resolve

    redactor = Redactor()
    try:
        password = resolver(profile.secret_ref)
    except Exception as exc:
        return _blocked(
            destination,
            f"the credential behind {profile.secret_ref!r} could not be resolved: "
            f"{redactor.text(f'{type(exc).__name__}: {exc}')}. Nothing was sent",
            profile.id,
        )

    if not password:
        return _blocked(
            destination,
            f"no value is available at {profile.secret_ref!r}. Nothing was sent",
            profile.id,
        )

    # Registered before the driver exists, so a driver exception that quotes the
    # password cannot carry it out of this function.
    redactor.register(password)

    context = {k: v for k, v in sorted(destination.config.items())}
    parameters = {**destination.config, "password": password}
    opener = connect or _default_connect

    try:
        connection = opener(**parameters)
    except ImportError as exc:
        return SnowflakeTestResult(
            status=UNSUPPORTED,
            detail=(
                "the Snowflake driver is not installed in this build, so the "
                "connection could not be attempted. Install the optional extra: "
                f"pip install -e '.[snowflake]' ({redactor.text(str(exc))})"
            ),
            destination_id=destination.id, context=context, auth_profile_id=profile.id,
        )
    except Exception as exc:
        return SnowflakeTestResult(
            status=FAILED,
            detail=redactor.text(f"{type(exc).__name__}: {exc}"),
            destination_id=destination.id, context=context, auth_profile_id=profile.id,
        )

    try:
        cursor = connection.cursor()
        try:
            cursor.execute(PROBE)
            cursor.fetchone()
        finally:
            cursor.close()
    except Exception as exc:
        return SnowflakeTestResult(
            status=FAILED,
            detail=redactor.text(
                f"connected, but {PROBE} failed: {type(exc).__name__}: {exc}"),
            destination_id=destination.id, context=context, auth_profile_id=profile.id,
        )
    finally:
        # A session left open is a real cost on a trial account, and closing is
        # not allowed to change what we report about the connection itself.
        with contextlib.suppress(Exception):
            connection.close()

    return SnowflakeTestResult(
        status=OK,
        detail=f"connected and {PROBE} returned",
        destination_id=destination.id, context=context, auth_profile_id=profile.id,
    )
