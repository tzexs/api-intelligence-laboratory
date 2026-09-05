"""drop the document table nothing wrote to

``document`` was designed for uploading API documentation before the API exists
(Proposal 0010, step 4) and created two revisions ago. Nothing has written a row
since, nothing reads one, and a table with no writer is a promise in the schema
rather than a design — the design is in the proposal, where it belongs. It comes
back with the upload path. Decided 2026-09-06.

Revision ID: c05c5e53138e
Revises: 9944779e8170
Create Date: 2026-09-06

"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = 'c05c5e53138e'
down_revision: str | Sequence[str] | None = '9944779e8170'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Drop it. The policy goes with the table; said explicitly anyway."""
    if op.get_bind().dialect.name == "postgresql":
        op.execute("DROP POLICY IF EXISTS document_isolation ON document")
    op.drop_table('document')


def downgrade() -> None:
    """Recreate it as c1720939f464 did, row-level security included."""
    op.create_table('document',
    sa.Column('workspace_id', sa.BigInteger().with_variant(sa.Integer(), 'sqlite'), nullable=False),
    sa.Column('api_id', sa.BigInteger().with_variant(sa.Integer(), 'sqlite'), nullable=True),
    sa.Column('filename', sa.Text(), nullable=False),
    sa.Column('content_type', sa.String(length=120), nullable=True),
    sa.Column('byte_length', sa.Integer(), nullable=True),
    sa.Column('sha256', sa.String(length=64), nullable=False),
    sa.Column('storage_key', sa.Text(), nullable=False),
    sa.Column('uploaded_by_id', sa.BigInteger().with_variant(sa.Integer(), 'sqlite'), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('id', sa.BigInteger().with_variant(sa.Integer(), 'sqlite'), autoincrement=True, nullable=False),
    sa.ForeignKeyConstraint(['api_id'], ['api.id'], ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['uploaded_by_id'], ['app_user.id'], ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['workspace_id'], ['workspace.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('workspace_id', 'sha256', name='uq_document_sha')
    )
    if op.get_bind().dialect.name == "postgresql":
        op.execute("ALTER TABLE document ENABLE ROW LEVEL SECURITY")
        op.execute("ALTER TABLE document FORCE ROW LEVEL SECURITY")
        op.execute("DROP POLICY IF EXISTS document_isolation ON document")
        op.execute(
            "CREATE POLICY document_isolation ON document USING "
            "(workspace_id = NULLIF(current_setting('app.workspace_id', true), '')"
            "::bigint)"
        )
