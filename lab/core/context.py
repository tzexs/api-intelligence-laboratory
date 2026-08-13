"""Validity context.

Discovery 01 section 30: an API fact is not timeless. "GET /customers supports
cursor pagination" may be true for v2/production and false for v1/sandbox.

Proposal 0001 section 0.2: because nothing derived is stored, temporal validity
needs no schema support. The resolver takes an as-of time and "what did we
believe on date X" becomes a query over the immutable claim set.
"""

from __future__ import annotations

from datetime import UTC, datetime
from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field


class Environment(StrEnum):
    """Where a claim is valid.

    SIMULATED exists so that evidence produced by ``mock_provider`` can never
    be mistaken for evidence about a real provider. Proposal 0001 section 4.3;
    enforced by ``lab.resolve.resolver`` and by test.
    """

    PRODUCTION = "production"
    SANDBOX = "sandbox"
    SIMULATED = "simulated"


class ValidityContext(BaseModel):
    """The context in which a claim is asserted, and in which it is resolved.

    A claim carries the context it was asserted *in*. The resolver is given the
    context it is asking *about*. A claim is eligible for a resolution when its
    own context is compatible with the query context -- see ``matches``.
    """

    model_config = ConfigDict(frozen=True)

    api_id: str
    api_version: str | None = None
    environment: Environment = Environment.PRODUCTION
    tenant: str | None = None

    def matches(self, query: ResolutionContext) -> bool:
        """Whether a claim asserted in this context answers ``query``.

        Deliberately strict on environment and lenient on version/tenant:

        - environment must match exactly. A sandbox observation is not
          evidence about production, and simulated evidence is not evidence
          about anything real.
        - a claim with ``api_version=None`` is version-agnostic and matches any
          query; a versioned claim only answers a query for that version.
        - the same rule applies to tenant, which addresses Discovery 01
          section 31: a customer statement may be true only for their tenant.
        """
        if self.api_id != query.api_id:
            return False
        if self.environment != query.environment:
            return False
        both_versioned = self.api_version is not None and query.api_version is not None
        if both_versioned and self.api_version != query.api_version:
            return False
        both_tenanted = self.tenant is not None and query.tenant is not None
        return not (both_tenanted and self.tenant != query.tenant)


class ResolutionContext(BaseModel):
    """The question being asked of the claim set.

    ``as_of`` is what makes knowledge evolution queryable: resolving with an
    earlier ``as_of`` reconstructs what the laboratory believed at that time,
    because claims are never mutated or deleted.
    """

    model_config = ConfigDict(frozen=True)

    api_id: str
    api_version: str | None = None
    environment: Environment = Environment.PRODUCTION
    tenant: str | None = None
    as_of: datetime = Field(default_factory=lambda: datetime.now(UTC))
