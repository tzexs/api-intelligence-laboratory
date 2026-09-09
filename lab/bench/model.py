"""The endpoint definition: what a document says an endpoint is.

One file per operation, under ``corpus/<api>/endpoints/``. The file is
configuration for building a request, not a conclusion about the API.

Two rules give the format its shape.

**Absence is written down.** Every field that a source could have specified and
did not carries the literal string ``unknown``. Not ``null``, not a default, not
an omitted key -- ``unknown``, so that "the specification is silent about
pagination" and "pagination is none" can never be confused by a reader or by
code. ``UNKNOWN`` is the sentinel; :func:`is_unknown` is the only way to test it.

**Interpretation is labelled.** Transcribing ``required: true`` out of an
OpenAPI parameter object is copying. Deciding that ``from``/``to`` are a date
window because they are formatted ``date-time`` is a guess. The first goes in
plain; the second is wrapped in :class:`Interpreted`, which records *how* the
value was arrived at. A guess and a provider statement are therefore never
interchangeable, which is the property section 13 of the brief asks for:
``documented: cursor`` must never be readable as ``observed: cursor``.
"""

from __future__ import annotations

import re
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from lab.acquire.registry import AuthSpec

#: The one sentinel for "no source told us". A string rather than ``None`` so it
#: survives a YAML round-trip visibly, and so a reader scanning a definition
#: sees the gaps rather than having to notice missing keys.
UNKNOWN = "unknown"

Unknown = Literal["unknown"]


def is_unknown(value: Any) -> bool:
    return value is None or value == UNKNOWN


#: How an interpreted value was arrived at. A closed set: a free-string basis
#: would let "we guessed" and "the provider said" become indistinguishable by
#: accident. It is deliberately *not* the evidence-kind vocabulary from
#: ``lab.core.evidence`` -- that one grades claims in the knowledge model, and
#: reusing it here would quietly make bench configuration look like knowledge.
BASES: frozenset[str] = frozenset(
    {
        # Transcribed from a structured specification. Copying, not judgement.
        "spec",
        # Asserted by the provider's own prose.
        "documented",
        # Asserted by a customer-supplied document, e.g. the DCS brief. Recorded
        # as a source like any other; explicitly not treated as ground truth.
        "customer_provided",
        # Our own guess. ``note`` must name the heuristic. Never load-bearing.
        "heuristic",
        # A human put it here on purpose.
        "operator",
        # Nothing supports a value at all.
        "absent",
    }
)


class Interpreted(BaseModel):
    """A value plus the basis on which it is asserted.

    The default is the honest one: nothing, on no basis.
    """

    model_config = ConfigDict(frozen=True)

    value: Any = UNKNOWN
    basis: str = "absent"
    #: Why. For ``heuristic`` this must name the rule that fired, so that a
    #: later reader can decide whether they believe it.
    note: str | None = None
    #: JSON Pointer into the source artifact, when there is one.
    pointer: str | None = None

    @field_validator("basis")
    @classmethod
    def _known_basis(cls, v: str) -> str:
        if v not in BASES:
            raise ValueError(f"unknown basis {v!r}; known: {sorted(BASES)}")
        return v

    @property
    def known(self) -> bool:
        return not is_unknown(self.value) and self.basis != "absent"

    @staticmethod
    def absent(note: str | None = None) -> Interpreted:
        return Interpreted(value=UNKNOWN, basis="absent", note=note)

    def render(self) -> str:
        if not self.known:
            return f"unknown ({self.note})" if self.note else "unknown"
        return f"{self.value} [{self.basis}]"


# ---------------------------------------------------------------------------
# Request surface
# ---------------------------------------------------------------------------


