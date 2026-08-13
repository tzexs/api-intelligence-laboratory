# Proposal 0001 — Laboratory Design

**Status:** approved and implemented — see [Findings 0001](../findings/0001-milestone-1.md)
**Responds to:** Technical Discovery 01 — API Knowledge Sources → API Knowledge Model
**Scope:** repository structure, technology choices, corpus acquisition strategy, first three experiments

---

## 0. Position on Discovery 01

I accept DECISION CANDIDATES 01, 02, 03 and 05 as the basis for the laboratory. They are
implementable without committing to a production architecture.

I want to sharpen three of them, because each contains a trap that will quietly turn this
laboratory into the ontology project that Discovery 01 §42 and §46 warn against.

### 0.1 `Claim` as the atomic unit is right, but the predicate vocabulary must be closed

Discovery 01 OQ-01 proposes `Claim` as the epistemic atom. Agreed. But a
`subject / predicate / value` triple with an open-ended predicate space *is* a universal API
ontology, arrived at by accident. The moment predicates are free strings, every new API adds
vocabulary, nothing is comparable across APIs, and §43 Risk 1 has occurred.

**Proposal:** the predicate vocabulary is a closed, versioned enum in code (v0 has 17 members,
§3.3). Adding a predicate requires a real API that cannot be represented without it, and the
addition is recorded.

This turns a design risk into a measurement. **Predicate churn per newly added API is a
research output**: if it decays toward zero across a heterogeneous corpus, the API Knowledge
Model is small and closable, and we can say so with evidence. If it does not decay, that is a
finding of the first order — it means the model must be extensible and the product cannot rely
on a fixed schema. Either answer is worth more than an argument.

### 0.2 Confidence and resolution should not be stored at all

Discovery 01 §43 Risk 2 correctly rejects a decorative `confidence = 0.87`. The structural fix
is stronger than "start with categories": **do not persist confidence or resolution status
anywhere.**

- The store holds only append-only, immutable facts: `SourceArtifact`, `Evidence`, `Claim`.
- `confidence`, `resolution`, and the Resolved API Model are **pure functions** over the claim
  set, evaluated in a `ValidityContext` (api version, environment, tenant, as-of time).

Consequences, each of which resolves an open question in Discovery 01:

| Discovery 01 | How this resolves it |
|---|---|
| §28 — never overwrite contradicted claims | Overwriting is impossible; the store is append-only |
| §30 — temporal validity | The resolver takes an as-of time; "what did we believe on date X" is a query, not a schema feature |
| §29 — resolution rules are claim-specific | Resolution is code per predicate, versioned and testable, not a stored status field |
| OQ-03 — how much history to retain | Retain everything. At laboratory scale storage is free; discarding evidence is the one irreversible mistake |
| §45 Risk 5 — staleness | Staleness is `now - last_supporting_observation`, computed |

This also means a change to a parser or a resolution rule produces a **visible diff in derived
conclusions across the entire corpus**. That is the single most valuable debugging affordance
the laboratory can have, and it costs nothing but discipline about what gets written where.

### 0.3 Capability-specific trust (DC-04) is where the central research question gets measured

Discovery 01 §22 and OQ-04 ask when a claim is strong enough to enable a capability. I propose
this becomes the laboratory's primary instrument rather than a later design exercise.

A `CapabilityGate` is a declarative, versioned requirement set: capability `incremental_sync`
requires predicates P1…Pn, each satisfied at a stated evidence bar (e.g. *observed*, not merely
*documented*). Evaluating a gate against the resolved view returns either readiness, or the
exact list of unsatisfied requirements.

**That unsatisfied list is the answer to the mission's central question.** "What is the minimum
knowledge required before we can safely generate an ingestion plan" stops being a matter of
opinion and becomes: the minimal requirement set that gates every API in the corpus, measured.
And "what requires customer confirmation" (Discovery 01 §21, §31) becomes: the requirements no
deterministic parser and no safe runtime experiment could ever satisfy — also measured.

The gates will be wrong at first. Watching **how they had to change** as each new API was added
is the finding.

### 0.4 One note on §18

The source-strength table in Discovery 01 §18 is a well-formed hypothesis, not yet a result.
The laboratory can measure it: for each (knowledge domain × source type), how often did that
source yield a claim that later runtime evidence confirmed or contradicted? I propose we treat
the table as a pre-registered prediction and score it against the corpus. Where documentation
proves *systematically* wrong about a domain, that is directly product-relevant.

---

## 1. Technology choices

