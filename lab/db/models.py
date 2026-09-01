"""The tables. Proposal 0005's diagram, with the types it names.

Three conventions run through all of it:

``id``
    ``BIGINT`` identity, sequential, never a UUID. Declared once in :class:`Row`
    so no table can quietly disagree.

``workspace_id``
    On the seven tables a query starts from — api, project, secret_ref,
    auth_profile, destination, run, input_event — and deliberately nowhere else.
    A child row reaches its workspace through its parent and therefore cannot
    end up in a different one. The trade is a join; the thing it buys is that
    the disagreement cannot be represented.

**Nothing here holds a credential.** ``secret_ref.reference`` is a reference,
``app_user.password_ref`` is a reference, ``destination.config`` is connection
metadata. There is no column a secret value could occupy, which is the same
property the files this mirrors have, kept on purpose rather than by luck.
"""

from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy import (
    BigInteger,
    Boolean,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    LargeBinary,
    Numeric,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship
from sqlalchemy.types import JSON

#: SQLite has one integer type and calls it INTEGER; only an INTEGER PRIMARY KEY
#: gets the implicit rowid alias that makes autoincrement work. So the models say
#: BIGINT and mean INTEGER on SQLite -- one machine and a product, same code.
BigId = BigInteger().with_variant(Integer, "sqlite")


def now() -> datetime:
    return datetime.now(UTC)


class Base(DeclarativeBase):
    """Shared metadata. JSON is portable: JSONB on PostgreSQL, TEXT on SQLite."""

    type_annotation_map = {dict: JSON, list: JSON}


class Row(Base):
    """Every table's id, declared once so none of them can differ."""

    __abstract__ = True

    id: Mapped[int] = mapped_column(BigId, primary_key=True, autoincrement=True)


# ---------------------------------------------------------------------------
# Identity
# ---------------------------------------------------------------------------


class Organisation(Row):
    """A customer. The boundary a workspace belongs to and never crosses."""

    __tablename__ = "organisation"

    name: Mapped[str] = mapped_column(Text)
    slug: Mapped[str] = mapped_column(String(80), unique=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)

    workspaces: Mapped[list[Workspace]] = relationship(back_populates="organisation")
    users: Mapped[list[AppUser]] = relationship(back_populates="organisation")


class AppUser(Row):
    """A person who may sign in.

    Named ``app_user`` because ``user`` is reserved in PostgreSQL, and because a
    table called ``user`` is the kind of thing that works until the first raw
    query. **No password column, ever**: ``password_ref`` names where the value
    lives, exactly as the file it mirrors does.
    """

    __tablename__ = "app_user"

    organisation_id: Mapped[int | None] = mapped_column(
        BigId, ForeignKey("organisation.id", ondelete="CASCADE"), nullable=True
    )
    user_key: Mapped[str] = mapped_column(String(80))
    name: Mapped[str] = mapped_column(Text)
    email: Mapped[str | None] = mapped_column(String(320), nullable=True)
    role: Mapped[str] = mapped_column(String(16), default="user")
    #: Where a *declared* account's password lives — the file-based accounts the
    #: workbench started with, whose value is in a shell or a vault. Empty for an
    #: account somebody signed up for, which has no reference to name.
    password_ref: Mapped[str | None] = mapped_column(Text, nullable=True)
    #: A PBKDF2 digest, for an account created by signing up. **Not a password**:
    #: it cannot be sent to anybody, cannot authenticate anywhere else, and is
    #: useless without the password that produced it.
    #:
    #: This is the one place Forge API stores anything derived from a
    #: credential, and it is worth being exact about why the rule bends here. A
    #: provider's key is *borrowed* — it exists somewhere else, and naming it is
    #: strictly better than copying it. A sign-up password exists nowhere else:
    #: the person invented it at the form. There is nothing to name, so the only
    #: options are storing a verifier or not having sign-up at all.
    password_hash: Mapped[str | None] = mapped_column(Text, nullable=True)
    #: local | google | microsoft. Which door this account came through, and the
    #: only one it can use: an account created by Google has no password to
    #: verify, and saying so beats a hash of empty string.
    auth_provider: Mapped[str] = mapped_column(String(16), default="local")
    #: NULL until the person clicked the link in their email. Sign-in refuses
    #: while it is NULL — an unverified address is a claim, not an identity.
    email_confirmed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)

    organisation: Mapped[Organisation | None] = relationship(back_populates="users")
    sessions: Mapped[list[Session]] = relationship(back_populates="user")

    __table_args__ = (
        UniqueConstraint("organisation_id", "user_key", name="uq_user_key"),
        # Nullable, so several accounts may have no address; unique when set,
        # because Google sign-in matches on it and two matches would be a
        # question with two answers.
        UniqueConstraint("email", name="uq_user_email"),
    )


