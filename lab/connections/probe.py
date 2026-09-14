"""Reaching a connection, once, to find out whether it is there.

The ``Test connection`` step of create → configure → **test** → ready, for
either side. Open a session, run :data:`~lab.warehouse.base.PROBE`, close it,
and report which of four things happened. It does not run a person's query —
that is :mod:`lab.datasets.preview`, and keeping them apart is what lets the
test mean "your credentials are right" rather than "your credentials are right
and also your SQL is".

Nothing here knows a system by name. The connection carries a type, the type
names a :class:`~lab.warehouse.base.Warehouse`, and the warehouse knows how to
open a session and what its driver is called; what is here is the decision tree
and how each refusal is worded.
"""

from __future__ import annotations

import contextlib
import json
import subprocess
import sys
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from lab.connections.model import Connection
from lab.platform.drivers import driver_state
from lab.warehouse.base import (
    BLOCKED,
    FAILED,
    OK,
    PROBE,
    UNSUPPORTED,
    CredentialUnavailable,
    credential_for,
    open_session,
)


@dataclass(frozen=True)
class ConnectionTestResult:
    """What happened when we tried. Never carries a credential.

    ``context`` echoes the connection configuration back so an operator can see
    *which* system answered — host or account, user, and whichever session keys
    were set — without opening the file. Configuration is safe to show; a
    credential never enters this object.
    """

    status: str
    detail: str
    connection_id: str
    context: dict[str, str] = field(default_factory=dict)
    secret_ref: str | None = None

    @property
    def reached(self) -> bool:
        return self.status == OK

    def to_json(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "reached": self.reached,
            "detail": self.detail,
            "connection_id": self.connection_id,
            "secret_ref": self.secret_ref,
            "context": dict(sorted(self.context.items())),
            "probe": PROBE,
        }


def _blocked(connection: Connection, detail: str) -> ConnectionTestResult:
    return ConnectionTestResult(
        status=BLOCKED, detail=detail, connection_id=connection.id,
        context={k: v for k, v in sorted(connection.config.items())},
        secret_ref=connection.secret_ref,
    )


def _unsupported(connection: Connection, detail: str) -> ConnectionTestResult:
    return ConnectionTestResult(
        status=UNSUPPORTED, detail=detail, connection_id=connection.id,
        context={k: v for k, v in sorted(connection.config.items())},
        secret_ref=connection.secret_ref,
    )


def _configured(connection: Connection) -> tuple[Any, Any] | ConnectionTestResult:
    """The refusals that need no driver: not a warehouse, not configured, interactive.

    One place, so the attempt made here and the attempt made in a child cannot
    disagree about what is worth attempting.
    """
    spec = connection.warehouse
    if spec is None:
        return _blocked(
            connection,
            f"{connection.id!r} is a {connection.type!r} connection; only a "
            f"warehouse connection can be tested",
        )
    if missing := connection.missing_config:
        return _blocked(
            connection,
            f"not configured yet: {', '.join(missing)} still needed before a "
            f"connection can be attempted",
        )
    method = spec.method(connection.config.get("auth_method"))
    if method.interactive:
        return _blocked(
            connection,
            f"{method.label} needs a browser on the machine running Forge API, and a "
            f"server has none. Use a method a service can complete: "
            f"{', '.join(m.label for m in spec.auth_methods if not m.interactive)}",
        )
    return spec, method


