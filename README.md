# Forge API

An empirical research environment for a future API ingestion platform. **Not the
product.** Its job is to generate evidence about how unfamiliar APIs can be
ingested safely, so that the evidence determines the architecture rather than
the other way round.

The research question:

> Given an unfamiliar API, what is the minimum knowledge required before we can
> safely generate an executable ingestion plan?

The chain:

```text
API sources → evidence → observations → patterns → required knowledge → ingestion plan
```

**Start here:** [Findings 0001 — Milestone 1](docs/findings/0001-milestone-1.md)
is the research output. [Discovery 01](docs/discovery/01-knowledge-sources-to-knowledge-model.md)
is the founding document; [Proposal 0001](docs/proposals/0001-laboratory-design.md)
is the design that responds to it.
[Findings 0005](docs/findings/0005-experimental-bench.md) covers the experimental
bench; [Findings 0006](docs/findings/0006-executable-surface-audit.md) audits what
the corpus can actually call; [Findings 0007](docs/findings/0007-workbench-execution-states.md)
replaces the "executable" boolean with eleven separately-answered states.

---

## The one idea everything rests on

Three statements that look similar and are not:

```text
the field `updated_at` exists
    ≠  `updated_at` represents modification time
        ≠  `updated_at` is safe to use as an incremental watermark
```

The first is a claim any parser can make. The second is a claim documentation can
support. The third is **not a claim at all** — it is a capability gate, and it
requires evidence that a document cannot provide. The type system enforces the
distinction so it cannot erode by convention drift.

Everything else follows from that: claims are immutable and carry provenance,
confidence is derived rather than stored, and a capability's unsatisfied
requirements *are* the answer to the research question.

---

## Quick start

```bash
uv sync
```

Run the whole pipeline against the controllable provider (no network, no credentials):

```bash
uv run uvicorn mock_provider.app:app --port 8099 &
uv run lab acquire mock_provider && uv run lab extract mock_provider && uv run lab run mock_provider
```

Then look at what it concluded and what it refuses to conclude:

```bash
uv run lab gates mock_provider
```

```bash
uv run lab report mock_provider
```

Run the tests:

```bash
uv run pytest
```

That suite is hermetic — every seam has an in-process fallback, so it needs no
network, no database and no containers. The tests that check the real thing
instead of the fallback (row-level security on PostgreSQL, Redis, S3) skip
unless you start the services and name them:

```bash
docker compose up -d
LAB_TEST_POSTGRES_URL='postgresql+psycopg://lab:lab@localhost:55432/lab_test' \
LAB_TEST_REDIS_URL='redis://localhost:56379/0' \
LAB_TEST_S3_ENDPOINT='http://localhost:59000' \
AWS_ACCESS_KEY_ID=forge AWS_SECRET_ACCESS_KEY=forge-secret \
  uv run --extra postgres --extra redis --extra s3 pytest
```

[compose.yaml](compose.yaml) is a test fixture, not a deployment artifact, and
says so at the top. Skipping is deliberate: a suite that fails because Docker is
not running teaches people to ignore it.

Note the extras. A plain `uv sync` carries what the workbench needs to answer a
request — SQLAlchemy and Alembic included, through the `app` dependency group —
and nothing a deployment chooses: the warehouse drivers, Redis and S3 are extras
with working fallbacks, so name the ones you want (`uv sync --extra snowflake`)
or `uv run --extra` them per command. `bin/serve` keeps what you add and says
which are installed.

The workbench keeps a database, and settles its schema at start: an empty one
is migrated to head, a laptop file that is behind is brought forward in place,
and a deployment that is behind is refused with the command that fixes it. So
nothing has to happen before `bench serve` on a laptop, and nothing happens to
a deployment's schema except by an operator, on purpose:

```bash
uv run bench db init            # an empty database, to head
uv run bench db upgrade         # a database with a revision, to head
uv run bench db stamp head      # a database built before the migrations existed
```

