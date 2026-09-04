"""Sessions as signed tokens: HS256 JWT, written against the standard library.

No dependency for this. A JWT is three base64url segments and one HMAC, and the
libraries that wrap it mostly exist to support the algorithms this deliberately
does not accept. Writing it here means the verification path is forty lines
somebody can read, which for the thing that decides who you are is worth more
than a package.

**One algorithm, checked before anything else.** ``alg`` is read from the header
and compared to ``HS256``; ``none`` and every RSA variant are refused outright.
That single check is the whole of the classic JWT vulnerability class — a token
that says "I am unsigned, trust me" never reaches the signature comparison.

**The secret is per install and persisted.** Generated once and kept in the
database, so restarting Forge API does not sign everybody out, and two
processes against the same database agree about who is signed in.
``LAB_JWT_SECRET`` overrides it for a deployment that would rather keep it in a
vault.

**Revocation is a denylist of ``jti``, and this module does not own it.** A JWT
is valid until it expires, which is the trade it makes for being stateless;
signing out has to say so somewhere, and :func:`verify` asks rather than keeps:
it takes a predicate. The workbench answers it from :mod:`lab.platform.cache` —
Redis where one is configured, so a sign-out outlives the process and is seen by
every process behind the load balancer; memory where not, which loses the list
with the process and says so.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import secrets
import time
from collections.abc import Callable
from typing import Any

from lab.access.registry import AccessError

ALGORITHM = "HS256"

#: How long a signed-in browser stays signed in. A working day, after which an
#: unattended tab on a shared machine stops being a way in.
DEFAULT_TTL_SECONDS = 12 * 60 * 60

#: The row the generated secret lives in.
SECRET_SETTING = "jwt_secret"


class TokenInvalid(AccessError):
    """The token is missing, malformed, expired, revoked or not ours."""


def _b64(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def _unb64(segment: str) -> bytes:
    return base64.urlsafe_b64decode(segment + "=" * (-len(segment) % 4))


def issue(
    subject: str, *, secret: str, role: str = "user", email: str | None = None,
    ttl_seconds: int = DEFAULT_TTL_SECONDS, now: float | None = None,
) -> str:
    """A signed token for one account.

    The claims are what Forge API needs to draw a screen without a database
    round trip — who, which role — and nothing else. No name, no permissions
    list, nothing that would go stale in somebody's cookie while the account
    changed underneath it. The role is re-read from the account on every request
    anyway; it is here so a request can be refused before the read.
    """
    issued = int(now if now is not None else time.time())
    payload = {
        "sub": subject,
        "role": role,
        "email": email,
        "iat": issued,
        "exp": issued + int(ttl_seconds),
        # The handle a sign-out revokes. Random rather than derived, so two
        # tokens issued in the same second are still distinguishable.
        "jti": secrets.token_urlsafe(12),
    }
    header = {"alg": ALGORITHM, "typ": "JWT"}
    signing_input = (
        f"{_b64(json.dumps(header, separators=(',', ':')).encode())}."
        f"{_b64(json.dumps(payload, separators=(',', ':')).encode())}"
    )
    signature = hmac.new(
        secret.encode(), signing_input.encode(), hashlib.sha256
    ).digest()
    return f"{signing_input}.{_b64(signature)}"


def verify(
    token: str | None, *, secret: str, now: float | None = None,
    is_revoked: Callable[[str], bool] | None = None,
) -> dict[str, Any]:
    """The claims, or a refusal. Never returns a partially checked token.

    Order matters and is deliberate: the algorithm is checked before the
    signature, the signature before the expiry, and the expiry before anything
    in the payload is believed. A token whose ``alg`` says ``none`` is refused
    at the first step and never reaches a comparison it could win.

    ``is_revoked`` is asked about the ``jti`` only after the signature and the
    expiry have passed, so the denylist is never consulted about a token we
    would not have accepted anyway — and never learns a ``jti`` from somebody
    who could not sign one.
    """
    if not token:
        raise TokenInvalid("no token")
    parts = token.split(".")
    if len(parts) != 3:
        raise TokenInvalid("that is not a JWT")

    header_segment, payload_segment, signature_segment = parts
    try:
        header = json.loads(_unb64(header_segment))
    except Exception as exc:
        raise TokenInvalid("unreadable header") from exc

    if header.get("alg") != ALGORITHM:
        # The whole `alg: none` family, refused in one line.
        raise TokenInvalid(f"unsupported algorithm {header.get('alg')!r}")

    expected = hmac.new(
        secret.encode(), f"{header_segment}.{payload_segment}".encode(), hashlib.sha256
    ).digest()
    try:
        given = _unb64(signature_segment)
    except Exception as exc:
        raise TokenInvalid("unreadable signature") from exc
    if not hmac.compare_digest(expected, given):
        raise TokenInvalid("the signature does not match")

    try:
        claims = json.loads(_unb64(payload_segment))
    except Exception as exc:
        raise TokenInvalid("unreadable payload") from exc

    moment = now if now is not None else time.time()
    if int(claims.get("exp", 0)) <= moment:
        raise TokenInvalid("that session has expired")
    if is_revoked is not None and is_revoked(str(claims.get("jti") or "")):
        raise TokenInvalid("that session was signed out")
    if not claims.get("sub"):
        raise TokenInvalid("the token names nobody")
    return claims


def secret_for(root) -> str:
    """This install's signing secret: the environment, the database, or a new one.

    Persisted rather than per-process on purpose. A secret regenerated at every
    start would sign everybody out on every restart, and the workaround people
    reach for is a hard-coded default — which is the worst of the three options.
    """
    from_env = os.environ.get("LAB_JWT_SECRET")
    if from_env:
        return from_env

    try:
        from sqlalchemy import select

        from lab.access.accounts import engine
        from lab.db.engine import session_scope
        from lab.db.models import AppSetting

        with session_scope(engine(root)) as session:
            row = session.execute(
                select(AppSetting).filter_by(key=SECRET_SETTING)
            ).scalar_one_or_none()
            if row is not None:
                return row.value
            created = secrets.token_urlsafe(48)
            session.add(AppSetting(key=SECRET_SETTING, value=created))
            return created
    except Exception:
        # No database on this build. A per-process secret still signs correctly;
        # what it loses is surviving a restart, and saying that plainly is
        # better than a constant somebody could look up in this file.
        return _fallback_secret()


_FALLBACK: str | None = None


def _fallback_secret() -> str:
    global _FALLBACK
    if _FALLBACK is None:
        _FALLBACK = secrets.token_urlsafe(48)
    return _FALLBACK


__all__ = [
    "ALGORITHM",
    "DEFAULT_TTL_SECONDS",
    "TokenInvalid",
    "issue",
    "secret_for",
    "verify",
]
