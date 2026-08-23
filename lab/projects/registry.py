"""Reading and writing projects. The filesystem is the registry.

Layout, deliberately the same shape as the corpus::

    corpus/<api>/api.yaml          + endpoints/<id>.yaml     global, documentary
    projects/<project>/project.yaml + requests/<id>.yaml     local, intentional

Same pattern, opposite ownership. There is no index file and no database, for
the reason the corpus has none: a directory scan cannot fall out of step with
the directories it scans, and every question this module has to answer -- which
projects exist, which APIs are in one, which requests it holds -- is one pass
over a handful of small files.

Unlike the corpus, this module *writes*. It is the only place in the laboratory
that creates configuration on a person's behalf, so the writes are narrow:
whole-file, one entity per file, no partial updates and no merging.
"""

from __future__ import annotations

from contextlib import suppress
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

import yaml

from lab.projects.model import IngestionPlan, Project, SavedRequest, slugify

PROJECTS_DIRNAME = "projects"
PROJECT_FILENAME = "project.yaml"
REQUESTS_DIRNAME = "requests"
PLANS_DIRNAME = "plans"

#: Ids are derived from names, and a name can be anything. Bound the result so a
#: pathological name cannot produce a path the filesystem refuses.
MAX_ID_LENGTH = 64
#: Suffixes tried before a derived id is given up on.
MAX_ID_ATTEMPTS = 1000

PROJECT_HEADER = """\
# A project: one investigation's organisation. Created through the workbench.
#
# This file holds membership and nothing else. Every API named here is a
# REFERENCE to corpus/<api>/, which owns the base URL, the host allowlist, the
# budget, the auth block, the endpoints and the targets. Nothing about an API is
# copied into a project, so the same API can belong to any number of projects
# and they cannot disagree about what it is.
#
# Saved requests live beside this file, under requests/.
"""

REQUEST_HEADER = """\
# A saved request: one question a person wants to ask an endpoint.
#
# This is the planner's `caller` layer, persisted -- the top of
#
#     spec_default < bench.yaml < target < endpoint runtime < caller
#
# so it holds ONLY what was overridden. `parameters: {}` is valid and common:
# whatever bench.yaml already pins is inherited rather than copied, and stays
# correct when that default is corrected.
#
# It does not hold the method, the path, the URL, the base URL, the parameter
# schema, the constraints, the target definition, a secret reference or a
# secret. Those belong to the API. It also cannot hold allow_evaluation: that is
# a per-act safety decision, and a persisted one would be a permanent bypass.
"""

PLAN_HEADER = """\
# An ingestion plan: a source, a destination, and the dataset a person chose.
#
# Two references and one decision. `saved_request_id` points at a request in
# this project; `destination_id` points at destinations/<id>.yaml at the
# workspace level. Neither configuration is copied here -- no account, no
# warehouse, no credential, and no field one could occupy.
#
# `dataset_path` is what the USER confirmed, not what the laboratory concluded.
# Phases 3.2-3.7 established that structure, documentation, repetition,
# containment and identifier evidence together still do not decide which record
# candidate someone wants.
#
# There is no schedule, no write mode and no run history: this plan is not
# executable, by design.
"""


class ProjectError(RuntimeError):
    """A project operation that cannot be satisfied, stated readably."""


# ---------------------------------------------------------------------------
# Paths
# ---------------------------------------------------------------------------


def projects_root(root: Path) -> Path:
    return root / PROJECTS_DIRNAME


def project_dir(root: Path, project_id: str) -> Path:
    return projects_root(root) / project_id


def requests_dir(root: Path, project_id: str) -> Path:
    return project_dir(root, project_id) / REQUESTS_DIRNAME


def plans_dir(root: Path, project_id: str) -> Path:
    return project_dir(root, project_id) / PLANS_DIRNAME


def _check_id(candidate: str, *, label: str) -> str:
    """Refuse an id that is not a plain slug.

    Ids reach this module from URL paths, so a traversal attempt has to fail
    here rather than resolve into a path outside ``projects/``.
    """
    if not candidate or candidate != slugify(candidate) or len(candidate) > MAX_ID_LENGTH:
        raise ProjectError(f"invalid {label} id {candidate!r}")
    return candidate


def _unique_id(base: str, taken: set[str]) -> str:
    """``base``, or ``base-2``, ``base-3``… Never an id already in use.

    Suffixing rather than overwriting: two saved requests with the same name are
    a normal thing to want, and silently replacing the first would delete
    somebody's work to save them a decision.
    """
    if base not in taken:
        return base
    for n in range(2, MAX_ID_ATTEMPTS):
        candidate = f"{base}-{n}"
        if candidate not in taken:
            return candidate
    raise ProjectError(f"could not derive a free id from {base!r}")


