"""Signing in: the one place a password value exists in this process.

Worth stating plainly, because the laboratory's central rule is that a
credential never enters the workbench through the interface. This is the
exception, and it is a different kind of credential: not a secret borrowed from
a provider to authenticate *us to them*, but the one that authenticates a person
to this instrument. It cannot be a reference typed by the caller for the obvious
reason -- proving you know it is the entire mechanism.

So the rule here is narrower and enforced by shape:

- the value exists in ``authenticate``'s parameter, is compared, and is dropped.
  It is never returned, stored, logged, or put in a session;
- what the process keeps is a random token with no relationship to it;
- the *stored* side is a reference, resolved through the same resolver an API
  credential goes through. Nothing on disk holds a password.

**Hash or plaintext, and the difference is visible.** If the resolved value is a
``pbkdf2_sha256$…`` string it is verified as a hash. Anything else is compared
as a plaintext password -- which is what an ``export`` in a shell gives you, and
is the same exposure as every other credential this laboratory reads from the
environment. Both comparisons are constant-time; :func:`hash_password` exists so
an operator can put the stronger form in their vault.

**Sessions are in memory.** They die with the process, which for a local
instrument is a feature: there is no session file to steal, and restarting is a
complete logout.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import secrets
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from lab.access.model import User
from lab.access.registry import AccessError, load_user, load_users

#: The cookie a signed-in browser carries. HttpOnly and SameSite=Lax are set at
#: the route; the name is here so the app and the tests agree on one string.
SESSION_COOKIE = "lab_session"

#: How long a session lasts without being used. Twelve hours: a working day,
#: after which an unattended browser on a shared machine stops being a way in.
SESSION_TTL_SECONDS = 12 * 60 * 60

#: PBKDF2 cost. Deliberately not a tunable in a file somebody might lower.
_ITERATIONS = 480_000
_MARKER = "pbkdf2_sha256"


def hash_password(password: str, *, salt: bytes | None = None) -> str:
    """``pbkdf2_sha256$iterations$salt$hash``, for storing in a vault.

    Offered rather than required. A workbench whose passwords live in a shell
    is not made safer by a hash the same shell also holds, and refusing the
    plaintext form would mean refusing the only setup most people will use.
    """
    salt = salt or secrets.token_bytes(16)
    derived = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, _ITERATIONS)
    return "$".join([
        _MARKER, str(_ITERATIONS),
        base64.b64encode(salt).decode(), base64.b64encode(derived).decode(),
    ])


def verify_password(stored: str, supplied: str) -> bool:
    """Constant-time, whichever form the stored value is in."""
    if not stored or not supplied:
        return False
    if stored.startswith(f"{_MARKER}$"):
        try:
            _, iterations, salt, expected = stored.split("$", 3)
            derived = hashlib.pbkdf2_hmac(
                "sha256", supplied.encode(), base64.b64decode(salt), int(iterations)
            )
        except Exception:
            # A malformed hash is a refusal, never a fallback to comparing the
            # whole string: falling back would let `pbkdf2_sha256$broken` be
            # signed in with by typing it verbatim.
            return False
        return hmac.compare_digest(base64.b64encode(derived).decode(), expected)
    return hmac.compare_digest(stored, supplied)


class AuthenticationFailed(AccessError):
    """The sign-in did not succeed. Deliberately says which of two reasons.

    Not "invalid username or password". This is a local research instrument, not
    a public login form: hiding which half was wrong buys nothing against an
    attacker who can read the users directory anyway, and costs the operator the
    one piece of information that fixes the problem -- most often "the password
    reference resolves to nothing", which no amount of retyping will cure.
    """


def authenticate(
    root: Path, user_id: str, password: str,
    *, resolve: Callable[[str], str | None] | None = None,
) -> User:
    """The user, or a refusal that says why. Never returns the stored value.

    ``resolve`` is injectable so the decision tree is testable without a vault
    or an environment; the default is the laboratory's own resolver, the same
    one a request's credential goes through.
    """
    user = load_user(root, user_id)

    if resolve is None:  # pragma: no cover - exercised via injection in tests
        from lab.runtime.secrets import default_resolver

        resolve = default_resolver().resolve

    try:
        stored = resolve(user.password_ref)
    except Exception as exc:
        raise AuthenticationFailed(
            f"the password behind {user.password_ref!r} could not be read: "
            f"{type(exc).__name__}. Nobody was signed in."
        ) from exc

    if not stored:
        raise AuthenticationFailed(
            f"no value at {user.password_ref!r}, so this account has no password "
            f"to check against. Set it where the reference points."
        )
    if not verify_password(stored, password):
        raise AuthenticationFailed("that password does not match.")
    return user


@dataclass(frozen=True)
class Session:
    """A signed-in browser. Holds an id and two timestamps, and nothing else."""

    token: str
    user_id: str
    created_at: float
    seen_at: float


class SessionStore:
    """In-process sessions, with a sliding expiry.

    Scoped to one application rather than module-global, so two workbenches in
    one process -- which is what the test suite is -- cannot see each other's
    sessions.
    """

    def __init__(
        self, *, ttl_seconds: float = SESSION_TTL_SECONDS,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.ttl_seconds = ttl_seconds
        self._clock = clock
        self._sessions: dict[str, Session] = {}

    def create(self, user_id: str) -> Session:
        now = self._clock()
        # 32 bytes from the OS CSPRNG. Nothing about it is derived from the
        # password, the user id or the clock.
        token = secrets.token_urlsafe(32)
        session = Session(token=token, user_id=user_id, created_at=now, seen_at=now)
        self._sessions[token] = session
        return session

    def get(self, token: str | None) -> Session | None:
        """The live session for this token, sliding its expiry forward."""
        if not token:
            return None
        session = self._sessions.get(token)
        if session is None:
            return None
        now = self._clock()
        if now - session.seen_at > self.ttl_seconds:
            self._sessions.pop(token, None)
            return None
        refreshed = Session(
            token=session.token, user_id=session.user_id,
            created_at=session.created_at, seen_at=now,
        )
        self._sessions[token] = refreshed
        return refreshed

    def drop(self, token: str | None) -> None:
        if token:
            self._sessions.pop(token, None)

    def drop_user(self, user_id: str) -> None:
        """Every session for one account. Deleting an account signs it out."""
        for token, session in list(self._sessions.items()):
            if session.user_id == user_id:
                self._sessions.pop(token, None)

    def user_for(self, root: Path, token: str | None) -> User | None:
        session = self.get(token)
        if session is None:
            return None
        try:
            return load_user(root, session.user_id)
        except AccessError:
            # The account was deleted while its browser still held a cookie.
            self.drop(session.token)
            return None


def authentication_enabled(root: Path) -> bool:
    """Whether any account is declared. One is enough to close the door."""
    return load_users(root).enabled
