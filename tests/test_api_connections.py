"""An ``api`` connection: an API, the scheme its requests carry, and which of
its operations this credential is for.

Proposal 0018 §3.1 and §3.2, stage 3. The third kind of connection, and the
one that absorbs the authentication profile: the scheme fields moved onto the
connection, and a request selects a connection the way it selected a profile.
What is new is the *selection* -- which operations of the API this credential
answers -- and it is enforced where the profile's binding never was: an
endpoint outside the selection is not offered the connection, and a request
that names one anyway is refused by name.

The selection is workspace-level and carries no values; a saved request is
project-level and carries them. The owner agreed to that split, and
:func:`test_a_saved_request_calls_through_a_connection_with_its_own_values`
is what it looks like.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
import yaml
from fastapi.testclient import TestClient
from pydantic import ValidationError
from sqlalchemy import inspect

from lab.connections import API, Connection
from lab.connections import registry as connections_mod
from lab.connections.scheme import SCHEME_TYPES, Scheme
from lab.db.engine import engine_for
from lab.db.migrate import upgrade
from lab.db.records import Records
from lab.profiles import AuthProfile
from lab.projects import registry as projects_mod
from lab.projects.model import SavedRequest
from lab.workbench.app import create_app

BASE = "https://api.demo.invalid"

API_YAML = {
    "id": "demo", "provider": "Demo", "name": "Demo API", "tier": "B",
    "base_url": BASE, "allowed_hosts": ["api.demo.invalid"],
    "auth": {"mode": "api_key_query", "query_param": "key",
             "env_var": "DEMO_KEY", "required": False},
    "budget": {"max_requests": 30, "min_interval_seconds": 0.0},
}

OTHER_YAML = {**API_YAML, "id": "other", "name": "Other API"}


def _endpoint(endpoint_id: str, path: str) -> dict[str, Any]:
    """Requires an API key in a header -- not what the API is configured with."""
    return {
        "id": endpoint_id,
        "operation": {"method": "GET", "path": path, "server": BASE},
        "parameters": [], "responses": [], "declared": {}, "runtime": {},
        "security": [{
            "alternatives": [{"schemes": [
                {"id": "k", "type": "apiKey", "location": "header",
                 "parameter": "X-API-Key", "support": "supported"}]}],
            "basis": "spec", "pointer": f"#/paths/~1{path.strip('/')}/get/security",
        }],
    }


@pytest.fixture
def corpus(root: Path) -> Path:
    for spec, endpoints in ((API_YAML, ("get__things", "get__others")),
                            (OTHER_YAML, ("get__elsewhere",))):
        target = root / "corpus" / spec["id"]
        (target / "endpoints").mkdir(parents=True)
        (target / "api.yaml").write_text(yaml.safe_dump(spec), encoding="utf-8")
        for endpoint_id in endpoints:
            path = "/" + endpoint_id.split("__", 1)[1]
            (target / "endpoints" / f"{endpoint_id}.yaml").write_text(
                yaml.safe_dump(_endpoint(endpoint_id, path)), encoding="utf-8")
    return root


@pytest.fixture
def client(corpus: Path) -> TestClient:
    return TestClient(create_app(corpus))


@pytest.fixture
def project(client: TestClient) -> str:
    client.post("/api/projects", json={"name": "My API Tests"})
    client.post("/api/projects/my-api-tests/apis", json={"api_id": "demo"})
    return "my-api-tests"


def make_api_connection(client: TestClient, **fields: Any) -> dict[str, Any]:
    payload = {
        "name": "Demo Key", "direction": "api", "type": "api",
        "config": {"api": "demo", "auth": "api_key_header", "parameter": "X-API-Key"},
        "secret_ref": "env:DEMO_KEY", **fields,
    }
    response = client.post("/api/connections", json=payload)
    assert response.status_code == 200, response.text
    return response.json()


def api_connection(**overrides: Any) -> Connection:
    fields: dict[str, Any] = {
        "id": "demo-key", "name": "Demo Key", "direction": "api", "type": "api",
        "config": {"api": "demo", "auth": "api_key_header", "parameter": "X-API-Key"},
        "secret_ref": "env:DEMO_KEY",
    }
    return Connection(**{**fields, **overrides})


# ---------------------------------------------------------------------------
# The model
# ---------------------------------------------------------------------------


def test_an_api_connection_is_the_api_kind_and_carries_a_scheme():
    connection = api_connection(endpoints=["get__things", " get__things ", ""])
    assert connection.is_api and connection.calls
    assert connection.api_id == "demo"
    assert connection.scheme == Scheme(type="api_key_header", parameter="X-API-Key")
    assert connection.scheme.sends() == "X-API-Key header"
    assert connection.endpoints == ("get__things",)
    assert connection.covers("get__things") and not connection.covers("get__others")
    assert connection.needs_secret and connection.ready_to_test
    assert connection.missing_config == ()


def test_an_empty_selection_is_every_operation():
    assert api_connection().covers("anything-at-all")


def test_the_two_names_cannot_disagree():
    with pytest.raises(ValidationError, match="api"):
        api_connection(type="snowflake", config={"account": "a", "user": "u"})
    with pytest.raises(ValidationError, match="api"):
        Connection(id="x", name="x", direction="source", type="api",
                   config={"api": "demo", "auth": "none"})


def test_only_an_api_connection_selects_endpoints():
    with pytest.raises(ValidationError, match="selects endpoints"):
        Connection(id="x", name="x", config={"account": "a", "user": "u"},
                   endpoints=["get__things"])


def test_an_unknown_scheme_is_refused_by_name():
    with pytest.raises(ValidationError, match="unknown authentication scheme 'magic'"):
        api_connection(config={"api": "demo", "auth": "magic"})
    with pytest.raises(ValidationError, match="unknown api config key"):
        api_connection(config={"api": "demo", "auth": "none", "token": "x"})


def test_a_scheme_of_none_needs_no_secret():
    connection = api_connection(config={"api": "demo", "auth": "none"}, secret_ref=None)
    assert not connection.needs_secret and connection.ready_to_test


def test_the_connection_says_what_it_still_needs():
    connection = api_connection(config={"scheme": "Token"})
    assert connection.missing_config == ("api", "auth")
    assert not connection.ready_to_test


@pytest.mark.parametrize("kind", sorted(SCHEME_TYPES))
def test_the_scheme_is_the_profile_s_shape_moved(kind: str):
    """One vocabulary while both exist: the profile delegates, so they cannot drift."""
    profile = AuthProfile(id="x", name="x", type=kind, parameter="X-K", scheme="Token",
                          scopes=("read",), secret_ref="env:K")
    scheme = Scheme(type=kind, parameter="X-K", scheme="Token", scopes=("read",))
    assert profile.to_candidate() == scheme.to_candidate()
    assert profile.to_auth_config() == scheme.to_auth_config("env:K")
    assert profile.executable is scheme.executable


# ---------------------------------------------------------------------------
# Through the API
# ---------------------------------------------------------------------------


def test_create_list_and_read_an_api_connection(client: TestClient, corpus: Path):
    created = make_api_connection(client, endpoints=["get__things"])

    assert created["direction"] == "api" and created["type"] == "api"
    assert created["api"] == "demo"
    assert created["endpoints"] == ["get__things"]
    assert created["sends"] == "X-API-Key header"
    assert created["executable"] is True
    assert created["ready_to_test"] is True

    listed = client.get("/api/connections?direction=api").json()
    assert [c["id"] for c in listed["connections"]] == ["demo-key"]
    assert "api" in listed["directions"]
    assert client.get("/api/connections?direction=source").json()["connections"] == []

    stored = connections_mod.load_connection(Records.local(corpus), "demo-key")
    assert stored.endpoints == ("get__things",)
    exported = connections_mod.dump_connection(stored)
    assert "get__things" in exported and "env:DEMO_KEY" in exported


def test_a_scheme_of_none_is_ready_without_a_reference(client: TestClient):
    created = make_api_connection(client, config={"api": "demo", "auth": "none"},
                                  secret_ref=None)
    assert created["ready_to_test"] is True
    assert created["auth"]["state"] == "ok"


# ---------------------------------------------------------------------------
# Offered for an endpoint: the selection is enforced
# ---------------------------------------------------------------------------


def _offered(client: TestClient, project: str, endpoint_id: str = "get__things") -> list:
    detail = client.get(
        f"/api/apis/demo/endpoints/{endpoint_id}?project={project}").json()
    return detail["auth_profiles"]["profiles"]


def test_a_connection_covering_the_endpoint_is_offered_and_matched(
    client: TestClient, project: str
):
    make_api_connection(client, endpoints=["get__things"])
    offered = _offered(client, project)

    assert [o["kind"] for o in offered] == ["connection"]
    assert offered[0]["id"] == "demo-key"
    assert offered[0]["match"]["verdict"] == "compatible"
    assert offered[0]["selectable"] is True
    assert offered[0]["endpoints"] == ["get__things"]
    assert offered[0]["credential"]["status"] in ("absent", "present")


def test_an_endpoint_outside_the_selection_is_not_offered_it(
    client: TestClient, project: str
):
    """The enforcement the profile's binding never had."""
    make_api_connection(client, endpoints=["get__things"])
    assert _offered(client, project, "get__others") == []


