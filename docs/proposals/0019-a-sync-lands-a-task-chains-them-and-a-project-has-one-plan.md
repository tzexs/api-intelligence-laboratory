# Proposal 0019 — a sync lands, a task chains them, and a project has one ingestion plan

*Status: design, agreed in conversation on 2026-09-14, the same day the owner
first used stage 5 of Proposal 0018 and read the project's tabs one by one.
Stage 1 of §6 landed the same day and is described in §8; §3.5 was added
that evening from the first run; stages 2–5 are not implemented. Every definition here is either the owner's words, something the
code already does under another name, or a question answered before the first
line is written.*

---

## 1. What the owner asked for

The project screen, read tab by tab, after 0018 landed:

> Activity: OK. API: OK (basicamente é o lugar onde vamos importar a conexão
> de API que criamos). **Saved Requests: O que seria isso? Não tá fazendo muito
> sentido pra mim.** Source Connection: Isso quando precisamos criar um loop e
> iterar dentro de algum id dentro de um dataset (…) O dataset geralmente vai
> ser um objeto especificamente do source connection. Destination Connection:
> OK. **Sync: Acho que vamos ter que ressignificar isso. Porque temos o
> ingestion plan. Que a princípio deveria ser criado através de um ou mais
> syncs.** Ingestion Plan: ainda não consegui testar mas por enquanto acho que
> a gente mantém.

> Outra coisa que vamos ter que adicionar vai ser as **tasks**. Que são as
> cadeias dentro do ingestion plan do projeto. Um ingestion plan é formado por
> tasks, e as tasks são as cadeias que são formados por syncs.

And, once the overlap in §2 was laid out:

> Se o sync é um saved request mais o destino, creio que podemos importar o que
> está em saved request para sync e usar só o sync adicionando o destino, a
> tabela e o record path. Acho que simplificamos mais assim.

Four questions were put to the owner and answered the same day:

1. *Is a sync on its own a task of one sync?* — **Sim.**
2. *Where does a task write?* — **Se for somente um sync escreve direto na
   tabela.** For a task of several: every sync writes, and the next sync reads
   the fields of the records the previous one just wrote, takes those ids and
   iterates. One rule for both cases, chosen because it is the simplest.
3. *One ingestion plan per project?* — **Sim.**
4. *Where do datasets live in the navigation?* — Connections opens **Source,
   Destination, API**; opening Source shows **Datasets** under it.

And, the same evening, after running the first sync and reading a 403:

> Acho que precisamos colocar a chave da API em algum lugar ou salvar como
> secret, da mesma forma que fizemos nas connections, entendeu? Entendeu
> também porque tô transformando as APIs em connections?

Confirmed as §3.5: a project imports **API connections**, a sync **calls
through one**, and the credential is the connection's rather than a choice
made per call.

---

## 2. Three things for one hierarchy

The hierarchy the owner describes — *plan ⊃ tasks ⊃ syncs* — already exists in
the code. It exists under other names, and with one layer too many.

| What the code has | What it is | Where |
|---|---|---|
| `SavedRequest` (table `saved_request`) | an endpoint with its values and the api connection it presents; **no destination** | `lab/projects/model.py` |
| `IngestionPlan` (table `plan`), called *sync* in the interface | one saved request **plus** a destination, a table and a record path | `lab/projects/model.py` |
| `Plan` (tables `ingestion_plan`, `ingestion_step`, `step_binding`), called *ingestion plan* | an ordered chain of steps with `for_each` over the previous step's output and bindings from earlier steps; several per project | `lab/projects/ingestion.py`, Proposal 0015 |
| `Dataset` (table `dataset`) | a read-only SQL query on a connection | `lab/datasets/model.py` |

So a saved request and a sync are two halves of one act — *call this, with
these values, and put the records there* — and the thing Proposal 0015 built
is exactly what the owner calls a task. Proposal 0015 §7.2 asked whether a
sync is a one-step plan and leaned towards keeping them apart; the owner's
answer 1 settles it the other way. The extra layer is "saved request", and it
goes.

---

## 3. The model

### 3.1 A sync is a call that lands

```
sync
 ├── what the caller chose          (was saved_request)
 │    ├── api, endpoint, target      — pointers, never a copy of the endpoint
 │    ├── connection                 — the api connection it presents
 │    ├── parameters, headers, accept, body, date window
 │    └── experiments, experiment config
 └── where the records land         (was plan)
      ├── destination                — the project's destination connection
      ├── destination_table
      └── record_path                — what the person confirmed
```

One row, one class, one word. Everything `saved_request` held moves into
`plan`, and the class `IngestionPlan` is renamed `Sync`, which is what the
interface has called it since Proposal 0015 took the name back. "Never a
snapshot of the endpoint" (data model §7) still holds: a sync stores what the
caller chose and resolves the rest fresh on every preview.

