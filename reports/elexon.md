# API Intelligence Report — Elexon Insights API

**Generated:** 2026-08-12T01:32:55+00:00  
**Provider:** Elexon (BSC / Kinnect)  
**API version:** not declared  
**Environment:** `production`  
**Corpus tier / role:** A / development  
**Base URL:** `https://data.elexon.co.uk`  
**Documentation:** https://developer.data.elexon.co.uk/  

> **Summary.** 10121 claim(s) resolved into 10104 conclusion(s). Capabilities ready: none. Blocked: deletion_detection, full_load, incremental_sync. 2 question(s) require human confirmation.

## 1. What sources do we have?

| Kind | Source | Declared version | Bytes | sha256 | Acquired |
|---|---|---|---|---|---|
| `openapi` | https://data.elexon.co.uk/swagger/v1/swagger.json | 1.0 | 1,450,500 | `31ef7c1d212e…` | 2026-08-12 |

**Evidence by kind:** `experimental` × 2, `inferred` × 15, `observed` × 11, `specified` × 10079

## 2. What did the machine-readable specification tell us?

10079 claim(s) were extracted deterministically from specifications.

`field.exists` × 3520, `field.nullable` × 1637, `field.type` × 3520, `filter.supported` × 1084, `operation.exists` × 318

## 3. What did documentation, the provider and the customer tell us?

No documentation or human statements have been transcribed for this API.

## 4. What did runtime experiments reveal?

### X-01 — nonbm (completed)

**Hypothesis.** Paging until the termination signal yields a complete, duplicate-free result set, and the mechanism is determinable from runtime behaviour alone.

**Expected.** A next-page pointer is discoverable; following it terminates; no record appears on two pages; an oversized page size is either clamped or rejected.

**Actual.** style=unknown; pages walked=1; distinct records=48; duplicates=0; termination=next pointer absent/null at no next-page pointer found

**Observations.**

- page 1: 48 record(s) at $.data[]; next via no next-page pointer found -> absent
- walk terminated at page 1: no next-page pointer found
- no next-page pointer; 48 record(s), but no page-size parameter was sent, so the server was never given the chance to paginate -> unknown
- no duplicates across 1 page(s) / 48 distinct record(s)
- identical request repeated: id sequence matched
- page-size probe skipped: no page size parameter is configured

**Interpretation.** Runtime behaviour indicates unknown pagination. No duplicates were observed across the pages walked. Termination: next pointer absent/null at no next-page pointer found.

*Reproducibility: 2 request(s), 27 claim(s); evidence strength: multi-request walk (up to 2 pages) plus a repeat-request ordering check and one oversized-page-size probe.*

### X-02 — nonbm (completed)

**Hypothesis.** 'Field X is a safe incremental watermark' decomposes into seven independently falsifiable sub-claims, and most APIs fail at least one.

**Expected.** Either a candidate field satisfies all seven sub-claims, or the experiment identifies precisely which one it fails.

**Actual.** no candidate modification-time field found

**Observations.**

- records located at $.data[]; 48 sampled
- 48 record(s) inspected; no field is both named like a modification time and parseable as one
- other timestamp-like fields present: ['publishTime', 'settlementDate', 'startTime'] -- a creation timestamp is not a substitute: filtering on it misses every update to an existing record

**Interpretation.** This collection exposes no candidate modification timestamp. That is a positive finding: incremental synchronisation by timestamp is not available here, and any plan claiming otherwise would be unsound. Alternative strategies (monotonic id, change feed) would have to be established separately.

*Reproducibility: 1 request(s), 0 claim(s); evidence strength: differential probes; sub-claim 3 requires a mutation and is only attempted where writes are permitted.*

### X-03 — nonbm (completed)

**Hypothesis.** The claim/evidence model can represent agreement, silence and contradiction across sources without losing meaning.

**Expected.** Every resolution lands in exactly one classification; no claim is overwritten; the resolved view is reproducible from the claim set alone.

**Actual.** 10104 resolution(s); 1 contradiction(s); reproducible=True; nothing overwritten=True

**Observations.**

- resolution is reproducible from the claim set alone: True
- 10121 claim(s) -> 10104 resolution(s); classifications: {'computed_only': 15, 'runtime_only': 10, 'static_only': 10062, 'agreement': 16, 'contradiction': 1}
- resolutions landing in exactly one classification: 10104/10104
- CONTRADICTION field.nullable on GET /datasets/NONBM::$.data[].dataset: accepted False, retained [True] -- accepted False over [True]; strongest support is observed (authority 4 for field.nullable); capped at medium: credibly contradicted by specified
- all contradicted values still present in the store: True
- source-table score: static carried field.nullable 1637 time(s), contradicted 1 (0%)

**Interpretation.** The model represented every resolution in exactly one classification without overwriting any claim. 16 fact(s) were corroborated across source families, 10062 rest on the specification alone, and 10 were discoverable only by calling the API. The runtime-only group is the direct measure of what no amount of specification reading would have told us. 1 contradiction(s) were retained as explicit disagreement rather than silently resolved.

*Reproducibility: 0 request(s), 0 claim(s); evidence strength: structural check over the stored claim set; no requests issued.*

