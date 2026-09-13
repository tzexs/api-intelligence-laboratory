"""A Connection: credentials for a system data can be read *out* of.

The source-side counterpart of :class:`~lab.destinations.model.Destination`, and
deliberately its mirror image rather than its generalisation. Both describe "a
system, some connection metadata, and a credential named by reference", and the
two were not merged into one type because they answer different questions and
will diverge: a destination needs a table to write into, a connection needs a
warehouse to run a query on, and neither field belongs on the other.

``snowflake`` is the first and so far only type. The abstraction that lets a
second one arrive is exactly the one the destination side already uses: a closed
:data:`CONNECTION_TYPES` set plus a per-type branch in the config validator. So
"which systems does this support?" has a truthful answer at all times rather
than a hopeful one, and adding Postgres means adding a member and a branch —
not implementing an interface somebody guessed at while there was one
implementation to guess from.

**No credential value can live here.** ``extra="forbid"`` and the absence of any
value-shaped field are structural: a hand-written file carrying ``password``
fails at load rather than putting a secret in the repository. The password is
reached through ``secret_ref``, resolved once at the transport, behind the
redactor. A password *typed* on the form (Proposal 0018 §3.4) is not an
exception: it is sealed into a row of its own and named here by reference,
``held:connection/<id>``, so this model is as free of values as it ever was.
"""

from __future__ import annotations

import re
from datetime import UTC, datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from lab.connections.scheme import Scheme
from lab.warehouse import WAREHOUSE_TYPES, AuthMethod, Warehouse, warehouse_for

#: Kept by name because the first integration taught everything else this
#: word. Every other warehouse is reached through :mod:`lab.warehouse`.
SNOWFLAKE = "snowflake"

#: An HTTP endpoint. Only the destination spike uses it — see
#: :mod:`lab.destinations.http`, which posts a recorded response somewhere to
#: make the source/destination boundary concrete. It is not a warehouse and
#: cannot be tested or queried; ``config`` carries a ``url``.
HTTP = "http"

#: An API in this workspace, called with a credential. Proposal 0018 §3.1: the
#: third kind of connection, and the one that absorbs the authentication
#: profile. ``config`` carries the *scheme* — which header or query parameter
#: the key travels in, the word before a bearer token, the scopes — under the
#: keys of :data:`API_KEYS`, and ``api`` names the API; :attr:`Connection.endpoints`
#: says which of its operations this credential is for. A warehouse is a system
#: data moves through; an API is a system requests go to, and it is reached
#: through the same entity for the reason the two directions were: the
#: credential and its reference are one shape whatever is at the other end.
API = "api"

#: What a connection can be: every warehouse this build knows, the one
#: endpoint, and an API. See the module docstring for why this is a closed set
#: rather than a plugin registry — and :mod:`lab.warehouse` for why adding a
#: warehouse to it is one module.
CONNECTION_TYPES: frozenset[str] = WAREHOUSE_TYPES | {HTTP, API}

#: What a connection is for: which way data moves through it, or that
#: requests are sent to it.
#:
#: One entity, three kinds, rather than a Connection type, a Destination type
#: and a profile that were nearly the same model. The credential, the
#: configuration and the session are identical whichever way the rows travel;
#: what differs is what you are allowed to *do* with it — a dataset reads from
#: a source, an ingestion plan writes to a destination, a saved request calls
#: an API — and that is a question about the reference, not about the thing
#: being referenced. An ``api`` connection is the ``api`` type and the ``api``
#: direction; the two names answer different questions elsewhere, and a
#: validator keeps them from ever disagreeing here.
SOURCE = "source"
DESTINATION = "destination"

DIRECTIONS: frozenset[str] = frozenset({SOURCE, DESTINATION, API})

#: The keys an ``api`` connection's ``config`` may carry, and the two it must.
#: ``scopes`` is space-separated, because a config value is a string.
API_REQUIRED: tuple[str, ...] = ("api", "auth")
API_KEYS: frozenset[str] = frozenset({"api", "auth", "parameter", "scheme", "scopes"})

