"""The mock provider must actually be wrong in the ways it claims to be.

If any of these start passing "correctly", the provider has been accidentally
fixed and the experiments it exists to support are no longer testing anything.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from mock_provider.app import STATE, TRUE_MAX_PAGE_SIZE, app

SPEC = json.loads((Path(__file__).resolve().parents[1] / "mock_provider" / "openapi.json").read_text())


@pytest.fixture
def client():
    STATE.reset()
    with TestClient(app) as c:
        yield c


def test_specification_claims_offset_but_runtime_serves_cursors(client):
    params = SPEC["paths"]["/customers"]["get"]["parameters"]
    names = {p["name"] for p in params}
    assert "offset" in names and "cursor" not in names, "the spec must claim offset"

    body = client.get("/customers", params={"limit": 3}).json()
    assert body["meta"]["next_cursor"], "the runtime must serve a cursor"


def test_the_offset_parameter_is_accepted_and_silently_ignored(client):
    first = client.get("/customers", params={"limit": 3}).json()["data"]
    offset = client.get("/customers", params={"limit": 3, "offset": 3}).json()["data"]
    assert [r["id"] for r in first] == [r["id"] for r in offset]


def test_declared_maximum_page_size_is_a_lie(client):
    declared = next(
        p for p in SPEC["paths"]["/customers"]["get"]["parameters"] if p["name"] == "limit"
    )["schema"]["maximum"]
    assert declared == 500
    returned = len(client.get("/customers", params={"limit": 500}).json()["data"])
    assert returned == TRUE_MAX_PAGE_SIZE < declared


def test_since_is_documented_inclusive_and_implemented_exclusive(client):
    described = SPEC["paths"]["/customers"]["get"]["parameters"][2]["description"]
    assert "inclusive" in described.lower()

    rows = client.get("/customers", params={"limit": 50}).json()["data"]
    stamps = [r["updated_at"] for r in rows if r["updated_at"]]
    boundary = min(stamps)
    at_boundary = {r["id"] for r in rows if r["updated_at"] == boundary}
    filtered = client.get("/customers", params={"limit": 50, "since": boundary}).json()["data"]
    assert not (at_boundary & {r["id"] for r in filtered}), "must be exclusive"


def test_updated_at_is_declared_non_nullable_and_is_sometimes_null(client):
    declared = SPEC["components"]["schemas"]["Customer"]["properties"]["updated_at"]
    assert declared["nullable"] is False
    rows = client.get("/customers", params={"limit": 50}).json()["data"]
    assert any(r["updated_at"] is None for r in rows)


def test_total_is_promised_on_every_page_and_appears_only_on_the_first(client):
    assert "total" in SPEC["components"]["schemas"]["ListMeta"]["required"]
    first = client.get("/customers", params={"limit": 5}).json()
    assert "total" in first["meta"]
    second = client.get(
        "/customers", params={"limit": 5, "cursor": first["meta"]["next_cursor"]}
    ).json()
    assert "total" not in second["meta"]


def test_a_final_empty_page_precedes_termination(client):
    cursor, pages = None, []
    for _ in range(20):
        params = {"limit": 25}
        if cursor:
            params["cursor"] = cursor
        body = client.get("/customers", params=params).json()
        pages.append(len(body["data"]))
        cursor = body["meta"]["next_cursor"]
        if cursor is None:
            break
    assert pages[-1] == 0, "an extractor stopping on a short page would stop too early"


def test_touch_advances_updated_at_and_always_advances_revision(client):
    row = client.get("/customers", params={"limit": 1}).json()["data"][0]
    before = row["updated_at"]
    after = client.post(f"/_control/touch/{row['id']}").json()["data"]
    assert after["updated_at"] > before
    assert after["revision"] == row["revision"] + 1


def test_archive_is_a_soft_delete(client):
    row = client.get("/customers", params={"limit": 1}).json()["data"][0]
    client.post(f"/_control/archive/{row['id']}")
    default = {r["id"] for r in client.get("/customers", params={"limit": 60}).json()["data"]}
    included = {
        r["id"]
        for r in client.get(
            "/customers", params={"limit": 60, "include_archived": True}
        ).json()["data"]
    }
    assert row["id"] not in default
    assert row["id"] in included


def test_expired_and_invalid_cursors_are_distinguishable(client):
    client.post("/_control/config", json={"cursor_ttl_requests": 1})
    first = client.get("/customers", params={"limit": 5}).json()
    client.get("/customers", params={"limit": 5})
    client.get("/customers", params={"limit": 5})
    expired = client.get("/customers", params={"limit": 5, "cursor": first["meta"]["next_cursor"]})
    assert expired.status_code == 400
    assert expired.json()["error"]["code"] == "cursor_expired"

    bad = client.get("/customers", params={"limit": 5, "cursor": "!!!not-base64!!!"})
    assert bad.json()["error"]["code"] == "invalid_cursor"


def test_rate_limiting_emits_retry_after(client):
    client.post("/_control/config", json={"rate_limit_every": 2})
    client.get("/customers", params={"limit": 1})
    limited = client.get("/customers", params={"limit": 1})
    assert limited.status_code == 429
    assert limited.headers["Retry-After"] == "1"


def test_malformed_and_empty_bodies_are_served_as_json(client):
    malformed = client.get("/broken/malformed")
    assert malformed.headers["content-type"].startswith("application/json")
    with pytest.raises(json.JSONDecodeError):
        json.loads(malformed.content)

    empty = client.get("/broken/empty")
    assert empty.status_code == 200 and empty.content == b""


def test_http_200_can_carry_an_application_level_error(client):
    response = client.get("/broken/app-error")
    assert response.status_code == 200
    assert response.json()["status"] == "error"


def test_the_dataset_is_deterministic():
    STATE.reset(seed=7)
    first = [c.id for c in STATE.customers]
    STATE.reset(seed=7)
    assert [c.id for c in STATE.customers] == first


def test_duplicate_timestamps_exist_by_construction():
    STATE.reset()
    stamps = [c.updated_at for c in STATE.customers if c.updated_at]
    assert len(stamps) > len(set(stamps))
