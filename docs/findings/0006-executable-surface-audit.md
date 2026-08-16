# Findings 0006 — The real executable surface of the four DCS APIs

**Question:** of everything these four APIs document, how much can the
laboratory actually *call* today, and where exactly does the rest stop?

**Method.** Operation counts were taken by parsing the acquired artifacts
directly, not through `lab.bench.importer` — using the importer to check the
importer would only have shown it is self-consistent. Executability was then
classified with the real planner, and finally **probed with real requests**,
because a definition that parses is not an endpoint that answers. 65 live
requests were sent for this audit.

**No code was changed.** No Knowledge Model change, no new abstraction. Every
defect below is recorded, not fixed.

---

## 1. The funnel

```text
documented → imported → executable → parameter → credential → dependency → unresolved
```

| API | documented | imported | executable | parameter-blocked | credential-blocked | dependency-blocked | unresolved |
|---|---|---|---|---|---|---|---|
| **Elexon** | 318 | 318 | **259** | 59 | 0 | 0 | 0 |
| **Open-Meteo** | **9** | **1** | 1 | 0 | 0 | 0 | **8 not acquired** |
| **Open Charge Map** | 6 | 6 | **0** | 0 | **3** | 0 | 3 (POST, refused by policy) |
| **SMARD** | 3 | 3 | **1** | 0 | 0 | 1 | **1** |
| **Total** | **336** | **328** | **261** | 59 | 3 | 1 | 12 |

"Executable" above is the planner's verdict. **It is wrong for Open Charge
Map**, and only partly right for Elexon. §3 and §4 correct it.

---

## 2. Import fidelity: exact, for what was acquired

Every acquired specification was re-parsed independently and diffed against
`corpus/<api>/endpoints/`:

| API | spec operations | imported | missing | extra |
|---|---|---|---|---|
| Elexon | 318 | 318 | 0 | 0 |
| Open-Meteo | 1 | 1 | 0 | 0 |
| Open Charge Map | 6 | 6 | 0 | 0 |
| SMARD | 3 | 3 | 0 | 0 |

**328/328, no drift in either direction.** No duplicate method+path pairs, and
every declared server was carried through correctly — including Elexon's
`/bmrs/api/v1`, which is not its `base_url`.

That is a statement about the *importer*, and it is the narrowest of the three
questions asked. The next section is the one that matters.

---

## 3. Open-Meteo: the corpus acquired 1 of 9 documented operations

`corpus/open_meteo/api.yaml` declares one source, `openapi/forecast.yml`, with a
comment noting that eight others exist. That comment is correct. Listing the
provider's `openapi/` directory:

| specification | operation | acquired |
|---|---|---|
| forecast.yml | `GET /v1/forecast` | **yes** |
| air-quality.yml | `GET /v1/air-quality` | no |
| climate.yml | `GET /v1/climate` | no |
| elevation.yml | `GET /v1/elevation` | no |
| ensemble.yml | `GET /v1/ensemble` | no |
| flood.yml | `GET /v1/flood` | no |
| historical-weather.yml | `GET /v1/archive` | no |
| marine.yml | `GET /v1/marine` | no |
| seasonal.yml | `GET /v1/seasonal` | no |

**Open-Meteo's documented surface is 9 operations. The laboratory holds 1.**

This is not an importer defect — it imported what it was given. It is an
*acquisition* gap, and it is the single largest hole in the corpus: 8 of the 12
unresolved operations across all four APIs are this. The eight missing
specifications total ~177 KB and every one declares exactly one GET operation
with no required credential.

The correction is four lines of `sources:` in `api.yaml` plus `lab acquire`. It
is not made here because this document is an audit.

---

## 4. Where "executable" is a false positive

### 4.1 Open Charge Map: 3 executable → **0**, all credential-blocked

The planner calls `/poi`, `/referencedata` and `/openapi` executable because
`api.yaml` sets `auth.required: false`. Every one of them was probed. Every one
returned **HTTP 403** with the provider's own words:

```text
You must specify an API key using the key query parameter or x-api-key header.
```

OCM's own OpenAPI agrees — it declares a global `security` requirement with
`APIKeyQueryString` (`key`, in query) and `APIKeyHeader` (`X-API-Key`).

