# Proposal 0004 — Navigation: from investigating one API to assembling an integration

**Input:** operator requirements for the workbench, plus the partner framework
read in [Proposal 0003](0003-iteration.md) as evidence for what an API can look
like when it is not an OpenAPI document.
**Status:** design proposal. Nothing implemented.
**Framing:** capabilities and model seams, not screens. Where a screen is
specified it is because the arrangement carries a meaning the model does not.

---

## 0. The observation that organises this

The workbench was built to **investigate one API**. `bench` says so in its own
description — it "investigates one endpoint at a time" — and every screen
inherits that shape: one API in the left column, one endpoint in the middle, one
request in the workspace.

Every requirement in this proposal is the same shift:

> from *investigating an API* to **assembling an integration out of several**.

That is the laboratory starting to behave like the product it was built to
inform. The README is explicit that this repository is "**not the product**", so
the shift is worth naming rather than sliding into, because it has a direction of
travel and a cost.

**What must survive it**, because it is why the laboratory is worth anything:

- `corpus/` describes APIs, not deployments ([Proposal 0003 §2](0003-iteration.md)).
- Unknown is rendered `unknown`, never `none` and never `false`.
- Interpretation is labelled; a guess and a provider statement never look alike.
- A credential is a reference, never a value in a file.

**What must not survive it:** the assumption that an API arrives documented, and
the assumption that a credential is a header. Both are true of Elexon, OCM and
AppFolio. Neither is true of Yardi, RealPage or MRI — three real integrations,
two of them SOAP, none of them with an OpenAPI document, all three carrying
credentials somewhere a header is not.

Two findings from reading the code shrink this proposal before it starts:

| Requirement | Believed to need | Actually needs |
|---|---|---|
| Several APIs in one project | a model change | **nothing** — `Project.members` is already `tuple[Membership, ...]` with `with_member` / `without_member` |
| A manual path for undocumented APIs | a new flow | **a third tab** — `addApiTabs` already offers *From Library* and *New API* |

---

## 1. Two axes, not three categories

The requirement as stated is that a profile is one of `source`, `destination` or
`api`. This proposal argues that **`api` is not a third value of that field**,
and that treating it as one costs the field its only power.

`AuthProfile.category` exists to be enforced. `usable_for(side)` is checked
wherever a profile is referenced, and it is what stops a source API key being
selected as a warehouse credential and reported as configured. Ask what
`usable_for("source")` should return for a profile whose category is `api`, and
the answer has to be *yes* — an API key authenticates the source side, because an
API **is** the source. A value that can never answer no is a label wearing a
type's clothes.

The distinction being reached for is real, and it is a different question:

| Axis | Values | The mistake it prevents |
|---|---|---|
| **side** | `source` · `destination` | a warehouse password offered as an API key |
| **binding** | workspace-wide · bound to one API | Open Charge Map's key offered on an Elexon request |

Open Charge Map's key answers Open Charge Map and nothing else. That is not a
statement about which end of the pipe it sits at — it is a statement about how
far it reaches. Today nothing records it, so every profile is offered for every
request and the operator is the only thing preventing a mis-selection.

**The Home grouping the requirement asks for survives this intact.** `APIs /
Source / Destination` is a *view*, and a view may group by either axis: group by
side, and inside `source` group by the API a profile is bound to. The screen is
the one that was asked for; the model underneath still refuses the mistakes it
was built to refuse.

**Recommendation.** Keep `category` as `source | destination | both`. Add
`bound_api: str | None`, where `None` means workspace-wide. Matching consults
both.

---

## 2. Where the destination/profile seam actually is

The question raised was what distinguishes a destination's authentication
profile from the destination itself. It is a fair question, and the honest answer
is that **today there is no principled distinction** — which is why it cannot be
answered by reading the files.

```text
Destination.config  =  account, user, warehouse, database, schema, role
AuthProfile         =  type: basic, secret_ref: env:SNOWFLAKE_PASSWORD
```

The `user` sits on the destination and the password sits on the profile. That is
one credential pair split across two files, and no rule produced the split.

The rule that should:

> **A destination is an address. A profile is an identity.**

The test that separates them is whether the two vary independently, and they do,
in both directions:

