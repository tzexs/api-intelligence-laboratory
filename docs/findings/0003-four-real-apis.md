# Findings 0003 — Four structurally different APIs against an unmodified laboratory

**Added to runtime:** SMARD, Open-Meteo, Open Charge Map, Elexon
**Baseline:** GitHub, PokéAPI, mock_provider ([Development Corpus v0.1](../corpus/development-v0.1.md), frozen and unchanged — all 118 tests still pass)
**Date:** 2026-08-12

**No laboratory code was changed to accommodate any of these APIs.** The only
edits were corpus configuration: adding `collections`, raising request budgets,
and correcting one Elexon date window that returned no rows. Every collision
below is recorded as it happened.

---

## 1. Experiments executed

| API | Requests | X-01 pagination | X-02 watermark | X-03 representation |
|---|---:|---|---|---|
| SMARD | 3 | completed | completed (negative) | completed |
| Open-Meteo | 3 | completed | **inconclusive** | completed |
| Elexon | 3 + 3 | completed ×2 | completed (negative) | completed |
| Open Charge Map | 2 | **inconclusive** | **inconclusive** | completed |

Elexon ran twice: the first window (`2026-08-01`) returned `{"data":[]}`, the
second (`2025-08-01`) returned 48 records. Both runs are retained. That turned
out to matter — see §4.2.

All requests, response headers, bodies and timings are in `runs/<api>/<run-id>/`.

---

## 2. Results per API

### 2.1 SMARD — the record model bends without breaking

Response: `{"timestamps": [1735689600000, … 607 integers]}`.

Two components of the same laboratory disagreed about what they had just seen:

```text
X-01 (pagination)     : "distinct records=607"
response extractor    : $.timestamps[]  field.type = integer
                        "observed types {'integer': 607} over 607 occurrence(s)"
```

X-01 counted 607 *records*. The shape extractor recorded 1 *field* with 607
values. Both are defensible; they cannot both be the basis of an ingestion plan.
Nothing detected the disagreement, because the two never compare notes.

The epoch-millisecond timestamps were typed `integer`, exactly as
`detect_type` is written to do — it refuses to treat integers as timestamps
because a plausible epoch integer is far more often an id or a count. That rule
is right in general and wrong here, and **SMARD's only time axis is therefore
invisible to the laboratory as a time axis.**

Gates: `full_load` 3/5 (missing FL-2, FL-4), `incremental_sync` 0/6.

### 2.2 Open-Meteo — a full response read as an empty collection

The most serious result of the four.

```text
X-01 : "distinct records=0 … empty page observed at position 1"
X-02 : "collection returned zero records"  → inconclusive
```

The API returned a complete, valid 4,296-byte forecast. `find_records` looks for
arrays at the top level of the body; Open-Meteo's arrays are nested one level
down inside `hourly`, so it found none and returned zero records. The laboratory
then narrated a coherent, entirely fictional story about an empty final page.

**It did not crash, and it did not warn.** It produced a plausible wrong answer,
which is the failure mode that matters.

The nuance is worth keeping: the *shape* extractor handled the columnar response
correctly, recording 15 field subjects including `$.hourly.time[]` and
`$.hourly.temperature_2m[]` as parallel arrays. The collision is localised to
`find_records` and everything that depends on the concept of a record — not to
the claim model.

Gates: `full_load` 4/5 (missing only FL-4), which is *more* than SMARD scored,
on a run where the laboratory saw no data at all.

### 2.3 Elexon — the scale test did not produce the predicted problem

Instruction 9 asked whether a large specification produces different problems.
It produced a different one than expected.

| | Spec bytes | Operations | Static claims | Extract time | Claims/operation |
|---|---:|---:|---:|---:|---:|
| Elexon | 1,450,500 | 318 | 10,094 | 0.46 s | **32** |
| Open-Meteo | 136,988 | **1** | 2,556 | 0.37 s | **2,556** |

