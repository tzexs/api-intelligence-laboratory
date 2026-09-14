"""a sync is a call that lands

Revision ID: 1541d6ab67e4
Revises: 02f30fd8f45b
Create Date: 2026-09-14 12:00:00.000000

Proposal 0019 §3.1 and §6 stage 1: the saved request and the sync were two
halves of one act -- *call this, with these values, and put the records there*
-- kept as two rows, ``saved_request`` and ``plan``. One row now, ``sync``.

``plan`` is renamed ``sync`` and takes every column ``saved_request`` had.
Each sync copies the values of the request it pointed at. A request no sync
pointed at becomes a draft sync -- the call with no destination chosen --
under the request's own key. A request two syncs shared is copied into both;
a task step that pointed at the request points at the first of those syncs by
key (0019 §7.1). A sync whose request was already gone had no call left to
make: it is written to ``change_event`` as a deletion, with its fields, and
dropped rather than kept as a row that could never run.

``ingestion_step.saved_request_id`` becomes ``sync_id``, and a step of kind
``request`` is a step of kind ``sync``. ``run.saved_request_key`` and
``run.plan_key`` -- the call a run was made from, and the sync a queued run
should execute -- named one thing after this, so they are one column,
``sync_key``. Then ``saved_request`` goes.

The downgrade restores both shapes: one ``saved_request`` per sync, under the
sync's key, and ``plan`` pointing at it.
"""

from collections.abc import Sequence
from datetime import UTC, datetime

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = '1541d6ab67e4'
down_revision: str | Sequence[str] | None = '02f30fd8f45b'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

ID = sa.BigInteger().with_variant(sa.Integer(), 'sqlite')
STAMP = sa.DateTime(timezone=True)
JSON = sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), 'postgresql')

#: The columns a call has. Copied request -> sync on the way up, and sync ->
#: request on the way down, so one list.
CALL_COLUMNS = (
    "api_key", "endpoint_key", "endpoint_id", "target_key", "connection_key",
    "connection_id", "parameters", "headers", "accept", "body", "date_window",
    "experiments", "experiment_config",
)

# Typed, lightweight table objects rather than raw SQL, so timestamps and JSON
# go through SQLAlchemy's own type processing on both databases. A migration
# must not import the models; these are the columns it uses.
SAVED_REQUEST = sa.table(
    "saved_request",
    sa.column("id", ID), sa.column("project_id", ID),
    sa.column("request_key", sa.String), sa.column("name", sa.Text),
    sa.column("description", sa.Text),
    sa.column("api_key", sa.String), sa.column("endpoint_key", sa.String),
    sa.column("endpoint_id", ID), sa.column("target_key", sa.String),
    sa.column("connection_key", sa.String), sa.column("connection_id", ID),
    sa.column("parameters", JSON), sa.column("headers", JSON),
    sa.column("accept", sa.String), sa.column("body", JSON),
    sa.column("date_window", JSON), sa.column("experiments", JSON),
    sa.column("experiment_config", JSON),
    sa.column("created_by_id", ID), sa.column("updated_by_id", ID),
    sa.column("created_at", STAMP), sa.column("updated_at", STAMP),
)
SYNC = sa.table(
    "sync",
    sa.column("id", ID), sa.column("project_id", ID),
    sa.column("sync_key", sa.String), sa.column("name", sa.Text),
    sa.column("description", sa.Text),
    sa.column("saved_request_key", sa.String), sa.column("saved_request_id", ID),
    sa.column("api_key", sa.String), sa.column("endpoint_key", sa.String),
    sa.column("endpoint_id", ID), sa.column("target_key", sa.String),
    sa.column("connection_key", sa.String), sa.column("connection_id", ID),
    sa.column("parameters", JSON), sa.column("headers", JSON),
    sa.column("accept", sa.String), sa.column("body", JSON),
    sa.column("date_window", JSON), sa.column("experiments", JSON),
    sa.column("experiment_config", JSON),
    sa.column("destination_key", sa.String), sa.column("destination_id", ID),
    sa.column("record_path", sa.Text), sa.column("destination_table", sa.Text),
    sa.column("notes", sa.Text),
    sa.column("created_by_id", ID), sa.column("updated_by_id", ID),
    sa.column("created_at", STAMP), sa.column("updated_at", STAMP),
)
#: The same table under its old name, for the way down.
PLAN = sa.table(
    "plan",
    sa.column("id", ID), sa.column("project_id", ID),
    sa.column("plan_key", sa.String), sa.column("name", sa.Text),
    sa.column("description", sa.Text),
    sa.column("saved_request_key", sa.String), sa.column("saved_request_id", ID),
    sa.column("api_key", sa.String), sa.column("endpoint_key", sa.String),
    sa.column("endpoint_id", ID), sa.column("target_key", sa.String),
    sa.column("connection_key", sa.String), sa.column("connection_id", ID),
    sa.column("parameters", JSON), sa.column("headers", JSON),
    sa.column("accept", sa.String), sa.column("body", JSON),
    sa.column("date_window", JSON), sa.column("experiments", JSON),
    sa.column("experiment_config", JSON),
    sa.column("created_by_id", ID), sa.column("updated_by_id", ID),
    sa.column("created_at", STAMP), sa.column("updated_at", STAMP),
)
STEP = sa.table(
    "ingestion_step",
    sa.column("id", ID), sa.column("plan_id", ID), sa.column("kind", sa.String),
    sa.column("runs_key", sa.String), sa.column("sync_id", ID),
    sa.column("saved_request_id", ID),
)
INGESTION_PLAN = sa.table("ingestion_plan", sa.column("id", ID), sa.column("project_id", ID))
RUN = sa.table(
    "run",
    sa.column("id", ID), sa.column("sync_key", sa.String),
    sa.column("plan_key", sa.String), sa.column("saved_request_key", sa.String),
)
PROJECT = sa.table("project", sa.column("id", ID), sa.column("workspace_id", ID))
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


