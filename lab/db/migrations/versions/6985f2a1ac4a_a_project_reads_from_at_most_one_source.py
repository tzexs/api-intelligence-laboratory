"""a project reads from at most one source

Revision ID: 6985f2a1ac4a
Revises: 4e830842f081
Create Date: 2026-09-15 01:00:00.000000

Proposal 0018 §3.3, stage 4. A project writes to one destination and reads
from at most one source connection. The destination side needs no schema
change: the narrowing is a refusal to add a second, and a project that
already references two keeps both, rendered as a state to resolve. The
source side is new: ``project.source_connection_key`` is what the project
says, ``source_connection_id`` what the database resolved it to, exactly as
a saved request names the connection it calls through.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = '6985f2a1ac4a'
down_revision: str | Sequence[str] | None = '4e830842f081'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

ID = sa.BigInteger().with_variant(sa.Integer(), 'sqlite')


def upgrade() -> None:
    """Upgrade schema."""
    with op.batch_alter_table('project', schema=None) as batch_op:
        batch_op.add_column(sa.Column('source_connection_key', sa.String(length=80), nullable=True))
        batch_op.add_column(sa.Column('source_connection_id', ID, nullable=True))
        batch_op.create_foreign_key(
            'fk_project_source_connection_id', 'connection', ['source_connection_id'], ['id'],
            ondelete='SET NULL',
        )


def downgrade() -> None:
    """Downgrade schema."""
    with op.batch_alter_table('project', schema=None) as batch_op:
        batch_op.drop_constraint('fk_project_source_connection_id', type_='foreignkey')
        batch_op.drop_column('source_connection_id')
        batch_op.drop_column('source_connection_key')
