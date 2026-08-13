# Findings 0001 — Milestone 1

**Corpus:** GitHub REST (production), PokéAPI (production), mock provider (simulated)
**Experiments:** X-01 pagination contract, X-02 watermark validity, X-03 multi-source representation
**Date:** 2026-08-11
**Status:** first evidence. Three APIs is enough to falsify a design and nowhere near enough to generalise.

---

## 0. What was actually measured

| API | Claims | Resolutions | Contradictions | Runtime-only | Static-only |
|---|---:|---:|---:|---:|---:|
| GitHub REST | 2,432 | 2,199 | 17 | 72 | 1,805 |
| mock provider | 107 | 75 | 3 | 19 | 26 |
| PokéAPI | 26 | 25 | 0 | 21 | 2 |
| **Corpus** | **2,565** | **2,299** | **20** | **112** | **1,833** |

26 HTTP requests total across the three APIs. Every conclusion below is
reproducible from `runs/` and `knowledge/`, and every number was computed by
the laboratory rather than counted by hand.

---

## 1. The headline result: which requirement blocks which API

This is the mission's central question, answered with data. Twelve requirements
across three capability gates, evaluated against three behaviourally unrelated
APIs:

| Req | Blocked | Who could ever settle it | What it asks |
|---|---:|---|---|
| **DL-1** | **3/3 (100%)** | `human` | How deletions become observable |
| **IN-3** | **2/3 (67%)** | `mutating_experiment` | The field *demonstrably* advances on modification |
| **IN-6** | 2/3 (67%) | `experiment` | The watermark field is never null |
| **FL-3** | 2/3 (67%) | `experiment` | The termination condition is known |
| FL-4 | 1/3 (33%) | `experiment` | Records carry a stable identifier |
| IN-1, IN-2, IN-4, IN-5 | 1/3 (33%) | static / experiment | Candidate timestamp, type, filter, boundary |
| **FL-1, FL-2, FL-5** | **0/3 (0%)** | `experiment` | Reachability, pagination mechanism, ordering stability |

Read three ways:

**The bottom row is the automation win.** Reachability, pagination mechanism and
ordering stability were established at runtime for *every* API in the corpus,
including the one with no specification at all. Nothing blocked on them. If that
holds as the corpus grows, the mechanical half of an ingestion plan is
automatable.

**The top row is the automation boundary.** `DL-1` blocked every API, and it is
the only requirement no experiment can settle even in principle: absence of a
tombstone is indistinguishable from absence of a deletion. Three APIs is a small
sample, but a 100% block rate on the one requirement that is *structurally*
unanswerable by observation is not a sampling artefact.

**`IN-3` is the interesting one.** It blocked GitHub and PokéAPI and passed only
on the mock provider — the single environment where we are permitted to modify a
record. This is the predicted result from Proposal 0001 §6, and it is worth
stating plainly:

> For a read-only production API, the decisive fact about incremental sync —
> that the timestamp actually moves when the record changes — is unprovable.
> It can only come from the provider, the customer, or write access.

GitHub's own documentation asserts it clearly. The gate still refuses, because
`IN-3` requires `EXPERIMENTAL` evidence and no amount of well-written prose
qualifies. That refusal is the design working, not a limitation to route around.

---

## 2. Volume of static knowledge is not value

GitHub's OpenAPI produced **1,805 static-only conclusions** for a single path.
PokéAPI, which publishes no specification at all, produced **2**.

Yet both APIs passed the same three runtime requirements and failed on
comparable grounds. The 1,805 claims describe the shape of an issue in
exhaustive detail; not one of them established that the endpoint responds, how
pagination works, or whether ordering is stable.

**112 conclusions across the corpus were runtime-only** — discoverable by no
amount of specification reading. That set contains almost every fact the
capability gates actually consume.

The practical reading: a strong OpenAPI document is worth a great deal for
*request construction* and close to nothing for *extraction safety*. A product
that treats specification coverage as a proxy for readiness will be confidently
wrong on precisely the APIs that look best documented.

