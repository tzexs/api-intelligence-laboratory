# API Intelligence Report — Acme Customers API

**Generated:** 2026-08-12T01:32:38+00:00  
**Provider:** Acme (simulated)  
**API version:** 1.4.0  
**Environment:** `simulated`  
**Corpus tier / role:** simulated / development  
**Base URL:** `http://127.0.0.1:8099`  

> **Simulated provider.** Every claim below is asserted in `environment: simulated` and cannot support a conclusion about any real API. This entry exists to make experiments possible that would be unsafe or impossible against a third party.

> **Summary.** 108 claim(s) resolved into 76 conclusion(s). Capabilities ready: full_load. Blocked: deletion_detection, incremental_sync. 1 question(s) require human confirmation.

## 1. What sources do we have?

| Kind | Source | Declared version | Bytes | sha256 | Acquired |
|---|---|---|---|---|---|
| `customer_statement` | statements.yaml | — | 2,173 | `4ab41fbfb8d2…` | 2026-08-12 |
| `openapi` | ../../mock_provider/openapi.json | 1.4.0 | 5,966 | `b08854922d47…` | 2026-08-12 |

**Evidence by kind:** `customer_provided` × 4, `derived` × 1, `documented` × 7, `experimental` × 6, `inferred` × 7, `observed` × 20, `specified` × 45

## 2. What did the machine-readable specification tell us?

45 claim(s) were extracted deterministically from specifications.

`auth.credential_location` × 1, `auth.scheme_required` × 1, `collection.max_page_size` × 1, `field.exists` × 17, `field.nullable` × 2, `field.type` × 17, `filter.supported` × 4, `operation.exists` × 2

## 3. What did documentation, the provider and the customer tell us?

- **`collection.max_page_size`** on `GET /customers` = `50`  
  `customer_provided` from statements.yaml @ `#/statements/1` — internal://acme-integration-notes/2026-07-14 -- "We asked for 500 like the docs say and only ever got 50 back. Support told us 50 is the real cap and the documentation is stale."
- **`collection.pagination_style`** on `GET /customers` = `cursor`  
  `customer_provided` from statements.yaml @ `#/statements/0` — internal://acme-integration-notes/2026-07-14 -- "Ignore the offset parameter in their docs, it does nothing. In production you have to follow meta.next_cursor or you just get page one forever."
- **`collection.pagination_style`** on `GET /customers` = `offset`  
  `documented` from ../../mock_provider/openapi.json @ `#/paths/~1customers/get/description` — operation description asserts: Returns a paginated list of customers, ordered by updated_at ascending. Use the limit and offset parameters to page through the full result set.
- **`deletion.observability`** on `GET /customers` = `soft_delete_flag`  
  `customer_provided` from statements.yaml @ `#/statements/3` — internal://acme-integration-notes/2026-07-14 -- "Nothing is ever hard-deleted as far as we can tell. Pass include_archived=true and you see everything."
- **`field.semantic_role`** on `GET /customers/{customer_id}::$.data.archived` = `soft_delete_flag`  
  `documented` from ../../mock_provider/openapi.json @ `#/paths/~1customers~1{customer_id}/get/responses/200/content/application~1json/schema/properties/data/properties/archived` — description asserts role: Whether the customer has been archived. Archived customers are soft-deleted and excluded from listings by default.
- **`field.semantic_role`** on `GET /customers/{customer_id}::$.data.id` = `identifier`  
  `documented` from ../../mock_provider/openapi.json @ `#/paths/~1customers~1{customer_id}/get/responses/200/content/application~1json/schema/properties/data/properties/id` — description asserts role: Unique identifier for the customer.
- **`field.semantic_role`** on `GET /customers/{customer_id}::$.data.updated_at` = `modification_time`  
  `documented` from ../../mock_provider/openapi.json @ `#/paths/~1customers~1{customer_id}/get/responses/200/content/application~1json/schema/properties/data/properties/updated_at` — description asserts role: The date and time at which the customer was last modified. Always populated.
- **`field.semantic_role`** on `GET /customers::$.data[].archived` = `soft_delete_flag`  
  `documented` from ../../mock_provider/openapi.json @ `#/paths/~1customers/get/responses/200/content/application~1json/schema/properties/data/items/properties/archived` — description asserts role: Whether the customer has been archived. Archived customers are soft-deleted and excluded from listings by default.
