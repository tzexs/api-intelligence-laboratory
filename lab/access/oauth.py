"""Signing in through somebody else: the shape Google and Microsoft share.

Both are the same three steps — send the browser to a consent screen, exchange
the code that comes back, ask who that was — and the differences between them
are four URLs and the names of two environment variables. So the flow is written
once here and each provider is a :class:`Provider` record.

What the laboratory takes from either of them is **one verified email address**.
Not a token to keep, not a refresh token, not a scope that could act on somebody's
behalf: ``openid email profile`` and nothing more. The tokens are used once, in
:func:`exchange`, and never stored.

**The client secret is a reference**, like every other credential here, resolved
at the moment of the exchange. **The HTTP calls live in this package** and not in
``lab/workbench``, which contains no HTTP client and must not: every request the
workbench can make goes through the planner, the budget and the recorder, and an
OAuth exchange belongs to none of those.
"""

from __future__ import annotations

import os
import secrets
import time
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlencode

from lab.access.registry import AccessError

#: How long an unfinished sign-in is remembered. A person clicking through a
#: consent screen takes seconds; anything still pending after this is abandoned.
STATE_TTL_SECONDS = 10 * 60

TIMEOUT_SECONDS = 10.0


class OAuthUnavailable(AccessError):
    """The provider is not configured, or the sign-in could not be completed."""


@dataclass(frozen=True)
class Provider:
    """One identity provider, described by everything that differs between them."""

    id: str
    label: str
    authorize_url: str
    token_url: str
    userinfo_url: str
    #: Only what identifies the person. Anything wider would be a permission the
    #: laboratory has no use for and would have to be trusted with.
    scopes: str
    client_id_env: str
    secret_ref_env: str
    default_secret_ref: str
    #: Extra parameters the provider's authorize endpoint wants.
    extra_authorize: dict[str, str] | None = None

    def client_id(self) -> str | None:
        return os.environ.get(self.client_id_env) or None

    def secret_reference(self) -> str:
        return os.environ.get(self.secret_ref_env) or self.default_secret_ref


@dataclass(frozen=True)
class Identity:
    """What the provider told us. An address, and whether they have verified it."""

    email: str
    verified: bool
    name: str | None = None
    provider: str = ""


def configured(provider: Provider) -> bool:
    """Whether this build can offer that provider at all.

    Only the client id is checked, on purpose: whether the *secret* resolves is a
    question about this machine right now, and asking it here would mean
    resolving a credential in order to draw a button.
    """
    return bool(provider.client_id())


class StateStore:
    """One-shot, expiring anti-forgery states, for any number of providers.

    The state ties the browser that started a sign-in to the browser that comes
    back with a code, and it remembers which provider that was — so a callback
    cannot be replayed against a different one.
    """

    def __init__(self, *, ttl_seconds: float = STATE_TTL_SECONDS) -> None:
        self.ttl_seconds = ttl_seconds
        self._states: dict[str, tuple[float, str, str]] = {}

    def issue(self, redirect_uri: str, provider: str = "") -> str:
        token = secrets.token_urlsafe(24)
        self._states[token] = (time.monotonic(), redirect_uri, provider)
        return token

    def take(self, token: str | None) -> str | None:
        """The redirect this state was issued for, once. ``None`` if unknown."""
        found = self.take_full(token)
        return found[0] if found else None

    def take_full(self, token: str | None) -> tuple[str, str] | None:
        """``(redirect_uri, provider)``, once."""
        if not token:
            return None
        entry = self._states.pop(token, None)
        if entry is None:
            return None
        issued, redirect_uri, provider = entry
        if time.monotonic() - issued > self.ttl_seconds:
            return None
        return redirect_uri, provider


def authorization_url(provider: Provider, state: str, redirect_uri: str) -> str:
    """Where to send the browser. Nothing secret is in this URL."""
    if not configured(provider):
        raise OAuthUnavailable(
            f"{provider.label} sign-in is not configured: set "
            f"{provider.client_id_env} (and the client secret at "
            f"{provider.default_secret_ref.removeprefix('env:')}) before offering it."
        )
    parameters = {
        "client_id": provider.client_id(),
        "redirect_uri": redirect_uri,
        "response_type": "code",
        "scope": provider.scopes,
        "state": state,
        **(provider.extra_authorize or {}),
    }
    return f"{provider.authorize_url}?{urlencode(parameters)}"


def exchange(
    provider: Provider, code: str, redirect_uri: str, *, resolve=None
) -> Identity:
    """Turn a callback code into a verified email address.

    Two calls, both to the provider, both with a short timeout. The tokens are
    used once, here, and never stored: what leaves this function is an address
    and a flag, which is all the caller is allowed to act on.
    """
    import httpx  # noqa: PLC0415 - kept out of import time; see the module docstring

    if resolve is None:  # pragma: no cover - injected in tests
        from lab.runtime.secrets import default_resolver

        resolve = default_resolver().resolve

    reference = provider.secret_reference()
    try:
        client_secret = resolve(reference)
    except Exception as exc:
        raise OAuthUnavailable(
            f"the {provider.label} client secret behind {reference!r} could not be "
            f"read: {type(exc).__name__}. Nobody was signed in."
        ) from exc
    if not client_secret:
        raise OAuthUnavailable(
            f"no value at {reference!r}, so the code {provider.label} returned "
            f"cannot be exchanged. Nobody was signed in."
        )

    try:
        with httpx.Client(timeout=TIMEOUT_SECONDS) as client:
            token_response = client.post(provider.token_url, data={
                "code": code,
                "client_id": provider.client_id(),
                "client_secret": client_secret,
                "redirect_uri": redirect_uri,
                "grant_type": "authorization_code",
            })
            if token_response.status_code != 200:
                # The provider's body can quote the client secret back in an
                # error about it. Only the status is reported.
                raise OAuthUnavailable(
                    f"{provider.label} refused the authorization code (HTTP "
                    f"{token_response.status_code}). Nobody was signed in."
                )
            payload: dict[str, Any] = token_response.json()
            access_token = payload.get("access_token")
            if not access_token:
                raise OAuthUnavailable(f"{provider.label} returned no access token.")

            info = client.get(
                provider.userinfo_url,
                headers={"Authorization": f"Bearer {access_token}"},
            )
            if info.status_code != 200:
                raise OAuthUnavailable(
                    f"{provider.label} would not describe the account (HTTP "
                    f"{info.status_code})."
                )
            described: dict[str, Any] = info.json()
    except OAuthUnavailable:
        raise
    except Exception as exc:
        raise OAuthUnavailable(
            f"{provider.label} could not be reached: {type(exc).__name__}. Nobody "
            f"was signed in."
        ) from exc

    # Microsoft returns the address under any of three keys depending on the
    # account type; Google always uses `email`. Checked in order rather than
    # per-provider, because the fallback is harmless and the special case is not.
    email = str(
        described.get("email")
        or described.get("mail")
        or described.get("userPrincipalName")
        or ""
    ).strip().lower()
    if not email:
        raise OAuthUnavailable(f"{provider.label} returned no email address.")

    # Google says so explicitly. Microsoft's userinfo has no such field, and an
    # address on a Microsoft work or school account is verified by definition —
    # the tenant owns the domain.
    verified = bool(described.get("email_verified", True))
    return Identity(
        email=email,
        verified=verified,
        name=described.get("name") or described.get("displayName"),
        provider=provider.id,
    )


__all__ = [
    "STATE_TTL_SECONDS",
    "Identity",
    "OAuthUnavailable",
    "Provider",
    "StateStore",
    "authorization_url",
    "configured",
    "exchange",
]
