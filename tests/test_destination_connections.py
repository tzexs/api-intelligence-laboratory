"""Project-scoped connections: source, destination, and the plan that joins them.

The shape under test is the product decision this slice implements:

    Project
      ├── Source Connections       (API references + saved requests)
      ├── Destination Connections  (workspace destinations, referenced)
      └── Ingestion Plans          (source reference + destination reference)

Three properties are asserted throughout, because each is a thing that would be
easy to lose and expensive to notice later:

**Nothing is copied.** A project stores ids. Neither an API's configuration nor a
warehouse's account, and certainly not a credential, appears in a project file,
a plan file, or an API response.

**A credential has nowhere to live.** The destination model forbids a
secret-shaped field, the payload model has none, and the Snowflake test resolves
a password once and registers it with the redactor before the driver exists.
:func:`test_a_snowflake_password_never_reaches_an_api_response` is the one that
matters most.

**Side is preserved.** One ``AuthProfile`` model, as Phase 3.0 established, plus
a ``category`` that records which side it is for. A source key selected as a
warehouse credential is refused rather than silently accepted.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
import yaml
from fastapi.testclient import TestClient

from lab.destinations import Destination
from lab.destinations import registry as destinations_mod
from lab.destinations.snowflake import BLOCKED, FAILED, OK, PROBE, UNSUPPORTED

# Aliased: pytest collects any module-level name beginning with `test_`, and the
# function under test is called `test_connection` because that is what the
# product calls the action.
from lab.destinations.snowflake import test_connection as run_connection_test
from lab.profiles import AuthProfile
from lab.profiles import registry as profiles_mod
from lab.projects import registry as projects_mod
from lab.workbench.app import create_app

BASE = "https://api.demo.invalid"

API_YAML = {
    "id": "demo", "provider": "D", "name": "Demo", "tier": "B",
    "base_url": BASE, "allowed_hosts": ["api.demo.invalid"],
    "auth": {"mode": "none", "required": False},
    "budget": {"max_requests": 5, "min_interval_seconds": 0.0},
}

ENDPOINT = {
    "id": "get__things",
    "operation": {"method": "GET", "path": "/things", "server": BASE},
    "parameters": [], "responses": [], "declared": {}, "runtime": {}, "security": [],
}

SNOWFLAKE_CONFIG = {"account": "ab12345.eu-west-1", "user": "LOADER",
                    "warehouse": "COMPUTE_WH", "database": "RAW", "schema": "PUBLIC"}


@pytest.fixture
def corpus(root: Path) -> Path:
    target = root / "corpus" / "demo"
    (target / "endpoints").mkdir(parents=True)
    (target / "api.yaml").write_text(yaml.safe_dump(API_YAML), encoding="utf-8")
    (target / "endpoints" / "get__things.yaml").write_text(
        yaml.safe_dump(ENDPOINT), encoding="utf-8")
    return root


@pytest.fixture
def client(corpus: Path) -> TestClient:
    return TestClient(create_app(corpus))


def make_project(client: TestClient, name: str = "Alpha") -> str:
    created = client.post("/api/projects", json={"name": name}).json()
    client.post(f"/api/projects/{created['id']}/apis", json={"api_id": "demo"})
    return created["id"]


def make_saved_request(client: TestClient, project_id: str, name: str = "Things") -> str:
    return client.post(f"/api/projects/{project_id}/requests", json={
        "name": name, "api_id": "demo", "endpoint_id": "get__things", "request": {},
    }).json()["id"]


def make_destination_profile(client: TestClient, **fields: Any) -> dict[str, Any]:
    payload = {"name": "Warehouse Login", "type": "basic", "category": "destination",
               "secret_ref": "env:SNOWFLAKE_PASSWORD", **fields}
    return client.post("/api/profiles", json=payload).json()


def make_destination(client: TestClient, project_id: str, **fields: Any) -> dict[str, Any]:
    payload = {"name": "Analytics Warehouse", "type": "snowflake",
               "config": dict(SNOWFLAKE_CONFIG), **fields}
    created = client.post("/api/destinations", json=payload).json()
    client.post(f"/api/projects/{project_id}/destinations",
                json={"destination_id": created["id"]})
    return created


# ---------------------------------------------------------------------------
# Acceptance 1-3: several projects, each with a source connection
# ---------------------------------------------------------------------------


def test_several_projects_each_hold_their_own_connections(client: TestClient, corpus: Path):
    """Acceptance 1. Two projects, two sets of references, one workspace."""
    alpha, beta = make_project(client, "Alpha"), make_project(client, "Beta")
    assert alpha != beta

    profile = make_destination_profile(client)
    warehouse = make_destination(client, alpha)

    alpha_view = client.get(f"/api/projects/{alpha}").json()
    beta_view = client.get(f"/api/projects/{beta}").json()

    assert [m["api_id"] for m in alpha_view["members"]] == ["demo"]
    assert [d["destination_id"] for d in alpha_view["destinations"]] == [warehouse["id"]]
    assert beta_view["destinations"] == []

    # One definition on disk, referenced from one project so far.
    assert len(list((corpus / "destinations").glob("*.yaml"))) == 1
    assert len(list((corpus / "profiles").glob("*.yaml"))) == 1
    assert profile["category"] == "destination"


def test_one_destination_serves_several_projects_without_being_copied(
    client: TestClient, corpus: Path
):
    """The Phase 3.0 property, now on the destination side."""
    alpha, beta = make_project(client, "Alpha"), make_project(client, "Beta")
    warehouse = make_destination(client, alpha)
    client.post(f"/api/projects/{beta}/destinations",
                json={"destination_id": warehouse["id"]})

    assert len(list((corpus / "destinations").glob("*.yaml"))) == 1
    for project_id in (alpha, beta):
        view = client.get(f"/api/projects/{project_id}").json()
        assert [d["destination_id"] for d in view["destinations"]] == [warehouse["id"]]

    # One edit, seen from both, because there is only one of it.
    client.put(f"/api/destinations/{warehouse['id']}", json={
        "name": "Analytics Warehouse", "type": "snowflake",
        "config": {**SNOWFLAKE_CONFIG, "warehouse": "BIGGER_WH"}})
    for project_id in (alpha, beta):
        view = client.get(f"/api/projects/{project_id}").json()
        assert view["destinations"][0]["config"]["warehouse"] == "BIGGER_WH"


def test_a_source_connection_references_a_source_profile(client: TestClient, corpus: Path):
    """Acceptance 3. The saved request holds the reference and nothing else."""
    project_id = make_project(client)
    client.post("/api/profiles", json={
        "name": "Demo Key", "type": "api_key_header", "category": "source",
        "parameter": "X-API-Key", "secret_ref": "env:DEMO"})
    client.post(f"/api/projects/{project_id}/requests", json={
        "name": "Things", "api_id": "demo", "endpoint_id": "get__things",
        "request": {"auth_profile": "demo-key"}})

    raw = yaml.safe_load(
        (corpus / "projects" / project_id / "requests" / "things.yaml").read_text("utf-8"))
    assert raw["auth_profile_id"] == "demo-key"
    for leaked in ("secret_ref", "type", "parameter", "category", "secret", "token"):
        assert leaked not in raw


# ---------------------------------------------------------------------------
# Acceptance 4-7: destination connection, Snowflake, persistence
# ---------------------------------------------------------------------------


def test_a_snowflake_destination_persists_its_configuration(
    client: TestClient, corpus: Path
):
    """Acceptance 6 and 7. Metadata on disk, credential nowhere near it."""
    project_id = make_project(client)
    profile = make_destination_profile(client)
    created = make_destination(client, project_id, auth_profile_id=profile["id"])

    assert created["type"] == "snowflake"
    assert created["config"]["account"] == "ab12345.eu-west-1"
    assert created["missing_config"] == []

    raw = yaml.safe_load((corpus / "destinations" / f"{created['id']}.yaml").read_text("utf-8"))
    assert raw["config"] == SNOWFLAKE_CONFIG
    assert raw["auth_profile_id"] == profile["id"]
    for leaked in ("password", "secret", "secret_ref", "token", "private_key"):
        assert leaked not in raw
        assert leaked not in raw["config"]


def test_a_destination_references_a_destination_profile(client: TestClient):
    """Acceptance 5, and the side check that makes the category mean something."""
    project_id = make_project(client)
    profile = make_destination_profile(client)
    created = make_destination(client, project_id, auth_profile_id=profile["id"])

    assert created["auth_profile_id"] == profile["id"]
    assert created["auth"]["state"] == "ok"
    assert created["ready_to_test"] is True


def test_a_source_profile_cannot_authenticate_a_destination(client: TestClient):
    """The distinction §5 asks for, enforced where the profile is referenced.

    One model, as Phase 3.0 requires. The side is not lost: a source-only profile
    selected here is reported as the wrong side rather than accepted, and the
    destination is not ready to test.
    """
    project_id = make_project(client)
    client.post("/api/profiles", json={
        "name": "Source Only", "type": "bearer", "category": "source",
        "secret_ref": "env:SRC"})
    created = make_destination(client, project_id, auth_profile_id="source-only")

    assert created["auth"]["state"] == "wrong_side"
    assert "cannot authenticate a destination" in created["auth"]["detail"]
    assert created["ready_to_test"] is False

    # And the test refuses to send anything.
    result = client.post(f"/api/destinations/{created['id']}/test").json()
    assert result["status"] == BLOCKED
    assert result["reached"] is False


def test_an_existing_profile_without_a_category_still_works_everywhere(root: Path):
    """Backward compatibility, asserted rather than assumed.

    Every profile written before this field existed loads as ``both`` and is
    usable on either side. A default of ``source`` would have silently
    categorised files nobody categorised.
    """
    (root / "profiles").mkdir(parents=True)
    (root / "profiles" / "legacy.yaml").write_text(
        yaml.safe_dump({"id": "legacy", "name": "Legacy", "type": "bearer",
                        "secret_ref": "env:LEGACY"}), encoding="utf-8")

    profile = profiles_mod.load_profile(root, "legacy")
    assert profile.category == "both"
    assert profile.usable_for("source") and profile.usable_for("destination")


# ---------------------------------------------------------------------------
# Acceptance 8: connection testing
# ---------------------------------------------------------------------------


def snowflake_destination(**overrides: Any) -> Destination:
    return Destination(id="wh", name="Warehouse", type="snowflake",
                       config=dict(SNOWFLAKE_CONFIG),
                       auth_profile_id="warehouse-login", **overrides)


def destination_profile(**overrides: Any) -> AuthProfile:
    fields = {"id": "warehouse-login", "name": "Warehouse Login", "type": "basic",
              "category": "destination", "secret_ref": "env:SNOWFLAKE_PASSWORD"}
    return AuthProfile(**{**fields, **overrides})


class FakeCursor:
    def __init__(self, fail: bool = False) -> None:
        self.fail, self.executed, self.closed = fail, [], False

    def execute(self, sql: str) -> None:
        self.executed.append(sql)
        if self.fail:
            raise RuntimeError("Object does not exist")

    def fetchone(self):
        return (1,)

    def close(self) -> None:
        self.closed = True


class FakeConnection:
    def __init__(self, fail: bool = False) -> None:
        self.cursors, self.closed, self.fail = [], False, fail

    def cursor(self) -> FakeCursor:
        made = FakeCursor(self.fail)
        self.cursors.append(made)
        return made

    def close(self) -> None:
        self.closed = True


def test_a_successful_connection_test_runs_exactly_one_probe():
    """Acceptance 8. Open, ``SELECT 1``, close. Nothing else."""
    seen: dict[str, Any] = {}
    connection = FakeConnection()

    def connect(**parameters: Any) -> FakeConnection:
        seen.update(parameters)
        return connection

    result = run_connection_test(
        snowflake_destination(), destination_profile(),
        resolve_secret=lambda ref: "s3cret-value-long-enough",
        connect=connect,
    )

    assert result.status == OK and result.reached is True
    assert connection.cursors[0].executed == [PROBE]
    assert connection.cursors[0].closed and connection.closed

    # The driver was given the configuration plus the resolved password, and the
    # configuration is exactly what the destination held.
    assert {k: seen[k] for k in SNOWFLAKE_CONFIG} == SNOWFLAKE_CONFIG
    assert seen["password"] == "s3cret-value-long-enough"


def test_a_snowflake_password_never_reaches_an_api_response():
    """The property this whole slice has to get right.

    A driver that quotes the password in its exception message is a realistic
    failure, and it is exactly how a credential escapes into a log or a browser.
    The value is registered with the redactor before the driver is called, so the
    reported detail names the failure without carrying the secret.
    """
    password = "hunter2-but-long-enough-to-redact"

    def connect(**_: Any):
        raise RuntimeError(f"250001: could not connect: password {password} rejected")

    result = run_connection_test(
        snowflake_destination(), destination_profile(),
        resolve_secret=lambda ref: password, connect=connect,
    )

    assert result.status == FAILED and result.reached is False
    assert password not in result.detail
    assert "[REDACTED]" in result.detail

    payload = result.to_json()
    assert password not in repr(payload)
    for key in ("password", "secret", "credential"):
        assert key not in payload
    # What it does carry is configuration, which is safe and is what an operator
    # needs to see to know which warehouse refused them.
    assert payload["context"]["account"] == "ab12345.eu-west-1"


def test_a_probe_failure_is_distinguished_from_a_connect_failure():
    """Connected-but-broken is not the same finding as could-not-connect."""
    result = run_connection_test(
        snowflake_destination(), destination_profile(),
        resolve_secret=lambda ref: "s3cret-value-long-enough",
        connect=lambda **_: FakeConnection(fail=True),
    )
    assert result.status == FAILED
    assert result.detail.startswith(f"connected, but {PROBE} failed")


def test_a_missing_driver_is_unsupported_not_failed():
    """A statement about this build, not about the warehouse."""
    def connect(**_: Any):
        raise ImportError("No module named 'snowflake'")

    result = run_connection_test(
        snowflake_destination(), destination_profile(),
        resolve_secret=lambda ref: "s3cret-value-long-enough", connect=connect,
    )
    assert result.status == UNSUPPORTED and result.reached is False
    assert ".[snowflake]" in result.detail


@pytest.mark.parametrize(
    ("destination", "profile", "secret", "expected"),
    [
        (snowflake_destination(), None, "x" * 12, "no authentication profile"),
        (snowflake_destination(), destination_profile(secret_ref=None), "x" * 12,
         "names no secret_ref"),
        (snowflake_destination(), destination_profile(), None, "no value is available"),
        (Destination(id="wh", name="W", type="snowflake", config={"user": "U"},
                     auth_profile_id="warehouse-login"),
         destination_profile(), "x" * 12, "not configured yet: account"),
    ],
)
def test_every_reason_to_decline_blocks_without_sending_anything(
    destination: Destination, profile: AuthProfile | None, secret: str | None, expected: str
):
    """``blocked`` is a statement about us. Nothing left the machine in any of these."""
    calls: list[Any] = []

    def connect(**parameters: Any):
        calls.append(parameters)
        raise AssertionError("should not have been reached")

    result = run_connection_test(
        destination, profile, resolve_secret=lambda ref: secret, connect=connect)

    assert result.status == BLOCKED and result.reached is False
    assert expected in result.detail
    assert calls == []


def test_creating_or_editing_a_destination_contacts_nothing(client: TestClient):
    """§10: no outbound request happens as a side effect of configuration.

    Asserted by construction -- the only path that can connect is the explicit
    test route, and the service refuses to run it for a non-Snowflake type.
    """
    project_id = make_project(client)
    created = client.post("/api/destinations", json={
        "name": "Sink", "type": "http", "config": {}}).json()
    client.post(f"/api/projects/{project_id}/destinations",
                json={"destination_id": created["id"]})

    response = client.post(f"/api/destinations/{created['id']}/test")
    assert response.status_code == 400
    assert "implemented for 'snowflake'" in response.json()["error"]


# ---------------------------------------------------------------------------
# Acceptance 9: credentials are not exposed
# ---------------------------------------------------------------------------


def test_no_destination_response_can_carry_a_credential(client: TestClient):
    """Acceptance 9, from the API rather than the model."""
    project_id = make_project(client)
    profile = make_destination_profile(client)
    created = make_destination(client, project_id, auth_profile_id=profile["id"])

    for body in (
        client.get("/api/destinations").json(),
        client.get(f"/api/destinations/{created['id']}").json(),
        client.get(f"/api/projects/{project_id}").json(),
    ):
        rendered = repr(body)
        assert "SNOWFLAKE_PASSWORD" in rendered  # the reference is fine to show
        for leaked in ("hunter2", "password\":", "'password'"):
            assert leaked not in rendered


def test_a_destination_payload_has_no_field_a_secret_could_occupy(client: TestClient):
    """Refused at the boundary as well as at the model."""
    for field in ("password", "secret", "secret_ref", "token"):
        response = client.post("/api/destinations", json={
            "name": "Sneaky", "type": "snowflake",
            "config": {"account": "a", "user": "u", field: "hunter2"}})
        assert response.status_code == 400, field
        assert "unknown snowflake config key" in response.json()["error"]


# ---------------------------------------------------------------------------
# Acceptance 13-15: ingestion plan references a destination
# ---------------------------------------------------------------------------


def test_a_plan_persists_two_references_and_duplicates_neither(
    client: TestClient, corpus: Path
):
    """Acceptance 13, 14 and 15 together."""
    project_id = make_project(client)
    make_destination_profile(client)
    warehouse = make_destination(client, project_id, auth_profile_id="warehouse-login")
    request_id = make_saved_request(client, project_id)

    plan = client.post(f"/api/projects/{project_id}/plans", json={
        "name": "Things nightly", "saved_request_id": request_id,
        "destination_id": warehouse["id"], "dataset_path": "$.data"}).json()

    assert plan["destination_id"] == warehouse["id"]
    assert plan["destination"]["state"] == "ok"
    assert plan["source"]["state"] == "ok"

    raw = yaml.safe_load(
        (corpus / "projects" / project_id / "plans" / f"{plan['id']}.yaml").read_text("utf-8"))
    assert raw["destination_id"] == warehouse["id"]
    assert raw["saved_request_id"] == request_id
    # Acceptance 15: not one byte of either configuration is copied in.
    #
    # `destination_table` is on this list and is not an exception to it. The
    # destination is the warehouse -- account, user, credential; the table is
    # where *this plan* puts its rows, and two plans filling two tables in one
    # warehouse would collide if it lived on the destination instead.
    assert set(raw) == {"id", "name", "description", "saved_request_id",
                        "destination_id", "dataset_path", "destination_table",
                        "notes", "created_at", "updated_at"}
    for leaked in ("account", "user", "warehouse", "config", "auth_profile_id",
                   "api_id", "endpoint_id", "secret_ref", "password"):
        assert leaked not in raw


def test_a_plan_may_be_created_before_a_destination_is_chosen(client: TestClient):
    """``None`` is a real state: the create flow reaches it before the last step."""
    project_id = make_project(client)
    request_id = make_saved_request(client, project_id)
    plan = client.post(f"/api/projects/{project_id}/plans", json={
        "name": "Later", "saved_request_id": request_id}).json()

    assert plan["destination_id"] is None
    assert plan["destination"]["state"] == "unset"

    make_destination_profile(client)
    warehouse = make_destination(client, project_id, auth_profile_id="warehouse-login")
    updated = client.put(f"/api/projects/{project_id}/plans/{plan['id']}", json={
        "name": "Later", "saved_request_id": request_id,
        "destination_id": warehouse["id"]}).json()
    assert updated["destination"]["state"] == "ok"


def test_a_plan_cannot_select_a_destination_the_project_does_not_have(
    client: TestClient
):
    """Refused at write time. Not a state that deletion can produce, so not rendered."""
    alpha, beta = make_project(client, "Alpha"), make_project(client, "Beta")
    warehouse = make_destination(client, beta)
    request_id = make_saved_request(client, alpha)

    response = client.post(f"/api/projects/{alpha}/plans", json={
        "name": "Cross", "saved_request_id": request_id,
        "destination_id": warehouse["id"]})
    assert response.status_code == 400
    assert "is not a destination of project" in response.json()["error"]


def test_a_plan_needs_a_source_that_exists(client: TestClient):
    project_id = make_project(client)
    response = client.post(f"/api/projects/{project_id}/plans", json={
        "name": "Orphan", "saved_request_id": "nope"})
    assert response.status_code == 400
    assert "no saved request 'nope'" in response.json()["error"]


def test_removing_a_destination_leaves_the_plan_and_reports_the_gap(client: TestClient):
    """A reference outlives what it points at, and says so."""
    project_id = make_project(client)
    make_destination_profile(client)
    warehouse = make_destination(client, project_id, auth_profile_id="warehouse-login")
    request_id = make_saved_request(client, project_id)
    client.post(f"/api/projects/{project_id}/plans", json={
        "name": "Nightly", "saved_request_id": request_id,
        "destination_id": warehouse["id"]})

    client.delete(f"/api/projects/{project_id}/destinations/{warehouse['id']}")
    view = client.get(f"/api/projects/{project_id}").json()

    assert view["destinations"] == []
    assert len(view["plans"]) == 1
    assert view["plans"][0]["destination"]["state"] == "not_in_project"
    assert view["plans"][0]["destination_id"] == warehouse["id"]


def test_deleting_the_destination_itself_is_reported_not_repaired(
    client: TestClient, corpus: Path
):
    project_id = make_project(client)
    warehouse = make_destination(client, project_id)
    client.delete(f"/api/destinations/{warehouse['id']}")

    view = client.get(f"/api/projects/{project_id}").json()
    assert view["destinations"][0]["state"] == "missing"
    assert not (corpus / "destinations" / f"{warehouse['id']}.yaml").exists()


# ---------------------------------------------------------------------------
# Acceptance 12: the source side is untouched
# ---------------------------------------------------------------------------


def test_existing_source_behaviour_is_unchanged(client: TestClient, corpus: Path):
    """Acceptance 12. Adding destinations changed nothing about APIs or requests."""
    project_id = make_project(client)
    request_id = make_saved_request(client, project_id)
    view = client.get(f"/api/projects/{project_id}").json()

    assert [m["api_id"] for m in view["members"]] == ["demo"]
    assert view["members"][0]["state"] == "available"
    assert [r["id"] for r in view["saved_requests"]] == [request_id]
    assert view["saved_requests"][0]["state"] == "ok"

    # And a project with no destination side is a complete, valid project.
    assert view["destinations"] == [] and view["plans"] == []
    raw = yaml.safe_load(
        (corpus / "projects" / project_id / "project.yaml").read_text("utf-8"))
    assert raw["destinations"] == []


def test_the_registry_round_trips_a_plan_and_a_destination_reference(root: Path):
    """Directly, without the service, so the persistence is pinned on its own."""
    project = projects_mod.create_project(root, "Alpha")
    profiles_mod.create_profile(root, AuthProfile(
        id="pending", name="WH", type="basic", category="destination",
        secret_ref="env:PW"))
    destinations_mod.create_destination(root, Destination(
        id="pending", name="Warehouse", type="snowflake",
        config={"account": "a1", "user": "u1"}, auth_profile_id="wh"))
    projects_mod.add_destination(root, project.id, "warehouse")

    from lab.projects.model import IngestionPlan

    request = projects_mod.create_request(root, project.id, __import__(
        "lab.projects.model", fromlist=["SavedRequest"]).SavedRequest(
            id="pending", name="Things", api_id="demo", endpoint_id="get__things"))
    plan = projects_mod.create_plan(root, project.id, IngestionPlan(
        id="pending", name="Nightly", saved_request_id=request.id,
        destination_id="warehouse", dataset_path="$.data"))

    reloaded = projects_mod.load_project(root, project.id)
    assert [d.destination for d in reloaded.destinations] == ["warehouse"]
    assert reloaded.has_destination("warehouse")

    stored = projects_mod.load_plan(root, project.id, plan.id)
    assert (stored.saved_request_id, stored.destination_id) == (request.id, "warehouse")
    assert stored.dataset_path == "$.data"


def test_a_plan_has_nowhere_to_put_destination_configuration():
    """Structural: acceptance 16 holds because there is no field to fill."""
    from lab.projects.model import IngestionPlan

    for field in ("config", "account", "warehouse", "secret_ref", "password",
                  "auth_profile_id"):
        with pytest.raises(ValueError, match=field):
            IngestionPlan(**{"id": "x", "name": "x", "saved_request_id": "r",
                             field: "value"})


# ---------------------------------------------------------------------------
# Readiness: a run button that only appears when it would work
# ---------------------------------------------------------------------------


def test_a_plan_reports_what_it_still_needs_before_it_can_run(client: TestClient):
    """Answered on the plan, not after the button is pressed.

    An action offered and then refused teaches nothing. Each gap is named as it
    is closed, so the interface can say what is left instead.
    """
    project_id = make_project(client)
    request_id = make_saved_request(client, project_id)

    plan = client.post(f"/api/projects/{project_id}/plans", json={
        "name": "Bare", "saved_request_id": request_id}).json()
    assert plan["ready_to_run"] is False
    assert plan["missing"] == ["a destination", "a confirmed dataset path",
                               "a destination table"]

    make_destination_profile(client)
    warehouse = make_destination(client, project_id, auth_profile_id="warehouse-login")

    def update(**fields):
        return client.put(f"/api/projects/{project_id}/plans/{plan['id']}", json={
            "name": "Bare", "saved_request_id": request_id, **fields}).json()

    # Each field closes exactly one gap.
    assert update(destination_id=warehouse["id"])["missing"] == [
        "a confirmed dataset path", "a destination table"]
    assert update(destination_id=warehouse["id"], dataset_path="$.data")["missing"] == [
        "a destination table"]

    complete = update(destination_id=warehouse["id"], dataset_path="$.data",
                      destination_table="RAW.PUBLIC.THINGS")
    assert complete["missing"] == []
    assert complete["ready_to_run"] is True

    # Readiness is about what is LINKED. Whether the credential resolves is a
    # property of the machine, and answering it here would mean reading the
    # secret provider on every project view -- which the profile view is careful
    # never to do. A run with no credential reports `blocked` and sends nothing.


def test_a_missing_destination_is_reported_as_a_gap_not_a_crash(client: TestClient):
    """A reference that stopped resolving makes the plan unready, and says so."""
    project_id = make_project(client)
    request_id = make_saved_request(client, project_id)
    make_destination_profile(client)
    warehouse = make_destination(client, project_id, auth_profile_id="warehouse-login")
    client.post(f"/api/projects/{project_id}/plans", json={
        "name": "Nightly", "saved_request_id": request_id,
        "destination_id": warehouse["id"], "dataset_path": "$.data",
        "destination_table": "RAW.PUBLIC.THINGS"})

    client.delete(f"/api/destinations/{warehouse['id']}")
    plan = client.get(f"/api/projects/{project_id}").json()["plans"][0]

    assert plan["ready_to_run"] is False
    assert "a destination that resolves" in plan["missing"]


def test_running_a_plan_that_is_not_ready_is_refused_with_the_reason(client: TestClient):
    """The server refuses too. The button is a courtesy, not the guard."""
    project_id = make_project(client)
    request_id = make_saved_request(client, project_id)
    plan = client.post(f"/api/projects/{project_id}/plans", json={
        "name": "Bare", "saved_request_id": request_id}).json()

    response = client.post(f"/api/projects/{project_id}/plans/{plan['id']}/run")
    assert response.status_code == 400
    assert "no destination selected" in response.json()["error"]


def test_a_profile_type_snowflake_cannot_present_is_refused(client: TestClient):
    """The OCM case: a source API key offered as a warehouse credential.

    Snowflake authenticates a session with a user and a password. The user is
    connection metadata; the password is the profile's secret_ref. An
    ``api_key_query`` profile describes a key sent as a URL parameter, and there
    is no URL here -- so it cannot serve, whatever its category says.

    This matters most for a profile written before categories existed: it loads
    as ``both``, which makes it eligible on the destination side by category
    alone. Type is what actually excludes it.
    """
    project_id = make_project(client)
    client.post("/api/profiles", json={
        "name": "OCM Production", "type": "api_key_query", "parameter": "key",
        "secret_ref": "ocm/api-key"})
    legacy = client.get("/api/profiles/ocm-production").json()
    assert legacy["category"] == "both"  # eligible by side

    created = make_destination(client, project_id, auth_profile_id="ocm-production")
    assert created["auth"]["state"] == "wrong_side"
    assert "cannot authenticate a snowflake destination" in created["auth"]["detail"]
    assert created["ready_to_test"] is False

    result = client.post(f"/api/destinations/{created['id']}/test").json()
    assert result["status"] == BLOCKED
    assert "authenticates with a user and a password" in result["detail"]


def test_the_interface_is_told_which_profile_types_fit(client: TestClient):
    """So the picker can offer only credentials that could work."""
    listing = client.get("/api/destinations").json()
    assert listing["usable_profile_types"] == {"snowflake": ["basic"]}
