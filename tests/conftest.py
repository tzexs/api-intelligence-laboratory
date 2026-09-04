from __future__ import annotations

import os
import tempfile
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

#: Environment variables that silently redirect the whole suite somewhere real.
#:
#: `engine_for` prefers `LAB_DATABASE_URL` over the SQLite file beside the
#: workspace, so a developer who has one exported — which anybody working on
#: migrations does — runs every test against a shared PostgreSQL instead of a
#: temporary file. It does not fail; it passes differently, and leaves rows
#: behind. The same is true of Redis and of a configured bucket.
#:
#: The opt-in variables the integration tests use are deliberately different
#: names (`LAB_TEST_POSTGRES_URL`, `LAB_TEST_REDIS_URL`, `LAB_TEST_S3_ENDPOINT`),
#: so clearing these cannot switch those off.
REDIRECTING_ENVIRONMENT = (
    "LAB_DATABASE_URL",
    "REDIS_URL",
    "LAB_REDIS_URL",
    "LAB_S3_BUCKET",
    "LAB_S3_PREFIX",
    "LAB_S3_ENDPOINT_URL",
)

#: Where the import-time application lives while the suite runs.
#:
#: `lab.workbench.app` builds an application at import, for `uvicorn
#: lab.workbench.app:app`, over `LAB_WORKBENCH_ROOT` or else the working
#: directory. Importing it from a test therefore booted an application over
#: the repository root — and settled a `workbench.db` there, beside the
#: sources, which nobody asked for and .gitignore hid. Now that settling
#: refuses a file from before the migrations, that stray file would fail the
#: whole collection. Set at import rather than in a fixture because collection
#: imports the test modules before any fixture runs.
_IMPORT_ROOT = tempfile.TemporaryDirectory(prefix="lab-import-root-")
_PREVIOUS_IMPORT_ROOT = os.environ.get("LAB_WORKBENCH_ROOT")
os.environ["LAB_WORKBENCH_ROOT"] = _IMPORT_ROOT.name


@pytest.fixture(autouse=True, scope="session")
def _hermetic_environment():
    """Nothing in this suite talks to a service somebody configured elsewhere."""
    saved = {name: os.environ.pop(name, None) for name in REDIRECTING_ENVIRONMENT}
    yield
    for name, value in saved.items():
        if value is not None:
            os.environ[name] = value
    if _PREVIOUS_IMPORT_ROOT is None:
        os.environ.pop("LAB_WORKBENCH_ROOT", None)
    else:
        os.environ["LAB_WORKBENCH_ROOT"] = _PREVIOUS_IMPORT_ROOT
    _IMPORT_ROOT.cleanup()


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
