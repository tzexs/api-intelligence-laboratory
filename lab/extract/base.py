"""Shared machinery for extractors.

Every extractor produces the same thing: evidence anchored to something
immutable, and claims citing that evidence. The emitter enforces the pairing so
no extractor can produce a claim without recording where it came from.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from lab.core.artifacts import ArtifactLocation
from lab.core.claims import Claim, Subject
from lab.core.context import ValidityContext
from lab.core.evidence import Evidence, EvidenceKind, InteractionRef
from lab.core.predicates import Predicate
from lab.core.store import KnowledgeStore


@dataclass
class ExtractionResult:
    evidence: list[Evidence] = field(default_factory=list)
    claims: list[Claim] = field(default_factory=list)
    #: Things the extractor could not interpret. Surfaced in reports rather
    #: than swallowed -- an unparsed construct is a known unknown.
    skipped: list[str] = field(default_factory=list)

    def extend(self, other: ExtractionResult) -> ExtractionResult:
        self.evidence.extend(other.evidence)
        self.claims.extend(other.claims)
        self.skipped.extend(other.skipped)
        return self

    def commit_to(self, store: KnowledgeStore) -> ExtractionResult:
        for ev in self.evidence:
            store.add_evidence(ev)
        for claim in self.claims:
            store.add_claim(claim)
        return self

    def __len__(self) -> int:
        return len(self.claims)


class Emitter:
    """Builds evidence/claim pairs for one extractor run over one source."""

    def __init__(
        self,
        *,
        api_id: str,
        context: ValidityContext,
        extractor: str,
        extractor_version: str,
        default_kind: EvidenceKind,
        artifact_id: str | None = None,
        interaction: InteractionRef | None = None,
        experiment_id: str | None = None,
    ) -> None:
        self.api_id = api_id
        self.context = context
        self.extractor = extractor
        self.extractor_version = extractor_version
        self.default_kind = default_kind
        self.artifact_id = artifact_id
        self.interaction = interaction
        self.experiment_id = experiment_id
        self.result = ExtractionResult()

    def emit(
        self,
        *,
        subject: Subject,
        predicate: Predicate,
        value: Any,
        pointer: str | None = None,
        note: str | None = None,
        kind: EvidenceKind | None = None,
        derived_from: tuple[str, ...] = (),
        extra_evidence: list[Evidence] | None = None,
    ) -> Claim:
        kind = kind or self.default_kind

        anchor: dict[str, Any] = {}
        if self.artifact_id is not None and pointer is not None:
            anchor["artifact_location"] = ArtifactLocation(
                artifact_id=self.artifact_id, pointer=pointer
            )
        elif self.interaction is not None:
            anchor["interaction"] = self.interaction
            # Carried alongside the interaction: says which hypothesis this
            # request was testing, which is what makes it experimental
            # evidence rather than an incidental sighting.
            anchor["experiment_id"] = self.experiment_id
        elif self.experiment_id is not None:
            anchor["experiment_id"] = self.experiment_id
        else:
            raise ValueError(
                "emitter has no anchor: give it an artifact_id plus pointer, an "
                "interaction, or an experiment_id"
            )

        evidence = Evidence.build(
            api_id=self.api_id,
            kind=kind,
            extractor=self.extractor,
            extractor_version=self.extractor_version,
            note=note,
            **anchor,
        )
        self.result.evidence.append(evidence)

        evidence_ids = [evidence.id]
        for extra in extra_evidence or []:
            self.result.evidence.append(extra)
            evidence_ids.append(extra.id)

        claim = Claim.build(
            api_id=self.api_id,
            subject=subject,
            predicate=predicate,
            value=value,
            evidence_ids=evidence_ids,
            context=self.context,
            asserter=f"{self.extractor}@{self.extractor_version}",
            derived_from=derived_from,
        )
        self.result.claims.append(claim)
        return claim

    def skip(self, reason: str) -> None:
        self.result.skipped.append(reason)
