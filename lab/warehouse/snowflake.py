"""Snowflake: the first warehouse, and the one the others are shaped after.

What is specific to it lives here: the session context it wants, the
``ALTER SESSION`` a preview runs first, the type-code names its driver reports,
and the one quirk of its SQL that shaped :class:`~lab.warehouse.base.Dialect` —
``PARSE_JSON`` is not accepted inside ``VALUES``, so the rows travel through
``INSERT ... SELECT ... FROM VALUES``. The credential mechanics and the four
outcomes are :mod:`lab.warehouse.base`, shared with every other system; the
names are re-exported here because the tests and the destination side learnt
them from this module first.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from typing import Any

from lab.warehouse.base import (
    BLOCKED,
    FAILED,
    OK,
    PROBE,
    UNSUPPORTED,
    AuthMethod,
    Credential,
    CredentialUnavailable,
    Dialect,
    Warehouse,
    credential_for,
)
from lab.warehouse.base import open_session as _open_session

#: Profile types Snowflake can present, for the destination side that once
#: reached its credential through an :class:`~lab.profiles.model.AuthProfile`.
#: Kept until the last reader of it goes.
USABLE_PROFILE_TYPES: frozenset[str] = frozenset({"basic"})

#: A preview's row cap bounds what is *shown*; this bounds what the warehouse
#: is asked to *do*. Thirty seconds is generous for a query somebody is
#: iterating on and far short of a runaway.
STATEMENT_TIMEOUT_SECONDS = 30

#: Every preview is identifiable in ``QUERY_HISTORY`` rather than anonymous.
QUERY_TAG_PREFIX = "forge-api:dataset-preview"
_TAG_SAFE = re.compile(r"[^A-Za-z0-9:_.-]+")

#: The connector's own map wins when the driver is installed. This is the
#: fallback, so column *types* are still named correctly in a build without the
#: driver — including in the tests, which is where the mapping is actually
#: exercised. Ordering mirrors ``snowflake.connector.constants``.
FIELD_TYPE_NAMES: tuple[str, ...] = (
    "FIXED", "REAL", "TEXT", "DATE", "TIMESTAMP", "VARIANT", "TIMESTAMP_LTZ",
    "TIMESTAMP_TZ", "TIMESTAMP_NTZ", "OBJECT", "ARRAY", "BINARY", "TIME",
    "BOOLEAN", "GEOGRAPHY", "GEOMETRY", "VECTOR", "MAP", "FILE",
    "INTERVAL_YEAR_MONTH", "INTERVAL_DAY_TIME",
)


def session_setup_sql(tag: str) -> str:
    """The one statement run before the person's query: a timeout and a tag."""
    safe = _TAG_SAFE.sub("-", f"{QUERY_TAG_PREFIX}:{tag or 'draft'}")
    return (
        f"ALTER SESSION SET "
        f"STATEMENT_TIMEOUT_IN_SECONDS = {STATEMENT_TIMEOUT_SECONDS}, "
        f"QUERY_TAG = '{safe}'"
    )


def type_name(code: Any) -> str:
    """The driver's type map when it is installed, ours when it is not."""
    try:  # pragma: no cover - depends on the optional extra
        from snowflake.connector.constants import FIELD_ID_TO_NAME  # noqa: PLC0415

        names: Any = FIELD_ID_TO_NAME
    except Exception:
        names = dict(enumerate(FIELD_TYPE_NAMES))
    try:
        return str(names[code])
    except (KeyError, TypeError, IndexError):
        return str(code)


#: The keys that describe the session rather than the credential.
SESSION_KEYS: tuple[str, ...] = ("account", "user", "warehouse", "database", "schema", "role")


def _private_key(pem: str, passphrase: str | None) -> Any:
    """A PEM private key, as the object the connector's key-pair path takes.

    The connector reads a *file* for key-pair sign-in; a secret here is a value,
    so the PEM is parsed with the same library the connector uses and handed
    over as a key. A PEM copied into an environment variable often carries
    literal ``\\n`` where its line breaks were; those are put back.
    """
    from cryptography.hazmat.primitives import serialization  # noqa: PLC0415

    text = pem.replace("\\n", "\n").strip().encode("utf-8")
    return serialization.load_pem_private_key(
        text, password=passphrase.encode("utf-8") if passphrase else None
    )


