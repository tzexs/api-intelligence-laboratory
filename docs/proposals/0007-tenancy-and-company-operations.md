# Proposal 0007 — tenancy, and where company operations live

*Status: decided and **implemented** — R1, R2, R3 and R5 below shipped; R4
(migrations) is still open. The decision was delegated. Two questions were asked
together — "should each organisation get its own (NoSQL) database?" and "where do
we track the AI agents building the company?" — and they turn out to have
opposite answers. One argues for staying in a single database; the other argues
for a second one that this schema never learns about.*

---

## Decision 1 — one PostgreSQL, shared tables, row-level security

**Not a database per organisation. Not a document store.** The isolation concern
behind the question is right and it is the reason the mechanism already in
`lab/db/engine.py` was built.

### Why not a database per organisation

The reason given for wanting one was *"we will want to store which APIs they are
using"* — and that is precisely the thing per-tenant databases make harder.
Storing it is easy either way. Using it is not, because the question that gives
the data its value is **across** organisations, not inside one:

```sql
select provider, auth_mode, count(distinct workspace_id) as workspaces
from api group by 1, 2 order by workspaces desc;
```

That is "which API is being independently re-added by different people" — the
strongest signal for what belongs in the Store, and one of the two questions
[Proposal 0005](0005-data-model.md) says the database exists for. With one
database per partner it does not exist anywhere: each database holds one
organisation, so `count(distinct workspace_id)` is always 1 inside it. The query
becomes N connections and a merge in application code.

**When it would be right anyway:** a specific contract demanding it, or an
erasure obligation where deleting one customer must be a `DROP DATABASE`. Those
are real. The shape then is *transactional store per tenant + one central
warehouse fed by projections* — which is the "Warehouse, later" item Proposal
0005 already left open — and the warehouse is what gives the query above back.
That is a response to a contract, not a starting position.

### Why not a document store

Three guarantees are load-bearing and already in use:

| guarantee | what it holds up |
|---|---|
| Row-level security | The failure mode. Today a query that forgets its filter returns **nothing**; without RLS it returns **everything**. Isolation goes back to being application code. |
| Unique indexes | `(provider, email)` on `account_identity` is what makes one Google address open exactly one account. Without it, "sign in with Google" is a question with two possible answers. |
| `ON DELETE SET NULL` + the natural key beside the FK | What makes "this project references an API that is gone" a state to render rather than an error. `project_api`, `run`, `plan`, `load` all depend on it. |

And the flexibility a document store would buy is already here: `api_shape.protocols`,
`connection.config`, `observation.findings`, `saved_request.parameters` and
`project.tags` are documents today. They were declared with SQLAlchemy's generic
`JSON`, which renders PostgreSQL's `json` — source text, no index, a reparse per
row. **Changed in this proposal** to `JSON().with_variant(JSONB(), "postgresql")`,
matching the `BigId` idiom two lines above it, so those columns can be
GIN-indexed and asked `@>`. The docstring already claimed JSONB; now it is true.

The genuinely document-shaped thing in this system — the evidence tree, content
addressed, immutable, append-only, reviewable by a person — does not want a
document database either. It wants object storage, with the row holding the
pointer and the `sha256`.

### What had to happen before this decision was safe

This was the honest answer to *"does it carry any risk?"*: the architecture was
right and **nothing enforced it**. Four of the five are now done, and running
them turned up a correction to this proposal's own first draft.

| # | what | state |
|---|---|---|
| **R1** | **RLS was `ENABLE`d, never `FORCE`d.** PostgreSQL exempts a table's *owner* from its own policies, so an installation whose application connects as the role that ran `bench db init` had **no isolation at all**. `apply_row_level_security` now issues `FORCE` as well. | **done** |
| **R2** | **The sync ran unscoped.** With policies enforced, a policy carrying `USING` and no `WITH CHECK` uses `USING` for writes too, so every insert into the seven scoped tables was refused. `sync_workspace` now runs in two transactions: `organisation` and `workspace` unscoped (neither carries a policy), then everything else scoped to the workspace it just created. | **done** |
| **R3** | **`input_event.workspace_id` was nullable.** An enforced policy refuses a NULL rather than storing an invisible row, and `record_event` swallows failures — telemetry would have stopped silently. The column is now `NOT NULL`, and an event nobody can attribute goes to a seeded `system-unattributed` workspace. "Unattributed" is a workspace here rather than an absence, deliberately unlike `run.project_id`, because this is the column tenancy is enforced on. | **done** |
| **R4** | **There are no migrations.** `create_all` adds missing tables and silently ignores changed columns. This proposal alone changed a column to `NOT NULL` and nine columns to `jsonb`; neither reaches a database that already exists. Alembic before the first customer. | **open — and now the blocker** |
| **R5** | **Nothing tested that isolation held.** `tests/test_tenancy.py` now makes six assertions against a real PostgreSQL, and `compose.yaml` provides one. | **done** |

### The correction: `FORCE` is necessary and not sufficient

The first draft of this proposal said `FORCE` made forgetting the role
separation "survivable". **That was wrong**, and running the tests is what found
it. PostgreSQL has three exemptions from row security and `FORCE` closes exactly
one:

| exemption | closed by `FORCE`? |
|---|---|
| the table's owner | yes |
| `SUPERUSER` | **no — and nothing can close it** |
| `BYPASSRLS` | **no — and nothing can close it** |

So the most careless connection string available — the cluster's bootstrap
superuser, which is what every quick-start hands you, and what this repository's
own `compose.yaml` creates as `lab` — ignores every policy no matter how they
are written. The first run of `tests/test_tenancy.py` passed four assertions it
should have failed, for exactly that reason.

