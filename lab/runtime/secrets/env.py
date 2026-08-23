"""The environment-variable provider.

The only one implemented. It is enough for local development, it is what every
credential in the corpus already uses, and it keeps the seam honest: a provider
that cannot answer a question is a provider whose interface is wrong, and this
one has to answer the same two questions a vault will.

Naming. ``ocm/api-key`` addresses ``OCM_API_KEY``: uppercase, and any run of
characters that cannot appear in a shell variable becomes a single underscore.
That rule is what lets the same reference be written once in the corpus and mean
``OCM_API_KEY`` here and ``prod/lab/ocm`` in a vault later, with no edit to the
API's definition.
"""

from __future__ import annotations

import os
import re

from lab.runtime.secrets import (
    MIN_REDACTABLE_LENGTH,
    SecretRef,
    SecretState,
    SecretStatus,
)


def variable_name(path: str) -> str:
    """The environment variable a reference path addresses."""
    return re.sub(r"[^A-Za-z0-9]+", "_", path).strip("_").upper()


class EnvSecretProvider:
    """Reads ``os.environ``. Never writes it, never logs it."""

    id = "env"
    label = "Environment variables"
    #: Reading the process environment is free, and caching it would only make
    #: an operator who has just exported a variable wait for a TTL to expire.
    cacheable = False

    def status(self, ref: SecretRef) -> SecretState:
        name = variable_name(ref.path)
        value = os.environ.get(name)
        if not value:
            return SecretState(
                SecretStatus.ABSENT,
                f"${name} is not set in the workbench's environment. Export it before "
                f"starting the process; it is read at request time and never stored.",
                ref=ref.raw,
                provider=self.id,
            )
        return SecretState(
            SecretStatus.PRESENT,
            f"${name} is set. The value is never displayed, logged or recorded.",
            ref=ref.raw,
            provider=self.id,
            # A property of the value, computed without revealing it. A secret
            # the redactor refuses to register is a secret that would be written
            # into evidence verbatim, and the operator has to know that before
            # the first request rather than after reading a run directory.
            redaction_risk=len(value) < MIN_REDACTABLE_LENGTH,
        )

    def resolve(self, ref: SecretRef) -> str | None:
        return os.environ.get(variable_name(ref.path)) or None


__all__ = ["EnvSecretProvider", "variable_name"]
