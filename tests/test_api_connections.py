"""An ``api`` connection: an API, the scheme its requests carry, and which of
its operations this credential is for.

Proposal 0018 §3.1 and §3.2, stage 3. The third kind of connection, and the
one that absorbed the authentication profile: the scheme fields moved onto the
connection, a request selects a connection the way it selected a profile, and
stage 5 removed the profile.
What is new is the *selection* -- which operations of the API this credential
answers -- and it is enforced where the profile's binding never was: an
endpoint outside the selection is not offered the connection, and a request
that names one anyway is refused by name.

The selection is workspace-level and carries no values; a sync is
project-level and carries them. The owner agreed to that split, and
:func:`test_a_sync_calls_through_a_connection_with_its_own_values`
is what it looks like.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import httpx
import pytest
import respx
import yaml
from fastapi.testclient import TestClient
from pydantic import ValidationError
from sqlalchemy import inspect

from lab.bench import evidence as evidence_mod
from lab.connections import API, Connection
from lab.connections import registry as connections_mod
from lab.connections.scheme import Scheme
from lab.db.engine import engine_for
from lab.db.migrate import upgrade
from lab.db.records import Records
from lab.projects import registry as projects_mod
from lab.projects.model import Sync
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


def _endpoint(endpoint_id: str, path: str, security: list | None = None) -> dict[str, Any]:
    """Requires an API key in a header -- not what the API is configured with."""
    return {
        "id": endpoint_id,
        "operation": {"method": "GET", "path": path, "server": BASE},
        "parameters": [], "responses": [], "declared": {}, "runtime": {},
        "security": security if security is not None else [{
            "alternatives": [{"schemes": [
                {"id": "k", "type": "apiKey", "location": "header",
                 "parameter": "X-API-Key", "support": "supported"}]}],
            "basis": "spec", "pointer": f"#/paths/~1{path.strip('/')}/get/security",
        }],
    }


#: OAuth *or* a header key: satisfied by the alternative that works.
OAUTH_OR_KEY = [{
    "alternatives": [
        {"schemes": [{"id": "o", "type": "oauth2", "scopes": ["read"],
                      "support": "unsupported", "detail": "no token flow"}]},
        {"schemes": [{"id": "k", "type": "apiKey", "location": "header",
                      "parameter": "X-API-Key", "support": "supported"}]},
    ],
    "basis": "spec", "pointer": "#/paths/~1either/get/security",
}]

#: Two keys *and*: one connection cannot satisfy it.
BOTH_KEYS = [{
    "alternatives": [{"schemes": [
        {"id": "a", "type": "apiKey", "location": "header",
         "parameter": "X-Client-Id", "support": "supported"},
        {"id": "b", "type": "apiKey", "location": "header",
         "parameter": "X-Api-Key", "support": "supported"},
    ]}],
    "basis": "spec", "pointer": "#/paths/~1both/get/security",
}]


@pytest.fixture
def corpus(root: Path) -> Path:
    for spec, endpoints in ((API_YAML, ("get__things", "get__others", "get__either", "get__both")),
                            (OTHER_YAML, ("get__elsewhere",))):
        target = root / "corpus" / spec["id"]
        (target / "endpoints").mkdir(parents=True)
        (target / "api.yaml").write_text(yaml.safe_dump(spec), encoding="utf-8")
        for endpoint_id in endpoints:
            path = "/" + endpoint_id.split("__", 1)[1]
            security = {"get__either": OAUTH_OR_KEY, "get__both": BOTH_KEYS}.get(endpoint_id)
            (target / "endpoints" / f"{endpoint_id}.yaml").write_text(
                yaml.safe_dump(_endpoint(endpoint_id, path, security)), encoding="utf-8")
    return root


@pytest.fixture
def upstream():
    with respx.mock(assert_all_called=False) as router:
        router.get(f"{BASE}/things").mock(return_value=httpx.Response(200, json={"ok": 1}))
        yield router


@pytest.fixture
def client(corpus: Path) -> TestClient:
    return TestClient(create_app(corpus))


@pytest.fixture
def project(client: TestClient) -> str:
    client.post("/api/projects", json={"name": "My API Tests"})
    client.post("/api/projects/my-api-tests/apis", json={"api_id": "demo"})
    return "my-api-tests"


def make_api_connection(
    client: TestClient, *, project: str | None = "my-api-tests", **fields: Any
) -> dict[str, Any]:
    """An api connection, imported into the project (0019 §3.5) unless told not to.

    A project calls an API through what it imported, so a connection made
    here is added to the fixture's project by default; ``project=None`` makes
    one the project did not import, which is what the refusals are about.
    """
    payload = {
        "name": "Demo Key", "direction": "api", "type": "api",
        "config": {"api": "demo", "auth": "api_key_header", "parameter": "X-API-Key"},
        "secret_ref": "env:DEMO_KEY", **fields,
    }
    response = client.post("/api/connections", json=payload)
    assert response.status_code == 200, response.text
    made = response.json()
    if project is not None:
        joined = client.post(f"/api/projects/{project}/apis", json={"connection_id": made["id"]})
        assert joined.status_code == 200, joined.text
    return made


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


# ---------------------------------------------------------------------------
# Through the API
# ---------------------------------------------------------------------------


def test_create_list_and_read_an_api_connection(client: TestClient, corpus: Path):
    created = make_api_connection(client, project=None, endpoints=["get__things"])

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
    created = make_api_connection(client, project=None, config={"api": "demo", "auth": "none"},
                                  secret_ref=None)
    assert created["ready_to_test"] is True
    assert created["auth"]["state"] == "ok"


# ---------------------------------------------------------------------------
# Offered for an endpoint: the selection is enforced
# ---------------------------------------------------------------------------


def _offered(client: TestClient, project: str, endpoint_id: str = "get__things") -> list:
    detail = client.get(
        f"/api/apis/demo/endpoints/{endpoint_id}?project={project}").json()
    return detail["credentials"]["offered"]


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


def test_a_sync_calls_through_a_connection_with_its_own_values(
    client: TestClient, project: str, corpus: Path
):
    """§3.2 as built: the connection says which operations, the sync says
    with which values, and neither copies the other."""
    make_api_connection(client, endpoints=["get__things"])
    created = client.post(f"/api/projects/{project}/syncs", json={
        "name": "Things", "api_id": "demo", "endpoint_id": "get__things",
        "request": {"connection": "demo-key", "parameters": {"page": "2"}},
    }).json()

    assert created["connection_id"] == "demo-key"
    assert "auth_profile_id" not in created
    assert created["state"] == "ok"

    stored = projects_mod.load_sync(Records.local(corpus), project, "things")
    assert stored.connection_id == "demo-key"
    assert stored.parameters == {"page": "2"}
    exported = yaml.safe_load(projects_mod.dump_sync(stored).split("\n\n", 1)[1])
    assert exported["connection_id"] == "demo-key"
    for copied in ("parameter", "secret_ref", "endpoints", "scheme"):
        assert copied not in exported


def test_a_sync_survives_its_connection_and_says_so(
    client: TestClient, project: str
):
    make_api_connection(client)
    client.post(f"/api/projects/{project}/syncs", json={
        "name": "Things", "api_id": "demo", "endpoint_id": "get__things",
        "request": {"connection": "demo-key"},
    })
    client.delete("/api/connections/demo-key")

    view = client.get(f"/api/projects/{project}").json()
    sync = next(s for s in view["syncs"] if s["id"] == "things")
    assert sync["connection_id"] == "demo-key"
    assert sync["state"] == "connection_missing"
    assert "demo-key" in sync["detail"]
    # And it is not ready: a call that does not resolve is the first gap named.
    assert "a call that resolves" in sync["missing"]


# ---------------------------------------------------------------------------
# The table
# ---------------------------------------------------------------------------


def test_the_migration_adds_the_selection_and_the_sync_s_connection(root: Path):
    url = f"sqlite:///{(root / 'api.sqlite3').resolve()}"
    upgrade(url, "head")
    engine = engine_for(url=url)
    inspector = inspect(engine)
    connection = {c["name"] for c in inspector.get_columns("connection")}
    saved = {c["name"] for c in inspector.get_columns("sync")}
    engine.dispose()
    assert "endpoints" in connection
    assert {"connection_key", "connection_id"} <= saved


def test_api_is_both_a_direction_and_a_type():
    assert API == "api"
    assert api_connection().direction == API and api_connection().type == API


# ---------------------------------------------------------------------------
# What the profile tests asserted, asserted again against connections
# ---------------------------------------------------------------------------


def test_a_connection_in_the_wrong_place_is_incompatible_with_a_reason(
    client: TestClient, project: str
):
    make_api_connection(client, config={"api": "demo", "auth": "api_key_query",
                                        "parameter": "key"})
    match = _offered(client, project)[0]["match"]
    assert match["verdict"] == "incompatible"
    assert "header" in match["detail"] and "query" in match["detail"]


def test_an_or_requirement_is_satisfied_by_the_alternative_that_works(
    client: TestClient, project: str
):
    make_api_connection(client)
    assert _offered(client, project, "get__either")[0]["match"]["verdict"] == "compatible"


def test_an_and_requirement_is_not_satisfiable_by_one_connection(
    client: TestClient, project: str
):
    make_api_connection(client)
    match = _offered(client, project, "get__both")[0]["match"]
    assert match["verdict"] == "incompatible"


def test_an_unsupported_scheme_is_offered_but_not_selectable(
    client: TestClient, project: str
):
    make_api_connection(client, name="Petstore OAuth",
                        config={"api": "demo", "auth": "oauth2", "scopes": "read"})
    offered = _offered(client, project, "get__either")[0]
    assert offered["executable"] is False
    assert offered["selectable"] is False
    assert "cannot present" in offered["unsupported_detail"]

    response = client.post(
        "/api/apis/demo/endpoints/get__either/preview",
        json={"project": project, "connection": "petstore-oauth"},
    )
    assert response.status_code == 400
    error = response.json()["error"]
    assert "oauth2" in error and "cannot present" in error and "valid" in error


def test_selecting_a_connection_that_does_not_exist_is_refused(
    client: TestClient, project: str
):
    response = client.post(
        "/api/apis/demo/endpoints/get__things/preview",
        json={"project": project, "connection": "nope"},
    )
    assert response.status_code == 400


def test_a_missing_credential_blocks_even_where_the_api_calls_auth_optional(
    client: TestClient, project: str
):
    """Selecting a credential is saying "authenticate this". `required: false`
    on the API does not quietly turn that into an unauthenticated request."""
    make_api_connection(client)  # env:DEMO_KEY is not set in this test
    out = client.post(
        "/api/apis/demo/endpoints/get__things/preview",
        json={"project": project, "connection": "demo-key"},
    ).json()
    assert out["executable"] is False
    assert out["blocked"] == "missing_credentials"


def test_outside_a_project_the_api_configuration_acts_exactly_as_before(
    client: TestClient, project: str
):
    """The library, browsed without a project: no connection, the API's own."""
    out = client.post("/api/apis/demo/endpoints/get__things/preview", json={}).json()
    assert out["executable"] is True  # the API declares auth optional
    assert out["credential_placement"]["rendered"] == "key=[REDACTED]"
    assert out["authentication"]["acting"]["kind"] == "api"


