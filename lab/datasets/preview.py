"""Running a dataset's query, once, and showing at most 100 rows of it.

The step between writing a query and trusting it. Open a session, run the
person's SQL **unmodified**, read at most 101 rows, close, and report the
columns with the types Snowflake declared for them.

**Why the SQL is not rewritten.** The obvious way to cap a preview is to wrap
it: ``SELECT * FROM (<sql>) LIMIT 101``. Two things are wrong with that, and
both were decided against on purpose.

Snowflake documents the ``WITH`` clause as preceding the body of a SELECT and is
silent on whether a CTE may appear inside a derived table. A cap that might not
survive a query shape a person is entitled to write is not a cap. And a rewritten
statement reports its errors against the rewritten text — so a syntax error
lands on a line number that does not exist in what the person typed, in a screen
whose whole job is to make SQL errors legible.

``ROWS_PER_RESULTSET`` was the other candidate. It works, and it is the right
shape — but it does not appear in Snowflake's published parameter reference, and
a safety property resting on an undocumented parameter is a safety property with
a expiry date nobody will be told about.

So the cap is ours: :data:`FETCH` rows through the cursor and no more,
regardless of what the query says. A ``LIMIT 5000`` in the person's SQL loses to
it. The honest cost is that the *server* may compute more than 100 rows;
:data:`STATEMENT_TIMEOUT_SECONDS` is what bounds that, and it is a documented
parameter.

**101 and not 100**, so "the first 100 of more" and "all 37 of them" are
different sentences rather than the same one.

Four outcomes, as everywhere a warehouse is contacted: ``ok``, ``failed``,
``blocked``, ``unsupported``. A SQL error is ``failed`` and carries Snowflake's
own message, redacted, because that message is the entire value of the button.
"""

from __future__ import annotations

import contextlib
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date, datetime, time
from decimal import Decimal
from typing import Any

from lab.connections.model import SNOWFLAKE, Connection
from lab.profiles.model import SOURCE, AuthProfile
from lab.warehouse.snowflake import (
    BLOCKED,
    FAILED,
    OK,
    UNSUPPORTED,
    USABLE_PROFILE_TYPES,
    CredentialUnavailable,
    credential_for,
    open_session,
)

#: Rows shown. The product decision, stated once.
PREVIEW_LIMIT = 100

#: Rows read. One more than shown, so truncation is a fact rather than a guess.
FETCH = PREVIEW_LIMIT + 1

#: How long a preview may run before Snowflake cancels it. A documented session
#: parameter, and the thing that actually bounds the cost of a careless query —
#: since the row cap deliberately does not bound server-side work.
STATEMENT_TIMEOUT_SECONDS = 30

#: Stamped on every preview so an administrator reading QUERY_HISTORY can see
#: what Forge API ran and attribute the cost. Without it, previews are
#: anonymous traffic on somebody's warehouse.
QUERY_TAG_PREFIX = "forge-api:dataset-preview"

#: Query tags are interpolated into an ALTER SESSION statement, so the value is
#: restricted to a shape that cannot close the quote. Ids are slugs already;
#: this is the guard that keeps that true rather than assumed.
_TAG_SAFE = re.compile(r"[^A-Za-z0-9:_.-]+")

#: The connector's own map wins when the driver is installed. This is the
#: fallback, and it exists so that column *types* are still named correctly in a
#: build without the driver — including in the tests, which is where the mapping
#: is actually exercised. Ordering mirrors ``snowflake.connector.constants``.
FIELD_TYPE_NAMES: tuple[str, ...] = (
    "FIXED", "REAL", "TEXT", "DATE", "TIMESTAMP", "VARIANT", "TIMESTAMP_LTZ",
    "TIMESTAMP_TZ", "TIMESTAMP_NTZ", "OBJECT", "ARRAY", "BINARY", "TIME",
    "BOOLEAN", "GEOGRAPHY", "GEOMETRY", "VECTOR", "MAP", "FILE",
    "INTERVAL_YEAR_MONTH", "INTERVAL_DAY_TIME",
)


