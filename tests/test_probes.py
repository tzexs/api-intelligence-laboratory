"""Experiment probes, driven against controlled fake APIs.

Each fake is built to be wrong in one specific way, so a passing test means the
probe caught that specific failure rather than happening to produce a plausible
answer.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

import httpx

from lab.acquire.registry import ApiSpec, CollectionSpec
from lab.core.context import Environment
from lab.core.predicates import PaginationStyle, Predicate
from lab.core.redaction import Redactor
from lab.core.store import KnowledgeStore
from lab.experiments.probes.pagination import (
    PaginationContract,
    detect_next,
    find_records,
    record_key,
)
from lab.experiments.probes.watermark import WatermarkValidity
from lab.experiments.spec import ExperimentContext, ExperimentStatus
from lab.runtime.budget import RequestBudget
from lab.runtime.client import LabClient
from lab.runtime.recorder import Recorder

HOST = "api.example.com"
BASE = f"https://{HOST}"


def _spec(**overrides: Any) -> ApiSpec:
    collection = CollectionSpec(
        id="things",
        method="GET",
        path="/things",
        url=f"{BASE}/things",
        page_size_param="limit",
        page_size=2,
        oversized_page_size=999,
        watermark_sample_size=10,
        max_pages=6,
        **overrides,
    )
    return ApiSpec(
        id="demo",
        provider="Demo",
        name="Demo",
        tier="A",
        base_url=BASE,
        allowed_hosts=(HOST,),
        collections=(collection,),
    )


def _context(root: Path, handler, spec: ApiSpec) -> ExperimentContext:
    redactor = Redactor()
    recorder = Recorder(
        root=root, api_id=spec.id, environment=Environment.PRODUCTION, redactor=redactor
    )
    budget = RequestBudget(
        max_requests=40,
        allowed_hosts=frozenset(spec.allowed_hosts),
        min_interval_seconds=0.0,
    )
    client = LabClient(
        api_id=spec.id,
        environment=Environment.PRODUCTION,
        budget=budget,
        recorder=recorder,
        redactor=redactor,
        transport=httpx.MockTransport(handler),
    )
    return ExperimentContext(
        api=spec,
        collection=spec.collections[0],
        client=client,
        store=KnowledgeStore(root, spec.id),
        recorder=recorder,
        validity=spec.validity_context(),
    )


def _q(request: httpx.Request) -> dict[str, str]:
    return {k: v[0] for k, v in parse_qs(urlsplit(str(request.url)).query).items()}


# -- mechanism detection ----------------------------------------------------


def test_link_header_is_detected_before_body_keys():
    style, value, where = detect_next(
        {"next": "ignore-me"},
        {"link": '<https://api.example.com/x?page=2>; rel="next", <...>; rel="last"'},
    )
    assert style is PaginationStyle.LINK_HEADER
    assert value == "https://api.example.com/x?page=2"


def test_next_url_versus_opaque_cursor_are_distinguished():
    assert detect_next({"next": "https://x/y"}, {})[0] is PaginationStyle.NEXT_URL
    assert detect_next({"meta": {"next_cursor": "abc123"}}, {})[0] is PaginationStyle.CURSOR


def test_a_null_next_pointer_terminates_rather_than_being_ignored():
    style, value, where = detect_next({"meta": {"next_cursor": None}}, {})
    assert value is None and "end of collection" in where


def test_records_are_found_at_the_root_array_and_in_a_wrapper():
    assert find_records([{"id": 1}])[0] == "$[]"
    assert find_records({"data": [{"id": 1}], "meta": {}})[0] == "$.data[]"


def test_record_key_falls_back_when_there_is_no_id():
    assert record_key({"name": "bulbasaur"}) == "name=bulbasaur"
    assert record_key({"a": 1, "b": 2}).startswith("{")


# -- X-01 -------------------------------------------------------------------


def _cursor_api(records: list[dict], *, clamp: int = 100, unstable: bool = False):
    calls = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        params = _q(request)
        if params.get("cursor") == "lab-invalid-cursor":
            return httpx.Response(400, json={"error": {"code": "invalid_cursor"}})
        limit = min(int(params.get("limit", 2)), clamp)
        start = int(params.get("cursor", 0))
        page = records[start : start + limit]
        if unstable:
            # Order must differ *between* requests, not merely from the source
            # order -- a consistently reversed page is perfectly stable.
            page = list(reversed(page)) if calls["n"] % 2 else list(page)
        nxt = start + len(page)
        return httpx.Response(
            200,
            json={
                "data": page,
                "meta": {"next_cursor": str(nxt) if nxt < len(records) else None},
            },
        )

    return handler, calls


def test_x01_discovers_cursor_pagination_and_walks_to_the_end(root: Path):
    records = [{"id": i} for i in range(5)]
    handler, _ = _cursor_api(records)
    ctx = _context(root, handler, _spec())
    result = PaginationContract().run(ctx)

    assert result.status is ExperimentStatus.COMPLETED
    view_claims = {(c.predicate, str(c.value)) for c in ctx.store.claims}
    assert (Predicate.COLLECTION_PAGINATION_STYLE, "cursor") in view_claims
    assert any(p is Predicate.COLLECTION_PAGINATION_TERMINATION for p, _ in view_claims)
    assert "duplicates=0" in result.actual
    assert "distinct records=5" in result.actual


def test_x01_detects_a_silent_page_size_clamp(root: Path):
    records = [{"id": i} for i in range(120)]
    handler, _ = _cursor_api(records, clamp=50)
    ctx = _context(root, handler, _spec())
    result = PaginationContract().run(ctx)
    assert any("silently clamped" in o for o in result.observations)
    clamps = [c for c in ctx.store.claims if c.predicate is Predicate.COLLECTION_MAX_PAGE_SIZE]
    assert clamps and clamps[0].value == 50


def test_x01_detects_unstable_ordering(root: Path):
    records = [{"id": i} for i in range(6)]
    handler, _ = _cursor_api(records, unstable=True)
    ctx = _context(root, handler, _spec())
    PaginationContract().run(ctx)
    ordering = [c for c in ctx.store.claims if c.predicate is Predicate.ORDERING_GUARANTEED]
    assert ordering and ordering[0].value is False


def test_x01_makes_no_termination_claim_when_the_end_was_never_reached(root: Path):
    """Absence of evidence must not satisfy gate FL-3."""
    records = [{"id": i} for i in range(100)]
    handler, _ = _cursor_api(records)
    spec = _spec()
    spec = spec.model_copy(
        update={"collections": (spec.collections[0].model_copy(update={"max_pages": 2}),)}
    )
    ctx = _context(root, handler, spec)
    result = PaginationContract().run(ctx)
    assert not [
        c for c in ctx.store.claims if c.predicate is Predicate.COLLECTION_PAGINATION_TERMINATION
    ]
    assert any("no termination claim emitted" in o for o in result.observations)


def test_x01_survives_a_malformed_body(root: Path):
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=b'{"data": [', headers={"content-type": "application/json"})

    ctx = _context(root, handler, _spec())
    result = PaginationContract().run(ctx)
    assert result.status is ExperimentStatus.INCONCLUSIVE
    assert any("did not parse" in o for o in result.observations)


# -- X-02 -------------------------------------------------------------------


def _timestamped(n: int) -> list[dict]:
    return [
        {"id": i, "updated_at": f"2026-01-{(i // 2) + 1:02d}T00:00:00Z"} for i in range(n)
    ]


def _watermark_api(records: list[dict], *, exclusive: bool, honour_filter: bool = True):
    from datetime import datetime

    def handler(request: httpx.Request) -> httpx.Response:
        params = _q(request)
        rows = list(records)
        since = params.get("since")
        if since and honour_filter:
            boundary = datetime.fromisoformat(since.replace("Z", "+00:00"))
            rows = [
                r
                for r in rows
                if r.get("updated_at")
                and (t := datetime.fromisoformat(r["updated_at"].replace("Z", "+00:00")))
                and (t > boundary if exclusive else t >= boundary)
            ]
        limit = int(params.get("limit", 10))
        return httpx.Response(200, json={"data": rows[:limit], "meta": {"next_cursor": None}})

    return handler


def test_x02_detects_an_exclusive_boundary(root: Path):
    handler = _watermark_api(_timestamped(10), exclusive=True)
    ctx = _context(root, handler, _spec(time_filter_param="since"))
    result = WatermarkValidity().run(ctx)
    boundary = [
        c for c in ctx.store.claims if c.predicate is Predicate.FILTER_BOUNDARY_INCLUSIVE
    ]
    assert boundary and boundary[0].value is False
    assert any("EXCLUSIVE" in o for o in result.observations)


def test_x02_detects_an_inclusive_boundary(root: Path):
    handler = _watermark_api(_timestamped(10), exclusive=False)
    ctx = _context(root, handler, _spec(time_filter_param="since"))
    WatermarkValidity().run(ctx)
    boundary = [
        c for c in ctx.store.claims if c.predicate is Predicate.FILTER_BOUNDARY_INCLUSIVE
    ]
    assert boundary and boundary[0].value is True


def test_x02_catches_a_filter_parameter_that_is_silently_ignored(root: Path):
    """HTTP 200, parameter accepted, nothing filtered. The dangerous case."""
    handler = _watermark_api(_timestamped(10), exclusive=True, honour_filter=False)
    ctx = _context(root, handler, _spec(time_filter_param="since"))
    result = WatermarkValidity().run(ctx)
    supported = [c for c in ctx.store.claims if c.predicate is Predicate.FILTER_SUPPORTED]
    assert supported and supported[0].value is False
    assert any("silently ignored" in o for o in result.observations)


def test_x02_reports_a_positive_negative_when_there_is_no_timestamp(root: Path):
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200, json={"data": [{"name": "a"}, {"name": "b"}], "meta": {"next_cursor": None}}
        )

    ctx = _context(root, handler, _spec())
    result = WatermarkValidity().run(ctx)
    assert result.status is ExperimentStatus.COMPLETED
    assert "no candidate modification-time field found" in result.actual
    assert "not available here" in result.interpretation


def test_x02_does_not_nominate_a_creation_timestamp(root: Path):
    """created_at is a worse watermark than none: it misses every update."""
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "data": [{"id": 1, "created_at": "2026-01-01T00:00:00Z"}],
                "meta": {"next_cursor": None},
            },
        )

    ctx = _context(root, handler, _spec())
    result = WatermarkValidity().run(ctx)
    assert "no candidate modification-time field found" in result.actual
    assert any("created_at" in o for o in result.observations)


def test_x02_reports_null_watermarks(root: Path):
    records = _timestamped(10)
    records[3]["updated_at"] = None
    handler = _watermark_api(records, exclusive=True)
    ctx = _context(root, handler, _spec(time_filter_param="since"))
    result = WatermarkValidity().run(ctx)
    assert "presence=FAIL" in result.actual
    assert any("null or missing" in o for o in result.observations)


def test_x01_records_a_failed_attempt_as_knowledge(root: Path):
    """C1a: a 403 must produce claims, not silence.

    Before this, a run that could read no page passed an empty interaction list
    to the extractor, so "we are locked out" and "we never tried" looked
    identical in the knowledge store.
    """
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(403, text="You must specify an API key.",
                              headers={"content-type": "text/plain"})

    ctx = _context(root, handler, _spec())
    result = PaginationContract().run(ctx)

    assert result.status is ExperimentStatus.INCONCLUSIVE
    claims = {(c.predicate, str(c.value)) for c in ctx.store.claims}
    assert (Predicate.OPERATION_REACHABLE, "False") in claims
    assert any(p is Predicate.ERROR_TAXONOMY for p, _ in claims)


def test_a_failed_probe_alongside_good_pages_is_still_recorded(root: Path):
    """The invalid-cursor 400 is evidence even when the walk succeeded."""
    records = [{"id": i} for i in range(5)]
    handler, _ = _cursor_api(records)
    ctx = _context(root, handler, _spec())
    PaginationContract().run(ctx)

    claims = {(c.predicate, str(c.value)) for c in ctx.store.claims}
    assert (Predicate.OPERATION_REACHABLE, "True") in claims, "pages still drive reachability"
    assert any(p is Predicate.ERROR_TAXONOMY for p, _ in claims), "the 400 probe must be recorded"


# -- C4a: insufficient samples must not produce conclusions -------------------


def _flat_api(records: list[dict]):
    """No next-page pointer of any kind."""
    def handler(request: httpx.Request) -> httpx.Response:
        params = _q(request)
        limit = int(params.get("limit", 999))
        return httpx.Response(200, json={"data": records[:limit]})
    return handler


def _style_claims(ctx) -> list:
    return [c for c in ctx.store.claims if c.predicate is Predicate.COLLECTION_PAGINATION_STYLE]


def test_an_empty_collection_cannot_establish_absence_of_pagination(root: Path):
    """Elexon's first run concluded 'none' from zero rows."""
    ctx = _context(root, _flat_api([]), _spec())
    PaginationContract().run(ctx)
    styles = {str(c.value) for c in _style_claims(ctx)}
    assert styles == {"unknown"}, f"expected unknown, got {styles}"


