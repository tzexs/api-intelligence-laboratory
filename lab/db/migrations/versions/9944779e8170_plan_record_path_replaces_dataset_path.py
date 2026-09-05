"""plan.record_path replaces dataset_path

The word "dataset" meant two unrelated things in this schema: a saved SQL query
(the ``dataset`` table) and the JSON path inside an API response where the
records live (``plan.dataset_path``). One rename of a nullable text column
removes the collision. Proposal 0007, question 4.

Revision ID: 9944779e8170
Revises: 3380578a8b2a
Create Date: 2026-09-06

"""
from collections.abc import Sequence

from alembic import op

# revision identifiers, used by Alembic.
revision: str = '9944779e8170'
down_revision: str | Sequence[str] | None = '3380578a8b2a'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Rename the column. Batch mode so SQLite, which cannot rename in place
    on every version, rewrites the table; PostgreSQL renames in place."""
    with op.batch_alter_table('plan', schema=None) as batch_op:
        batch_op.alter_column('dataset_path', new_column_name='record_path')


def downgrade() -> None:
    """The same rename, backwards."""
    with op.batch_alter_table('plan', schema=None) as batch_op:
        batch_op.alter_column('record_path', new_column_name='dataset_path')
