"""Datasets: saved queries, each belonging to one connection.

The origin side of a pipeline. A dataset holds SQL and a reference; the system
it runs on, and the credential that reaches it, live on the
:class:`~lab.connections.model.Connection` it names.
"""

from lab.datasets.model import READ_PREFIXES, Dataset, normalised_sql, slugify
from lab.datasets.preview import PREVIEW_LIMIT, PreviewResult
from lab.datasets.registry import DatasetError

# `preview` the *function* is deliberately not re-exported here: it would shadow
# `lab.datasets.preview` the module, so `from lab.datasets import preview` would
# hand back one or the other depending on import order. It is imported from its
# module, where there is no ambiguity about which one you get.
__all__ = [
    "PREVIEW_LIMIT",
    "READ_PREFIXES",
    "Dataset",
    "DatasetError",
    "PreviewResult",
    "normalised_sql",
    "slugify",
]
