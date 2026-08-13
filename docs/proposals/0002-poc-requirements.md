# Proposal 0002 — What the PoC must let an engineer do

**Input:** [Findings 0003](../findings/0003-four-real-apis.md), limitations L1–L8
**Status:** requirements analysis. No fixes implemented, no Knowledge Model
change proposed.
**Framing:** capabilities an engineer needs in practice, not data structures.

---

## 0. The single observation that organises all eight

Re-reading Findings 0003, the eight limitations are not eight independent
defects. Every one of them is an instance of the same thing:

> **The laboratory makes interpretive decisions invisibly and unilaterally, and
> the engineer has no seam at which to see or contest them before they become
> conclusions.**

Not one of the four APIs made the laboratory crash. It decided where the records
were, what a type meant, whether a sample was sufficient, and whether a failure
counted — silently, in each case — and then narrated a coherent story on top of
the decision. Open-Meteo's "empty collection" reads exactly like a real finding.

A tool that is wrong loudly is usable. This one is wrong quietly.

So the PoC's central requirement is not any individual fix. It is that **every
interpretive decision becomes visible, attributable and overridable**, and that
the laboratory can record when it did *not* conclude something.

---

## 1. The engineer's loop the PoC must support

Concretely, sitting down with an unfamiliar API, an engineer needs to:

1. **Point** the lab at it and get a first read.
2. **See what the lab decided** — not just what it concluded. Where does it think
   the records are? Why did it pick that? What did it skip?
3. **Disagree** with any of those decisions, in configuration, without touching
   lab code.
4. **Re-run** and see what moved.
5. **Know which conclusions are load-bearing** and which are artefacts of a
   decision they just contested.
6. **Explain** any conclusion to someone else, from stored evidence.
7. **Hand off** cleanly: what is unknown, what needs a human, what needs
   credentials.

Steps 2, 3 and 5 do not exist today. That is the gap.

---

## 2. Capabilities

### C1 — Record the outcome of an attempt, not only its successes
*Covers L1. Also Findings 0001 §5.2.*

**Missing capability.** The engineer cannot distinguish, from the knowledge
store, between "we never tried", "we tried and it failed", "we are locked out",
and "we tried and the hypothesis is false".

**Evidence.** Open Charge Map: 696 claims, **zero** with runtime evidence, after
two definitive 403 responses carrying an explicit provider message.

**But the diagnosis in Findings 0003 was too pessimistic**, and checking it
changed the recommendation. Feeding those same recorded 403 interactions
directly to the existing response extractor produces:

```text
operation.reachable = False    "HTTP 403 from https://api.openchargemap.io/v3/poi?…"
error.taxonomy      = {status: 403, structured: false, retry_after_present: false}
```

The vocabulary already expresses both. The knowledge was lost purely because
`PaginationContract._conclude` returns early when no page was read, so the failed
interactions never reach the extractor. **L1 splits in two:**

- **L1a — a plumbing defect.** Expressible knowledge is discarded on the failure
  path. No model change required.
- **L1b — a real model gap.** Refuting a *non-boolean* predicate has no form:
  there is no way to say "`updated_at` was demonstrated NOT to be a modification
  time". `operation.reachable` can be false because it is a boolean;
  `field.semantic_role` cannot.

**Expected behavior.** `lab gates open_charge_map` should report
`FL-1 unsatisfied: operation.reachable = false (HTTP 403, credentials absent)` —
not `no_claim`. The report should carry an "attempted and failed" section. An
engineer should never have to open `runs/` to discover that the lab was locked
out.

**Implementation alternatives.**

| | Approach | Model change | Notes |
|---|---|---|---|
| **a** | Route failed/empty interactions to the extractor on every exit path | none | Fixes L1a entirely. Small and mechanical |
| b | Separate attempt log in `runs/`, read by gates alongside claims | none | Also covers "never tried"; but creates a second source of truth the resolver cannot see |
| c | Polarity or `refuted` flag on Claim | **yes — deferred** | The only thing that solves L1b |