def test_no_page_size_parameter_means_no_absence_conclusion(root: Path):
    """Comparing against a page size we never sent proves nothing."""
    spec = _spec()
    spec = spec.model_copy(
        update={"collections": (spec.collections[0].model_copy(
            update={"page_size_param": None}),)}
    )
    ctx = _context(root, _flat_api([{"id": i} for i in range(3)]), spec)
    PaginationContract().run(ctx)
    assert {str(c.value) for c in _style_claims(ctx)} == {"unknown"}


def test_a_full_page_with_no_pointer_stays_unknown(root: Path):
    ctx = _context(root, _flat_api([{"id": i} for i in range(10)]), _spec())
    PaginationContract().run(ctx)
    assert {str(c.value) for c in _style_claims(ctx)} == {"unknown"}


def test_a_sufficient_sample_still_concludes_no_pagination(root: Path):
    """The guard must not make 'none' unreachable."""
    ctx = _context(root, _flat_api([{"id": 1}]), _spec())  # 1 record, page_size 2
    PaginationContract().run(ctx)
    assert {str(c.value) for c in _style_claims(ctx)} == {"none"}


def test_two_runs_over_different_data_volumes_no_longer_disagree(root: Path):
    """The Elexon contradiction, reproduced and then absent."""
    seen = set()
    for volume in (0, 48):
        ctx = _context(root, _flat_api([{"id": i} for i in range(volume)]), _spec())
        PaginationContract().run(ctx)
        seen |= {str(c.value) for c in _style_claims(ctx)}
    assert len(seen) == 1, f"runs disagreed: {seen}"
