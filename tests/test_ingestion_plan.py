"""Proposal 0015, stage 1: an ingestion plan is an ordered list of steps.

The test case is real. CasePortal's civil-litigation search returns
``$.responseData[].civilLawsuitId``, and its detail endpoint takes that id in
the path -- the "first API feeds the second" pattern of Proposal 0017 §4,
with both endpoint definitions sitting in ``corpus/case_portal/``.

Three constraints are the design, and each is pinned here because the model
enforces it and nothing else does:

**A binding reads from an earlier step only.** Later, itself, or nowhere are
refused with the step named. This is what makes a plan acyclic.

**The first step has nothing to loop over.** ``for_each`` reads the previous
step's output, and step one has no previous step.

**A step's target has to exist when the plan is written**, and may go
missing afterwards. The first is refused; the second is a state rendered on
the screen -- the same rule a sync's own references follow.

A step of kind ``sync`` runs one of the project's syncs (Proposal 0019): the
call that was a saved request is the sync itself now, so that is what a step
names.
"""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from lab.db.models import ChangeEvent, IngestionPlan, IngestionStep, StepBinding
from lab.db.records import Records
from lab.projects import ingestion
from lab.projects import registry as projects_mod
from lab.projects.ingestion import Binding, Plan, Step
from lab.projects.model import Sync
from lab.workbench.app import create_app

SEARCH = "post__api_1_search_civil_litigation"
DETAIL = "get__api_1_civil_lawsuit_civilLawsuitId"


@pytest.fixture
def client(root: Path) -> TestClient:
    (root / "corpus").mkdir(exist_ok=True)
    return TestClient(create_app(root))


def _project_with_syncs(records: Records) -> None:
    """A project holding the two calls of the CasePortal chain.

    Drafts, both: a step runs a sync for its records, and where those records
    also land is the sync's business, not the plan's.
    """
    projects_mod.create_project(records, "Civil lawsuits")
    projects_mod.create_sync(records, "civil-lawsuits", Sync(
        id="pending", name="Search", api_id="case_portal", endpoint_id=SEARCH,
        parameters={"PageSize": 20},
    ))
    projects_mod.create_sync(records, "civil-lawsuits", Sync(
        id="pending", name="Detail", api_id="case_portal", endpoint_id=DETAIL,
    ))


def _chain(**over) -> Plan:
    """Search once; fetch the detail of every case the search returned."""
    fields = {
        "id": "pending", "name": "Lawsuits and their details",
        "steps": (
            Step(id="search", kind="sync", runs="search"),
            Step(
                id="detail", kind="sync", runs="detail",
                for_each="$.responseData[]",
                bindings=(Binding(
                    into="civilLawsuitId", from_step="search",
                    path="$.responseData[].civilLawsuitId",
                ),),
            ),
        ),
    }
    return Plan(**{**fields, **over})


# ---------------------------------------------------------------------------
# The three rules, in the model
# ---------------------------------------------------------------------------


def test_the_chain_is_a_valid_plan():
    plan = _chain()
    assert [s.id for s in plan.steps] == ["search", "detail"]
    assert plan.step("detail").loops
    assert not plan.step("search").loops


def test_a_binding_from_a_later_step_is_refused_and_named():
    with pytest.raises(ValueError, match="'search' binds 'x' from 'detail', which runs after"):
        Plan(id="p", name="P", steps=(
            Step(id="search", kind="sync", runs="search",
                 bindings=(Binding(into="x", from_step="detail", path="$.id"),)),
            Step(id="detail", kind="sync", runs="detail"),
        ))


def test_a_binding_from_itself_or_from_nowhere_is_refused():
    with pytest.raises(ValueError, match="from its own output"):
        Plan(id="p", name="P", steps=(
            Step(id="only", kind="sync", runs="search",
                 bindings=(Binding(into="x", from_step="only", path="$.id"),)),
        ))
    with pytest.raises(ValueError, match="is not a step of this plan"):
        Plan(id="p", name="P", steps=(
            Step(id="only", kind="sync", runs="search",
                 bindings=(Binding(into="x", from_step="ghost", path="$.id"),)),
        ))


