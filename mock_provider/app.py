"""A deliberately adversarial API, with a deliberately wrong specification.

Proposal 0001 section 4.3, approved: Discovery 01's own validation experiments
cannot be run against third-party APIs. Experiment 2 needs a record to be
*modified* and the timestamp watched; Experiment 4 needs a constructed
disagreement between documentation, runtime and customer. Mission section 10
forbids both against someone else's production API.

So this provider exists to be wrong in specific, documented ways:

============================  ==========================  =====================
Its OpenAPI claims            It actually does            Which experiment
============================  ==========================  =====================
offset pagination             cursor pagination           X-01, Disc.01 Exp 4
``limit`` max 500             clamps silently at 50       X-01
``since`` is inclusive        exclusive (strictly >)      X-02 sub-claim 5
``updated_at`` never null     null on some records        X-02 sub-claim 7 / IN-6
``total`` always present      absent once paging starts   X-01 termination
============================  ==========================  =====================

Beyond the lies, it can be configured to reproduce mission section 18's edge
cases on demand: cursor expiry, unstable ordering, duplicate timestamps at a
page boundary, records mutated mid-extraction, 429 with ``Retry-After``,
malformed JSON, and an empty final page.

Every claim derived from this provider is asserted in ``environment:
simulated``, and ``ValidityContext.matches`` requires an exact environment
match, so simulated evidence can never support a conclusion about a real API.
A test enforces it.

Run it with::

    uv run uvicorn mock_provider.app:app --port 8099
"""

from __future__ import annotations

import base64
import json
import random
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from fastapi import FastAPI, Query, Request, Response
from fastapi.responses import JSONResponse, PlainTextResponse

# The instant the seeded dataset is anchored to. Fixed, so every run of the
# laboratory against a freshly reset provider observes identical data.
EPOCH = datetime(2026, 1, 1, 0, 0, 0, tzinfo=UTC)

#: Real clamp. The published OpenAPI says 500.
TRUE_MAX_PAGE_SIZE = 50


def iso(dt: datetime) -> str:
    return dt.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


@dataclass
class Customer:
    id: str
    name: str
    email: str
    created_at: datetime
    updated_at: datetime | None
    archived: bool = False
    #: Bumped by /_control/touch. Kept separate so the experiment can assert
    #: that a mutation happened even if updated_at fails to move.
    revision: int = 0

    def render(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "email": self.email,
            "created_at": iso(self.created_at),
            "updated_at": iso(self.updated_at) if self.updated_at else None,
            "archived": self.archived,
            "revision": self.revision,
        }


@dataclass
class Behaviour:
    """Which adversarial behaviours are currently switched on."""

    #: Cursors stop working after this many subsequent requests. 0 disables.
    cursor_ttl_requests: int = 0
    #: Return records in a different order on each request.
    unstable_ordering: bool = False
    #: Emit a 429 with Retry-After on every Nth request. 0 disables.
    rate_limit_every: int = 0
    #: Mutate one record's updated_at while a pagination walk is in progress.
    mutate_during_pagination: bool = False
    #: Serve a final page containing zero records before signalling the end.
    empty_final_page: bool = True
    #: ``since`` is exclusive. Flip to observe the framework detect the change.
    since_inclusive: bool = False


@dataclass
class State:
    customers: list[Customer] = field(default_factory=list)
    behaviour: Behaviour = field(default_factory=Behaviour)
    request_count: int = 0
    cursor_issue: dict[str, int] = field(default_factory=dict)
    seed: int = 7

    # More records than TRUE_MAX_PAGE_SIZE (so the silent clamp is observable)
    # but few enough that a bounded walk reaches the end (so termination and
    # the empty final page are observable too).
    def reset(self, seed: int = 7, count: int = 60) -> None:
        self.seed = seed
        self.request_count = 0
        self.cursor_issue.clear()
        self.behaviour = Behaviour()
        rng = random.Random(seed)
        self.customers = []
        for i in range(count):
            # Duplicate timestamps every fifth record: mission section 18,
            # "identical timestamps" and "updates occurring exactly at the
            # watermark". This is what makes boundary semantics observable.
            bucket = i // 5
            updated = EPOCH + timedelta(hours=bucket * 6, minutes=(i % 5) * 0)
            created = updated - timedelta(days=rng.randint(1, 400))
            self.customers.append(
                Customer(
                    id=f"cus_{i:04d}{rng.randrange(16**6):06x}",
                    name=f"Customer {i:03d}",
                    email=f"customer{i:03d}@example.invalid",
                    created_at=created,
                    # Two records have a null updated_at: a nullable watermark
                    # silently drops records from every incremental run, which
                    # gate IN-6 exists to catch.
                    updated_at=None if i in (11, 29) else updated,
                )
            )


