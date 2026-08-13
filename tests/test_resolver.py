"""Resolution, confidence and contradiction handling."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from lab.core.claims import Subject
from lab.core.context import ResolutionContext
from lab.core.evidence import EvidenceKind
from lab.core.predicates import PaginationStyle, Predicate
from lab.resolve.confidence import Confidence, assess, authority
from lab.resolve.conflicts import Classification, compare_sources
from lab.resolve.resolver import ResolutionStatus, resolve
from tests.conftest import make_claim, make_evidence

SUBJECT = Subject.collection("GET", "/things")


def _resolve(pairs, **ctx):
    claims, evidence = [], {}
    for kind, value, *rest in pairs:
        interaction = f"i-{kind}-{value}"
        ev = (
            make_evidence(kind, interaction_id=interaction, experiment_id="X-01")
            if kind in (EvidenceKind.OBSERVED, EvidenceKind.EXPERIMENTAL)
            else make_evidence(kind, pointer=f"#/{kind}/{value}")
        )
        evidence[ev.id] = ev
        claim = make_claim(ev, value=value)
        if rest:
            claim = claim.model_copy(update={"asserted_at": rest[0]})
        claims.append(claim)
    return resolve(claims, evidence, ResolutionContext(api_id="demo", **ctx))


def test_discovery01_experiment_4_all_three_sources_retained():
    """docs say offset, runtime shows cursor, customer says cursor."""
    view = _resolve(
        [
            (EvidenceKind.DOCUMENTED, PaginationStyle.OFFSET),
            (EvidenceKind.OBSERVED, PaginationStyle.CURSOR),
            (EvidenceKind.CUSTOMER_PROVIDED, PaginationStyle.CURSOR),
        ]
    )
    res = view.get(SUBJECT, Predicate.COLLECTION_PAGINATION_STYLE)
    assert res.value == "cursor"
    assert {g.value for g in res.groups} == {"cursor", "offset"}
    losing = next(g for g in res.groups if g.value == "offset")
    assert losing.status is ResolutionStatus.CONTRADICTED
    assert compare_sources(view)[0].classification is Classification.CONTRADICTION


def test_a_contradiction_never_removes_a_claim():
    view = _resolve(
        [
            (EvidenceKind.DOCUMENTED, PaginationStyle.OFFSET),
            (EvidenceKind.OBSERVED, PaginationStyle.CURSOR),
        ]
    )
    res = view.get(SUBJECT, Predicate.COLLECTION_PAGINATION_STYLE)
    assert sum(len(g.claims) for g in res.groups) == 2


def test_equal_strength_disagreement_is_disputed_not_silently_broken():
    view = _resolve(
        [
            (EvidenceKind.DOCUMENTED, PaginationStyle.OFFSET),
            (EvidenceKind.DOCUMENTED, PaginationStyle.PAGE_NUMBER),
        ]
    )
    res = view.get(SUBJECT, Predicate.COLLECTION_PAGINATION_STYLE)
    assert res.status is ResolutionStatus.DISPUTED
    assert res.value is None


def test_as_of_reconstructs_earlier_belief():
    """Discovery 01 section 30 without any schema support for it."""
    old = datetime.now(UTC) - timedelta(days=10)
    view_then = _resolve(
        [
            (EvidenceKind.DOCUMENTED, PaginationStyle.OFFSET, old),
            (EvidenceKind.OBSERVED, PaginationStyle.CURSOR, datetime.now(UTC)),
        ],
        as_of=datetime.now(UTC) - timedelta(days=5),
    )
    res = view_then.get(SUBJECT, Predicate.COLLECTION_PAGINATION_STYLE)
    assert res.value == "offset", "the runtime observation had not happened yet"


def test_observation_does_not_establish_meaning():
    """The load-bearing asymmetry: seeing a field says nothing about its role."""
    assert authority(Predicate.FIELD_EXISTS, EvidenceKind.OBSERVED) == 5
    assert authority(Predicate.FIELD_SEMANTIC_ROLE, EvidenceKind.OBSERVED) == 2
    assert authority(Predicate.FIELD_SEMANTIC_ROLE, EvidenceKind.EXPERIMENTAL) == 5


def test_inferred_evidence_alone_never_rises_above_very_low():
    result = assess(Predicate.FIELD_SEMANTIC_ROLE, [EvidenceKind.INFERRED], [])
    assert result.level is Confidence.VERY_LOW
    assert "non-authoritative" in result.rationale


def test_corroboration_raises_confidence_only_across_distinct_kinds():
    once = assess(Predicate.OPERATION_EXISTS, [EvidenceKind.SPECIFIED], [])
    twice_same = assess(
        Predicate.OPERATION_EXISTS, [EvidenceKind.SPECIFIED, EvidenceKind.SPECIFIED], []
    )
    two_kinds = assess(
        Predicate.OPERATION_EXISTS, [EvidenceKind.SPECIFIED, EvidenceKind.OBSERVED], []
    )
    assert once.level == twice_same.level
    assert two_kinds.level > once.level


def test_a_weak_contradiction_does_not_create_doubt():
    """A naming heuristic being wrong is not a reason to doubt an observation."""
    strong = assess(
        Predicate.COLLECTION_PAGINATION_STYLE,
        [EvidenceKind.OBSERVED],
        [EvidenceKind.INFERRED],
    )
    assert strong.level >= Confidence.HIGH
    assert "not treated as grounds for doubt" in strong.rationale


def test_a_credible_contradiction_does_create_doubt():
    contested = assess(
        Predicate.FIELD_NULLABLE, [EvidenceKind.OBSERVED], [EvidenceKind.SPECIFIED]
    )
    assert contested.level <= Confidence.MEDIUM
    assert "credibly contradicted" in contested.rationale


def test_set_valued_predicates_accumulate_rather_than_conflict():
    claims, evidence = [], {}
    for value in (["x-ratelimit-limit"], ["retry-after"]):
        ev = make_evidence(EvidenceKind.OBSERVED, interaction_id=f"i{value}")
        evidence[ev.id] = ev
        claims.append(
            make_claim(
                ev,
                subject=Subject.api("demo"),
                predicate=Predicate.RATELIMIT_SIGNAL,
                value=value,
            )
        )
    view = resolve(claims, evidence, ResolutionContext(api_id="demo"))
    res = view.get(Subject.api("demo"), Predicate.RATELIMIT_SIGNAL)
    assert res.status is not ResolutionStatus.DISPUTED
    assert len(res.groups) == 2


def test_resolution_is_a_pure_function():
    pairs = [
        (EvidenceKind.DOCUMENTED, PaginationStyle.OFFSET),
        (EvidenceKind.OBSERVED, PaginationStyle.CURSOR),
    ]
    a = _resolve(pairs)
    b = _resolve(pairs)
    assert {k: (r.value, str(r.status)) for k, r in a.resolutions.items()} == {
        k: (r.value, str(r.status)) for k, r in b.resolutions.items()
    }


# -- C3d: null is an absence, not a rival type --------------------------------


def _typed(pairs):
    """Resolve field.type claims for one field subject."""
    from lab.core.claims import Subject as S
    field = S.field("GET", "/things", "$[].thing")
    claims, evidence = [], {}
    for kind, value in pairs:
        ev = (
            make_evidence(kind, interaction_id=f"i-{value}")
            if kind in (EvidenceKind.OBSERVED, EvidenceKind.EXPERIMENTAL)
            else make_evidence(kind, pointer=f"#/{value}")
        )
        evidence[ev.id] = ev
        claims.append(
            make_claim(ev, subject=field, predicate=Predicate.FIELD_TYPE, value=value)
        )
    view = resolve(claims, evidence, ResolutionContext(api_id="demo"))
    return view.get(field, Predicate.FIELD_TYPE)


def test_an_all_null_sample_does_not_contradict_the_declared_type():
    """GitHub's six field.type contradictions were every one of these."""
    res = _typed([
        (EvidenceKind.SPECIFIED, "object"),
        (EvidenceKind.OBSERVED, "null"),
    ])
    assert res.value == "object"
    assert not res.is_contested, "null must not compete with a real type"
    assert res.confidence.level >= Confidence.MEDIUM, "confidence must not be capped"


