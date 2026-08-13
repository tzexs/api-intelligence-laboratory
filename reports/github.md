# API Intelligence Report — GitHub REST API

**Generated:** 2026-08-11T17:35:56+00:00  
**Provider:** GitHub  
**API version:** 2022-11-28  
**Environment:** `production`  
**Corpus tier / role:** A / development  
**Base URL:** `https://api.github.com`  
**Documentation:** https://docs.github.com/en/rest  

> **Summary.** 2432 claim(s) resolved into 2199 conclusion(s). Capabilities ready: none. Blocked: deletion_detection, full_load, incremental_sync. 2 question(s) require human confirmation.

## 1. What sources do we have?

| Kind | Source | Declared version | Bytes | sha256 | Acquired |
|---|---|---|---|---|---|
| `documentation` | statements.yaml | — | 2,575 | `6bc0ac8cca12…` | 2026-08-11 |
| `openapi` | https://raw.githubusercontent.com/github/rest-api-description/main/descriptions/api.github.com/api.github.com.json | 1.1.4 | 12,920,264 | `80850db290cd…` | 2026-08-11 |

**Evidence by kind:** `derived` × 1, `documented` × 28, `experimental` × 4, `inferred` × 115, `observed` × 32, `specified` × 1993

## 2. What did the machine-readable specification tell us?

1993 claim(s) were extracted deterministically from specifications.

`field.exists` × 921, `field.nullable` × 136, `field.type` × 921, `filter.supported` × 13, `operation.exists` × 2

## 3. What did documentation, the provider and the customer tell us?

- **`collection.max_page_size`** on `GET /repos/{owner}/{repo}/issues` = `100`  
  `documented` from statements.yaml @ `#/statements/2` — https://docs.github.com/en/rest/using-the-rest-api/using-pagination-in-the-rest-api -- "The number of results per page (max 100)."
- **`collection.pagination_style`** on `GET /repos/{owner}/{repo}/issues` = `link_header`  
  `documented` from statements.yaml @ `#/statements/3` — https://docs.github.com/en/rest/using-the-rest-api/using-pagination-in-the-rest-api -- "The response will include a link header with the URLs of the next, previous, first, and last pages of results. [Recorded because GitHub's own OpenAPI description does not represent this mechanism, so the specification and the documentation disagree about what is knowable.]"
- **`field.semantic_role`** on `GET /repos/{owner}/{repo}/issues::$[].issue_field_values[].issue_field_id` = `identifier`  
  `documented` from https://raw.githubusercontent.com/github/rest-api-description/main/descriptions/api.github.com/api.github.com.json @ `#/paths/~1repos~1{owner}~1{repo}~1issues/get/responses/200/content/application~1json/schema/items/properties/issue_field_values/items/properties/issue_field_id` — description asserts role: Unique identifier for the issue field.
- **`field.semantic_role`** on `GET /repos/{owner}/{repo}/issues::$[].issue_field_values[].multi_select_options[].id` = `identifier`  
  `documented` from https://raw.githubusercontent.com/github/rest-api-description/main/descriptions/api.github.com/api.github.com.json @ `#/paths/~1repos~1{owner}~1{repo}~1issues/get/responses/200/content/application~1json/schema/items/properties/issue_field_values/items/properties/multi_select_options/items/properties/id` — description asserts role: Unique identifier for the option.
- **`field.semantic_role`** on `GET /repos/{owner}/{repo}/issues::$[].issue_field_values[].single_select_option.id` = `identifier`  
  `documented` from https://raw.githubusercontent.com/github/rest-api-description/main/descriptions/api.github.com/api.github.com.json @ `#/paths/~1repos~1{owner}~1{repo}~1issues/get/responses/200/content/application~1json/schema/items/properties/issue_field_values/items/properties/single_select_option/properties/id` — description asserts role: Unique identifier for the option.
- **`field.semantic_role`** on `GET /repos/{owner}/{repo}/issues::$[].performed_via_github_app.id` = `identifier`  
  `documented` from https://raw.githubusercontent.com/github/rest-api-description/main/descriptions/api.github.com/api.github.com.json @ `#/paths/~1repos~1{owner}~1{repo}~1issues/get/responses/200/content/application~1json/schema/items/properties/performed_via_github_app/properties/id` — description asserts role: Unique identifier of the GitHub app
- **`field.semantic_role`** on `GET /repos/{owner}/{repo}/issues::$[].pinned_comment.id` = `identifier`  
  `documented` from https://raw.githubusercontent.com/github/rest-api-description/main/descriptions/api.github.com/api.github.com.json @ `#/paths/~1repos~1{owner}~1{repo}~1issues/get/responses/200/content/application~1json/schema/items/properties/pinned_comment/properties/id` — description asserts role: Unique identifier of the issue comment
- **`field.semantic_role`** on `GET /repos/{owner}/{repo}/issues::$[].pinned_comment.performed_via_github_app.id` = `identifier`  
  `documented` from https://raw.githubusercontent.com/github/rest-api-description/main/descriptions/api.github.com/api.github.com.json @ `#/paths/~1repos~1{owner}~1{repo}~1issues/get/responses/200/content/application~1json/schema/items/properties/pinned_comment/properties/performed_via_github_app/properties/id` — description asserts role: Unique identifier of the GitHub app
- **`field.semantic_role`** on `GET /repos/{owner}/{repo}/issues::$[].repository.archived` = `soft_delete_flag`  
  `documented` from https://raw.githubusercontent.com/github/rest-api-description/main/descriptions/api.github.com/api.github.com.json @ `#/paths/~1repos~1{owner}~1{repo}~1issues/get/responses/200/content/application~1json/schema/items/properties/repository/properties/archived` — description asserts role: Whether the repository is archived.
- **`field.semantic_role`** on `GET /repos/{owner}/{repo}/issues::$[].repository.id` = `identifier`  
  `documented` from https://raw.githubusercontent.com/github/rest-api-description/main/descriptions/api.github.com/api.github.com.json @ `#/paths/~1repos~1{owner}~1{repo}~1issues/get/responses/200/content/application~1json/schema/items/properties/repository/properties/id` — description asserts role: Unique identifier of the repository
- **`field.semantic_role`** on `GET /repos/{owner}/{repo}/issues::$[].type.created_at` = `creation_time`  
  `documented` from https://raw.githubusercontent.com/github/rest-api-description/main/descriptions/api.github.com/api.github.com.json @ `#/paths/~1repos~1{owner}~1{repo}~1issues/get/responses/200/content/application~1json/schema/items/properties/type/properties/created_at` — description asserts role: The time the issue type created.
- **`field.semantic_role`** on `GET /repos/{owner}/{repo}/issues::$[].type.id` = `identifier`  
  `documented` from https://raw.githubusercontent.com/github/rest-api-description/main/descriptions/api.github.com/api.github.com.json @ `#/paths/~1repos~1{owner}~1{repo}~1issues/get/responses/200/content/application~1json/schema/items/properties/type/properties/id` — description asserts role: The unique identifier of the issue type.
- **`field.semantic_role`** on `GET /repos/{owner}/{repo}/issues::$[].type.node_id` = `identifier`  
  `documented` from https://raw.githubusercontent.com/github/rest-api-description/main/descriptions/api.github.com/api.github.com.json @ `#/paths/~1repos~1{owner}~1{repo}~1issues/get/responses/200/content/application~1json/schema/items/properties/type/properties/node_id` — description asserts role: The node identifier of the issue type.
- **`field.semantic_role`** on `GET /repos/{owner}/{repo}/issues::$[].type.updated_at` = `modification_time`  
  `documented` from https://raw.githubusercontent.com/github/rest-api-description/main/descriptions/api.github.com/api.github.com.json @ `#/paths/~1repos~1{owner}~1{repo}~1issues/get/responses/200/content/application~1json/schema/items/properties/type/properties/updated_at` — description asserts role: The time the issue type last updated.
- **`field.semantic_role`** on `GET /repos/{owner}/{repo}/issues::$[].updated_at` = `modification_time`  
  `documented` from statements.yaml @ `#/statements/0` — https://docs.github.com/en/rest/issues/issues#list-repository-issues -- "Only show results that were last updated after the given time. This is a timestamp in ISO 8601 format. [Transcribed from the description of the `since` query parameter, which is the documentation's clearest statement that issues carry a last-updated instant and that `since` filters on it.]"
- **`filter.supported`** on `GET /repos/{owner}/{repo}/issues::?since` = `True`  
  `documented` from statements.yaml @ `#/statements/1` — https://docs.github.com/en/rest/issues/issues#list-repository-issues -- "Only show results that were last updated after the given time. This is a timestamp in ISO 8601 format."
- **`field.semantic_role`** on `POST /repos/{owner}/{repo}/issues::$.issue_field_values[].issue_field_id` = `identifier`  
  `documented` from https://raw.githubusercontent.com/github/rest-api-description/main/descriptions/api.github.com/api.github.com.json @ `#/paths/~1repos~1{owner}~1{repo}~1issues/post/responses/201/content/application~1json/schema/properties/issue_field_values/items/properties/issue_field_id` — description asserts role: Unique identifier for the issue field.
- **`field.semantic_role`** on `POST /repos/{owner}/{repo}/issues::$.issue_field_values[].multi_select_options[].id` = `identifier`  
  `documented` from https://raw.githubusercontent.com/github/rest-api-description/main/descriptions/api.github.com/api.github.com.json @ `#/paths/~1repos~1{owner}~1{repo}~1issues/post/responses/201/content/application~1json/schema/properties/issue_field_values/items/properties/multi_select_options/items/properties/id` — description asserts role: Unique identifier for the option.
- **`field.semantic_role`** on `POST /repos/{owner}/{repo}/issues::$.issue_field_values[].single_select_option.id` = `identifier`  
  `documented` from https://raw.githubusercontent.com/github/rest-api-description/main/descriptions/api.github.com/api.github.com.json @ `#/paths/~1repos~1{owner}~1{repo}~1issues/post/responses/201/content/application~1json/schema/properties/issue_field_values/items/properties/single_select_option/properties/id` — description asserts role: Unique identifier for the option.
- **`field.semantic_role`** on `POST /repos/{owner}/{repo}/issues::$.performed_via_github_app.id` = `identifier`  
  `documented` from https://raw.githubusercontent.com/github/rest-api-description/main/descriptions/api.github.com/api.github.com.json @ `#/paths/~1repos~1{owner}~1{repo}~1issues/post/responses/201/content/application~1json/schema/properties/performed_via_github_app/properties/id` — description asserts role: Unique identifier of the GitHub app
- **`field.semantic_role`** on `POST /repos/{owner}/{repo}/issues::$.pinned_comment.id` = `identifier`  
  `documented` from https://raw.githubusercontent.com/github/rest-api-description/main/descriptions/api.github.com/api.github.com.json @ `#/paths/~1repos~1{owner}~1{repo}~1issues/post/responses/201/content/application~1json/schema/properties/pinned_comment/properties/id` — description asserts role: Unique identifier of the issue comment
- **`field.semantic_role`** on `POST /repos/{owner}/{repo}/issues::$.pinned_comment.performed_via_github_app.id` = `identifier`  
  `documented` from https://raw.githubusercontent.com/github/rest-api-description/main/descriptions/api.github.com/api.github.com.json @ `#/paths/~1repos~1{owner}~1{repo}~1issues/post/responses/201/content/application~1json/schema/properties/pinned_comment/properties/performed_via_github_app/properties/id` — description asserts role: Unique identifier of the GitHub app
- **`field.semantic_role`** on `POST /repos/{owner}/{repo}/issues::$.repository.archived` = `soft_delete_flag`  
  `documented` from https://raw.githubusercontent.com/github/rest-api-description/main/descriptions/api.github.com/api.github.com.json @ `#/paths/~1repos~1{owner}~1{repo}~1issues/post/responses/201/content/application~1json/schema/properties/repository/properties/archived` — description asserts role: Whether the repository is archived.
- **`field.semantic_role`** on `POST /repos/{owner}/{repo}/issues::$.repository.id` = `identifier`  
  `documented` from https://raw.githubusercontent.com/github/rest-api-description/main/descriptions/api.github.com/api.github.com.json @ `#/paths/~1repos~1{owner}~1{repo}~1issues/post/responses/201/content/application~1json/schema/properties/repository/properties/id` — description asserts role: Unique identifier of the repository
- **`field.semantic_role`** on `POST /repos/{owner}/{repo}/issues::$.type.created_at` = `creation_time`  
  `documented` from https://raw.githubusercontent.com/github/rest-api-description/main/descriptions/api.github.com/api.github.com.json @ `#/paths/~1repos~1{owner}~1{repo}~1issues/post/responses/201/content/application~1json/schema/properties/type/properties/created_at` — description asserts role: The time the issue type created.
- **`field.semantic_role`** on `POST /repos/{owner}/{repo}/issues::$.type.id` = `identifier`  
  `documented` from https://raw.githubusercontent.com/github/rest-api-description/main/descriptions/api.github.com/api.github.com.json @ `#/paths/~1repos~1{owner}~1{repo}~1issues/post/responses/201/content/application~1json/schema/properties/type/properties/id` — description asserts role: The unique identifier of the issue type.
- **`field.semantic_role`** on `POST /repos/{owner}/{repo}/issues::$.type.node_id` = `identifier`  
  `documented` from https://raw.githubusercontent.com/github/rest-api-description/main/descriptions/api.github.com/api.github.com.json @ `#/paths/~1repos~1{owner}~1{repo}~1issues/post/responses/201/content/application~1json/schema/properties/type/properties/node_id` — description asserts role: The node identifier of the issue type.
- **`field.semantic_role`** on `POST /repos/{owner}/{repo}/issues::$.type.updated_at` = `modification_time`  
  `documented` from https://raw.githubusercontent.com/github/rest-api-description/main/descriptions/api.github.com/api.github.com.json @ `#/paths/~1repos~1{owner}~1{repo}~1issues/post/responses/201/content/application~1json/schema/properties/type/properties/updated_at` — description asserts role: The time the issue type last updated.

## 4. What did runtime experiments reveal?

### X-01 — issues (completed)

**Hypothesis.** Paging until the termination signal yields a complete, duplicate-free result set, and the mechanism is determinable from runtime behaviour alone.

**Expected.** A next-page pointer is discoverable; following it terminates; no record appears on two pages; an oversized page size is either clamped or rejected.

**Actual.** style=link_header; pages walked=3; distinct records=15; duplicates=0; termination=not observed: stopped at the 3-page cap

**Observations.**

- page 1: 5 record(s) at $[]; next via Link header rel=next -> present
- page 2: 5 record(s) at $[]; next via Link header rel=next -> present
- page 3: 5 record(s) at $[]; next via Link header rel=next -> present
- no duplicates across 3 page(s) / 15 distinct record(s)
- identical request repeated: id sequence matched
- page size 200 requested, 100 returned: silently clamped. An extractor sizing its own batches from the documented maximum would under-read without any error.
- no termination claim emitted: the walk hit the 3-page cap before the collection ended, so the termination signal was never seen

**Interpretation.** Runtime behaviour indicates link_header pagination. No duplicates were observed across the pages walked. An oversized page request returned 100 records. Termination: not observed: stopped at the 3-page cap.

*Reproducibility: 5 request(s), 300 claim(s); evidence strength: multi-request walk (up to 3 pages) plus a repeat-request ordering check and one oversized-page-size probe.*

### X-02 — issues (completed)

**Hypothesis.** 'Field X is a safe incremental watermark' decomposes into seven independently falsifiable sub-claims, and most APIs fail at least one.

**Expected.** Either a candidate field satisfies all seven sub-claims, or the experiment identifies precisely which one it fails.

**Actual.** candidate=updated_at; presence=pass; parses=pass; advances-on-modification=not tested; filter=pass; duplicate-timestamps=0

**Observations.**

- records located at $[]; 25 sampled
- sub-claim 1 (presence): updated_at usable on 25/25 record(s); 0 null or missing
- sub-claim 2 (parses as timestamp): yes; precision/timezone ['second/utc-z']
- sub-claim 7 (duplicate timestamps): 0 duplicate value(s) among 25 record(s)
- sub-claim 3 (advances on modification): NOT TESTED. No mutation is permitted against this API, so whether the field tracks modification time cannot be demonstrated by observation. It must be confirmed by the provider or the customer.
- sub-claim 4 (server-side filter): CONFIRMED. since=2026-08-11T15:44:32Z excluded all 24 sampled record(s) older than the boundary, and every record returned satisfied the predicate.
- sub-claim 5 (boundary): since=2026-08-11T15:44:33Z returned the record(s) at exactly that instant -> INCLUSIVE (>=). Guessing the wrong one re-reads every boundary record on each run.

**Interpretation.** updated_at is a candidate modification timestamp and parses cleanly (['second/utc-z']). Whether it advances when a record changes was NOT established. This is the decisive sub-claim, it is unprovable without write access, and no amount of documentation substitutes for it.

*Reproducibility: 3 request(s), 2 claim(s); evidence strength: differential probes; sub-claim 3 requires a mutation and is only attempted where writes are permitted.*

### X-03 — issues (completed)

**Hypothesis.** The claim/evidence model can represent agreement, silence and contradiction across sources without losing meaning.

**Expected.** Every resolution lands in exactly one classification; no claim is overwritten; the resolved view is reproducible from the claim set alone.

**Actual.** 2199 resolution(s); 17 contradiction(s); reproducible=True; nothing overwritten=True

**Observations.**