# ---------------------------------------------------------------------------
# A project calls an API through what it imported (0019 §3.5)
# ---------------------------------------------------------------------------


def test_a_keyed_api_added_by_id_is_a_membership_still_needing_a_connection(
    client: TestClient, project: str
):
    """`demo` declares a key. Which header or parameter carries it is on the
    connection, so adding the API by id makes a membership that says so."""
    member = client.get(f"/api/projects/{project}").json()["members"][0]
    assert member["api_id"] == "demo"
    assert member["connection_id"] is None and member["connection"] is None
    assert member["state"] == "no_connection"
    assert "API connection" in member["detail"]


def test_adding_a_connection_resolves_the_membership_of_its_api(
    client: TestClient, project: str
):
    made = make_api_connection(client)
    members = client.get(f"/api/projects/{project}").json()["members"]
    assert [m["connection_id"] for m in members] == ["demo-key"]
    assert members[0]["state"] == "available"
    assert members[0]["connection"]["name"] == made["name"]
    assert members[0]["connection"]["type"] == "api_key_header"
    assert members[0]["connection"]["parameter"] == "X-API-Key"
    # Removing it is by the connection, and the API id names it while it is
    # the only one.
    assert client.delete(f"/api/projects/{project}/apis/demo-key").json()["members"] == []


