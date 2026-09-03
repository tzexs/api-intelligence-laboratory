# Findings 0002 — Documentary Diversity Matrix

**Scope:** documentary characterisation only. No runtime experiments were run
against any source below, and no conclusion here is an observation.
**Sources added:** Open Charge Map, Elexon, SMARD, ENTSO-E, Open-Meteo,
Overpass, OCPI 2.3.0, OCPP 2.0.1 — all `role: evaluation`, all with zero
collections, so none of them can be run.
**Baseline:** [Development Corpus v0.1](../corpus/development-v0.1.md), frozen.
**Date:** 2026-08-11

---

## 0. How to read every cell

Each characterisation carries the strength of its source. This is the whole
point: none of it is observed.

| Tag | Meaning |
|---|---|
| `spec` | Read from a machine-readable specification we hold and hashed |
| `docs` | Read from provider prose we hold and hashed |
| `dcs` | Asserted by the DCS brief, **not verified against a primary source** |
| `—` | **Not stated in anything we hold.** Not "absent". Not "none". |

The `—` distinction is load-bearing. An API with no documented rate limit
almost certainly still has one.

---

## 1. What was acquired, and what could not be

All artifacts are content-addressed under `corpus/<id>/sources/` and verified by
`lab verify`.

| Source | Machine-readable spec | Bytes | Notes |
|---|---|---:|---|
| Open Charge Map | OpenAPI 3.1.0 | 79,107 | Provider-published, on GitHub |
| Elexon | OpenAPI 3.0.4 | 1,450,500 | 318 operations |
| SMARD | OpenAPI 3.0.0 | 9,586 | **Third-party** (`bundesAPI`), not provider-published |
| Open-Meteo | OpenAPI 3.1.0 | 136,988 | One of **nine** separate specs |
| OCPI 2.3.0 | OpenAPI 3.1.0 ×4 | 42,351 | Modular; cross-file `$ref`s |
| Overpass | none | 220,931 | Wiki HTML |
| OCPP 2.0.1 | none | 147,098 | Landing page only |
| ENTSO-E | none | 14,498 | **Acquisition failed** — see below |

**Two acquisition failures worth recording as evidence:**

**ENTSO-E.** The documented PDF URL returns an HTML portal shell titled
"Transparency Platform", not the PDF. We do **not** hold ENTSO-E's
documentation. Everything in its column below is `dcs` or `—`. Documentation
that a plain HTTP client cannot retrieve is, for our purposes, documentation
that does not exist — and that is a property of the source worth carrying
forward, not a gap in our effort.

**OCPP.** The specification is behind registration with the Open Charge
Alliance. We hold a landing page. The spec cannot be acquired without accepting
terms on someone's behalf, which is not ours to do.

---

## 2. The DCS brief, checked against primary sources

The brief is preserved at
[docs/dcs-api-protocol-brief.md](../dcs-api-protocol-brief.md) (sha256
`47d4b391b34adcad…`) and treated as a `customer_provided` statement. It was
written to `corpus/_dcs_brief/` when this finding was first published; it moved
out when `corpus/` was narrowed to research material. Checking it
was worthwhile:

| Brief says | Primary source says | Verdict |
|---|---|---|
| SMARD: "**OpenAPI oficial**" | Published by `bundesAPI`, a community project. The Bundesnetzagentur publishes no specification. | **Contradicted** |
| OCM: "OpenAPI v3.1" | `openapi: 3.1.0`, `info.version: 3.1` | Confirmed |
| Elexon: "autenticação nenhuma" | "All our APIs are public and no API key is required." | Confirmed |
| Elexon: "JSON, YAML e WADL" | JSON confirmed at `/swagger/v1/swagger.json`; YAML and WADL not located | Partly confirmed |
| Open-Meteo: "a documentação mais simples de todas" | 137 KB spec, ~60 query parameters, columnar response | **Weakened** — it is the simplest to *call* and among the hardest to *model* |
| OCPI: "documentação estruturada como OpenAPI" | Confirmed, but split across files with cross-file `$ref`s | Confirmed with a caveat that matters (§4.1) |
| ENTSO-E: "REST API" + PDF guide | Could not be retrieved | Unverified |

The SMARD row is the important one. Treating a community-maintained
specification as a provider statement would attribute to the Bundesnetzagentur
claims it never made — a provenance error of exactly the kind the claim model
exists to prevent.

---

## 3. Characterisation matrix

### 3.1 Protocol and documentation surface

