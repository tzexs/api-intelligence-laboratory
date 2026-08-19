"""Reaching a Snowflake destination, once, to find out whether it is there.

The first destination the laboratory can actually contact. Its whole job is the
``Test Connection`` step of the create → configure → **test** → ready lifecycle:
open a session, run ``SELECT 1``, close it, and report which of four things
happened. It does not create tables, write rows, or hold a pool open.

**Why this is not routed through ``lab.runtime``.** Every HTTP request in the
laboratory goes through ``LabClient`` because that is where the host allowlist,
the request budget, the rate limiter, the recorder and the redactor live.
Snowflake does not speak HTTP to us -- it speaks its own driver protocol -- so
that path cannot carry it. What the driver does *not* get to skip is the part
that matters:

- the password is never configuration. It is resolved from the referenced
  profile's ``secret_ref``, once, here, at the moment of connecting;
- it is registered with a :class:`~lab.core.redaction.Redactor` **before** the
  driver is imported, so any exception text the driver produces is scrubbed
  before it reaches a caller, a log or an API response;
- nothing derived from the value is returned. The result carries the account,
  the user and the session context, which are configuration, and never the
  credential.

**Four outcomes, not two.** ``ok`` and ``failed`` are the obvious pair.
``blocked`` means the laboratory declined to try -- no profile, no secret,
missing configuration -- which is a statement about us, not about Snowflake.
``unsupported`` means the driver is not installed, which is a statement about
this build. Collapsing either into ``failed`` would report "your warehouse is
unreachable" about a warehouse nobody contacted.

The driver is an optional extra (``pip install -e '.[snowflake]'``). It is
imported inside the function so that every other part of the laboratory --
including the whole test suite -- runs without it.
"""

from __future__ import annotations

import contextlib
import json
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from lab.core.redaction import Redactor
from lab.destinations.model import SNOWFLAKE, Destination
from lab.profiles.model import DESTINATION, AuthProfile

#: What the test is allowed to run. A literal, not a parameter: this function
#: exists to prove a session can be opened, and anything else would make it a
#: query interface nobody asked for.
PROBE = "SELECT 1"

OK = "ok"
FAILED = "failed"
BLOCKED = "blocked"
UNSUPPORTED = "unsupported"

#: Profile types this destination can actually present. Snowflake authenticates
#: a session with a user and a password: the user is connection metadata and
#: lives in ``config``, the password is the profile's ``secret_ref``. So only a
#: ``basic`` profile fits.
#:
#: This is a fact about Snowflake's connection mechanism, not a preference. An
#: ``api_key_query`` profile describes a key sent as a URL parameter -- there is
#: no URL here, and offering one as a warehouse credential invites somebody to
#: select a credential that cannot work and to read the refusal as their
#: password being wrong.
USABLE_PROFILE_TYPES: frozenset[str] = frozenset({"basic"})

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


@dataclass(frozen=True)
class SnowflakeTestResult:
    """What happened when we tried. Never carries a credential.

    ``context`` echoes the connection configuration back so an operator can see
    *which* warehouse answered -- account, user, and whichever session keys were
    set. It is built from ``destination.config``, which structurally cannot hold
    a secret, plus the profile id, which is a reference.
    """

    status: str
    detail: str
    destination_id: str
    context: dict[str, str] = field(default_factory=dict)
    auth_profile_id: str | None = None

    @property
    def reached(self) -> bool:
        """Whether Snowflake itself answered. Only ``ok`` means it did."""
        return self.status == OK

    def to_json(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "reached": self.reached,
            "detail": self.detail,
            "destination_id": self.destination_id,
            "auth_profile_id": self.auth_profile_id,
            "context": dict(sorted(self.context.items())),
            "probe": PROBE,
        }


def _blocked(destination: Destination, detail: str, profile_id: str | None = None):
    return SnowflakeTestResult(
        status=BLOCKED, detail=detail, destination_id=destination.id,
        context={k: v for k, v in sorted(destination.config.items())},
        auth_profile_id=profile_id,
    )


