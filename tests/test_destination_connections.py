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

**A profile has no side.** One ``AuthProfile`` model, as Phase 3.0 established.
It carried a ``category`` while a warehouse reached its password through a
profile; a destination names its own reference now, so the field went with
Proposal 0018 stage 1, and a profile file written with one still adopts.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
import yaml
from fastapi.testclient import TestClient

from lab.connections import Connection
from lab.connections import registry as connections_mod

# Aliased: pytest collects any module-level name beginning with `test_`, and the
# function under test is called `test_connection` because that is what the
# product calls the action.
from lab.connections.snowflake import test_connection as run_connection_test
from lab.db.records import Records
from lab.profiles import AuthProfile
from lab.profiles import registry as profiles_mod
from lab.projects import registry as projects_mod
from lab.warehouse.snowflake import BLOCKED, FAILED, OK, PROBE, UNSUPPORTED
from lab.workbench.app import create_app


def _exported(dump: str) -> dict:
    """What a row says, in the form a person would diff. Nothing reads it back."""
    return yaml.safe_load(dump.split("\n\n", 1)[1])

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


def make_destination(client: TestClient, project_id: str, **fields: Any) -> dict[str, Any]:
    payload = {"name": "Analytics Warehouse", "type": "snowflake",
               "config": dict(SNOWFLAKE_CONFIG),
               "secret_ref": "env:SNOWFLAKE_PASSWORD", **fields}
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
    warehouse = make_destination(client, alpha)

    alpha_view = client.get(f"/api/projects/{alpha}").json()
    beta_view = client.get(f"/api/projects/{beta}").json()

    assert [m["api_id"] for m in alpha_view["members"]] == ["demo"]
    assert [d["destination_id"] for d in alpha_view["destinations"]] == [warehouse["id"]]
    assert beta_view["destinations"] == []

    # One definition on disk, referenced from one project so far — and no
    # profile was created, because a destination names its own credential.
    assert len(connections_mod.load_connections(Records.local(corpus)).connections) == 1
    assert not (corpus / "profiles").exists()


def test_one_destination_serves_several_projects_without_being_copied(
    client: TestClient, corpus: Path
):
    """The Phase 3.0 property, now on the destination side."""
    alpha, beta = make_project(client, "Alpha"), make_project(client, "Beta")
    warehouse = make_destination(client, alpha)
    client.post(f"/api/projects/{beta}/destinations",
                json={"destination_id": warehouse["id"]})

    assert len(connections_mod.load_connections(Records.local(corpus)).connections) == 1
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
        "name": "Demo Key", "type": "api_key_header",
        "parameter": "X-API-Key", "secret_ref": "env:DEMO"})
    client.post(f"/api/projects/{project_id}/requests", json={
        "name": "Things", "api_id": "demo", "endpoint_id": "get__things",
        "request": {"auth_profile": "demo-key"}})

    raw = _exported(projects_mod.dump_request(projects_mod.load_request(
        Records.local(corpus), project_id, "things")))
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
    created = make_destination(client, project_id)

    assert created["type"] == "snowflake"
    assert created["config"]["account"] == "ab12345.eu-west-1"
    assert created["missing_config"] == []

    raw = connections_mod.load_connection(Records.local(corpus), created["id"]).model_dump()
    assert raw["config"] == SNOWFLAKE_CONFIG
    assert raw["secret_ref"] == "env:SNOWFLAKE_PASSWORD"
    # The reference is here and is meant to be; no value is, anywhere.
    for leaked in ("password", "secret", "token", "private_key", "auth_profile_id"):
        assert leaked not in raw
        assert leaked not in raw["config"]


def test_a_destination_names_its_own_credential(client: TestClient):
    """No profile in the path at all now."""
    project_id = make_project(client)
    created = make_destination(client, project_id)

    assert created["secret_ref"] == "env:SNOWFLAKE_PASSWORD"
    assert created["direction"] == "destination"
    assert created["auth"]["state"] == "ok"
    assert created["ready_to_test"] is True



