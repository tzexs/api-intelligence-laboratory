"""The closed predicate vocabulary.

Proposal 0001 section 0.1: a subject/predicate/value triple with a free-string
predicate space *is* a universal API ontology, arrived at by accident. So the
vocabulary is closed and versioned here, in code.

Adding a predicate requires a real API that cannot be represented without it,
and the addition is recorded in VOCABULARY_CHANGELOG. Predicate churn per newly
added API is a research output, not an implementation detail: if it decays
toward zero across a behaviourally diverse corpus, the API Knowledge Model is
small and closable and we can say so with evidence.
"""

from __future__ import annotations

from enum import StrEnum

VOCABULARY_VERSION = "v0"


class Predicate(StrEnum):
    """The 17 predicates of vocabulary v0."""

    # --- Operations -------------------------------------------------------
    # Discovery 01 section 39: "what the source says" and "what we believe"
    # must not be the same object. These two predicates are the smallest
    # possible expression of that distinction.
    OPERATION_EXISTS = "operation.exists"
    OPERATION_REACHABLE = "operation.reachable"

    # --- Authentication ---------------------------------------------------
    AUTH_SCHEME_REQUIRED = "auth.scheme_required"
    AUTH_CREDENTIAL_LOCATION = "auth.credential_location"

    # --- Fields -----------------------------------------------------------
    FIELD_EXISTS = "field.exists"
    FIELD_TYPE = "field.type"
    FIELD_NULLABLE = "field.nullable"
    # Deliberately a *candidate* role. Whether a role is usable for an
    # ingestion capability is never a claim -- it is a gate result.
    FIELD_SEMANTIC_ROLE = "field.semantic_role"

    # --- Filtering and ordering -------------------------------------------
    FILTER_SUPPORTED = "filter.supported"
    FILTER_BOUNDARY_INCLUSIVE = "filter.boundary_inclusive"
    ORDERING_GUARANTEED = "ordering.guaranteed"

    # --- Collections / pagination -----------------------------------------
    COLLECTION_PAGINATION_STYLE = "collection.pagination_style"
    COLLECTION_PAGINATION_TERMINATION = "collection.pagination_termination"
    COLLECTION_MAX_PAGE_SIZE = "collection.max_page_size"

    # --- Operational ------------------------------------------------------
    RATELIMIT_SIGNAL = "ratelimit.signal"
    ERROR_TAXONOMY = "error.taxonomy"
    DELETION_OBSERVABILITY = "deletion.observability"


# Recorded additions to the vocabulary. Each entry must name the API that could
# not be represented without it. An empty tail means v0 has held so far.
VOCABULARY_CHANGELOG: list[dict[str, str]] = [
    {
        "version": "v0",
        "date": "2026-08-11",
        "change": "Initial 17 predicates",
        "forced_by": "Proposal 0001 section 3.3 -- pre-corpus, therefore a hypothesis",
    },
]


class SemanticRole(StrEnum):
    """Candidate roles for FIELD_SEMANTIC_ROLE.

    Discovery 01 section 11 identifies the three-level distinction that is
    likely the most important design principle of the whole product:

        field exists
            != field represents modification time
                != field is usable as an incremental watermark

    The first is FIELD_EXISTS. The second is FIELD_SEMANTIC_ROLE with value
    MODIFICATION_TIME. The third is not representable as a claim at all -- it
    is the ``incremental_sync`` capability gate. The type system enforces the
    distinction so it cannot be collapsed by convention drift.
    """

    IDENTIFIER = "identifier"
    MODIFICATION_TIME = "modification_time"
    CREATION_TIME = "creation_time"
    SOFT_DELETE_FLAG = "soft_delete_flag"
    CURSOR = "cursor"


class PaginationStyle(StrEnum):
    """Values for COLLECTION_PAGINATION_STYLE."""

    NONE = "none"
    PAGE_NUMBER = "page_number"
    OFFSET = "offset"
    CURSOR = "cursor"
    CONTINUATION_TOKEN = "continuation_token"
    NEXT_URL = "next_url"
    LINK_HEADER = "link_header"
    UNKNOWN = "unknown"


class FieldType(StrEnum):
    """Values for FIELD_TYPE.

    ``TIMESTAMP`` is deliberately separate from ``STRING`` even though it is
    carried as one on the wire: the whole incremental-sync question turns on
    whether a value is a usable instant, and collapsing it into ``string``
    would hide that at exactly the point it matters.

    ``MIXED`` records genuine type drift across observed records -- mission
    section 18's "type drift" -- rather than silently picking the first type
    seen.
    """

    STRING = "string"
    TIMESTAMP = "timestamp"
    INTEGER = "integer"
    NUMBER = "number"
    BOOLEAN = "boolean"
    OBJECT = "object"
    ARRAY = "array"
    NULL = "null"
    MIXED = "mixed"
    UNKNOWN = "unknown"


class DeletionObservability(StrEnum):
    """Values for DELETION_OBSERVABILITY.

    Discovery 01 section 12: the *absence* of a deletion mechanism is itself
    important knowledge. NOT_OBSERVABLE is a positive finding, distinct from
    having no claim at all.
    """

    HARD_DELETE_UNOBSERVABLE = "hard_delete_unobservable"
    SOFT_DELETE_FLAG = "soft_delete_flag"
    DELETED_TIMESTAMP = "deleted_timestamp"
    TOMBSTONE_RECORD = "tombstone_record"
    DELETION_FEED = "deletion_feed"
    WEBHOOK = "webhook"
    NOT_OBSERVABLE = "not_observable"


#: Predicates whose value space is closed. Used by validation so a typo in a
#: value cannot quietly widen the vocabulary through the back door.
CLOSED_VALUE_SPACES: dict[Predicate, type[StrEnum]] = {
    Predicate.FIELD_SEMANTIC_ROLE: SemanticRole,
    Predicate.FIELD_TYPE: FieldType,
    Predicate.COLLECTION_PAGINATION_STYLE: PaginationStyle,
    Predicate.DELETION_OBSERVABILITY: DeletionObservability,
}
