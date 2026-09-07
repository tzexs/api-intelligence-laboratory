"""An API nobody has a document for.

Three of the five partner integrations Forge API was measured against
have no OpenAPI description and two of them are SOAP. Their whole request
surface exists only as knowledge somebody has, so a corpus reachable only
through a document could not hold them at all.

The claim under test is that describing one by hand produces *the same object*
a parser produces, labelled as an operator assertion — not a second, weaker
kind of endpoint that the rest of Forge API has to special-case.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from lab.workbench.app import create_app


def _stored_api(root, api_id: str):
    """What the API row says. An API added through the interface is a row
    (Proposal 0013 step 4), so this is where its ``api.yaml`` lives now."""
    from lab.apis import registry as apis_mod
    from lab.db.records import Records

    return apis_mod.load_api_record(Records.local(root), api_id)



@pytest.fixture
def root(tmp_path: Path) -> Path:
    (tmp_path / "corpus").mkdir()
    return tmp_path


@pytest.fixture
def client(root: Path) -> TestClient:
    return TestClient(create_app(root=root))


API = {
    "api_id": "yardi_manual",
    "name": "Yardi ResidentData",
    "provider": "yardi",
    "base_url": "https://www.yardiasp.invalid",
    "allowed_hosts": ["www.yardiasp.invalid"],
    "max_requests": 20,
    "min_interval_seconds": 1.0,
    "approved_hosts": True,
}


def test_an_api_can_be_created_with_no_document(client: TestClient, root: Path):
    response = client.post("/api/apis/manual", json=API)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["api_id"] == "yardi_manual"
    assert body["endpoint_count"] == 0

    raw = _stored_api(root, "yardi_manual").spec
    # Empty rather than a fabricated source declaration: nothing was acquired,
    # and `lab acquire` must not be pointed at a URI that was never fetched.
    assert raw["sources"] == []
    assert raw["base_url"] == "https://www.yardiasp.invalid"


def test_the_absence_of_a_specification_is_reported_not_hidden(client: TestClient):
    body = client.post("/api/apis/manual", json=API).json()
    assert any("no specification" in w for w in body["warnings"])


def test_hosts_must_be_approved_before_anything_is_written(
    client: TestClient, root: Path
):
    """The same boundary the document flow enforces, for the same reason."""
    response = client.post("/api/apis/manual", json={**API, "approved_hosts": False})
    assert response.status_code == 400
    assert not (root / "corpus" / "yardi_manual").exists()


def test_a_soap_endpoint_can_be_described_by_hand(client: TestClient, root: Path):
    client.post("/api/apis/manual", json=API)
    response = client.post("/api/apis/yardi_manual/endpoints", json={
        "method": "POST",
        "path": "/Interfaces/ItfResidentData.asmx",
        "protocol": "soap",
        "soap_action": "http://tempuri.org/ItfResidentData/GetRentroll",
        "summary": "Full rent roll per property",
        "headers": {"Content-Type": "text/xml; charset=utf-8"},
        "accept": "text/xml",
        "auth_note": "UserName and Password inside the SOAP body",
    })
    assert response.status_code == 200, response.text
    endpoint_id = response.json()["endpoint_id"]

    raw = _stored_api(root, "yardi_manual").endpoints[endpoint_id]
    assert raw["source"]["kind"] == "manual"
    assert raw["operation"]["method"] == "POST"
    # SOAPAction is a header and the one a SOAP endpoint cannot be called
    # without, so it is folded in rather than left for an operator to remember.
    assert raw["runtime"]["headers"]["SOAPAction"] == (
        "http://tempuri.org/ItfResidentData/GetRentroll"
    )
    # An operator's assertion, and labelled as one. This is the whole point:
    # it must never be readable later as something the provider stated.
    assert raw["declared"]["authentication"]["basis"] == "operator"


def test_adding_the_same_endpoint_twice_is_refused(client: TestClient):
    client.post("/api/apis/manual", json=API)
    payload = {"method": "GET", "path": "/status"}
    assert client.post("/api/apis/yardi_manual/endpoints", json=payload).status_code == 200
    second = client.post("/api/apis/yardi_manual/endpoints", json=payload)
    assert second.status_code == 400
    assert "already exists" in second.json()["error"]


def test_a_path_without_a_leading_slash_is_refused(client: TestClient):
    client.post("/api/apis/manual", json=API)
    response = client.post(
        "/api/apis/yardi_manual/endpoints", json={"method": "GET", "path": "status"}
    )
    assert response.status_code == 400
