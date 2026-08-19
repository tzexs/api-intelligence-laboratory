"""Destinations: where ingested data is meant to land.

Workspace-level, beside ``profiles/``, and referenced from a project the same way
an API is. That position is the point: two projects writing to one warehouse
reference *one* definition, so neither can hold a variant the other does not
know about.

A destination names an authentication profile the same way a saved request does,
which is what makes the profile genuinely reusable rather than an API-side
concept with a general-sounding name. What the single profile model must not
lose is which side it is for, and ``AuthProfile.category`` carries that.

Two types exist. ``http`` is the Phase 3.1 delivery spike -- an instrument, not a
product feature. ``snowflake`` is the first warehouse this build can actually
contact: :mod:`lab.destinations.snowflake` opens a session and runs one probe
when a person explicitly asks it to, and reports which of four things happened.

There is still no ingestion execution here. A destination can be described,
persisted, referenced by an ingestion plan and tested. Writing rows to one is
not implemented.
"""

from lab.destinations.model import (
    DESTINATION_TYPES,
    SNOWFLAKE,
    SNOWFLAKE_OPTIONAL,
    SNOWFLAKE_REQUIRED,
    Destination,
    slugify,
)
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
    "SNOWFLAKE",
    "SNOWFLAKE_OPTIONAL",
    "SNOWFLAKE_REQUIRED",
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

from lab.destinations.snowflake import (  # noqa: E402
    APPEND,
    BLOCKED,
    FAILED,
    OK,
    PROBE,
    RECORD_COLUMN,
    REPLACE,
    UNSUPPORTED,
    WRITE_MODES,
    LoadResult,
    SnowflakeTestResult,
    create_table_sql,
    insert_sql,
    load,
    test_connection,
)

__all__ += [
    "APPEND",
    "BLOCKED",
    "FAILED",
    "OK",
    "PROBE",
    "RECORD_COLUMN",
    "REPLACE",
    "UNSUPPORTED",
    "WRITE_MODES",
    "LoadResult",
    "SnowflakeTestResult",
    "create_table_sql",
    "insert_sql",
    "load",
    "test_connection",
]