| | OCM | Elexon | SMARD | ENTSO-E | Open-Meteo | Overpass | OCPI | OCPP |
|---|---|---|---|---|---|---|---|---|
| **Type** | REST `spec` | REST `spec` | Static JSON files over HTTP `spec` | REST/XML `dcs` | REST `spec` | Query API `docs` | Peer-to-peer REST `spec` | **WebSocket RPC** `docs` |
| **Doc format** | OpenAPI + web `spec` | OpenAPI + portal `spec` | OpenAPI (3rd party) `spec` | PDF behind portal `—` | OpenAPI ×9 `spec` | Wiki prose `docs` | OpenAPI, modular `spec` | PDF behind registration `docs` |
| **Machine-readable** | yes | yes | yes, **not by provider** | no | yes | yes | no |
| **Operations** | 6 `spec` | **318** `spec` | 3 `spec` | 1 (+ document types) `dcs` | **1** `spec` | 1 (`/interpreter`) `docs` | per module × role `spec` | RPC calls, both directions `docs` |
| **Response formats** | json, geojson, xml, csv `spec` | json, xml, csv, text `spec` | json `spec` | xml `dcs` | json `spec` | json, xml, csv `docs` | json `spec` | json `docs` |

### 3.2 Authentication

| | Mechanism | Where | Source |
|---|---|---|---|
| OCM | API key | **query string or header**, plus a separate user-auth scheme | `spec` |
| Elexon | none | — | `docs` |
| SMARD | none | — | `spec` |
| ENTSO-E | security token | query param `securityToken` | `dcs` |
| Open-Meteo | none | — | `spec` |
| Overpass | none | — | `docs` |
| OCPI | `Token <credential>` | Authorization header, **plus mandatory party-routing headers** | `spec` |
| OCPP | out of band | — | `—` |

OCPI's requirement is not just a credential: every request carries
`OCPI-from-country-code`, `OCPI-from-party-id`, `OCPI-to-country-code`,
`OCPI-to-party-id`, `X-Request-ID` and `X-Correlation-ID`. Identity is a
four-part party address, not a token.

### 3.3 Navigation — pagination, filters, ordering

| | Pagination | Filters | Ordering |
|---|---|---|---|
| OCM | `maxresults` + `greaterthanid` (**keyset**) `spec` | 20+ params: geo bbox, polygon, polyline, operator, connection type, status `spec` | `sortby` `spec` |
| Elexon | **none anywhere** `spec` | `from`/`to`, `settlementPeriodFrom`/`To`, `bmUnit`, `fuelType` `spec` | `—` |
| SMARD | **none** — index file lists timestamps, then one file per timestamp `spec` | path-templated: filter, region, resolution `spec` | implicit `spec` |
| ENTSO-E | `—` | period start/end `dcs` | `—` |
| Open-Meteo | **none** `spec` | `start_date`/`end_date`, `past_days`, `forecast_days` `spec` | `—` |
| Overpass | **none** `docs` | the entire query language `docs` | `—` |
| OCPI | `offset` + `limit`, with `Link`, `X-Total-Count`, `X-Limit` headers `spec` | `date_from` / `date_to` `spec` | `—` |
| OCPP | n/a | n/a | n/a |

**Five of eight have no pagination at all.** In v0.1, three of three did. The
corpus was accidentally selected around a mechanism that most of these sources
do not use — they navigate by *time window* or by *file index* instead.

### 3.4 Timestamps, identifiers, incrementality, deletes

| | Timestamps | Identifiers | Incremental | Deletes |
|---|---|---|---|---|
| OCM | ISO date-time `spec` | numeric `ID`, monotonic `spec` | **both** `modifiedsince` and `greaterthanid` `spec` | `—` |
| Elexon | ISO + **settlement period** (half-hour ordinal) `spec` | `bmUnit`, dataset keys `spec` | `publishDateTimeFrom`/`To` `spec` | `—` |
| SMARD | **epoch milliseconds as integer** `spec` | none — positional tuples `spec` | index file diff `spec` | `—` |
| ENTSO-E | period start/end `dcs` | `—` | period query `dcs` | `—` |
| Open-Meteo | ISO strings **in a parallel array** `spec` | **none** — no record identity `spec` | `—` (forecasts are replaced, not updated) | `—` |
| Overpass | `attic` data / `[date:]` for history `docs` | OSM node/way/relation id + version `docs` | `—` | `—` |
| OCPI | `last_updated` per object `spec` | `country_code` + `party_id` + `id` (**composite**) `spec` | `date_from`/`date_to` `spec` | `status: REMOVED` / `PLANNED` `spec` |
| OCPP | event timestamps `docs` | `transactionId`, `evseId` `docs` | event stream `docs` | `—` |