class Parameter(BaseModel):
    """One documented parameter, transcribed.

    ``required``, ``type`` and the rest are ``unknown`` when the source did not
    say. In particular ``required: unknown`` is not ``required: false``: an
    engineer filling in a request needs to know the difference between "the
    document says this is optional" and "the document is silent", because only
    the second is a reason to try it both ways.
    """

    #: ``in`` is a Python keyword, so the field is ``location`` and the YAML key
    #: stays ``in`` to match how every specification spells it.
    model_config = ConfigDict(frozen=True, populate_by_name=True)

    name: str
    #: ``query``, ``path``, ``header``, ``cookie``, or ``unknown``.
    location: str = Field(UNKNOWN, alias="in")
    required: bool | Unknown = UNKNOWN
    type: str | Unknown = UNKNOWN
    format: str | Unknown = UNKNOWN
    enum: list[Any] | Unknown = UNKNOWN
    default: Any = UNKNOWN
    example: Any = UNKNOWN
    #: Array serialisation, which decides whether ``a=1&a=2`` or ``a=1,2`` is
    #: correct. Getting it wrong produces a 400 that looks like a bad value.
    style: str | Unknown = UNKNOWN
    explode: bool | Unknown = UNKNOWN
    description: str | None = None
    pointer: str | None = None

    @property
    def is_required(self) -> bool:
        """Only ``True`` when the source positively said so."""
        return self.required is True


class RequestBody(BaseModel):
    model_config = ConfigDict(frozen=True)

    required: bool | Unknown = UNKNOWN
    media_types: list[str] = Field(default_factory=list)
    schema_pointer: str | None = None
    example: Any = UNKNOWN


class ResponseSpec(BaseModel):
    """One documented response. Never an observation."""

    model_config = ConfigDict(frozen=True)

    status: str
    description: str | None = None
    media_types: list[str] = Field(default_factory=list)
    schema_pointer: str | None = None
    #: Field paths the schema declares, in the ``$.a[].b`` notation shared with
    #: ``lab.core.paths`` so a documented field and an observed field can be
    #: compared without a translation step.
    schema_paths: list[str] = Field(default_factory=list)
    example: Any = UNKNOWN


class Operation(BaseModel):
    """The addressable identity of an endpoint."""

    model_config = ConfigDict(frozen=True)

    method: str
    path: str
    #: Base URL for *this* operation. Taken from the specification's own
    #: ``servers``, which is frequently not the API's ``base_url``: Elexon's
    #: api.yaml says ``https://data.elexon.co.uk`` while every operation in its
    #: spec lives under ``/bmrs/api/v1``. Deriving one from the other would
    #: silently produce 404s for a whole API.
    server: str | Unknown = UNKNOWN
    operation_id: str | Unknown = UNKNOWN
    summary: str | None = None
    description: str | None = None
    tags: list[str] = Field(default_factory=list)
    deprecated: bool | Unknown = UNKNOWN

    @field_validator("method")
    @classmethod
    def _upper(cls, v: str) -> str:
        return v.upper()


class SourceRef(BaseModel):
    """Where this definition came from, so its origin stays identifiable."""

    model_config = ConfigDict(frozen=True)

    #: ``openapi``, ``manual``, ``documentation``, ``customer_provided`` …
    kind: str = "manual"
    #: Id of the already-acquired artifact in ``knowledge/<api>/artifacts.jsonl``.
    #: The bench never re-downloads a source that acquisition already hashed.
    artifact_id: str | None = None
    uri: str | None = None
    pointer: str | None = None
    importer: str | None = None


class Declared(BaseModel):
    """Behaviour a *document* attributes to the endpoint.

    Every member is an :class:`Interpreted`, so reading this block always tells
    you both what was claimed and who claimed it. Nothing observed at runtime is
    ever written back here -- observations live in ``evidence/``, and keeping
    the two apart is the whole point of the split.
    """

    model_config = ConfigDict(frozen=True)

    pagination: Interpreted = Field(default_factory=Interpreted)
    #: Parameter names that page: ``{"page": "page", "size": "pageSize"}``.
    pagination_params: Interpreted = Field(default_factory=Interpreted)
    ordering: Interpreted = Field(default_factory=Interpreted)
    filters: Interpreted = Field(default_factory=Interpreted)
    date_params: Interpreted = Field(default_factory=Interpreted)
    authentication: Interpreted = Field(default_factory=Interpreted)
    error_statuses: Interpreted = Field(default_factory=Interpreted)
    response_shape: Interpreted = Field(default_factory=Interpreted)


