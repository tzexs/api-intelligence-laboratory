"""The tables. Proposal 0005's diagram, with the types it names.

Three conventions run through all of it:

``id``
    ``BIGINT`` identity, sequential, never a UUID. Declared once in :class:`Row`
    so no table can quietly disagree.

``workspace_id``
    On the seven tables a query starts from — api, project, secret_ref,
    auth_profile, connection, run, input_event — and deliberately nowhere else.
    A child row reaches its workspace through its parent and therefore cannot
    end up in a different one. The trade is a join; the thing it buys is that
    the disagreement cannot be represented.

**Nothing here holds a credential.** ``secret_ref.reference`` is a reference,
``app_user.password_ref`` is a reference, ``connection.config`` is connection
metadata, and ``connection.secret_ref`` names where a password lives rather
than holding one. There is no column a secret value could occupy, which is the same
property the files this mirrors have, kept on purpose rather than by luck.
"""

from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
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
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import (
    DeclarativeBase,
    Mapped,
    declared_attr,
    mapped_column,
    relationship,
)
from sqlalchemy.types import JSON

#: SQLite has one integer type and calls it INTEGER; only an INTEGER PRIMARY KEY
#: gets the implicit rowid alias that makes autoincrement work. So the models say
#: BIGINT and mean INTEGER on SQLite -- one machine and a product, same code.
BigId = BigInteger().with_variant(Integer, "sqlite")

#: The same trick for documents. Generic ``JSON`` renders as PostgreSQL's ``json``
#: type, which stores the source text and supports no index -- so a query over
#: ``api_shape.protocols`` or ``observation.findings`` is a sequential scan and a
#: reparse per row. ``jsonb`` is the one that can be GIN-indexed and asked
#: ``@>``, and those columns exist to be asked. SQLite keeps plain ``JSON``,
#: which it stores as TEXT either way.
Json = JSON().with_variant(JSONB(), "postgresql")


def now() -> datetime:
    return datetime.now(UTC)


class Base(DeclarativeBase):
    """Shared metadata. Documents are portable: JSONB on PostgreSQL, TEXT on SQLite."""

    type_annotation_map = {dict: Json, list: Json}


class Row(Base):
    """Every table's id, declared once so none of them can differ."""

    __abstract__ = True

    id: Mapped[int] = mapped_column(BigId, primary_key=True, autoincrement=True)


#: What a person may be in a workspace. Closed and ordered by capability, the
#: same discipline the predicate vocabulary follows: adding a member requires a
#: case that cannot be expressed without it.
#:
#: The split that earns its place is ``member`` / ``operator``, and it is
#: specific to this product rather than borrowed: ``bench plan`` builds the exact
#: request and **sends nothing**; ``bench run`` sends. That boundary is already
#: in the code, and these roles make it a permission as well.
#:
#: Kept in step with :mod:`lab.access.model` by ``tests/test_permissions.py``
#: rather than imported from it — that module pulls in the whole runtime secrets
#: stack, and the schema should not need it to describe a column.
VIEWER = "viewer"        #: Reads. Runs nothing.
MEMBER = "member"        #: Edits configuration. Dry-run only.
OPERATOR = "operator"    #: Executes against real APIs, and writes to destinations.
ADMIN = "admin"          #: Also secrets, connections and members.
OWNER = "owner"          #: Organisation level. The only one that may publish.

WORKSPACE_ROLES: tuple[str, ...] = (VIEWER, MEMBER, OPERATOR, ADMIN, OWNER)

#: What somebody who works for the platform may be. NULL is the third value and
#: the common one: it means this person works for a customer.
#:
#: `support` gives away nothing on its own — it makes somebody *eligible* for a
#: :class:`StaffGrant` and lets them read platform metadata. `admin` adds
#: provisioning and granting. Neither reads customer data.
SUPPORT = "support"
PLATFORM_ADMIN = "admin"

PLATFORM_ROLES: tuple[str, ...] = (SUPPORT, PLATFORM_ADMIN)


def _role_check(column: str, name: str) -> CheckConstraint:
    """The closed vocabulary, enforced where it cannot be argued with.

    A free-string role column is a permission system arrived at by typo.
    """
    members = ", ".join(f"'{role}'" for role in WORKSPACE_ROLES)
    return CheckConstraint(f"{column} in ({members})", name=name)


class Attributed:
    """``created_by`` and ``updated_by``, for the rows a person makes.

    Nullable and ``SET NULL`` for the reason everything else here is: people
    leave, and "created by somebody who is gone" is a state to render rather
    than an error to raise. It also covers every row that already existed before
    anybody was being recorded.

    Denormalised on purpose. "Who configured this API" is drawn next to the API,
    and it should not be a scan of the change log to find out.
    """

    @declared_attr
    def created_by_id(cls) -> Mapped[int | None]:  # noqa: N805
        return mapped_column(
            BigId, ForeignKey("app_user.id", ondelete="SET NULL"), nullable=True
        )

    @declared_attr
    def updated_by_id(cls) -> Mapped[int | None]:  # noqa: N805
        return mapped_column(
            BigId, ForeignKey("app_user.id", ondelete="SET NULL"), nullable=True
        )


# ---------------------------------------------------------------------------
# Identity
# ---------------------------------------------------------------------------


class Organisation(Row):
    """A customer. The boundary a workspace belongs to and never crosses."""

    __tablename__ = "organisation"

    name: Mapped[str] = mapped_column(Text)
    slug: Mapped[str] = mapped_column(String(80), unique=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    #: How many people may hold a seat -- members plus live invitations, across
    #: the organisation's workspaces. NULL is no limit, which is every
    #: organisation made before a payment could set one (Proposal 0017 §2).
    seat_limit: Mapped[int | None] = mapped_column(Integer, nullable=True)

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
    role: Mapped[str] = mapped_column(String(16), default=OPERATOR)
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
    #: Which platform role this person holds, or NULL — and NULL is almost every
    #: row, because it means "works for a customer".
    #:
    #: **A second axis, not a second spelling of `role`.** `role` above is what
    #: somebody may do *inside a workspace*; this is what they may do to the
    #: platform itself. They were confusing because they shared a vocabulary and
    #: a column name, not because one was redundant.
    #:
    #: It grants **no access to customer data**. `support` is eligible to hold a
    #: :class:`StaffGrant` and can read platform metadata; `admin` can also
    #: provision tenants and grant that access. Reading a customer's
    #: configuration still goes through a grant that expires and says why —
    #: including for `admin`. A platform role that could read any tenant would
    #: make the grant decoration, which is the same argument that keeps the
    #: person who provisions a tenant out of it.
    platform_role: Mapped[str | None] = mapped_column(String(16), nullable=True)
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
        CheckConstraint(
            "platform_role is null or platform_role in ('support', 'admin')",
            name="ck_app_user_platform_role",
        ),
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
    #: When the email carrying this link actually left. NULL means it did not:
    #: on a machine with no SMTP the link is shown on the page instead, and the
    #: two cases have to stay distinguishable — "we emailed you" and "we showed
    #: you a link" are different things to have told somebody.
    sent_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )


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
    role: Mapped[str] = mapped_column(String(16), default=OPERATOR)

    __table_args__ = (
        UniqueConstraint("workspace_id", "user_id", name="uq_workspace_member"),
        _role_check("role", "ck_workspace_member_role"),
    )