**Recommendation.** (a) now, unconditionally — it is a defect, not a design
question. (b) is worth considering for "never tried". (c) is the deferred
decision, and it is *narrower* than Findings 0003 implied: only non-boolean
predicates need it.

---

### C2 — Show, and let the engineer override, where the records are
*Covers L2, L3, and part of L8.*

**Missing capability.** "Where are the records" is the most consequential
decision the lab makes, and it is made by an unnamed heuristic inside
`find_records`, which a second component (`ObservedShape`) does not consult.

**Evidence.**
- Open-Meteo: a valid 4,296-byte forecast read as **0 records**, because its
  arrays sit one level below the top of the body.
- SMARD: 607 integers counted as **607 records** by X-01, while the shape
  extractor recorded the same bytes as **one field with 607 values**.
- The two components have never agreed and nothing notices.

**Expected behavior.**

1. The record locator is reported as an explicit decision with its basis:
   `records at $.data[] (heuristic: longest array of objects, 48 elements)`.
2. The engineer can pin it in `api.yaml`: `record_path: "$.hourly"`, or declare
   a shape the heuristic cannot express — `columnar`, `positional`, `single`,
   `none`.
3. **The lab validates the pin and reports disagreement** rather than obeying
   silently. A pin is a hypothesis, not an instruction.
4. Every component uses the same locator, so L3 becomes structurally impossible.
5. When no locator can be found, that is an explicit open question — never
   "0 records".

**Implementation alternatives.**

| | Approach | Model change | Notes |
|---|---|---|---|
| **a** | `record_path` + `record_shape` in `CollectionSpec`; lab reports agreement/disagreement | none | Cheapest. Tension with the "config carries inputs, not conclusions" rule — resolved by treating the pin as a *tested hypothesis* |
| **b** | X-01 discovers it once; runner passes it to every later probe via `ExperimentContext` | none | Fixes L3 within a run; nothing persists across runs |
| c | Store it as a `collection.record_path` claim | **yes — vocabulary addition** | Cleanest and queryable; deferred |
| d | Make record shape a first-class taxonomy (list / columnar / positional / single) with a detector per shape | none, but large | The honest fix; probably where this ends up, but too big for a PoC first cut |

**Recommendation.** (a) + (b) together. That gives the engineer a seam, gives the
lab a way to disagree with the engineer, and eliminates the internal
inconsistency — all without touching the model.

**This is the highest-value capability in the list:** it alone would have caught
two of the four APIs.

---

### C3 — Let the engineer propose a semantic reading and have the lab test it
*Covers L4 and L5.*

**Missing capability.** Where the data is genuinely ambiguous, the lab decides
alone and the engineer cannot supply a hypothesis that gets *tested*.

**Evidence.**
- SMARD: epoch-millisecond timestamps typed `integer`, because `detect_type`
  refuses to read integers as time — a rule that is right in general and wrong
  here. SMARD's only time axis is invisible as time.
- Open-Meteo: spec says `string`, runtime says `timestamp`, flagged as a
  contradiction. Both are correct; one is narrower. The model has no way to say
  "compatible but more specific", so it manufactured a conflict.

**Expected behavior.** The engineer writes a hypothesis — "`$.timestamps[]` is
epoch milliseconds" — and the lab treats it exactly as the mission's AI pipeline
prescribes: *hypothesis → validation → evidence*. It runs a check that could
falsify it (are values in a plausible instant range? monotonic? does the implied
spacing match the documented `hour` resolution?) and reports the outcome. It
never silently adopts the hypothesis.

For L5, the resolver should recognise that `timestamp` refines `string` and
report *refinement*, not contradiction.

**Implementation alternatives.**

| | Approach | Model change | Notes |
|---|---|---|---|
| a | Engineer hypotheses via the existing `statements.yaml` | none | Works mechanically today, but produces an unresolved contradiction with the observation and no validation |
| b | Interpretation hint in config that changes how `detect_type` reads a path | none | **Rejected** — silently alters an observation, which is the failure mode we are trying to remove |
| **c** | A new experiment (X-04, "candidate encoding") that consumes engineer hypotheses and tests them, emitting `EXPERIMENTAL` evidence | none | Additive, keeps the epistemics intact, reuses the existing experiment protocol |
| **d** | Per-predicate subsumption rules in the resolver (`string ⊃ timestamp`) | none | Resolution logic is exactly where per-predicate rules already live. Fixes L5 alone |