STATE = State()
STATE.reset()

app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)

_SPEC_PATH = Path(__file__).parent / "openapi.json"


def _encode_cursor(offset: int, issued_at: int) -> str:
    return base64.urlsafe_b64encode(f"{offset}:{issued_at}".encode()).decode().rstrip("=")


def _decode_cursor(cursor: str) -> tuple[int, int] | None:
    try:
        padded = cursor + "=" * (-len(cursor) % 4)
        offset, issued = base64.urlsafe_b64decode(padded.encode()).decode().split(":")
        return int(offset), int(issued)
    except Exception:
        return None


def _error(status: int, code: str, message: str, **extra: Any) -> JSONResponse:
    return JSONResponse(
        status_code=status,
        content={"error": {"code": code, "message": message, **extra}},
    )


@app.middleware("http")
async def _count_and_maybe_limit(request: Request, call_next):
    if request.url.path.startswith("/_control") or request.url.path == "/openapi.json":
        return await call_next(request)

    STATE.request_count += 1
    every = STATE.behaviour.rate_limit_every
    if every and STATE.request_count % every == 0:
        return JSONResponse(
            status_code=429,
            content={"error": {"code": "rate_limited", "message": "Too many requests"}},
            headers={
                "Retry-After": "1",
                "X-RateLimit-Limit": str(every),
                "X-RateLimit-Remaining": "0",
            },
        )
    return await call_next(request)


@app.get("/openapi.json")
def openapi_document() -> Response:
    """Serve the hand-written, deliberately inaccurate specification.

    FastAPI's generated document is disabled: an accurate spec would make this
    provider useless for the experiment it exists to support.
    """
    return Response(
        content=_SPEC_PATH.read_bytes(),
        media_type="application/json",
    )


@app.get("/customers")
def list_customers(
    limit: int = Query(default=10),
    cursor: str | None = Query(default=None),
    offset: int | None = Query(default=None),
    since: str | None = Query(default=None),
    include_archived: bool = Query(default=False),
) -> Response:
    """Cursor-paginated, despite what the specification says."""
    behaviour = STATE.behaviour

    # The documented `offset` parameter is accepted and silently ignored. This
    # is nastier than rejecting it, and entirely realistic: an ingestion built
    # from the documentation would re-read page one forever.
    del offset

    records = [c for c in STATE.customers if include_archived or not c.archived]

    if since is not None:
        try:
            boundary = datetime.fromisoformat(since.replace("Z", "+00:00"))
        except ValueError:
            return _error(400, "invalid_parameter", f"since is not a timestamp: {since!r}")
        if behaviour.since_inclusive:
            records = [c for c in records if c.updated_at and c.updated_at >= boundary]
        else:
            # Exclusive. The specification says inclusive.
            records = [c for c in records if c.updated_at and c.updated_at > boundary]

    records.sort(key=lambda c: (c.updated_at or EPOCH, c.id))
    if behaviour.unstable_ordering:
        random.Random(STATE.request_count).shuffle(records)

    effective_limit = max(1, min(limit, TRUE_MAX_PAGE_SIZE))

    start = 0
    if cursor is not None:
        decoded = _decode_cursor(cursor)
        if decoded is None:
            return _error(400, "invalid_cursor", "Cursor could not be decoded")
        start, issued_at = decoded
        ttl = behaviour.cursor_ttl_requests
        if ttl and STATE.request_count - issued_at > ttl:
            return _error(
                400,
                "cursor_expired",
                f"Cursor expired after {ttl} requests",
                issued_at_request=issued_at,
            )

    if behaviour.mutate_during_pagination and start > 0:
        # A record changes underneath the walk: mission section 18, "records
        # updated during extraction".
        victim = STATE.customers[0]
        victim.updated_at = EPOCH + timedelta(days=900)
        victim.revision += 1

    page = records[start : start + effective_limit]
    next_start = start + len(page)
    has_more = next_start < len(records)
    if not has_more and behaviour.empty_final_page and page:
        # One more page exists, and it is empty. An extractor that stops on
        # "fewer records than requested" gets this wrong.
        has_more = True

    body: dict[str, Any] = {
        "data": [c.render() for c in page],
        "meta": {
            "next_cursor": _encode_cursor(next_start, STATE.request_count) if has_more else None,
            "has_more": has_more,
        },
    }
    # `total` appears only on the first page, though the spec promises it
    # always. An extractor that trusts it to validate completeness breaks.
    if cursor is None:
        body["meta"]["total"] = len(records)

    return JSONResponse(content=body)