# ---------------------------------------------------------------------------
# Definition — what an API is
# ---------------------------------------------------------------------------



#: A payment's two states. ``paid`` is the one that provisions; there is no
#: ``failed`` because a provider that could not charge sends no webhook, and
#: a row that says "failed" would be a claim nobody made.
PAYMENT_PENDING = "pending"
PAYMENT_PAID = "paid"


class Payment(Row):
    """Somebody paid for an organisation, and what that buys (Proposal 0017 §2).

    A platform row, not a workspace one: the organisation it is for may not
    exist yet -- provisioning is what ``paid`` triggers -- so it is keyed by
    the slug that was bought and the address that bought it, with the
    organisation's id filled in once there is one.

    ``provider`` is ``manual`` while there is no public host for a webhook to
    reach; ``bench db payment mark-paid`` does what the webhook will. When a
    real provider lands, ``provider_ref`` holds its session id and nothing
    else here changes -- that is the point of the row.
    """

    __tablename__ = "payment"

    organisation_slug: Mapped[str] = mapped_column(String(80))
    owner_email: Mapped[str] = mapped_column(String(320))
    plan_key: Mapped[str] = mapped_column(String(40))
    amount_cents: Mapped[int] = mapped_column(Integer)
    currency: Mapped[str] = mapped_column(String(3), default="USD")
    #: What the plan buys, copied here at purchase so a later price change
    #: does not rewrite what somebody already paid for.
    seat_limit: Mapped[int] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(16), default=PAYMENT_PENDING)
    provider: Mapped[str] = mapped_column(String(40), default="manual")
    provider_ref: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    paid_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    organisation_id: Mapped[int | None] = mapped_column(
        BigId, ForeignKey("organisation.id", ondelete="SET NULL"), nullable=True
    )

    __table_args__ = (
        CheckConstraint("status in ('pending', 'paid')", name="ck_payment_status"),
    )

class SecretRef(Attributed, Row):
    """A credential reference. Never a credential.

    One row per reference anything in the workspace names -- an API, a target,
    a profile -- created on first sight. Since Proposal 0013 step 2 a
    *declaration* (``secrets/<id>.yaml``, once) is the same row with
    ``secret_key`` set: the name, description, tags and notes somebody wrote
    down about the reference, and who wrote them. A reference merely seen
    keeps ``secret_key`` NULL, so "declared" is one predicate rather than a
    second table, and one reference can never be two rows.
    """

    __tablename__ = "secret_ref"

    workspace_id: Mapped[int] = mapped_column(
        BigId, ForeignKey("workspace.id", ondelete="CASCADE")
    )
    reference: Mapped[str] = mapped_column(Text)
    provider: Mapped[str] = mapped_column(String(32))
    #: The declaration's id. NULL for a reference nobody has declared.
    secret_key: Mapped[str | None] = mapped_column(String(80), nullable=True)
    name: Mapped[str | None] = mapped_column(Text, nullable=True)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    tags: Mapped[list | None] = mapped_column(Json, nullable=True)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    updated_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    __table_args__ = (
        UniqueConstraint("workspace_id", "reference", name="uq_secret_reference"),
        UniqueConstraint("workspace_id", "secret_key", name="uq_secret_key"),
    )


class Api(Attributed, Row):
    """One API's configuration. A corpus entry mirrored, or a workspace record.

    ``origin`` says which, and the two are exclusive (Proposal 0010 §5 step 4:
    an API is a row or a corpus entry, never both). A ``corpus`` row is the
    mirror it always was, regenerated by the sync from ``corpus/<id>/``. A
    ``workspace`` row is the record: somebody added the API through the
    interface, it is attributed to them, and nothing about it is in git.

    ``spec`` is what ``api.yaml`` would say, as JSON, and the columns beside it
    are the projection a query starts from. That is the same arrangement
    ``store_document`` and ``store_operation`` already use, and for the same
    reason: a row should be the file the importer would have written, so that
    running against the API later is a matter of writing the rows out rather
    than of building a second reader. :mod:`lab.apis.materialise` does the
    writing out.
    """

    __tablename__ = "api"

    workspace_id: Mapped[int] = mapped_column(
        BigId, ForeignKey("workspace.id", ondelete="CASCADE")
    )
    api_key: Mapped[str] = mapped_column(String(80))
    #: corpus | workspace. See the class docstring.
    origin: Mapped[str] = mapped_column(String(16), default="corpus")
    #: The ``api.yaml`` document, for a workspace API. NULL for a corpus one,
    #: whose document is the file and would be a second copy here.
    spec: Mapped[dict | None] = mapped_column(Json, nullable=True)
    #: The ``bench.yaml`` document beside it, when the API has one -- the
    #: per-API investigation defaults, including which operations are switched
    #: off. NULL means the API has none, which is the common case.
    bench: Mapped[dict | None] = mapped_column(Json, nullable=True)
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
    #: The ``endpoints/<id>.yaml`` document, for an endpoint of a workspace
    #: API: the importer's own :class:`EndpointDefinition` as JSON, exactly as
    #: ``store_operation.definition`` holds one. NULL for a corpus endpoint,
    #: whose document is the file. The columns below are the projection.
    definition: Mapped[dict | None] = mapped_column(Json, nullable=True)
    method: Mapped[str] = mapped_column(String(10))
    path: Mapped[str] = mapped_column(Text)
    protocol: Mapped[str] = mapped_column(String(16), default="rest_get")
    summary: Mapped[str | None] = mapped_column(Text, nullable=True)
    pagination_style: Mapped[str | None] = mapped_column(String(32), nullable=True)
    pagination_basis: Mapped[str | None] = mapped_column(String(24), nullable=True)
    response_formats: Mapped[list | None] = mapped_column(Json, nullable=True)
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
    protocols: Mapped[dict | None] = mapped_column(Json, nullable=True)
    pagination: Mapped[dict | None] = mapped_column(Json, nullable=True)
    response_formats: Mapped[dict | None] = mapped_column(Json, nullable=True)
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


