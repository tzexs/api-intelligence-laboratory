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

from lab.warehouse.base import AuthMethod, Credential, Dialect, Warehouse


def _connect(  # pragma: no cover - needs the driver
    config: dict[str, Any], credential: Credential
) -> Any:
    import mssql_python  # noqa: PLC0415  (optional extra, imported on use)

    # The driver validates the string against its own keyword list: APP is
    # reserved for it, and the login timeout is an argument of connect() rather
    # than a keyword. Ten seconds: a test that cannot log in by then has its
    # answer. Entra ID methods go through the driver's own azure-identity
    # flows, named by the Authentication keyword it documents.
    method = config.get("auth_method") or "sql_password"
    parts = [
        f"Server=tcp:{config['server']},{int(config.get('port') or 1433)}",
        f"Database={config['database']}",
        "Encrypt=yes",
        "TrustServerCertificate=no",
    ]
    extra: dict[str, Any] = {}
    if method == "sql_password":
        parts += [f"UID={config['user']}", f"PWD={credential.password}"]
    elif method == "entra_service_principal":
        parts += ["Authentication=ActiveDirectoryServicePrincipal",
                  f"UID={config['client_id']}", f"PWD={credential.password}"]
    elif method == "entra_managed_identity":
        parts.append("Authentication=ActiveDirectoryMSI")
        if config.get("client_id"):
            parts.append(f"UID={config['client_id']}")
    elif method == "entra_default":
        parts.append("Authentication=ActiveDirectoryDefault")
    elif method == "entra_interactive":
        parts.append("Authentication=ActiveDirectoryInteractive")
    elif method == "entra_device_code":
        parts.append("Authentication=ActiveDirectoryDeviceCode")
    elif method == "access_token":
        # A token minted elsewhere, handed to the driver the way ODBC takes one.
        from mssql_python.auth import AADAuth  # noqa: PLC0415
        from mssql_python.constants import ConstantsDDBC  # noqa: PLC0415

        token_struct = AADAuth.get_token_struct(credential.password)
        extra["attrs_before"] = {ConstantsDDBC.SQL_COPT_SS_ACCESS_TOKEN.value: token_struct}
    else:
        raise LookupError(f"unknown auth_method {method!r} for synapse")
    return mssql_python.connect(";".join(parts), timeout=10, **extra)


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
    required=("server", "database"),
    optional=("port",),
    query_required=(),
    help={
        "server": "The SQL endpoint, e.g. myworkspace.sql.azuresynapse.net. Not a URL.",
        "database": "The dedicated SQL pool (or database) to connect to.",
        "port": "Optional. 1433 when left out.",
    },
    placeholders={"server": "myworkspace.sql.azuresynapse.net", "port": "1433"},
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
    auth_methods=(
        AuthMethod(
            id="sql_password", label="SQL login",
            required=("user",),
            help={"user": "The SQL login. Its password is the field below: typed, or a reference."},
            secret_kind="password", secret_placeholder="env:SYNAPSE_PASSWORD",
            secret_help="The password of the SQL login.",
        ),
        AuthMethod(
            id="entra_service_principal", label="Entra ID service principal",
            required=("client_id",),
            help={"client_id": "The app registration's application (client) id. The tenant "
                               "is taken from the server's own sign-in redirect."},
            secret_kind="Entra client secret", secret_placeholder="env:AZURE_CLIENT_SECRET",
            secret_help="The app registration's client secret.",
        ),
        AuthMethod(
            id="entra_managed_identity", label="Entra ID managed identity",
            optional=("client_id",),
            help={"client_id": "Optional. The client id of a user-assigned identity; empty "
                               "for the system-assigned one."},
            secret_kind=None,
            secret_help="No secret here: the identity is the Azure VM's, container's or "
                        "app's own.",
        ),
        AuthMethod(
            id="entra_default", label="Entra ID default chain",
            secret_kind=None,
            secret_help="No secret here: azure-identity's DefaultAzureCredential walks the "
                        "environment, a managed identity, the Azure CLI and the rest.",
        ),
        AuthMethod(
            id="access_token", label="Entra ID access token",
            secret_kind="Entra access token", secret_placeholder="env:SYNAPSE_ACCESS_TOKEN",
            secret_help="A token for https://database.windows.net/ minted elsewhere; Forge "
                        "API does not refresh it.",
        ),
        AuthMethod(
            id="entra_interactive", label="Entra ID interactive (browser)",
            secret_kind=None, interactive=True,
            notes="Opens the sign-in in a browser on the machine running the driver, "
                  "which the server is not.",
        ),
        AuthMethod(
            id="entra_device_code", label="Entra ID device code",
            secret_kind=None, interactive=True,
            notes="Prints a code to enter in a browser somewhere; nobody is watching "
                  "the server's output.",
        ),
    ),
    type_name=type_name,
    notes="Records land as JSON text in an NVARCHAR(MAX) column; JSON_VALUE and "
          "OPENJSON read them. A dedicated SQL pool creates the table with its "
          "default distribution; a serverless pool cannot create tables at all and "
          "will say so. Entra ID methods need azure-identity, which the driver "
          "brings.",
)

__all__ = ["WAREHOUSE", "create_schema", "create_table", "type_name"]
