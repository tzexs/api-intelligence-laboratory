"""Running a dataset's query, once, and showing at most 100 rows of it.

The step between writing a query and trusting it. Open a session, run the
person's SQL **unmodified**, read at most 101 rows, close, and report the
columns with the types the warehouse declared for them.

Written against Snowflake first, and every system goes down the same path: the
connection's :class:`~lab.warehouse.base.Warehouse` supplies what a session
should run before the query and how its driver names a column's type, and
nothing here knows a system by name.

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
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date, datetime, time
from decimal import Decimal
from typing import Any

from lab.connections.model import Connection
from lab.warehouse import snowflake as _snowflake
from lab.warehouse.base import (
    BLOCKED,
    FAILED,
    OK,
    UNSUPPORTED,
    CredentialUnavailable,
    credential_for,
    open_session,
)

#: Rows shown. The product decision, stated once.
PREVIEW_LIMIT = 100

#: Rows read. One more than shown, so truncation is a fact rather than a guess.
FETCH = PREVIEW_LIMIT + 1

#: Snowflake's session parameters, by the names this module gave them first.
#: They live with the warehouse now; every other system has its own or none.
STATEMENT_TIMEOUT_SECONDS = _snowflake.STATEMENT_TIMEOUT_SECONDS
QUERY_TAG_PREFIX = _snowflake.QUERY_TAG_PREFIX
FIELD_TYPE_NAMES = _snowflake.FIELD_TYPE_NAMES
session_setup_sql = _snowflake.session_setup_sql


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
    secret_ref: str | None = None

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
            "secret_ref": self.secret_ref,
            "columns": [dict(c) for c in self.columns],
            "rows": [list(r) for r in self.rows],
            "row_count": self.row_count,
            "truncated": self.truncated,
            "limit": self.limit,
            "context": dict(sorted(self.context.items())),
        }


def _blocked(connection: Connection, detail: str) -> PreviewResult:
    return PreviewResult(
        status=BLOCKED, detail=detail, connection_id=connection.id,
        context={k: v for k, v in sorted(connection.config.items())},
        secret_ref=connection.secret_ref,
    )


def describe(
    cursor: Any, type_name: Callable[[Any], str] = _snowflake.type_name
) -> tuple[dict[str, Any], ...]:
    """Column names and the types the warehouse declared, from ``cursor.description``.

    ``type_name`` is the warehouse's map from its driver's type codes to names;
    Snowflake's is the default because this function was written against it.

    Not inferred from the values. A column of nulls has a type, and a column of
    integers that happens to hold only small ones is not therefore small — the
    whole product rests on not presenting a guess as a fact, and this is the one
    place a preview could quietly start doing that.

    ``precision`` and ``scale`` travel with the name because Snowflake reports
    both ``NUMBER(38,0)`` and ``NUMBER(12,2)`` as ``FIXED``, and the difference
    between an identifier and a currency amount is entirely in the scale.
    """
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
            "type": type_name(type_code) if type_code is not None else "unknown",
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
    sql: str,
    *,
    limit: int = PREVIEW_LIMIT,
    tag: str = "draft",
    resolve_secret: Callable[[str], str | None] | None = None,
    connect: Callable[..., Any] | None = None,
) -> PreviewResult:
    """Run ``sql`` on ``connection`` and return at most ``limit`` rows."""
    fetch = max(int(limit), 1) + 1

    spec = connection.warehouse
    if spec is None:
        return _blocked(
            connection,
            f"{connection.id!r} is a {connection.type!r} connection; only a "
            f"warehouse connection can run a query",
        )

    method = spec.method(connection.config.get("auth_method"))
    if method.interactive:
        return _blocked(
            connection,
            f"{method.label} needs a browser on the machine running Forge API, and a "
            f"server has none",
        )

    if missing := connection.missing_for_query:
        return _blocked(
            connection,
            f"not configured yet: {', '.join(missing)} still needed before a query "
            f"can run. A warehouse is what executes it, so a connection that tests "
            f"fine can still have nothing to run on",
        )

    try:
        credential = credential_for(
            connection.secret_ref, resolve_secret=resolve_secret, required=method.needs_secret
        )
    except CredentialUnavailable as exc:
        return _blocked(connection, str(exc))

    redactor = credential.redactor
    context = {k: v for k, v in sorted(connection.config.items())}

    def failed(detail: str) -> PreviewResult:
        return PreviewResult(
            status=FAILED, detail=redactor.text(detail), connection_id=connection.id,
            limit=limit, context=context, secret_ref=connection.secret_ref,
        )

    try:
        session = open_session(spec, connection.config, credential, connect=connect)
    except ImportError as exc:
        return PreviewResult(
            status=UNSUPPORTED,
            detail=f"{spec.unsupported_detail(redactor, exc)}; the query could not be run",
            connection_id=connection.id, limit=limit, context=context,
            secret_ref=connection.secret_ref,
        )
    except Exception as exc:
        return failed(f"{type(exc).__name__}: {exc}")

    try:
        cursor = session.cursor()
        try:
            setup = spec.session_setup_sql(tag)
            if setup:
                cursor.execute(setup)
            cursor.execute(sql)
            fetched = list(cursor.fetchmany(fetch) or ())
            columns = describe(cursor, spec.type_name)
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
        secret_ref=connection.secret_ref,
    )
