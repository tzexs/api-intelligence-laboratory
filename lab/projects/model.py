"""Project and Saved Request: the user's side of Forge API.

Everything in ``corpus/`` answers "what is this API?". Nothing here does. A
project is an organisational unit a person created, and a saved request is one
question that person wants to ask -- neither is a fact about a provider, and
neither may become one.

The rule the whole module rests on:

    A Saved Request is the planner's ``caller`` layer, persisted.

``lab.bench.plan`` resolves a request through five layers, lowest first::

    spec_default  <  bench.yaml  <  target  <  endpoint runtime  <  caller

The first four are global: they live in the corpus, they describe the API, and
they are shared by every project. The fifth is the engineer, and until now it
existed only for the duration of one HTTP call. A :class:`SavedRequest` stores
*that layer and only that layer*, so:

- the endpoint definition is never duplicated -- only pointed at;
- a default corrected in ``bench.yaml`` immediately corrects every saved
  request that relied on it, instead of leaving stale copies behind;
- ``parameters: {}`` is a completely valid saved request. Elexon already pins
  ``format: json`` in ``bench.yaml``, so "Current Generation in JSON" overrides
  nothing at all and its whole value is the name and the pointer.

What a saved request cannot hold is enforced structurally rather than by
convention. ``extra="forbid"`` means a key the model does not declare fails at
load, loudly:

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

from pydantic import AliasChoices, BaseModel, ConfigDict, Field, field_validator, model_validator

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
    """One API this project works with. A reference, never a copy.

    ``api`` is a corpus id and nothing else. The API's base URL, allowlist,
    budget, auth block, endpoints and targets stay where they are defined, so
    the same API can belong to any number of projects without a byte being
    duplicated and without two projects being able to disagree about what the
    API *is*.

    A reference can dangle. That is a state to render, not an error to raise:
    an api_id no longer in the corpus makes the membership ``missing``, and the
    project still opens.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    api: str
    added_at: datetime = Field(default_factory=now)
    notes: str | None = None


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


