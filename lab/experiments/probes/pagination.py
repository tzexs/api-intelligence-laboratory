"""X-01 -- Pagination contract.

Discovery 01 section 50 Experiment 3, and Experiment 4 by way of the mock
provider.

**Hypothesis.** Paging until the documented termination signal yields a
complete, duplicate-free result set, and the pagination mechanism is
determinable from runtime behaviour alone.

The mechanism is *discovered*, not configured. The corpus supplies the URL and
the page-size parameter -- how to call the endpoint -- and this probe works out
where the records live, how the next page is addressed, and what ends the walk.
That is deliberate: if pagination style had to be configured, the experiment
would be assuming its own conclusion, and Discovery 01 section 9's
``documented -> observed -> validated`` progression would collapse into
``parsed from configuration``.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Any

from lab.acquire.registry import ApiSpec, CollectionSpec
from lab.core.claims import Subject
from lab.core.evidence import EvidenceKind, InteractionRef
from lab.core.paths import ROOT, child, element
from lab.core.predicates import PaginationStyle, Predicate
from lab.experiments.spec import (
    ExperimentContext,
    ExperimentResult,
    ExperimentStatus,
)
from lab.extract import responses as response_extractor
from lab.extract.base import Emitter
from lab.runtime.budget import BudgetExhausted, PolicyViolation
from lab.runtime.recorder import Interaction

EXPERIMENT_ID = "X-01"
EXTRACTOR_VERSION = "v0"

#: Body keys that address a next page, and what each implies.
_NEXT_KEYS: dict[str, PaginationStyle] = {
    "next": PaginationStyle.NEXT_URL,
    "next_url": PaginationStyle.NEXT_URL,
    "next_page_url": PaginationStyle.NEXT_URL,
    "next_cursor": PaginationStyle.CURSOR,
    "cursor": PaginationStyle.CURSOR,
    "after": PaginationStyle.CURSOR,
    "end_cursor": PaginationStyle.CURSOR,
    "continuation_token": PaginationStyle.CONTINUATION_TOKEN,
    "continuationToken": PaginationStyle.CONTINUATION_TOKEN,
    "nextPageToken": PaginationStyle.CONTINUATION_TOKEN,
    "scroll_id": PaginationStyle.CONTINUATION_TOKEN,
}

#: Sub-objects commonly wrapping pagination metadata.
_META_KEYS = ("meta", "pagination", "page_info", "pageInfo", "paging", "links", "_links")

_LINK_NEXT = re.compile(r'<([^>]+)>\s*;\s*rel="?next"?', re.I)


@dataclass
class PageView:
    """One page, interpreted."""

    interaction: Interaction
    records: list[Any]
    record_path: str
    next_style: PaginationStyle | None
    next_value: str | None
    next_location: str
    has_more_flag: bool | None
    total: int | None


def find_records(body: Any) -> tuple[str, list[Any]]:
    """Locate the record array. Returns ``(normalised_path, records)``.

    Heuristic and honest about it: a root array is the records; otherwise the
    longest array of objects wins. This is a *hypothesis about where the data
    is*, and the experiment records it as an observation so a reader can
    disagree with it.
    """
    if isinstance(body, list):
        return element(ROOT), body
    if not isinstance(body, dict):
        return ROOT, []

    best: tuple[str, list[Any]] | None = None
    for key, value in body.items():
        if isinstance(value, list) and value and isinstance(value[0], dict):
            candidate = (element(child(ROOT, key)), value)
            if best is None or len(value) > len(best[1]):
                best = candidate
    if best is not None:
        return best
    for key, value in body.items():
        if isinstance(value, list):
            return element(child(ROOT, key)), value
    return ROOT, []


def _meta_objects(body: Any) -> list[tuple[str, dict]]:
    out: list[tuple[str, dict]] = []
    if isinstance(body, dict):
        out.append(("", body))
        for key in _META_KEYS:
            value = body.get(key)
            if isinstance(value, dict):
                out.append((f"{key}.", value))
    return out


def detect_next(
    body: Any, headers: dict[str, str]
) -> tuple[PaginationStyle | None, str | None, str]:
    """Work out how the next page is addressed.

    Returns ``(style, value, where_it_was_found)``. The Link header is checked
    first because an API that has one is unambiguous, and because GitHub's
    OpenAPI does not describe it at all -- which is the documented-versus-
    observed gap X-01 is pointed at.
    """
    link = headers.get("link") or headers.get("Link")
    if link:
        match = _LINK_NEXT.search(link)
        if match:
            return PaginationStyle.LINK_HEADER, match.group(1), "Link header rel=next"

    for prefix, obj in _meta_objects(body):
        for key, style in _NEXT_KEYS.items():
            if key not in obj:
                continue
            value = obj[key]
            if value in (None, "", False):
                return style, None, f"{prefix}{key} (null: end of collection)"
            if isinstance(value, dict):
                inner = value.get("href") or value.get("url")
                if isinstance(inner, str):
                    return PaginationStyle.NEXT_URL, inner, f"{prefix}{key}.href"
                continue
            if not isinstance(value, (str, int)):
                continue
            text = str(value)
            resolved = (
                PaginationStyle.NEXT_URL if text.startswith(("http://", "https://", "/")) else style
            )
            if resolved is PaginationStyle.NEXT_URL and style is PaginationStyle.CURSOR:
                resolved = PaginationStyle.NEXT_URL
            elif style is PaginationStyle.NEXT_URL and not text.startswith(
                ("http://", "https://", "/")
            ):
                resolved = PaginationStyle.CONTINUATION_TOKEN
            return resolved, text, f"{prefix}{key}"
    return None, None, "no next-page pointer found"


def _flag(body: Any, names: tuple[str, ...]) -> Any:
    for _, obj in _meta_objects(body):
        for name in names:
            if name in obj:
                return obj[name]
    return None


def record_key(record: Any) -> str:
    """A stable per-record key for duplicate detection."""
    if isinstance(record, dict):
        for candidate in ("id", "uuid", "node_id", "url", "name", "slug", "key", "number"):
            if candidate in record and record[candidate] is not None:
                return f"{candidate}={record[candidate]}"
        return json.dumps(record, sort_keys=True, default=str)[:400]
    return str(record)[:400]


class PaginationContract:
    id = EXPERIMENT_ID
    title = "Pagination contract"

    def applicable(self, api: ApiSpec, collection: CollectionSpec) -> tuple[bool, str]:
        return True, "every collection endpoint has some pagination behaviour, including none"

    def run(self, ctx: ExperimentContext) -> ExperimentResult:
        collection = ctx.collection
        result = ctx.result(
            EXPERIMENT_ID,
            "Paging until the termination signal yields a complete, duplicate-free result "
            "set, and the mechanism is determinable from runtime behaviour alone.",
        )
        result.expected = (
            "A next-page pointer is discoverable; following it terminates; no record "
            "appears on two pages; an oversized page size is either clamped or rejected."
        )
        result.inputs = {
            "page_size": collection.page_size,
            "max_pages": collection.max_pages,
            "oversized_page_size": collection.oversized_page_size,
        }
        result.evidence_strength = (
            f"multi-request walk (up to {collection.max_pages} pages) plus a repeat-request "
            f"ordering check and one oversized-page-size probe"
        )

        pages: list[PageView] = []
        try:
            pages = self._walk(ctx, result)
        except BudgetExhausted as exc:
            result.notes = f"budget exhausted mid-walk: {exc}"
            return self._conclude(ctx, result, pages, aborted=True)
        except PolicyViolation as exc:
            result.notes = f"refused by safety policy: {exc}"
            return result.finish(ExperimentStatus.ABORTED)

        return self._conclude(ctx, result, pages, aborted=False)

    # -- walking -----------------------------------------------------------

    def _walk(self, ctx: ExperimentContext, result: ExperimentResult) -> list[PageView]:
        collection = ctx.collection
        pages: list[PageView] = []
        params: dict[str, Any] = dict(collection.baseline_params)
        if collection.page_size_param:
            params[collection.page_size_param] = collection.page_size
        url = collection.url

        for page_number in range(collection.max_pages):
            # Params must be sent on every page, not just the first: a cursor
            # is carried in the query string. Next-URL and Link-header styles
            # clear ``params`` below because the URL already carries them.
            interaction = ctx.client.get(
                url, params=params or None, experiment_id=EXPERIMENT_ID
            )
            result.interaction_ids.append(interaction.id)

            if interaction.response is None:
                result.observe(f"page {page_number + 1}: transport failure "
                               f"({interaction.transport_error})")
                break
            if interaction.response.status != 200:
                result.observe(
                    f"page {page_number + 1}: HTTP {interaction.response.status}; walk stopped"
                )
                break
            body = interaction.response.json_body
            if body is None:
                result.observe(
                    f"page {page_number + 1}: body did not parse "
                    f"({interaction.response.parse_error}); walk stopped"
                )
                break

            record_path, records = find_records(body)
            style, value, where = detect_next(body, interaction.response.headers)
            has_more = _flag(body, ("has_more", "hasMore", "has_next", "more"))
            total = _flag(body, ("total", "total_count", "totalResults", "count"))

            pages.append(
                PageView(
                    interaction=interaction,
                    records=records,
                    record_path=record_path,
                    next_style=style,
                    next_value=value,
                    next_location=where,
                    has_more_flag=has_more if isinstance(has_more, bool) else None,
                    total=total if isinstance(total, int) else None,
                )
            )
            result.observe(
                f"page {page_number + 1}: {len(records)} record(s) at {record_path}; "
                f"next via {where} -> {'present' if value else 'absent'}"
                + (f"; has_more={has_more}" if has_more is not None else "")
                + (f"; total={total}" if total is not None else "")
            )
            if "link" in interaction.response.headers:
                result.relevant_headers["link"] = interaction.response.headers["link"]

            if value is None:
                result.observe(f"walk terminated at page {page_number + 1}: {where}")
                break

            if style in (PaginationStyle.NEXT_URL, PaginationStyle.LINK_HEADER):
                base = ctx.api.base_url.rstrip("/")
                url = value if value.startswith("http") else f"{base}{value}"
                params = {}
            else:
                # A cursor or token goes back in the same parameter it arrived
                # under, when we can tell which; otherwise the key it was
                # published as is the best available guess and is recorded.
                param_name = where.split(".")[-1].split(" ")[0]
                param_name = {"next_cursor": "cursor", "end_cursor": "after"}.get(
                    param_name, param_name
                )
                params = dict(collection.baseline_params)
                if collection.page_size_param:
                    params[collection.page_size_param] = collection.page_size
                params[param_name] = value

        return pages

    # -- conclusions -------------------------------------------------------

    def _conclude(
        self,
        ctx: ExperimentContext,
        result: ExperimentResult,
        pages: list[PageView],
        aborted: bool,
    ) -> ExperimentResult:
        collection = ctx.collection

        if not pages:
            result.actual = "no page could be read"
            result.interpretation = (
                "The collection did not return a usable JSON page, so no pagination claim "
                "can be made. This is an absence of evidence, not evidence of absence."
            )
            self._emit_shape(ctx, result, pages)
            return result.finish(
                ExperimentStatus.ABORTED if aborted else ExperimentStatus.INCONCLUSIVE
            )

        first = pages[0]
        style = first.next_style
        if style is None:
            style, why = self._style_without_a_pointer(collection, first)
            result.observe(f"no next-page pointer; {why} -> {style}")

        # -- duplicates and overlap ---------------------------------------
        seen: dict[str, int] = {}
        duplicates: list[str] = []
        for index, page in enumerate(pages):
            for record in page.records:
                key = record_key(record)
                if key in seen:
                    duplicates.append(f"{key} on pages {seen[key] + 1} and {index + 1}")
                else:
                    seen[key] = index
        if duplicates:
            result.observe(
                f"{len(duplicates)} record(s) appeared on more than one page: "
                + "; ".join(duplicates[:5])
            )
        else:
            result.observe(
                f"no duplicates across {len(pages)} page(s) / {len(seen)} distinct record(s)"
            )

        # -- termination ---------------------------------------------------
        last = pages[-1]
        termination_observed = True
        if last.next_value is None:
            termination = f"next pointer absent/null at {last.next_location}"
        elif last.has_more_flag is False:
            termination = "has_more flag false"
        elif len(pages) >= collection.max_pages:
            termination = f"not observed: stopped at the {collection.max_pages}-page cap"
            termination_observed = False
        else:
            termination = "walk stopped before a termination signal was seen"
            termination_observed = False
        empty_pages = [i + 1 for i, p in enumerate(pages) if not p.records]
        if empty_pages:
            result.observe(f"empty page(s) returned at position(s) {empty_pages}")
            termination += f"; empty page observed at position {empty_pages[0]}"

        # -- ordering stability -------------------------------------------
        ordering_stable = self._check_ordering(ctx, result, pages)

        # -- page size limits ----------------------------------------------
        max_page_size = self._probe_page_size(ctx, result)

        # -- invalid cursor -------------------------------------------------
        self._probe_invalid_cursor(ctx, result, first)

        result.actual = (
            f"style={style}; pages walked={len(pages)}; distinct records={len(seen)}; "
            f"duplicates={len(duplicates)}; termination={termination}"
        )
        result.interpretation = self._interpret(
            style, duplicates, termination, ordering_stable, max_page_size
        )

        # -- claims ---------------------------------------------------------
        em = Emitter(
            api_id=ctx.api.id,
            context=ctx.validity,
            extractor=f"experiment/{EXPERIMENT_ID}",
            extractor_version=EXTRACTOR_VERSION,
            default_kind=EvidenceKind.EXPERIMENTAL,
            interaction=InteractionRef(
                run_id=first.interaction.run_id, interaction_id=first.interaction.id
            ),
            experiment_id=EXPERIMENT_ID,
        )
        collection_subject = Subject.collection(collection.method, collection.path)

        em.emit(
            subject=collection_subject,
            predicate=Predicate.COLLECTION_PAGINATION_STYLE,
            value=style,
            kind=EvidenceKind.OBSERVED,
            note=f"determined from runtime behaviour: {first.next_location}",
        )
        if termination_observed:
            em.emit(
                subject=collection_subject,
                predicate=Predicate.COLLECTION_PAGINATION_TERMINATION,
                value=termination,
                note=f"observed over {len(pages)} page(s)",
            )
        else:
            # Deliberately no claim. Walking as far as the page cap allows and
            # not reaching the end tells us nothing about how the end is
            # signalled, and emitting the string "not observed" as a value
            # would let gate FL-3 pass on an absence of evidence.
            result.observe(
                f"no termination claim emitted: the walk hit the {collection.max_pages}-page "
                f"cap before the collection ended, so the termination signal was never seen"
            )
        if ordering_stable is not None:
            em.emit(
                subject=collection_subject,
                predicate=Predicate.ORDERING_GUARANTEED,
                value=ordering_stable,
                note=(
                    "identical request issued twice; id sequences compared. Stability "
                    "observed under one repetition is not a guarantee of stability under "
                    "concurrent writes."
                ),
            )
        if max_page_size is not None:
            em.emit(
                subject=collection_subject,
                predicate=Predicate.COLLECTION_MAX_PAGE_SIZE,
                value=max_page_size,
                note=f"probed with {collection.oversized_page_size}",
            )
        ctx.commit(em.result, result)

        self._emit_shape(ctx, result, pages)
        return result.finish(ExperimentStatus.ABORTED if aborted else ExperimentStatus.COMPLETED)

    def _style_without_a_pointer(
        self, collection: CollectionSpec, first: PageView
    ) -> tuple[PaginationStyle, str]:
        """Decide what a *missing* next-page pointer is allowed to establish.

        Concluding "this collection does not paginate" requires a sample that
        could have shown otherwise. Three conditions, and the previous code
        checked none of them properly:

        1. **We must have asked for a page size.** Without ``page_size_param``
           the request never carried one, so comparing the row count against
           the configured ``page_size`` compares against a number the server
           never saw. Elexon returned 48 rows and was measured against a
           page size of 5 that was never sent.

        2. **At least one record must have come back.** An empty collection
           demonstrates nothing about pagination. Elexon's first run returned
           zero rows for an empty date window and concluded ``none``; its
           second run returned 48 and concluded ``unknown``. Two runs of the
           same experiment contradicted each other, and the resolver was left
           holding a dispute that should never have existed.

        3. **Fewer records than requested.** Only then did the server have the
           opportunity to paginate and decline it.

        When the sample cannot support a conclusion we return ``unknown``
        rather than nothing: "we looked and could not tell" is knowledge, and
        the vocabulary already carries it as a value.
        """
        count = len(first.records)
        if not collection.page_size_param:
            return (
                PaginationStyle.UNKNOWN,
                f"{count} record(s), but no page-size parameter was sent, so the server "
                f"was never given the chance to paginate",
            )
        if count == 0:
            return (
                PaginationStyle.UNKNOWN,
                "zero records returned; an empty collection cannot demonstrate the "
                "absence of pagination",
            )
        if count >= collection.page_size:
            return (
                PaginationStyle.UNKNOWN,
                f"{count} record(s) for a requested page size of {collection.page_size}; "
                f"the page was filled, so a further page may exist",
            )
        return (
            PaginationStyle.NONE,
            f"{count} record(s) for a requested page size of {collection.page_size}; "
            f"the server had room to paginate and did not",
        )

    def _evidence_interactions(
        self, ctx: ExperimentContext, result: ExperimentResult, pages: list[PageView]
    ) -> list[Interaction]:
        """Successfully read pages, plus every attempt that failed.

        Failed attempts used to be dropped. ``_conclude`` passed only the
        interactions belonging to pages it had parsed, so a run that could not
        read a single page passed an empty list and emitted nothing at all --
        Open Charge Map answered 403 twice and produced zero claims, leaving
        "we are locked out" indistinguishable from "we never tried".

        A 403 is an observation. It establishes that the operation is not
        reachable with the credentials we hold, and the vocabulary already
        says so: ``operation.reachable`` is boolean and ``error.taxonomy``
        exists. Nothing new is needed to record it -- it only has to arrive.

        Successful *probe* responses (the oversized page-size request, for
        instance) are deliberately still excluded. They are responses to the
        same operation and would be legitimate shape evidence, but folding
        them in would change the observed-shape sample for every API in the
        corpus, which is a separate decision from this one.
        """
        seen = {p.interaction.id for p in pages}
        belongs = set(result.interaction_ids)
        out = [p.interaction for p in pages]
        for interaction in ctx.recorder.interactions:
            if interaction.id in seen or interaction.id not in belongs:
                continue
            failed = interaction.transport_error is not None or (
                interaction.response is not None and interaction.response.status >= 400
            )
            if failed:
                out.append(interaction)
                seen.add(interaction.id)
        return sorted(out, key=lambda i: i.sequence)

    def _emit_shape(
        self, ctx: ExperimentContext, result: ExperimentResult, pages: list[PageView]
    ) -> None:
        # Collected here, at emission time, rather than at the top of
        # ``_conclude``: the ordering, page-size and invalid-cursor probes run
        # in between, and their failures are evidence too.
        interactions = self._evidence_interactions(ctx, result, pages)
        if not interactions:
            return
        extraction = response_extractor.extract(
            interactions=interactions,
            method=ctx.collection.method,
            path=ctx.collection.path,
            api_id=ctx.api.id,
            context=ctx.validity,
            experiment_id=EXPERIMENT_ID,
        )
        ctx.commit(extraction, result)

    def _check_ordering(
        self, ctx: ExperimentContext, result: ExperimentResult, pages: list[PageView]
    ) -> bool | None:
        collection = ctx.collection
        params = dict(collection.baseline_params)
        if collection.page_size_param:
            params[collection.page_size_param] = collection.page_size
        try:
            repeat = ctx.client.get(collection.url, params=params, experiment_id=EXPERIMENT_ID)
        except (BudgetExhausted, PolicyViolation) as exc:
            result.observe(f"ordering check skipped: {exc}")
            return None
        result.interaction_ids.append(repeat.id)
        if repeat.response is None or repeat.response.json_body is None:
            result.observe("ordering check inconclusive: repeat request returned no usable body")
            return None
        _, records = find_records(repeat.response.json_body)
        first_keys = [record_key(r) for r in pages[0].records]
        repeat_keys = [record_key(r) for r in records]
        stable = first_keys == repeat_keys
        result.observe(
            "identical request repeated: id sequence "
            + ("matched" if stable else f"differed ({first_keys[:3]} vs {repeat_keys[:3]})")
        )
        return stable

    def _probe_page_size(
        self, ctx: ExperimentContext, result: ExperimentResult
    ) -> int | None:
        collection = ctx.collection
        if not collection.page_size_param:
            result.observe("page-size probe skipped: no page size parameter is configured")
            return None
        params = dict(collection.baseline_params)
        params[collection.page_size_param] = collection.oversized_page_size
        try:
            interaction = ctx.client.get(
                collection.url, params=params, experiment_id=EXPERIMENT_ID
            )
        except (BudgetExhausted, PolicyViolation) as exc:
            result.observe(f"page-size probe skipped: {exc}")
            return None
        result.interaction_ids.append(interaction.id)
        if interaction.response is None:
            return None
        if interaction.response.status != 200:
            result.observe(
                f"page size {collection.oversized_page_size} rejected with HTTP "
                f"{interaction.response.status} -- the limit is enforced, not clamped"
            )
            return None
        if interaction.response.json_body is None:
            return None
        _, records = find_records(interaction.response.json_body)
        observed = len(records)
        if observed < collection.oversized_page_size:
            result.observe(
                f"page size {collection.oversized_page_size} requested, {observed} returned: "
                f"silently clamped. An extractor sizing its own batches from the documented "
                f"maximum would under-read without any error."
            )
            return observed
        result.observe(f"page size {collection.oversized_page_size} honoured in full")
        return observed

    def _probe_invalid_cursor(
        self, ctx: ExperimentContext, result: ExperimentResult, first: PageView
    ) -> None:
        """Mission section 18: invalid cursor. One deliberately bad value, once."""
        if first.next_style not in (
            PaginationStyle.CURSOR,
            PaginationStyle.CONTINUATION_TOKEN,
        ):
            return
        param_name = first.next_location.split(".")[-1].split(" ")[0]
        param_name = {"next_cursor": "cursor", "end_cursor": "after"}.get(param_name, param_name)
        params = dict(ctx.collection.baseline_params)
        params[param_name] = "lab-invalid-cursor"
        try:
            interaction = ctx.client.get(
                ctx.collection.url, params=params, experiment_id=EXPERIMENT_ID
            )
        except (BudgetExhausted, PolicyViolation) as exc:
            result.observe(f"invalid-cursor probe skipped: {exc}")
            return
        result.interaction_ids.append(interaction.id)
        if interaction.response is None:
            return
        status = interaction.response.status
        body = interaction.response.json_body
        structured = isinstance(body, dict) and (
            "error" in body or "errors" in body or "message" in body
        )
        result.observe(
            f"invalid cursor -> HTTP {status}"
            + (", structured error body" if structured else ", unstructured body")
            + (
                ". A 200 here means a malformed cursor is silently treated as 'start over', "
                "which turns a resume into an infinite loop."
                if status == 200
                else ""
            )
        )

    def _interpret(
        self,
        style: PaginationStyle,
        duplicates: list[str],
        termination: str,
        ordering_stable: bool | None,
        max_page_size: int | None,
    ) -> str:
        parts = [f"Runtime behaviour indicates {style} pagination."]
        if duplicates:
            parts.append(
                f"{len(duplicates)} record(s) appeared on more than one page, so a full load "
                f"must de-duplicate by identifier rather than trusting page boundaries."
            )
        else:
            parts.append("No duplicates were observed across the pages walked.")
        if ordering_stable is False:
            parts.append(
                "Ordering was not stable between two identical requests, so offset- or "
                "page-number-style resumption is unsafe for this collection."
            )
        elif ordering_stable is None:
            parts.append("Ordering stability was not established.")
        if max_page_size is not None:
            parts.append(f"An oversized page request returned {max_page_size} records.")
        parts.append(f"Termination: {termination}.")
        return " ".join(parts)
