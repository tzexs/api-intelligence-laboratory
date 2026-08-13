# API Intelligence Report — Open Charge Map API v3

**Generated:** 2026-08-12T01:32:43+00:00  
**Provider:** Open Charge Map  
**API version:** 3.1  
**Environment:** `production`  
**Corpus tier / role:** B / development  
**Base URL:** `https://api.openchargemap.io/v3`  
**Documentation:** https://openchargemap.org/site/develop/api  

> **Summary.** 698 claim(s) resolved into 694 conclusion(s). Capabilities ready: none. Blocked: deletion_detection, full_load, incremental_sync. 2 question(s) require human confirmation.

## 1. What sources do we have?

| Kind | Source | Declared version | Bytes | sha256 | Acquired |
|---|---|---|---|---|---|
| `openapi` | https://raw.githubusercontent.com/openchargemap/ocm-docs/refs/heads/master/Model/schema/ocm-openapi-spec.yaml | 3.1 | 79,107 | `b8a18cb73e98…` | 2026-08-12 |

**Evidence by kind:** `documented` × 1, `inferred` × 37, `observed` × 2, `specified` × 658

## 2. What did the machine-readable specification tell us?

658 claim(s) were extracted deterministically from specifications.

`auth.credential_location` × 3, `auth.scheme_required` × 3, `field.exists` × 309, `field.type` × 309, `filter.supported` × 28, `operation.exists` × 6

## 3. What did documentation, the provider and the customer tell us?

- **`field.semantic_role`** on `GET /poi::$[].UUID` = `identifier`  
  `documented` from https://raw.githubusercontent.com/openchargemap/ocm-docs/refs/heads/master/Model/schema/ocm-openapi-spec.yaml @ `#/paths/~1poi/get/responses/200/content/application~1json/schema/items/properties/UUID` — description asserts role: A universally unique identifier used as surrogate key. ID and UUID must be preserved when submitting POI update information. 

## 4. What did runtime experiments reveal?

### X-01 — poi (inconclusive)

**Hypothesis.** Paging until the termination signal yields a complete, duplicate-free result set, and the mechanism is determinable from runtime behaviour alone.

**Expected.** A next-page pointer is discoverable; following it terminates; no record appears on two pages; an oversized page size is either clamped or rejected.

**Actual.** no page could be read

**Observations.**

- page 1: HTTP 403; walk stopped

**Interpretation.** The collection did not return a usable JSON page, so no pagination claim can be made. This is an absence of evidence, not evidence of absence.

*Reproducibility: 1 request(s), 2 claim(s); evidence strength: multi-request walk (up to 3 pages) plus a repeat-request ordering check and one oversized-page-size probe.*

### X-02 — poi (inconclusive)

**Hypothesis.** 'Field X is a safe incremental watermark' decomposes into seven independently falsifiable sub-claims, and most APIs fail at least one.

**Expected.** Either a candidate field satisfies all seven sub-claims, or the experiment identifies precisely which one it fails.

**Actual.** baseline page unreadable

**Interpretation.** No records could be read, so no sub-claim can be evaluated.

*Reproducibility: 1 request(s), 0 claim(s); evidence strength: differential probes; sub-claim 3 requires a mutation and is only attempted where writes are permitted.*

### X-03 — poi (completed)

**Hypothesis.** The claim/evidence model can represent agreement, silence and contradiction across sources without losing meaning.

**Expected.** Every resolution lands in exactly one classification; no claim is overwritten; the resolved view is reproducible from the claim set alone.

**Actual.** 694 resolution(s); 2 contradiction(s); reproducible=True; nothing overwritten=True

**Observations.**

- resolution is reproducible from the claim set alone: True
- 698 claim(s) -> 694 resolution(s); classifications: {'contradiction': 2, 'runtime_only': 2, 'static_only': 653, 'computed_only': 37}
- resolutions landing in exactly one classification: 694/694
- CONTRADICTION auth.credential_location on open_charge_map: accepted None, retained ['header:Authorization', 'query:key'] -- accepted None over ['header:Authorization', 'query:key']; strongest support is specified (authority 3 for auth.credential_location); capped at medium: credibly contradicted by specified
- CONTRADICTION auth.scheme_required on open_charge_map: accepted None, retained ['http/bearer'] -- accepted None over ['http/bearer']; strongest support is specified (authority 3 for auth.scheme_required); capped at medium: credibly contradicted by specified
- all contradicted values still present in the store: True
- source-table score: static carried auth.credential_location 3 time(s), contradicted 3 (100%)
- source-table score: static carried auth.scheme_required 2 time(s), contradicted 2 (100%)

**Interpretation.** The model represented every resolution in exactly one classification without overwriting any claim. 0 fact(s) were corroborated across source families, 653 rest on the specification alone, and 2 were discoverable only by calling the API. The runtime-only group is the direct measure of what no amount of specification reading would have told us. 2 contradiction(s) were retained as explicit disagreement rather than silently resolved.

*Reproducibility: 0 request(s), 0 claim(s); evidence strength: structural check over the stored claim set; no requests issued.*

## 5. What contradicted the documentation?

### `auth.credential_location` on `open_charge_map`

```text
specified:
    header:X-API-Key
specified:
    header:Authorization
specified:
    query:key

Evidence:
    `specified` from https://raw.githubusercontent.com/openchargemap/ocm-docs/refs/heads/master/Model/schema/ocm-openapi-spec.yaml @ `#/components/securitySchemes/APIKeyHeader` — credential carried in header
    `specified` from https://raw.githubusercontent.com/openchargemap/ocm-docs/refs/heads/master/Model/schema/ocm-openapi-spec.yaml @ `#/components/securitySchemes/UserAuthentication` — credential carried in header
    `specified` from https://raw.githubusercontent.com/openchargemap/ocm-docs/refs/heads/master/Model/schema/ocm-openapi-spec.yaml @ `#/components/securitySchemes/APIKeyQueryString` — credential carried in query

Potential ingestion impact:
    Downstream logic depending on this value would behave as though it were something other than None.

Confidence:
    low — strongest support is specified (authority 3 for auth.credential_location); capped at medium: credibly contradicted by specified
```

### `auth.scheme_required` on `open_charge_map`

```text
specified:
    apiKey
specified:
    http/bearer

