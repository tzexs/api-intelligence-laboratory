# Findings 0004 — Checkpoint after C1a, C4a and C3d

**Baselines:** v0.2 (before) → v0.3 (after). v0.1 untouched.
**Suite:** 139 tests, lint clean, store integrity ok, all four baseline layers match v0.3.
**Not done:** C2. No Knowledge Model change. No new predicate.

Three changes landed, in the approved order, after the derived-view baseline was
put in place:

| | Change | Kind |
|---|---|---|
| C1a | Failed attempts reach the response extractor | plumbing defect |
| C4a | No pagination conclusion from an insufficient sample | belief rule, more conservative |
| C3d | `null` is an absence, not a rival type | resolution rule |

---

## 1. The mechanism justified itself immediately

C3d changed **zero claims** and moved six conclusions. Under the old lock,
`claim_set_sha256` was untouched and the entire suite passed green.

The new baseline caught it, isolated to a single layer and a single API:

```text
$ lab baseline check
  github            CHANGED: resolution
  (six others ok)

$ lab baseline diff
  github  resolution  changed  6
  github  resolution  removed  6
```

Every one of the twelve rows was a `field.type` group on GitHub. Nothing else in
the corpus moved. That is exactly the failure mode Proposal 0002 §5.3 predicted,
observed on the first rule change after the mechanism existed.

---

## 2. What the numbers did

### Per API

| API | claims | runtime claims | resolutions | contradictions | full_load |
|---|---|---|---|---|---|
| elexon | 10,127 → **10,121** | 33 → **27** | 10,107 → 10,104 | 3 → **1** | 2/5 → **3/5** |
| github | 2,432 → 2,432 | 302 → 302 | 2,216 → **2,210** | 17 → **11** | 4/5 → 4/5 |
| mock_provider | 107 → **108** | 49 → **50** | 78 → 79 | 3 → 3 | 5/5 READY |
| open_charge_map | 696 → **698** | **0 → 2** | 695 → 697 | 2 → 2 | 0/5 → 0/5 |
| open_meteo | 2,592 → 2,592 | 36 → 36 | 2,563 → 2,563 | 1 → 1 | 4/5 → **3/5** |
| pokeapi | 26 → 26 | 23 → 23 | 25 → 25 | 0 → 0 | 3/5 → 3/5 |
| smard | 54 → 54 | 9 → 9 | 50 → 50 | 0 → 0 | 3/5 → 3/5 |

**Corpus contradictions: 26 → 18.**

### Requirement block rates, seven APIs

| Req | before | after | |
|---|---|---|---|
| DL-1 | 7/7 | 7/7 | unchanged |
| IN-3, IN-6 | 6/7 | 6/7 | unchanged |
| FL-4, IN-1, IN-2, IN-4, IN-5 | 5/7 | 5/7 | unchanged |
| **FL-2** | 3/7 (43%) | **4/7 (57%)** | Open-Meteo joined |
| **FL-3** | 4/7 (57%) | **3/7 (43%)** | Elexon left — see §4 |
| FL-1, FL-5 | 1/7 | 1/7 | unchanged |

---

## 3. Which conclusions changed, and why

### 3.1 Corrections of behaviour — the laboratory was stating something false

**Open Charge Map now records that it is locked out.** C1a.
Before: 696 claims, **zero** with runtime evidence, after two definitive 403s.
After:

```text
operation.reachable = False
error.taxonomy      = {status: 403, structured: false, retry_after_present: false}
```

`FL-1` moved from `no_claim` to `value_mismatch: operation.reachable resolved to
False`. "Blocked" and "never tried" are no longer the same thing in the store.
No vocabulary was needed — the words already existed, the evidence simply never
arrived.

**Open-Meteo no longer claims it does not paginate.** C4a.
Before: `pagination_style = none`, concluded from a response in which the
laboratory read zero records and never sent a page-size parameter. After:
`unknown`, with the reason recorded. `full_load` correctly fell from 4/5 to 3/5.

**Elexon's self-contradiction is gone.** C4a + re-derivation.
Two runs of the same experiment had disagreed — `none` from an empty date
window, `unknown` from a populated one. Under the new guard both readings become
`unknown`, and the dispute cannot recur. Contradictions 3 → 1.

**The mock provider's invalid-cursor 400 is now evidence.** C1a.
It had been discarded on every run since the probe was written. +1 claim.

### 3.2 Effects of the new resolution alone — no claim changed

**GitHub: 17 → 11 contradictions.** C3d.
All six removed were `field.type` pairs of the shape `['null', <type>]`:

