"""Writing to a destination connection, once.

Moved here from ``lab.destinations.snowflake`` when ``Destination`` became a
:class:`~lab.connections.model.Connection` with ``direction="destination"``.
Nothing about the SQL changed; what changed is that the credential arrives on
the connection itself rather than through
an authentication profile (gone since Proposal 0018), which was only ever an API-shaped
entity being asked to hold one string.

Deliberately not a pipeline. There is no schedule, no watermark, no state
between runs, no retry and no deduplication -- the evidence needed to do those
*correctly* is not yet available, and an incremental load built on a guessed
record identity silently loses or duplicates rows.

One load, every warehouse. The statements are the same three everywhere --
create the table if it is absent, truncate if asked, insert the records as JSON
beside their provenance -- and what differs is a :class:`~lab.warehouse.base.Dialect`:
the type the record lands in, how a bound string becomes it, the driver's
placeholder, and how many of them one statement may carry. Snowflake's dialect
is the default the SQL builders take, because they were written against it.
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
from lab.connections.probe import test_connection
from lab.warehouse.base import (
    BLOCKED,
    FAILED,
    OK,
    UNSUPPORTED,
    CredentialUnavailable,
    Dialect,
    credential_for,
    open_session,
)
from lab.warehouse.snowflake import WAREHOUSE as _SNOWFLAKE

DEFAULT_DIALECT: Dialect = _SNOWFLAKE.dialect

__all__ = [
    "APPEND",
    "BLOCKED",
    "FAILED",
    "DEFAULT_DIALECT",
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
    "insert_chunk",
    "insert_sql",
    "load",
    "qualified_parts",
]

#: How a load treats what is already in the table.
APPEND = "append"
REPLACE = "replace"
WRITE_MODES: frozenset[str] = frozenset({APPEND, REPLACE})

#: The column the record itself lands in. Its type is the warehouse's own
#: semi-structured one -- ``VARIANT``, ``JSONB``, ``SUPER``, ``JSON`` -- and using
#: it is the decision *not* to infer a schema: Phase 3.6 measured that inferring
#: identity and type from a small sample is wrong often enough to matter, and a
#: load that guesses column types would bake those errors into a table. The JSON
#: goes in as it came back, and shaping it is a modelling step downstream with
#: the whole dataset in view.
RECORD_COLUMN = "RECORD"

#: Provenance, so every row can be traced to the exact recorded interaction it
#: came from. Underscored to keep them out of the way of the record's own keys.
#: The types are logical -- ``string``, ``timestamp`` -- and the dialect renders
#: them, because a STRING in one system is a TEXT or an NVARCHAR in the next.
PROVENANCE_COLUMNS: tuple[tuple[str, str], ...] = (
    ("_SOURCE_API", "string"),
    ("_SOURCE_ENDPOINT", "string"),
    ("_RUN_ID", "string"),
    ("_INTERACTION_ID", "string"),
    ("_DATASET_PATH", "string"),
    ("_LOADED_AT", "timestamp"),
)

#: Refused rather than quoted. A table name reaches this module from a plan a
#: person wrote, and it is interpolated into DDL -- there is no bind parameter
#: for an identifier. Restricting it to the shape every system here accepts
#: unquoted is what keeps that interpolation safe.
IDENTIFIER = re.compile(r"^[A-Za-z_][A-Za-z0-9_$]*(\.[A-Za-z_][A-Za-z0-9_$]*){0,2}$")


def _rendered(logical: str, dialect: Dialect) -> str:
    return {"string": dialect.string_type, "timestamp": dialect.timestamp_type}[logical]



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


def create_schema_sql(table: str, dialect: Dialect = DEFAULT_DIALECT) -> str | None:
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
    if dialect.create_schema is not None:
        return dialect.create_schema(target)
    return f"CREATE SCHEMA IF NOT EXISTS {target}"


def create_table_sql(table: str, dialect: Dialect = DEFAULT_DIALECT) -> str:
    """DDL for the landing table. Created if absent, never redefined.

    ``CREATE TABLE IF NOT EXISTS`` rather than ``CREATE OR REPLACE``: a table
    somebody has already granted access to, or built a view on, must not be
    dropped because a load ran. T-SQL spells "if absent" differently, and the
    dialect says so.
    """
    columns = ",\n  ".join(
        [f"{RECORD_COLUMN} {dialect.record_type}"]
        + [f"{name} {_rendered(type_, dialect)}" for name, type_ in PROVENANCE_COLUMNS]
    )
    if dialect.create_table is not None:
        return dialect.create_table(table, columns)
    return f"CREATE TABLE IF NOT EXISTS {table} (\n  {columns}\n)"


#: Rows per INSERT. Bounded because the statement carries one placeholder tuple
#: per row and a single unbounded statement is a way to discover a server limit
#: in production rather than here.
INSERT_CHUNK = 500


def insert_sql(table: str, rows: int = 1, dialect: Dialect = DEFAULT_DIALECT) -> str:
    """One statement for ``rows`` records, each parsed into the record type.

    The JSON crosses as bound text and the dialect's expression turns it into
    the record type server-side -- ``PARSE_JSON``, ``::jsonb``, ``JSON_PARSE``.
    The record is bound, never interpolated.

    Snowflake will not accept ``PARSE_JSON`` inside ``VALUES``, so its rows go
    through ``INSERT ... SELECT ... FROM VALUES``; and they are in one statement
    rather than in ``executemany`` because its driver only rewrites plain
    ``INSERT ... VALUES`` into a multi-row form and raises ``252001: Failed to
    rewrite multi-row insert`` on this shape. Every other system takes a
    multi-row ``VALUES`` with the expression inline.
    """
    names = ", ".join([RECORD_COLUMN] + [name for name, _ in PROVENANCE_COLUMNS])
    width = 1 + len(PROVENANCE_COLUMNS)
    p = dialect.placeholder
    if dialect.select_from_values:
        selected = ", ".join(
            [dialect.json_expression.format(p="column1")]
            + [f"column{n}" for n in range(2, width + 1)]
        )
        tuple_placeholder = "(" + ", ".join([p] * width) + ")"
        values = ", ".join([tuple_placeholder] * max(rows, 1))
        return f"INSERT INTO {table} ({names}) SELECT {selected} FROM VALUES {values}"
    cells = [dialect.json_expression.format(p=p)] + [p] * (width - 1)
    tuple_placeholder = "(" + ", ".join(cells) + ")"
    values = ", ".join([tuple_placeholder] * max(rows, 1))
    return f"INSERT INTO {table} ({names}) VALUES {values}"


def insert_chunk(dialect: Dialect = DEFAULT_DIALECT) -> int:
    """Rows per statement: :data:`INSERT_CHUNK`, or fewer where the driver caps
    the parameters one statement may carry."""
    if dialect.max_parameters is None:
        return INSERT_CHUNK
    width = 1 + len(PROVENANCE_COLUMNS)
    return max(1, min(INSERT_CHUNK, dialect.max_parameters // width))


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
    spec = connection.warehouse
    if spec is None:
        return blocked(
            f"{connection.id!r} is a {connection.type!r} connection; only a warehouse "
            f"connection can be loaded into"
        )
    dialect = spec.dialect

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
        credential = credential_for(
            connection.secret_ref, resolve_secret=resolve_secret,
            required=spec.method(connection.config.get("auth_method")).needs_secret,
        )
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
    schema_ddl = create_schema_sql(table, dialect)

    statements: list[str] = [create_table_sql(table, dialect)]
    if mode == REPLACE:
        statements.append(f"TRUNCATE TABLE {table}")

    session = open_session(spec, connection.config, credential, connect=connect)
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
            chunk = insert_chunk(dialect)
            for start in range(0, len(rows), chunk):
                batch = rows[start:start + chunk]
                flat = [value for row in batch for value in row]
                cursor.execute(insert_sql(table, len(batch), dialect), flat)
                written += cursor.rowcount if cursor.rowcount is not None else 0
            # Snowflake autocommits; PostgreSQL, Redshift and T-SQL do not, and a
            # load that said "written" about rows a rollback then discarded would
            # be the worst possible report. Drivers without a commit -- and the
            # test fakes -- are simply not asked.
            commit = getattr(session, "commit", None)
            if callable(commit):
                commit()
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
                             + statements + [insert_sql(table, dialect=dialect)]),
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
                         + statements + [insert_sql(table, dialect=dialect)]),
    )
