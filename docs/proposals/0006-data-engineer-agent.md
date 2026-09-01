# Proposal 0006 — the agent that is a data engineer

*Status: draft, for review. Nothing here is implemented. It is written against
what already exists — `lab/capabilities/gates.py`, `lab/extract/heuristics.py`,
`lab/bench/propose.py`, `lab/runtime/` — because the whole argument is that the
agent is a **new caller of existing machinery**, not a new subsystem.*

---

## 1. What it is, in one sentence

An agent that does the tedious half of an integration the way a data engineer
does it — read what is documented, notice what is missing, run the safe probe
that would settle it, and stop at the questions only a person can answer.

And one sentence about what it is not:

> It never establishes anything. Every output is a nomination, a request to run
> an experiment, or a question — and all three are already representable.

---

## 2. The rule it cannot break

`lab/extract/heuristics.py` opens with the boundary this proposal has to respect:

```text
heuristic / AI  →  candidate claim (EvidenceKind.INFERRED)
                →  experiment
                →  evidence
                →  operational conclusion
```

`INFERRED` sits at **authority 0** in the confidence table. It can mark something
as worth an experiment and it can never lift a conclusion on its own. That module
was deliberately built as the shape of this layer, filled in with regexes as a
placeholder.

So the agent is a **swap, not an addition**: it replaces the regexes with a
model, and changes the quality of the nominations while changing nothing about
the epistemics. If implementing it requires touching `lab/resolve/`, the design
is wrong.

---

## 3. What it reads, and what tells it what to do

The task list already exists and nobody has to write it: `lab gates <api>`
returns the **unsatisfied requirements**, and each one carries three fields that
are exactly an instruction.

| field | example | what it gives the agent |
|---|---|---|
| `predicate` | `collection.pagination_style` | what is unknown |
| `remedy` | *"Page the collection and observe how the next page is addressed."* | what would settle it |
| `satisfiability` | `EXPERIMENT` | **whether the agent is allowed to act at all** |

`Satisfiability` is the load-bearing one, and it was written for a different
purpose — partitioning required knowledge for the product team. It turns out to
be a permission system.

| `satisfiability` | what the agent may do |
|---|---|
| `STATIC` | Read the acquired artifacts and **nominate** a candidate. This is the heuristics swap. Emits `INFERRED`, authority 0. |
| `EXPERIMENT` | **Propose** an experiment. It does not execute one — it hands a plan to `lab/experiments/runner.py`, which is budgeted, allowlisted, rate-limited and recorded exactly as today. |
| `MUTATING_EXPERIMENT` | Nothing, outside a sandbox. Corpus-load already refuses write access for any non-sandbox environment; the agent inherits that refusal rather than re-implementing it. |
| `HUMAN` | Nothing but write the question. |

---

## 4. The loop

```text
       ┌─────────────────────────────────────────┐
       │                                         │
   lab gates ──► unsatisfied requirements        │
                        │                        │
                        ▼                        │
              agent picks one, by satisfiability  │
                        │                        │
        ┌───────────────┼────────────────┐       │
        ▼               ▼                ▼       │
    nominate      propose experiment   ask ──► the open-questions list
   (INFERRED)            │
                         ▼
                  existing runner ──► evidence ──┘
```

It terminates when every remaining unsatisfied requirement is `HUMAN`.

**And that terminal set is the finding.** The mission asks what the minimum
knowledge is before an ingestion plan can be generated safely; this loop answers
a sharper version of it — *the minimum knowledge a machine cannot supply* —
measured per API, across the corpus, rather than argued.

### A pre-registered prediction

Worth writing down now so it can be scored later, the way Findings 0001 §3 was:

> The agent will **not** shrink the `HUMAN` set. It will shrink the time to
> satisfy the `STATIC` and `EXPERIMENT` sets, and it will make the `HUMAN` set
> arrive sooner and more completely — which is the actual value.

If it does shrink the `HUMAN` set, one of two things is true: a requirement was
misclassified, or the agent concluded something it was not entitled to. Both are
findings, and the second is a bug.

---

## 5. What it may see

It reads the same records a person reads in the workbench:

- endpoint definitions and acquired specifications;
- **redacted** interactions and observations from the evidence tree;
- the gate report.

It never sees a credential value, and this needs no new code: the transport
redacts before anything is written, so the records the agent reads are already
the redacted ones. The agent is a consumer of the evidence tree in the same way
`lab/workbench` is a consumer of the bench — no HTTP client of its own, no second
implementation of the safety policy.

**Prompt-injection is a real exposure and should be named now.** The agent reads
provider documentation and provider response bodies, and both are third-party
text. The mitigation is structural rather than instructional: the agent's tools
are the CLI verbs it is allowed to call, nothing it emits is authoritative, and
an experiment it proposes still passes the host allowlist and the request budget.
A document that tells the agent to call a different host does not get to.

---

## 6. Where it lands in the schema

Deliberately: almost nowhere new.

