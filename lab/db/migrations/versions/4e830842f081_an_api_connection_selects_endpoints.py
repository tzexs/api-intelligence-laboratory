"""an api connection selects endpoints, and a request calls through one

Revision ID: 4e830842f081
Revises: 3e7b84796603
Create Date: 2026-09-14 19:00:00.000000

Proposal 0018 §3.1 and §3.2, stage 3. A connection gains a third kind,
``api``: an API in this workspace, the scheme its requests carry, and which
of its operations this credential is for. ``connection.endpoints`` is that
selection -- endpoint ids, NULL or empty meaning every operation -- and never
a copy of the endpoints, which the API still owns.

A saved request may call through one: ``saved_request.connection_key`` is
what the request says, ``connection_id`` what the database resolved it to,
exactly as ``auth_profile_key`` and ``auth_profile_id`` beside them. A
request names one or the other, never both.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = '4e830842f081'
down_revision: str | Sequence[str] | None = '3e7b84796603'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

ID = sa.BigInteger().with_variant(sa.Integer(), 'sqlite')
JSON = sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), 'postgresql')


def upgrade() -> None:
    """Upgrade schema."""
    with op.batch_alter_table('connection', schema=None) as batch_op:
        batch_op.add_column(sa.Column('endpoints', JSON, nullable=True))

    with op.batch_alter_table('saved_request', schema=None) as batch_op:
        batch_op.add_column(sa.Column('connection_key', sa.String(length=80), nullable=True))
        batch_op.add_column(sa.Column('connection_id', ID, nullable=True))
        batch_op.create_foreign_key(
            'fk_saved_request_connection_id', 'connection', ['connection_id'], ['id'],
            ondelete='SET NULL',
        )


def downgrade() -> None:
    """Downgrade schema."""
    with op.batch_alter_table('saved_request', schema=None) as batch_op:
        batch_op.drop_constraint('fk_saved_request_connection_id', type_='foreignkey')
        batch_op.drop_column('connection_id')
        batch_op.drop_column('connection_key')

    with op.batch_alter_table('connection', schema=None) as batch_op:
        batch_op.drop_column('endpoints')