def test_null_alone_is_still_reported():
    """If every sample was null, that is all we know and it must stand."""
    res = _typed([(EvidenceKind.OBSERVED, "null")])
    assert res.value == "null"


def test_a_genuine_type_disagreement_is_still_a_contradiction():
    """The absorption must not swallow real conflicts."""
    res = _typed([
        (EvidenceKind.SPECIFIED, "string"),
        (EvidenceKind.OBSERVED, "integer"),
    ])
    assert res.is_contested


def test_absorption_does_not_apply_to_other_predicates():
    view_res = _typed([(EvidenceKind.SPECIFIED, "object"), (EvidenceKind.OBSERVED, "null")])
    assert view_res.value == "object"
    # pagination style has no absorbed values; two answers still conflict
    other = _resolve([
        (EvidenceKind.SPECIFIED, PaginationStyle.OFFSET),
        (EvidenceKind.OBSERVED, PaginationStyle.CURSOR),
    ])
    assert other.get(SUBJECT, Predicate.COLLECTION_PAGINATION_STYLE).is_contested


def test_the_absorbed_claim_is_not_deleted_from_the_store(store):
    """Resolution hides it from competition; the store keeps it forever."""
    from lab.core.claims import Subject as S
    field = S.field("GET", "/things", "$[].thing")
    ev = make_evidence(EvidenceKind.OBSERVED, interaction_id="i1")
    store.add_evidence(ev)
    claim = store.add_claim(
        make_claim(ev, subject=field, predicate=Predicate.FIELD_TYPE, value="null")
    )
    assert store.claims.get(claim.id) is not None
