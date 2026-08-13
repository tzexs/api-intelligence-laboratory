"""Evidence.

Discovery 01 section 26: evidence must preserve enough context to reproduce or
inspect the reasoning. Here that means every piece of evidence points at
something immutable and re-readable -- a content-addressed artifact, or a
recorded interaction in an immutable run directory -- never at a paraphrase.
"""

from __future__ import annotations

from datetime import UTC, datetime
from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field

from lab.core.artifacts import ArtifactLocation
from lab.core.ids import content_id


class EvidenceKind(StrEnum):
    """How a piece of knowledge was established.

    Discovery 01 section 21 proposes six: documented, customer_provided,
    provider_provided, observed, derived, inferred. Two are added here, each
    forced by a requirement in the mission brief rather than by taste:

    ``SPECIFIED`` -- mission section 1 requires that "documented behavior" and
    "machine-readable specification" stay distinguishable. Collapsing an
    OpenAPI assertion into ``documented`` would erase exactly the comparison
    the laboratory exists to make.

    ``EXPERIMENTAL`` -- mission section 6 requires distinguishing "field
    exists" from "field is usable as a watermark". A passive observation that
    ``updated_at`` is present is categorically weaker than a controlled
    experiment that could have falsified the hypothesis and did not. Without
    this kind, the decisive sub-claim of X-02 is indistinguishable from an
    incidental sighting.
    """

    SPECIFIED = "specified"
    DOCUMENTED = "documented"
    OBSERVED = "observed"
    EXPERIMENTAL = "experimental"
    CUSTOMER_PROVIDED = "customer_provided"
    PROVIDER_PROVIDED = "provider_provided"
    DERIVED = "derived"
    INFERRED = "inferred"


#: Kinds that require a real interaction to have taken place. Used to reject
#: evidence that claims runtime authority without a recorded interaction.
RUNTIME_KINDS = frozenset({EvidenceKind.OBSERVED, EvidenceKind.EXPERIMENTAL})

#: Kinds no deterministic mechanism can produce. Mission section 9: AI output
#: must never become operational truth directly. Nothing in milestone 1 emits
#: this kind; the gate machinery already refuses to satisfy any requirement on
#: it alone, so an AI layer can be added later without weakening any gate.
NON_AUTHORITATIVE_KINDS = frozenset({EvidenceKind.INFERRED})


class InteractionRef(BaseModel):
    """Pointer to a recorded HTTP interaction inside an immutable run."""

    model_config = ConfigDict(frozen=True)

    run_id: str
    interaction_id: str


class Evidence(BaseModel):
    """One traceable reason to believe something.

    Identity excludes ``observed_at``: an evidence record is identified by what
    it points at and how it was extracted, not by when it was written. That is
    what makes deterministic extraction idempotent across reruns, while runtime
    evidence stays unique because each interaction id is unique.
    """

    model_config = ConfigDict(frozen=True)

    id: str
    api_id: str
    kind: EvidenceKind
    #: At least one of these locates the evidence. ``artifact_location`` and
    #: ``interaction`` are mutually exclusive -- a piece of evidence comes from
    #: a document or from a request, never both. ``experiment_id`` may
    #: accompany an interaction, and usually does: it says which hypothesis the
    #: request was testing, which is what separates an experimental result from
    #: an incidental sighting.
    artifact_location: ArtifactLocation | None = None
    interaction: InteractionRef | None = None
    experiment_id: str | None = None
    #: Which code produced this evidence, and at what version. A parser change
    #: therefore produces visibly different evidence rather than silently
    #: different conclusions.
    extractor: str
    extractor_version: str
    observed_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    #: Human-readable statement of what was actually seen at that location.
    note: str | None = None

    @staticmethod
    def build(
        *,
        api_id: str,
        kind: EvidenceKind,
        extractor: str,
        extractor_version: str,
        artifact_location: ArtifactLocation | None = None,
        interaction: InteractionRef | None = None,
        experiment_id: str | None = None,
        note: str | None = None,
        observed_at: datetime | None = None,
    ) -> Evidence:
        if artifact_location is None and interaction is None and experiment_id is None:
            raise ValueError(
                "evidence needs an anchor: artifact_location, interaction, or experiment_id"
            )
        if artifact_location is not None and interaction is not None:
            raise ValueError(
                "evidence cannot come from both a document and a request; use two records"
            )
        if kind in RUNTIME_KINDS and interaction is None and experiment_id is None:
            raise ValueError(f"{kind} evidence requires an interaction or experiment anchor")

        identity = {
            "api_id": api_id,
            "kind": str(kind),
            "artifact_location": artifact_location.model_dump(mode="json")
            if artifact_location
            else None,
            "interaction": interaction.model_dump(mode="json") if interaction else None,
            "experiment_id": experiment_id,
            "extractor": extractor,
            "extractor_version": extractor_version,
            "note": note,
        }
        return Evidence(
            id=content_id("evd", identity),
            api_id=api_id,
            kind=kind,
            artifact_location=artifact_location,
            interaction=interaction,
            experiment_id=experiment_id,
            extractor=extractor,
            extractor_version=extractor_version,
            observed_at=observed_at or datetime.now(UTC),
            note=note,
        )