- one warehouse, two service users — a read user and a load user → **one
  destination, two profiles**
- one service user, two warehouses → **one profile, two destinations**

Under that test `user` belongs to the profile. Moving it is a one-key change to
`SNOWFLAKE_REQUIRED`, and it buys the symmetry `AuthProfile`'s own docstring
already claims — "one profile answers a source API and a destination alike" —
which the destination side does not currently honour:

```text
source        corpus/<api>/     says WHERE      profile says WHO
destination   destinations/     says WHERE      profile says WHO
```

**Migration note.** A destination file that already carries `user` in `config`
must not fail to load. It should load, and report the key as *belonging to a
profile*, in the same register `missing_config` already uses — a state to render,
not an error to raise.

---

## 3. Capabilities

### C1 — Several APIs in one project

**Missing capability.** None in the model. `Project.members` is already a tuple
and `with_member` already appends. What is missing is that the interface reads
as though one API is the normal case: selecting an API replaces the column
rather than adding to it, and there is no way to see two APIs' endpoints as one
working set.

**Expected behavior.** The project screen lists its APIs as peers. The endpoint
column is scoped to whichever API is selected, and the selection is visible
rather than implied. Removing an API leaves its saved requests alone, which
`without_member` already does deliberately — and the interface reports them as
unresolvable rather than deleting them quietly.

**Recommendation.** Interface only. No model change, no migration.

---

### C2 — Choose which endpoints an import brings in

**Missing capability.** An import takes everything. Elexon contributes **318**
endpoint definitions to a project that, in the corpus as it stands, has run 94
requests against a handful of them.

**Evidence.** [Findings 0006](../findings/0006-executable-surface-audit.md)
already measures the gap between a documented surface and a used one. The
workbench renders all 318 and offers `Load 100 more`, which is a symptom: the
list is long because nobody was asked which part of it mattered.

**Expected behavior.** After parsing and before writing, the import shows what it
found and lets the operator choose. Default to **none selected** rather than all:
a specification with 318 operations is a menu, not an instruction, and defaulting
to everything is how a project acquires 300 endpoints nobody chose.

`BenchConfig.disabled` already exists for exactly this — "large specifications
contain plenty of operations nobody intends to call" — so selection at import can
write that field rather than inventing a parallel mechanism.

**Implementation alternatives.**

| | Approach | Model change | Notes |
|---|---|---|---|
| **a** | Selection step writes `BenchConfig.disabled` | none | Reuses a field built for this, and a later re-import does not resurrect what was deselected |
| b | Import only the selected operations to disk | none | Smaller corpus, but the unimported operations become invisible — the surface audit can no longer report what the provider documents |
| c | Import everything, filter in the interface | none | No persistence; every operator re-does the filtering |

**Recommendation.** (a). (b) is the tempting one and it is wrong for a specific
reason: [Findings 0006 §3](../findings/0006-executable-surface-audit.md) exists
to report the gap between what a provider documents and what we hold, and
discarding the unselected operations destroys the denominator.

---

### C3 — An APIs area on the Home

**Missing capability.** An API is only reachable *through* a project. There is no
way to ask "what do we know about this API" without first deciding which
investigation it belongs to.

**Evidence.** The corpus holds APIs no project references. `lab corpus` and
`bench list` can see them; the workbench cannot.

**Expected behavior.** A first-class `APIs` area beside `Projects`, listing every
API in the corpus with its endpoints browsable. Read-and-configure, not
investigate: a request still needs a project, because a saved request belongs to
one, and the API area should say so rather than half-opening a workspace that
cannot save.

**Recommendation.** New area. The distinction between *browsing an API* and
*working in a project* is worth keeping sharp, because it is the same distinction
`corpus/` and `projects/` already make on disk.

---

### C4 — A project has a description and tags

**Missing capability.** `Project` has `id`, `name`, `notes`, `members`,
`destinations`. There is no description separate from `notes`, and there are no
tags anywhere in the workspace.

**Expected behavior.** Creation collects name, description and tags in one step.
Tags are free strings, and they are the first thing in this workspace that exists
purely to organise rather than to describe something true — worth stating,
because it means nothing may ever *resolve* by tag. A tag filters a list. It
must not select a credential or scope a request.

**Implementation alternatives.**

