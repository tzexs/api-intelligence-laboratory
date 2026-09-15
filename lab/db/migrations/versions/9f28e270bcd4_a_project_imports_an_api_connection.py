"""a project imports an api connection, and a sync calls through one

Revision ID: 9f28e270bcd4
Revises: 1541d6ab67e4
Create Date: 2026-09-14 20:00:00.000000

Proposal 0019 §3.5 and §6 stage 2. A project's membership referenced an API;
a sync named that API and carried a credential only when somebody chose one
on the call's page. The first run made without that choice went out bare and
was refused with a 403. An API is a system reached with a credential, as a
warehouse is, so a membership references an **api connection** -- the API,
the scheme, the key, the operations -- and a sync calls through one.

``project_api`` gains ``connection_key`` and ``connection_id``. Every
membership takes the workspace's api connection for its API: the only one
when there is one, the first by key when there are several. When there is
none and the API declares no authentication, a connection of scheme ``none``
is made and named after the API, because there is nothing to get wrong. When
the API declares a key, the row does not say which header or parameter
carries it, so the membership is left without a connection -- a state the
screen renders, with the scheme prefilled for the person to finish -- rather
than a guess that would send the key in the wrong place. Every sync without
a connection takes its project's connection for its API.

The unique key moves from (project, api) to (project, connection): a project
may import two connections for one API. The downgrade keeps the first of
those by key and drops the columns.
"""

import re
from collections.abc import Sequence
from datetime import UTC, datetime

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = '9f28e270bcd4'
down_revision: str | Sequence[str] | None = '1541d6ab67e4'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

ID = sa.BigInteger().with_variant(sa.Integer(), 'sqlite')
STAMP = sa.DateTime(timezone=True)
JSON = sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), 'postgresql')

PROJECT_API = sa.table(
    "project_api",
    sa.column("id", ID), sa.column("project_id", ID), sa.column("api_key", sa.String),
    sa.column("connection_key", sa.String), sa.column("connection_id", ID),
)
PROJECT = sa.table("project", sa.column("id", ID), sa.column("workspace_id", ID))
API = sa.table(
    "api",
    sa.column("id", ID), sa.column("workspace_id", ID), sa.column("api_key", sa.String),
    sa.column("name", sa.Text), sa.column("auth_mode", sa.String),
)
CONNECTION = sa.table(
    "connection",
    sa.column("id", ID), sa.column("workspace_id", ID),
    sa.column("connection_key", sa.String), sa.column("name", sa.Text),
    sa.column("direction", sa.String), sa.column("type", sa.String),
    sa.column("config", JSON), sa.column("secret_ref", sa.Text),
    sa.column("endpoints", JSON), sa.column("description", sa.Text),
    sa.column("notes", sa.Text), sa.column("created_by_id", ID),
    sa.column("updated_by_id", ID), sa.column("created_at", STAMP),
    sa.column("updated_at", STAMP),
)
SYNC = sa.table(
    "sync",
    sa.column("id", ID), sa.column("project_id", ID), sa.column("api_key", sa.String),
    sa.column("connection_key", sa.String), sa.column("connection_id", ID),
)


def _slug(text: str) -> str:
    """The id a connection may have: what the registry derives from a name."""
    return re.sub(r"[^a-z0-9]+", "-", str(text).strip().lower()).strip("-") or "api"


def _free_key(base: str, taken: set[str]) -> str:
    base = _slug(base)
    if base not in taken:
        return base
    for n in range(2, 1000):
        candidate = f"{base}-{n}"
        if candidate not in taken:
            return candidate
    raise RuntimeError(f"could not derive a free connection key from {base!r}")


def _api_connections(bind: sa.Connection) -> dict[tuple[int, str], list[dict]]:
    """(workspace_id, api_key) -> the api connections for that API, by key."""
    by_api: dict[tuple[int, str], list[dict]] = {}
    rows = bind.execute(
        sa.select(CONNECTION.c.id, CONNECTION.c.workspace_id, CONNECTION.c.connection_key,
                  CONNECTION.c.config)
        .where(CONNECTION.c.direction == "api")
        .order_by(CONNECTION.c.connection_key)
    ).mappings().all()
    for row in rows:
        api_key = (row["config"] or {}).get("api")
        if api_key:
            by_api.setdefault((row["workspace_id"], api_key), []).append(dict(row))
    return by_api


