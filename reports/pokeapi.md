# API Intelligence Report — PokeAPI v2

**Generated:** 2026-08-11T17:35:39+00:00  
**Provider:** PokeAPI  
**API version:** 2  
**Environment:** `production`  
**Corpus tier / role:** A / development  
**Base URL:** `https://pokeapi.co/api/v2`  
**Documentation:** https://pokeapi.co/docs/v2  

> **Summary.** 26 claim(s) resolved into 25 conclusion(s). Capabilities ready: none. Blocked: deletion_detection, full_load, incremental_sync. 2 question(s) require human confirmation.

## 1. What sources do we have?

| Kind | Source | Declared version | Bytes | sha256 | Acquired |
|---|---|---|---|---|---|
| `documentation` | statements.yaml | — | 1,357 | `cd3636ee51bf…` | 2026-08-11 |

**Evidence by kind:** `documented` × 3, `experimental` × 2, `inferred` × 1, `observed` × 12

## 2. What did the machine-readable specification tell us?

**Nothing.** No machine-readable specification is published for this API, so every structural fact below had to be established another way. The size of this gap, compared with an API that publishes OpenAPI, is a direct measure of what a specification is worth.

## 3. What did documentation, the provider and the customer tell us?

- **`collection.pagination_style`** on `GET /pokemon` = `next_url`  
  `documented` from statements.yaml @ `#/statements/0` — https://pokeapi.co/docs/v2#resource-listspagination-section -- "Calls to resource lists return paginated responses; use the next and previous URLs to move between pages."
- **`filter.supported`** on `GET /pokemon::?limit` = `True`  
  `documented` from statements.yaml @ `#/statements/1` — https://pokeapi.co/docs/v2#resource-listspagination-section -- "You can use the limit and offset query parameters to control the size and position of the page returned."
- **`auth.scheme_required`** on `pokeapi` = `none`  
  `documented` from statements.yaml @ `#/statements/2` — https://pokeapi.co/docs/v2 -- "This is a consumption-only API - only the HTTP GET method is available on resources. No authentication is required."

## 4. What did runtime experiments reveal?

### X-01 — pokemon (completed)

**Hypothesis.** Paging until the termination signal yields a complete, duplicate-free result set, and the mechanism is determinable from runtime behaviour alone.

**Expected.** A next-page pointer is discoverable; following it terminates; no record appears on two pages; an oversized page size is either clamped or rejected.

**Actual.** style=next_url; pages walked=3; distinct records=15; duplicates=0; termination=not observed: stopped at the 3-page cap

**Observations.**

- page 1: 5 record(s) at $.results[]; next via next -> present; total=1351
- page 2: 5 record(s) at $.results[]; next via next -> present; total=1351
- page 3: 5 record(s) at $.results[]; next via next -> present; total=1351
- no duplicates across 3 page(s) / 15 distinct record(s)
- identical request repeated: id sequence matched
- page size 5000 requested, 1351 returned: silently clamped. An extractor sizing its own batches from the documented maximum would under-read without any error.
- no termination claim emitted: the walk hit the 3-page cap before the collection ended, so the termination signal was never seen

**Interpretation.** Runtime behaviour indicates next_url pagination. No duplicates were observed across the pages walked. An oversized page request returned 1351 records. Termination: not observed: stopped at the 3-page cap.

*Reproducibility: 5 request(s), 23 claim(s); evidence strength: multi-request walk (up to 3 pages) plus a repeat-request ordering check and one oversized-page-size probe.*

### X-02 — pokemon (completed)

**Hypothesis.** 'Field X is a safe incremental watermark' decomposes into seven independently falsifiable sub-claims, and most APIs fail at least one.

**Expected.** Either a candidate field satisfies all seven sub-claims, or the experiment identifies precisely which one it fails.

**Actual.** no candidate modification-time field found

**Observations.**

- records located at $.results[]; 25 sampled
- 25 record(s) inspected; no field is both named like a modification time and parseable as one
- other timestamp-like fields present: none

**Interpretation.** This collection exposes no candidate modification timestamp. That is a positive finding: incremental synchronisation by timestamp is not available here, and any plan claiming otherwise would be unsound. Alternative strategies (monotonic id, change feed) would have to be established separately.

*Reproducibility: 1 request(s), 0 claim(s); evidence strength: differential probes; sub-claim 3 requires a mutation and is only attempted where writes are permitted.*

### X-03 — pokemon (completed)

