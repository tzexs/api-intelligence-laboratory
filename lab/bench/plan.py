"""From an endpoint definition to a concrete request -- or to a stated blocker.

The planner is where "we cannot call this" becomes a *result* rather than an
exception. Section 5 of the brief is explicit: a missing credential must not
make an endpoint disappear from the corpus. So :func:`plan` always returns a
:class:`RequestPlan`; a plan that cannot be executed carries ``blocked`` and a
machine-readable reason, and the endpoint stays exactly as investigable on the
documentary side as it was before.

Value precedence, lowest to highest:

    specification default  <  bench.yaml defaults  <  endpoint runtime  <  caller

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
from lab.bench.model import UNKNOWN, BenchConfig, EndpointDefinition, is_unknown
from lab.runtime.auth import AuthConfig, CredentialState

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
    MISSING_REQUIRED_PARAMETER = "missing_required_parameter"
    UNRESOLVED_PATH_VARIABLE = "unresolved_path_variable"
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
    blocked: BlockReason | None = None
    detail: str | None = None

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
        )

    def with_credential(self, state: CredentialState) -> RequestPlan:
        """A copy sent with a different credential state.

        A plan blocked *only* for want of a valid credential becomes executable
        when the state is ``ABSENT`` or ``INVALID``: characterising the
        unauthenticated response is precisely what we do when we have no key,
        and refusing to send it would throw away the one observation an
        unauthenticated API still permits. Every other blocker survives.
        """
        blocked, detail = self.blocked, self.detail
        if blocked is BlockReason.MISSING_CREDENTIALS and state is not CredentialState.VALID:
            blocked, detail = None, None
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
        )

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

    if start_name is None and end_name is None:
        # A single temporal parameter that is neither bound: a settlement date,
        # for instance. One value is the honest reading.
        only = names[0]
        values[only] = _format_for(endpoint, only, iso_end, dt_end)

    return values, [n for n in (start_name, end_name) if n] or list(values)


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
) -> RequestPlan:
    """Build the request for one endpoint, or state why it cannot be built.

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

    # 5. the caller
    for name, value in overrides.items():
        put(name, value, "caller")

    # -- path ---------------------------------------------------------------
    server = endpoint.operation.server
    if is_unknown(server) or not server:
        server = spec.base_url
    if not server:
        return RequestPlan(
            endpoint_id=endpoint.id,
            method=endpoint.operation.method,
            url="",
            blocked=BlockReason.NO_SERVER,
            detail="neither the specification nor api.yaml provides a base URL",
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
        return RequestPlan(
            endpoint_id=endpoint.id,
            method=endpoint.operation.method,
            url=url,
            provenance=provenance,
            blocked=BlockReason.UNRESOLVED_PATH_VARIABLE,
            detail=(
                f"no value for path variable(s) {missing_path_vars}. Set them under "
                f"runtime.parameters in the endpoint file, or pass --param."
            ),
        )

    # -- required query parameters -----------------------------------------
    missing_required = [
        p.name
        for p in endpoint.parameters
        if p.is_required and p.location in ("query", "header") and p.name not in values
    ]
    if missing_required:
        return RequestPlan(
            endpoint_id=endpoint.id,
            method=endpoint.operation.method,
            url=url,
            provenance=provenance,
            blocked=BlockReason.MISSING_REQUIRED_PARAMETER,
            detail=(
                f"the specification marks {missing_required} required and no value is "
                f"configured for them"
            ),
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
            detail=(
                f"host {host!r} is not in allowed_hosts {sorted(spec.allowed_hosts)}. Add it to "
                f"corpus/{spec.id}/api.yaml deliberately."
            ),
        )
    if endpoint.operation.method not in spec.allowed_methods():
        return RequestPlan(
            endpoint_id=endpoint.id,
            method=endpoint.operation.method,
            url=url,
            query=query,
            headers=headers,
            provenance=provenance,
            blocked=BlockReason.METHOD_NOT_ALLOWED,
            detail=(
                f"{endpoint.operation.method} is not permitted for {spec.id} "
                f"({sorted(spec.allowed_methods())}). Write methods require a sandbox or "
                f"simulated environment."
            ),
        )

    # -- credentials --------------------------------------------------------
    # Last, on purpose. Everything above is established first so that a blocked
    # endpoint still reports the request it *would* have sent -- which is the
    # difference between "we are locked out of this known call" and "we know
    # nothing about this endpoint".
    if spec.auth.required and credential is CredentialState.VALID and not auth.available():
        return RequestPlan(
            endpoint_id=endpoint.id,
            method=endpoint.operation.method,
            url=url,
            query=query,
            headers=headers,
            provenance=provenance,
            blocked=BlockReason.MISSING_CREDENTIALS,
            detail=(
                f"{spec.id} requires a credential in ${spec.auth.env_var}, which is not set. "
                f"The endpoint remains in the corpus and its documentation remains investigable."
            ),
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
    )


def credential_note(spec: ApiSpec, auth: AuthConfig) -> str:
    """One line describing the credential situation, for evidence and reports."""
    if spec.auth.mode == "none":
        return "no credential is required"
    if auth.available():
        return f"credential present in ${spec.auth.env_var} (value never recorded)"
    required = "required" if spec.auth.required else "optional"
    return f"no credential in ${spec.auth.env_var}; auth is {required} for this API"


__all__ = [
    "UNKNOWN",
    "BlockReason",
    "DateWindow",
    "RequestPlan",
    "credential_note",
    "plan",
    "resolve_window",
]
