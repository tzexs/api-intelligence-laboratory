# Proposal 0003 — Iteration: calling one endpoint once per item

**Input:** a production partner-integration framework (5 partners, 8 endpoints,
YAML-driven, in service), read as *ground truth for what an executable ingestion
plan must contain*. Not a design to copy — a specimen of the artifact this
laboratory exists to make generable.
**Status:** requirements analysis. Nothing implemented, no Knowledge Model change
proposed.
**Framing:** capabilities, and what each costs against the safety model.

---

## 0. The observation that organises this

The laboratory investigates **one endpoint, once, with one set of parameter
values**. Every one of the eight production endpoints examined calls its endpoint
**once per item** — once per property, once per connected database, once per
resident status. Three thousand properties, not one.

The temptation is to read that as scale, and defer it. That reading is wrong.
The item identity is not a runtime detail bolted onto a finished request — it is
*part of the request*, and in one case it is part of the request in a place no
parameter can reach:

```text
AppFolio    X-AppFolio-Database-ID: <id>     a header, and the id comes from
                                             a different endpoint's response
```

An endpoint you can only call correctly once you have called another endpoint
first is not a scale problem. It is a **reachability** problem, and this
laboratory's entire subject is reachability.

The second observation is the one that decides the risk. **The model already
declares both modes of iteration, and deliberately executes neither:**

| Existing model element | Forced by | Declares | Executes |
|---|---|---|---|
| [`TargetSpec`](../../lab/bench/model.py) | OCPI — peers with their own root and token, identical documented surface | one API, N concrete connections | ✅ static, hand-written |
| [`Dependency`](../../lab/bench/model.py) | SMARD — a series timestamp obtainable only from the index response | a parameter whose legal values live in another endpoint's response | ❌ *"Recorded, never resolved automatically"* |

`Dependency` is, structurally and exactly, the AppFolio case. It was written down
two APIs ago and left unresolved on purpose.

So this proposal does not introduce a concept. It proposes **executing a
declaration the model already makes**, which is a materially smaller claim than
"add loops", and a much smaller risk.

---

## 1. What iteration alone does not unblock

Stated first, so the proposal is not read as a route to all five partners.

Iteration is independent of protocol and of credential. Against the five
partners, after iteration ships and nothing else changes:

| Partner | Method | Auth | Blocked on |
|---|---|---|---|
| AppFolio | GET | `oauth2` client_credentials | auth only |
| MRI | GET | `basic`, compound username | auth only |
| Entrata | **POST** | api key, header | method |
| RealPage | **POST** | credential inside the XML body | method · auth · XML |
| Yardi | **POST** | credential inside the XML body | method · auth · XML |

Three facts behind that table:

- `EXECUTABLE_PROFILE_TYPES` is four of eight — `basic` and `oauth2` are
  representable and *not attachable*, by design, and correctly reported as
  `unsupported for execution` rather than degraded to unauthenticated.
- The method allowlist refuses non-GET for any environment that is not `sandbox`
  or `simulated`. Entrata's `POST /leases` and every SOAP call are **reads that
  use POST**; the allowlist conflates *method* with *effect*. This is a real
  category error, and it is not this proposal's to fix.
- Nothing parses XML into records. `inspect.py` classifies non-JSON as a shape
  category and stops there.

**The consequence worth acting on:** iteration over a **GET** endpoint with an
already-executable credential is blocked by nothing. That path exists today and
is where this should ship first (§5).

---

## 2. Two things that look alike and are not

This is the central design question, and getting it wrong contaminates the
corpus.

Both of these are called `source:` in the specimen framework, under one block
with one grammar:

```text
A.  "iterate over the 3,000 properties in our warehouse"
B.  "iterate over the databases this API says we are connected to"
```

They are not the same kind of statement.

**B is a fact about the API.** AppFolio genuinely requires a database id, that id
genuinely comes from `/connected_databases`, and that would be true for any
customer, any deployment, any warehouse. It belongs beside the endpoint
definition, because it *is* endpoint knowledge — which is precisely why
`Dependency` already lives there.

**A is a fact about our deployment.** `SELECT … FROM PROD.COMMON.D_PROPERTIES
WHERE property_status = 'active'` says nothing about the partner. It names our
warehouse, our schema, our enablement flags.

