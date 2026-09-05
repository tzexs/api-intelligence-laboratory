"""Writing to a destination connection, once.

Moved here from ``lab.destinations.snowflake`` when ``Destination`` became a
:class:`~lab.connections.model.Connection` with ``direction="destination"``.
Nothing about the SQL changed; what changed is that the credential arrives on
the connection itself rather than through an
:class:`~lab.profiles.model.AuthProfile`, which was only ever an API-shaped
entity being asked to hold one string.

Deliberately not a pipeline. There is no schedule, no watermark, no state
between runs, no retry and no deduplication -- the evidence needed to do those
*correctly* is not yet available, and an incremental load built on a guessed
record identity silently loses or duplicates rows.
"""

from __future__ import annotations

import contextlib
import json
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from lab.connections.model import Connection
from lab.connections.snowflake import test_connection
from lab.warehouse.snowflake import (
    BLOCKED,
    FAILED,
    OK,
    UNSUPPORTED,
    CredentialUnavailable,
    credential_for,
    open_session,
)

__all__ = [
    "APPEND",
    "BLOCKED",
    "FAILED",
    "INSERT_CHUNK",
    "OK",
    "PROVENANCE_COLUMNS",
    "RECORD_COLUMN",
    "REPLACE",
    "UNSUPPORTED",
    "WRITE_MODES",
    "LoadResult",
    "create_schema_sql",
    "create_table_sql",
    "insert_sql",
    "load",
    "qualified_parts",
]

#: How a load treats what is already in the table.
APPEND = "append"
REPLACE = "replace"
WRITE_MODES: frozenset[str] = frozenset({APPEND, REPLACE})

#: The column the record itself lands in. ``VARIANT`` is Snowflake's own
#: semi-structured type, and using it is the decision *not* to infer a schema:
#: Phase 3.6 measured that inferring identity and type from a small sample is
#: wrong often enough to matter, and a load that guesses column types would bake
#: those errors into a table. The JSON goes in as it came back, and shaping it is
#: a modelling step downstream with the whole dataset in view.
RECORD_COLUMN = "RECORD"

#: Provenance, so every row can be traced to the exact recorded interaction it
#: came from. Underscored to keep them out of the way of the record's own keys.
PROVENANCE_COLUMNS: tuple[tuple[str, str], ...] = (
    ("_SOURCE_API", "STRING"),
    ("_SOURCE_ENDPOINT", "STRING"),
    ("_RUN_ID", "STRING"),
    ("_INTERACTION_ID", "STRING"),
    ("_DATASET_PATH", "STRING"),
    ("_LOADED_AT", "TIMESTAMP_NTZ"),
)

#: Refused rather than quoted. A table name reaches this module from a plan a
#: person wrote, and it is interpolated into DDL -- there is no bind parameter
#: for an identifier. Restricting it to the shape Snowflake accepts unquoted is
#: what keeps that interpolation safe.
IDENTIFIER = re.compile(r"^[A-Za-z_][A-Za-z0-9_$]*(\.[A-Za-z_][A-Za-z0-9_$]*){0,2}$")



# ---------------------------------------------------------------------------
# Loading
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class LoadResult:
    """What a load did. Never carries a credential, and never a record's values.

    ``rows_loaded`` is the count the driver reported, not the count we sent, so
    a partial write cannot be reported as a whole one.
    """

    status: str
    detail: str
    connection_id: str
    table: str | None = None
    rows_loaded: int = 0
    rows_offered: int = 0
    mode: str = APPEND
    context: dict[str, str] = field(default_factory=dict)
    secret_ref: str | None = None
    statements: tuple[str, ...] = ()

    @property
    def loaded(self) -> bool:
        return self.status == OK

    def to_json(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "loaded": self.loaded,
            "detail": self.detail,
            "connection_id": self.connection_id,
            "secret_ref": self.secret_ref,
            "table": self.table,
            "rows_loaded": self.rows_loaded,
            "rows_offered": self.rows_offered,
            "mode": self.mode,
            "context": dict(sorted(self.context.items())),
            "statements": list(self.statements),
        }


def qualified_parts(table: str) -> tuple[str | None, str | None, str]:
    """Split ``DB.SCHEMA.NAME`` / ``SCHEMA.NAME`` / ``NAME`` into its parts.

    An unqualified name lands in whatever database and schema the session was
    opened with, which the destination's own ``config`` already sets. So the
    parts that are absent here are not missing -- they are being inherited.
    """
    pieces = table.split(".")
    if len(pieces) == 3:
        return pieces[0], pieces[1], pieces[2]
    if len(pieces) == 2:
        return None, pieces[0], pieces[1]
    return None, None, pieces[0]


