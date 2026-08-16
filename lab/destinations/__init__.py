"""Destinations: where ingested data is meant to land.

Phase 3.1 preparation only. There is a model and a place to keep one; there is
no connector, no service, no route and no execution. The one thing this
establishes is that a destination names an authentication profile the same way
a saved request does -- which is what makes the profile genuinely reusable
rather than an API-side concept with a general-sounding name.
"""

from lab.destinations.model import DESTINATION_TYPES, Destination, slugify
from lab.destinations.registry import (
    DESTINATIONS_DIRNAME,
    DestinationError,
    LoadedDestinations,
    create_destination,
    delete_destination,
    destinations_dir,
    load_destination,
    load_destinations,
    update_destination,
)

__all__ = [
    "DESTINATIONS_DIRNAME",
    "DESTINATION_TYPES",
    "Destination",
    "DestinationError",
    "LoadedDestinations",
    "create_destination",
    "delete_destination",
    "destinations_dir",
    "load_destination",
    "load_destinations",
    "slugify",
    "update_destination",
]

from lab.destinations.http import (  # noqa: E402
    DELIVERY_EXPERIMENT,
    DeliveryFailure,
    DeliveryResult,
    SourcePayload,
    deliver,
)

__all__ += [
    "DELIVERY_EXPERIMENT",
    "DeliveryFailure",
    "DeliveryResult",
    "SourcePayload",
    "deliver",
]