The invariant in the README is that **`corpus/` holds facts about the API**. A
warehouse query in `corpus/<api>/` breaks that meaning — and it breaks it
silently, because the file would load, validate and run. Two deployments of the
same API would then hold two different `corpus/appfolio/`, and the corpus would
stop being a description of AppFolio.

**Recommendation.** One execution mechanism, two declaration sites, enforced by
the item-source type:

| Item source | Declares | Lives in | Because |
|---|---|---|---|
| `endpoint` | resolve an existing `Dependency` against another endpoint | `corpus/<api>/endpoints/<id>.yaml`, under `runtime` | API knowledge; already modelled there |
| `query` | a warehouse query | project / target side | deployment knowledge; must not enter `corpus/` |
| `static` | a literal list | either | it is whatever it is declared beside |

The specimen framework does not make this distinction and does not visibly
suffer for it — one company, one warehouse, one deployment. We are not that, and
the cost of merging the two is paid later and invisibly.

---

## 2b. Where this sits among the navigation modes

Findings 0002 §3.3 established the navigation axis — pagination, time window,
file index, query language — and Proposal 0002 §C6 named index-then-fetch **"a
second navigation mode, not a variant of pagination"**. Iteration has to be
placed against that taxonomy, and the placement is not uniform across the three
item sources.

| Item source | Navigation mode? | Relation to the existing taxonomy |
|---|---|---|
| `endpoint` | **yes — the existing one** | This *is* file-index navigation. SMARD's index-then-fetch and AppFolio's `/connected_databases` are the same mechanism reached from two APIs |
| `static` | no | A parameter sweep. The provider offers one collection per value; nothing is being traversed |
| `query` | no | The item set comes from outside every provider surface. Navigation describes traversing an API; a warehouse is not part of any API |

**The consequence for scope: C1's `endpoint` source subsumes Proposal 0002 §C6.**
They are the same capability, and building both would be building it twice. C6
was scoped to "parent collection, a path into its response, and a URL template";
the only thing this proposal adds is C2 — the derived value does not always go in
the URL. AppFolio puts it in a header.

**The consequence for the corpus:** iteration adds no navigation cell to
`lab coverage`. SMARD already fills the file-index cell; AppFolio would be a
second instance of it, which is what the corpus rule asks of a new API — not a
new behaviour, but a second witness to one.

And `query` iteration is the first thing the laboratory would hold that is **not
a fact about an API at all**. That is §2's siting argument arriving from a second
direction, which is the strongest reason to trust it.

---

## 3. Capabilities

### C1 — Iterate one endpoint over a set of items

**Missing capability.** There is no way to express "call this endpoint once per
member of a set". `grep` for `iterat|foreach|fanout` across `lab/` returns
nothing.

**Evidence.** Eight of eight production endpoints iterate. Three distinct item
origins, all real:

```text
query      3,000 properties from a warehouse table         6 of 8 endpoints
endpoint   N connected databases from /connected_databases  2 of 8 endpoints
static     3 resident statuses (C, P, F) per property       1 of 8 endpoints
```

The three do not partition the set: RealPage's `getresidentlistinfo` is
`query` *and* `static` — 3,000 properties × 3 statuses — which is the case that
makes item sources composable rather than exclusive.

**Expected behavior.** One `iteration` block over a **list** of item sources,
cross-producted:

```yaml
iteration:
  items:
    - type: endpoint             # N connected databases
      bind:
        - from: Id
          to: header
          name: X-AppFolio-Database-ID
    - type: static               # × 3 resident statuses
      values: [C, P, F]
      bind:
        - to: body
          name: status
```

A list rather than a single source, because the specimen's most complex endpoint
is a product: 3,000 properties **×** 3 statuses. Its framework expresses that as
two separate blocks (`source:` and `fanout:`) with two grammars and two
vocabularies; one list of sources with one grammar covers the same ground and
extends to a third dimension without a third block.

`bind` is not decoration — see C2. Every source resolves before the first
request, the product is formed, and the endpoint is called once per member. Each
call is an ordinary planned, budgeted, allowlisted, recorded interaction; nothing
about the per-call path changes.