**`auth.required: false` is factually wrong for this API.** The comment in
`api.yaml` explains the intent — proceed unauthenticated so the response can be
*characterised* rather than refusing to start — and as a research decision that
is sound. But the consequence is that the planner reports three endpoints as
executable which cannot return data under any parameterisation.

The corpus configuration is otherwise correct: `query_param: key` matches what
the provider expects, so a real `OCM_API_KEY` would work.

**OCM's true executable surface today is 0 of 6.**

### 4.2 Elexon: 259 executable → **~74% carry data**

50 of the 259 were probed at random (seeded, reproducible):

| outcome | n | rate |
|---|---|---|
| HTTP 200 with a non-empty payload | 37 | **74%** |
| HTTP 200 with an empty payload (`[]`, `{"data":[]}`) | 9 | 18% |
| HTTP 301 redirect, not followed | 2 | 4% |
| HTTP 400 | 2 | 4% |

Extrapolated, roughly **192 of 318 Elexon operations return data today**, ~47
answer-but-empty, ~10 redirect, ~10 error.

The empty ones are not defects — `/datasets/NONBM`, `/datasets/WATL`,
`/datasets/YAFM` and six others genuinely have no data in the default two-day
window. That is a fact about the data, not the endpoint. It matters only
because a naïve reading of "HTTP 200" would count them as working reads.

The two redirects are the specification documenting paths the provider has
since moved:

```text
GET /generation/outturn/FUELINSTHHCUR  301 →  /generation/outturn/current
GET /demand/summary                    301 →  /demand/outturn/summary
```

Both are marked deprecated in the spec. The client does not follow redirects by
design, so these record as 301 rather than silently succeeding — which is the
correct behaviour for an instrument.

---

## 5. The 59 parameter-blocked Elexon operations split in two

| | n | what it means |
|---|---|---|
| **the specification supplies a value we ignore** | **55** | a laboratory limitation |
| the specification supplies nothing | 4 | a property of the documentation |

Elexon declares an `example` on almost every required parameter:

```yaml
bmUnit            example: 'T_MILWW-1'      The BM Unit to query.
settlementDate    example: '2023-01-24'     format: date
settlementPeriod  example: 39               an integer from 1-50 inclusive
snapshotAt        example: '2022-08-23T00:00Z'
bidOffer          example: 'bid'            (path)
```

**`lab.bench.plan` never reads `example`.** It uses spec `default`, `bench.yaml`,
the endpoint file, then the caller — and falls through to
`missing_required_parameter` when a spec example was sitting right there.

12 of the 55 were probed using their own documented examples: **11 returned 200**,
1 returned 400. So most of these 55 are reachable today with values the
provider itself published.

Two cautions before treating that as a free 55:

- 3 of the 11 successes returned an **empty payload**. A 2023 example date
  against a live API answers correctly and returns nothing. A documented
  example is a *syntactically* valid value, not a value with data behind it.
- the one 400 is a real cross-parameter constraint (§6.2).

**The 4 the specification genuinely cannot fill:**

```text
GET /forecast/demand/weekly/evolution     forecastYear, forecastWeek   (integer, no example)
GET /forecast/margin/weekly/evolution     year, week                   (integer, no example)
GET /forecast/surplus/weekly/evolution    year, week                   (integer, no example)
GET /remit/{messageId}                    messageId                    (no example)
```

The three `year`/`week` pairs are derivable from a calendar and would be
deterministic. `messageId` is not: it is an opaque identifier that can only
come from a prior `GET /remit` response — so it is **dependency-blocked**, not
parameter-blocked, and the audit's classifier had it wrong.

---

## 6. Defects this audit found

### 6.1 The planner sends unpaired date windows — 14 endpoints

`resolve_window` matches parameter names against a fixed vocabulary. When
neither bound matches, it falls through to sending **only the first date
parameter**, producing a lower bound with no upper bound. Elexon rejects that:

```text
GET /datasets/FREQ?measurementDateTimeFrom=2026-08-11T00:00:00Z
400  "The MeasurementDateTimeTo field must be set if the
      MeasurementDateTimeFrom field is set"
```

Names the planner does not recognise, and the count of endpoints affected:

```text
submissionDateTimeTo 4 · toDate 3 · snapshotAt 2 · measurementDateTimeTo 2
startTime 1 · eventStart 1 · opendata 1 · operatorid 1
```

