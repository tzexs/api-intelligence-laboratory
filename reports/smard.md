# API Intelligence Report — SMARD Strommarktdaten

**Generated:** 2026-08-12T01:32:48+00:00  
**Provider:** Bundesnetzagentur (SMARD)  
**API version:** not declared  
**Environment:** `production`  
**Corpus tier / role:** A / development  
**Base URL:** `https://www.smard.de/app`  
**Documentation:** https://smard.api.bund.dev/  

> **Summary.** 54 claim(s) resolved into 50 conclusion(s). Capabilities ready: none. Blocked: deletion_detection, full_load, incremental_sync. 2 question(s) require human confirmation.

## 1. What sources do we have?

| Kind | Source | Declared version | Bytes | sha256 | Acquired |
|---|---|---|---|---|---|
| `openapi` | https://raw.githubusercontent.com/bundesAPI/smard-api/main/openapi.yaml | 0.0.1 | 9,586 | `f052476c2b6e…` | 2026-08-12 |

**Evidence by kind:** `experimental` × 2, `inferred` × 2, `observed` × 7, `specified` × 43

## 2. What did the machine-readable specification tell us?

43 claim(s) were extracted deterministically from specifications.

`field.exists` × 20, `field.type` × 20, `operation.exists` × 3

## 3. What did documentation, the provider and the customer tell us?

No documentation or human statements have been transcribed for this API.

## 4. What did runtime experiments reveal?

### X-01 — index_hour (completed)

**Hypothesis.** Paging until the termination signal yields a complete, duplicate-free result set, and the mechanism is determinable from runtime behaviour alone.

**Expected.** A next-page pointer is discoverable; following it terminates; no record appears on two pages; an oversized page size is either clamped or rejected.

**Actual.** style=unknown; pages walked=1; distinct records=607; duplicates=0; termination=next pointer absent/null at no next-page pointer found

**Observations.**

- page 1: 607 record(s) at $.timestamps[]; next via no next-page pointer found -> absent
- walk terminated at page 1: no next-page pointer found
- no next-page pointer; 607 record(s), but no page-size parameter was sent, so the server was never given the chance to paginate -> unknown
- no duplicates across 1 page(s) / 607 distinct record(s)
- identical request repeated: id sequence matched
- page-size probe skipped: no page size parameter is configured

**Interpretation.** Runtime behaviour indicates unknown pagination. No duplicates were observed across the pages walked. Termination: next pointer absent/null at no next-page pointer found.

*Reproducibility: 2 request(s), 9 claim(s); evidence strength: multi-request walk (up to 2 pages) plus a repeat-request ordering check and one oversized-page-size probe.*

### X-02 — index_hour (completed)

**Hypothesis.** 'Field X is a safe incremental watermark' decomposes into seven independently falsifiable sub-claims, and most APIs fail at least one.

**Expected.** Either a candidate field satisfies all seven sub-claims, or the experiment identifies precisely which one it fails.

**Actual.** no candidate modification-time field found

**Observations.**

- records located at $.timestamps[]; 607 sampled
- 607 record(s) inspected; no field is both named like a modification time and parseable as one
- other timestamp-like fields present: none

**Interpretation.** This collection exposes no candidate modification timestamp. That is a positive finding: incremental synchronisation by timestamp is not available here, and any plan claiming otherwise would be unsound. Alternative strategies (monotonic id, change feed) would have to be established separately.

*Reproducibility: 1 request(s), 0 claim(s); evidence strength: differential probes; sub-claim 3 requires a mutation and is only attempted where writes are permitted.*

### X-03 — index_hour (completed)

**Hypothesis.** The claim/evidence model can represent agreement, silence and contradiction across sources without losing meaning.

**Expected.** Every resolution lands in exactly one classification; no claim is overwritten; the resolved view is reproducible from the claim set alone.

**Actual.** 50 resolution(s); 0 contradiction(s); reproducible=True; nothing overwritten=True

**Observations.**

- resolution is reproducible from the claim set alone: True
- 54 claim(s) -> 50 resolution(s); classifications: {'runtime_only': 5, 'agreement': 4, 'static_only': 39, 'computed_only': 2}
- resolutions landing in exactly one classification: 50/50
- all contradicted values still present in the store: True

**Interpretation.** The model represented every resolution in exactly one classification without overwriting any claim. 4 fact(s) were corroborated across source families, 39 rest on the specification alone, and 5 were discoverable only by calling the API. The runtime-only group is the direct measure of what no amount of specification reading would have told us.

*Reproducibility: 0 request(s), 0 claim(s); evidence strength: structural check over the stored claim set; no requests issued.*

## 5. What contradicted the documentation?

No contradictions were found. Note what this does and does not mean: sources can only contradict each other where two sources spoke about the same thing. The single-source facts in section 6 are unchallenged, not corroborated.