**Not one of the eight documents a deletion mechanism**, except OCPI's status
enum. This is the strongest signal in the whole matrix and it echoes Findings
0001 §1 exactly: `DL-1` blocked 3/3 there, and here 7 of 8 sources say nothing
about deletion at all. Remember rule §0 — silence is not absence of deletion.

### 3.5 Operational

| | Rate limits | Errors | Versioning | Events/webhooks |
|---|---|---|---|---|
| OCM | `—` | `text/plain` on some responses `spec` | URL path `/v3` `spec` | `—` |
| Elexon | "no restrictions" on streaming `docs` | structured `spec` | URL path `/v1` `spec` | streaming endpoints `docs` |
| SMARD | `—` | `—` (HTTP only) `spec` | none `spec` | `—` |
| ENTSO-E | `—` | `dcs` | `—` | `—` |
| Open-Meteo | `—` | JSON error object `spec` | URL path `/v1` `spec` | `—` |
| Overpass | timeout + effort quota in the query `docs` | `—` | `—` | `—` |
| OCPI | `—` | envelope `status_code` on HTTP 200 `spec` | **negotiated** via `/versions` `spec` | receiver-interface push `spec` |
| OCPP | `—` | RPC `CALLERROR` `docs` | negotiated at handshake `docs` | **the entire protocol is events** `docs` |

OCPI carries an application-level `status_code` inside an HTTP 200 envelope —
mission §18's "HTTP success with application-level error", found in the wild.

---

## 4. Where these sources collide with how we currently represent APIs

Stated as observations, not as proposals. Per instruction, nothing here is a
suggested abstraction.

### 4.1 Cross-file `$ref` — our extractor sees an empty specification

OCPI splits its OpenAPI across files:
`../../components/parameters.yaml#/components/parameters/DateFromParameter`.
Our resolver handles local `#/` pointers only and marks anything else
`x-unresolved-ref`. Consequence: extracting OCPI's `/locations` today yields
**zero parameters**, when the file actually references `DateFrom`, `DateTo`,
`Limit`, `Offset` and six mandatory headers.

We would conclude "no filtering, no pagination" about an API that has both. Not
a wrong claim — an *absent* one, which Findings 0001 §5.2 already flagged as
indistinguishable from "not tested".

### 4.2 Columnar responses have no records

Open-Meteo returns parallel arrays:

```text
hourly.time            = ["2026-08-11T00:00", "2026-08-11T01:00", …]
hourly.temperature_2m  = [14.2, 13.9, …]
hourly_units           = {"temperature_2m": "°C"}
```

There is no record. `find_records` picks the longest array and treats its
elements as records, but the elements are scalars. Everything downstream —
record identity, duplicate detection, field paths — assumes a list of objects.

### 4.3 Positional tuples have no field names

SMARD's `series` is `[[epoch_ms, value], …]`. Fields are identified by
**position**, not by name. `Subject.field(…, "$.series[]")` can address the
array; it cannot address "the second element of each tuple".

### 4.4 Epoch integers are timestamps here, and we refuse to say so

`detect_type` deliberately refuses to classify integers as timestamps, because
a plausible epoch integer is far more often an id or a count. SMARD's timestamps
are epoch milliseconds. Our rule is right in general and wrong here, and there is
no evidence in the response alone that distinguishes the two cases.

### 4.5 The response schema is a function of the request

OCM's `/poi` accepts `camelcase`, `verbose`, `compact` and `output`. Setting
`camelcase=true` **renames every field**. `verbose=false` **removes null
fields**. `compact=true` **removes nested objects**. So `$.[]​.OperatorInfo`
exists or does not depending on a query parameter we chose.

Every field claim we hold is implicitly conditioned on the request that produced
it, and nothing in the claim records which request that was.

### 4.6 A protocol has no base URL

OCPI peers exchange endpoints at runtime through `/versions` and `credentials`.
OCPP has no URL at all — the charging station dials the CSMS. `api.yaml`
requires `base_url`, and both entries carry a placeholder with a comment saying
so. Discovery 01 §2.1 predicted this; these are the cases that demonstrate it.

### 4.7 The API surface depends on the caller's role

Every OCPI module publishes **both** a `sender-interface` and a
`receiver-interface`. `GET /locations` exists for a sender; a receiver instead
implements `PUT`/`PATCH` on the same resource. There is one "API" and two
disjoint surfaces, selected by which party you are.