---

## 3. Scoring Discovery 01 §18's prediction

Discovery 01 §18 was treated as a pre-registered prediction (Proposal 0001 §0.4).
Where a source family carried a claim that later lost to better evidence:

| Knowledge domain | Family | Carried | Contradicted |
|---|---|---:|---:|
| `field.type` | static | 938 | 6 (0.6%) |
| `field.nullable` | static | 138 | **11 (8%)** |
| `collection.pagination_style` | static | 3 | 1 (33%) |
| `collection.max_page_size` | static | 2 | 1 (50%) |

Discovery 01 rated OpenAPI **High** for response schema. Split apart, that
rating is only half right:

- **Declared types are reliable** — wrong 0.6% of the time.
- **Declared nullability is not** — wrong 8% of the time, a 13× higher error
  rate on the same documents.

That gap matters more than its size suggests, because nullability is exactly
what gate `IN-6` consumes. A field declared non-nullable that is null in
practice does not raise an error during ingestion; it silently drops those
records from every incremental run, forever. **The specification is least
trustworthy precisely where being wrong is most expensive.**

Recommended amendment to the §18 table: split "Response schema" into "field
existence and type" (High) and "nullability and cardinality" (Low/Medium).

---

## 4. Documented-versus-observed, on a real API

The mock provider was built to be wrong in five ways. The experiments observed
the true behaviour in all five — but only **three became recorded
contradictions**, and the gap is itself a finding.

| Constructed lie | True behaviour observed? | Recorded as a contradiction? |
|---|---|---|
| Spec says offset; serves cursor | yes | **yes** |
| Spec says max 500; clamps at 50 | yes | **yes** |
| Spec says `updated_at` non-nullable; returns null | yes | **yes** |
| Docs say `since` is inclusive; it is exclusive | yes | no |
| Spec says `total` on every page; only on the first | yes | no |

The last two were caught by the experiments and appear in the run log, but no
competing claim exists to contradict, because **no extractor can read boundary
semantics or per-page field presence out of prose**. The OpenAPI extractor reads
`description` for semantic roles and pagination style; it has no way to turn
"the comparison is inclusive of the supplied instant" into a
`filter.boundary_inclusive` claim.

The consequence is subtle and worth stating: the laboratory currently *knows*
the boundary is exclusive, and does not know that the documentation disagrees.
An integrator reading the docs would be wrong, and the report would not warn
them. Closing this is a job for the interpretation layer Discovery 01 §35
assigns to AI — and it is a concrete, testable task for it, rather than a vague
one.

More interesting is what turned up on a production API nobody constructed:

> **GitHub's `since` filter is inclusive.** The documentation says "Only show
> results that were last updated **after** the given time." The differential
> probe found that a record whose `updated_at` is exactly the boundary instant
> *is* returned — `>=`, not `>`.

Nobody is being careless here; "after" is ordinary English for a filter
parameter. But an ingestion that reads the sentence literally and stores an
exclusive watermark re-reads every boundary record on every run — or, had the
implementation gone the other way, would have silently skipped them.

This is the cheapest possible experiment: two requests. It cannot be answered by
reading anything.

The recorded contradictions behaved as Discovery 01 §50 Experiment 4 requires:
documentation said offset, runtime showed cursor, the customer said cursor; all
three claims retained, cursor accepted at `very_high`, the offset claim
preserved and reported rather than overwritten.

---

## 5. What the corpus revealed about the model itself

### 5.1 Predicate churn: zero

Three behaviourally unrelated APIs were represented in vocabulary v0 with **no
predicates added**. That is a positive signal for the "small, closable model"
hypothesis — but three APIs is far too few to claim it, and two genuine gaps
surfaced anyway.

### 5.2 Gap: a refuted claim cannot be expressed

When X-02 demonstrates that a field does *not* advance on modification, the
laboratory records the observation in the experiment log and emits **no claim**.
The gate then fails with "evidence kind missing", which is indistinguishable
from never having run the experiment.