- **`field.semantic_role`** on `GET /customers::$.data[].archived` = `soft_delete_flag`  
  `customer_provided` from statements.yaml @ `#/statements/2` — internal://acme-integration-notes/2026-07-14 -- "Deleting a customer in the Acme UI sets archived to true. The record stays in the API but disappears from the default listing."
- **`field.semantic_role`** on `GET /customers::$.data[].id` = `identifier`  
  `documented` from ../../mock_provider/openapi.json @ `#/paths/~1customers/get/responses/200/content/application~1json/schema/properties/data/items/properties/id` — description asserts role: Unique identifier for the customer.
- **`field.semantic_role`** on `GET /customers::$.data[].updated_at` = `modification_time`  
  `documented` from ../../mock_provider/openapi.json @ `#/paths/~1customers/get/responses/200/content/application~1json/schema/properties/data/items/properties/updated_at` — description asserts role: The date and time at which the customer was last modified. Always populated.

## 4. What did runtime experiments reveal?

### X-01 — customers (completed)

**Hypothesis.** Paging until the termination signal yields a complete, duplicate-free result set, and the mechanism is determinable from runtime behaviour alone.

**Expected.** A next-page pointer is discoverable; following it terminates; no record appears on two pages; an oversized page size is either clamped or rejected.

**Actual.** style=cursor; pages walked=4; distinct records=60; duplicates=0; termination=next pointer absent/null at meta.next_cursor (null: end of collection); empty page observed at position 4

**Observations.**

- page 1: 20 record(s) at $.data[]; next via meta.next_cursor -> present; has_more=True; total=60
- page 2: 20 record(s) at $.data[]; next via meta.next_cursor -> present; has_more=True
- page 3: 20 record(s) at $.data[]; next via meta.next_cursor -> present; has_more=True
- page 4: 0 record(s) at $.data[]; next via meta.next_cursor (null: end of collection) -> absent; has_more=False
- walk terminated at page 4: meta.next_cursor (null: end of collection)
- no duplicates across 4 page(s) / 60 distinct record(s)
- empty page(s) returned at position(s) [4]
- identical request repeated: id sequence matched
- page size 999 requested, 50 returned: silently clamped. An extractor sizing its own batches from the documented maximum would under-read without any error.
- invalid cursor -> HTTP 400, structured error body

**Interpretation.** Runtime behaviour indicates cursor pagination. No duplicates were observed across the pages walked. An oversized page request returned 50 records. Termination: next pointer absent/null at meta.next_cursor (null: end of collection); empty page observed at position 4.

*Reproducibility: 7 request(s), 47 claim(s); evidence strength: multi-request walk (up to 5 pages) plus a repeat-request ordering check and one oversized-page-size probe.*

### X-02 — customers (completed)

**Hypothesis.** 'Field X is a safe incremental watermark' decomposes into seven independently falsifiable sub-claims, and most APIs fail at least one.

**Expected.** Either a candidate field satisfies all seven sub-claims, or the experiment identifies precisely which one it fails.

**Actual.** candidate=updated_at; presence=FAIL; parses=pass; advances-on-modification=pass; filter=pass; duplicate-timestamps=18

**Observations.**

- records located at $.data[]; 25 sampled
- sub-claim 1 (presence): updated_at usable on 23/25 record(s); 2 null or missing
- sub-claim 2 (parses as timestamp): yes; precision/timezone ['second/utc-z']
- sub-claim 7 (duplicate timestamps): 18 duplicate value(s) among 23 record(s) -- records sharing the boundary instant will be re-read or skipped depending on filter inclusivity
- sub-claim 3 (advances on modification): DEMONSTRATED. Record cus_00004d3c1a was modified; updated_at moved 2026-01-01T00:00:00Z -> 2026-01-01T01:00:00Z
- sub-claim 4 (server-side filter): CONFIRMED. since=2026-01-01T23:59:59Z excluded all 19 sampled record(s) older than the boundary, and every record returned satisfied the predicate.
- sub-claim 5 (boundary): since=2026-01-02T00:00:00Z omitted the record(s) at exactly that instant -> EXCLUSIVE (>). Guessing the wrong one silently skips every record written at the watermark instant.