## 6. What could only be learned by calling the API?

| Classification | Count | Meaning |
|---|---|---|
| `agreement` | 4 | corroborated across source families |
| `computed_only` | 2 | derived or inferred; not directly evidenced |
| `runtime_only` | 5 | **discoverable only by calling the API** |
| `static_only` | 39 | asserted by spec or docs, never verified at runtime |

Facts no amount of specification reading would have produced:

- `collection.pagination_style` on `GET /chart_data/{filter}/{region}/index_{resolution}.json` = `unknown`
- `collection.pagination_termination` on `GET /chart_data/{filter}/{region}/index_{resolution}.json` = `next pointer absent/null at no next-page pointer found`
- `field.nullable` on `GET /chart_data/{filter}/{region}/index_{resolution}.json::$.timestamps[]` = `False`
- `operation.reachable` on `GET /chart_data/{filter}/{region}/index_{resolution}.json` = `True`
- `ordering.guaranteed` on `GET /chart_data/{filter}/{region}/index_{resolution}.json` = `True`

## 7. What can we safely do? (capability gates)

### `full_load` on `GET /chart_data/{filter}/{region}/index_{resolution}.json` — **BLOCKED**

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

### `incremental_sync` on `GET /chart_data/{filter}/{region}/index_{resolution}.json` — **BLOCKED**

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

### `deletion_detection` on `GET /chart_data/{filter}/{region}/index_{resolution}.json` — **BLOCKED**

Learn that a record was deleted, rather than inferring it from absence. Requirements satisfied: 0/1.

Also blocked by unmet prerequisite gate(s): full_load.

| Requirement | Why it is unsatisfied | Who can settle it |
|---|---|---|
| **DL-1** How deletions become observable is known | no_claim: nothing is claimed about deletion.observability for GET /chart_data/{filter}/{region}/index_{resolution}.json | `human` |

## 8. What requires a human?

2 question(s) cannot be answered by any experiment we are permitted to run against this API:

- **IN-3** — For GET /chart_data/{filter}/{region}/index_{resolution}.json: no candidate found. The field DEMONSTRABLY advances when a record is modified -- not merely described as doing so?  
  *Why:* 'incremental_sync' cannot be planned safely without it (no subject matched a field with candidate role 'modification_time')  
  *How to answer:* Mutate a record in a sandbox and observe the field advance. Against a read-only production API this is unprovable and must be confirmed by the provider or the customer.
- **DL-1** — For GET /chart_data/{filter}/{region}/index_{resolution}.json: nothing is known. How deletions become observable is known?  
  *Why:* 'deletion_detection' cannot be planned safely without it (nothing is claimed about deletion.observability for GET /chart_data/{filter}/{region}/index_{resolution}.json)  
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
- `filter.supported` — no claim from any source
- `filter.boundary_inclusive` — no claim from any source
- `collection.max_page_size` — no claim from any source
- `ratelimit.signal` — no claim from any source
- `error.taxonomy` — no claim from any source
- `deletion.observability` — no claim from any source

## 10. Resolved knowledge

### Collection `GET /chart_data/{filter}/{region}/index_{resolution}.json`

| Subject | Predicate | Value | Confidence | Status | Sources |
|---|---|---|---|---|---|
| `GET /chart_data/{filter}/{region}/index_{resolution}.json` | `collection.pagination_style` | `unknown` | very_high | accepted | observed |
| `GET /chart_data/{filter}/{region}/index_{resolution}.json` | `collection.pagination_termination` | `next pointer absent/null at no next-page pointer found` | very_high | accepted | experimental |
| `GET /chart_data/{filter}/{region}/index_{resolution}.json` | `operation.exists` | `True` | high | accepted | specified |
| `GET /chart_data/{filter}/{region}/index_{resolution}.json` | `operation.reachable` | `True` | very_high | accepted | observed |
| `GET /chart_data/{filter}/{region}/index_{resolution}.json` | `ordering.guaranteed` | `True` | very_high | accepted | experimental |

**Fields (2)**

| Subject | Predicate | Value | Confidence | Status | Sources |
|---|---|---|---|---|---|
| `$.timestamps` | `field.exists` | `True` | very_high | accepted | observed, specified |
| `$.timestamps` | `field.type` | `array` | very_high | accepted | observed, specified |
| `$.timestamps[]` | `field.exists` | `True` | very_high | accepted | observed, specified |
| `$.timestamps[]` | `field.nullable` | `False` | high | accepted | observed |
| `$.timestamps[]` | `field.type` | `integer` | very_high | accepted | observed, specified |

---

*Derived from 54 immutable claim(s) and 54 evidence record(s). Nothing in this report is stored: re-running `lab report` recomputes every conclusion from the claim set, so a change to a parser or a resolution rule is visible as a change here.*
