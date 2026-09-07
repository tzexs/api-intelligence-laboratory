"""The Store: every API somebody may take, and who has taken which.

Two things live here and the line between them is the design.

**A listing** is one API offered in the Store. It comes from one of two places,
and the ``kind`` on the row says which:

``catalog``
    A row of a curated catalog -- a name, a region, a category, where the
    documentation is, what kind of project it suits and how hard it is. Nothing
    about how to *call* it: no endpoints, no base URL a request could be sent
    to. It is a pointer to an API somebody may want to build.
``corpus``
    An API that is actually in ``corpus/``, with its endpoints imported, that
    the team has vouched for. The standing that puts it in the Store is still
    the library file (:mod:`lab.library`); the listing row is what lets the two
    kinds be searched, held and counted the same way.

**A holding** is one person having one listing in their own library. It is a
row, and the row is the record: this is the first place in Forge API where
what a person did is written to the database and nowhere else, because it is
the first thing a person does that is not about a file. Proposal 0010 calls
this a workspace object and says where it lives; Proposal 0005 called the
Store its own service and gave ``api.store_listing_id`` a home. Both are why the
tables are not workspace-scoped: the Store is the one place that crosses
organisations, and a person's library follows the person.

The catalogs themselves are markdown tables under ``catalogs/``, so a change
to what the Store offers is a change to a file somebody reviews.
"""

from __future__ import annotations

from lab.store.catalog import (
    Catalog,
    CatalogEntry,
    CatalogError,
    bundled_catalogs,
    listing_key,
    load_catalog,
    parse_catalog,
)
from lab.store.search import FILTER_FIELDS, SORT_KEYS, SearchError

__all__ = [
    "FILTER_FIELDS",
    "SORT_KEYS",
    "Catalog",
    "CatalogEntry",
    "CatalogError",
    "SearchError",
    "bundled_catalogs",
    "listing_key",
    "load_catalog",
    "parse_catalog",
]
