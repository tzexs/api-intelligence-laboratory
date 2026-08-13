"""X-02 -- Watermark validity. The most important experiment in milestone 1.

Discovery 01 section 50 Experiment 2, and OQ-04.

**Hypothesis.** "Field X is a safe incremental watermark" decomposes into
independently falsifiable sub-claims, and most APIs fail at least one.

The sub-claims, in strictly increasing evidence strength:

1. the field is present on every observed record;
2. it parses as a timestamp -- precision and timezone recorded;
3. **it advances when a record is modified** -- requires a mutation, so
   provable only against a sandbox or the mock provider;
4. a server-side filter on it exists and actually filters;
5. the filter boundary is inclusive or exclusive;
6. filter, ordering and pagination compose without loss;
7. duplicate timestamps across records exist -- determines re-read risk.

Sub-claim 3 is the decisive one and the reason Proposal 0001 section 4.3 asked
for a mock provider. Against a read-only production API it is *unprovable by
observation*, and the laboratory's job is to say so plainly rather than accept
a well-written sentence in the documentation as a substitute.

A negative result is a result. An API with no timestamp at all must yield the
positive conclusion "no incremental mechanism is available here", not an empty
section in a report.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any

from lab.acquire.registry import ApiSpec, CollectionSpec
from lab.core.claims import Subject
from lab.core.evidence import EvidenceKind, InteractionRef
from lab.core.paths import child
from lab.core.predicates import Predicate, SemanticRole
from lab.experiments.probes.pagination import find_records, record_key
from lab.experiments.spec import (
    ExperimentContext,
    ExperimentResult,
    ExperimentStatus,
)
from lab.extract.base import Emitter
from lab.extract.heuristics import role_from_name
from lab.extract.responses import parse_timestamp, timestamp_precision
from lab.runtime.budget import BudgetExhausted, PolicyViolation

EXPERIMENT_ID = "X-02"
EXTRACTOR_VERSION = "v0"


@dataclass
class Candidate:
    """A field nominated as a possible modification timestamp."""

    record_path: str
    key: str
    values: list[str] = field(default_factory=list)
    present: int = 0
    null_or_missing: int = 0
    total_records: int = 0

    @property
    def always_present(self) -> bool:
        return self.total_records > 0 and self.present == self.total_records

    @property
    def parsed(self) -> list[datetime]:
        out = []
        for value in self.values:
            parsed = parse_timestamp(value)
            if parsed is not None:
                out.append(parsed)
        return out

    @property
    def precisions(self) -> set[str]:
        return {timestamp_precision(v) for v in self.values}

    @property
    def duplicate_timestamps(self) -> int:
        parsed = self.parsed
        return len(parsed) - len(set(parsed))


def _collect_candidates(records: list[Any], record_path: str) -> dict[str, Candidate]:
    """Find fields that both look like a modification time and parse as one.

    Two filters, deliberately. The name heuristic alone would nominate a field
    called ``updated_at`` that holds a boolean; parsing alone would nominate
    every date on the record, including ``created_at``, which is a *worse*
    watermark than none at all because it silently misses every update.

    ``record_path`` is the *discovered* location of the records, not an
    assumption. Building paths from a hardcoded ``$[]`` would put this
    experiment's claims on a different subject than the schema and response
    extractors use for the same field -- for a wrapped collection they would
    land on ``$[].updated_at`` while everything else says
    ``$.data[].updated_at``. The two would never be compared, contradictions
    between them would be invisible, and a capability gate could satisfy
    different requirements from what are silently different fields.
    """
    candidates: dict[str, Candidate] = {}
    for record in records:
        if not isinstance(record, dict):
            continue
        for key, value in record.items():
            if role_from_name(str(key)) is not SemanticRole.MODIFICATION_TIME:
                continue
            path = child(record_path, str(key))
            candidate = candidates.setdefault(path, Candidate(record_path=path, key=str(key)))
            candidate.total_records += 1
            if value is None:
                candidate.null_or_missing += 1
            elif isinstance(value, str) and parse_timestamp(value) is not None:
                candidate.present += 1
                candidate.values.append(value)
            else:
                candidate.null_or_missing += 1

    # Fields absent from some records were never counted there; correct the
    # totals so "present on every record" means what it says.
    total = sum(1 for r in records if isinstance(r, dict))
    for candidate in candidates.values():
        missing = total - candidate.total_records
        candidate.total_records = total
        candidate.null_or_missing += missing
    return candidates


def _iso(dt: datetime) -> str:
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ") if dt.tzinfo is None else dt.strftime(
        "%Y-%m-%dT%H:%M:%S%z"
    ).replace("+0000", "Z")


class WatermarkValidity:
    id = EXPERIMENT_ID
    title = "Watermark validity"

    def applicable(self, api: ApiSpec, collection: CollectionSpec) -> tuple[bool, str]:
        return True, "runs everywhere; an API with no candidate field yields a negative result"

    def run(self, ctx: ExperimentContext) -> ExperimentResult:
        collection = ctx.collection
        result = ctx.result(
            EXPERIMENT_ID,
            "'Field X is a safe incremental watermark' decomposes into seven independently "
            "falsifiable sub-claims, and most APIs fail at least one.",
        )
        result.expected = (
            "Either a candidate field satisfies all seven sub-claims, or the experiment "
            "identifies precisely which one it fails."
        )
        result.inputs = {
            "time_filter_param": collection.time_filter_param,
            "mutation_hook": collection.mutation_hook.url_template
            if collection.mutation_hook
            else None,
        }
        result.evidence_strength = (
            "differential probes; sub-claim 3 requires a mutation and is only attempted "
            "where writes are permitted"
        )

        try:
            baseline = ctx.client.get(
                collection.url,
                params=self._page_params(collection),
                experiment_id=EXPERIMENT_ID,
            )
        except (BudgetExhausted, PolicyViolation) as exc:
            result.notes = str(exc)
            return result.finish(ExperimentStatus.ABORTED)
        result.interaction_ids.append(baseline.id)

        if baseline.response is None or baseline.response.json_body is None:
            result.actual = "baseline page unreadable"
            result.interpretation = "No records could be read, so no sub-claim can be evaluated."
            return result.finish(ExperimentStatus.INCONCLUSIVE)

        record_path, records = find_records(baseline.response.json_body)
        if not records:
            result.actual = "collection returned zero records"
            result.interpretation = (
                "An empty collection cannot demonstrate or refute a watermark. This is an "
                "absence of evidence."
            )
            return result.finish(ExperimentStatus.INCONCLUSIVE)

        candidates = _collect_candidates(records, record_path)
        result.observe(f"records located at {record_path}; {len(records)} sampled")

        # -- Sub-claim 1 and the negative case -----------------------------
        if not candidates:
            timestampish = sorted(
                {
                    key
                    for r in records
                    if isinstance(r, dict)
                    for key, v in r.items()
                    if isinstance(v, str) and parse_timestamp(v) is not None
                }
            )
            result.actual = "no candidate modification-time field found"
            result.observe(
                f"{len(records)} record(s) inspected; no field is both named like a "
                f"modification time and parseable as one"
            )
            result.observe(
                f"other timestamp-like fields present: {timestampish or 'none'}"
                + (
                    " -- a creation timestamp is not a substitute: filtering on it misses "
                    "every update to an existing record"
                    if timestampish
                    else ""
                )
            )
            result.interpretation = (
                "This collection exposes no candidate modification timestamp. That is a "
                "positive finding: incremental synchronisation by timestamp is not "
                "available here, and any plan claiming otherwise would be unsound. "
                "Alternative strategies (monotonic id, change feed) would have to be "
                "established separately."
            )
            return result.finish(ExperimentStatus.COMPLETED)

        best_path = max(
            candidates,
            key=lambda p: (candidates[p].present, -candidates[p].null_or_missing),
        )
        candidate = candidates[best_path]
        field_subject = Subject.field(collection.method, collection.path, candidate.record_path)

        em = Emitter(
            api_id=ctx.api.id,
            context=ctx.validity,
            extractor=f"experiment/{EXPERIMENT_ID}",
            extractor_version=EXTRACTOR_VERSION,
            default_kind=EvidenceKind.EXPERIMENTAL,
            interaction=InteractionRef(run_id=baseline.run_id, interaction_id=baseline.id),
            experiment_id=EXPERIMENT_ID,
        )

        result.observe(
            f"sub-claim 1 (presence): {candidate.key} usable on {candidate.present}/"
            f"{candidate.total_records} record(s); "
            f"{candidate.null_or_missing} null or missing"
        )
        result.observe(
            f"sub-claim 2 (parses as timestamp): yes; precision/timezone "
            f"{sorted(candidate.precisions)}"
        )
        result.observe(
            f"sub-claim 7 (duplicate timestamps): {candidate.duplicate_timestamps} duplicate "
            f"value(s) among {len(candidate.parsed)} record(s)"
            + (
                " -- records sharing the boundary instant will be re-read or skipped "
                "depending on filter inclusivity"
                if candidate.duplicate_timestamps
                else ""
            )
        )

        # -- Sub-claim 3: does it advance when a record is modified? -------
        advanced = self._probe_mutation(ctx, result, candidate, records)
        if advanced is True:
            em.emit(
                subject=field_subject,
                predicate=Predicate.FIELD_SEMANTIC_ROLE,
                value=SemanticRole.MODIFICATION_TIME,
                note=(
                    f"demonstrated: a record was modified and {candidate.key} advanced. "
                    f"This is the only evidence kind that establishes the role rather than "
                    f"asserting it."
                ),
            )

        # -- Sub-claims 4, 5, 6: the filter --------------------------------
        filter_works = self._probe_filter(ctx, result, candidate, records, em, field_subject)
        if filter_works:
            self._probe_boundary(ctx, result, candidate, records, em, field_subject)

        result.actual = self._summarise(candidate, advanced, filter_works)
        result.interpretation = self._interpret(ctx, candidate, advanced, filter_works)
        ctx.commit(em.result, result)
        return result.finish(ExperimentStatus.COMPLETED)

    # -- helpers -----------------------------------------------------------

    def _page_params(self, collection: CollectionSpec) -> dict[str, Any]:
        params = dict(collection.baseline_params)
        if collection.page_size_param:
            params[collection.page_size_param] = collection.watermark_sample_size
        return params

    def _probe_mutation(
        self,
        ctx: ExperimentContext,
        result: ExperimentResult,
        candidate: Candidate,
        records: list[Any],
    ) -> bool | None:
        collection = ctx.collection
        hook = collection.mutation_hook
        if hook is None:
            result.observe(
                "sub-claim 3 (advances on modification): NOT TESTED. No mutation is "
                "permitted against this API, so whether the field tracks modification time "
                "cannot be demonstrated by observation. It must be confirmed by the "
                "provider or the customer."
            )
            return None

        target = next(
            (
                r
                for r in records
                if isinstance(r, dict)
                and r.get(hook.id_field) is not None
                and isinstance(r.get(candidate.key), str)
            ),
            None,
        )
        if target is None:
            result.observe("sub-claim 3: no record carried both an id and the candidate field")
            return None

        identifier = str(target[hook.id_field])
        before_raw = str(target[candidate.key])
        before = parse_timestamp(before_raw)

        try:
            mutation = ctx.client.request(
                hook.method,
                hook.url_template.format(id=identifier),
                experiment_id=EXPERIMENT_ID,
            )
            result.interaction_ids.append(mutation.id)
            reread = ctx.client.get(
                f"{collection.url.rstrip('/')}/{identifier}", experiment_id=EXPERIMENT_ID
            )
            result.interaction_ids.append(reread.id)
        except (BudgetExhausted, PolicyViolation) as exc:
            result.observe(f"sub-claim 3 aborted: {exc}")
            return None

        if reread.response is None or reread.response.json_body is None:
            result.observe("sub-claim 3: record could not be re-read after modification")
            return None

        body = reread.response.json_body
        record = body.get("data") if isinstance(body, dict) and "data" in body else body
        if not isinstance(record, dict):
            _, found = find_records(body)
            record = next((r for r in found if str(r.get(hook.id_field)) == identifier), None)
        if not isinstance(record, dict):
            result.observe("sub-claim 3: modified record not found on re-read")
            return None

        after_raw = record.get(candidate.key)
        after = parse_timestamp(str(after_raw)) if isinstance(after_raw, str) else None
        if before is None or after is None:
            result.observe(f"sub-claim 3: values not comparable ({before_raw!r} -> {after_raw!r})")
            return None

        if after > before:
            result.observe(
                f"sub-claim 3 (advances on modification): DEMONSTRATED. Record {identifier} "
                f"was modified; {candidate.key} moved {before_raw} -> {after_raw}"
            )
            return True

        result.observe(
            f"sub-claim 3 (advances on modification): REFUTED. Record {identifier} was "
            f"modified but {candidate.key} did not advance ({before_raw} -> {after_raw}). "
            f"The field is not a modification timestamp and must not be used as a watermark, "
            f"whatever the documentation says."
        )
        return False

    def _probe_filter(
        self,
        ctx: ExperimentContext,
        result: ExperimentResult,
        candidate: Candidate,
        records: list[Any],
        em: Emitter,
        field_subject: Subject,
    ) -> bool | None:
        collection = ctx.collection
        param = collection.time_filter_param
        if not param:
            result.observe(
                "sub-claim 4 (server-side filter): NOT TESTED. No candidate filter "
                "parameter is configured for this collection; without server-side "
                "filtering, 'incremental' extraction means downloading everything and "
                "discarding most of it."
            )
            return None

        parsed = candidate.parsed
        if not parsed:
            return None
        # Filter at the maximum observed instant: the qualifying set is then
        # small, so a single page settles membership without paging.
        boundary = max(parsed)
        below = boundary - timedelta(seconds=1)

        params = self._page_params(collection)
        params[param] = _iso(below)
        try:
            filtered = ctx.client.get(collection.url, params=params, experiment_id=EXPERIMENT_ID)
        except (BudgetExhausted, PolicyViolation) as exc:
            result.observe(f"sub-claim 4 aborted: {exc}")
            return None
        result.interaction_ids.append(filtered.id)

        if filtered.response is None:
            return None
        if filtered.response.status != 200:
            result.observe(
                f"sub-claim 4: {param}={_iso(below)} rejected with HTTP "
                f"{filtered.response.status}"
            )
            em.emit(
                subject=field_subject,
                predicate=Predicate.FILTER_SUPPORTED,
                value=False,
                note=f"{param} returned HTTP {filtered.response.status}",
            )
            return False
        if filtered.response.json_body is None:
            return None

        _, filtered_records = find_records(filtered.response.json_body)
        filtered_keys = {record_key(r) for r in filtered_records}

        # Comparing page sizes proves nothing -- a filtered and an unfiltered
        # page are both exactly one page long. The sound test is *exclusion*:
        # take the baseline records that should NOT qualify, and check whether
        # the server dropped them. If the parameter is silently ignored they
        # will all still be there.
        should_be_excluded = {
            record_key(r)
            for r in records
            if isinstance(r, dict)
            and isinstance(r.get(candidate.key), str)
            and (p := parse_timestamp(str(r[candidate.key]))) is not None
            and p < below
        }
        all_qualify = all(
            isinstance(r, dict)
            and isinstance(r.get(candidate.key), str)
            and (p := parse_timestamp(str(r[candidate.key]))) is not None
            and p >= below
            for r in filtered_records
        )

        if not should_be_excluded:
            result.observe(
                f"sub-claim 4: inconclusive. Every record in the sample shares a timestamp at "
                f"or after {_iso(below)}, so there is nothing the filter could have excluded. "
                f"A wider sample is needed to test this collection."
            )
            return None

        still_present = should_be_excluded & filtered_keys
        if not still_present and all_qualify:
            result.observe(
                f"sub-claim 4 (server-side filter): CONFIRMED. {param}={_iso(below)} excluded "
                f"all {len(should_be_excluded)} sampled record(s) older than the boundary, and "
                f"every record returned satisfied the predicate."
            )
            em.emit(
                subject=field_subject,
                predicate=Predicate.FILTER_SUPPORTED,
                value=True,
                note=(
                    f"exclusion probe: {param}={_iso(below)} removed {len(should_be_excluded)} "
                    f"record(s) known to fall outside the boundary; no returned record "
                    f"violated it"
                ),
            )
            return True

        if len(still_present) == len(should_be_excluded):
            result.observe(
                f"sub-claim 4 (server-side filter): REFUTED. {param} was accepted with HTTP 200 "
                f"but all {len(should_be_excluded)} record(s) that should have been excluded "
                f"were still returned. The parameter is silently ignored -- an ingestion built "
                f"on it would re-read the entire collection every run while reporting success."
            )
            em.emit(
                subject=field_subject,
                predicate=Predicate.FILTER_SUPPORTED,
                value=False,
                note=f"{param} accepted but excluded none of the records outside the boundary",
            )
            return False

        result.observe(
            f"sub-claim 4: {param} excluded "
            f"{len(should_be_excluded) - len(still_present)} of {len(should_be_excluded)} "
            f"record(s) that fall outside the boundary"
            + ("" if all_qualify else ", and returned record(s) that violate it")
            + ". Semantics are not clean enough to rely on."
        )
        return None

    def _probe_boundary(
        self,
        ctx: ExperimentContext,
        result: ExperimentResult,
        candidate: Candidate,
        records: list[Any],
        em: Emitter,
        field_subject: Subject,
    ) -> None:
        collection = ctx.collection
        param = collection.time_filter_param
        parsed = candidate.parsed
        if not param or not parsed:
            return
        boundary = max(parsed)
        boundary_iso = _iso(boundary)
        at_boundary = {
            record_key(r)
            for r in records
            if isinstance(r, dict)
            and isinstance(r.get(candidate.key), str)
            and parse_timestamp(str(r[candidate.key])) == boundary
        }
        if not at_boundary:
            return

        params = self._page_params(collection)
        params[param] = boundary_iso
        try:
            probe = ctx.client.get(collection.url, params=params, experiment_id=EXPERIMENT_ID)
        except (BudgetExhausted, PolicyViolation) as exc:
            result.observe(f"sub-claim 5 aborted: {exc}")
            return
        result.interaction_ids.append(probe.id)
        if probe.response is None or probe.response.json_body is None:
            return

        _, at_records = find_records(probe.response.json_body)
        returned = {record_key(r) for r in at_records}
        inclusive = bool(at_boundary & returned)

        result.observe(
            f"sub-claim 5 (boundary): {param}={boundary_iso} "
            + (
                "returned the record(s) at exactly that instant -> INCLUSIVE (>=)"
                if inclusive
                else "omitted the record(s) at exactly that instant -> EXCLUSIVE (>)"
            )
            + ". Guessing the wrong one "
            + (
                "re-reads every boundary record on each run."
                if inclusive
                else "silently skips every record written at the watermark instant."
            )
        )
        em.emit(
            subject=field_subject,
            predicate=Predicate.FILTER_BOUNDARY_INCLUSIVE,
            value=inclusive,
            note=(
                f"differential probe at {boundary_iso}: {len(at_boundary)} record(s) share "
                f"that instant; {'present' if inclusive else 'absent'} in the filtered set"
            ),
        )

    def _summarise(
        self, candidate: Candidate, advanced: bool | None, filter_works: bool | None
    ) -> str:
        def mark(v: bool | None) -> str:
            return {True: "pass", False: "FAIL", None: "not tested"}[v]

        return (
            f"candidate={candidate.key}; "
            f"presence={mark(candidate.always_present)}; "
            f"parses=pass; "
            f"advances-on-modification={mark(advanced)}; "
            f"filter={mark(filter_works)}; "
            f"duplicate-timestamps={candidate.duplicate_timestamps}"
        )

    def _interpret(
        self,
        ctx: ExperimentContext,
        candidate: Candidate,
        advanced: bool | None,
        filter_works: bool | None,
    ) -> str:
        parts = [
            f"{candidate.key} is a candidate modification timestamp and parses cleanly "
            f"({sorted(candidate.precisions)})."
        ]
        if not candidate.always_present:
            parts.append(
                f"It is null or absent on {candidate.null_or_missing} of "
                f"{candidate.total_records} observed record(s), so those records would never "
                f"appear in an incremental run -- a silent, permanent data loss."
            )
        if advanced is None:
            parts.append(
                "Whether it advances when a record changes was NOT established. This is the "
                "decisive sub-claim, it is unprovable without write access, and no amount of "
                "documentation substitutes for it."
            )
        elif advanced is False:
            parts.append(
                "It was demonstrated NOT to advance on modification. It must not be used as "
                "a watermark."
            )
        else:
            parts.append("It was demonstrated to advance when a record was modified.")
        if filter_works is False:
            parts.append("Server-side filtering on it does not work as advertised.")
        elif filter_works is None:
            parts.append("Server-side filtering was not established.")
        if candidate.duplicate_timestamps:
            parts.append(
                f"{candidate.duplicate_timestamps} record(s) share a timestamp with another, "
                f"so boundary handling determines whether they are re-read or lost."
            )
        return " ".join(parts)
