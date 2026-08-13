"""Claims -- the epistemic atom.

Discovery 01 OQ-01 hypothesises that ``Claim`` is the atomic unit of knowledge.
This module is that hypothesis in executable form, and it is falsifiable: if
representing an API in milestone 1 requires free-text escape hatches, or claims
whose meaning depends on which API produced them, the atom is wrong.

Three properties are enforced structurally rather than by convention:

- **Immutability.** Claims are frozen and content-addressed. There is no code
  path that edits one. Discovery 01 section 28 -- contradicted claims must not
  be overwritten -- is therefore not a rule anyone can forget to follow.
- **No stored belief.** There is no ``confidence`` and no ``resolution`` field.
  Both are pure functions over the claim set, evaluated in a context. A claim
  records that a source said something, not how much we trust it.
- **Closed vocabulary.** ``predicate`` is an enum, and predicates with closed
  value spaces are validated against them.
"""

from __future__ import annotations

from datetime import UTC, datetime
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from lab.core.context import ValidityContext
from lab.core.ids import content_id
from lab.core.predicates import CLOSED_VALUE_SPACES, Predicate


class SubjectType(StrEnum):
    API = "api"
    OPERATION = "operation"
    COLLECTION = "collection"
    FIELD = "field"
    PARAMETER = "parameter"


class Subject(BaseModel):
    """What a claim is about.

    ``ref`` uses a canonical textual form so that a subject derived from
    OpenAPI and the same subject derived from a live response are equal
    objects. The constructors below are the only supported way to build one.
    """

    model_config = ConfigDict(frozen=True)

    type: SubjectType
    ref: str

    # -- constructors ------------------------------------------------------

    @staticmethod
    def api(api_id: str) -> Subject:
        return Subject(type=SubjectType.API, ref=api_id)

    @staticmethod
    def operation(method: str, path: str) -> Subject:
        return Subject(type=SubjectType.OPERATION, ref=_op_ref(method, path))

    @staticmethod
    def collection(method: str, path: str) -> Subject:
        return Subject(type=SubjectType.COLLECTION, ref=_op_ref(method, path))

    @staticmethod
    def field(method: str, path: str, record_path: str) -> Subject:
        return Subject(type=SubjectType.FIELD, ref=f"{_op_ref(method, path)}::{record_path}")

    @staticmethod
    def parameter(method: str, path: str, name: str) -> Subject:
        return Subject(type=SubjectType.PARAMETER, ref=f"{_op_ref(method, path)}::?{name}")

    # -- accessors ---------------------------------------------------------

    @property
    def operation_ref(self) -> str:
        """The operation this subject belongs to, for grouping in reports."""
        return self.ref.split("::", 1)[0]

    @property
    def local_ref(self) -> str:
        """The part after the operation, e.g. ``$.results[].name`` or ``?limit``."""
        parts = self.ref.split("::", 1)
        return parts[1] if len(parts) == 2 else ""

    def __str__(self) -> str:  # pragma: no cover - display only
        return self.ref


def _op_ref(method: str, path: str) -> str:
    return f"{method.upper()} {path}"


class Claim(BaseModel):
    """An assertion that some source, at some location, said something.

    A claim is *not* a belief. Two contradictory claims coexist happily; making
    sense of them is the resolver's job, and it does that without writing
    anything back here.
    """

    model_config = ConfigDict(frozen=True)

    id: str
    api_id: str
    subject: Subject
    predicate: Predicate
    value: Any
    #: Evidence supporting *this* assertion. Usually one item. More than one
    #: when the assertion is only established by combining observations -- for
    #: example filter boundary inclusivity, which requires two requests.
    evidence_ids: tuple[str, ...]
    context: ValidityContext
    #: Claims this one was computed from, for derived claims. Discovery 01
    #: section 24 ``dependencies``.
    derived_from: tuple[str, ...] = ()
    #: What produced the claim -- an extractor name or an experiment id.
    asserter: str
    asserted_at: datetime = Field(default_factory=lambda: datetime.now(UTC))

    @field_validator("value")
    @classmethod
    def _value_is_serialisable(cls, v: Any) -> Any:
        if isinstance(v, (str, int, float, bool, type(None), list, dict)):
            return v
        if isinstance(v, StrEnum):
            return str(v)
        raise TypeError(f"claim value must be JSON-serialisable, got {type(v).__name__}")

    @model_validator(mode="after")
    def _value_in_closed_space(self) -> Claim:
        space = CLOSED_VALUE_SPACES.get(self.predicate)
        if space is not None:
            allowed = {str(m) for m in space}
            if str(self.value) not in allowed:
                raise ValueError(
                    f"{self.predicate} has a closed value space; {self.value!r} is not in "
                    f"{sorted(allowed)}. Widening it requires a vocabulary change "
                    f"(see lab.core.predicates.VOCABULARY_CHANGELOG)."
                )
        return self

    @staticmethod
    def build(
        *,
        api_id: str,
        subject: Subject,
        predicate: Predicate,
        value: Any,
        evidence_ids: tuple[str, ...] | list[str],
        context: ValidityContext,
        asserter: str,
        derived_from: tuple[str, ...] | list[str] = (),
        asserted_at: datetime | None = None,
    ) -> Claim:
        if not evidence_ids:
            raise ValueError("a claim with no evidence is an opinion; refusing to store it")
        ev = tuple(sorted(evidence_ids))
        df = tuple(sorted(derived_from))
        if isinstance(value, StrEnum):
            value = str(value)
        identity = {
            "api_id": api_id,
            "subject": subject.model_dump(mode="json"),
            "predicate": str(predicate),
            "value": value,
            "evidence_ids": list(ev),
            "derived_from": list(df),
            "context": context.model_dump(mode="json"),
        }
        return Claim(
            id=content_id("clm", identity),
            api_id=api_id,
            subject=subject,
            predicate=predicate,
            value=value,
            evidence_ids=ev,
            context=context,
            derived_from=df,
            asserter=asserter,
            asserted_at=asserted_at or datetime.now(UTC),
        )

    @property
    def key(self) -> tuple[str, str]:
        """Grouping key for resolution: everything except the asserted value."""
        return (self.subject.ref, str(self.predicate))
