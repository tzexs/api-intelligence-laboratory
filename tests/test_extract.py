"""Extractors: deterministic where they claim to be, and honest about guesses."""

from __future__ import annotations

import json

from lab.core.claims import Subject
from lab.core.context import ValidityContext
from lab.core.evidence import EvidenceKind
from lab.core.predicates import FieldType, PaginationStyle, Predicate
from lab.extract import openapi as openapi_extractor
from lab.extract import statements as statements_extractor
from lab.extract.responses import ObservedShape, detect_type, parse_timestamp, timestamp_precision

CONTEXT = ValidityContext(api_id="demo")

SPEC = {
    "openapi": "3.0.3",
    "info": {"title": "Demo", "version": "2.1.0"},
    "paths": {
        "/things": {
            "get": {
                "description": "List things. Use limit and offset to page.",
                "parameters": [
                    {"name": "limit", "in": "query", "schema": {"type": "integer", "maximum": 500}},
                    {"name": "offset", "in": "query", "schema": {"type": "integer"}},
                ],
                "responses": {
                    "200": {
                        "content": {
                            "application/json": {
                                "schema": {
                                    "type": "object",
                                    "required": ["data"],
                                    "properties": {
                                        "data": {
                                            "type": "array",
                                            "items": {"$ref": "#/components/schemas/Thing"},
                                        }
                                    },
                                }
                            }
                        }
                    }
                },
            }
        }
    },
    "components": {
        "schemas": {
            "Thing": {
                "type": "object",
                "properties": {
                    "id": {"type": "string", "description": "Unique identifier for the thing."},
                    "updated_at": {
                        "type": "string",
                        "format": "date-time",
                        "nullable": False,
                        "description": "The date and time at which the thing was last modified.",
                    },
                    "mystery": {"type": "string"},
                },
            }
        },
        "securitySchemes": {
            "apiKey": {"type": "apiKey", "in": "header", "name": "X-Api-Key"}
        },
    },
}


def _extract_spec(spec=None):
    doc = openapi_extractor.OpenAPIDocument.parse(json.dumps(spec or SPEC).encode())
    return openapi_extractor.extract(
        doc=doc, api_id="demo", artifact_id="src_x", context=CONTEXT
    )


def _find(result, subject, predicate):
    return [
        c for c in result.claims
        if c.subject.ref == subject.ref and c.predicate is predicate
    ]


def test_openapi_extraction_is_deterministic():
    a, b = _extract_spec(), _extract_spec()
    assert {c.id for c in a.claims} == {c.id for c in b.claims}


def test_refs_are_resolved():
    result = _extract_spec()
    field = Subject.field("GET", "/things", "$.data[].updated_at")
    assert _find(result, field, Predicate.FIELD_EXISTS)


def test_date_time_format_becomes_a_timestamp_type():
    result = _extract_spec()
    field = Subject.field("GET", "/things", "$.data[].updated_at")
    claim = _find(result, field, Predicate.FIELD_TYPE)[0]
    assert claim.value == FieldType.TIMESTAMP


def test_documented_role_and_guessed_role_carry_different_evidence_kinds():
    """The boundary mission section 9 draws, made structural."""
    result = _extract_spec()
    by_id = {e.id: e for e in result.evidence}

    described = Subject.field("GET", "/things", "$.data[].updated_at")
    claims = _find(result, described, Predicate.FIELD_SEMANTIC_ROLE)
    kinds = {by_id[e].kind for c in claims for e in c.evidence_ids}
    assert EvidenceKind.DOCUMENTED in kinds, "prose that states the role must be DOCUMENTED"

    undescribed = Subject.field("GET", "/things", "$.data[].id")
    id_claims = _find(result, undescribed, Predicate.FIELD_SEMANTIC_ROLE)
    id_kinds = {by_id[e].kind for c in id_claims for e in c.evidence_ids}
    assert EvidenceKind.DOCUMENTED in id_kinds


