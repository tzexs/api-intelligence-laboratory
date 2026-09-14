"""PostgreSQL, and the type-code names it shares with Redshift.

Not a data warehouse in the marketing sense, and the most common thing a
pipeline is asked to land in. The driver is the one the platform already uses
for its own database, so the extra costs nothing new. Records land in ``JSONB``.
"""

from __future__ import annotations

import contextlib
import os
import shutil
import tempfile
from collections.abc import Iterator
from typing import Any

from lab.warehouse.base import AuthMethod, Credential, Dialect, Warehouse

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


def _connect(  # pragma: no cover - needs the driver
    config: dict[str, Any], credential: Credential
) -> Any:
    import psycopg  # noqa: PLC0415  (optional extra, imported on use)
    from psycopg import sql  # noqa: PLC0415

    method = config.get("auth_method") or "password"
    parameters: dict[str, Any] = {
        "host": config["host"],
        "user": config["user"],
        "dbname": config["database"],
        "connect_timeout": 10,
        "application_name": "forge-api",
    }
    if config.get("port"):
        parameters["port"] = int(config["port"])
    if config.get("sslmode"):
        parameters["sslmode"] = config["sslmode"]

    if method == "password":
        parameters["password"] = credential.password
        connection = psycopg.connect(**parameters)
    elif method == "client_certificate":
        # libpq reads certificates from files and nowhere else. The values are
        # written to a private directory for the length of the handshake and
        # removed as soon as the session is open; libpq does not read them
        # again. The key is the secret, the certificate and the CA are
        # references beside it.
        parameters.setdefault("sslmode", "verify-full")
        with _pem_files(
            sslkey=credential.password,
            sslcert=credential.resolve(config["client_cert_ref"]),
            sslrootcert=credential.resolve(config.get("ca_cert_ref")),
        ) as paths:
            connection = psycopg.connect(**parameters, **paths)
    else:
        raise LookupError(f"unknown auth_method {method!r} for postgres")

    if config.get("schema"):
        with connection.cursor() as cursor:
            cursor.execute(
                sql.SQL("SET search_path TO {}").format(sql.Identifier(config["schema"]))
            )
    return connection


@contextlib.contextmanager
def _pem_files(**pems: str | None) -> Iterator[dict[str, str]]:
    """PEM values as 0600 files in a fresh private directory, gone on exit."""
    directory = tempfile.mkdtemp(prefix="forge-api-tls-")
    try:
        paths: dict[str, str] = {}
        for name, pem in pems.items():
            if not pem:
                continue
            path = os.path.join(directory, name + ".pem")
            descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
                handle.write(pem.replace("\\n", "\n").strip() + "\n")
            paths[name] = path
        yield paths
    finally:
        shutil.rmtree(directory, ignore_errors=True)


AUTH_METHODS: tuple[AuthMethod, ...] = (
    AuthMethod(
        id="password", label="Password",
        secret_kind="password", secret_placeholder="env:POSTGRES_PASSWORD",
        secret_help="The password of the role above. A token from AWS RDS IAM or "
                    "Cloud SQL IAM is presented the same way: generate it, put it "
                    "behind the reference.",
    ),
    AuthMethod(
        id="client_certificate", label="Client certificate (mTLS)",
        references=("client_cert_ref", "ca_cert_ref"),
        help={
            "client_cert_ref": "Where the client certificate (PEM) lives. Its common "
                               "name must be the role above, or be mapped to it in pg_ident.",
            "ca_cert_ref": "Optional. Where the CA certificate (PEM) that signed the "
                           "server's lives; needed for verify-full.",
        },
        placeholders={"client_cert_ref": "env:POSTGRES_CLIENT_CERT",
                      "ca_cert_ref": "env:POSTGRES_CA_CERT"},
        secret_kind="client key (PEM)", secret_placeholder="env:POSTGRES_CLIENT_KEY",
        secret_help="The client certificate's private key, PEM, whole. sslmode "
                    "becomes verify-full unless the connection says otherwise.",
        notes="The server must have `cert` authentication for this role in pg_hba.conf.",
    ),
)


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
        "user": "The login role. Its password is the field below: typed, or a reference.",
        "database": "The database to connect to.",
        "port": "Optional. 5432 when left out.",
        "schema": "Optional. The session's search_path; a query may still name any schema.",
        "sslmode": "Optional. `require` for a managed instance; `disable` only on a laptop.",
    },
    placeholders={"host": "db.example.com", "port": "5432", "sslmode": "require"},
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
    auth_methods=AUTH_METHODS,
    session_setup_sql=session_setup_sql,
    type_name=type_name,
    notes="Records land in a JSONB column, queryable with the -> and ->> operators. "
          "The role the connection uses decides what a dataset may read; grant it "
          "SELECT only where read-only should be the database's rule and not ours.",
)

__all__ = ["AUTH_METHODS", "OID_NAMES", "WAREHOUSE", "session_setup_sql", "type_name"]
