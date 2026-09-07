"""the store: its listings, who holds them, and when a confirmation was sent

Revision ID: 79111c75b4e1
Revises: c05c5e53138e
Create Date: 2026-09-07 10:00:00.000000

Two tables and one column.

``store_listing`` is what the Store offers: a curated catalog's rows, and the
corpus APIs the team has vouched for, in one table so they can be searched and
held the same way. ``library_entry`` is who holds which -- the first table in
this schema whose rows are the record rather than a mirror of a file, because a
holding is about a person and a listing and neither is a file. Neither table
carries ``workspace_id``: the Store crosses organisations (Proposal 0005), and a
person's library follows the person. So neither gets a row-security policy,
and ``WORKSPACE_SCOPED`` is unchanged.

``email_verification.sent_at`` records whether the confirmation email actually
left. On a machine with no SMTP the link is shown on the page instead, and "we
emailed you" and "we showed you a link" have to stay distinguishable.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = '79111c75b4e1'
down_revision: str | Sequence[str] | None = 'c05c5e53138e'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table('store_listing',
    sa.Column('listing_key', sa.String(length=120), nullable=False),
    sa.Column('name', sa.Text(), nullable=False),
    sa.Column('provider', sa.Text(), nullable=True),
    sa.Column('region', sa.String(length=80), nullable=True),
    sa.Column('category', sa.Text(), nullable=True),
    sa.Column('url', sa.Text(), nullable=True),
    sa.Column('documentation_url', sa.Text(), nullable=True),
    sa.Column('auth', sa.String(length=40), nullable=True),
    sa.Column('pricing', sa.String(length=40), nullable=True),
    sa.Column('rate_limit', sa.Text(), nullable=True),
    sa.Column('protocol', sa.String(length=40), nullable=True),
    sa.Column('formats', sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), 'postgresql'), nullable=True),
    sa.Column('pagination', sa.String(length=40), nullable=True),
    sa.Column('webhooks', sa.Boolean(), nullable=True),
    sa.Column('streaming', sa.Boolean(), nullable=True),
    sa.Column('suggested_project', sa.Text(), nullable=True),
    sa.Column('difficulty', sa.Text(), nullable=True),
    sa.Column('difficulty_level', sa.Integer(), nullable=True),
    sa.Column('notes', sa.Text(), nullable=True),
    sa.Column('source', sa.String(length=16), nullable=False),
    sa.Column('catalog', sa.String(length=120), nullable=True),
    sa.Column('api_key', sa.String(length=80), nullable=True),
    sa.Column('published', sa.Boolean(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('id', sa.BigInteger().with_variant(sa.Integer(), 'sqlite'), autoincrement=True, nullable=False),
    sa.CheckConstraint("source in ('catalog', 'corpus')", name='ck_store_listing_source'),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('api_key', name='uq_store_listing_api_key'),
    sa.UniqueConstraint('listing_key')
    )
    with op.batch_alter_table('store_listing', schema=None) as batch_op:
        batch_op.create_index('ix_store_listing_category', ['category'], unique=False)
        batch_op.create_index('ix_store_listing_region', ['region'], unique=False)
        batch_op.create_index('ix_store_listing_source', ['source', 'published'], unique=False)

    op.create_table('library_entry',
    sa.Column('listing_id', sa.BigInteger().with_variant(sa.Integer(), 'sqlite'), nullable=False),
    sa.Column('user_id', sa.BigInteger().with_variant(sa.Integer(), 'sqlite'), nullable=True),
    sa.Column('holder_key', sa.String(length=80), nullable=True),
    sa.Column('origin', sa.String(length=16), nullable=False),
    sa.Column('added_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('id', sa.BigInteger().with_variant(sa.Integer(), 'sqlite'), autoincrement=True, nullable=False),
    sa.CheckConstraint("origin in ('store', 'project', 'owner', 'file')", name='ck_library_entry_origin'),
    sa.ForeignKeyConstraint(['listing_id'], ['store_listing.id'], name='fk_library_entry_listing', ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['user_id'], ['app_user.id'], name='fk_library_entry_user', ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('holder_key', 'listing_id', name='uq_library_entry_holder')
    )
    with op.batch_alter_table('library_entry', schema=None) as batch_op:
        batch_op.create_index('ix_library_entry_holder', ['holder_key'], unique=False)

    with op.batch_alter_table('email_verification', schema=None) as batch_op:
        batch_op.add_column(sa.Column('sent_at', sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    """Downgrade schema."""
    with op.batch_alter_table('email_verification', schema=None) as batch_op:
        batch_op.drop_column('sent_at')

    with op.batch_alter_table('library_entry', schema=None) as batch_op:
        batch_op.drop_index('ix_library_entry_holder')

    op.drop_table('library_entry')
    with op.batch_alter_table('store_listing', schema=None) as batch_op:
        batch_op.drop_index('ix_store_listing_source')
        batch_op.drop_index('ix_store_listing_region')
        batch_op.drop_index('ix_store_listing_category')

    op.drop_table('store_listing')