def _default_connect(**parameters: Any) -> Any:  # pragma: no cover - needs the driver
    import snowflake.connector  # noqa: PLC0415  (optional extra, imported on use)

    return snowflake.connector.connect(**parameters)


def test_connection(
    destination: Destination,
    profile: AuthProfile | None,
    *,
    resolve_secret: Callable[[str], str | None] | None = None,
    connect: Callable[..., Any] | None = None,
) -> SnowflakeTestResult:
    """Open a Snowflake session, run :data:`PROBE`, and report what happened.

    ``connect`` and ``resolve_secret`` are injectable so the whole decision tree
    is testable without a warehouse or a driver. The default ``connect`` imports
    the optional driver; the default ``resolve_secret`` uses the laboratory's
    own resolver, which is the same one an API request goes through.
    """
    if destination.type != SNOWFLAKE:
        return _blocked(
            destination,
            f"{destination.id!r} is a {destination.type!r} destination; "
            f"this tests {SNOWFLAKE!r} only",
        )

    if missing := destination.missing_config:
        return _blocked(
            destination,
            f"not configured yet: {', '.join(missing)} still needed before a "
            f"connection can be attempted",
        )

    if profile is None:
        return _blocked(
            destination,
            "no authentication profile is selected, so there is no credential to "
            "present. This is a configuration gap, not a failure to connect",
        )

    if not profile.usable_for(DESTINATION):
        return _blocked(
            destination,
            f"profile {profile.id!r} is declared for the {profile.category!r} side "
            f"and cannot authenticate a destination",
            profile.id,
        )

    if profile.type not in USABLE_PROFILE_TYPES:
        return _blocked(
            destination,
            f"profile {profile.id!r} is a {profile.type!r} configuration, and "
            f"Snowflake authenticates with a user and a password. Types that fit: "
            f"{sorted(USABLE_PROFILE_TYPES)}",
            profile.id,
        )

    if not profile.secret_ref:
        return _blocked(
            destination,
            f"profile {profile.id!r} names no secret_ref, so no password can be "
            f"resolved for it",
            profile.id,
        )

    resolver = resolve_secret
    if resolver is None:  # pragma: no cover - exercised via injection in tests
        from lab.runtime.secrets import default_resolver

        resolver = default_resolver().resolve

    redactor = Redactor()
    try:
        password = resolver(profile.secret_ref)
    except Exception as exc:
        return _blocked(
            destination,
            f"the credential behind {profile.secret_ref!r} could not be resolved: "
            f"{redactor.text(f'{type(exc).__name__}: {exc}')}. Nothing was sent",
            profile.id,
        )

    if not password:
        return _blocked(
            destination,
            f"no value is available at {profile.secret_ref!r}. Nothing was sent",
            profile.id,
        )

    # Registered before the driver exists, so a driver exception that quotes the
    # password cannot carry it out of this function.
    redactor.register(password)

    context = {k: v for k, v in sorted(destination.config.items())}
    parameters = {**destination.config, "password": password}
    opener = connect or _default_connect

    try:
        connection = opener(**parameters)
    except ImportError as exc:
        return SnowflakeTestResult(
            status=UNSUPPORTED,
            detail=(
                "the Snowflake driver is not installed in this build, so the "
                "connection could not be attempted. Install the optional extra: "
                f"pip install -e '.[snowflake]' ({redactor.text(str(exc))})"
            ),
            destination_id=destination.id, context=context, auth_profile_id=profile.id,
        )
    except Exception as exc:
        return SnowflakeTestResult(
            status=FAILED,
            detail=redactor.text(f"{type(exc).__name__}: {exc}"),
            destination_id=destination.id, context=context, auth_profile_id=profile.id,
        )

    try:
        cursor = connection.cursor()
        try:
            cursor.execute(PROBE)
            cursor.fetchone()
        finally:
            cursor.close()
    except Exception as exc:
        return SnowflakeTestResult(
            status=FAILED,
            detail=redactor.text(
                f"connected, but {PROBE} failed: {type(exc).__name__}: {exc}"),
            destination_id=destination.id, context=context, auth_profile_id=profile.id,
        )
    finally:
        # A session left open is a real cost on a trial account, and closing is
        # not allowed to change what we report about the connection itself.
        with contextlib.suppress(Exception):
            connection.close()

    return SnowflakeTestResult(
        status=OK,
        detail=f"connected and {PROBE} returned",
        destination_id=destination.id, context=context, auth_profile_id=profile.id,
    )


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
    destination_id: str
    table: str | None = None
    rows_loaded: int = 0
    rows_offered: int = 0
    mode: str = APPEND
    context: dict[str, str] = field(default_factory=dict)
    auth_profile_id: str | None = None
    statements: tuple[str, ...] = ()

    @property
    def loaded(self) -> bool:
        return self.status == OK

    def to_json(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "loaded": self.loaded,
            "detail": self.detail,
            "destination_id": self.destination_id,
            "auth_profile_id": self.auth_profile_id,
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
    destination: Destination,
    profile: AuthProfile | None,
    records: list[Any],
    *,
    table: str,
    mode: str = APPEND,
    source_api: str | None = None,
    source_endpoint: str | None = None,
    run_id: str | None = None,
    interaction_id: str | None = None,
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
    context = {k: v for k, v in sorted(destination.config.items())}

    def blocked(detail: str, profile_id: str | None = None) -> LoadResult:
        return LoadResult(status=BLOCKED, detail=detail, destination_id=destination.id,
                          table=table, mode=mode, rows_offered=len(records),
                          context=context, auth_profile_id=profile_id)

    if mode not in WRITE_MODES:
        return blocked(f"unknown write mode {mode!r}; known: {sorted(WRITE_MODES)}")
    if not IDENTIFIER.match(table or ""):
        return blocked(
            f"{table!r} is not a plain Snowflake identifier. Use NAME, SCHEMA.NAME "
            f"or DATABASE.SCHEMA.NAME, letters, digits and underscores only"
        )

    # The same guard chain the connection test uses, and for the same reasons.
    probe = test_connection(destination, profile,
                            resolve_secret=resolve_secret, connect=connect)
    if probe.status != OK:
        return LoadResult(
            status=probe.status,
            detail=(f"the destination did not answer, so nothing was written: "
                    f"{probe.detail}"),
            destination_id=destination.id, table=table, mode=mode,
            rows_offered=len(records), context=context,
            auth_profile_id=probe.auth_profile_id,
        )

    if not records:
        return LoadResult(
            status=OK,
            detail="no records to load. The table was left exactly as it was",
            destination_id=destination.id, table=table, mode=mode,
            context=context, auth_profile_id=probe.auth_profile_id,
        )

    # Resolved a second time rather than carried out of the probe: a credential
    # that has been in a local variable across a network round trip is a
    # credential with a longer life than it needs.
    resolver = resolve_secret
    if resolver is None:  # pragma: no cover - exercised via injection in tests
        from lab.runtime.secrets import default_resolver

        resolver = default_resolver().resolve

    redactor = Redactor()
    password = resolver(profile.secret_ref) if profile and profile.secret_ref else None
    if not password:
        return blocked("the credential could not be resolved a second time; nothing "
                       "was written", profile.id if profile else None)
    redactor.register(password)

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

    opener = connect or _default_connect
    connection = opener(**{**destination.config, "password": password})
    written = 0
    schema_note: str | None = None
    try:
        cursor = connection.cursor()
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
            destination_id=destination.id, table=table, mode=mode,
            rows_loaded=written, rows_offered=len(records), context=context,
            auth_profile_id=probe.auth_profile_id,
            statements=tuple(([schema_ddl] if schema_ddl else [])
                             + statements + [insert_sql(table)]),
        )
    finally:
        with contextlib.suppress(Exception):
            connection.close()

    return LoadResult(
        status=OK,
        detail=(f"{written} row(s) written to {table} in {mode} mode"
                + (f" — {schema_note}" if schema_note else "")),
        destination_id=destination.id, table=table, mode=mode,
        rows_loaded=written, rows_offered=len(records), context=context,
        auth_profile_id=probe.auth_profile_id,
        statements=tuple(([schema_ddl] if schema_ddl else [])
                         + statements + [insert_sql(table)]),
    )
