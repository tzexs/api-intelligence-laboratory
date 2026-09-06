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


def _connect(config: dict[str, Any], secret: str) -> Any:  # pragma: no cover - needs the driver
    import snowflake.connector  # noqa: PLC0415  (optional extra, imported on use)

    return snowflake.connector.connect(**config, password=secret)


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
        "user": "The Snowflake login name. Its password comes from the reference below.",
        "warehouse": "The compute a query runs on. Not needed to test the connection; "
                     "a dataset cannot preview without one.",
        "database": "Optional. The default database for the session.",
        "schema": "Optional. The default schema for the session.",
        "role": "Optional. Grant it SELECT only if you want read-only enforced by "
                "Snowflake rather than by us.",
    },
    placeholders={"account": "ab12345.eu-west-1"},
    secret_kind="password",
    secret_placeholder="env:SNOWFLAKE_PASSWORD",
    secret_help="The password of the user above.",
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
    "BLOCKED",
    "FAILED",
    "FIELD_TYPE_NAMES",
    "OK",
    "PROBE",
    "QUERY_TAG_PREFIX",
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
