"""an ingestion plan is an ordered list of steps

Revision ID: a7c3e9f1b5d2
Revises: e5a1c7b93d64
Create Date: 2026-09-09 01:30:00.000000

Proposal 0015, stage 1. Three tables and no interface.

``plan`` already exists and is a sync: one source, one destination, one
record path, one call. It keeps its name here until it is renamed in a change
of its own. What this revision adds is the thing the owner calls an ingestion
plan -- a container of ordered steps, where a step runs something the project
already holds, a later step may run once per record of the one before it, and
a binding carries a field of one step's output into a parameter of another's.

Nothing is copied. A step names a saved request, a dataset or a connection by
key, with the resolved id beside it going NULL when the named thing leaves --
the same pair every reference in this schema has carried since d9f3c6e2b481.
Position is the graph: a binding may only read from a step with a smaller
position, so a plan cannot be cyclic by construction. There is no run, no
schedule and no resolution in these rows; 0015 §6 puts those in later stages.

Nothing exists to fill, so nothing is filled.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = 'a7c3e9f1b5d2'
down_revision: str | Sequence[str] | None = 'e5a1c7b93d64'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

ID = sa.BigInteger().with_variant(sa.Integer(), 'sqlite')
STAMP = sa.DateTime(timezone=True)


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table('ingestion_plan',
    sa.Column('created_by_id', ID, nullable=True),
    sa.Column('updated_by_id', ID, nullable=True),
    sa.Column('project_id', ID, nullable=False),
    sa.Column('plan_key', sa.String(length=120), nullable=False),
    sa.Column('name', sa.Text(), nullable=False),
    sa.Column('description', sa.Text(), nullable=True),
    sa.Column('notes', sa.Text(), nullable=True),
    sa.Column('created_at', STAMP, nullable=False),
    sa.Column('updated_at', STAMP, nullable=False),
    sa.Column('id', ID, autoincrement=True, nullable=False),
    sa.ForeignKeyConstraint(['created_by_id'], ['app_user.id'], ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['updated_by_id'], ['app_user.id'], ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['project_id'], ['project.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('project_id', 'plan_key', name='uq_ingestion_plan_key')
    )

    op.create_table('ingestion_step',
    sa.Column('plan_id', ID, nullable=False),
    sa.Column('step_key', sa.String(length=80), nullable=False),
    sa.Column('position', sa.Integer(), nullable=False),
    sa.Column('kind', sa.String(length=16), nullable=False),
    sa.Column('runs_key', sa.String(length=120), nullable=False),
    sa.Column('saved_request_id', ID, nullable=True),
    sa.Column('dataset_id', ID, nullable=True),
    sa.Column('connection_id', ID, nullable=True),
    sa.Column('for_each', sa.Text(), nullable=True),
    sa.Column('note', sa.Text(), nullable=True),
    sa.Column('id', ID, autoincrement=True, nullable=False),
    sa.CheckConstraint("kind in ('request', 'dataset', 'write')", name='ck_ingestion_step_kind'),
    sa.ForeignKeyConstraint(['plan_id'], ['ingestion_plan.id'], ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['saved_request_id'], ['saved_request.id'], ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['dataset_id'], ['dataset.id'], ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['connection_id'], ['connection.id'], ondelete='SET NULL'),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('plan_id', 'step_key', name='uq_ingestion_step_key'),
    sa.UniqueConstraint('plan_id', 'position', name='uq_ingestion_step_position')
    )

    op.create_table('step_binding',
    sa.Column('step_id', ID, nullable=False),
    sa.Column('into_parameter', sa.String(length=120), nullable=False),
    sa.Column('from_step_key', sa.String(length=80), nullable=False),
    sa.Column('path', sa.Text(), nullable=False),
    sa.Column('note', sa.Text(), nullable=True),
    sa.Column('id', ID, autoincrement=True, nullable=False),
    sa.ForeignKeyConstraint(['step_id'], ['ingestion_step.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('step_id', 'into_parameter', name='uq_step_binding_into')
    )


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_table('step_binding')
    op.drop_table('ingestion_step')
    op.drop_table('ingestion_plan')
