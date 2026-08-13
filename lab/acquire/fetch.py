"""Artifact acquisition: snapshot, hash, store.

Proposal 0001 section 4.2: contract evolution cannot be studied retroactively.
The clock starts when snapshotting starts, so acquisition is cheap, idempotent,
and worth running on APIs we have no immediate plans to study.

Re-fetching an unchanged document is a no-op -- same bytes, same sha256, same
artifact id, nothing written. Re-fetching a *changed* one produces a second
artifact alongside the first, never replacing it. The pair is then free
longitudinal evidence about how the provider's own description drifted.
"""

from __future__ import annotations

import gzip
import shutil
from dataclasses import dataclass
from pathlib import Path

import httpx

from lab.acquire.registry import ApiSpec, SourceSpec
from lab.core.artifacts import ArtifactKind, SourceArtifact
from lab.core.ids import sha256_bytes
from lab.core.store import KnowledgeStore
from lab.runtime.client import USER_AGENT

#: Where acquired bytes live, content-addressed, outside the knowledge store.
SOURCES_DIR = "sources"

#: Artifacts larger than this are gzipped on disk. GitHub's OpenAPI description
#: is ~13 MB; committing it raw would make the repository unpleasant to clone
#: for no research benefit. ``mtime=0`` keeps compression deterministic, so an
#: unchanged source still produces an unchanged file.
COMPRESS_ABOVE_BYTES = 1024 * 1024


@dataclass(frozen=True)
class Acquisition:
    artifact: SourceArtifact
    fetched: bool  # False when the bytes were already present unchanged
    error: str | None = None


def _stored_path(api_id: str, kind: ArtifactKind, digest: str, suffix: str) -> str:
    return f"corpus/{api_id}/{SOURCES_DIR}/{kind}-{digest[:16]}{suffix}"


def _suffix_for(media_type: str, uri: str) -> str:
    if "json" in media_type or uri.endswith(".json"):
        return ".json"
    if "yaml" in media_type or uri.endswith((".yaml", ".yml")):
        return ".yaml"
    if "html" in media_type:
        return ".html"
    return ".txt"


def acquire_source(
    *,
    root: Path,
    spec: ApiSpec,
    source: SourceSpec,
    store: KnowledgeStore,
    client: httpx.Client | None = None,
) -> Acquisition:
    """Fetch or read one source and record it as an artifact."""
    compressed = False
    if source.local:
        path = (root / "corpus" / spec.id / source.uri).resolve()
        if not path.is_relative_to(root.resolve()):
            raise ValueError(
                f"{spec.id}: local source {source.uri!r} resolves outside the repository"
            )
        if not path.exists():
            raise FileNotFoundError(f"{spec.id}: local source {source.uri} not found at {path}")
        data = path.read_bytes()
        media_type = source.media_type or "application/yaml"
        stored_path = str(path.relative_to(root.resolve()))
    else:
        owned = client is None
        client = client or httpx.Client(
            timeout=60.0, headers={"User-Agent": USER_AGENT}, follow_redirects=True
        )
        try:
            response = client.get(source.uri)
            response.raise_for_status()
            data = response.content
            media_type = source.media_type or response.headers.get(
                "content-type", "application/octet-stream"
            ).split(";")[0]
        except httpx.HTTPError as exc:
            raise RuntimeError(f"{spec.id}: could not acquire {source.uri}: {exc}") from exc
        finally:
            if owned:
                client.close()

        digest = sha256_bytes(data)
        suffix = _suffix_for(media_type, source.uri)
        compressed = len(data) > COMPRESS_ABOVE_BYTES
        if compressed:
            suffix += ".gz"
        stored_path = _stored_path(spec.id, source.kind, digest, suffix)
        target = root / stored_path
        target.parent.mkdir(parents=True, exist_ok=True)
        if not target.exists():
            target.write_bytes(gzip.compress(data, mtime=0) if compressed else data)

    declared_version = _declared_version(source.kind, data)
    artifact = SourceArtifact.build(
        api_id=spec.id,
        kind=source.kind,
        uri=source.uri,
        data=data,
        media_type=media_type,
        stored_path=stored_path,
        environment=spec.environment,
        declared_version=declared_version,
        compressed=compressed,
    )
    already = store.artifacts.get(artifact.id) is not None
    store.add_artifact(artifact)
    return Acquisition(artifact=artifact, fetched=not already)


def _declared_version(kind: ArtifactKind, data: bytes) -> str | None:
    """Read the version the source declares about itself, if it declares one."""
    if kind is not ArtifactKind.OPENAPI:
        return None
    try:
        from lab.extract.openapi import OpenAPIDocument

        return OpenAPIDocument.parse(data).version
    except (ValueError, UnicodeDecodeError):
        return None


def acquire_all(
    *, root: Path, spec: ApiSpec, store: KnowledgeStore
) -> list[Acquisition]:
    """Acquire every declared source for one API."""
    out: list[Acquisition] = []
    with httpx.Client(
        timeout=60.0, headers={"User-Agent": USER_AGENT}, follow_redirects=True
    ) as client:
        for source in spec.sources:
            out.append(
                acquire_source(
                    root=root, spec=spec, source=source, store=store, client=client
                )
            )
    return out


def prune_orphan_sources(root: Path, api_id: str, store: KnowledgeStore) -> list[str]:
    """Report stored files no artifact references. Never deletes.

    Deleting acquired bytes would destroy the only copy of evidence some claim
    depends on, so this reports and stops. Removal is a human decision.
    """
    base = root / "corpus" / api_id / SOURCES_DIR
    if not base.exists():
        return []
    referenced = {a.stored_path for a in store.artifacts}
    return sorted(
        str(p.relative_to(root)) for p in base.iterdir()
        if p.is_file() and str(p.relative_to(root)) not in referenced
    )


def copy_local_artifact(root: Path, source_path: Path, api_id: str, kind: ArtifactKind) -> str:
    """Place a local file into the content-addressed source directory."""
    data = source_path.read_bytes()
    digest = sha256_bytes(data)
    stored = _stored_path(api_id, kind, digest, source_path.suffix or ".txt")
    target = root / stored
    target.parent.mkdir(parents=True, exist_ok=True)
    if not target.exists():
        shutil.copyfile(source_path, target)
    return stored