def test_the_first_step_has_nothing_to_loop_over():
    with pytest.raises(ValueError, match="is first and loops over"):
        Plan(id="p", name="P", steps=(
            Step(id="search", kind="sync", runs="search", for_each="$.responseData[]"),
        ))


def test_a_path_is_a_normalised_record_path_or_nothing():
    """The notation ``plan.record_path`` already uses, and no other."""
    with pytest.raises(ValueError, match="not a normalised record path"):
        Binding(into="x", from_step="s", path="responseData.civilLawsuitId")
    with pytest.raises(ValueError, match="not a normalised record path"):
        Step(id="s", kind="sync", runs="r", for_each="data[]")


def test_two_steps_cannot_share_a_name_and_a_parameter_takes_one_value():
    with pytest.raises(ValueError, match="two steps are called 'a'"):
        Plan(id="p", name="P", steps=(
            Step(id="a", kind="sync", runs="r"), Step(id="a", kind="sync", runs="r"),
        ))
    with pytest.raises(ValueError, match="binds 'x' twice"):
        Step(id="b", kind="sync", runs="r", bindings=(
            Binding(into="x", from_step="a", path="$.id"),
            Binding(into="x", from_step="a", path="$.other"),
        ))


def test_a_step_runs_one_of_three_kinds():
    with pytest.raises(ValueError):
        Step(id="s", kind="webhook", runs="r")


# ---------------------------------------------------------------------------
# Rows
# ---------------------------------------------------------------------------


def test_a_plan_is_rows_and_comes_back_in_order(root: Path):
    records = Records.local(root)
    _project_with_syncs(records)
    created = ingestion.create_ingestion_plan(records, "civil-lawsuits", _chain())
    assert created.id == "lawsuits-and-their-details"

    loaded = ingestion.load_ingestion_plan(records, "civil-lawsuits", created.id)
    assert [s.id for s in loaded.steps] == ["search", "detail"]
    assert loaded.step("detail").for_each == "$.responseData[]"
    (binding,) = loaded.step("detail").bindings
    assert (binding.into, binding.from_step, binding.path) == (
        "civilLawsuitId", "search", "$.responseData[].civilLawsuitId")

    with records.session() as session:
        rows = session.execute(
            select(IngestionStep).order_by(IngestionStep.position)).scalars().all()
        assert [(r.step_key, r.position, r.kind) for r in rows] == [
            ("search", 0, "sync"), ("detail", 1, "sync")]
        # The key is what the step says; the id is what the database resolved.
        assert all(r.sync_id is not None for r in rows)
        assert all(r.dataset_id is None and r.connection_id is None for r in rows)


def test_a_step_naming_an_absent_target_is_refused_at_write_time(root: Path):
    records = Records.local(root)
    _project_with_syncs(records)
    with pytest.raises(projects_mod.ProjectError, match="'nope', which is not in this project"):
        ingestion.create_ingestion_plan(records, "civil-lawsuits", _chain(steps=(
            Step(id="search", kind="sync", runs="nope"),)))
    with pytest.raises(projects_mod.ProjectError, match="dataset 'ghost', which does not exist"):
        ingestion.create_ingestion_plan(records, "civil-lawsuits", _chain(steps=(
            Step(id="rows", kind="dataset", runs="ghost"),)))
    with pytest.raises(projects_mod.ProjectError, match="writes to 'nowhere', which is not"):
        ingestion.create_ingestion_plan(records, "civil-lawsuits", _chain(steps=(
            Step(id="out", kind="write", runs="nowhere"),)))


