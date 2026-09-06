"""PostgreSQL, and the type-code names it shares with Redshift.

Not a data warehouse in the marketing sense, and the most common thing a
pipeline is asked to land in. The driver is the one the platform already uses
for its own database, so the extra costs nothing new. Records land in ``JSONB``.
"""

from __future__ import annotations

from typing import Any

from lab.warehouse.base import Dialect, Warehouse

#: The OIDs a ``cursor.description`` reports, named. Shared with Redshift, whose
#: wire protocol is PostgreSQL's. Anything else shows as its number, which is
#: still a fact rather than a guess.
OID_NAMES: dict[int, str] = {
    16: "BOOLEAN", 17: "BYTEA", 20: "BIGINT", 21: "SMALLINT", 23: "INTEGER",
    25: "TEXT", 114: "JSON", 700: "REAL", 701: "DOUBLE PRECISION",
    1043: "VARCHAR", 1082: "DATE", 1083: "TIME", 1114: "TIMESTAMP",
    1184: "TIMESTAMPTZ", 1700: "NUMERIC", 2950: "UUID", 3802: "JSONB",
    1042: "CHAR", 1186: "INTERVAL", 1560: "BIT", 1000: "BOOLEAN[]",
    1007: "INTEGER[]", 1009: "TEXT[]", 3807: "JSONB[]",
}

STATEMENT_TIMEOUT_MS = 30_000


def type_name(code: Any) -> str:
    return OID_NAMES.get(code, str(code)) if isinstance(code, int) else str(code)


def session_setup_sql(tag: str) -> str:
    """A statement timeout. PostgreSQL has no query tag worth the name; the
    ``application_name`` is set at connect time instead."""
    return f"SET statement_timeout TO {STATEMENT_TIMEOUT_MS}"


def _connect(config: dict[str, Any], secret: str) -> Any:  # pragma: no cover - needs the driver
    import psycopg  # noqa: PLC0415  (optional extra, imported on use)
    from psycopg import sql  # noqa: PLC0415

    parameters: dict[str, Any] = {
        "host": config["host"],
        "user": config["user"],
        "password": secret,
        "dbname": config["database"],
        "connect_timeout": 10,
        "application_name": "forge-api",
    }
    if config.get("port"):
        parameters["port"] = int(config["port"])
    if config.get("sslmode"):
        parameters["sslmode"] = config["sslmode"]
    connection = psycopg.connect(**parameters)
    if config.get("schema"):
        with connection.cursor() as cursor:
            cursor.execute(
                sql.SQL("SET search_path TO {}").format(sql.Identifier(config["schema"]))
            )
    return connection


WAREHOUSE = Warehouse(
    id="postgres",
    label="PostgreSQL",
    extra="postgres",
    driver="psycopg",
    required=("host", "user", "database"),
    optional=("port", "schema", "sslmode"),
    query_required=(),
    help={
        "host": "Host name or address. Not a URL.",
        "user": "The login role. Its password comes from the reference below.",
        "database": "The database to connect to.",
        "port": "Optional. 5432 when left out.",
        "schema": "Optional. The session's search_path; a query may still name any schema.",
        "sslmode": "Optional. `require` for a managed instance; `disable` only on a laptop.",
    },
    placeholders={"host": "db.example.com", "port": "5432", "sslmode": "require"},
    secret_kind="password",
    secret_placeholder="env:POSTGRES_PASSWORD",
    secret_help="The password of the role above.",
    secret_parameter="password",
    connect=_connect,
    dialect=Dialect(
        record_type="JSONB",
        string_type="TEXT",
        timestamp_type="TIMESTAMP",
        placeholder="%s",
        json_expression="{p}::jsonb",
        max_parameters=65_535,
    ),
    session_setup_sql=session_setup_sql,
    type_name=type_name,
    notes="Records land in a JSONB column, queryable with the -> and ->> operators. "
          "The role the connection uses decides what a dataset may read; grant it "
          "SELECT only where read-only should be the database's rule and not ours.",
)

__all__ = ["OID_NAMES", "WAREHOUSE", "session_setup_sql", "type_name"]
