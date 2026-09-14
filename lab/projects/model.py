"""Project and Sync: the user's side of Forge API.

Everything in ``corpus/`` answers "what is this API?". Nothing here does. A
project is an organisational unit a person created, and a sync is one call
that person wants made and landed -- neither is a fact about a provider, and
neither may become one.

The rule the whole module rests on:

    A Sync is the planner's ``caller`` layer, persisted, plus where it lands.

``lab.bench.plan`` resolves a request through five layers, lowest first::

    spec_default  <  bench.yaml  <  target  <  endpoint runtime  <  caller

The first four are global: they live in the corpus, they describe the API, and
they are shared by every project. The fifth is the engineer, and until now it
existed only for the duration of one HTTP call. A :class:`Sync` stores *that
layer and only that layer* of the call, so:

- the endpoint definition is never duplicated -- only pointed at;
- a default corrected in ``bench.yaml`` immediately corrects every sync that
  relied on it, instead of leaving stale copies behind;
- ``parameters: {}`` is a completely valid sync. Elexon already pins
  ``format: json`` in ``bench.yaml``, so "Current Generation in JSON" overrides
  nothing at all and its whole value is the name and the pointer.

Beside the call, a sync holds where its records land: the destination, the
table and the record path (Proposal 0019 §3.1). Until 0019 those were a second
row -- the "plan", called a sync in the interface -- pointing at a first row
called a saved request. One act, two halves; now one row.

What a sync cannot hold is enforced structurally rather than by convention.
``extra="forbid"`` means a key the model does not declare fails at load,
loudly:

- there is no field a secret value could occupy;
- ``secret_ref`` is deliberately absent -- the reference belongs to the API or
  the target, and a second copy would be a second answer to "where does this
  credential come from";
- ``allow_evaluation`` is deliberately absent. It is a per-act safety decision
  guarding the evaluation corpus, and a persisted one would be a permanent
  bypass of :class:`~lab.bench.runner.EvaluationCorpusGuard`;
- credential-bearing header *names* are refused, by the same policy the
  workbench applies to a header typed into the browser.
"""

from __future__ import annotations

import re
from datetime import UTC, datetime
from typing import Any

from pydantic import AliasChoices, BaseModel, ConfigDict, Field, field_validator

from lab.core.redaction import credential_header_reason

#: Experiments a saved request runs when it says nothing. The same pair the
#: workbench and ``bench run`` default to, and together they cost one HTTP
#: request because ``shape`` reads the body ``basic`` already fetched.
DEFAULT_EXPERIMENTS: tuple[str, ...] = ("basic", "shape")


def now() -> datetime:
    return datetime.now(UTC)


def slugify(name: str) -> str:
    """A filesystem-safe id from a human name.

    Ids are derived rather than typed because a person naming a project should
    not also have to invent a stable key for it. Collisions are resolved by the
    registry, which can see the whole directory, rather than here.
    """
    slug = re.sub(r"[^a-z0-9]+", "-", name.strip().lower()).strip("-")
    return slug or "untitled"


class Membership(BaseModel):
    """One API connection this project calls through. A reference, never a copy.

    ``connection`` is the id of an ``api`` connection in the workspace (Proposal
    0019 §3.5): the API, the scheme, the key and the operations it is for. The
    API it is for is written beside it as ``api``, because that is what a
    listing shows and what an endpoint resolves against -- it is the
    connection's API, never a second answer. The API's base URL, allowlist,
    budget, endpoints and targets stay where they are defined, so the same API
    can belong to any number of projects without a byte being duplicated and
    without two projects being able to disagree about what the API *is*.

    ``connection`` may be ``None``: a membership from before 0019 stage 2 whose
    API declares a key the migration could not place, or one added by API from
    the library when the workspace has no connection for it yet. That is a
    state to render -- *needs an API connection* -- not an error to raise, and
    a call through such a membership is refused rather than sent bare.

    A reference can dangle. An api_id no longer in the corpus, or a connection
    since deleted, makes the membership ``missing``, and the project still
    opens.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    api: str
    connection: str | None = None
    added_at: datetime = Field(default_factory=now)
    notes: str | None = None

    @property
    def key(self) -> str:
        """What identifies this membership: its connection, or its API until it has one."""
        return self.connection if self.connection is not None else f"api:{self.api}"


class DestinationRef(BaseModel):
    """One destination this project can write to. A reference, never a copy.

    The exact shape of :class:`Membership`, and for the same reason. A
    destination's account, warehouse and credential reference live in
    ``destinations/<id>.yaml`` at the workspace level, so two projects pointing
    at the same warehouse point at *one* configuration -- correcting it corrects
    both, and neither can hold a variant the other does not know about.

    What the project owns is the association: which warehouses are in play for
    this piece of integration work. That is what makes the destination side
    appear inside a project rather than as a global list, without duplicating a
    byte of its configuration.

    A reference can dangle, exactly as a membership can. That is a state to
    render, not an error to raise.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    destination: str
    added_at: datetime = Field(default_factory=now)
    notes: str | None = None


