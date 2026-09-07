"""a listing is a candidate until the owner says otherwise

Revision ID: 5b0c3e7d2a41
Revises: 79111c75b4e1
Create Date: 2026-09-07 14:00:00.000000

The Store's entry criterion changed: an API is offered when it is ready to
call and the application's owner has approved it. So a catalog row is a
candidate -- ``published`` off until then -- and carries what preparing it
found: where its OpenAPI document is, whether the search succeeded, and the
basis on which its authentication, protocol, pagination, formats, webhooks and
streaming cells were filled. ``declined_at`` and ``review_note`` record the
owner's decision not to offer one, as a state rather than a deletion.

Every catalog row already in a database was seeded before any owner looked at
it, so the data step turns ``published`` off for those and only those.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = '5b0c3e7d2a41'
down_revision: str | Sequence[str] | None = '79111c75b4e1'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    with op.batch_alter_table('store_listing', schema=None) as batch_op:
        batch_op.add_column(sa.Column('spec_url', sa.Text(), nullable=True))
        batch_op.add_column(sa.Column('preparation', sa.String(length=16), nullable=True))
        batch_op.add_column(sa.Column('preparation_note', sa.Text(), nullable=True))
        batch_op.add_column(sa.Column('prepared_at', sa.DateTime(timezone=True), nullable=True))
        batch_op.add_column(sa.Column('basis', sa.String(length=16), nullable=True))
        batch_op.add_column(sa.Column('declined_at', sa.DateTime(timezone=True), nullable=True))
        batch_op.add_column(sa.Column('review_note', sa.Text(), nullable=True))
        batch_op.create_check_constraint(
            'ck_store_listing_preparation',
            "preparation is null or preparation in ('found', 'not_found', 'error')",
        )
        batch_op.create_check_constraint(
            'ck_store_listing_basis',
            "basis is null or basis in ('documented', 'heuristic')",
        )

    # --- hand-written from here -------------------------------------------
    # A catalog row nobody has approved is not on the shelf. Every one in a
    # database at this revision was seeded before approval existed.
    op.execute(
        sa.text("UPDATE store_listing SET published = :off WHERE source = 'catalog'")
        .bindparams(off=False)
    )


def downgrade() -> None:
    """Downgrade schema."""
    with op.batch_alter_table('store_listing', schema=None) as batch_op:
        batch_op.drop_constraint('ck_store_listing_basis', type_='check')
        batch_op.drop_constraint('ck_store_listing_preparation', type_='check')
        batch_op.drop_column('review_note')
        batch_op.drop_column('declined_at')
        batch_op.drop_column('basis')
        batch_op.drop_column('prepared_at')
        batch_op.drop_column('preparation_note')
        batch_op.drop_column('preparation')
        batch_op.drop_column('spec_url')