A sync with no destination chosen yet is a draft, exactly as a plan without one
was. That is what a request saved from the endpoint page becomes until somebody
says which table.

### 3.2 A task is a chain of syncs

The 0015 graph, renamed, with one kind fewer:

```
task
 ├── step  (ordered)
 │    ├── kind: sync | dataset
 │    ├── runs: a sync, or a dataset on the project's source
 │    └── for_each: null | a record path in the previous step's output
 └── binding
      ├── into:  which parameter of this step
      └── from:  a field path in a named earlier step's output
```

The three rules of 0015 §3 stand unchanged: a binding reads from an earlier
step only; `for_each` is a record path in the previous step's output; no
branching, no conditionals, no parallelism.

**Every sync writes.** Owner's answer 2. A sync step lands its records in its
own destination table, and the next step iterates those same records and binds
its parameters from their fields. The `write` step kind of 0015 disappears:
there is nothing for it to say that a sync does not already say. At execution
(out of scope here, §5) the records pass forward in memory; the tables are the
evidence of what passed.

**A sync on its own is a task of one sync.** Owner's answer 1. A sync that is
in no task appears on the ingestion plan as a one-step task, and nothing has to
be "promoted" to add a second step to it.

### 3.3 A project has one ingestion plan

Owner's answer 3. The ingestion plan is not a row somebody creates: it is the
project's tasks, in order, shown on one tab. What was several `ingestion_plan`
rows per project becomes the project's tasks. It has no schedule and no run
history — 0015 §5 stands, word for word.

### 3.4 A dataset is a question to the source

Unchanged as a thing: a read-only query on a connection, and the source a task
starts from when the ids come from a warehouse rather than from a search. What
changes is where it is found (§4).

### 3.5 A sync calls through an API connection

The gap the first run found. A project's *APIs* tab imported the API from the
corpus; a sync named that API; the credential was a separate choice, made on
the call's page under *Credential*, and a sync made without that choice went
out without a key. Open Charge Map answered 403 to it.

The owner's reading, confirmed: an API is a system you reach with a
credential, exactly as a warehouse is. So the thing a project imports is an
**API connection** (0018 §3.2: the API, the scheme, the key typed or a
Secret, and which operations it is for), and a sync **calls through one**:

```
project
 └── api connections              (was: apis)
      └── sync                    → calls through one of them
           ├── connection         — required; the API and the credential come from it
           └── endpoint, values, landing
```

- `project_api` references a connection, not an API. The API it is for is
  still written beside it, because that is what a listing shows and what an
  endpoint resolves against.
- A sync's `connection_id` is required at creation. The API is the
  connection's; an endpoint outside the connection's selection is refused by
  name, as 0018 §3.2 already does.
- On an endpoint page inside a project, *Credential* is not a choice when the
  project has exactly one connection for that API covering the operation —
  the common case — and is one only when it has several. With none, the page
  says the project has no connection for this API, and a run inside the
  project is blocked rather than sent bare.
- A public API is not exempt: it enters a project through an API connection
  with scheme `none`. One rule, one more connection to create.

**Migration.** Every membership takes the workspace's connection for its
API when there is one — the only one, or the first by key when there are
several. When there is none and the API declares no authentication, a
connection of scheme `none` is made and named after the API, because there
is nothing to get wrong. When the API declares a key, the row does not say
which header or parameter carries it, so the membership is left without a
connection — a state the screen renders, with the scheme prefilled for the
person to finish — rather than a guess that would send the key in the wrong
place. Every sync without a connection takes its project's connection for its
API.

---

## 4. What the interface becomes

**The project's tabs.** Activity · APIs · Source Connection · Destination
Connection · Syncs · Ingestion Plan. *Saved Requests* goes; what it listed is
on *Syncs*, drafts included and said to be drafts.

**The endpoint page.** *Save Request* becomes *Save as sync*: the project, a
name, and — when the project has a destination — the table, defaulting to the
endpoint's key, and the record path if one was confirmed. Without a
destination it saves a draft, and says so.

**The Syncs screen** (Workspace → Syncs) keeps its purpose: every sync in the
workspace, whichever project owns it. The *Ingestion plan* tab shows the same
rows from the project's angle, grouped into tasks.

**The left navigation.** Owner's answer 4:

```
Integrations
└── Connections
    ├── Source        → the source connections, and under it: Datasets
    ├── Destination   → the destination connections
    └── API           → the api connections
```

*Datasets* leaves the Workspace list. A dataset is a query on a source, and
that is where somebody looks for one.

---

## 5. What this must not become

**Not a scheduler, and not an executor.** 0015 §5 stands. Being able to draw
a task and being willing to run one unattended are different decisions, and the
second one needs the budget, the allowlist and the recorder to have opinions
about a hundred requests they currently form one at a time. Execution is its
own proposal, and this one changes nothing about what runs.