**Recommendation.** (c) for L4 and (d) for L5. Both are additive.

---

### C4 — Refuse to conclude from a sample that cannot support the conclusion
*Covers L6.*

**Missing capability.** A runtime conclusion carries no record of the sample
that produced it, and experiments will conclude from samples that cannot
distinguish the alternatives.

**Evidence.** Elexon, two runs of the same experiment on the same endpoint:

```text
run 005301 (0 records)  → pagination_style = none
run 005356 (48 records) → pagination_style = unknown
```

The only difference was the date window. The resolver correctly refused to break
the tie — but the dispute should never have existed.

**The sharper reading:** this is less "conclusions lack context" than
"**the first run concluded from an insufficient sample**". With zero records and
no page-size parameter, "everything fits in one page" is not an observation, it
is an absence of one.

**Expected behavior.** X-01 emits no `pagination_style` claim when the sample
cannot distinguish "no pagination" from "pagination not triggered" — the same
discipline already applied to `pagination_termination`, which correctly emits
nothing when the walk hits the page cap. And every runtime conclusion's evidence
note carries the row count and effective parameters that produced it.

**Implementation alternatives.**

| | Approach | Model change | Notes |
|---|---|---|---|
| **a** | Insufficient-sample guard in X-01 (root cause) | none | Cheapest, most correct; the precedent already exists in the same file |
| **b** | Row count and effective params in the evidence note | none | Free text; not queryable, but immediately readable |
| c | Structured sample descriptor on Evidence | **yes — deferred** | Queryable; would let the resolver recognise "same rule, different samples" |

**Recommendation.** (a) + (b).

---

### C5 — Scope and triage what the lab produced
*Covers L7.*

**Missing capability.** Faced with 10,094 claims, the engineer has no way to ask
"what should I look at?"

**Evidence.** Static-to-runtime ratios span four orders of magnitude — Elexon
306:1, Open-Meteo 71:1, PokéAPI 0.13:1 — and are inversely related to how well
the API is understood. Claim volume tracks schema breadth, not operation count:
Open-Meteo produced 2,556 claims from a *single* endpoint.

Scoping already exists (`study_paths`, deliberately unused for the Elexon scale
test). Triage does not.

**Expected behavior.** A command that ranks what deserves attention:
contradictions first, then claims blocking a capability gate, then unresolved
questions, then everything else. The static-to-runtime ratio surfaced as a
health signal — a high ratio means "we have read a lot and verified almost
nothing".

**Implementation alternatives.**

| | Approach | Model change | Notes |
|---|---|---|---|
| **a** | `lab focus <api>` — ranked triage over the resolved view | none | Pure read-side; everything it needs is already derivable |
| b | A "what to look at" head section in the report | none | Cheaper still, less interactive |
| c | Extract only paths a collection references | none | Reduces noise but discards the corpus-wide spec view that made the L7 measurement possible |

**Recommendation.** (a), with (b) falling out of it. Explicitly **not** (c) — the
volume is informative.

---

### C6 — Express acquisition that takes more than one request
*Covers L8.*

**Missing capability.** A collection whose URL is only knowable from a previous
response cannot be configured at all.

**Evidence.** SMARD's series endpoint embeds a timestamp obtainable only from the
index response. We configured the index and left the actual data unreachable.
This is not a niche shape — index-then-fetch is how manifests, sitemaps and
archive APIs commonly work, and the corpus currently tests none of it.

**Expected behavior.** The engineer declares a derived collection: parent
collection, a path into its response, and a URL template. The lab expands it
under the existing request budget and records each fetch as an ordinary
interaction.

**Implementation alternatives.**

