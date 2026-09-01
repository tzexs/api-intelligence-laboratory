"""Opening a Snowflake session, and the credential handling that must precede it.

Extracted from ``lab.destinations.snowflake``, which had the only copy. It now
serves both sides — a destination that data lands in, and a source
:class:`~lab.connections.model.Connection` that a dataset reads from — because
the part that has to be right is the same part in both directions:

- the password is never configuration. It is resolved from a ``secret_ref``,
  once, at the moment of connecting;
- it is registered with a :class:`~lab.core.redaction.Redactor` **before** the
  driver is imported, so any exception text the driver produces is scrubbed
  before it reaches a caller, a log or an API response;
- nothing derived from the value is returned.

**Four outcomes, not two.** ``ok`` and ``failed`` are the obvious pair.
``blocked`` means Forge API declined to try -- no reference, no secret, missing
configuration -- which is a statement about us, not about Snowflake.
``unsupported`` means the driver is not installed, which is a statement about
this build. Collapsing either into ``failed`` would report "your warehouse is
unreachable" about a warehouse nobody contacted.

The driver is an optional extra (``pip install -e '.[snowflake]'``). It is
imported inside the function that connects, so every other part of Forge API --
including the whole test suite -- runs without it.

What this module deliberately does **not** decide: which configuration keys an
entity requires, or how a refusal should be worded. Those belong with the thing
being connected.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from lab.core.redaction import Redactor

#: The statement a connection test is allowed to run. A literal, not a
#: parameter: the test exists to prove a session can be opened, and anything
#: else would make it a query interface nobody asked for.
PROBE = "SELECT 1"

OK = "ok"
FAILED = "failed"
BLOCKED = "blocked"
UNSUPPORTED = "unsupported"

#: Profile types Snowflake can present, for the destination side that still
#: reaches its credential through an :class:`~lab.profiles.model.AuthProfile`.
#:
#: A connection does not consult this: it names its own ``secret_ref``, so there
#: is no profile whose *type* could be wrong. This constant exists only until
#: the destination side is migrated onto connections too, and goes with it.
USABLE_PROFILE_TYPES: frozenset[str] = frozenset({"basic"})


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
    secret_ref: str | None,
    *,
    resolve_secret: Callable[[str], str | None] | None = None,
) -> Credential:
    """Resolve ``secret_ref``, and arm a redactor with what comes back.

    Takes the reference itself rather than something that holds one. It used to
    take an :class:`~lab.profiles.model.AuthProfile`, which meant a warehouse
    had to borrow an entity built to describe *API* authentication — header
    names, query parameters, OAuth grants — in order to name one string. The
    connection carries its own reference now, and this function only has to
    know how to resolve one.

    Only the steps that are identical everywhere live here: no reference, a
    reference that will not resolve, and a reference that resolves to nothing.
    Whether the entity is configured enough to attempt anything is the caller's
    decision — those refusals need to name the thing being connected, and this
    module does not know what that is.

    :raises CredentialUnavailable: with a detail already safe to display.
    """
    if not secret_ref:
        raise CredentialUnavailable(
            "no credential reference is set on this connection, so there is no "
            "password to present. This is a configuration gap, not a failure to "
            "connect"
        )

    resolver = resolve_secret
    if resolver is None:  # pragma: no cover - exercised via injection in tests
        from lab.runtime.secrets import default_resolver  # noqa: PLC0415

        resolver = default_resolver().resolve

    # A fresh redactor per call. It is armed below with this password and
    # nothing else, so it cannot outlive the value it exists to hide.
    redactor = Redactor()
    try:
        password = resolver(secret_ref)
    except Exception as exc:
        raise CredentialUnavailable(
            f"the credential behind {secret_ref!r} could not be resolved: "
            f"{redactor.text(f'{type(exc).__name__}: {exc}')}. Nothing was sent"
        ) from exc

    if not password:
        raise CredentialUnavailable(
            f"no value is available at {secret_ref!r}. Nothing was sent"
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