#: Snowflake's keys, by the names the rest of the code learnt first. They are
#: the warehouse record's, read once; the record is the source of truth and the
#: other systems have no such constants — ask :func:`warehouse_for` instead.
#:
#: ``query_required`` is the one place the source side genuinely differs from
#: the destination side, and it is worth a separate predicate rather than a
#: stricter ``required``: ``SELECT 1`` runs without a Snowflake warehouse, a
#: dataset's query does not, because there is nothing to execute it on. Folding
#: the two together would either refuse to save a connection that tests fine, or
#: offer a preview that always fails with a message about compute the person
#: never chose.
_SNOWFLAKE = warehouse_for(SNOWFLAKE)
SNOWFLAKE_REQUIRED: tuple[str, ...] = _SNOWFLAKE.required
SNOWFLAKE_OPTIONAL: tuple[str, ...] = _SNOWFLAKE.optional
SNOWFLAKE_KEYS: frozenset[str] = _SNOWFLAKE.keys
SNOWFLAKE_QUERY_REQUIRED: tuple[str, ...] = _SNOWFLAKE.query_required


def now() -> datetime:
    return datetime.now(UTC)


def slugify(name: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", str(name).strip().lower()).strip("-")
    return slug or "untitled"


class Connection(BaseModel):
    """Access to a system, described once and reused by every dataset on it."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    id: str
    name: str
    description: str | None = None
    #: Which way data moves. Defaults to ``source`` because that is the side
    #: this model was built for; a destination declares itself.
    direction: str = SOURCE
    type: str = SNOWFLAKE
    #: Connection metadata. Never a credential — see the module docstring.
    config: dict[str, Any] = Field(default_factory=dict)
    #: Where the password lives, named rather than held.
    #:
    #: This used to be ``auth_profile_id``, pointing at an
    #: :class:`~lab.profiles.model.AuthProfile`. That indirection came from the
    #: source side meaning "an API", where a profile carries a whole
    #: authentication *scheme* — a header name, a query parameter, an OAuth
    #: grant. A warehouse has none of that: it wants a user, which is already in
    #: ``config``, and a password. So the profile contributed one field and a
    #: category check that hid the credential people actually had, and the
    #: reference now sits here where it belongs.
    #:
    #: A reference is safe to commit, render and log; the value is resolved once,
    #: at the transport, behind the redactor. There is deliberately no field a
    #: value could occupy — these files are versioned.
    secret_ref: str | None = None
    #: Which of the API's operations this credential is for, by endpoint id.
    #: Only an ``api`` connection has any; empty means every operation of the
    #: API. A *selection* over the API's definition, never a copy of it: the
    #: API still owns method, path, parameters, budget and allowlist. It is
    #: workspace-level and carries no values — a saved request is what asks
    #: one of these operations a question, with values (Proposal 0018 §3.2).
    endpoints: tuple[str, ...] = ()
    notes: str | None = None

    created_at: datetime = Field(default_factory=now)
    updated_at: datetime = Field(default_factory=now)

    @field_validator("endpoints", mode="before")
    @classmethod
    def _clean_endpoints(cls, v: Any) -> Any:
        """Strip, drop blanks, de-duplicate, keep order."""
        if v is None:
            return ()
        if isinstance(v, str):
            v = [v]
        seen: set[str] = set()
        out: list[str] = []
        for item in v:
            cleaned = str(item).strip()
            if not cleaned or cleaned in seen:
                continue
            seen.add(cleaned)
            out.append(cleaned)
        return tuple(out)

    @field_validator("direction")
    @classmethod
    def _known_direction(cls, v: str) -> str:
        if v not in DIRECTIONS:
            raise ValueError(
                f"unknown direction {v!r}; known: {sorted(DIRECTIONS)}"
            )
        return v

    @field_validator("type")
    @classmethod
    def _known_type(cls, v: str) -> str:
        if v not in CONNECTION_TYPES:
            raise ValueError(
                f"unknown connection type {v!r}; known: {sorted(CONNECTION_TYPES)}. "
                f"A type is added when an integration needs it, so this list stays "
                f"an honest answer to what is supported."
            )
        return v

    @model_validator(mode="after")
    def _typed_config(self) -> Connection:
        """Per-type config checks, without a per-type model.

        An unknown key is a typo worth catching rather than an extension worth
        preserving: for a system we have integrated, the keys are known, and
        the warehouse record is where.
        """
        if self.type == API:
            if self.direction != API:
                raise ValueError(
                    f"an {API!r} connection is the {API!r} direction: requests are sent "
                    f"to it, and data neither reads from nor writes to it"
                )
            unknown = sorted(set(self.config) - API_KEYS)
            if unknown:
                raise ValueError(
                    f"unknown api config key(s) {unknown}; known: {sorted(API_KEYS)}. "
                    f"The credential is not configuration: it comes from secret_ref."
                )
            for key in self.config:
                if not isinstance(self.config[key], str) or not self.config[key].strip():
                    raise ValueError(f"api config {key!r} must be a non-empty string")
            self.scheme  # noqa: B018 - an unknown scheme is refused here, by name
            return self
        if self.direction == API:
            raise ValueError(
                f"direction {API!r} is for an {API!r} connection; {self.type!r} is a "
                f"system data moves through, so it reads or writes"
            )
        if self.endpoints:
            raise ValueError(
                f"only an {API!r} connection selects endpoints; a {self.type!r} "
                f"connection has none to select"
            )
        spec = self.warehouse
        if spec is None:
            return self

        try:
            method = spec.method(self.config.get("auth_method"))
        except LookupError as exc:
            raise ValueError(str(exc)) from None
        known = spec.keys_for(method)
        unknown = sorted(set(self.config) - known)
        if unknown:
            raise ValueError(
                f"unknown {spec.id} config key(s) {unknown} for auth_method "
                f"{method.id!r}; known: {sorted(known)}. Credentials are not "
                f"configuration: what {method.label} needs comes from secret_ref, and "
                f"a key ending in _ref names a further reference."
            )
        for key in self.config:
            if not isinstance(self.config[key], str) or not self.config[key].strip():
                raise ValueError(f"{spec.id} config {key!r} must be a non-empty string")
        return self

    @property
    def warehouse(self) -> Warehouse | None:
        """The system this connection reaches, or ``None`` for the HTTP endpoint."""
        return warehouse_for(self.type) if self.type in WAREHOUSE_TYPES else None

    @property
    def is_api(self) -> bool:
        return self.type == API

    @property
    def api_id(self) -> str | None:
        """The API an ``api`` connection calls, by id. ``None`` for anything else."""
        return (self.config.get("api") or None) if self.is_api else None

    @property
    def scheme(self) -> Scheme | None:
        """The authentication shape an ``api`` connection presents. Never a credential.

        Raises ``ValueError`` for an unknown scheme, which the model validator
        turns into a refusal by name.
        """
        if not self.is_api:
            return None
        scopes = tuple(s for s in str(self.config.get("scopes") or "").split() if s)
        return Scheme(
            type=str(self.config.get("auth") or "none"),
            parameter=self.config.get("parameter") or None,
            scheme=str(self.config.get("scheme") or "Bearer"),
            scopes=scopes,
        )

    def covers(self, endpoint_id: str) -> bool:
        """Whether this credential is for ``endpoint_id``. Empty means every operation."""
        return self.is_api and (not self.endpoints or endpoint_id in self.endpoints)

    @property
    def auth_method(self) -> AuthMethod | None:
        """How this connection presents its credential: the system's default
        when the file names none, which is every file from before methods."""
        spec = self.warehouse
        return spec.method(self.config.get("auth_method")) if spec is not None else None

    @property
    def missing_config(self) -> tuple[str, ...]:
        """Required keys this connection has not been given yet.

        A *state to render*, not an error to raise. Half-configured is a real
        stage of create → configure → test → ready, and refusing to persist it
        would make the interface lose a person's work between two things they
        knew.
        """
        if self.is_api:
            return tuple(k for k in API_REQUIRED if not self.config.get(k))
        spec = self.warehouse
        if spec is None:
            return ()
        method = spec.method(self.config.get("auth_method"))
        return tuple(k for k in spec.required + method.required if not self.config.get(k))

    @property
    def missing_for_query(self) -> tuple[str, ...]:
        """What is still needed before a query could run. Superset of the above."""
        spec = self.warehouse
        if spec is None:
            return self.missing_config
        return self.missing_config + tuple(
            k for k in spec.query_required if not self.config.get(k)
        )

    @property
    def needs_secret(self) -> bool:
        """Whether this connection's method wants anything behind ``secret_ref``.

        A managed identity, application-default credentials or an AWS profile
        want nothing, and a form that insisted on a reference for them would be
        asking for a value that does not exist. Nor does a scheme of ``none``.
        """
        scheme = self.scheme
        if scheme is not None:
            return scheme.needs_secret
        method = self.auth_method
        return method.needs_secret if method is not None else True

    @property
    def ready_to_test(self) -> bool:
        return not self.missing_config and (bool(self.secret_ref) or not self.needs_secret)

    @property
    def ready_to_query(self) -> bool:
        return not self.missing_for_query and (bool(self.secret_ref) or not self.needs_secret)

    @property
    def reads(self) -> bool:
        return self.direction == SOURCE

    @property
    def writes(self) -> bool:
        return self.direction == DESTINATION

    @property
    def calls(self) -> bool:
        return self.direction == API

    def touched(self, **updates: Any) -> Connection:
        return self.model_copy(update={**updates, "updated_at": now()})