def _free_key(base: str, taken: set[str]) -> str:
    """``base``, or ``base-2``, ``base-3``… Never a key already in use."""
    if base not in taken:
        return base
    for n in range(2, 1000):
        candidate = f"{base}-{n}"
        if candidate not in taken:
            return candidate
    raise RuntimeError(f"could not derive a free sync key from {base!r}")


def _log_deletion(bind: sa.Connection, *, workspace_id: int, object_type: str,
                  object_id: int, object_key: str, fields: dict, now: datetime) -> None:
    """What the interface would have written had somebody deleted it there."""
    from lab.db.telemetry import classify  # noqa: PLC0415

    made = bind.execute(CHANGE_EVENT.insert().values(
        workspace_id=workspace_id, actor_user_id=None, actor_agent_id=None,
        actor_key=None, object_type=object_type, object_id=object_id,
        object_key=object_key, action="deleted", at=now,
    ))
    event_id = made.inserted_primary_key[0] if made.inserted_primary_key else None
    if event_id is None:
        event_id = bind.execute(
            sa.select(sa.func.max(CHANGE_EVENT.c.id)).where(
                CHANGE_EVENT.c.object_key == object_key,
                CHANGE_EVENT.c.object_type == object_type,
            )
        ).scalar()
    for field, value in fields.items():
        value_class, text, digest = classify(field, value)
        bind.execute(CHANGE_FIELD.insert().values(
            event_id=event_id, field=field, value_class=value_class,
            from_value=text, to_value=None, from_hash=digest, to_hash=None,
        ))