A cross-product is how an iteration becomes accidentally enormous, which is why
C3 is a precondition and not a refinement.

**Naming.** `iteration` over `items`, not `loop`. "Loop" names control flow;
what is being declared is a *set*, and the set is the thing that needs a name,
an origin and a record. `item` is already the specimen's vocabulary and is
neutral across property, database, peer and region.

**Implementation alternatives.**

| | Approach | Model change | Notes |
|---|---|---|---|
| **a** | One `iteration` block over a list of typed item sources, cross-producted, declaration site constrained per §2 | additive | Single mechanism, one grammar, one execution path; the corpus stays a description of the API |
| b | One source per iteration, plus a separate `fanout` block for the second dimension | additive | What the specimen does. Two grammars for one idea, and a third dimension needs a third block |
| c | Separate features: resolve `Dependency` now, warehouse iteration later | additive, twice | Ships the AppFolio case sooner, but the second arrival re-opens every decision taken for the first |
| d | Generalise `TargetSpec` to be dynamically populated | none | Attractive — targets already mean "N connections" — but a target carries auth and base URL, and an AppFolio database carries neither. Overloading it makes "target" mean two things |
| e | An acquisition DSL covering iteration, pagination and chaining | large | Proposal 0002 §8 already ruled this out, and nothing since forces it |

**Recommendation.** (a). Explicitly **not** (d): the resemblance is real and the
semantics differ, and Proposal 0002's C6 set the precedent for taking the narrow
shape over the general one.

---

### C2 — A discovered value needs a destination, not just a name

**Missing capability.** `Dependency` records `parameter: str`, which presumes the
value is a query parameter. AppFolio's database id is a **header**. Yardi's
property code goes in an **XML body element**. Neither is expressible.

**Evidence.**

```text
X-AppFolio-Database-ID: {{ row.Id }}        header
<YardiPropertyId>{{ row.property_code }}</> body element
RMPROPID={{ row.mri_property_id }}          query parameter
```

Three destinations across three partners; the model has one.

**Expected behavior.** A dependency, and an iteration binding, carry a
destination: `query` · `header` · `path` · `body`. A dependency whose destination
is unknown is `unknown` — not defaulted to `query`, on the same principle that
governs the whole definition format.

**Implementation alternatives.**

| | Approach | Model change | Notes |
|---|---|---|---|
| **a** | Add `location` to `Dependency`, defaulting to `unknown` | additive, one field | Consistent with `Parameter.location`, which already has exactly this field and vocabulary |
| b | Infer from whether the name matches a declared parameter | none | Silent inference of the kind Proposal 0002 §0 exists to remove |

**Recommendation.** (a). It is one field, and it reuses a vocabulary the model
already has.

---

### C3 — Resolve the cost of an iteration before running it

**Missing capability.** The budget is charged per request, checked per request,
and aborts when exhausted. An iteration's cost is knowable *before* the first
request and is currently discovered by spending it.

**Evidence.** The specimen framework has no answer here — it discovers the cost
of a run by paying it, and its rate-limit guard is a reaction, not a forecast.
Our position is different and better: `Budget.check` already fails closed, and
`BudgetExhausted` already aborts rather than degrading. Iteration multiplies the
request count by the item count; with 3,000 items and pagination, the budget
stops being a safety net and becomes the thing that ends every run halfway.

An iteration that dies at item 1,847 of 3,000 has produced a partial evidence
tree that looks like a complete one.

**Expected behavior.** After the item set resolves and before the first
iterated request:

```text
iteration: 412 databases × 3 statuses × up to 5 pages = up to 6,180 requests
budget:    500
refused:   raise the budget, narrow a source, or set an explicit item cap
```

The forecast is the product of every source's resolved size and the pagination
cap — which is exactly why the sources must all resolve before the first
iterated request, and why nesting (§4) is out of scope: an item source that
depends on an item has no size until it is already running.

Refusal names the number. This is the same discipline as the host allowlist and
the method allowlist: fail closed, before sending, with the reason.

**Implementation alternatives.**

| | Approach | Model change | Notes |
|---|---|---|---|
| **a** | Forecast at iteration start; refuse if it cannot fit | none | Uses the budget already there; the forecast is `items × max_pages` |
| b | Let it run and abort on exhaustion | none | Today's behaviour. Produces a truncated evidence tree indistinguishable from a complete one |
| c | Reserve budget per item and degrade to a sample | none | Silently changes what the run means — the failure mode Proposal 0002 §0 names |

