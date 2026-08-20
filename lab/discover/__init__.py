"""Adding an API the laboratory does not hold yet.

Fetch a specification, read what it says, propose a configuration, and -- once a
person has confirmed it -- write the corpus entry and import the endpoints.

The boundary this package holds: **acquiring a description of an API is not
permission to call one.** The host a specification was downloaded from is never
proposed as an allowed host, and the allowlist comes from the servers the
document declares, confirmed explicitly.
"""

from lab.discover.analysis import (
    DEFAULT_MAX_REQUESTS,
    DEFAULT_MIN_INTERVAL_SECONDS,
    MAX_SPEC_BYTES,
    ApiProposal,
    DiscoveryError,
    Proposed,
    SecurityScheme,
    SpecAnalysis,
    analyse,
    api_slug,
    enumerate_operations,
    fetch_spec,
    free_api_id,
    parse_spec,
    propose,
    security_schemes,
    sniff_media_type,
)
from lab.discover.create import (
    ApiConfig,
    CreateResult,
    create_api,
    create_api_manually,
)

__all__ = [
    "DEFAULT_MAX_REQUESTS",
    "DEFAULT_MIN_INTERVAL_SECONDS",
    "MAX_SPEC_BYTES",
    "ApiConfig",
    "ApiProposal",
    "CreateResult",
    "DiscoveryError",
    "Proposed",
    "SecurityScheme",
    "SpecAnalysis",
    "analyse",
    "enumerate_operations",
    "api_slug",
    "create_api",
    "create_api_manually",
    "fetch_spec",
    "free_api_id",
    "parse_spec",
    "propose",
    "security_schemes",
    "sniff_media_type",
]
