# Proposal 0015 — the ingestion plan is a graph

*Status: stages 1 to 4 of §6 implemented on 2026-09-09 — the rows, the
model and its three rules, the registry, the routes, the export; the read-only
panel as an "Ingestion Plan" tab inside a project; and resolution, which shows
what each step would send with a bound value drawn as where it comes from, and
checks every binding and every `for_each` against the earlier step's documented
response. Stage 5 (execution) is as designed below. The CasePortal example is one
click on the tab ("Add the CasePortal example") as well as `bench db example-plan`. `bench db example-plan` seeds the CasePortal chain of Proposal
0017 §4 so the panel has something real to draw. This proposal takes the name "ingestion plan" back:
what carried it is a sync, and is called one in the interface, and the name is
free for the thing it was always reaching for. The rename of the sync was
Proposal 0019 stage 1 (2026-09-14): the sync is `Sync`, table `sync`, route
`/syncs`, and it absorbed the saved request; a step of kind `sync` runs one.
0019 stage 3 (2026-09-15) named the graph a task: `lab/projects/tasks.py`,
the `task` tables, `/tasks`, and no `write` step, because every sync writes.*

---

## 1. What the owner asked for

> Ao invés de Ingestion Plan vamos chamar de Syncs também. Ingestion Plan vai
> ser algo mais complexo que vamos trabalhar depois. Basicamente vai ser como
> vamos loopar os endpoints usando tanto um endpoint para puxar outro quanto
> para usar as fontes para loopá-las.
>
> Sempre quando entrarmos dentro de um projeto, tem que ter uma aba chamada
> Ingestion Plan com painel visual, onde a gente consiga loopar e movimentar as
> conexões que estão dentro do projeto, as APIs e o destination. Como se a
> gente conseguisse ver todo o caminho que rola.

Two things, and the first is the reason the second is worth building.

**An ingestion plan is a loop.** Not "a source, a destination and a record
path" — that is a sync, and it is one call. A plan is: call this endpoint, and
for every record it returns, call that one; or read this dataset, and for every
row in it, call that endpoint with a value from the row. The output of one step
is the input to the next, many times over.

**A picture is how you read one.** A loop of three steps written as a form is
three forms and a diagram in somebody's head. The panel is not decoration; it
is the only representation in which "what actually happens" is legible at a
glance.

---

## 2. What already exists, and what does not

The pieces are further along than the absence of the feature suggests.

| | |
|---|---|
| A project holds APIs, connections and destinations by reference | exists, rows since Proposal 0013 |
| An endpoint's parameters, with types and where they go | exists — `endpoint_parameter` |
| A saved request: the caller layer, per endpoint | exists |
| A dataset: a saved query on a connection, previewable | exists |
| A sync: one source, one destination, one record path | exists, renamed today |
| The record path a person confirmed inside a response | exists — `plan.record_path` |
| **Feeding one step's output into the next step's input** | **does not exist** |
| **A representation of more than one step** | **does not exist** |

So the missing thing is precise: a **binding** — "this parameter of step B
takes its value from that field of step A's output" — and a container that
holds an ordered set of steps and their bindings.

Everything else is a reference to something that is already a row.

---

## 3. The model

A plan is a small graph. Deliberately small, and the constraints are the design.

```
plan
 ├── step  (ordered)
 │    ├── kind: request | dataset | write
 │    ├── the thing it runs: a saved request, a dataset, or a destination
 │    └── for_each: null | the record path inside the previous step's output
 └── binding
      ├── into:  which parameter of this step
      └── from:  a field path in a named earlier step's output
```

**A step names something that already exists.** A `request` step points at a
saved request, which points at an endpoint, which belongs to an API the project
references. A plan does not describe how to call anything; it orders things
that already know how.

**`for_each` is the loop, and it is a record path.** The same kind of value
`plan.record_path` already holds, and confirmed the same way: by a person
looking at a real response, because Phases 3.2–3.7 established that structure,
documentation, repetition, containment and identifier evidence together still
do not decide which part of a body the records are. Forge API will not guess it
here either.

**A binding reads from an earlier step only.** Not "any step" — earlier, by
position. That is what makes the graph acyclic by construction rather than by a
check, and it is why the steps are an ordered list rather than a free canvas
with arrows in both directions.

**No branching, no conditionals, no parallelism.** Not because they are hard:
because every one of them is a way to make a picture that is no longer readable
at a glance, which was the whole reason for the picture. If a real integration
needs one, it will need it for a stated reason and can be added then.

---

## 4. What the panel shows

A column of steps, top to bottom, in the order they run. Each step is a card
carrying what it is, what it runs, and — when it loops — what it loops over.
Between two cards, a line for each binding, labelled with the field it carries.

What the picture has to make obvious, and a form never does:

- **Where the values come from.** A parameter fed by an earlier step looks
  different from one somebody typed, because those are different facts and the
  second one does not change per record.
- **How many times a step runs.** "Once" and "once per record in `$.data`" are
  the difference between one request and four hundred, and that is a budget
  question before it is a design one.
- **Where it stops.** A step whose binding points at a field the previous step
  does not actually return is the failure this whole feature invites, and it is
  visible in the picture as a line ending in nothing.