#: Cross-parameter rules the bench knows how to check. A closed set, because a
#: free-form rule language would become a query engine, and because every
#: member here was forced by a real HTTP 400 from a real provider rather than
#: imagined in advance.
CONSTRAINT_KINDS: frozenset[str] = frozenset(
    {
        # Sending more than one of these together is rejected. Open-Meteo:
        # "Parameter 'forecast_days' is mutually exclusive with 'start_date'
        # and 'end_date'".
        "mutually_exclusive",
        # Sending one without the other is rejected. Elexon: "The
        # MeasurementDateTimeTo field must be set if the
        # MeasurementDateTimeFrom field is set".
        "required_together",
        # Two dates whose span the provider caps. Elexon: "The date range
        # between SnapshotAt and Until inclusive must not exceed 31 days".
        "max_range_days",
    }
)


#: A constraint may rest on something we *saw*, which ``declared`` may not.
#:
#: ``BASES`` deliberately excludes ``observed`` so that a runtime fact can never
#: be written into the ``declared`` block — that separation is the point of the
#: whole file. A constraint is the opposite case: the strongest reason to
#: believe "these two parameters cannot be sent together" is a recorded 400
#: saying so, and refusing to express that would push the best evidence into a
#: free-text note where nothing can check it.
CONSTRAINT_BASES: frozenset[str] = BASES | {"observed"}


class Constraint(BaseModel):
    """A rule relating two or more parameters to each other.

    OpenAPI cannot express any of these, so every one of them is either an
    operator's assertion or something a recorded 400 taught us. ``basis`` says
    which, and ``evidence`` points at the run that established it -- so a
    constraint can be re-checked against the response that produced it rather
    than believed because it is written down.
    """

    model_config = ConfigDict(frozen=True)

    kind: str
    parameters: tuple[str, ...]
    #: For ``max_range_days``, the cap. Unused by the other kinds.
    value: Any = UNKNOWN
    basis: str = "operator"
    note: str | None = None
    #: Path of the evidence run that demonstrated this, when one did.
    evidence: str | None = None

    @field_validator("kind")
    @classmethod
    def _known_kind(cls, v: str) -> str:
        if v not in CONSTRAINT_KINDS:
            raise ValueError(f"unknown constraint kind {v!r}; known: {sorted(CONSTRAINT_KINDS)}")
        return v

    @field_validator("basis")
    @classmethod
    def _known_basis(cls, v: str) -> str:
        if v not in CONSTRAINT_BASES:
            raise ValueError(f"unknown basis {v!r}; known: {sorted(CONSTRAINT_BASES)}")
        return v


# ---------------------------------------------------------------------------
# What an endpoint requires in order to be called
# ---------------------------------------------------------------------------


#: Scheme types this model can represent. Wider than what the transport can
#: *attach* on purpose: discovery and execution are different problems, and an
#: OAuth2 requirement the runtime cannot satisfy is still a requirement. It must
#: never be recorded as ``none``, which would say the endpoint is open.
SCHEME_TYPES: frozenset[str] = frozenset(
    {"apiKey", "http", "oauth2", "openIdConnect", "mutualTLS", "unknown"}
)

#: Whether this build can attach a credential for a scheme. Three values, never
#: a boolean: "we cannot do this" and "we cannot tell what this is" send an
#: operator to two different places.
SUPPORT_SUPPORTED = "supported"
SUPPORT_UNSUPPORTED = "unsupported"
SUPPORT_AMBIGUOUS = "ambiguous"
SUPPORT_LEVELS: frozenset[str] = frozenset(
    {SUPPORT_SUPPORTED, SUPPORT_UNSUPPORTED, SUPPORT_AMBIGUOUS}
)

#: A security requirement may rest on something we *saw*, which ``declared`` may
#: not -- the same exception, for the same reason, that ``CONSTRAINT_BASES``
#: makes. A 401 carrying ``WWW-Authenticate: Bearer`` is the strongest evidence
#: there is about what an endpoint wants, and refusing to express it would push
#: the best source into a free-text note where nothing can check it.
SECURITY_BASES: frozenset[str] = BASES | {"observed"}