- resolution is reproducible from the claim set alone: True
- 2432 claim(s) -> 2199 resolution(s); classifications: {'agreement': 198, 'contradiction': 17, 'static_only': 1805, 'runtime_only': 72, 'computed_only': 107}
- resolutions landing in exactly one classification: 2199/2199
- CONTRADICTION collection.pagination_style on GET /repos/{owner}/{repo}/issues: accepted 'link_header', retained ['page_number'] -- accepted 'link_header' over ['page_number']; strongest support is observed (authority 5 for collection.pagination_style); corroborated by 2 independent evidence kinds; contradicted by inferred, which carries materially less authority for this predicate; recorded but not treated as grounds for doubt
- CONTRADICTION field.nullable on GET /repos/{owner}/{repo}/issues::$[].body: accepted False, retained [True] -- accepted False over [True]; strongest support is observed (authority 4 for field.nullable); capped at medium: credibly contradicted by specified
- CONTRADICTION field.nullable on GET /repos/{owner}/{repo}/issues::$[].closed_at: accepted False, retained [True] -- accepted False over [True]; strongest support is observed (authority 4 for field.nullable); capped at medium: credibly contradicted by specified
- CONTRADICTION field.nullable on GET /repos/{owner}/{repo}/issues::$[].closed_by: accepted False, retained [True] -- accepted False over [True]; strongest support is observed (authority 4 for field.nullable); capped at medium: credibly contradicted by specified
- CONTRADICTION field.nullable on GET /repos/{owner}/{repo}/issues::$[].closed_by.gravatar_id: accepted False, retained [True] -- accepted False over [True]; strongest support is observed (authority 4 for field.nullable); capped at medium: credibly contradicted by specified
- CONTRADICTION field.nullable on GET /repos/{owner}/{repo}/issues::$[].pull_request.diff_url: accepted False, retained [True] -- accepted False over [True]; strongest support is observed (authority 4 for field.nullable); capped at medium: credibly contradicted by specified
- CONTRADICTION field.nullable on GET /repos/{owner}/{repo}/issues::$[].pull_request.html_url: accepted False, retained [True] -- accepted False over [True]; strongest support is observed (authority 4 for field.nullable); capped at medium: credibly contradicted by specified
- CONTRADICTION field.nullable on GET /repos/{owner}/{repo}/issues::$[].pull_request.patch_url: accepted False, retained [True] -- accepted False over [True]; strongest support is observed (authority 4 for field.nullable); capped at medium: credibly contradicted by specified
- CONTRADICTION field.nullable on GET /repos/{owner}/{repo}/issues::$[].pull_request.url: accepted False, retained [True] -- accepted False over [True]; strongest support is observed (authority 4 for field.nullable); capped at medium: credibly contradicted by specified
- CONTRADICTION field.nullable on GET /repos/{owner}/{repo}/issues::$[].user: accepted False, retained [True] -- accepted False over [True]; strongest support is observed (authority 4 for field.nullable); capped at medium: credibly contradicted by specified
- all contradicted values still present in the store: True
- source-table score: computed carried collection.pagination_style 1 time(s), contradicted 1 (100%)
- source-table score: static carried field.nullable 136 time(s), contradicted 10 (7%)
- source-table score: static carried field.type 921 time(s), contradicted 6 (1%)

**Interpretation.** The model represented every resolution in exactly one classification without overwriting any claim. 198 fact(s) were corroborated across source families, 1805 rest on the specification alone, and 72 were discoverable only by calling the API. The runtime-only group is the direct measure of what no amount of specification reading would have told us. 17 contradiction(s) were retained as explicit disagreement rather than silently resolved.

*Reproducibility: 0 request(s), 0 claim(s); evidence strength: structural check over the stored claim set; no requests issued.*

## 5. What contradicted the documentation?

### `collection.pagination_style` on `GET /repos/{owner}/{repo}/issues`

```text
documented, observed:
    link_header
inferred:
    page_number

Evidence:
    `observed` from run `run-20260811T173541Z` interaction `int_77fc8a7d7080a103161a72a0dec7f2ae` — determined from runtime behaviour: Link header rel=next
    `documented` from statements.yaml @ `#/statements/3` — https://docs.github.com/en/rest/using-the-rest-api/using-pagination-in-the-rest-api -- "The response will include a link header with the URLs of the next, previous, first, and last pages of results. [Recorded because GitHub's own OpenAPI description does not represent this mechanism, so the specification and the documentation disagree about what is knowable.]"
    `inferred` from https://raw.githubusercontent.com/github/rest-api-description/main/descriptions/api.github.com/api.github.com.json @ `#/paths/~1repos~1{owner}~1{repo}~1issues/get/parameters` — nominated by parameter-name heuristic v0 from ['assignee', 'creator', 'direction', 'issue_field_values', 'labels', 'mentioned', 'milestone', 'page', 'per_page', 'since', 'sort', 'state', 'type']; requires validation

Potential ingestion impact:
    An extractor built from the contradicted source would page incorrectly — typically re-reading page one indefinitely or terminating after one page.

Confidence:
    very_high — strongest support is observed (authority 5 for collection.pagination_style); corroborated by 2 independent evidence kinds; contradicted by inferred, which carries materially less authority for this predicate; recorded but not treated as grounds for doubt
```

### `field.nullable` on `GET /repos/{owner}/{repo}/issues::$[].body`

```text
observed:
    False
specified:
    True

Evidence:
    `observed` from run `run-20260811T173541Z` interaction `int_77fc8a7d7080a103161a72a0dec7f2ae` — never null and never absent across 15 occurrence(s); this is a bounded observation, not a guarantee
    `specified` from https://raw.githubusercontent.com/github/rest-api-description/main/descriptions/api.github.com/api.github.com.json @ `#/paths/~1repos~1{owner}~1{repo}~1issues/get/responses/200/content/application~1json/schema/items/properties/body` — declared nullability

Potential ingestion impact:
    Records with a null watermark never appear in any incremental run.

Confidence:
    medium — strongest support is observed (authority 4 for field.nullable); capped at medium: credibly contradicted by specified
```

### `field.nullable` on `GET /repos/{owner}/{repo}/issues::$[].closed_at`

```text
observed:
    False
specified:
    True

Evidence:
    `observed` from run `run-20260811T173541Z` interaction `int_77fc8a7d7080a103161a72a0dec7f2ae` — never null and never absent across 15 occurrence(s); this is a bounded observation, not a guarantee
    `specified` from https://raw.githubusercontent.com/github/rest-api-description/main/descriptions/api.github.com/api.github.com.json @ `#/paths/~1repos~1{owner}~1{repo}~1issues/get/responses/200/content/application~1json/schema/items/properties/closed_at` — declared nullability

Potential ingestion impact:
    Records with a null watermark never appear in any incremental run.

Confidence:
    medium — strongest support is observed (authority 4 for field.nullable); capped at medium: credibly contradicted by specified
```

### `field.nullable` on `GET /repos/{owner}/{repo}/issues::$[].closed_by`

```text
observed:
    False
specified:
    True

Evidence:
    `observed` from run `run-20260811T173541Z` interaction `int_77fc8a7d7080a103161a72a0dec7f2ae` — never null and never absent across 15 occurrence(s); this is a bounded observation, not a guarantee
    `specified` from https://raw.githubusercontent.com/github/rest-api-description/main/descriptions/api.github.com/api.github.com.json @ `#/paths/~1repos~1{owner}~1{repo}~1issues/get/responses/200/content/application~1json/schema/items/properties/closed_by` — declared nullability

Potential ingestion impact:
    Records with a null watermark never appear in any incremental run.

Confidence:
    medium — strongest support is observed (authority 4 for field.nullable); capped at medium: credibly contradicted by specified
```

### `field.nullable` on `GET /repos/{owner}/{repo}/issues::$[].closed_by.gravatar_id`

```text
observed:
    False
specified:
    True

Evidence:
    `observed` from run `run-20260811T173541Z` interaction `int_77fc8a7d7080a103161a72a0dec7f2ae` — never null and never absent across 15 occurrence(s); this is a bounded observation, not a guarantee
    `specified` from https://raw.githubusercontent.com/github/rest-api-description/main/descriptions/api.github.com/api.github.com.json @ `#/paths/~1repos~1{owner}~1{repo}~1issues/get/responses/200/content/application~1json/schema/items/properties/closed_by/properties/gravatar_id` — declared nullability

Potential ingestion impact:
    Records with a null watermark never appear in any incremental run.

Confidence:
    medium — strongest support is observed (authority 4 for field.nullable); capped at medium: credibly contradicted by specified
```

### `field.nullable` on `GET /repos/{owner}/{repo}/issues::$[].pull_request.diff_url`

```text
observed:
    False
specified:
    True

Evidence:
    `observed` from run `run-20260811T173541Z` interaction `int_77fc8a7d7080a103161a72a0dec7f2ae` — never null and never absent across 11 occurrence(s); this is a bounded observation, not a guarantee
    `specified` from https://raw.githubusercontent.com/github/rest-api-description/main/descriptions/api.github.com/api.github.com.json @ `#/paths/~1repos~1{owner}~1{repo}~1issues/get/responses/200/content/application~1json/schema/items/properties/pull_request/properties/diff_url` — declared nullability

Potential ingestion impact:
    Records with a null watermark never appear in any incremental run.

Confidence:
    medium — strongest support is observed (authority 4 for field.nullable); capped at medium: credibly contradicted by specified
```

### `field.nullable` on `GET /repos/{owner}/{repo}/issues::$[].pull_request.html_url`

```text
observed:
    False
specified:
    True

Evidence:
    `observed` from run `run-20260811T173541Z` interaction `int_77fc8a7d7080a103161a72a0dec7f2ae` — never null and never absent across 11 occurrence(s); this is a bounded observation, not a guarantee
    `specified` from https://raw.githubusercontent.com/github/rest-api-description/main/descriptions/api.github.com/api.github.com.json @ `#/paths/~1repos~1{owner}~1{repo}~1issues/get/responses/200/content/application~1json/schema/items/properties/pull_request/properties/html_url` — declared nullability

Potential ingestion impact:
    Records with a null watermark never appear in any incremental run.

Confidence:
    medium — strongest support is observed (authority 4 for field.nullable); capped at medium: credibly contradicted by specified
```

### `field.nullable` on `GET /repos/{owner}/{repo}/issues::$[].pull_request.patch_url`

```text
observed:
    False
specified:
    True

Evidence:
    `observed` from run `run-20260811T173541Z` interaction `int_77fc8a7d7080a103161a72a0dec7f2ae` — never null and never absent across 11 occurrence(s); this is a bounded observation, not a guarantee
    `specified` from https://raw.githubusercontent.com/github/rest-api-description/main/descriptions/api.github.com/api.github.com.json @ `#/paths/~1repos~1{owner}~1{repo}~1issues/get/responses/200/content/application~1json/schema/items/properties/pull_request/properties/patch_url` — declared nullability

Potential ingestion impact:
    Records with a null watermark never appear in any incremental run.

Confidence:
    medium — strongest support is observed (authority 4 for field.nullable); capped at medium: credibly contradicted by specified
```

### `field.nullable` on `GET /repos/{owner}/{repo}/issues::$[].pull_request.url`

```text
observed:
    False
specified:
    True

Evidence:
    `observed` from run `run-20260811T173541Z` interaction `int_77fc8a7d7080a103161a72a0dec7f2ae` — never null and never absent across 11 occurrence(s); this is a bounded observation, not a guarantee
    `specified` from https://raw.githubusercontent.com/github/rest-api-description/main/descriptions/api.github.com/api.github.com.json @ `#/paths/~1repos~1{owner}~1{repo}~1issues/get/responses/200/content/application~1json/schema/items/properties/pull_request/properties/url` — declared nullability

Potential ingestion impact:
    Records with a null watermark never appear in any incremental run.

Confidence:
    medium — strongest support is observed (authority 4 for field.nullable); capped at medium: credibly contradicted by specified
```

### `field.nullable` on `GET /repos/{owner}/{repo}/issues::$[].user`

```text
observed:
    False
specified:
    True

Evidence:
    `observed` from run `run-20260811T173541Z` interaction `int_77fc8a7d7080a103161a72a0dec7f2ae` — never null and never absent across 15 occurrence(s); this is a bounded observation, not a guarantee
    `specified` from https://raw.githubusercontent.com/github/rest-api-description/main/descriptions/api.github.com/api.github.com.json @ `#/paths/~1repos~1{owner}~1{repo}~1issues/get/responses/200/content/application~1json/schema/items/properties/user` — declared nullability

Potential ingestion impact:
    Records with a null watermark never appear in any incremental run.

Confidence:
    medium — strongest support is observed (authority 4 for field.nullable); capped at medium: credibly contradicted by specified
```

### `field.nullable` on `GET /repos/{owner}/{repo}/issues::$[].user.gravatar_id`

```text
observed:
    False
specified:
    True

Evidence:
    `observed` from run `run-20260811T173541Z` interaction `int_77fc8a7d7080a103161a72a0dec7f2ae` — never null and never absent across 15 occurrence(s); this is a bounded observation, not a guarantee
    `specified` from https://raw.githubusercontent.com/github/rest-api-description/main/descriptions/api.github.com/api.github.com.json @ `#/paths/~1repos~1{owner}~1{repo}~1issues/get/responses/200/content/application~1json/schema/items/properties/user/properties/gravatar_id` — declared nullability

Potential ingestion impact:
    Records with a null watermark never appear in any incremental run.

Confidence:
    medium — strongest support is observed (authority 4 for field.nullable); capped at medium: credibly contradicted by specified
```

### `field.type` on `GET /repos/{owner}/{repo}/issues::$[].assignee`

```text
observed:
    null
specified:
    object

Evidence:
    `observed` from run `run-20260811T173541Z` interaction `int_77fc8a7d7080a103161a72a0dec7f2ae` — observed types {'null': 15} over 15 occurrence(s)
    `specified` from https://raw.githubusercontent.com/github/rest-api-description/main/descriptions/api.github.com/api.github.com.json @ `#/paths/~1repos~1{owner}~1{repo}~1issues/get/responses/200/content/application~1json/schema/items/properties/assignee` — type=object format=None

Potential ingestion impact:
    Downstream logic depending on this value would behave as though it were something other than 'null'.

Confidence:
    medium — strongest support is observed (authority 4 for field.type); capped at medium: credibly contradicted by specified
```

### `field.type` on `GET /repos/{owner}/{repo}/issues::$[].milestone`

```text
observed:
    null
specified:
    object

Evidence:
    `observed` from run `run-20260811T173541Z` interaction `int_77fc8a7d7080a103161a72a0dec7f2ae` — observed types {'null': 15} over 15 occurrence(s)
    `specified` from https://raw.githubusercontent.com/github/rest-api-description/main/descriptions/api.github.com/api.github.com.json @ `#/paths/~1repos~1{owner}~1{repo}~1issues/get/responses/200/content/application~1json/schema/items/properties/milestone` — type=object format=None

Potential ingestion impact:
    Downstream logic depending on this value would behave as though it were something other than 'null'.

Confidence:
    medium — strongest support is observed (authority 4 for field.type); capped at medium: credibly contradicted by specified
```

### `field.type` on `GET /repos/{owner}/{repo}/issues::$[].performed_via_github_app`

```text
observed:
    null
specified:
    object

Evidence:
    `observed` from run `run-20260811T173541Z` interaction `int_77fc8a7d7080a103161a72a0dec7f2ae` — observed types {'null': 15} over 15 occurrence(s)
    `specified` from https://raw.githubusercontent.com/github/rest-api-description/main/descriptions/api.github.com/api.github.com.json @ `#/paths/~1repos~1{owner}~1{repo}~1issues/get/responses/200/content/application~1json/schema/items/properties/performed_via_github_app` — type=object format=None

Potential ingestion impact:
    Downstream logic depending on this value would behave as though it were something other than 'null'.

Confidence:
    medium — strongest support is observed (authority 4 for field.type); capped at medium: credibly contradicted by specified
```

### `field.type` on `GET /repos/{owner}/{repo}/issues::$[].pinned_comment`

```text
observed:
    null
specified:
    object

Evidence:
    `observed` from run `run-20260811T173541Z` interaction `int_77fc8a7d7080a103161a72a0dec7f2ae` — observed types {'null': 4} over 4 occurrence(s)
    `specified` from https://raw.githubusercontent.com/github/rest-api-description/main/descriptions/api.github.com/api.github.com.json @ `#/paths/~1repos~1{owner}~1{repo}~1issues/get/responses/200/content/application~1json/schema/items/properties/pinned_comment` — type=object format=None

Potential ingestion impact:
    Downstream logic depending on this value would behave as though it were something other than 'null'.

Confidence:
    medium — strongest support is observed (authority 4 for field.type); capped at medium: credibly contradicted by specified
```

### `field.type` on `GET /repos/{owner}/{repo}/issues::$[].pull_request.merged_at`

```text
observed:
    null
specified:
    timestamp

Evidence:
    `observed` from run `run-20260811T173541Z` interaction `int_77fc8a7d7080a103161a72a0dec7f2ae` — observed types {'null': 11} over 11 occurrence(s)
    `specified` from https://raw.githubusercontent.com/github/rest-api-description/main/descriptions/api.github.com/api.github.com.json @ `#/paths/~1repos~1{owner}~1{repo}~1issues/get/responses/200/content/application~1json/schema/items/properties/pull_request/properties/merged_at` — type=string format=date-time

Potential ingestion impact:
    Downstream logic depending on this value would behave as though it were something other than 'null'.

Confidence:
    medium — strongest support is observed (authority 4 for field.type); capped at medium: credibly contradicted by specified
```

### `field.type` on `GET /repos/{owner}/{repo}/issues::$[].type`

```text
observed:
    null
specified:
    object

Evidence:
    `observed` from run `run-20260811T173541Z` interaction `int_77fc8a7d7080a103161a72a0dec7f2ae` — observed types {'null': 15} over 15 occurrence(s)
    `specified` from https://raw.githubusercontent.com/github/rest-api-description/main/descriptions/api.github.com/api.github.com.json @ `#/paths/~1repos~1{owner}~1{repo}~1issues/get/responses/200/content/application~1json/schema/items/properties/type` — type=object format=None

Potential ingestion impact:
    Downstream logic depending on this value would behave as though it were something other than 'null'.

Confidence:
    medium — strongest support is observed (authority 4 for field.type); capped at medium: credibly contradicted by specified
