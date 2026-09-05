"""Signing in: the one place a password value exists in this process.

Worth stating plainly, because Forge API's central rule is that a
credential never enters Forge API through the interface. This is the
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
is the same exposure as every other credential Forge API reads from the
environment. Both comparisons are constant-time; :func:`hash_password` exists so
an operator can put the stronger form in their vault.

**Sessions are not here.** A signed-in browser carries a signed token
(:mod:`lab.access.tokens`), and signing out is a denylist entry in
:mod:`lab.platform.cache`. What this module keeps is the cookie's name, so the
routes and the tests agree on one string, and the password check itself.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import secrets
from collections.abc import Callable
from pathlib import Path

from lab.access.model import User
from lab.access.registry import AccessError, load_user, load_users

#: The cookie a signed-in browser carries. HttpOnly and SameSite=Lax are set at
#: the route; the name is here so the app and the tests agree on one string.
#: How long it lasts is the token's business: ``tokens.DEFAULT_TTL_SECONDS``.
SESSION_COOKIE = "lab_session"

#: PBKDF2 cost. Deliberately not a tunable in a file somebody might lower.
_ITERATIONS = 480_000
_MARKER = "pbkdf2_sha256"


def hash_password(password: str, *, salt: bytes | None = None) -> str:
    """``pbkdf2_sha256$iterations$salt$hash``, for storing in a vault.

    Offered rather than required. An installation whose passwords live in a shell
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
    or an environment; the default is Forge API's own resolver, the same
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


def authentication_enabled(root: Path) -> bool:
    """Whether any account is declared. One is enough to close the door."""
    return load_users(root).enabled