class SchemeRequirement(BaseModel):
    """One security scheme an endpoint requires, as a source described it.

    Fields are present when they *apply to the type* and carry ``unknown`` when
    they apply and the source was silent; they are absent when the type gives
    them no meaning. ``location`` on an ``oauth2`` scheme is not unknown, it is
    not a question -- and rendering it as ``unknown`` would invent a gap.

    ``id`` is the name the document gave the scheme. It is kept because losing
    it makes two ``apiKey`` requirements indistinguishable, and because a
    requirement naming a scheme the document never defines -- which happens in
    this corpus -- is only reportable if the name survives.
    """

    model_config = ConfigDict(frozen=True)

    id: str
    type: str = "unknown"
    #: ``header`` / ``query`` / ``cookie`` for apiKey. ``None`` for other types.
    location: str | None = None
    #: The header, query or cookie name. ``None`` for non-apiKey types.
    parameter: str | None = None
    #: ``bearer`` / ``basic`` / … for ``http``. ``None`` otherwise.
    http_scheme: str | None = None
    bearer_format: str | None = None
    #: Exactly the scopes the requirement named, in document order. Empty is
    #: meaningful: OpenAPI writes ``{oauth2: []}`` for "this scheme, no scopes".
    scopes: tuple[str, ...] = ()
    flows: tuple[str, ...] = ()
    openid_connect_url: str | None = None
    support: str = SUPPORT_AMBIGUOUS
    detail: str | None = None

    @field_validator("support")
    @classmethod
    def _known_support(cls, v: str) -> str:
        if v not in SUPPORT_LEVELS:
            raise ValueError(f"unknown support {v!r}; known: {sorted(SUPPORT_LEVELS)}")
        return v

    def render(self) -> str:
        """One line, for a terminal or a tooltip."""
        bits = [self.type if self.type != "unknown" else f"{self.id} (undefined)"]
        if self.location and self.parameter:
            bits.append(f"{self.parameter} in {self.location}")
        if self.http_scheme:
            bits.append(self.http_scheme)
        if self.scopes:
            bits.append(" ".join(self.scopes))
        return " · ".join(bits)


class SecurityAlternative(BaseModel):
    """Schemes that must ALL be presented together.

    OpenAPI writes this as one object with several keys, and the corpus holds
    real examples: one API requires ``DB-Client-ID`` *and* ``DB-Api-Key`` on the
    same request. Flattening that into a list of schemes would turn "both" into
    "either", which is the difference between a working request and a 401.
    """

    model_config = ConfigDict(frozen=True)

    schemes: tuple[SchemeRequirement, ...] = ()


class SecurityRequirement(BaseModel):
    """What one source says is needed to call this endpoint.

    A *list* of these hangs off an endpoint, not a single one, so a requirement
    read from a specification and a requirement learned from a 401 can sit side
    by side. Neither overwrites the other; the interface shows the divergence.
    That is the same shape as ``constraints``, and for the same reason.

    Two emptinesses that must never be confused:

    ``alternatives: ()``   the source said, explicitly, that nothing is required
                           (OpenAPI's ``security: []``).
    no requirement at all  nobody said anything. On the endpoint that is
                           ``security: ()`` -- an empty list of records.
    """

    model_config = ConfigDict(frozen=True)

    #: Any ONE of these satisfies the endpoint. Empty means "explicitly none".
    alternatives: tuple[SecurityAlternative, ...] = ()
    basis: str = "spec"
    note: str | None = None
    #: JSON Pointer into the source document. For an inherited requirement this
    #: addresses ``#/security``, which is how a reader tells a global
    #: requirement from one the operation declared for itself.
    pointer: str | None = None
    #: Path of the evidence run that established this, when one did.
    evidence: str | None = None

    @field_validator("basis")
    @classmethod
    def _known_basis(cls, v: str) -> str:
        if v not in SECURITY_BASES:
            raise ValueError(f"unknown basis {v!r}; known: {sorted(SECURITY_BASES)}")
        return v

    @property
    def requires_nothing(self) -> bool:
        """The source positively said no credential is needed.

        Only ever true for a requirement that exists. An endpoint with no
        requirements at all is not "requires nothing" -- it is unknown.
        """
        return not self.alternatives

    @property
    def schemes(self) -> tuple[SchemeRequirement, ...]:
        """Every scheme named, across every alternative. For display only.

        Deliberately *not* how anything decides whether a request can be built:
        that needs the OR/AND structure, and this flattening is exactly the loss
        this model exists to repair.
        """
        return tuple(s for alt in self.alternatives for s in alt.schemes)


