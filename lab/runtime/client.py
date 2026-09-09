"""The only way Forge API talks to an API.

Everything the safety policy requires is attached here rather than at call
sites, so no experiment can bypass it by accident: budget check, host and
method allowlist, rate limiting, credential application, recording, redaction.

The client never raises on an HTTP error status. A 401, a 429 and a 500 are
observations Forge API exists to collect, so they come back as recorded
interactions like any other. It *does* raise on policy violations and budget
exhaustion, because those mean the run itself was wrong.
"""

from __future__ import annotations

import time
from datetime import UTC, datetime
from urllib.parse import urlsplit

import httpx

from lab.core.context import Environment
from lab.core.redaction import Redactor
from lab.runtime.auth import AuthConfig, CredentialState
from lab.runtime.budget import BudgetExhausted, RequestBudget
from lab.runtime.ratelimit import RateLimiter
from lab.runtime.recorder import Interaction, Recorder

USER_AGENT = "api-intelligence-laboratory/0.1 (research; contact: repository owner)"

DEFAULT_TIMEOUT = httpx.Timeout(connect=10.0, read=30.0, write=10.0, pool=10.0)


class LabClient:
    """A budgeted, recorded, rate-limited HTTP client for one API."""

    def __init__(
        self,
        *,
        api_id: str,
        environment: Environment,
        budget: RequestBudget,
        recorder: Recorder,
        redactor: Redactor,
        auth: AuthConfig | None = None,
        limiter: RateLimiter | None = None,
        transport: httpx.BaseTransport | None = None,
        timeout: httpx.Timeout = DEFAULT_TIMEOUT,
    ) -> None:
        self.api_id = api_id
        self.environment = environment
        self.budget = budget
        self.recorder = recorder
        self.redactor = redactor
        self.auth = auth or AuthConfig()
        self.limiter = limiter or RateLimiter(
            min_interval_seconds=budget.min_interval_seconds,
            max_retry_after_seconds=budget.max_retry_after_seconds,
        )
        self.auth.register_with(self.redactor)
        self._client = httpx.Client(
            timeout=timeout,
            follow_redirects=False,
            transport=transport,
            headers={"User-Agent": USER_AGENT},
        )

    # -- lifecycle ---------------------------------------------------------

    def close(self) -> None:
        self._client.close()

    def __enter__(self) -> LabClient:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    # -- requests ----------------------------------------------------------

    def get(
        self,
        url: str,
        *,
        params: dict[str, object] | None = None,
        headers: dict[str, str] | None = None,
        credential: CredentialState = CredentialState.VALID,
        experiment_id: str | None = None,
        accept: str = "application/json",
    ) -> Interaction:
        return self.request(
            "GET",
            url,
            params=params,
            headers={"Accept": accept, **(headers or {})},
            credential=credential,
            experiment_id=experiment_id,
        )

    def request(
        self,
        method: str,
        url: str,
        *,
        params: dict[str, object] | None = None,
        headers: dict[str, str] | None = None,
        json_body: object | None = None,
        credential: CredentialState = CredentialState.VALID,
        experiment_id: str | None = None,
        reads_despite_method: str | None = None,
    ) -> Interaction:
        """Send one request, with every safety control applied.

        Raises ``PolicyViolation`` or ``BudgetExhausted`` before sending.
        Returns a recorded interaction for every other outcome, including
        transport failures.
        """
        auth_headers, auth_params = self.auth.apply(credential)
        merged_headers = {
            "User-Agent": USER_AGENT,
            **(headers or {}),
            **auth_headers,
        }
        merged_params = {**(params or {}), **auth_params}

        # Whether a credential was attached is decided here, where it is known,
        # rather than guessed downstream from the headers. A key sent as a query
        # parameter is invisible to any header inspection, and recording it as
        # "no credential" put a 403 caused by a rejected key beside the label an
        # operator reads as "the key was never sent".
        auth_present = bool(auth_headers or auth_params)
        auth_scheme = self.auth.attachment_scheme() if auth_present else None

        if not auth_present and any(k.lower() == "authorization" for k in merged_headers):
            # A credential the caller attached by hand rather than one
            # Forge API applied. Still a credential: the field answers "did
            # this request carry one", not "did we supply it". Reported by
            # header *name*, because parsing the value is exactly how a bare
            # key used to become the recorded "scheme".
            #
            # Only `Authorization` is recognised here. A hand-written
            # `X-API-Key` is not detectable without a vocabulary of credential
            # header names, and Forge API refuses those as text before they
            # can reach this layer at all.
            auth_present = True
            auth_scheme = "header:Authorization"

        # Fails closed: unlisted host, disallowed method, or exhausted budget.
        self.budget.check(method, url, reads_despite_method=reads_despite_method)

        host = urlsplit(url).hostname or ""
        attempt = 0
        while True:
            self.limiter.before_request(host)
            self.budget.charge()

            started_at = datetime.now(UTC)
            started = time.perf_counter()
            status: int | None = None
            response_headers: dict[str, str] | None = None
            body: bytes | None = None
            transport_error: str | None = None

            try:
                response = self._client.request(
                    method.upper(),
                    url,
                    params=merged_params or None,
                    headers=merged_headers,
                    json=json_body,
                )
                status = response.status_code
                response_headers = dict(response.headers)
                body = response.content
            except httpx.HTTPError as exc:
                # Timeouts and connection failures are evidence too: mission
                # section 6 lists "timeout" among the failure behaviours to
                # investigate.
                transport_error = f"{type(exc).__name__}: {exc}"

            elapsed_ms = (time.perf_counter() - started) * 1000

            interaction = self.recorder.record(
                method=method,
                url=str(httpx.URL(url).copy_merge_params(merged_params or {})),
                request_headers=merged_headers,
                status=status,
                response_headers=response_headers,
                body=body,
                elapsed_ms=elapsed_ms,
                started_at=started_at,
                transport_error=transport_error,
                experiment_id=experiment_id,
                auth_present=auth_present,
                auth_scheme=auth_scheme,
            )

            if status is not None and response_headers is not None:
                self.limiter.note_response(host, status, response_headers)
                delay = self.limiter.retry_delay(status, response_headers)
                if delay is not None and attempt < self.budget.max_retries:
                    attempt += 1
                    self.recorder.log(
                        "rate_limit_backoff",
                        host=host,
                        status=status,
                        delay_seconds=delay,
                        attempt=attempt,
                    )
                    try:
                        self.budget.check(method, url, reads_despite_method=reads_despite_method)
                    except BudgetExhausted:
                        return interaction
                    self.limiter.wait(delay, host, f"server asked to retry after {delay}s")
                    continue

            return interaction
