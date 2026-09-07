"""OpenAPI documents this package ships, written by hand from the documentation.

The APIs that matter most to the first catalog and are hardest to prepare --
the Brazilian public APIs behind one shared portal page -- publish no OpenAPI
document, and no pass over the network will find one. So the platform's
maintainers write a minimal one: the servers, a handful of operations, whether
it authenticates, read off the provider's documentation and nothing more. It
ships beside the catalog, under ``specs/``, and it is reviewed in git the way
the catalog is.

It *is* a document, so a listing prepared from it says ``documented``. It is
also ours rather than the provider's, and the preparation note says that too:
the owner approving it knows whose word the cells are. The day a provider
publishes a real document, the file here is deleted -- preparation looks here
first and would otherwise keep shadowing it.

A bundled document is addressed as ``bundled:<file>`` wherever a listing names
its document -- the catalog's ``OpenAPI`` column, ``store_listing.spec_url``,
the preparation note -- and ``<file>`` is a bare filename under ``specs/``: no
directory, no ``..``, nothing but the name. That is the whole address space,
so no ``spec_url`` a row could carry reads anything outside this directory.

An API built from one records the document as a *local* source, the form the
corpus already has for hand-authored statements, and not as a URL: there is no
URL ``lab acquire`` could ever go back to.
"""

from __future__ import annotations

import re
from pathlib import Path

from lab.discover.analysis import DiscoveryError, fetch_spec

#: Where the documents live. One file per listing key, ``.yaml`` or ``.json``.
SPECS_DIR = Path(__file__).parent / "specs"

PREFIX = "bundled:"

_FILENAME = re.compile(r"^[a-z0-9][a-z0-9._-]*\.(ya?ml|json)$")


class BundledSpecError(DiscoveryError):
    """A ``bundled:`` name that does not address a document this package ships."""


def is_bundled(uri: str | None) -> bool:
    return bool(uri) and str(uri).startswith(PREFIX)


def bundled_path(uri: str) -> Path:
    """The file a ``bundled:`` name addresses. Refuses anything but a bare name."""
    if not is_bundled(uri):
        raise BundledSpecError(f"{uri!r} is not a bundled document (no {PREFIX!r} prefix)")
    name = uri[len(PREFIX):]
    if not _FILENAME.match(name):
        raise BundledSpecError(
            f"{uri!r} is not the name of a bundled document: one file name, lowercase, "
            f"ending in .yaml or .json, and no directory"
        )
    path = SPECS_DIR / name
    if not path.is_file():
        raise BundledSpecError(f"{uri!r}: no such document under {SPECS_DIR}")
    return path


def bundled_for(key: str) -> str | None:
    """The ``bundled:`` name of the document shipped for one listing, if any."""
    for suffix in (".yaml", ".yml", ".json"):
        candidate = SPECS_DIR / f"{key}{suffix}"
        if candidate.is_file() and _FILENAME.match(candidate.name):
            return f"{PREFIX}{candidate.name}"
    return None


def bundled_specs() -> list[Path]:
    """Every document this package ships, name order."""
    if not SPECS_DIR.exists():
        return []
    return sorted(p for p in SPECS_DIR.iterdir() if p.is_file() and _FILENAME.match(p.name))


def read_spec(uri: str) -> tuple[bytes, str]:
    """The bytes of the document a listing names, and their media type.

    One reader for both places a document can be: a bundled name is read off
    the disk, anything else is fetched the way :func:`fetch_spec` fetches --
    outside the runtime's host allowlist and budget, because fetching a
    description of an API is not calling it.
    """
    if not is_bundled(uri):
        return fetch_spec(uri)
    path = bundled_path(uri)
    media = "application/json" if path.suffix == ".json" else "application/yaml"
    return path.read_bytes(), media


__all__ = [
    "PREFIX",
    "SPECS_DIR",
    "BundledSpecError",
    "bundled_for",
    "bundled_path",
    "bundled_specs",
    "is_bundled",
    "read_spec",
]