class Dependency(BaseModel):
    """A parameter whose legal values only exist in another endpoint's response.

    Recorded, never resolved automatically. SMARD's series endpoints embed a
    timestamp that appears only in the index endpoint's ``timestamps`` array;
    guessing one produces a 404 that looks like a broken endpoint. Declaring the
    dependency turns that into a stated blocker with an obvious next action, and
    the engineer supplies the value.
    """

    model_config = ConfigDict(frozen=True)

    parameter: str
    #: Endpoint id that produces legal values, when one is known.
    source_endpoint: str | None = None
    #: Where in that endpoint's response the values are, in ``$.a[].b`` notation.
    source_path: str | None = None
    basis: str = "operator"
    note: str | None = None

    @field_validator("basis")
    @classmethod
    def _known_basis(cls, v: str) -> str:
        if v not in BASES:
            raise ValueError(f"unknown basis {v!r}; known: {sorted(BASES)}")
        return v


class EndpointRuntime(BaseModel):
    """The engineer's half of the file: how to actually call this thing.

    Everything here is an operator input. It is the only part of the definition
    a re-import preserves, so filling in a path parameter is not undone by
    re-reading the specification.
    """

    model_config = ConfigDict(frozen=True)

    enabled: bool = True
    #: Base URL for this operation when the specification's is wrong or absent.
    #:
    #: Open-Meteo forced this: its nine specifications declare no ``servers`` at
    #: all, so every operation fell back to the API's ``base_url`` and six of
    #: nine returned 404 because they are served from their own subdomains
    #: (``marine-api.open-meteo.com`` and so on). The document is silent, the
    #: corpus default is wrong, and only an operator can say so — which makes
    #: this runtime configuration rather than anything documentary.
    server: str | None = None
    #: Values to send. Path parameters that have no value here make the endpoint
    #: unresolvable, which is reported rather than guessed around.
    parameters: dict[str, Any] = Field(default_factory=dict)
    headers: dict[str, str] = Field(default_factory=dict)
    body: Any = None
    #: Accept header. Elexon serves JSON, XML and CSV from one operation, so
    #: this is a real experimental variable rather than a constant.
    accept: str = "application/json"
    #: Overrides for experiments, e.g. ``{"pagination": {"page_param": "page"}}``.
    experiments: dict[str, dict[str, Any]] = Field(default_factory=dict)
    #: Why this endpoint's POST is a *read*, in the operator's own words.
    #:
    #: Forge API sends only GET, HEAD and OPTIONS to an API unless its
    #: environment is a sandbox or a simulator -- the rule that keeps it from
    #: changing somebody's data, and it is not relaxed here. What that rule
    #: cannot express is a search: CasePortal's
    #: ``POST /api/1/search/civil-litigation`` returns a page of results and
    #: writes nothing, and *search returns ids, fetch each id* is the shape of
    #: most ingestion work. Many providers spell the search as a POST because
    #: the filter does not fit in a query string.
    #:
    #: So this is the narrowest possible exception, and every part of it is a
    #: bound:
    #:
    #: * **One endpoint**, not an API. It cannot become a blanket permission.
    #: * **POST only.** Set on any other method the definition refuses to load,
    #:   so DELETE, PUT and PATCH are out of reach of this field entirely.
    #: * **A reason, not a flag.** A boolean gets set without thinking; a
    #:   sentence is what a reviewer reads when asking whether somebody was
    #:   right. Same shape, and the same argument, as ``staff_grant.reason``.
    #: * **Recorded.** It travels on the plan into the evidence, so a run that
    #:   sent a POST says on whose assertion it did.
    #:
    #: It is an operator's claim about the provider's API, and Forge API has no
    #: way to check it -- which is exactly why it is written down rather than
    #: inferred from the word "search" in a path.
    reads_despite_method: str | None = None
    notes: str | None = None


