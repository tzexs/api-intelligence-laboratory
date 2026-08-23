"""Outlook / Microsoft sign-in. The same flow as Google, with Microsoft's URLs.

``/common/`` rather than a tenant id, so a personal Outlook address and a work
or school account both work. As with Google, what the laboratory takes is one
verified email address: ``openid email profile`` and nothing that could act on
somebody's behalf.

One difference worth knowing about, handled in :mod:`lab.access.oauth`: Microsoft
returns the address under ``email``, ``mail`` or ``userPrincipalName`` depending
on the account type, and its userinfo has no ``email_verified`` field — a
tenant's address is verified because the tenant owns the domain.
"""

from __future__ import annotations

from lab.access.oauth import (
    Identity,
    OAuthUnavailable,
    Provider,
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

AUTHORIZE_URL = "https://login.microsoftonline.com/common/oauth2/v2.0/authorize"
TOKEN_URL = "https://login.microsoftonline.com/common/oauth2/v2.0/token"
USERINFO_URL = "https://graph.microsoft.com/oidc/userinfo"

SCOPES = "openid email profile"

MICROSOFT = Provider(
    id="microsoft",
    label="Outlook",
    authorize_url=AUTHORIZE_URL,
    token_url=TOKEN_URL,
    userinfo_url=USERINFO_URL,
    scopes=SCOPES,
    client_id_env="LAB_MICROSOFT_CLIENT_ID",
    secret_ref_env="LAB_MICROSOFT_CLIENT_SECRET_REF",
    default_secret_ref="env:LAB_MICROSOFT_CLIENT_SECRET",
    extra_authorize={"prompt": "select_account", "response_mode": "query"},
)

MicrosoftUnavailable = OAuthUnavailable


def configured() -> bool:
    return _configured(MICROSOFT)


def authorization_url(state: str, redirect_uri: str) -> str:
    return _authorization_url(MICROSOFT, state, redirect_uri)


def exchange(code: str, redirect_uri: str, *, resolve=None) -> Identity:
    return _exchange(MICROSOFT, code, redirect_uri, resolve=resolve)


__all__ = [
    "AUTHORIZE_URL",
    "MICROSOFT",
    "SCOPES",
    "TOKEN_URL",
    "USERINFO_URL",
    "MicrosoftUnavailable",
    "authorization_url",
    "configured",
    "exchange",
]
