"""a typed password is held, sealed

Revision ID: 3e7b84796603
Revises: dac41eeeb270
Create Date: 2026-09-14 16:00:00.000000

Proposal 0018 §3.4, stage 2. A password typed on a connection form is not a
field on the connection -- no model here has one -- but a row of its own:
ciphertext, and the reference of the key that sealed it. The connection names
the row by reference, ``held:connection/<id>``, exactly as it would name an
environment variable or a vault entry, and the row goes with the connection.

The key is never in this database. A backup restored without it holds
ciphertext nobody can open, which the product reports as *unresolved* and
names, rather than as a missing password.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = '3e7b84796603'
down_revision: str | Sequence[str] | None = 'dac41eeeb270'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

ID = sa.BigInteger().with_variant(sa.Integer(), 'sqlite')
STAMP = sa.DateTime(timezone=True)


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table('held_secret',
    sa.Column('workspace_id', ID, nullable=False),
    sa.Column('path', sa.String(length=200), nullable=False),
    sa.Column('connection_id', ID, nullable=True),
    sa.Column('ciphertext', sa.Text(), nullable=False),
    sa.Column('key_ref', sa.Text(), nullable=False),
    sa.Column('created_at', STAMP, nullable=False),
    sa.Column('updated_at', STAMP, nullable=False),
    sa.Column('created_by_id', ID, nullable=True),
    sa.Column('updated_by_id', ID, nullable=True),
    sa.Column('id', ID, autoincrement=True, nullable=False),
    sa.ForeignKeyConstraint(['connection_id'], ['connection.id'], ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['created_by_id'], ['app_user.id'], ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['updated_by_id'], ['app_user.id'], ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['workspace_id'], ['workspace.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('workspace_id', 'path', name='uq_held_secret_path')
    )

    # `held_secret` joins WORKSPACE_SCOPED, so it needs the policy every other
    # scoped table has -- the same statements `apply_row_level_security`
    # issues, spelled out here because a migration must not import the models.
    if op.get_bind().dialect.name == "postgresql":
        op.execute("ALTER TABLE held_secret ENABLE ROW LEVEL SECURITY")
        op.execute("ALTER TABLE held_secret FORCE ROW LEVEL SECURITY")
        op.execute("DROP POLICY IF EXISTS held_secret_isolation ON held_secret")
        op.execute(
            "CREATE POLICY held_secret_isolation ON held_secret USING "
            "(workspace_id = NULLIF(current_setting('app.workspace_id', true), '')"
            "::bigint)"
        )


def downgrade() -> None:
    """Downgrade schema."""
    if op.get_bind().dialect.name == "postgresql":
        op.execute("DROP POLICY IF EXISTS held_secret_isolation ON held_secret")
    op.drop_table('held_secret')
