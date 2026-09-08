"""OpenAPI documents this package ships, and the record of whose they are.

A shipped document is read off the disk at seed time, so its listing is
``documented`` before anybody opens the Store and without a network call. Two
different things arrive by that route, and telling them apart is the whole
reason ``spec_provenance.json`` exists beside this module.

**The provider's own document, copied verbatim.** Most of them. Fetched once,
on a recorded date, from a recorded URL, and shipped byte for byte -- the
provenance record carries the URL, the date and the sha256, so "is this still
what we fetched" is a question with an answer. Nothing is edited on the way
in, not even to add a missing ``servers`` block: a copy that disagrees with
the document it claims to be is worth less than no copy. A document too large
to ship keeps a ``spec_url`` in the catalog and is fetched instead; the cutoff
is a megabyte.

**A document the platform's maintainers wrote.** For an API that publishes
none at all -- the Brazilian public APIs behind one shared portal page, where
no pass over the network will ever find one. The maintainers write a minimal
one from the provider's documentation: the servers, a handful of operations,
whether it authenticates, and nothing more.

Both are documents, so both make a listing ``documented``. Only one of them is
the provider's word, and the preparation note says which, because the owner
approving a listing is vouching for whose word the cells are. A file with no
provenance record is reported as the maintainers' -- the smaller claim, so
adding a document without recording where it came from can never over-claim.

The day a provider publishes a real document for a hand-written entry, the
file here is deleted: preparation looks here first and would otherwise keep
shadowing it.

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

import json
import re
from functools import lru_cache
from pathlib import Path
from typing import Any

from lab.discover.analysis import DiscoveryError, fetch_spec

#: Where the documents live. One file per listing key, ``.yaml`` or ``.json``.
SPECS_DIR = Path(__file__).parent / "specs"

#: Whose each shipped document is. Keyed by file name; see the module docstring.
PROVENANCE_FILE = Path(__file__).parent / "spec_provenance.json"

#: What a file with no provenance record is taken to be. The smaller claim.
MAINTAINERS = "maintainers"
PROVIDER = "provider"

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


@lru_cache(maxsize=1)
def _provenance_records() -> dict[str, dict[str, Any]]:
    """The provenance file, parsed once. Missing or unreadable reads as empty."""
    try:
        raw = json.loads(PROVENANCE_FILE.read_text("utf-8"))
    except (OSError, ValueError):
        return {}
    return raw if isinstance(raw, dict) else {}


def provenance(uri: str) -> dict[str, Any]:
    """Whose the document at ``uri`` is: ``origin``, and a ``url``/``fetched``.

    Always answers. A file nobody recorded is the maintainers' as far as this
    is concerned, which is the claim that cannot mislead an approver.
    """
    name = uri[len(PREFIX):] if is_bundled(uri) else uri
    record = _provenance_records().get(name)
    if not isinstance(record, dict) or record.get("origin") not in (PROVIDER, MAINTAINERS):
        return {"origin": MAINTAINERS}
    return dict(record)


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
    "MAINTAINERS",
    "PREFIX",
    "PROVENANCE_FILE",
    "PROVIDER",
    "SPECS_DIR",
    "BundledSpecError",
    "bundled_for",
    "bundled_path",
    "bundled_specs",
    "is_bundled",
    "provenance",
    "read_spec",
]