@dataclass(frozen=True)
class PreviewResult:
    """What the query returned, or why it did not. Never carries a credential.

    ``rows`` holds the person's own data, which they asked to see and which is
    therefore not redacted. ``detail`` is, because it can quote a driver.
    """

    status: str
    detail: str
    connection_id: str
    columns: tuple[dict[str, Any], ...] = ()
    rows: tuple[tuple[Any, ...], ...] = ()
    truncated: bool = False
    limit: int = PREVIEW_LIMIT
    context: dict[str, str] = field(default_factory=dict)
    auth_profile_id: str | None = None

    @property
    def ran(self) -> bool:
        return self.status == OK

    @property
    def row_count(self) -> int:
        return len(self.rows)

    def to_json(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "ran": self.ran,
            "detail": self.detail,
            "connection_id": self.connection_id,
            "auth_profile_id": self.auth_profile_id,
            "columns": [dict(c) for c in self.columns],
            "rows": [list(r) for r in self.rows],
            "row_count": self.row_count,
            "truncated": self.truncated,
            "limit": self.limit,
            "context": dict(sorted(self.context.items())),
        }


def _blocked(
    connection: Connection, detail: str, profile_id: str | None = None
) -> PreviewResult:
    return PreviewResult(
        status=BLOCKED, detail=detail, connection_id=connection.id,
        context={k: v for k, v in sorted(connection.config.items())},
        auth_profile_id=profile_id,
    )


def _type_names() -> Any:
    """The driver's type map when it is installed, ours when it is not."""
    try:  # pragma: no cover - depends on the optional extra
        from snowflake.connector.constants import FIELD_ID_TO_NAME  # noqa: PLC0415

        return FIELD_ID_TO_NAME
    except Exception:
        return {index: name for index, name in enumerate(FIELD_TYPE_NAMES)}


def session_setup_sql(tag: str) -> str:
    """The one statement run before the person's query.

    A statement timeout, because the row cap deliberately does not bound
    server-side work, and a query tag, because a preview should be identifiable
    in ``QUERY_HISTORY`` rather than anonymous.
    """
    safe = _TAG_SAFE.sub("-", f"{QUERY_TAG_PREFIX}:{tag or 'draft'}")
    return (
        f"ALTER SESSION SET "
        f"STATEMENT_TIMEOUT_IN_SECONDS = {STATEMENT_TIMEOUT_SECONDS}, "
        f"QUERY_TAG = '{safe}'"
    )


def describe(cursor: Any) -> tuple[dict[str, Any], ...]:
    """Column names and the types Snowflake declared, from ``cursor.description``.

    Not inferred from the values. A column of nulls has a type, and a column of
    integers that happens to hold only small ones is not therefore small — the
    whole product rests on not presenting a guess as a fact, and this is the one
    place a preview could quietly start doing that.

    ``precision`` and ``scale`` travel with the name because Snowflake reports
    both ``NUMBER(38,0)`` and ``NUMBER(12,2)`` as ``FIXED``, and the difference
    between an identifier and a currency amount is entirely in the scale.
    """
    names = _type_names()
    described = getattr(cursor, "description", None) or ()
    columns: list[dict[str, Any]] = []
    for meta in described:
        # ResultMetadata is a namedtuple, so both attribute and index access
        # work; older drivers hand back a plain tuple, which is why this reads
        # positionally when the attributes are absent.
        name = getattr(meta, "name", None)
        type_code = getattr(meta, "type_code", None)
        if name is None:
            name, type_code = meta[0], meta[1]
        columns.append({
            "name": name,
            "type": names[type_code] if type_code is not None else "unknown",
            "precision": getattr(meta, "precision", None),
            "scale": getattr(meta, "scale", None),
            "nullable": getattr(meta, "is_nullable", None),
        })
    return tuple(columns)