def _connect(  # pragma: no cover - needs the driver
    config: dict[str, Any], credential: Credential
) -> Any:
    import snowflake.connector  # noqa: PLC0415  (optional extra, imported on use)

    method = config.get("auth_method") or "password"
    parameters: dict[str, Any] = {k: v for k, v in config.items() if k in SESSION_KEYS}
    if method == "password":
        parameters["password"] = credential.password
    elif method == "okta":
        parameters["authenticator"] = config["okta_url"]
        parameters["password"] = credential.password
    elif method == "key_pair":
        parameters["authenticator"] = "SNOWFLAKE_JWT"
        parameters["private_key"] = _private_key(
            credential.password, credential.resolve(config.get("passphrase_ref"))
        )
    elif method == "oauth_token":
        parameters["authenticator"] = "oauth"
        parameters["token"] = credential.password
    elif method == "pat":
        parameters["authenticator"] = "PROGRAMMATIC_ACCESS_TOKEN"
        parameters["token"] = credential.password
    elif method == "oauth_client_credentials":
        parameters["authenticator"] = "OAUTH_CLIENT_CREDENTIALS"
        parameters["oauth_client_id"] = config["oauth_client_id"]
        parameters["oauth_client_secret"] = credential.password
        parameters["oauth_token_request_url"] = config["oauth_token_request_url"]
        if config.get("oauth_scope"):
            parameters["oauth_scope"] = config["oauth_scope"]
    elif method == "workload_identity":
        parameters["authenticator"] = "WORKLOAD_IDENTITY"
        parameters["workload_identity_provider"] = config["workload_identity_provider"]
        if credential.password:
            parameters["token"] = credential.password
    elif method == "external_browser":
        parameters["authenticator"] = "externalbrowser"
    else:
        raise LookupError(f"unknown auth_method {method!r} for snowflake")
    return snowflake.connector.connect(**parameters)


AUTH_METHODS: tuple[AuthMethod, ...] = (
    AuthMethod(
        id="password", label="Password",
        secret_kind="password", secret_placeholder="env:SNOWFLAKE_PASSWORD",
        secret_help="The password of the user above.",
    ),
    AuthMethod(
        id="key_pair", label="Key pair (JWT)",
        references=("passphrase_ref",),
        help={"passphrase_ref": "Optional. Where the private key's passphrase lives, "
                                "if the key is encrypted."},
        placeholders={"passphrase_ref": "env:SNOWFLAKE_KEY_PASSPHRASE"},
        secret_kind="private key (PEM)", secret_placeholder="env:SNOWFLAKE_PRIVATE_KEY",
        secret_help="The user's RSA private key, PEM, whole. Register the matching "
                    "public key on the user with ALTER USER ... SET RSA_PUBLIC_KEY.",
        notes="Snowflake's recommended method for a service: no password to rotate "
              "in two places, and MFA does not apply.",
    ),
    AuthMethod(
        id="pat", label="Programmatic access token",
        secret_kind="programmatic access token", secret_placeholder="env:SNOWFLAKE_PAT",
        secret_help="A programmatic access token generated for the user, with its "
                    "own expiry and role restriction.",
    ),
    AuthMethod(
        id="oauth_token", label="OAuth access token",
        secret_kind="OAuth access token", secret_placeholder="env:SNOWFLAKE_OAUTH_TOKEN",
        secret_help="An access token from Snowflake's own OAuth or an external "
                    "provider, obtained elsewhere; Forge API does not refresh it.",
    ),
    AuthMethod(
        id="oauth_client_credentials", label="OAuth client credentials",
        required=("oauth_client_id", "oauth_token_request_url"),
        optional=("oauth_scope",),
        help={
            "oauth_client_id": "The client id of the OAuth application.",
            "oauth_token_request_url": "The provider's token endpoint.",
            "oauth_scope": "Optional. The scope to request; the provider's default otherwise.",
        },
        placeholders={"oauth_token_request_url": "https://login.example.com/oauth2/v2.0/token"},
        secret_kind="OAuth client secret", secret_placeholder="env:SNOWFLAKE_OAUTH_CLIENT_SECRET",
        secret_help="The client secret; the connector fetches a token with it before "
                    "every session.",
    ),
    AuthMethod(
        id="okta", label="Okta (native SSO)",
        required=("okta_url",),
        help={"okta_url": "Your Okta account URL, e.g. https://acme.okta.com."},
        placeholders={"okta_url": "https://acme.okta.com"},
        secret_kind="Okta password", secret_placeholder="env:SNOWFLAKE_OKTA_PASSWORD",
        secret_help="The password of the Okta user named above. Snowflake talks to "
                    "Okta directly; no browser is involved.",
    ),
    AuthMethod(
        id="workload_identity", label="Workload identity federation",
        required=("workload_identity_provider",),
        help={"workload_identity_provider": "AWS, AZURE, GCP or OIDC: whose identity this "
                                            "process runs under."},
        placeholders={"workload_identity_provider": "AWS"},
        secret_kind=None,
        secret_help="No secret for AWS, AZURE and GCP: the connector reads the "
                    "platform's own identity. For OIDC, put the token behind the "
                    "reference.",
        notes="For OIDC a secret reference is still needed, holding the identity token.",
    ),
    AuthMethod(
        id="external_browser", label="Browser (SSO)",
        secret_kind=None, interactive=True,
        notes="Opens the identity provider in a browser on the machine running "
              "the connector, which the server is not.",
    ),
)


