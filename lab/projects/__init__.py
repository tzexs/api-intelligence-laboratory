"""Projects: the user's organisation of an investigation.

A project references APIs; it never defines one. See :mod:`lab.projects.model`
for the boundary this package exists to hold.
"""

from lab.projects.model import (
    DEFAULT_EXPERIMENTS,
    DateWindow,
    Membership,
    Project,
    SavedRequest,
    slugify,
)
from lab.projects.registry import (
    LoadedRequests,
    ProjectError,
    add_member,
    create_project,
    create_request,
    delete_request,
    load_project,
    load_request,
    load_requests,
    project_ids,
    remove_member,
    save_project,
    update_request,
)

__all__ = [
    "DEFAULT_EXPERIMENTS",
    "DateWindow",
    "LoadedRequests",
    "Membership",
    "Project",
    "ProjectError",
    "SavedRequest",
    "add_member",
    "create_project",
    "create_request",
    "delete_request",
    "load_project",
    "load_request",
    "load_requests",
    "project_ids",
    "remove_member",
    "save_project",
    "slugify",
    "update_request",
]