**Not a query language.** A binding is a field path out of a response somebody
looked at. The place to transform data is the warehouse the sync writes to.

**Not a second way to describe an API.** A sync points at an endpoint and
copies nothing from it — the rule that made re-importing a spec correct every
saved request at once corrects every sync at once.

**Not two doors to two things.** The Syncs screen and the Ingestion plan tab
show the same rows from two angles. If they ever disagree, one of them is
wrong, and the fix is in the reading, never a third row.

---

## 6. Staging

Four stages, each one pull request based on `master`, each leaving the
application whole.

| # | Stage | What lands | Why in this order |
|---|---|---|---|
| 1 | **A sync absorbs the saved request** | One migration: every `saved_request` column onto `plan`; each sync takes its request's values; a request no sync used becomes a draft sync under the request's own key; `saved_request` dropped. `IngestionPlan` → `Sync`; `/requests` and `/plans` routes → `/syncs`; the *Saved requests* tab goes; *Save as sync* on the endpoint page; export writes `syncs/`; tests and docs follow | The layer that confused the owner goes first, and everything after it names one thing fewer |
| 2 | **A sync calls through an API connection** (§3.5) | `project_api` references a connection; a sync's connection is required; the project's *APIs* tab lists and adds API connections; *Credential* on an endpoint page is a choice only among several; the migration gives every membership and every sync a connection | Found by the first run; a task chains syncs, so the sync's shape settles before the chain does |
| 3 | **A task** | `lab/projects/ingestion.py` and its tables renamed to task; step kinds `sync` and `dataset`; the `write` kind removed and every sync-step lands; a step's `runs` points at a sync; the panel says "task" | The graph is already built; this stage is a rename plus one kind fewer |
| 4 | **One ingestion plan per project** | The tab lists the project's tasks in order, a sync in no task drawn as a one-step task; no plan row to create | Depends on 3 for the word and on 1 for the rows |
| 5 | **The navigation** | Connections opens Source / Destination / API; Datasets under Source; the Workspace list loses *Datasets* | Independent of the rest; last because it is the cheapest to revisit after the owner has used 1–4 |

Execution of a task (0015 stage 5) is not in this proposal.

---

## 7. Answered before building

1. **A saved request two syncs shared.** Each sync takes its own copy of the
   values; a task step that pointed at the request points at the first of
   those syncs by key. The migration says which in its log line.
2. **A request no sync used.** Becomes a draft sync with the request's key and
   name, so a step that pointed at it still resolves.
3. **The default table.** The endpoint's key, lower-cased, which is what
   somebody types nine times in ten.
4. **Keys.** A sync keeps its key across the migration. Nothing that pointed
   at a sync by key changes.

---

## 8. Stage 1, as built (2026-09-14)

**One row.** `plan` is `sync` (revision `1541d6ab67e4`), with every column
`saved_request` had; `saved_request` is gone. The migration gave each sync its
request's values, made a request no sync named a draft sync under the
request's own key (suffixed when the key was taken), copied a request two
syncs shared into both and pointed a task step that named the request at the
first of them by key, and wrote a sync whose request was already gone to
`change_event` before dropping it — what the interface would have written had
somebody deleted it there. `ingestion_step.saved_request_id` is `sync_id` and
a step of kind `request` is of kind `sync`. `run.saved_request_key` and
`run.plan_key` named one thing after this, so they are `run.sync_key`. The
downgrade restores both shapes, one request per sync. Gate on PostgreSQL:
upgrade, check, one head, downgrade to base, upgrade, check — clean.

**One class.** `lab.projects.model.Sync` replaces `SavedRequest` and
`IngestionPlan`: the pointers, the caller layer, and the landing, with
`lands` saying whether a destination was chosen. The registry has
`create_sync`, `update_sync`, `delete_sync`, `load_sync`, `load_syncs`; an
export writes `projects/<id>/syncs/<id>.yaml`, and adoption reads that or,
for a tree written before this stage, joins `requests/` and `plans/` the way
the migration joined the rows. The ingestion module's step kind is `sync`.
`RunOrigin` says `sync`; a manifest that says `saved_request` still loads,
because evidence is append-only.

**One set of routes.** `GET`/`PUT`/`DELETE /api/projects/{id}/syncs/{sync}`,
`POST /api/projects/{id}/syncs`, `POST …/syncs/{sync}/run`. Every field of the
payload is optional so the endpoint page can send the call and the sync form
the landing without either repeating the other; creating one needs a name, an
API and an endpoint. `/requests` and `/plans` answer 404. `GET /api/syncs`
lists every sync with its project, and every project as a candidate with its
API count. The queue command is `bench queue enqueue <project> <sync>`.

