"""The destination spike: sending what a source produced somewhere else, once.

A research instrument, not a product feature — see :mod:`lab.destinations.http`
for what it is for and why :class:`SourcePayload` is the interesting part.

**What used to live here and does not.** ``Destination`` was a model, a registry
and a Snowflake client. It is now a
:class:`~lab.connections.model.Connection` with ``direction="destination"``,
because the two were the same shape and keeping them apart made an
``AuthProfile`` — an entity built to describe *API* authentication — the only
way a warehouse could name its password. The write path moved to
:mod:`lab.connections.load`; the connection test to
:mod:`lab.connections.snowflake`.
"""

from lab.destinations.http import (
    DELIVERY_EXPERIMENT,
    DeliveryFailure,
    DeliveryResult,
    SourcePayload,
    deliver,
)

__all__ = [
    "DELIVERY_EXPERIMENT",
    "DeliveryFailure",
    "DeliveryResult",
    "SourcePayload",
    "deliver",
]
