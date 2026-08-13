"""Observed response shape -> claims.

Discovery 01 section 7 insists that structural schema, observed schema and
semantic interpretation stay separate. This module produces the middle one:
what fields *actually appeared*, with what types, how often, and whether they
were ever null or ever missing.

The distinction between null and absent is tracked deliberately (mission
section 18, "null vs absent"): a field that is present-and-null and a field
that is simply not there fail an ingestion in different ways, and a shape
inferred from a single response cannot tell them apart at all.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from lab.core.claims import Subject
from lab.core.context import ValidityContext
from lab.core.evidence import EvidenceKind, InteractionRef
from lab.core.paths import ROOT, child, element
from lab.core.predicates import FieldType, Predicate, SemanticRole
from lab.extract.base import Emitter, ExtractionResult
from lab.extract.heuristics import HEURISTICS_VERSION, role_from_name
from lab.runtime.ratelimit import RATE_LIMIT_HEADERS
from lab.runtime.recorder import Interaction

EXTRACTOR = "responses"
EXTRACTOR_VERSION = "v0"

#: Minimum records before "this field was never null" is worth claiming. Below
#: this, absence of nulls is absence of evidence.
MIN_SAMPLE_FOR_NEGATIVE = 5


def detect_type(value: Any) -> FieldType:
    """Classify one observed JSON value.

    ``bool`` is checked before ``int`` because in Python ``True`` is an
    ``int``; getting this wrong would type every boolean flag as an integer.
    """
    if value is None:
        return FieldType.NULL
    if isinstance(value, bool):
        return FieldType.BOOLEAN
    if isinstance(value, int):
        return FieldType.INTEGER
    if isinstance(value, float):
        return FieldType.NUMBER
    if isinstance(value, dict):
        return FieldType.OBJECT
    if isinstance(value, list):
        return FieldType.ARRAY
    if isinstance(value, str):
        return FieldType.TIMESTAMP if parse_timestamp(value) is not None else FieldType.STRING
    return FieldType.UNKNOWN


def parse_timestamp(value: str) -> datetime | None:
    """Parse an ISO-8601-ish instant, or return ``None``.

    Deliberately narrow. Epoch integers are *not* treated as timestamps: an
    integer that happens to fall in a plausible epoch range is far more often
    an id or a count, and a false positive here would nominate a nonsense
    watermark.
    """
    if len(value) < 8 or not value[0].isdigit():
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None


def timestamp_precision(value: str) -> str:
    """Describe an observed timestamp's precision and timezone handling.

    Mission section 18 lists timestamp precision and timezone differences among
    the edge cases that break incremental synchronisation. Vocabulary v0 has no
    predicate for either, so this is carried as an evidence note and surfaced in
    reports -- and whether it *needs* a predicate is one of the questions the
    corpus is meant to answer, not one to pre-empt.
    """
    frac = ""
    if "." in value:
        tail = value.split(".", 1)[1]
        digits = "".join(c for c in tail if c.isdigit())
        frac = {0: "second", 3: "millisecond", 6: "microsecond"}.get(
            len(digits), f"{len(digits)}-digit-fraction"
        )
    else:
        frac = "second"
    if value.endswith("Z"):
        tz = "utc-z"
    elif "+" in value[10:] or "-" in value[10:]:
        tz = "explicit-offset"
    else:
        tz = "naive-no-timezone"
    return f"{frac}/{tz}"


@dataclass
class PathStats:
    """Everything observed about one normalised record path."""

    types: Counter[str] = field(default_factory=Counter)
    present: int = 0
    null_count: int = 0
    samples: list[Any] = field(default_factory=list)
    timestamp_formats: Counter[str] = field(default_factory=Counter)

    @property
    def observed_type(self) -> FieldType:
        non_null = [t for t in self.types if t != FieldType.NULL.value]
        if not non_null:
            return FieldType.NULL
        if len(set(non_null)) > 1:
            return FieldType.MIXED
        return FieldType(non_null[0])


@dataclass
class ObservedShape:
    """Accumulates the shape of many responses to the same operation."""

    paths: dict[str, PathStats] = field(default_factory=lambda: defaultdict(PathStats))
    #: How many object containers were seen at each path, so a field's
    #: *absence* can be distinguished from its presence-with-null.
    containers: Counter[str] = field(default_factory=Counter)
    documents: int = 0

    def observe(self, body: Any) -> None:
        self.documents += 1
        self._walk(body, ROOT)

    def _walk(self, value: Any, path: str, depth: int = 0) -> None:
        if depth > 20:
            return
        stats = self.paths[path]
        stats.present += 1
        vtype = detect_type(value)
        stats.types[vtype.value] += 1
        if value is None:
            stats.null_count += 1
        if vtype is FieldType.TIMESTAMP and isinstance(value, str):
            stats.timestamp_formats[timestamp_precision(value)] += 1
        if len(stats.samples) < 200 and not isinstance(value, (dict, list)):
            stats.samples.append(value)

        if isinstance(value, dict):
            self.containers[path] += 1
            for key, sub in value.items():
                self._walk(sub, child(path, str(key)), depth + 1)
        elif isinstance(value, list):
            for item in value:
                self._walk(item, element(path), depth + 1)

    def always_present(self, path: str) -> bool | None:
        """Whether the field appeared in every container that could hold it."""
        parent = _parent_of(path)
        total = self.containers.get(parent, 0)
        if total == 0:
            return None
        return self.paths[path].present >= total


def _parent_of(path: str) -> str:
    if "." not in path:
        return ROOT
    return path.rsplit(".", 1)[0]


def extract(
    *,
    interactions: list[Interaction],
    method: str,
    path: str,
    api_id: str,
    context: ValidityContext,
    experiment_id: str | None = None,
) -> ExtractionResult:
    """Emit observed-shape claims from successful responses to one operation."""
    result = ExtractionResult()
    successes = [
        i
        for i in interactions
        if i.response is not None
        and 200 <= i.response.status < 300
        and i.response.json_body is not None
    ]
    failures = [i for i in interactions if i.response is not None and i.response.status >= 400]

    # -- reachability and errors ------------------------------------------
    for interaction in interactions[:1] if interactions else []:
        em = _emitter(api_id, context, interaction, experiment_id)
        if interaction.response is not None:
            em.emit(
                subject=Subject.operation(method, path),
                predicate=Predicate.OPERATION_REACHABLE,
                value=200 <= interaction.response.status < 300,
                note=f"HTTP {interaction.response.status} from {interaction.request.url}",
            )
        elif interaction.transport_error:
            em.emit(
                subject=Subject.operation(method, path),
                predicate=Predicate.OPERATION_REACHABLE,
                value=False,
                note=f"transport failure: {interaction.transport_error}",
            )
        result.extend(em.result)

    # -- error taxonomy ----------------------------------------------------
    seen_statuses: set[int] = set()
    for interaction in failures:
        assert interaction.response is not None
        status = interaction.response.status
        if status in seen_statuses:
            continue
        seen_statuses.add(status)
        em = _emitter(api_id, context, interaction, experiment_id)
        body = interaction.response.json_body
        shape = sorted(body.keys())[:8] if isinstance(body, dict) else type(body).__name__
        em.emit(
            subject=Subject.operation(method, path),
            predicate=Predicate.ERROR_TAXONOMY,
            value={
                "status": status,
                "structured": isinstance(body, dict),
                "keys": shape if isinstance(shape, list) else [],
                "retry_after_present": "retry-after" in interaction.response.headers,
            },
            note=f"HTTP {status}; body keys {shape}",
        )
        result.extend(em.result)

    # -- rate limit signalling --------------------------------------------
    for interaction in interactions:
        if interaction.response is None:
            continue
        signals = sorted(
            k for k in interaction.response.headers if k.lower() in RATE_LIMIT_HEADERS
        )
        if not signals:
            continue
        em = _emitter(api_id, context, interaction, experiment_id)
        em.emit(
            subject=Subject.api(api_id),
            predicate=Predicate.RATELIMIT_SIGNAL,
            value=signals,
            note=(
                "headers present: "
                + ", ".join(f"{k}={interaction.response.headers[k]}" for k in signals)
                + " -- signalling mechanism only; no limit value is inferred from this"
            ),
        )
        result.extend(em.result)
        break

    if not successes:
        return result

    # -- observed shape ----------------------------------------------------
    shape = ObservedShape()
    for interaction in successes:
        assert interaction.response is not None
        shape.observe(interaction.response.json_body)

    anchor = successes[0]
    em = _emitter(api_id, context, anchor, experiment_id)
    n = shape.documents

    for record_path in sorted(shape.paths):
        if record_path == ROOT:
            continue
        stats = shape.paths[record_path]
        subject = Subject.field(method, path, record_path)
        name = record_path.rsplit(".", 1)[-1].replace("[]", "")

        always = shape.always_present(record_path)
        em.emit(
            subject=subject,
            predicate=Predicate.FIELD_EXISTS,
            value=True,
            note=(
                f"observed {stats.present} time(s) across {n} response(s); "
                f"always present in its container: {always}"
            ),
        )

        observed_type = stats.observed_type
        type_note = f"observed types {dict(stats.types)} over {stats.present} occurrence(s)"
        if stats.timestamp_formats:
            type_note += f"; timestamp precision/timezone {dict(stats.timestamp_formats)}"
        em.emit(
            subject=subject,
            predicate=Predicate.FIELD_TYPE,
            value=observed_type,
            note=type_note,
        )

        if stats.null_count:
            em.emit(
                subject=subject,
                predicate=Predicate.FIELD_NULLABLE,
                value=True,
                note=f"null observed {stats.null_count}/{stats.present} times",
            )
        elif stats.present >= MIN_SAMPLE_FOR_NEGATIVE and always:
            em.emit(
                subject=subject,
                predicate=Predicate.FIELD_NULLABLE,
                value=False,
                note=(
                    f"never null and never absent across {stats.present} occurrence(s); "
                    f"this is a bounded observation, not a guarantee"
                ),
            )

        guessed = role_from_name(name)
        if guessed is not None:
            em.emit(
                subject=subject,
                predicate=Predicate.FIELD_SEMANTIC_ROLE,
                value=guessed,
                kind=EvidenceKind.INFERRED,
                note=(
                    f"nominated by naming heuristic {HEURISTICS_VERSION} from observed field "
                    f"name {name!r}; requires validation"
                ),
            )

        # Uniqueness is real evidence about identifier-ness, and it is derived
        # rather than guessed: it is computed from the observed values, not
        # from what the field is called.
        if (
            guessed is SemanticRole.IDENTIFIER
            and stats.present >= MIN_SAMPLE_FOR_NEGATIVE
            and stats.samples
            and len(set(map(str, stats.samples))) == len(stats.samples)
            and observed_type in (FieldType.STRING, FieldType.INTEGER)
        ):
            em.emit(
                subject=subject,
                predicate=Predicate.FIELD_SEMANTIC_ROLE,
                value=SemanticRole.IDENTIFIER,
                kind=EvidenceKind.DERIVED,
                note=(
                    f"values were unique across {len(stats.samples)} observed records "
                    f"(computed, not inferred from the name)"
                ),
            )

    result.extend(em.result)
    return result


def _emitter(
    api_id: str,
    context: ValidityContext,
    interaction: Interaction,
    experiment_id: str | None,
) -> Emitter:
    return Emitter(
        api_id=api_id,
        context=context,
        extractor=EXTRACTOR,
        extractor_version=EXTRACTOR_VERSION,
        default_kind=EvidenceKind.OBSERVED,
        interaction=InteractionRef(
            run_id=interaction.run_id, interaction_id=interaction.id
        ),
        experiment_id=experiment_id,
    )