| what | where it goes | why |
|---|---|---|
| An action the agent took, and how it ended | `input_event` / `input_field`, with `surface` naming the agent | The table already records *what somebody tried, in what order, and what we told them when we refused*. That question is not less interesting when the somebody is an agent — and one query then answers it for both. |
| A nomination | a claim with `EvidenceKind.INFERRED` | Already exists, already authority 0. |
| An experiment it proposed | `run` / `interaction` / `observation` | Already exists. A run records what was sent; who asked is `run.user_id`, which is nullable and already means *unattributed*. |
| Which model, prompt version and effort produced a nomination | **the one genuine gap** | Every claim carries provenance. A nomination's provenance has to include the model id and the prompt version, or a changed prompt produces a silent diff in conclusions across the corpus — precisely the property [Proposal 0005](0005-data-model.md) exists to preserve. |

That last row is the only schema work this proposal implies, and it is a
provenance field, not a table.

`run.user_id` pointing at an agent rather than a person is worth a decision:
either the agent gets an `app_user` row with `auth_provider='agent'`, or `run`
gains an `actor_kind`. The first is cheaper and reuses the isolation rule; the
second is honest. Question 3 below.

---

## 7. The shape of the call

Enough to show it is ordinary, not to specify it.

- **Model:** `claude-opus-5`, adaptive thinking (`thinking={"type": "adaptive"}`),
  `output_config={"effort": "high"}`. Nominating a semantic role from a partly
  wrong specification is a judgement task, and this is the tier for it.
- **Loop:** the SDK's tool runner (`client.beta.messages.tool_runner`), not a
  hand-written loop. Its per-turn hooks are exactly where the approval gate for
  *"this proposes a request against a real third-party API"* belongs.
- **Tools:** the verbs the agent is allowed to use, and no others —
  `bench show` (what is documented, and what is `unknown`), `bench plan` (the
  exact request, **sending nothing**), `lab gates`, and a single
  `propose_experiment` that hands a plan to the existing runner.
  `bench plan` is the important one: the agent can inspect a request in full
  before anything is sent.
- **Dependency:** a new optional extra, `agent = ["anthropic>=1.0"]`, imported
  inside the function that calls — the same shape as the Snowflake driver, so the
  whole test suite still runs without it.

---

## 8. What this deliberately does not do

- **It does not write an ingestion plan.** `plan` records what a person
  confirmed, and Discovery 01 §46 is explicit that modelling everything before
  knowing what execution needs is the main way this project fails.
- **It does not resolve a conflict.** Resolution is pure, deterministic and
  auditable, and it stays that way.
- **It does not score a confidence.** Confidence is derived, never stored, and an
  agent that could set one would be storing it.
- **It does not run experiments the bench refuses.** There is one implementation
  of the safety policy and the agent is downstream of it.

---

## 9. Open questions — for your input

1. **Where does it start?** Two credible first cuts, and they measure different
   things. **(a) The heuristics swap**: replace `_NAME_PATTERNS` with a model for
   `field.semantic_role` only. Small, immediately scorable against the corpus,
   and it answers "does a model nominate better than a regex". **(b) The gate
   loop**: read the unsatisfied set and drive it to the `HUMAN` boundary. Much
   more valuable, much more to get wrong. My recommendation is (a) first, because
   it produces a number against the existing baselines in
   `docs/corpus/baselines/` — the lab can score it without believing anything.

2. **Where does the agent's judgement get recorded?** A nomination with no
   reasoning is hard to review; a nomination with the full reasoning is a large
   free-text field, and the telemetry rules in
   [Proposal 0005](0005-data-model.md) hash free text rather than keeping it. A short structured rationale — the fields it
   looked at, the sentence in the spec it relied on — is probably the answer, but
   it is a decision.

3. **Is the agent a user? — do not answer this yet.** There is no agent inside
   the product today. The fleet that exists is company-side, in its own
   repository, and none of it touches a customer workspace — so a registry table
   here would be built for a caller that does not exist.

   When the first product agent does exist, the shape is probably a small
   install-wide `agent` table (like `app_setting`, not workspace-scoped, because
   the scoping belongs on the `run` or `input_event` that references it) plus a
   nullable `agent_id` beside the existing nullable `user_id` — two real foreign
   keys rather than one polymorphic `actor_id`, and *both* NULL already means
   unattributed today. One agent might still fit in `app_user` with
   `auth_provider='agent'`; several will not.

   Either way the activity gains no table: it lands in `input_event` exactly as
   a person's does, which is what makes "where does the agent go in circles" and
   "where does a person go in circles" the same query.

4. **Does it get to nominate an experiment that costs money?** Every real API in
   the corpus has a request budget. An agent that proposes fifty experiments
   spends it. The budget already aborts rather than throttles, so the failure is
   safe — but "the agent used the whole budget on the wrong endpoint" is a real
   morning, and a per-agent sub-budget may be worth having before it happens.

5. **What is it scored against?** `docs/corpus/baselines/` holds resolved claims
   and capability results per API at v0.2 and v0.3. That is a real baseline: the
   agent's nominations can be diffed against it. Worth confirming that is the
   intended use, because if so the first implementation should produce exactly
   that diff and nothing else.
