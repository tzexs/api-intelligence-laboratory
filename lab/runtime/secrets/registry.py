"""Which providers this build can use, and how the others fail.

A provider that is named in the corpus but not implemented must fail *loudly*.
The alternative -- treating it as "no credential here" -- would produce an
endpoint reported as credential-blocked, an operator adding a key to a vault the
laboratory never reads, and a message pointing at the wrong problem. That is the
same class of defect as reporting an uninspected 2xx as "no data", and it is the
one this whole package exists to make impossible.

Adding AWS, Azure or Databricks later is one module here plus one line in
``_FACTORIES``. Nothing outside this package learns their names, and nothing in
``lab/workbench`` learns that providers exist at all.
"""

from __future__ import annotations

from collections.abc import Callable

from lab.runtime.secrets import SecretConfigurationError, SecretProvider
from lab.runtime.secrets.env import EnvSecretProvider

#: Implemented, and therefore usable.
_FACTORIES: dict[str, Callable[[], SecretProvider]] = {
    "env": EnvSecretProvider,
}

#: Designed for, deliberately not implemented. Named here so that the failure
#: says "not implemented yet" rather than "unknown provider", which are two
#: different problems with two different next actions -- and so that the set of
#: intended providers is legible without reading a proposal document.
PLANNED_PROVIDERS: dict[str, str] = {
    "aws": "AWS Secrets Manager",
    "azure": "Azure Key Vault",
    "databricks": "Databricks secret scopes",
}


def known_providers() -> list[str]:
    return sorted(_FACTORIES)


def build_provider(kind: str) -> SecretProvider:
    """The provider for ``kind``, or an explicit refusal.

    Never returns a stub. A stub would answer ``absent`` for every reference,
    which is precisely the silent degradation the tri-state exists to prevent.
    """
    factory = _FACTORIES.get(kind)
    if factory is not None:
        return factory()

    if kind in PLANNED_PROVIDERS:
        raise SecretConfigurationError(
            f"secret provider {kind!r} ({PLANNED_PROVIDERS[kind]}) is designed for but not "
            f"implemented in this build, so the state of this credential cannot be "
            f"determined. It is NOT absent -- nothing was checked. Implemented "
            f"provider(s): {', '.join(known_providers())}."
        )

    raise SecretConfigurationError(
        f"unknown secret provider {kind!r}. Implemented: {', '.join(known_providers())}; "
        f"planned: {', '.join(sorted(PLANNED_PROVIDERS))}. A reference with no provider "
        f"prefix uses the default provider."
    )


def register_provider(kind: str, factory: Callable[[], SecretProvider]) -> None:
    """Add a provider. The extension point; used by tests today."""
    if kind in _FACTORIES:
        raise SecretConfigurationError(f"secret provider {kind!r} is already registered")
    _FACTORIES[kind] = factory


def unregister_provider(kind: str) -> None:
    _FACTORIES.pop(kind, None)


__all__ = [
    "PLANNED_PROVIDERS",
    "build_provider",
    "known_providers",
    "register_provider",
    "unregister_provider",
]