def test_a_connection_with_no_selection_answers_every_operation(
    client: TestClient, project: str
):
    make_api_connection(client)
    assert [o["id"] for o in _offered(client, project, "get__others")] == ["demo-key"]


def test_a_connection_for_another_api_is_not_offered(client: TestClient, project: str):
    make_api_connection(client, config={"api": "other", "auth": "api_key_header",
                                        "parameter": "X-API-Key"})
    assert _offered(client, project) == []


def test_profiles_and_connections_are_offered_side_by_side_until_stage_5(
    client: TestClient, project: str
):
    client.post("/api/profiles", json={"name": "Header Key", "type": "api_key_header",
                                       "parameter": "X-API-Key", "secret_ref": "env:DEMO_KEY"})
    make_api_connection(client)
    kinds = sorted(o["kind"] for o in _offered(client, project))
    assert kinds == ["connection", "profile"]


# ---------------------------------------------------------------------------
# A request calls through it
# ---------------------------------------------------------------------------


def test_the_preview_attaches_the_connection_s_credential(
    client: TestClient, project: str, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.setenv("DEMO_KEY", "a-real-looking-secret-value")
    make_api_connection(client)

    out = client.post(
        "/api/apis/demo/endpoints/get__things/preview",
        json={"project": project, "connection": "demo-key"},
    ).json()

    assert out["credential_placement"]["rendered"] == "X-API-Key: [REDACTED]"
    assert out["authentication"]["acting"]["kind"] == "connection"
    assert out["authentication"]["acting"]["id"] == "demo-key"
    assert "a-real-looking-secret-value" not in json.dumps(out)


def test_a_request_outside_the_selection_is_refused_by_name(
    client: TestClient, project: str
):
    make_api_connection(client, endpoints=["get__things"])
    response = client.post(
        "/api/apis/demo/endpoints/get__others/preview",
        json={"project": project, "connection": "demo-key"},
    )
    assert response.status_code == 400
    assert "get__others" in response.json()["error"]
    assert "demo-key" in response.json()["error"]


def test_a_connection_for_another_api_is_refused_on_a_request(
    client: TestClient, project: str
):
    make_api_connection(client, config={"api": "other", "auth": "none"}, secret_ref=None)
    response = client.post(
        "/api/apis/demo/endpoints/get__things/preview",
        json={"project": project, "connection": "demo-key"},
    )
    assert response.status_code == 400
    assert "other" in response.json()["error"]


def test_a_warehouse_connection_cannot_authenticate_a_request(
    client: TestClient, project: str
):
    client.post("/api/connections", json={
        "name": "Warehouse", "type": "snowflake",
        "config": {"account": "a", "user": "u"}, "secret_ref": "env:PW"})
    response = client.post(
        "/api/apis/demo/endpoints/get__things/preview",
        json={"project": project, "connection": "warehouse"},
    )
    assert response.status_code == 400
    assert "warehouse" in response.json()["error"]


def test_two_credentials_on_one_request_are_refused(client: TestClient, project: str):
    """Both are real answers; Forge API does not rank them."""
    client.post("/api/profiles", json={"name": "Header Key", "type": "api_key_header",
                                       "parameter": "X-API-Key", "secret_ref": "env:DEMO_KEY"})
    make_api_connection(client)
    response = client.post(
        "/api/apis/demo/endpoints/get__things/preview",
        json={"project": project, "connection": "demo-key", "auth_profile": "header-key"},
    )
    assert response.status_code == 400
    assert "one" in response.json()["error"]


def test_a_saved_request_calls_through_a_connection_with_its_own_values(
    client: TestClient, project: str, corpus: Path
):
    """§3.2 as built: the connection says which operations, the request says
    with which values, and neither copies the other."""
    make_api_connection(client, endpoints=["get__things"])
    created = client.post(f"/api/projects/{project}/requests", json={
        "name": "Things", "api_id": "demo", "endpoint_id": "get__things",
        "request": {"connection": "demo-key", "parameters": {"page": "2"}},
    }).json()

    assert created["connection_id"] == "demo-key"
    assert created["auth_profile_id"] is None
    assert created["state"] == "ok"

    stored = projects_mod.load_request(Records.local(corpus), project, "things")
    assert stored.connection_id == "demo-key"
    assert stored.parameters == {"page": "2"}
    exported = yaml.safe_load(projects_mod.dump_request(stored).split("\n\n", 1)[1])
    assert exported["connection_id"] == "demo-key"
    for copied in ("parameter", "secret_ref", "endpoints", "scheme"):
        assert copied not in exported


def test_a_saved_request_survives_its_connection_and_says_so(
    client: TestClient, project: str
):
    make_api_connection(client)
    client.post(f"/api/projects/{project}/requests", json={
        "name": "Things", "api_id": "demo", "endpoint_id": "get__things",
        "request": {"connection": "demo-key"},
    })
    client.delete("/api/connections/demo-key")

    view = client.get(f"/api/projects/{project}").json()
    request = next(r for r in view["saved_requests"] if r["id"] == "things")
    assert request["connection_id"] == "demo-key"
    assert request["state"] == "connection_missing"
    assert "demo-key" in request["detail"]


def test_a_saved_request_names_one_credential():
    with pytest.raises(ValidationError, match="one credential"):
        SavedRequest(id="x", name="x", api_id="demo", endpoint_id="get__things",
                     auth_profile_id="p", connection_id="c")


# ---------------------------------------------------------------------------
# The table
# ---------------------------------------------------------------------------


def test_the_migration_adds_the_selection_and_the_request_s_connection(root: Path):
    url = f"sqlite:///{(root / 'api.sqlite3').resolve()}"
    upgrade(url, "head")
    engine = engine_for(url=url)
    inspector = inspect(engine)
    connection = {c["name"] for c in inspector.get_columns("connection")}
    saved = {c["name"] for c in inspector.get_columns("saved_request")}
    engine.dispose()
    assert "endpoints" in connection
    assert {"connection_key", "connection_id"} <= saved


def test_api_is_both_a_direction_and_a_type():
    assert API == "api"
    assert api_connection().direction == API and api_connection().type == API