**Interpretation.** updated_at is a candidate modification timestamp and parses cleanly (['second/utc-z']). It is null or absent on 2 of 25 observed record(s), so those records would never appear in an incremental run -- a silent, permanent data loss. It was demonstrated to advance when a record was modified. 18 record(s) share a timestamp with another, so boundary handling determines whether they are re-read or lost.

*Reproducibility: 5 request(s), 3 claim(s); evidence strength: differential probes; sub-claim 3 requires a mutation and is only attempted where writes are permitted.*

### X-03 — customers (completed)

**Hypothesis.** The claim/evidence model can represent agreement, silence and contradiction across sources without losing meaning.

**Expected.** Every resolution lands in exactly one classification; no claim is overwritten; the resolved view is reproducible from the claim set alone.

**Actual.** 76 resolution(s); 3 contradiction(s); reproducible=True; nothing overwritten=True

**Observations.**

- resolution is reproducible from the claim set alone: True
- 108 claim(s) -> 76 resolution(s); classifications: {'static_only': 26, 'contradiction': 3, 'runtime_only': 20, 'human_only': 1, 'agreement': 23, 'computed_only': 3}
- resolutions landing in exactly one classification: 76/76
- CONTRADICTION collection.max_page_size on GET /customers: accepted 50, retained [500] -- accepted 50 over [500]; strongest support is experimental (authority 5 for collection.max_page_size); corroborated by 2 independent evidence kinds; contradicted by specified, which carries materially less authority for this predicate; recorded but not treated as grounds for doubt
- CONTRADICTION collection.pagination_style on GET /customers: accepted 'cursor', retained ['offset'] -- accepted 'cursor' over ['offset']; strongest support is observed (authority 5 for collection.pagination_style); corroborated by 2 independent evidence kinds; contradicted by documented, which carries materially less authority for this predicate; recorded but not treated as grounds for doubt
- CONTRADICTION field.nullable on GET /customers::$.data[].updated_at: accepted True, retained [False] -- accepted True over [False]; strongest support is observed (authority 4 for field.nullable); capped at medium: credibly contradicted by specified
- all contradicted values still present in the store: True
- source-table score: static carried collection.max_page_size 1 time(s), contradicted 1 (100%)
- source-table score: static carried collection.pagination_style 1 time(s), contradicted 1 (100%)
- source-table score: static carried field.nullable 2 time(s), contradicted 1 (50%)

**Interpretation.** The model represented every resolution in exactly one classification without overwriting any claim. 23 fact(s) were corroborated across source families, 26 rest on the specification alone, and 20 were discoverable only by calling the API. The runtime-only group is the direct measure of what no amount of specification reading would have told us. 3 contradiction(s) were retained as explicit disagreement rather than silently resolved.

*Reproducibility: 0 request(s), 0 claim(s); evidence strength: structural check over the stored claim set; no requests issued.*

## 5. What contradicted the documentation?

### `collection.max_page_size` on `GET /customers`

```text
customer_provided, experimental:
    50
specified:
    500

Evidence:
    `experimental` from run `run-20260812T013238Z` interaction `int_0f7bc6aee81f5f9e0f0a3c4159b0883d` — probed with 999
    `customer_provided` from statements.yaml @ `#/statements/1` — internal://acme-integration-notes/2026-07-14 -- "We asked for 500 like the docs say and only ever got 50 back. Support told us 50 is the real cap and the documentation is stale."
    `specified` from ../../mock_provider/openapi.json @ `#/paths/~1customers/get/parameters/0/schema/maximum` — declared maximum for 'limit'

Potential ingestion impact:
    Batch sizing taken from the wrong value either errors on every request or silently under-reads while reporting success.

Confidence:
    very_high — strongest support is experimental (authority 5 for collection.max_page_size); corroborated by 2 independent evidence kinds; contradicted by specified, which carries materially less authority for this predicate; recorded but not treated as grounds for doubt
```

### `collection.pagination_style` on `GET /customers`

```text
customer_provided, observed:
    cursor
documented:
    offset

