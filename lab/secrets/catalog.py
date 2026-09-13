"""Asking a store what it holds. Names come back; values never do.

The one place in Forge API that talks to a secret store for a reason other
than building a request. That deserves a justification, because "list the
secrets" is a sentence one letter away from "fetch the secrets".

What it exists for: an operator writing a reference has to get a path exactly
right -- ``prod/lab/yardi#password`` -- and today the only way to check one is to
leave Forge API for a console. Typing it from memory produces a reference
that resolves to ``absent``, which is indistinguishable from a credential nobody
has created, and the operator ends up adding a second secret beside the one that
was already there. Browsing removes the guess.

What keeps it safe is structural rather than careful:

- :meth:`~lab.runtime.secrets.vaults._Vault.entries` is a different method from
  ``resolve``, implemented per provider on top of each store's own *list* API --
  ``ListSecrets``, ``list_properties_of_secrets``, ``list_secrets``,
  ``SHOW SECRETS``. None of those returns secret material at all;
- a :class:`~lab.runtime.secrets.vaults.VaultEntry` has no field a value could
  occupy, so a provider that wanted to leak one would have nowhere to put it;
- ``env`` is deliberately not browsable. Its names are not secrets, but the
  process environment is not a catalogue of this workspace's credentials -- it
  is every variable this machine happens to hold -- and rendering that list
  would be answering a question nobody asked with data nobody chose to share.

Failure is always ``could not ask``, never an empty list. A vault that is
unreachable and a vault that is empty are the same distinction ``unresolved``
and ``absent`` draw one layer down, and collapsing it here would send somebody to
create a secret that already exists.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from lab.runtime.secrets import SecretConfigurationError, SecretUnavailable
from lab.runtime.secrets.registry import build_provider, known_providers
from lab.runtime.secrets.vaults import MAX_ENTRIES, VaultEntry

#: What a reference to each store looks like, for somebody writing their first
#: one. Kept beside the provider table rather than in the interface so the
#: browser and the CLI cannot end up documenting different grammars.
EXAMPLES: dict[str, str] = {
    "env": "OCM_API_KEY  ·  env:OCM_API_KEY",
    "aws": "aws:prod/lab/ocm#api_key",
    "azure": "azure:https://v.vault.azure.net/#ocm-api-key",
    "gcp": "gcp:projects/123/secrets/ocm/versions/latest",
    "databricks": "databricks:lab-scope#ocm-api-key",
    "snowflake": "snowflake:LAB.PUBLIC.OCM_API_KEY",
    "held": "held:connection/analytics  ·  written by Forge API, never typed",
}

#: Why a provider cannot be browsed, when it cannot. Present for ``env`` only,
#: and phrased as the reason rather than as a capability flag: "not browsable"
#: with no sentence attached reads as a gap somebody forgot to fill.
NOT_BROWSABLE: dict[str, str] = {
    "env": (
        "the process environment is not a catalogue. Listing it would show every "
        "variable this machine happens to hold rather than the credentials this "
        "workspace declares, so a reference to one is written, not picked."
    ),
    "held": (
        "what Forge API holds is a password somebody typed on a connection form, "
        "sealed. The connection names it; nothing else can, and there is nothing "
        "to pick from."
    ),
}

#: Providers that can confirm a secret exists and can never produce its value.
#: Stated here so an interface can warn *before* somebody builds a profile on
#: one, rather than at the first blocked run.
NEVER_RESOLVES: dict[str, str] = {
    "snowflake": (
        "Snowflake does not return a secret's value to a client session. A "
        "reference here can be confirmed to exist and can never authenticate a "
        "request from this build."
    ),
}


class SecretCatalogError(RuntimeError):
    """A store could not be asked. Never means the store is empty."""


@dataclass(frozen=True)
class BrowseResult:
    """What one store holds, as far as this call could see.

    ``truncated`` is a fact about the answer, not about the store: a browse
    stops at :data:`~lab.runtime.secrets.vaults.MAX_ENTRIES` and says so, rather
    than presenting a partial list as the whole of it.
    """

    provider: str
    scope: str
    entries: tuple[VaultEntry, ...] = ()
    truncated: bool = False
    warnings: tuple[str, ...] = field(default_factory=tuple)

    def to_json(self) -> dict[str, Any]:
        return {
            "provider": self.provider,
            "scope": self.scope,
            "entries": [e.to_json() for e in self.entries],
            "truncated": self.truncated,
            "warnings": list(self.warnings),
            "limit": MAX_ENTRIES,
        }


def provider_catalog() -> list[dict[str, Any]]:
    """Every store a reference can address, and what asking one needs.

    Built by *constructing* each provider rather than from a hand-written table,
    so a provider added to the registry appears here with no second edit -- and
    one removed cannot linger as a store the interface still offers.
    """
    out: list[dict[str, Any]] = []
    for provider_id in known_providers():
        try:
            provider = build_provider(provider_id)
        except SecretConfigurationError as exc:  # pragma: no cover - registry invariant
            out.append({
                "id": provider_id, "label": provider_id, "example": "",
                "browsable": False, "detail": str(exc),
            })
            continue
        reason = NOT_BROWSABLE.get(provider_id)
        browsable = reason is None and hasattr(provider, "entries")
        out.append({
            "id": provider_id,
            "label": getattr(provider, "label", provider_id),
            "example": EXAMPLES.get(provider_id, ""),
            "package": getattr(provider, "package", "") or None,
            "browsable": browsable,
            "detail": reason,
            "scope_label": getattr(provider, "scope_label", None),
            "scope_example": getattr(provider, "scope_example", ""),
            "scope_required": bool(getattr(provider, "scope_required", False)),
            "never_resolves": NEVER_RESOLVES.get(provider_id),
        })
    return out


def browse(provider_id: str, scope: str = "") -> BrowseResult:
    """What ``provider_id`` holds. Names and metadata; never a value.

    Raises :class:`SecretCatalogError` for every failure, including "this store
    cannot be listed" -- the caller gets a sentence to render, and never an
    empty result standing in for one.
    """
    if (reason := NOT_BROWSABLE.get(provider_id)) is not None:
        raise SecretCatalogError(reason)

    try:
        provider = build_provider(provider_id)
    except SecretConfigurationError as exc:
        raise SecretCatalogError(str(exc)) from exc

    lister = getattr(provider, "entries", None)
    if lister is None:
        raise SecretCatalogError(
            f"the {provider_id!r} provider cannot list what it holds in this build. "
            f"Nothing was contacted, and nothing is known about what is there."
        )

    try:
        entries = list(lister(scope))
    except SecretUnavailable as exc:
        raise SecretCatalogError(str(exc)) from exc
    except Exception as exc:  # a provider defect is still "we could not ask"
        raise SecretCatalogError(
            f"the {provider_id!r} secret provider failed to list: "
            f"{type(exc).__name__}: {exc}"
        ) from exc

    warnings: list[str] = []
    if (note := NEVER_RESOLVES.get(provider_id)) is not None:
        warnings.append(note)
    return BrowseResult(
        provider=provider_id,
        scope=scope or "",
        entries=tuple(entries),
        truncated=len(entries) >= MAX_ENTRIES,
        warnings=tuple(warnings),
    )
