"""Authentication profiles: workspace-level, reusable, owned by nobody.

A profile says how *you* authenticate. What a provider demands lives in the
corpus as an endpoint's requirement; whether one satisfies the other is decided
by ``lab.bench.security`` and by neither of them.

A profile is for an API. The place data lands is a connection, and a connection
names its own credential reference (Proposal 0018 §2); a profile has no side to
declare and, since stage 1 of that proposal, no field to declare one in.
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