# ---------------------------------------------------------------------------
# Serialising
# ---------------------------------------------------------------------------


def _plain(value: Any) -> Any:
    """A pydantic value as YAML-safe primitives, timestamps as ISO strings."""
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, dict):
        return {k: _plain(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_plain(v) for v in value]
    return value


def _dump(header: str, payload: dict[str, Any]) -> str:
    body = yaml.safe_dump(
        _plain(payload), sort_keys=False, allow_unicode=True, default_flow_style=False
    )
    return f"{header}\n{body}"


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def dump_project(project: Project) -> str:
    return _dump(PROJECT_HEADER, project.model_dump(mode="python"))


def dump_request(request: SavedRequest) -> str:
    return _dump(REQUEST_HEADER, request.model_dump(mode="python"))


def dump_plan(plan: IngestionPlan) -> str:
    return _dump(PLAN_HEADER, plan.model_dump(mode="python"))


# ---------------------------------------------------------------------------
# Reading
# ---------------------------------------------------------------------------


def project_ids(root: Path) -> list[str]:
    """Every project directory holding a project.yaml. The scan is the registry."""
    base = projects_root(root)
    if not base.exists():
        return []
    return sorted(
        p.name for p in base.iterdir() if p.is_dir() and (p / PROJECT_FILENAME).exists()
    )


def load_project(root: Path, project_id: str) -> Project:
    path = project_dir(root, _check_id(project_id, label="project")) / PROJECT_FILENAME
    if not path.exists():
        known = ", ".join(project_ids(root)) or "none"
        raise ProjectError(f"unknown project {project_id!r}; known: {known}")
    raw = yaml.safe_load(path.read_text("utf-8"))
    if not isinstance(raw, dict):
        raise ProjectError(f"{path}: did not parse to a mapping")
    try:
        project = Project.model_validate(raw)
    except Exception as exc:
        raise ProjectError(f"{path}: {exc}") from exc
    if project.id != project_id:
        raise ProjectError(
            f"{path}: id {project.id!r} does not match directory name {project_id!r}"
        )
    return project


@dataclass(frozen=True)
class LoadedRequests:
    """Saved requests, plus whichever files could not be read.

    Errors are returned rather than raised because a project must stay openable.
    One saved request broken by a hand edit is a repair job on one file; making
    it fail the whole project would take away the interface the person would use
    to see which file it was.
    """

    requests: tuple[SavedRequest, ...] = ()
    errors: tuple[str, ...] = ()


def load_requests(root: Path, project_id: str) -> LoadedRequests:
    base = requests_dir(root, _check_id(project_id, label="project"))
    if not base.exists():
        return LoadedRequests()

    found: list[SavedRequest] = []
    errors: list[str] = []
    for path in sorted(base.glob("*.yaml")):
        try:
            raw = yaml.safe_load(path.read_text("utf-8"))
            if not isinstance(raw, dict):
                raise ValueError("did not parse to a mapping")
            request = SavedRequest.model_validate(raw)
        except Exception as exc:
            errors.append(f"{path.name}: {exc}")
            continue
        if request.id != path.stem:
            errors.append(f"{path.name}: id {request.id!r} does not match the file name")
            continue
        found.append(request)
    found.sort(key=lambda r: (r.created_at, r.id))
    return LoadedRequests(requests=tuple(found), errors=tuple(errors))


def load_request(root: Path, project_id: str, request_id: str) -> SavedRequest:
    _check_id(request_id, label="saved request")
    for request in load_requests(root, project_id).requests:
        if request.id == request_id:
            return request
    raise ProjectError(f"project {project_id!r} has no saved request {request_id!r}")


@dataclass(frozen=True)
class LoadedPlans:
    """Ingestion plans, plus whichever files could not be read.

    Errors are returned rather than raised, for the reason
    :class:`LoadedRequests` gives: one broken file must not close the interface
    a person would use to find out which file it was.
    """

    plans: tuple[IngestionPlan, ...] = ()
    errors: tuple[str, ...] = ()


def load_plans(root: Path, project_id: str) -> LoadedPlans:
    base = plans_dir(root, _check_id(project_id, label="project"))
    if not base.exists():
        return LoadedPlans()

    found: list[IngestionPlan] = []
    errors: list[str] = []
    for path in sorted(base.glob("*.yaml")):
        try:
            raw = yaml.safe_load(path.read_text("utf-8"))
            if not isinstance(raw, dict):
                raise ValueError("did not parse to a mapping")
            plan = IngestionPlan.model_validate(raw)
        except Exception as exc:
            errors.append(f"{path.name}: {exc}")
            continue
        if plan.id != path.stem:
            errors.append(f"{path.name}: id {plan.id!r} does not match the file name")
            continue
        found.append(plan)
    found.sort(key=lambda p: (p.created_at, p.id))
    return LoadedPlans(plans=tuple(found), errors=tuple(errors))


def load_plan(root: Path, project_id: str, plan_id: str) -> IngestionPlan:
    _check_id(plan_id, label="ingestion plan")
    for plan in load_plans(root, project_id).plans:
        if plan.id == plan_id:
            return plan
    raise ProjectError(f"project {project_id!r} has no ingestion plan {plan_id!r}")


# ---------------------------------------------------------------------------
# Writing
# ---------------------------------------------------------------------------


def create_project(
    root: Path,
    name: str,
    *,
    description: str | None = None,
    tags: tuple[str, ...] | list[str] | None = None,
    notes: str | None = None,
) -> Project:
    """A new project. Refuses to reuse an existing directory.

    An id collision raises rather than suffixing, unlike a saved request:
    creating a project is a deliberate, infrequent act, and "My API Tests" and
    "my-api-tests-2" sitting side by side is far more likely to be a mistake
    than an intention.
    """
    if not name.strip():
        raise ProjectError("a project needs a name")
    project_id = _check_id(slugify(name)[:MAX_ID_LENGTH], label="project")
    if (project_dir(root, project_id) / PROJECT_FILENAME).exists():
        raise ProjectError(f"a project with id {project_id!r} already exists")

    project = Project(
        id=project_id,
        name=name.strip(),
        description=(description or "").strip() or None,
        tags=tuple(tags or ()),
        notes=notes,
    )
    save_project(root, project)
    # Created up front so the layout is legible on disk before anything is
    # saved into it, and so the project is obviously the owner of the directory.
    requests_dir(root, project_id).mkdir(parents=True, exist_ok=True)
    return project


def save_project(root: Path, project: Project) -> Project:
    _write(project_dir(root, project.id) / PROJECT_FILENAME, dump_project(project))
    return project


#: Files an operating system leaves in a directory without being asked. Removing
#: them is not the same as removing somebody's work, and the distinction matters
#: here: a project that was ever opened in Finder has a ``.DS_Store`` in it, and
#: without this a perfectly ordinary delete ends in "this directory still holds
#: files this laboratory did not write" — about a file nobody wrote on purpose.
OS_LITTER: frozenset[str] = frozenset({".DS_Store", "Thumbs.db", "desktop.ini"})


def _clear_os_litter(directory: Path) -> None:
    for path in directory.iterdir():
        if path.name in OS_LITTER and path.is_file():
            path.unlink()


def delete_project(root: Path, project_id: str) -> None:
    """Remove a project: its file, its saved requests and its plans.

    What it deliberately does not touch is ``evidence/``. A run is a record of
    something that actually happened -- bytes that were actually sent and
    actually came back -- and the project is only who asked for it. Deleting the
    asker cannot make the request un-happen, and a laboratory that erased its own
    observations because somebody tidied a list would be worth very little.

    Those runs become unattributed, which the interface renders as ``unknown``
    rather than as "nobody": the origin they carry names a project that is gone,
    and that is a true statement about the past.
    """
    target = project_dir(root, _check_id(project_id, label="project"))
    if not (target / PROJECT_FILENAME).exists():
        raise ProjectError(f"unknown project {project_id!r}")

    # Contents first, and only the ones this module wrote. `rmtree` would
    # remove whatever else happened to be in the directory, which for a path
    # derived from a URL is more power than this needs.
    for name in (REQUESTS_DIRNAME, PLANS_DIRNAME):
        sub = target / name
        if sub.exists():
            for path in sub.glob("*.yaml"):
                path.unlink()
            _clear_os_litter(sub)
            with suppress(OSError):
                sub.rmdir()
    (target / PROJECT_FILENAME).unlink()
    _clear_os_litter(target)
    try:
        target.rmdir()
    except OSError as exc:
        # Something else is in there -- a note, an export, a stray file. The
        # project is gone; leaving the directory is better than deleting a file
        # nobody here put there.
        raise ProjectError(
            f"project {project_id!r} is removed, but {target} still holds files "
            f"this laboratory did not write: {exc}"
        ) from exc


def add_member(root: Path, project_id: str, api_id: str) -> Project:
    """Add an API to a project. Idempotent, and never a copy.

    Whether ``api_id`` exists in the corpus is not checked here. A project may
    legitimately outlive an API's presence -- and reporting a dangling reference
    as ``missing`` is the interface's job, which it can only do if the reference
    is allowed to exist.
    """
    project = load_project(root, project_id)
    return save_project(root, project.with_member(api_id))


def remove_member(root: Path, project_id: str, api_id: str) -> Project:
    project = load_project(root, project_id)
    if not project.has(api_id):
        raise ProjectError(f"{api_id!r} is not a member of project {project_id!r}")
    return save_project(root, project.without_member(api_id))


def create_request(root: Path, project_id: str, request: SavedRequest) -> SavedRequest:
    """Persist a new saved request, deriving a free id from its name."""
    load_project(root, project_id)  # refuses an unknown project before writing
    taken = {r.id for r in load_requests(root, project_id).requests}
    request_id = _check_id(
        _unique_id(slugify(request.name)[:MAX_ID_LENGTH], taken), label="saved request"
    )
    stored = request.model_copy(update={"id": request_id})
    _write(requests_dir(root, project_id) / f"{request_id}.yaml", dump_request(stored))
    return stored


def update_request(root: Path, project_id: str, request: SavedRequest) -> SavedRequest:
    """Overwrite an existing saved request in place.

    Editing a saved request cannot disturb a single recorded run. A run stores
    the request it actually sent, in its own evidence directory; the origin it
    records is provenance of intent, never a pointer dereferenced to reconstruct
    what happened.
    """
    stem = _check_id(request.id, label="saved request")
    path = requests_dir(root, project_id) / f"{stem}.yaml"
    if not path.exists():
        raise ProjectError(f"project {project_id!r} has no saved request {request.id!r}")
    _write(path, dump_request(request))
    return request


def delete_request(root: Path, project_id: str, request_id: str) -> None:
    stem = _check_id(request_id, label="saved request")
    path = requests_dir(root, project_id) / f"{stem}.yaml"
    if not path.exists():
        raise ProjectError(f"project {project_id!r} has no saved request {request_id!r}")
    path.unlink()


# ---------------------------------------------------------------------------
# Destinations: the project's half of the association
# ---------------------------------------------------------------------------


def add_destination(root: Path, project_id: str, destination_id: str) -> Project:
    """Associate a workspace destination with a project. Idempotent, never a copy.

    Whether ``destination_id`` exists is not checked here, for the reason
    :func:`add_member` does not check an api_id: a dangling reference is a state
    the interface renders, and it can only do that if the reference may exist.
    """
    project = load_project(root, project_id)
    return save_project(root, project.with_destination(destination_id))


def remove_destination(root: Path, project_id: str, destination_id: str) -> Project:
    project = load_project(root, project_id)
    if not project.has_destination(destination_id):
        raise ProjectError(
            f"{destination_id!r} is not a destination of project {project_id!r}"
        )
    return save_project(root, project.without_destination(destination_id))


# ---------------------------------------------------------------------------
# Ingestion plans
# ---------------------------------------------------------------------------


def create_plan(root: Path, project_id: str, plan: IngestionPlan) -> IngestionPlan:
    """Persist a new plan, deriving a free id from its name.

    Suffixes rather than refusing, like a saved request and unlike a project:
    two plans moving the same source to different warehouses are a normal thing
    to want, and they will often be named alike.

    The source is required to exist. A plan whose saved request is unknown could
    never be resolved into anything, and accepting it would move the failure from
    the moment of creation -- where the person can fix it -- to some later read.
    """
    load_project(root, project_id)
    known = {r.id for r in load_requests(root, project_id).requests}
    if plan.saved_request_id not in known:
        raise ProjectError(
            f"project {project_id!r} has no saved request {plan.saved_request_id!r} "
            f"to use as the source of this plan"
        )

    taken = {p.id for p in load_plans(root, project_id).plans}
    plan_id = _check_id(
        _unique_id(slugify(plan.name)[:MAX_ID_LENGTH], taken), label="ingestion plan"
    )
    stored = plan.model_copy(update={"id": plan_id})
    _write(plans_dir(root, project_id) / f"{plan_id}.yaml", dump_plan(stored))
    return stored


def update_plan(root: Path, project_id: str, plan: IngestionPlan) -> IngestionPlan:
    stem = _check_id(plan.id, label="ingestion plan")
    path = plans_dir(root, project_id) / f"{stem}.yaml"
    if not path.exists():
        raise ProjectError(f"project {project_id!r} has no ingestion plan {plan.id!r}")
    _write(path, dump_plan(plan))
    return plan


def delete_plan(root: Path, project_id: str, plan_id: str) -> None:
    stem = _check_id(plan_id, label="ingestion plan")
    path = plans_dir(root, project_id) / f"{stem}.yaml"
    if not path.exists():
        raise ProjectError(f"project {project_id!r} has no ingestion plan {plan_id!r}")
    path.unlink()
