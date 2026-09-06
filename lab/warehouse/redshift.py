"""Amazon Redshift. PostgreSQL's wire protocol with a warehouse behind it.

Amazon's own driver rather than ``psycopg``: Redshift has drifted far enough
from PostgreSQL — IAM authentication, ``SUPER``, its own type codes for the
newer types — that the Postgres driver works until the first thing that matters.
Records land in ``SUPER`` through ``JSON_PARSE``.
"""

from __future__ import annotations

from typing import Any

from lab.warehouse.base import Dialect, Warehouse
from lab.warehouse.postgres import STATEMENT_TIMEOUT_MS, type_name


def session_setup_sql(tag: str) -> str:
    return f"SET statement_timeout TO {STATEMENT_TIMEOUT_MS}"


def _connect(config: dict[str, Any], secret: str) -> Any:  # pragma: no cover - needs the driver
    import redshift_connector  # noqa: PLC0415  (optional extra, imported on use)

    connection = redshift_connector.connect(
        host=config["host"],
        port=int(config.get("port") or 5439),
        database=config["database"],
        user=config["user"],
        password=secret,
        timeout=10,
        application_name="forge-api",
    )
    if config.get("schema"):
        with connection.cursor() as cursor:
            # Identifiers are validated against the same rule table names are
            # (lab.connections.load.IDENTIFIER) before a connection is saved.
            cursor.execute(f"SET search_path TO {config['schema']}")
    return connection


WAREHOUSE = Warehouse(
    id="redshift",
    label="Amazon Redshift",
    extra="redshift",
    driver="redshift_connector",
    required=("host", "user", "database"),
    optional=("port", "schema"),
    query_required=(),
    help={
        "host": "The cluster or workgroup endpoint, e.g. "
                "example.abc123.eu-west-1.redshift.amazonaws.com. Not a URL.",
        "user": "The database user. Its password comes from the reference below.",
        "database": "The database to connect to.",
        "port": "Optional. 5439 when left out.",
        "schema": "Optional. The session's search_path; a query may still name any schema.",
    },
    placeholders={"host": "example.abc123.eu-west-1.redshift.amazonaws.com", "port": "5439"},
    secret_kind="password",
    secret_placeholder="env:REDSHIFT_PASSWORD",
    secret_help="The password of the user above. IAM and identity-centre sign-in are "
                "not offered yet; a database user is.",
    secret_parameter="password",
    connect=_connect,
    dialect=Dialect(
        record_type="SUPER",
        string_type="VARCHAR(MAX)",
        timestamp_type="TIMESTAMP",
        placeholder="%s",
        json_expression="JSON_PARSE({p})",
        max_parameters=32_767,
    ),
    session_setup_sql=session_setup_sql,
    type_name=type_name,
    notes="Records land in a SUPER column, queryable with PartiQL dot notation. "
          "Redshift Serverless and provisioned clusters take the same connection.",
)

__all__ = ["WAREHOUSE", "session_setup_sql"]