Chosen for reproducibility and for keeping decisions reversible. Nothing here is production
infrastructure.

| Concern | Choice | Rationale |
|---|---|---|
| Language | Python 3.13 | Matches the team's existing stack; `uv` pins the interpreter so runs are reproducible off-machine |
| Env / deps | `uv` + `pyproject.toml` + lockfile | Already installed (0.9.22); locked, fast, hermetic |
| Models | Pydantic v2 | Validation, deterministic JSON serialisation, JSON-Schema export of the claim model for free |
| HTTP | `httpx` | One client for sync and async, transport-level hooks — the recorder and the request budget attach there, so nothing can bypass them |
| Storage | **Filesystem: JSONL + YAML, git-tracked** | See §1.1 |
| CLI | `typer` | Thin |
| Logging | `structlog` → JSONL | Machine-readable run logs |
| Tests | `pytest` + `respx` + recorded interactions | Unit tests never touch the network; replay tests use sanitised captures |
| OpenAPI | `openapi-spec-validator` + explicit `$ref` resolution | Deterministic parsing, no code generation |
| Rate limiting | ~60-line token bucket, ours | It must be *observable and recorded* — limiter behaviour is itself evidence. Off-the-shelf limiters do not emit provenance |
| Recording | Ours, at the httpx transport | `vcrpy` cassettes are not provenance-aware and have no redaction model |
| AI | **None in milestone 1** | Per mission §9 and Discovery 01 §35 |

### 1.1 Why no database, and how that decision stays reversible

Evidence lives in append-only JSONL, one file per kind per API, checked into git.

- Provenance and knowledge evolution become visible in `git log` and `git diff` with no bespoke tooling.
- Zero infrastructure, per mission §20.
- **The escape hatch:** if querying becomes painful, DuckDB reads JSONL directly. That is an
  additive read-only index over the same files — no migration, no format change, no lock-in.
  The database decision is therefore genuinely deferred rather than implicitly made.

We commit derived artefacts (`knowledge/`, `runs/`) rather than gitignoring them. They are
fully rebuildable from `corpus/` + `runs/` via `lab rebuild`, but committing them is what makes
§0.2's corpus-wide conclusion diffs visible.

---

## 2. Repository structure

```text
api-intelligence-laboratory/
├── pyproject.toml
├── docs/
│   ├── discovery/         # Technical Discovery documents (01 belongs here)
│   ├── proposals/         # this document
│   └── findings/          # cross-API synthesis — the actual research output
│
├── lab/                              # the package
│   ├── core/
│   │   ├── predicates.py             # THE closed vocabulary, versioned (§3.3)
│   │   ├── artifacts.py              # SourceArtifact: url, sha256, fetched_at, media type
│   │   ├── evidence.py               # Evidence: artifact/interaction ref + location + method
│   │   ├── claims.py                 # Claim: subject, predicate, value, evidence[], context
│   │   ├── context.py                # ValidityContext: api_version, environment, tenant, as_of
│   │   ├── store.py                  # append-only JSONL writer + read views
│   │   └── redaction.py              # secret scrubbing, header allowlist
│   ├── resolve/                      # ALL derived, ALL pure functions
│   │   ├── resolver.py               # claims + context -> ResolvedView
│   │   ├── confidence.py             # rule-based, explainable, per predicate
│   │   ├── conflicts.py              # contradiction detection
│   │   └── questions.py              # unsatisfied requirement -> human question
│   ├── capabilities/
│   │   ├── gates.py                  # versioned CapabilityGate definitions
│   │   └── readiness.py              # gate x resolved view -> ready | missing[]
│   ├── acquire/
│   │   ├── registry.py               # corpus registry loading + validation
│   │   └── fetch.py                  # snapshot, hash, store artifacts
│   ├── extract/                      # source artifact -> claims (deterministic only)
│   │   ├── openapi.py
│   │   ├── postman.py
│   │   └── responses.py              # observed response shape -> claims
│   ├── runtime/
│   │   ├── client.py                 # httpx + budget + rate limit + recorder
│   │   ├── recorder.py               # sanitised interaction records
│   │   ├── budget.py                 # hard caps, method allowlist (§5)
│   │   └── auth/                     # none | api_key | bearer | oauth2_cc
│   ├── experiments/
│   │   ├── spec.py                   # Experiment protocol, ExperimentResult
│   │   ├── runner.py
│   │   └── probes/                   # reusable, parameterised
│   │       ├── pagination.py
│   │       ├── watermark.py
│   │       └── auth_failure.py
│   ├── report/
│   └── cli.py
│
├── corpus/<api-id>/                  # INPUTS, hand-authored + acquired
│   ├── api.yaml                      # identity, environments, auth, policy, budget
│   ├── experiments.yaml              # which experiments apply, with parameters
│   └── sources/                      # content-addressed artefacts + index.json
│
├── runs/<api-id>/<run-id>/           # RAW OUTPUTS, immutable
│   ├── manifest.json                 # code rev, config hash, budget, timings
│   ├── interactions.jsonl            # sanitised request/response records
│   ├── experiments.jsonl
│   └── log.jsonl
│
├── knowledge/<api-id>/               # DERIVED, append-only, rebuildable
│   ├── artifacts.jsonl
│   ├── evidence.jsonl
│   └── claims.jsonl
│
├── reports/<api-id>.md               # generated API Intelligence Report
├── mock_provider/                    # controllable adversarial API (§4.3) — pending approval
└── tests/
```