def test_a_profile_file_written_with_a_side_still_adopts(root: Path):
    """Backward compatibility, asserted rather than assumed.

    Files written between Proposals 0004 and 0018 carry ``category``. The
    model forbids unknown keys so a credential value cannot hide in one, and
    this is not that: it is a field the product stopped reading. Adoption
    drops it, so a workspace's profiles are not lost to a word nothing
    consults -- and a destination-category profile is simply a profile.
    """
    (root / "profiles").mkdir(parents=True)
    (root / "profiles" / "legacy.yaml").write_text(
        yaml.safe_dump({"id": "legacy", "name": "Legacy", "type": "basic",
                        "category": "destination", "secret_ref": "env:LEGACY"}),
        encoding="utf-8")

    records = Records.local(root)
    report = profiles_mod.adopt_files(records, root)
    assert (report.adopted, report.errors) == (1, ())
    profile = profiles_mod.load_profile(records, "legacy")
    assert (profile.type, profile.secret_ref) == ("basic", "env:LEGACY")
    assert "category" not in profile.model_dump()


# ---------------------------------------------------------------------------
# Acceptance 8: connection testing
# ---------------------------------------------------------------------------


def snowflake_destination(**overrides: Any) -> Connection:
    fields = {"id": "wh", "name": "Warehouse", "direction": "destination",
              "type": "snowflake", "config": dict(SNOWFLAKE_CONFIG),
              "secret_ref": "env:SNOWFLAKE_PASSWORD"}
    return Connection(**{**fields, **overrides})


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
        snowflake_destination(),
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
        snowflake_destination(),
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
        snowflake_destination(),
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
        snowflake_destination(),
        resolve_secret=lambda ref: "s3cret-value-long-enough", connect=connect,
    )
    assert result.status == UNSUPPORTED and result.reached is False
    assert "uv sync --extra snowflake" in result.detail


@pytest.mark.parametrize(
    ("destination", "secret", "expected"),
    [
        (snowflake_destination(config={"user": "U"}), "x" * 12,
         "not configured yet: account"),
        (snowflake_destination(secret_ref=None), "x" * 12,
         "no credential reference is set"),
        (snowflake_destination(), None, "no value is available"),

    ],
)
def test_every_reason_to_decline_blocks_without_sending_anything(
    destination: Connection, secret: str | None, expected: str
):
    """``blocked`` is a statement about us. Nothing left the machine in any of these."""
    calls: list[Any] = []

    def connect(**parameters: Any):
        calls.append(parameters)
        raise AssertionError("should not have been reached")

    result = run_connection_test(
        destination, resolve_secret=lambda ref: secret, connect=connect)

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
        "name": "Sink", "type": "snowflake",
        "config": dict(SNOWFLAKE_CONFIG)}).json()
    client.post(f"/api/projects/{project_id}/destinations",
                json={"destination_id": created["id"]})

    # Nothing was contacted by creating it, and the explicit test refuses
    # before sending because no credential was named.
    result = client.post(f"/api/destinations/{created['id']}/test").json()
    assert result["status"] == BLOCKED
    assert result["reached"] is False


# ---------------------------------------------------------------------------
# Acceptance 9: credentials are not exposed
# ---------------------------------------------------------------------------


