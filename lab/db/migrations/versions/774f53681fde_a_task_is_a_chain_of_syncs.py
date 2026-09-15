"""a task is a chain of syncs

Revision ID: 774f53681fde
Revises: 9f28e270bcd4
Create Date: 2026-09-15 00:00:00.000000

Proposal 0019 §3.2 and §6 stage 3. What Proposal 0015 built as the ingestion
plan -- an ordered list of steps with ``for_each`` and bindings -- is a
*task*: one chain inside the project's ingestion plan. ``ingestion_plan`` is
``task`` (``plan_key`` is ``task_key``) and ``ingestion_step`` is
``task_step`` (``plan_id`` is ``task_id``); ``step_binding`` keeps its
name and follows the rename.

Every sync writes (the owner's answer, 0019 §1): a sync step lands its
records in its own destination table, so there is nothing for a ``write``
step to say. Every step of that kind is written to ``change_event`` under
its task, with what it named, and dropped; the ``connection_id`` it used
goes with it, and the kind check allows ``sync`` and ``dataset``.

Also repaired here: a connection the stage-2 revision made for an API whose
key is not a slug (``nager_date``) got that key as its id, which the
registry refuses. Such a connection takes the slug, and every reference to
it -- a membership, a sync's call, a sync's destination -- follows.

The downgrade renames back and restores the column and the check; a dropped
write step is on the record, not in a row.
"""

import json
import re
from collections.abc import Sequence
from datetime import UTC, datetime

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = '774f53681fde'
down_revision: str | Sequence[str] | None = '9f28e270bcd4'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

ID = sa.BigInteger().with_variant(sa.Integer(), 'sqlite')
STAMP = sa.DateTime(timezone=True)

STEP = sa.table(
    "task_step",
    sa.column("id", ID), sa.column("task_id", ID), sa.column("step_key", sa.String),
    sa.column("position", sa.Integer), sa.column("kind", sa.String),
    sa.column("runs_key", sa.String), sa.column("for_each", sa.Text),
    sa.column("note", sa.Text),
)
TASK = sa.table(
    "task",
    sa.column("id", ID), sa.column("project_id", ID), sa.column("task_key", sa.String),
)
PROJECT = sa.table(
    "project", sa.column("id", ID), sa.column("workspace_id", ID),
    sa.column("project_key", sa.String),
)
CONNECTION = sa.table(
    "connection",
    sa.column("id", ID), sa.column("workspace_id", ID), sa.column("connection_key", sa.String),
)
PROJECT_API = sa.table(
    "project_api", sa.column("id", ID), sa.column("connection_key", sa.String),
    sa.column("connection_id", ID),
)
SYNC = sa.table(
    "sync", sa.column("id", ID), sa.column("connection_key", sa.String),
    sa.column("connection_id", ID), sa.column("destination_key", sa.String),
    sa.column("destination_id", ID),
)
CHANGE_EVENT = sa.table(
    "change_event",
    sa.column("id", ID), sa.column("workspace_id", ID),
    sa.column("actor_user_id", ID), sa.column("actor_agent_id", ID),
    sa.column("actor_key", sa.String), sa.column("object_type", sa.String),
    sa.column("object_id", ID), sa.column("object_key", sa.String),
    sa.column("action", sa.String), sa.column("at", STAMP),
)
CHANGE_FIELD = sa.table(
    "change_field",
    sa.column("event_id", ID), sa.column("field", sa.String),
    sa.column("value_class", sa.String), sa.column("from_value", sa.Text),
    sa.column("to_value", sa.Text), sa.column("from_hash", sa.LargeBinary),
    sa.column("to_hash", sa.LargeBinary),
)


def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", str(text).strip().lower()).strip("-") or "connection"


def _repair_connection_keys(bind: sa.Connection) -> None:
    """A connection id that is not a slug takes the slug; its references follow."""
    rows = bind.execute(
        sa.select(CONNECTION.c.id, CONNECTION.c.workspace_id, CONNECTION.c.connection_key)
    ).mappings().all()
    taken: dict[int, set[str]] = {}
    for row in rows:
        taken.setdefault(row["workspace_id"], set()).add(row["connection_key"])
    for row in rows:
        key = row["connection_key"]
        slug = _slug(key)
        if slug == key:
            continue
        keys = taken[row["workspace_id"]]
        candidate = slug
        n = 2
        while candidate in keys:
            candidate = f"{slug}-{n}"
            n += 1
        keys.add(candidate)
        bind.execute(
            CONNECTION.update().where(CONNECTION.c.id == row["id"]).values(connection_key=candidate)
        )
        bind.execute(
            PROJECT_API.update().where(PROJECT_API.c.connection_id == row["id"])
            .values(connection_key=candidate)
        )
        bind.execute(
            SYNC.update().where(SYNC.c.connection_id == row["id"]).values(connection_key=candidate)
        )
        bind.execute(
            SYNC.update().where(SYNC.c.destination_id == row["id"]).values(destination_key=candidate)
        )