class SavedRequest(BaseModel):
    """One question a person wants to ask an endpoint. The ``caller`` layer.

    Three pointers and a delta. The pointers (``api_id``, ``endpoint_id``,
    ``target_id``) address global configuration; everything else is what this
    person chose. Nothing here describes the API: no method, no path, no URL, no
    base URL, no parameter schema, no constraint, no credential.

    ``target_id: None`` means "the API's own configuration", explicitly. It is
    never a request to inherit a default from somewhere else -- a silent
    inherited target would send a partner's request to a different host with a
    different credential, which is the one degradation this model must not
    permit.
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
    #: Which authentication profile this request uses, by id. Profiles are
    #: workspace-level and owned by nobody, so this is a reference out of the
    #: project rather than into it -- and the same profile answers requests in
    #: any number of projects without being copied.
    #:
    #: ``None`` means none was chosen, and the API's own configuration acts
    #: exactly as it did before profiles existed. An explicit selection, never
    #: inherited and never defaulted: two states, not a chain.
    auth_profile_id: str | None = None
    #: Which ``api`` connection this request calls through, by id (Proposal
    #: 0018 §3.1). A reference out of the project, exactly like
    #: ``auth_profile_id``, and the two are exclusive: a request naming both
    #: would carry two answers to which credential it presents, and Forge API
    #: does not choose between real answers.
    connection_id: str | None = None

    created_at: datetime = Field(default_factory=now)
    updated_at: datetime = Field(default_factory=now)

    @model_validator(mode="after")
    def _one_credential(self) -> SavedRequest:
        if self.auth_profile_id and self.connection_id:
            raise ValueError(
                f"a saved request selects one credential: this one names both the "
                f"profile {self.auth_profile_id!r} and the connection "
                f"{self.connection_id!r}. Clear one of them."
            )
        return self

    @field_validator("headers")
    @classmethod
    def _no_credential_headers(cls, value: dict[str, str]) -> dict[str, str]:
        """A credential can never be persisted here, not even by hand.

        Forge API already refuses these names from the browser. Checking
        again at load closes the file-editing path: a saved request is a
        committed, shareable artifact, and one carrying a bearer token would put
        a secret in the repository through a door nobody watched.
        """
        for name in value:
            if (reason := credential_header_reason(name)) is not None:
                raise ValueError(reason)
        return value

    def touched(self, **updates: Any) -> SavedRequest:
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
        return any(m.api == api_id for m in self.members)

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

    def with_member(self, api_id: str) -> Project:
        """This project plus ``api_id``. Idempotent.

        Adding an API twice is a no-op rather than an error: from the interface
        it is a button that has already been pressed, and duplicating the
        membership would make the count wrong for no gain.
        """
        if self.has(api_id):
            return self
        return self.model_copy(
            update={
                "members": (*self.members, Membership(api=api_id)),
                "updated_at": now(),
            }
        )

    def without_member(self, api_id: str) -> Project:
        """This project minus ``api_id``.

        Removes the membership only. Saved requests pointing at that API are
        left alone and become unresolvable-by-membership, which the interface
        reports -- deleting a person's saved work as a side effect of tidying a
        list is not a thing this should do quietly.
        """
        return self.model_copy(
            update={
                "members": tuple(m for m in self.members if m.api != api_id),
                "updated_at": now(),
            }
        )


class IngestionPlan(BaseModel):
    """A source, a destination, and the thing a person decided to move.

    Two references and one decision, and it is worth being precise about which
    is which.

    The **references** are ``saved_request_id`` and ``destination_id``. Neither
    configuration is copied here: what to call lives in the saved request, where
    to write lives in ``destinations/<id>.yaml``, and this plan owns only the
    association between them. Duplicating either would give a plan a private
    answer to a question the project has already answered, and the two would
    drift.

    The **decision** is ``record_path``, and it is deliberately an opaque
    string. Phases 3.2 to 3.7 measured, on real APIs, that structure,
    documentation, repeated observation, containment and identifier evidence
    together still do not identify which record candidate a person wants: Open
    Charge Map's ``/poi`` offers charging locations and their connectors, both
    documented, both stable, and which one is correct depends on what the
    customer is building. So this field records **what the user confirmed**, not
    what Forge API concluded, and nothing here validates it against a
    candidate list. ``None`` means the decision has not been made yet.

    What is deliberately absent: no schedule, no write mode, no column mapping,
    no run history, no execution. This plan can be created, read and pointed at
    a destination. Running it is not part of this model.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    id: str
    name: str
    description: str | None = None

    #: The source: a saved request in this same project. The API, endpoint,
    #: target and auth profile all resolve through it rather than being repeated.
    saved_request_id: str

    #: The destination, by workspace id. ``None`` is a real state -- a plan whose
    #: source is settled and whose destination is not is exactly what the create
    #: flow produces before the last step.
    destination_id: str | None = None

    #: The record location the user confirmed, in ``lab.core.paths`` notation.
    #: A person's decision, not a derived one. See the class docstring.
    #:
    #: Was ``dataset_path`` until the ``dataset`` table gave the word a second,
    #: unrelated meaning. A plan file written under the old name still loads —
    #: that is the alias — and is written back under this one.
    record_path: str | None = Field(
        default=None, validation_alias=AliasChoices("record_path", "dataset_path")
    )

    #: Where the records land in the destination. A property of *this plan*, not
    #: of the warehouse: two plans writing to one Snowflake account write to two
    #: different tables, so putting it on the destination would force them to
    #: collide. Still not destination *configuration* -- no account, no
    #: credential, just the name of the thing this plan fills.
    destination_table: str | None = None

    notes: str | None = None
    created_at: datetime = Field(default_factory=now)
    updated_at: datetime = Field(default_factory=now)

    def touched(self, **updates: Any) -> IngestionPlan:
        return self.model_copy(update={**updates, "updated_at": now()})