| | Approach | Model change | Notes |
|---|---|---|---|
| **a** | `derived_from` in `CollectionSpec`: parent + extraction path + URL template, one level only | none | Narrow and sufficient for the observed case |
| b | A general acquisition-plan DSL | none, but large | Mission §20 warns against exactly this; defer until a second API needs it |
| c | Do not support it; record SMARD's series as out of reach | none | Honest, but leaves a whole navigation mode untested |

**Recommendation.** (a), scoped deliberately to one level, with the note that
**this is a second navigation mode, not a variant of pagination**. If a second
API needs two levels, revisit — do not generalise in advance.

---

## 3. What is genuinely blocked on the deferred model decision

Smaller than Findings 0003 suggested. After the C1 split, only two things
cannot be done without touching the Knowledge Model:

- **L1b** — recording that a *non-boolean* claim was refuted.
- **Structured sample descriptors** (C4 option c), which are a nice-to-have, not
  a blocker.

Everything else in C1–C6 is achievable in configuration, experiment logic, or
resolution rules. That is a better position than the last report implied, and it
means the model decision can be taken deliberately rather than under pressure.

---

## 4. Priority

Ranked by how much of Findings 0003 each would have caught, against cost.

| | Capability | Would have caught | Cost | Model change |
|---|---|---|---|---|
| 1 | **C1a** route failures to the extractor | Open Charge Map | very low | none |
| 2 | **C2** visible + overridable record locator | Open-Meteo, SMARD | medium | none |
| 3 | **C4a** insufficient-sample guard | Elexon | low | none |
| 4 | **C3d** subsumption in the resolver | Open-Meteo false contradiction | low | none |
| 5 | **C5** triage | all (usability) | low | none |
| 6 | **C3c** hypothesis-testing experiment | SMARD time axis | medium | none |
| 7 | **C6** derived collections | SMARD series (untested today) | medium | none |
| 8 | **L1b** refutation | X-02 negatives | — | **yes — decide first** |

Items 1, 3 and 4 together are small, and each fixes a case where the laboratory
stated something false. They are the obvious first cut.

---

## 5. Dependencies between C1–C6

### 5.1 Structural dependencies

Only one hard dependency exists in the whole set.

```text
C1a ──┐
C3d ──┤  independent, no prerequisites
C4a ──┤
C5  ──┘

C2 ──────► C6      hard: building a derived URL requires knowing where in the
     │             parent response the values are
     └───► C3c     soft: a hypothesis about a field under records only resolves
                   if the record locator is right
```

- **C1a, C3d, C4a, C5** can each be done alone, in any order.
- **C6 requires C2.** SMARD's series URL is built from values inside the index
  response; "which values" is a record-locator question.
- **C3c is merely easier after C2**, not blocked by it — a hypothesis names its
  own path.
- **C2 depends on nothing**, which is fortunate, because it is the most valuable.

Two compositions worth noting, neither a dependency:

- **C2 broadens C4a.** Once Open-Meteo has records, the sample-sufficiency
  question becomes live for it too. Today it never arises because the lab
  believes the collection is empty.
- **C5 is diminished before C1a/C3d/C4a.** Triage that ranks false contradictions
  and bogus conclusions ranks noise.

### 5.2 Which change the laboratory's epistemology

| | Capability | Class | What changes |
|---|---|---|---|
| C1a | route failures to the extractor | **mechanical** | Coverage only. Emits claims the vocabulary already supports, from evidence already recorded, with standard evidence kinds |
| C5 | triage | **mechanical** | Read-side ranking. Zero effect on belief |
| C6 | derived collections | **mechanical** | Acquires more evidence under unchanged rules |
| C2 | record locator | **consequential** | Same rules, different inputs — but introduces a *validated engineer hypothesis* as a new input path |
| C4a | insufficient-sample guard | **novel** | Changes what the lab is willing to conclude. Strictly more conservative |
| C3d | subsumption | **novel** | Changes what counts as a contradiction, and therefore confidence, and therefore gates |
| C3c | hypothesis experiment | **novel but conforming** | Adds an evidence source, following the existing `inferred → validated → experimental` pipeline |
| L1b | refutation | **maximally novel** | Changes what a claim can mean |

### 5.3 A gap in the freeze, found by this analysis

