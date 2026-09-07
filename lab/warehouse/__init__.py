"""Reaching a warehouse. Shared by whichever side of an integration needs one.

A warehouse is a destination when data lands in it and a source when data is
read out of it, and the *credential mechanics* are identical in both directions:
resolve a reference, register the value with a redactor before the driver can
quote it, open a session. That part lives in :mod:`lab.warehouse.base` once, so
there is one implementation of the rule that a secret never reaches a log or a
response.

What differs between systems is a :class:`~lab.warehouse.base.Warehouse`
record, one per module, and :data:`WAREHOUSES` is the closed list of them. It is
closed on purpose — a plugin registry would make "what does this build support"
a question with no honest answer — and adding to it is one module and one line.
"""

from __future__ import annotations

from lab.warehouse import bigquery, databricks, postgres, redshift, snowflake, synapse
from lab.warehouse.base import (
    BLOCKED,
    FAILED,
    OK,
    PROBE,
    UNSUPPORTED,
    AuthMethod,
    Credential,
    CredentialUnavailable,
    Dialect,
    Warehouse,
    credential_for,
    open_session,
)
from lab.warehouse.snowflake import USABLE_PROFILE_TYPES

#: Every system this build knows how to reach, by the ``type`` a connection
#: carries. Order is the order the interface offers them.
WAREHOUSES: dict[str, Warehouse] = {
    w.id: w
    for w in (
        snowflake.WAREHOUSE,
        postgres.WAREHOUSE,
        redshift.WAREHOUSE,
        databricks.WAREHOUSE,
        bigquery.WAREHOUSE,
        synapse.WAREHOUSE,
    )
}

WAREHOUSE_TYPES: frozenset[str] = frozenset(WAREHOUSES)


def warehouse_for(kind: str) -> Warehouse:
    """The record for a connection ``type``, or a refusal that lists the known ones."""
    try:
        return WAREHOUSES[kind]
    except KeyError:
        raise LookupError(
            f"unknown warehouse {kind!r}; known: {sorted(WAREHOUSES)}"
        ) from None


def catalog() -> list[dict]:
    """Every warehouse described for the interface, drivers probed."""
    return [w.describe() for w in WAREHOUSES.values()]


__all__ = [
    "AuthMethod",
    "BLOCKED",
    "FAILED",
    "OK",
    "PROBE",
    "UNSUPPORTED",
    "USABLE_PROFILE_TYPES",
    "WAREHOUSES",
    "WAREHOUSE_TYPES",
    "Credential",
    "CredentialUnavailable",
    "Dialect",
    "Warehouse",
    "catalog",
    "credential_for",
    "open_session",
    "warehouse_for",
]
