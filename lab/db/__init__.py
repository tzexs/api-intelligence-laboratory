"""The database behind Forge API. Proposal 0005, in code.

**The filesystem is still the record.** ``corpus/``, ``projects/`` and
``evidence/`` are what Forge API reads and writes; this package *mirrors*
them into tables. That order matters and is not a transitional apology: a run
directory is something a person can open, diff and argue with, and the method
this whole instrument rests on is evidence somebody can inspect. The database
exists for the questions files cannot answer — across workspaces, across time,
across customers.

So the shape is:

    filesystem  --lab.db.sync-->  tables  --queries-->  what we learn

and never the other way. Nothing in ``lab/workbench`` reads from the database to
decide anything, which means a database that is down, empty or absent changes
nothing about whether the instrument works.

**Sequential ids, everywhere.** ``BIGINT`` identity columns rather than UUIDs:
half the size, index-friendly, readable in a URL and in a log. The two costs are
real and are answered elsewhere — volume leaks through the number (so anything
public-facing uses a slug), and ids are guessable (so isolation is enforced by
the database rather than by the id being hard to find).

**Isolation is a property of the schema, not of the queries.** ``workspace_id``
sits on the seven tables a query ever starts from; every other table reaches its
workspace through its parent and therefore cannot disagree with it. On
PostgreSQL, row-level security applies the filter itself, so a query that forgot
it returns nothing rather than everything -- the failure mode points the safe
way.

**SQLite for one machine, PostgreSQL for a product.** The models are portable;
what differs is that RLS exists on one of them. ``lab.db.engine`` says which you
are on and refuses to pretend.
"""

from __future__ import annotations

from lab.db.engine import (
    DatabaseUnavailable,
    configured,
    create_all,
    database_url,
    engine_for,
    session_scope,
    supports_row_level_security,
)
from lab.db.models import (
    AccountIdentity,
    Api,
    ApiHost,
    ApiShape,
    AppSetting,
    AppUser,
    Base,
    EmailVerification,
    Endpoint,
    EndpointParameter,
    InputEvent,
    InputField,
    Interaction,
    LibraryEntry,
    Load,
    Observation,
    Organisation,
    Plan,
    Profile,
    Project,
    ProjectApi,
    ProjectDestination,
    Run,
    SavedRequest,
    SecretRef,
    Session,
    Specification,
    StoreListing,
    Workspace,
    WorkspaceMember,
)

__all__ = [
    "AccountIdentity",
    "Api",
    "ApiHost",
    "ApiShape",
    "AppSetting",
    "AppUser",
    "Base",
    "DatabaseUnavailable",
    "EmailVerification",
    "Endpoint",
    "EndpointParameter",
    "InputEvent",
    "InputField",
    "Interaction",
    "LibraryEntry",
    "Load",
    "Observation",
    "Organisation",
    "Plan",
    "Profile",
    "Project",
    "ProjectApi",
    "ProjectDestination",
    "Run",
    "SavedRequest",
    "SecretRef",
    "Session",
    "Specification",
    "StoreListing",
    "Workspace",
    "WorkspaceMember",
    "configured",
    "create_all",
    "database_url",
    "engine_for",
    "session_scope",
    "supports_row_level_security",
]