def create_schema_sql(table: str) -> str | None:
    """DDL for the schema the table lands in, when the name names one.

    A load that creates the table but not the schema around it makes somebody go
    and create it by hand, which is the manual step this whole path exists to
    remove. ``IF NOT EXISTS`` for the same reason the table uses it: an existing
    schema, with its grants and its other tables, must not be disturbed.

    The database is deliberately NOT created. A schema is a container this load
    legitimately owns; a database is a governance and billing unit an
    administrator provisions, and creating one as a side effect of loading 5
    rows would be reaching well past what was asked.
    """
    database, schema, _name = qualified_parts(table)
    if schema is None:
        return None
    target = f"{database}.{schema}" if database else schema
    return f"CREATE SCHEMA IF NOT EXISTS {target}"


def create_table_sql(table: str) -> str:
    """DDL for the landing table. Created if absent, never redefined.

    ``CREATE TABLE IF NOT EXISTS`` rather than ``CREATE OR REPLACE``: a table
    somebody has already granted access to, or built a view on, must not be
    dropped because a load ran.
    """
    columns = ",\n  ".join(
        [f"{RECORD_COLUMN} VARIANT"] + [f"{name} {type_}" for name, type_ in PROVENANCE_COLUMNS]
    )
    return f"CREATE TABLE IF NOT EXISTS {table} (\n  {columns}\n)"


#: Rows per INSERT. Bounded because the statement carries one placeholder tuple
#: per row and a single unbounded statement is a way to discover a server limit
#: in production rather than here.
INSERT_CHUNK = 500


def insert_sql(table: str, rows: int = 1) -> str:
    """One statement for ``rows`` records, each parsed into a VARIANT.

    ``INSERT ... SELECT ... FROM VALUES`` rather than a plain ``INSERT VALUES``:
    a VARIANT cannot be bound directly, so the JSON crosses as text and
    ``PARSE_JSON`` turns it into one server-side. The record is bound, never
    interpolated.

    The rows are in the statement rather than in ``executemany`` because the
    driver only rewrites plain ``INSERT ... VALUES`` into a multi-row form, and
    raises ``252001: Failed to rewrite multi-row insert`` on this shape. Binding
    them into one ``VALUES`` list does the same job in one round trip and keeps
    the parse server-side.
    """
    names = ", ".join([RECORD_COLUMN] + [name for name, _ in PROVENANCE_COLUMNS])
    width = 1 + len(PROVENANCE_COLUMNS)
    selected = ", ".join(
        ["PARSE_JSON(column1)"] + [f"column{n}" for n in range(2, width + 1)]
    )
    tuple_placeholder = "(" + ", ".join(["%s"] * width) + ")"
    values = ", ".join([tuple_placeholder] * max(rows, 1))
    return f"INSERT INTO {table} ({names}) SELECT {selected} FROM VALUES {values}"