**Hypothesis.** The claim/evidence model can represent agreement, silence and contradiction across sources without losing meaning.

**Expected.** Every resolution lands in exactly one classification; no claim is overwritten; the resolved view is reproducible from the claim set alone.

**Actual.** 25 resolution(s); 0 contradiction(s); reproducible=True; nothing overwritten=True

**Observations.**

- resolution is reproducible from the claim set alone: True
- 26 claim(s) -> 25 resolution(s); classifications: {'static_only': 2, 'runtime_only': 21, 'agreement': 1, 'computed_only': 1}
- resolutions landing in exactly one classification: 25/25
- all contradicted values still present in the store: True

**Interpretation.** The model represented every resolution in exactly one classification without overwriting any claim. 1 fact(s) were corroborated across source families, 2 rest on the specification alone, and 21 were discoverable only by calling the API. The runtime-only group is the direct measure of what no amount of specification reading would have told us.

*Reproducibility: 0 request(s), 0 claim(s); evidence strength: structural check over the stored claim set; no requests issued.*

## 5. What contradicted the documentation?

No contradictions were found. Note what this does and does not mean: sources can only contradict each other where two sources spoke about the same thing. The single-source facts in section 6 are unchallenged, not corroborated.

## 6. What could only be learned by calling the API?

| Classification | Count | Meaning |
|---|---|---|
| `agreement` | 1 | corroborated across source families |
| `computed_only` | 1 | derived or inferred; not directly evidenced |
| `runtime_only` | 21 | **discoverable only by calling the API** |
| `static_only` | 2 | asserted by spec or docs, never verified at runtime |

Facts no amount of specification reading would have produced:

- `collection.max_page_size` on `GET /pokemon` = `1351`
- `field.exists` on `GET /pokemon::$.count` = `True`
- `field.exists` on `GET /pokemon::$.next` = `True`
- `field.exists` on `GET /pokemon::$.previous` = `True`
- `field.exists` on `GET /pokemon::$.results` = `True`
- `field.exists` on `GET /pokemon::$.results[]` = `True`
- `field.exists` on `GET /pokemon::$.results[].name` = `True`
- `field.exists` on `GET /pokemon::$.results[].url` = `True`
- `field.nullable` on `GET /pokemon::$.previous` = `True`
- `field.nullable` on `GET /pokemon::$.results[]` = `False`
- `field.nullable` on `GET /pokemon::$.results[].name` = `False`
- `field.nullable` on `GET /pokemon::$.results[].url` = `False`
- `field.type` on `GET /pokemon::$.count` = `integer`
- `field.type` on `GET /pokemon::$.next` = `string`
- `field.type` on `GET /pokemon::$.previous` = `string`
- `field.type` on `GET /pokemon::$.results` = `array`
- `field.type` on `GET /pokemon::$.results[]` = `object`
- `field.type` on `GET /pokemon::$.results[].name` = `string`
- `field.type` on `GET /pokemon::$.results[].url` = `string`
- `operation.reachable` on `GET /pokemon` = `True`

## 7. What can we safely do? (capability gates)

### `full_load` on `GET /pokemon` — **BLOCKED**

Read every record of a collection exactly once. Requirements satisfied: 3/5.

| Requirement | Why it is unsatisfied | Who can settle it |
|---|---|---|
| **FL-3** The termination condition is known, so extraction can stop correctly | no_claim: nothing is claimed about collection.pagination_termination for GET /pokemon | `experiment` |
| **FL-4** Records carry a stable identifier, so duplicates can be detected | no_subject: no subject matched a field with candidate role 'identifier' | `experiment` |

<details><summary>Satisfied requirements</summary>

- **FL-1** The collection endpoint actually responds successfully — True at very_high (strongest support is observed (authority 5 for operation.reachable))
- **FL-2** The pagination mechanism is known — 'next_url' at very_high (strongest support is observed (authority 5 for collection.pagination_style); corroborated by 2 independent evidence kinds)
- **FL-5** Whether ordering is stable across pages is known -- unstable ordering silently duplicates and drops records at page boundaries — True at very_high (strongest support is experimental (authority 5 for ordering.guaranteed))

</details>

### `incremental_sync` on `GET /pokemon` — **BLOCKED**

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

### `deletion_detection` on `GET /pokemon` — **BLOCKED**

Learn that a record was deleted, rather than inferring it from absence. Requirements satisfied: 0/1.

Also blocked by unmet prerequisite gate(s): full_load.