Evidence:
    `customer_provided` from statements.yaml @ `#/statements/0` — internal://acme-integration-notes/2026-07-14 -- "Ignore the offset parameter in their docs, it does nothing. In production you have to follow meta.next_cursor or you just get page one forever."
    `observed` from run `run-20260812T013238Z` interaction `int_0f7bc6aee81f5f9e0f0a3c4159b0883d` — determined from runtime behaviour: meta.next_cursor
    `documented` from ../../mock_provider/openapi.json @ `#/paths/~1customers/get/description` — operation description asserts: Returns a paginated list of customers, ordered by updated_at ascending. Use the limit and offset parameters to page through the full result set.

Potential ingestion impact:
    An extractor built from the contradicted source would page incorrectly — typically re-reading page one indefinitely or terminating after one page.

Confidence:
    very_high — strongest support is observed (authority 5 for collection.pagination_style); corroborated by 2 independent evidence kinds; contradicted by documented, which carries materially less authority for this predicate; recorded but not treated as grounds for doubt
```

### `field.nullable` on `GET /customers::$.data[].updated_at`

```text
observed:
    True
specified:
    False

Evidence:
    `observed` from run `run-20260812T013238Z` interaction `int_0f7bc6aee81f5f9e0f0a3c4159b0883d` — null observed 2/60 times
    `specified` from ../../mock_provider/openapi.json @ `#/paths/~1customers/get/responses/200/content/application~1json/schema/properties/data/items/properties/updated_at` — declared nullability

Potential ingestion impact:
    Records with a null watermark never appear in any incremental run.

Confidence:
    medium — strongest support is observed (authority 4 for field.nullable); capped at medium: credibly contradicted by specified