**Recommendation.** (a). (c) is worth revisiting *only* as an explicit,
named `sample: N` — never as an automatic degradation.

---

### C4 — The item set is evidence, not configuration

**Missing capability.** If items come from a query, the set that existed at run
time is a fact about that moment. Re-running the same iteration tomorrow against
a changed warehouse produces different requests from the same configuration, and
nothing records that.

**Evidence.** The specimen framework logs `Fetched N item(s) to process` and
keeps nothing. Its runs are therefore not reproducible, and the number is the
only surviving trace of what was asked for.

**Expected behavior.** The resolved item set — or its identifiers and a digest
when it is large — is written into `evidence/<api>/<run>/` beside the manifest,
as an ordinary recorded fact. "Which items did this run cover" becomes a query
against the evidence tree rather than an inference from interaction count.

Item values may carry customer identifiers, so the recorded set passes through
the same redactor as everything else; the digest is the fallback when the set
cannot be recorded in full.

**Implementation alternatives.**

| | Approach | Model change | Notes |
|---|---|---|---|
| **a** | Record the resolved set in the run manifest | none | The manifest is already the run's "what was this" record |
| b | Record only a count and a digest | none | Cheaper, and answers "did the set change" but never "which item is missing" |
| c | Emit claims about the item set | **yes — vocabulary** | The item set is not a fact about the API. It does not belong in the knowledge store |

**Recommendation.** (a), degrading to (b) past a size threshold. Explicitly not
(c).

---

### C5 — Load an iterated run, not just its first interaction

**Missing capability.** The Snowflake load path is real and end to end today —
plan → run → read `interactions.jsonl` → `records_at(json_body, dataset_path)` →
chunked `INSERT`. It assumes **one** interaction per load, in three separate
places, and iteration invalidates all three.

**Evidence.** From `lab/workbench/service.py`, the load path takes the *first*
usable interaction and discards the rest:

```python
interaction = usable[0]
records = records_at(interaction["response"]["json_body"], plan.dataset_path)
```

An iteration over 412 databases produces 412 interactions; 411 of them would be
recorded in the evidence tree and never loaded. Nothing would report the loss —
`rows_offered` would honestly describe the one interaction that was read.

Two further assumptions, both load-bearing:

| Assumption | Where | What iteration does to it |
|---|---|---|
| One load, one truncate | `mode == REPLACE` appends `TRUNCATE TABLE` | Per-item `REPLACE` truncates the table on every item; the last item's rows are the only survivors |
| Provenance identifies a call | `_SOURCE_API`, `_SOURCE_ENDPOINT`, `_RUN_ID`, `_INTERACTION_ID`, `_DATASET_PATH`, `_LOADED_AT` | Six columns and **not one of them names the item**. A row from AppFolio database 4471 is distinguishable from another row only by an opaque interaction id |

The third is the one that matters downstream. The specimen framework partitions
its output by item — `database_id=`, `property_id=` — and every one of its
loader procedures joins on that identity. A warehouse table that cannot answer
"which property did this row come from" without resolving an interaction id
against the evidence tree is not usable for the thing the load exists to enable.

**Expected behavior.** A load consumes every usable interaction of a run.
`REPLACE` truncates once per *load*, never per item. And the item's identity is a
provenance column — `_ITEM`, or one column per bound source — written from the
same binding C1 already declares, so it cannot drift from what was sent.

**Implementation alternatives.**

| | Approach | Model change | Notes |
|---|---|---|---|
| **a** | Load iterates the run's interactions; add item identity to `PROVENANCE_COLUMNS` | additive, one column | Provenance is exactly where "where did this row come from" belongs, and the binding already knows the answer |
| b | One load call per item, from the caller | none | Re-truncates on `REPLACE`, N round trips, and N `LoadResult`s to reconcile |
| c | Leave the item id inside the record | none | Free, but only true when the payload happens to carry it. AppFolio's tenant records do not carry their database id — that is *why* it is a header |

