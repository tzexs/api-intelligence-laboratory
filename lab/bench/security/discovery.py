"""Where authentication requirements come from.

A requirement is a fact about an endpoint, and several kinds of source can
establish one: a machine-readable specification, prose documentation, an
operator who knows, a 401 the provider actually returned. The model must not
prefer any of them, so this protocol is the seam -- and it is deliberately
written without the word OpenAPI in it.

The context is a dispatch envelope rather than a universal description of
"everything a source could need". A source finds its own input under its own
key and returns nothing when it is not there, which is how "this source has
nothing to say about this endpoint" is expressed without every source having to
understand every other source's inputs.

Mirrors ``lab.bench.experiments``: a protocol, a registry, one module per
implementation. OpenAPI is the first, not the shape.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any, Protocol, runtime_checkable

from lab.bench.model import SecurityRequirement


@dataclass(frozen=True)
class DiscoveryContext:
    """One endpoint, plus whatever each source needs to speak about it."""

    api_id: str
    method: str
    path: str
    #: Source-specific inputs, keyed by source id prefix. The OpenAPI source
    #: looks for ``openapi``; a documentation source would look for its own key
    #: and find nothing here today.
    inputs: Mapping[str, Any] = field(default_factory=dict)


@runtime_checkable
class SecurityDiscovery(Protocol):
    """A source of authentication requirements."""

    #: Stable identifier, e.g. ``openapi/v1``. Recorded in the requirement's
    #: note so a reader can tell which source said what.
    id: str

    def discover(self, ctx: DiscoveryContext) -> tuple[SecurityRequirement, ...]:
        """Requirements this source can establish, or ``()`` if it cannot."""
        ...


#: Registered sources, in registration order.
SOURCES: dict[str, SecurityDiscovery] = {}


def register(source: SecurityDiscovery) -> SecurityDiscovery:
    if source.id in SOURCES:
        raise ValueError(f"security discovery source {source.id!r} is already registered")
    SOURCES[source.id] = source
    return source


def discover(ctx: DiscoveryContext) -> tuple[SecurityRequirement, ...]:
    """Ask every registered source. Results accumulate; none replaces another.

    A specification saying OAuth2 and an observation saying Bearer are two
    findings about one endpoint, and the useful thing about that pair is the
    disagreement. Collapsing them here -- by precedence, by recency, by anything
    -- would throw away the only signal worth having.
    """
    out: list[SecurityRequirement] = []
    for source in SOURCES.values():
        out.extend(source.discover(ctx))
    return tuple(out)