| | Approach | Model change | Notes |
|---|---|---|---|
| **a** | `description: str \| None` and `tags: tuple[str, ...]` on `Project` and `AuthProfile` | additive | `notes` stays what it is: a scratch field, not a summary |
| b | Reuse `notes` as the description | none | Collapses two things people use differently; a description is shown in a list, a note is not |

**Recommendation.** (a).

---

### C5 — Enter an API by hand

**Missing capability.** Every path into the corpus goes through a document.
`addApiTabs` offers *From Library* and *New API*, and *New API* parses a
specification. An API with no specification cannot be entered at all.

**Evidence.** Three of the five partner integrations examined in Proposal 0003
have no OpenAPI document. Two are SOAP. Their entire request surface —
endpoint URL, SOAPAction, envelope, and the credentials inside the envelope —
exists only as knowledge somebody had.

**Expected behavior.** A third path — *Describe by hand* — that produces the same
`EndpointDefinition` a parser would, with `basis: operator` throughout. This is
already the model's design: `BASES` includes `operator` precisely so a human
assertion is recordable and distinguishable, and `EndpointRuntime` is documented
as "the engineer's half of the file". Nothing new is being invented; a path is
being opened to a shape the model already has.

What the screen must cover, taken from the partner evidence rather than guessed:

| Field | Forced by |
|---|---|
| protocol: `rest_get` · `rest_json` · `soap` | Entrata posts JSON; Yardi and RealPage post XML |
| method, and a body when the protocol has one | a read that uses POST is not a write — see §5 |
| `soap_action` | RealPage and Yardi both send one, and it is not derivable from the URL |
| security, as **AND/OR groups** | `SecurityAlternative` already models "these together"; one corpus API needs `DB-Client-ID` *and* `DB-Api-Key` |

**Recommendation.** A third tab. Not a different screen and not a different
model — the same `EndpointDefinition`, filled by a person instead of a parser,
and labelled as such.

---

### C6 — Authentication types the partner evidence forces

**Missing capability.** `PROFILE_TYPES` holds eight; `EXECUTABLE_PROFILE_TYPES`
holds four. Three shapes seen in production fit none of the eight.

**Evidence.**

| Type | Partner | Why it is not a variant of something already listed |
|---|---|---|
| `oauth2_client_credentials` | AppFolio | `oauth2` is a bare marker with no grant, no `token_url` and no execution. The client-credentials dance is a token fetch, a cache and a refresh margin |
| `basic_composite` | MRI | The username is `client_id/client_database/ws_user_id/partner_key` — an **ordered list of parts and a separator**, with empty parts dropped. A single `username` field cannot hold it |
| `body_credential` | Yardi, RealPage | The credential goes **inside the request body**, not in a header |

The third deserves care, because it is the one that argues with the model.
`AuthProfile` forbids value-shaped fields structurally, and that is right and
should not be relaxed. What `body_credential` needs is a **placeholder in the
body template**, resolved at the transport behind the redactor — the same place
`secret_ref` is resolved today. The secret still never enters a file, an
interface, a manifest or the evidence tree; only the *position it will occupy*
is configuration.

**Recommendation.** Add all three to `PROFILE_TYPES`. Add the first two to
`EXECUTABLE_PROFILE_TYPES` when their transports land. Keep `body_credential`
representable-but-not-executable until the placeholder design is reviewed on its
own — recording a requirement we cannot satisfy is already how this model treats
`oauth2` and `mtls`, and it is better than the alternative of not recording it.

---

### C7 — Separate the plan from its executions

**Missing capability.** `IngestionPlan` is two references and one decision, and
its docstring lists what it deliberately excludes: "no schedule, no write mode,
no column mapping, no run history, no execution." There is no record of a plan
having run. `load_plan` executes and returns a dictionary.

**Evidence.** Overlay Proposal 0003. An iterating plan has a resolved item set, a
budget forecast, N interactions and a per-item provenance column. None of that
fits in "two references and a decision", and all of it is a fact about one
execution rather than about the plan.

**The question was where the plan lives; it resolves into two questions, and only
one is open.**

*Ownership is settled.* The plan references a saved request, which belongs to a
project. It cannot leave the project without the saved request leaving too. **It
stays in the project.**

