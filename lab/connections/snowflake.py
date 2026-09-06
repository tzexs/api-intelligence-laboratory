"""The connection test, by the name the first integration gave it.

The test itself is :mod:`lab.connections.probe` and knows no system by name; this
module stays so that ``from lab.connections.snowflake import test_connection``
keeps meaning what it meant. New code imports from ``probe``.
"""

from __future__ import annotations

from lab.connections.probe import ConnectionTestResult, test_connection

__all__ = ["ConnectionTestResult", "test_connection"]
