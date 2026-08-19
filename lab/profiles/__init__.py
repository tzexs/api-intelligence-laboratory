"""Authentication profiles: workspace-level, reusable, owned by nobody.

A profile says how *you* authenticate. What a provider demands lives in the
corpus as an endpoint's requirement; whether one satisfies the other is decided
by ``lab.bench.security`` and by neither of them.

Deliberately one model rather than a source one and a destination one: the same
corporate key may one day authenticate both a source API and the place its data
lands, and splitting the type now would decide that before we have looked.
"""

from lab.profiles.model import (
    EXECUTABLE_PROFILE_TYPES,
    PROFILE_TYPES,
    AuthProfile,
    slugify,
)
from lab.profiles.registry import (
    PROFILES_DIRNAME,
    LoadedProfiles,
    ProfileError,
    create_profile,
    delete_profile,
    dump_profile,
    load_profile,
    load_profiles,
    profiles_dir,
    update_profile,
)

__all__ = [
    "EXECUTABLE_PROFILE_TYPES",
    "PROFILES_DIRNAME",
    "PROFILE_TYPES",
    "AuthProfile",
    "LoadedProfiles",
    "ProfileError",
    "create_profile",
    "delete_profile",
    "dump_profile",
    "load_profile",
    "load_profiles",
    "profiles_dir",
    "slugify",
    "update_profile",
]