def load(
    connection: Connection,
    records: list[Any],
    *,
    table: str,
    mode: str = APPEND,
    source_api: str | None = None,
    source_endpoint: str | None = None,
    run_id: str | None = None,
    interaction_id: str | None = None,
    # Still `dataset_path`, on purpose: it lands in the destination as the
    # `_DATASET_PATH` provenance column, and a column in somebody's warehouse
    # is not ours to rename. The plan calls the same value `record_path`.
    dataset_path: str | None = None,
    resolve_secret: Callable[[str], str | None] | None = None,
    connect: Callable[..., Any] | None = None,
) -> LoadResult:
    """Write ``records`` into ``table`` as VARIANT rows, once.

    Deliberately not a pipeline. There is no schedule, no watermark, no state
    between runs, no retry and no deduplication -- Phases 3.4 to 3.7 measured
    that the evidence needed to do those *correctly* is not yet available, and
    an incremental load built on a guessed record identity silently loses or
    duplicates rows. This is a load you ask for, that either happens or does not.

    ``mode=replace`` truncates first, so re-running is idempotent in the only
    sense this function can honestly offer: the table ends up holding exactly
    what this load put there.
    """
    context = {k: v for k, v in sorted(connection.config.items())}

    def blocked(detail: str) -> LoadResult:
        return LoadResult(status=BLOCKED, detail=detail, connection_id=connection.id,
                          table=table, mode=mode, rows_offered=len(records),
                          context=context, secret_ref=connection.secret_ref)

    if mode not in WRITE_MODES:
        return blocked(f"unknown write mode {mode!r}; known: {sorted(WRITE_MODES)}")
    if not IDENTIFIER.match(table or ""):
        return blocked(
            f"{table!r} is not a plain Snowflake identifier. Use NAME, SCHEMA.NAME "
            f"or DATABASE.SCHEMA.NAME, letters, digits and underscores only"
        )

    # The same guard chain the connection test uses, and for the same reasons.
    probe = test_connection(connection,
                            resolve_secret=resolve_secret, connect=connect)
    if probe.status != OK:
        return LoadResult(
            status=probe.status,
            detail=(f"the destination did not answer, so nothing was written: "
                    f"{probe.detail}"),
            connection_id=connection.id, table=table, mode=mode,
            rows_offered=len(records), context=context,
            secret_ref=connection.secret_ref,
        )

    if not records:
        return LoadResult(
            status=OK,
            detail="no records to load. The table was left exactly as it was",
            connection_id=connection.id, table=table, mode=mode,
            context=context, secret_ref=connection.secret_ref,
        )

    # Resolved a second time rather than carried out of the probe: a credential
    # that has been in a local variable across a network round trip is a
    # credential with a longer life than it needs.
    try:
        credential = credential_for(connection.secret_ref, resolve_secret=resolve_secret)
    except CredentialUnavailable:
        return blocked("the credential could not be resolved a second time; nothing "
                       "was written")
    redactor = credential.redactor

    loaded_at = datetime.now(UTC).replace(tzinfo=None)
    rows = [
        (
            json.dumps(record, ensure_ascii=False, default=str),
            source_api, source_endpoint, run_id, interaction_id, dataset_path, loaded_at,
        )
        for record in records
    ]

    # Creating the schema is a convenience, and it is attempted separately from
    # the statements that must succeed. Snowflake raises rather than passing when
    # a schema exists and the role cannot see it -- IF NOT EXISTS does not cover
    # that -- and a role with USAGE on a schema but no CREATE SCHEMA on the
    # database is an ordinary, working setup. Failing the load there would break
    # exactly the case that needed no help.
    schema_ddl = create_schema_sql(table)

    statements: list[str] = [create_table_sql(table)]
    if mode == REPLACE:
        statements.append(f"TRUNCATE TABLE {table}")

    session = open_session(connection.config, credential, connect=connect)
    written = 0
    schema_note: str | None = None
    try:
        cursor = session.cursor()
        try:
            if schema_ddl is not None:
                try:
                    cursor.execute(schema_ddl)
                except Exception as exc:
                    # Kept and reported, never raised. If the schema is genuinely
                    # absent the table statement fails next with its own message,
                    # which is the accurate one to show.
                    schema_note = redactor.text(
                        f"the schema was not created ({type(exc).__name__}: {exc}); "
                        f"continuing, because a schema that already exists needs no "
                        f"creating"
                    )
            for statement in statements:
                cursor.execute(statement)
            for start in range(0, len(rows), INSERT_CHUNK):
                batch = rows[start:start + INSERT_CHUNK]
                flat = [value for row in batch for value in row]
                cursor.execute(insert_sql(table, len(batch)), flat)
                written += cursor.rowcount if cursor.rowcount is not None else 0
        finally:
            cursor.close()
    except Exception as exc:
        detail = redactor.text(f"{type(exc).__name__}: {exc}")
        if schema_note:
            detail = f"{detail} — {schema_note}"
        return LoadResult(
            status=FAILED,
            detail=detail,
            connection_id=connection.id, table=table, mode=mode,
            rows_loaded=written, rows_offered=len(records), context=context,
            secret_ref=connection.secret_ref,
            statements=tuple(([schema_ddl] if schema_ddl else [])
                             + statements + [insert_sql(table)]),
        )
    finally:
        with contextlib.suppress(Exception):
            session.close()

    return LoadResult(
        status=OK,
        detail=(f"{written} row(s) written to {table} in {mode} mode"
                + (f" — {schema_note}" if schema_note else "")),
        connection_id=connection.id, table=table, mode=mode,
        rows_loaded=written, rows_offered=len(records), context=context,
        secret_ref=connection.secret_ref,
        statements=tuple(([schema_ddl] if schema_ddl else [])
                         + statements + [insert_sql(table)]),
    )
