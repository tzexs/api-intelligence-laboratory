"""Reading and writing the APIs a workspace added. The rows are the registry.

Proposal 0010 §2 drew the line at whose a thing is, and this is the side of it
that took longest to move. The research corpus -- eleven APIs, each earning
its place by filling a behavioural cell -- stays files in git, reviewed in a
pull request. An API somebody adds through the workbench is theirs, and since
Proposal 0013 step 4 it is a row: owned by a workspace, attributed to whoever
added it, and invisible to git.

**An API is a row or a corpus entry, never both** (0010 §5). ``api.origin``
says which, :func:`origin_of` answers it for a key, and :func:`create_api`
refuses a key the corpus already has -- the failure that would otherwise
follow is a person editing one and reading the other.

**A row is the document.** ``api.spec`` holds what ``api.yaml`` would say and
``endpoint.definition`` what each endpoint file would, both as JSON, with the
columns beside them as the projection a query starts from. That is the
arrangement Proposal 0012 chose for a Store document and the reason is the
same: building the API later is then a matter of writing the rows out, which
is what :mod:`lab.apis.materialise` does, rather than of teaching the runner
a second way to read one.

Every function takes a :class:`~lab.db.records.Records` and opens its own
transaction. SQLAlchemy is imported inside the functions.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from lab.db.records import Records

log = logging.getLogger("lab.apis")

#: An API the research corpus owns: files in git, mirrored by the sync.
CORPUS = "corpus"
#: An API a workspace added through the interface: rows, and the record.
WORKSPACE = "workspace"

#: The `app_setting` entity under which adoption is recorded, and the
#: `change_event.object_type` an API is logged under.
ENTITY = "api"


class ApiRecordError(RuntimeError):
    """An API-record operation that cannot be satisfied, stated readably."""


@dataclass(frozen=True)
class ApiRecord:
    """One workspace API: its ``api.yaml`` document and its endpoint documents.

    Deliberately the documents rather than the parsed models. What a person
    added is a specification, the corpus loader is what validates one, and
    keeping the parsed shape here would be a second opinion about what a valid
    API is -- which is exactly the drift :func:`lab.apis.materialise` avoids by
    handing the loader a directory.
    """

    key: str
    spec: dict[str, Any]
    endpoints: dict[str, dict[str, Any]] = field(default_factory=dict)
    bench: dict[str, Any] | None = None


@dataclass(frozen=True)
class LoadedApis:
    apis: tuple[ApiRecord, ...] = ()
    errors: tuple[str, ...] = ()


@dataclass(frozen=True)
class AdoptionReport:
    adopted: int = 0
    errors: tuple[str, ...] = ()


def corpus_dir(root: Path) -> Path:
    return root / "corpus"


def in_corpus(root: Path, api_key: str) -> bool:
    """Whether the research corpus owns this key. Files, and git's business."""
    return (corpus_dir(root) / api_key / "api.yaml").exists()


def _find(session: Any, workspace_id: int, key: str) -> Any:
    from sqlalchemy import select  # noqa: PLC0415

    from lab.db.models import Api  # noqa: PLC0415

    return session.execute(
        select(Api).filter_by(workspace_id=workspace_id, api_key=key)
    ).scalar_one_or_none()


def origin_of(records: Records, api_key: str) -> str | None:
    """``corpus``, ``workspace``, or ``None`` when nothing here knows the key."""
    with records.session() as session:
        row = _find(session, records.workspace_id, api_key)
        return row.origin if row is not None else None


def _record(row: Any) -> ApiRecord:
    return ApiRecord(
        key=row.api_key,
        spec=dict(row.spec or {}),
        endpoints={
            e.endpoint_key: dict(e.definition or {})
            for e in row.endpoints
            if e.definition
        },
        bench=dict(row.bench) if row.bench else None,
    )


def load_apis(records: Records) -> LoadedApis:
    """Every API this workspace added. Corpus entries are not included.

    They are files, and the caller reads them the way it always has: the two
    kinds are exclusive, and a function that returned both would be inventing
    a merged namespace nothing else has.
    """
    from sqlalchemy import select  # noqa: PLC0415

    from lab.db.models import Api  # noqa: PLC0415

    with records.session() as session:
        rows = session.execute(
            select(Api)
            .filter_by(workspace_id=records.workspace_id, origin=WORKSPACE)
            .order_by(Api.api_key)
        ).scalars().all()
        return LoadedApis(apis=tuple(_record(r) for r in rows))