14 endpoints declare ≥2 date parameters and receive only one. Sending an
unpaired bound is worse than sending none: it turns a well-formed request into
a 400 that looks like an endpoint problem.

Note also `opendata` and `operatorid` (Open Charge Map) appearing in a list of
*date* parameters at all — the name heuristic nominated them, which is exactly
why heuristic nominations are labelled and are not permitted to act by default.

### 6.2 Documented examples can be mutually invalid

```text
GET /balancing/dynamic/rates?bmUnit=DRAXX-1&snapshotAt=2022-09-01T00:00Z&until=2026-08-11T00:00:00Z
400  "The date range between SnapshotAt and Until inclusive must not exceed 31 days"
```

The `snapshotAt` value is the specification's own example; `until` came from
the planner's live window. Each is individually valid and the combination is
not. This is the same class as the Open-Meteo `forecast_days` /
`start_date` exclusion in Findings 0005 §3.1 — a cross-parameter constraint
OpenAPI cannot express — and it is now the second instance in the corpus.

### 6.3 SMARD `table_data` is documented and does not answer

```text
GET /table_data/{filter}/{region}/{filterCopy}_{regionCopy}_quarterhour_{timestamp}.json
```

With the dependency satisfied — a timestamp taken from the index endpoint,
including an index queried at `quarterhour` resolution — this returns **404 for
every combination tried** (filters 1223, 122, 4359 × regions DE, 50Hertz; both
hourly and quarterhour indices, which return identical timestamp arrays).

Its sibling `chart_data/…{timestamp}.json` returns 200 with the same inputs, so
the dependency mechanism works. `table_data` is classified **unresolved**: the
specification documents it, the laboratory can address it, and the provider
does not answer. Why is not established, and this audit does not guess.

---

## 7. Dependency-blocked, precisely

Only one class of true cross-endpoint dependency exists in the corpus:

| endpoint | needs | source | verified |
|---|---|---|---|
| SMARD `chart_data/…{timestamp}.json` | `timestamp` | index endpoint's `timestamps[]` | **yes** — 200, 3,848 B |
| SMARD `table_data/…{timestamp}.json` | `timestamp` | index endpoint's `timestamps[]` | dependency met, still 404 (§6.3) |
| Elexon `GET /remit/{messageId}` | `messageId` | `GET /remit` response | not tested |

Elexon's `/remit` list endpoint is executable and returned 4,618 B, so the
dependency is satisfiable. It was misfiled as parameter-blocked by the
classifier and is corrected here.

---

## 8. Corrected surface

| API | documented | acquired | imported | **returns data today** | recoverable without new sources |
|---|---|---|---|---|---|
| Elexon | 318 | 318 | 318 | **~192** (74% of 259, sampled) | +~50 via spec `example` values, +14 via the window fix |
| Open-Meteo | 9 | 1 | 1 | **1** | +8 by acquiring the other specifications |
| Open Charge Map | 6 | 6 | 6 | **0** | 3 with a real `OCM_API_KEY`; 3 POST remain policy-refused |
| SMARD | 3 | 3 | 3 | **2** (1 direct + 1 via dependency) | 0 — `table_data` is unexplained |
| **Total** | **336** | **328** | **328** | **~195** | **~+72** |

**~58% of the documented surface returns data today. About 72 more operations
are reachable without acquiring anything new** — most of them blocked by the
planner ignoring values the provider already published.

---

## 9. What this says about the next step

Ranked by operations recovered per unit of work, and stated as observations
rather than as a plan:

1. **Use `example` as a planner fallback.** ~55 Elexon operations, one
   precedence rule. It must rank *below* `bench.yaml` and the endpoint file and
   be recorded with basis `spec`, because a published example is a documented
   value and not an operator's choice — and §5 shows it is not always a value
   with data behind it.
2. **Pair date windows properly, or send neither bound.** 14 operations. An
   unpaired bound is strictly worse than no filter.
3. **Acquire Open-Meteo's other eight specifications.** 8 operations, four
   lines of configuration.
4. **Decide what `auth.required` means for Open Charge Map.** Today it makes
   the planner claim three endpoints are executable that provably are not.

None of these needs a Knowledge Model change, and none of them is implemented
here.