class Session(Row):
    """A signed-in browser. The token itself is never stored, only its hash."""

    __tablename__ = "session"

    user_id: Mapped[int] = mapped_column(
        BigId, ForeignKey("app_user.id", ondelete="CASCADE")
    )
    token_hash: Mapped[bytes] = mapped_column(LargeBinary(32), unique=True)
    issued_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    client_ip: Mapped[str | None] = mapped_column(String(45), nullable=True)

    user: Mapped[AppUser] = relationship(back_populates="sessions")


class AppSetting(Row):
    """Install-wide values that have to survive a restart.

    One row today — the JWT signing secret — and it is here rather than in a
    file because the alternative people reach for when a secret is regenerated
    on every start is a hard-coded default. A value in this table is per
    install, shared by every process pointed at the database, and never in the
    repository.
    """

    __tablename__ = "app_setting"

    key: Mapped[str] = mapped_column(String(64), unique=True)
    value: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class AccountIdentity(Row):
    """A Google or Outlook account linked to one workbench account.

    Separate from ``app_user.auth_provider``, which records how an account was
    *created* and never changes. This is which doors it can be opened with, and
    a person routinely wants more than one: signed up with a password on Monday,
    linked their work Outlook on Tuesday, uses whichever the browser is already
    signed in to.

    ``(provider, email)`` is unique, so one Google address opens exactly one
    account. Without that, linking the same address to two accounts would make
    "sign in with Google" a question with two answers.
    """

    __tablename__ = "account_identity"

    user_id: Mapped[int] = mapped_column(
        BigId, ForeignKey("app_user.id", ondelete="CASCADE")
    )
    provider: Mapped[str] = mapped_column(String(16))
    email: Mapped[str] = mapped_column(String(320))
    #: The provider's own stable id for the person, when it gives one. An email
    #: can be reassigned inside a company; this cannot.
    subject: Mapped[str | None] = mapped_column(String(255), nullable=True)
    linked_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)

    __table_args__ = (
        UniqueConstraint("provider", "email", name="uq_identity_provider_email"),
        UniqueConstraint("user_id", "provider", name="uq_identity_one_per_provider"),
    )


class EmailVerification(Row):
    """One outstanding "confirm your address" link.

    The token is stored as a digest, like a session's: the value that arrives in
    somebody's inbox is a credential, and a table full of live confirmation
    links is a table worth stealing. Single-use — confirming deletes the row —
    and expiring, because a link that still worked a month later is a password
    with no way to change it.
    """

    __tablename__ = "email_verification"

    user_id: Mapped[int] = mapped_column(
        BigId, ForeignKey("app_user.id", ondelete="CASCADE")
    )
    token_hash: Mapped[bytes] = mapped_column(LargeBinary(32), unique=True)
    sent_to: Mapped[str] = mapped_column(String(320))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class Workspace(Row):
    """One place work happens. The unit isolation is enforced on."""

    __tablename__ = "workspace"

    organisation_id: Mapped[int | None] = mapped_column(
        BigId, ForeignKey("organisation.id", ondelete="CASCADE"), nullable=True
    )
    name: Mapped[str] = mapped_column(Text)
    slug: Mapped[str] = mapped_column(String(80), unique=True)
    #: Where this workspace's files are, when it mirrors a filesystem workspace.
    root_path: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)

    organisation: Mapped[Organisation | None] = relationship(back_populates="workspaces")


class WorkspaceMember(Row):
    """One person's standing in one workspace."""

    __tablename__ = "workspace_member"

    workspace_id: Mapped[int] = mapped_column(
        BigId, ForeignKey("workspace.id", ondelete="CASCADE")
    )
    user_id: Mapped[int] = mapped_column(
        BigId, ForeignKey("app_user.id", ondelete="CASCADE")
    )
    role: Mapped[str] = mapped_column(String(16), default="user")

    __table_args__ = (
        UniqueConstraint("workspace_id", "user_id", name="uq_workspace_member"),
    )