WAREHOUSE = Warehouse(
    id="snowflake",
    label="Snowflake",
    extra="snowflake",
    driver="snowflake.connector",
    required=("account", "user"),
    optional=("warehouse", "database", "schema", "role"),
    query_required=("warehouse",),
    help={
        "account": "Account identifier, e.g. ab12345.eu-west-1. Not a URL.",
        "user": "The Snowflake login name. Its password is the field below: typed, or a reference.",
        "warehouse": "The compute a query runs on. Not needed to test the connection; "
                     "a dataset cannot preview without one.",
        "database": "Optional. The default database for the session.",
        "schema": "Optional. The default schema for the session.",
        "role": "Optional. Grant it SELECT only if you want read-only enforced by "
                "Snowflake rather than by us.",
    },
    placeholders={"account": "ab12345.eu-west-1"},
    secret_parameter="password",
    connect=_connect,
    dialect=Dialect(
        record_type="VARIANT",
        string_type="STRING",
        timestamp_type="TIMESTAMP_NTZ",
        placeholder="%s",
        json_expression="PARSE_JSON({p})",
        select_from_values=True,
    ),
    auth_methods=AUTH_METHODS,
    session_setup_sql=session_setup_sql,
    type_name=type_name,
    notes="Records land in a VARIANT column. Setting up the user, the role and the "
          "warehouse is docs/snowflake-destination-setup.md.",
)


def open_session(
    config: dict[str, Any],
    credential: Credential,
    *,
    connect: Callable[..., Any] | None = None,
) -> Any:
    """The old signature, for the callers that learnt it here."""
    return _open_session(WAREHOUSE, config, credential, connect=connect)


__all__ = [
    "AUTH_METHODS",
    "BLOCKED",
    "FAILED",
    "FIELD_TYPE_NAMES",
    "OK",
    "PROBE",
    "QUERY_TAG_PREFIX",
    "SESSION_KEYS",
    "STATEMENT_TIMEOUT_SECONDS",
    "UNSUPPORTED",
    "USABLE_PROFILE_TYPES",
    "WAREHOUSE",
    "Credential",
    "CredentialUnavailable",
    "credential_for",
    "open_session",
    "session_setup_sql",
    "type_name",
]