Checking which capabilities disturb Development Corpus v0.1 produced a result
that matters more than the answer:

| Capability | Frozen corpus effect | Lock trips? |
|---|---|---|
| C1a | `mock_provider` has 1 recorded interaction with status ≥ 400 (the invalid-cursor probe) that never reached the extractor. GitHub and PokéAPI have none | **yes**, for mock only |
| C4a | The fits-in-one-page fallback never fires for the frozen three — all three determine style from an explicit pointer | no |
| C3d | Changes **conclusions**, not claims | **no — and that is the problem** |

`development-v0.1.lock.json` pins `claim_set_sha256`. It pins **claims**, not the
resolved view. A change to a resolution rule can therefore rewrite every
published number in Findings 0001 and 0003 while every regression test passes.

C3d is exactly such a change. **Before altering any resolution rule, the lock
should also pin a digest of the derived view.** Otherwise steps that change
belief are the only steps we cannot measure.

### 5.4 What C3d actually needs to handle

The draft assumed the subsumption case was `string ⊃ timestamp`. Checking the
frozen corpus, GitHub's six `field.type` contradictions are all a different
shape:

```text
$[].pull_request.merged_at   ['null', 'timestamp']
$[].type                     ['null', 'object']
$[].milestone                ['null', 'object']
$[].assignee                 ['null', 'object']
```

Not type disagreements at all. The field is null in some records and populated
in others; `observed_type` reports `null` when every sampled value was null, and
that competes with the specification's declared type. **`null` is not a rival
type, it is an absence** — and it already has its own predicate,
`field.nullable`.

So C3d's real content is: *`null` never contradicts a declared type; it feeds
nullability instead.* That covers **6 of GitHub's 17 contradictions (35%)** and
is a larger correction than the string/timestamp case that motivated it.
Findings 0001 §3's "the specification is wrong about types 0.6% of the time"
will move, and part of that error rate was an artefact of this rule's absence.

---

## 6. L1b — is the need real? Evidence from observed cases only

The instruction was to look only at cases the corpus has actually produced. That
constraint turned out to be decisive.

### Case 1 — "this collection exposes no candidate modification timestamp"

**Observed three times**, all with experiment status `completed`:

```text
SMARD    X-02 → "no candidate modification-time field found"   0 claims
Elexon   X-02 → "no candidate modification-time field found"   0 claims
PokéAPI  X-02 → "no candidate modification-time field found"   0 claims
```

Each is a genuine, hard-won finding — Findings 0001 called PokéAPI's "a positive
negative" — and each produced **not one claim**. The knowledge exists only in
the experiment log.

Its shape is a **negative existential over fields**: *no field of this collection
has role `modification_time`*. It cannot be attached to a field subject, because
the point is that no such field exists.

**Is it resolvable today?** Not as `field.semantic_role`. But it can be encoded
*positively* at the collection subject with an explicit absence value — which is
a pattern vocabulary v0 already uses twice:

```text
deletion.observability = not_observable      an absence, stated positively
collection.pagination_style = unknown        an inability, stated positively
```

A predicate such as `collection.incremental_mechanism` with a value `none` would
follow the same precedent. That is a **vocabulary addition**, not a model change
— materially cheaper, and subject to our existing rule that a new predicate must
be forced by a real API. Three APIs force this one.

### Case 2 — "the `since` filter boundary is not inclusive" (contrast case)

Observed on `mock_provider`. Recorded as `filter.boundary_inclusive = False`.
**Already expressible**, because the predicate is boolean. Included to mark where
the problem stops: boolean predicates have never needed polarity.

### Case 3 — "the pagination style cannot be determined" (contrast case)

Observed on SMARD and Elexon. Recorded as `PaginationStyle.UNKNOWN`. **Already
expressible**, via the positive-absence pattern. Also fine.

### Case 4 — the canonical motivator, which has never occurred

L1b's motivating example, from Findings 0001 §5.2, is *"`updated_at` was
demonstrated NOT to be a modification time"*. In the corpus:

