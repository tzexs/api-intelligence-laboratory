"""a profile is an api connection

Revision ID: 02f30fd8f45b
Revises: 6985f2a1ac4a
Create Date: 2026-09-15 03:00:00.000000

Proposal 0018 §5 and §6 stage 5: ``AuthProfile`` is removed, not renamed.
What it carried -- a scheme and a credential reference, reusable across
projects -- is what an ``api`` connection carries since stage 3, so every
profile becomes one ``api`` connection per API it answered: the API it was
bound to, and every API a saved request used it against. The connection
selects no operations (the whole API), keeps the profile's name, reference,
description and notes, and every saved request that named the profile is
rewritten to call through the connection made for its API.

A profile that answered no API at all -- unbound, and named by no request --
has no connection to become: an ``api`` connection is for an API. It is not
converted silently. Its fields are written to ``change_event`` as a deletion
before the table goes, so what was configured is on the record even though
nothing used it.

Then ``saved_request.auth_profile_key`` and ``auth_profile_id`` go, and the
``auth_profile`` table with them. The downgrade restores the shapes, empty:
what the upgrade converted is in ``connection`` now, and that is the record.
"""

import re
from collections.abc import Sequence
from datetime import UTC, datetime

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = '02f30fd8f45b'
down_revision: str | Sequence[str] | None = '6985f2a1ac4a'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

ID = sa.BigInteger().with_variant(sa.Integer(), 'sqlite')
STAMP = sa.DateTime(timezone=True)
JSON = sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), 'postgresql')


def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", str(text).strip().lower()).strip("-") or "untitled"


# Typed, lightweight table objects rather than raw SQL, so timestamps and JSON
# go through SQLAlchemy's own type processing on both databases -- SQLite hands
# a raw `datetime` to a deprecated adapter otherwise, and hands JSON back as
# text. A migration must not import the models; these are the columns it uses.
PROFILE = sa.table(
    "auth_profile",
    sa.column("id", ID), sa.column("workspace_id", ID),
    sa.column("profile_key", sa.String), sa.column("name", sa.Text),
    sa.column("type", sa.String), sa.column("parameter", sa.Text),
    sa.column("scheme", sa.String), sa.column("scopes", JSON),
    sa.column("secret_ref", sa.Text), sa.column("bound_api_key", sa.String),
    sa.column("description", sa.Text), sa.column("notes", sa.Text),
    sa.column("created_by_id", ID), sa.column("updated_by_id", ID),
    sa.column("created_at", STAMP), sa.column("updated_at", STAMP),
)
SAVED_REQUEST = sa.table(
    "saved_request",
    sa.column("id", ID), sa.column("project_id", ID), sa.column("api_key", sa.String),
    sa.column("auth_profile_key", sa.String), sa.column("auth_profile_id", ID),
    sa.column("connection_key", sa.String), sa.column("connection_id", ID),
)
PROJECT = sa.table("project", sa.column("id", ID), sa.column("workspace_id", ID))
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
CHANGE_EVENT = sa.table(
    "change_event",
    sa.column("id", ID), sa.column("workspace_id", ID),
    sa.column("actor_user_id", ID), sa.column("actor_agent_id", ID),
    sa.column("actor_key", sa.String), sa.column("object_type", sa.String),
    sa.column("object_id", ID), sa.column("object_key", sa.String),
    sa.column("action", sa.String), sa.column("at", STAMP),
)
CHANGE_FIELD = sa.table(
    "change_field",
    sa.column("event_id", ID), sa.column("field", sa.String),
    sa.column("value_class", sa.String), sa.column("from_value", sa.Text),
    sa.column("to_value", sa.Text), sa.column("from_hash", sa.LargeBinary),
    sa.column("to_hash", sa.LargeBinary),
)