def test_no_destination_response_can_carry_a_credential(client: TestClient):
    """Acceptance 9, from the API rather than the model."""
    project_id = make_project(client)
    created = make_destination(client, project_id)

    for body in (
        client.get("/api/destinations").json(),
        client.get(f"/api/destinations/{created['id']}").json(),
        client.get(f"/api/projects/{project_id}").json(),
    ):
        rendered = repr(body)
        assert "SNOWFLAKE_PASSWORD" in rendered  # the reference is fine to show
        # A *key* named password, in either rendering, or the value itself. The
        # word may appear as a label -- the warehouse catalog says what kind of
        # secret a reference points at -- and that is not a leak.
        for leaked in ("hunter2", "password\":", "'password':"):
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
    warehouse = make_destination(client, project_id)
    request_id = make_saved_request(client, project_id)

    plan = client.post(f"/api/projects/{project_id}/plans", json={
        "name": "Things nightly", "saved_request_id": request_id,
        "destination_id": warehouse["id"], "record_path": "$.data"}).json()

    assert plan["destination_id"] == warehouse["id"]
    assert plan["destination"]["state"] == "ok"
    assert plan["source"]["state"] == "ok"

    raw = _exported(projects_mod.dump_plan(projects_mod.load_plan(
        Records.local(corpus), project_id, plan["id"])))
    assert raw["destination_id"] == warehouse["id"]
    assert raw["saved_request_id"] == request_id
    # Acceptance 15: not one byte of either configuration is copied in.
    #
    # `destination_table` is on this list and is not an exception to it. The
    # destination is the warehouse -- account, user, credential; the table is
    # where *this plan* puts its rows, and two plans filling two tables in one
    # warehouse would collide if it lived on the destination instead.
    assert set(raw) == {"id", "name", "description", "saved_request_id",
                        "destination_id", "record_path", "destination_table",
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
    warehouse = make_destination(client, project_id)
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
    warehouse = make_destination(client, project_id)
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
    with pytest.raises(connections_mod.ConnectionError_, match="no connection"):
        connections_mod.load_connection(Records.local(corpus), warehouse["id"])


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
    raw = _exported(projects_mod.dump_project(projects_mod.load_project(
        Records.local(corpus), project_id)))
    assert raw["destinations"] == []


def test_the_registry_round_trips_a_plan_and_a_destination_reference(root: Path):
    """Directly, without the service, so the persistence is pinned on its own."""
    records = Records.local(root)
    project = projects_mod.create_project(records, "Alpha")
    profiles_mod.create_profile(records, AuthProfile(
        id="pending", name="WH", type="basic", secret_ref="env:PW"))
    connections_mod.create_connection(records, Connection(
        id="pending", name="Warehouse", type="snowflake",
        direction="destination", config={"account": "a1", "user": "u1"},
        secret_ref="env:PW"))
    projects_mod.add_destination(records, project.id, "warehouse")

    from lab.projects.model import IngestionPlan

    request = projects_mod.create_request(records, project.id, __import__(
        "lab.projects.model", fromlist=["SavedRequest"]).SavedRequest(
            id="pending", name="Things", api_id="demo", endpoint_id="get__things"))
    plan = projects_mod.create_plan(records, project.id, IngestionPlan(
        id="pending", name="Nightly", saved_request_id=request.id,
        destination_id="warehouse", record_path="$.data"))

    reloaded = projects_mod.load_project(records, project.id)
    assert [d.destination for d in reloaded.destinations] == ["warehouse"]
    assert reloaded.has_destination("warehouse")

    stored = projects_mod.load_plan(records, project.id, plan.id)
    assert (stored.saved_request_id, stored.destination_id) == (request.id, "warehouse")
    assert stored.record_path == "$.data"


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
    assert plan["missing"] == ["a destination", "a confirmed record path",
                               "a destination table"]
    warehouse = make_destination(client, project_id)

    def update(**fields):
        return client.put(f"/api/projects/{project_id}/plans/{plan['id']}", json={
            "name": "Bare", "saved_request_id": request_id, **fields}).json()

    # Each field closes exactly one gap.
    assert update(destination_id=warehouse["id"])["missing"] == [
        "a confirmed record path", "a destination table"]
    assert update(destination_id=warehouse["id"], record_path="$.data")["missing"] == [
        "a destination table"]

    complete = update(destination_id=warehouse["id"], record_path="$.data",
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
    warehouse = make_destination(client, project_id)
    client.post(f"/api/projects/{project_id}/plans", json={
        "name": "Nightly", "saved_request_id": request_id,
        "destination_id": warehouse["id"], "record_path": "$.data",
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


def test_an_api_key_profile_can_no_longer_be_offered_a_warehouse(client: TestClient):
    """The OCM case, retired rather than fixed.

    A source API key selected as a warehouse credential was the whole reason
    ``AuthProfile.category`` existed. A destination does not reference a profile
    any more — it names a secret reference — so the mis-selection has no form to
    take, and the check that used to catch it has nothing left to check.
    """
    client.post("/api/profiles", json={
        "name": "OCM Production", "type": "api_key_query", "parameter": "key",
        "secret_ref": "ocm/api-key"})

    project_id = make_project(client)
    created = make_destination(client, project_id)
    assert created["secret_ref"] == "env:SNOWFLAKE_PASSWORD"

    # A destination payload has no field a profile id could go in.
    response = client.post("/api/destinations", json={
        "name": "Sneaky", "type": "snowflake", "config": dict(SNOWFLAKE_CONFIG),
        "auth_profile_id": "ocm-production"})
    assert "auth_profile_id" not in response.json()

def test_the_interface_is_told_what_a_destination_requires(client: TestClient):
    """No profile vocabulary is offered, because no profile is consulted."""
    listing = client.get("/api/destinations").json()
    assert listing["snowflake_required"] == ["account", "user"]
    assert "usable_profile_types" not in listing


def test_a_plan_written_under_the_old_name_loads_and_is_written_back_under_the_new():
    """`dataset_path` became `record_path`. The files on disk did not all get the memo.

    Two projects in this repository were written under the old key, and so was
    every plan anybody made before the rename. They load; what they load into is
    `record_path`; and the next save writes the new key and not the old one.
    """
    from lab.projects.model import IngestionPlan

    plan = IngestionPlan.model_validate({
        "id": "nightly", "name": "Nightly", "saved_request_id": "req",
        "dataset_path": "$.data",
    })

    assert plan.record_path == "$.data"
    dumped = plan.model_dump(mode="python")
    assert dumped["record_path"] == "$.data"
    assert "dataset_path" not in dumped


def test_a_refused_sign_in_is_said_for_the_person_who_configured_it():
    """`390100 (28000) Incorrect username or password` is the driver talking to
    a developer. The person wants the three things to check, in order."""
    def connect(**_: Any):
        raise RuntimeError(
            "DatabaseError: 390100 (28000): Failed to connect to DB: "
            "RWTNKJU-CT01850.snowflakecomputing.com:443. Incorrect username or "
            "password was specified."
        )

    result = run_connection_test(
        snowflake_destination(),
        resolve_secret=lambda ref: "a-password-long-enough", connect=connect,
    )
    assert result.status == FAILED
    assert "refused the sign-in for" in result.detail
    assert "wrong username or password" in result.detail
    assert "shell that started Forge API" in result.detail
    assert "SSO or MFA" in result.detail
    assert "Who can fix this" in result.detail
    # The driver's own words stay at the end: sometimes they are the answer.
    assert "390100" in result.detail


# ---------------------------------------------------------------------------
# A driver that kills the process on import
# ---------------------------------------------------------------------------


def test_a_driver_that_cannot_be_imported_is_unsupported_rather_than_fatal(monkeypatch):
    """The failure no `except` could catch.

    A wheel built for another architecture does not raise ImportError; it
    raises a signal, and the process is gone before any handler runs. Found on
    an arm64 image where `import snowflake.connector` died with SIGILL inside
    `cryptography` — and the web process serves every request, so a customer
    with a configured warehouse pressing Test would have taken the service down.

    The import is tried in a child now, so the answer arrives as a sentence.
    """
    from lab.platform.drivers import UNUSABLE, DriverState

    monkeypatch.setattr(
        "lab.connections.probe.driver_state",
        lambda module: DriverState(
            module, UNUSABLE,
            f"importing {module} killed the process with SIGILL. The driver is "
            f"installed and cannot run on this machine",
        ),
    )
    # A resolvable secret, so the guard chain reaches the driver; and no
    # `connect`, so this is the path that would import the real one. In this
    # process, because that is where the patched probe is -- the child a real
    # test spawns runs this same tree, and its own tests are in
    # tests/test_probe_child.py.
    result = run_connection_test(
        snowflake_destination(), resolve_secret=lambda ref: "a-long-enough-password",
        in_child=False)

    assert result.status == UNSUPPORTED
    assert "cannot be loaded in this build" in result.detail
    assert "SIGILL" in result.detail
    assert result.reached is False


def test_a_usable_driver_is_not_second_guessed(monkeypatch):
    """The probe costs one subprocess and then gets out of the way."""
    from lab.platform.drivers import USABLE, DriverState

    asked: list[str] = []

    def state(module: str) -> DriverState:
        asked.append(module)
        return DriverState(module, USABLE)

    monkeypatch.setattr("lab.connections.probe.driver_state", state)
    result = run_connection_test(
        snowflake_destination(),
        resolve_secret=lambda ref: "a-long-enough-password",
        connect=lambda **_: FakeConnection(),
    )
    # `connect` was injected, so nothing was going to import a driver and the
    # probe is not consulted at all.
    assert asked == []
    assert result.status == OK
