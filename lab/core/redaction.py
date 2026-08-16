"""Secret redaction.

Mission section 10: isolate credentials, redact secrets, avoid storing
unnecessary PII. Proposal 0001 section 5: this runs at the transport layer, so
nothing that reaches an artifact can bypass it.

Two mechanisms, both default-deny:

- **Header capture is an allowlist.** Headers not on the list are dropped
  entirely rather than masked, so a provider inventing a new header that
  happens to carry a token cannot leak it by default. The cost is that adding a
  header to the capture set is a deliberate act -- which is the point.
- **Registered secret values are scrubbed from every string** that goes into a
  record, wherever they appear: URL, header value, body. A credential that ends
  up somewhere unexpected is still caught.
"""

from __future__ import annotations

import re
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

REDACTED = "[REDACTED]"

#: Response headers worth keeping. Chosen because each is *evidence* about a
#: knowledge domain the laboratory studies: pagination, rate limits, caching,
#: content negotiation, deprecation.
RESPONSE_HEADER_ALLOWLIST: frozenset[str] = frozenset(
    {
        "content-type",
        "content-length",
        "link",
        "etag",
        "last-modified",
        "cache-control",
        "date",
        "retry-after",
        "deprecation",
        "sunset",
        "location",
        "vary",
        # The server's authentication *challenge*, not a credential: a scheme,
        # a realm and sometimes the scopes that were missing. It travels the
        # other way to a secret -- outward from the provider -- and it is the
        # only runtime evidence there is about what an endpoint actually wants,
        # which a specification is frequently wrong about. Registered secrets
        # are still scrubbed from it like every other captured string, so a
        # provider echoing a key back inside a challenge is redacted.
        "www-authenticate",
        "proxy-authenticate",
        # Rate limit families, across the several conventions in the wild.
        "x-ratelimit-limit",
        "x-ratelimit-remaining",
        "x-ratelimit-reset",
        "x-ratelimit-used",
        "x-ratelimit-resource",
        "x-rate-limit-limit",
        "x-rate-limit-remaining",
        "x-rate-limit-reset",
        "ratelimit",
        "ratelimit-limit",
        "ratelimit-remaining",
        "ratelimit-reset",
        "ratelimit-policy",
        "x-request-id",
        "x-github-request-id",
        "x-github-media-type",
        "x-github-api-version-selected",
    }
)

#: Request headers worth keeping. Authorization is deliberately absent; its
#: *presence* is recorded separately as a boolean by the recorder, which is the
#: only fact about it the laboratory needs.
REQUEST_HEADER_ALLOWLIST: frozenset[str] = frozenset(
    {
        "accept",
        "accept-encoding",
        "content-type",
        "user-agent",
        "x-github-api-version",
        "if-none-match",
        "if-modified-since",
    }
)

#: Query parameters that carry credentials in some APIs.
CREDENTIAL_QUERY_PARAMS: frozenset[str] = frozenset(
    {"api_key", "apikey", "key", "token", "access_token", "auth", "signature", "sig",
     "client_secret", "password"}
)

#: Header names that carry credentials, and which therefore may never be
#: *accepted as text* from a person -- typed into the workbench, or written by
#: hand into a saved request.
#:
#: This is not hardening against a hostile user; they own the machine. It exists
#: because the two mechanisms above only protect values the redactor was told
#: about, and a credential supplied as a string was never registered with it. It
#: would therefore be written into the evidence tree verbatim, and a saved
#: request carrying one would put a secret into the repository through a door
#: nobody watches. Credentials reach a request one way: a reference in
#: ``api.yaml`` or ``targets.yaml``, resolved at the transport.
#:
#: It lives here, beside the allowlists, because it is the same policy and
#: because more than one subsystem now applies it -- ``lab.workbench`` to what a
#: browser posts, ``lab.projects`` to what a file on disk declares.
CREDENTIAL_HEADER_NAMES: frozenset[str] = frozenset(
    {
        "authorization",
        "proxy-authorization",
        "cookie",
        "set-cookie",
        "x-api-key",
        "api-key",
        "apikey",
        "x-auth-token",
        "x-access-token",
        "x-secret",
        "x-secret-key",
        "private-token",
        "x-amz-security-token",
        "authentication",
    }
)


def credential_header_reason(name: str) -> str | None:
    """Why this header cannot be supplied as text, or ``None`` if it can."""
    if name.strip().lower() in CREDENTIAL_HEADER_NAMES:
        return (
            f"{name!r} carries credentials. A secret is never accepted as text: "
            f"it would be recorded into evidence unredacted, because the redactor only "
            f"knows about values it was given from the environment. Name the credential "
            f"by reference instead — a secret_ref in corpus/<api>/api.yaml, resolved from "
            f"the environment variable it addresses."
        )
    return None

#: Shapes that look like credentials regardless of where they appear.
_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"\bgh[pousr]_[A-Za-z0-9]{16,}\b"),          # GitHub tokens
    re.compile(r"\bgithub_pat_[A-Za-z0-9_]{20,}\b"),
    re.compile(r"\b(?:sk|rk|pk)_(?:live|test)_[A-Za-z0-9]{10,}\b"),  # Stripe
    re.compile(r"\bBearer\s+[A-Za-z0-9._~+/-]{16,}=*", re.IGNORECASE),
    re.compile(r"\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\b"),  # JWT
)


class Redactor:
    """Scrubs registered secrets and credential-shaped strings."""

    def __init__(self, secrets: list[str] | None = None) -> None:
        # Short values are refused: registering "a" would redact the corpus.
        self._secrets = sorted(
            {s for s in (secrets or []) if s and len(s) >= 8},
            key=len,
            reverse=True,
        )

    def register(self, secret: str | None) -> None:
        if secret and len(secret) >= 8 and secret not in self._secrets:
            self._secrets.append(secret)
            self._secrets.sort(key=len, reverse=True)

    def text(self, value: str) -> str:
        for secret in self._secrets:
            if secret in value:
                value = value.replace(secret, REDACTED)
        for pattern in _PATTERNS:
            value = pattern.sub(REDACTED, value)
        return value

    def url(self, raw: str) -> str:
        parts = urlsplit(self.text(raw))
        if parts.query:
            pairs = [
                (k, REDACTED if k.lower() in CREDENTIAL_QUERY_PARAMS else v)
                for k, v in parse_qsl(parts.query, keep_blank_values=True)
            ]
            parts = parts._replace(query=urlencode(pairs))
        if parts.username or parts.password:
            host = parts.hostname or ""
            if parts.port:
                host = f"{host}:{parts.port}"
            parts = parts._replace(netloc=f"{REDACTED}@{host}")
        return urlunsplit(parts)

    def headers(self, headers: dict[str, str], allowlist: frozenset[str]) -> dict[str, str]:
        """Keep only allowlisted headers, with their values scrubbed."""
        return {
            k.lower(): self.text(v)
            for k, v in headers.items()
            if k.lower() in allowlist
        }

    def json(self, value: object) -> object:
        """Recursively scrub strings inside a decoded JSON document."""
        if isinstance(value, str):
            return self.text(value)
        if isinstance(value, dict):
            return {k: self.json(v) for k, v in value.items()}
        if isinstance(value, list):
            return [self.json(v) for v in value]
        return value