def upgrade() -> None:
    """Upgrade schema."""
    bind = op.get_bind()
    now = datetime.now(UTC)

    profiles = bind.execute(sa.select(PROFILE)).mappings().all()

    for profile in profiles:
        requests = bind.execute(
            sa.select(SAVED_REQUEST.c.id, SAVED_REQUEST.c.api_key)
            .select_from(SAVED_REQUEST.join(PROJECT, PROJECT.c.id == SAVED_REQUEST.c.project_id))
            .where(
                PROJECT.c.workspace_id == profile["workspace_id"],
                SAVED_REQUEST.c.auth_profile_key == profile["profile_key"],
            )
        ).mappings().all()

        apis: list[str] = []
        if profile["bound_api_key"]:
            apis.append(profile["bound_api_key"])
        for request in requests:
            if request["api_key"] not in apis:
                apis.append(request["api_key"])

        if not apis:
            # Nothing to become. Written down rather than dropped in silence:
            # the change event deleting it through the interface would have
            # written -- one field row per value, classified by the same
            # function the audit trail uses, so the reference is kept as the
            # reference it is, an enum-shaped value as itself, and free text
            # as a digest. Why it went is this revision's docstring.
            from lab.db.telemetry import classify  # noqa: PLC0415

            made = bind.execute(CHANGE_EVENT.insert().values(
                workspace_id=profile["workspace_id"], actor_user_id=None,
                actor_agent_id=None, actor_key=None, object_type="auth_profile",
                object_id=profile["id"], object_key=profile["profile_key"],
                action="deleted", at=now,
            ))
            event_id = made.inserted_primary_key[0] if made.inserted_primary_key else None
            if event_id is None:
                event_id = bind.execute(
                    sa.select(sa.func.max(CHANGE_EVENT.c.id)).where(
                        CHANGE_EVENT.c.object_key == profile["profile_key"],
                        CHANGE_EVENT.c.object_type == "auth_profile",
                    )
                ).scalar()
            gone = {
                "id": profile["profile_key"], "name": profile["name"],
                "type": profile["type"], "parameter": profile["parameter"],
                "scheme": profile["scheme"], "scopes": list(profile["scopes"] or []),
                "secret_ref": profile["secret_ref"],
                "description": profile["description"], "notes": profile["notes"],
            }
            for field, value in gone.items():
                value_class, text, digest = classify(field, value)
                bind.execute(CHANGE_FIELD.insert().values(
                    event_id=event_id, field=field, value_class=value_class,
                    from_value=text, to_value=None, from_hash=digest, to_hash=None,
                ))
            continue

        for api_key in apis:
            key = _slug(f"{profile['profile_key']}-{api_key}")[:80]
            existing = bind.execute(
                sa.select(CONNECTION.c.id).where(
                    CONNECTION.c.workspace_id == profile["workspace_id"],
                    CONNECTION.c.connection_key == key,
                )
            ).scalar()
            if existing is None:
                config = {"api": api_key, "auth": profile["type"] or "none"}
                if profile["parameter"]:
                    config["parameter"] = profile["parameter"]
                if profile["scheme"] and profile["scheme"] != "Bearer":
                    config["scheme"] = profile["scheme"]
                scopes = profile["scopes"] or []
                if scopes:
                    config["scopes"] = " ".join(str(s) for s in scopes)
                bind.execute(CONNECTION.insert().values(
                    workspace_id=profile["workspace_id"], connection_key=key,
                    name=f"{profile['name']} · {api_key}", direction="api", type="api",
                    config=config, secret_ref=profile["secret_ref"], endpoints=[],
                    description=profile["description"], notes=profile["notes"],
                    created_by_id=profile["created_by_id"],
                    updated_by_id=profile["updated_by_id"],
                    created_at=profile["created_at"] or now, updated_at=now,
                ))
                existing = bind.execute(
                    sa.select(CONNECTION.c.id).where(
                        CONNECTION.c.workspace_id == profile["workspace_id"],
                        CONNECTION.c.connection_key == key,
                    )
                ).scalar()
            for request in requests:
                if request["api_key"] != api_key:
                    continue
                bind.execute(
                    SAVED_REQUEST.update()
                    .where(SAVED_REQUEST.c.id == request["id"])
                    .values(connection_key=key, connection_id=existing,
                            auth_profile_key=None, auth_profile_id=None)
                )

    with op.batch_alter_table('saved_request', schema=None) as batch_op:
        batch_op.drop_column('auth_profile_id')
        batch_op.drop_column('auth_profile_key')

    if bind.dialect.name == "postgresql":
        op.execute("DROP POLICY IF EXISTS auth_profile_isolation ON auth_profile")
    op.drop_table('auth_profile')


def downgrade() -> None:
    """Downgrade schema. The shapes come back, empty; the data lives in `connection`."""
    op.create_table('auth_profile',
    sa.Column('workspace_id', ID, nullable=False),
    sa.Column('profile_key', sa.String(length=80), nullable=False),
    sa.Column('name', sa.Text(), nullable=False),
    sa.Column('type', sa.String(length=40), nullable=False),
    sa.Column('bound_api_id', ID, nullable=True),
    sa.Column('secret_ref_id', ID, nullable=True),
    sa.Column('description', sa.Text(), nullable=True),
    sa.Column('parameter', sa.Text(), nullable=True),
    sa.Column('scheme', sa.String(length=40), nullable=False),
    sa.Column('scopes', JSON, nullable=True),
    sa.Column('secret_ref', sa.Text(), nullable=True),
    sa.Column('bound_api_key', sa.String(length=80), nullable=True),
    sa.Column('tags', JSON, nullable=True),
    sa.Column('notes', sa.Text(), nullable=True),
    sa.Column('created_at', STAMP, nullable=False),
    sa.Column('updated_at', STAMP, nullable=False),
    sa.Column('created_by_id', ID, nullable=True),
    sa.Column('updated_by_id', ID, nullable=True),
    sa.Column('id', ID, autoincrement=True, nullable=False),
    sa.ForeignKeyConstraint(['bound_api_id'], ['api.id'], ondelete='SET NULL'),
    # Named as the attribution revision (e22928a0731f) named them, because its
    # downgrade drops them by name on the way further back.
    sa.ForeignKeyConstraint(['created_by_id'], ['app_user.id'], ondelete='SET NULL',
                            name='fk_auth_profile_created_by_id'),
    sa.ForeignKeyConstraint(['secret_ref_id'], ['secret_ref.id'], ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['updated_by_id'], ['app_user.id'], ondelete='SET NULL',
                            name='fk_auth_profile_updated_by_id'),
    sa.ForeignKeyConstraint(['workspace_id'], ['workspace.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('workspace_id', 'profile_key', name='uq_profile_key')
    )
    if op.get_bind().dialect.name == "postgresql":
        op.execute("ALTER TABLE auth_profile ENABLE ROW LEVEL SECURITY")
        op.execute("ALTER TABLE auth_profile FORCE ROW LEVEL SECURITY")
        op.execute(
            "CREATE POLICY auth_profile_isolation ON auth_profile USING "
            "(workspace_id = NULLIF(current_setting('app.workspace_id', true), '')"
            "::bigint)"
        )
    with op.batch_alter_table('saved_request', schema=None) as batch_op:
        batch_op.add_column(sa.Column('auth_profile_key', sa.String(length=80), nullable=True))
        batch_op.add_column(sa.Column('auth_profile_id', ID, nullable=True))
        batch_op.create_foreign_key(
            'fk_saved_request_auth_profile_id', 'auth_profile', ['auth_profile_id'], ['id'],
            ondelete='SET NULL',
        )
