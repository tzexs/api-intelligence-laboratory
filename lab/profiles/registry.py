"""Reading and writing authentication profiles. The filesystem is the registry.

Layout, one level up from where projects live::

    profiles/<id>.yaml          reusable, owned by nobody
    projects/<project>/…        one investigation's organisation
    corpus/<api>/…              what an API is

That position is the whole point of the file. A profile referenced from two
projects is *one* profile: correcting the reference behind it corrects both, and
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

from lab.profiles.model import AuthProfile, slugify
from lab.runtime.secrets import SecretConfigurationError, default_resolver

PROFILES_DIRNAME = "profiles"

#: Ids are derived from names; bound the result so a pathological name cannot
#: produce a path the filesystem refuses.
MAX_ID_LENGTH = 64

HEADER = """\
# An authentication profile: how *you* authenticate. Reusable, owned by nobody.
#
# Not a property of an API — an API's requirement says what the provider
# demands, and that lives in corpus/. Not a property of a project either: the
# same key answers endpoints across several investigations, and a copy per
# project would be one credential turned into several configurations that drift.
#
# `secret_ref` is a REFERENCE. The value is resolved once, at the transport,
# behind the redactor, and never enters this repository, the interface, a
# manifest or the evidence tree. There is no field here a value could occupy.
#
# A type this build cannot execute is still a valid profile. It reports
# "unsupported for execution", which is a different thing from invalid — and a
# very different thing from `none`.
"""


class ProfileError(RuntimeError):
    """A profile operation that cannot be satisfied, stated readably."""


def profiles_dir(root: Path) -> Path:
    return root / PROFILES_DIRNAME


def _check_id(candidate: str) -> str:
    """Refuse an id that is not a plain slug.

    Ids reach this module from URL paths, so a traversal attempt has to fail
    here rather than resolve into a path outside ``profiles/``.
    """
    if not candidate or candidate != slugify(candidate) or len(candidate) > MAX_ID_LENGTH:
        raise ProfileError(f"invalid authentication profile id {candidate!r}")
    return candidate


def _free_id(base: str, taken: set[str]) -> str:
    """``base``, or a refusal. Never a suffixed variant.

    The repository has two conventions for an id collision, and which one an
    entity gets depends on whether a duplicate name is a normal thing to want.
    A saved request suffixes: two questions called "Things" are ordinary, and
    refusing would make somebody rename their work to save the laboratory a
    decision. A project and an API refuse: both are deliberate, infrequent acts,
    and ``x`` beside ``x-2`` is far more likely to be a mistake than an
    intention.

    A profile belongs with the second group, and more strongly. Its whole value
    is being *one* configuration that several requests -- across several
    projects, and in due course a destination -- resolve to. A silent
    ``ocm-production-2`` would hand somebody a second credential configuration
    while they believed they were editing the first, which is precisely the
    drift moving profiles to the workspace was meant to end.
    """
    if base in taken:
        raise ProfileError(
            f"an authentication profile with id {base!r} already exists. Rename this one, "
            f"or edit the existing profile — nothing here replaces a profile, because "
            f"saved requests in any project may already resolve to it."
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


def dump_profile(profile: AuthProfile) -> str:
    body = yaml.safe_dump(
        _plain(profile.model_dump(mode="python")),
        sort_keys=False, allow_unicode=True, default_flow_style=False,
    )
    return f"{HEADER}\n{body}"


def _check_secret_ref(profile: AuthProfile) -> None:
    """A reference must name a provider this build can use, checked on save.

    The same check ``lab.acquire.registry`` runs on ``api.yaml`` and on a
    target, at the same moment: when the file is written, not when a request is
    finally attempted. A mistyped provider that surfaced at request time would
    read as "no credential" and send somebody to populate a vault the laboratory
    never reads.
    """
    if not profile.secret_ref:
        return
    try:
        default_resolver().check(profile.secret_ref)
    except SecretConfigurationError as exc:
        raise ProfileError(f"secret_ref {profile.secret_ref!r}: {exc}") from exc


@dataclass(frozen=True)
class LoadedProfiles:
    """Profiles, plus whichever files could not be read.

    Errors are returned rather than raised: one hand-edited file is a repair job
    on one file, and making it fail the whole listing would remove the screen
    somebody would use to find out which file it was.
    """

    profiles: tuple[AuthProfile, ...] = ()
    errors: tuple[str, ...] = ()


def load_profiles(root: Path) -> LoadedProfiles:
    """Every profile in the workspace. No project is involved."""
    base = profiles_dir(root)
    if not base.exists():
        return LoadedProfiles()

    found: list[AuthProfile] = []
    errors: list[str] = []
    for path in sorted(base.glob("*.yaml")):
        try:
            raw = yaml.safe_load(path.read_text("utf-8"))
            if not isinstance(raw, dict):
                raise ValueError("did not parse to a mapping")
            profile = AuthProfile.model_validate(raw)
        except Exception as exc:
            errors.append(f"{path.name}: {exc}")
            continue
        if profile.id != path.stem:
            errors.append(f"{path.name}: id {profile.id!r} does not match the file name")
            continue
        found.append(profile)
    found.sort(key=lambda p: (p.created_at, p.id))
    return LoadedProfiles(profiles=tuple(found), errors=tuple(errors))


def load_profile(root: Path, profile_id: str) -> AuthProfile:
    _check_id(profile_id)
    for profile in load_profiles(root).profiles:
        if profile.id == profile_id:
            return profile
    raise ProfileError(f"no authentication profile {profile_id!r}")


def create_profile(root: Path, profile: AuthProfile) -> AuthProfile:
    """A new profile. Refuses an id already in use; never overwrites one.

    The id is derived from the name, so this refuses a *name* that slugifies
    onto an existing profile. Editing that profile is :func:`update_profile`,
    which is a different act and reads as one.
    """
    _check_secret_ref(profile)
    taken = {p.id for p in load_profiles(root).profiles}
    profile_id = _check_id(_free_id(slugify(profile.name)[:MAX_ID_LENGTH], taken))
    stored = profile.model_copy(update={"id": profile_id})
    path = profiles_dir(root) / f"{profile_id}.yaml"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(dump_profile(stored), encoding="utf-8")
    return stored


def update_profile(root: Path, profile: AuthProfile) -> AuthProfile:
    path = profiles_dir(root) / f"{_check_id(profile.id)}.yaml"
    if not path.exists():
        raise ProfileError(f"no authentication profile {profile.id!r}")
    _check_secret_ref(profile)
    path.write_text(dump_profile(profile), encoding="utf-8")
    return profile


def delete_profile(root: Path, profile_id: str) -> None:
    """Remove a profile. Saved requests that named it are left alone.

    They become unresolvable and say so, exactly as one pointing at a vanished
    endpoint does. Rewriting somebody's saved intent as a side effect of tidying
    a list is not a thing this does quietly -- and with profiles shared across
    projects, a silent rewrite would reach work the person deleting it never saw.
    """
    path = profiles_dir(root) / f"{_check_id(profile_id)}.yaml"
    if not path.exists():
        raise ProfileError(f"no authentication profile {profile_id!r}")
    path.unlink()