def cell(value: Any) -> Any:
    """One value, in a form JSON can carry without lying about it.

    ``Decimal`` becomes a string rather than a float. Snowflake's ``NUMBER``
    maps to ``Decimal``, and a balance rendered through a float is a balance
    that can come back very slightly wrong — in a table whose purpose is to let
    somebody confirm the data is right.

    ``None`` stays ``None`` and is not flattened into ``""``: absent and empty
    are different, and this product does not collapse them anywhere else either.
    """
    if value is None or isinstance(value, (bool, int, str)):
        return value
    if isinstance(value, float):
        return value
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, (datetime, date, time)):
        return value.isoformat()
    if isinstance(value, (bytes, bytearray)):
        return bytes(value).hex()
    return str(value)


def preview(
    connection: Connection,
    profile: AuthProfile | None,
    sql: str,
    *,
    limit: int = PREVIEW_LIMIT,
    tag: str = "draft",
    resolve_secret: Callable[[str], str | None] | None = None,
    connect: Callable[..., Any] | None = None,
) -> PreviewResult:
    """Run ``sql`` on ``connection`` and return at most ``limit`` rows."""
    fetch = max(int(limit), 1) + 1

    if connection.type != SNOWFLAKE:
        return _blocked(
            connection,
            f"{connection.id!r} is a {connection.type!r} connection; "
            f"previewing is implemented for {SNOWFLAKE!r} only",
        )

    if missing := connection.missing_for_query:
        return _blocked(
            connection,
            f"not configured yet: {', '.join(missing)} still needed before a query "
            f"can run. A warehouse is what executes it, so a connection that tests "
            f"fine can still have nothing to run on",
        )

    if profile is None:
        return _blocked(
            connection,
            "no authentication profile is selected, so there is no credential to "
            "present. This is a configuration gap, not a failure to connect",
        )

    if not profile.usable_for(SOURCE):
        return _blocked(
            connection,
            f"profile {profile.id!r} is declared for the {profile.category!r} side "
            f"and cannot authenticate a source connection",
            profile.id,
        )

    if profile.type not in USABLE_PROFILE_TYPES:
        return _blocked(
            connection,
            f"profile {profile.id!r} is a {profile.type!r} configuration, and "
            f"Snowflake authenticates with a user and a password. Types that fit: "
            f"{sorted(USABLE_PROFILE_TYPES)}",
            profile.id,
        )

    try:
        credential = credential_for(profile, resolve_secret=resolve_secret)
    except CredentialUnavailable as exc:
        return _blocked(connection, str(exc), profile.id)

    redactor = credential.redactor
    context = {k: v for k, v in sorted(connection.config.items())}

    def failed(detail: str) -> PreviewResult:
        return PreviewResult(
            status=FAILED, detail=redactor.text(detail), connection_id=connection.id,
            limit=limit, context=context, auth_profile_id=profile.id,
        )

    try:
        session = open_session(connection.config, credential, connect=connect)
    except ImportError as exc:
        return PreviewResult(
            status=UNSUPPORTED,
            detail=(
                "the Snowflake driver is not installed in this build, so the query "
                "could not be run. Install the optional extra: "
                f"pip install -e '.[snowflake]' ({redactor.text(str(exc))})"
            ),
            connection_id=connection.id, limit=limit, context=context,
            auth_profile_id=profile.id,
        )
    except Exception as exc:
        return failed(f"{type(exc).__name__}: {exc}")

    try:
        cursor = session.cursor()
        try:
            cursor.execute(session_setup_sql(tag))
            cursor.execute(sql)
            fetched = list(cursor.fetchmany(fetch) or ())
            columns = describe(cursor)
        finally:
            cursor.close()
    except Exception as exc:
        return failed(f"{type(exc).__name__}: {exc}")
    finally:
        with contextlib.suppress(Exception):
            session.close()

    truncated = len(fetched) > limit
    rows = tuple(tuple(cell(v) for v in row) for row in fetched[:limit])

    return PreviewResult(
        status=OK,
        detail=(
            f"{len(rows)} row(s) shown; the query returns more"
            if truncated
            else f"{len(rows)} row(s), the whole result"
        ),
        connection_id=connection.id, columns=columns, rows=rows,
        truncated=truncated, limit=limit, context=context,
        auth_profile_id=profile.id,
    )
