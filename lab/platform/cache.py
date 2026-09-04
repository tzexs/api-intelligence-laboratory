"""Redis, where it is configured, and an honest local stand-in where it is not.

Two jobs, and the second is the one that fixes a real defect.

**Cache.** Query results, dataset previews, API shape — things that are
expensive to compute and safe to be slightly stale.

**The revocation denylist.** Signing out revokes a JWT's ``jti``. That list was
a Python set on ``app.state``, in one process, with two consequences nobody
would want: a restart un-revoked every token somebody had signed out, and with
two processes behind a load balancer, signing out of one left the other still
accepting the token. The workbench writes a sign-out here (:meth:`Cache.revoke`)
and verifies every token against here (:meth:`Cache.is_revoked`); Redis makes
the list outlive the process and be shared by all of them, which is the whole
reason it is worth a dependency.

**Nothing here is the record.** A cold cache is slower, never wrong. The one
asymmetry is revocation: losing that list fails *open*, so
:class:`InMemoryCache` is a development fallback and a deployment that signs
people out should have Redis. :func:`describe` says which one is running so that
is visible rather than assumed.
"""

from __future__ import annotations

import os
import time

#: Revoked tokens are kept at least as long as a token can live, so the entry
#: outlives the thing it is refusing. Anything shorter re-admits a signed-out
#: token the moment the key expires.
REVOCATION_TTL_SECONDS = 60 * 60 * 24 * 8


class Cache:
    """The interface. Small on purpose — this is a seam, not a framework."""

    def get(self, key: str) -> bytes | None: ...
    def set(self, key: str, value: bytes, ttl_seconds: int | None = None) -> None: ...
    def delete(self, key: str) -> None: ...
    def revoke(self, jti: str, ttl_seconds: int = REVOCATION_TTL_SECONDS) -> None: ...
    def is_revoked(self, jti: str) -> bool: ...
    def describe(self) -> str: ...


class InMemoryCache(Cache):
    """A dict with expiry. What runs when no Redis is configured.

    Correct for one process and honest about being nothing more: this is the
    behaviour that existed before Redis, kept as the fallback rather than left
    as the only option.
    """

    def __init__(self) -> None:
        self._values: dict[str, tuple[bytes, float | None]] = {}

    def _live(self, key: str) -> bytes | None:
        found = self._values.get(key)
        if found is None:
            return None
        value, expires = found
        if expires is not None and expires <= time.time():
            self._values.pop(key, None)
            return None
        return value

    def get(self, key: str) -> bytes | None:
        return self._live(key)

    def set(self, key: str, value: bytes, ttl_seconds: int | None = None) -> None:
        expires = time.time() + ttl_seconds if ttl_seconds else None
        self._values[key] = (value, expires)

    def delete(self, key: str) -> None:
        self._values.pop(key, None)

    def revoke(self, jti: str, ttl_seconds: int = REVOCATION_TTL_SECONDS) -> None:
        self.set(f"revoked:{jti}", b"1", ttl_seconds)

    def is_revoked(self, jti: str) -> bool:
        return self._live(f"revoked:{jti}") is not None

    def describe(self) -> str:
        return "in-memory (one process; a restart forgets every sign-out)"


class RedisCache(Cache):
    """The real one. Imported inside the constructor, like every optional dep."""

    def __init__(self, url: str) -> None:
        try:
            import redis  # noqa: PLC0415
        except ImportError as exc:  # pragma: no cover - depends on install
            raise RuntimeError(
                "REDIS_URL is set but the redis package is not installed: "
                "pip install -e '.[redis]'"
            ) from exc
        self._url = url
        self._client = redis.Redis.from_url(url, decode_responses=False)

    def get(self, key: str) -> bytes | None:
        return self._client.get(key)

    def set(self, key: str, value: bytes, ttl_seconds: int | None = None) -> None:
        # `set(..., ex=)` rather than `setex`: redis-py deprecated the latter,
        # and one expiring write is worth having in one shape.
        self._client.set(key, value, ex=ttl_seconds or None)

    def delete(self, key: str) -> None:
        self._client.delete(key)

    def revoke(self, jti: str, ttl_seconds: int = REVOCATION_TTL_SECONDS) -> None:
        self._client.set(f"revoked:{jti}", b"1", ex=ttl_seconds)

    def is_revoked(self, jti: str) -> bool:
        return bool(self._client.exists(f"revoked:{jti}"))

    def describe(self) -> str:
        # The URL can carry a password. Host and port are what an operator wants
        # to see anyway, and the rest has no business in a log line.
        from urllib.parse import urlsplit  # noqa: PLC0415

        parts = urlsplit(self._url)
        return f"redis at {parts.hostname}:{parts.port or 6379}"


def cache_url() -> str | None:
    return os.environ.get("REDIS_URL") or os.environ.get("LAB_REDIS_URL")


def cache_for(url: str | None = None) -> Cache:
    """Redis when configured, the in-memory stand-in when not. Never an error."""
    target = url or cache_url()
    if not target:
        return InMemoryCache()
    return RedisCache(target)


__all__ = [
    "REVOCATION_TTL_SECONDS", "Cache", "InMemoryCache", "RedisCache",
    "cache_for", "cache_url",
]