class DateWindow(BaseModel):
    """The window the engineer pinned, when they pinned one.

    Both ``None`` means "let the planner decide", which is not the same as an
    empty window and is why this is a pair of optionals rather than two strings.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    start: str | None = None
    end: str | None = None

    @property
    def empty(self) -> bool:
        return self.start is None and self.end is None


class Sync(BaseModel):
    """One call a person wants made, and where its records land.

    Three pointers, a delta, and a landing. The pointers (``api_id``,
    ``endpoint_id``, ``target_id``) address global configuration; the delta is
    what this person chose for the call; the landing (``destination_id``,
    ``destination_table``, ``record_path``) is where the records go. Nothing
    here describes the API: no method, no path, no URL, no base URL, no
    parameter schema, no constraint, no credential.

    ``target_id: None`` means "the API's own configuration", explicitly. It is
    never a request to inherit a default from somewhere else -- a silent
    inherited target would send a partner's request to a different host with a
    different credential, which is the one degradation this model must not
    permit.

    ``destination_id: None`` is a real state: a draft. A sync saved from the
    endpoint page before anybody said which table is exactly that, and the
    interface says so rather than hiding it.

    ``record_path`` is deliberately an opaque string. Phases 3.2 to 3.7
    measured, on real APIs, that structure, documentation, repeated
    observation, containment and identifier evidence together still do not
    identify which record candidate a person wants, so this field records
    **what the user confirmed**, not what Forge API concluded, and nothing here
    validates it against a candidate list. ``None`` means the decision has not
    been made yet.

    What is deliberately absent: no schedule, no write mode, no column mapping,
    no run history. A sync can be created, read, pointed at a destination and
    run once by hand; running it unattended is not part of this model.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    id: str
    name: str
    description: str | None = None

    # -- pointers into global knowledge ------------------------------------
    api_id: str
    endpoint_id: str
    target_id: str | None = None

    # -- the caller layer ---------------------------------------------------
    #: Only what the engineer overrode. Not the resolved request: see the
    #: module docstring on why this is a delta rather than a snapshot.
    parameters: dict[str, Any] = Field(default_factory=dict)
    headers: dict[str, str] = Field(default_factory=dict)
    accept: str | None = None
    body: Any = None
    date_window: DateWindow = Field(default_factory=DateWindow)
    experiments: tuple[str, ...] = DEFAULT_EXPERIMENTS
    experiment_config: dict[str, dict[str, Any]] = Field(default_factory=dict)
    #: Which ``api`` connection this call presents, by id (Proposal 0018
    #: §3.1). Connections are workspace-level and owned by nobody, so this is
    #: a reference out of the project rather than into it -- and the same
    #: connection answers calls in any number of projects without being
    #: copied.
    #:
    #: ``None`` means none was chosen, and the API's own configuration acts
    #: exactly as it did before credentials could be selected. An explicit
    #: selection, never inherited and never defaulted: two states, not a chain.
    connection_id: str | None = None

    # -- where the records land ---------------------------------------------
    #: The destination, by workspace connection id. ``None`` is a draft.
    destination_id: str | None = None
    #: The record location the user confirmed, in ``lab.core.paths`` notation.
    #: A person's decision, not a derived one. See the class docstring.
    #:
    #: Was ``dataset_path`` until the ``dataset`` table gave the word a second,
    #: unrelated meaning. A file written under the old name still loads --
    #: that is the alias -- and is written back under this one.
    record_path: str | None = Field(
        default=None, validation_alias=AliasChoices("record_path", "dataset_path")
    )
    #: Where the records land in the destination. A property of *this sync*,
    #: not of the warehouse: two syncs writing to one Snowflake account write
    #: to two different tables, so putting it on the destination would force
    #: them to collide. Still not destination *configuration* -- no account,
    #: no credential, just the name of the thing this sync fills.
    destination_table: str | None = None
    notes: str | None = None

    created_at: datetime = Field(default_factory=now)
    updated_at: datetime = Field(default_factory=now)

    @field_validator("headers")
    @classmethod
    def _no_credential_headers(cls, value: dict[str, str]) -> dict[str, str]:
        """A credential can never be persisted here, not even by hand.

        Forge API already refuses these names from the browser. Checking
        again at load closes the file-editing path: a sync is a committed,
        shareable artifact, and one carrying a bearer token would put a
        secret in the repository through a door nobody watched.
        """
        for name in value:
            if (reason := credential_header_reason(name)) is not None:
                raise ValueError(reason)
        return value

    @property
    def lands(self) -> bool:
        """Whether a destination has been chosen. The opposite of a draft."""
        return self.destination_id is not None

    def touched(self, **updates: Any) -> Sync:
        """A copy with ``updated_at`` moved. Ids and timestamps are not editable."""
        return self.model_copy(update={**updates, "updated_at": now()})