**Operation count was not the scale problem.** 318 operations parsed in under
half a second. The density problem came from the *single-endpoint* weather API,
whose one operation carries ~60 forecast variables across eight response
sections.

Claim volume tracks schema breadth, not surface area. Any capacity planning
based on "number of endpoints" would have been wrong by two orders of magnitude
in the wrong direction.

Two operations were skipped for having no JSON success schema, and reported.

Runtime found proper records at `$.data[]` with `publishTime`, `settlementDate`,
`settlementPeriod`, `startTime`. Gates: `full_load` 2/5 (missing FL-2, FL-3,
FL-4).

### 2.4 Open Charge Map — access blocked, and the blockage produced no knowledge

```text
GET https://api.openchargemap.io/v3/poi?countrycode=DE&maxresults=5
→ HTTP 403, content-type text/plain
  "You must specify an API key using the key query parameter or x-api-key header."
```

Two requests, both 403. Then:

```text
claims for open_charge_map : 696
claims with runtime evidence : 0
```

**A definitive runtime observation produced zero knowledge.** The interaction is
preserved in `runs/`, but nothing entered the claim store — not
`operation.reachable = false`, not the error taxonomy, not the fact that the
provider states its auth requirement in plain text on a 403.

The laboratory therefore holds 696 documented claims about Open Charge Map and
has no way to express that it could not reach it. "Blocked" and "never tried"
are indistinguishable in the knowledge store.

This is the **same structural gap as Findings 0001 §5.2** — the model can only
accumulate support, never record a negative — now confirmed in a second,
independent place. It is no longer a one-off observation about X-02.

---

## 3. Access blockers

**Open Charge Map — blocked, resolvable.**
Requires a free API key. The provider's own 403 states the two accepted
placements: `?key=<KEY>` or the `X-API-Key` header. The corpus entry is already
configured for the query-parameter form and reads `OCM_API_KEY` from the
environment; nothing else is needed. Until that variable is set, `full_load` is
0/5 and no runtime claim about OCM is possible.

**ENTSO-E — blocked, not onboarded.**
Requires account registration for a security token, and its documentation PDF
could not be retrieved by a plain HTTP client (Findings 0002 §1).

**OCPP — blocked by design.**
Specification behind registration; also not an HTTP API.

No blocker was worked around. None should be, without a decision.

---

## 4. Contradictions recorded

### 4.1 Open-Meteo: runtime more specific than the specification

```text
field.type on $.hourly.time[]
  specified : string        (openapi 3.1.0, items type string)
  observed  : timestamp     (parsed as ISO-8601 in every sample)
```

Flagged as a contradiction. It arguably is not one — a date-time *is* a string,
and the spec is not wrong, merely less specific. **The model has no way to say
"compatible but narrower".** This is a false positive produced by the
contradiction machinery, and the first one the corpus has produced.

### 4.2 Elexon: two runs of the same experiment disagreed with each other

```text
collection.pagination_style on GET /datasets/NONBM
  observed (run 005301, 0 records)  : none
  observed (run 005356, 48 records) : unknown
  inferred (parameter names)        : cursor
  → DISPUTED, no value accepted
```

The only difference between the two runs was the date window. With zero records,
X-01 concluded "everything fits in one page, therefore no pagination". With 48
records and no page-size parameter to probe, it concluded "cannot tell".

Discovery 01 §43 Risk 3 — *a single runtime observation is contextual, and may
depend on dataset size* — demonstrated on a real API, unprompted, by accident.