**The screens.** The project's *Saved Requests* tab is gone; *Syncs* lists
every sync with its call, its destination, its record path and its table,
marks a draft, opens the call on the endpoint page, opens the landing on the
sync form, runs when ready and says what is missing when not. *New sync* asks
for the API, the endpoint (the name and the table default from it), and the
landing. On an endpoint page inside a project the button is *Save as sync*: a
new sync lands in the project's destination when it has one, in a table named
after the endpoint, and the toast says it is a draft when there is none.
`#/p/<project>/s/<sync>` opens a sync's call; `/r/` still works for old links.
The Syncs screen shows the call instead of a "source" and offers *Open the
call*; *New sync* there lists every project that has an API.

**What did not change.** The three rules of a task (0015 §3), resolution, the
CasePortal example (now two draft syncs and one chain), the record path as a
person's decision, and that nothing runs on save.

---

## 9. Stage 2, as built (2026-09-14)

**The membership is the connection.** `project_api` carries `connection_key`
and `connection_id` (revision `9f28e270bcd4`), the unique key is on the
connection, and `Membership.connection` may be `None`: a membership that still
needs an API connection, rendered as one, through which nothing is sent. The
migration did what §3.5 says: the workspace's connection when there is one,
the first by key when there are several, a `none` connection named after an
API that declares no authentication, nothing guessed for one that declares a
key; every sync without a connection took its project's.

**Adding.** `POST /api/projects/{id}/apis` takes `connection_id` — the API is
the connection's — or `api_id`, the library's *add*: the workspace's one
connection for the API, a `none` connection made for an API that declares no
authentication, a refusal naming the choice when there are several, and
otherwise a membership without a connection that says so. `DELETE …/apis/{ref}`
takes a connection id, or an API id while it names one membership.

**Calling.** On an endpoint inside a project, `credentials` offers the
project's connections for that API that cover the operation — not the
workspace's — and says which one is the `default` when exactly one is, or
why there is none. Preview goes through the default; execute, the sanity
check and a new sync refuse a call that has none or several and no choice,
in the sentence the page shows. A connection the project did not import is
refused by name. A sync's `connection_id` is required at creation, and a
sync without one is `connection_missing`.

**Screens.** The project's *APIs* tab lists connections, each with its API,
its scheme, its credential state and its operations; a membership without a
connection offers *Add a connection*, which opens the connection form at the
details with the API and its declared scheme filled in, and adds the saved
connection to the project. *Add API connection* lists the workspace's API
connections not yet in the project, then the library. The left column names
each membership for its connection. *Credential* on an endpoint page is a
line — *Calls through …* — when there is one connection, a chooser when
there are several, and a banner with the fix when there are none. *New sync*
picks an API connection and offers the operations it is for. Every API in the
catalog carries its `declared_scheme`, never a value.

**A public API** enters a project through a `none` connection, made for it
when it is added. One rule, one connection each.

---

## 10. Stage 3, as built (2026-09-15)

**The chain is a task.** `lab/projects/ingestion.py` is `lab/projects/tasks.py`;
`Plan` is `Task`; `ingestion_plan` is `task` and `ingestion_step` is
`task_step` (revision `774f53681fde`), with `step_binding` following the
rename. A step is of kind `sync` or `dataset`. The `write` kind is gone, and
with it the step's `connection_id`: every sync writes (§3.2), so a step that
only wrote had nothing to say. A write step that existed is written to the
change log under its task — the step it was, and what it named — and dropped;
the other steps keep their order. The routes are `/api/projects/{id}/tasks`,
`…/tasks/{task}`, `…/tasks/{task}/resolve` and `…/tasks/example`; the project
payload carries `tasks` and `task_errors`; an export writes `tasks/`; the
command is `bench db example-task`. The panel and the form say task, offer
the two kinds, and nothing else changed in how a task is drawn or resolved.

---

## 11. Stage 4, as built (2026-09-23)

**The project has one ingestion plan, and it is the tasks.** No row, no
route and no migration: the project payload carries `plan`, a list the
*Ingestion Plan* tab draws top to bottom. Each entry is a task, or a sync no
task runs drawn as a task of one step — the owner's first answer — with
`alone: true`, no task id, and `sync_id` naming the sync. A lone entry says
what its sync still needs (`draft`, `missing`, `ready_to_run`, taken from the
sync itself), and its actions open the call or start a task whose first step
is that sync; a task's entry keeps *Resolve*, *Edit* and *Delete*. Deleting a
task gives its syncs back to the plan, each alone again.

**Order.** Creation order, tasks and lone syncs together. The plan has no
schedule and no run (0015 §5 stands), and an order somebody set would be a
promise the application could not yet keep; it belongs to the stage that
runs a task. The tab's badge counts the entries.

**Found on the way.** The task form's *Add step* still created a step of the
kind `request`, gone since stage 3, so a fresh step offered no sync to choose
until its kind was toggled. A new step is a `sync` step now.
