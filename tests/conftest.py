from __future__ import annotations

from pathlib import Path

import pytest

from lab.core.artifacts import ArtifactKind, ArtifactLocation, SourceArtifact
from lab.core.claims import Claim, Subject
from lab.core.context import Environment, ValidityContext
from lab.core.evidence import Evidence, EvidenceKind, InteractionRef
from lab.core.predicates import Predicate
from lab.core.store import KnowledgeStore
from lab.runtime.secrets import set_default_resolver

REPO_ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(autouse=True)
def _fresh_secret_resolver():
    """No test inherits another's credential state, cache or providers.

    The resolver is process-wide on purpose -- ``AuthConfig`` is built ad hoc
    from a frozen corpus model in a dozen places, and a per-call resolver would
    make its cache useless. The cost of that choice is paid here.
    """
    set_default_resolver(None)
    yield
    set_default_resolver(None)


@pytest.fixture
def root(tmp_path: Path) -> Path:
    return tmp_path


@pytest.fixture
def store(root: Path) -> KnowledgeStore:
    return KnowledgeStore(root, "demo")


def make_evidence(
    kind: EvidenceKind = EvidenceKind.SPECIFIED,
    *,
    api_id: str = "demo",
    pointer: str = "#/paths",
    note: str | None = None,
    interaction_id: str | None = None,
    experiment_id: str | None = None,
    artifact_id: str = "src_test",
) -> Evidence:
    if interaction_id is not None:
        return Evidence.build(
            api_id=api_id,
            kind=kind,
            extractor="test",
            extractor_version="1",
            interaction=InteractionRef(run_id="run-test", interaction_id=interaction_id),
            experiment_id=experiment_id,
            note=note,
        )
    return Evidence.build(
        api_id=api_id,
        kind=kind,
        extractor="test",
        extractor_version="1",
        artifact_location=ArtifactLocation(artifact_id=artifact_id, pointer=pointer),
        note=note,
    )


def make_claim(
    evidence: Evidence,
    *,
    api_id: str = "demo",
    subject: Subject | None = None,
    predicate: Predicate = Predicate.COLLECTION_PAGINATION_STYLE,
    value: object = "cursor",
    environment: Environment = Environment.PRODUCTION,
    api_version: str | None = None,
) -> Claim:
    return Claim.build(
        api_id=api_id,
        subject=subject or Subject.collection("GET", "/things"),
        predicate=predicate,
        value=value,
        evidence_ids=[evidence.id],
        context=ValidityContext(
            api_id=api_id, environment=environment, api_version=api_version
        ),
        asserter="test",
    )


def make_artifact(root: Path, api_id: str = "demo", data: bytes = b"{}") -> SourceArtifact:
    stored = f"corpus/{api_id}/sources/openapi-test.json"
    target = root / stored
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(data)
    return SourceArtifact.build(
        api_id=api_id,
        kind=ArtifactKind.OPENAPI,
        uri="https://example.invalid/openapi.json",
        data=data,
        media_type="application/json",
        stored_path=stored,
    )