```text
$[].assignee                    null vs object
$[].milestone                   null vs object
$[].pinned_comment              null vs object
$[].performed_via_github_app    null vs object
$[].type                        null vs object
$[].pull_request.merged_at      null vs timestamp
```

`ObservedShape.observed_type` returns `null` only when *every* sampled value was
null, which says nothing about the field's type. The nullability is separately
recorded by `field.nullable`, so nothing was lost — and the six specifications
were never wrong.

**Findings 0001 §3 must be revised.** It published:

> `field.type` — static carried 938, contradicted 6 (**0.6%**)
> "Declared types are reliable — wrong 0.6% of the time."

The correct figure is **0 contradicted (0%)**. The entire measured error rate
was an artefact of counting an absence as a disagreement. The finding's *point*
survives and gets sharper: declared types were right every time, while declared
nullability was wrong 8% of the time — a contrast of 0% against 8%, not 0.6%
against 8%.

**Findings 0001 §0** — corpus contradictions **20 → 14**.
**Findings 0003 §8** — corpus contradictions **26 → 18**.

### 3.3 Artifacts of re-derivation — improvements that are not fixes

Stated separately because they would otherwise be mistaken for progress.

**Elexon `full_load` 2/5 → 3/5 is mostly not a fix.** `FL-3` became satisfied
because the store now holds one Elexon run instead of two. The two runs had
emitted *different* termination strings — the empty window added "empty page
observed at position 1" — which had disputed `pagination_termination` and
blocked the gate. Discarding the stale run removed the dispute. A rule got
better and a gate improved, but not for the same reason.

**Elexon claims 10,127 → 10,121 and runtime 33 → 27** are the same effect: one
fewer run in the store, not better extraction.

### 3.4 Why five stores were re-derived, and what it cost

The claim store is append-only and **there is no way to retract a claim**. Left
alone, the claims produced by the old rules would have stayed and disputed with
the corrected ones — Open-Meteo would hold both `none` and `unknown` forever,
and the fix would have made the view worse.

So five stores were rebuilt from immutable inputs: `mock_provider`,
`open_charge_map`, `smard`, `elexon`, `open_meteo`. GitHub and PokéAPI were left
untouched, having been verified beforehand to have no failed interactions and no
pointer-less pagination — C1a and C4a cannot reach them. All original `runs/`
directories are intact.

**This is the first time the deferred refutation gap (L1b) forced an operational
choice.** Because a claim made by a defective rule cannot be marked superseded,
the only way to remove it is to rebuild the store that contains it. That cost is
now demonstrated rather than hypothesised, and it is an argument for deciding
L1b sooner than the trip-wire in Proposal 0002 §6 would trigger.

---

## 4. Conclusions that still have no evidence

Unchanged by this work, and worth restating so the improved numbers do not
suggest otherwise.

- **Everything about Open Charge Map's data.** We now know it is unreachable
  without a key. We know nothing about its records, pagination, or timestamps.
  All 698 claims minus 2 remain documentary.
- **Open-Meteo's records.** Still read as zero. `find_records` looks only at the
  top level, and its arrays are nested one level down. That is L2, and C2 was
  not implemented.
- **SMARD's "607 records".** X-01 and the shape extractor still disagree about
  what a record is (L3). Untouched.
- **Whether Elexon paginates.** Now honestly `unknown` rather than falsely
  `none`. That is an improvement in honesty, not in knowledge.
- **`DL-1` at 7/7 and `IN-3` at 6/7.** No change. The two hardest requirements
  were not addressed by any of these three steps.

And one criticism from Findings 0003 §6.4 is only half-answered: gate scores
still track understanding poorly. Open-Meteo fell from 4/5 to 3/5, but it still
scores 3/5 on a collection the laboratory cannot read at all.

---

## 5. Baseline record

| Version | Contents | Status |
|---|---|---|
| v0.1 | Claim digests, 3 APIs, milestone 1 | preserved, untouched |
| v0.2 | Four layers, 7 APIs, before these changes | preserved |
| v0.3 | Four layers, 7 APIs, after these changes | **current** |

`docs/corpus/baselines/v0.3/NOTES.md` records what moved. Every finding
document from here on should state the baseline it was derived from; Findings
0001 and 0003 predate the mechanism and are corrected in §3.2 above rather than
rewritten.

---

## 6. Stopping here

C2 is not implemented, as instructed. The next decision is whether to proceed to
it, and — on the evidence in §3.4 — whether L1b should be reconsidered first.
