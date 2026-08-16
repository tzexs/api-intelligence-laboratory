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

from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

import yaml

from lab.projects.model import Project, SavedRequest, slugify

PROJECTS_DIRNAME = "projects"
PROJECT_FILENAME = "project.yaml"
REQUESTS_DIRNAME = "requests"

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


# ---------------------------------------------------------------------------
# Writing
# ---------------------------------------------------------------------------


def create_project(root: Path, name: str, *, notes: str | None = None) -> Project:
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

    project = Project(id=project_id, name=name.strip(), notes=notes)
    save_project(root, project)
    # Created up front so the layout is legible on disk before anything is
    # saved into it, and so the project is obviously the owner of the directory.
    requests_dir(root, project_id).mkdir(parents=True, exist_ok=True)
    return project


def save_project(root: Path, project: Project) -> Project:
    _write(project_dir(root, project.id) / PROJECT_FILENAME, dump_project(project))
    return project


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
