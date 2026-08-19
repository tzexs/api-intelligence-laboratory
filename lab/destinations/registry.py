"""Reading and writing destinations. The filesystem is the registry.

Layout, one level up from where projects live::

    destinations/<id>.yaml          reusable, owned by nobody
    projects/<project>/…        one investigation's organisation
    corpus/<api>/…              what an API is

That position is the whole point of the file. A destination referenced from two
projects is *one* destination: correcting the reference behind it corrects both, and
neither project can hold a variant the other does not know about.

Same mechanism as everywhere else -- a directory scan, no index, whole-file
writes. Nothing here is new; only the level it sits at is.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

import yaml

from lab.destinations.model import Destination, slugify

DESTINATIONS_DIRNAME = "destinations"

#: Ids are derived from names; bound the result so a pathological name cannot
#: produce a path the filesystem refuses.
MAX_ID_LENGTH = 64

HEADER = """\
# A destination: where ingested data is meant to land.
#
# Phase 3.1 preparation. There is no connector behind this yet — the file
# records what a destination IS, not how to reach one.
#
# `auth_profile_id` is a reference to a workspace profile, the same kind a saved
# request holds. No credential lives here, and there is no field one could
# occupy.
"""


class DestinationError(RuntimeError):
    """A destination operation that cannot be satisfied, stated readably."""


def destinations_dir(root: Path) -> Path:
    return root / DESTINATIONS_DIRNAME


def _check_id(candidate: str) -> str:
    """Refuse an id that is not a plain slug.

    Ids reach this module from URL paths, so a traversal attempt has to fail
    here rather than resolve into a path outside ``destinations/``.
    """
    if not candidate or candidate != slugify(candidate) or len(candidate) > MAX_ID_LENGTH:
        raise DestinationError(f"invalid destination id {candidate!r}")
    return candidate


def _free_id(base: str, taken: set[str]) -> str:
    """``base``, or a refusal. Never a suffixed variant.

    Chosen for safety rather than settled by evidence, and the difference
    matters. Nothing references a destination by id yet -- the reuse property
    that makes duplicate-rejection load-bearing for an authentication profile
    (saved requests across projects resolve to it) has no counterpart here.

    So this follows the profile because suffixing is the strictly more dangerous
    default: it silently produces a second configuration somebody may believe
    they are editing. It is also the reversible direction -- relaxing rejection
    later leaves existing data valid, whereas tightening it would orphan every
    ``…-2`` already written. Phase 3.2 should settle it on evidence.
    """
    if base in taken:
        raise DestinationError(
            f"a destination with id {base!r} already exists. Rename this one, or edit "
            f"the existing destination — nothing here replaces one."
        )
    return base


def _plain(value: Any) -> Any:
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, dict):
        return {k: _plain(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_plain(v) for v in value]
    return value


def dump_destination(destination: Destination) -> str:
    body = yaml.safe_dump(
        _plain(destination.model_dump(mode="python")),
        sort_keys=False, allow_unicode=True, default_flow_style=False,
    )
    return f"{HEADER}\n{body}"


@dataclass(frozen=True)
class LoadedDestinations:
    """Profiles, plus whichever files could not be read.

    Errors are returned rather than raised: one hand-edited file is a repair job
    on one file, and making it fail the whole listing would remove the screen
    somebody would use to find out which file it was.
    """

    destinations: tuple[Destination, ...] = ()
    errors: tuple[str, ...] = ()


def load_destinations(root: Path) -> LoadedDestinations:
    """Every destination in the workspace. No project is involved."""
    base = destinations_dir(root)
    if not base.exists():
        return LoadedDestinations()

    found: list[Destination] = []
    errors: list[str] = []
    for path in sorted(base.glob("*.yaml")):
        try:
            raw = yaml.safe_load(path.read_text("utf-8"))
            if not isinstance(raw, dict):
                raise ValueError("did not parse to a mapping")
            destination = Destination.model_validate(raw)
        except Exception as exc:
            errors.append(f"{path.name}: {exc}")
            continue
        if destination.id != path.stem:
            errors.append(f"{path.name}: id {destination.id!r} does not match the file name")
            continue
        found.append(destination)
    found.sort(key=lambda p: (p.created_at, p.id))
    return LoadedDestinations(destinations=tuple(found), errors=tuple(errors))


def load_destination(root: Path, destination_id: str) -> Destination:
    _check_id(destination_id)
    for destination in load_destinations(root).destinations:
        if destination.id == destination_id:
            return destination
    raise DestinationError(f"no destination {destination_id!r}")


def create_destination(root: Path, destination: Destination) -> Destination:
    taken = {p.id for p in load_destinations(root).destinations}
    destination_id = _check_id(_free_id(slugify(destination.name)[:MAX_ID_LENGTH], taken))
    stored = destination.model_copy(update={"id": destination_id})
    path = destinations_dir(root) / f"{destination_id}.yaml"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(dump_destination(stored), encoding="utf-8")
    return stored


def update_destination(root: Path, destination: Destination) -> Destination:
    path = destinations_dir(root) / f"{_check_id(destination.id)}.yaml"
    if not path.exists():
        raise DestinationError(f"no destination {destination.id!r}")
    path.write_text(dump_destination(destination), encoding="utf-8")
    return destination


def delete_destination(root: Path, destination_id: str) -> None:
    """Remove a destination. Saved requests that named it are left alone.

    They become unresolvable and say so, exactly as one pointing at a vanished
    endpoint does. Rewriting somebody's saved intent as a side effect of tidying
    a list is not a thing this does quietly -- and with destinations shared across
    projects, a silent rewrite would reach work the person deleting it never saw.
    """
    path = destinations_dir(root) / f"{_check_id(destination_id)}.yaml"
    if not path.exists():
        raise DestinationError(f"no destination {destination_id!r}")
    path.unlink()