def test_a_call_inside_a_project_goes_through_its_one_connection(
    client: TestClient, project: str
):
    """Not a choice when there is nothing to choose: one connection of the
    project's is for this operation, and the call goes through it."""
    make_api_connection(client)
    detail = client.get(f"/api/apis/demo/endpoints/get__things?project={project}").json()
    assert detail["credentials"]["default"] == "demo-key"
    assert detail["credentials"]["detail"] is None

    out = client.post(
        "/api/apis/demo/endpoints/get__things/preview", json={"project": project},
    ).json()
    assert out["authentication"]["acting"] == {
        **out["authentication"]["acting"], "kind": "connection", "id": "demo-key"}
    assert out["credential_placement"]["rendered"] == "X-API-Key: [REDACTED]"


def test_a_call_inside_a_project_with_no_connection_is_refused_not_sent_bare(
    client: TestClient, project: str, upstream
):
    detail = client.get(f"/api/apis/demo/endpoints/get__things?project={project}").json()
    assert detail["credentials"]["default"] is None
    assert "no connection yet" in detail["credentials"]["detail"]

    response = client.post(
        "/api/apis/demo/endpoints/get__things/execute",
        json={"project": project, "experiments": ["basic"]},
    )
    assert response.status_code == 400
    assert "no connection yet" in response.json()["error"]
    assert not upstream.calls


