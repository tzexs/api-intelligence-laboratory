"""Reading and writing library standing. The filesystem is the registry.

    library/<api_id>.yaml       who owns this API, and whether it is in the Store
    corpus/<api_id>/…       what the API is

Two files, two owners, one direction of reference. An API with no file here is
not an error and not an omission -- it is an API nobody has submitted, held by
the workspace, which is exactly what every API was before this existed. So
:func:`entry_for` returns a default entry rather than raising, and a missing
directory means "nothing has been reviewed yet".
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

import yaml

from lab.library.model import LibraryEntry

LIBRARY_DIRNAME = "library"

#: Corpus ids, as ``lab.discover`` makes them. Checked here because an id
#: reaches this module from a URL path.
_API_ID = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")

HEADER = """\
# One API's standing: who owns it, and whether the team has vouched for it.
#
# Nothing about the API itself is here — the base URL, the auth block and the
# endpoints live in corpus/<api_id>/. Publication is a fact about people, and
# putting it in api.yaml would make editing a URL look like changing the team's
# endorsement.
"""


class LibraryError(RuntimeError):
    """A library operation that cannot be satisfied, stated readably."""


def library_dir(root: Path) -> Path:
    return root / LIBRARY_DIRNAME


def _check_id(candidate: str) -> str:
    if not candidate or not _API_ID.match(candidate):
        raise LibraryError(f"invalid api id {candidate!r}")
    return candidate


def _plain(value: Any) -> Any:
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, dict):
        return {k: _plain(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_plain(v) for v in value]
    return value


def dump_entry(entry: LibraryEntry) -> str:
    body = yaml.safe_dump(
        _plain(entry.model_dump(mode="python")),
        sort_keys=False, allow_unicode=True, default_flow_style=False,
    )
    return f"{HEADER}\n{body}"


@dataclass(frozen=True)
class LoadedLibrary:
    entries: tuple[LibraryEntry, ...] = ()
    errors: tuple[str, ...] = ()

    def by_id(self) -> dict[str, LibraryEntry]:
        return {e.api_id: e for e in self.entries}


def load_library(root: Path) -> LoadedLibrary:
    base = library_dir(root)
    if not base.exists():
        return LoadedLibrary()

    found: list[LibraryEntry] = []
    errors: list[str] = []
    for path in sorted(base.glob("*.yaml")):
        try:
            raw = yaml.safe_load(path.read_text("utf-8"))
            if not isinstance(raw, dict):
                raise ValueError("did not parse to a mapping")
            entry = LibraryEntry.model_validate(raw)
        except Exception as exc:
            errors.append(f"{path.name}: {exc}")
            continue
        if entry.api_id != path.stem:
            errors.append(f"{path.name}: api_id {entry.api_id!r} does not match the file")
            continue
        found.append(entry)
    found.sort(key=lambda e: e.api_id)
    return LoadedLibrary(entries=tuple(found), errors=tuple(errors))


def entry_for(root: Path, api_id: str) -> LibraryEntry:
    """This API's standing, or the default one. Never raises for a missing file.

    An API nobody has submitted has a standing -- ``personal``, owned by the
    workspace -- and it is the same standing every API had before this package
    existed. Making that an error would turn "not reviewed yet" into a fault.
    """
    _check_id(api_id)
    for entry in load_library(root).entries:
        if entry.api_id == api_id:
            return entry
    return LibraryEntry(api_id=api_id)


def save_entry(root: Path, entry: LibraryEntry) -> LibraryEntry:
    path = library_dir(root) / f"{_check_id(entry.api_id)}.yaml"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(dump_entry(entry), encoding="utf-8")
    return entry


def delete_entry(root: Path, api_id: str) -> None:
    """Forget an API's standing. Called when the API itself is deleted."""
    path = library_dir(root) / f"{_check_id(api_id)}.yaml"
    if path.exists():
        path.unlink()
