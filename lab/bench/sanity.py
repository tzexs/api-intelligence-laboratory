"""The sanity check: diagnose by the pattern, not by one request.

Proposal 0016 §4.2, and the answer to "se o base url tá errado". A wrong base
URL and a wrong parameter both surface as a request that failed, and one
endpoint cannot tell them apart. A handful can:

    every endpoint 404s                 the base URL is wrong, not the parameters
    every endpoint 401/403s, same body  it authenticates, whatever the document says
    one 400 while its neighbours answer that endpoint's parameters
    200, but the body is HTML           the URL is a web page, not the API
    2xx JSON, records not locatable     the record path -- a question for a person
    nothing answers at all              the host does not resolve or cannot be reached

Each rule below is one row of that table, and each was a real case before it
was a rule: Findings 0005 §3.2 and §3.3, Findings 0006 §4.1. The output is a
:class:`Verdict` -- a sentence a person can forward, with the responses that
support it listed beside it. It is never a green tick: the last rule says what
a small sample cannot say.

Nothing here sends anything. :func:`choose_sample` picks the endpoints and
:func:`read_pattern` reads the observations; the sending is the ordinary
runner, with the ordinary planner, allowlist, budget and recorder in the way.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from typing import Any

from lab.bench.diagnosis import AUDIENCE_LABEL, Audience, explain
from lab.bench.inspect import inspect_body
from lab.bench.model import EndpointDefinition
from lab.bench.plan import BlockReason, plan
from lab.bench.registry import BenchApi
from lab.runtime.auth import AuthConfig, AuthMode

#: How many endpoints a test sends by default. Six is enough to see a pattern
#: and few enough that pressing the button is not a decision.
SAMPLE_SIZE = 6

#: Blockers that do not stop a probe: the unauthenticated request is exactly
#: the observation Findings 0006 §4.1 needed, and the runner sends it without
#: a key. Every other blocker keeps the endpoint out of the sample.
_PROBE_ANYWAY = {BlockReason.MISSING_CREDENTIALS, BlockReason.CREDENTIAL_UNRESOLVED}


def _first_segment(path: str) -> str:
    for part in path.split("/"):
        if part and not part.startswith("{"):
            return part
    return ""


def choose_sample(
    api: BenchApi, *, size: int = SAMPLE_SIZE, auth: AuthConfig | None = None
) -> list[EndpointDefinition]:
    """The endpoints worth spending a request on, in the order to spend them.

    Constructible ones only -- a request the planner refuses teaches nothing
    about the server -- reads before writes, and spread over the first path
    segment before doubling up, because six endpoints under ``/billing`` say
    less about an API than six under six prefixes. Bounded by the API's own
    budget, which is a hard cap and not a suggestion.
    """
    auth = auth or api.spec.auth.to_config()
    candidates: list[EndpointDefinition] = []
    for endpoint in api.runnable():
        p = plan(endpoint=endpoint, spec=api.spec, config=api.config, auth=auth)
        if p.executable or p.blocked in _PROBE_ANYWAY:
            candidates.append(endpoint)
    ordered = sorted(
        candidates,
        key=lambda e: (e.operation.method != "GET", e.operation.path),
    )
    seen: set[str] = set()
    spread: list[EndpointDefinition] = []
    rest: list[EndpointDefinition] = []
    for endpoint in ordered:
        segment = _first_segment(endpoint.operation.path)
        (rest if segment in seen else spread).append(endpoint)
        seen.add(segment)
    cap = max(0, min(size, api.spec.budget.max_requests))
    return (spread + rest)[:cap]


@dataclass(frozen=True)
class Evidence:
    """One endpoint's answer, as the verdict saw it."""

    endpoint_id: str
    method: str
    path: str
    status: int | None
    content_type: str | None
    json: bool
    records: bool | None
    body_sha256: str | None
    transport_error: str | None
    blocked: str | None

    @property
    def answered(self) -> bool:
        return self.status is not None

    @property
    def html(self) -> bool:
        return bool(self.content_type and "html" in self.content_type.lower())

    def to_json(self) -> dict[str, Any]:
        answered_with = (
            "HTML" if self.html
            else "JSON" if self.json
            else self.content_type or None
        )
        if self.transport_error:
            note = self.transport_error
        elif self.blocked:
            note = explain(self.blocked).sentence
        elif self.records is True:
            note = "records located"
        elif self.records is False and self.json:
            note = "JSON, but no record candidates"
        else:
            note = ""
        return {
            "endpoint_id": self.endpoint_id,
            "method": self.method,
            "path": self.path,
            "status": self.status,
            "answered_with": answered_with,
            "note": note,
        }


