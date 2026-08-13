"""End-to-end: acquisition, extraction, determinism, and the real corpus."""

from __future__ import annotations

import gzip
from pathlib import Path

import pytest

from lab.acquire.fetch import COMPRESS_ABOVE_BYTES, acquire_source
from lab.acquire.registry import SourceSpec, load_corpus
from lab.core.artifacts import ArtifactKind
from lab.core.store import KnowledgeStore
from lab.extract.pipeline import extract_static
from tests.conftest import REPO_ROOT


@pytest.fixture
def demo(tmp_path: Path):
    """A minimal corpus on disk, with a local OpenAPI source."""
    api_dir = tmp_path / "corpus" / "demo"
    api_dir.mkdir(parents=True)
    (api_dir / "api.yaml").write_text(
        """
id: demo
provider: Demo
name: Demo API
tier: A
base_url: https://api.example.com
allowed_hosts: ["api.example.com"]
sources:
  - kind: openapi
    uri: spec.json
    local: true
    media_type: application/json
  - kind: documentation
    uri: statements.yaml
    local: true
collections:
  - id: things
    path: /things
    url: https://api.example.com/things
""",
        encoding="utf-8",
    )
    (api_dir / "spec.json").write_text(
        """
{"openapi":"3.0.3","info":{"title":"Demo","version":"1.0.0"},
 "paths":{"/things":{"get":{"description":"List things.","responses":{"200":{"content":
 {"application/json":{"schema":{"type":"array","items":{"type":"object","properties":
 {"id":{"type":"string","description":"Unique identifier for the thing."},
  "updated_at":{"type":"string","format":"date-time"}}}}}}}}}}}}
""",
        encoding="utf-8",
    )
    (api_dir / "statements.yaml").write_text(
        """
statements:
  - subject: {kind: collection, method: GET, path: "/things"}
    predicate: collection.pagination_style
    value: cursor
    kind: documented
    source_url: https://example.invalid/docs
    quote: "Use the cursor parameter to page."
""",
        encoding="utf-8",
    )
    return tmp_path, load_corpus(tmp_path)["demo"]


def test_local_source_is_acquired_and_verifiable(demo):
    root, spec = demo
    store = KnowledgeStore(root, spec.id)
    result = acquire_source(root=root, spec=spec, source=spec.sources[0], store=store)
    assert result.artifact.declared_version == "1.0.0"
    assert result.artifact.verify(root)
    assert store.verify() == []


def test_reacquiring_unchanged_bytes_produces_no_new_artifact(demo):
    root, spec = demo
    store = KnowledgeStore(root, spec.id)
    first = acquire_source(root=root, spec=spec, source=spec.sources[0], store=store)
    second = acquire_source(root=root, spec=spec, source=spec.sources[0], store=store)
    assert first.artifact.id == second.artifact.id
    assert len(store.artifacts) == 1


def test_a_changed_source_creates_a_second_artifact_and_keeps_the_first(demo):
    """Contract evolution becomes visible instead of overwriting history."""
    root, spec = demo
    store = KnowledgeStore(root, spec.id)
    original = acquire_source(root=root, spec=spec, source=spec.sources[0], store=store)

    path = root / "corpus" / "demo" / "spec.json"
    path.write_text(path.read_text().replace('"1.0.0"', '"1.1.0"'), encoding="utf-8")
    changed = acquire_source(root=root, spec=spec, source=spec.sources[0], store=store)

    assert changed.artifact.id != original.artifact.id
    assert len(store.artifacts) == 2


def test_extraction_is_idempotent_and_byte_stable(demo):
    root, spec = demo
    store = KnowledgeStore(root, spec.id)
    for source in spec.sources:
        acquire_source(root=root, spec=spec, source=source, store=store)

    extract_static(root=root, spec=spec, store=store)
    store.commit()
    first = (root / "knowledge" / "demo" / "claims.jsonl").read_text()

    reloaded = KnowledgeStore(root, spec.id)
    extract_static(root=root, spec=spec, store=reloaded)
    reloaded.commit()
    second = (root / "knowledge" / "demo" / "claims.jsonl").read_text()

    assert first == second, "re-running a deterministic extractor must change nothing"


def test_a_clean_rebuild_reproduces_exactly_the_same_static_claims(demo):
    root, spec = demo
    store = KnowledgeStore(root, spec.id)
    for source in spec.sources:
        acquire_source(root=root, spec=spec, source=source, store=store)
    original = {c.id for c in extract_static(root=root, spec=spec, store=store).claims}

    fresh = KnowledgeStore(root, "demo-rebuild")
    for artifact in store.artifacts:
        fresh.add_artifact(artifact)
    rebuilt = {c.id for c in extract_static(root=root, spec=spec, store=fresh).claims}

    assert original == rebuilt


def test_large_artifacts_are_stored_compressed_but_hashed_uncompressed(tmp_path: Path):
    """The artifact id must not depend on how we chose to store the bytes."""
    import httpx

    from lab.acquire.registry import ApiSpec

    payload = b'{"openapi":"3.0.0","paths":{}, "pad":"' + b"x" * (COMPRESS_ABOVE_BYTES + 10) + b'"}'
    spec = ApiSpec(
        id="big",
        provider="Big",
        name="Big",
        tier="A",
        base_url="https://api.example.com",
        allowed_hosts=("api.example.com",),
    )
    store = KnowledgeStore(tmp_path, "big")
    client = httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(200, content=payload)))
    result = acquire_source(
        root=tmp_path,
        spec=spec,
        source=SourceSpec(kind=ArtifactKind.OPENAPI, uri="https://api.example.com/openapi.json"),
        store=store,
        client=client,
    )
    artifact = result.artifact
    assert artifact.compressed
    assert artifact.stored_path.endswith(".gz")
    assert artifact.byte_length == len(payload)
    assert artifact.read(tmp_path) == payload
    assert artifact.verify(tmp_path)
    assert gzip.decompress((tmp_path / artifact.stored_path).read_bytes()) == payload


def test_a_local_source_cannot_escape_the_repository(demo):
    root, spec = demo
    store = KnowledgeStore(root, spec.id)
    with pytest.raises(ValueError, match="outside the repository"):
        acquire_source(
            root=root,
            spec=spec,
            source=SourceSpec(kind=ArtifactKind.OPENAPI, uri="../../../../etc/hosts", local=True),
            store=store,
        )


# -- the repository's own corpus and stored knowledge ------------------------


def test_committed_knowledge_is_internally_consistent():
    """Every stored claim traces to evidence, and every artifact still hashes."""
    corpus = load_corpus(REPO_ROOT)
    for spec in corpus.values():
        store = KnowledgeStore(REPO_ROOT, spec.id)
        if len(store.claims) == 0:
            continue
        assert store.verify() == [], f"{spec.id} knowledge store is inconsistent"


def test_every_corpus_api_declares_its_coverage():
    for spec in load_corpus(REPO_ROOT).values():
        assert spec.coverage, f"{spec.id} declares no behavioural coverage"
