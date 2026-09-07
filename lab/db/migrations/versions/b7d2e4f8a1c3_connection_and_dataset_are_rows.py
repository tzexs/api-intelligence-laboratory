"""connection and dataset are rows

Revision ID: b7d2e4f8a1c3
Revises: 4d312f65b5bf
Create Date: 2026-09-07 21:30:00.000000

Proposal 0013, which is Proposal 0010 step 1. ``connection`` and ``dataset``
stop being a mirror of ``connections/*.yaml`` and ``datasets/*.yaml`` and
become the record.

Three things the file carried and the mirror never copied arrive on
``connection``: ``description``, ``notes`` and ``updated_at``. ``dataset``
gains ``notes`` and ``updated_at`` for the same reason, and ``workspace_id``
because a record is queried by tenant: "every dataset in the workspace"
starts at this table, and the isolation policy filters on the column rather
than through a join. ``dataset`` joins WORKSPACE_SCOPED, so on PostgreSQL it
gets the policy every other scoped table has. The foreign key to
``connection`` keeps its cascade: deleting a connection deletes its datasets,
the owner's decision.

Existing rows are filled from their connection before the new columns are
made required, so a database the mirror wrote is a record from the moment
this runs and nothing has to be re-read from a file.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = 'b7d2e4f8a1c3'
down_revision: str | Sequence[str] | None = '4d312f65b5bf'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

BIG = sa.BigInteger().with_variant(sa.Integer(), 'sqlite')
STAMP = sa.DateTime(timezone=True)


def upgrade() -> None:
    """Upgrade schema."""
    with op.batch_alter_table('connection', schema=None) as batch_op:
        batch_op.add_column(sa.Column('description', sa.Text(), nullable=True))
        batch_op.add_column(sa.Column('notes', sa.Text(), nullable=True))
        batch_op.add_column(sa.Column('updated_at', STAMP, nullable=True))
    op.execute("UPDATE connection SET updated_at = created_at WHERE updated_at IS NULL")
    with op.batch_alter_table('connection', schema=None) as batch_op:
        batch_op.alter_column('updated_at', existing_type=STAMP, nullable=False)

    with op.batch_alter_table('dataset', schema=None) as batch_op:
        batch_op.add_column(sa.Column('workspace_id', BIG, nullable=True))
        batch_op.add_column(sa.Column('notes', sa.Text(), nullable=True))
        batch_op.add_column(sa.Column('updated_at', STAMP, nullable=True))
    op.execute(
        "UPDATE dataset SET "
        "workspace_id = (SELECT workspace_id FROM connection "
        "                WHERE connection.id = dataset.connection_id), "
        "updated_at = created_at"
    )
    with op.batch_alter_table('dataset', schema=None) as batch_op:
        batch_op.drop_constraint('uq_dataset_key', type_='unique')
        batch_op.alter_column('workspace_id', existing_type=BIG, nullable=False)
        batch_op.alter_column('updated_at', existing_type=STAMP, nullable=False)
        batch_op.create_foreign_key(
            'fk_dataset_workspace_id', 'workspace', ['workspace_id'], ['id'],
            ondelete='CASCADE',
        )
        batch_op.create_unique_constraint('uq_dataset_key', ['workspace_id', 'dataset_key'])

    # `dataset` joined WORKSPACE_SCOPED, so it needs the policy every other
    # scoped table has -- the same statements `apply_row_level_security`
    # issues, spelled out here because a migration must not import the models.
    if op.get_bind().dialect.name == "postgresql":
        op.execute("ALTER TABLE dataset ENABLE ROW LEVEL SECURITY")
        op.execute("ALTER TABLE dataset FORCE ROW LEVEL SECURITY")
        op.execute("DROP POLICY IF EXISTS dataset_isolation ON dataset")
        op.execute(
            "CREATE POLICY dataset_isolation ON dataset USING "
            "(workspace_id = NULLIF(current_setting('app.workspace_id', true), '')"
            "::bigint)"
        )


def downgrade() -> None:
    """Downgrade schema."""
    if op.get_bind().dialect.name == "postgresql":
        op.execute("DROP POLICY IF EXISTS dataset_isolation ON dataset")
        op.execute("ALTER TABLE dataset NO FORCE ROW LEVEL SECURITY")
        op.execute("ALTER TABLE dataset DISABLE ROW LEVEL SECURITY")

    with op.batch_alter_table('dataset', schema=None) as batch_op:
        batch_op.drop_constraint('uq_dataset_key', type_='unique')
        batch_op.drop_constraint('fk_dataset_workspace_id', type_='foreignkey')
        batch_op.create_unique_constraint('uq_dataset_key', ['connection_id', 'dataset_key'])
        batch_op.drop_column('updated_at')
        batch_op.drop_column('notes')
        batch_op.drop_column('workspace_id')

    with op.batch_alter_table('connection', schema=None) as batch_op:
        batch_op.drop_column('updated_at')
        batch_op.drop_column('notes')
        batch_op.drop_column('description')
