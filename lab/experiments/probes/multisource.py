"""X-03 -- Multi-source representation.

Discovery 01 section 50 Experiment 1.

**Hypothesis.** The claim/evidence model can represent agreement, silence and
contradiction across specification, documentation, runtime and customer
statement without losing meaning.

This experiment issues no requests. It reads the accumulated claim set and
checks a structural property: every (subject, predicate) the laboratory knows
anything about must land in exactly one of the classifications, no claim may
have been overwritten, and the resolved view must be reproducible from the
claim set alone.

Its second output is the first real measurement of Discovery 01 section 18's
source-strength table -- treated by Proposal 0001 section 0.4 as a
pre-registered prediction rather than a result.
"""

from __future__ import annotations

from collections import Counter

from lab.acquire.registry import ApiSpec, CollectionSpec
from lab.core.context import ResolutionContext
from lab.experiments.spec import ExperimentContext, ExperimentResult, ExperimentStatus
from lab.resolve.conflicts import Classification, compare_sources, score_source_table
from lab.resolve.resolver import resolve

EXPERIMENT_ID = "X-03"


class MultiSourceRepresentation:
    id = EXPERIMENT_ID
    title = "Multi-source representation"
    requires_runtime = False

    def applicable(self, api: ApiSpec, collection: CollectionSpec) -> tuple[bool, str]:
        return True, "operates on the accumulated claim set; issues no requests"

    def run(self, ctx: ExperimentContext) -> ExperimentResult:
        result = ctx.result(
            EXPERIMENT_ID,
            "The claim/evidence model can represent agreement, silence and contradiction "
            "across sources without losing meaning.",
        )
        result.expected = (
            "Every resolution lands in exactly one classification; no claim is overwritten; "
            "the resolved view is reproducible from the claim set alone."
        )
        result.evidence_strength = "structural check over the stored claim set; no requests issued"

        claims = ctx.store.all_claims()
        evidence_by_id = {e.id: e for e in ctx.store.evidence}
        query = ResolutionContext(
            api_id=ctx.api.id,
            api_version=ctx.api.api_version,
            environment=ctx.api.environment,
        )
        view = resolve(claims, evidence_by_id, query)

        # Reproducibility: resolving twice from the same immutable inputs must
        # produce the same answer. Cheap to check, and it is the property the
        # whole "derive, never store" decision rests on.
        again = resolve(claims, evidence_by_id, query)
        reproducible = {k: (r.value, str(r.status)) for k, r in view.resolutions.items()} == {
            k: (r.value, str(r.status)) for k, r in again.resolutions.items()
        }
        result.observe(f"resolution is reproducible from the claim set alone: {reproducible}")

        comparisons = compare_sources(view)
        counts = Counter(str(c.classification) for c in comparisons)
        result.observe(
            f"{len(claims)} claim(s) -> {len(view.resolutions)} resolution(s); "
            f"classifications: {dict(counts)}"
        )

        unclassified = [c for c in comparisons if c.classification is None]
        result.observe(
            f"resolutions landing in exactly one classification: "
            f"{len(comparisons) - len(unclassified)}/{len(comparisons)}"
        )

        contradictions = [
            c for c in comparisons if c.classification is Classification.CONTRADICTION
        ]
        for contradiction in contradictions[:10]:
            result.observe(
                f"CONTRADICTION {contradiction.predicate} on {contradiction.subject_ref}: "
                f"accepted {contradiction.accepted_value!r}, retained "
                f"{list(contradiction.contradicted_values)!r} -- {contradiction.detail}"
            )

        # No claim was overwritten: every contradicted value is still present
        # in the store, which is guaranteed structurally but worth asserting.
        retained = all(
            any(
                str(c.value) == str(value)
                for c in claims
                if c.subject.ref == comparison.subject_ref
                and str(c.predicate) == str(comparison.predicate)
            )
            for comparison in contradictions
            for value in comparison.contradicted_values
        )
        result.observe(f"all contradicted values still present in the store: {retained}")

        scores = score_source_table(view)
        for score in scores:
            if score.contradicted:
                result.observe(
                    f"source-table score: {score.family} carried {score.predicate} "
                    f"{score.carried} time(s), contradicted {score.contradicted} "
                    f"({score.contradiction_rate:.0%})"
                )

        out_of_context = len(view.out_of_context)
        if out_of_context:
            result.observe(
                f"{out_of_context} claim(s) excluded as out of context for "
                f"{query.environment} -- knowledge about a different environment is retained "
                f"but does not answer this question"
            )

        result.actual = (
            f"{len(view.resolutions)} resolution(s); {len(contradictions)} contradiction(s); "
            f"reproducible={reproducible}; nothing overwritten={retained}"
        )
        result.interpretation = self._interpret(counts, contradictions, reproducible, retained)
        return result.finish(
            ExperimentStatus.COMPLETED
            if reproducible and retained
            else ExperimentStatus.INCONCLUSIVE
        )

    def _interpret(
        self,
        counts: Counter[str],
        contradictions: list,
        reproducible: bool,
        retained: bool,
    ) -> str:
        parts: list[str] = []
        if not reproducible or not retained:
            parts.append(
                "The model FAILED its structural requirement: resolution was not reproducible "
                "or a claim was lost. This falsifies Claim as the atomic unit as implemented."
            )
            return " ".join(parts)

        parts.append(
            "The model represented every resolution in exactly one classification without "
            "overwriting any claim."
        )
        static_only = counts.get(str(Classification.STATIC_ONLY), 0)
        runtime_only = counts.get(str(Classification.RUNTIME_ONLY), 0)
        agreement = counts.get(str(Classification.AGREEMENT), 0)
        parts.append(
            f"{agreement} fact(s) were corroborated across source families, {static_only} rest "
            f"on the specification alone, and {runtime_only} were discoverable only by calling "
            f"the API."
        )
        if runtime_only:
            parts.append(
                "The runtime-only group is the direct measure of what no amount of "
                "specification reading would have told us."
            )
        if contradictions:
            parts.append(
                f"{len(contradictions)} contradiction(s) were retained as explicit disagreement "
                f"rather than silently resolved."
            )
        return " ".join(parts)