# ---------------------------------------------------------------------------
# Definition — what an API is
# ---------------------------------------------------------------------------


class SecretRef(Row):
    """A credential reference. Never a credential."""

    __tablename__ = "secret_ref"

    workspace_id: Mapped[int] = mapped_column(
        BigId, ForeignKey("workspace.id", ondelete="CASCADE")
    )
    reference: Mapped[str] = mapped_column(Text)
    provider: Mapped[str] = mapped_column(String(32))
    name: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)

    __table_args__ = (
        UniqueConstraint("workspace_id", "reference", name="uq_secret_reference"),
    )


class Api(Row):
    """One API's configuration. The corpus entry, mirrored."""

    __tablename__ = "api"

    workspace_id: Mapped[int] = mapped_column(
        BigId, ForeignKey("workspace.id", ondelete="CASCADE")
    )
    api_key: Mapped[str] = mapped_column(String(80))
    name: Mapped[str] = mapped_column(Text)
    provider: Mapped[str | None] = mapped_column(Text, nullable=True)
    base_url: Mapped[str] = mapped_column(Text)
    documentation_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    tier: Mapped[str | None] = mapped_column(String(16), nullable=True)
    environment: Mapped[str | None] = mapped_column(String(32), nullable=True)
    auth_mode: Mapped[str] = mapped_column(String(32), default="none")
    auth_required: Mapped[bool] = mapped_column(Boolean, default=False)
    auth_secret_ref_id: Mapped[int | None] = mapped_column(
        BigId, ForeignKey("secret_ref.id", ondelete="SET NULL"), nullable=True
    )
    budget_max_requests: Mapped[int | None] = mapped_column(Integer, nullable=True)
    budget_min_interval_seconds: Mapped[float | None] = mapped_column(
        Numeric(8, 3), nullable=True
    )
    #: Which listing in the Store this came from, if any. Deliberately not a
    #: foreign key: the Store is its own service, and a constraint across a
    #: service boundary makes this database refuse to start while that one is
    #: being deployed.
    store_listing_id: Mapped[int | None] = mapped_column(BigId, nullable=True)
    library_state: Mapped[str] = mapped_column(String(16), default="personal")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)

    hosts: Mapped[list[ApiHost]] = relationship(
        back_populates="api", cascade="all, delete-orphan"
    )
    endpoints: Mapped[list[Endpoint]] = relationship(
        back_populates="api", cascade="all, delete-orphan"
    )
    shape: Mapped[ApiShape | None] = relationship(
        back_populates="api", cascade="all, delete-orphan", uselist=False
    )
    specifications: Mapped[list[Specification]] = relationship(
        back_populates="api", cascade="all, delete-orphan"
    )

    __table_args__ = (UniqueConstraint("workspace_id", "api_key", name="uq_api_key"),)


class ApiHost(Row):
    """One host this API may contact. The allowlist, one row at a time."""

    __tablename__ = "api_host"

    api_id: Mapped[int] = mapped_column(BigId, ForeignKey("api.id", ondelete="CASCADE"))
    host: Mapped[str] = mapped_column(Text)

    api: Mapped[Api] = relationship(back_populates="hosts")

    __table_args__ = (UniqueConstraint("api_id", "host", name="uq_api_host"),)


class Endpoint(Row):
    """One operation.

    ``pagination_style`` is nullable and that is load-bearing: NULL means
    *unknown*, which is not the same as "no pagination". ``pagination_basis``
    carries how we came to believe it — a guess from a parameter name and a
    statement in a document must never look alike.
    """

    __tablename__ = "endpoint"

    api_id: Mapped[int] = mapped_column(BigId, ForeignKey("api.id", ondelete="CASCADE"))
    endpoint_key: Mapped[str] = mapped_column(String(160))
    method: Mapped[str] = mapped_column(String(10))
    path: Mapped[str] = mapped_column(Text)
    protocol: Mapped[str] = mapped_column(String(16), default="rest_get")
    summary: Mapped[str | None] = mapped_column(Text, nullable=True)
    pagination_style: Mapped[str | None] = mapped_column(String(32), nullable=True)
    pagination_basis: Mapped[str | None] = mapped_column(String(24), nullable=True)
    response_formats: Mapped[list | None] = mapped_column(JSON, nullable=True)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)

    api: Mapped[Api] = relationship(back_populates="endpoints")
    parameters: Mapped[list[EndpointParameter]] = relationship(
        back_populates="endpoint", cascade="all, delete-orphan"
    )

    __table_args__ = (
        UniqueConstraint("api_id", "endpoint_key", name="uq_endpoint_key"),
        Index("ix_endpoint_protocol", "protocol"),
    )


