"""Source artifacts.

Discovery 01 section 19: a source artifact is preserved independently of the
claims extracted from it, so that "why do we believe this?" can be answered
without the original evidence having been consumed by the answer.

An artifact is content-addressed by the sha256 of its bytes. Re-fetching an
unchanged document therefore produces the same artifact id, and a changed
document produces a new one -- which is what turns periodic re-fetching into
free longitudinal evidence about contract evolution (Proposal 0001 section 4.2).
"""

from __future__ import annotations

import gzip
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path

from pydantic import BaseModel, ConfigDict

from lab.core.context import Environment
from lab.core.ids import sha256_bytes


class ArtifactKind(StrEnum):
    """What kind of source an artifact is.

    These are the source types the mission requires be kept distinguishable:
    documented behaviour, machine-readable specification, customer/provider
    information. Runtime observation is not here -- it is an Interaction, which
    lives in ``runs/`` because it is a record of an event rather than a
    document that was fetched.
    """

    OPENAPI = "openapi"
    POSTMAN = "postman"
    DOCUMENTATION = "documentation"
    CUSTOMER_STATEMENT = "customer_statement"
    PROVIDER_STATEMENT = "provider_statement"
    EXAMPLE_RESPONSE = "example_response"


class SourceArtifact(BaseModel):
    """An immutable, content-addressed snapshot of something a source said."""

    model_config = ConfigDict(frozen=True)

    id: str
    api_id: str
    kind: ArtifactKind
    uri: str
    sha256: str
    media_type: str
    byte_length: int
    fetched_at: datetime
    environment: Environment = Environment.PRODUCTION
    #: Path of the stored bytes, relative to the repository root.
    stored_path: str
    #: Whether the stored file is gzipped. Large specifications (GitHub's is
    #: ~13 MB) are compressed on disk so the repository stays usable, but
    #: ``sha256`` is always of the *original* bytes, so the artifact id does
    #: not depend on how we chose to store it.
    compressed: bool = False
    #: Provider-declared version, when the source states one (e.g. OpenAPI
    #: ``info.version``). Distinct from the artifact id, which is ours.
    declared_version: str | None = None

    @staticmethod
    def build(
        *,
        api_id: str,
        kind: ArtifactKind,
        uri: str,
        data: bytes,
        media_type: str,
        stored_path: str,
        environment: Environment = Environment.PRODUCTION,
        declared_version: str | None = None,
        fetched_at: datetime | None = None,
        compressed: bool = False,
    ) -> SourceArtifact:
        digest = sha256_bytes(data)
        return SourceArtifact(
            id=f"src_{digest[:32]}",
            api_id=api_id,
            kind=kind,
            uri=uri,
            sha256=digest,
            media_type=media_type,
            byte_length=len(data),
            fetched_at=fetched_at or datetime.now(UTC),
            environment=environment,
            stored_path=stored_path,
            declared_version=declared_version,
            compressed=compressed,
        )

    def read(self, root: Path) -> bytes:
        """The original bytes, decompressing transparently."""
        raw = (root / self.stored_path).read_bytes()
        if self.compressed:
            return gzip.decompress(raw)
        return raw

    def verify(self, root: Path) -> bool:
        """Re-hash the stored bytes and confirm they still match this record."""
        path = root / self.stored_path
        if not path.exists():
            return False
        try:
            return sha256_bytes(self.read(root)) == self.sha256
        except OSError:  # pragma: no cover - unreadable file
            return False


class ArtifactLocation(BaseModel):
    """Where inside an artifact a piece of evidence was found.

    For OpenAPI this is a JSON Pointer. For documentation it is a section
    heading or anchor. It is a free string on purpose: it addresses a position
    in someone else's document, so we do not control its vocabulary. It is
    never interpreted -- only displayed and used for traceability.
    """

    model_config = ConfigDict(frozen=True)

    artifact_id: str
    pointer: str