The panel is a **tab inside a project**, because a plan is made of that
project's references and means nothing outside it.

---

## 5. What this must not become

**It is not a scheduler.** A plan is not executable in this proposal, exactly
as a sync is not: `plan` has no schedule, no write mode and no run history
today, and the comment saying so is deliberate. Being able to draw a loop and
being willing to run one unattended are different decisions, and the second one
needs the budget, the allowlist and the recorder to have opinions about a
hundred requests they currently form one at a time.

**It is not a query language.** A binding is a field path out of a response
somebody looked at. The moment it grows an expression — a concatenation, a
condition, a default — it has become a small language with no debugger, and the
place to transform data is the warehouse the sync writes to.

**It is not a second way to describe an API.** Every step points at a saved
request or a dataset. Nothing about a method, a path, a base URL or a credential
appears in a plan, for the reason nothing about them appears in a saved request:
the API owns that, and a copy would be a second answer that goes stale.

---

## 6. Staging

| # | what | why this order |
|---|---|---|
| 1 | **The model and its rows** — steps, bindings, ordering, `for_each` | The shape has to be settled before anything draws it. Shippable with no interface at all: the API screens can list what a plan holds |
| 2 | **The panel, read-only** — *done 2026-09-09* | Draw an existing plan. A picture of something already true is the cheapest way to find out whether the picture is the right one |
| 3 | **Editing in the panel** — add a step, bind a parameter, set a loop — *done 2026-09-09, as a form*: steps in order, each pointing at a saved request, a dataset or a destination; a loop path; bindings typed as paths. The model's refusals reach the form in the model's own sentence. Drag-and-drop is not this stage; a form that cannot express a cycle was the cheaper way to keep the three rules | The expensive half, and the one where the previous stage's mistakes are cheap to fix |
| 4 | **Resolution** — what a plan would actually send, without sending it — *done 2026-09-09*, `POST …/ingestion-plans/{id}/resolve` | The existing preview, over a plan rather than a request. This is where a binding that points at nothing becomes visible: a bound parameter is filled with `{step:$.path}`, and a path the earlier step's document does not declare is said, not refused |
| 5 | **Execution** | Its own proposal, and it needs §5's budget question answered first |

---

## 7. Open questions

1. **Where does a plan's output go?** A sync has one destination. A plan has
   several steps and might reasonably write from more than one of them — or
   write once, at the end, from everything it gathered. I lean to the second,
   because the first makes a plan a set of syncs that happen to be drawn
   together, and the reason to build a plan at all is that the steps depend on
   each other.

2. **Is a sync a one-step plan?** Structurally, yes, and it is tempting to say
   so and have one entity. But a sync is the thing somebody builds in a minute
   without thinking about graphs, and folding it into the general case would
   make the common act pay for the rare one. My position is that they stay
   separate and that a sync can be *promoted* into a plan when somebody needs a
   second step.

3. **A POST that reads had nowhere to live, and it blocked the commonest
   pattern.** *Answered and built on 2026-09-09; kept here because the
   reasoning is the point.* Found by resolving the CasePortal example
   (Proposal 0017 §4):
   step 1 is `POST /api/1/search/civil-litigation`, a *search*, and the
   resolution says it would not send. That is not a bug in the panel — it is
   `_check_write_permission` in `lab/acquire/registry.py`, which refuses
   `write_methods` outright for a `production` environment and is called "the
   single most important safety rule in Forge API". The rule is right about
   writes and wrong about this: it reads an HTTP verb as an intent.

   The consequence is not small. *Search returns ids, fetch each id* is the
   shape of most ingestion work, and a great many providers spell the search
   as a POST because the filter does not fit in a query string. As it stands,
   Forge API cannot express any of them.

   What was built, once the owner said to: a declaration on the *endpoint*,
   not the API — a reason string, `runtime.reads_despite_method`, saying "this
   POST is a search, and here is why I say so". The planner and the budget
   permit that one endpoint's method; the production ban on `write_methods`
   stays exactly as it is for every other operation. Narrow, per-endpoint,
   explicit, recorded, and it never turns into a blanket permission.

   Four bounds, each with a test that pins it (`tests/test_reads_despite_method.py`):
   the claim on any method but POST **refuses to load**, so it cannot be reached
   from a DELETE at all; an empty reason is not a claim, and the screen refuses a
   token gesture; the budget — the last gate before the socket — honours exactly
   what the planner honoured and no more, so a claim can never buy a write; and
   the reason travels on the plan into the evidence, so a run that sent a POST
   records on whose word it did. Declared on the endpoint's State tab, where the
   refusal is shown, and withdrawn there too.

   Two things argue for the reason-string over a boolean: a boolean is set
   without thinking, and the reason is what a reviewer reads when asking
   whether somebody was right. The same shape `staff_grant` uses, for the same
   argument.

4. **How does a loop meet the budget?** `budget.max_requests` is per API and
   per run. A plan that loops four hundred times against an API whose budget is
   sixty is not a plan that fails at request sixty-one — it is a plan that
   should have said so before it started. The resolution step (§6, stage 4) can
   count, and probably must.