class Profile(Attributed, Row):
    """An authentication profile: what we can present, by reference."""

    __tablename__ = "auth_profile"

    workspace_id: Mapped[int] = mapped_column(
        BigId, ForeignKey("workspace.id", ondelete="CASCADE")
    )
    profile_key: Mapped[str] = mapped_column(String(80))
    name: Mapped[str] = mapped_column(Text)
    type: Mapped[str] = mapped_column(String(40))
    bound_api_id: Mapped[int | None] = mapped_column(
        BigId, ForeignKey("api.id", ondelete="SET NULL"), nullable=True
    )
    secret_ref_id: Mapped[int | None] = mapped_column(
        BigId, ForeignKey("secret_ref.id", ondelete="SET NULL"), nullable=True
    )
    #: The record's own columns, since Proposal 0013 step 2. The two ids above
    #: are resolved from these at write time and may be NULL; the strings are
    #: what the profile *says*, and what an export writes.
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    parameter: Mapped[str | None] = mapped_column(Text, nullable=True)
    scheme: Mapped[str] = mapped_column(String(40), default="Bearer")
    scopes: Mapped[list | None] = mapped_column(Json, nullable=True)
    secret_ref: Mapped[str | None] = mapped_column(Text, nullable=True)
    bound_api_key: Mapped[str | None] = mapped_column(String(80), nullable=True)
    tags: Mapped[list | None] = mapped_column(Json, nullable=True)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)

    __table_args__ = (
        UniqueConstraint("workspace_id", "profile_key", name="uq_profile_key"),
    )