@app.get("/customers/{customer_id}")
def get_customer(customer_id: str) -> Response:
    for customer in STATE.customers:
        if customer.id == customer_id:
            return JSONResponse(content={"data": customer.render()})
    return _error(404, "not_found", f"No customer {customer_id}")


@app.get("/broken/malformed")
def malformed() -> Response:
    """Valid content type, invalid body. Mission section 18, malformed JSON."""
    return Response(
        content=b'{"data": [{"id": "cus_0001", "name": "truncated"',
        media_type="application/json",
    )


@app.get("/broken/empty")
def empty_body() -> Response:
    """HTTP 200, content type JSON, zero bytes."""
    return Response(content=b"", media_type="application/json")


@app.get("/broken/wrong-content-type")
def wrong_content_type() -> Response:
    """JSON body served as text/plain."""
    return PlainTextResponse(content=json.dumps({"data": []}), media_type="text/plain")


@app.get("/broken/app-error")
def application_error() -> Response:
    """HTTP 200 carrying an application-level failure.

    Mission section 18: "HTTP success with application-level error". An
    extractor that checks only the status code ingests this as data.
    """
    return JSONResponse(content={"status": "error", "message": "quota exceeded", "data": []})


# ---------------------------------------------------------------------------
# Control plane. Not part of the simulated API's surface; used by experiments
# to create the conditions a real provider would never let us create.
# ---------------------------------------------------------------------------


@app.post("/_control/reset")
def control_reset(seed: int = 7, count: int = 60) -> dict[str, Any]:
    STATE.reset(seed=seed, count=count)
    return {"ok": True, "customers": len(STATE.customers), "seed": seed}


@app.post("/_control/config")
async def control_config(request: Request) -> dict[str, Any]:
    payload = await request.json()
    for key, value in (payload or {}).items():
        if hasattr(STATE.behaviour, key):
            setattr(STATE.behaviour, key, value)
    return {"ok": True, "behaviour": STATE.behaviour.__dict__}


@app.post("/_control/touch/{customer_id}")
def control_touch(customer_id: str, advance_seconds: int = 3600) -> Response:
    """Modify a record. This is X-02 sub-claim 3, and it exists nowhere else.

    ``revision`` always increments, so an experiment can distinguish "the
    record did not change" from "the record changed but ``updated_at`` did not
    move" -- which is precisely the failure mode that makes a plausible-looking
    watermark unsafe.
    """
    for customer in STATE.customers:
        if customer.id == customer_id:
            customer.revision += 1
            customer.name = f"{customer.name.split(' [')[0]} [rev {customer.revision}]"
            if customer.updated_at is not None:
                customer.updated_at = customer.updated_at + timedelta(seconds=advance_seconds)
            else:
                customer.updated_at = EPOCH + timedelta(seconds=advance_seconds)
            return JSONResponse(content={"ok": True, "data": customer.render()})
    return _error(404, "not_found", f"No customer {customer_id}")


@app.post("/_control/archive/{customer_id}")
def control_archive(customer_id: str) -> Response:
    """Soft-delete a record, so deletion observability can be studied."""
    for customer in STATE.customers:
        if customer.id == customer_id:
            customer.archived = True
            customer.revision += 1
            if customer.updated_at is not None:
                customer.updated_at = customer.updated_at + timedelta(seconds=60)
            return JSONResponse(content={"ok": True, "data": customer.render()})
    return _error(404, "not_found", f"No customer {customer_id}")


@app.get("/_control/state")
def control_state() -> dict[str, Any]:
    return {
        "requests": STATE.request_count,
        "customers": len(STATE.customers),
        "behaviour": STATE.behaviour.__dict__,
        "true_max_page_size": TRUE_MAX_PAGE_SIZE,
    }
