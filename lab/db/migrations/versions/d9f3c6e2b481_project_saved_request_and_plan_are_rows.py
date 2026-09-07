"""project, saved request and plan are rows

Revision ID: d9f3c6e2b481
Revises: c4e8b1d7a9f2
Create Date: 2026-09-07 23:55:00.000000

Proposal 0013, which is Proposal 0010 step 3 -- the bulk of what a person
makes, and where "who changed this" is asked most often. Five tables stop
being a mirror of ``projects/<id>/`` and become the record.

What the files said and the mirror never copied: notes, on the project and on
each membership and destination reference; a saved request's description, the
target it pinned, its body, its date window and its experiment selection and
configuration; a plan's description, notes and ``updated_at``.

The pointers become strings beside their ids. ``saved_request.target_key``
and ``auth_profile_key``, ``plan.saved_request_key`` and ``destination_key``
are what the object *says*; the ids beside them are what the database could
resolve those to, and go NULL when the thing named leaves. Existing rows are
filled from the ids they already carry, so a database the mirror wrote is a
record from the moment this runs.

``project_api`` and ``project_destination`` gain the unique constraints they
never had. The mirror matched on those columns by query, which was enough for
one writer; a record needs the database to agree.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = 'd9f3c6e2b481'
down_revision: str | Sequence[str] | None = 'c4e8b1d7a9f2'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

STAMP = sa.DateTime(timezone=True)
JSON = sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), 'postgresql')

#: What a saved request selects when nothing was chosen. Spelled out rather
#: than imported: a migration must not depend on a constant the code may move.
DEFAULT_EXPERIMENTS = '["basic"]'


def upgrade() -> None:
    """Upgrade schema."""
    with op.batch_alter_table('project', schema=None) as batch_op:
        batch_op.add_column(sa.Column('notes', sa.Text(), nullable=True))

    with op.batch_alter_table('project_api', schema=None) as batch_op:
        batch_op.add_column(sa.Column('notes', sa.Text(), nullable=True))
        batch_op.create_unique_constraint('uq_project_api_key', ['project_id', 'api_key'])

    with op.batch_alter_table('project_destination', schema=None) as batch_op:
        batch_op.add_column(sa.Column('notes', sa.Text(), nullable=True))
        batch_op.create_unique_constraint(
            'uq_project_destination_key', ['project_id', 'destination_key']
        )

    with op.batch_alter_table('saved_request', schema=None) as batch_op:
        batch_op.add_column(sa.Column('description', sa.Text(), nullable=True))
        batch_op.add_column(sa.Column('target_key', sa.String(length=80), nullable=True))
        batch_op.add_column(
            sa.Column('auth_profile_key', sa.String(length=80), nullable=True)
        )
        batch_op.add_column(sa.Column('body', JSON, nullable=True))
        batch_op.add_column(sa.Column('date_window', JSON, nullable=True))
        batch_op.add_column(sa.Column('experiments', JSON, nullable=True))
        batch_op.add_column(sa.Column('experiment_config', JSON, nullable=True))
    op.execute(
        "UPDATE saved_request SET "
        f"experiments = '{DEFAULT_EXPERIMENTS}', "
        "auth_profile_key = (SELECT profile_key FROM auth_profile "
        "                    WHERE auth_profile.id = saved_request.auth_profile_id)"
    )

    with op.batch_alter_table('plan', schema=None) as batch_op:
        batch_op.add_column(sa.Column('description', sa.Text(), nullable=True))
        batch_op.add_column(
            sa.Column('saved_request_key', sa.String(length=120), nullable=True)
        )
        batch_op.add_column(
            sa.Column('destination_key', sa.String(length=80), nullable=True)
        )
        batch_op.add_column(sa.Column('notes', sa.Text(), nullable=True))
        batch_op.add_column(sa.Column('updated_at', STAMP, nullable=True))
    op.execute(
        "UPDATE plan SET "
        "updated_at = created_at, "
        "saved_request_key = coalesce("
        "    (SELECT request_key FROM saved_request "
        "     WHERE saved_request.id = plan.saved_request_id), ''), "
        "destination_key = (SELECT connection_key FROM connection "
        "                   WHERE connection.id = plan.destination_id)"
    )
    with op.batch_alter_table('plan', schema=None) as batch_op:
        batch_op.alter_column(
            'saved_request_key', existing_type=sa.String(length=120), nullable=False
        )
        batch_op.alter_column('updated_at', existing_type=STAMP, nullable=False)


def downgrade() -> None:
    """Downgrade schema."""
    with op.batch_alter_table('plan', schema=None) as batch_op:
        batch_op.drop_column('updated_at')
        batch_op.drop_column('notes')
        batch_op.drop_column('destination_key')
        batch_op.drop_column('saved_request_key')
        batch_op.drop_column('description')

    with op.batch_alter_table('saved_request', schema=None) as batch_op:
        batch_op.drop_column('experiment_config')
        batch_op.drop_column('experiments')
        batch_op.drop_column('date_window')
        batch_op.drop_column('body')
        batch_op.drop_column('auth_profile_key')
        batch_op.drop_column('target_key')
        batch_op.drop_column('description')

    with op.batch_alter_table('project_destination', schema=None) as batch_op:
        batch_op.drop_constraint('uq_project_destination_key', type_='unique')
        batch_op.drop_column('notes')

    with op.batch_alter_table('project_api', schema=None) as batch_op:
        batch_op.drop_constraint('uq_project_api_key', type_='unique')
        batch_op.drop_column('notes')

    with op.batch_alter_table('project', schema=None) as batch_op:
        batch_op.drop_column('notes')