class EndpointParameter(Row):
    """One parameter. ``required`` is nullable: unknown is a third answer."""

    __tablename__ = "endpoint_parameter"

    endpoint_id: Mapped[int] = mapped_column(
        BigId, ForeignKey("endpoint.id", ondelete="CASCADE")
    )
    name: Mapped[str] = mapped_column(Text)
    location: Mapped[str | None] = mapped_column(String(16), nullable=True)
    type: Mapped[str | None] = mapped_column(String(32), nullable=True)
    required: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    basis: Mapped[str | None] = mapped_column(String(24), nullable=True)

    endpoint: Mapped[Endpoint] = relationship(back_populates="parameters")


class ApiShape(Row):
    """How an API is called, counted. One row per API, refreshed on sync.

    Denormalised on purpose: "which kinds of APIs are people integrating" is the
    question this whole database exists for, and it should be a ``GROUP BY`` over
    one row per API rather than a scan of every endpoint in the system.
    """

    __tablename__ = "api_shape"

    api_id: Mapped[int] = mapped_column(
        BigId, ForeignKey("api.id", ondelete="CASCADE"), unique=True
    )
    endpoint_count: Mapped[int] = mapped_column(Integer, default=0)
    protocols: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    pagination: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    response_formats: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    refreshed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)

    api: Mapped[Api] = relationship(back_populates="shape")


class Specification(Row):
    """A document somebody acquired, and where it came from."""

    __tablename__ = "specification"

    api_id: Mapped[int] = mapped_column(BigId, ForeignKey("api.id", ondelete="CASCADE"))
    kind: Mapped[str] = mapped_column(String(32))
    uri: Mapped[str | None] = mapped_column(Text, nullable=True)
    sha256: Mapped[str | None] = mapped_column(String(64), nullable=True)
    byte_length: Mapped[int | None] = mapped_column(Integer, nullable=True)
    fetched_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    api: Mapped[Api] = relationship(back_populates="specifications")