The resolver handled it correctly: two observations of equal authority, tie not
broken, no value accepted. The `cursor` nomination from the parameter-name
heuristic (it matched Elexon's `before` parameter) sat at authority 0 and
correctly influenced nothing.

### 4.3 Open Charge Map: three security schemes, no answer

```text
auth.scheme_required        : DISPUTED — apiKey (query), apiKey (header), http/bearer
auth.credential_location    : DISPUTED — query:key, header:Authorization
```

The specification declares three security schemes. The model declined to pick
one. That is the right answer: the spec genuinely does not say which is
required, and the 403 body says two of them are acceptable.

### 4.4 Elexon: declared nullability contradicted again

`$.data[].dataset` — specification says nullable, 48 observed records say never
null. Same pattern as GitHub's 8% nullability error rate in Findings 0001 §3.

---

## 5. Hypotheses confirmed

**Capability-specific trust (DC-04) holds at seven APIs.** Still the strongest
result in the laboratory. `full_load` and `incremental_sync` continue to give
different answers for the same API from the same claim set.

**`DL-1` is human-only: now 7/7.** Not one of the four documents a deletion
mechanism, and no read-only experiment can settle it. Up from 3/3 in Findings
0001, and the sample is now behaviourally diverse rather than hand-picked.

**The resolver refuses to guess, repeatedly and correctly.** Three independent
disputes (§4.2, §4.3) all resolved to "no accepted value" rather than a
tiebreak. This was designed for constructed cases; it now works on unconstructed
ones.

**Non-authoritative evidence stayed non-authoritative.** The `cursor` nomination
for Elexon was wrong, and cost nothing.

**Static extraction remains deterministic at scale.** 10,094 claims from a
1.45 MB specification, rebuilt identically, in under half a second.

---

## 6. Hypotheses weakened or falsified

### 6.1 FALSIFIED — "the pagination mechanism is always discoverable at runtime"

Findings 0001 §1 reported `FL-2` blocked **0/3** and drew the conclusion that
"the mechanical half of an ingestion plan is automatable". At seven APIs:

```text
FL-2 blocked: 3/7 (43%)   — SMARD, Elexon, Open Charge Map
```

That conclusion was an artefact of a corpus in which all three members happened
to paginate. Two of the new APIs have no pagination and no page-size parameter,
so the framework cannot distinguish "no pagination" from "pagination not
triggered" — and correctly says `unknown`.

**This is the clean falsification the last round asked for, and it came from the
first corpus expansion.**

### 6.2 FALSIFIED — "a record is an object in a list"

Never stated as a hypothesis, which is exactly why it was dangerous. Three of
seven APIs now break it: Open-Meteo (columnar), SMARD (positional/scalar array),
and any single-object response. `find_records`, `record_key`, duplicate
detection and identifier logic all rest on it.

### 6.3 WEAKENED — "runtime observation outranks documentation"

§4.1 is the first case where the specification and the observation were both
correct and the model called it a contradiction. The authority table assumes
disagreement means one side is wrong.

### 6.4 WEAKENED — full-load readiness tracks understanding

Open-Meteo scored `full_load` **4/5** on a run in which the laboratory read zero
records. SMARD, which was read correctly, scored 3/5. The gate score moved in
the wrong direction relative to how well the API was actually understood,
because most `FL-*` requirements are satisfiable without ever identifying a
record.

---

## 7. New limitations discovered

| # | Limitation | Evidence |
|---|---|---|
| L1 | **A failed request produces no claim.** 403 → 0 runtime claims; "blocked" is indistinguishable from "untested" | OCM §2.4 |
| L2 | **Nested record arrays are invisible.** `find_records` inspects only the top level | Open-Meteo §2.2 |
| L3 | **The laboratory internally disagrees about what a record is.** X-01 and the shape extractor gave different answers for the same body | SMARD §2.1 |
| L4 | **Epoch-integer timestamps are unrepresentable as time.** Deliberate rule, wrong for this API, no evidence in-band to distinguish the cases | SMARD §2.1 |
| L5 | **"Compatible but narrower" is not expressible**, so it is reported as a contradiction | Open-Meteo §4.1 |
| L6 | **Runtime conclusions are not tagged with the conditions that produced them.** Two runs disagreed and neither records the data volume that caused it | Elexon §4.2 |
| L7 | **Claim volume is driven by schema breadth, not operation count** — 2,556 claims from one endpoint | §2.3 |
| L8 | **A collection whose URL depends on a prior response cannot be configured.** SMARD's series endpoint embeds a timestamp only obtainable from the index | SMARD, Findings 0002 §3.3 |

L1 and L5 are both instances of the same missing capability already identified
in Findings 0001 §5.2: **the model can record that something is supported, and
cannot record that something is false, blocked, or merely narrower.**

---

## 8. Corpus-wide comparison

| API | Claims | Runtime | Static:runtime | Contradictions | full_load |
|---|---:|---:|---:|---:|---|
| Elexon | 10,127 | 33 | **306 : 1** | 3 | 2/5 |
| GitHub | 2,432 | 302 | 7 : 1 | 17 | 4/5 |
| Open-Meteo | 2,592 | 36 | 71 : 1 | 1 | 4/5 |
| Open Charge Map | 696 | **0** | **∞** | 2 | 0/5 |
| mock_provider | 107 | 49 | 1.2 : 1 | 3 | **5/5 READY** |
| SMARD | 54 | 9 | 5 : 1 | 0 | 3/5 |
| PokéAPI | 26 | 23 | **0.13 : 1** | 0 | 3/5 |

The static-to-runtime ratio spans **four orders of magnitude**, and it is
inversely related to usefulness. PokéAPI, with three static claims, is better
understood than Elexon with ten thousand. Findings 0001 §2 argued that volume of
static knowledge is not value; this is the same finding at 40× the spread.

Block rates across seven APIs, against three from Findings 0001:

| Req | 3 APIs | 7 APIs | Movement |
|---|---|---|---|
| DL-1 | 100% | **100%** | holds |
| IN-3 | 67% | 86% | strengthened |
| IN-6 | 67% | 86% | strengthened |
| FL-4 | 33% | 71% | strengthened |
| IN-1/2/4/5 | 33% | 71% | strengthened |
| FL-3 | 67% | 57% | ~ |
| **FL-2** | **0%** | **43%** | **falsified** |
| **FL-1** | **0%** | **14%** | weakened (OCM 403) |
| FL-5 | 0% | 14% | weakened |

---

## 9. Which conclusions are actually supported by runtime

Being strict, because most are not.

**Supported by runtime evidence:**
- Elexon returns records at `$.data[]` with the fields listed in §2.3, for the
  window queried. *(48 records, one window, one day.)*
- SMARD's index returns 607 integer timestamps and no other field.
- Open-Meteo's `hourly.time` values parse as ISO-8601 timestamps despite the
  specification typing them `string`.
- Open Charge Map returns 403 with a `text/plain` body to an unauthenticated
  request. *(Recorded in `runs/` — but, per L1, not as a claim.)*
- Neither SMARD, Elexon nor Open-Meteo emitted any pagination pointer in the
  responses observed.

**NOT supported, despite appearing in the store:**
- Everything about Open Charge Map. All 696 claims are documentary.
- "Elexon has no pagination." Two runs disagree; the resolver correctly accepts
  no value.
- "Open-Meteo's collection is empty." An artefact of L2, not an observation.
- "SMARD has 607 records." An artefact of L3.
- Any nullability conclusion drawn from a single window of data.

**The honest summary:** of the four APIs onboarded, one produced no runtime
knowledge at all (blocked), one produced a confidently wrong reading, one
produced a reading that two of our own components disagree about, and one
produced valid records plus a self-contradiction across runs.

That is a better outcome than four clean integrations. Four green ticks would
have told us only that we had picked four APIs shaped like the three we already
had.

---

## 10. Not done here

No abstraction is proposed, no predicate added, no Knowledge Model change, and
none of L1–L8 is fixed. Several of them clearly want a decision — particularly
L1/L5 (recording negatives) and L2/L3 (what a record is) — and those decisions
belong to the next discussion, with this evidence in hand.
