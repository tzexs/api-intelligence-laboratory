"""Amazon Redshift. PostgreSQL's wire protocol with a warehouse behind it.

Amazon's own driver rather than ``psycopg``: Redshift has drifted far enough
from PostgreSQL — IAM authentication, ``SUPER``, its own type codes for the
newer types — that the Postgres driver works until the first thing that matters.
Records land in ``SUPER`` through ``JSON_PARSE``.
"""

from __future__ import annotations

from typing import Any

from lab.warehouse.base import AuthMethod, Credential, Dialect, Warehouse
from lab.warehouse.postgres import STATEMENT_TIMEOUT_MS, type_name


def session_setup_sql(tag: str) -> str:
    return f"SET statement_timeout TO {STATEMENT_TIMEOUT_MS}"


def _connect(  # pragma: no cover - needs the driver
    config: dict[str, Any], credential: Credential
) -> Any:
    import redshift_connector  # noqa: PLC0415  (optional extra, imported on use)

    method = config.get("auth_method") or "password"
    parameters: dict[str, Any] = {
        "host": config["host"],
        "port": int(config.get("port") or 5439),
        "database": config["database"],
        "timeout": 10,
        "application_name": "forge-api",
    }
    if method == "password":
        parameters["user"] = config["user"]
        parameters["password"] = credential.password
    elif method in ("iam_keys", "iam_profile"):
        # IAM: the driver asks Redshift for temporary database credentials for
        # `db_user`, signed with AWS credentials -- keys given here, or a
        # profile the machine already has. Serverless takes a work group where
        # a cluster takes an identifier.
        parameters["iam"] = True
        parameters["db_user"] = config["user"]
        parameters["region"] = config["region"]
        if config.get("serverless_work_group"):
            parameters["is_serverless"] = True
            parameters["serverless_work_group"] = config["serverless_work_group"]
        else:
            parameters["cluster_identifier"] = config["cluster_identifier"]
        if method == "iam_keys":
            parameters["access_key_id"] = config["access_key_id"]
            parameters["secret_access_key"] = credential.password
            token = credential.resolve(config.get("session_token_ref"))
            if token:
                parameters["session_token"] = token
        else:
            parameters["profile"] = config["profile"]
    elif method == "browser_saml":
        parameters["iam"] = True
        parameters["credentials_provider"] = "BrowserSamlCredentialsProvider"
        parameters["login_url"] = config["login_url"]
    else:
        raise LookupError(f"unknown auth_method {method!r} for redshift")
    connection = redshift_connector.connect(**parameters)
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
        "user": "The database user. Its password is the field below: typed, or a reference.",
        "database": "The database to connect to.",
        "port": "Optional. 5439 when left out.",
        "schema": "Optional. The session's search_path; a query may still name any schema.",
    },
    placeholders={"host": "example.abc123.eu-west-1.redshift.amazonaws.com", "port": "5439"},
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
    auth_methods=(
        AuthMethod(
            id="password", label="Database password",
            secret_kind="password", secret_placeholder="env:REDSHIFT_PASSWORD",
            secret_help="The password of the database user above.",
        ),
        AuthMethod(
            id="iam_keys", label="IAM (access keys)",
            required=("region", "access_key_id"),
            optional=("cluster_identifier", "serverless_work_group"),
            references=("session_token_ref",),
            help={
                "region": "The AWS region, e.g. eu-west-1.",
                "access_key_id": "The access key id of the IAM user or role. Its secret "
                                 "access key is the secret below.",
                "cluster_identifier": "The provisioned cluster's identifier. Leave empty "
                                      "for Serverless and set the work group instead.",
                "serverless_work_group": "The Redshift Serverless work group, if that is "
                                         "what this is.",
                "session_token_ref": "Optional. Where the session token lives, when the "
                                     "keys are temporary (STS).",
            },
            placeholders={"region": "eu-west-1", "access_key_id": "AKIA…",
                          "session_token_ref": "env:AWS_SESSION_TOKEN"},
            secret_kind="secret access key", secret_placeholder="env:AWS_SECRET_ACCESS_KEY",
            secret_help="The IAM secret access key. The driver trades it for temporary "
                        "database credentials for the user above.",
            notes="The user above is the database user IAM signs in as (db_user).",
        ),
        AuthMethod(
            id="iam_profile", label="IAM (AWS profile on this machine)",
            required=("region", "profile"),
            optional=("cluster_identifier", "serverless_work_group"),
            help={
                "region": "The AWS region, e.g. eu-west-1.",
                "profile": "The profile in this machine's AWS credentials file, or an "
                           "instance role's.",
                "cluster_identifier": "The provisioned cluster's identifier, or empty "
                                      "for Serverless.",
                "serverless_work_group": "The Redshift Serverless work group, if that is "
                                         "what this is.",
            },
            placeholders={"region": "eu-west-1", "profile": "default"},
            secret_kind=None,
            secret_help="No secret here: the AWS credentials are the machine's.",
        ),
        AuthMethod(
            id="browser_saml", label="Browser SAML (identity provider)",
            required=("login_url",),
            help={"login_url": "The identity provider's sign-in URL."},
            secret_kind=None, interactive=True,
            notes="Opens the identity provider in a browser on the machine running "
                  "the driver, which the server is not.",
        ),
    ),
    session_setup_sql=session_setup_sql,
    type_name=type_name,
    notes="Records land in a SUPER column, queryable with PartiQL dot notation. "
          "Redshift Serverless and provisioned clusters take the same connection.",
)

__all__ = ["WAREHOUSE", "session_setup_sql"]