*Whether it stays one object is the real question,* and the answer follows the
invariant the laboratory already runs on:

```text
IngestionPlan   configuration   stays in the project, stays small
PlanRun         evidence        what happened when it ran
```

A plan is configuration. Its executions are evidence. Keeping execution state off
the plan is the same discipline as "nothing derived is ever stored" — and it is
what stops the plan growing a `last_run_status` field that is a cache of
something the evidence tree already knows.

**Implementation alternatives.**

| | Approach | Model change | Notes |
|---|---|---|---|
| **a** | `PlanRun` records in `evidence/`, plan unchanged | additive | The plan stays readable; "what happened" is queryable in the tree that already answers that question for every other run |
| b | Run history on the plan | **yes** | Puts derived state in configuration, which this repository has an explicit rule against |
| c | Leave it as it is | none | Works until iteration lands, then a plan that touched 412 items has no record of which |

**Recommendation.** (a), when iteration lands. Not before — today a plan loads
one interaction and the evidence tree already holds it.

---

## 4. Navigation

The arrangements below are specified because each carries a meaning:

- **Create Project sits above the project list, and again top-right inside the
  Projects area.** Creating is not an item in the list of things created.
- **`APIs` is a sibling of `Projects`, not a child.** An API exists whether or
  not a project references it, and the corpus says so on disk.
- **Authentication Profiles group by side, then by binding.** §1: the grouping
  the requirement asks for, over a model that still refuses mis-selection.
- **Ingestion Plans stay inside the project.** §C7: they reference a saved
  request, and the saved request is the project's.

---

## 5. What this deliberately does not do

- **No POST-as-read.** C5 lets an operator *describe* a SOAP endpoint. Executing
  it still hits the method allowlist, which refuses non-GET outside `sandbox`
  and `simulated`. Recording a requirement we cannot execute is the established
  pattern; quietly widening the allowlist to make a screen work is not. That
  change deserves its own proposal.
- **No tag-based resolution.** Tags filter lists. Nothing resolves by tag.
- **No secret ever becomes a value.** `body_credential` adds a placeholder, not a
  field a credential could sit in.
- **No scheduling and no orchestration.** `PlanRun` records what happened. It
  does not decide when anything happens.
- **No new predicates.** Nothing here concludes anything about an API.

---

## 6. Order

| | Step | Unblocks | Cost | Model change |
|---|---|---|---|---|
| 1 | **C4** description and tags | project creation as specified | very low | additive |
| 2 | **C1** several APIs per project | the whole premise | low | none |
| 3 | **C3** APIs area on the Home | browsing without a project | low | none |
| 4 | **C2** endpoint selection at import | projects that are not 318 endpoints wide | low | none |
| 5 | **§1** binding axis on profiles | the Home grouping, correctly | low | additive |
| 6 | **§2** `user` moves to the profile | an answerable destination/profile split | low | additive + migration |
| 7 | **C5** describe an API by hand | SOAP and undocumented APIs | medium | none |
| 8 | **C6** the three auth types | MRI, AppFolio, Yardi, RealPage | medium | additive |
| 9 | **C7** `PlanRun` | iterated plans | medium | additive |

Steps 1–4 are interface work over a model that already permits them, and they
are what the operator asked for first. Steps 5 and 6 are the two small model
corrections that make the Home grouping and the destination screen mean
something. Steps 7–9 are where the laboratory stops assuming an API arrives
documented.

---

## 7. The question this leaves open

C5 lets a person describe a SOAP endpoint, and §5 says the allowlist will refuse
to call it. That is a coherent position — recording a requirement we cannot
satisfy is what this model does everywhere else — but it produces a screen whose
whole output is unreachable, and that is a new thing. `oauth2` being
unexecutable still leaves a documented API you can read; a hand-described SOAP
endpoint that cannot be called has no other use.

So the honest framing is that **C5 and the method allowlist are a pair**, and
building the first without deciding the second gives an operator a form that
produces nothing they can run. The allowlist's distinction is worth keeping —
it exists to prevent writes, and it should — but "POST" and "write" are not the
same claim, and the partner evidence is that reads use POST routinely.

Recorded here rather than resolved, because widening what the laboratory may
send is not a navigation decision.