class Profile(Row):
    """An authentication profile: what we can present, by reference."""

    __tablename__ = "auth_profile"

    workspace_id: Mapped[int] = mapped_column(
        BigId, ForeignKey("workspace.id", ondelete="CASCADE")
    )
    profile_key: Mapped[str] = mapped_column(String(80))
    name: Mapped[str] = mapped_column(Text)
    type: Mapped[str] = mapped_column(String(40))
    category: Mapped[str] = mapped_column(String(16), default="both")
    bound_api_id: Mapped[int | None] = mapped_column(
        BigId, ForeignKey("api.id", ondelete="SET NULL"), nullable=True
    )
    secret_ref_id: Mapped[int | None] = mapped_column(
        BigId, ForeignKey("secret_ref.id", ondelete="SET NULL"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)

    __table_args__ = (
        UniqueConstraint("workspace_id", "profile_key", name="uq_profile_key"),
    )


class Destination(Row):
    """Where data lands. ``config`` is connection metadata, never a credential."""

    __tablename__ = "destination"

    workspace_id: Mapped[int] = mapped_column(
        BigId, ForeignKey("workspace.id", ondelete="CASCADE")
    )
    destination_key: Mapped[str] = mapped_column(String(80))
    name: Mapped[str] = mapped_column(Text)
    type: Mapped[str] = mapped_column(String(32), default="http")
    config: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    auth_profile_id: Mapped[int | None] = mapped_column(
        BigId, ForeignKey("auth_profile.id", ondelete="SET NULL"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)

    __table_args__ = (
        UniqueConstraint("workspace_id", "destination_key", name="uq_destination_key"),
    )


class Connection(Row):
    """How a system data is read *out* of is reached. Never a credential.

    The source-side mirror of :class:`Destination`, and a separate table for the
    same reason they are separate models: ``config`` means different things on
    the two sides, and one table with a ``side`` column would make every query
    about sources filter for it and every query that forgot to be wrong.
    """

    __tablename__ = "connection"

    workspace_id: Mapped[int] = mapped_column(
        BigId, ForeignKey("workspace.id", ondelete="CASCADE")
    )
    connection_key: Mapped[str] = mapped_column(String(80))
    name: Mapped[str] = mapped_column(Text)
    #: source | destination. One entity, two directions.
    direction: Mapped[str] = mapped_column(String(16), default="source")
    type: Mapped[str] = mapped_column(String(32), default="snowflake")
    config: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    #: A reference, never a value — the same property the file has. There is no
    #: FK to auth_profile any more: a connection names its own credential.
    secret_ref: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)

    datasets: Mapped[list[SourceDataset]] = relationship(
        back_populates="connection", cascade="all, delete-orphan"
    )

    __table_args__ = (
        UniqueConstraint("workspace_id", "connection_key", name="uq_connection_key"),
    )


class SourceDataset(Row):
    """One saved query, and the connection it runs on.

    Named ``SourceDataset`` in Python and ``dataset`` in SQL. The class name
    carries the disambiguation because ``dataset`` already appears in this
    schema in an older, unrelated sense — ``plan.dataset_path``, the JSON path
    inside an API response where records live. The table name stays plain
    because that is what somebody writing SQL will reach for.

    ``connection_id`` is NOT nullable, and it is the one place this mirror
    departs from the "a reference may dangle" rule the rest of the schema
    follows. A dataset without a connection cannot run, cannot resolve its
    columns, and would still be offered as a pipeline source — so the service
    refuses to delete a connection that has datasets, and the cascade here is
    the mirror agreeing with that rather than a second policy.
    """

    __tablename__ = "dataset"

    connection_id: Mapped[int] = mapped_column(
        BigId, ForeignKey("connection.id", ondelete="CASCADE")
    )
    dataset_key: Mapped[str] = mapped_column(String(80))
    name: Mapped[str] = mapped_column(Text)
    sql: Mapped[str] = mapped_column(Text)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)

    connection: Mapped[Connection] = relationship(back_populates="datasets")

    __table_args__ = (
        UniqueConstraint("connection_id", "dataset_key", name="uq_dataset_key"),
    )


# ---------------------------------------------------------------------------
# Intent — what a person decided
# ---------------------------------------------------------------------------


class Project(Row):
    """An investigation. ``status`` carries the pause lock."""

    __tablename__ = "project"

    workspace_id: Mapped[int] = mapped_column(
        BigId, ForeignKey("workspace.id", ondelete="CASCADE")
    )
    project_key: Mapped[str] = mapped_column(String(80))
    name: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(16), default="active")
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    tags: Mapped[list | None] = mapped_column(JSON, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)

    apis: Mapped[list[ProjectApi]] = relationship(
        back_populates="project", cascade="all, delete-orphan"
    )
    saved_requests: Mapped[list[SavedRequest]] = relationship(
        back_populates="project", cascade="all, delete-orphan"
    )

    __table_args__ = (
        UniqueConstraint("workspace_id", "project_key", name="uq_project_key"),
    )


class ProjectApi(Row):
    """A project referencing an API. A reference, never a copy."""

    __tablename__ = "project_api"

    project_id: Mapped[int] = mapped_column(
        BigId, ForeignKey("project.id", ondelete="CASCADE")
    )
    #: Nullable, because a project is allowed to reference an API that is no
    #: longer in the corpus. That is a state to render, not an error to raise --
    #: the same rule the files follow.
    api_id: Mapped[int | None] = mapped_column(
        BigId, ForeignKey("api.id", ondelete="SET NULL"), nullable=True
    )
    api_key: Mapped[str] = mapped_column(String(80))
    added_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)

    project: Mapped[Project] = relationship(back_populates="apis")