### 4.8 `lab coverage` cannot distinguish claimed from verified

The eight new entries declare coverage cells drawn from documentation. `lab
coverage` now reports those cells as filled, with no indication that not one has
been observed. The command silently conflates "a document says so" with "we saw
it" — precisely the distinction the rest of the system is built to preserve.

---

## 5. Diversity: what is new versus what v0.1 already had

| Axis | Covered by v0.1 | Newly available | Still empty |
|---|---|---|---|
| **Auth** | none, bearer | api key (query **and** header), security token, party-address | OAuth2, scopes, mTLS |
| **Pagination** | link header, next URL, cursor | offset+limit, keyset (`greaterthanid`), **none at all** ×5 | page number, continuation token |
| **Navigation** | pagination only | **time window**, **file index**, **query language** | — |
| **Record shape** | list of objects | **columnar**, **positional tuples**, single object | — |
| **Timestamps** | ISO/UTC | **epoch integer**, **ordinal periods**, timestamp-in-URL-path | mixed precision, naive local |
| **Incremental** | timestamp filter, none | **monotonic id**, index diff, both-at-once | change feed, sequence token |
| **Deletes** | unobservable | soft-delete status enum (OCPI) | tombstone, deletion feed |
| **Spec** | strong OpenAPI, none | **third-party spec**, **modular/cross-file**, **9 specs for one API**, WADL | Postman, GraphQL SDL |
| **Errors** | structured, unstructured | **app error inside HTTP 200**, RPC error frames | — |
| **Protocol** | REST | **query API**, **peer-to-peer REST**, **WebSocket RPC** | GraphQL, gRPC, SOAP |
| **Docs** | OpenAPI, prose, none | **unacquirable**, **registration-walled** | — |

The most uncomfortable line is *Record shape*. All three v0.1 members return a
list of objects, and I did not notice that was an assumption until three of the
eight new sources broke it.

---

## 6. Proposed runtime subset

Chosen to maximise the number of §4 collisions actually exercised per request
spent — not by domain relevance. For each, what it would **falsify**, because
"what would it add" is how corpora end up confirming their designers.

### Promote to runtime (3)

**1. SMARD** — no auth, cheapest possible, maximally hostile.
Positional tuples, epoch-integer timestamps, index-then-fetch navigation, and a
third-party specification whose provenance differs from the provider's.
*Would falsify:* that `Subject.field` can address any record shape; that
`detect_type`'s epoch rule is safe; that "collection" is the right unit when
navigation means fetching one file per timestamp.

**2. Open-Meteo** — no auth, one endpoint, columnar.
*Would falsify:* that `find_records` generalises. This is the cheapest possible
test of the deepest assumption, and it breaks it in a way SMARD does not.

**3. Open Charge Map** — free API key, EV domain, and the only source offering a
**new incremental mechanism**: `greaterthanid` alongside `modifiedsince`.
*Would falsify:* that incremental strategy is one thing rather than a choice
between competing mechanisms; that a field claim is unconditional, given
`camelcase`/`verbose`/`compact` rewrite the response shape.

### Conditional fourth

**4. Elexon** — no auth, 318 operations, no pagination anywhere, format
negotiation by query parameter. Include it if we want to test the extractor at
scale and confirm the "no pagination" reading against runtime; skip it if three
is enough for this round. Its 1.45 MB specification is also the only stress test
we have for acquisition and extraction cost.

### Hold as documentary — and one deliberate reservation

**OCPI** — the richest source in the matrix (§4.1, §4.6, §4.7) but it needs a
counterparty to talk to. Worth revisiting; not runnable now.

**OCPP** — keep precisely because we *cannot* ingest it. It tests whether the
model can represent a source that is out of scope, rather than silently omitting
it.

**ENTSO-E and Overpass — reserve as untouched evaluation set.** Neither should
inform any hypothesis. This is the direct answer to the generalisation risk: if
every source we characterise also becomes a source we design against, we will
never find out whether the methodology transfers. Two sources held back is a
small price, and they are well chosen for it — Overpass has no endpoint surface
at all, and ENTSO-E is XML with documentation we cannot even retrieve.

---

## 7. What this step did not do

- No new abstractions, no Knowledge Model change, no new predicates.
- No runtime request to any of the eight. Every collection list is empty, so
  `lab run` cannot touch them.
- No conclusions about the product.
- The §4 collisions are **recorded, not fixed**. Several of them (columnar
  responses, positional tuples, request-conditioned schemas) will need a
  decision, and that decision belongs after we have observed the behaviour, not
  after reading about it.