class EndpointDefinition(BaseModel):
    """One endpoint, as documented plus as configured."""

    model_config = ConfigDict(frozen=True)

    id: str
    api_id: str
    source: SourceRef = Field(default_factory=SourceRef)
    operation: Operation
    parameters: tuple[Parameter, ...] = ()
    body: RequestBody | Unknown = UNKNOWN
    responses: tuple[ResponseSpec, ...] = ()
    declared: Declared = Field(default_factory=Declared)
    #: What this endpoint requires in order to be called, per source. Sits
    #: beside ``declared`` rather than inside it because a requirement may rest
    #: on an observation, and ``Declared`` structurally cannot: ``BASES``
    #: excludes ``observed`` so a runtime fact can never be written back into
    #: what a document claimed.
    security: tuple[SecurityRequirement, ...] = ()
    #: Cross-parameter rules. Never inferred from a schema -- each was either
    #: asserted by an operator or forced by an observed rejection.
    constraints: tuple[Constraint, ...] = ()
    #: Parameters whose values come from another endpoint. Stated, not resolved.
    dependencies: tuple[Dependency, ...] = ()
    runtime: EndpointRuntime = Field(default_factory=EndpointRuntime)

    @model_validator(mode="after")
    def _reads_despite_method_is_post_only(self) -> EndpointDefinition:
        """The hard bound on :attr:`EndpointRuntime.reads_despite_method`.

        Checked where both halves are in view -- the method is on ``operation``
        and the claim is on ``runtime`` -- and at *load* time, so a definition
        that puts the claim on a DELETE cannot exist in the corpus at all,
        rather than being caught later by whoever happens to look.
        """
        reason = self.runtime.reads_despite_method
        if reason is None:
            return self
        if not reason.strip():
            raise ValueError(
                f"{self.id}: runtime.reads_despite_method is empty. It is a reason, "
                f"not a flag: say why this POST reads, because nothing here can check it"
            )
        if self.operation.method.upper() != "POST":
            raise ValueError(
                f"{self.id}: runtime.reads_despite_method is declared on a "
                f"{self.operation.method.upper()}. Only a POST may be claimed to read — "
                f"a search that does not fit in a query string. Every other non-read "
                f"method stays refused, which is the point of the rule"
            )
        return self

    # -- convenience -------------------------------------------------------

    def dependency_for(self, name: str) -> Dependency | None:
        for d in self.dependencies:
            if d.parameter == name:
                return d
        return None

    @property
    def ref(self) -> str:
        return f"{self.operation.method} {self.operation.path}"

    def parameter(self, name: str) -> Parameter | None:
        for p in self.parameters:
            if p.name == name:
                return p
        return None

    def params_in(self, location: str) -> list[Parameter]:
        return [p for p in self.parameters if p.location == location]

    @property
    def path_variables(self) -> list[str]:
        """Template variables in the path, from the path itself.

        Read off the path rather than from the parameter list on purpose: a
        specification that declares a templated path but forgets to declare the
        parameter is common, and the request still cannot be built without a
        value.
        """
        return re.findall(r"\{([^}/]+)\}", self.operation.path)

    def success_response(self) -> ResponseSpec | None:
        for r in self.responses:
            if r.status.startswith("2"):
                return r
        return None

    def documented_field_paths(self) -> list[str]:
        r = self.success_response()
        return list(r.schema_paths) if r else []


# ---------------------------------------------------------------------------
# Per-API bench configuration
# ---------------------------------------------------------------------------


