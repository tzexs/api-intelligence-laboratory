"""Connections: how Forge API reaches a system data is read out of.

A connection is owned by nobody, exactly as a destination and an authentication
profile are. It sits at the workspace level and is referenced by id from every
:class:`~lab.datasets.model.Dataset` built on it, so one credential correction
fixes every query at once.
"""

from lab.connections.model import (
    CONNECTION_TYPES,
    SNOWFLAKE,
    SNOWFLAKE_KEYS,
    SNOWFLAKE_OPTIONAL,
    SNOWFLAKE_QUERY_REQUIRED,
    SNOWFLAKE_REQUIRED,
    Connection,
    slugify,
)
from lab.connections.registry import ConnectionError_

__all__ = [
    "CONNECTION_TYPES",
    "SNOWFLAKE",
    "SNOWFLAKE_KEYS",
    "SNOWFLAKE_OPTIONAL",
    "SNOWFLAKE_QUERY_REQUIRED",
    "SNOWFLAKE_REQUIRED",
    "Connection",
    "ConnectionError_",
    "slugify",
]