class ProjectDestination(Row):
    __tablename__ = "project_destination"

    project_id: Mapped[int] = mapped_column(
        BigId, ForeignKey("project.id", ondelete="CASCADE")
    )
    destination_id: Mapped[int | None] = mapped_column(
        BigId, ForeignKey("destination.id", ondelete="SET NULL"), nullable=True
    )
    destination_key: Mapped[str] = mapped_column(String(80))
    added_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class SavedRequest(Row):
    """The caller layer, persisted. Never a snapshot of the endpoint."""

    __tablename__ = "saved_request"

    project_id: Mapped[int] = mapped_column(
        BigId, ForeignKey("project.id", ondelete="CASCADE")
    )
    endpoint_id: Mapped[int | None] = mapped_column(
        BigId, ForeignKey("endpoint.id", ondelete="SET NULL"), nullable=True
    )
    request_key: Mapped[str] = mapped_column(String(120))
    name: Mapped[str] = mapped_column(Text)
    api_key: Mapped[str] = mapped_column(String(80))
    endpoint_key: Mapped[str] = mapped_column(String(160))
    auth_profile_id: Mapped[int | None] = mapped_column(
        BigId, ForeignKey("auth_profile.id", ondelete="SET NULL"), nullable=True
    )
    parameters: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    headers: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    accept: Mapped[str | None] = mapped_column(String(120), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)

    project: Mapped[Project] = relationship(back_populates="saved_requests")

    __table_args__ = (
        UniqueConstraint("project_id", "request_key", name="uq_saved_request_key"),
    )


class Plan(Row):
    """A source, a destination, and the decision a person confirmed."""

    __tablename__ = "plan"

    project_id: Mapped[int] = mapped_column(
        BigId, ForeignKey("project.id", ondelete="CASCADE")
    )
    plan_key: Mapped[str] = mapped_column(String(120))
    name: Mapped[str] = mapped_column(Text)
    saved_request_id: Mapped[int | None] = mapped_column(
        BigId, ForeignKey("saved_request.id", ondelete="SET NULL"), nullable=True
    )
    destination_id: Mapped[int | None] = mapped_column(
        BigId, ForeignKey("destination.id", ondelete="SET NULL"), nullable=True
    )
    dataset_path: Mapped[str | None] = mapped_column(Text, nullable=True)
    destination_table: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)

    __table_args__ = (UniqueConstraint("project_id", "plan_key", name="uq_plan_key"),)


# ---------------------------------------------------------------------------
# Evidence — what actually happened
# ---------------------------------------------------------------------------


class Run(Row):
    """One execution. Append-only, and never rewritten by an edit elsewhere."""

    __tablename__ = "run"

    workspace_id: Mapped[int] = mapped_column(
        BigId, ForeignKey("workspace.id", ondelete="CASCADE")
    )
    api_id: Mapped[int | None] = mapped_column(
        BigId, ForeignKey("api.id", ondelete="SET NULL"), nullable=True
    )
    api_key: Mapped[str] = mapped_column(String(80))
    #: Nullable, and it means *unattributed* rather than "nobody": a run recorded
    #: before origins existed, or one whose project has since been deleted.
    project_id: Mapped[int | None] = mapped_column(
        BigId, ForeignKey("project.id", ondelete="SET NULL"), nullable=True
    )
    project_key: Mapped[str | None] = mapped_column(String(80), nullable=True)
    saved_request_key: Mapped[str | None] = mapped_column(String(120), nullable=True)
    user_id: Mapped[int | None] = mapped_column(
        BigId, ForeignKey("app_user.id", ondelete="SET NULL"), nullable=True
    )
    run_key: Mapped[str] = mapped_column(String(64))
    dry_run: Mapped[bool] = mapped_column(Boolean, default=False)
    request_count: Mapped[int] = mapped_column(Integer, default=0)
    started_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    finished_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    observations: Mapped[list[Observation]] = relationship(
        back_populates="run", cascade="all, delete-orphan"
    )

    __table_args__ = (
        UniqueConstraint("workspace_id", "api_key", "run_key", name="uq_run_key"),
        Index("ix_run_started", "started_at"),
    )


