"""Request budget and safety policy.

Mission section 10 and Proposal 0001 section 5: the safety policy is enforced
here, in code, rather than left to reviewer diligence. Every rule below fails
*closed* -- an unconfigured host, an unlisted method, or an exhausted budget
raises rather than proceeding on a default.

The budget aborts the run when exceeded rather than throttling silently. A run
that quietly took twice as many requests as intended is a run whose rate-limit
observations mean nothing.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from urllib.parse import urlsplit

#: Methods that cannot change state. Anything else requires explicit per-API
#: opt-in, which the corpus loader only permits for sandbox and simulated
#: environments.
READ_ONLY_METHODS: frozenset[str] = frozenset({"GET", "HEAD", "OPTIONS"})


class PolicyViolation(RuntimeError):
    """A request was refused before it was sent."""


class BudgetExhausted(RuntimeError):
    """The run's hard request cap was reached. The run aborts."""


@dataclass
class RequestBudget:
    """Hard limits for one experiment run against one API.

    ``max_requests`` is deliberately small by default. Against an
    unauthenticated GitHub (60 requests/hour) a runaway probe loop would burn
    the hour's allowance in seconds and poison every subsequent observation.
    """

    max_requests: int = 50
    allowed_hosts: frozenset[str] = frozenset()
    allowed_methods: frozenset[str] = READ_ONLY_METHODS
    #: Minimum seconds between requests to the same host.
    min_interval_seconds: float = 1.0
    #: Give up rather than retry forever when the API asks us to wait.
    max_retry_after_seconds: float = 30.0
    max_retries: int = 2

    spent: int = field(default=0, init=False)

    @property
    def remaining(self) -> int:
        return max(0, self.max_requests - self.spent)

    def check(
        self, method: str, url: str, *, reads_despite_method: str | None = None
    ) -> None:
        """Raise unless this exact request is permitted. Called before sending.

        ``reads_despite_method`` is one endpoint's written claim that its POST
        is a search (``EndpointRuntime.reads_despite_method``), carried here on
        the plan. It is honoured for POST and for nothing else, so this gate
        still refuses every method that can destroy something no matter what a
        caller passes -- the claim buys a read that looks like a write, never a
        write.
        """
        method = method.upper()
        if method not in self.allowed_methods and not (
            method == "POST" and reads_despite_method
        ):
            raise PolicyViolation(
                f"{method} is not permitted for this API. Allowed: "
                f"{sorted(self.allowed_methods)}. Non-read-only methods require explicit "
                f"opt-in in api.yaml and are only accepted for sandbox or simulated "
                f"environments."
            )
        host = urlsplit(url).hostname or ""
        if host not in self.allowed_hosts:
            raise PolicyViolation(
                f"host {host!r} is not in this API's allowlist {sorted(self.allowed_hosts)}. "
                f"Requests to unlisted hosts fail closed."
            )
        if self.spent >= self.max_requests:
            raise BudgetExhausted(
                f"request budget of {self.max_requests} exhausted; aborting the run rather "
                f"than continuing with degraded rate-limit behaviour"
            )

    def charge(self) -> None:
        self.spent += 1

    def snapshot(self) -> dict[str, object]:
        """Recorded in the run manifest, so a run's limits are reproducible."""
        return {
            "max_requests": self.max_requests,
            "spent": self.spent,
            "allowed_hosts": sorted(self.allowed_hosts),
            "allowed_methods": sorted(self.allowed_methods),
            "min_interval_seconds": self.min_interval_seconds,
            "max_retry_after_seconds": self.max_retry_after_seconds,
            "max_retries": self.max_retries,
        }