def test_an_update_replaces_the_steps_and_is_recorded(root: Path):
    records = Records.local(root)
    _project_with_syncs(records)
    created = ingestion.create_ingestion_plan(records, "civil-lawsuits", _chain())

    shorter = created.touched(steps=(Step(id="search", kind="sync", runs="search"),))
    ingestion.update_ingestion_plan(records, "civil-lawsuits", shorter)
    assert [s.id for s in ingestion.load_ingestion_plan(
        records, "civil-lawsuits", created.id).steps] == ["search"]

    with records.session() as session:
        assert session.execute(
            select(func.count()).select_from(StepBinding)).scalar_one() == 0
        events = session.execute(
            select(ChangeEvent).filter_by(object_type="ingestion_plan")
            .order_by(ChangeEvent.id)).scalars().all()
        assert [e.action for e in events] == ["created", "updated"]
        assert events[-1].object_key == "civil-lawsuits/lawsuits-and-their-details"


def test_deleting_the_project_takes_its_plans_steps_and_bindings(root: Path):
    records = Records.local(root)
    _project_with_syncs(records)
    ingestion.create_ingestion_plan(records, "civil-lawsuits", _chain())
    projects_mod.delete_project(records, "civil-lawsuits")
    with records.session() as session:
        for model in (IngestionPlan, IngestionStep, StepBinding):
            assert session.execute(select(func.count()).select_from(model)).scalar_one() == 0


def test_a_target_deleted_afterwards_is_a_state_not_a_lost_plan(root: Path, client: TestClient):
    """The picture shows a line ending in nothing; nobody's plan disappears."""
    records = Records.local(root)
    _project_with_syncs(records)
    ingestion.create_ingestion_plan(records, "civil-lawsuits", _chain())
    projects_mod.delete_sync(records, "civil-lawsuits", "detail")

    detail = client.get("/api/projects/civil-lawsuits").json()
    (plan,) = detail["ingestion_plans"]
    search, missing = plan["steps"]
    assert search["runs"]["state"] == "ok"
    assert search["runs"]["endpoint_id"] == SEARCH
    assert missing["runs"] == {
        "kind": "sync", "key": "detail", "state": "missing",
        "detail": "no sync 'detail' in this project",
    }
    assert missing["loops"] is True


def test_a_plan_exports_beside_the_syncs(root: Path):
    records = Records.local(root)
    _project_with_syncs(records)
    created = ingestion.create_ingestion_plan(records, "civil-lawsuits", _chain())
    out = root / "export"
    projects_mod.export_project(records, out, "civil-lawsuits")
    text = (out / "projects" / "civil-lawsuits" / "ingestion-plans" / f"{created.id}.yaml"
            ).read_text()
    assert text.startswith("# An ingestion plan")
    body = yaml.safe_load(text)
    assert body["steps"][1]["bindings"][0]["path"] == "$.responseData[].civilLawsuitId"


# ---------------------------------------------------------------------------
# Over HTTP
# ---------------------------------------------------------------------------


def _payload() -> dict:
    return {
        "name": "Lawsuits and their details",
        "steps": [
            {"id": "search", "kind": "sync", "runs": "search"},
            {"id": "detail", "kind": "sync", "runs": "detail",
             "for_each": "$.responseData[]",
             "bindings": [{"into": "civilLawsuitId", "from_step": "search",
                           "path": "$.responseData[].civilLawsuitId"}]},
        ],
    }


def test_the_routes_write_read_and_delete_a_plan(client: TestClient, root: Path):
    _project_with_syncs(Records.local(root))
    created = client.post("/api/projects/civil-lawsuits/ingestion-plans", json=_payload())
    assert created.status_code == 200, created.text
    plan_id = created.json()["id"]
    assert [s["id"] for s in created.json()["steps"]] == ["search", "detail"]

    got = client.get(f"/api/projects/civil-lawsuits/ingestion-plans/{plan_id}").json()
    assert got["steps"][1]["bindings"] == [{
        "into": "civilLawsuitId", "from_step": "search",
        "path": "$.responseData[].civilLawsuitId", "note": None}]

    renamed = client.put(f"/api/projects/civil-lawsuits/ingestion-plans/{plan_id}",
                         json={**_payload(), "name": "Renamed"})
    assert renamed.json()["name"] == "Renamed"
    assert renamed.json()["id"] == plan_id

    after = client.delete(f"/api/projects/civil-lawsuits/ingestion-plans/{plan_id}").json()
    assert after["ingestion_plans"] == []