def test_two_connections_for_one_operation_are_a_choice_and_not_a_guess(
    client: TestClient, project: str, upstream
):
    make_api_connection(client)
    make_api_connection(client, name="Demo Key Two")
    detail = client.get(f"/api/apis/demo/endpoints/get__things?project={project}").json()
    assert [o["id"] for o in detail["credentials"]["offered"]] == ["demo-key", "demo-key-two"]
    assert detail["credentials"]["default"] is None
    assert "choose one" in detail["credentials"]["detail"]

    response = client.post(
        "/api/apis/demo/endpoints/get__things/execute",
        json={"project": project, "experiments": ["basic"]},
    )
    assert response.status_code == 400
    assert "choose one" in response.json()["error"]
    assert not upstream.calls


def test_a_connection_the_project_did_not_import_is_refused_by_name(
    client: TestClient, project: str
):
    make_api_connection(client, project=None)
    response = client.post(
        "/api/apis/demo/endpoints/get__things/preview",
        json={"project": project, "connection": "demo-key"},
    )
    assert response.status_code == 400
    assert "demo-key" in response.json()["error"]
    assert "not one of project" in response.json()["error"]
    assert client.get(f"/api/apis/demo/endpoints/get__things?project={project}").json()[
        "credentials"]["offered"] == []


def test_a_sync_without_a_connection_adopts_the_one_added_to_the_project(
    client: TestClient, project: str, corpus: Path
):
    """The rule the stage-2 migration applied, applied when the connection
    arrives: a sync saved before the project had one is exactly what adding
    it fixes. Only where the connection is for the sync's operation."""
    records = Records.local(corpus)
    for key, endpoint in (("things", "get__things"), ("others", "get__others")):
        projects_mod.create_sync(records, project, Sync(
            id="pending", name=key.title(), api_id="demo", endpoint_id=endpoint))
    view = client.get(f"/api/projects/{project}").json()
    assert {s["id"]: s["state"] for s in view["syncs"]} == {
        "things": "connection_missing", "others": "connection_missing"}

    make_api_connection(client, endpoints=["get__things"])

    view = client.get(f"/api/projects/{project}").json()
    by_id = {s["id"]: s for s in view["syncs"]}
    assert by_id["things"]["connection_id"] == "demo-key"
    assert by_id["things"]["state"] == "ok"
    assert by_id["others"]["connection_id"] is None
    assert by_id["others"]["state"] == "connection_missing"