That is wrong. "We tested this and it is false" is stronger knowledge than "we
have not tested this", and the model currently cannot tell them apart. Vocabulary
v0 has no negative form, and adding one is a real design question (a `refuted`
flag on a claim? a polarity field? a distinct predicate?) rather than a bug fix.

**This is the most important structural finding of milestone 1.**

### 5.3 Gap: timestamp precision and timezone have no predicate

X-02 records precision and timezone handling (`second/utc-z`,
`microsecond/naive-no-timezone`) as evidence notes, because v0 has no predicate
for them. Both are required knowledge — a naive-no-timezone watermark compared
against a UTC cursor is a data-loss bug — and both are currently unqueryable.

Deliberately not fixed pre-emptively. Two of three APIs used `second/utc-z`; a
third data point either forces the predicate or does not.

### 5.4 Naming heuristics fail in both directions

Discovery 01 §8 warns that `id` is not automatically the identifier. The corpus
produced the mirror image and a second failure mode:

- **PokéAPI has no field matching any identifier pattern.** Its natural key is
  `name`. Gate `FL-4` correctly reports that we do not know what identifies a
  record — an honest answer, and a real gap in the heuristic.
- **A GitHub issue embeds a milestone, a repository and an app, each with its own
  `updated_at`.** Name matching alone nominates all four. Ordering candidates by
  path depth fixes the immediate problem, but the underlying issue is that
  *nested sub-entities are indistinguishable from record attributes by name*.

Both are exactly the class of problem Discovery 01 §35 assigns to the AI
interpretation layer. The heuristics here were written as its stand-in, and the
pipeline shape (`INFERRED` → experiment → evidence) means swapping in a model
changes the quality of nominations and nothing about the epistemics.

### 5.5 Claims about the same field must land on the same subject, or gates lie

The most instructive bug of the milestone. X-02 built its field subjects from a
hardcoded record root (`$[].updated_at`) while the schema and response
extractors used the *discovered* one (`$.data[].updated_at`). For a collection
whose records are wrapped in an envelope, the same field therefore existed as
two unrelated subjects.

Nothing failed loudly. Instead the `incremental_sync` gate reported 5/6
satisfied — by drawing "this field is a demonstrated modification time" from one
subject and "this field has a working filter" from the other. Both statements
were true; the conclusion they jointly supported was not.

Two fixes, and the second matters more than the first:

1. X-02 now builds subjects from the discovered record path, so claims about one
   field meet on one subject.
2. Requirements that are about a single entity now declare a **subject group**,
   and a candidate only counts if it satisfies *all* of them. Checking
   requirements independently is unsound whenever a gate reasons about "the"
   watermark: "some field advances on modification", "some field filters" and
   "some field is never null" can each be true of a different field while the
   collection has no usable watermark at all.

The general lesson for the Knowledge Model: **subject identity is load-bearing**.
A claim model where two extractors can name the same thing differently does not
fail by producing wrong claims — it fails by producing claims that never meet,
so contradictions go undetected and capabilities open on evidence that does not
actually cohere. Any production design needs a canonical subject identity with
one owner, not a convention.

### 5.6 Contradiction penalties needed a rule the design did not have

Naive handling — any contradiction lowers confidence — let a zero-authority
naming heuristic cast doubt on a direct observation, which blocked gate `FL-2`
on GitHub. The fix: a contradiction only lowers confidence if it comes from
within one authority rank of the strongest support. A materially weaker source
disagreeing means the weak source is wrong, and deciding that is what the
per-predicate authority table is *for*. The disagreement is still recorded and
reported.

---

## 6. Practical constraints worth knowing

**Verifying termination costs a full read.** `FL-3` blocked GitHub and PokéAPI
purely because their collections are larger than a bounded page walk. Confirming
"this is how paging ends" requires reaching the end. Any product promising
verified extraction completeness pays for a full read at least once, or accepts
an unverified assumption.

