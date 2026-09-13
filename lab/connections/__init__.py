"""Connections: how Forge API reaches a system data is read out of.

A connection is owned by nobody, exactly as a destination and an authentication
profile are. It sits at the workspace level and is referenced by id from every
:class:`~lab.datasets.model.Dataset` built on it, so one credential correction
fixes every query at once.
"""

from lab.connections.model import (
    API,
    CONNECTION_TYPES,
    DESTINATION,
    DIRECTIONS,
    HTTP,
    SNOWFLAKE,
    SNOWFLAKE_KEYS,
    SNOWFLAKE_OPTIONAL,
    SNOWFLAKE_QUERY_REQUIRED,
    SNOWFLAKE_REQUIRED,
    SOURCE,
    Connection,
    slugify,
)
from lab.connections.registry import (
    CONNECTIONS_DIRNAME,
    ConnectionError_,
    LoadedConnections,
    connections_dir,
    create_connection,
    delete_connection,
    load_connection,
    load_connections,
    update_connection,
)

__all__ = [
    "API",
    "CONNECTIONS_DIRNAME",
    "CONNECTION_TYPES",
    "SNOWFLAKE",
    "SNOWFLAKE_KEYS",
    "SNOWFLAKE_OPTIONAL",
    "SNOWFLAKE_QUERY_REQUIRED",
    "SNOWFLAKE_REQUIRED",
    "Connection",
    "ConnectionError_",
    "DESTINATION",
    "HTTP",
    "DIRECTIONS",
    "LoadedConnections",
    "SOURCE",
    "connections_dir",
    "create_connection",
    "delete_connection",
    "load_connection",
    "load_connections",
    "slugify",
    "update_connection",
]