def upgrade() -> None:
    """Upgrade schema."""
    bind = op.get_bind()
    now = datetime.now(UTC)

    # 1. The sync table, under its name, with room for the call.
    op.rename_table('plan', 'sync')
    with op.batch_alter_table('sync', schema=None) as batch_op:
        batch_op.alter_column('plan_key', new_column_name='sync_key')
        batch_op.drop_constraint('uq_plan_key', type_='unique')
        batch_op.add_column(sa.Column('api_key', sa.String(length=80), nullable=True))
        batch_op.add_column(sa.Column('endpoint_key', sa.String(length=160), nullable=True))
        batch_op.add_column(sa.Column('endpoint_id', ID, nullable=True))
        batch_op.add_column(sa.Column('target_key', sa.String(length=80), nullable=True))
        batch_op.add_column(sa.Column('connection_key', sa.String(length=80), nullable=True))
        batch_op.add_column(sa.Column('connection_id', ID, nullable=True))
        batch_op.add_column(sa.Column('parameters', JSON, nullable=True))
        batch_op.add_column(sa.Column('headers', JSON, nullable=True))
        batch_op.add_column(sa.Column('accept', sa.String(length=120), nullable=True))
        batch_op.add_column(sa.Column('body', JSON, nullable=True))
        batch_op.add_column(sa.Column('date_window', JSON, nullable=True))
        batch_op.add_column(sa.Column('experiments', JSON, nullable=True))
        batch_op.add_column(sa.Column('experiment_config', JSON, nullable=True))
        batch_op.create_foreign_key(
            'fk_sync_endpoint_id', 'endpoint', ['endpoint_id'], ['id'], ondelete='SET NULL'
        )
        batch_op.create_foreign_key(
            'fk_sync_connection_id', 'connection', ['connection_id'], ['id'],
            ondelete='SET NULL',
        )
    # A batch of its own: SQLite rewrites the table per batch, and a unique
    # constraint over a column renamed in the same batch was left behind.
    with op.batch_alter_table('sync', schema=None) as batch_op:
        batch_op.create_unique_constraint('uq_sync_key', ['project_id', 'sync_key'])

    # 2. Every sync takes its request's call; every request without a sync
    #    becomes a draft sync; a sync with no request left is logged and dropped.
    requests = bind.execute(sa.select(SAVED_REQUEST)).mappings().all()
    by_key = {(r["project_id"], r["request_key"]): r for r in requests}
    syncs = bind.execute(
        sa.select(SYNC).order_by(SYNC.c.project_id, SYNC.c.sync_key)
    ).mappings().all()
    taken: dict[int, set[str]] = {}
    for sync in syncs:
        taken.setdefault(sync["project_id"], set()).add(sync["sync_key"])

    #: (project_id, request_key) -> the sync key a step naming the request
    #: should name instead: the first sync that took the call, by key.
    step_target: dict[tuple[int, str], str] = {}
    for sync in syncs:
        request = by_key.get((sync["project_id"], sync["saved_request_key"]))
        if request is None:
            workspace_id = bind.execute(
                sa.select(PROJECT.c.workspace_id).where(PROJECT.c.id == sync["project_id"])
            ).scalar()
            _log_deletion(
                bind, workspace_id=workspace_id, object_type="sync",
                object_id=sync["id"], object_key=sync["sync_key"], now=now,
                fields={
                    "id": sync["sync_key"], "name": sync["name"],
                    "description": sync["description"],
                    "saved_request_id": sync["saved_request_key"],
                    "destination_id": sync["destination_key"],
                    "record_path": sync["record_path"],
                    "destination_table": sync["destination_table"],
                    "notes": sync["notes"],
                },
            )
            bind.execute(SYNC.delete().where(SYNC.c.id == sync["id"]))
            continue
        bind.execute(
            SYNC.update().where(SYNC.c.id == sync["id"])
            .values({column: request[column] for column in CALL_COLUMNS})
        )
        step_target.setdefault((sync["project_id"], request["request_key"]), sync["sync_key"])

    for request in requests:
        at = (request["project_id"], request["request_key"])
        if at in step_target:
            continue
        keys = taken.setdefault(request["project_id"], set())
        key = _free_key(request["request_key"], keys)
        keys.add(key)
        bind.execute(SYNC.insert().values(
            project_id=request["project_id"], sync_key=key, name=request["name"],
            description=request["description"],
            saved_request_key=request["request_key"], saved_request_id=request["id"],
            destination_key=None, destination_id=None, record_path=None,
            destination_table=None, notes=None,
            created_by_id=request["created_by_id"], updated_by_id=request["updated_by_id"],
            created_at=request["created_at"] or now, updated_at=request["updated_at"] or now,
            **{column: request[column] for column in CALL_COLUMNS},
        ))
        step_target[at] = key

    with op.batch_alter_table('sync', schema=None) as batch_op:
        batch_op.alter_column('api_key', existing_type=sa.String(length=80), nullable=False)
        batch_op.alter_column(
            'endpoint_key', existing_type=sa.String(length=160), nullable=False
        )
        batch_op.drop_column('saved_request_id')
        batch_op.drop_column('saved_request_key')

    # 3. A step that ran a request runs a sync.
    with op.batch_alter_table('ingestion_step', schema=None) as batch_op:
        batch_op.drop_constraint('ck_ingestion_step_kind', type_='check')
        batch_op.drop_column('saved_request_id')
        batch_op.add_column(sa.Column('sync_id', ID, nullable=True))
        batch_op.create_foreign_key(
            'fk_ingestion_step_sync_id', 'sync', ['sync_id'], ['id'], ondelete='SET NULL'
        )
    steps = bind.execute(
        sa.select(STEP.c.id, STEP.c.runs_key, INGESTION_PLAN.c.project_id)
        .select_from(STEP.join(INGESTION_PLAN, INGESTION_PLAN.c.id == STEP.c.plan_id))
        .where(STEP.c.kind == "request")
    ).mappings().all()
    for step in steps:
        key = step_target.get((step["project_id"], step["runs_key"]), step["runs_key"])
        sync_id = bind.execute(
            sa.select(SYNC.c.id).where(
                SYNC.c.project_id == step["project_id"], SYNC.c.sync_key == key
            )
        ).scalar()
        bind.execute(
            STEP.update().where(STEP.c.id == step["id"])
            .values(kind="sync", runs_key=key, sync_id=sync_id)
        )
    with op.batch_alter_table('ingestion_step', schema=None) as batch_op:
        batch_op.create_check_constraint(
            'ck_ingestion_step_kind', "kind in ('sync', 'dataset', 'write')"
        )

    # 4. One key on a run for the sync it is from or for.
    with op.batch_alter_table('run', schema=None) as batch_op:
        batch_op.add_column(sa.Column('sync_key', sa.String(length=120), nullable=True))
    bind.execute(
        RUN.update().values(sync_key=sa.func.coalesce(RUN.c.plan_key, RUN.c.saved_request_key))
    )
    with op.batch_alter_table('run', schema=None) as batch_op:
        batch_op.drop_column('plan_key')
        batch_op.drop_column('saved_request_key')

    # 5. The half that is now inside the other.
    op.drop_table('saved_request')


