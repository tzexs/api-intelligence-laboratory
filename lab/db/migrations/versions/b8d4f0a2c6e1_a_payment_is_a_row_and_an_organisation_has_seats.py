"""a payment is a row, and an organisation has seats

Revision ID: b8d4f0a2c6e1
Revises: a7c3e9f1b5d2
Create Date: 2026-09-09 03:10:00.000000

Proposal 0017 §2. The bridge between "somebody paid" and "run the
provisioning that already exists, with a seat limit".

``payment`` is a platform row: the organisation it buys may not exist yet,
because provisioning is what ``paid`` triggers, so it is keyed by the slug
bought and the address that bought it. ``organisation.seat_limit`` is what
the plan bought -- members plus live invitations, across the organisation's
workspaces -- and is NULL for every organisation that exists when this runs,
which means no limit, which is what they had.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = 'b8d4f0a2c6e1'
down_revision: str | Sequence[str] | None = 'a7c3e9f1b5d2'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

ID = sa.BigInteger().with_variant(sa.Integer(), 'sqlite')
STAMP = sa.DateTime(timezone=True)


def upgrade() -> None:
    """Upgrade schema."""
    with op.batch_alter_table('organisation', schema=None) as batch_op:
        batch_op.add_column(sa.Column('seat_limit', sa.Integer(), nullable=True))

    op.create_table('payment',
    sa.Column('organisation_slug', sa.String(length=80), nullable=False),
    sa.Column('owner_email', sa.String(length=320), nullable=False),
    sa.Column('plan_key', sa.String(length=40), nullable=False),
    sa.Column('amount_cents', sa.Integer(), nullable=False),
    sa.Column('currency', sa.String(length=3), nullable=False),
    sa.Column('seat_limit', sa.Integer(), nullable=False),
    sa.Column('status', sa.String(length=16), nullable=False),
    sa.Column('provider', sa.String(length=40), nullable=False),
    sa.Column('provider_ref', sa.Text(), nullable=True),
    sa.Column('created_at', STAMP, nullable=False),
    sa.Column('paid_at', STAMP, nullable=True),
    sa.Column('organisation_id', ID, nullable=True),
    sa.Column('id', ID, autoincrement=True, nullable=False),
    sa.CheckConstraint("status in ('pending', 'paid')", name='ck_payment_status'),
    sa.ForeignKeyConstraint(['organisation_id'], ['organisation.id'], ondelete='SET NULL'),
    sa.PrimaryKeyConstraint('id')
    )


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_table('payment')
    with op.batch_alter_table('organisation', schema=None) as batch_op:
        batch_op.drop_column('seat_limit')