def api_keys(records: Records) -> list[str]:
    """The keys this workspace added, sorted. Cheap enough to call per screen."""
    from sqlalchemy import select  # noqa: PLC0415

    from lab.db.models import Api  # noqa: PLC0415

    with records.session() as session:
        return sorted(session.execute(
            select(Api.api_key).filter_by(
                workspace_id=records.workspace_id, origin=WORKSPACE
            )
        ).scalars())


def load_api_record(records: Records, api_key: str) -> ApiRecord:
    with records.session() as session:
        row = _find(session, records.workspace_id, api_key)
        if row is None or row.origin != WORKSPACE:
            raise ApiRecordError(f"no API {api_key!r} in this workspace")
        return _record(row)


def _projection(spec: dict[str, Any]) -> dict[str, Any]:
    """The columns a query starts from, read off the document once.

    Derived rather than passed in, so the row and the document it carries
    cannot disagree about what the API's base URL is.
    """
    auth = spec.get("auth") or {}
    budget = spec.get("budget") or {}
    return {
        "name": spec.get("name") or spec.get("id") or "",
        "provider": spec.get("provider"),
        "base_url": spec.get("base_url") or "",
        "documentation_url": spec.get("documentation_url"),
        "tier": str(spec["tier"]) if spec.get("tier") is not None else None,
        "environment": str(spec.get("environment") or "production"),
        "auth_mode": str(auth.get("mode") or "none"),
        "auth_required": bool(auth.get("required")),
        "budget_max_requests": budget.get("max_requests"),
        "budget_min_interval_seconds": budget.get("min_interval_seconds"),
    }


def _interpreted(value: Any) -> tuple[Any, Any]:
    """``(value, basis)`` from a declared field, whichever shape it took.

    The serialiser writes an ``Interpreted`` as ``{value, basis}`` when it has
    a basis to report and as a bare scalar when it does not, so both forms are
    in the corpus and both arrive here. Reading only the mapping form is how
    an endpoint described by hand -- which has no basis for anything -- became
    an AttributeError instead of a row.
    """
    if isinstance(value, dict):
        return value.get("value"), value.get("basis")
    return value, None


def _endpoint_projection(definition: dict[str, Any]) -> dict[str, Any]:
    operation = definition.get("operation") or {}
    declared = definition.get("declared") or {}
    style, basis = _interpreted(declared.get("pagination"))
    responses = definition.get("responses") or []
    formats: list[str] = []
    for response in responses:
        for media in response.get("media_types") or ():
            if media not in formats:
                formats.append(media)
    return {
        "method": str(operation.get("method") or "GET"),
        "path": str(operation.get("path") or "/"),
        "summary": operation.get("summary"),
        "pagination_style": style if isinstance(style, str) else None,
        "pagination_basis": basis if isinstance(basis, str) else None,
        "response_formats": formats,
        "updated_at": datetime.now(UTC),
    }


def _write_endpoints(session: Any, row: Any, endpoints: dict[str, dict[str, Any]]) -> None:
    """Replace the endpoint rows with the documents given. Never a merge.

    An import is the whole surface as it was read, so a merge would leave an
    operation the provider dropped standing forever.
    """
    from lab.db.models import Endpoint  # noqa: PLC0415

    existing = {e.endpoint_key: e for e in row.endpoints}
    for key, definition in endpoints.items():
        endpoint = existing.pop(key, None)
        if endpoint is None:
            endpoint = Endpoint(api_id=row.id, endpoint_key=key)
            session.add(endpoint)
        endpoint.definition = definition
        for name, value in _endpoint_projection(definition).items():
            setattr(endpoint, name, value)
    for orphan in existing.values():
        session.delete(orphan)
    session.flush()


