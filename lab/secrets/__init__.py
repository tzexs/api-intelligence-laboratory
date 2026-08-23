"""Which credentials this workspace declares, and what the stores hold.

Not to be confused with :mod:`lab.runtime.secrets`, which is the machinery that
turns a reference into a value at the moment a request is built. This package
never resolves anything. It answers two questions that belong to a *workspace*
rather than to a request:

    which references have we written down?      -- :mod:`lab.secrets.registry`
    what does that store actually hold?         -- :mod:`lab.secrets.catalog`

Both answers are made of names. A declared secret is a reference plus a label,
stored in ``secrets/<id>.yaml`` beside ``destinations/`` and ``profiles/``, and
there is no field in it a value could occupy. Browsing a store returns the names
it holds and never fetches one of them.

Why declaring a reference is worth a file at all: until now a reference existed
only as a side effect of something else naming it -- an ``api.yaml``, a target,
a profile. That makes the inventory a *consequence* rather than a decision, and
it leaves the operator with no way to write down "this is the key we will use
for Yardi" before the API that will use it exists. A declared reference is that
decision, recorded, checkable, and shareable through the repository -- which a
credential itself could never be.
"""

from __future__ import annotations

from lab.secrets.catalog import (
    BrowseResult,
    SecretCatalogError,
    browse,
    provider_catalog,
)
from lab.secrets.model import DeclaredSecret, slugify
from lab.secrets.registry import (
    LoadedSecrets,
    SecretRegistryError,
    create_secret,
    delete_secret,
    load_secret,
    load_secrets,
    update_secret,
)

__all__ = [
    "BrowseResult",
    "DeclaredSecret",
    "LoadedSecrets",
    "SecretCatalogError",
    "SecretRegistryError",
    "browse",
    "create_secret",
    "delete_secret",
    "load_secret",
    "load_secrets",
    "provider_catalog",
    "slugify",
    "update_secret",
]
