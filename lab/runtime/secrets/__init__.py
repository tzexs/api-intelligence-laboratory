"""Where a credential comes from, without the laboratory ever holding one.

Mission section 10 isolates credentials. Until now that isolation had exactly
one shape: the name of an environment variable in ``api.yaml``. That worked
because every credential in the corpus lived in a shell. It does not survive
contact with a team whose secrets live in a vault, and hard-coding a second
lookup beside ``os.environ`` would put the laboratory's most sensitive path
under a growing pile of conditionals.

So the corpus stops naming a *location* and starts naming a **reference**::

    secret_ref: ocm/api-key

A reference is not a secret. It is safe to commit, safe to render, safe to log,
and it is the only form of a credential that any read path in the laboratory is
ever allowed to touch. Turning it into a value is the job of a provider, and
that happens once, at the moment a request is about to be built, behind the
redactor.

Three states, never two
-----------------------

``present`` / ``absent`` / ``unresolved``. The third one is the whole point. A
vault that times out has told us *nothing* about whether a credential exists,
and reporting that as ``absent`` would produce the sentence "no credential in
$OCM_API_KEY" about an API whose credential may well be sitting there. That is
the same conflation Findings 0006 was written about, one layer down: "we could
not check" is not "there is nothing".

Two ideas that look alike and are not
-------------------------------------

*Authentication configured* is a property of the API: it is declared in
``api.yaml`` and does not change when a vault goes down. *Credential available*
is a property of this machine, right now. A provider failure moves the second
and never the first, and every surface that shows them keeps them apart.
"""

from __future__ import annotations

import re
import time
from collections.abc import Callable
from dataclasses import dataclass
from enum import StrEnum
from typing import Any, Protocol, runtime_checkable

#: Shorter than this and ``lab.core.redaction.Redactor`` refuses to register the
#: value, which means it would be recorded into evidence verbatim. Mirrored here
#: rather than imported because the redactor states it as a literal in a
#: comprehension; ``tests/test_secrets.py`` pins the two together behaviourally
#: so this constant cannot drift away from the rule it describes.
MIN_REDACTABLE_LENGTH = 8

#: How long a cacheable provider's answer is trusted. Small on purpose: an
#: operator who has just populated a vault entry should not have to restart the
#: workbench, and a run lasts seconds.
DEFAULT_STATUS_TTL_SECONDS = 30.0


class SecretError(RuntimeError):
    """Base for everything this package refuses to do."""


class SecretConfigurationError(SecretError):
    """The reference names a provider the laboratory cannot use.

    Raised at corpus load, so a misconfigured ``secret_ref`` is discovered when
    the file is read rather than when a request is finally attempted.
    """


class SecretUnavailable(SecretError):
    """The provider could not answer. Never means the secret is absent."""


class SecretStatus(StrEnum):
    """What is known about a reference. ``unresolved`` never degrades to ``absent``."""

    #: A value exists at this reference.
    PRESENT = "present"
    #: The provider answered, and there is nothing there.
    ABSENT = "absent"
    #: The provider could not be reached, is not implemented, or failed. This
    #: says nothing about whether a credential exists.
    UNRESOLVED = "unresolved"


@dataclass(frozen=True)
class SecretState:
    """A status, a reason, and a reference. Never a value.

    Every field here is safe to render, log and serialise. That is enforced by
    construction rather than by discipline: there is nowhere in this object to
    put a secret.
    """

    status: SecretStatus
    detail: str
    ref: str | None = None
    provider: str | None = None
    #: Set when the value exists but is too short for the redactor to register,
    #: which would put it into evidence unredacted. A property of the value, not
    #: the value.
    redaction_risk: bool = False

    @property
    def present(self) -> bool:
        return self.status is SecretStatus.PRESENT

    def to_json(self) -> dict[str, object]:
        return {
            "status": str(self.status),
            "detail": self.detail,
            "secret_ref": self.ref,
            "provider": self.provider,
            "redaction_risk": self.redaction_risk,
        }