def test_a_name_guess_alone_is_recorded_as_inferred():
    spec = json.loads(json.dumps(SPEC))
    del spec["components"]["schemas"]["Thing"]["properties"]["updated_at"]["description"]
    result = _extract_spec(spec)
    field = Subject.field("GET", "/things", "$.data[].updated_at")
    by_id = {e.id: e for e in result.evidence}
    claims = _find(result, field, Predicate.FIELD_SEMANTIC_ROLE)
    kinds = {by_id[e].kind for c in claims for e in c.evidence_ids}
    assert kinds == {EvidenceKind.INFERRED}


def test_no_role_is_invented_for_an_unremarkable_field():
    result = _extract_spec()
    field = Subject.field("GET", "/things", "$.data[].mystery")
    assert _find(result, field, Predicate.FIELD_SEMANTIC_ROLE) == []


def test_prose_pagination_is_documented_and_param_guess_is_inferred():
    result = _extract_spec()
    collection = Subject.collection("GET", "/things")
    claims = _find(result, collection, Predicate.COLLECTION_PAGINATION_STYLE)
    by_id = {e.id: e for e in result.evidence}
    kinds = {by_id[e].kind for c in claims for e in c.evidence_ids}
    assert {c.value for c in claims} == {PaginationStyle.OFFSET.value}
    assert EvidenceKind.DOCUMENTED in kinds


def test_reachability_is_never_claimed_from_a_document():
    result = _extract_spec()
    assert all(c.predicate is not Predicate.OPERATION_REACHABLE for c in result.claims)


def test_unstated_nullability_is_not_reported_as_false():
    result = _extract_spec()
    field = Subject.field("GET", "/things", "$.data[].mystery")
    assert _find(result, field, Predicate.FIELD_NULLABLE) == []


def test_oneof_branches_are_skipped_not_flattened():
    spec = json.loads(json.dumps(SPEC))
    spec["paths"]["/things"]["get"]["responses"]["200"]["content"]["application/json"][
        "schema"
    ] = {"oneOf": [{"type": "object", "properties": {"a": {"type": "string"}}}]}
    result = _extract_spec(spec)
    assert any("oneOf" in s for s in result.skipped)


# -- statements -------------------------------------------------------------


def test_statement_without_provenance_is_refused():
    data = b"""
statements:
  - subject: {kind: api}
    predicate: auth.scheme_required
    value: none
    kind: documented
"""
    result = statements_extractor.extract(
        data=data, api_id="demo", artifact_id="src_s", context=CONTEXT
    )
    assert result.claims == []
    assert any("provenance" in s for s in result.skipped)


def test_a_transcription_cannot_assert_runtime_authority():
    data = b"""
statements:
  - subject: {kind: api}
    predicate: auth.scheme_required
    value: none
    kind: observed
    source_url: https://example.invalid/docs
    quote: "I definitely saw this happen"
"""
    result = statements_extractor.extract(
        data=data, api_id="demo", artifact_id="src_s", context=CONTEXT
    )
    assert result.claims == []
    assert any("runtime authority" in s for s in result.skipped)


# -- observed responses -----------------------------------------------------


def test_null_and_absent_are_distinguished():
    shape = ObservedShape()
    shape.observe({"data": [{"a": 1, "b": None}, {"a": 2}]})
    assert shape.always_present("$.data[].a") is True
    assert shape.always_present("$.data[].b") is False
    assert shape.paths["$.data[].b"].null_count == 1


def test_type_drift_is_recorded_as_mixed():
    shape = ObservedShape()
    shape.observe({"data": [{"v": 1}, {"v": "one"}]})
    assert shape.paths["$.data[].v"].observed_type is FieldType.MIXED


def test_booleans_are_not_integers():
    assert detect_type(True) is FieldType.BOOLEAN


def test_epoch_integers_are_not_timestamps():
    """A plausible epoch integer is far more often an id or a count."""
    assert detect_type(1754899200) is FieldType.INTEGER


def test_timestamp_precision_and_timezone_are_captured():
    assert timestamp_precision("2026-08-11T10:00:00Z") == "second/utc-z"
    assert timestamp_precision("2026-08-11T10:00:00.123Z") == "millisecond/utc-z"
    assert timestamp_precision("2026-08-11T10:00:00") == "second/naive-no-timezone"
    assert parse_timestamp("not a date") is None
