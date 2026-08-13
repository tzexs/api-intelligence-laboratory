"""Rate limiting that is itself evidence.

Proposal 0001 section 1: an off-the-shelf limiter would work, but it would not
emit provenance. Discovery 01 section 13 argues rate limiting is a *knowledge
domain*, not merely a runtime configuration -- so the limiter records why it
waited and what the server said, and those records become evidence for
``ratelimit.signal`` claims.

Discovery 01 section 34 is respected in the other direction too: this module
never converts an observation into a rate-limit model. Seeing one 429 with
``Retry-After: 30`` produces the claim "this API signals limits via
Retry-After", never "the limit is 2 requests/second".
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from datetime import UTC, datetime

#: Header families that carry rate-limit state, across the conventions in the
#: wild. Which of these an API actually uses is a finding, not a given.
RATE_LIMIT_HEADERS: tuple[str, ...] = (
    "retry-after",
    "x-ratelimit-limit",
    "x-ratelimit-remaining",
    "x-ratelimit-reset",
    "x-ratelimit-used",
    "x-rate-limit-limit",
    "x-rate-limit-remaining",
    "x-rate-limit-reset",
    "ratelimit",
    "ratelimit-limit",
    "ratelimit-remaining",
    "ratelimit-reset",
    "ratelimit-policy",
)


@dataclass(frozen=True)
class WaitRecord:
    """One occasion on which the limiter delayed a request, and why."""

    at: datetime
    seconds: float
    reason: str
    host: str


@dataclass
class RateLimiter:
    """Per-host minimum spacing, plus server-directed backoff.

    Deliberately simple. A sophisticated limiter would model burst and
    sustained limits, but modelling them requires knowing them, and finding out
    what they are is the research question -- so the limiter stays conservative
    and observes instead of predicting.
    """

    min_interval_seconds: float = 1.0
    max_retry_after_seconds: float = 30.0

    _last_request: dict[str, float] = field(default_factory=dict, init=False)
    waits: list[WaitRecord] = field(default_factory=list, init=False)
    #: Every rate-limit header seen, in order. Read by the extractor that emits
    #: ``ratelimit.signal`` claims.
    observed_signals: list[dict[str, str]] = field(default_factory=list, init=False)

    def before_request(self, host: str, sleep=time.sleep) -> None:
        last = self._last_request.get(host)
        now = time.monotonic()
        if last is not None:
            elapsed = now - last
            if elapsed < self.min_interval_seconds:
                delay = self.min_interval_seconds - elapsed
                self.waits.append(
                    WaitRecord(
                        at=datetime.now(UTC),
                        seconds=delay,
                        reason="client-side minimum interval",
                        host=host,
                    )
                )
                sleep(delay)
        self._last_request[host] = time.monotonic()

    def note_response(self, host: str, status: int, headers: dict[str, str]) -> None:
        """Record any rate-limit signalling the response carried."""
        signal = {
            k: v for k, v in headers.items() if k.lower() in RATE_LIMIT_HEADERS
        }
        if signal or status == 429:
            signal["_status"] = str(status)
            signal["_host"] = host
            signal["_observed_at"] = datetime.now(UTC).isoformat()
            self.observed_signals.append(signal)

    def retry_delay(self, status: int, headers: dict[str, str]) -> float | None:
        """How long the server asked us to wait, or ``None`` if we should not retry.

        Returns ``None`` rather than a capped delay when the request exceeds
        ``max_retry_after_seconds``: waiting out a long cooldown inside an
        experiment would distort every timing observation that follows it. The
        run should end and be resumed later instead.
        """
        if status not in (429, 503):
            return None
        raw = headers.get("retry-after") or headers.get("Retry-After")
        if raw is None:
            # Some APIs signal exhaustion with a reset epoch and no Retry-After.
            reset = headers.get("x-ratelimit-reset") or headers.get("ratelimit-reset")
            if reset is None:
                return None
            try:
                target = float(reset)
            except ValueError:
                return None
            # Heuristic, and marked as one: a large value is an epoch, a small
            # one is a delta. This inference is never stored as a claim.
            delta = target - time.time() if target > 1_000_000_000 else target
            return delta if 0 < delta <= self.max_retry_after_seconds else None
        try:
            delay = float(raw)
        except ValueError:
            try:
                from email.utils import parsedate_to_datetime

                delay = (parsedate_to_datetime(raw) - datetime.now(UTC)).total_seconds()
            except Exception:
                return None
        return delay if 0 < delay <= self.max_retry_after_seconds else None

    def wait(self, seconds: float, host: str, reason: str, sleep=time.sleep) -> None:
        self.waits.append(
            WaitRecord(at=datetime.now(UTC), seconds=seconds, reason=reason, host=host)
        )
        sleep(seconds)