def upgrade() -> None:
    """Upgrade schema."""
    bind = op.get_bind()
    now = datetime.now(UTC)

    with op.batch_alter_table('project_api', schema=None) as batch_op:
        batch_op.add_column(sa.Column('connection_key', sa.String(length=80), nullable=True))
        batch_op.add_column(sa.Column('connection_id', ID, nullable=True))
        batch_op.create_foreign_key(
            'fk_project_api_connection_id', 'connection', ['connection_id'], ['id'],
            ondelete='SET NULL',
        )

    by_api = _api_connections(bind)
    taken: dict[int, set[str]] = {}
    for row in bind.execute(
        sa.select(CONNECTION.c.workspace_id, CONNECTION.c.connection_key)
    ).mappings():
        taken.setdefault(row["workspace_id"], set()).add(row["connection_key"])

    memberships = bind.execute(
        sa.select(PROJECT_API.c.id, PROJECT_API.c.project_id, PROJECT_API.c.api_key,
                  PROJECT.c.workspace_id)
        .select_from(PROJECT_API.join(PROJECT, PROJECT.c.id == PROJECT_API.c.project_id))
    ).mappings().all()
    for member in memberships:
        at = (member["workspace_id"], member["api_key"])
        found = by_api.get(at)
        if not found:
            api = bind.execute(
                sa.select(API.c.name, API.c.auth_mode).where(
                    API.c.workspace_id == member["workspace_id"],
                    API.c.api_key == member["api_key"],
                )
            ).mappings().first()
            if api is None or (api["auth_mode"] or "none") != "none":
                # A key the row cannot place, or an API that is not here: a
                # state to render, not a guess to make.
                continue
            keys = taken.setdefault(member["workspace_id"], set())
            key = _free_key(member["api_key"], keys)
            keys.add(key)
            bind.execute(CONNECTION.insert().values(
                workspace_id=member["workspace_id"], connection_key=key,
                name=api["name"] or member["api_key"], direction="api", type="api",
                config={"api": member["api_key"], "auth": "none"}, secret_ref=None,
                endpoints=[], description=None, notes=None,
                created_by_id=None, updated_by_id=None, created_at=now, updated_at=now,
            ))
            made = bind.execute(
                sa.select(CONNECTION.c.id).where(
                    CONNECTION.c.workspace_id == member["workspace_id"],
                    CONNECTION.c.connection_key == key,
                )
            ).scalar()
            found = [{"id": made, "connection_key": key}]
            by_api[at] = found
        first = found[0]
        bind.execute(
            PROJECT_API.update().where(PROJECT_API.c.id == member["id"])
            .values(connection_key=first["connection_key"], connection_id=first["id"])
        )

    with op.batch_alter_table('project_api', schema=None) as batch_op:
        batch_op.drop_constraint('uq_project_api_key', type_='unique')
    with op.batch_alter_table('project_api', schema=None) as batch_op:
        batch_op.create_unique_constraint(
            'uq_project_api_connection', ['project_id', 'connection_key']
        )

    # A sync without a connection calls through its project's, for its API.
    for sync in bind.execute(
        sa.select(SYNC.c.id, SYNC.c.project_id, SYNC.c.api_key)
        .where(SYNC.c.connection_key.is_(None))
    ).mappings().all():
        member = bind.execute(
            sa.select(PROJECT_API.c.connection_key, PROJECT_API.c.connection_id).where(
                PROJECT_API.c.project_id == sync["project_id"],
                PROJECT_API.c.api_key == sync["api_key"],
                PROJECT_API.c.connection_key.isnot(None),
            ).order_by(PROJECT_API.c.connection_key)
        ).mappings().first()
        if member is not None:
            bind.execute(
                SYNC.update().where(SYNC.c.id == sync["id"])
                .values(connection_key=member["connection_key"],
                        connection_id=member["connection_id"])
            )


def downgrade() -> None:
    """Downgrade schema."""
    bind = op.get_bind()

    # One membership per (project, api) again: keep the first by connection key.
    seen: set[tuple[int, str]] = set()
    for row in bind.execute(
        sa.select(PROJECT_API.c.id, PROJECT_API.c.project_id, PROJECT_API.c.api_key)
        .order_by(PROJECT_API.c.project_id, PROJECT_API.c.api_key, PROJECT_API.c.connection_key)
    ).mappings().all():
        at = (row["project_id"], row["api_key"])
        if at in seen:
            bind.execute(PROJECT_API.delete().where(PROJECT_API.c.id == row["id"]))
        seen.add(at)

    with op.batch_alter_table('project_api', schema=None) as batch_op:
        batch_op.drop_constraint('uq_project_api_connection', type_='unique')
        batch_op.drop_constraint('fk_project_api_connection_id', type_='foreignkey')
        batch_op.drop_column('connection_id')
        batch_op.drop_column('connection_key')
    with op.batch_alter_table('project_api', schema=None) as batch_op:
        batch_op.create_unique_constraint('uq_project_api_key', ['project_id', 'api_key'])