class Interaction(Row):
    """One request/response pair. The URL is stored redacted."""

    __tablename__ = "interaction"

    run_id: Mapped[int] = mapped_column(BigId, ForeignKey("run.id", ondelete="CASCADE"))
    endpoint_id: Mapped[int | None] = mapped_column(
        BigId, ForeignKey("endpoint.id", ondelete="SET NULL"), nullable=True
    )
    endpoint_key: Mapped[str | None] = mapped_column(String(160), nullable=True)
    method: Mapped[str | None] = mapped_column(String(10), nullable=True)
    url: Mapped[str | None] = mapped_column(Text, nullable=True)
    status: Mapped[int | None] = mapped_column(Integer, nullable=True)
    byte_length: Mapped[int | None] = mapped_column(Integer, nullable=True)
    duration_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class Observation(Row):
    """What an experiment read. ``outcome`` distinguishes blocked from failed."""

    __tablename__ = "observation"

    run_id: Mapped[int] = mapped_column(BigId, ForeignKey("run.id", ondelete="CASCADE"))
    interaction_id: Mapped[int | None] = mapped_column(
        BigId, ForeignKey("interaction.id", ondelete="SET NULL"), nullable=True
    )
    endpoint_key: Mapped[str | None] = mapped_column(String(160), nullable=True)
    experiment: Mapped[str | None] = mapped_column(String(40), nullable=True)
    outcome: Mapped[str | None] = mapped_column(String(24), nullable=True)
    findings: Mapped[dict | None] = mapped_column(JSON, nullable=True)

    run: Mapped[Run] = relationship(back_populates="observations")

    __table_args__ = (Index("ix_observation_experiment", "experiment"),)


class Load(Row):
    """A write into a destination: what went where, and how many rows."""

    __tablename__ = "load"

    run_id: Mapped[int] = mapped_column(BigId, ForeignKey("run.id", ondelete="CASCADE"))
    destination_id: Mapped[int | None] = mapped_column(
        BigId, ForeignKey("destination.id", ondelete="SET NULL"), nullable=True
    )
    table_name: Mapped[str | None] = mapped_column(Text, nullable=True)
    row_count: Mapped[int | None] = mapped_column(Integer, nullable=True)
    mode: Mapped[str | None] = mapped_column(String(16), nullable=True)
    at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


# ---------------------------------------------------------------------------
# Telemetry — what somebody typed on the way there
# ---------------------------------------------------------------------------


class InputEvent(Row):
    """One thing a person did in the interface, and how it ended.

    The reason this database exists. A final configuration says what somebody
    arrived at; this says what they tried, in what order, and what Forge API
    told them when it refused.
    """

    __tablename__ = "input_event"

    workspace_id: Mapped[int | None] = mapped_column(
        BigId, ForeignKey("workspace.id", ondelete="CASCADE"), nullable=True
    )
    user_id: Mapped[int | None] = mapped_column(
        BigId, ForeignKey("app_user.id", ondelete="SET NULL"), nullable=True
    )
    surface: Mapped[str] = mapped_column(String(48))
    action: Mapped[str] = mapped_column(String(24))
    object_type: Mapped[str | None] = mapped_column(String(32), nullable=True)
    object_key: Mapped[str | None] = mapped_column(String(160), nullable=True)
    outcome: Mapped[str | None] = mapped_column(String(24), nullable=True)
    #: The refusal the person actually saw. Kept because our own error sentences
    #: are the thing most likely to be sending somebody in circles.
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    duration_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)

    fields: Mapped[list[InputField]] = relationship(
        back_populates="event", cascade="all, delete-orphan"
    )

    __table_args__ = (
        Index("ix_input_event_surface", "surface", "action"),
        Index("ix_input_event_at", "at"),
    )


class InputField(Row):
    """One field within one event.

    ``value_class`` decides whether the value is kept. Enums, hosts, URLs,
    numbers and references are safe and are kept verbatim; free text is hashed;
    anything named like a credential is neither kept nor hashed — it is recorded
    as ``refused`` and the value never reaches this process's memory twice.
    """

    __tablename__ = "input_field"

    event_id: Mapped[int] = mapped_column(
        BigId, ForeignKey("input_event.id", ondelete="CASCADE")
    )
    field: Mapped[str] = mapped_column(String(80))
    value_class: Mapped[str] = mapped_column(String(16))
    value: Mapped[str | None] = mapped_column(Text, nullable=True)
    value_hash: Mapped[bytes | None] = mapped_column(LargeBinary(32), nullable=True)
    revisions: Mapped[int] = mapped_column(Integer, default=0)
    from_suggestion: Mapped[bool | None] = mapped_column(Boolean, nullable=True)

    event: Mapped[InputEvent] = relationship(back_populates="fields")


#: The tables a query starts from, and therefore the ones row-level security is
#: applied to. Everything else reaches its workspace through a parent.
WORKSPACE_SCOPED: tuple[str, ...] = (
    "api", "project", "secret_ref", "auth_profile", "destination", "connection",
    "run", "input_event",
)
# `dataset` is deliberately absent: it reaches its workspace through the
# connection it belongs to, which is why `connection_id` is not nullable there.