#: A project that runs. The state every project is created in.
ACTIVE = "active"
#: A safety lock. Nothing attributed to this project may be sent -- not a
#: request, not a plan, and not a schedule when schedules exist. See
#: :attr:`Project.status`.
PAUSED = "paused"

PROJECT_STATUSES: frozenset[str] = frozenset({ACTIVE, PAUSED})


class Project(BaseModel):
    """A user's investigation: which APIs it concerns, and nothing more.

    Saved requests are stored beside this file rather than inside it, mirroring
    ``corpus/<api>/api.yaml`` + ``endpoints/*.yaml``. Same shape, opposite
    ownership: the corpus half is documentary and regenerated by an importer,
    this half is intentional and regenerated by nobody.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    id: str
    name: str
    #: ``active`` or ``paused``. A lock, not a label: everything that could send
    #: a request on this project's behalf checks it and refuses, so pausing is a
    #: guarantee rather than a note somebody might not read. It is stored here,
    #: on the project, precisely so that a future scheduler cannot run something
    #: this flag was set to stop -- the check lives with the thing being stopped.
    #:
    #: Deliberately not derived from anything. Every other state on this screen
    #: is computed from what the project holds; this one is a person's decision,
    #: and a decision Forge API could recompute would not be a lock.
    status: str = ACTIVE
    #: One line, shown wherever the project is listed. Deliberately not the same
    #: field as ``notes``: a description says what the project is and is read by
    #: somebody deciding whether to open it; notes are working scratch and are
    #: read by whoever wrote them. Collapsing the two makes one of them unusable.
    description: str | None = None
    #: Free strings, for filtering a list. **Nothing may ever resolve by tag.**
    #: A tag must never select a credential, scope a request or decide what is
    #: sent -- it is the first field in this model that exists purely to
    #: organise, and the rule keeping it harmless is that no code path may read
    #: it except to filter what a person is looking at.
    tags: tuple[str, ...] = ()
    notes: str | None = None
    members: tuple[Membership, ...] = ()
    #: The destination this project writes to, by reference -- **one**
    #: (Proposal 0018 §3.3). Still a tuple, because a project written before
    #: the narrowing may reference two, and refusing to load it would take
    #: somebody's work off every screen: the first is *the* destination, the
    #: rest are :attr:`extra_destinations`, rendered as a state to resolve,
    #: and :meth:`with_destination` refuses to add a second from now on.
    destinations: tuple[DestinationRef, ...] = ()
    #: The connection this project reads from, by id -- **at most one**
    #: (0018 §3.3). A ``source`` connection at the workspace level, referenced
    #: here the way a destination is; ``None`` is a project with no source
    #: side, which every project had before this field existed. The APIs a
    #: project calls are not this: they are :attr:`members`, and the
    #: credential each request carries is its own ``api`` connection.
    source: str | None = None
    created_at: datetime = Field(default_factory=now)
    updated_at: datetime = Field(default_factory=now)

    @field_validator("status")
    @classmethod
    def _known_status(cls, value: str) -> str:
        if value not in PROJECT_STATUSES:
            raise ValueError(
                f"unknown project status {value!r}; known: {sorted(PROJECT_STATUSES)}"
            )
        return value

    @property
    def paused(self) -> bool:
        return self.status == PAUSED

    @field_validator("tags", mode="before")
    @classmethod
    def _clean_tags(cls, v: Any) -> Any:
        """Strip, drop blanks, and de-duplicate case-insensitively.

        Order is preserved rather than sorted: the order a person typed their
        tags in is information, and re-ordering it on save makes the file churn
        for no reason.
        """
        if v is None:
            return ()
        if isinstance(v, str):
            v = [v]
        seen: set[str] = set()
        out: list[str] = []
        for tag in v:
            cleaned = str(tag).strip()
            if not cleaned or cleaned.lower() in seen:
                continue
            seen.add(cleaned.lower())
            out.append(cleaned)
        return tuple(out)

    def has(self, api_id: str) -> bool:
        """Whether this project calls ``api_id``, through any of its connections."""
        return any(m.api == api_id for m in self.members)

    def has_connection(self, connection_id: str) -> bool:
        return any(m.connection == connection_id for m in self.members)

    def connections_for(self, api_id: str) -> tuple[str, ...]:
        """The connections this project calls ``api_id`` through, by id, in order."""
        return tuple(m.connection for m in self.members if m.api == api_id and m.connection)

    def member(self, ref: str) -> Membership | None:
        """The membership ``ref`` names: a connection id, or an API id.

        By API id only when it is unambiguous -- the project calls that API
        through one connection, or through none yet. Two connections for one
        API are two memberships, and "remove demo" would then not say which.
        """
        for m in self.members:
            if m.key == ref:
                return m
        of_api = [m for m in self.members if m.api == ref]
        return of_api[0] if len(of_api) == 1 else None

    def has_destination(self, destination_id: str) -> bool:
        return any(d.destination == destination_id for d in self.destinations)

    @property
    def destination(self) -> str | None:
        """The destination this project writes to, or ``None``."""
        return self.destinations[0].destination if self.destinations else None

    @property
    def extra_destinations(self) -> tuple[DestinationRef, ...]:
        """References beyond the first, from before a project had one destination.

        A state to resolve -- keep one, remove the others -- never a reason
        to refuse the project.
        """
        return self.destinations[1:]

    def with_destination(self, destination_id: str) -> Project:
        """This project plus ``destination_id``. Idempotent, like ``with_member``.

        A project writes to **one** destination (Proposal 0018 §3.3). A second
        is refused by name rather than appended: which warehouse a project
        loads into is a decision, and two of them would make every sync ask
        the question again. Replace it -- remove the current one first.
        """
        if self.has_destination(destination_id):
            return self
        if self.destinations:
            current = ", ".join(d.destination for d in self.destinations)
            raise ValueError(
                f"project {self.id!r} already writes to {current}. A project writes "
                f"to one destination: remove it first to replace it with "
                f"{destination_id!r}."
            )
        return self.model_copy(
            update={
                "destinations": (*self.destinations, DestinationRef(destination=destination_id)),
                "updated_at": now(),
            }
        )

    def with_source(self, connection_id: str | None) -> Project:
        """This project reading from ``connection_id``, or from nothing.

        One slot, so setting it *is* replacing it; ``None`` clears it. Whether
        the connection exists and reads is the service's check, for the reason
        ``with_member`` does not check an api_id: a reference may dangle, and
        the interface renders that.
        """
        return self.model_copy(update={"source": connection_id or None, "updated_at": now()})

    def without_destination(self, destination_id: str) -> Project:
        """This project minus ``destination_id``.

        Removes the association only. The destination itself, and any other
        project referencing it, are untouched -- and an ingestion plan still
        pointing at it becomes unresolvable-by-reference, which the interface
        reports rather than repairing by deleting the plan.
        """
        return self.model_copy(
            update={
                "destinations": tuple(
                    d for d in self.destinations if d.destination != destination_id
                ),
                "updated_at": now(),
            }
        )

    def with_member(self, api_id: str, connection_id: str | None = None) -> Project:
        """This project plus a membership of ``api_id``. Idempotent.

        With a connection: plus that connection, once -- a project may call one
        API through two connections, and adding the same connection twice is a
        button already pressed. Without one: plus an unresolved membership of
        the API, unless the project already calls it -- an API that has a
        connection here needs no placeholder beside it.
        """
        if connection_id is not None:
            if self.has_connection(connection_id):
                return self
            # An unresolved membership of the same API is what this resolves.
            kept = tuple(m for m in self.members if not (m.connection is None and m.api == api_id))
            member = Membership(api=api_id, connection=connection_id)
        else:
            if self.has(api_id):
                return self
            kept = self.members
            member = Membership(api=api_id)
        return self.model_copy(
            update={
                "members": (*kept, member),
                "updated_at": now(),
            }
        )

    def without_member(self, ref: str) -> Project:
        """This project minus the membership ``ref`` names (see :meth:`member`).

        Removes the membership only. Syncs calling through that connection are
        left alone and become unresolvable-by-membership, which the interface
        reports -- deleting a person's saved work as a side effect of tidying a
        list is not a thing this should do quietly.
        """
        gone = self.member(ref)
        return self.model_copy(
            update={
                "members": tuple(m for m in self.members if m is not gone),
                "updated_at": now(),
            }
        )
