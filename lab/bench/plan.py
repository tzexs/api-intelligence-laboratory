"""From an endpoint definition to a concrete request -- or to a stated blocker.

The planner is where "we cannot call this" becomes a *result* rather than an
exception. Section 5 of the brief is explicit: a missing credential must not
make an endpoint disappear from the corpus. So :func:`plan` always returns a
:class:`RequestPlan`; a plan that cannot be executed carries ``blocked`` and a
machine-readable reason, and the endpoint stays exactly as investigable on the
documentary side as it was before.

Value precedence, lowest to highest:

    specification default  <  bench.yaml  <  target  <  endpoint runtime  <  caller

and for the root of the URL, most specific operator statement first:

    runtime.server  >  target.base_url  >  operation.server  >  spec.base_url

The caller is the engineer at the CLI, so the engineer always wins. A
specification ``default`` is applied only when it exists; nothing is invented to
fill a gap, and a required parameter with no value anywhere is a blocker with
that parameter named.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from enum import StrEnum
from typing import Any
from urllib.parse import urlsplit

from lab.acquire.registry import ApiSpec
from lab.bench.diagnosis import Diagnosis, explain
from lab.bench.model import UNKNOWN, BenchConfig, EndpointDefinition, TargetSpec, is_unknown
from lab.bench.propose import ValueSource, propose
from lab.runtime.auth import AuthConfig, AuthMode, CredentialState
from lab.runtime.secrets import SecretStatus

#: Parameter names conventionally used for the lower and upper bound of a time
#: window. Conventions, not contracts -- which is why the experiment that uses
#: them records the pairing it chose rather than assuming it was right.
START_NAMES = (
    "from", "start", "start_date", "startdate", "since", "modifiedsince",
    "publishdatetimefrom", "settlementdatefrom", "from_date",
)
END_NAMES = (
    "to", "end", "end_date", "enddate", "until", "publishdatetimeto",
    "settlementdateto", "to_date",
)


class BlockReason(StrEnum):
    """Why a request could not be built or sent. Each is a research result."""

    MISSING_CREDENTIALS = "missing_credentials"
    #: The credential's *state* could not be determined -- the secret provider
    #: failed, is unreachable, or is not implemented in this build. Distinct from
    #: ``MISSING_CREDENTIALS`` because the two have different next actions and
    #: because saying "no credential in $X" about a vault we never reached is a
    #: statement Forge API has no grounds for.
    CREDENTIAL_UNRESOLVED = "credential_unresolved"
    MISSING_REQUIRED_PARAMETER = "missing_required_parameter"
    UNRESOLVED_PATH_VARIABLE = "unresolved_path_variable"
    #: A value that only exists in another endpoint's response. Distinct from a
    #: merely unconfigured parameter, because the fix is different: no amount of
    #: reading the specification produces one, and the engineer has to fetch it.
    UNRESOLVED_DEPENDENCY = "unresolved_dependency"
    NO_SERVER = "no_server"
    HOST_NOT_ALLOWED = "host_not_allowed"
    METHOD_NOT_ALLOWED = "method_not_allowed"
    DISABLED = "disabled"


@dataclass(frozen=True)
class RequestPlan:
    """A request the bench is prepared to send, or a stated reason it will not."""

    endpoint_id: str
    method: str
    url: str
    query: dict[str, Any] = field(default_factory=dict)
    headers: dict[str, str] = field(default_factory=dict)
    body: Any = None
    credential: CredentialState = CredentialState.VALID
    #: Where each supplied value came from, so a surprising request can be
    #: explained without re-deriving the precedence rules by hand.
    provenance: dict[str, str] = field(default_factory=dict)
    #: The operator's stated reason that this POST reads, when there is one.
    #: Carried rather than re-read at send time so that what was checked and
    #: what was sent cannot be two different decisions.
    reads_despite_method: str | None = None
    blocked: BlockReason | None = None
    detail: str | None = None
    #: What the blocker is *about*: the parameter names, the path variables, the
    #: host, the credential reference. The detail sentence already contains them,
    #: but only as prose, and prose is not something an aggregate can count or a
    #: screen can name. Kept beside the reason so "59 endpoints are blocked" can
    #: become "59 endpoints need settlementDate" without parsing English back.
    subjects: tuple[str, ...] = ()
    #: Which connection this request was built for, or ``None`` when the API's
    #: own configuration was used. Carried on the plan rather than left implicit
    #: because two runs of the same endpoint against two peers are only
    #: distinguishable if each says which peer it addressed.
    target: str | None = None
    #: Which layer supplied the root of the URL. Four layers can, and reading a
    #: surprising host off the plan is otherwise a guessing game.
    server_source: str = "spec.base_url"

    @property
    def executable(self) -> bool:
        return self.blocked is None

    def with_query(self, **overrides: Any) -> RequestPlan:
        """A copy with extra query parameters. Used by experiments to vary one thing."""
        merged = {**self.query, **{k: v for k, v in overrides.items() if v is not None}}
        dropped = {k for k, v in overrides.items() if v is None}
        return RequestPlan(
            endpoint_id=self.endpoint_id,
            method=self.method,
            url=self.url,
            query={k: v for k, v in merged.items() if k not in dropped},
            headers=dict(self.headers),
            body=self.body,
            credential=self.credential,
            provenance={
                **self.provenance,
                **{k: "experiment" for k in overrides},
            },
            blocked=self.blocked,
            detail=self.detail,
            subjects=self.subjects,
            reads_despite_method=self.reads_despite_method,
            target=self.target,
            server_source=self.server_source,
        )

    def with_credential(self, state: CredentialState) -> RequestPlan:
        """A copy sent with a different credential state.

        A plan blocked *only* for want of a valid credential becomes executable
        when the state is ``ABSENT`` or ``INVALID``: characterising the
        unauthenticated response is precisely what we do when we have no key,
        and refusing to send it would throw away the one observation an
        unauthenticated API still permits. Every other blocker survives.

        The same holds when the credential's state is merely *unknown*: probing
        without a key needs no key, so a vault being down must not also cost us
        the unauthenticated observation.
        """
        credential_blockers = {
            BlockReason.MISSING_CREDENTIALS,
            BlockReason.CREDENTIAL_UNRESOLVED,
        }
        blocked, detail, subjects = self.blocked, self.detail, self.subjects
        if blocked in credential_blockers and state is not CredentialState.VALID:
            blocked, detail, subjects = None, None, ()
        return RequestPlan(
            endpoint_id=self.endpoint_id,
            method=self.method,
            url=self.url,
            query=dict(self.query),
            headers=dict(self.headers),
            body=self.body,
            credential=state,
            provenance=dict(self.provenance),
            blocked=blocked,
            detail=detail,
            subjects=subjects,
            reads_despite_method=self.reads_despite_method,
            target=self.target,
            server_source=self.server_source,
        )

    def diagnose(self) -> Diagnosis | None:
        """The blocker in words, or ``None`` because there is no blocker.

        ``describe`` is for an engineer reading a log; this is for the person at
        the screen who has to decide whom to ask. Same fact, two readers.
        """
        if self.blocked is None:
            return None
        return explain(str(self.blocked), self.subjects)

    def describe(self) -> str:
        if self.blocked:
            return f"BLOCKED {self.blocked}: {self.detail}"
        query = "&".join(f"{k}={v}" for k, v in sorted(self.query.items()))
        return f"{self.method} {self.url}{'?' + query if query else ''}"


@dataclass(frozen=True)
class DateWindow:
    """A closed interval an experiment can move, widen or split."""

    start: date
    end: date

    @staticmethod
    def recent(days: int = 1, offset_days: int = 2) -> DateWindow:
        """A short window a few days back.

        Offset from today on purpose: several of the corpus APIs publish
        settlement or forecast data with a lag, and a window ending *now*
        returns empty for reasons that have nothing to do with the filter under
        test. An empty result that is an artefact of the clock is the most
        expensive kind of false finding.
        """
        end = datetime.now(UTC).date() - timedelta(days=offset_days)
        return DateWindow(start=end - timedelta(days=days), end=end)

    def shift(self, days: int) -> DateWindow:
        return DateWindow(self.start + timedelta(days=days), self.end + timedelta(days=days))

    def as_iso(self) -> tuple[str, str]:
        return self.start.isoformat(), self.end.isoformat()

    def as_datetime_iso(self) -> tuple[str, str]:
        return f"{self.start.isoformat()}T00:00:00Z", f"{self.end.isoformat()}T00:00:00Z"


def _format_for(endpoint: EndpointDefinition, name: str, value: str, iso_datetime: str) -> str:
    """Render a date the way the parameter declares it wants it."""
    param = endpoint.parameter(name)
    if param is not None and param.format == "date-time":
        return iso_datetime
    return value


def resolve_window(
    endpoint: EndpointDefinition,
    config: BenchConfig,
    *,
    start: str | None = None,
    end: str | None = None,
) -> tuple[dict[str, Any], list[str]]:
    """Fill the endpoint's declared date parameters from a window.

    Returns ``(values, names)``. ``names`` is empty when the endpoint declares
    no date parameters at all -- which is itself worth knowing, and is why the
    window experiment reports "not applicable" rather than inventing a filter.

    Which two parameters form the window is decided by name, and the pairing is
    a guess: ``from``/``to`` and ``start_date``/``end_date`` are conventions,
    not contracts. The experiment that uses this records the pairing it used.
    """
    names = endpoint.declared.date_params.value
    if is_unknown(names) or not isinstance(names, list) or not names:
        return {}, []

    window = DateWindow.recent()
    if config.date_window.get("start") and config.date_window.get("end"):
        window = DateWindow(
            start=date.fromisoformat(str(config.date_window["start"])),
            end=date.fromisoformat(str(config.date_window["end"])),
        )
    if start and end:
        window = DateWindow(start=date.fromisoformat(start), end=date.fromisoformat(end))

    iso_start, iso_end = window.as_iso()
    dt_start, dt_end = window.as_datetime_iso()

    lower = {n.lower(): n for n in names}
    values: dict[str, Any] = {}

    def assign(candidates: tuple[str, ...], value: str, dt_value: str) -> str | None:
        for candidate in candidates:
            if candidate in lower:
                name = lower[candidate]
                values[name] = _format_for(endpoint, name, value, dt_value)
                return name
        return None

    start_name = assign(START_NAMES, iso_start, dt_start)
    end_name = assign(END_NAMES, iso_end, dt_end)

    if len(names) > 1 and not (start_name and end_name):
        # More than one date parameter, and this vocabulary could not name both
        # bounds. Whatever it *did* match would go out as a lower bound with no
        # upper bound, which Elexon rejects outright:
        #
        #   "The MeasurementDateTimeTo field must be set if the
        #    MeasurementDateTimeFrom field is set"
        #
        # Findings 0006 §6.1 counted 14 endpoints in this state. Sending nothing
        # leaves the endpoint unfiltered and working; sending half a window
        # turns a good request into a 400 that reads like the endpoint's fault.
        return {}, []

    if start_name is None and end_name is None:
        # Exactly one temporal parameter, and it is neither bound: a settlement
        # date, for instance. One value is the honest reading.
        only = names[0]
        values[only] = _format_for(endpoint, only, iso_end, dt_end)

    return values, [n for n in (start_name, end_name) if n] or list(values)


def _blocked_for_missing(
    endpoint: EndpointDefinition,
    missing: list[str],
    url: str,
    provenance: dict[str, str],
    *,
    fallback: BlockReason,
    fallback_detail: str,
    target: str | None = None,
    server_source: str = "spec.base_url",
) -> RequestPlan:
    """Blocked, saying which *kind* of missing this is.

    A parameter with a declared dependency is a different research state from
    one nobody has configured: the second is fixed by editing a file, the first
    cannot be fixed by reading anything and needs a request to another endpoint
    first. Collapsing them loses the only part an engineer can act on.
    """
    dependent = [(n, endpoint.dependency_for(n)) for n in missing]
    dependent = [(n, d) for n, d in dependent if d is not None]

    if dependent:
        parts = []
        for name, dep in dependent:
            where = dep.source_endpoint or "another endpoint"
            path = f" at {dep.source_path}" if dep.source_path else ""
            parts.append(f"{name} comes from {where}{path}")
        detail = "; ".join(parts)
        # The endpoint that produces the value, not the parameter that wants it:
        # §4.1 of Proposal 0016 asks this reason to name what somebody has to run.
        sources = tuple(dict.fromkeys(
            d.source_endpoint for _, d in dependent if d.source_endpoint
        ))
        notes = [d.note for _, d in dependent if d.note]
        if notes:
            detail += ". " + " ".join(notes)
        return RequestPlan(
            endpoint_id=endpoint.id,
            method=endpoint.operation.method,
            url=url,
            provenance=provenance,
            blocked=BlockReason.UNRESOLVED_DEPENDENCY,
            subjects=sources or tuple(n for n, _ in dependent),
            detail=(
                f"{detail} No specification supplies these values. Fetch one and supply it "
                f"by hand; the bench does not resolve dependencies automatically."
            ),
            target=target,
            server_source=server_source,
        )

    return RequestPlan(
        endpoint_id=endpoint.id,
        method=endpoint.operation.method,
        url=url,
        provenance=provenance,
        blocked=fallback,
        detail=fallback_detail,
        subjects=tuple(missing),
        target=target,
        server_source=server_source,
    )


def plan(
    *,
    endpoint: EndpointDefinition,
    spec: ApiSpec,
    config: BenchConfig,
    auth: AuthConfig,
    overrides: dict[str, Any] | None = None,
    start: str | None = None,
    end: str | None = None,
    credential: CredentialState = CredentialState.VALID,
    include_dates: bool = True,
    accept: str | None = None,
    extra_headers: dict[str, str] | None = None,
    target: TargetSpec | None = None,
    auth_required: bool | None = None,
) -> RequestPlan:
    """Build the request for one endpoint, or state why it cannot be built.

    ``target`` selects one of the API's declared connections. It supplies the
    root of the URL, headers and parameters to send on every call through it,
    and -- through ``auth``, which the caller resolves -- the credential. It is
    optional everywhere: ``None`` reproduces the behaviour that existed before
    connections were representable at all.

    ``accept`` overrides the endpoint's configured Accept header. Content
    negotiation is a real experimental variable rather than a constant: Elexon
    serves JSON, XML and CSV from a single operation, and whether the three
    carry the same records is a question worth asking.

    ``extra_headers`` are merged last. Nothing here inspects them for
    credentials -- authentication is applied at the transport, where the
    redactor knows the secret. A caller that accepts header values from an
    untrusted source is responsible for refusing credential-bearing names
    *before* calling this, because a secret typed in by hand is a secret the
    redactor was never told about and therefore cannot scrub from evidence.

    ``auth_required`` lets the caller state that this request must be
    authenticated, overriding what the API or the target declares. ``None`` --
    the default -- is exactly the behaviour that existed before, so nothing that
    does not pass it can change.
    """
    overrides = dict(overrides or {})
    provenance: dict[str, str] = {}
    values: dict[str, Any] = {}

    def put(name: str, value: Any, source: str) -> None:
        values[name] = value
        provenance[name] = source

    # 1. specification defaults
    for param in endpoint.parameters:
        if not is_unknown(param.default):
            put(param.name, param.default, "spec_default")

    # 2. bench.yaml, for parameters this endpoint actually declares
    declared_names = {p.name for p in endpoint.parameters} | set(endpoint.path_variables)
    for name, value in config.default_parameters.items():
        if name in declared_names:
            put(name, value, "bench.yaml")

    # 2b. the selected connection. Above bench.yaml because "a default for this
    #     API" is less specific than "a default for this connection to it", and
    #     below the endpoint file because that is per-operation. Restricted to
    #     declared parameters for the same reason bench.yaml is: a name is not a
    #     contract, and Findings 0007 §5.1 records an API-wide default producing
    #     HTTP 400 on the operations that happened to share a parameter name.
    if target is not None:
        for name, value in target.default_parameters.items():
            if name in declared_names:
                put(name, value, f"target:{target.id}")

    # 3. the endpoint file
    for name, value in endpoint.runtime.parameters.items():
        put(name, value, "endpoint")

    # 4. a date window, when the endpoint declares date parameters and the
    #    caller has not already pinned them by hand
    explicit_window = bool(start or end)
    # A date window is applied by default ONLY when the specification declares a
    # date format on the parameters. When the parameters were merely *named*
    # like dates, sending a window silently narrows every baseline request on a
    # guess -- and an empty result caused by our own unrequested filter is
    # indistinguishable from an endpoint that has no data. The window experiment
    # still varies them deliberately, and records that the basis was a guess.
    if include_dates and not explicit_window:
        include_dates = endpoint.declared.date_params.basis == "spec"

    if include_dates:
        window_values, _ = resolve_window(endpoint, config, start=start, end=end)
        for name, value in window_values.items():
            # A window the caller asked for overrides configuration; a default
            # window fills only what nothing else has set.
            already_configured = provenance.get(name) in ("endpoint", "bench.yaml")
            if explicit_window or (name not in overrides and not already_configured):
                put(name, value, "date_window")

    # 4b. what the specification itself offers, for REQUIRED parameters and
    #     path variables that still have no value.
    #
    #     Required only, deliberately. An optional parameter's example is not
    #     needed to build the request, and sending it would silently narrow
    #     every baseline call on a value nobody asked for -- the same mistake as
    #     applying a guessed date filter. Forge API shows the proposal for
    #     optional parameters too; accepting one is the engineer's act.
    #
    #     Findings 0006 §5: 55 Elexon operations were blocked purely because the
    #     planner never read an `example` the provider had published.
    needed = {p.name for p in endpoint.parameters if p.is_required}
    needed |= set(endpoint.path_variables)
    for name in sorted(needed):
        if name in values or name in overrides:
            continue
        param = endpoint.parameter(name)
        proposal = propose(param, name=name)
        if proposal.source is ValueSource.GENERATED:
            # A date the window would have supplied. If the window declined to
            # fire (an unpaired pair, or a non-spec basis) there is nothing
            # deterministic left, and inventing one is not an option.
            continue
        if proposal.resolved:
            put(name, proposal.value, str(proposal.source))

    # 5. the caller
    for name, value in overrides.items():
        put(name, value, "caller")

    # -- path ---------------------------------------------------------------
    # Operator statements outrank documentary ones, most specific first:
    #
    #   runtime.server     an operator, about THIS operation
    #   target.base_url    an operator, about THIS connection
    #   operation.server   the specification, about this operation
    #   spec.base_url      the corpus default
    #
    # The specification is the better authority right up until it is
    # demonstrably wrong, and only a person can establish that -- which is why
    # both operator layers sit above it. `operation.server` still decides
    # whenever no target is selected, so an API with no targets behaves exactly
    # as it did before they existed. A target that does replace it is doing so
    # in the open: the plan carries `server_source` and the preview shows it.
    server, server_source = None, "spec.base_url"
    for candidate, source in (
        (endpoint.runtime.server, "runtime.server"),
        (target.base_url if target else None, f"target:{target.id}" if target else None),
        (endpoint.operation.server, "operation.server"),
        (spec.base_url, "spec.base_url"),
    ):
        if candidate and not is_unknown(candidate):
            server, server_source = candidate, source or "target"
            break

    target_id = target.id if target else None
    if not server:
        return RequestPlan(
            endpoint_id=endpoint.id,
            method=endpoint.operation.method,
            url="",
            blocked=BlockReason.NO_SERVER,
            detail="neither the specification nor api.yaml provides a base URL",
            target=target_id,
        )

    path = endpoint.operation.path
    missing_path_vars: list[str] = []
    for variable in endpoint.path_variables:
        if variable in values and values[variable] is not None:
            path = path.replace(f"{{{variable}}}", str(values.pop(variable)))
            provenance[f"path:{variable}"] = provenance.pop(variable, "unknown")
        else:
            missing_path_vars.append(variable)

    url = server.rstrip("/") + "/" + path.lstrip("/")

    if missing_path_vars:
        return _blocked_for_missing(
            endpoint, missing_path_vars, url, provenance,
            fallback=BlockReason.UNRESOLVED_PATH_VARIABLE,
            fallback_detail=(
                f"no value for path variable(s) {missing_path_vars}. Set them under "
                f"runtime.parameters in the endpoint file, or pass --param."
            ),
            target=target_id,
            server_source=server_source,
        )

    # -- required query parameters -----------------------------------------
    missing_required = [
        p.name
        for p in endpoint.parameters
        if p.is_required and p.location in ("query", "header") and p.name not in values
    ]
    if missing_required:
        return _blocked_for_missing(
            endpoint, missing_required, url, provenance,
            fallback=BlockReason.MISSING_REQUIRED_PARAMETER,
            fallback_detail=(
                f"the specification marks {missing_required} required and no value is "
                f"configured for them, and it publishes no example, default or enum to "
                f"draw one from"
            ),
            target=target_id,
            server_source=server_source,
        )

    # -- split query from headers ------------------------------------------
    header_names = {p.name for p in endpoint.params_in("header")}
    query = {
        name: value
        for name, value in values.items()
        if name not in header_names and value is not None
    }
    headers = {
        "Accept": accept or endpoint.runtime.accept,
        **config.default_headers,
        # Same precedence story as the parameters: this connection's defaults
        # are more specific than the API's and less specific than this
        # operation's.
        **(target.default_headers if target else {}),
        **{name: str(values[name]) for name in header_names if name in values},
        **endpoint.runtime.headers,
        **{k: str(v) for k, v in (extra_headers or {}).items()},
    }

    # -- policy, checked before anything is sent ---------------------------
    host = urlsplit(url).hostname or ""
    if host not in set(spec.allowed_hosts):
        return RequestPlan(
            endpoint_id=endpoint.id,
            method=endpoint.operation.method,
            url=url,
            query=query,
            headers=headers,
            provenance=provenance,
            blocked=BlockReason.HOST_NOT_ALLOWED,
            subjects=(host,),
            detail=(
                f"host {host!r} is not in allowed_hosts {sorted(spec.allowed_hosts)}. Add it to "
                f"corpus/{spec.id}/api.yaml deliberately."
            ),
            target=target_id,
            server_source=server_source,
        )
    # A POST an operator has written down as a read -- a search. Narrow by
    # construction: the model refuses the claim on any other method, so this
    # can never widen past one endpoint's POST. The reason travels onto the
    # plan so the evidence says on whose assertion the request went out.
    reads_despite_method = (
        endpoint.runtime.reads_despite_method
        if endpoint.operation.method.upper() == "POST"
        else None
    )
    if endpoint.operation.method not in spec.allowed_methods() and not reads_despite_method:
        return RequestPlan(
            endpoint_id=endpoint.id,
            method=endpoint.operation.method,
            url=url,
            query=query,
            headers=headers,
            provenance=provenance,
            blocked=BlockReason.METHOD_NOT_ALLOWED,
            subjects=(endpoint.operation.method,),
            detail=(
                f"{endpoint.operation.method} is not permitted for {spec.id} "
                f"({sorted(spec.allowed_methods())}). Write methods require a sandbox or "
                f"simulated environment."
            ),
            target=target_id,
            server_source=server_source,
        )

    # -- credentials --------------------------------------------------------
    # Last, on purpose. Everything above is established first so that a blocked
    # endpoint still reports the request it *would* have sent -- which is the
    # difference between "we are locked out of this known call" and "we know
    # nothing about this endpoint".
    # Whether authentication is required is a property of the connection when a
    # target declares its own: a partner that needs a token does not stop
    # needing one because the API's default block says otherwise.
    # The caller may state it instead. Selecting an authentication profile is a
    # person saying "authenticate this request", and a profile whose credential
    # turns out to be absent must block on `missing_credentials` even when the
    # API's own block says authentication is optional. It is a value the caller
    # supplies, not a fifth layer of precedence: `None` is the behaviour that
    # existed before profiles did.
    if auth_required is None:
        auth_required = (
            target.auth.required if (target and target.auth) else spec.auth.required
        )
    if auth_required and credential is CredentialState.VALID:
        state = auth.credential()
        if state.status is not SecretStatus.PRESENT:
            # Two blockers, not one. "The credential is absent" is fixed by
            # supplying it; "the credential's state is unknown" is fixed by
            # repairing the provider, and reporting the second as the first
            # sends an operator to add a key that may already be there.
            unresolved = state.status is SecretStatus.UNRESOLVED
            return RequestPlan(
                endpoint_id=endpoint.id,
                method=endpoint.operation.method,
                url=url,
                query=query,
                headers=headers,
                provenance=provenance,
                blocked=(
                    BlockReason.CREDENTIAL_UNRESOLVED
                    if unresolved
                    else BlockReason.MISSING_CREDENTIALS
                ),
                subjects=(auth.ref,) if auth.ref else (),
                detail=(
                    f"{spec.id} requires a credential at {auth.ref or 'an undeclared reference'}"
                    + (
                        f", and its state could not be determined: {state.detail} "
                        f"Whether a credential exists is UNKNOWN, not absent."
                        if unresolved
                        else f", which is absent: {state.detail}"
                    )
                    + " The endpoint remains in the corpus and its documentation remains "
                    "investigable."
                ),
                target=target_id,
                server_source=server_source,
            )

    return RequestPlan(
        endpoint_id=endpoint.id,
        method=endpoint.operation.method,
        url=url,
        query=query,
        headers=headers,
        body=endpoint.runtime.body,
        credential=credential,
        provenance=provenance,
        reads_despite_method=reads_despite_method,
        target=target_id,
        server_source=server_source,
    )


def credential_note(spec: ApiSpec, auth: AuthConfig) -> str:
    """One line describing the credential situation, for evidence and reports.

    Carries both facts, because they move independently: what the API *declares*
    about authentication, and what this machine could establish about the
    credential just now. A provider outage changes the second and never the
    first, and the manifest of a run made during one has to say so -- otherwise
    a 403 recorded that day is indistinguishable from a 403 caused by a key that
    was never valid.
    """
    if spec.auth.mode == "none":
        return "authentication is not configured for this API; no credential is required"

    required = "required" if spec.auth.required else "optional"
    state = auth.credential()
    ref = auth.ref or "no declared reference"
    match state.status:
        case SecretStatus.PRESENT:
            note = f"credential present at {ref} (value never recorded)"
        case SecretStatus.UNRESOLVED:
            note = (
                f"credential state at {ref} is UNRESOLVED, not absent: {state.detail} "
                f"Nothing was established about whether a credential exists"
            )
        case _:
            note = f"no credential at {ref}"
    return f"authentication is {required} for this API; {note}"


def credential_view(spec: ApiSpec, auth: AuthConfig) -> dict[str, Any]:
    """The credential situation as structured data. One definition, four screens.

    Two blocks, never merged:

    ``authentication``  what the API declares. A property of the corpus entry.
    ``credential``      what this machine could establish just now, tri-state.

    A vault outage moves the second to ``unresolved`` and leaves the first
    exactly as it was, so the interface can say "this API requires a key and we
    do not know whether we have one" -- a sentence a boolean cannot express.

    Nothing here can carry a value: :class:`SecretState` has nowhere to put one.
    """
    state = auth.credential()
    return {
        "authentication": {
            "configured": spec.auth.mode != AuthMode.NONE,
            "mode": str(spec.auth.mode),
            "required": spec.auth.required,
        },
        "credential": {
            **state.to_json(),
            # Kept beside the reference because it is what an operator types
            # into a shell, and because every corpus entry today uses it.
            "env_var": spec.auth.env_var,
        },
        "status": str(state.status),
        "note": credential_note(spec, auth),
    }


__all__ = [
    "UNKNOWN",
    "BlockReason",
    "DateWindow",
    "RequestPlan",
    "credential_note",
    "credential_view",
    "plan",
    "resolve_window",
]