def _said_for_a_person(connection: Any, method: Any, exc: Exception) -> str:
    """A driver's refusal, said for the person who configured the connection.

    ``DatabaseError: 390100 (28000): Failed to connect to DB: X:443. Incorrect
    username or password was specified.`` is the driver talking to a developer.
    The person reading it wants to know which of three things to check. Each
    branch names them, and who can fix it; the driver's own words stay at the
    end, because sometimes they are the answer.
    """
    raw = f"{type(exc).__name__}: {exc}"
    text = str(exc)
    config = connection.config or {}
    user = config.get("user") or "the user on the connection"
    account = config.get("account") or config.get("host") or "the account on the connection"
    ref = connection.secret_ref or "the credential reference"
    label = getattr(method, "label", None) or "the credential"

    if "390100" in text or "Incorrect username or password" in text \
            or "password authentication failed" in text or "28P01" in text:
        return (
            f"{account} refused the sign-in for {user!r}: wrong username or password. "
            f"Three things to check, in order -- the user name on the connection; the "
            f"value at {ref}, which is read in the shell that started Forge API and "
            f"has to be exported before it starts; and whether this account allows "
            f"password sign-in at all: an account on SSO or MFA usually does not, and "
            f"a programmatic access token or a key pair is the way in (change the "
            f"authentication method on the connection). Who can fix this: you, or "
            f"whoever administers the account. ({raw})"
        )
    if "390191" in text or "390201" in text or "Multi-factor" in text or "Duo" in text:
        return (
            f"{account} wants a second factor for {user!r}, which a server cannot "
            f"answer. Use a method a service can complete -- a programmatic access "
            f"token or a key pair -- or ask the account's administrator for a service "
            f"user without MFA. ({raw})"
        )
    if "250001" in text or "Failed to connect" in text or "could not connect" in text \
            or "Name or service not known" in text or "nodename nor servname" in text:
        return (
            f"nothing answered at {account}: the account identifier is wrong, or the "
            f"host is not reachable from this machine. Check the identifier against "
            f"the one in the provider's console; if it is right, this is a network "
            f"question. ({raw})"
        )
    if "does not exist or not authorized" in text or "002003" in text:
        return (
            f"{account} answered, but the object named does not exist or {user!r} may "
            f"not see it. Check the database, schema and warehouse on the connection, "
            f"and the role the user signs in with. ({raw})"
        )
    return f"{label} was presented and the connection failed: {raw}"


#: How long a child may take to import the driver, open a session, run the
#: probe and answer. Snowflake's own login timeout is 120s and it retries; a
#: probe that has not answered in this long is one nobody should keep waiting
#: for, and the sentence says the driver hung rather than that the warehouse
#: refused.
CHILD_TIMEOUT_SECONDS = 90.0

#: What the parent runs. Module-level so a test can substitute a child that
#: hangs, or one that dies, without a driver that does either.
_CHILD_COMMAND: list[str] = [sys.executable, "-m", "lab.connections.probe_child"]


def test_connection(
    connection: Connection,
    *,
    resolve_secret: Callable[[str], str | None] | None = None,
    connect: Callable[..., Any] | None = None,
    in_child: bool | None = None,
) -> ConnectionTestResult:
    """Open a session, run :data:`PROBE`, and report what happened.

    *Where* it happens is the point. With nothing injected, the attempt runs
    in a **child process** (:func:`_test_in_child`): a driver that hangs, or
    dies on an instruction this CPU lacks, takes the child with it, and the
    web process -- which serves every request -- answers with a sentence.
    Found the hard way on an amd64 image under emulation, where a Snowflake
    session froze every thread of the server at once and the only remedy was
    a restart. The import probe in :mod:`lab.platform.drivers` already
    applied this rule to *importing* a driver; this applies it to *using* one.

    ``connect`` and ``resolve_secret`` are injectable so the whole decision tree
    is testable without a warehouse or a driver. An injected ``connect`` runs
    here, in this process, because a fake cannot cross into a child.
    """
    if connect is not None or in_child is False:
        return _test_here(connection, resolve_secret=resolve_secret, connect=connect)
    return _test_in_child(connection, resolve_secret=resolve_secret)