**Unauthenticated rate limits shape what is knowable cheaply.** GitHub allows 60
requests/hour unauthenticated. The whole X-01/X-02 suite cost 8. That is a
comfortable margin — but it is also why the request budget aborts the run rather
than throttling: a run that quietly overshoots poisons every rate-limit
observation after it.

**A silent clamp is worse than an error.** Both GitHub (200→100) and the mock
(999→50) silently returned fewer records than requested. An extractor sizing
batches from a documented maximum under-reads with no error at all. Both were
caught by a single probe.

---

## 7. Answers to the mission's §21 questions, so far

| Question | Milestone 1 answer |
|---|---|
| 1. What knowledge is consistently required? | The 12 gate requirements held across all three APIs without modification. `FL-1`, `FL-2`, `FL-5` were satisfiable everywhere. |
| 2. What is extractable deterministically? | Operations, parameters, field existence and type. High volume, low decisiveness. |
| 3. What requires semantic interpretation? | Which field means "modification time", and which fields belong to the record versus a nested entity. Both currently regex stand-ins for an AI layer. |
| 4. What requires runtime experimentation? | 113 conclusions were runtime-only, including every pagination mechanism, both boundary semantics, and both silent clamps. |
| 5. What requires customer confirmation? | `DL-1` (3/3) and `IN-3` on read-only APIs (2/3). Measured, not assumed. |
| 6. What remains unknowable? | Whether deletions are observable, from observation alone. Whether a timestamp tracks modification, without write access. |
| 7. What patterns recur? | Silent clamping; documentation using "after" for an inclusive filter; nested entities reusing attribute names. |
| 8. What edge cases threaten correctness? | Nullable watermarks; duplicate timestamps at the boundary; empty final pages; parameters accepted and ignored. |
| 9. Minimum knowledge for a safe plan? | Provisionally the `full_load` five plus `IN-1`…`IN-6`. Too early to fix; the requirement set has not yet been stressed by an API that breaks it. |
| 10. What should the Knowledge Model represent? | Claims, evidence with provenance, validity context — plus, on this evidence, **refutation** (§5.2) and a **canonical subject identity** with a single owner (§5.5). Neither is in v0. |
| 11. What can be automated? | Mechanism discovery, shape extraction, boundary probing, clamp detection. |
| 12. Where must humans stay? | Deletion semantics, and watermark validity wherever writes are forbidden. |

---

## 8. What would change these conclusions

Stated in advance, so the next milestone can falsify rather than confirm:

1. **An API where pagination is *not* discoverable at runtime** would break the
   `FL-2` result and the automation claim in §1.
2. **A Tier B sandbox with write access** would move `IN-3` from `human` to
   `mutating_experiment` for a real provider, and test whether §1's boundary is
   about production access rather than about APIs.
3. **An API with a deletion feed or tombstones** would test whether `DL-1` is
   genuinely human-only or merely human-only *in this corpus*. This is the
   single highest-value corpus addition available.
4. **Five more APIs with no predicate additions** would make the closed-vocabulary
   claim worth stating. One addition forced by an unrepresentable API would be
   more informative still.
5. **Any API where the specification is more reliable than runtime observation**
   for a decisive predicate would falsify the authority table's core assumption.

---

## 9. Recommended next actions

1. **Resolve the refutation gap (§5.2)** before adding APIs. It changes the claim
   model, and every claim written before the change would need reinterpretation.
   Consider subject identity (§5.5) at the same time, for the same reason.
2. **Obtain one Tier B sandbox with write access.** Stripe test mode remains the
   cheapest route to a real `IN-3` demonstration. This was deferred at milestone 1;
   it is now the binding constraint on the most important experiment.
3. **Add an API with observable deletions**, to test whether `DL-1`'s 100% block
   rate is structural or a property of this corpus.
4. **Expand to the evaluation corpus only after (1)**, keeping the split intact —
   `lab run` already refuses evaluation-corpus APIs without an explicit flag.

13 behavioural coverage cells remain empty (`lab coverage`). Each is a
hypothesis about a way an API can differ that we have not yet tested.
