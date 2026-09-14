"""Projects: the user's organisation of an investigation.

A project references APIs; it never defines one. See :mod:`lab.projects.model`
for the boundary this package exists to hold.
"""

from lab.projects import ingestion
from lab.projects.model import (
    DEFAULT_EXPERIMENTS,
    DateWindow,
    DestinationRef,
    Membership,
    Project,
    Sync,
    slugify,
)
from lab.projects.registry import (
    LoadedSyncs,
    ProjectError,
    add_destination,
    add_member,
    create_project,
    create_sync,
    delete_project,
    delete_sync,
    load_project,
    load_sync,
    load_syncs,
    project_ids,
    remove_destination,
    remove_member,
    save_project,
    set_source,
    update_sync,
)

__all__ = [
    "ingestion",
    "DEFAULT_EXPERIMENTS",
    "DateWindow",
    "DestinationRef",
    "LoadedSyncs",
    "Membership",
    "Project",
    "ProjectError",
    "Sync",
    "add_destination",
    "add_member",
    "create_project",
    "create_sync",
    "delete_project",
    "delete_sync",
    "load_project",
    "load_sync",
    "load_syncs",
    "project_ids",
    "remove_destination",
    "remove_member",
    "save_project",
    "set_source",
    "slugify",
    "update_sync",
]
