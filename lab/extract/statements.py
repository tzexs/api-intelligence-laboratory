"""Human-transcribed statements from documentation, providers and customers.

Mission section 1 requires that documented behaviour and customer/provider
information stay distinguishable from specification and runtime observation.
Discovery 01 sections 31 and 32 add that a customer statement is *evidence
about* a claim, never an override, and that "the provider says X" and "runtime
demonstrates X" mean different things.

Prose is not machine-readable, and mission section 9 places its interpretation
in the eventual AI layer rather than in milestone 1. So the transcription step
is done by a person: each entry names the exact claim, quotes the sentence that
supports it, and cites the URL it came from. The quote and URL are the
provenance, and they are what a reader checks when they ask "why do we believe
this?".

This is also the path Tier C customer knowledge will take, so the shape is
worth getting right now rather than inventing a second mechanism later.
"""

from __future__ import annotations

from typing import Any

import yaml

from lab.core.claims import Subject
from lab.core.context import ValidityContext
from lab.core.evidence import EvidenceKind
from lab.core.predicates import Predicate
from lab.extract.base import Emitter, ExtractionResult

EXTRACTOR = "statements"
EXTRACTOR_VERSION = "v0"

#: Only these kinds may be asserted by a human transcription. Notably absent:
#: OBSERVED and EXPERIMENTAL. A person writing down what they think they saw is
#: not a runtime observation, and allowing it here would let anyone hand-wave
#: past the evidence bars that gates IN-3, IN-4 and IN-5 exist to enforce.
ALLOWED_KINDS: frozenset[EvidenceKind] = frozenset(
    {
        EvidenceKind.DOCUMENTED,
        EvidenceKind.PROVIDER_PROVIDED,
        EvidenceKind.CUSTOMER_PROVIDED,
    }
)


def _subject_from(spec: dict[str, Any], api_id: str) -> Subject:
    kind = str(spec.get("kind", "")).lower()
    match kind:
        case "api":
            return Subject.api(api_id)
        case "operation":
            return Subject.operation(spec["method"], spec["path"])
        case "collection":
            return Subject.collection(spec["method"], spec["path"])
        case "field":
            return Subject.field(spec["method"], spec["path"], spec["record_path"])
        case "parameter":
            return Subject.parameter(spec["method"], spec["path"], spec["name"])
        case _:
            raise ValueError(f"unknown subject kind {kind!r}")


def extract(
    *,
    data: bytes,
    api_id: str,
    artifact_id: str,
    context: ValidityContext,
) -> ExtractionResult:
    """Turn a ``statements.yaml`` document into claims."""
    raw = yaml.safe_load(data.decode("utf-8")) or {}
    entries = raw.get("statements") or []

    em = Emitter(
        api_id=api_id,
        context=context,
        extractor=EXTRACTOR,
        extractor_version=EXTRACTOR_VERSION,
        default_kind=EvidenceKind.DOCUMENTED,
        artifact_id=artifact_id,
    )

    for index, entry in enumerate(entries):
        if not isinstance(entry, dict):
            em.skip(f"statement {index}: not a mapping")
            continue
        try:
            kind = EvidenceKind(str(entry.get("kind", "documented")))
        except ValueError:
            em.skip(f"statement {index}: unknown evidence kind {entry.get('kind')!r}")
            continue
        if kind not in ALLOWED_KINDS:
            em.skip(
                f"statement {index}: {kind} cannot be asserted by transcription; "
                f"runtime authority requires a recorded interaction"
            )
            continue

        quote = str(entry.get("quote", "")).strip()
        source_url = str(entry.get("source_url", "")).strip()
        if not quote or not source_url:
            em.skip(
                f"statement {index}: refused -- every statement must carry a quote and a "
                f"source_url, or it is an assertion without provenance"
            )
            continue

        try:
            subject = _subject_from(entry["subject"], api_id)
            predicate = Predicate(str(entry["predicate"]))
        except (KeyError, ValueError) as exc:
            em.skip(f"statement {index}: {exc}")
            continue

        em.emit(
            subject=subject,
            predicate=predicate,
            value=entry["value"],
            pointer=f"#/statements/{index}",
            kind=kind,
            note=f'{source_url} -- "{quote}"',
        )

    return em.result
