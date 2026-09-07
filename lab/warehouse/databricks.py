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

from lab.warehouse.base import AuthMethod, Credential, Dialect, Warehouse

#: Azure Databricks' application id in Entra: the resource a service principal's
#: token is minted for. A constant of the platform, documented by Databricks.
AZURE_DATABRICKS_SCOPE = "2ff814a6-3304-4ab8-85cb-cd0e6f879c1d/.default"


def _oauth_token(url: str, data: dict[str, str], auth: tuple[str, str] | None = None) -> str:
    """One client-credentials exchange. The token lives for about an hour and is
    used for this session only; Forge API keeps nothing."""
    import httpx  # noqa: PLC0415

    response = httpx.post(url, data=data, auth=auth, timeout=10.0)
    if response.status_code != 200:
        # The body can quote the client secret back in an error about it.
        raise RuntimeError(
            f"the token endpoint answered HTTP {response.status_code}; no session was opened"
        )
    token = response.json().get("access_token")
    if not token:
        raise RuntimeError("the token endpoint answered without an access token")
    return str(token)


def _access_token(config: dict[str, Any], credential: Credential) -> str:
    method = config.get("auth_method") or "pat"
    if method == "pat":
        return credential.password
    if method == "oauth_m2m":
        # Databricks' own OAuth: the workspace's token endpoint, HTTP basic auth
        # with the service principal's client id and secret, scope all-apis.
        return _oauth_token(
            f"https://{config['server_hostname']}/oidc/v1/token",
            {"grant_type": "client_credentials", "scope": "all-apis"},
            auth=(config["client_id"], credential.password),
        )
    if method == "azure_service_principal":
        # Entra ID: a token for the Azure Databricks resource, which the
        # workspace accepts as a bearer token.
        return _oauth_token(
            f"https://login.microsoftonline.com/{config['azure_tenant_id']}/oauth2/v2.0/token",
            {
                "grant_type": "client_credentials",
                "client_id": config["azure_client_id"],
                "client_secret": credential.password,
                "scope": AZURE_DATABRICKS_SCOPE,
            },
        )
    raise LookupError(f"unknown auth_method {method!r} for databricks")


def _connect(  # pragma: no cover - needs the driver
    config: dict[str, Any], credential: Credential
) -> Any:
    from databricks import sql  # noqa: PLC0415  (optional extra, imported on use)

    parameters: dict[str, Any] = {
        "server_hostname": config["server_hostname"],
        "http_path": config["http_path"],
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
    if (config.get("auth_method") or "pat") == "oauth_u2m":
        parameters["auth_type"] = "databricks-oauth"
    else:
        token = _access_token(config, credential)
        credential.redactor.register(token)
        parameters["access_token"] = token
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
    auth_methods=(
        AuthMethod(
            id="pat", label="Personal access token",
            secret_kind="personal access token", secret_placeholder="env:DATABRICKS_TOKEN",
            secret_help="A personal access token. There is no user field: the token is "
                        "the identity.",
        ),
        AuthMethod(
            id="oauth_m2m", label="OAuth service principal (Databricks)",
            required=("client_id",),
            help={"client_id": "The service principal's OAuth client id (its application "
                               "id in the workspace)."},
            secret_kind="OAuth client secret", secret_placeholder="env:DATABRICKS_CLIENT_SECRET",
            secret_help="The OAuth secret generated for the service principal. Forge API "
                        "trades it for a one-hour token at the workspace's token endpoint "
                        "before every session.",
        ),
        AuthMethod(
            id="azure_service_principal", label="Entra ID service principal (Azure)",
            required=("azure_tenant_id", "azure_client_id"),
            help={
                "azure_tenant_id": "The Entra tenant id.",
                "azure_client_id": "The app registration's application (client) id.",
            },
            placeholders={"azure_tenant_id": "00000000-0000-0000-0000-000000000000"},
            secret_kind="Entra client secret", secret_placeholder="env:AZURE_CLIENT_SECRET",
            secret_help="The app registration's client secret. A token for the Azure "
                        "Databricks resource is minted with it before every session.",
        ),
        AuthMethod(
            id="oauth_u2m", label="OAuth user (browser)",
            secret_kind=None, interactive=True,
            notes="Opens the workspace sign-in in a browser on the machine running "
                  "the connector, which the server is not.",
        ),
    ),
    notes="Records land in a VARIANT column (Databricks Runtime 15.3+ or a current "
          "SQL warehouse). Table names are catalog.schema.table; the connection's "
          "catalog and schema fill in what a name leaves out.",
)

__all__ = ["WAREHOUSE"]