The invariant: **`corpus/` and `runs/` are facts; `knowledge/` is derived from them; `reports/`
and every resolved view are derived from `knowledge/`.** Deleting everything downstream of
`runs/` and rebuilding must be a no-op. That is enforced by a test.

---

## 3. What gets built in milestone 1 — and the hypothesis each abstraction tests

Per the mission's instruction to justify abstractions before building them. Three, no more.

### 3.1 `SourceArtifact → Evidence → Claim` (append-only store)

**Hypothesis:** heterogeneous API knowledge can be represented as atomic claims carrying uniform
provenance, without per-API special-casing.

**Falsified if:** representing an API requires free-text escape hatches, or claims whose meaning
depends on which API they came from. That would mean the atomic unit is wrong (Discovery 01
OQ-01) and would send us back to `Observation` or `Experiment` as the atom.

### 3.2 Closed predicate vocabulary

**Hypothesis:** a small, fixed predicate set spans behaviourally diverse APIs.

**Measured by:** predicates added per new API. Answers Discovery 01 OQ-06 (what is generic vs
provider-specific) with data instead of intuition.

### 3.3 Predicate vocabulary v0 (17)

```text
operation.exists                 filter.supported
operation.reachable              filter.boundary_inclusive
auth.scheme_required             ordering.guaranteed
auth.credential_location         collection.pagination_style
field.exists                     collection.pagination_termination
field.type                       collection.max_page_size
field.nullable                   ratelimit.signal
field.semantic_role              error.taxonomy
                                 deletion.observability
```

`field.semantic_role` deliberately carries the distinction Discovery 01 §11 identifies as the
most important in the product: `identifier`, `modification_time`, `creation_time`,
`soft_delete_flag`, `cursor`. It is a *candidate* role. Whether that role is **usable** is never
a claim — it is a capability gate result (§3.4). The three-level distinction (field exists /
field means modification time / field is a safe watermark) is therefore enforced by the type
system, not by convention.

### 3.4 `CapabilityGate`

**Hypothesis:** ingestion readiness is expressible as a declarative requirement set over claims,
rather than requiring bespoke reasoning per API.

**Falsified if:** every API needs a hand-written readiness rule — which would be strong evidence
that a universal connector abstraction is not achievable, itself a major product finding.

Gates in v0: `full_load`, `incremental_sync`, `deletion_detection`.

### 3.5 Explicitly not built in milestone 1

Resolved API Model as stored state; numeric confidence; graph database; LLM of any kind;
universal connector abstraction; ingestion plan schema; orchestration; web UI; auth strategies
beyond the four listed; Tier C support.

---

## 4. Corpus acquisition strategy

### 4.1 Selection is driven by a coverage matrix, not by vendor

Behavioural axes: auth type × pagination style × incremental mechanism × deletion semantics ×
rate-limit signalling × spec availability × error-structure quality.

`lab coverage` reports which cells are still empty. An API earns its place by filling an empty
cell. This operationalises the mission's "behavioural diversity over vendor count" as a check
rather than an intention.

### 4.2 Acquire snapshots now, even for APIs we will not study for months

Contract evolution (mission §6, Discovery 01 §15) cannot be studied retroactively. Every
acquired artefact is stored with URL, sha256, fetch timestamp and media type; re-fetching on a
schedule turns spec drift into free longitudinal evidence. **The clock starts when we begin
snapshotting**, so the cheapest high-value action available today is to snapshot broadly and
analyse later.

### 4.3 The corpus needs a controllable provider — and Discovery 01 §50 requires one