class Connection(Attributed, Row):
    """How a system data is read *out* of is reached. Never a credential.

    One table for both directions, because they were the same shape: an
    account, a user, some session context, and a credential named by reference.
    ``direction`` says which way data moves through it, and that is the only
    thing that ever differed.

    There was briefly a separate ``destination`` table. It went when the file
    model merged, for the reason the merge happened at all — keeping them apart
    made an ``AuthProfile``, an entity built to describe API authentication, the
    only way a warehouse could name its password.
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
    config: Mapped[dict | None] = mapped_column(Json, nullable=True)
    #: A reference, never a value — the same property the file has. There is no
    #: FK to auth_profile any more: a connection names its own credential.
    secret_ref: Mapped[str | None] = mapped_column(Text, nullable=True)
    #: Which of an API's operations this credential is for, by endpoint id.
    #: Only an ``api`` connection has any (Proposal 0018 §3.2); NULL or empty
    #: means every operation. A selection, never a copy of the endpoints.
    endpoints: Mapped[list | None] = mapped_column(Json, nullable=True)
    #: The row is the record since Proposal 0013 (0010 step 1), and these three
    #: are what the file carried that the mirror never copied: they only matter
    #: once nobody is reading the file.
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)

    #: Deleting a connection deletes its datasets: the owner's decision
    #: (Proposal 0013 §5), and the database does it (``ON DELETE CASCADE``),
    #: which is what ``passive_deletes`` lets it do. The service names what
    #: went, before and after the click.
    datasets: Mapped[list[SourceDataset]] = relationship(
        back_populates="connection", cascade="all, delete-orphan", passive_deletes=True
    )

    __table_args__ = (
        UniqueConstraint("workspace_id", "connection_key", name="uq_connection_key"),
    )


class HeldSecret(Attributed, Row):
    """A password somebody typed, sealed. The one place a value's ciphertext lives.

    Proposal 0018 §3.4. Not a column on ``connection``: no model in this
    repository has a field a value could occupy, and this row is how that
    stays true while a person who will not stand up a vault can still type a
    password. The connection names the row by reference --
    ``held:connection/<id>`` -- and ``connection_id`` cascades, so the
    password goes with the connection that owns it.

    ``key_ref`` is where the key that sealed it lives, in provider form. The
    key is never in this database: a backup restored without it holds
    ciphertext nobody can open, which is reported as *unresolved* and named,
    never as a missing password.
    """

    __tablename__ = "held_secret"

    workspace_id: Mapped[int] = mapped_column(
        BigId, ForeignKey("workspace.id", ondelete="CASCADE")
    )
    #: What the reference addresses after ``held:``. ``connection/<id>`` today.
    path: Mapped[str] = mapped_column(String(200))
    connection_id: Mapped[int | None] = mapped_column(
        BigId, ForeignKey("connection.id", ondelete="CASCADE"), nullable=True
    )
    ciphertext: Mapped[str] = mapped_column(Text)
    key_ref: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)

    __table_args__ = (
        UniqueConstraint("workspace_id", "path", name="uq_held_secret_path"),
    )


class SourceDataset(Attributed, Row):
    """One saved query, and the connection it runs on.

    Named ``SourceDataset`` in Python and ``dataset`` in SQL. The class name
    carried the disambiguation from the day ``dataset`` had a second, unrelated
    meaning in this schema — ``plan.dataset_path``, the JSON path inside an API
    response where records live. That column is ``record_path`` now, so the
    collision is gone; the class name stays because renaming it buys nothing,
    and the table name stays plain because that is what somebody writing SQL
    will reach for.

    ``connection_id`` is NOT nullable and cascades, and that is the one place
    this schema departs from "a reference may dangle". The service once left a
    dataset standing when its connection went, on the argument that SQL is
    authored work; the owner decided otherwise on 2026-09-07 (Proposal 0013
    §5): a dataset is a query *on a connection*, and without one it is a note
    that would still be offered as a pipeline source. The interface names the
    datasets before the click and after it.

    ``workspace_id`` is here too, the eighth table to carry it, since the row
    became the record: "every dataset in the workspace" is a query that starts
    here, and the isolation policy filters on it directly rather than through
    a join.
    """

    __tablename__ = "dataset"

    workspace_id: Mapped[int] = mapped_column(
        BigId, ForeignKey("workspace.id", ondelete="CASCADE")
    )
    connection_id: Mapped[int] = mapped_column(
        BigId, ForeignKey("connection.id", ondelete="CASCADE")
    )
    dataset_key: Mapped[str] = mapped_column(String(80))
    name: Mapped[str] = mapped_column(Text)
    sql: Mapped[str] = mapped_column(Text)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)

    connection: Mapped[Connection] = relationship(back_populates="datasets")

    __table_args__ = (
        UniqueConstraint("workspace_id", "dataset_key", name="uq_dataset_key"),
    )


# ---------------------------------------------------------------------------
# Intent — what a person decided
# ---------------------------------------------------------------------------


class Project(Attributed, Row):
    """An investigation. ``status`` carries the pause lock.

    The record since Proposal 0013 step 3: written by ``lab.projects.registry``,
    attributed, with a ``change_event`` per write. Deleting one takes its
    memberships, saved requests and plans with it -- they are the project's,
    not the workspace's -- and leaves every run alone, because a run recorded
    what actually happened and deleting the asker cannot make it un-happen.
    """

    __tablename__ = "project"

    workspace_id: Mapped[int] = mapped_column(
        BigId, ForeignKey("workspace.id", ondelete="CASCADE")
    )
    project_key: Mapped[str] = mapped_column(String(80))
    name: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(16), default="active")
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    tags: Mapped[list | None] = mapped_column(Json, nullable=True)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    #: The connection this project reads from -- at most one (Proposal 0018
    #: §3.3): what the project *says*, and what that resolved to.
    source_connection_key: Mapped[str | None] = mapped_column(String(80), nullable=True)
    source_connection_id: Mapped[int | None] = mapped_column(
        BigId, ForeignKey("connection.id", ondelete="SET NULL"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)

    apis: Mapped[list[ProjectApi]] = relationship(
        back_populates="project", cascade="all, delete-orphan"
    )
    destinations: Mapped[list[ProjectDestination]] = relationship(
        back_populates="project", cascade="all, delete-orphan"
    )
    saved_requests: Mapped[list[SavedRequest]] = relationship(
        back_populates="project", cascade="all, delete-orphan"
    )
    plans: Mapped[list[Plan]] = relationship(
        back_populates="project", cascade="all, delete-orphan"
    )
    ingestion_plans: Mapped[list[IngestionPlan]] = relationship(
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
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)

    project: Mapped[Project] = relationship(back_populates="apis")

    __table_args__ = (
        UniqueConstraint("project_id", "api_key", name="uq_project_api_key"),
    )


class ProjectDestination(Row):
    """A project referencing a connection it writes to.

    ``destination_id`` points at ``connection``: a destination is a connection
    with ``direction="destination"``, and the column keeps its name because that
    is what the project files and the plan screens call it.
    """

    __tablename__ = "project_destination"

    project_id: Mapped[int] = mapped_column(
        BigId, ForeignKey("project.id", ondelete="CASCADE")
    )
    destination_id: Mapped[int | None] = mapped_column(
        BigId, ForeignKey("connection.id", ondelete="SET NULL"), nullable=True
    )
    destination_key: Mapped[str] = mapped_column(String(80))
    added_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)

    project: Mapped[Project] = relationship(back_populates="destinations")

    __table_args__ = (
        UniqueConstraint(
            "project_id", "destination_key", name="uq_project_destination_key"
        ),
    )


class SavedRequest(Attributed, Row):
    """The caller layer, persisted. Never a snapshot of the endpoint.

    Three pointers and a delta, and the pointers are strings first: ``api_key``,
    ``endpoint_key``, ``target_key`` and ``auth_profile_key`` are what the
    request *says*, and the two ids beside them are what the database could
    resolve those to. A pointer whose target has left the corpus keeps its
    string and loses its id, which is the state the interface renders as
    ``missing`` rather than dropping the request.
    """

    __tablename__ = "saved_request"

    project_id: Mapped[int] = mapped_column(
        BigId, ForeignKey("project.id", ondelete="CASCADE")
    )
    endpoint_id: Mapped[int | None] = mapped_column(
        BigId, ForeignKey("endpoint.id", ondelete="SET NULL"), nullable=True
    )
    request_key: Mapped[str] = mapped_column(String(120))
    name: Mapped[str] = mapped_column(Text)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    api_key: Mapped[str] = mapped_column(String(80))
    endpoint_key: Mapped[str] = mapped_column(String(160))
    #: The target the request pinned, by id. NULL means the API's own
    #: configuration, explicitly -- never "inherit a default from somewhere".
    target_key: Mapped[str | None] = mapped_column(String(80), nullable=True)
    auth_profile_key: Mapped[str | None] = mapped_column(String(80), nullable=True)
    auth_profile_id: Mapped[int | None] = mapped_column(
        BigId, ForeignKey("auth_profile.id", ondelete="SET NULL"), nullable=True
    )
    #: The ``api`` connection this request calls through (Proposal 0018 §3.1),
    #: the same way: what it *says*, and what that resolved to.
    connection_key: Mapped[str | None] = mapped_column(String(80), nullable=True)
    connection_id: Mapped[int | None] = mapped_column(
        BigId, ForeignKey("connection.id", ondelete="SET NULL"), nullable=True
    )
    parameters: Mapped[dict | None] = mapped_column(Json, nullable=True)
    headers: Mapped[dict | None] = mapped_column(Json, nullable=True)
    accept: Mapped[str | None] = mapped_column(String(120), nullable=True)
    #: Whatever the endpoint takes as a body. JSON because that is what a
    #: request body is here; a string, a list and a mapping are all valid.
    body: Mapped[dict | None] = mapped_column(Json, nullable=True)
    date_window: Mapped[dict | None] = mapped_column(Json, nullable=True)
    experiments: Mapped[list | None] = mapped_column(Json, nullable=True)
    experiment_config: Mapped[dict | None] = mapped_column(Json, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)

    project: Mapped[Project] = relationship(back_populates="saved_requests")

    __table_args__ = (
        UniqueConstraint("project_id", "request_key", name="uq_saved_request_key"),
    )


class Plan(Attributed, Row):
    """A source, a destination, and the decision a person confirmed.

    Two references and one decision, and the references are strings first for
    the reason ``saved_request`` gives. ``saved_request_key`` is required --
    a plan whose source is unknown could never resolve into anything, and the
    registry refuses one at creation -- while ``destination_key`` may be NULL,
    because a plan with no destination chosen yet is an ordinary draft.
    """

    __tablename__ = "plan"

    project_id: Mapped[int] = mapped_column(
        BigId, ForeignKey("project.id", ondelete="CASCADE")
    )
    plan_key: Mapped[str] = mapped_column(String(120))
    name: Mapped[str] = mapped_column(Text)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    saved_request_key: Mapped[str] = mapped_column(String(120))
    saved_request_id: Mapped[int | None] = mapped_column(
        BigId, ForeignKey("saved_request.id", ondelete="SET NULL"), nullable=True
    )
    destination_key: Mapped[str | None] = mapped_column(String(80), nullable=True)
    destination_id: Mapped[int | None] = mapped_column(
        BigId, ForeignKey("connection.id", ondelete="SET NULL"), nullable=True
    )
    record_path: Mapped[str | None] = mapped_column(Text, nullable=True)
    destination_table: Mapped[str | None] = mapped_column(Text, nullable=True)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)

    project: Mapped[Project] = relationship(back_populates="plans")

    __table_args__ = (UniqueConstraint("project_id", "plan_key", name="uq_plan_key"),)


#: What a step runs. Closed, because each kind resolves through a different
#: table and a fourth would need a fourth column here, not a string.
STEP_REQUEST = "request"
STEP_DATASET = "dataset"
STEP_WRITE = "write"
STEP_KINDS: tuple[str, ...] = (STEP_REQUEST, STEP_DATASET, STEP_WRITE)


class IngestionPlan(Attributed, Row):
    """A project's ordered steps, and the values that flow between them.

    Proposal 0015, stage 1. Not the ``plan`` table above: that row is a
    *sync* -- one source, one destination, one call -- and keeps its name in
    the schema and its ``/plans`` route until it is renamed in a change of its
    own. This is the thing the owner calls an ingestion plan: a step runs
    something the project already holds, a later step may run once per record
    of the one before it, and a binding carries a field of one step's output
    into a parameter of another's.

    Nothing about an API, a query or a warehouse is copied here. A step names a
    saved request, a dataset or a connection by key, and the id beside the key
    is what the database could resolve it to -- NULL when the thing named
    leaves, which is a state to render and not a reason to delete the plan.
    """

    __tablename__ = "ingestion_plan"

    project_id: Mapped[int] = mapped_column(
        BigId, ForeignKey("project.id", ondelete="CASCADE")
    )
    plan_key: Mapped[str] = mapped_column(String(120))
    name: Mapped[str] = mapped_column(Text)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)

    project: Mapped[Project] = relationship(back_populates="ingestion_plans")
    steps: Mapped[list[IngestionStep]] = relationship(
        back_populates="plan", cascade="all, delete-orphan",
        order_by="IngestionStep.position",
    )

    __table_args__ = (
        UniqueConstraint("project_id", "plan_key", name="uq_ingestion_plan_key"),
    )


class IngestionStep(Row):
    """One step of a plan: what it runs, and whether it runs once or per record.

    ``position`` is the order, and the order is the graph: a binding may only
    read from a step with a smaller position, which is what keeps a plan
    acyclic by construction rather than by a check (0015 §3).

    ``for_each`` is a record path in the *previous* step's output, in the
    notation ``plan.record_path`` already uses. NULL means the step runs once.

    Three nullable foreign keys where one would be tidier, because the three
    kinds resolve through three tables and a single untyped id could not say
    which. Exactly one is set, by ``kind``; the rest stay NULL.
    """

    __tablename__ = "ingestion_step"

    plan_id: Mapped[int] = mapped_column(
        BigId, ForeignKey("ingestion_plan.id", ondelete="CASCADE")
    )
    step_key: Mapped[str] = mapped_column(String(80))
    position: Mapped[int] = mapped_column(Integer)
    kind: Mapped[str] = mapped_column(String(16))
    #: What the step says it runs: a saved request key, a dataset key or a
    #: connection key, depending on ``kind``.
    runs_key: Mapped[str] = mapped_column(String(120))
    saved_request_id: Mapped[int | None] = mapped_column(
        BigId, ForeignKey("saved_request.id", ondelete="SET NULL"), nullable=True
    )
    dataset_id: Mapped[int | None] = mapped_column(
        BigId, ForeignKey("dataset.id", ondelete="SET NULL"), nullable=True
    )
    connection_id: Mapped[int | None] = mapped_column(
        BigId, ForeignKey("connection.id", ondelete="SET NULL"), nullable=True
    )
    for_each: Mapped[str | None] = mapped_column(Text, nullable=True)
    note: Mapped[str | None] = mapped_column(Text, nullable=True)

    plan: Mapped[IngestionPlan] = relationship(back_populates="steps")
    bindings: Mapped[list[StepBinding]] = relationship(
        back_populates="step", cascade="all, delete-orphan",
        order_by="StepBinding.into_parameter",
    )

    __table_args__ = (
        UniqueConstraint("plan_id", "step_key", name="uq_ingestion_step_key"),
        UniqueConstraint("plan_id", "position", name="uq_ingestion_step_position"),
        CheckConstraint(
            "kind in ('request', 'dataset', 'write')", name="ck_ingestion_step_kind"
        ),
    )


class StepBinding(Row):
    """This parameter of this step takes its value from that field of an earlier step.

    ``from_step_key`` is a key rather than a foreign key on purpose: the step it
    names is in the same plan, so it cannot be deleted without this row going
    with it, and the constraint that matters -- *earlier*, by position -- is
    not one a foreign key can express. The model checks it on every load.
    """

    __tablename__ = "step_binding"

    step_id: Mapped[int] = mapped_column(
        BigId, ForeignKey("ingestion_step.id", ondelete="CASCADE")
    )
    into_parameter: Mapped[str] = mapped_column(String(120))
    from_step_key: Mapped[str] = mapped_column(String(80))
    #: A normalised record path in the earlier step's output.
    path: Mapped[str] = mapped_column(Text)
    note: Mapped[str | None] = mapped_column(Text, nullable=True)

    step: Mapped[IngestionStep] = relationship(back_populates="bindings")

    __table_args__ = (
        UniqueConstraint("step_id", "into_parameter", name="uq_step_binding_into"),
    )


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
    #: Which plan asked for it, when one did. A key rather than a foreign key,
    #: for the same reason `saved_request_key` is: a run has to outlive the plan
    #: that caused it. It is also what lets a *queued* run be executed later —
    #: the queue carries an id, and the row has to say what to do with it.
    plan_key: Mapped[str | None] = mapped_column(String(120), nullable=True)
    user_id: Mapped[int | None] = mapped_column(
        BigId, ForeignKey("app_user.id", ondelete="SET NULL"), nullable=True
    )
    run_key: Mapped[str] = mapped_column(String(64))
    dry_run: Mapped[bool] = mapped_column(Boolean, default=False)
    #: queued | running | succeeded | failed | cancelled.
    #:
    #: Every run recorded so far was executed inline and was therefore already
    #: over by the time anybody could read the row, so the column would have been
    #: derivable from `finished_at`. It stops being derivable the moment a run is
    #: queued: `queued` and `running` are different facts, and a run that failed
    #: to start never gets a `finished_at` at all.
    status: Mapped[str] = mapped_column(String(16), default="succeeded")
    #: manual | scheduled | api | agent. Who or what asked for it. The reason
    #: this is not inferable from `user_id` is that a scheduled run has no user
    #: and is not the same thing as an unattributed one.
    trigger: Mapped[str] = mapped_column(String(16), default="manual")
    #: Set when a queued run failed before it could record anything else.
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    queued_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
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
        # The queue's own query: "what is waiting". Partial would be tighter,
        # but this stays one index that works on SQLite too.
        Index("ix_run_status", "status", "queued_at"),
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
    findings: Mapped[dict | None] = mapped_column(Json, nullable=True)

    run: Mapped[Run] = relationship(back_populates="observations")

    __table_args__ = (Index("ix_observation_experiment", "experiment"),)


class Load(Row):
    """A write into a destination: what went where, and how many rows."""

    __tablename__ = "load"

    run_id: Mapped[int] = mapped_column(BigId, ForeignKey("run.id", ondelete="CASCADE"))
    destination_id: Mapped[int | None] = mapped_column(
        BigId, ForeignKey("connection.id", ondelete="SET NULL"), nullable=True
    )
    table_name: Mapped[str | None] = mapped_column(Text, nullable=True)
    row_count: Mapped[int | None] = mapped_column(Integer, nullable=True)
    mode: Mapped[str | None] = mapped_column(String(16), nullable=True)
    at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


# ---------------------------------------------------------------------------
# The Store — what may be taken, and who has taken what
# ---------------------------------------------------------------------------


class StoreListing(Row):
    """One API offered in the Store.

    Two kinds of row share this table, and ``source`` says which. A ``catalog``
    row came from a curated markdown table: it knows what the API is and where
    its documentation lives, and nothing about how to call it. A ``corpus`` row
    is an API that is actually in ``corpus/`` with its endpoints imported;
    ``api_key`` names it, and the library file (:mod:`lab.library`) is still the
    record of the team having vouched for it -- this row is that fact, mirrored,
    so both kinds can be searched and held the same way.

    **Not workspace-scoped, on purpose.** Proposal 0005 made the Store the one
    place that crosses organisations: a listing is offered to everybody, and a
    ``workspace_id`` here would make it one customer's. What *is* per person is
    the holding, :class:`LibraryEntry`.

    The nullable columns mean *unknown*, never "none". The first catalog says
    "Varies" for authentication on every one of its 496 rows, and a listing that
    stored that word would be asserting something nobody checked.
    """

    __tablename__ = "store_listing"

    listing_key: Mapped[str] = mapped_column(String(120), unique=True)
    name: Mapped[str] = mapped_column(Text)
    provider: Mapped[str | None] = mapped_column(Text, nullable=True)
    #: Brazil | Europe | United States, as the catalog names them. Free text
    #: rather than a closed vocabulary because a catalog decides its regions.
    region: Mapped[str | None] = mapped_column(String(80), nullable=True)
    category: Mapped[str | None] = mapped_column(Text, nullable=True)
    url: Mapped[str | None] = mapped_column(Text, nullable=True)
    documentation_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    auth: Mapped[str | None] = mapped_column(String(40), nullable=True)
    pricing: Mapped[str | None] = mapped_column(String(40), nullable=True)
    rate_limit: Mapped[str | None] = mapped_column(Text, nullable=True)
    protocol: Mapped[str | None] = mapped_column(String(40), nullable=True)
    formats: Mapped[list | None] = mapped_column(Json, nullable=True)
    pagination: Mapped[str | None] = mapped_column(String(40), nullable=True)
    webhooks: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    streaming: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    suggested_project: Mapped[str | None] = mapped_column(Text, nullable=True)
    difficulty: Mapped[str | None] = mapped_column(Text, nullable=True)
    difficulty_level: Mapped[int | None] = mapped_column(Integer, nullable=True)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    #: catalog | corpus.
    source: Mapped[str] = mapped_column(String(16), default="catalog")
    #: Which catalog file this row came from, for a `catalog` row.
    catalog: Mapped[str | None] = mapped_column(String(120), nullable=True)
    #: The corpus id, for a `corpus` row. Unique when set: two listings for one
    #: API would be two answers to "is this in the Store".
    api_key: Mapped[str | None] = mapped_column(String(80), nullable=True)
    #: On the shelf. A catalog row is on it from the seed -- the Store shows the
    #: catalog, and `declined_at` is what takes a row off (Proposal 0012) -- and
    #: a corpus row is on it once the owner vouched for the API. A withdrawn
    #: listing keeps its row with this off, so a holding that points at one
    #: keeps pointing at something.
    published: Mapped[bool] = mapped_column(Boolean, default=True)
    #: Where an OpenAPI document for this API was found, when one was: named by
    #: the catalog, or found by `bench store prepare`. Shown on the review screen
    #: before anybody approves, because the document is what gets imported.
    spec_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    #: found | not_found | error. NULL is "nobody has looked", which is a
    #: different state from "looked and found nothing".
    preparation: Mapped[str | None] = mapped_column(String(16), nullable=True)
    preparation_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    prepared_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    #: Where `auth`, `protocol`, `pagination`, `formats`, `webhooks` and
    #: `streaming` came from: `documented` (read out of an OpenAPI document),
    #: `heuristic` (keywords on a documentation page), NULL (the catalog's own
    #: word). One basis per row rather than one per cell, because the cells
    #: are filled in one pass from one source; the interface says which.
    basis: Mapped[str | None] = mapped_column(String(16), nullable=True)
    #: The owner's decision not to offer this one, and why. A state rather than
    #: a deletion, for the reason a rejected library entry is.
    declined_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    review_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)

    holdings: Mapped[list[LibraryEntry]] = relationship(
        back_populates="listing", cascade="all, delete-orphan"
    )
    document: Mapped[StoreDocument | None] = relationship(
        back_populates="listing", cascade="all, delete-orphan", uselist=False
    )

    __table_args__ = (
        CheckConstraint("source in ('catalog', 'corpus')", name="ck_store_listing_source"),
        CheckConstraint(
            "preparation is null or preparation in ('found', 'not_found', 'error')",
            name="ck_store_listing_preparation",
        ),
        CheckConstraint(
            "basis is null or basis in ('documented', 'heuristic')",
            name="ck_store_listing_basis",
        ),
        UniqueConstraint("api_key", name="uq_store_listing_api_key"),
        Index("ix_store_listing_region", "region"),
        Index("ix_store_listing_category", "category"),
        Index("ix_store_listing_source", "source", "published"),
    )


class LibraryEntry(Row):
    """One person holding one listing in their own library.

    The row is the record, not a mirror of a file -- the first such row in this
    schema, and the reason is that a holding is about a person and a listing,
    neither of which is a file. It is what answers "what are people bringing
    in", which is the question the Store exists to be asked.

    ``holder_key`` is the session subject -- ``db:<id>`` for an account somebody
    signed up for, the declared id for one written as a file -- kept beside the
    foreign key the way every other reference in this schema is, so the trail
    outlives the ``app_user`` row. **NULL is the local operator**: an
    installation with no accounts has one person, and their library is the
    workspace's. Two NULLs are distinct to a unique constraint, so that case is
    kept to one row by the code that writes it rather than by the database.

    ``origin`` says how it got here: ``store`` (taken with the button),
    ``project`` (added to a project, which implies holding it), ``owner`` (the
    person built it), ``file`` (declared in a library file before this table).
    """

    __tablename__ = "library_entry"

    listing_id: Mapped[int] = mapped_column(
        BigId, ForeignKey("store_listing.id", ondelete="CASCADE")
    )
    user_id: Mapped[int | None] = mapped_column(
        BigId, ForeignKey("app_user.id", ondelete="CASCADE"), nullable=True
    )
    holder_key: Mapped[str | None] = mapped_column(String(80), nullable=True)
    origin: Mapped[str] = mapped_column(String(16), default="store")
    added_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)

    listing: Mapped[StoreListing] = relationship(back_populates="holdings")

    __table_args__ = (
        CheckConstraint(
            "origin in ('store', 'project', 'owner', 'file')", name="ck_library_entry_origin"
        ),
        UniqueConstraint("holder_key", "listing_id", name="uq_library_entry_holder"),
        Index("ix_library_entry_holder", "holder_key"),
    )


class StoreDocument(Row):
    """The OpenAPI document a listing's operations were read from, kept whole.

    One per listing. ``uri`` is where it came from: a URL, or
    ``bundled:<file>`` for one this package ships. For a URL, the bytes are
    here, so that building the API later -- in a workspace, from a confirmed
    base URL -- refetches nothing and builds from the document a person saw
    (Proposal 0012 §3); the URL may answer differently tomorrow. For a shipped
    document ``content`` is empty and the package is read instead: it cannot
    drift, the ``sha256`` beside it pins which bytes were read, and a copy in
    every database would cost the document's whole size for nothing.
    ``lab.store.registry.document_bytes`` is the one reader and hides the
    difference. What the
    document declares about itself -- title, version, servers, how many
    operations -- is beside the bytes so the shelf can say it without parsing
    them. The servers are what the document *declares*; nothing here confirms
    them, and nothing can be called from this row.

    Not workspace-scoped, like the rest of the Store: a document read once is
    read for every organisation on the installation.
    """

    __tablename__ = "store_document"

    listing_id: Mapped[int] = mapped_column(
        BigId, ForeignKey("store_listing.id", ondelete="CASCADE")
    )
    uri: Mapped[str] = mapped_column(Text)
    media_type: Mapped[str] = mapped_column(String(80))
    sha256: Mapped[str] = mapped_column(String(64))
    byte_length: Mapped[int] = mapped_column(Integer)
    content: Mapped[bytes] = mapped_column(LargeBinary)
    title: Mapped[str | None] = mapped_column(Text, nullable=True)
    openapi_version: Mapped[str | None] = mapped_column(String(16), nullable=True)
    api_version: Mapped[str | None] = mapped_column(Text, nullable=True)
    #: The servers the document declares, as it declares them. Unconfirmed.
    servers: Mapped[list | None] = mapped_column(Json, nullable=True)
    operation_count: Mapped[int] = mapped_column(Integer, default=0)
    read_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)

    listing: Mapped[StoreListing] = relationship(back_populates="document")
    operations: Mapped[list[StoreOperation]] = relationship(
        back_populates="document", cascade="all, delete-orphan"
    )

    __table_args__ = (
        UniqueConstraint("listing_id", name="uq_store_document_listing"),
    )


class StoreOperation(Row):
    """One operation a listing's document declares, as the importer read it.

    ``definition`` is the importer's own ``EndpointDefinition`` as JSON --
    exactly what ``bench import`` would have written to
    ``corpus/<id>/endpoints/<key>.yaml`` -- so there is one reader of documents
    in this repository and a row is the file it would have been. The columns
    beside it are what a shelf and a search need without opening it: method,
    path, summary, how many parameters, pagination and its basis, the response
    formats. ``pagination_style`` is nullable and NULL means unknown, the same
    rule ``endpoint`` follows. A document that declares no server leaves
    ``operation.server`` as ``unknown`` inside the definition, which is what
    the corpus already says when it does not know.
    """

    __tablename__ = "store_operation"

    document_id: Mapped[int] = mapped_column(
        BigId, ForeignKey("store_document.id", ondelete="CASCADE")
    )
    listing_id: Mapped[int] = mapped_column(
        BigId, ForeignKey("store_listing.id", ondelete="CASCADE")
    )
    operation_key: Mapped[str] = mapped_column(String(160))
    method: Mapped[str] = mapped_column(String(10))
    path: Mapped[str] = mapped_column(Text)
    summary: Mapped[str | None] = mapped_column(Text, nullable=True)
    tags: Mapped[list | None] = mapped_column(Json, nullable=True)
    deprecated: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    parameter_count: Mapped[int] = mapped_column(Integer, default=0)
    pagination_style: Mapped[str | None] = mapped_column(String(32), nullable=True)
    pagination_basis: Mapped[str | None] = mapped_column(String(24), nullable=True)
    response_formats: Mapped[list | None] = mapped_column(Json, nullable=True)
    definition: Mapped[dict] = mapped_column(Json)

    document: Mapped[StoreDocument] = relationship(back_populates="operations")

    __table_args__ = (
        UniqueConstraint("document_id", "operation_key", name="uq_store_operation_key"),
        Index("ix_store_operation_listing", "listing_id"),
    )


# ---------------------------------------------------------------------------
# The exceptions — invitations, and platform access into a customer's workspace
# ---------------------------------------------------------------------------


class Invitation(Row):
    """Somebody asked to join, by email, before they have an account.

    The owner is whoever created the organisation and is not expected to do the
    work; electing somebody of nearly equal standing has to be possible with an
    email address and nothing else. That is what this table is.

    The token is a digest, like a session's and like an email verification's: the
    value that lands in somebody's inbox is a credential, and a table of live
    invitations is a table worth stealing.
    """

    __tablename__ = "invitation"

    organisation_id: Mapped[int] = mapped_column(
        BigId, ForeignKey("organisation.id", ondelete="CASCADE")
    )
    #: NULL means "into the organisation"; set means "into this one workspace".
    workspace_id: Mapped[int | None] = mapped_column(
        BigId, ForeignKey("workspace.id", ondelete="CASCADE"), nullable=True
    )
    email: Mapped[str] = mapped_column(String(320))
    #: What they become on accepting. Constrained to the closed vocabulary, so an
    #: invitation cannot smuggle in a role that does not exist.
    role: Mapped[str] = mapped_column(String(16), default=MEMBER)
    invited_by_id: Mapped[int | None] = mapped_column(
        BigId, ForeignKey("app_user.id", ondelete="SET NULL"), nullable=True
    )
    token_hash: Mapped[bytes] = mapped_column(LargeBinary(32), unique=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    accepted_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    accepted_user_id: Mapped[int | None] = mapped_column(
        BigId, ForeignKey("app_user.id", ondelete="SET NULL"), nullable=True
    )

    __table_args__ = (
        _role_check("role", "ck_invitation_role"),
        Index("ix_invitation_email", "email"),
    )


class StaffGrant(Row):
    """One platform employee, one customer workspace, until a date.

    **The most dangerous row in this schema, and the design is what makes it
    survivable.** Reading somebody else's workspace is the single exception to
    the rule everything else enforces, so it is a row rather than a role: it
    names who, which workspace, until when, why, and who allowed it.

    Three properties, and each is load-bearing:

    ``expires_at`` is NOT NULL
        There are no permanent grants. Access that never expires becomes, within
        a year, the sum of everything anybody ever needed once.
    ``reason`` is NOT NULL
        A grant nobody had to justify is a grant nobody will review.
    ``level`` is ``read`` and nothing else, today
        Diagnosing covers nearly all real support, and it is the only version
        that is easy to defend to the customer whose data it is.

    **This does not weaken row-level security.** It is not a bypass and grants no
    database privilege: it decides which ``workspace_id`` a session may be
    scoped to. The policy still runs, unchanged, on every row.

    Deliberately **not** in :data:`WORKSPACE_SCOPED`. It is read in order to
    decide what a session may scope to, so a policy on it would have to be
    satisfied before the thing it decides had been decided.

    Held only by somebody with a ``platform_role``. That role on its own grants
    nothing here — it makes a person *eligible*, and this row is the access.
    """

    __tablename__ = "staff_grant"

    user_id: Mapped[int] = mapped_column(
        BigId, ForeignKey("app_user.id", ondelete="CASCADE")
    )
    workspace_id: Mapped[int] = mapped_column(
        BigId, ForeignKey("workspace.id", ondelete="CASCADE")
    )
    granted_by_id: Mapped[int | None] = mapped_column(
        BigId, ForeignKey("app_user.id", ondelete="SET NULL"), nullable=True
    )
    #: `read` today, and the column exists so widening it later is a value rather
    #: than a migration. Anything above read has to be in the customer contract.
    level: Mapped[str] = mapped_column(String(16), default="read")
    reason: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    revoked_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    __table_args__ = (
        CheckConstraint("level in ('read')", name="ck_staff_grant_level"),
        Index("ix_staff_grant_user", "user_id", "workspace_id"),
    )


# ---------------------------------------------------------------------------
# Audit — what changed, and who changed it
# ---------------------------------------------------------------------------


class ChangeEvent(Row):
    """One change somebody made, and the identity behind it.

    **Not** :class:`InputEvent`. The two look alike and carry opposite
    guarantees, which is why they are two tables:

    ``input_event``
        what somebody *tried*, abandoned attempts included; a failed write is
        swallowed, because telemetry that breaks a create flow is worse than no
        telemetry; kept for twelve months and then aggregated.
    ``change_event``
        what actually *changed*; a failed write **fails the operation**, because
        an audit trail with holes in it is not an audit trail; kept as long as
        the account it belongs to.

    One table cannot hold both, and merging them means either the audit trail is
    deleted at twelve months or the research table is kept forever.
    """

    __tablename__ = "change_event"

    workspace_id: Mapped[int] = mapped_column(
        BigId, ForeignKey("workspace.id", ondelete="CASCADE")
    )
    #: Nullable and SET NULL: a person can be deleted and their changes stay.
    #: That is the entire point of an audit trail.
    actor_user_id: Mapped[int | None] = mapped_column(
        BigId, ForeignKey("app_user.id", ondelete="SET NULL"), nullable=True
    )
    #: Reserved for the day an agent acts inside the product — Proposal 0006.
    #: A plain id rather than a foreign key, because the `agent` table does not
    #: exist yet and should not be created for a caller that does not exist.
    actor_agent_id: Mapped[int | None] = mapped_column(BigId, nullable=True)
    #: Kept beside the id, the way every other reference in this schema is, so
    #: the trail survives the person's row being deleted.
    actor_key: Mapped[str | None] = mapped_column(String(80), nullable=True)
    object_type: Mapped[str] = mapped_column(String(32))
    object_id: Mapped[int | None] = mapped_column(BigId, nullable=True)
    object_key: Mapped[str | None] = mapped_column(String(160), nullable=True)
    #: created | updated | deleted | member_added | member_removed | role_changed
    action: Mapped[str] = mapped_column(String(24))
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)

    fields: Mapped[list[ChangeField]] = relationship(
        back_populates="event", cascade="all, delete-orphan"
    )

    __table_args__ = (
        Index("ix_change_event_object", "object_type", "object_key"),
        Index("ix_change_event_at", "at"),
        Index("ix_change_event_actor", "actor_user_id"),
    )


class ChangeField(Row):
    """One field that changed, before and after.

    Values pass the same :func:`lab.db.telemetry.classify` as telemetry does:
    enums, hosts, URLs, numbers and references verbatim, free text hashed, and
    anything credential-shaped refused. **An audit trail is not a reason to
    start storing secrets** — "who changed the API key reference, and when" is
    answerable without ever holding a value, and two digests differing is proof
    that something changed without saying what it became.
    """

    __tablename__ = "change_field"

    event_id: Mapped[int] = mapped_column(
        BigId, ForeignKey("change_event.id", ondelete="CASCADE")
    )
    field: Mapped[str] = mapped_column(String(80))
    value_class: Mapped[str] = mapped_column(String(16))
    from_value: Mapped[str | None] = mapped_column(Text, nullable=True)
    to_value: Mapped[str | None] = mapped_column(Text, nullable=True)
    from_hash: Mapped[bytes | None] = mapped_column(LargeBinary(32), nullable=True)
    to_hash: Mapped[bytes | None] = mapped_column(LargeBinary(32), nullable=True)

    event: Mapped[ChangeEvent] = relationship(back_populates="fields")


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

    #: NOT NULL, unlike every other "we do not know" column in this schema, and
    #: the exception is on purpose: this is the column row-level security
    #: filters on. ``NULL = 42`` is NULL rather than false, so a NULL here is a
    #: row no scoped query can ever see and no enforced policy will accept. An
    #: event nobody can attribute goes to the workspace named by
    #: ``lab.db.engine.UNATTRIBUTED_SLUG`` — "unattributed" is a workspace here,
    #: not an absence.
    workspace_id: Mapped[int] = mapped_column(
        BigId, ForeignKey("workspace.id", ondelete="CASCADE")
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
    "api", "project", "secret_ref", "auth_profile", "connection", "dataset", "run",
    "input_event", "change_event", "held_secret",
)
# `document` was here for two revisions with no writer and no reader; a table
# with no writer is a promise in the schema rather than a design, so it went
# (c05c5e53138e). It returns with the upload path, Proposal 0010 step 4.
# `dataset` is deliberately absent: it reaches its workspace through the
# connection it belongs to, which is why `connection_id` is not nullable there.

#: The only tables the platform console may read, and the whole list fits here
#: because it is short on purpose.
#:
#: The console answers "which customers exist, who owns them, who has been given
#: access to what". It does not answer "what are Acme's APIs", and the way it is
#: stopped from answering that is **not** a rule in the console's code: the
#: database role it connects as has no privilege on any other table. A bug in
#: the console cannot leak a customer's configuration, because reading it is not
#: something that role can do.
#:
#: Same move as ``FORCE ROW LEVEL SECURITY``: make the guarantee an absence of
#: privilege rather than the presence of a check.
#:
#: Auth material is absent deliberately. ``session``, ``account_identity``,
#: ``email_verification`` and ``app_setting`` are platform tables and the console
#: still has no business in them — a console that could read a session table
#: could impersonate anybody in it.
CONSOLE_READABLE: tuple[str, ...] = (
    "organisation",
    "workspace",
    "app_user",
    "workspace_member",
    "invitation",
    "staff_grant",
)
