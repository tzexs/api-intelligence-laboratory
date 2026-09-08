"""Projects: the user's organisation of an investigation.

A project references APIs; it never defines one. See :mod:`lab.projects.model`
for the boundary this package exists to hold.
"""

from lab.projects import ingestion
from lab.projects.model import (
    DEFAULT_EXPERIMENTS,
    DateWindow,
    DestinationRef,
    IngestionPlan,
    Membership,
    Project,
    SavedRequest,
    slugify,
)
from lab.projects.registry import (
    LoadedPlans,
    LoadedRequests,
    ProjectError,
    add_destination,
    add_member,
    create_plan,
    create_project,
    create_request,
    delete_plan,
    delete_request,
    load_plan,
    load_plans,
    load_project,
    load_request,
    load_requests,
    project_ids,
    remove_destination,
    remove_member,
    save_project,
    update_plan,
    update_request,
)

__all__ = [
    "ingestion",
    "DEFAULT_EXPERIMENTS",
    "DateWindow",
    "DestinationRef",
    "IngestionPlan",
    "LoadedPlans",
    "LoadedRequests",
    "Membership",
    "Project",
    "ProjectError",
    "SavedRequest",
    "add_destination",
    "add_member",
    "create_plan",
    "create_project",
    "create_request",
    "delete_plan",
    "delete_request",
    "load_plan",
    "load_plans",
    "load_project",
    "load_request",
    "load_requests",
    "project_ids",
    "remove_destination",
    "remove_member",
    "save_project",
    "slugify",
    "update_plan",
    "update_request",
]
