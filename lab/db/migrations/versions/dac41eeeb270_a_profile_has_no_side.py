"""a profile has no side

Revision ID: dac41eeeb270
Revises: b8d4f0a2c6e1
Create Date: 2026-09-14 12:00:00.000000

Proposal 0018 stage 1. ``auth_profile.category`` said which side a profile
authenticated -- ``source``, ``destination`` or ``both`` -- from the time a
warehouse reached its password through a profile. A connection names its own
reference now, nothing on the destination side reads a profile, and a value
that can never answer no enforces nothing. The column goes rather than
narrowing to the two values that could not disagree.

No row is lost: a profile that said ``destination`` is a profile, and is
offered exactly where every profile already was. The downgrade puts the column
back as ``both``, which is what every row would have said once nothing chose
otherwise.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = 'dac41eeeb270'
down_revision: str | Sequence[str] | None = 'b8d4f0a2c6e1'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    with op.batch_alter_table('auth_profile', schema=None) as batch_op:
        batch_op.drop_column('category')


def downgrade() -> None:
    """Downgrade schema."""
    with op.batch_alter_table('auth_profile', schema=None) as batch_op:
        batch_op.add_column(sa.Column(
            'category', sa.String(length=16), nullable=False, server_default='both',
        ))