def create_api(
    records: Records, record: ApiRecord, *, root: Path | None = None,
    actor_key: str | None = None,
) -> ApiRecord:
    """Add an API to this workspace. Refuses a key the corpus already owns.

    ``root`` is only read to answer that question. An API is a row or a corpus
    entry and never both (0010 §5 step 4), and a key that is both would send
    one person to the file and another to the row while both believed they
    were looking at the same API.
    """
    from sqlalchemy.exc import IntegrityError  # noqa: PLC0415

    from lab.db.audit import CREATED, record_change, resolve_user_id  # noqa: PLC0415
    from lab.db.models import Api  # noqa: PLC0415

    if root is not None and in_corpus(root, record.key):
        raise ApiRecordError(
            f"{record.key!r} is a corpus entry. An API is a corpus entry or a "
            f"workspace record, never both — rename this one."
        )
    try:
        with records.session() as session:
            if _find(session, records.workspace_id, record.key) is not None:
                raise ApiRecordError(f"an API with id {record.key!r} already exists")
            actor = resolve_user_id(session, actor_key)
            row = Api(
                workspace_id=records.workspace_id, api_key=record.key,
                origin=WORKSPACE, spec=record.spec, bench=record.bench,
                created_by_id=actor, updated_by_id=actor,
                updated_at=datetime.now(UTC), **_projection(record.spec),
            )
            session.add(row)
            session.flush()
            _write_endpoints(session, row, record.endpoints)
            record_change(
                session, workspace_id=records.workspace_id, object_type=ENTITY,
                action=CREATED, actor_user_id=actor, actor_key=actor_key,
                object_id=row.id, object_key=record.key,
                after={"origin": WORKSPACE, **_projection(record.spec)},
            )
    except IntegrityError as exc:
        raise ApiRecordError(f"an API with id {record.key!r} already exists") from exc
    return record


def update_api(
    records: Records, record: ApiRecord, *, actor_key: str | None = None
) -> ApiRecord:
    """Replace what a workspace API says. Corpus entries are refused."""
    from lab.db.audit import (  # noqa: PLC0415
        UPDATED,
        changed_fields,
        record_change,
        resolve_user_id,
    )

    with records.session() as session:
        row = _find(session, records.workspace_id, record.key)
        if row is None or row.origin != WORKSPACE:
            raise ApiRecordError(f"no API {record.key!r} in this workspace")
        before = _projection(dict(row.spec or {}))
        row.spec = record.spec
        row.bench = record.bench
        for name, value in _projection(record.spec).items():
            setattr(row, name, value)
        row.updated_at = datetime.now(UTC)
        if record.endpoints:
            _write_endpoints(session, row, record.endpoints)
        actor = resolve_user_id(session, actor_key)
        row.updated_by_id = actor
        session.flush()
        after = _projection(record.spec)
        if changed_fields(before, after):
            record_change(
                session, workspace_id=records.workspace_id, object_type=ENTITY,
                action=UPDATED, actor_user_id=actor, actor_key=actor_key,
                object_id=row.id, object_key=record.key, before=before, after=after,
            )
    return record


def delete_api(
    records: Records, api_key: str, *, actor_key: str | None = None
) -> None:
    """Remove a workspace API and its endpoints. Evidence is not touched.

    The same rule a project follows: a run recorded what was actually sent,
    and deleting the API it was sent to cannot make that un-happen. Those runs
    become unattributed, which the schema already represents.
    """
    from lab.db.audit import DELETED, record_change, resolve_user_id  # noqa: PLC0415

    with records.session() as session:
        row = _find(session, records.workspace_id, api_key)
        if row is None or row.origin != WORKSPACE:
            raise ApiRecordError(f"no API {api_key!r} in this workspace")
        actor = resolve_user_id(session, actor_key)
        record_change(
            session, workspace_id=records.workspace_id, object_type=ENTITY,
            action=DELETED, actor_user_id=actor, actor_key=actor_key,
            object_id=row.id, object_key=api_key,
            before={"origin": WORKSPACE, **_projection(dict(row.spec or {}))},
        )
        session.delete(row)
        session.flush()


# ---------------------------------------------------------------------------
# The directories a workspace had before the flip
# ---------------------------------------------------------------------------


