"""Can a given authentication configuration satisfy a requirement?

A pure function over two structures. It reads no environment, resolves no
secret, sends nothing, and is not wired to the planner -- deciding whether a
request may be built is a separate change, and this exists first so the model
can be shown to be honest before anything depends on it.

The candidate is a *structural description* of an authentication configuration,
not ``AuthConfig``. That indirection is the point: today the only candidate the
laboratory can build is the API's own ``AuthSpec``, and in the next phase an
Authentication Profile will produce the same structure. Matching does not learn
about profiles when they arrive.

Four verdicts, because collapsing any pair loses an action:

``compatible``    this configuration satisfies the alternative
``incompatible``  it does not, and we can say why
``unsupported``   nothing could, in this build -- the scheme is not attachable
``unknown``       not enough information to say. Never rendered as "no"
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from lab.acquire.registry import AuthSpec
from lab.bench.model import (
    SUPPORT_AMBIGUOUS,
    SUPPORT_UNSUPPORTED,
    SecurityAlternative,
    SecurityRequirement,
)
from lab.runtime.auth import AuthMode


class Match(StrEnum):
    COMPATIBLE = "compatible"
    INCOMPATIBLE = "incompatible"
    UNSUPPORTED = "unsupported"
    UNKNOWN = "unknown"


@dataclass(frozen=True)
class MatchResult:
    verdict: Match
    detail: str

    def __bool__(self) -> bool:  # pragma: no cover - guarded against on purpose
        raise TypeError(
            "a match verdict has four values and must not be used as a boolean; "
            "compare against Match explicitly"
        )

    def to_json(self) -> dict[str, str]:
        return {"verdict": str(self.verdict), "detail": self.detail}


@dataclass(frozen=True)
class AuthCandidate:
    """A configuration that might satisfy a requirement.

    Structural and inert: names, locations and scopes, never a credential and
    never a reference to one. Whether the secret behind a configuration is
    actually available is a different question, answered elsewhere and kept
    apart deliberately -- an endpoint whose requirement is satisfiable by a
    configuration whose key is missing is in a different state from one nothing
    could satisfy.
    """

    type: str
    location: str | None = None
    parameter: str | None = None
    http_scheme: str | None = None
    #: ``None`` means the scopes this configuration carries are unknown, which
    #: is not the same as carrying none. A requirement naming scopes cannot be
    #: declared satisfied by a configuration whose scopes nobody stated.
    scopes: frozenset[str] | None = None

    @staticmethod
    def from_auth_spec(spec: AuthSpec) -> AuthCandidate | None:
        """The API's configured authentication, as a candidate.

        ``None`` when the API declares none -- there is nothing to offer, which
        is different from offering something that does not fit.
        """
        match spec.mode:
            case AuthMode.NONE:
                return None
            case AuthMode.BEARER:
                # `scheme` rather than a literal "bearer": OCPI sends
                # `Authorization: Token …`, and calling that bearer would make a
                # mismatch look like a match.
                return AuthCandidate(type="http", http_scheme=spec.scheme.lower())
            case AuthMode.API_KEY_HEADER:
                return AuthCandidate(
                    type="apiKey", location="header", parameter=spec.header_name
                )
            case AuthMode.API_KEY_QUERY:
                return AuthCandidate(
                    type="apiKey", location="query", parameter=spec.query_param
                )
        return None  # pragma: no cover - exhaustive above


def _same(a: str | None, b: str | None) -> bool:
    """Case-insensitive comparison. HTTP header names are case-insensitive."""
    return (a or "").strip().lower() == (b or "").strip().lower()


def satisfies(alternative: SecurityAlternative, candidate: AuthCandidate | None) -> MatchResult:
    """Whether ``candidate`` satisfies every scheme in ``alternative``."""
    schemes = alternative.schemes
    if not schemes:
        return MatchResult(Match.COMPATIBLE, "the alternative requires no scheme")

    unsupported = [s for s in schemes if s.support == SUPPORT_UNSUPPORTED]
    if unsupported:
        return MatchResult(
            Match.UNSUPPORTED,
            "; ".join(s.detail or f"{s.type} is not attachable by this build" for s in unsupported),
        )

    if candidate is None:
        return MatchResult(
            Match.INCOMPATIBLE, "no authentication is configured, and this alternative needs one"
        )

    if len(schemes) > 1:
        # One configuration presents one credential. An alternative that ANDs
        # two schemes needs two, which is a real API shape in this corpus and
        # which the next phase answers with two profiles, not with a guess here.
        return MatchResult(
            Match.INCOMPATIBLE,
            f"this alternative requires {len(schemes)} schemes together "
            f"({', '.join(s.id for s in schemes)}) and one configuration presents one",
        )

    scheme = schemes[0]
    if scheme.support == SUPPORT_AMBIGUOUS:
        return MatchResult(
            Match.UNKNOWN, scheme.detail or f"the scheme {scheme.id!r} could not be understood"
        )

    if scheme.type != candidate.type:
        return MatchResult(
            Match.INCOMPATIBLE,
            f"the endpoint requires {scheme.type}, the configuration provides {candidate.type}",
        )

    if scheme.type == "apiKey":
        if not _same(scheme.location, candidate.location):
            return MatchResult(
                Match.INCOMPATIBLE,
                f"the key belongs in the {scheme.location}, the configuration sends it in "
                f"the {candidate.location}",
            )
        if not _same(scheme.parameter, candidate.parameter):
            return MatchResult(
                Match.INCOMPATIBLE,
                f"the endpoint expects {scheme.parameter!r}, the configuration sends "
                f"{candidate.parameter!r}",
            )

    if scheme.type == "http" and not _same(scheme.http_scheme, candidate.http_scheme):
        return MatchResult(
            Match.INCOMPATIBLE,
            f"the endpoint expects HTTP {scheme.http_scheme}, the configuration sends "
            f"{candidate.http_scheme}",
        )

    if scheme.scopes:
        if candidate.scopes is None:
            return MatchResult(
                Match.UNKNOWN,
                f"the endpoint requires scope(s) {', '.join(scheme.scopes)} and the scopes "
                f"this configuration carries are not declared",
            )
        missing = [s for s in scheme.scopes if s not in candidate.scopes]
        if missing:
            return MatchResult(
                Match.INCOMPATIBLE,
                f"the configuration is missing scope(s) {', '.join(missing)}",
            )

    return MatchResult(Match.COMPATIBLE, f"satisfied by {scheme.type} {scheme.id!r}")


def best_match(
    requirement: SecurityRequirement, candidate: AuthCandidate | None
) -> MatchResult:
    """The requirement's verdict: the best any single alternative achieves.

    ``compatible`` beats ``unknown`` beats ``unsupported`` beats
    ``incompatible``. An endpoint offering OAuth2 OR an API key is satisfied by
    the key, and reporting it as unsupported because one alternative is would be
    wrong -- that OR is exactly how a provider offers a way in.
    """
    if requirement.requires_nothing:
        return MatchResult(Match.COMPATIBLE, "the source declares no authentication is required")

    order = {Match.COMPATIBLE: 0, Match.UNKNOWN: 1, Match.UNSUPPORTED: 2, Match.INCOMPATIBLE: 3}
    results = [satisfies(alt, candidate) for alt in requirement.alternatives]
    return min(results, key=lambda r: order[r.verdict])
