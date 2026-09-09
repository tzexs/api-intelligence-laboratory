"""The ingestion plan: an ordered list of steps, and the values that flow between them.

Proposal 0015, stage 1 -- the model and its rows, with no interface. What it
adds is precise, because §2 of that proposal measured it: a **binding** ("this
parameter of step B takes its value from that field of step A's output") and a
container that holds an ordered set of steps. Everything else a plan names is
already a row somewhere -- a saved request, a dataset, a connection -- and a
plan points at it rather than copying it.

A word about the word. ``lab.projects.model.IngestionPlan`` and the ``plan``
table are a *sync*: one source, one destination, one call, and the owner calls
it one. The proposal takes the name "ingestion plan" back for the thing here.
The sync keeps its class name and its ``/plans`` route until it is renamed in a
change of its own, so this module says "plan" and means the graph.

Three constraints are the design, and all three are enforced in the model so a
plan that violates them cannot be built, loaded or posted:

- **A binding reads from an earlier step only.** Earlier by position, not
  "any step", which is what makes the graph acyclic by construction rather
  than by a check.
- **``for_each`` is a record path in the previous step's output**, in the
  notation ``plan.record_path`` already uses, and the first step has no
  previous output to loop over.
- **No branching, no conditionals, no parallelism.** There is nowhere in the
  shape to put one.

What is deliberately absent: no schedule, no run, no resolution. This plan can
be created, read and edited. Saying what it would send is stage 4; sending it
is stage 5 and a proposal of its own.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from lab.core import paths as paths_mod
from lab.db.records import Records
from lab.projects.model import now, slugify
from lab.projects.registry import (
    EXPORT_ONLY,
    MAX_ID_LENGTH,
    ProjectError,
    _audited,
    _aware,
    _check_id,
    _connection_id,
    _dump,
    _find_request,
    _project_or_refuse,
    _unique_id,
    _write,
    project_dir,
)

#: Where an export puts them, beside ``requests/`` and ``plans/`` (the syncs).
INGESTION_PLANS_DIRNAME = "ingestion-plans"

REQUEST = "request"
DATASET = "dataset"
WRITE = "write"
StepKind = Literal["request", "dataset", "write"]

HEADER = f"""\
# An ingestion plan: ordered steps, and the values that flow between them.
#
{EXPORT_ONLY}
# Every step names something this project already holds -- a saved request, a
# dataset or a connection -- and copies nothing from it. `for_each` is a record
# path in the previous step's output; a binding carries a field of an earlier
# step's output into a parameter of this one. Earlier only: the order is the
# graph.
#
# There is no schedule and no run history. This plan is not executable.
"""


def _record_path(value: str) -> str:
    """A normalised record path, or a ``ValueError`` that says what it is not."""
    candidate = value.strip()
    paths_mod.segments(candidate)  # raises for anything not rooted at `$`
    return candidate


class Binding(BaseModel):
    """This parameter takes its value from that field of an earlier step's output.

    A field path out of a response somebody looked at, and nothing more. The
    moment it grew an expression it would be a language with no debugger
    (0015 §5), so it is a path.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    #: The parameter of this step the value lands in.
    into: str
    #: The step whose output is read. Must be earlier in the plan.
    from_step: str
    #: Where in that output, in ``lab.core.paths`` notation.
    path: str
    note: str | None = None

    @field_validator("into", "from_step")
    @classmethod
    def _named(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("a binding needs both a parameter and a step to read from")
        return value.strip()

    @field_validator("path")
    @classmethod
    def _normalised(cls, value: str) -> str:
        return _record_path(value)


class Step(BaseModel):
    """One step: what it runs, whether it loops, and what it takes from before."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    id: str
    kind: StepKind
    #: What it runs, by key: a saved request in this project, a dataset in this
    #: workspace, or a connection this project writes to. Which, is ``kind``.
    runs: str
    #: A record path in the previous step's output, or ``None`` to run once.
    for_each: str | None = None
    bindings: tuple[Binding, ...] = ()
    note: str | None = None

    @field_validator("id")
    @classmethod
    def _slug(cls, value: str) -> str:
        if not value or value != slugify(value) or len(value) > MAX_ID_LENGTH:
            raise ValueError(f"invalid step id {value!r}: a step id is a plain slug")
        return value

    @field_validator("runs")
    @classmethod
    def _runs_something(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("a step has to run something")
        return value.strip()

    @field_validator("for_each")
    @classmethod
    def _loop_path(cls, value: str | None) -> str | None:
        return None if value is None or not value.strip() else _record_path(value)

    @model_validator(mode="after")
    def _one_binding_per_parameter(self) -> Step:
        seen: set[str] = set()
        for binding in self.bindings:
            if binding.into in seen:
                raise ValueError(
                    f"step {self.id!r} binds {binding.into!r} twice; a parameter "
                    f"takes one value"
                )
            seen.add(binding.into)
        return self

    @property
    def loops(self) -> bool:
        return self.for_each is not None


class Plan(BaseModel):
    """An ordered list of steps. The order is the graph."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    id: str
    name: str
    description: str | None = None
    steps: tuple[Step, ...] = ()
    notes: str | None = None
    created_at: datetime = Field(default_factory=now)
    updated_at: datetime = Field(default_factory=now)

    @model_validator(mode="after")
    def _earlier_only(self) -> Plan:
        """The three rules of the module docstring, checked on every construction.

        Refused with the step named, because "invalid plan" sends somebody to
        read every step and the message already knows which one.
        """
        seen: list[str] = []
        for position, step in enumerate(self.steps):
            if step.id in seen:
                raise ValueError(f"two steps are called {step.id!r}")
            if step.for_each is not None and position == 0:
                raise ValueError(
                    f"step {step.id!r} is first and loops over {step.for_each!r}, but "
                    f"there is no previous step whose output it could loop over"
                )
            for binding in step.bindings:
                if binding.from_step == step.id:
                    raise ValueError(
                        f"step {step.id!r} binds {binding.into!r} from its own output"
                    )
                if binding.from_step not in seen:
                    later = any(s.id == binding.from_step for s in self.steps)
                    raise ValueError(
                        f"step {step.id!r} binds {binding.into!r} from "
                        f"{binding.from_step!r}, which "
                        + ("runs after it; a binding reads from an earlier step only"
                           if later else "is not a step of this plan")
                    )
            seen.append(step.id)
        return self

    def step(self, step_id: str) -> Step | None:
        for candidate in self.steps:
            if candidate.id == step_id:
                return candidate
        return None

    def touched(self, **updates: Any) -> Plan:
        return self.model_copy(update={**updates, "updated_at": now()})


# ---------------------------------------------------------------------------
# Rows
# ---------------------------------------------------------------------------


def _plan_model(row: Any) -> Plan:
    return Plan(
        id=row.plan_key,
        name=row.name,
        description=row.description,
        notes=row.notes,
        created_at=_aware(row.created_at),
        updated_at=_aware(row.updated_at),
        steps=tuple(
            Step(
                id=step.step_key,
                kind=step.kind,
                runs=step.runs_key,
                for_each=step.for_each,
                note=step.note,
                bindings=tuple(
                    Binding(
                        into=b.into_parameter, from_step=b.from_step_key,
                        path=b.path, note=b.note,
                    )
                    for b in step.bindings
                ),
            )
            for step in row.steps
        ),
    )


def _dataset_id(session: Any, workspace_id: int, key: str) -> int | None:
    from sqlalchemy import select  # noqa: PLC0415

    from lab.db.models import SourceDataset  # noqa: PLC0415

    return session.execute(
        select(SourceDataset.id).filter_by(workspace_id=workspace_id, dataset_key=key)
    ).scalar_one_or_none()


def _refuse_dangling(session: Any, workspace_id: int, project_row: Any, plan: Plan) -> None:
    """A step whose target does not exist is refused at write time.

    The same rule ``create_plan`` applies to a sync's source: a plan that names
    something absent could never resolve into anything, and accepting it moves
    the failure from the moment somebody can fix it to some later read. What
    *can* dangle is a target deleted afterwards -- that is a state to render.
    """
    for step in plan.steps:
        if step.kind == REQUEST and _find_request(session, project_row, step.runs) is None:
            raise ProjectError(
                f"step {step.id!r} runs saved request {step.runs!r}, which is not in "
                f"this project"
            )
        if step.kind == DATASET and _dataset_id(session, workspace_id, step.runs) is None:
            raise ProjectError(
                f"step {step.id!r} runs dataset {step.runs!r}, which does not exist"
            )
        if step.kind == WRITE and _connection_id(session, workspace_id, step.runs) is None:
            raise ProjectError(
                f"step {step.id!r} writes to {step.runs!r}, which is not a connection"
            )


def _apply(session: Any, workspace_id: int, row: Any, plan: Plan, project_row: Any) -> None:
    """Write a plan onto its row, replacing the steps wholesale.

    Steps are rebuilt rather than diffed. A plan is edited as one thing -- the
    panel of 0015 §4 saves a picture, not a step -- and a diff of ordered rows
    with unique positions is a source of constraint errors, not of savings.
    """
    from lab.db.models import IngestionStep, StepBinding  # noqa: PLC0415

    row.name = plan.name
    row.description = plan.description
    row.notes = plan.notes
    row.created_at = plan.created_at
    row.updated_at = plan.updated_at
    row.steps = []
    session.flush()
    for position, step in enumerate(plan.steps):
        source = _find_request(session, project_row, step.runs) if step.kind == REQUEST else None
        row.steps.append(IngestionStep(
            step_key=step.id,
            position=position,
            kind=step.kind,
            runs_key=step.runs,
            saved_request_id=getattr(source, "id", None),
            dataset_id=(
                _dataset_id(session, workspace_id, step.runs) if step.kind == DATASET else None
            ),
            connection_id=(
                _connection_id(session, workspace_id, step.runs) if step.kind == WRITE else None
            ),
            for_each=step.for_each,
            note=step.note,
            bindings=[
                StepBinding(
                    into_parameter=b.into, from_step_key=b.from_step, path=b.path, note=b.note
                )
                for b in step.bindings
            ],
        ))


def _find(session: Any, project_row: Any, key: str) -> Any:
    from sqlalchemy import select  # noqa: PLC0415

    from lab.db.models import IngestionPlan as Row  # noqa: PLC0415

    return session.execute(
        select(Row).filter_by(project_id=project_row.id, plan_key=key)
    ).scalar_one_or_none()


# ---------------------------------------------------------------------------
# Reading
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class LoadedIngestionPlans:
    """Plans, plus whatever could not be read. Empty errors, since rows."""

    plans: tuple[Plan, ...] = ()
    errors: tuple[str, ...] = ()


def load_ingestion_plans(records: Records, project_id: str) -> LoadedIngestionPlans:
    from sqlalchemy import select  # noqa: PLC0415

    from lab.db.models import IngestionPlan as Row  # noqa: PLC0415

    with records.session() as session:
        project = _project_or_refuse(session, records.workspace_id, project_id)
        rows = session.execute(
            select(Row).filter_by(project_id=project.id).order_by(Row.created_at, Row.plan_key)
        ).scalars().all()
        return LoadedIngestionPlans(plans=tuple(_plan_model(r) for r in rows))


def load_ingestion_plan(records: Records, project_id: str, plan_id: str) -> Plan:
    _check_id(plan_id, label="ingestion plan")
    with records.session() as session:
        project = _project_or_refuse(session, records.workspace_id, project_id)
        row = _find(session, project, plan_id)
        if row is None:
            raise ProjectError(f"project {project_id!r} has no ingestion plan {plan_id!r}")
        return _plan_model(row)


def dataset_exists(records: Records, key: str) -> bool:
    """Whether a dataset step's target is still there. For rendering a state."""
    with records.session() as session:
        return _dataset_id(session, records.workspace_id, key) is not None


# ---------------------------------------------------------------------------
# Writing
# ---------------------------------------------------------------------------


def create_ingestion_plan(
    records: Records, project_id: str, plan: Plan, *, actor_key: str | None = None
) -> Plan:
    """Persist a new plan, deriving a free id from its name.

    Suffixes rather than refusing, like a sync: two plans over the same search
    with different second steps are a normal thing to want, and they will often
    be named alike. Every step's target has to exist -- see ``_refuse_dangling``.
    """
    from sqlalchemy import select  # noqa: PLC0415

    from lab.db.audit import CREATED, record_change, resolve_user_id  # noqa: PLC0415
    from lab.db.models import IngestionPlan as Row  # noqa: PLC0415

    with records.session() as session:
        project = _project_or_refuse(session, records.workspace_id, project_id)
        _refuse_dangling(session, records.workspace_id, project, plan)
        taken = set(session.execute(
            select(Row.plan_key).filter_by(project_id=project.id)
        ).scalars())
        key = _check_id(
            _unique_id(slugify(plan.name)[:MAX_ID_LENGTH], taken), label="ingestion plan"
        )
        stored = plan.model_copy(update={"id": key})
        actor = resolve_user_id(session, actor_key)
        row = Row(
            project_id=project.id, plan_key=key,
            created_by_id=actor, updated_by_id=actor,
        )
        session.add(row)
        _apply(session, records.workspace_id, row, stored, project)
        session.flush()
        record_change(
            session, workspace_id=records.workspace_id, object_type="ingestion_plan",
            action=CREATED, actor_user_id=actor, actor_key=actor_key,
            object_id=row.id, object_key=f"{project_id}/{key}", after=_audited(stored),
        )
    return stored


def update_ingestion_plan(
    records: Records, project_id: str, plan: Plan, *, actor_key: str | None = None
) -> Plan:
    from lab.db.audit import (  # noqa: PLC0415
        UPDATED,
        changed_fields,
        record_change,
        resolve_user_id,
    )

    key = _check_id(plan.id, label="ingestion plan")
    with records.session() as session:
        project = _project_or_refuse(session, records.workspace_id, project_id)
        row = _find(session, project, key)
        if row is None:
            raise ProjectError(f"project {project_id!r} has no ingestion plan {key!r}")
        _refuse_dangling(session, records.workspace_id, project, plan)
        before = _audited(_plan_model(row))
        _apply(session, records.workspace_id, row, plan, project)
        actor = resolve_user_id(session, actor_key)
        row.updated_by_id = actor
        session.flush()
        after = _audited(plan)
        if changed_fields(before, after):
            record_change(
                session, workspace_id=records.workspace_id, object_type="ingestion_plan",
                action=UPDATED, actor_user_id=actor, actor_key=actor_key,
                object_id=row.id, object_key=f"{project_id}/{key}",
                before=before, after=after,
            )
    return plan


def delete_ingestion_plan(
    records: Records, project_id: str, plan_id: str, *, actor_key: str | None = None
) -> None:
    from lab.db.audit import DELETED, record_change, resolve_user_id  # noqa: PLC0415

    key = _check_id(plan_id, label="ingestion plan")
    with records.session() as session:
        project = _project_or_refuse(session, records.workspace_id, project_id)
        row = _find(session, project, key)
        if row is None:
            raise ProjectError(f"project {project_id!r} has no ingestion plan {key!r}")
        before = _audited(_plan_model(row))
        actor = resolve_user_id(session, actor_key)
        record_change(
            session, workspace_id=records.workspace_id, object_type="ingestion_plan",
            action=DELETED, actor_user_id=actor, actor_key=actor_key,
            object_id=row.id, object_key=f"{project_id}/{key}", before=before,
        )
        session.delete(row)
        session.flush()


# ---------------------------------------------------------------------------
# Export -- the escape hatch, in the shape the rest of the project tree has
# ---------------------------------------------------------------------------


def dump_ingestion_plan(plan: Plan) -> str:
    return _dump(HEADER, plan.model_dump(mode="python"))


def export_ingestion_plans(records: Records, root: Path, project_id: str) -> int:
    """Write a project's ingestion plans under its export directory. Nothing reads them back."""
    plans = load_ingestion_plans(records, project_id).plans
    for plan in plans:
        _write(
            project_dir(root, project_id) / INGESTION_PLANS_DIRNAME / f"{plan.id}.yaml",
            dump_ingestion_plan(plan),
        )
    return len(plans)


# ---------------------------------------------------------------------------
# The example: the CasePortal chain of Proposal 0017 §4
# ---------------------------------------------------------------------------

EXAMPLE_API = "case_portal"


def seed_case_portal(records: Records, project_id: str) -> Plan:
    """Two saved requests and one plan: search once, detail per record.

    Seeds into an existing project, so the button on the Ingestion Plan tab
    and ``bench db example-plan`` make the same thing. The API itself is not
    created here; a reference that dangles is a state the screen renders.
    """
    from lab.projects.model import SavedRequest  # noqa: PLC0415
    from lab.projects.registry import create_request  # noqa: PLC0415

    search = create_request(records, project_id, SavedRequest(
        id="pending", name="Search civil litigation",
        description="Step 1: one page of the search. The response carries "
                    "responseData[].civilLawsuitId, which step 2 loops over.",
        api_id=EXAMPLE_API, endpoint_id="post__api_1_search_civil_litigation",
        parameters={"Page": 1, "PageSize": 20, "SortBy": "FiledAt", "SortOrder": "desc"},
    ))
    detail = create_request(records, project_id, SavedRequest(
        id="pending", name="Civil lawsuit detail",
        description="Step 2: one case, by the id the search returned. The same id "
                    "also serves /docket-entries, /complaint-file and /trackers.",
        api_id=EXAMPLE_API, endpoint_id="get__api_1_civil_lawsuit_civilLawsuitId",
    ))
    return create_ingestion_plan(records, project_id, Plan(
        id="pending", name="Lawsuits and their details",
        description="Search once; fetch the detail of every case the page returned. "
                    "The search is itself paginated (meta.totalCount says when to "
                    "stop), and this plan loops the records of one page only. "
                    "Resolving this plan shows the shape of the whole pattern and one "
                    "real limit: step 1 is a POST that reads, and Forge API sends only "
                    "read methods to a production API.",
        steps=(
            Step(id="search", kind=REQUEST, runs=search.id,
                 note="runs once; pagination is a loop of its own"),
            Step(
                id="detail", kind=REQUEST, runs=detail.id,
                for_each="$.responseData[]",
                bindings=(Binding(
                    into="civilLawsuitId", from_step="search",
                    path="$.responseData[].civilLawsuitId",
                    note="the path is in the search's documented response",
                ),),
            ),
        ),
    ))


__all__ = [
    "EXAMPLE_API",
    "seed_case_portal",
    "DATASET",
    "HEADER",
    "INGESTION_PLANS_DIRNAME",
    "REQUEST",
    "WRITE",
    "Binding",
    "LoadedIngestionPlans",
    "Plan",
    "Step",
    "create_ingestion_plan",
    "dataset_exists",
    "delete_ingestion_plan",
    "dump_ingestion_plan",
    "export_ingestion_plans",
    "load_ingestion_plan",
    "load_ingestion_plans",
    "update_ingestion_plan",
]