def test_a_new_sync_calls_through_the_project_s_connection_without_being_told(
    client: TestClient, project: str
):
    make_api_connection(client)
    created = client.post(f"/api/projects/{project}/syncs", json={
        "name": "Things", "api_id": "demo", "endpoint_id": "get__things"}).json()
    assert created["connection_id"] == "demo-key"
    assert created["connection_name"] == "Demo Key"
    assert created["state"] == "ok"

    # And with none: refused, with the way to fix it. The connection goes from
    # the workspace too, or adding the API by id would find it again.
    client.delete(f"/api/projects/{project}/apis/demo-key")
    client.delete("/api/connections/demo-key")
    client.post(f"/api/projects/{project}/apis", json={"api_id": "demo"})
    response = client.post(f"/api/projects/{project}/syncs", json={
        "name": "Others", "api_id": "demo", "endpoint_id": "get__others"})
    assert response.status_code == 400
    assert "no connection yet" in response.json()["error"]


@pytest.mark.parametrize(
    ("kind", "config", "rendered"),
    [
        ("header", {"auth": "api_key_header", "parameter": "X-API-Key"}, "X-API-Key: [REDACTED]"),
        ("query", {"auth": "api_key_query", "parameter": "key"}, "key=[REDACTED]"),
        ("header", {"auth": "bearer"}, "Authorization: Bearer [REDACTED]"),
    ],
)
def test_the_preview_shows_where_the_credential_goes(
    client: TestClient, project: str, kind: str, config: dict, rendered: str
):
    make_api_connection(client, config={"api": "demo", **config})
    out = client.post(
        "/api/apis/demo/endpoints/get__things/preview",
        json={"project": project, "connection": "demo-key"},
    ).json()
    assert out["credential_placement"]["kind"] == kind
    assert out["credential_placement"]["rendered"] == rendered


def test_the_connection_s_credential_reaches_the_transport_and_never_the_evidence(
    client: TestClient, corpus: Path, project: str, upstream, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.setenv("DEMO_KEY", "a-real-looking-secret-value")
    make_api_connection(client)
    run = client.post(
        "/api/apis/demo/endpoints/get__things/execute",
        json={"project": project, "connection": "demo-key", "experiments": ["basic"]},
    ).json()

    assert run["interactions"][0]["response"]["status"] == 200
    assert run["interactions"][0]["request"]["auth_present"] is True

    run_dir = evidence_mod.run_dirs(corpus, "demo")[0]
    written = "".join(p.read_text("utf-8") for p in run_dir.iterdir() if p.is_file())
    assert "a-real-looking-secret-value" not in written
    manifest = evidence_mod.read_manifest(run_dir)
    assert manifest["bench"]["credential"] == "demo-key"
    assert "a-real-looking-secret-value" not in json.dumps(manifest)


def test_a_run_without_a_credential_records_none(
    client: TestClient, corpus: Path, upstream
):
    client.post("/api/apis/demo/endpoints/get__things/execute",
                json={"experiments": ["basic"]})
    manifest = evidence_mod.read_manifest(evidence_mod.run_dirs(corpus, "demo")[0])
    assert manifest["bench"]["credential"] is None


def test_no_authentication_model_survives_beside_the_connection():
    """Removed, not renamed (Proposal 0018 §5)."""
    import importlib.util

    assert importlib.util.find_spec("lab.profiles") is None
    assert "auth_profile_id" not in Sync.model_fields
    assert "auth_profile_id" not in Connection.model_fields
