"""Google sign-in. The shared OAuth flow, with Google's four URLs.

Everything that is not Google-specific lives in :mod:`lab.access.oauth` — the
consent redirect, the code exchange, the anti-forgery state, and the rule that
what comes back is one verified email address and nothing else.

The names this module keeps (``GoogleUnavailable``, ``authorization_url``,
``exchange``) are the ones the routes and the tests already use. They are thin
wrappers rather than a second implementation, so Google and Microsoft cannot
drift into behaving differently.
"""

from __future__ import annotations

from lab.access.oauth import (
    Identity,
    OAuthUnavailable,
    Provider,
    StateStore,
)
from lab.access.oauth import (
    authorization_url as _authorization_url,
)
from lab.access.oauth import (
    configured as _configured,
)
from lab.access.oauth import (
    exchange as _exchange,
)

#: Fixed, and not configurable. A "configurable identity provider endpoint" is a
#: setting whose only real use is pointing the sign-in flow at somebody else's
#: server, and nothing in this laboratory needs it.
AUTHORIZE_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"
USERINFO_URL = "https://openidconnect.googleapis.com/v1/userinfo"

#: Only what identifies the person. No Drive, no Gmail, no offline access.
SCOPES = "openid email profile"

GOOGLE = Provider(
    id="google",
    label="Google",
    authorize_url=AUTHORIZE_URL,
    token_url=TOKEN_URL,
    userinfo_url=USERINFO_URL,
    scopes=SCOPES,
    client_id_env="LAB_GOOGLE_CLIENT_ID",
    secret_ref_env="LAB_GOOGLE_CLIENT_SECRET_REF",
    default_secret_ref="env:LAB_GOOGLE_CLIENT_SECRET",
    # Ask every time rather than silently reusing a Google session: this is a
    # door into somebody's workspace, and "already signed in to Google" should
    # not mean "already signed in here".
    extra_authorize={"prompt": "select_account", "include_granted_scopes": "false"},
)

#: The name the routes and tests already use for a refusal from this flow.
GoogleUnavailable = OAuthUnavailable
GoogleIdentity = Identity


def client_id() -> str | None:
    return GOOGLE.client_id()


def secret_reference() -> str:
    return GOOGLE.secret_reference()


def configured() -> bool:
    return _configured(GOOGLE)


def authorization_url(state: str, redirect_uri: str) -> str:
    return _authorization_url(GOOGLE, state, redirect_uri)


def exchange(code: str, redirect_uri: str, *, resolve=None) -> Identity:
    return _exchange(GOOGLE, code, redirect_uri, resolve=resolve)


__all__ = [
    "AUTHORIZE_URL",
    "GOOGLE",
    "SCOPES",
    "TOKEN_URL",
    "USERINFO_URL",
    "GoogleIdentity",
    "GoogleUnavailable",
    "StateStore",
    "authorization_url",
    "client_id",
    "configured",
    "exchange",
    "secret_reference",
]
