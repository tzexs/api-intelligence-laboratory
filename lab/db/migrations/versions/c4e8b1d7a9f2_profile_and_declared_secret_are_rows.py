"""profile and declared secret are rows

Revision ID: c4e8b1d7a9f2
Revises: b7d2e4f8a1c3
Create Date: 2026-09-07 23:10:00.000000

Proposal 0013, which is Proposal 0010 step 2. ``auth_profile`` and the
declared half of ``secret_ref`` stop being a mirror of ``profiles/*.yaml``
and ``secrets/*.yaml`` and become the record.

``auth_profile`` gains what the file said and the mirror never copied: the
description, the parameter and scheme a header or query profile carries, the
OAuth scopes, the tags and notes, ``updated_at`` -- and two strings beside the
two foreign keys it already had. ``secret_ref`` and ``bound_api_key`` are what
the profile *says*; ``secret_ref_id`` and ``bound_api_id`` are resolved from
them at write time and may be NULL when the thing named is not a row yet.

``secret_ref`` was one row per reference anything named, with a ``name`` when
somebody had declared it. It still is; a declaration is now the same row
with ``secret_key`` set, plus the description, tags, notes and ``updated_at``
the file carried. A reference merely seen keeps ``secret_key`` NULL, which is
what makes "declared" one predicate rather than a second table.

Existing rows are filled from what they reference before anything is made
required, so a database the mirror wrote is a record from the moment this
runs.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = 'c4e8b1d7a9f2'
down_revision: str | Sequence[str] | None = 'b7d2e4f8a1c3'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

STAMP = sa.DateTime(timezone=True)
JSON = sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), 'postgresql')


def upgrade() -> None:
    """Upgrade schema."""
    with op.batch_alter_table('auth_profile', schema=None) as batch_op:
        batch_op.add_column(sa.Column('description', sa.Text(), nullable=True))
        batch_op.add_column(sa.Column('parameter', sa.Text(), nullable=True))
        batch_op.add_column(sa.Column('scheme', sa.String(length=40), nullable=True))
        batch_op.add_column(sa.Column('scopes', JSON, nullable=True))
        batch_op.add_column(sa.Column('secret_ref', sa.Text(), nullable=True))
        batch_op.add_column(sa.Column('bound_api_key', sa.String(length=80), nullable=True))
        batch_op.add_column(sa.Column('tags', JSON, nullable=True))
        batch_op.add_column(sa.Column('notes', sa.Text(), nullable=True))
        batch_op.add_column(sa.Column('updated_at', STAMP, nullable=True))
    op.execute(
        "UPDATE auth_profile SET "
        "scheme = 'Bearer', "
        "updated_at = created_at, "
        "secret_ref = (SELECT reference FROM secret_ref "
        "              WHERE secret_ref.id = auth_profile.secret_ref_id), "
        "bound_api_key = (SELECT api_key FROM api WHERE api.id = auth_profile.bound_api_id)"
    )
    with op.batch_alter_table('auth_profile', schema=None) as batch_op:
        batch_op.alter_column('scheme', existing_type=sa.String(length=40), nullable=False)
        batch_op.alter_column('updated_at', existing_type=STAMP, nullable=False)

    with op.batch_alter_table('secret_ref', schema=None) as batch_op:
        batch_op.add_column(sa.Column('secret_key', sa.String(length=80), nullable=True))
        batch_op.add_column(sa.Column('description', sa.Text(), nullable=True))
        batch_op.add_column(sa.Column('tags', JSON, nullable=True))
        batch_op.add_column(sa.Column('notes', sa.Text(), nullable=True))
        batch_op.add_column(sa.Column('updated_at', STAMP, nullable=True))
        batch_op.create_unique_constraint('uq_secret_key', ['workspace_id', 'secret_key'])


def downgrade() -> None:
    """Downgrade schema."""
    with op.batch_alter_table('secret_ref', schema=None) as batch_op:
        batch_op.drop_constraint('uq_secret_key', type_='unique')
        batch_op.drop_column('updated_at')
        batch_op.drop_column('notes')
        batch_op.drop_column('tags')
        batch_op.drop_column('description')
        batch_op.drop_column('secret_key')

    with op.batch_alter_table('auth_profile', schema=None) as batch_op:
        batch_op.drop_column('updated_at')
        batch_op.drop_column('notes')
        batch_op.drop_column('tags')
        batch_op.drop_column('bound_api_key')
        batch_op.drop_column('secret_ref')
        batch_op.drop_column('scopes')
        batch_op.drop_column('scheme')
        batch_op.drop_column('parameter')
        batch_op.drop_column('description')