@dataclass(frozen=True)
class Verdict:
    """A conclusion with its confidence stated. Never a green tick."""

    kind: str
    tone: str
    sentence: str
    fix: str
    audience: Audience
    evidence_note: str = ""
    blocked_diagnosis: tuple[dict[str, Any], ...] = field(default_factory=tuple)

    @property
    def audience_label(self) -> str:
        return AUDIENCE_LABEL[self.audience]

    def to_json(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "tone": self.tone,
            "sentence": self.sentence,
            "fix": self.fix,
            "audience": str(self.audience),
            "audience_label": AUDIENCE_LABEL[self.audience],
            "evidence_note": self.evidence_note,
            "blocked_diagnosis": list(self.blocked_diagnosis),
        }


def evidence_from(
    observations: list[Any], interactions: list[dict[str, Any]], api: BenchApi
) -> list[Evidence]:
    """What each observation of the batch saw, joined to its recorded response."""
    by_id = {i.get("id"): i for i in interactions}
    out: list[Evidence] = []
    for o in observations:
        findings = o.findings if hasattr(o, "findings") else o.get("findings", {})
        endpoint_id = o.endpoint_id if hasattr(o, "endpoint_id") else o.get("endpoint_id")
        blocked = o.blocked_reason if hasattr(o, "blocked_reason") else o.get("blocked_reason")
        ids = o.interaction_ids if hasattr(o, "interaction_ids") else o.get("interaction_ids", [])
        try:
            endpoint = api.endpoint(endpoint_id)
            method, path = endpoint.operation.method, endpoint.operation.path
        except Exception:  # noqa: BLE001 -- a run can outlive an endpoint
            method, path = "?", endpoint_id
        response = (by_id.get(ids[-1]) or {}).get("response") if ids else None
        response = response or {}
        status = findings.get("status")
        body = response.get("json_body")
        records: bool | None = None
        if status is not None and 200 <= int(status) < 300 and body is not None:
            structure = inspect_body(
                body, status=status, content_type=findings.get("content_type"),
                byte_length=findings.get("byte_length") or 0,
            )
            # A list of records, not a lone object: `{"status": "ok"}` nominates
            # itself as a single_object candidate, and that is not data anybody
            # wants to move.
            records = any(
                c.kind in ("object_list", "columnar", "positional_tuple")
                for c in structure.candidates
            )
        out.append(Evidence(
            endpoint_id=endpoint_id,
            method=method,
            path=path,
            status=int(status) if status is not None else None,
            content_type=findings.get("content_type"),
            json=bool(findings.get("parsed_as_json")),
            records=records,
            body_sha256=response.get("body_sha256"),
            transport_error=findings.get("transport_error"),
            blocked=blocked,
        ))
    return out