def _test_in_child(
    connection: Connection, *, resolve_secret: Callable[[str], str | None] | None,
) -> ConnectionTestResult:
    """The attempt, made by a child process that is allowed to hang or die.

    The credential is resolved *here*, by the same path a saved connection
    always used, and handed to the child on stdin -- never on the command
    line, never in its environment -- so the child needs no database, no
    vault and no key. The child answers one JSON document; the parent reads
    it through a redactor armed with every value it handed over.
    """
    from lab.core.redaction import Redactor  # noqa: PLC0415

    ready = _configured(connection)
    if isinstance(ready, ConnectionTestResult):
        return ready
    spec, method = ready

    try:
        credential = credential_for(
            connection.secret_ref, resolve_secret=resolve_secret, required=method.needs_secret
        )
        values: dict[str, str] = {}
        if connection.secret_ref and credential.password:
            values[connection.secret_ref] = credential.password
        for key in method.references:
            reference = connection.config.get(key)
            if reference:
                value = credential.resolve(reference)
                if value:
                    values[reference] = value
    except CredentialUnavailable as exc:
        return _blocked(connection, str(exc))

    redactor: Redactor = credential.redactor
    context = {k: v for k, v in sorted(connection.config.items())}
    payload = json.dumps({
        "connection": connection.model_dump(mode="json"),
        "secrets": values,
    })

    try:
        done = subprocess.run(  # noqa: S603 - our own interpreter, a fixed argv
            list(_CHILD_COMMAND), input=payload, capture_output=True, text=True,
            timeout=CHILD_TIMEOUT_SECONDS,
        )
    except subprocess.TimeoutExpired:
        return _unsupported(
            connection,
            f"the {spec.label} driver did not answer within {CHILD_TIMEOUT_SECONDS:.0f}s "
            f"and was stopped. Nothing about the warehouse is known from this: the "
            f"driver hung on this machine, which a build for another architecture "
            f"can do under emulation. The server is unaffected.",
        )
    except OSError as exc:  # pragma: no cover - no interpreter to spawn
        return _unsupported(
            connection, f"the probe could not be started: {redactor.text(str(exc))}"
        )

    if done.returncode < 0:
        import signal  # noqa: PLC0415

        try:
            name = signal.Signals(-done.returncode).name
        except ValueError:  # pragma: no cover - exotic platforms
            name = f"signal {-done.returncode}"
        return _unsupported(
            connection,
            f"using the {spec.label} driver killed the process with {name}. The driver "
            f"is installed and cannot run on this machine -- typically a wheel built "
            f"for another architecture. No configuration fixes this; the build is "
            f"wrong for this CPU. The server is unaffected.",
        )
    if done.returncode != 0:
        lines = (done.stderr or "").strip().splitlines()
        said = redactor.text(lines[-1] if lines else f"exit status {done.returncode}")
        return _unsupported(
            connection,
            f"the probe itself failed rather than the connection: {said}",
        )
    try:
        answer = json.loads(done.stdout)
        return ConnectionTestResult(
            status=str(answer["status"]),
            detail=redactor.text(str(answer["detail"])),
            connection_id=str(answer.get("connection_id") or connection.id),
            context=dict(answer.get("context") or context),
            secret_ref=answer.get("secret_ref", connection.secret_ref),
        )
    except (ValueError, KeyError, TypeError) as exc:
        return _unsupported(
            connection,
            f"the probe answered something unreadable ({type(exc).__name__}); the "
            f"connection was not judged",
        )


def _test_here(
    connection: Connection,
    *,
    resolve_secret: Callable[[str], str | None] | None = None,
    connect: Callable[..., Any] | None = None,
) -> ConnectionTestResult:
    """The attempt, in this process. What the child runs, and what tests run."""
    ready = _configured(connection)
    if isinstance(ready, ConnectionTestResult):
        return ready
    spec, method = ready

    try:
        credential = credential_for(
            connection.secret_ref, resolve_secret=resolve_secret, required=method.needs_secret
        )
    except CredentialUnavailable as exc:
        return _blocked(connection, str(exc))

    redactor = credential.redactor
    context = {k: v for k, v in sorted(connection.config.items())}

    # Before the driver is imported into *this* process, find out whether
    # importing it is survivable. A wheel built for another architecture does
    # not raise ImportError; it raises a signal, and the `except` below would
    # never run because there would be nothing left to run it. `connect` is
    # injected in tests with a fake that imports nothing, so the probe is
    # skipped there -- it is the real driver this guards against.
    if connect is None:
        driver = driver_state(spec.driver)
        if not driver.usable:
            return ConnectionTestResult(
                status=UNSUPPORTED,
                detail=(
                    f"the {spec.label} driver cannot be loaded in this build, so the "
                    f"connection was not attempted: {driver.detail}"
                ),
                connection_id=connection.id, context=context,
                secret_ref=connection.secret_ref,
            )

    try:
        session = open_session(spec, connection.config, credential, connect=connect)
    except ImportError as exc:
        return ConnectionTestResult(
            status=UNSUPPORTED,
            detail=(
                f"{spec.unsupported_detail(redactor, exc)}; the connection could not "
                f"be attempted"
            ),
            connection_id=connection.id, context=context, secret_ref=connection.secret_ref,
        )
    except Exception as exc:
        return ConnectionTestResult(
            status=FAILED,
            detail=redactor.text(_said_for_a_person(connection, method, exc)),
            connection_id=connection.id, context=context, secret_ref=connection.secret_ref,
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
            connection_id=connection.id, context=context, secret_ref=connection.secret_ref,
        )
    finally:
        # A session left open is a real cost on a trial account, and closing is
        # not allowed to change what we report about the connection itself.
        with contextlib.suppress(Exception):
            session.close()

    return ConnectionTestResult(
        status=OK,
        detail=f"connected and {PROBE} returned",
        connection_id=connection.id, context=context, secret_ref=connection.secret_ref,
    )


__all__ = ["CHILD_TIMEOUT_SECONDS", "ConnectionTestResult", "test_connection"]