class BenchConfig(BaseModel):
    """``corpus/<api>/bench.yaml`` -- defaults shared by every endpoint.

    Optional. An API with no bench.yaml still imports and still runs; it just
    has no defaults to fall back on, which for a parameterless endpoint is
    perfectly sufficient.
    """

    model_config = ConfigDict(frozen=True)

    #: Applied to every endpoint that declares a parameter of the same name.
    #: Endpoint-level ``runtime.parameters`` win; the CLI's ``--param`` wins
    #: over both.
    default_parameters: dict[str, Any] = Field(default_factory=dict)
    default_headers: dict[str, str] = Field(default_factory=dict)
    #: ISO dates used when an experiment needs a window and none was given.
    date_window: dict[str, str] = Field(default_factory=dict)
    #: Endpoint ids, or ``fnmatch`` globs, to leave disabled by default. Large
    #: specifications contain plenty of operations nobody intends to call.
    disabled: tuple[str, ...] = ()
    #: Per-experiment defaults, same shape as ``EndpointRuntime.experiments``.
    experiments: dict[str, dict[str, Any]] = Field(default_factory=dict)
    #: Cross-parameter rules that hold across this whole API.
    #:
    #: Open-Meteo forced this: the same ``forecast_days`` / ``start_date``
    #: exclusion was rejected by five different operations on five different
    #: hosts. Declaring it nine times would be nine places to keep in step.
    #: Applied only to endpoints that actually declare the named parameters, so
    #: an API-wide rule cannot leak onto an operation it does not concern.
    constraints: tuple[Constraint, ...] = ()
    #: How many operations the provider documents in total, when that is known
    #: to be more than the corpus acquired. Forge API cannot discover this
    #: -- it can only count what it holds -- so an operator records it here and
    #: the surface audit reports the gap instead of silently understating the
    #: denominator. Findings 0006 §3: Open-Meteo publishes nine, we held one.
    expected_documented: int | None = None
    #: What is missing and how to get it. Shown beside the gap.
    acquisition_note: str | None = None
    notes: str | None = None


# ---------------------------------------------------------------------------
# Targets: one API, several concrete connections
# ---------------------------------------------------------------------------


class TargetSpec(BaseModel):
    """One concrete way to reach an API. ``corpus/<api>/targets.yaml``.

    An API is not a URL. OCPI is the case that forces this: peers exchange
    endpoints at runtime, every peer has its own root and its own token, and the
    *documented surface is identical for all of them*. Duplicating sixteen
    endpoint definitions per peer would make the corpus a copy of itself, and
    the copies would drift.

    So a target carries only what differs between connections -- where to send
    the request, which credential to use, what to send on every call -- and the
    endpoint definitions stay single. Nothing here is a conclusion about the
    API, and nothing here is a semantic layer: a target is configuration, in the
    same sense that ``bench.yaml`` is configuration.

    **No secret ever appears here.** ``auth.secret_ref`` names a reference, and
    the reference is resolved by ``lab.runtime.secrets`` at request time.
    """

    model_config = ConfigDict(frozen=True)

    id: str
    #: Root for this connection. Consulted below ``runtime.server`` and above
    #: the specification's own ``servers`` -- see ``lab.bench.plan``. Optional:
    #: a target may exist purely to carry a different credential.
    base_url: str | None = None
    #: This connection's credential. Replaces the API's ``auth`` block whole
    #: rather than merging with it: a partner declares its own mode, scheme and
    #: reference, and "which fields inherit?" is a question with no good answer.
    auth: AuthSpec | None = None
    #: Sent on every request through this target.
    default_headers: dict[str, str] = Field(default_factory=dict)
    default_parameters: dict[str, Any] = Field(default_factory=dict)
    notes: str | None = None


def slugify(method: str, path: str) -> str:
    """Filesystem-safe endpoint id derived from method and path.

    Collisions are possible in principle (``/a/b`` and ``/a_b`` slugify alike)
    and are resolved by the importer, which knows the whole set, rather than
    here, which sees one path at a time.
    """
    body = re.sub(r"[{}]", "", path.strip("/"))
    body = re.sub(r"[^A-Za-z0-9]+", "_", body).strip("_")
    return f"{method.lower()}__{body or 'root'}"