def test_the_model_s_own_sentence_reaches_the_screen(client: TestClient, root: Path):
    """Not pydantic's report of it. The person reading wants the sentence."""
    _project_with_syncs(Records.local(root))
    bad = {**_payload(), "steps": [
        {"id": "search", "kind": "sync", "runs": "search",
         "bindings": [{"into": "x", "from_step": "detail", "path": "$.id"}]},
        {"id": "detail", "kind": "sync", "runs": "detail"},
    ]}
    response = client.post("/api/projects/civil-lawsuits/ingestion-plans", json=bad)
    assert response.status_code >= 400
    assert "a binding reads from an earlier step only" in response.text
    assert "Value error" not in response.text


def test_a_write_step_may_only_name_a_destination_of_its_project(client: TestClient, root: Path):
    records = Records.local(root)
    _project_with_syncs(records)
    client.post("/api/connections", json={
        "name": "Warehouse", "type": "snowflake", "secret_ref": "env:SNOWFLAKE_PASSWORD",
        "config": {"account": "ab12345.eu-west-1", "user": "READER",
                   "warehouse": "COMPUTE_WH", "database": "RAW", "schema": "PUBLIC"},
    })
    payload = {**_payload(), "steps": _payload()["steps"] + [
        {"id": "land", "kind": "write", "runs": "warehouse", "for_each": "$.responseData[]"}]}
    refused = client.post("/api/projects/civil-lawsuits/ingestion-plans", json=payload)
    assert refused.status_code >= 400
    assert "not a destination of project" in refused.text

    client.post("/api/projects/civil-lawsuits/destinations", json={"destination_id": "warehouse"})
    accepted = client.post("/api/projects/civil-lawsuits/ingestion-plans", json=payload)
    assert accepted.status_code == 200, accepted.text
    assert accepted.json()["steps"][2]["runs"]["state"] == "ok"


# ---------------------------------------------------------------------------
# The seeded example
# ---------------------------------------------------------------------------


def test_the_example_command_seeds_the_caseportal_chain(root: Path):
    """`bench db example-plan`: the chain of Proposal 0017 §4, as rows, sending nothing."""
    from typer.testing import CliRunner

    from lab.bench.cli import app

    (root / "corpus").mkdir(exist_ok=True)
    result = CliRunner().invoke(app, ["db", "example-plan", "--root", str(root)])
    assert result.exit_code == 0, result.output
    assert "case_portal is not in this workspace" in result.output

    records = Records.local(root)
    plan = ingestion.load_ingestion_plan(
        records, "civil-lawsuits-example", "lawsuits-and-their-details")
    assert [s.id for s in plan.steps] == ["search", "detail"]
    assert plan.step("detail").for_each == "$.responseData[]"
    assert plan.step("detail").bindings[0].path == "$.responseData[].civilLawsuitId"
    # A project refuses a duplicate id, and the command says so in a sentence.
    again = CliRunner().invoke(app, ["db", "example-plan", "--root", str(root)])
    assert again.exit_code == 1
    assert "already exists" in again.output
    assert "--project" in again.output


# ---------------------------------------------------------------------------
# Resolution: what the plan would send, without sending it (0015 stage 4)
# ---------------------------------------------------------------------------

DEMO = "https://api.demo.invalid"