#: A provider id is a short lowercase token. Constrained so that splitting a
#: reference on ``:`` cannot mistake part of a path for a provider name.
_PROVIDER_ID = re.compile(r"^[a-z][a-z0-9_-]*$")


@dataclass(frozen=True)
class SecretRef:
    """A parsed ``[<provider>:]<path>`` reference.

    ``ocm/api-key`` · ``env:OCM_API_KEY`` · ``aws:prod/lab/ocm#api_key``

    The path is opaque to everything but the provider that owns it, which is
    what lets a future vault use its own addressing without this module learning
    anything about it.
    """

    provider: str
    path: str
    #: Exactly as written in the corpus, for display and error messages.
    raw: str

    @staticmethod
    def parse(raw: str, *, default_provider: str = "env") -> SecretRef:
        text = (raw or "").strip()
        if not text:
            raise SecretConfigurationError("a secret reference cannot be empty")
        provider, sep, path = text.partition(":")
        if not sep or not _PROVIDER_ID.match(provider):
            provider, path = default_provider, text
        if not path.strip():
            raise SecretConfigurationError(
                f"secret reference {raw!r} names a provider but no path"
            )
        return SecretRef(provider=provider, path=path.strip(), raw=text)

    def __str__(self) -> str:  # pragma: no cover - trivial
        return self.raw


@runtime_checkable
class SecretProvider(Protocol):
    """Two questions, kept apart deliberately.

    ``status`` answers "is there something here?" and must be cheap enough to
    call while rendering a page. ``resolve`` answers "what is it?" and is called
    only on the path that is about to send a request.

    A provider that answered both with one call would make every catalog render
    fetch every credential -- and a laboratory that fetches secrets in order to
    draw a list is a laboratory that will eventually log one.
    """

    id: str
    #: Whether answers may be held in memory for a short while. False for cheap
    #: local lookups, where caching only creates staleness; true for anything
    #: that crosses a network.
    cacheable: bool

    def status(self, ref: SecretRef) -> SecretState:
        """Whether a value exists. Must never return, log or embed the value."""
        ...

    def resolve(self, ref: SecretRef) -> str | None:
        """The value, or ``None`` if genuinely absent.

        Raises :class:`SecretUnavailable` when the provider could not answer.
        Implementations must ensure the exception message cannot contain the
        secret: the message is surfaced to the operator.
        """
        ...