```text
mock_provider  X-02 sub-claim 3 → DEMONSTRATED (updated_at advanced)
GitHub         X-02 sub-claim 3 → NOT TESTED (read-only)
PokéAPI/SMARD/Elexon             → no candidate field to refute
Open-Meteo                       → inconclusive (no records read)
```

The `REFUTED` branch exists in `watermark.py` and **has never executed against
any member of the corpus.** The case that motivates the model change has not
happened.

### Assessment

**No observed case currently requires polarity**, provided we accept adding
predicates with explicit absence values — a pattern v0 already relies on.

The honest cost of that route: absence-values do not compose. `deletion.
observability = not_observable` can say "no mechanism exists"; it cannot say "we
tested mechanism M and it is not M". And each predicate needs its own, so the
vocabulary grows one absence-value at a time while polarity would be one
mechanism for all.

That is a real trade-off, and the corpus is the right way to settle it rather
than argument. **Recommendation: do not decide L1b now.** Adopt the positive
encoding for Case 1 when it is needed, and set a trip-wire:

> If three or more predicates end up needing a bespoke absence value, the
> special-case route has lost and polarity is the cheaper mechanism.

Predicate churn is already measured (`lab predicates`), so the trip-wire costs
nothing to watch. Today the count is two, both pre-existing.

---

## 7. Proposed implementation order

Ranked by smallest change per unit of observational power, respecting §5.

**Step 0 — pin the derived view in the lock file.**
Not a capability; a precondition. Without it, steps 2 and 3 change every
published conclusion invisibly (§5.3). Smallest change in the list, and it is
what makes the rest measurable.

**Step 1 — C1a: route failed and empty interactions to the extractor.**
A call-site fix. Turns Open Charge Map from 696 claims / 0 runtime into an API
with a recorded reachability failure and error taxonomy. Trips the mock's lock
(one 400 probe) — a deliberate, reviewed update, which is what the freeze is
for. *Mechanical: no belief rule changes.*

**Step 2 — C4a: refuse to conclude a pagination style from an insufficient
sample.**
A guard in one branch, with the precedent already sitting in the same file. Ends
the Elexon self-contradiction. Frozen three unaffected. *First epistemic change,
and strictly conservative.*

**Step 3 — C3d: `null` does not contradict a declared type.**
A resolution rule. Now measurable because of step 0. Corrects 35% of GitHub's
contradictions and part of a published error rate. *Epistemic, and it revises
prior findings — the reason step 0 comes first.*

**Checkpoint — re-derive Findings 0001 and 0003 and record what moved.**
Two published documents contain numbers that steps 1–3 change. Re-deriving them
and writing down the deltas *is* the finding; skipping it would waste the only
before-state we have.

**Step 4 — C2: visible, overridable, shared record locator.**
The real work, and the largest observational gain — two of four APIs. Unblocks
C6 and improves C3c. *Consequential rather than novel: it changes what the lab
sees, not how it reasons.*

**Step 5 — C5: triage.**
Worth doing only once steps 1–4 have removed the noise it would otherwise rank.

**Step 6 — C3c: hypothesis-testing experiment (X-04).**
Gives SMARD's epoch timestamps a way to become time. Additive.

**Step 7 — C6: derived collections, one level.**
Unlocks SMARD's series and the whole index-then-fetch navigation mode, currently
untested.

**Deferred — L1b**, per §6, with the three-predicate trip-wire.

Steps 0–3 together are small, touch no abstraction, and each removes a case
where the laboratory stated something false.

---

## 8. Non-goals for the PoC

Stated so they do not creep in:

- No universal record-shape abstraction. C2(d) may be where this ends up, but
  only after a shape appears that the four known ones cannot express.
- No acquisition DSL. C6 stays at one level.
- No new predicates. Every capability above is deliberately expressible with
  vocabulary v0.
- No AI. C3 puts the engineer in the seat the AI layer will eventually occupy;
  the pipeline shape is what matters, not who fills it.
- No change to the frozen Development Corpus v0.1 baseline. Any of these
  capabilities that alters a claim for GitHub, PokéAPI or the mock must show up
  as a deliberate, reviewed lock-file update.