def _demo_api(root: Path) -> None:
    """A search whose document declares `$.items[].id`, and a detail that takes it."""
    d = root / "corpus" / "demo"
    (d / "endpoints").mkdir(parents=True, exist_ok=True)
    (d / "api.yaml").write_text(yaml.safe_dump({
        "id": "demo", "provider": "D", "name": "Demo", "tier": "A",
        "base_url": DEMO, "allowed_hosts": ["api.demo.invalid"],
        "auth": {"mode": "none", "required": False},
        "budget": {"max_requests": 25, "min_interval_seconds": 0.0},
    }))
    (d / "endpoints" / "get__things.yaml").write_text(yaml.safe_dump({
        "id": "get__things",
        "operation": {"method": "GET", "path": "/things", "server": DEMO},
        "parameters": [], "declared": {}, "runtime": {},
        "responses": [{"status": "200", "media_types": ["application/json"],
                       "schema_paths": ["$.items", "$.items[]", "$.items[].id"]}],
    }))
    (d / "endpoints" / "get__thing_id.yaml").write_text(yaml.safe_dump({
        "id": "get__thing_id",
        "operation": {"method": "GET", "path": "/things/{id}", "server": DEMO},
        "parameters": [{"name": "id", "in": "path", "required": True, "type": "integer"}],
        "declared": {}, "runtime": {},
    }))


def _demo_plan(records: Records, *, path="$.items[].id", into="id") -> Plan:
    projects_mod.create_project(records, "Things")
    projects_mod.add_member(records, "things", "demo")
    projects_mod.create_sync(records, "things", Sync(
        id="pending", name="Search", api_id="demo", endpoint_id="get__things"))
    projects_mod.create_sync(records, "things", Sync(
        id="pending", name="Detail", api_id="demo", endpoint_id="get__thing_id"))
    return ingestion.create_ingestion_plan(records, "things", Plan(
        id="pending", name="Things and details", steps=(
            Step(id="search", kind="sync", runs="search"),
            Step(id="detail", kind="sync", runs="detail", for_each="$.items[]",
                 bindings=(Binding(into=into, from_step="search", path=path),)),
        )))


def test_resolution_shows_where_a_bound_value_lands_before_any_value_exists(
    client: TestClient, root: Path
):
    _demo_api(root)
    plan = _demo_plan(Records.local(root))
    body = client.post(f"/api/projects/things/ingestion-plans/{plan.id}/resolve").json()
    assert body["sendable"] is True, body["problems"]

    search, detail = body["steps"]
    assert search["preview"]["state"] == "ok"
    assert search["preview"]["url"] == f"{DEMO}/things"
    # The placeholder is the value: the URL says where the field lands.
    assert detail["preview"]["url"] == f"{DEMO}/things/{{search:$.items[].id}}"
    assert detail["for_each"] == {"path": "$.items[]", "of_step": "search", "documented": True}
    (binding,) = detail["bindings"]
    assert binding["parameter_known"] is True
    assert binding["documented"] is True
    assert body["loops"] == ["detail"]
    assert "at most 24 records" in body["budget_note"]
    # Sends nothing: no run directory appears.
    assert not (root / "evidence").exists()


def test_a_binding_to_an_undocumented_field_is_said_not_refused(client: TestClient, root: Path):
    """The likeliest typo, caught before a request is spent -- and only a warning."""
    _demo_api(root)
    plan = _demo_plan(Records.local(root), path="$.items[].idd")
    body = client.post(f"/api/projects/things/ingestion-plans/{plan.id}/resolve").json()
    assert body["sendable"] is False
    (problem,) = body["problems"]
    assert "does not declare that field" in problem
    assert body["steps"][1]["bindings"][0]["documented"] is False
    # The request itself still builds; the document, not the planner, is in doubt.
    assert body["steps"][1]["preview"]["state"] == "ok"


def test_a_binding_into_a_parameter_the_endpoint_lacks_is_named(client: TestClient, root: Path):
    _demo_api(root)
    plan = _demo_plan(Records.local(root), into="ghost")
    body = client.post(f"/api/projects/things/ingestion-plans/{plan.id}/resolve").json()
    assert any("'ghost', which is not a parameter of GET /things/{id}" in p
               for p in body["problems"])
    # And `id` is still unfilled, so the planner says so in the same words as anywhere.
    assert body["steps"][1]["preview"]["blocked"] == "unresolved_path_variable"
    assert "id" in body["steps"][1]["preview"]["diagnosis"]["sentence"]
