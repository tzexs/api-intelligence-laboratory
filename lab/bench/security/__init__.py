"""Authentication requirements: what an endpoint needs in order to be called.

A requirement is knowledge about the API, discovered from a source and carrying
the basis it rests on. It is not a credential, not a configuration, and not a
statement that anything can be executed -- ``lab.runtime.auth`` still describes
the only four things the transport can attach, and a requirement it cannot
satisfy is recorded as ``unsupported`` rather than quietly becoming ``none``.

Importing this package registers every discovery source, the same way
``lab.bench.experiments`` registers every experiment.
"""

from lab.bench.security.discovery import (
    SOURCES,
    DiscoveryContext,
    SecurityDiscovery,
    discover,
    register,
)
from lab.bench.security.matching import (
    AuthCandidate,
    Match,
    MatchResult,
    best_match,
    satisfies,
)
from lab.bench.security.openapi import SOURCE_ID as OPENAPI_SOURCE_ID
from lab.bench.security.openapi import OpenApiInput
from lab.bench.security.support import EXECUTABLE, classify

__all__ = [
    "EXECUTABLE",
    "OPENAPI_SOURCE_ID",
    "SOURCES",
    "AuthCandidate",
    "DiscoveryContext",
    "Match",
    "MatchResult",
    "OpenApiInput",
    "SecurityDiscovery",
    "best_match",
    "classify",
    "discover",
    "register",
    "satisfies",
]
