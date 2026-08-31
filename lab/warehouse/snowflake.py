"""Opening a Snowflake session, and the credential handling that must precede it.

Extracted from ``lab.destinations.snowflake``, which had the only copy. It now
serves both sides — a destination that data lands in, and a source
:class:`~lab.connections.model.Connection` that a dataset reads from — because
the part that has to be right is the same part in both directions:

- the password is never configuration. It is resolved from the referenced
  profile's ``secret_ref``, once, at the moment of connecting;
- it is registered with a :class:`~lab.core.redaction.Redactor` **before** the
  driver is imported, so any exception text the driver produces is scrubbed
  before it reaches a caller, a log or an API response;
- nothing derived from the value is returned.

**Four outcomes, not two.** ``ok`` and ``failed`` are the obvious pair.
``blocked`` means Forge API declined to try -- no profile, no secret, missing
configuration -- which is a statement about us, not about Snowflake.
``unsupported`` means the driver is not installed, which is a statement about
this build. Collapsing either into ``failed`` would report "your warehouse is
unreachable" about a warehouse nobody contacted.

The driver is an optional extra (``pip install -e '.[snowflake]'``). It is
imported inside the function that connects, so every other part of Forge API --
including the whole test suite -- runs without it.

What this module deliberately does **not** decide: which configuration keys an
entity requires, which profile category may serve it, or how a refusal should be
worded. Those differ between a destination and a source and belong with each.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from lab.core.redaction import Redactor
from lab.profiles.model import AuthProfile

#: The statement a connection test is allowed to run. A literal, not a
#: parameter: the test exists to prove a session can be opened, and anything
#: else would make it a query interface nobody asked for.
PROBE = "SELECT 1"

OK = "ok"
FAILED = "failed"
BLOCKED = "blocked"
UNSUPPORTED = "unsupported"

#: Profile types Snowflake can actually present. Snowflake authenticates a
#: session with a user and a password: the user is connection metadata and lives
#: in ``config``, the password is the profile's ``secret_ref``. So only a
#: ``basic`` profile fits.
#:
#: This is a fact about Snowflake's connection mechanism, not a preference, and
#: it holds identically whether the warehouse is being written to or read from.
USABLE_PROFILE_TYPES: frozenset[str] = frozenset({"basic"})


def profile_refusal(profile: AuthProfile | None) -> str | None:
    """Why ``profile`` cannot open a Snowflake session, or ``None`` if it can.

    One answer, used by the connection test, by the preview, and by the view
    that decides whether to offer a profile in a picker — so a credential the
    interface offers is exactly a credential the transport will accept.

    **``category`` is deliberately not consulted.** It records which side a
    profile was declared for, and per :meth:`AuthProfile.usable_for` the thing
    it exists to stop is "a source API key selected as a warehouse credential".
    For a warehouse that is already stopped, and stopped more precisely, by
    :data:`USABLE_PROFILE_TYPES`: an ``api_key_query`` profile cannot present a
    user and a password whatever its category says.

    What a category check *would* block here is the legitimate case — one
    Snowflake login used to read and to write. Same account, same user, same
    secret; the direction data happens to flow through it is not a property of
    the credential, and making somebody keep two profiles for one login would
    produce exactly the drift the single-profile model exists to prevent.

    Note the asymmetry this leaves: the destination side still checks category
    in ``lab.destinations.snowflake``. That is untouched rather than endorsed —
    the same argument applies to it, and making the two agree is a change to
    behaviour somebody already relies on.
    """
    if profile is None:
        return (
            "no authentication profile is selected, so there is no credential to "
            "present. This is a configuration gap, not a failure to connect"
        )
    if profile.type not in USABLE_PROFILE_TYPES:
        return (
            f"profile {profile.id!r} is a {profile.type!r} configuration, and "
            f"Snowflake authenticates with a user and a password. Types that fit: "
            f"{sorted(USABLE_PROFILE_TYPES)}"
        )
    return None


class CredentialUnavailable(RuntimeError):
    """No password could be presented, and nothing was sent.

    Carries the reason already redacted, so a caller can put it straight into a
    ``blocked`` result without thinking about what it might contain.
    """


@dataclass(frozen=True)
class Credential:
    """A resolved password and a redactor that already knows it.

    The two travel together on purpose. A password without its redactor is a
    value somebody has to remember to scrub, and "somebody has to remember" is
    how a credential ends up in a log.
    """

    password: str
    redactor: Redactor


def credential_for(
    profile: AuthProfile,
    *,
    resolve_secret: Callable[[str], str | None] | None = None,
) -> Credential:
    """Resolve ``profile``'s secret, and arm a redactor with it.

    Only the steps that are identical on both sides live here: a profile that
    names no reference, a reference that will not resolve, and a reference that
    resolves to nothing. Whether the profile is the right *category*, and
    whether the entity is configured enough to attempt anything, are decided by
    the caller — those refusals need to name the thing being connected, and this
    module does not know what that is.

    :raises CredentialUnavailable: with a detail already safe to display.
    """
    if not profile.secret_ref:
        raise CredentialUnavailable(
            f"profile {profile.id!r} names no secret_ref, so no password can be "
            f"resolved for it"
        )

    resolver = resolve_secret
    if resolver is None:  # pragma: no cover - exercised via injection in tests
        from lab.runtime.secrets import default_resolver  # noqa: PLC0415

        resolver = default_resolver().resolve

    # A fresh redactor per call. It is armed below with this password and
    # nothing else, so it cannot outlive the value it exists to hide.
    redactor = Redactor()
    try:
        password = resolver(profile.secret_ref)
    except Exception as exc:
        raise CredentialUnavailable(
            f"the credential behind {profile.secret_ref!r} could not be resolved: "
            f"{redactor.text(f'{type(exc).__name__}: {exc}')}. Nothing was sent"
        ) from exc

    if not password:
        raise CredentialUnavailable(
            f"no value is available at {profile.secret_ref!r}. Nothing was sent"
        )

    # Registered before the driver exists, so a driver exception that quotes the
    # password cannot carry it out of the calling function.
    redactor.register(password)
    return Credential(password=password, redactor=redactor)


def _default_connect(**parameters: Any) -> Any:  # pragma: no cover - needs the driver
    import snowflake.connector  # noqa: PLC0415  (optional extra, imported on use)

    return snowflake.connector.connect(**parameters)


def open_session(
    config: dict[str, Any],
    credential: Credential,
    *,
    connect: Callable[..., Any] | None = None,
) -> Any:
    """Open a Snowflake session from ``config`` plus the resolved password.

    ``connect`` is injectable so every decision tree above this can be tested
    without a warehouse or a driver. An ``ImportError`` is allowed to propagate
    unchanged: it means the driver is absent, which is ``unsupported`` rather
    than ``failed``, and only the caller knows how to say that about the entity
    it is connecting.
    """
    opener = connect or _default_connect
    return opener(**{**config, "password": credential.password})
