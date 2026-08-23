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
from lab.runtime.secrets.vaults import (
    AWSSecretsManagerProvider,
    AzureKeyVaultProvider,
    DatabricksSecretsProvider,
    GCPSecretManagerProvider,
    SnowflakeSecretsProvider,
)

#: Implemented, and therefore usable.
#:
#: The five vaults are listed here whether or not their SDKs are installed, and
#: that is deliberate. A provider missing from this table raises "not
#: implemented in this build"; a provider present but unable to import its SDK
#: reports ``unresolved`` against the specific reference, naming the pip
#: package. The second is true and actionable, the first would be a lie -- the
#: build *does* implement AWS, it just cannot reach it from this machine.
#:
#: ``snowflake`` is implemented in the same sense and answers differently on
#: purpose: it can say whether a secret object exists and can never produce its
#: value, because Snowflake does not return one to a client session. That is a
#: property of the product, and it belongs in the table as a provider that
#: reports ``unresolved`` honestly rather than outside it as a silent gap.
_FACTORIES: dict[str, Callable[[], SecretProvider]] = {
    "env": EnvSecretProvider,
    "aws": AWSSecretsManagerProvider,
    "azure": AzureKeyVaultProvider,
    "gcp": GCPSecretManagerProvider,
    "databricks": DatabricksSecretsProvider,
    "snowflake": SnowflakeSecretsProvider,
}

#: Designed for, deliberately not implemented. Empty now that the managed
#: stores are in ``_FACTORIES``; kept because the distinction it draws --
#: "planned" against "unknown" -- is the reason a typo in a provider name and a
#: provider nobody has written yet produce two different messages.
PLANNED_PROVIDERS: dict[str, str] = {}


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