```

## 6. What could only be learned by calling the API?

| Classification | Count | Meaning |
|---|---|---|
| `agreement` | 198 | corroborated across source families |
| `computed_only` | 107 | derived or inferred; not directly evidenced |
| `contradiction` | 17 | sources disagree; all values retained |
| `runtime_only` | 72 | **discoverable only by calling the API** |
| `static_only` | 1805 | asserted by spec or docs, never verified at runtime |

Facts no amount of specification reading would have produced:

- `field.nullable` on `GET /repos/{owner}/{repo}/issues::$[].assignees` = `False`
- `field.nullable` on `GET /repos/{owner}/{repo}/issues::$[].author_association` = `False`
- `field.nullable` on `GET /repos/{owner}/{repo}/issues::$[].closed_by.avatar_url` = `False`
- `field.nullable` on `GET /repos/{owner}/{repo}/issues::$[].closed_by.events_url` = `False`
- `field.nullable` on `GET /repos/{owner}/{repo}/issues::$[].closed_by.followers_url` = `False`
- `field.nullable` on `GET /repos/{owner}/{repo}/issues::$[].closed_by.following_url` = `False`
- `field.nullable` on `GET /repos/{owner}/{repo}/issues::$[].closed_by.gists_url` = `False`
- `field.nullable` on `GET /repos/{owner}/{repo}/issues::$[].closed_by.html_url` = `False`
- `field.nullable` on `GET /repos/{owner}/{repo}/issues::$[].closed_by.id` = `False`
- `field.nullable` on `GET /repos/{owner}/{repo}/issues::$[].closed_by.login` = `False`
- `field.nullable` on `GET /repos/{owner}/{repo}/issues::$[].closed_by.node_id` = `False`
- `field.nullable` on `GET /repos/{owner}/{repo}/issues::$[].closed_by.organizations_url` = `False`
- `field.nullable` on `GET /repos/{owner}/{repo}/issues::$[].closed_by.received_events_url` = `False`
- `field.nullable` on `GET /repos/{owner}/{repo}/issues::$[].closed_by.repos_url` = `False`
- `field.nullable` on `GET /repos/{owner}/{repo}/issues::$[].closed_by.site_admin` = `False`
- `field.nullable` on `GET /repos/{owner}/{repo}/issues::$[].closed_by.starred_url` = `False`
- `field.nullable` on `GET /repos/{owner}/{repo}/issues::$[].closed_by.subscriptions_url` = `False`
- `field.nullable` on `GET /repos/{owner}/{repo}/issues::$[].closed_by.type` = `False`
- `field.nullable` on `GET /repos/{owner}/{repo}/issues::$[].closed_by.url` = `False`
- `field.nullable` on `GET /repos/{owner}/{repo}/issues::$[].closed_by.user_view_type` = `False`

## 7. What can we safely do? (capability gates)

### `full_load` on `GET /repos/{owner}/{repo}/issues` — **BLOCKED**

Read every record of a collection exactly once. Requirements satisfied: 4/5.

| Requirement | Why it is unsatisfied | Who can settle it |
|---|---|---|
| **FL-3** The termination condition is known, so extraction can stop correctly | no_claim: nothing is claimed about collection.pagination_termination for GET /repos/{owner}/{repo}/issues | `experiment` |

<details><summary>Satisfied requirements</summary>

- **FL-1** The collection endpoint actually responds successfully — True at very_high (strongest support is observed (authority 5 for operation.reachable))
- **FL-2** The pagination mechanism is known — 'link_header' at very_high (strongest support is observed (authority 5 for collection.pagination_style); corroborated by 2 independent evidence kinds; contradicted by inferred, which carries materially less authority for this predicate; recorded but not treated as grounds for doubt)
- **FL-4** Records carry a stable identifier, so duplicates can be detected — 'identifier' at high (strongest support is derived (authority 3 for field.semantic_role); corroborated by 2 independent evidence kinds)
- **FL-5** Whether ordering is stable across pages is known -- unstable ordering silently duplicates and drops records at page boundaries — True at very_high (strongest support is experimental (authority 5 for ordering.guaranteed))

</details>

### `incremental_sync` on `GET /repos/{owner}/{repo}/issues` — **BLOCKED**

Read only records changed since the last run, without loss. Requirements satisfied: 5/6.

Also blocked by unmet prerequisite gate(s): full_load.

| Requirement | Why it is unsatisfied | Who can settle it |
|---|---|---|
| **IN-3** The field DEMONSTRABLY advances when a record is modified -- not merely described as doing so | evidence_kind_missing: supported only by [documented, inferred]; requires one of [experimental] | `mutating_experiment` |

<details><summary>Satisfied requirements</summary>

- **IN-1** A field is a candidate modification timestamp — 'modification_time' at medium (strongest support is documented (authority 2 for field.semantic_role); corroborated by 2 independent evidence kinds)
- **IN-2** That field really parses as a timestamp in live responses — 'timestamp' at very_high (strongest support is observed (authority 4 for field.type); corroborated by 2 independent evidence kinds)
- **IN-4** A server-side filter on that field exists and actually filters — True at very_high (strongest support is experimental (authority 5 for filter.supported))
- **IN-5** The filter boundary is known to be inclusive or exclusive -- guessing either re-reads or silently skips records at the watermark — True at very_high (strongest support is experimental (authority 5 for filter.boundary_inclusive))
- **IN-6** The watermark field is never null -- a nullable watermark drops records from every incremental run without error — False at high (strongest support is observed (authority 4 for field.nullable))

</details>

### `deletion_detection` on `GET /repos/{owner}/{repo}/issues` — **BLOCKED**

Learn that a record was deleted, rather than inferring it from absence. Requirements satisfied: 0/1.

Also blocked by unmet prerequisite gate(s): full_load.

| Requirement | Why it is unsatisfied | Who can settle it |
|---|---|---|
| **DL-1** How deletions become observable is known | no_claim: nothing is claimed about deletion.observability for GET /repos/{owner}/{repo}/issues | `human` |

## 8. What requires a human?

2 question(s) cannot be answered by any experiment we are permitted to run against this API:

- **IN-3** — For GET /repos/{owner}/{repo}/issues::$[].updated_at: we have only weaker evidence. Can this be demonstrated rather than asserted -- The field DEMONSTRABLY advances when a record is modified -- not merely described as doing so?  
  *Why:* 'incremental_sync' cannot be planned safely without it (supported only by [documented, inferred]; requires one of [experimental])  
  *How to answer:* Mutate a record in a sandbox and observe the field advance. Against a read-only production API this is unprovable and must be confirmed by the provider or the customer.
- **DL-1** — For GET /repos/{owner}/{repo}/issues: nothing is known. How deletions become observable is known?  
  *Why:* 'deletion_detection' cannot be planned safely without it (nothing is claimed about deletion.observability for GET /repos/{owner}/{repo}/issues)  
  *How to answer:* No read-only experiment can prove that deletions are observable, because absence of a tombstone is indistinguishable from absence of a deletion. Requires provider documentation or customer confirmation.

A further 1 question(s) are answerable by experiment:

- **FL-3** (experiment) — Page to the end of a bounded collection and record the final signal.

## 9. What remains unknown?

- `auth.scheme_required` — no claim from any source
- `auth.credential_location` — no claim from any source
- `collection.pagination_termination` — no claim from any source
- `error.taxonomy` — no claim from any source
- `deletion.observability` — no claim from any source

## 10. Resolved knowledge

### Collection `GET /repos/{owner}/{repo}/issues`

| Subject | Predicate | Value | Confidence | Status | Sources |
|---|---|---|---|---|---|
| `GET /repos/{owner}/{repo}/issues` | `collection.max_page_size` | `100` | very_high | accepted | documented, experimental |
| `GET /repos/{owner}/{repo}/issues` | `collection.pagination_style` | `link_header` | very_high | accepted | documented, inferred, observed |
| `GET /repos/{owner}/{repo}/issues` | `operation.exists` | `True` | high | accepted | specified |
| `GET /repos/{owner}/{repo}/issues` | `operation.reachable` | `True` | very_high | accepted | observed |
| `GET /repos/{owner}/{repo}/issues` | `ordering.guaranteed` | `True` | very_high | accepted | experimental |

**Fields (461)**

| Subject | Predicate | Value | Confidence | Status | Sources |
|---|---|---|---|---|---|
| `$[]` | `field.exists` | `True` | very_high | accepted | observed, specified |
| `$[]` | `field.type` | `object` | very_high | accepted | observed, specified |
| `$[].active_lock_reason` | `field.exists` | `True` | very_high | accepted | observed, specified |
| `$[].active_lock_reason` | `field.nullable` | `True` | very_high | accepted | observed, specified |
| `$[].active_lock_reason` | `field.type` | `string` | very_high | accepted | observed, specified |
| `$[].assignee` | `field.exists` | `True` | very_high | accepted | observed, specified |
| `$[].assignee` | `field.nullable` | `True` | very_high | accepted | observed, specified |
| `$[].assignee` | `field.type` | `null` | medium | supported | observed, specified |
| `$[].assignee.avatar_url` | `field.exists` | `True` | high | accepted | specified |
| `$[].assignee.avatar_url` | `field.type` | `string` | medium | supported | specified |
| `$[].assignee.email` | `field.exists` | `True` | high | accepted | specified |
| `$[].assignee.email` | `field.nullable` | `True` | medium | supported | specified |
| `$[].assignee.email` | `field.type` | `string` | medium | supported | specified |
| `$[].assignee.events_url` | `field.exists` | `True` | high | accepted | specified |
| `$[].assignee.events_url` | `field.type` | `string` | medium | supported | specified |
| `$[].assignee.followers_url` | `field.exists` | `True` | high | accepted | specified |
| `$[].assignee.followers_url` | `field.type` | `string` | medium | supported | specified |
| `$[].assignee.following_url` | `field.exists` | `True` | high | accepted | specified |
| `$[].assignee.following_url` | `field.type` | `string` | medium | supported | specified |
| `$[].assignee.gists_url` | `field.exists` | `True` | high | accepted | specified |
| `$[].assignee.gists_url` | `field.type` | `string` | medium | supported | specified |
| `$[].assignee.gravatar_id` | `field.exists` | `True` | high | accepted | specified |
| `$[].assignee.gravatar_id` | `field.nullable` | `True` | medium | supported | specified |
| `$[].assignee.gravatar_id` | `field.semantic_role` | `identifier` | very_low | supported | inferred |
| `$[].assignee.gravatar_id` | `field.type` | `string` | medium | supported | specified |
| `$[].assignee.html_url` | `field.exists` | `True` | high | accepted | specified |
| `$[].assignee.html_url` | `field.type` | `string` | medium | supported | specified |
| `$[].assignee.id` | `field.exists` | `True` | high | accepted | specified |
| `$[].assignee.id` | `field.semantic_role` | `identifier` | very_low | supported | inferred |
| `$[].assignee.id` | `field.type` | `integer` | medium | supported | specified |
| `$[].assignee.login` | `field.exists` | `True` | high | accepted | specified |
| `$[].assignee.login` | `field.type` | `string` | medium | supported | specified |
| `$[].assignee.name` | `field.exists` | `True` | high | accepted | specified |
| `$[].assignee.name` | `field.nullable` | `True` | medium | supported | specified |
| `$[].assignee.name` | `field.type` | `string` | medium | supported | specified |
| `$[].assignee.node_id` | `field.exists` | `True` | high | accepted | specified |
| `$[].assignee.node_id` | `field.semantic_role` | `identifier` | very_low | supported | inferred |
| `$[].assignee.node_id` | `field.type` | `string` | medium | supported | specified |
| `$[].assignee.organizations_url` | `field.exists` | `True` | high | accepted | specified |
| `$[].assignee.organizations_url` | `field.type` | `string` | medium | supported | specified |
| `$[].assignee.received_events_url` | `field.exists` | `True` | high | accepted | specified |
| `$[].assignee.received_events_url` | `field.type` | `string` | medium | supported | specified |
| `$[].assignee.repos_url` | `field.exists` | `True` | high | accepted | specified |
| `$[].assignee.repos_url` | `field.type` | `string` | medium | supported | specified |
| `$[].assignee.site_admin` | `field.exists` | `True` | high | accepted | specified |
| `$[].assignee.site_admin` | `field.type` | `boolean` | medium | supported | specified |
| `$[].assignee.starred_at` | `field.exists` | `True` | high | accepted | specified |
| `$[].assignee.starred_at` | `field.type` | `string` | medium | supported | specified |
| `$[].assignee.starred_url` | `field.exists` | `True` | high | accepted | specified |
| `$[].assignee.starred_url` | `field.type` | `string` | medium | supported | specified |
| `$[].assignee.subscriptions_url` | `field.exists` | `True` | high | accepted | specified |
| `$[].assignee.subscriptions_url` | `field.type` | `string` | medium | supported | specified |
| `$[].assignee.type` | `field.exists` | `True` | high | accepted | specified |
| `$[].assignee.type` | `field.type` | `string` | medium | supported | specified |
| `$[].assignee.url` | `field.exists` | `True` | high | accepted | specified |
| `$[].assignee.url` | `field.type` | `string` | medium | supported | specified |
| `$[].assignee.user_view_type` | `field.exists` | `True` | high | accepted | specified |
| `$[].assignee.user_view_type` | `field.type` | `string` | medium | supported | specified |
| `$[].assignees` | `field.exists` | `True` | very_high | accepted | observed, specified |
| `$[].assignees` | `field.nullable` | `False` | high | accepted | observed |
| `$[].assignees` | `field.type` | `array` | very_high | accepted | observed, specified |
| `$[].assignees[]` | `field.exists` | `True` | high | accepted | specified |
| `$[].assignees[]` | `field.type` | `object` | medium | supported | specified |
| `$[].assignees[].avatar_url` | `field.exists` | `True` | high | accepted | specified |
| `$[].assignees[].avatar_url` | `field.type` | `string` | medium | supported | specified |
| `$[].assignees[].email` | `field.exists` | `True` | high | accepted | specified |
| `$[].assignees[].email` | `field.nullable` | `True` | medium | supported | specified |
| `$[].assignees[].email` | `field.type` | `string` | medium | supported | specified |
| `$[].assignees[].events_url` | `field.exists` | `True` | high | accepted | specified |
| `$[].assignees[].events_url` | `field.type` | `string` | medium | supported | specified |
| `$[].assignees[].followers_url` | `field.exists` | `True` | high | accepted | specified |
| `$[].assignees[].followers_url` | `field.type` | `string` | medium | supported | specified |
| `$[].assignees[].following_url` | `field.exists` | `True` | high | accepted | specified |
| `$[].assignees[].following_url` | `field.type` | `string` | medium | supported | specified |
| `$[].assignees[].gists_url` | `field.exists` | `True` | high | accepted | specified |
| `$[].assignees[].gists_url` | `field.type` | `string` | medium | supported | specified |
| `$[].assignees[].gravatar_id` | `field.exists` | `True` | high | accepted | specified |
| `$[].assignees[].gravatar_id` | `field.nullable` | `True` | medium | supported | specified |
| `$[].assignees[].gravatar_id` | `field.semantic_role` | `identifier` | very_low | supported | inferred |
| `$[].assignees[].gravatar_id` | `field.type` | `string` | medium | supported | specified |
| `$[].assignees[].html_url` | `field.exists` | `True` | high | accepted | specified |
| `$[].assignees[].html_url` | `field.type` | `string` | medium | supported | specified |
| `$[].assignees[].id` | `field.exists` | `True` | high | accepted | specified |
| `$[].assignees[].id` | `field.semantic_role` | `identifier` | very_low | supported | inferred |
| `$[].assignees[].id` | `field.type` | `integer` | medium | supported | specified |
| `$[].assignees[].login` | `field.exists` | `True` | high | accepted | specified |
| `$[].assignees[].login` | `field.type` | `string` | medium | supported | specified |
| `$[].assignees[].name` | `field.exists` | `True` | high | accepted | specified |
| `$[].assignees[].name` | `field.nullable` | `True` | medium | supported | specified |
| `$[].assignees[].name` | `field.type` | `string` | medium | supported | specified |
| `$[].assignees[].node_id` | `field.exists` | `True` | high | accepted | specified |
| `$[].assignees[].node_id` | `field.semantic_role` | `identifier` | very_low | supported | inferred |
| `$[].assignees[].node_id` | `field.type` | `string` | medium | supported | specified |
| `$[].assignees[].organizations_url` | `field.exists` | `True` | high | accepted | specified |
| `$[].assignees[].organizations_url` | `field.type` | `string` | medium | supported | specified |
| `$[].assignees[].received_events_url` | `field.exists` | `True` | high | accepted | specified |
| `$[].assignees[].received_events_url` | `field.type` | `string` | medium | supported | specified |
| `$[].assignees[].repos_url` | `field.exists` | `True` | high | accepted | specified |
| `$[].assignees[].repos_url` | `field.type` | `string` | medium | supported | specified |
| `$[].assignees[].site_admin` | `field.exists` | `True` | high | accepted | specified |
| `$[].assignees[].site_admin` | `field.type` | `boolean` | medium | supported | specified |
| `$[].assignees[].starred_at` | `field.exists` | `True` | high | accepted | specified |
| `$[].assignees[].starred_at` | `field.type` | `string` | medium | supported | specified |
| `$[].assignees[].starred_url` | `field.exists` | `True` | high | accepted | specified |
| `$[].assignees[].starred_url` | `field.type` | `string` | medium | supported | specified |
| `$[].assignees[].subscriptions_url` | `field.exists` | `True` | high | accepted | specified |
| `$[].assignees[].subscriptions_url` | `field.type` | `string` | medium | supported | specified |
| `$[].assignees[].type` | `field.exists` | `True` | high | accepted | specified |
| `$[].assignees[].type` | `field.type` | `string` | medium | supported | specified |
| `$[].assignees[].url` | `field.exists` | `True` | high | accepted | specified |
| `$[].assignees[].url` | `field.type` | `string` | medium | supported | specified |
| `$[].assignees[].user_view_type` | `field.exists` | `True` | high | accepted | specified |
| `$[].assignees[].user_view_type` | `field.type` | `string` | medium | supported | specified |
| `$[].author_association` | `field.exists` | `True` | very_high | accepted | observed, specified |
| `$[].author_association` | `field.nullable` | `False` | high | accepted | observed |
| `$[].author_association` | `field.type` | `string` | very_high | accepted | observed, specified |
| `$[].body` | `field.exists` | `True` | very_high | accepted | observed, specified |
| `$[].body` | `field.nullable` | `False` | medium | supported | observed, specified |
| `$[].body` | `field.type` | `string` | very_high | accepted | observed, specified |
| `$[].body_html` | `field.exists` | `True` | high | accepted | specified |
| `$[].body_html` | `field.type` | `string` | medium | supported | specified |
| `$[].body_text` | `field.exists` | `True` | high | accepted | specified |
| `$[].body_text` | `field.type` | `string` | medium | supported | specified |
| `$[].closed_at` | `field.exists` | `True` | very_high | accepted | observed, specified |
| `$[].closed_at` | `field.nullable` | `False` | medium | supported | observed, specified |
| `$[].closed_at` | `field.type` | `timestamp` | very_high | accepted | observed, specified |
| `$[].closed_by` | `field.exists` | `True` | very_high | accepted | observed, specified |
| `$[].closed_by` | `field.nullable` | `False` | medium | supported | observed, specified |
| `$[].closed_by` | `field.type` | `object` | very_high | accepted | observed, specified |
| `$[].closed_by.avatar_url` | `field.exists` | `True` | very_high | accepted | observed, specified |
| `$[].closed_by.avatar_url` | `field.nullable` | `False` | high | accepted | observed |
| `$[].closed_by.avatar_url` | `field.type` | `string` | very_high | accepted | observed, specified |
| `$[].closed_by.email` | `field.exists` | `True` | high | accepted | specified |
| `$[].closed_by.email` | `field.nullable` | `True` | medium | supported | specified |
| `$[].closed_by.email` | `field.type` | `string` | medium | supported | specified |
| `$[].closed_by.events_url` | `field.exists` | `True` | very_high | accepted | observed, specified |
| `$[].closed_by.events_url` | `field.nullable` | `False` | high | accepted | observed |
| `$[].closed_by.events_url` | `field.type` | `string` | very_high | accepted | observed, specified |
| `$[].closed_by.followers_url` | `field.exists` | `True` | very_high | accepted | observed, specified |
| `$[].closed_by.followers_url` | `field.nullable` | `False` | high | accepted | observed |
| `$[].closed_by.followers_url` | `field.type` | `string` | very_high | accepted | observed, specified |
| `$[].closed_by.following_url` | `field.exists` | `True` | very_high | accepted | observed, specified |
| `$[].closed_by.following_url` | `field.nullable` | `False` | high | accepted | observed |
| `$[].closed_by.following_url` | `field.type` | `string` | very_high | accepted | observed, specified |
| `$[].closed_by.gists_url` | `field.exists` | `True` | very_high | accepted | observed, specified |
| `$[].closed_by.gists_url` | `field.nullable` | `False` | high | accepted | observed |
| `$[].closed_by.gists_url` | `field.type` | `string` | very_high | accepted | observed, specified |
| `$[].closed_by.gravatar_id` | `field.exists` | `True` | very_high | accepted | observed, specified |
| `$[].closed_by.gravatar_id` | `field.nullable` | `False` | medium | supported | observed, specified |
| `$[].closed_by.gravatar_id` | `field.semantic_role` | `identifier` | very_low | supported | inferred |
| `$[].closed_by.gravatar_id` | `field.type` | `string` | very_high | accepted | observed, specified |
| `$[].closed_by.html_url` | `field.exists` | `True` | very_high | accepted | observed, specified |
| `$[].closed_by.html_url` | `field.nullable` | `False` | high | accepted | observed |
| `$[].closed_by.html_url` | `field.type` | `string` | very_high | accepted | observed, specified |
| `$[].closed_by.id` | `field.exists` | `True` | very_high | accepted | observed, specified |
| `$[].closed_by.id` | `field.nullable` | `False` | high | accepted | observed |
| `$[].closed_by.id` | `field.semantic_role` | `identifier` | very_low | supported | inferred |
| `$[].closed_by.id` | `field.type` | `integer` | very_high | accepted | observed, specified |
| `$[].closed_by.login` | `field.exists` | `True` | very_high | accepted | observed, specified |
| `$[].closed_by.login` | `field.nullable` | `False` | high | accepted | observed |
| `$[].closed_by.login` | `field.type` | `string` | very_high | accepted | observed, specified |
| `$[].closed_by.name` | `field.exists` | `True` | high | accepted | specified |
| `$[].closed_by.name` | `field.nullable` | `True` | medium | supported | specified |
| `$[].closed_by.name` | `field.type` | `string` | medium | supported | specified |
| `$[].closed_by.node_id` | `field.exists` | `True` | very_high | accepted | observed, specified |
| `$[].closed_by.node_id` | `field.nullable` | `False` | high | accepted | observed |
| `$[].closed_by.node_id` | `field.semantic_role` | `identifier` | very_low | supported | inferred |
| `$[].closed_by.node_id` | `field.type` | `string` | very_high | accepted | observed, specified |
| `$[].closed_by.organizations_url` | `field.exists` | `True` | very_high | accepted | observed, specified |
| `$[].closed_by.organizations_url` | `field.nullable` | `False` | high | accepted | observed |
| `$[].closed_by.organizations_url` | `field.type` | `string` | very_high | accepted | observed, specified |
| `$[].closed_by.received_events_url` | `field.exists` | `True` | very_high | accepted | observed, specified |
| `$[].closed_by.received_events_url` | `field.nullable` | `False` | high | accepted | observed |
| `$[].closed_by.received_events_url` | `field.type` | `string` | very_high | accepted | observed, specified |
| `$[].closed_by.repos_url` | `field.exists` | `True` | very_high | accepted | observed, specified |
| `$[].closed_by.repos_url` | `field.nullable` | `False` | high | accepted | observed |
| `$[].closed_by.repos_url` | `field.type` | `string` | very_high | accepted | observed, specified |
| `$[].closed_by.site_admin` | `field.exists` | `True` | very_high | accepted | observed, specified |
| `$[].closed_by.site_admin` | `field.nullable` | `False` | high | accepted | observed |
| `$[].closed_by.site_admin` | `field.type` | `boolean` | very_high | accepted | observed, specified |
| `$[].closed_by.starred_at` | `field.exists` | `True` | high | accepted | specified |
| `$[].closed_by.starred_at` | `field.type` | `string` | medium | supported | specified |
| `$[].closed_by.starred_url` | `field.exists` | `True` | very_high | accepted | observed, specified |
| `$[].closed_by.starred_url` | `field.nullable` | `False` | high | accepted | observed |
| `$[].closed_by.starred_url` | `field.type` | `string` | very_high | accepted | observed, specified |
| `$[].closed_by.subscriptions_url` | `field.exists` | `True` | very_high | accepted | observed, specified |
| `$[].closed_by.subscriptions_url` | `field.nullable` | `False` | high | accepted | observed |
| `$[].closed_by.subscriptions_url` | `field.type` | `string` | very_high | accepted | observed, specified |
| `$[].closed_by.type` | `field.exists` | `True` | very_high | accepted | observed, specified |
| `$[].closed_by.type` | `field.nullable` | `False` | high | accepted | observed |
| `$[].closed_by.type` | `field.type` | `string` | very_high | accepted | observed, specified |
| `$[].closed_by.url` | `field.exists` | `True` | very_high | accepted | observed, specified |
| `$[].closed_by.url` | `field.nullable` | `False` | high | accepted | observed |
| `$[].closed_by.url` | `field.type` | `string` | very_high | accepted | observed, specified |
| `$[].closed_by.user_view_type` | `field.exists` | `True` | very_high | accepted | observed, specified |
| `$[].closed_by.user_view_type` | `field.nullable` | `False` | high | accepted | observed |
| `$[].closed_by.user_view_type` | `field.type` | `string` | very_high | accepted | observed, specified |
| `$[].comments` | `field.exists` | `True` | very_high | accepted | observed, specified |
| `$[].comments` | `field.nullable` | `False` | high | accepted | observed |
| `$[].comments` | `field.type` | `integer` | very_high | accepted | observed, specified |
| `$[].comments_url` | `field.exists` | `True` | very_high | accepted | observed, specified |
| `$[].comments_url` | `field.nullable` | `False` | high | accepted | observed |
| `$[].comments_url` | `field.type` | `string` | very_high | accepted | observed, specified |
| `$[].created_at` | `field.exists` | `True` | very_high | accepted | observed, specified |
| `$[].created_at` | `field.nullable` | `False` | high | accepted | observed |
| `$[].created_at` | `field.semantic_role` | `creation_time` | very_low | supported | inferred |
| `$[].created_at` | `field.type` | `timestamp` | very_high | accepted | observed, specified |
| `$[].draft` | `field.exists` | `True` | very_high | accepted | observed, specified |
| `$[].draft` | `field.type` | `boolean` | very_high | accepted | observed, specified |
| `$[].events_url` | `field.exists` | `True` | very_high | accepted | observed, specified |
| `$[].events_url` | `field.nullable` | `False` | high | accepted | observed |
| `$[].events_url` | `field.type` | `string` | very_high | accepted | observed, specified |
| `$[].html_url` | `field.exists` | `True` | very_high | accepted | observed, specified |
| `$[].html_url` | `field.nullable` | `False` | high | accepted | observed |
| `$[].html_url` | `field.type` | `string` | very_high | accepted | observed, specified |
| `$[].id` | `field.exists` | `True` | very_high | accepted | observed, specified |
| `$[].id` | `field.nullable` | `False` | high | accepted | observed |
| `$[].id` | `field.semantic_role` | `identifier` | high | accepted | derived, inferred |
| `$[].id` | `field.type` | `integer` | very_high | accepted | observed, specified |
| `$[].issue_dependencies_summary` | `field.exists` | `True` | very_high | accepted | observed, specified |
| `$[].issue_dependencies_summary` | `field.type` | `object` | very_high | accepted | observed, specified |
| `$[].issue_dependencies_summary.blocked_by` | `field.exists` | `True` | very_high | accepted | observed, specified |
| `$[].issue_dependencies_summary.blocked_by` | `field.type` | `integer` | very_high | accepted | observed, specified |
| `$[].issue_dependencies_summary.blocking` | `field.exists` | `True` | very_high | accepted | observed, specified |
| `$[].issue_dependencies_summary.blocking` | `field.type` | `integer` | very_high | accepted | observed, specified |
| `$[].issue_dependencies_summary.total_blocked_by` | `field.exists` | `True` | very_high | accepted | observed, specified |
| `$[].issue_dependencies_summary.total_blocked_by` | `field.type` | `integer` | very_high | accepted | observed, specified |
| `$[].issue_dependencies_summary.total_blocking` | `field.exists` | `True` | very_high | accepted | observed, specified |
| `$[].issue_dependencies_summary.total_blocking` | `field.type` | `integer` | very_high | accepted | observed, specified |
| `$[].issue_field_values` | `field.exists` | `True` | very_high | accepted | observed, specified |
| `$[].issue_field_values` | `field.nullable` | `False` | high | accepted | observed |
| `$[].issue_field_values` | `field.type` | `array` | very_high | accepted | observed, specified |
| `$[].issue_field_values[]` | `field.exists` | `True` | high | accepted | specified |
| `$[].issue_field_values[]` | `field.type` | `object` | medium | supported | specified |
| `$[].issue_field_values[].data_type` | `field.exists` | `True` | high | accepted | specified |
| `$[].issue_field_values[].data_type` | `field.type` | `string` | medium | supported | specified |
| `$[].issue_field_values[].issue_field_id` | `field.exists` | `True` | high | accepted | specified |
| `$[].issue_field_values[].issue_field_id` | `field.semantic_role` | `identifier` | low | supported | documented |
| `$[].issue_field_values[].issue_field_id` | `field.type` | `integer` | medium | supported | specified |
| `$[].issue_field_values[].issue_field_name` | `field.exists` | `True` | high | accepted | specified |
| `$[].issue_field_values[].issue_field_name` | `field.type` | `string` | medium | supported | specified |
| `$[].issue_field_values[].multi_select_options` | `field.exists` | `True` | high | accepted | specified |
| `$[].issue_field_values[].multi_select_options` | `field.nullable` | `True` | medium | supported | specified |
| `$[].issue_field_values[].multi_select_options` | `field.type` | `array` | medium | supported | specified |
| `$[].issue_field_values[].multi_select_options[]` | `field.exists` | `True` | high | accepted | specified |
| `$[].issue_field_values[].multi_select_options[]` | `field.type` | `object` | medium | supported | specified |
| `$[].issue_field_values[].multi_select_options[].color` | `field.exists` | `True` | high | accepted | specified |
| `$[].issue_field_values[].multi_select_options[].color` | `field.type` | `string` | medium | supported | specified |
| `$[].issue_field_values[].multi_select_options[].id` | `field.exists` | `True` | high | accepted | specified |
| `$[].issue_field_values[].multi_select_options[].id` | `field.semantic_role` | `identifier` | low | supported | documented |
| `$[].issue_field_values[].multi_select_options[].id` | `field.type` | `integer` | medium | supported | specified |
| `$[].issue_field_values[].multi_select_options[].name` | `field.exists` | `True` | high | accepted | specified |
| `$[].issue_field_values[].multi_select_options[].name` | `field.type` | `string` | medium | supported | specified |
| `$[].issue_field_values[].node_id` | `field.exists` | `True` | high | accepted | specified |
| `$[].issue_field_values[].node_id` | `field.semantic_role` | `identifier` | very_low | supported | inferred |
| `$[].issue_field_values[].node_id` | `field.type` | `string` | medium | supported | specified |
| `$[].issue_field_values[].single_select_option` | `field.exists` | `True` | high | accepted | specified |
| `$[].issue_field_values[].single_select_option` | `field.nullable` | `True` | medium | supported | specified |
| `$[].issue_field_values[].single_select_option` | `field.type` | `object` | medium | supported | specified |
| `$[].issue_field_values[].single_select_option.color` | `field.exists` | `True` | high | accepted | specified |
| `$[].issue_field_values[].single_select_option.color` | `field.type` | `string` | medium | supported | specified |
| `$[].issue_field_values[].single_select_option.id` | `field.exists` | `True` | high | accepted | specified |
| `$[].issue_field_values[].single_select_option.id` | `field.semantic_role` | `identifier` | low | supported | documented |
| `$[].issue_field_values[].single_select_option.id` | `field.type` | `integer` | medium | supported | specified |
| `$[].issue_field_values[].single_select_option.name` | `field.exists` | `True` | high | accepted | specified |
| `$[].issue_field_values[].single_select_option.name` | `field.type` | `string` | medium | supported | specified |
| `$[].issue_field_values[].value` | `field.exists` | `True` | high | accepted | specified |
| `$[].issue_field_values[].value` | `field.nullable` | `True` | medium | supported | specified |
| `$[].issue_field_values[].value` | `field.type` | `unknown` | medium | supported | specified |
| `$[].labels` | `field.exists` | `True` | very_high | accepted | observed, specified |
| `$[].labels` | `field.nullable` | `False` | high | accepted | observed |
| `$[].labels` | `field.type` | `array` | very_high | accepted | observed, specified |
| `$[].labels[]` | `field.exists` | `True` | high | accepted | specified |
| `$[].labels[]` | `field.type` | `unknown` | medium | supported | specified |
| `$[].labels_url` | `field.exists` | `True` | very_high | accepted | observed, specified |
| `$[].labels_url` | `field.nullable` | `False` | high | accepted | observed |
| `$[].labels_url` | `field.type` | `string` | very_high | accepted | observed, specified |
| `$[].locked` | `field.exists` | `True` | very_high | accepted | observed, specified |
| `$[].locked` | `field.nullable` | `False` | high | accepted | observed |
| `$[].locked` | `field.type` | `boolean` | very_high | accepted | observed, specified |
| `$[].milestone` | `field.exists` | `True` | very_high | accepted | observed, specified |
| `$[].milestone` | `field.nullable` | `True` | very_high | accepted | observed, specified |
| `$[].milestone` | `field.type` | `null` | medium | supported | observed, specified |
| `$[].milestone.closed_at` | `field.exists` | `True` | high | accepted | specified |
| `$[].milestone.closed_at` | `field.nullable` | `True` | medium | supported | specified |
| `$[].milestone.closed_at` | `field.type` | `timestamp` | medium | supported | specified |
| `$[].milestone.closed_issues` | `field.exists` | `True` | high | accepted | specified |
| `$[].milestone.closed_issues` | `field.type` | `integer` | medium | supported | specified |
| `$[].milestone.created_at` | `field.exists` | `True` | high | accepted | specified |
| `$[].milestone.created_at` | `field.semantic_role` | `creation_time` | very_low | supported | inferred |
| `$[].milestone.created_at` | `field.type` | `timestamp` | medium | supported | specified |
| `$[].milestone.creator` | `field.exists` | `True` | high | accepted | specified |
| `$[].milestone.creator` | `field.nullable` | `True` | medium | supported | specified |
| `$[].milestone.creator` | `field.type` | `object` | medium | supported | specified |
| `$[].milestone.creator.avatar_url` | `field.exists` | `True` | high | accepted | specified |
| `$[].milestone.creator.avatar_url` | `field.type` | `string` | medium | supported | specified |
| `$[].milestone.creator.email` | `field.exists` | `True` | high | accepted | specified |
| `$[].milestone.creator.email` | `field.nullable` | `True` | medium | supported | specified |
| `$[].milestone.creator.email` | `field.type` | `string` | medium | supported | specified |
| `$[].milestone.creator.events_url` | `field.exists` | `True` | high | accepted | specified |
| `$[].milestone.creator.events_url` | `field.type` | `string` | medium | supported | specified |
| `$[].milestone.creator.followers_url` | `field.exists` | `True` | high | accepted | specified |
| `$[].milestone.creator.followers_url` | `field.type` | `string` | medium | supported | specified |
| `$[].milestone.creator.following_url` | `field.exists` | `True` | high | accepted | specified |
| `$[].milestone.creator.following_url` | `field.type` | `string` | medium | supported | specified |
| `$[].milestone.creator.gists_url` | `field.exists` | `True` | high | accepted | specified |
| `$[].milestone.creator.gists_url` | `field.type` | `string` | medium | supported | specified |
| `$[].milestone.creator.gravatar_id` | `field.exists` | `True` | high | accepted | specified |
| `$[].milestone.creator.gravatar_id` | `field.nullable` | `True` | medium | supported | specified |
| `$[].milestone.creator.gravatar_id` | `field.semantic_role` | `identifier` | very_low | supported | inferred |
| `$[].milestone.creator.gravatar_id` | `field.type` | `string` | medium | supported | specified |
| `$[].milestone.creator.html_url` | `field.exists` | `True` | high | accepted | specified |
| `$[].milestone.creator.html_url` | `field.type` | `string` | medium | supported | specified |
| `$[].milestone.creator.id` | `field.exists` | `True` | high | accepted | specified |
| `$[].milestone.creator.id` | `field.semantic_role` | `identifier` | very_low | supported | inferred |
| `$[].milestone.creator.id` | `field.type` | `integer` | medium | supported | specified |
| `$[].milestone.creator.login` | `field.exists` | `True` | high | accepted | specified |
| `$[].milestone.creator.login` | `field.type` | `string` | medium | supported | specified |
| `$[].milestone.creator.name` | `field.exists` | `True` | high | accepted | specified |
| `$[].milestone.creator.name` | `field.nullable` | `True` | medium | supported | specified |
| `$[].milestone.creator.name` | `field.type` | `string` | medium | supported | specified |
| `$[].milestone.creator.node_id` | `field.exists` | `True` | high | accepted | specified |
| `$[].milestone.creator.node_id` | `field.semantic_role` | `identifier` | very_low | supported | inferred |
| `$[].milestone.creator.node_id` | `field.type` | `string` | medium | supported | specified |
| `$[].milestone.creator.organizations_url` | `field.exists` | `True` | high | accepted | specified |
| `$[].milestone.creator.organizations_url` | `field.type` | `string` | medium | supported | specified |
| `$[].milestone.creator.received_events_url` | `field.exists` | `True` | high | accepted | specified |
| `$[].milestone.creator.received_events_url` | `field.type` | `string` | medium | supported | specified |
| `$[].milestone.creator.repos_url` | `field.exists` | `True` | high | accepted | specified |
| `$[].milestone.creator.repos_url` | `field.type` | `string` | medium | supported | specified |
| `$[].milestone.creator.site_admin` | `field.exists` | `True` | high | accepted | specified |
| `$[].milestone.creator.site_admin` | `field.type` | `boolean` | medium | supported | specified |
| `$[].milestone.creator.starred_at` | `field.exists` | `True` | high | accepted | specified |
| `$[].milestone.creator.starred_at` | `field.type` | `string` | medium | supported | specified |
| `$[].milestone.creator.starred_url` | `field.exists` | `True` | high | accepted | specified |
| `$[].milestone.creator.starred_url` | `field.type` | `string` | medium | supported | specified |
| `$[].milestone.creator.subscriptions_url` | `field.exists` | `True` | high | accepted | specified |
| `$[].milestone.creator.subscriptions_url` | `field.type` | `string` | medium | supported | specified |
| `$[].milestone.creator.type` | `field.exists` | `True` | high | accepted | specified |
| `$[].milestone.creator.type` | `field.type` | `string` | medium | supported | specified |
| `$[].milestone.creator.url` | `field.exists` | `True` | high | accepted | specified |
| `$[].milestone.creator.url` | `field.type` | `string` | medium | supported | specified |
| `$[].milestone.creator.user_view_type` | `field.exists` | `True` | high | accepted | specified |
| `$[].milestone.creator.user_view_type` | `field.type` | `string` | medium | supported | specified |
| `$[].milestone.description` | `field.exists` | `True` | high | accepted | specified |
| `$[].milestone.description` | `field.nullable` | `True` | medium | supported | specified |
| `$[].milestone.description` | `field.type` | `string` | medium | supported | specified |
| `$[].milestone.due_on` | `field.exists` | `True` | high | accepted | specified |
| `$[].milestone.due_on` | `field.nullable` | `True` | medium | supported | specified |
| `$[].milestone.due_on` | `field.type` | `timestamp` | medium | supported | specified |
| `$[].milestone.html_url` | `field.exists` | `True` | high | accepted | specified |
| `$[].milestone.html_url` | `field.type` | `string` | medium | supported | specified |
| `$[].milestone.id` | `field.exists` | `True` | high | accepted | specified |
| `$[].milestone.id` | `field.semantic_role` | `identifier` | very_low | supported | inferred |
| `$[].milestone.id` | `field.type` | `integer` | medium | supported | specified |
| `$[].milestone.labels_url` | `field.exists` | `True` | high | accepted | specified |
| `$[].milestone.labels_url` | `field.type` | `string` | medium | supported | specified |
| `$[].milestone.node_id` | `field.exists` | `True` | high | accepted | specified |
| `$[].milestone.node_id` | `field.semantic_role` | `identifier` | very_low | supported | inferred |
| `$[].milestone.node_id` | `field.type` | `string` | medium | supported | specified |
| `$[].milestone.number` | `field.exists` | `True` | high | accepted | specified |
| `$[].milestone.number` | `field.semantic_role` | `identifier` | very_low | supported | inferred |
| `$[].milestone.number` | `field.type` | `integer` | medium | supported | specified |
| `$[].milestone.open_issues` | `field.exists` | `True` | high | accepted | specified |
| `$[].milestone.open_issues` | `field.type` | `integer` | medium | supported | specified |
| `$[].milestone.state` | `field.exists` | `True` | high | accepted | specified |
| `$[].milestone.state` | `field.type` | `string` | medium | supported | specified |
| `$[].milestone.title` | `field.exists` | `True` | high | accepted | specified |
| `$[].milestone.title` | `field.type` | `string` | medium | supported | specified |
| `$[].milestone.updated_at` | `field.exists` | `True` | high | accepted | specified |
| `$[].milestone.updated_at` | `field.semantic_role` | `modification_time` | very_low | supported | inferred |
| `$[].milestone.updated_at` | `field.type` | `timestamp` | medium | supported | specified |
| `$[].milestone.url` | `field.exists` | `True` | high | accepted | specified |
| `$[].milestone.url` | `field.type` | `string` | medium | supported | specified |
| `$[].node_id` | `field.exists` | `True` | very_high | accepted | observed, specified |
| `$[].node_id` | `field.nullable` | `False` | high | accepted | observed |
| `$[].node_id` | `field.semantic_role` | `identifier` | high | accepted | derived, inferred |
| `$[].node_id` | `field.type` | `string` | very_high | accepted | observed, specified |
| `$[].number` | `field.exists` | `True` | very_high | accepted | observed, specified |
| `$[].number` | `field.nullable` | `False` | high | accepted | observed |
| `$[].number` | `field.semantic_role` | `identifier` | high | accepted | derived, inferred |
| `$[].number` | `field.type` | `integer` | very_high | accepted | observed, specified |
| `$[].parent_issue_url` | `field.exists` | `True` | high | accepted | specified |
| `$[].parent_issue_url` | `field.nullable` | `True` | medium | supported | specified |
| `$[].parent_issue_url` | `field.type` | `string` | medium | supported | specified |
| `$[].performed_via_github_app` | `field.exists` | `True` | very_high | accepted | observed, specified |
| `$[].performed_via_github_app` | `field.nullable` | `True` | very_high | accepted | observed, specified |
| `$[].performed_via_github_app` | `field.type` | `null` | medium | supported | observed, specified |
| `$[].performed_via_github_app.client_id` | `field.exists` | `True` | high | accepted | specified |
| `$[].performed_via_github_app.client_id` | `field.semantic_role` | `identifier` | very_low | supported | inferred |
| `$[].performed_via_github_app.client_id` | `field.type` | `string` | medium | supported | specified |
| `$[].performed_via_github_app.created_at` | `field.exists` | `True` | high | accepted | specified |
| `$[].performed_via_github_app.created_at` | `field.semantic_role` | `creation_time` | very_low | supported | inferred |
| `$[].performed_via_github_app.created_at` | `field.type` | `timestamp` | medium | supported | specified |
| `$[].performed_via_github_app.description` | `field.exists` | `True` | high | accepted | specified |
| `$[].performed_via_github_app.description` | `field.nullable` | `True` | medium | supported | specified |
| `$[].performed_via_github_app.description` | `field.type` | `string` | medium | supported | specified |
| `$[].performed_via_github_app.events` | `field.exists` | `True` | high | accepted | specified |
| `$[].performed_via_github_app.events` | `field.type` | `array` | medium | supported | specified |
| `$[].performed_via_github_app.events[]` | `field.exists` | `True` | high | accepted | specified |
| `$[].performed_via_github_app.events[]` | `field.type` | `string` | medium | supported | specified |
| `$[].performed_via_github_app.external_url` | `field.exists` | `True` | high | accepted | specified |
| `$[].performed_via_github_app.external_url` | `field.type` | `string` | medium | supported | specified |
| `$[].performed_via_github_app.html_url` | `field.exists` | `True` | high | accepted | specified |
| `$[].performed_via_github_app.html_url` | `field.type` | `string` | medium | supported | specified |
| `$[].performed_via_github_app.id` | `field.exists` | `True` | high | accepted | specified |
| `$[].performed_via_github_app.id` | `field.semantic_role` | `identifier` | low | supported | documented |
| `$[].performed_via_github_app.id` | `field.type` | `integer` | medium | supported | specified |
| `$[].performed_via_github_app.installations_count` | `field.exists` | `True` | high | accepted | specified |
| `$[].performed_via_github_app.installations_count` | `field.type` | `integer` | medium | supported | specified |
| `$[].performed_via_github_app.name` | `field.exists` | `True` | high | accepted | specified |
| `$[].performed_via_github_app.name` | `field.type` | `string` | medium | supported | specified |
| `$[].performed_via_github_app.node_id` | `field.exists` | `True` | high | accepted | specified |
| `$[].performed_via_github_app.node_id` | `field.semantic_role` | `identifier` | very_low | supported | inferred |
| `$[].performed_via_github_app.node_id` | `field.type` | `string` | medium | supported | specified |
| `$[].performed_via_github_app.owner` | `field.exists` | `True` | high | accepted | specified |
| `$[].performed_via_github_app.owner` | `field.type` | `unknown` | medium | supported | specified |
| `$[].performed_via_github_app.permissions` | `field.exists` | `True` | high | accepted | specified |
| `$[].performed_via_github_app.permissions` | `field.type` | `object` | medium | supported | specified |
| `$[].performed_via_github_app.permissions.checks` | `field.exists` | `True` | high | accepted | specified |
| `$[].performed_via_github_app.permissions.checks` | `field.type` | `string` | medium | supported | specified |
| `$[].performed_via_github_app.permissions.contents` | `field.exists` | `True` | high | accepted | specified |
| `$[].performed_via_github_app.permissions.contents` | `field.type` | `string` | medium | supported | specified |
| `$[].performed_via_github_app.permissions.deployments` | `field.exists` | `True` | high | accepted | specified |
| `$[].performed_via_github_app.permissions.deployments` | `field.type` | `string` | medium | supported | specified |
| `$[].performed_via_github_app.permissions.issues` | `field.exists` | `True` | high | accepted | specified |
| `$[].performed_via_github_app.permissions.issues` | `field.type` | `string` | medium | supported | specified |
| `$[].performed_via_github_app.permissions.metadata` | `field.exists` | `True` | high | accepted | specified |
| `$[].performed_via_github_app.permissions.metadata` | `field.type` | `string` | medium | supported | specified |
| `$[].performed_via_github_app.slug` | `field.exists` | `True` | high | accepted | specified |
| `$[].performed_via_github_app.slug` | `field.semantic_role` | `identifier` | very_low | supported | inferred |
| `$[].performed_via_github_app.slug` | `field.type` | `string` | medium | supported | specified |
| `$[].performed_via_github_app.updated_at` | `field.exists` | `True` | high | accepted | specified |
| `$[].performed_via_github_app.updated_at` | `field.semantic_role` | `modification_time` | very_low | supported | inferred |
| `$[].performed_via_github_app.updated_at` | `field.type` | `timestamp` | medium | supported | specified |
| `$[].pinned_comment` | `field.exists` | `True` | very_high | accepted | observed, specified |
| `$[].pinned_comment` | `field.nullable` | `True` | very_high | accepted | observed, specified |
| `$[].pinned_comment` | `field.type` | `null` | medium | supported | observed, specified |
| `$[].pinned_comment.author_association` | `field.exists` | `True` | high | accepted | specified |
| `$[].pinned_comment.author_association` | `field.type` | `string` | medium | supported | specified |
| `$[].pinned_comment.body` | `field.exists` | `True` | high | accepted | specified |
| `$[].pinned_comment.body` | `field.type` | `string` | medium | supported | specified |
| `$[].pinned_comment.body_html` | `field.exists` | `True` | high | accepted | specified |
| `$[].pinned_comment.body_html` | `field.type` | `string` | medium | supported | specified |
| `$[].pinned_comment.body_text` | `field.exists` | `True` | high | accepted | specified |
| `$[].pinned_comment.body_text` | `field.type` | `string` | medium | supported | specified |
| `$[].pinned_comment.created_at` | `field.exists` | `True` | high | accepted | specified |
| `$[].pinned_comment.created_at` | `field.semantic_role` | `creation_time` | very_low | supported | inferred |
| `$[].pinned_comment.created_at` | `field.type` | `timestamp` | medium | supported | specified |
| `$[].pinned_comment.html_url` | `field.exists` | `True` | high | accepted | specified |
| `$[].pinned_comment.html_url` | `field.type` | `string` | medium | supported | specified |
| `$[].pinned_comment.id` | `field.exists` | `True` | high | accepted | specified |
| `$[].pinned_comment.id` | `field.semantic_role` | `identifier` | low | supported | documented |
| `$[].pinned_comment.id` | `field.type` | `integer` | medium | supported | specified |
| `$[].pinned_comment.issue_url` | `field.exists` | `True` | high | accepted | specified |
| `$[].pinned_comment.issue_url` | `field.type` | `string` | medium | supported | specified |
| `$[].pinned_comment.minimized` | `field.exists` | `True` | high | accepted | specified |
| `$[].pinned_comment.minimized` | `field.nullable` | `True` | medium | supported | specified |
| `$[].pinned_comment.minimized` | `field.type` | `object` | medium | supported | specified |
| `$[].pinned_comment.minimized.reason` | `field.exists` | `True` | high | accepted | specified |
| `$[].pinned_comment.minimized.reason` | `field.nullable` | `True` | medium | supported | specified |
| `$[].pinned_comment.minimized.reason` | `field.type` | `string` | medium | supported | specified |
| `$[].pinned_comment.node_id` | `field.exists` | `True` | high | accepted | specified |
| `$[].pinned_comment.node_id` | `field.semantic_role` | `identifier` | very_low | supported | inferred |
| `$[].pinned_comment.node_id` | `field.type` | `string` | medium | supported | specified |
| `$[].pinned_comment.performed_via_github_app` | `field.exists` | `True` | high | accepted | specified |
| `$[].pinned_comment.performed_via_github_app` | `field.nullable` | `True` | medium | supported | specified |
| `$[].pinned_comment.performed_via_github_app` | `field.type` | `object` | medium | supported | specified |
| `$[].pinned_comment.performed_via_github_app.client_id` | `field.exists` | `True` | high | accepted | specified |
| `$[].pinned_comment.performed_via_github_app.client_id` | `field.semantic_role` | `identifier` | very_low | supported | inferred |
| `$[].pinned_comment.performed_via_github_app.client_id` | `field.type` | `string` | medium | supported | specified |
| `$[].pinned_comment.performed_via_github_app.created_at` | `field.exists` | `True` | high | accepted | specified |
| `$[].pinned_comment.performed_via_github_app.created_at` | `field.semantic_role` | `creation_time` | very_low | supported | inferred |
| `$[].pinned_comment.performed_via_github_app.created_at` | `field.type` | `timestamp` | medium | supported | specified |
| `$[].pinned_comment.performed_via_github_app.description` | `field.exists` | `True` | high | accepted | specified |
| `$[].pinned_comment.performed_via_github_app.description` | `field.nullable` | `True` | medium | supported | specified |
| `$[].pinned_comment.performed_via_github_app.description` | `field.type` | `string` | medium | supported | specified |
| `$[].pinned_comment.performed_via_github_app.events` | `field.exists` | `True` | high | accepted | specified |
| `$[].pinned_comment.performed_via_github_app.events` | `field.type` | `array` | medium | supported | specified |
| `$[].pinned_comment.performed_via_github_app.events[]` | `field.exists` | `True` | high | accepted | specified |
| `$[].pinned_comment.performed_via_github_app.events[]` | `field.type` | `string` | medium | supported | specified |
| `$[].pinned_comment.performed_via_github_app.external_url` | `field.exists` | `True` | high | accepted | specified |
| `$[].pinned_comment.performed_via_github_app.external_url` | `field.type` | `string` | medium | supported | specified |
| `$[].pinned_comment.performed_via_github_app.html_url` | `field.exists` | `True` | high | accepted | specified |
| `$[].pinned_comment.performed_via_github_app.html_url` | `field.type` | `string` | medium | supported | specified |
| `$[].pinned_comment.performed_via_github_app.id` | `field.exists` | `True` | high | accepted | specified |
| `$[].pinned_comment.performed_via_github_app.id` | `field.semantic_role` | `identifier` | low | supported | documented |
| `$[].pinned_comment.performed_via_github_app.id` | `field.type` | `integer` | medium | supported | specified |
| `$[].pinned_comment.performed_via_github_app.installations_count` | `field.exists` | `True` | high | accepted | specified |
| `$[].pinned_comment.performed_via_github_app.installations_count` | `field.type` | `integer` | medium | supported | specified |
| `$[].pinned_comment.performed_via_github_app.name` | `field.exists` | `True` | high | accepted | specified |
| `$[].pinned_comment.performed_via_github_app.name` | `field.type` | `string` | medium | supported | specified |
| `$[].pinned_comment.performed_via_github_app.node_id` | `field.exists` | `True` | high | accepted | specified |
| `$[].pinned_comment.performed_via_github_app.node_id` | `field.semantic_role` | `identifier` | very_low | supported | inferred |
| `$[].pinned_comment.performed_via_github_app.node_id` | `field.type` | `string` | medium | supported | specified |
| `$[].pinned_comment.performed_via_github_app.owner` | `field.exists` | `True` | high | accepted | specified |
| `$[].pinned_comment.performed_via_github_app.owner` | `field.type` | `unknown` | medium | supported | specified |
| `$[].pinned_comment.performed_via_github_app.permissions` | `field.exists` | `True` | high | accepted | specified |
| `$[].pinned_comment.performed_via_github_app.permissions` | `field.type` | `object` | medium | supported | specified |
| `$[].pinned_comment.performed_via_github_app.permissions.checks` | `field.exists` | `True` | high | accepted | specified |
| `$[].pinned_comment.performed_via_github_app.permissions.checks` | `field.type` | `string` | medium | supported | specified |
| `$[].pinned_comment.performed_via_github_app.permissions.contents` | `field.exists` | `True` | high | accepted | specified |
| `$[].pinned_comment.performed_via_github_app.permissions.contents` | `field.type` | `string` | medium | supported | specified |
| `$[].pinned_comment.performed_via_github_app.permissions.deployments` | `field.exists` | `True` | high | accepted | specified |
| `$[].pinned_comment.performed_via_github_app.permissions.deployments` | `field.type` | `string` | medium | supported | specified |
| `$[].pinned_comment.performed_via_github_app.permissions.issues` | `field.exists` | `True` | high | accepted | specified |
| `$[].pinned_comment.performed_via_github_app.permissions.issues` | `field.type` | `string` | medium | supported | specified |
| `$[].pinned_comment.performed_via_github_app.permissions.metadata` | `field.exists` | `True` | high | accepted | specified |
| `$[].pinned_comment.performed_via_github_app.permissions.metadata` | `field.type` | `string` | medium | supported | specified |
| `$[].pinned_comment.performed_via_github_app.slug` | `field.exists` | `True` | high | accepted | specified |
| `$[].pinned_comment.performed_via_github_app.slug` | `field.semantic_role` | `identifier` | very_low | supported | inferred |
| `$[].pinned_comment.performed_via_github_app.slug` | `field.type` | `string` | medium | supported | specified |
| `$[].pinned_comment.performed_via_github_app.updated_at` | `field.exists` | `True` | high | accepted | specified |
| `$[].pinned_comment.performed_via_github_app.updated_at` | `field.semantic_role` | `modification_time` | very_low | supported | inferred |
| `$[].pinned_comment.performed_via_github_app.updated_at` | `field.type` | `timestamp` | medium | supported | specified |
| `$[].pinned_comment.pin` | `field.exists` | `True` | high | accepted | specified |
| `$[].pinned_comment.pin` | `field.nullable` | `True` | medium | supported | specified |
| `$[].pinned_comment.pin` | `field.type` | `object` | medium | supported | specified |
| `$[].pinned_comment.pin.pinned_at` | `field.exists` | `True` | high | accepted | specified |
| `$[].pinned_comment.pin.pinned_at` | `field.type` | `timestamp` | medium | supported | specified |
| `$[].pinned_comment.pin.pinned_by` | `field.exists` | `True` | high | accepted | specified |
| `$[].pinned_comment.pin.pinned_by` | `field.nullable` | `True` | medium | supported | specified |
| `$[].pinned_comment.pin.pinned_by` | `field.type` | `object` | medium | supported | specified |
| `$[].pinned_comment.pin.pinned_by.avatar_url` | `field.exists` | `True` | high | accepted | specified |
| `$[].pinned_comment.pin.pinned_by.avatar_url` | `field.type` | `string` | medium | supported | specified |
| `$[].pinned_comment.pin.pinned_by.email` | `field.exists` | `True` | high | accepted | specified |
| `$[].pinned_comment.pin.pinned_by.email` | `field.nullable` | `True` | medium | supported | specified |
| `$[].pinned_comment.pin.pinned_by.email` | `field.type` | `string` | medium | supported | specified |
| `$[].pinned_comment.pin.pinned_by.events_url` | `field.exists` | `True` | high | accepted | specified |
| `$[].pinned_comment.pin.pinned_by.events_url` | `field.type` | `string` | medium | supported | specified |
| `$[].pinned_comment.pin.pinned_by.followers_url` | `field.exists` | `True` | high | accepted | specified |
| `$[].pinned_comment.pin.pinned_by.followers_url` | `field.type` | `string` | medium | supported | specified |
| `$[].pinned_comment.pin.pinned_by.following_url` | `field.exists` | `True` | high | accepted | specified |
| `$[].pinned_comment.pin.pinned_by.following_url` | `field.type` | `string` | medium | supported | specified |
| `$[].pinned_comment.pin.pinned_by.gists_url` | `field.exists` | `True` | high | accepted | specified |
| `$[].pinned_comment.pin.pinned_by.gists_url` | `field.type` | `string` | medium | supported | specified |
| `$[].pinned_comment.pin.pinned_by.gravatar_id` | `field.exists` | `True` | high | accepted | specified |
| `$[].pinned_comment.pin.pinned_by.gravatar_id` | `field.nullable` | `True` | medium | supported | specified |
| `$[].pinned_comment.pin.pinned_by.gravatar_id` | `field.semantic_role` | `identifier` | very_low | supported | inferred |
| `$[].pinned_comment.pin.pinned_by.gravatar_id` | `field.type` | `string` | medium | supported | specified |
| `$[].pinned_comment.pin.pinned_by.html_url` | `field.exists` | `True` | high | accepted | specified |
| `$[].pinned_comment.pin.pinned_by.html_url` | `field.type` | `string` | medium | supported | specified |
| `$[].pinned_comment.pin.pinned_by.id` | `field.exists` | `True` | high | accepted | specified |
| `$[].pinned_comment.pin.pinned_by.id` | `field.semantic_role` | `identifier` | very_low | supported | inferred |
| `$[].pinned_comment.pin.pinned_by.id` | `field.type` | `integer` | medium | supported | specified |
| `$[].pinned_comment.pin.pinned_by.login` | `field.exists` | `True` | high | accepted | specified |
| `$[].pinned_comment.pin.pinned_by.login` | `field.type` | `string` | medium | supported | specified |
| `$[].pinned_comment.pin.pinned_by.name` | `field.exists` | `True` | high | accepted | specified |
| `$[].pinned_comment.pin.pinned_by.name` | `field.nullable` | `True` | medium | supported | specified |
| `$[].pinned_comment.pin.pinned_by.name` | `field.type` | `string` | medium | supported | specified |
| `$[].pinned_comment.pin.pinned_by.node_id` | `field.exists` | `True` | high | accepted | specified |
| `$[].pinned_comment.pin.pinned_by.node_id` | `field.semantic_role` | `identifier` | very_low | supported | inferred |
| `$[].pinned_comment.pin.pinned_by.node_id` | `field.type` | `string` | medium | supported | specified |
| `$[].pinned_comment.pin.pinned_by.organizations_url` | `field.exists` | `True` | high | accepted | specified |
| `$[].pinned_comment.pin.pinned_by.organizations_url` | `field.type` | `string` | medium | supported | specified |
| `$[].pinned_comment.pin.pinned_by.received_events_url` | `field.exists` | `True` | high | accepted | specified |
| `$[].pinned_comment.pin.pinned_by.received_events_url` | `field.type` | `string` | medium | supported | specified |
| `$[].pinned_comment.pin.pinned_by.repos_url` | `field.exists` | `True` | high | accepted | specified |
| `$[].pinned_comment.pin.pinned_by.repos_url` | `field.type` | `string` | medium | supported | specified |
| `$[].pinned_comment.pin.pinned_by.site_admin` | `field.exists` | `True` | high | accepted | specified |
| `$[].pinned_comment.pin.pinned_by.site_admin` | `field.type` | `boolean` | medium | supported | specified |
| `$[].pinned_comment.pin.pinned_by.starred_at` | `field.exists` | `True` | high | accepted | specified |
| `$[].pinned_comment.pin.pinned_by.starred_at` | `field.type` | `string` | medium | supported | specified |
| `$[].pinned_comment.pin.pinned_by.starred_url` | `field.exists` | `True` | high | accepted | specified |
| `$[].pinned_comment.pin.pinned_by.starred_url` | `field.type` | `string` | medium | supported | specified |
| `$[].pinned_comment.pin.pinned_by.subscriptions_url` | `field.exists` | `True` | high | accepted | specified |
| `$[].pinned_comment.pin.pinned_by.subscriptions_url` | `field.type` | `string` | medium | supported | specified |
| `$[].pinned_comment.pin.pinned_by.type` | `field.exists` | `True` | high | accepted | specified |
| `$[].pinned_comment.pin.pinned_by.type` | `field.type` | `string` | medium | supported | specified |
| `$[].pinned_comment.pin.pinned_by.url` | `field.exists` | `True` | high | accepted | specified |
| `$[].pinned_comment.pin.pinned_by.url` | `field.type` | `string` | medium | supported | specified |
| `$[].pinned_comment.pin.pinned_by.user_view_type` | `field.exists` | `True` | high | accepted | specified |
| `$[].pinned_comment.pin.pinned_by.user_view_type` | `field.type` | `string` | medium | supported | specified |
| `$[].pinned_comment.reactions` | `field.exists` | `True` | high | accepted | specified |
| `$[].pinned_comment.reactions` | `field.type` | `object` | medium | supported | specified |
| `$[].pinned_comment.reactions.+1` | `field.exists` | `True` | high | accepted | specified |
| `$[].pinned_comment.reactions.+1` | `field.type` | `integer` | medium | supported | specified |
| `$[].pinned_comment.reactions.-1` | `field.exists` | `True` | high | accepted | specified |
| `$[].pinned_comment.reactions.-1` | `field.type` | `integer` | medium | supported | specified |
| `$[].pinned_comment.reactions.confused` | `field.exists` | `True` | high | accepted | specified |
| `$[].pinned_comment.reactions.confused` | `field.type` | `integer` | medium | supported | specified |
| `$[].pinned_comment.reactions.eyes` | `field.exists` | `True` | high | accepted | specified |
| `$[].pinned_comment.reactions.eyes` | `field.type` | `integer` | medium | supported | specified |
| `$[].pinned_comment.reactions.heart` | `field.exists` | `True` | high | accepted | specified |
| `$[].pinned_comment.reactions.heart` | `field.type` | `integer` | medium | supported | specified |
| `$[].pinned_comment.reactions.hooray` | `field.exists` | `True` | high | accepted | specified |
| `$[].pinned_comment.reactions.hooray` | `field.type` | `integer` | medium | supported | specified |
| `$[].pinned_comment.reactions.laugh` | `field.exists` | `True` | high | accepted | specified |
| `$[].pinned_comment.reactions.laugh` | `field.type` | `integer` | medium | supported | specified |
| `$[].pinned_comment.reactions.rocket` | `field.exists` | `True` | high | accepted | specified |
| `$[].pinned_comment.reactions.rocket` | `field.type` | `integer` | medium | supported | specified |
| `$[].pinned_comment.reactions.total_count` | `field.exists` | `True` | high | accepted | specified |
| `$[].pinned_comment.reactions.total_count` | `field.type` | `integer` | medium | supported | specified |
| `$[].pinned_comment.reactions.url` | `field.exists` | `True` | high | accepted | specified |
| `$[].pinned_comment.reactions.url` | `field.type` | `string` | medium | supported | specified |
| `$[].pinned_comment.updated_at` | `field.exists` | `True` | high | accepted | specified |
| `$[].pinned_comment.updated_at` | `field.semantic_role` | `modification_time` | very_low | supported | inferred |
| `$[].pinned_comment.updated_at` | `field.type` | `timestamp` | medium | supported | specified |
| `$[].pinned_comment.url` | `field.exists` | `True` | high | accepted | specified |
| `$[].pinned_comment.url` | `field.type` | `string` | medium | supported | specified |
| `$[].pinned_comment.user` | `field.exists` | `True` | high | accepted | specified |
| `$[].pinned_comment.user` | `field.nullable` | `True` | medium | supported | specified |
| `$[].pinned_comment.user` | `field.type` | `object` | medium | supported | specified |
| `$[].pinned_comment.user.avatar_url` | `field.exists` | `True` | high | accepted | specified |
| `$[].pinned_comment.user.avatar_url` | `field.type` | `string` | medium | supported | specified |
| `$[].pinned_comment.user.email` | `field.exists` | `True` | high | accepted | specified |
| `$[].pinned_comment.user.email` | `field.nullable` | `True` | medium | supported | specified |
| `$[].pinned_comment.user.email` | `field.type` | `string` | medium | supported | specified |
| `$[].pinned_comment.user.events_url` | `field.exists` | `True` | high | accepted | specified |
| `$[].pinned_comment.user.events_url` | `field.type` | `string` | medium | supported | specified |
| `$[].pinned_comment.user.followers_url` | `field.exists` | `True` | high | accepted | specified |
| `$[].pinned_comment.user.followers_url` | `field.type` | `string` | medium | supported | specified |
| `$[].pinned_comment.user.following_url` | `field.exists` | `True` | high | accepted | specified |
| `$[].pinned_comment.user.following_url` | `field.type` | `string` | medium | supported | specified |
| `$[].pinned_comment.user.gists_url` | `field.exists` | `True` | high | accepted | specified |
| `$[].pinned_comment.user.gists_url` | `field.type` | `string` | medium | supported | specified |
| `$[].pinned_comment.user.gravatar_id` | `field.exists` | `True` | high | accepted | specified |
| `$[].pinned_comment.user.gravatar_id` | `field.nullable` | `True` | medium | supported | specified |
| `$[].pinned_comment.user.gravatar_id` | `field.semantic_role` | `identifier` | very_low | supported | inferred |
| `$[].pinned_comment.user.gravatar_id` | `field.type` | `string` | medium | supported | specified |
| `$[].pinned_comment.user.html_url` | `field.exists` | `True` | high | accepted | specified |
| `$[].pinned_comment.user.html_url` | `field.type` | `string` | medium | supported | specified |
| `$[].pinned_comment.user.id` | `field.exists` | `True` | high | accepted | specified |
| `$[].pinned_comment.user.id` | `field.semantic_role` | `identifier` | very_low | supported | inferred |
| `$[].pinned_comment.user.id` | `field.type` | `integer` | medium | supported | specified |
| `$[].pinned_comment.user.login` | `field.exists` | `True` | high | accepted | specified |
| `$[].pinned_comment.user.login` | `field.type` | `string` | medium | supported | specified |
| `$[].pinned_comment.user.name` | `field.exists` | `True` | high | accepted | specified |
| `$[].pinned_comment.user.name` | `field.nullable` | `True` | medium | supported | specified |
| `$[].pinned_comment.user.name` | `field.type` | `string` | medium | supported | specified |
| `$[].pinned_comment.user.node_id` | `field.exists` | `True` | high | accepted | specified |
| `$[].pinned_comment.user.node_id` | `field.semantic_role` | `identifier` | very_low | supported | inferred |
| `$[].pinned_comment.user.node_id` | `field.type` | `string` | medium | supported | specified |
| `$[].pinned_comment.user.organizations_url` | `field.exists` | `True` | high | accepted | specified |
| `$[].pinned_comment.user.organizations_url` | `field.type` | `string` | medium | supported | specified |
| `$[].pinned_comment.user.received_events_url` | `field.exists` | `True` | high | accepted | specified |
| `$[].pinned_comment.user.received_events_url` | `field.type` | `string` | medium | supported | specified |
| `$[].pinned_comment.user.repos_url` | `field.exists` | `True` | high | accepted | specified |
| `$[].pinned_comment.user.repos_url` | `field.type` | `string` | medium | supported | specified |
| `$[].pinned_comment.user.site_admin` | `field.exists` | `True` | high | accepted | specified |
| `$[].pinned_comment.user.site_admin` | `field.type` | `boolean` | medium | supported | specified |
| `$[].pinned_comment.user.starred_at` | `field.exists` | `True` | high | accepted | specified |
| `$[].pinned_comment.user.starred_at` | `field.type` | `string` | medium | supported | specified |
| `$[].pinned_comment.user.starred_url` | `field.exists` | `True` | high | accepted | specified |
| `$[].pinned_comment.user.starred_url` | `field.type` | `string` | medium | supported | specified |
| `$[].pinned_comment.user.subscriptions_url` | `field.exists` | `True` | high | accepted | specified |
| `$[].pinned_comment.user.subscriptions_url` | `field.type` | `string` | medium | supported | specified |
| `$[].pinned_comment.user.type` | `field.exists` | `True` | high | accepted | specified |
| `$[].pinned_comment.user.type` | `field.type` | `string` | medium | supported | specified |
| `$[].pinned_comment.user.url` | `field.exists` | `True` | high | accepted | specified |
| `$[].pinned_comment.user.url` | `field.type` | `string` | medium | supported | specified |
| `$[].pinned_comment.user.user_view_type` | `field.exists` | `True` | high | accepted | specified |
| `$[].pinned_comment.user.user_view_type` | `field.type` | `string` | medium | supported | specified |
| `$[].pull_request` | `field.exists` | `True` | very_high | accepted | observed, specified |
| `$[].pull_request` | `field.type` | `object` | very_high | accepted | observed, specified |
| `$[].pull_request.diff_url` | `field.exists` | `True` | very_high | accepted | observed, specified |
| `$[].pull_request.diff_url` | `field.nullable` | `False` | medium | supported | observed, specified |
| `$[].pull_request.diff_url` | `field.type` | `string` | very_high | accepted | observed, specified |
| `$[].pull_request.html_url` | `field.exists` | `True` | very_high | accepted | observed, specified |
| `$[].pull_request.html_url` | `field.nullable` | `False` | medium | supported | observed, specified |
| `$[].pull_request.html_url` | `field.type` | `string` | very_high | accepted | observed, specified |
| `$[].pull_request.merged_at` | `field.exists` | `True` | very_high | accepted | observed, specified |
| `$[].pull_request.merged_at` | `field.nullable` | `True` | very_high | accepted | observed, specified |
| `$[].pull_request.merged_at` | `field.type` | `null` | medium | supported | observed, specified |
| `$[].pull_request.patch_url` | `field.exists` | `True` | very_high | accepted | observed, specified |
| `$[].pull_request.patch_url` | `field.nullable` | `False` | medium | supported | observed, specified |
| `$[].pull_request.patch_url` | `field.type` | `string` | very_high | accepted | observed, specified |
| `$[].pull_request.url` | `field.exists` | `True` | very_high | accepted | observed, specified |
| `$[].pull_request.url` | `field.nullable` | `False` | medium | supported | observed, specified |
| `$[].pull_request.url` | `field.type` | `string` | very_high | accepted | observed, specified |
| `$[].reactions` | `field.exists` | `True` | very_high | accepted | observed, specified |
| `$[].reactions` | `field.nullable` | `False` | high | accepted | observed |
| `$[].reactions` | `field.type` | `object` | very_high | accepted | observed, specified |
| `$[].reactions.+1` | `field.exists` | `True` | very_high | accepted | observed, specified |
| `$[].reactions.+1` | `field.nullable` | `False` | high | accepted | observed |
| `$[].reactions.+1` | `field.type` | `integer` | very_high | accepted | observed, specified |
| `$[].reactions.-1` | `field.exists` | `True` | very_high | accepted | observed, specified |
| `$[].reactions.-1` | `field.nullable` | `False` | high | accepted | observed |
| `$[].reactions.-1` | `field.type` | `integer` | very_high | accepted | observed, specified |
| `$[].reactions.confused` | `field.exists` | `True` | very_high | accepted | observed, specified |
| `$[].reactions.confused` | `field.nullable` | `False` | high | accepted | observed |
| `$[].reactions.confused` | `field.type` | `integer` | very_high | accepted | observed, specified |
| `$[].reactions.eyes` | `field.exists` | `True` | very_high | accepted | observed, specified |
| `$[].reactions.eyes` | `field.nullable` | `False` | high | accepted | observed |
| `$[].reactions.eyes` | `field.type` | `integer` | very_high | accepted | observed, specified |
| `$[].reactions.heart` | `field.exists` | `True` | very_high | accepted | observed, specified |
| `$[].reactions.heart` | `field.nullable` | `False` | high | accepted | observed |
| `$[].reactions.heart` | `field.type` | `integer` | very_high | accepted | observed, specified |
| `$[].reactions.hooray` | `field.exists` | `True` | very_high | accepted | observed, specified |
| `$[].reactions.hooray` | `field.nullable` | `False` | high | accepted | observed |
| `$[].reactions.hooray` | `field.type` | `integer` | very_high | accepted | observed, specified |
| `$[].reactions.laugh` | `field.exists` | `True` | very_high | accepted | observed, specified |
| `$[].reactions.laugh` | `field.nullable` | `False` | high | accepted | observed |
| `$[].reactions.laugh` | `field.type` | `integer` | very_high | accepted | observed, specified |
| `$[].reactions.rocket` | `field.exists` | `True` | very_high | accepted | observed, specified |
| `$[].reactions.rocket` | `field.nullable` | `False` | high | accepted | observed |
| `$[].reactions.rocket` | `field.type` | `integer` | very_high | accepted | observed, specified |
| `$[].reactions.total_count` | `field.exists` | `True` | very_high | accepted | observed, specified |
| `$[].reactions.total_count` | `field.nullable` | `False` | high | accepted | observed |
| `$[].reactions.total_count` | `field.type` | `integer` | very_high | accepted | observed, specified |
| `$[].reactions.url` | `field.exists` | `True` | very_high | accepted | observed, specified |
| `$[].reactions.url` | `field.nullable` | `False` | high | accepted | observed |
| `$[].reactions.url` | `field.type` | `string` | very_high | accepted | observed, specified |
| `$[].repository` | `field.exists` | `True` | high | accepted | specified |
| `$[].repository` | `field.type` | `object` | medium | supported | specified |
| `$[].repository.allow_auto_merge` | `field.exists` | `True` | high | accepted | specified |
| `$[].repository.allow_auto_merge` | `field.type` | `boolean` | medium | supported | specified |
| `$[].repository.allow_forking` | `field.exists` | `True` | high | accepted | specified |
| `$[].repository.allow_forking` | `field.type` | `boolean` | medium | supported | specified |
| `$[].repository.allow_merge_commit` | `field.exists` | `True` | high | accepted | specified |
| `$[].repository.allow_merge_commit` | `field.type` | `boolean` | medium | supported | specified |
| `$[].repository.allow_rebase_merge` | `field.exists` | `True` | high | accepted | specified |
| `$[].repository.allow_rebase_merge` | `field.type` | `boolean` | medium | supported | specified |
| `$[].repository.allow_squash_merge` | `field.exists` | `True` | high | accepted | specified |
| `$[].repository.allow_squash_merge` | `field.type` | `boolean` | medium | supported | specified |
| `$[].repository.allow_update_branch` | `field.exists` | `True` | high | accepted | specified |
| `$[].repository.allow_update_branch` | `field.type` | `boolean` | medium | supported | specified |
| `$[].repository.anonymous_access_enabled` | `field.exists` | `True` | high | accepted | specified |
| `$[].repository.anonymous_access_enabled` | `field.type` | `boolean` | medium | supported | specified |
| `$[].repository.archive_url` | `field.exists` | `True` | high | accepted | specified |
| `$[].repository.archive_url` | `field.type` | `string` | medium | supported | specified |
| `$[].repository.archived` | `field.exists` | `True` | high | accepted | specified |
| `$[].repository.archived` | `field.semantic_role` | `soft_delete_flag` | low | supported | documented |
| `$[].repository.archived` | `field.type` | `boolean` | medium | supported | specified |
| `$[].repository.assignees_url` | `field.exists` | `True` | high | accepted | specified |
| `$[].repository.assignees_url` | `field.type` | `string` | medium | supported | specified |
| `$[].repository.blobs_url` | `field.exists` | `True` | high | accepted | specified |
| `$[].repository.blobs_url` | `field.type` | `string` | medium | supported | specified |
| `$[].repository.branches_url` | `field.exists` | `True` | high | accepted | specified |
| `$[].repository.branches_url` | `field.type` | `string` | medium | supported | specified |
| `$[].repository.clone_url` | `field.exists` | `True` | high | accepted | specified |
| `$[].repository.clone_url` | `field.type` | `string` | medium | supported | specified |
| `$[].repository.code_search_index_status` | `field.exists` | `True` | high | accepted | specified |
| `$[].repository.code_search_index_status` | `field.type` | `object` | medium | supported | specified |
| `$[].repository.code_search_index_status.lexical_commit_sha` | `field.exists` | `True` | high | accepted | specified |
| `$[].repository.code_search_index_status.lexical_commit_sha` | `field.type` | `string` | medium | supported | specified |
| `$[].repository.code_search_index_status.lexical_search_ok` | `field.exists` | `True` | high | accepted | specified |
| `$[].repository.code_search_index_status.lexical_search_ok` | `field.type` | `boolean` | medium | supported | specified |
| `$[].repository.collaborators_url` | `field.exists` | `True` | high | accepted | specified |
| `$[].repository.collaborators_url` | `field.type` | `string` | medium | supported | specified |
| `$[].repository.comments_url` | `field.exists` | `True` | high | accepted | specified |
| `$[].repository.comments_url` | `field.type` | `string` | medium | supported | specified |
| `$[].repository.commits_url` | `field.exists` | `True` | high | accepted | specified |
| `$[].repository.commits_url` | `field.type` | `string` | medium | supported | specified |
| `$[].repository.compare_url` | `field.exists` | `True` | high | accepted | specified |
| `$[].repository.compare_url` | `field.type` | `string` | medium | supported | specified |
| `$[].repository.contents_url` | `field.exists` | `True` | high | accepted | specified |
| `$[].repository.contents_url` | `field.type` | `string` | medium | supported | specified |
| `$[].repository.contributors_url` | `field.exists` | `True` | high | accepted | specified |
| `$[].repository.contributors_url` | `field.type` | `string` | medium | supported | specified |
| `$[].repository.created_at` | `field.exists` | `True` | high | accepted | specified |
| `$[].repository.created_at` | `field.nullable` | `True` | medium | supported | specified |
| `$[].repository.created_at` | `field.semantic_role` | `creation_time` | very_low | supported | inferred |
| `$[].repository.created_at` | `field.type` | `timestamp` | medium | supported | specified |
| `$[].repository.default_branch` | `field.exists` | `True` | high | accepted | specified |
| `$[].repository.default_branch` | `field.type` | `string` | medium | supported | specified |
| `$[].repository.delete_branch_on_merge` | `field.exists` | `True` | high | accepted | specified |
| `$[].repository.delete_branch_on_merge` | `field.type` | `boolean` | medium | supported | specified |
| `$[].repository.deployments_url` | `field.exists` | `True` | high | accepted | specified |
| `$[].repository.deployments_url` | `field.type` | `string` | medium | supported | specified |
| `$[].repository.description` | `field.exists` | `True` | high | accepted | specified |
| `$[].repository.description` | `field.nullable` | `True` | medium | supported | specified |
| `$[].repository.description` | `field.type` | `string` | medium | supported | specified |
| `$[].repository.disabled` | `field.exists` | `True` | high | accepted | specified |
| `$[].repository.disabled` | `field.type` | `boolean` | medium | supported | specified |
| `$[].repository.downloads_url` | `field.exists` | `True` | high | accepted | specified |
| `$[].repository.downloads_url` | `field.type` | `string` | medium | supported | specified |
| `$[].repository.events_url` | `field.exists` | `True` | high | accepted | specified |
| `$[].repository.events_url` | `field.type` | `string` | medium | supported | specified |
| `$[].repository.fork` | `field.exists` | `True` | high | accepted | specified |
| `$[].repository.fork` | `field.type` | `boolean` | medium | supported | specified |
| `$[].repository.forks` | `field.exists` | `True` | high | accepted | specified |
| `$[].repository.forks` | `field.type` | `integer` | medium | supported | specified |
| `$[].repository.forks_count` | `field.exists` | `True` | high | accepted | specified |
| `$[].repository.forks_count` | `field.type` | `integer` | medium | supported | specified |
| `$[].repository.forks_url` | `field.exists` | `True` | high | accepted | specified |
| `$[].repository.forks_url` | `field.type` | `string` | medium | supported | specified |
| `$[].repository.full_name` | `field.exists` | `True` | high | accepted | specified |
| `$[].repository.full_name` | `field.type` | `string` | medium | supported | specified |
| `$[].repository.git_commits_url` | `field.exists` | `True` | high | accepted | specified |
| `$[].repository.git_commits_url` | `field.type` | `string` | medium | supported | specified |
| `$[].repository.git_refs_url` | `field.exists` | `True` | high | accepted | specified |
| `$[].repository.git_refs_url` | `field.type` | `string` | medium | supported | specified |
| `$[].repository.git_tags_url` | `field.exists` | `True` | high | accepted | specified |
| `$[].repository.git_tags_url` | `field.type` | `string` | medium | supported | specified |
| `$[].repository.git_url` | `field.exists` | `True` | high | accepted | specified |
| `$[].repository.git_url` | `field.type` | `string` | medium | supported | specified |
| `$[].repository.has_discussions` | `field.exists` | `True` | high | accepted | specified |
| `$[].repository.has_discussions` | `field.type` | `boolean` | medium | supported | specified |
| `$[].repository.has_downloads` | `field.exists` | `True` | high | accepted | specified |
| `$[].repository.has_downloads` | `field.type` | `boolean` | medium | supported | specified |
| `$[].repository.has_issues` | `field.exists` | `True` | high | accepted | specified |
| `$[].repository.has_issues` | `field.type` | `boolean` | medium | supported | specified |
| `$[].repository.has_pages` | `field.exists` | `True` | high | accepted | specified |
| `$[].repository.has_pages` | `field.type` | `boolean` | medium | supported | specified |
| `$[].repository.has_projects` | `field.exists` | `True` | high | accepted | specified |
| `$[].repository.has_projects` | `field.type` | `boolean` | medium | supported | specified |
| `$[].repository.has_pull_requests` | `field.exists` | `True` | high | accepted | specified |
| `$[].repository.has_pull_requests` | `field.type` | `boolean` | medium | supported | specified |
| `$[].repository.has_wiki` | `field.exists` | `True` | high | accepted | specified |
| `$[].repository.has_wiki` | `field.type` | `boolean` | medium | supported | specified |
| `$[].repository.homepage` | `field.exists` | `True` | high | accepted | specified |
| `$[].repository.homepage` | `field.nullable` | `True` | medium | supported | specified |
| `$[].repository.homepage` | `field.type` | `string` | medium | supported | specified |
| `$[].repository.hooks_url` | `field.exists` | `True` | high | accepted | specified |
| `$[].repository.hooks_url` | `field.type` | `string` | medium | supported | specified |
| `$[].repository.html_url` | `field.exists` | `True` | high | accepted | specified |
| `$[].repository.html_url` | `field.type` | `string` | medium | supported | specified |
| `$[].repository.id` | `field.exists` | `True` | high | accepted | specified |
| `$[].repository.id` | `field.semantic_role` | `identifier` | low | supported | documented |
| `$[].repository.id` | `field.type` | `integer` | medium | supported | specified |
| `$[].repository.is_template` | `field.exists` | `True` | high | accepted | specified |
| `$[].repository.is_template` | `field.type` | `boolean` | medium | supported | specified |
| `$[].repository.issue_comment_url` | `field.exists` | `True` | high | accepted | specified |
| `$[].repository.issue_comment_url` | `field.type` | `string` | medium | supported | specified |
| `$[].repository.issue_events_url` | `field.exists` | `True` | high | accepted | specified |
| `$[].repository.issue_events_url` | `field.type` | `string` | medium | supported | specified |
| `$[].repository.issues_url` | `field.exists` | `True` | high | accepted | specified |
| `$[].repository.issues_url` | `field.type` | `string` | medium | supported | specified |
| `$[].repository.keys_url` | `field.exists` | `True` | high | accepted | specified |
| `$[].repository.keys_url` | `field.type` | `string` | medium | supported | specified |
| `$[].repository.labels_url` | `field.exists` | `True` | high | accepted | specified |
| `$[].repository.labels_url` | `field.type` | `string` | medium | supported | specified |
| `$[].repository.language` | `field.exists` | `True` | high | accepted | specified |
| `$[].repository.language` | `field.nullable` | `True` | medium | supported | specified |
| `$[].repository.language` | `field.type` | `string` | medium | supported | specified |
| `$[].repository.languages_url` | `field.exists` | `True` | high | accepted | specified |
| `$[].repository.languages_url` | `field.type` | `string` | medium | supported | specified |
| `$[].repository.license` | `field.exists` | `True` | high | accepted | specified |
| `$[].repository.license` | `field.nullable` | `True` | medium | supported | specified |
| `$[].repository.license` | `field.type` | `object` | medium | supported | specified |
| `$[].repository.license.html_url` | `field.exists` | `True` | high | accepted | specified |
| `$[].repository.license.html_url` | `field.type` | `string` | medium | supported | specified |
| `$[].repository.license.key` | `field.exists` | `True` | high | accepted | specified |
| `$[].repository.license.key` | `field.semantic_role` | `identifier` | very_low | supported | inferred |
| `$[].repository.license.key` | `field.type` | `string` | medium | supported | specified |
| `$[].repository.license.name` | `field.exists` | `True` | high | accepted | specified |
| `$[].repository.license.name` | `field.type` | `string` | medium | supported | specified |
| `$[].repository.license.node_id` | `field.exists` | `True` | high | accepted | specified |
| `$[].repository.license.node_id` | `field.semantic_role` | `identifier` | very_low | supported | inferred |
| `$[].repository.license.node_id` | `field.type` | `string` | medium | supported | specified |
| `$[].repository.license.spdx_id` | `field.exists` | `True` | high | accepted | specified |
| `$[].repository.license.spdx_id` | `field.nullable` | `True` | medium | supported | specified |
| `$[].repository.license.spdx_id` | `field.semantic_role` | `identifier` | very_low | supported | inferred |
| `$[].repository.license.spdx_id` | `field.type` | `string` | medium | supported | specified |
| `$[].repository.license.url` | `field.exists` | `True` | high | accepted | specified |
| `$[].repository.license.url` | `field.nullable` | `True` | medium | supported | specified |
| `$[].repository.license.url` | `field.type` | `string` | medium | supported | specified |
| `$[].repository.master_branch` | `field.exists` | `True` | high | accepted | specified |
| `$[].repository.master_branch` | `field.type` | `string` | medium | supported | specified |
| `$[].repository.merge_commit_message` | `field.exists` | `True` | high | accepted | specified |
| `$[].repository.merge_commit_message` | `field.type` | `string` | medium | supported | specified |
| `$[].repository.merge_commit_title` | `field.exists` | `True` | high | accepted | specified |
| `$[].repository.merge_commit_title` | `field.type` | `string` | medium | supported | specified |
| `$[].repository.merges_url` | `field.exists` | `True` | high | accepted | specified |
| `$[].repository.merges_url` | `field.type` | `string` | medium | supported | specified |
| `$[].repository.milestones_url` | `field.exists` | `True` | high | accepted | specified |
| `$[].repository.milestones_url` | `field.type` | `string` | medium | supported | specified |
| `$[].repository.mirror_url` | `field.exists` | `True` | high | accepted | specified |
| `$[].repository.mirror_url` | `field.nullable` | `True` | medium | supported | specified |
| `$[].repository.mirror_url` | `field.type` | `string` | medium | supported | specified |
| `$[].repository.name` | `field.exists` | `True` | high | accepted | specified |
| `$[].repository.name` | `field.type` | `string` | medium | supported | specified |
| `$[].repository.node_id` | `field.exists` | `True` | high | accepted | specified |
| `$[].repository.node_id` | `field.semantic_role` | `identifier` | very_low | supported | inferred |
| `$[].repository.node_id` | `field.type` | `string` | medium | supported | specified |
| `$[].repository.notifications_url` | `field.exists` | `True` | high | accepted | specified |
| `$[].repository.notifications_url` | `field.type` | `string` | medium | supported | specified |
| `$[].repository.open_issues` | `field.exists` | `True` | high | accepted | specified |
| `$[].repository.open_issues` | `field.type` | `integer` | medium | supported | specified |
| `$[].repository.open_issues_count` | `field.exists` | `True` | high | accepted | specified |
| `$[].repository.open_issues_count` | `field.type` | `integer` | medium | supported | specified |
| `$[].repository.owner` | `field.exists` | `True` | high | accepted | specified |
| `$[].repository.owner` | `field.type` | `object` | medium | supported | specified |
| `$[].repository.owner.avatar_url` | `field.exists` | `True` | high | accepted | specified |
| `$[].repository.owner.avatar_url` | `field.type` | `string` | medium | supported | specified |
| `$[].repository.owner.email` | `field.exists` | `True` | high | accepted | specified |
| `$[].repository.owner.email` | `field.nullable` | `True` | medium | supported | specified |
| `$[].repository.owner.email` | `field.type` | `string` | medium | supported | specified |
| `$[].repository.owner.events_url` | `field.exists` | `True` | high | accepted | specified |
| `$[].repository.owner.events_url` | `field.type` | `string` | medium | supported | specified |
| `$[].repository.owner.followers_url` | `field.exists` | `True` | high | accepted | specified |
| `$[].repository.owner.followers_url` | `field.type` | `string` | medium | supported | specified |
| `$[].repository.owner.following_url` | `field.exists` | `True` | high | accepted | specified |
| `$[].repository.owner.following_url` | `field.type` | `string` | medium | supported | specified |
| `$[].repository.owner.gists_url` | `field.exists` | `True` | high | accepted | specified |
| `$[].repository.owner.gists_url` | `field.type` | `string` | medium | supported | specified |
| `$[].repository.owner.gravatar_id` | `field.exists` | `True` | high | accepted | specified |
| `$[].repository.owner.gravatar_id` | `field.nullable` | `True` | medium | supported | specified |
| `$[].repository.owner.gravatar_id` | `field.semantic_role` | `identifier` | very_low | supported | inferred |
| `$[].repository.owner.gravatar_id` | `field.type` | `string` | medium | supported | specified |
| `$[].repository.owner.html_url` | `field.exists` | `True` | high | accepted | specified |
| `$[].repository.owner.html_url` | `field.type` | `string` | medium | supported | specified |
| `$[].repository.owner.id` | `field.exists` | `True` | high | accepted | specified |
| `$[].repository.owner.id` | `field.semantic_role` | `identifier` | very_low | supported | inferred |
| `$[].repository.owner.id` | `field.type` | `integer` | medium | supported | specified |
| `$[].repository.owner.login` | `field.exists` | `True` | high | accepted | specified |
| `$[].repository.owner.login` | `field.type` | `string` | medium | supported | specified |
| `$[].repository.owner.name` | `field.exists` | `True` | high | accepted | specified |
| `$[].repository.owner.name` | `field.nullable` | `True` | medium | supported | specified |
| `$[].repository.owner.name` | `field.type` | `string` | medium | supported | specified |
| `$[].repository.owner.node_id` | `field.exists` | `True` | high | accepted | specified |
| `$[].repository.owner.node_id` | `field.semantic_role` | `identifier` | very_low | supported | inferred |
| `$[].repository.owner.node_id` | `field.type` | `string` | medium | supported | specified |
| `$[].repository.owner.organizations_url` | `field.exists` | `True` | high | accepted | specified |
| `$[].repository.owner.organizations_url` | `field.type` | `string` | medium | supported | specified |
| `$[].repository.owner.received_events_url` | `field.exists` | `True` | high | accepted | specified |
| `$[].repository.owner.received_events_url` | `field.type` | `string` | medium | supported | specified |
| `$[].repository.owner.repos_url` | `field.exists` | `True` | high | accepted | specified |
| `$[].repository.owner.repos_url` | `field.type` | `string` | medium | supported | specified |
| `$[].repository.owner.site_admin` | `field.exists` | `True` | high | accepted | specified |
| `$[].repository.owner.site_admin` | `field.type` | `boolean` | medium | supported | specified |
| `$[].repository.owner.starred_at` | `field.exists` | `True` | high | accepted | specified |
| `$[].repository.owner.starred_at` | `field.type` | `string` | medium | supported | specified |
| `$[].repository.owner.starred_url` | `field.exists` | `True` | high | accepted | specified |
| `$[].repository.owner.starred_url` | `field.type` | `string` | medium | supported | specified |
| `$[].repository.owner.subscriptions_url` | `field.exists` | `True` | high | accepted | specified |
| `$[].repository.owner.subscriptions_url` | `field.type` | `string` | medium | supported | specified |
| `$[].repository.owner.type` | `field.exists` | `True` | high | accepted | specified |
| `$[].repository.owner.type` | `field.type` | `string` | medium | supported | specified |
| `$[].repository.owner.url` | `field.exists` | `True` | high | accepted | specified |
| `$[].repository.owner.url` | `field.type` | `string` | medium | supported | specified |
| `$[].repository.owner.user_view_type` | `field.exists` | `True` | high | accepted | specified |
| `$[].repository.owner.user_view_type` | `field.type` | `string` | medium | supported | specified |
| `$[].repository.permissions` | `field.exists` | `True` | high | accepted | specified |
| `$[].repository.permissions` | `field.type` | `object` | medium | supported | specified |
| `$[].repository.permissions.admin` | `field.exists` | `True` | high | accepted | specified |
| `$[].repository.permissions.admin` | `field.type` | `boolean` | medium | supported | specified |
| `$[].repository.permissions.maintain` | `field.exists` | `True` | high | accepted | specified |
| `$[].repository.permissions.maintain` | `field.type` | `boolean` | medium | supported | specified |
| `$[].repository.permissions.pull` | `field.exists` | `True` | high | accepted | specified |
| `$[].repository.permissions.pull` | `field.type` | `boolean` | medium | supported | specified |
| `$[].repository.permissions.push` | `field.exists` | `True` | high | accepted | specified |
| `$[].repository.permissions.push` | `field.type` | `boolean` | medium | supported | specified |
| `$[].repository.permissions.triage` | `field.exists` | `True` | high | accepted | specified |
| `$[].repository.permissions.triage` | `field.type` | `boolean` | medium | supported | specified |
| `$[].repository.private` | `field.exists` | `True` | high | accepted | specified |
| `$[].repository.private` | `field.type` | `boolean` | medium | supported | specified |
| `$[].repository.pull_request_creation_policy` | `field.exists` | `True` | high | accepted | specified |
| `$[].repository.pull_request_creation_policy` | `field.type` | `string` | medium | supported | specified |
| `$[].repository.pulls_url` | `field.exists` | `True` | high | accepted | specified |
| `$[].repository.pulls_url` | `field.type` | `string` | medium | supported | specified |
| `$[].repository.pushed_at` | `field.exists` | `True` | high | accepted | specified |
| `$[].repository.pushed_at` | `field.nullable` | `True` | medium | supported | specified |
| `$[].repository.pushed_at` | `field.type` | `timestamp` | medium | supported | specified |
| `$[].repository.releases_url` | `field.exists` | `True` | high | accepted | specified |
| `$[].repository.releases_url` | `field.type` | `string` | medium | supported | specified |
| `$[].repository.size` | `field.exists` | `True` | high | accepted | specified |
| `$[].repository.size` | `field.type` | `integer` | medium | supported | specified |
| `$[].repository.squash_merge_commit_message` | `field.exists` | `True` | high | accepted | specified |
| `$[].repository.squash_merge_commit_message` | `field.type` | `string` | medium | supported | specified |
| `$[].repository.squash_merge_commit_title` | `field.exists` | `True` | high | accepted | specified |
| `$[].repository.squash_merge_commit_title` | `field.type` | `string` | medium | supported | specified |
| `$[].repository.ssh_url` | `field.exists` | `True` | high | accepted | specified |
| `$[].repository.ssh_url` | `field.type` | `string` | medium | supported | specified |
| `$[].repository.stargazers_count` | `field.exists` | `True` | high | accepted | specified |
| `$[].repository.stargazers_count` | `field.type` | `integer` | medium | supported | specified |
| `$[].repository.stargazers_url` | `field.exists` | `True` | high | accepted | specified |
| `$[].repository.stargazers_url` | `field.type` | `string` | medium | supported | specified |
| `$[].repository.starred_at` | `field.exists` | `True` | high | accepted | specified |
| `$[].repository.starred_at` | `field.type` | `string` | medium | supported | specified |
| `$[].repository.statuses_url` | `field.exists` | `True` | high | accepted | specified |
| `$[].repository.statuses_url` | `field.type` | `string` | medium | supported | specified |
| `$[].repository.subscribers_url` | `field.exists` | `True` | high | accepted | specified |
| `$[].repository.subscribers_url` | `field.type` | `string` | medium | supported | specified |
| `$[].repository.subscription_url` | `field.exists` | `True` | high | accepted | specified |
| `$[].repository.subscription_url` | `field.type` | `string` | medium | supported | specified |
| `$[].repository.svn_url` | `field.exists` | `True` | high | accepted | specified |
| `$[].repository.svn_url` | `field.type` | `string` | medium | supported | specified |
| `$[].repository.tags_url` | `field.exists` | `True` | high | accepted | specified |
| `$[].repository.tags_url` | `field.type` | `string` | medium | supported | specified |
| `$[].repository.teams_url` | `field.exists` | `True` | high | accepted | specified |
| `$[].repository.teams_url` | `field.type` | `string` | medium | supported | specified |
| `$[].repository.temp_clone_token` | `field.exists` | `True` | high | accepted | specified |
| `$[].repository.temp_clone_token` | `field.type` | `string` | medium | supported | specified |
| `$[].repository.topics` | `field.exists` | `True` | high | accepted | specified |
| `$[].repository.topics` | `field.type` | `array` | medium | supported | specified |
| `$[].repository.topics[]` | `field.exists` | `True` | high | accepted | specified |
| `$[].repository.topics[]` | `field.type` | `string` | medium | supported | specified |
| `$[].repository.trees_url` | `field.exists` | `True` | high | accepted | specified |
| `$[].repository.trees_url` | `field.type` | `string` | medium | supported | specified |
| `$[].repository.updated_at` | `field.exists` | `True` | high | accepted | specified |
| `$[].repository.updated_at` | `field.nullable` | `True` | medium | supported | specified |
| `$[].repository.updated_at` | `field.semantic_role` | `modification_time` | very_low | supported | inferred |
| `$[].repository.updated_at` | `field.type` | `timestamp` | medium | supported | specified |
| `$[].repository.url` | `field.exists` | `True` | high | accepted | specified |
| `$[].repository.url` | `field.type` | `string` | medium | supported | specified |
| `$[].repository.use_squash_pr_title_as_default` | `field.exists` | `True` | high | accepted | specified |
| `$[].repository.use_squash_pr_title_as_default` | `field.type` | `boolean` | medium | supported | specified |
| `$[].repository.visibility` | `field.exists` | `True` | high | accepted | specified |
| `$[].repository.visibility` | `field.type` | `string` | medium | supported | specified |
| `$[].repository.watchers` | `field.exists` | `True` | high | accepted | specified |
| `$[].repository.watchers` | `field.type` | `integer` | medium | supported | specified |
| `$[].repository.watchers_count` | `field.exists` | `True` | high | accepted | specified |
| `$[].repository.watchers_count` | `field.type` | `integer` | medium | supported | specified |
| `$[].repository.web_commit_signoff_required` | `field.exists` | `True` | high | accepted | specified |
| `$[].repository.web_commit_signoff_required` | `field.type` | `boolean` | medium | supported | specified |
| `$[].repository_url` | `field.exists` | `True` | very_high | accepted | observed, specified |
| `$[].repository_url` | `field.nullable` | `False` | high | accepted | observed |
| `$[].repository_url` | `field.type` | `string` | very_high | accepted | observed, specified |
| `$[].state` | `field.exists` | `True` | very_high | accepted | observed, specified |
| `$[].state` | `field.nullable` | `False` | high | accepted | observed |
| `$[].state` | `field.type` | `string` | very_high | accepted | observed, specified |
| `$[].state_reason` | `field.exists` | `True` | very_high | accepted | observed, specified |
| `$[].state_reason` | `field.nullable` | `True` | very_high | accepted | observed, specified |
| `$[].state_reason` | `field.type` | `string` | very_high | accepted | observed, specified |
| `$[].sub_issues_summary` | `field.exists` | `True` | very_high | accepted | observed, specified |
| `$[].sub_issues_summary` | `field.type` | `object` | very_high | accepted | observed, specified |
| `$[].sub_issues_summary.completed` | `field.exists` | `True` | very_high | accepted | observed, specified |
| `$[].sub_issues_summary.completed` | `field.type` | `integer` | very_high | accepted | observed, specified |
| `$[].sub_issues_summary.percent_completed` | `field.exists` | `True` | very_high | accepted | observed, specified |
| `$[].sub_issues_summary.percent_completed` | `field.type` | `integer` | very_high | accepted | observed, specified |
| `$[].sub_issues_summary.total` | `field.exists` | `True` | very_high | accepted | observed, specified |
| `$[].sub_issues_summary.total` | `field.type` | `integer` | very_high | accepted | observed, specified |
| `$[].timeline_url` | `field.exists` | `True` | very_high | accepted | observed, specified |
| `$[].timeline_url` | `field.nullable` | `False` | high | accepted | observed |
| `$[].timeline_url` | `field.type` | `string` | very_high | accepted | observed, specified |
| `$[].title` | `field.exists` | `True` | very_high | accepted | observed, specified |
| `$[].title` | `field.nullable` | `False` | high | accepted | observed |
| `$[].title` | `field.type` | `string` | very_high | accepted | observed, specified |
| `$[].type` | `field.exists` | `True` | very_high | accepted | observed, specified |
| `$[].type` | `field.nullable` | `True` | very_high | accepted | observed, specified |
| `$[].type` | `field.type` | `null` | medium | supported | observed, specified |
| `$[].type.color` | `field.exists` | `True` | high | accepted | specified |
| `$[].type.color` | `field.nullable` | `True` | medium | supported | specified |
| `$[].type.color` | `field.type` | `string` | medium | supported | specified |
| `$[].type.created_at` | `field.exists` | `True` | high | accepted | specified |
| `$[].type.created_at` | `field.semantic_role` | `creation_time` | low | supported | documented |
| `$[].type.created_at` | `field.type` | `timestamp` | medium | supported | specified |
| `$[].type.description` | `field.exists` | `True` | high | accepted | specified |
| `$[].type.description` | `field.nullable` | `True` | medium | supported | specified |
| `$[].type.description` | `field.type` | `string` | medium | supported | specified |
| `$[].type.id` | `field.exists` | `True` | high | accepted | specified |
| `$[].type.id` | `field.semantic_role` | `identifier` | low | supported | documented |
| `$[].type.id` | `field.type` | `integer` | medium | supported | specified |
| `$[].type.is_enabled` | `field.exists` | `True` | high | accepted | specified |
| `$[].type.is_enabled` | `field.type` | `boolean` | medium | supported | specified |
| `$[].type.name` | `field.exists` | `True` | high | accepted | specified |
| `$[].type.name` | `field.type` | `string` | medium | supported | specified |
| `$[].type.node_id` | `field.exists` | `True` | high | accepted | specified |
| `$[].type.node_id` | `field.semantic_role` | `identifier` | low | supported | documented |
| `$[].type.node_id` | `field.type` | `string` | medium | supported | specified |
| `$[].type.updated_at` | `field.exists` | `True` | high | accepted | specified |
| `$[].type.updated_at` | `field.semantic_role` | `modification_time` | low | supported | documented |
| `$[].type.updated_at` | `field.type` | `timestamp` | medium | supported | specified |
| `$[].updated_at` | `field.exists` | `True` | very_high | accepted | observed, specified |
| `$[].updated_at` | `field.nullable` | `False` | high | accepted | observed |
| `$[].updated_at` | `field.semantic_role` | `modification_time` | medium | supported | documented, inferred |
| `$[].updated_at` | `field.type` | `timestamp` | very_high | accepted | observed, specified |
| `$[].updated_at` | `filter.boundary_inclusive` | `True` | very_high | accepted | experimental |
| `$[].updated_at` | `filter.supported` | `True` | very_high | accepted | experimental |
| `$[].url` | `field.exists` | `True` | very_high | accepted | observed, specified |
| `$[].url` | `field.nullable` | `False` | high | accepted | observed |
| `$[].url` | `field.type` | `string` | very_high | accepted | observed, specified |
| `$[].user` | `field.exists` | `True` | very_high | accepted | observed, specified |
| `$[].user` | `field.nullable` | `False` | medium | supported | observed, specified |
| `$[].user` | `field.type` | `object` | very_high | accepted | observed, specified |
| `$[].user.avatar_url` | `field.exists` | `True` | very_high | accepted | observed, specified |
| `$[].user.avatar_url` | `field.nullable` | `False` | high | accepted | observed |
| `$[].user.avatar_url` | `field.type` | `string` | very_high | accepted | observed, specified |
| `$[].user.email` | `field.exists` | `True` | high | accepted | specified |
| `$[].user.email` | `field.nullable` | `True` | medium | supported | specified |
| `$[].user.email` | `field.type` | `string` | medium | supported | specified |
| `$[].user.events_url` | `field.exists` | `True` | very_high | accepted | observed, specified |
| `$[].user.events_url` | `field.nullable` | `False` | high | accepted | observed |
| `$[].user.events_url` | `field.type` | `string` | very_high | accepted | observed, specified |
| `$[].user.followers_url` | `field.exists` | `True` | very_high | accepted | observed, specified |
| `$[].user.followers_url` | `field.nullable` | `False` | high | accepted | observed |
| `$[].user.followers_url` | `field.type` | `string` | very_high | accepted | observed, specified |
| `$[].user.following_url` | `field.exists` | `True` | very_high | accepted | observed, specified |
| `$[].user.following_url` | `field.nullable` | `False` | high | accepted | observed |
| `$[].user.following_url` | `field.type` | `string` | very_high | accepted | observed, specified |
| `$[].user.gists_url` | `field.exists` | `True` | very_high | accepted | observed, specified |
| `$[].user.gists_url` | `field.nullable` | `False` | high | accepted | observed |
| `$[].user.gists_url` | `field.type` | `string` | very_high | accepted | observed, specified |
| `$[].user.gravatar_id` | `field.exists` | `True` | very_high | accepted | observed, specified |
| `$[].user.gravatar_id` | `field.nullable` | `False` | medium | supported | observed, specified |
| `$[].user.gravatar_id` | `field.semantic_role` | `identifier` | very_low | supported | inferred |
| `$[].user.gravatar_id` | `field.type` | `string` | very_high | accepted | observed, specified |
| `$[].user.html_url` | `field.exists` | `True` | very_high | accepted | observed, specified |
| `$[].user.html_url` | `field.nullable` | `False` | high | accepted | observed |
| `$[].user.html_url` | `field.type` | `string` | very_high | accepted | observed, specified |
| `$[].user.id` | `field.exists` | `True` | very_high | accepted | observed, specified |
| `$[].user.id` | `field.nullable` | `False` | high | accepted | observed |
| `$[].user.id` | `field.semantic_role` | `identifier` | high | accepted | derived, inferred |
| `$[].user.id` | `field.type` | `integer` | very_high | accepted | observed, specified |
| `$[].user.login` | `field.exists` | `True` | very_high | accepted | observed, specified |
| `$[].user.login` | `field.nullable` | `False` | high | accepted | observed |
| `$[].user.login` | `field.type` | `string` | very_high | accepted | observed, specified |
| `$[].user.name` | `field.exists` | `True` | high | accepted | specified |
| `$[].user.name` | `field.nullable` | `True` | medium | supported | specified |
| `$[].user.name` | `field.type` | `string` | medium | supported | specified |
| `$[].user.node_id` | `field.exists` | `True` | very_high | accepted | observed, specified |
| `$[].user.node_id` | `field.nullable` | `False` | high | accepted | observed |
| `$[].user.node_id` | `field.semantic_role` | `identifier` | high | accepted | derived, inferred |
| `$[].user.node_id` | `field.type` | `string` | very_high | accepted | observed, specified |
| `$[].user.organizations_url` | `field.exists` | `True` | very_high | accepted | observed, specified |
| `$[].user.organizations_url` | `field.nullable` | `False` | high | accepted | observed |
| `$[].user.organizations_url` | `field.type` | `string` | very_high | accepted | observed, specified |
| `$[].user.received_events_url` | `field.exists` | `True` | very_high | accepted | observed, specified |
| `$[].user.received_events_url` | `field.nullable` | `False` | high | accepted | observed |
| `$[].user.received_events_url` | `field.type` | `string` | very_high | accepted | observed, specified |
| `$[].user.repos_url` | `field.exists` | `True` | very_high | accepted | observed, specified |
| `$[].user.repos_url` | `field.nullable` | `False` | high | accepted | observed |
| `$[].user.repos_url` | `field.type` | `string` | very_high | accepted | observed, specified |
| `$[].user.site_admin` | `field.exists` | `True` | very_high | accepted | observed, specified |
| `$[].user.site_admin` | `field.nullable` | `False` | high | accepted | observed |
| `$[].user.site_admin` | `field.type` | `boolean` | very_high | accepted | observed, specified |
| `$[].user.starred_at` | `field.exists` | `True` | high | accepted | specified |
| `$[].user.starred_at` | `field.type` | `string` | medium | supported | specified |
| `$[].user.starred_url` | `field.exists` | `True` | very_high | accepted | observed, specified |
| `$[].user.starred_url` | `field.nullable` | `False` | high | accepted | observed |
| `$[].user.starred_url` | `field.type` | `string` | very_high | accepted | observed, specified |
| `$[].user.subscriptions_url` | `field.exists` | `True` | very_high | accepted | observed, specified |
| `$[].user.subscriptions_url` | `field.nullable` | `False` | high | accepted | observed |
| `$[].user.subscriptions_url` | `field.type` | `string` | very_high | accepted | observed, specified |
| `$[].user.type` | `field.exists` | `True` | very_high | accepted | observed, specified |
| `$[].user.type` | `field.nullable` | `False` | high | accepted | observed |
| `$[].user.type` | `field.type` | `string` | very_high | accepted | observed, specified |
| `$[].user.url` | `field.exists` | `True` | very_high | accepted | observed, specified |
| `$[].user.url` | `field.nullable` | `False` | high | accepted | observed |
| `$[].user.url` | `field.type` | `string` | very_high | accepted | observed, specified |
| `$[].user.user_view_type` | `field.exists` | `True` | very_high | accepted | observed, specified |
| `$[].user.user_view_type` | `field.nullable` | `False` | high | accepted | observed |
| `$[].user.user_view_type` | `field.type` | `string` | very_high | accepted | observed, specified |

---

*Derived from 2432 immutable claim(s) and 2173 evidence record(s). Nothing in this report is stored: re-running `lab report` recomputes every conclusion from the claim set, so a change to a parser or a resolution rule is visible as a change here.*