Discovery 01's own validation experiments cannot be run against third-party APIs:

- **Exp 2** requires observing that `updated_at` changes *after a record is modified*. That needs
  write access. Against a third-party production API it is out of the question under mission §10.
- **Exp 4** requires a case where documentation says offset, runtime shows cursor, and the
  customer says cursor. That contradiction has to be *constructed*.

The same applies to most of mission §18's edge cases: records mutated mid-extraction, cursor
expiry, token expiry mid-pagination, deletion between pages, clock skew, inclusive-vs-exclusive
boundaries. These are precisely the cases the product's reliability promise rests on, and none
of them are ethically or reliably provocable on someone else's API.

**Proposal:** a small FastAPI `mock_provider` with deliberately adversarial, configurable
behaviour and an intentionally *wrong* OpenAPI document. Every claim derived from it is tagged
`environment: simulated`, satisfying the mission's requirement to distinguish real provider
evolution from local simulation. Resolution rules must never let simulated evidence support a
claim about a real API — enforced by test.

This is a scope decision and I have flagged it in §7.

### 4.4 Candidate corpus

**Tier A (no credentials, milestone 1 + expansion)**

| API | Fills |
|---|---|
| GitHub REST | Link-header pagination, `since` filter, strong OpenAPI, rate-limit headers, conditional requests |
| PokéAPI | next-URL/offset pagination, **no modification timestamp at all** — the negative case |
| SWAPI | page-number pagination, weak spec |
| JSONPlaceholder | no pagination, no auth |
| REST Countries / Frankfurter | no pagination, date-keyed, tiny |
| Wikimedia REST | continuation tokens, strong docs |
| Countries GraphQL | non-REST behaviour |
| httpbin | failure-mode probing without burdening a real provider |

**Tier B (credentials required — see §7)**

| API | Fills |
|---|---|
| Stripe (test mode) | cursor pagination, `created` filters, excellent OpenAPI, sandbox writes |
| HubSpot (dev account) | `after` cursor, `hs_lastmodifieddate`, **archived flag → soft delete** |
| Zendesk (trial) | incremental export endpoints, **tombstones** |
| Shopify (dev store) | Link header + REST→GraphQL migration → real contract evolution |
| Jira Cloud (free) | offset pagination, JQL, awkward timestamps |

**Tier C (customer/consulting):** deferred, per mission §3.

---

## 5. Safety policy — encoded, not documented

Enforced in `lab/runtime/`, not left to reviewer diligence:

- **GET/HEAD only** against any non-simulated API. Other methods require explicit per-API opt-in
  in `api.yaml`, available only for sandboxes and `mock_provider`.
- **Host allowlist** derived from `api.yaml`. Requests to unlisted hosts fail closed.
- **Hard per-run request budget** and per-host rate cap, recorded in the run manifest. Exceeding
  the budget aborts the run rather than throttling silently.
- **Auth failure probes use exactly one deliberately-invalid credential per case.** Never
  enumeration, never a second guess. This is behaviour characterisation, not credential testing.
- **Secrets never enter artefacts.** Redaction runs at the transport layer with an explicit
  header capture allowlist, so a new header cannot leak by default. Credentials come from the
  environment; `api.yaml` holds only references.
- No probing of private resources, no bypassing authentication, no security testing.

---

## 6. First three experiments

Each maps to a Discovery 01 §50 validation experiment, and each is run against APIs chosen to
maximise disagreement. Milestone 1 APIs: **GitHub REST**, **PokéAPI**, **mock_provider**.

### X-01 — Pagination contract
*Discovery 01 §50 Exp 3, and Exp 4 via the mock provider.*

**Hypothesis:** paging until the documented termination signal yields a complete, duplicate-free
result set, and the pagination mechanism is determinable from runtime behaviour alone.

**Procedure:** page a bounded collection at several page sizes; compare collected count against
any reported total; check the id multiset for duplicates and gaps; test ordering stability across
page sizes; observe the final and empty page; request a page size above the documented maximum
(clamp or error?); replay a used cursor; submit a malformed cursor.

**Produces:** `collection.pagination_style`, `.pagination_termination`, `.max_page_size`,
`ordering.guaranteed`.

**Why these three APIs:** GitHub uses Link headers that OpenAPI does not describe — a documented
vs observed gap. PokéAPI exposes `next` as a URL. The mock provider's OpenAPI will claim offset
while the runtime returns a cursor, constructing Discovery 01 §50 Exp 4 exactly.