Two things came out of it:

- **`bypasses_row_level_security(engine)`** asks the database whether the
  connecting role is a superuser or has `BYPASSRLS`, and `bench db init` now says
  so in red — the same way it already says a SQLite file is not enforcing
  tenancy. The class of mistake is identical and this one is much harder to
  notice, because everything works.
- **`tests/test_tenancy.py` connects as a non-superuser `app` role**, never as
  the owner, and its first assertion is that the role does not bypass. A tenancy
  test that runs as a superuser passes against a database with no isolation at
  all; guarding it is what stops these tests becoming decorative.

**The deployment rule, stated properly:** DDL runs as an owner or migration role;
the application connects as a role with **neither `SUPERUSER` nor `BYPASSRLS`**,
owning nothing. `FORCE` is the belt for the case where those two collapse into
one non-superuser role. The grant set is written out in `APP_GRANTS` in the test.

### Containers, and only the part that was actually decided

"Should we use Docker" hides three questions. A reproducible development
environment is already answered by `uv`. Deployment is still deferred — it is not
a packaging decision, because an ephemeral filesystem loses accounts and
telemetry on redeploy, which forces PostgreSQL, which forces migrations (R4),
which do not exist.

`compose.yaml` answers the middle one only: **process isolation, which became
real the moment PostgreSQL was involved.** It exists so that the sentence
*"row-level security executes for the first time in production, having never run
anywhere"* stopped being true. It is not a deployment artifact and says so in its
first line.

---

## Decision 2 — company operations is a separate system, and this schema never learns about it

There are no agents acting inside the product today. The fleet that exists builds
the company, from its own repository, and touches no customer workspace.

That makes the boundary clean, and it is worth writing down before it is not:

> **The boundary is on the data, not on the agent.** The same agent binary may
> one day run on both sides — working in the product repository (company
> activity) and inside a customer workspace (customer data). An boundary drawn
> around *which agent* leaks the first time one is reused. A boundary drawn
> around *whose data it touched* does not.

### What it is

Its own repository, its own database, and — because it was confirmed that it does
**not** need to cross with product usage — no reference between the two systems
at all. Not a foreign key, not an id. They do not know about each other.

That is a stronger version of the precedent already set: the Store is its own
service, and `api.store_listing_id` is deliberately not a foreign key because a
constraint across a service boundary makes this database refuse to start while
that one is being deployed. Here there is not even an id to hold.

### Why not a few tables in the product database

Different lifecycle, different access control, different retention, different
people reading it. And decisively: the product database is a customer-data
database. Putting company operations in it means every company question is a
query against customer data, and the first person who needs "how much did the
agents cost last month" needs a credential to the tenant store to find out.

### The shape, kept small

Two tables, and a third deferred until something asks for it.

| table | what it holds |
|---|---|
| `agent` | The registry. Key, name, repository, model id, prompt version. An agent has a version and a provenance; that is what makes two runs comparable. |
| `agent_run` | One invocation. Which agent, what it was asked, which repository and commit it acted on, started/finished, outcome, input and output tokens, cost. |
| *`agent_step`* | Deferred. Per-turn tool calls. Worth having when somebody asks "where did it loop", and not before. |

The column that earns its place is the one about failure. `input_event.error`
exists in the product because **our own error sentences are the thing most likely
to send somebody in circles**; the same is true of our own instructions and an
agent, and `agent_run.outcome` plus what it was refused is how that becomes
measurable rather than anecdotal.

Technology: PostgreSQL, for one reason only — it is what the team already
operates. The questions here are aggregations over an append-only log, nothing
depends on the choice, and SQLite would genuinely do until it does not. This is
the one place in either decision where the answer barely matters.

### What it must never contain

No workspace id, no customer name, no API from a customer's corpus, no credential
or reference to one. If a company-side agent ever does work inside a customer
workspace, that work is product data and is recorded in the product database as
an `input_event` like any other actor's — see
[Proposal 0006 §9, question 3](0006-data-engineer-agent.md).

---

## Changed in this repository as part of this proposal

| file | change |
|---|---|
| `lab/db/engine.py` | `FORCE ROW LEVEL SECURITY`; `bypasses_row_level_security()`; `UNATTRIBUTED_SLUG` and the workspace `create_all` now seeds |
| `lab/db/models.py` | `Json = JSON().with_variant(JSONB(), "postgresql")` on the nine document columns; `input_event.workspace_id` is `NOT NULL` |
| `lab/db/sync.py` | `sync_workspace` runs in two transactions so it can write under an enforced policy |
| `lab/db/telemetry.py` | an event with no workspace resolves to the unattributed one instead of writing NULL |
| `lab/bench/cli.py` | `db init` reports a role that bypasses RLS; `db stats` walks the workspaces, because it is the one operator question that legitimately spans tenants |
| `tests/test_tenancy.py` | new — six assertions, as a non-superuser role, against a real PostgreSQL |
| `compose.yaml`, `docker/postgres-init.sql` | that PostgreSQL, and the `app` role the tests connect as |
| `pyproject.toml` | a `postgres` extra for the driver, separate from `db` |

Verified end to end against the container, connecting as `app` with policies
enforced: `bench db sync` mirrored 17 APIs, 820 endpoints, 2 092 parameters, 227
runs and 418 observations, and `bench db stats` returned the same totals through
the per-workspace walk. The SQLite suite is unchanged at 1 136 passing.