class SecretResolver:
    """Routes references to providers, and remembers cheaply.

    ``status`` never raises. A read path that renders 318 endpoints must not be
    able to fail because a vault is down -- it must be able to *say* that the
    vault is down, per endpoint, which is what ``unresolved`` is for.

    ``resolve`` does raise, because the only caller is the execution path and
    silence there would send an unauthenticated request while the operator
    believes a credential was attached.
    """

    def __init__(
        self,
        *,
        providers: dict[str, SecretProvider] | None = None,
        factory: Callable[[str], SecretProvider] | None = None,
        default_provider: str = "env",
        status_ttl_seconds: float = DEFAULT_STATUS_TTL_SECONDS,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        from lab.runtime.secrets.registry import build_provider

        self.default_provider = default_provider
        self.status_ttl_seconds = status_ttl_seconds
        self._factory = factory or build_provider
        self._providers: dict[str, SecretProvider] = dict(providers or {})
        self._clock = clock
        self._status_cache: dict[str, tuple[float, SecretState]] = {}
        #: In-process only, and never written anywhere. Exists so that a run
        #: against a remote vault costs one fetch rather than one per request.
        self._value_cache: dict[str, tuple[float, str | None]] = {}

    # -- providers ---------------------------------------------------------

    def provider_for(self, ref: SecretRef) -> SecretProvider:
        """The provider that owns this reference, built on first use.

        Raises :class:`SecretConfigurationError` for a provider that is unknown
        or declared-but-unimplemented. Callers on a read path route that into
        ``unresolved``; the corpus loader lets it through, so a reference to a
        provider this build cannot use is refused when the file is read.
        """
        if ref.provider not in self._providers:
            self._providers[ref.provider] = self._factory(ref.provider)
        return self._providers[ref.provider]

    def parse(self, raw: str) -> SecretRef:
        return SecretRef.parse(raw, default_provider=self.default_provider)

    def check(self, raw: str) -> None:
        """Validate a reference without touching the secret. For load time."""
        self.provider_for(self.parse(raw))

    # -- the two questions -------------------------------------------------

    def status(self, raw: str) -> SecretState:
        hit, cached = self._cached(self._status_cache, raw)
        if hit:
            return cached

        try:
            ref = self.parse(raw)
        except SecretConfigurationError as exc:
            return SecretState(SecretStatus.UNRESOLVED, str(exc), ref=raw)

        try:
            provider = self.provider_for(ref)
        except SecretConfigurationError as exc:
            # Explicit, and never `absent`: the laboratory cannot say whether a
            # credential exists behind a provider it cannot talk to.
            return SecretState(
                SecretStatus.UNRESOLVED, str(exc), ref=ref.raw, provider=ref.provider
            )

        try:
            state = provider.status(ref)
        except Exception as exc:  # a provider defect is an unresolved state
            state = SecretState(
                SecretStatus.UNRESOLVED,
                f"the {ref.provider!r} secret provider failed: {type(exc).__name__}: {exc}",
                ref=ref.raw,
                provider=ref.provider,
            )

        if provider.cacheable:
            self._status_cache[raw] = (self._clock(), state)
        return state

    def resolve(self, raw: str) -> str | None:
        """The value. Only ever called from the path that sends a request."""
        hit, cached = self._cached(self._value_cache, raw)
        if hit:
            return cached

        ref = self.parse(raw)
        provider = self.provider_for(ref)
        try:
            value = provider.resolve(ref)
        except SecretUnavailable:
            raise
        except Exception as exc:
            raise SecretUnavailable(
                f"the {ref.provider!r} secret provider failed to resolve "
                f"{ref.raw!r}: {type(exc).__name__}: {exc}"
            ) from exc

        if provider.cacheable:
            self._value_cache[raw] = (self._clock(), value)
        return value

    # -- cache -------------------------------------------------------------

    def _cached(self, cache: dict[str, tuple[float, Any]], raw: str) -> tuple[bool, Any]:
        """``(hit, value)``.

        A pair rather than an optional, because ``None`` is a legitimate cached
        answer -- it is what a provider returns for a reference that genuinely
        holds nothing, and collapsing that into "no cache entry" would re-query
        a vault on every request for exactly the credential that is absent.
        """
        entry = cache.get(raw)
        if entry is None:
            return False, None
        stamp, value = entry
        if self._clock() - stamp > self.status_ttl_seconds:
            cache.pop(raw, None)
            return False, None
        return True, value

    def invalidate(self) -> None:
        """Forget everything, including any value held in memory."""
        self._status_cache.clear()
        self._value_cache.clear()


# ---------------------------------------------------------------------------
# The default resolver
# ---------------------------------------------------------------------------

_DEFAULT: SecretResolver | None = None


def default_resolver() -> SecretResolver:
    """The process-wide resolver.

    A module-level instance because ``AuthConfig`` is constructed ad hoc in a
    dozen places from a frozen corpus model, and a per-call resolver would make
    the cache useless -- ``api_surface`` builds one plan per endpoint, which is
    318 status lookups for Elexon.
    """
    global _DEFAULT
    if _DEFAULT is None:
        import os

        _DEFAULT = SecretResolver(
            default_provider=os.environ.get("LAB_SECRET_PROVIDER", "env")
        )
    return _DEFAULT


def set_default_resolver(resolver: SecretResolver | None) -> None:
    """Replace the process-wide resolver. For tests and future configuration."""
    global _DEFAULT
    _DEFAULT = resolver


__all__ = [
    "DEFAULT_STATUS_TTL_SECONDS",
    "MIN_REDACTABLE_LENGTH",
    "SecretConfigurationError",
    "SecretError",
    "SecretProvider",
    "SecretRef",
    "SecretResolver",
    "SecretState",
    "SecretStatus",
    "SecretUnavailable",
    "default_resolver",
    "set_default_resolver",
]