def read_pattern(api: BenchApi, evidence: list[Evidence]) -> Verdict:
    """The rules, in the order that decides between them.

    Order matters and is the argument: "nothing answered" is checked before
    "everything 404s", because a host that does not resolve produces no
    statuses at all, and "everything is HTML" before "everything answers",
    because an HTML shell with HTTP 200 is the one case that looks like
    success from the status line alone (Findings 0005 §3.2).
    """
    sent = [e for e in evidence if not e.blocked]
    answered = [e for e in sent if e.answered]
    n = len(sent)

    if not sent:
        reasons = Counter(e.blocked for e in evidence if e.blocked)
        return Verdict(
            kind="nothing_sent", tone="bad",
            sentence=(
                "Nothing was sent: every endpoint in the sample is blocked before a "
                "request can be built."
            ),
            fix="The block reasons below say what is missing and whom to ask.",
            audience=Audience.OPERATOR,
            blocked_diagnosis=tuple(
                {**explain(reason).to_json(), "count": count, "endpoints": [
                    e.endpoint_id for e in evidence if e.blocked == reason]}
                for reason, count in reasons.most_common()
            ),
        )

    if not answered:
        errors = Counter(e.transport_error or "no response" for e in sent)
        detail = "; ".join(f"{err} ×{c}" for err, c in errors.most_common(3))
        return Verdict(
            kind="unreachable", tone="bad",
            sentence=(
                f"The host does not answer at all: {n} of {n} requests failed before "
                f"any response ({detail})."
            ),
            fix=(
                f"Either the base URL {api.spec.base_url!r} names a host that does not "
                f"exist, or this machine cannot reach it. Check the name with whoever "
                f"publishes the API; if it is right, this is a network question."
            ),
            audience=Audience.PROVIDER,
            evidence_note="no status to read; the failure is below the HTTP layer",
        )

    statuses = Counter(e.status for e in answered)
    all_404 = len(answered) == n and set(statuses) == {404}
    if all_404 and n >= 2:
        return Verdict(
            kind="base_url_wrong", tone="bad",
            sentence=(
                f"Every one of the {n} endpoints answered 404. One wrong path is a "
                f"parameter; {n} wrong paths is the base URL."
            ),
            fix=(
                f"The document says the API lives at {api.spec.base_url}, and the "
                f"server does not agree. Ask whoever publishes the API for its root; "
                f"Findings 0005 §3.3 is the same case on Elexon."
            ),
            audience=Audience.PROVIDER,
            evidence_note=f"{n} distinct paths, one status",
        )

    refused = [e for e in answered if e.status in (401, 403)]
    if len(refused) == len(answered) == n and n >= 2:
        same_body = len({e.body_sha256 for e in refused}) == 1
        status = refused[0].status if len({e.status for e in refused}) == 1 else "401/403"
        declared_none = api.spec.auth.mode is AuthMode.NONE
        return Verdict(
            kind="authenticates", tone="warn",
            sentence=(
                f"Every endpoint refused with {status}"
                + (" and the same body" if same_body else "")
                + ". It authenticates"
                + (", whatever the document says: it declared no credential was needed."
                   if declared_none else
                   ", and the credential this request carried was not accepted.")
            ),
            fix=(
                "A credential has to come from whoever holds the account with this "
                "provider. Once it is stored, run the test again; Findings 0006 §4.1 "
                "is the same case on Open Charge Map."
                if declared_none else
                "Check the credential reference and the mode on the API screen, and "
                "whether the key itself is still valid with the provider."
            ),
            audience=Audience.ACCOUNT if declared_none else Audience.OPERATOR,
            evidence_note=(
                "same body on every refusal" if same_body else "bodies differ"
            ),
        )

    ok = [e for e in answered if 200 <= (e.status or 0) < 300]
    if ok and all(e.html for e in ok) and len(ok) == len(answered):
        return Verdict(
            kind="not_the_api", tone="bad",
            sentence=(
                f"The server answers 200 with HTML on all {len(ok)} endpoints. That is a "
                f"web page, not the API: the base URL points at documentation or a "
                f"portal."
            ),
            fix=(
                "Find the API's root in the provider's documentation -- the document "
                "itself did not say -- and set it on the API screen. Findings 0005 "
                "§3.2 is the same case on Nager.Date."
            ),
            audience=Audience.PROVIDER,
            evidence_note="HTTP 200 is not success when the body is a page",
        )

    client_errors = [e for e in answered if e.status in (400, 404, 422)]
    if ok and client_errors:
        names = ", ".join(f"{e.method} {e.path} → {e.status}" for e in client_errors)
        return Verdict(
            kind="endpoint_specific", tone="warn",
            sentence=(
                f"{len(ok)} of {n} answered; {len(client_errors)} refused ({names}). The "
                f"base URL is right -- the refusals are those endpoints' own parameters."
            ),
            fix=(
                "Open each refused endpoint: the preview says which parameter, and the "
                "response body usually says what it wanted instead."
            ),
            audience=Audience.OPERATOR,
            evidence_note="mixed statuses across one host",
        )

    server_errors = [e for e in answered if (e.status or 0) >= 500]
    if server_errors and len(server_errors) == len(answered):
        return Verdict(
            kind="provider_failing", tone="bad",
            sentence=(
                f"Every endpoint answered 5xx ({', '.join(str(s) for s in sorted(statuses))}). "
                f"The address is right and the provider is failing behind it."
            ),
            fix="Nothing on this side fixes a 5xx. Try later, or ask the provider.",
            audience=Audience.PROVIDER,
        )

    if ok and len(ok) == len(answered):
        located = [e for e in ok if e.records]
        if not located:
            return Verdict(
                kind="records_not_located", tone="warn",
                sentence=(
                    f"All {len(ok)} endpoints answer with JSON, and no record candidates "
                    f"could be located in any of the bodies."
                ),
                fix=(
                    "Which part of a body is the records is your decision, and nothing in "
                    "the document decides it. Open an endpoint, look at the response, and "
                    "confirm a record path."
                ),
                audience=Audience.OPERATOR,
                evidence_note="a question for a person, not for the provider",
            )
        return Verdict(
            kind="answers", tone="ok",
            sentence=(
                f"All {len(ok)} endpoints answer, and records were located in "
                f"{len(located)} of them."
            ),
            fix=(
                "Nothing here says the data is right. That is the record path and the "
                "parameters, and both are yours."
            ),
            audience=Audience.OPERATOR,
            evidence_note=f"a sample of {n}; the other endpoints were not tried",
        )

    breakdown = ", ".join(
        f"{s} ×{c}" for s, c in sorted(statuses.items(), key=lambda kv: str(kv[0]))
    )
    return Verdict(
        kind="mixed", tone="unknown",
        sentence=f"No single pattern across the {n} requests ({breakdown}).",
        fix="Read the responses below one by one; the sample does not decide this.",
        audience=Audience.OPERATOR,
        evidence_note="the honest answer",
    )


__all__ = [
    "SAMPLE_SIZE",
    "Evidence",
    "Verdict",
    "choose_sample",
    "evidence_from",
    "read_pattern",
]