## 5. What contradicted the documentation?

### `field.nullable` on `GET /datasets/NONBM::$.data[].dataset`

```text
observed:
    False
specified:
    True

Evidence:
    `observed` from run `run-20260812T013250Z` interaction `int_64353c3ba49d16155267ae55b3098a56` — never null and never absent across 48 occurrence(s); this is a bounded observation, not a guarantee
    `specified` from https://data.elexon.co.uk/swagger/v1/swagger.json @ `#/paths/~1datasets~1NONBM/get/responses/200/content/application~1json/schema/properties/data/items/properties/dataset` — declared nullability

Potential ingestion impact:
    Records with a null watermark never appear in any incremental run.

Confidence:
    medium — strongest support is observed (authority 4 for field.nullable); capped at medium: credibly contradicted by specified
```

## 6. What could only be learned by calling the API?

| Classification | Count | Meaning |
|---|---|---|
| `agreement` | 16 | corroborated across source families |
| `computed_only` | 15 | derived or inferred; not directly evidenced |
| `contradiction` | 1 | sources disagree; all values retained |
| `runtime_only` | 10 | **discoverable only by calling the API** |
| `static_only` | 10062 | asserted by spec or docs, never verified at runtime |

Facts no amount of specification reading would have produced:

- `collection.pagination_style` on `GET /datasets/NONBM` = `unknown`
- `collection.pagination_termination` on `GET /datasets/NONBM` = `next pointer absent/null at no next-page pointer found`
- `field.nullable` on `GET /datasets/NONBM::$.data[]` = `False`
- `field.nullable` on `GET /datasets/NONBM::$.data[].generation` = `False`
- `field.nullable` on `GET /datasets/NONBM::$.data[].publishTime` = `False`
- `field.nullable` on `GET /datasets/NONBM::$.data[].settlementDate` = `False`
- `field.nullable` on `GET /datasets/NONBM::$.data[].settlementPeriod` = `False`
- `field.nullable` on `GET /datasets/NONBM::$.data[].startTime` = `False`
- `operation.reachable` on `GET /datasets/NONBM` = `True`
- `ordering.guaranteed` on `GET /datasets/NONBM` = `True`

## 7. What can we safely do? (capability gates)

### `full_load` on `GET /datasets/NONBM` — **BLOCKED**

Read every record of a collection exactly once. Requirements satisfied: 3/5.

| Requirement | Why it is unsatisfied | Who can settle it |
|---|---|---|
| **FL-2** The pagination mechanism is known | value_mismatch: collection.pagination_style resolved to 'unknown', required not one of ['unknown'] | `experiment` |
| **FL-4** Records carry a stable identifier, so duplicates can be detected | no_subject: no subject matched a field with candidate role 'identifier' | `experiment` |

<details><summary>Satisfied requirements</summary>

- **FL-1** The collection endpoint actually responds successfully — True at very_high (strongest support is observed (authority 5 for operation.reachable))
- **FL-3** The termination condition is known, so extraction can stop correctly — 'next pointer absent/null at no next-page pointer found' at very_high (strongest support is experimental (authority 5 for collection.pagination_termination))
- **FL-5** Whether ordering is stable across pages is known -- unstable ordering silently duplicates and drops records at page boundaries — True at very_high (strongest support is experimental (authority 5 for ordering.guaranteed))

</details>

### `incremental_sync` on `GET /datasets/NONBM` — **BLOCKED**

Read only records changed since the last run, without loss. Requirements satisfied: 0/6.

Also blocked by unmet prerequisite gate(s): full_load.

| Requirement | Why it is unsatisfied | Who can settle it |
|---|---|---|
| **IN-1** A field is a candidate modification timestamp | no_subject: no subject matched a field with candidate role 'modification_time' | `static` |
| **IN-2** That field really parses as a timestamp in live responses | no_subject: no subject matched a field with candidate role 'modification_time' | `experiment` |
| **IN-3** The field DEMONSTRABLY advances when a record is modified -- not merely described as doing so | no_subject: no subject matched a field with candidate role 'modification_time' | `mutating_experiment` |
| **IN-4** A server-side filter on that field exists and actually filters | no_subject: no subject matched a field with candidate role 'modification_time' | `experiment` |
| **IN-5** The filter boundary is known to be inclusive or exclusive -- guessing either re-reads or silently skips records at the watermark | no_subject: no subject matched a field with candidate role 'modification_time' | `experiment` |
| **IN-6** The watermark field is never null -- a nullable watermark drops records from every incremental run without error | no_subject: no subject matched a field with candidate role 'modification_time' | `experiment` |

### `deletion_detection` on `GET /datasets/NONBM` — **BLOCKED**

Learn that a record was deleted, rather than inferring it from absence. Requirements satisfied: 0/1.

Also blocked by unmet prerequisite gate(s): full_load.

| Requirement | Why it is unsatisfied | Who can settle it |
|---|---|---|
| **DL-1** How deletions become observable is known | no_claim: nothing is claimed about deletion.observability for GET /datasets/NONBM | `human` |

## 8. What requires a human?

2 question(s) cannot be answered by any experiment we are permitted to run against this API:

- **IN-3** — For GET /datasets/NONBM: no candidate found. The field DEMONSTRABLY advances when a record is modified -- not merely described as doing so?  
  *Why:* 'incremental_sync' cannot be planned safely without it (no subject matched a field with candidate role 'modification_time')  
  *How to answer:* Mutate a record in a sandbox and observe the field advance. Against a read-only production API this is unprovable and must be confirmed by the provider or the customer.
- **DL-1** — For GET /datasets/NONBM: nothing is known. How deletions become observable is known?  
  *Why:* 'deletion_detection' cannot be planned safely without it (nothing is claimed about deletion.observability for GET /datasets/NONBM)  
  *How to answer:* No read-only experiment can prove that deletions are observable, because absence of a tombstone is indistinguishable from absence of a deletion. Requires provider documentation or customer confirmation.

A further 7 question(s) are answerable by experiment:

- **FL-2** (experiment) — Page the collection and observe how the next page is addressed.
- **FL-4** (experiment) — Check candidate id fields for uniqueness across all observed pages.
- **IN-1** (static) — Look for a date-time field described as a last-modified time.
- **IN-2** (experiment) — Parse the field across observed records; record precision and timezone.
- **IN-4** (experiment) — Compare filtered and unfiltered result sets for a known boundary value.
- **IN-5** (experiment) — Query at exactly an observed timestamp and one unit below it; compare membership.
- **IN-6** (experiment) — Check the field's presence and nullity across all observed records.

## 9. What remains unknown?

- `auth.scheme_required` — no claim from any source
- `auth.credential_location` — no claim from any source
- `filter.boundary_inclusive` — no claim from any source
- `collection.max_page_size` — no claim from any source
- `ratelimit.signal` — no claim from any source
- `error.taxonomy` — no claim from any source
- `deletion.observability` — no claim from any source

## 10. Resolved knowledge

### Collection `GET /datasets/NONBM`

| Subject | Predicate | Value | Confidence | Status | Sources |
|---|---|---|---|---|---|
| `GET /datasets/NONBM` | `collection.pagination_style` | `unknown` | very_high | accepted | observed |
| `GET /datasets/NONBM` | `collection.pagination_termination` | `next pointer absent/null at no next-page pointer found` | very_high | accepted | experimental |
| `GET /datasets/NONBM` | `operation.exists` | `True` | high | accepted | specified |
| `GET /datasets/NONBM` | `operation.reachable` | `True` | very_high | accepted | observed |
| `GET /datasets/NONBM` | `ordering.guaranteed` | `True` | very_high | accepted | experimental |

**Fields (8)**

| Subject | Predicate | Value | Confidence | Status | Sources |
|---|---|---|---|---|---|
| `$.data` | `field.exists` | `True` | very_high | accepted | observed, specified |
| `$.data` | `field.nullable` | `True` | medium | supported | specified |
| `$.data` | `field.type` | `array` | very_high | accepted | observed, specified |
| `$.data[]` | `field.exists` | `True` | very_high | accepted | observed, specified |
| `$.data[]` | `field.nullable` | `False` | high | accepted | observed |
| `$.data[]` | `field.type` | `object` | very_high | accepted | observed, specified |
| `$.data[].dataset` | `field.exists` | `True` | very_high | accepted | observed, specified |
| `$.data[].dataset` | `field.nullable` | `False` | medium | supported | observed, specified |
| `$.data[].dataset` | `field.type` | `string` | very_high | accepted | observed, specified |
| `$.data[].generation` | `field.exists` | `True` | very_high | accepted | observed, specified |
| `$.data[].generation` | `field.nullable` | `False` | high | accepted | observed |
| `$.data[].generation` | `field.type` | `integer` | very_high | accepted | observed, specified |
| `$.data[].publishTime` | `field.exists` | `True` | very_high | accepted | observed, specified |
| `$.data[].publishTime` | `field.nullable` | `False` | high | accepted | observed |
| `$.data[].publishTime` | `field.type` | `timestamp` | very_high | accepted | observed, specified |
| `$.data[].settlementDate` | `field.exists` | `True` | very_high | accepted | observed, specified |
| `$.data[].settlementDate` | `field.nullable` | `False` | high | accepted | observed |
| `$.data[].settlementDate` | `field.type` | `timestamp` | very_high | accepted | observed, specified |
| `$.data[].settlementPeriod` | `field.exists` | `True` | very_high | accepted | observed, specified |
| `$.data[].settlementPeriod` | `field.nullable` | `False` | high | accepted | observed |
| `$.data[].settlementPeriod` | `field.type` | `integer` | very_high | accepted | observed, specified |
| `$.data[].startTime` | `field.exists` | `True` | very_high | accepted | observed, specified |
| `$.data[].startTime` | `field.nullable` | `False` | high | accepted | observed |
| `$.data[].startTime` | `field.type` | `timestamp` | very_high | accepted | observed, specified |

---

*Derived from 10121 immutable claim(s) and 10107 evidence record(s). Nothing in this report is stored: re-running `lab report` recomputes every conclusion from the claim set, so a change to a parser or a resolution rule is visible as a change here.*