def downgrade() -> None:
    """Downgrade schema."""
    bind = op.get_bind()
    now = datetime.now(UTC)

    op.create_table('saved_request',
    sa.Column('project_id', ID, nullable=False),
    sa.Column('endpoint_id', ID, nullable=True),
    sa.Column('request_key', sa.String(length=120), nullable=False),
    sa.Column('name', sa.Text(), nullable=False),
    sa.Column('description', sa.Text(), nullable=True),
    sa.Column('api_key', sa.String(length=80), nullable=False),
    sa.Column('endpoint_key', sa.String(length=160), nullable=False),
    sa.Column('target_key', sa.String(length=80), nullable=True),
    sa.Column('connection_key', sa.String(length=80), nullable=True),
    sa.Column('connection_id', ID, nullable=True),
    sa.Column('parameters', JSON, nullable=True),
    sa.Column('headers', JSON, nullable=True),
    sa.Column('accept', sa.String(length=120), nullable=True),
    sa.Column('body', JSON, nullable=True),
    sa.Column('date_window', JSON, nullable=True),
    sa.Column('experiments', JSON, nullable=True),
    sa.Column('experiment_config', JSON, nullable=True),
    sa.Column('created_at', STAMP, nullable=False),
    sa.Column('updated_at', STAMP, nullable=False),
    sa.Column('created_by_id', ID, nullable=True),
    sa.Column('updated_by_id', ID, nullable=True),
    sa.Column('id', ID, autoincrement=True, nullable=False),
    sa.ForeignKeyConstraint(['connection_id'], ['connection.id'], ondelete='SET NULL',
                            name='fk_saved_request_connection_id'),
    sa.ForeignKeyConstraint(['endpoint_id'], ['endpoint.id'], ondelete='SET NULL',
                            name='fk_saved_request_endpoint_id'),
    sa.ForeignKeyConstraint(['project_id'], ['project.id'], ondelete='CASCADE',
                            name='fk_saved_request_project_id'),
    sa.ForeignKeyConstraint(['created_by_id'], ['app_user.id'], ondelete='SET NULL',
                            name='fk_saved_request_created_by_id'),
    sa.ForeignKeyConstraint(['updated_by_id'], ['app_user.id'], ondelete='SET NULL',
                            name='fk_saved_request_updated_by_id'),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('project_id', 'request_key', name='uq_saved_request_key')
    )

    # The sync table back under its old name, pointing at a request per sync.
    op.rename_table('sync', 'plan')
    with op.batch_alter_table('plan', schema=None) as batch_op:
        batch_op.alter_column('sync_key', new_column_name='plan_key')
        batch_op.drop_constraint('uq_sync_key', type_='unique')
        batch_op.add_column(sa.Column('saved_request_key', sa.String(length=120), nullable=True))
        batch_op.add_column(sa.Column('saved_request_id', ID, nullable=True))
        batch_op.create_foreign_key(
            'fk_plan_saved_request_id', 'saved_request', ['saved_request_id'], ['id'],
            ondelete='SET NULL',
        )
    with op.batch_alter_table('plan', schema=None) as batch_op:
        batch_op.create_unique_constraint('uq_plan_key', ['project_id', 'plan_key'])

    plans = bind.execute(sa.select(PLAN)).mappings().all()
    for plan in plans:
        bind.execute(SAVED_REQUEST.insert().values(
            project_id=plan["project_id"], request_key=plan["plan_key"],
            name=plan["name"], description=plan["description"],
            created_by_id=plan["created_by_id"], updated_by_id=plan["updated_by_id"],
            created_at=plan["created_at"] or now, updated_at=plan["updated_at"] or now,
            **{column: plan[column] for column in CALL_COLUMNS},
        ))
        request_id = bind.execute(
            sa.select(SAVED_REQUEST.c.id).where(
                SAVED_REQUEST.c.project_id == plan["project_id"],
                SAVED_REQUEST.c.request_key == plan["plan_key"],
            )
        ).scalar()
        bind.execute(
            PLAN.update().where(PLAN.c.id == plan["id"])
            .values(saved_request_key=plan["plan_key"], saved_request_id=request_id)
        )

    with op.batch_alter_table('plan', schema=None) as batch_op:
        batch_op.alter_column(
            'saved_request_key', existing_type=sa.String(length=120), nullable=False
        )
        batch_op.drop_constraint('fk_sync_connection_id', type_='foreignkey')
        batch_op.drop_constraint('fk_sync_endpoint_id', type_='foreignkey')
        for column in reversed(CALL_COLUMNS):
            batch_op.drop_column(column)

    # Steps point at requests again, by the same key.
    with op.batch_alter_table('ingestion_step', schema=None) as batch_op:
        batch_op.drop_constraint('ck_ingestion_step_kind', type_='check')
        batch_op.drop_constraint('fk_ingestion_step_sync_id', type_='foreignkey')
        batch_op.drop_column('sync_id')
        batch_op.add_column(sa.Column('saved_request_id', ID, nullable=True))
        batch_op.create_foreign_key(
            'fk_ingestion_step_saved_request_id', 'saved_request',
            ['saved_request_id'], ['id'], ondelete='SET NULL',
        )
    steps = bind.execute(
        sa.select(STEP.c.id, STEP.c.runs_key, INGESTION_PLAN.c.project_id)
        .select_from(STEP.join(INGESTION_PLAN, INGESTION_PLAN.c.id == STEP.c.plan_id))
        .where(STEP.c.kind == "sync")
    ).mappings().all()
    for step in steps:
        request_id = bind.execute(
            sa.select(SAVED_REQUEST.c.id).where(
                SAVED_REQUEST.c.project_id == step["project_id"],
                SAVED_REQUEST.c.request_key == step["runs_key"],
            )
        ).scalar()
        bind.execute(
            STEP.update().where(STEP.c.id == step["id"])
            .values(kind="request", saved_request_id=request_id)
        )
    with op.batch_alter_table('ingestion_step', schema=None) as batch_op:
        batch_op.create_check_constraint(
            'ck_ingestion_step_kind', "kind in ('request', 'dataset', 'write')"
        )

    # Two keys on a run again. What was one thing is written to both.
    with op.batch_alter_table('run', schema=None) as batch_op:
        batch_op.add_column(sa.Column('saved_request_key', sa.String(length=120), nullable=True))
        batch_op.add_column(sa.Column('plan_key', sa.String(length=120), nullable=True))
    bind.execute(RUN.update().values(plan_key=RUN.c.sync_key, saved_request_key=RUN.c.sync_key))
    with op.batch_alter_table('run', schema=None) as batch_op:
        batch_op.drop_column('sync_key')