Evidence:
    `specified` from https://raw.githubusercontent.com/openchargemap/ocm-docs/refs/heads/master/Model/schema/ocm-openapi-spec.yaml @ `#/components/securitySchemes/APIKeyHeader` — security scheme 'APIKeyHeader' declared as apiKey
    `specified` from https://raw.githubusercontent.com/openchargemap/ocm-docs/refs/heads/master/Model/schema/ocm-openapi-spec.yaml @ `#/components/securitySchemes/APIKeyQueryString` — security scheme 'APIKeyQueryString' declared as apiKey
    `specified` from https://raw.githubusercontent.com/openchargemap/ocm-docs/refs/heads/master/Model/schema/ocm-openapi-spec.yaml @ `#/components/securitySchemes/UserAuthentication` — security scheme 'UserAuthentication' declared as http

Potential ingestion impact:
    Downstream logic depending on this value would behave as though it were something other than None.

Confidence:
    low — strongest support is specified (authority 3 for auth.scheme_required); capped at medium: credibly contradicted by specified
```

## 6. What could only be learned by calling the API?

| Classification | Count | Meaning |
|---|---|---|
| `computed_only` | 37 | derived or inferred; not directly evidenced |
| `contradiction` | 2 | sources disagree; all values retained |
| `runtime_only` | 2 | **discoverable only by calling the API** |
| `static_only` | 653 | asserted by spec or docs, never verified at runtime |

Facts no amount of specification reading would have produced:

- `error.taxonomy` on `GET /poi` = `[{'status': 403, 'structured': False, 'keys': [], 'retry_after_present': False}]`
- `operation.reachable` on `GET /poi` = `False`

## 7. What can we safely do? (capability gates)

### `full_load` on `GET /poi` — **BLOCKED**

Read every record of a collection exactly once. Requirements satisfied: 0/5.

| Requirement | Why it is unsatisfied | Who can settle it |
|---|---|---|
| **FL-1** The collection endpoint actually responds successfully | value_mismatch: operation.reachable resolved to False, required = True | `experiment` |
| **FL-2** The pagination mechanism is known | no_claim: nothing is claimed about collection.pagination_style for GET /poi | `experiment` |
| **FL-3** The termination condition is known, so extraction can stop correctly | no_claim: nothing is claimed about collection.pagination_termination for GET /poi | `experiment` |
| **FL-4** Records carry a stable identifier, so duplicates can be detected | confidence_too_low: confidence low < required medium (strongest support is documented (authority 2 for field.semantic_role)) | `experiment` |
| **FL-5** Whether ordering is stable across pages is known -- unstable ordering silently duplicates and drops records at page boundaries | no_claim: nothing is claimed about ordering.guaranteed for GET /poi | `experiment` |

### `incremental_sync` on `GET /poi` — **BLOCKED**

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

### `deletion_detection` on `GET /poi` — **BLOCKED**

Learn that a record was deleted, rather than inferring it from absence. Requirements satisfied: 0/1.

Also blocked by unmet prerequisite gate(s): full_load.

| Requirement | Why it is unsatisfied | Who can settle it |
|---|---|---|
| **DL-1** How deletions become observable is known | no_claim: nothing is claimed about deletion.observability for GET /poi | `human` |

## 8. What requires a human?

2 question(s) cannot be answered by any experiment we are permitted to run against this API:

- **IN-3** — For GET /poi: no candidate found. The field DEMONSTRABLY advances when a record is modified -- not merely described as doing so?  
  *Why:* 'incremental_sync' cannot be planned safely without it (no subject matched a field with candidate role 'modification_time')  
  *How to answer:* Mutate a record in a sandbox and observe the field advance. Against a read-only production API this is unprovable and must be confirmed by the provider or the customer.
- **DL-1** — For GET /poi: nothing is known. How deletions become observable is known?  
  *Why:* 'deletion_detection' cannot be planned safely without it (nothing is claimed about deletion.observability for GET /poi)  
  *How to answer:* No read-only experiment can prove that deletions are observable, because absence of a tombstone is indistinguishable from absence of a deletion. Requires provider documentation or customer confirmation.

A further 10 question(s) are answerable by experiment:

- **FL-1** (experiment) — Call the endpoint once and record the status code.
- **FL-2** (experiment) — Page the collection and observe how the next page is addressed.
- **FL-3** (experiment) — Page to the end of a bounded collection and record the final signal.
- **FL-4** (experiment) — Check candidate id fields for uniqueness across all observed pages.
- **FL-5** (experiment) — Page the same collection twice and compare id sequences.
- **IN-1** (static) — Look for a date-time field described as a last-modified time.
- **IN-2** (experiment) — Parse the field across observed records; record precision and timezone.
- **IN-4** (experiment) — Compare filtered and unfiltered result sets for a known boundary value.
- **IN-5** (experiment) — Query at exactly an observed timestamp and one unit below it; compare membership.
- **IN-6** (experiment) — Check the field's presence and nullity across all observed records.

## 9. What remains unknown?

- `field.nullable` — no claim from any source
- `filter.boundary_inclusive` — no claim from any source
- `ordering.guaranteed` — no claim from any source
- `collection.pagination_style` — no claim from any source
- `collection.pagination_termination` — no claim from any source
- `collection.max_page_size` — no claim from any source
- `ratelimit.signal` — no claim from any source
- `deletion.observability` — no claim from any source
- `auth.credential_location` on `open_charge_map` — sources disagree with indistinguishable evidence strength; the tie is deliberately not broken
- `auth.scheme_required` on `open_charge_map` — sources disagree with indistinguishable evidence strength; the tie is deliberately not broken

## 10. Resolved knowledge

### Collection `GET /poi`

| Subject | Predicate | Value | Confidence | Status | Sources |
|---|---|---|---|---|---|
| `GET /poi` | `error.taxonomy` | `[{'status': 403, 'structured': False, 'keys': [], 'retry_after_present': False}]` | high | accepted | observed |
| `GET /poi` | `operation.exists` | `True` | high | accepted | specified |
| `GET /poi` | `operation.reachable` | `False` | very_high | accepted | observed |

**Fields (182)**

| Subject | Predicate | Value | Confidence | Status | Sources |
|---|---|---|---|---|---|
| `$[]` | `field.exists` | `True` | high | accepted | specified |
| `$[]` | `field.type` | `object` | medium | supported | specified |
| `$[].AddressInfo` | `field.exists` | `True` | high | accepted | specified |
| `$[].AddressInfo` | `field.type` | `object` | medium | supported | specified |
| `$[].AddressInfo.AccessComments` | `field.exists` | `True` | high | accepted | specified |
| `$[].AddressInfo.AccessComments` | `field.type` | `string` | medium | supported | specified |
| `$[].AddressInfo.AddressLine1` | `field.exists` | `True` | high | accepted | specified |
| `$[].AddressInfo.AddressLine1` | `field.type` | `string` | medium | supported | specified |
| `$[].AddressInfo.AddressLine2` | `field.exists` | `True` | high | accepted | specified |
| `$[].AddressInfo.AddressLine2` | `field.type` | `string` | medium | supported | specified |
| `$[].AddressInfo.ContactEmail` | `field.exists` | `True` | high | accepted | specified |
| `$[].AddressInfo.ContactEmail` | `field.type` | `string` | medium | supported | specified |
| `$[].AddressInfo.ContactTelephone1` | `field.exists` | `True` | high | accepted | specified |
| `$[].AddressInfo.ContactTelephone1` | `field.type` | `string` | medium | supported | specified |
| `$[].AddressInfo.ContactTelephone2` | `field.exists` | `True` | high | accepted | specified |
| `$[].AddressInfo.ContactTelephone2` | `field.type` | `string` | medium | supported | specified |
| `$[].AddressInfo.Country` | `field.exists` | `True` | high | accepted | specified |
| `$[].AddressInfo.Country` | `field.type` | `object` | medium | supported | specified |
| `$[].AddressInfo.Country.ContinentCode` | `field.exists` | `True` | high | accepted | specified |
| `$[].AddressInfo.Country.ContinentCode` | `field.type` | `string` | medium | supported | specified |
| `$[].AddressInfo.Country.ID` | `field.exists` | `True` | high | accepted | specified |
| `$[].AddressInfo.Country.ID` | `field.semantic_role` | `identifier` | very_low | supported | inferred |
| `$[].AddressInfo.Country.ID` | `field.type` | `integer` | medium | supported | specified |
| `$[].AddressInfo.Country.ISOCode` | `field.exists` | `True` | high | accepted | specified |
| `$[].AddressInfo.Country.ISOCode` | `field.type` | `string` | medium | supported | specified |
| `$[].AddressInfo.Country.Title` | `field.exists` | `True` | high | accepted | specified |
| `$[].AddressInfo.Country.Title` | `field.type` | `string` | medium | supported | specified |
| `$[].AddressInfo.CountryID` | `field.exists` | `True` | high | accepted | specified |
| `$[].AddressInfo.CountryID` | `field.type` | `integer` | medium | supported | specified |
| `$[].AddressInfo.Distance` | `field.exists` | `True` | high | accepted | specified |
| `$[].AddressInfo.Distance` | `field.type` | `number` | medium | supported | specified |
| `$[].AddressInfo.DistanceUnit` | `field.exists` | `True` | high | accepted | specified |
| `$[].AddressInfo.DistanceUnit` | `field.type` | `integer` | medium | supported | specified |
| `$[].AddressInfo.ID` | `field.exists` | `True` | high | accepted | specified |
| `$[].AddressInfo.ID` | `field.semantic_role` | `identifier` | very_low | supported | inferred |
| `$[].AddressInfo.ID` | `field.type` | `integer` | medium | supported | specified |
| `$[].AddressInfo.Latitude` | `field.exists` | `True` | high | accepted | specified |
| `$[].AddressInfo.Latitude` | `field.type` | `number` | medium | supported | specified |
| `$[].AddressInfo.Longitude` | `field.exists` | `True` | high | accepted | specified |
| `$[].AddressInfo.Longitude` | `field.type` | `number` | medium | supported | specified |
| `$[].AddressInfo.Postcode` | `field.exists` | `True` | high | accepted | specified |
| `$[].AddressInfo.Postcode` | `field.type` | `string` | medium | supported | specified |
| `$[].AddressInfo.RelatedURL` | `field.exists` | `True` | high | accepted | specified |
| `$[].AddressInfo.RelatedURL` | `field.type` | `string` | medium | supported | specified |
| `$[].AddressInfo.StateOrProvince` | `field.exists` | `True` | high | accepted | specified |
| `$[].AddressInfo.StateOrProvince` | `field.type` | `string` | medium | supported | specified |
| `$[].AddressInfo.Title` | `field.exists` | `True` | high | accepted | specified |
| `$[].AddressInfo.Title` | `field.type` | `string` | medium | supported | specified |
| `$[].AddressInfo.Town` | `field.exists` | `True` | high | accepted | specified |
| `$[].AddressInfo.Town` | `field.type` | `string` | medium | supported | specified |
| `$[].Connections` | `field.exists` | `True` | high | accepted | specified |
| `$[].Connections` | `field.type` | `array` | medium | supported | specified |
| `$[].Connections[]` | `field.exists` | `True` | high | accepted | specified |
| `$[].Connections[]` | `field.type` | `object` | medium | supported | specified |
| `$[].Connections[].Amps` | `field.exists` | `True` | high | accepted | specified |
| `$[].Connections[].Amps` | `field.type` | `integer` | medium | supported | specified |
| `$[].Connections[].Comments` | `field.exists` | `True` | high | accepted | specified |
| `$[].Connections[].Comments` | `field.type` | `string` | medium | supported | specified |
| `$[].Connections[].ConnectionType` | `field.exists` | `True` | high | accepted | specified |
| `$[].Connections[].ConnectionType` | `field.type` | `object` | medium | supported | specified |
| `$[].Connections[].ConnectionType.FormalName` | `field.exists` | `True` | high | accepted | specified |
| `$[].Connections[].ConnectionType.FormalName` | `field.type` | `string` | medium | supported | specified |
| `$[].Connections[].ConnectionType.ID` | `field.exists` | `True` | high | accepted | specified |
| `$[].Connections[].ConnectionType.ID` | `field.semantic_role` | `identifier` | very_low | supported | inferred |
| `$[].Connections[].ConnectionType.ID` | `field.type` | `integer` | medium | supported | specified |
| `$[].Connections[].ConnectionType.IsDiscontinued` | `field.exists` | `True` | high | accepted | specified |
| `$[].Connections[].ConnectionType.IsDiscontinued` | `field.type` | `boolean` | medium | supported | specified |
| `$[].Connections[].ConnectionType.IsObsolete` | `field.exists` | `True` | high | accepted | specified |
| `$[].Connections[].ConnectionType.IsObsolete` | `field.type` | `boolean` | medium | supported | specified |
| `$[].Connections[].ConnectionType.Title` | `field.exists` | `True` | high | accepted | specified |
| `$[].Connections[].ConnectionType.Title` | `field.type` | `string` | medium | supported | specified |
| `$[].Connections[].ConnectionTypeID` | `field.exists` | `True` | high | accepted | specified |
| `$[].Connections[].ConnectionTypeID` | `field.type` | `integer` | medium | supported | specified |
| `$[].Connections[].CurrentType` | `field.exists` | `True` | high | accepted | specified |
| `$[].Connections[].CurrentType` | `field.type` | `object` | medium | supported | specified |
| `$[].Connections[].CurrentType.ID` | `field.exists` | `True` | high | accepted | specified |
| `$[].Connections[].CurrentType.ID` | `field.semantic_role` | `identifier` | very_low | supported | inferred |
| `$[].Connections[].CurrentType.ID` | `field.type` | `integer` | medium | supported | specified |
| `$[].Connections[].CurrentType.Title` | `field.exists` | `True` | high | accepted | specified |
| `$[].Connections[].CurrentType.Title` | `field.type` | `string` | medium | supported | specified |
| `$[].Connections[].CurrentTypeID` | `field.exists` | `True` | high | accepted | specified |
| `$[].Connections[].CurrentTypeID` | `field.type` | `integer` | medium | supported | specified |
| `$[].Connections[].ID` | `field.exists` | `True` | high | accepted | specified |
| `$[].Connections[].ID` | `field.semantic_role` | `identifier` | very_low | supported | inferred |
| `$[].Connections[].ID` | `field.type` | `integer` | medium | supported | specified |
| `$[].Connections[].Level` | `field.exists` | `True` | high | accepted | specified |
| `$[].Connections[].Level` | `field.type` | `object` | medium | supported | specified |
| `$[].Connections[].Level.Comments` | `field.exists` | `True` | high | accepted | specified |
| `$[].Connections[].Level.Comments` | `field.type` | `string` | medium | supported | specified |
| `$[].Connections[].Level.ID` | `field.exists` | `True` | high | accepted | specified |
| `$[].Connections[].Level.ID` | `field.semantic_role` | `identifier` | very_low | supported | inferred |
| `$[].Connections[].Level.ID` | `field.type` | `integer` | medium | supported | specified |
| `$[].Connections[].Level.IsFastChargeCapable` | `field.exists` | `True` | high | accepted | specified |
| `$[].Connections[].Level.IsFastChargeCapable` | `field.type` | `boolean` | medium | supported | specified |
| `$[].Connections[].Level.Title` | `field.exists` | `True` | high | accepted | specified |
| `$[].Connections[].Level.Title` | `field.type` | `string` | medium | supported | specified |
| `$[].Connections[].LevelID` | `field.exists` | `True` | high | accepted | specified |
| `$[].Connections[].LevelID` | `field.type` | `integer` | medium | supported | specified |
| `$[].Connections[].PowerKW` | `field.exists` | `True` | high | accepted | specified |
| `$[].Connections[].PowerKW` | `field.type` | `number` | medium | supported | specified |
| `$[].Connections[].Quantity` | `field.exists` | `True` | high | accepted | specified |
| `$[].Connections[].Quantity` | `field.type` | `integer` | medium | supported | specified |
| `$[].Connections[].Reference` | `field.exists` | `True` | high | accepted | specified |
| `$[].Connections[].Reference` | `field.type` | `string` | medium | supported | specified |
| `$[].Connections[].StatusType` | `field.exists` | `True` | high | accepted | specified |
| `$[].Connections[].StatusType` | `field.type` | `object` | medium | supported | specified |
| `$[].Connections[].StatusType.ID` | `field.exists` | `True` | high | accepted | specified |
| `$[].Connections[].StatusType.ID` | `field.semantic_role` | `identifier` | very_low | supported | inferred |
| `$[].Connections[].StatusType.ID` | `field.type` | `integer` | medium | supported | specified |
| `$[].Connections[].StatusType.IsOperational` | `field.exists` | `True` | high | accepted | specified |
| `$[].Connections[].StatusType.IsOperational` | `field.type` | `boolean` | medium | supported | specified |
| `$[].Connections[].StatusType.IsUserSelectable` | `field.exists` | `True` | high | accepted | specified |
| `$[].Connections[].StatusType.IsUserSelectable` | `field.type` | `boolean` | medium | supported | specified |
| `$[].Connections[].StatusType.Title` | `field.exists` | `True` | high | accepted | specified |
| `$[].Connections[].StatusType.Title` | `field.type` | `string` | medium | supported | specified |
| `$[].Connections[].StatusTypeID` | `field.exists` | `True` | high | accepted | specified |
| `$[].Connections[].StatusTypeID` | `field.type` | `integer` | medium | supported | specified |
| `$[].Connections[].Voltage` | `field.exists` | `True` | high | accepted | specified |
| `$[].Connections[].Voltage` | `field.type` | `number` | medium | supported | specified |
| `$[].DataProvider` | `field.exists` | `True` | high | accepted | specified |
| `$[].DataProvider` | `field.type` | `object` | medium | supported | specified |
| `$[].DataProvider.Comments` | `field.exists` | `True` | high | accepted | specified |
| `$[].DataProvider.Comments` | `field.type` | `string` | medium | supported | specified |
| `$[].DataProvider.DataProviderStatusType` | `field.exists` | `True` | high | accepted | specified |
| `$[].DataProvider.DataProviderStatusType` | `field.type` | `object` | medium | supported | specified |
| `$[].DataProvider.DataProviderStatusType.ID` | `field.exists` | `True` | high | accepted | specified |
| `$[].DataProvider.DataProviderStatusType.ID` | `field.semantic_role` | `identifier` | very_low | supported | inferred |
| `$[].DataProvider.DataProviderStatusType.ID` | `field.type` | `integer` | medium | supported | specified |
| `$[].DataProvider.DataProviderStatusType.IsProviderEnabled` | `field.exists` | `True` | high | accepted | specified |
| `$[].DataProvider.DataProviderStatusType.IsProviderEnabled` | `field.type` | `boolean` | medium | supported | specified |
| `$[].DataProvider.DataProviderStatusType.description` | `field.exists` | `True` | high | accepted | specified |
| `$[].DataProvider.DataProviderStatusType.description` | `field.type` | `string` | medium | supported | specified |
| `$[].DataProvider.DateLastImported` | `field.exists` | `True` | high | accepted | specified |
| `$[].DataProvider.DateLastImported` | `field.type` | `timestamp` | medium | supported | specified |
| `$[].DataProvider.ID` | `field.exists` | `True` | high | accepted | specified |
| `$[].DataProvider.ID` | `field.semantic_role` | `identifier` | very_low | supported | inferred |
| `$[].DataProvider.ID` | `field.type` | `integer` | medium | supported | specified |
| `$[].DataProvider.IsApprovedImport` | `field.exists` | `True` | high | accepted | specified |
| `$[].DataProvider.IsApprovedImport` | `field.type` | `boolean` | medium | supported | specified |
| `$[].DataProvider.IsOpenDataLicensed` | `field.exists` | `True` | high | accepted | specified |
| `$[].DataProvider.IsOpenDataLicensed` | `field.type` | `boolean` | medium | supported | specified |
| `$[].DataProvider.IsRestrictedEdit` | `field.exists` | `True` | high | accepted | specified |
| `$[].DataProvider.IsRestrictedEdit` | `field.type` | `boolean` | medium | supported | specified |
| `$[].DataProvider.License` | `field.exists` | `True` | high | accepted | specified |
| `$[].DataProvider.License` | `field.type` | `string` | medium | supported | specified |
| `$[].DataProvider.Title` | `field.exists` | `True` | high | accepted | specified |
| `$[].DataProvider.Title` | `field.type` | `string` | medium | supported | specified |
| `$[].DataProvider.WebsiteURL` | `field.exists` | `True` | high | accepted | specified |
| `$[].DataProvider.WebsiteURL` | `field.type` | `string` | medium | supported | specified |
| `$[].DataProviderID` | `field.exists` | `True` | high | accepted | specified |
| `$[].DataProviderID` | `field.type` | `integer` | medium | supported | specified |
| `$[].DataProvidersReference` | `field.exists` | `True` | high | accepted | specified |
| `$[].DataProvidersReference` | `field.type` | `string` | medium | supported | specified |
| `$[].DataQualityLevel` | `field.exists` | `True` | high | accepted | specified |
| `$[].DataQualityLevel` | `field.type` | `integer` | medium | supported | specified |
| `$[].DateCreated` | `field.exists` | `True` | high | accepted | specified |
| `$[].DateCreated` | `field.type` | `timestamp` | medium | supported | specified |
| `$[].DateLastConfirmed` | `field.exists` | `True` | high | accepted | specified |
| `$[].DateLastConfirmed` | `field.type` | `timestamp` | medium | supported | specified |
| `$[].DateLastStatusUpdate` | `field.exists` | `True` | high | accepted | specified |
| `$[].DateLastStatusUpdate` | `field.type` | `timestamp` | medium | supported | specified |
| `$[].DateLastVerified` | `field.exists` | `True` | high | accepted | specified |
| `$[].DateLastVerified` | `field.type` | `timestamp` | medium | supported | specified |
| `$[].DatePlanned` | `field.exists` | `True` | high | accepted | specified |
| `$[].DatePlanned` | `field.type` | `timestamp` | medium | supported | specified |
| `$[].GeneralComments` | `field.exists` | `True` | high | accepted | specified |
| `$[].GeneralComments` | `field.type` | `string` | medium | supported | specified |
| `$[].ID` | `field.exists` | `True` | high | accepted | specified |
| `$[].ID` | `field.semantic_role` | `identifier` | very_low | supported | inferred |
| `$[].ID` | `field.type` | `integer` | medium | supported | specified |
| `$[].IsRecentlyVerified` | `field.exists` | `True` | high | accepted | specified |
| `$[].IsRecentlyVerified` | `field.type` | `boolean` | medium | supported | specified |
| `$[].MediaItems` | `field.exists` | `True` | high | accepted | specified |
| `$[].MediaItems` | `field.type` | `array` | medium | supported | specified |
| `$[].MediaItems[]` | `field.exists` | `True` | high | accepted | specified |
| `$[].MediaItems[]` | `field.type` | `object` | medium | supported | specified |
| `$[].MediaItems[].ChargePointID` | `field.exists` | `True` | high | accepted | specified |
| `$[].MediaItems[].ChargePointID` | `field.type` | `string` | medium | supported | specified |
| `$[].MediaItems[].Comment` | `field.exists` | `True` | high | accepted | specified |
| `$[].MediaItems[].Comment` | `field.type` | `string` | medium | supported | specified |
| `$[].MediaItems[].DateCreated` | `field.exists` | `True` | high | accepted | specified |
| `$[].MediaItems[].DateCreated` | `field.type` | `string` | medium | supported | specified |
| `$[].MediaItems[].ID` | `field.exists` | `True` | high | accepted | specified |
| `$[].MediaItems[].ID` | `field.semantic_role` | `identifier` | very_low | supported | inferred |
| `$[].MediaItems[].ID` | `field.type` | `string` | medium | supported | specified |
| `$[].MediaItems[].IsEnabled` | `field.exists` | `True` | high | accepted | specified |
| `$[].MediaItems[].IsEnabled` | `field.type` | `boolean` | medium | supported | specified |
| `$[].MediaItems[].IsExternalResource` | `field.exists` | `True` | high | accepted | specified |
| `$[].MediaItems[].IsExternalResource` | `field.type` | `boolean` | medium | supported | specified |
| `$[].MediaItems[].IsFeaturedItem` | `field.exists` | `True` | high | accepted | specified |
| `$[].MediaItems[].IsFeaturedItem` | `field.type` | `boolean` | medium | supported | specified |
| `$[].MediaItems[].IsVideo` | `field.exists` | `True` | high | accepted | specified |
| `$[].MediaItems[].IsVideo` | `field.type` | `boolean` | medium | supported | specified |
| `$[].MediaItems[].ItemThumbnailURL` | `field.exists` | `True` | high | accepted | specified |
| `$[].MediaItems[].ItemThumbnailURL` | `field.type` | `string` | medium | supported | specified |
| `$[].MediaItems[].ItemURL` | `field.exists` | `True` | high | accepted | specified |
| `$[].MediaItems[].ItemURL` | `field.type` | `string` | medium | supported | specified |
| `$[].MediaItems[].User` | `field.exists` | `True` | high | accepted | specified |
| `$[].MediaItems[].User` | `field.type` | `object` | medium | supported | specified |
| `$[].MediaItems[].User.ID` | `field.exists` | `True` | high | accepted | specified |
| `$[].MediaItems[].User.ID` | `field.semantic_role` | `identifier` | very_low | supported | inferred |
| `$[].MediaItems[].User.ID` | `field.type` | `integer` | medium | supported | specified |
| `$[].MediaItems[].User.ProfileImageURL` | `field.exists` | `True` | high | accepted | specified |
| `$[].MediaItems[].User.ProfileImageURL` | `field.type` | `string` | medium | supported | specified |
| `$[].MediaItems[].User.ReputationPoints` | `field.exists` | `True` | high | accepted | specified |
| `$[].MediaItems[].User.ReputationPoints` | `field.type` | `integer` | medium | supported | specified |
| `$[].MediaItems[].User.Username` | `field.exists` | `True` | high | accepted | specified |
| `$[].MediaItems[].User.Username` | `field.type` | `string` | medium | supported | specified |
| `$[].MetadataValues` | `field.exists` | `True` | high | accepted | specified |
| `$[].MetadataValues` | `field.type` | `array` | medium | supported | specified |
| `$[].MetadataValues[]` | `field.exists` | `True` | high | accepted | specified |
| `$[].MetadataValues[]` | `field.type` | `unknown` | medium | supported | specified |
| `$[].NumberOfPoints` | `field.exists` | `True` | high | accepted | specified |
| `$[].NumberOfPoints` | `field.type` | `integer` | medium | supported | specified |
| `$[].OperatorID` | `field.exists` | `True` | high | accepted | specified |
| `$[].OperatorID` | `field.type` | `integer` | medium | supported | specified |
| `$[].OperatorInfo` | `field.exists` | `True` | high | accepted | specified |
| `$[].OperatorInfo` | `field.type` | `object` | medium | supported | specified |
| `$[].OperatorInfo.AddressInfo` | `field.exists` | `True` | high | accepted | specified |
| `$[].OperatorInfo.AddressInfo` | `field.type` | `object` | medium | supported | specified |
| `$[].OperatorInfo.AddressInfo.AccessComments` | `field.exists` | `True` | high | accepted | specified |
| `$[].OperatorInfo.AddressInfo.AccessComments` | `field.type` | `string` | medium | supported | specified |
| `$[].OperatorInfo.AddressInfo.AddressLine1` | `field.exists` | `True` | high | accepted | specified |
| `$[].OperatorInfo.AddressInfo.AddressLine1` | `field.type` | `string` | medium | supported | specified |
| `$[].OperatorInfo.AddressInfo.AddressLine2` | `field.exists` | `True` | high | accepted | specified |
| `$[].OperatorInfo.AddressInfo.AddressLine2` | `field.type` | `string` | medium | supported | specified |
| `$[].OperatorInfo.AddressInfo.ContactEmail` | `field.exists` | `True` | high | accepted | specified |
| `$[].OperatorInfo.AddressInfo.ContactEmail` | `field.type` | `string` | medium | supported | specified |
| `$[].OperatorInfo.AddressInfo.ContactTelephone1` | `field.exists` | `True` | high | accepted | specified |
| `$[].OperatorInfo.AddressInfo.ContactTelephone1` | `field.type` | `string` | medium | supported | specified |
| `$[].OperatorInfo.AddressInfo.ContactTelephone2` | `field.exists` | `True` | high | accepted | specified |
| `$[].OperatorInfo.AddressInfo.ContactTelephone2` | `field.type` | `string` | medium | supported | specified |
| `$[].OperatorInfo.AddressInfo.Country` | `field.exists` | `True` | high | accepted | specified |
| `$[].OperatorInfo.AddressInfo.Country` | `field.type` | `object` | medium | supported | specified |
| `$[].OperatorInfo.AddressInfo.Country.ContinentCode` | `field.exists` | `True` | high | accepted | specified |
| `$[].OperatorInfo.AddressInfo.Country.ContinentCode` | `field.type` | `string` | medium | supported | specified |
| `$[].OperatorInfo.AddressInfo.Country.ID` | `field.exists` | `True` | high | accepted | specified |
| `$[].OperatorInfo.AddressInfo.Country.ID` | `field.semantic_role` | `identifier` | very_low | supported | inferred |
| `$[].OperatorInfo.AddressInfo.Country.ID` | `field.type` | `integer` | medium | supported | specified |
| `$[].OperatorInfo.AddressInfo.Country.ISOCode` | `field.exists` | `True` | high | accepted | specified |
| `$[].OperatorInfo.AddressInfo.Country.ISOCode` | `field.type` | `string` | medium | supported | specified |
| `$[].OperatorInfo.AddressInfo.Country.Title` | `field.exists` | `True` | high | accepted | specified |
| `$[].OperatorInfo.AddressInfo.Country.Title` | `field.type` | `string` | medium | supported | specified |
| `$[].OperatorInfo.AddressInfo.CountryID` | `field.exists` | `True` | high | accepted | specified |
| `$[].OperatorInfo.AddressInfo.CountryID` | `field.type` | `integer` | medium | supported | specified |
| `$[].OperatorInfo.AddressInfo.Distance` | `field.exists` | `True` | high | accepted | specified |
| `$[].OperatorInfo.AddressInfo.Distance` | `field.type` | `number` | medium | supported | specified |
| `$[].OperatorInfo.AddressInfo.DistanceUnit` | `field.exists` | `True` | high | accepted | specified |
| `$[].OperatorInfo.AddressInfo.DistanceUnit` | `field.type` | `integer` | medium | supported | specified |
| `$[].OperatorInfo.AddressInfo.ID` | `field.exists` | `True` | high | accepted | specified |
| `$[].OperatorInfo.AddressInfo.ID` | `field.semantic_role` | `identifier` | very_low | supported | inferred |
| `$[].OperatorInfo.AddressInfo.ID` | `field.type` | `integer` | medium | supported | specified |
| `$[].OperatorInfo.AddressInfo.Latitude` | `field.exists` | `True` | high | accepted | specified |
| `$[].OperatorInfo.AddressInfo.Latitude` | `field.type` | `number` | medium | supported | specified |
| `$[].OperatorInfo.AddressInfo.Longitude` | `field.exists` | `True` | high | accepted | specified |
| `$[].OperatorInfo.AddressInfo.Longitude` | `field.type` | `number` | medium | supported | specified |
| `$[].OperatorInfo.AddressInfo.Postcode` | `field.exists` | `True` | high | accepted | specified |
| `$[].OperatorInfo.AddressInfo.Postcode` | `field.type` | `string` | medium | supported | specified |
| `$[].OperatorInfo.AddressInfo.RelatedURL` | `field.exists` | `True` | high | accepted | specified |
| `$[].OperatorInfo.AddressInfo.RelatedURL` | `field.type` | `string` | medium | supported | specified |
| `$[].OperatorInfo.AddressInfo.StateOrProvince` | `field.exists` | `True` | high | accepted | specified |
| `$[].OperatorInfo.AddressInfo.StateOrProvince` | `field.type` | `string` | medium | supported | specified |
| `$[].OperatorInfo.AddressInfo.Title` | `field.exists` | `True` | high | accepted | specified |
| `$[].OperatorInfo.AddressInfo.Title` | `field.type` | `string` | medium | supported | specified |
| `$[].OperatorInfo.AddressInfo.Town` | `field.exists` | `True` | high | accepted | specified |
| `$[].OperatorInfo.AddressInfo.Town` | `field.type` | `string` | medium | supported | specified |
| `$[].OperatorInfo.BookingURL` | `field.exists` | `True` | high | accepted | specified |
| `$[].OperatorInfo.BookingURL` | `field.type` | `string` | medium | supported | specified |
| `$[].OperatorInfo.Comments` | `field.exists` | `True` | high | accepted | specified |
| `$[].OperatorInfo.Comments` | `field.type` | `string` | medium | supported | specified |
| `$[].OperatorInfo.ContactEmail` | `field.exists` | `True` | high | accepted | specified |
| `$[].OperatorInfo.ContactEmail` | `field.type` | `string` | medium | supported | specified |
| `$[].OperatorInfo.FaultReportEmail` | `field.exists` | `True` | high | accepted | specified |
| `$[].OperatorInfo.FaultReportEmail` | `field.type` | `string` | medium | supported | specified |
| `$[].OperatorInfo.ID` | `field.exists` | `True` | high | accepted | specified |
| `$[].OperatorInfo.ID` | `field.semantic_role` | `identifier` | very_low | supported | inferred |
| `$[].OperatorInfo.ID` | `field.type` | `integer` | medium | supported | specified |
| `$[].OperatorInfo.IsPrivateIndividual` | `field.exists` | `True` | high | accepted | specified |
| `$[].OperatorInfo.IsPrivateIndividual` | `field.type` | `boolean` | medium | supported | specified |
| `$[].OperatorInfo.IsRestrictedEdit` | `field.exists` | `True` | high | accepted | specified |
| `$[].OperatorInfo.IsRestrictedEdit` | `field.type` | `boolean` | medium | supported | specified |
| `$[].OperatorInfo.PhonePrimaryContact` | `field.exists` | `True` | high | accepted | specified |
| `$[].OperatorInfo.PhonePrimaryContact` | `field.type` | `string` | medium | supported | specified |
| `$[].OperatorInfo.PhoneSecondaryContact` | `field.exists` | `True` | high | accepted | specified |
| `$[].OperatorInfo.PhoneSecondaryContact` | `field.type` | `string` | medium | supported | specified |
| `$[].OperatorInfo.Title` | `field.exists` | `True` | high | accepted | specified |
| `$[].OperatorInfo.Title` | `field.type` | `string` | medium | supported | specified |
| `$[].OperatorInfo.WebsiteURL` | `field.exists` | `True` | high | accepted | specified |
| `$[].OperatorInfo.WebsiteURL` | `field.type` | `string` | medium | supported | specified |
| `$[].OperatorsReference` | `field.exists` | `True` | high | accepted | specified |
| `$[].OperatorsReference` | `field.type` | `string` | medium | supported | specified |
| `$[].ParentChargePointID` | `field.exists` | `True` | high | accepted | specified |
| `$[].ParentChargePointID` | `field.type` | `integer` | medium | supported | specified |
| `$[].StatusType` | `field.exists` | `True` | high | accepted | specified |
| `$[].StatusType` | `field.type` | `object` | medium | supported | specified |
| `$[].StatusType.ID` | `field.exists` | `True` | high | accepted | specified |
| `$[].StatusType.ID` | `field.semantic_role` | `identifier` | very_low | supported | inferred |
| `$[].StatusType.ID` | `field.type` | `integer` | medium | supported | specified |
| `$[].StatusType.IsOperational` | `field.exists` | `True` | high | accepted | specified |
| `$[].StatusType.IsOperational` | `field.type` | `boolean` | medium | supported | specified |
| `$[].StatusType.IsUserSelectable` | `field.exists` | `True` | high | accepted | specified |
| `$[].StatusType.IsUserSelectable` | `field.type` | `boolean` | medium | supported | specified |
| `$[].StatusType.Title` | `field.exists` | `True` | high | accepted | specified |
| `$[].StatusType.Title` | `field.type` | `string` | medium | supported | specified |
| `$[].StatusTypeID` | `field.exists` | `True` | high | accepted | specified |
| `$[].StatusTypeID` | `field.type` | `integer` | medium | supported | specified |
| `$[].SubmissionStatus` | `field.exists` | `True` | high | accepted | specified |
| `$[].SubmissionStatus` | `field.type` | `object` | medium | supported | specified |
| `$[].SubmissionStatus.ID` | `field.exists` | `True` | high | accepted | specified |
| `$[].SubmissionStatus.ID` | `field.semantic_role` | `identifier` | very_low | supported | inferred |
| `$[].SubmissionStatus.ID` | `field.type` | `integer` | medium | supported | specified |
| `$[].SubmissionStatus.IsLive` | `field.exists` | `True` | high | accepted | specified |
| `$[].SubmissionStatus.IsLive` | `field.type` | `boolean` | medium | supported | specified |
| `$[].SubmissionStatus.Title` | `field.exists` | `True` | high | accepted | specified |
| `$[].SubmissionStatus.Title` | `field.type` | `string` | medium | supported | specified |
| `$[].SubmissionStatusTypeID` | `field.exists` | `True` | high | accepted | specified |
| `$[].SubmissionStatusTypeID` | `field.type` | `integer` | medium | supported | specified |
| `$[].UUID` | `field.exists` | `True` | high | accepted | specified |
| `$[].UUID` | `field.semantic_role` | `identifier` | low | supported | documented |
| `$[].UUID` | `field.type` | `string` | medium | supported | specified |
| `$[].UsageCost` | `field.exists` | `True` | high | accepted | specified |
| `$[].UsageCost` | `field.type` | `string` | medium | supported | specified |
| `$[].UsageType` | `field.exists` | `True` | high | accepted | specified |
| `$[].UsageType` | `field.type` | `object` | medium | supported | specified |
| `$[].UsageType.ID` | `field.exists` | `True` | high | accepted | specified |
| `$[].UsageType.ID` | `field.semantic_role` | `identifier` | very_low | supported | inferred |
| `$[].UsageType.ID` | `field.type` | `integer` | medium | supported | specified |
| `$[].UsageType.IsAccessKeyRequired` | `field.exists` | `True` | high | accepted | specified |
| `$[].UsageType.IsAccessKeyRequired` | `field.type` | `boolean` | medium | supported | specified |
| `$[].UsageType.IsMembershipRequired` | `field.exists` | `True` | high | accepted | specified |
| `$[].UsageType.IsMembershipRequired` | `field.type` | `boolean` | medium | supported | specified |
| `$[].UsageType.IsPayAtLocation` | `field.exists` | `True` | high | accepted | specified |
| `$[].UsageType.IsPayAtLocation` | `field.type` | `boolean` | medium | supported | specified |
| `$[].UsageType.Title` | `field.exists` | `True` | high | accepted | specified |
| `$[].UsageType.Title` | `field.type` | `string` | medium | supported | specified |
| `$[].UsageTypeID` | `field.exists` | `True` | high | accepted | specified |
| `$[].UsageTypeID` | `field.type` | `integer` | medium | supported | specified |
| `$[].UserComments` | `field.exists` | `True` | high | accepted | specified |
| `$[].UserComments` | `field.type` | `array` | medium | supported | specified |
| `$[].UserComments[]` | `field.exists` | `True` | high | accepted | specified |
| `$[].UserComments[]` | `field.type` | `object` | medium | supported | specified |
| `$[].UserComments[].ChargePointID` | `field.exists` | `True` | high | accepted | specified |
| `$[].UserComments[].ChargePointID` | `field.type` | `integer` | medium | supported | specified |
| `$[].UserComments[].CheckinStatusType` | `field.exists` | `True` | high | accepted | specified |
| `$[].UserComments[].CheckinStatusType` | `field.type` | `object` | medium | supported | specified |
| `$[].UserComments[].CheckinStatusType.ID` | `field.exists` | `True` | high | accepted | specified |
| `$[].UserComments[].CheckinStatusType.ID` | `field.semantic_role` | `identifier` | very_low | supported | inferred |
| `$[].UserComments[].CheckinStatusType.ID` | `field.type` | `integer` | medium | supported | specified |
| `$[].UserComments[].CheckinStatusType.IsAutomatedCheckin` | `field.exists` | `True` | high | accepted | specified |
| `$[].UserComments[].CheckinStatusType.IsAutomatedCheckin` | `field.type` | `boolean` | medium | supported | specified |
| `$[].UserComments[].CheckinStatusType.IsPositive` | `field.exists` | `True` | high | accepted | specified |
| `$[].UserComments[].CheckinStatusType.IsPositive` | `field.type` | `boolean` | medium | supported | specified |
| `$[].UserComments[].CheckinStatusType.Title` | `field.exists` | `True` | high | accepted | specified |
| `$[].UserComments[].CheckinStatusType.Title` | `field.type` | `string` | medium | supported | specified |
| `$[].UserComments[].CheckinStatusTypeID` | `field.exists` | `True` | high | accepted | specified |
| `$[].UserComments[].CheckinStatusTypeID` | `field.type` | `integer` | medium | supported | specified |
| `$[].UserComments[].Comment` | `field.exists` | `True` | high | accepted | specified |
| `$[].UserComments[].Comment` | `field.type` | `string` | medium | supported | specified |
| `$[].UserComments[].CommentType` | `field.exists` | `True` | high | accepted | specified |
| `$[].UserComments[].CommentType` | `field.type` | `object` | medium | supported | specified |
| `$[].UserComments[].CommentType.ID` | `field.exists` | `True` | high | accepted | specified |
| `$[].UserComments[].CommentType.ID` | `field.semantic_role` | `identifier` | very_low | supported | inferred |
| `$[].UserComments[].CommentType.ID` | `field.type` | `integer` | medium | supported | specified |
| `$[].UserComments[].CommentType.Title` | `field.exists` | `True` | high | accepted | specified |
| `$[].UserComments[].CommentType.Title` | `field.type` | `string` | medium | supported | specified |
| `$[].UserComments[].CommentTypeID` | `field.exists` | `True` | high | accepted | specified |
| `$[].UserComments[].CommentTypeID` | `field.type` | `integer` | medium | supported | specified |
| `$[].UserComments[].DateCreated` | `field.exists` | `True` | high | accepted | specified |
| `$[].UserComments[].DateCreated` | `field.type` | `timestamp` | medium | supported | specified |
| `$[].UserComments[].ID` | `field.exists` | `True` | high | accepted | specified |
| `$[].UserComments[].ID` | `field.semantic_role` | `identifier` | very_low | supported | inferred |
| `$[].UserComments[].ID` | `field.type` | `string` | medium | supported | specified |
| `$[].UserComments[].RelatedURL` | `field.exists` | `True` | high | accepted | specified |
| `$[].UserComments[].RelatedURL` | `field.type` | `string` | medium | supported | specified |
| `$[].UserComments[].User` | `field.exists` | `True` | high | accepted | specified |
| `$[].UserComments[].User` | `field.type` | `object` | medium | supported | specified |
| `$[].UserComments[].User.ID` | `field.exists` | `True` | high | accepted | specified |
| `$[].UserComments[].User.ID` | `field.semantic_role` | `identifier` | very_low | supported | inferred |
| `$[].UserComments[].User.ID` | `field.type` | `integer` | medium | supported | specified |
| `$[].UserComments[].User.ProfileImageURL` | `field.exists` | `True` | high | accepted | specified |
| `$[].UserComments[].User.ProfileImageURL` | `field.type` | `string` | medium | supported | specified |
| `$[].UserComments[].User.ReputationPoints` | `field.exists` | `True` | high | accepted | specified |
| `$[].UserComments[].User.ReputationPoints` | `field.type` | `integer` | medium | supported | specified |
| `$[].UserComments[].User.Username` | `field.exists` | `True` | high | accepted | specified |
| `$[].UserComments[].User.Username` | `field.type` | `string` | medium | supported | specified |
| `$[].UserComments[].UserName` | `field.exists` | `True` | high | accepted | specified |
| `$[].UserComments[].UserName` | `field.type` | `string` | medium | supported | specified |

---

*Derived from 698 immutable claim(s) and 698 evidence record(s). Nothing in this report is stored: re-running `lab report` recomputes every conclusion from the claim set, so a change to a parser or a resolution rule is visible as a change here.*