**Model success criterion:** the store holds the documentation claim, the runtime claim, and (for
the mock) a customer-statement claim simultaneously, and the resolver reports an explicit
contradiction without any of the three being overwritten.

### X-02 — Watermark validity
*Discovery 01 §50 Exp 2, and OQ-04 — the most important experiment in milestone 1.*

**Hypothesis:** "field X is a safe incremental watermark" decomposes into independently
falsifiable sub-claims, and most APIs fail at least one.

Sub-claims, in strictly increasing evidence strength:

1. the field is present on every observed record;
2. it parses as a timestamp — precision and timezone recorded;
3. **it advances when a record is modified** — requires a mutation, so provable only on
   `mock_provider` or a Tier B sandbox;
4. a server-side filter on it exists and actually filters;
5. the filter boundary is inclusive or exclusive — determined by comparing membership at
   `since = t` against `since = t - 1s` for an observed `t`;
6. filter, ordering and pagination compose without loss;
7. duplicate timestamps across records exist — determines re-read risk at the boundary.

**Expected outcomes:** GitHub satisfies 1, 2, 4, 5, 7 but **not 3** without write access — which
is itself the finding: for most real APIs the decisive sub-claim is unprovable by observation
alone and must come from the provider or the customer. PokéAPI fails at 1 and must yield the
positive conclusion *"no incremental mechanism exists"* rather than an empty gap. The mock
provider is the only place sub-claim 3 gets proven, and where a deliberately non-monotonic
`updated_at` can be used to confirm the framework catches it.

**Model success criterion:** the system distinguishes *candidate modification field* from
*validated watermark*, and the `incremental_sync` gate reports precisely which sub-claim is
missing for each API.

### X-03 — Multi-source representation
*Discovery 01 §50 Exp 1.*

**Hypothesis:** the claim/evidence model can represent agreement, silence, and contradiction
across OpenAPI, documentation, runtime and customer statement without losing meaning.

**Procedure:** for GitHub, extract claims from OpenAPI, then from runtime, and diff them per
predicate. Classify every predicate into: agreement, documented-only, observed-only, or
contradiction. For the mock provider, add a customer-statement source that contradicts its
OpenAPI.

**Produces:** the first real measurement of Discovery 01 §18 — which sources actually carried
which knowledge — and the first `docs/findings/` entry.

**Model success criterion:** no claim is overwritten; every predicate lands in exactly one of the
four classifications; the resolved view is reproducible from the claim set alone.

**Queued next (not milestone 1):** X-04 auth failure taxonomy — whether 401/403/429 are
distinguishable from the response alone. GitHub's rate-limit response is a promising documented
vs observed candidate, but it is a *hypothesis to test*, not something to assert in advance.

---

## 7. Decisions taken (2026-08-11)

| Question | Decision | Consequence |
|---|---|---|
| Store confidence and resolution, or derive them? | **Derive, never store** (§0.2) | `Claim` has no `confidence` or `resolution` field; a test enforces it |
| Is `mock_provider` in scope? | **Yes** (§4.3) | X-02 sub-claim 3 and Discovery 01 §50 Exp 4 became runnable; it is the only environment where either passes |
| Which Tier B credentials? | **None for now** | Corpus is credential-free. `IN-3` is unprovable on both real APIs, which produced §1 of the findings |
| Depth or breadth first? | **Depth** | GitHub + PokéAPI + mock, all three experiments, 26 requests total |

The Tier B decision is now the binding constraint: Findings 0001 §9 recommends
obtaining one sandbox with write access before expanding the corpus.

### Original open questions, for the record

1. **Is `mock_provider` in scope?** I recommend yes. Without it, Discovery 01 §50 Exp 2 and
   Exp 4 cannot be run at all, and X-02 sub-claim 3 — the decisive one — stays unprovable.
   Cost is roughly a day.
2. **Which Tier B credentials can we obtain?** Stripe test mode and HubSpot developer accounts
   are free and self-service, and between them cover cursor pagination, sandbox writes, and soft
   delete. This determines whether the corpus can reach deletion semantics at all in the next
   milestone.
3. **Depth or breadth first?** Discovery 01 §52 makes Discovery 02 (claims → resolution →
   capability readiness) the next investigation, and it is blocked on having real claims to
   resolve. I recommend depth-first: three APIs, model stressed hard, then expand the corpus.

Also: Technical Discovery 01 should be committed to `docs/discovery/01-knowledge-sources-to-knowledge-model.md` — I have not transcribed it, and the repository should carry its founding document.