def read_files(root: Path, keys: set[str]) -> LoadedApis:
    """The corpus directories named by ``keys``, as documents.

    ``keys`` is what the caller has decided is the workspace's rather than the
    research corpus's -- see :func:`adopt_files`, which is the only caller and
    reads that decision from ``.gitignore``'s allowlist by way of git.
    """
    import yaml  # noqa: PLC0415

    base = corpus_dir(root)
    if not base.exists():
        return LoadedApis()

    found: list[ApiRecord] = []
    errors: list[str] = []
    for directory in sorted(p for p in base.iterdir() if p.is_dir()):
        if directory.name not in keys:
            continue
        config = directory / "api.yaml"
        if not config.exists():
            continue
        try:
            spec = yaml.safe_load(config.read_text("utf-8"))
            if not isinstance(spec, dict):
                raise ValueError("api.yaml did not parse to a mapping")
        except Exception as exc:
            errors.append(f"{directory.name}: {exc}")
            continue

        endpoints: dict[str, dict[str, Any]] = {}
        endpoints_dir = directory / "endpoints"
        if endpoints_dir.exists():
            for path in sorted(endpoints_dir.glob("*.yaml")):
                try:
                    definition = yaml.safe_load(path.read_text("utf-8"))
                    if not isinstance(definition, dict):
                        raise ValueError("did not parse to a mapping")
                except Exception as exc:
                    errors.append(f"{directory.name}/endpoints/{path.name}: {exc}")
                    continue
                endpoints[definition.get("id") or path.stem] = definition

        bench = None
        bench_path = directory / "bench.yaml"
        if bench_path.exists():
            try:
                bench = yaml.safe_load(bench_path.read_text("utf-8")) or None
            except Exception as exc:
                errors.append(f"{directory.name}/bench.yaml: {exc}")
        found.append(
            ApiRecord(key=directory.name, spec=spec, endpoints=endpoints, bench=bench)
        )
    return LoadedApis(apis=tuple(found), errors=tuple(errors))


def untracked_keys(root: Path) -> set[str]:
    """Corpus directories git is ignoring: the ones the interface wrote.

    The research corpus is an allowlist in ``.gitignore`` (0010, question 1),
    so git already knows which directories are somebody's working notes. Asking
    it is better than a second list here that could disagree with the one CI
    enforces.

    A workspace with no git -- a deployment, a tarball -- gets an empty set,
    and nothing is adopted. That is the right answer there: without the
    allowlist there is no way to tell research material from working notes,
    and adopting the corpus would be the one mistake this whole proposal is
    about.
    """
    import subprocess  # noqa: PLC0415

    base = corpus_dir(root)
    if not base.exists():
        return set()
    present = {p.name for p in base.iterdir() if (p / "api.yaml").exists()}
    try:
        listed = subprocess.run(  # noqa: S603
            ["git", "-C", str(root), "ls-files", "corpus"],  # noqa: S607
            capture_output=True, text=True, timeout=30, check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return set()
    if listed.returncode != 0:
        return set()
    tracked = {
        line.split("/")[1]
        for line in listed.stdout.splitlines()
        if line.startswith("corpus/") and "/" in line[len("corpus/"):]
    }
    return present - tracked


def adopt_files(records: Records, root: Path) -> AdoptionReport:
    """Take the workspace's own corpus directories into rows, once.

    The directories the interface wrote -- the ``diego_s`` and ``case_portal``
    of Proposal 0010 §1, and every one added since -- become workspace APIs.
    The research corpus is left exactly where it is, because git is tracking
    it and :func:`untracked_keys` is what tells the two apart.

    After this the directories are never read again, which is what makes a
    delete in the interface final. They stay on disk: 0010's question 1 chose
    untracked over deleted, and this does not revisit that.
    """
    from lab.db.models import Api  # noqa: PLC0415
    from lab.db.records import adopted, mark_adopted  # noqa: PLC0415

    keys = untracked_keys(root)
    with records.session() as session:
        if adopted(session, records.workspace_id, ENTITY):
            return AdoptionReport()
        loaded = read_files(root, keys)
        count = 0
        for record in loaded.apis:
            row = _find(session, records.workspace_id, record.key)
            if row is None:
                row = Api(workspace_id=records.workspace_id, api_key=record.key)
                session.add(row)
            row.origin = WORKSPACE
            row.spec = record.spec
            row.bench = record.bench
            for name, value in _projection(record.spec).items():
                setattr(row, name, value)
            row.updated_at = datetime.now(UTC)
            session.flush()
            _write_endpoints(session, row, record.endpoints)
            count += 1
        mark_adopted(
            session, records.workspace_id, ENTITY,
            note=f"{count} from {corpus_dir(root)}",
        )
    for error in loaded.errors:
        log.warning("apis: %s was not adopted: %s", root, error)
    return AdoptionReport(adopted=count, errors=loaded.errors)


__all__ = [
    "CORPUS",
    "ENTITY",
    "WORKSPACE",
    "AdoptionReport",
    "ApiRecord",
    "ApiRecordError",
    "LoadedApis",
    "adopt_files",
    "api_keys",
    "corpus_dir",
    "create_api",
    "delete_api",
    "in_corpus",
    "load_api_record",
    "load_apis",
    "origin_of",
    "read_files",
    "untracked_keys",
    "update_api",
]
