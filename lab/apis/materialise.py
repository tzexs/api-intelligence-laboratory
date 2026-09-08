"""Writing a workspace API back out as a directory, so the runner keeps one way to read one.

Proposal 0010 §3, decided there and built here. ``lab`` and ``bench`` read the
corpus from disk in a dozen modules -- ``lab/acquire/``, ``lab/extract/``,
``lab/experiments/``, ``lab/bench/`` -- and a customer's API being a row means
either those gain a read path they do not have, or a row is turned into the
shape they already read at the edge. The second is much smaller and is what
this is: **the runner keeps one way to read an API, and the conversion happens
once, here.**

It is the inverse of ``bench db sync``, and deliberately so. The row carries
the document the importer would have written (Proposal 0012's rule, applied to
an API by 0013 step 4), so writing it out is a YAML dump rather than a
reconstruction -- there is no second opinion about what an ``api.yaml`` means,
because nothing here interprets one.

**The directory is a cache, not a copy of the record.** It lives under the
system temporary directory, keyed by workspace and API, and is rewritten
whenever the row is newer than what was written. Deleting it at any moment
costs a rewrite and loses nothing, which is the property that makes it safe
for a deployment with an ephemeral filesystem.

**Nothing is materialised into the workspace.** Writing into ``corpus/`` would
put a workspace API back where 0010 §1 found it -- beside the research
material, indistinguishable from it, and one ``git add -f`` from being
committed.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import tempfile
from pathlib import Path

import yaml

from lab.apis.registry import ApiRecord, ApiRecordError, load_api_record
from lab.db.records import Records

log = logging.getLogger("lab.apis")

HEADER = """\
# Written from the database. NOT the record, and not tracked by anything.
#
# This API is rows in a workspace (Proposal 0013 step 4). The runner reads a
# directory, so the row is written out as one immediately before it runs, and
# this copy is rewritten whenever the row changes. Editing it changes nothing:
# the next materialisation overwrites it, and the interface is where the
# record is edited.
"""

EXPORT_HEADER = """\
# EXPORT ONLY. The database is the record (Proposal 0013); this file is what
# it said when `bench export` ran, and nothing reads it back.
#
# Editing it changes nothing. Importing it is not offered, deliberately: an
# export that could be re-imported is a backup, and a backup invites somebody
# to edit one and load it, which is the editable record again by another name
# (Proposal 0010, question 3).
"""


def cache_root() -> Path:
    """Where materialised APIs go. Overridable, and temporary by default."""
    configured = os.environ.get("LAB_MATERIALISE_ROOT")
    if configured:
        return Path(configured)
    return Path(tempfile.gettempdir()) / "forge-api-materialised"


def workspace_root(records: Records) -> Path:
    """One directory per workspace, so two of them cannot share a cache entry.

    Keyed by the *database* as well as the workspace id, and that is not
    belt-and-braces: the id is only unique within one database, every
    workspace numbered 1 is a different workspace in a different one, and the
    cache lives in a shared temporary directory. Keying by the id alone had
    two workspaces reading each other's API definitions -- which is a tenancy
    bug on a deployment and a mystery in a test suite.

    The URL is hashed rather than used, because it can carry a password.
    """
    fingerprint = hashlib.sha256(
        str(records.engine.url).encode("utf-8")
    ).hexdigest()[:16]
    return cache_root() / f"{fingerprint}-{records.workspace_id}"


def _digest(record: ApiRecord) -> str:
    """What was written, as a content hash. Cheap, and exact.

    A timestamp would need the row's ``updated_at`` to be trustworthy across
    two processes and a clock; the bytes are their own answer.
    """
    payload = json.dumps(
        {"spec": record.spec, "endpoints": record.endpoints},
        sort_keys=True, default=str,
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def _dump(document: dict, header: str = HEADER) -> str:
    return header + yaml.safe_dump(
        document, sort_keys=False, allow_unicode=True, default_flow_style=False,
        width=100,
    )


def _link_sources(key: str, workspace_root: Path, api_dir: Path) -> None:
    """Bring the acquisition artefacts along, when a workspace has some.

    An uploaded specification is written content-addressed under
    ``corpus/<key>/sources/`` and named from ``api.yaml`` by a path relative to
    the API's own directory, so ``lab acquire`` can resolve it. Those bytes are
    evidence -- what was actually read -- and they stay in the workspace where
    every other acquisition artefact is, until object storage takes the whole
    evidence tree (Proposal 0013 §6, step 6). Materialising copies them in so
    the relative path in the document still resolves.

    A workspace with no ``sources`` directory for this key has nothing to
    bring: a document fetched from a URL is named by that URL and re-read from
    it, which is the common case.
    """
    import shutil  # noqa: PLC0415

    source = workspace_root / "corpus" / key / "sources"
    if not source.exists():
        return
    target = api_dir / "sources"
    if target.exists():
        shutil.rmtree(target, ignore_errors=True)
    shutil.copytree(source, target)


def write_record(
    record: ApiRecord, into: Path, *, sources_from: Path | None = None,
    header: str = HEADER, stamped: bool = True,
) -> Path:
    """Write one API's documents under ``into`` as ``corpus/<key>/``.

    Returns the *root* the loader wants -- ``into`` -- rather than the API
    directory, because :func:`lab.bench.registry.load_bench_api` takes a
    workspace root and finds ``corpus/`` itself. Handing back the thing the
    caller passes to the loader is what keeps the seam one line at each site.

    ``header`` and ``stamped`` are for ``bench export``, which writes the same
    documents for a person to read rather than for a loader to run: it wants
    the export wording and no digest file, because a stamp in an export
    directory is a cache detail leaking into something somebody will open.
    """
    api_dir = into / "corpus" / record.key
    stamp = api_dir / ".materialised"
    digest = _digest(record)
    if stamped and stamp.exists() and stamp.read_text("utf-8").strip() == digest:
        return into

    # Endpoints that left the API must not survive as files. Removing the
    # directory rather than the rows it no longer matches keeps that impossible
    # to get subtly wrong.
    endpoints_dir = api_dir / "endpoints"
    if endpoints_dir.exists():
        for path in endpoints_dir.glob("*.yaml"):
            path.unlink()

    _write(api_dir / "api.yaml", _dump(record.spec, header))
    if sources_from is not None:
        _link_sources(record.key, sources_from, api_dir)
    for key, definition in sorted(record.endpoints.items()):
        _write(endpoints_dir / f"{key}.yaml", _dump(definition, header))
    if record.bench:
        _write(api_dir / "bench.yaml", _dump(record.bench, header))
    if stamped:
        _write(stamp, digest)
    return into


def materialise(
    records: Records, api_key: str, *, sources_from: Path | None = None
) -> Path:
    """This workspace API as a directory a loader can read. Returns the root.

    Raises :class:`~lab.apis.registry.ApiRecordError` when the key is not a
    workspace API, which is the caller's signal to read the corpus instead.
    """
    return write_record(
        load_api_record(records, api_key), workspace_root(records),
        sources_from=sources_from,
    )


def materialised(
    records: Records, api_key: str, *, sources_from: Path | None = None
) -> Path | None:
    """The same, or ``None`` when this key is not a workspace API.

    The form the resolution sites want: they have a key and no idea which kind
    it is, and a refusal is not an error there -- it means "read the corpus".
    """
    try:
        return materialise(records, api_key, sources_from=sources_from)
    except ApiRecordError:
        return None


def forget(records: Records, api_key: str) -> None:
    """Drop the cached directory for one API. Never touches the row.

    Called when an API is deleted or renamed, so the next reader does not find
    a directory describing something that no longer exists. Failure is
    swallowed: the cache is a cache, and a stale directory nobody asks for
    costs nothing.
    """
    import shutil  # noqa: PLC0415

    api_dir = workspace_root(records) / "corpus" / api_key
    if api_dir.exists():
        shutil.rmtree(api_dir, ignore_errors=True)


__all__ = [
    "EXPORT_HEADER",
    "HEADER",
    "cache_root",
    "forget",
    "materialise",
    "materialised",
    "workspace_root",
    "write_record",
]
