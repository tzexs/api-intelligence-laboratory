"""Whether this build can attach a credential for a declared scheme.

One function, because the verdict is asserted in two places -- the per-endpoint
requirement here, and the API-level proposal the "Add API" wizard shows -- and
two copies of "can we execute this?" would drift the moment the transport gains
a mode.

The verdict is about *this build's transport*, never about the API. An endpoint
requiring OAuth2 is perfectly well specified; we simply cannot present the
credential. Saying so is the point: ``unsupported`` must never decay into
``none``, which would state that the endpoint is open.
"""

from __future__ import annotations

from lab.bench.model import (
    SUPPORT_AMBIGUOUS,
    SUPPORT_SUPPORTED,
    SUPPORT_UNSUPPORTED,
)

#: What ``lab.runtime.auth.AuthMode`` can actually put on a request, expressed
#: as the specification would describe it. Kept as data rather than as a chain
#: of ifs so that adding a transport mode is one line in both places.
EXECUTABLE: frozenset[tuple[str, str]] = frozenset(
    {
        ("apiKey", "header"),
        ("apiKey", "query"),
        ("http", "bearer"),
    }
)


def classify(
    *,
    type: str,
    location: str | None = None,
    http_scheme: str | None = None,
) -> tuple[str, str | None]:
    """``(support, detail)`` for one declared scheme.

    ``detail`` is filled whenever the answer is not ``supported``, because a
    verdict a person cannot act on is a verdict that will be argued with.
    """
    scheme = (http_scheme or "").lower() or None

    if type == "apiKey":
        if location in ("header", "query"):
            return SUPPORT_SUPPORTED, None
        if location == "cookie":
            return (
                SUPPORT_UNSUPPORTED,
                "an API key in a cookie, which the transport does not set",
            )
        return (
            SUPPORT_AMBIGUOUS,
            f"an API key with location {location or 'unstated'}; the document does not "
            f"say where the credential goes, so it cannot be attached",
        )

    if type == "http":
        if scheme == "bearer":
            return SUPPORT_SUPPORTED, None
        if scheme is None:
            return (
                SUPPORT_AMBIGUOUS,
                "HTTP authentication with no scheme declared",
            )
        return (
            SUPPORT_UNSUPPORTED,
            f"HTTP {scheme} authentication, which this build cannot attach",
        )

    if type in ("oauth2", "openIdConnect"):
        return (
            SUPPORT_UNSUPPORTED,
            f"{type} needs a token-acquisition flow this build does not have. The "
            f"requirement is recorded; the endpoint can still be called "
            f"unauthenticated, and whatever comes back is the observation",
        )

    if type == "mutualTLS":
        return (
            SUPPORT_UNSUPPORTED,
            "mutual TLS needs a client certificate the transport cannot present",
        )

    return (
        SUPPORT_AMBIGUOUS,
        f"a security scheme of type {type!r}, which this build does not recognise",
    )
