"""Databricks SQL. A SQL warehouse reached over HTTP with a personal access token.

The credential is a token rather than a password, and the form says so. The
``http_path`` names the SQL warehouse (or cluster) the queries run on, which is
why nothing is needed for a query that a connection test does not already have.
Records land in ``VARIANT`` through ``PARSE_JSON``, which needs Databricks
Runtime 15.3 or a current SQL warehouse; an older one refuses the table with its
own message, which is the accurate one to show.
"""

from __future__ import annotations

from typing import Any

from lab.warehouse.base import Dialect, Warehouse


def _connect(config: dict[str, Any], secret: str) -> Any:  # pragma: no cover - needs the driver
    from databricks import sql  # noqa: PLC0415  (optional extra, imported on use)

    parameters: dict[str, Any] = {
        "server_hostname": config["server_hostname"],
        "http_path": config["http_path"],
        "access_token": secret,
        "user_agent_entry": "forge-api",
        # The connector retries a failed connection for fifteen minutes by
        # default, which turns "wrong host" into a Test button that never
        # answers. A test that cannot connect in ten seconds has its answer.
        "_socket_timeout": 10,
        "_retry_stop_after_attempts_count": 2,
        "_retry_stop_after_attempts_duration": 10,
    }
    if config.get("catalog"):
        parameters["catalog"] = config["catalog"]
    if config.get("schema"):
        parameters["schema"] = config["schema"]
    return sql.connect(**parameters)


WAREHOUSE = Warehouse(
    id="databricks",
    label="Databricks",
    extra="databricks",
    driver="databricks.sql",
    required=("server_hostname", "http_path"),
    optional=("catalog", "schema"),
    query_required=(),
    help={
        "server_hostname": "The workspace host, e.g. adb-1234567890.12.azuredatabricks.net. "
                           "Not a URL.",
        "http_path": "The SQL warehouse's HTTP path, from its connection details: "
                     "/sql/1.0/warehouses/<id>.",
        "catalog": "Optional. The default Unity Catalog catalog for the session.",
        "schema": "Optional. The default schema for the session.",
    },
    placeholders={
        "server_hostname": "adb-1234567890123456.7.azuredatabricks.net",
        "http_path": "/sql/1.0/warehouses/abcdef1234567890",
    },
    secret_kind="personal access token",
    secret_placeholder="env:DATABRICKS_TOKEN",
    secret_help="A personal access token, or a service principal's OAuth token. "
                "There is no user field: the token is the identity.",
    secret_parameter="access_token",
    connect=_connect,
    dialect=Dialect(
        record_type="VARIANT",
        string_type="STRING",
        timestamp_type="TIMESTAMP",
        placeholder="?",
        json_expression="PARSE_JSON({p})",
        # Native parameter markers are capped at 255 per statement.
        max_parameters=255,
    ),
    notes="Records land in a VARIANT column (Databricks Runtime 15.3+ or a current "
          "SQL warehouse). Table names are catalog.schema.table; the connection's "
          "catalog and schema fill in what a name leaves out.",
)

__all__ = ["WAREHOUSE"]