```

## 6. What could only be learned by calling the API?

| Classification | Count | Meaning |
|---|---|---|
| `agreement` | 23 | corroborated across source families |
| `computed_only` | 3 | derived or inferred; not directly evidenced |
| `contradiction` | 3 | sources disagree; all values retained |
| `human_only` | 1 | asserted by a person, never verified |
| `runtime_only` | 20 | **discoverable only by calling the API** |
| `static_only` | 26 | asserted by spec or docs, never verified at runtime |

Facts no amount of specification reading would have produced:

- `collection.pagination_termination` on `GET /customers` = `next pointer absent/null at meta.next_cursor (null: end of collection); empty page observed at position 4`
- `error.taxonomy` on `GET /customers` = `[{'status': 400, 'structured': True, 'keys': ['error'], 'retry_after_present': False}]`
- `field.exists` on `GET /customers::$.data[].revision` = `True`
- `field.exists` on `GET /customers::$.meta.has_more` = `True`
- `field.exists` on `GET /customers::$.meta.next_cursor` = `True`
- `field.nullable` on `GET /customers::$.data[]` = `False`
- `field.nullable` on `GET /customers::$.data[].archived` = `False`
- `field.nullable` on `GET /customers::$.data[].created_at` = `False`
- `field.nullable` on `GET /customers::$.data[].email` = `False`
- `field.nullable` on `GET /customers::$.data[].id` = `False`
- `field.nullable` on `GET /customers::$.data[].name` = `False`
- `field.nullable` on `GET /customers::$.data[].revision` = `False`
- `field.nullable` on `GET /customers::$.meta.next_cursor` = `True`
- `field.type` on `GET /customers::$.data[].revision` = `integer`
- `field.type` on `GET /customers::$.meta.has_more` = `boolean`
- `field.type` on `GET /customers::$.meta.next_cursor` = `string`
- `filter.boundary_inclusive` on `GET /customers::$.data[].updated_at` = `False`
- `filter.supported` on `GET /customers::$.data[].updated_at` = `True`
- `operation.reachable` on `GET /customers` = `True`
- `ordering.guaranteed` on `GET /customers` = `True`

## 7. What can we safely do? (capability gates)

### `full_load` on `GET /customers` — **READY**

Read every record of a collection exactly once. Requirements satisfied: 5/5.

<details><summary>Satisfied requirements</summary>

- **FL-1** The collection endpoint actually responds successfully — True at very_high (strongest support is observed (authority 5 for operation.reachable))
- **FL-2** The pagination mechanism is known — 'cursor' at very_high (strongest support is observed (authority 5 for collection.pagination_style); corroborated by 2 independent evidence kinds; contradicted by documented, which carries materially less authority for this predicate; recorded but not treated as grounds for doubt)
- **FL-3** The termination condition is known, so extraction can stop correctly — 'next pointer absent/null at meta.next_cursor (null: end of collection); empty page observed at position 4' at very_high (strongest support is experimental (authority 5 for collection.pagination_termination))
- **FL-4** Records carry a stable identifier, so duplicates can be detected — 'identifier' at high (strongest support is derived (authority 3 for field.semantic_role); corroborated by 3 independent evidence kinds)
- **FL-5** Whether ordering is stable across pages is known -- unstable ordering silently duplicates and drops records at page boundaries — True at very_high (strongest support is experimental (authority 5 for ordering.guaranteed))

</details>

### `incremental_sync` on `GET /customers` — **BLOCKED**

Read only records changed since the last run, without loss. Requirements satisfied: 5/6.

| Requirement | Why it is unsatisfied | Who can settle it |
|---|---|---|
| **IN-6** The watermark field is never null -- a nullable watermark drops records from every incremental run without error | confidence_too_low: confidence low < required medium (strongest support is specified (authority 3 for field.nullable); capped at medium: credibly contradicted by observed) | `experiment` |

<details><summary>Satisfied requirements</summary>

- **IN-1** A field is a candidate modification timestamp — 'modification_time' at very_high (strongest support is experimental (authority 5 for field.semantic_role); corroborated by 3 independent evidence kinds)
- **IN-2** That field really parses as a timestamp in live responses — 'timestamp' at very_high (strongest support is observed (authority 4 for field.type); corroborated by 2 independent evidence kinds)
- **IN-3** The field DEMONSTRABLY advances when a record is modified -- not merely described as doing so — 'modification_time' at very_high (strongest support is experimental (authority 5 for field.semantic_role); corroborated by 3 independent evidence kinds)
- **IN-4** A server-side filter on that field exists and actually filters — True at very_high (strongest support is experimental (authority 5 for filter.supported))
- **IN-5** The filter boundary is known to be inclusive or exclusive -- guessing either re-reads or silently skips records at the watermark — False at very_high (strongest support is experimental (authority 5 for filter.boundary_inclusive))

</details>

### `deletion_detection` on `GET /customers` — **BLOCKED**

Learn that a record was deleted, rather than inferring it from absence. Requirements satisfied: 0/1.

| Requirement | Why it is unsatisfied | Who can settle it |
|---|---|---|
| **DL-1** How deletions become observable is known | confidence_too_low: confidence low < required high (strongest support is customer_provided (authority 2 for deletion.observability)) | `human` |

## 8. What requires a human?

1 question(s) cannot be answered by any experiment we are permitted to run against this API:

- **DL-1** — For GET /customers: can you confirm -- How deletions become observable is known?  
  *Why:* 'deletion_detection' cannot be planned safely without it (confidence low < required high (strongest support is customer_provided (authority 2 for deletion.observability)))  
  *How to answer:* No read-only experiment can prove that deletions are observable, because absence of a tombstone is indistinguishable from absence of a deletion. Requires provider documentation or customer confirmation.

A further 1 question(s) are answerable by experiment:

- **IN-6** (experiment) — Check the field's presence and nullity across all observed records.

## 9. What remains unknown?

- `ratelimit.signal` — no claim from any source

## 10. Resolved knowledge

### Collection `GET /customers`

| Subject | Predicate | Value | Confidence | Status | Sources |
|---|---|---|---|---|---|
| `GET /customers` | `collection.max_page_size` | `50` | very_high | accepted | customer_provided, experimental, specified |
| `GET /customers` | `collection.pagination_style` | `cursor` | very_high | accepted | customer_provided, documented, observed |
| `GET /customers` | `collection.pagination_termination` | `next pointer absent/null at meta.next_cursor (null: end of collection); empty page observed at position 4` | very_high | accepted | experimental |
| `GET /customers` | `deletion.observability` | `soft_delete_flag` | low | supported | customer_provided |
| `GET /customers` | `error.taxonomy` | `[{'status': 400, 'structured': True, 'keys': ['error'], 'retry_after_present': False}]` | high | accepted | observed |
| `GET /customers` | `operation.exists` | `True` | high | accepted | specified |
| `GET /customers` | `operation.reachable` | `True` | very_high | accepted | observed |
| `GET /customers` | `ordering.guaranteed` | `True` | very_high | accepted | experimental |

**Fields (13)**

| Subject | Predicate | Value | Confidence | Status | Sources |
|---|---|---|---|---|---|
| `$.data` | `field.exists` | `True` | very_high | accepted | observed, specified |
| `$.data` | `field.type` | `array` | very_high | accepted | observed, specified |
| `$.data[]` | `field.exists` | `True` | very_high | accepted | observed, specified |
| `$.data[]` | `field.nullable` | `False` | high | accepted | observed |
| `$.data[]` | `field.type` | `object` | very_high | accepted | observed, specified |
| `$.data[].archived` | `field.exists` | `True` | very_high | accepted | observed, specified |
| `$.data[].archived` | `field.nullable` | `False` | high | accepted | observed |
| `$.data[].archived` | `field.semantic_role` | `soft_delete_flag` | high | accepted | customer_provided, documented, inferred |
| `$.data[].archived` | `field.type` | `boolean` | very_high | accepted | observed, specified |
| `$.data[].created_at` | `field.exists` | `True` | very_high | accepted | observed, specified |
| `$.data[].created_at` | `field.nullable` | `False` | high | accepted | observed |
| `$.data[].created_at` | `field.semantic_role` | `creation_time` | very_low | supported | inferred |
| `$.data[].created_at` | `field.type` | `timestamp` | very_high | accepted | observed, specified |
| `$.data[].email` | `field.exists` | `True` | very_high | accepted | observed, specified |
| `$.data[].email` | `field.nullable` | `False` | high | accepted | observed |
| `$.data[].email` | `field.type` | `string` | very_high | accepted | observed, specified |
| `$.data[].id` | `field.exists` | `True` | very_high | accepted | observed, specified |
| `$.data[].id` | `field.nullable` | `False` | high | accepted | observed |
| `$.data[].id` | `field.semantic_role` | `identifier` | high | accepted | derived, documented, inferred |
| `$.data[].id` | `field.type` | `string` | very_high | accepted | observed, specified |
| `$.data[].name` | `field.exists` | `True` | very_high | accepted | observed, specified |
| `$.data[].name` | `field.nullable` | `False` | high | accepted | observed |
| `$.data[].name` | `field.type` | `string` | very_high | accepted | observed, specified |
| `$.data[].revision` | `field.exists` | `True` | very_high | accepted | observed |
| `$.data[].revision` | `field.nullable` | `False` | high | accepted | observed |
| `$.data[].revision` | `field.type` | `integer` | high | accepted | observed |
| `$.data[].updated_at` | `field.exists` | `True` | very_high | accepted | observed, specified |
| `$.data[].updated_at` | `field.nullable` | `True` | medium | supported | observed, specified |
| `$.data[].updated_at` | `field.semantic_role` | `modification_time` | very_high | accepted | documented, experimental, inferred |
| `$.data[].updated_at` | `field.type` | `timestamp` | very_high | accepted | observed, specified |
| `$.data[].updated_at` | `filter.boundary_inclusive` | `False` | very_high | accepted | experimental |
| `$.data[].updated_at` | `filter.supported` | `True` | very_high | accepted | experimental |
| `$.meta` | `field.exists` | `True` | very_high | accepted | observed, specified |
| `$.meta` | `field.type` | `object` | very_high | accepted | observed, specified |
| `$.meta.has_more` | `field.exists` | `True` | very_high | accepted | observed |
| `$.meta.has_more` | `field.type` | `boolean` | high | accepted | observed |
| `$.meta.next_cursor` | `field.exists` | `True` | very_high | accepted | observed |
| `$.meta.next_cursor` | `field.nullable` | `True` | high | accepted | observed |
| `$.meta.next_cursor` | `field.semantic_role` | `cursor` | very_low | supported | inferred |
| `$.meta.next_cursor` | `field.type` | `string` | high | accepted | observed |
| `$.meta.total` | `field.exists` | `True` | very_high | accepted | observed, specified |
| `$.meta.total` | `field.type` | `integer` | very_high | accepted | observed, specified |

---

*Derived from 108 immutable claim(s) and 90 evidence record(s). Nothing in this report is stored: re-running `lab report` recomputes every conclusion from the claim set, so a change to a parser or a resolution rule is visible as a change here.*