def upgrade() -> None:
    """Upgrade schema."""
    bind = op.get_bind()
    now = datetime.now(UTC)

    _repair_connection_keys(bind)

    op.rename_table('ingestion_plan', 'task')
    with op.batch_alter_table('task', schema=None) as batch_op:
        batch_op.alter_column('plan_key', new_column_name='task_key')
        batch_op.drop_constraint('uq_ingestion_plan_key', type_='unique')
    with op.batch_alter_table('task', schema=None) as batch_op:
        batch_op.create_unique_constraint('uq_task_key', ['project_id', 'task_key'])

    op.rename_table('ingestion_step', 'task_step')
    with op.batch_alter_table('task_step', schema=None) as batch_op:
        batch_op.alter_column('plan_id', new_column_name='task_id')
        batch_op.drop_constraint('uq_ingestion_step_key', type_='unique')
        batch_op.drop_constraint('uq_ingestion_step_position', type_='unique')
        batch_op.drop_constraint('ck_ingestion_step_kind', type_='check')

    # A write step has nothing to say now that every sync writes. On the
    # record under its task -- the step it was, and what it named -- then gone.
    writes = bind.execute(
        sa.select(STEP.c.id, STEP.c.step_key, STEP.c.position, STEP.c.runs_key,
                  STEP.c.for_each, STEP.c.note, TASK.c.id.label("task_row"),
                  TASK.c.task_key, PROJECT.c.workspace_id, PROJECT.c.project_key)
        .select_from(
            STEP.join(TASK, TASK.c.id == STEP.c.task_id)
            .join(PROJECT, PROJECT.c.id == TASK.c.project_id)
        )
        .where(STEP.c.kind == "write")
    ).mappings().all()
    for step in writes:
        from lab.db.telemetry import classify  # noqa: PLC0415

        made = bind.execute(CHANGE_EVENT.insert().values(
            workspace_id=step["workspace_id"], actor_user_id=None, actor_agent_id=None,
            actor_key=None, object_type="task", object_id=step["task_row"],
            object_key=f"{step['project_key']}/{step['task_key']}", action="updated", at=now,
        ))
        event_id = made.inserted_primary_key[0] if made.inserted_primary_key else None
        if event_id is None:
            event_id = bind.execute(sa.select(sa.func.max(CHANGE_EVENT.c.id))).scalar()
        gone = json.dumps({
            "id": step["step_key"], "kind": "write", "runs": step["runs_key"],
            "position": step["position"], "for_each": step["for_each"], "note": step["note"],
        }, sort_keys=True)
        value_class, text, digest = classify("write_step", gone)
        bind.execute(CHANGE_FIELD.insert().values(
            event_id=event_id, field="write_step", value_class=value_class,
            from_value=text, to_value=None, from_hash=digest, to_hash=None,
        ))
        bind.execute(STEP.delete().where(STEP.c.id == step["id"]))

    with op.batch_alter_table('task_step', schema=None) as batch_op:
        batch_op.drop_column('connection_id')
    with op.batch_alter_table('task_step', schema=None) as batch_op:
        batch_op.create_unique_constraint('uq_task_step_key', ['task_id', 'step_key'])
        batch_op.create_unique_constraint('uq_task_step_position', ['task_id', 'position'])
        batch_op.create_check_constraint('ck_task_step_kind', "kind in ('sync', 'dataset')")


def downgrade() -> None:
    """Downgrade schema."""
    with op.batch_alter_table('task_step', schema=None) as batch_op:
        batch_op.drop_constraint('ck_task_step_kind', type_='check')
        batch_op.drop_constraint('uq_task_step_position', type_='unique')
        batch_op.drop_constraint('uq_task_step_key', type_='unique')
        batch_op.alter_column('task_id', new_column_name='plan_id')
        batch_op.add_column(sa.Column('connection_id', ID, nullable=True))
        batch_op.create_foreign_key(
            'fk_ingestion_step_connection_id', 'connection', ['connection_id'], ['id'],
            ondelete='SET NULL',
        )
    op.rename_table('task_step', 'ingestion_step')
    with op.batch_alter_table('ingestion_step', schema=None) as batch_op:
        batch_op.create_unique_constraint('uq_ingestion_step_key', ['plan_id', 'step_key'])
        batch_op.create_unique_constraint('uq_ingestion_step_position', ['plan_id', 'position'])
        batch_op.create_check_constraint(
            'ck_ingestion_step_kind', "kind in ('sync', 'dataset', 'write')"
        )

    with op.batch_alter_table('task', schema=None) as batch_op:
        batch_op.drop_constraint('uq_task_key', type_='unique')
        batch_op.alter_column('task_key', new_column_name='plan_key')
    op.rename_table('task', 'ingestion_plan')
    with op.batch_alter_table('ingestion_plan', schema=None) as batch_op:
        batch_op.create_unique_constraint('uq_ingestion_plan_key', ['project_id', 'plan_key'])