All three are Alembic, pointed at the repository's revisions and at whatever
`LAB_DATABASE_URL` names. `create_all` — which `db init` and the first start
used to be, and which adds missing tables while silently ignoring changed
columns — is a test fixture now;
[tests/test_tenancy.py](tests/test_tenancy.py) asserts it and the migrations
still produce the same isolation, because autogenerate compares tables and
columns and cannot see a row-security policy.

---

## Two subsystems

**`lab`** is the milestone-1 pipeline: it turns sources into claims, resolves
them, and reports what a capability still lacks. **`bench`** is the experimental
bench added for the PoC ([Findings 0005](docs/findings/0005-experimental-bench.md)):
it investigates one endpoint at a time and stops one layer earlier, at

```text
DOCUMENTATION / CONFIGURATION → REQUEST → RUNTIME EVIDENCE → OBSERVATION
```

Nothing in `bench` emits a claim, resolves a conflict, or scores a confidence.
It produces the evidence those decisions should eventually be made from. It
shares `lab.runtime` and `lab.core.redaction` wholesale, so both inherit one
implementation of the safety policy.

The workbench also carries a **Store**: every API it knows, each with its
state — ready to call, documented, or described — searchable and filterable,
with one button that puts one in your own library. A catalog of 496 APIs
across Brazil, Europe and the United States (`lab/store/catalogs/`) is the
shelf; `bench store prepare` finds each one's OpenAPI document — one shipped
with the catalog, one apis.guru lists, one on its own pages — and reads it
into the database, operations and all; `bench store approve` builds one into
the corpus, and `bench store build` builds an entry no document describes
from what the Store knows plus a base URL and the first endpoints typed by the
owner. Who holds what, and what a document says, are recorded in the database
rather than in files —
[workbench.md §14](docs/workbench.md#14-the-store-and-my-library) says why.

```bash
bench list                              # every API, and how much of it is configured
bench import elexon                     # OpenAPI -> 318 endpoint definitions
bench endpoints elexon --grep NONBM
bench show elexon get__datasets_NONBM   # what is documented, and what is `unknown`
bench plan elexon get__datasets_NONBM   # the exact request, sending nothing
bench run elexon get__datasets_NONBM
bench run elexon --all -x basic
bench evidence elexon
```

Also mounted as `lab bench …`. It is a separate verb because `lab run <api>`
already means "execute the collection experiments and emit claims".

### The browser interface

The same bench with a browser in front of it, for the loop that is tedious from
a CLI: fill parameters, preview, execute, read the response, run an experiment,
compare against the last run.

```bash
bin/serve
```

Then <http://127.0.0.1:8765>. The script installs what `uv.lock` says, loads
`.env.local` if there is one, says who holds the port if somebody does, and
starts the workbench; `uv run bench serve` is the same thing without the first
three. `bin/serve --fresh-db` moves a `workbench.db` aside first, for the day
the workbench refuses one from before the migrations. Guide:
[docs/workbench.md](docs/workbench.md).

It is a *consumer* of `lab/bench` — there is no HTTP client in `lab/workbench`,
so every request it sends is planned, budgeted, allowlisted, rate-limited,
redacted and recorded exactly as the CLI's are, into the same evidence tree.
[tests/test_workbench.py](tests/test_workbench.py) asserts that a request the
bench refuses is still refused when it comes from the browser.

---

## Commands

| Command | What it does |
|---|---|
| `lab corpus` | List and validate every `corpus/*/api.yaml` |
| `lab acquire <api>` | Snapshot declared sources, content-addressed |
| `lab extract <api>` | Deterministic claims from acquired artifacts |
| `lab run <api>` | Execute experiments, capture evidence |
| `lab gates <api>` | Capability readiness, and exactly what is missing |
| `lab report <api>` | Generate the API Intelligence Report |
| `lab coverage` | Which behavioural cells the corpus still lacks |
| `lab verify` | Store integrity: every claim traceable, every artifact intact |
| `lab rebuild <api>` | Re-derive static claims and report any drift |
| `lab predicates` | The closed vocabulary and its change history |
| `bench export <dir>` | Write this workspace's rows out as YAML to read and diff. Export-only |

---

## Layout

```text
docs/discovery/     Technical Discovery documents (the founding inputs)
docs/proposals/     Design proposals responding to them
docs/findings/      Cross-API synthesis — the actual research output

lab/core/           Predicates, artifacts, evidence, claims, append-only store
lab/resolve/        Resolution, confidence, conflicts, open questions — all pure
lab/capabilities/   Capability gates and readiness evaluation
lab/acquire/        Corpus registry and source acquisition
lab/extract/        OpenAPI, Postman, statements, observed responses
lab/runtime/        Budgeted, recorded, rate-limited HTTP  (shared with the bench)
lab/experiments/    Experiment protocol, runner, probes
lab/report/         API Intelligence Report generation

lab/bench/          The experimental bench: endpoint definitions, planning,
                    structural inspection, experiments, evidence
lab/workbench/      The browser interface over it. No HTTP client of its own.

lab/db/             The platform schema, migrations, sync and audit
lab/access/         Accounts, sessions, invitations, permissions
lab/platform/       Cache, object storage, run queue, worker — each one a seam
                    with a correct single-process fallback
lab/warehouse/      The systems a connection reaches: Snowflake, PostgreSQL,
                    Redshift, Databricks, BigQuery, Synapse — one record each
compose.yaml        PostgreSQL, Redis and MinIO for the tests. Not a deployment

corpus/<api>/       INPUTS: api.yaml, statements.yaml, content-addressed sources
corpus/<api>/endpoints/   The documented surface, one YAML per operation
corpus/<api>/bench.yaml   Per-API investigation defaults (optional)
runs/<api>/<run>/   RAW OUTPUTS from `lab run`: manifest, interactions, experiments
evidence/<api>/<run>/     RAW OUTPUTS from `bench run`: manifest, interactions, observations
                    An object store instead when LAB_S3_BUCKET is set, so a run
                    outlives the machine that made it (Proposal 0014)
knowledge/<api>/    DERIVED: artifacts.jsonl, evidence.jsonl, claims.jsonl (append-only)
reports/            Generated reports
mock_provider/      A deliberately adversarial API with a deliberately wrong spec
```

The two run trees are separate because `lab report` reads every directory under
`runs/<api>/` as a milestone-1 experiment run. Sharing the tree would silently
mix two subsystems' records into one report.

The invariant: **`corpus/` and `runs/` are facts; `knowledge/` derives from them;
reports and every resolved view derive from `knowledge/`.**

---

## Design decisions worth knowing before reading the code

**Nothing derived is ever stored.** There is no `confidence` field and no
`resolution` field anywhere in the store. Both are pure functions over the claim
set, evaluated in a `ValidityContext`. Consequences: overwriting a contradicted
claim is impossible rather than discouraged; "what did we believe on date X" is a
query; and changing a parser produces a visible diff in conclusions across the
entire corpus.

**The predicate vocabulary is closed.** 17 members, versioned in code. A
free-string predicate space is a universal API ontology arrived at by accident.
Adding one requires a real API that cannot be represented without it, and the
addition is recorded — so *predicate churn per new API* becomes a research
output rather than a design risk.

**Evidence quality is claim-specific.** There is no universal
`observed > documented > customer` ordering. Observing a field is near-conclusive
that it exists and says nothing about what it means, so the authority table is
per predicate. It is a pre-registered prediction, scored against the corpus in
[Findings 0001 §3](docs/findings/0001-milestone-1.md).

**Safety is code, not documentation.** GET/HEAD only against anything not
explicitly opted in; host allowlist; hard request budget that aborts rather than
throttles; transport-level redaction with a default-deny header allowlist;
exactly one fixed invalid credential for auth-failure probes, never enumeration.
Write access is refused at corpus-load time for any non-sandbox environment.

**Simulated evidence cannot support a real conclusion.** The mock provider's
claims are asserted in `environment: simulated`, and context matching is exact.
Enforced by [tests/test_isolation.py](tests/test_isolation.py).

**No AI in milestone 1.** The heuristics in
[lab/extract/heuristics.py](lab/extract/heuristics.py) are deliberately shaped as
the layer a model will eventually occupy: they emit `INFERRED` evidence at
authority 0, which can nominate a candidate for testing and can never lift a
conclusion on its own.

---

## Corpus

Eleven APIs, and the list is a rule rather than a directory listing:
`.gitignore` ignores everything under `corpus/` except the entries named there,
and `evidence/`, `knowledge/` and `runs/` follow the same names. Adding an API is
one reviewed commit; a directory that arrives any other way cannot be committed
by accident, and CI fails if one was forced in. `lab corpus` validates every
`corpus/*/api.yaml` and prints tier, role and what has been acquired. The three
that founded the corpus, with what each was chosen to fill:

| API | Tier | Fills |
|---|---|---|
| GitHub REST | A | Link-header pagination its own OpenAPI does not describe; `since` filter; rate-limit headers; strong specification |
| PokéAPI | A | Next-URL pagination, **no specification**, **no modification timestamp** — the negative case |
| mock provider | simulated | Constructed contradictions and the mission's edge cases, none of which can be provoked ethically on a third party |

The other eight — Elexon, Frankfurter, Nager.Date, Open Charge Map and its live
mirror, OCPI, Open-Meteo, SMARD — arrived with the experimental bench and carry
endpoint definitions and evidence runs. Three shells that carried neither
(ENTSO-E, OCPP, Overpass) left with the rule;
[docs/corpus/candidates.md](docs/corpus/candidates.md) says what it would take
to come back. `lab coverage` reports which behavioural cells remain empty. An
API earns its place by filling one — behavioural diversity, not vendor count.

---

## What this is deliberately not

No graph database, no universal API ontology, no LLM, no universal connector
abstraction, no ingestion plan schema, no orchestration. Those are open
questions, and Discovery 01 §46 is explicit that modelling everything before
knowing what execution needs is the main way this project could fail.

Storage for the **research record** is JSONL on the filesystem, git-tracked. If
querying becomes painful, DuckDB reads JSONL directly — an additive read-only
index over the same files, no migration.

There is now a database, and it answers a different question. It holds the
*platform*: who signed in, which workspace they belong to, who changed what, and
what a queued run was asked to do — things a browser interface needs and a file
tree cannot give ([Proposal 0007](docs/proposals/0007-tenancy-and-company-operations.md)).
It holds no claim, no artifact and no piece of evidence, so the invariant above
still stands: `corpus/` and `runs/` are facts, on the filesystem.

Whether the record itself should move is
[Proposal 0010](docs/proposals/0010-where-the-record-lives.md), and it is moving
in stages, and it has moved: a connection, a dataset, an authentication
profile, a declared secret reference, a project and everything inside one, and
an API somebody adds through the interface are all rows since
[Proposal 0013](docs/proposals/0013-the-workspace-leaves-the-repository.md),
written by their registries, attributed to whoever made them, and never files
in this repository (`connections/`, `datasets/`, `profiles/`, `secrets/` and
`projects/` are ignored). What a
workspace had as files is adopted into rows once, on the machine that has
them. A workspace belongs to whoever is signed in rather than to the directory, so
two accounts on one installation are two workspaces and the row-level
isolation has something to isolate. 0013 is also the plan for running this for
a hundred people — which services, which environments, and what remains.
The research record — `corpus/`, `runs/`, `evidence/`, `knowledge/` — stays on
the filesystem and in git until its own proposal says otherwise.
