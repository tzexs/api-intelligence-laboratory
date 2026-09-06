"""Azure Synapse Analytics, over T-SQL, with Microsoft's pure-Python driver.

``mssql-python`` rather than ``pyodbc``: it bundles the ODBC driver, so the
extra is one ``uv sync`` and not a system package somebody has to know about.
The same module reaches Azure SQL Database and SQL Server, which speak the same
T-SQL; the name says Synapse because that is what it was asked for.

T-SQL has no ``CREATE ... IF NOT EXISTS``, so the two statements that create
things are written its way. It has no semi-structured type either in a
dedicated SQL pool, so records land as text in ``NVARCHAR(MAX)`` and are
queried with ``JSON_VALUE`` / ``OPENJSON``.
"""

from __future__ import annotations

from typing import Any

from lab.warehouse.base import Dialect, Warehouse


def _connect(config: dict[str, Any], secret: str) -> Any:  # pragma: no cover - needs the driver
    import mssql_python  # noqa: PLC0415  (optional extra, imported on use)

    # The driver validates the string against its own keyword list: APP is
    # reserved for it, and the login timeout is an argument of connect() rather
    # than a keyword. Ten seconds: a test that cannot log in by then has its
    # answer.
    parts = [
        f"Server=tcp:{config['server']},{int(config.get('port') or 1433)}",
        f"Database={config['database']}",
        f"UID={config['user']}",
        f"PWD={secret}",
        "Encrypt=yes",
        "TrustServerCertificate=no",
    ]
    return mssql_python.connect(";".join(parts), timeout=10)


def create_table(table: str, columns: str) -> str:
    return f"IF OBJECT_ID('{table}') IS NULL CREATE TABLE {table} (\n  {columns}\n)"


def create_schema(schema: str) -> str:
    return f"IF SCHEMA_ID('{schema}') IS NULL EXEC('CREATE SCHEMA {schema}')"


def type_name(code: Any) -> str:
    """The driver reports a Python type; its name is the honest answer."""
    return getattr(code, "__name__", None) or str(code)


WAREHOUSE = Warehouse(
    id="synapse",
    label="Azure Synapse",
    extra="synapse",
    driver="mssql_python",
    required=("server", "database", "user"),
    optional=("port",),
    query_required=(),
    help={
        "server": "The SQL endpoint, e.g. myworkspace.sql.azuresynapse.net. Not a URL.",
        "database": "The dedicated SQL pool (or database) to connect to.",
        "user": "The SQL login. Its password comes from the reference below.",
        "port": "Optional. 1433 when left out.",
    },
    placeholders={"server": "myworkspace.sql.azuresynapse.net", "port": "1433"},
    secret_kind="password",
    secret_placeholder="env:SYNAPSE_PASSWORD",
    secret_help="The password of the SQL login above. Entra ID sign-in is not offered yet.",
    secret_parameter="password",
    connect=_connect,
    dialect=Dialect(
        record_type="NVARCHAR(MAX)",
        string_type="NVARCHAR(4000)",
        timestamp_type="DATETIME2",
        placeholder="?",
        json_expression="{p}",
        # SQL Server's parameter cap per statement.
        max_parameters=2_100,
        create_table=create_table,
        create_schema=create_schema,
    ),
    type_name=type_name,
    notes="Records land as JSON text in an NVARCHAR(MAX) column; JSON_VALUE and "
          "OPENJSON read them. A dedicated SQL pool creates the table with its "
          "default distribution; a serverless pool cannot create tables at all and "
          "will say so.",
)

__all__ = ["WAREHOUSE", "create_schema", "create_table", "type_name"]