| Requirement | Why it is unsatisfied | Who can settle it |
|---|---|---|
| **DL-1** How deletions become observable is known | no_claim: nothing is claimed about deletion.observability for GET /pokemon | `human` |

## 8. What requires a human?

2 question(s) cannot be answered by any experiment we are permitted to run against this API:

- **IN-3** — For GET /pokemon: no candidate found. The field DEMONSTRABLY advances when a record is modified -- not merely described as doing so?  
  *Why:* 'incremental_sync' cannot be planned safely without it (no subject matched a field with candidate role 'modification_time')  
  *How to answer:* Mutate a record in a sandbox and observe the field advance. Against a read-only production API this is unprovable and must be confirmed by the provider or the customer.
- **DL-1** — For GET /pokemon: nothing is known. How deletions become observable is known?  
  *Why:* 'deletion_detection' cannot be planned safely without it (nothing is claimed about deletion.observability for GET /pokemon)  
  *How to answer:* No read-only experiment can prove that deletions are observable, because absence of a tombstone is indistinguishable from absence of a deletion. Requires provider documentation or customer confirmation.

A further 7 question(s) are answerable by experiment:

- **FL-3** (experiment) — Page to the end of a bounded collection and record the final signal.
- **FL-4** (experiment) — Check candidate id fields for uniqueness across all observed pages.
- **IN-1** (static) — Look for a date-time field described as a last-modified time.
- **IN-2** (experiment) — Parse the field across observed records; record precision and timezone.
- **IN-4** (experiment) — Compare filtered and unfiltered result sets for a known boundary value.
- **IN-5** (experiment) — Query at exactly an observed timestamp and one unit below it; compare membership.
- **IN-6** (experiment) — Check the field's presence and nullity across all observed records.

## 9. What remains unknown?

- `operation.exists` — no claim from any source
- `auth.credential_location` — no claim from any source
- `filter.boundary_inclusive` — no claim from any source
- `collection.pagination_termination` — no claim from any source
- `ratelimit.signal` — no claim from any source
- `error.taxonomy` — no claim from any source
- `deletion.observability` — no claim from any source

## 10. Resolved knowledge

### Collection `GET /pokemon`

| Subject | Predicate | Value | Confidence | Status | Sources |
|---|---|---|---|---|---|
| `GET /pokemon` | `collection.max_page_size` | `1351` | very_high | accepted | experimental |
| `GET /pokemon` | `collection.pagination_style` | `next_url` | very_high | accepted | documented, observed |
| `GET /pokemon` | `operation.reachable` | `True` | very_high | accepted | observed |
| `GET /pokemon` | `ordering.guaranteed` | `True` | very_high | accepted | experimental |

**Fields (7)**

| Subject | Predicate | Value | Confidence | Status | Sources |
|---|---|---|---|---|---|
| `$.count` | `field.exists` | `True` | very_high | accepted | observed |
| `$.count` | `field.type` | `integer` | high | accepted | observed |
| `$.next` | `field.exists` | `True` | very_high | accepted | observed |
| `$.next` | `field.semantic_role` | `cursor` | very_low | supported | inferred |
| `$.next` | `field.type` | `string` | high | accepted | observed |
| `$.previous` | `field.exists` | `True` | very_high | accepted | observed |
| `$.previous` | `field.nullable` | `True` | high | accepted | observed |
| `$.previous` | `field.type` | `string` | high | accepted | observed |
| `$.results` | `field.exists` | `True` | very_high | accepted | observed |
| `$.results` | `field.type` | `array` | high | accepted | observed |
| `$.results[]` | `field.exists` | `True` | very_high | accepted | observed |
| `$.results[]` | `field.nullable` | `False` | high | accepted | observed |
| `$.results[]` | `field.type` | `object` | high | accepted | observed |
| `$.results[].name` | `field.exists` | `True` | very_high | accepted | observed |
| `$.results[].name` | `field.nullable` | `False` | high | accepted | observed |
| `$.results[].name` | `field.type` | `string` | high | accepted | observed |
| `$.results[].url` | `field.exists` | `True` | very_high | accepted | observed |
| `$.results[].url` | `field.nullable` | `False` | high | accepted | observed |
| `$.results[].url` | `field.type` | `string` | high | accepted | observed |

---

*Derived from 26 immutable claim(s) and 18 evidence record(s). Nothing in this report is stored: re-running `lab report` recomputes every conclusion from the claim set, so a change to a parser or a resolution rule is visible as a change here.*