**Recommendation.** (a). Note that (c) is what the specimen framework does via
`record_extra`, and it works there only because each spec was hand-written by
somebody who knew which identifiers the payload was missing.

---

## 4. What this deliberately does not do

- **No nesting.** One level of iteration, following the precedent Proposal 0002
  §C6 set for derived collections. If a second API needs two, revisit; do not
  generalise in advance.

  A cross-product is **not** nesting, and the distinction matters because one is
  in scope and the other is not. `query × static` resolves both sources
  independently, before any request; the second does not depend on the first.
  Nesting would mean an item source whose input is *another item* — "for each
  property, list that property's units, then call per unit" — which requires N
  resolutions instead of one, cannot be forecast before it starts, and defeats
  C3. No endpoint in the specimen needs it.
- **No parallelism.** The specimen framework needs workers because it moves
  production volume. We have a rate limiter and a hard budget, and concurrency
  interacts with both. Sequential first; parallelism is its own decision with
  its own evidence.
- **No scheduling, no orchestration, no incremental state.** An iteration is one
  run. Watermarks and "what changed since last time" are a separate question and
  the harder one.
- **No writing to a destination.** Iteration produces evidence, as every other
  bench verb does.
- **No new predicates.** Nothing here concludes anything about an API.

---

## 5. Order

Ranked by what each unblocks against what it costs.

| | Step | Unblocks | Cost | Blocked on |
|---|---|---|---|---|
| 1 | **C1 `static` item source** | the fanout shape; a testable iteration with no network | very low | nothing |
| 2 | **C3 budget forecast** | every later step, safely | low | C1 |
| 3 | **C4 item set in the manifest** | reproducibility | low | C1 |
| 4 | **C2 dependency destination** | the header case | low | nothing |
| 5 | **C1 `endpoint` item source** | AppFolio's shape and SMARD's series, against `mock_provider`; closes Proposal 0002 §C6 | medium | C2 |
| 6 | **C5 load every interaction, item in provenance** | a warehouse table that can be joined on | low | C1 |
| 7 | **C1 `query` item source** | warehouse-driven iteration | medium | §2 siting decision |

Steps 1–4 are small, touch no abstraction, and are exercised end to end by
`mock_provider` without a credential or a network call. That is the first cut.

The cross-product only becomes load-bearing at step 7, but it does not have to
wait for it: **two `static` sources exercise the product, the forecast and the
refusal with no network, no credential and no warehouse.** The mechanism that is
hardest to get right is therefore also the one that is cheapest to test, which is
an argument for building it in step 1 rather than retrofitting it in step 7.

One note on step 7. `lab/destinations/snowflake.py` already opens a session,
resolves the secret, registers the redactor before importing the driver, and
executes SQL — the load path runs DDL and chunked `INSERT`s today. So the
question is narrower than "may the laboratory run SQL": it already does. What is
new at step 7 is **operator-authored** SQL, on the *read* side, against a
warehouse whose contents nothing here can validate. `PROBE = "SELECT 1"` is a
literal *and says so* — "a literal, not a parameter" — and every statement in the
load path is generated from a plan rather than typed by a person. Accepting an
arbitrary `SELECT` is a different trust boundary from both, which is why it is
last: not least wanted, least settled.

---

## 6. The question this leaves open

The specimen framework's most valuable content is not in its schema. It is in
its comments:

```text
"AR transactions were tried and reverted: the payload got large enough to
 time out and nothing downstream consumed it."

"The API ignores the postmonth parameter and always returns the current
 snapshot, so the run queries once and labels the result with its own month —
 looping over past months would fabricate history that was never returned."
```

The second is an iteration decision, and it is the exact shape of this
laboratory's founding distinction:

```text
the parameter `postmonth` is accepted
    ≠  `postmonth` is honoured
        ≠  `postmonth` is safe to iterate over
```

A filter that is accepted and ignored is indistinguishable from one that works,
until someone iterates over it and fabricates three years of history. Nothing in
this proposal detects that, and no document would have disclosed it — it was
learned by running the thing and comparing.

That is an experiment, not a capability, and it belongs in the bench beside the
existing filtering and window experiments rather than in the iteration
mechanism. **Recorded here as the open question iteration creates**, so that
building the mechanism does not read as having answered it.
