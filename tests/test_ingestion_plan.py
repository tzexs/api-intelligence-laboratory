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
the screen -- the same rule a sync's references follow.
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
from lab.projects.model import SavedRequest
from lab.workbench.app import create_app

SEARCH = "post__api_1_search_civil_litigation"
DETAIL = "get__api_1_civil_lawsuit_civilLawsuitId"


@pytest.fixture
def client(root: Path) -> TestClient:
    (root / "corpus").mkdir(exist_ok=True)
    return TestClient(create_app(root))


def _project_with_requests(records: Records) -> None:
    """A project holding the two halves of the CasePortal chain."""
    projects_mod.create_project(records, "Civil lawsuits")
    projects_mod.create_request(records, "civil-lawsuits", SavedRequest(
        id="pending", name="Search", api_id="case_portal", endpoint_id=SEARCH,
        parameters={"PageSize": 20},
    ))
    projects_mod.create_request(records, "civil-lawsuits", SavedRequest(
        id="pending", name="Detail", api_id="case_portal", endpoint_id=DETAIL,
    ))


def _chain(**over) -> Plan:
    """Search once; fetch the detail of every case the search returned."""
    fields = {
        "id": "pending", "name": "Lawsuits and their details",
        "steps": (
            Step(id="search", kind="request", runs="search"),
            Step(
                id="detail", kind="request", runs="detail",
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
            Step(id="search", kind="request", runs="search",
                 bindings=(Binding(into="x", from_step="detail", path="$.id"),)),
            Step(id="detail", kind="request", runs="detail"),
        ))


def test_a_binding_from_itself_or_from_nowhere_is_refused():
    with pytest.raises(ValueError, match="from its own output"):
        Plan(id="p", name="P", steps=(
            Step(id="only", kind="request", runs="search",
                 bindings=(Binding(into="x", from_step="only", path="$.id"),)),
        ))
    with pytest.raises(ValueError, match="is not a step of this plan"):
        Plan(id="p", name="P", steps=(
            Step(id="only", kind="request", runs="search",
                 bindings=(Binding(into="x", from_step="ghost", path="$.id"),)),
        ))


def test_the_first_step_has_nothing_to_loop_over():
    with pytest.raises(ValueError, match="is first and loops over"):
        Plan(id="p", name="P", steps=(
            Step(id="search", kind="request", runs="search", for_each="$.responseData[]"),
        ))


def test_a_path_is_a_normalised_record_path_or_nothing():
    """The notation ``plan.record_path`` already uses, and no other."""
    with pytest.raises(ValueError, match="not a normalised record path"):
        Binding(into="x", from_step="s", path="responseData.civilLawsuitId")
    with pytest.raises(ValueError, match="not a normalised record path"):
        Step(id="s", kind="request", runs="r", for_each="data[]")


def test_two_steps_cannot_share_a_name_and_a_parameter_takes_one_value():
    with pytest.raises(ValueError, match="two steps are called 'a'"):
        Plan(id="p", name="P", steps=(
            Step(id="a", kind="request", runs="r"), Step(id="a", kind="request", runs="r"),
        ))
    with pytest.raises(ValueError, match="binds 'x' twice"):
        Step(id="b", kind="request", runs="r", bindings=(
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
    _project_with_requests(records)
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
            ("search", 0, "request"), ("detail", 1, "request")]
        # The key is what the step says; the id is what the database resolved.
        assert all(r.saved_request_id is not None for r in rows)
        assert all(r.dataset_id is None and r.connection_id is None for r in rows)


def test_a_step_naming_an_absent_target_is_refused_at_write_time(root: Path):
    records = Records.local(root)
    _project_with_requests(records)
    with pytest.raises(projects_mod.ProjectError, match="'nope', which is not in this project"):
        ingestion.create_ingestion_plan(records, "civil-lawsuits", _chain(steps=(
            Step(id="search", kind="request", runs="nope"),)))
    with pytest.raises(projects_mod.ProjectError, match="dataset 'ghost', which does not exist"):
        ingestion.create_ingestion_plan(records, "civil-lawsuits", _chain(steps=(
            Step(id="rows", kind="dataset", runs="ghost"),)))
    with pytest.raises(projects_mod.ProjectError, match="writes to 'nowhere', which is not"):
        ingestion.create_ingestion_plan(records, "civil-lawsuits", _chain(steps=(
            Step(id="out", kind="write", runs="nowhere"),)))


def test_an_update_replaces_the_steps_and_is_recorded(root: Path):
    records = Records.local(root)
    _project_with_requests(records)
    created = ingestion.create_ingestion_plan(records, "civil-lawsuits", _chain())

    shorter = created.touched(steps=(Step(id="search", kind="request", runs="search"),))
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
    _project_with_requests(records)
    ingestion.create_ingestion_plan(records, "civil-lawsuits", _chain())
    projects_mod.delete_project(records, "civil-lawsuits")
    with records.session() as session:
        for model in (IngestionPlan, IngestionStep, StepBinding):
            assert session.execute(select(func.count()).select_from(model)).scalar_one() == 0


def test_a_target_deleted_afterwards_is_a_state_not_a_lost_plan(root: Path, client: TestClient):
    """The picture shows a line ending in nothing; nobody's plan disappears."""
    records = Records.local(root)
    _project_with_requests(records)
    ingestion.create_ingestion_plan(records, "civil-lawsuits", _chain())
    projects_mod.delete_request(records, "civil-lawsuits", "detail")

    detail = client.get("/api/projects/civil-lawsuits").json()
    (plan,) = detail["ingestion_plans"]
    search, missing = plan["steps"]
    assert search["runs"]["state"] == "ok"
    assert search["runs"]["endpoint_id"] == SEARCH
    assert missing["runs"] == {
        "kind": "request", "key": "detail", "state": "missing",
        "detail": "no saved request 'detail' in this project",
    }
    assert missing["loops"] is True


def test_a_plan_exports_beside_the_syncs(root: Path):
    records = Records.local(root)
    _project_with_requests(records)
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
            {"id": "search", "kind": "request", "runs": "search"},
            {"id": "detail", "kind": "request", "runs": "detail",
             "for_each": "$.responseData[]",
             "bindings": [{"into": "civilLawsuitId", "from_step": "search",
                           "path": "$.responseData[].civilLawsuitId"}]},
        ],
    }


def test_the_routes_write_read_and_delete_a_plan(client: TestClient, root: Path):
    _project_with_requests(Records.local(root))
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
    _project_with_requests(Records.local(root))
    bad = {**_payload(), "steps": [
        {"id": "search", "kind": "request", "runs": "search",
         "bindings": [{"into": "x", "from_step": "detail", "path": "$.id"}]},
        {"id": "detail", "kind": "request", "runs": "detail"},
    ]}
    response = client.post("/api/projects/civil-lawsuits/ingestion-plans", json=bad)
    assert response.status_code >= 400
    assert "a binding reads from an earlier step only" in response.text
    assert "Value error" not in response.text


def test_a_write_step_may_only_name_a_destination_of_its_project(client: TestClient, root: Path):
    records = Records.local(root)
    _project_with_requests(records)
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
