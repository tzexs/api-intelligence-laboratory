# Proposal 0016 — the system says what is missing

*Status: written 2026-09-08 as the brief for the next session, and stages 1 and
2 of §6 are implemented on that same day, along with §7.1. Stage 3 (the sanity
check) and stage 4 (the help window) are designed here and not built. §7.2 was
settled the next day (a bar shows its number on click) and is deliberately not
built yet. §8, added 2026-09-09, is the same idea one step earlier — while the API
is being created; its stages 1 and 2 are built, 3 and 4 are not. Everything below is the design as
written; §6 carries what landed and what did not.*

---

## 1. What the owner asked for

> O sistema tem que ajudar o usuário até nisso! Tem que dizer o que tá faltando
> para dar certo. Tem que conduzir um teste e também dizer qual é o problema.
> Por exemplo, se o base url tá errado, se falta algum parâmetro, entende? A
> gente tem que ajudar o máximo possível o usuário a entender o que falta para
> ele pedir ajuda para o time ou para quem tá distribuindo a API.

The last clause is the specification, and it is sharper than "better error
messages". The person using Forge API is frequently **not the person who can
fix the problem**. They need to leave the screen knowing what to ask, and of
whom. A message that says `missing_required_parameter` tells them neither.

---

## 2. What already exists, which is most of it

This is not a feature to build from nothing. The diagnosis is computed; it is
simply not spoken.

**Nine reasons a request will not be sent**, in `lab/bench/plan.py:51`. The
comments there already make the point this proposal is built on — that the
reasons are kept apart *because the next action differs*:

```
missing_credentials · credential_unresolved · missing_required_parameter
unresolved_path_variable · unresolved_dependency · no_server
host_not_allowed · method_not_allowed · disabled
```

`credential_unresolved` is separate from `missing_credentials` because "there
is no credential in the vault" and "we could not reach the vault" send somebody
to different places. `unresolved_dependency` is separate from a missing
parameter because, as the comment says, no amount of reading the specification
produces the value — somebody has to fetch it from another endpoint.

**Eleven execution states**, in `lab/bench/state.py`, each answered `yes` /
`no` / `unknown`, with the rule that **`unknown` never degrades to `no`**.
Findings 0007 records why: 310 Elexon endpoints would otherwise have counted as
"returned no data" when the truth was "nobody counted".

**An aggregate per API**, `api_surface` (`lab/bench/state.py:338`), which
already returns `blocked_by_reason` as a histogram.

---

## 3. What the user saw before this proposal

`lab/workbench/static/app.js:7298`:

```js
Object.entries(s.blocked_by_reason).map(([k, v]) => `${k} ${v}`).join(' · ')
```

Which rendered:

```
blocked    59    missing_required_parameter 59 · no_server 4
```

A slug and a count. **No block reason was written out in words anywhere in the
interface.** The person learned that 59 endpoints were stuck and learned
neither which parameter, nor on which endpoint, nor whom to ask.

Three things were missing, and only the third was new work:

| | |
|---|---|
| The reason as a sentence | the data exists; nobody wrote the sentences |
| *Which* parameter, on *which* endpoint | the planner knows; the aggregate threw it away |
| Who can fix it, and a test that proves the diagnosis | new |

---

## 4. The design

### 4.1 Every block reason gets a sentence, a subject, and a recipient

One table, in one module, so the wording cannot drift between the API screen,
the endpoint screen and the run report. The recipient is the load-bearing
column: it is what turns a refusal into an errand.

| reason | what it says | who can fix it |
|---|---|---|
| `no_server` | the document never says where this API lives | whoever publishes the API |
| `host_not_allowed` | the base URL points somewhere this workspace has not approved | you, on the API screen |
| `missing_credentials` | nothing is stored at the reference this API names | you, or whoever holds the account |
| `credential_unresolved` | the vault could not be reached, so the credential's state is unknown | your platform team |
| `missing_required_parameter` | names the parameter and its type | you, usually |
| `unresolved_path_variable` | names the variable in the path | you, usually |
| `unresolved_dependency` | names the endpoint that produces the value | you, by running that one first |
| `method_not_allowed` | the workspace policy refuses this verb | you, on the API screen |
| `disabled` | somebody turned this endpoint off, and when | whoever did |

Two rules about the wording. **Name the thing, never only its class** — "needs
`settlementDate`, a date you choose" and not "missing required parameter".
And **say what is not known separately from what is known to be wrong**, which
is the `unknown` ≠ `no` rule from Findings 0007 carried up into the sentences.

*As built:* `lab/bench/diagnosis.py`. One `WORDING` table keyed by the reason
string rather than by the enum, because the run report reads reasons off
recorded observations and never holds a plan. The `disabled` row is the one
place the table falls short of this section: the corpus records *that* an
endpoint is off and neither when nor by whom, so the sentence says so instead
of inventing the "and when" this table asked for.

### 4.2 The sanity check: diagnose by the pattern, not by one request

This is the new part, and it is the answer to "se o base url tá errado".

A wrong base URL and a wrong parameter both surface as a request that failed.
One endpoint cannot tell them apart. **A handful of endpoints can**, and the
project has already been bitten by every case below:

| what a small batch shows | the conclusion | the evidence |
|---|---|---|
| every endpoint 404s | the base URL is wrong, not the parameters | Findings 0005 §3.3 — Elexon's declared `base_url` is not its API root; deriving it would have produced 404 on all 318 operations |
| every endpoint 403s with the same words | it authenticates, whatever the document says | Findings 0006 §4.1 — Open Charge Map declared no credential needed; every probe returned 403 with the provider's own sentence |
| one 400 while its neighbours answer | that endpoint's parameters | Elexon: 59 of 318 parameter-blocked |
| 200, but the body is HTML | the document's URL is not the document | Findings 0005 §3.2 — Nager.Date returns an HTML shell with HTTP 200 |
| 2xx with a body, records not locatable | the record path, and this is a question for the person | no evidence from the document decides it |

So the feature is: **"Test this API"** — send a small, budgeted, allowlisted
batch, read the *pattern* across the results, and state a conclusion with the
evidence under it. Not a green tick. A sentence a person can forward.

The batch reuses what exists: the planner, the budget, the allowlist and the
recorder. Nothing here sends a request by a new path.

### 4.3 Where it appears

- **On the API screen**, as the primary action when anything is blocked.
- **In the run report**, when a run stops, against the endpoint that stopped it.
- **Never on the Home screen.** Home says how many and links; the diagnosis
  lives where the object is. See §7.1.

*As built:* four places, all reading the one table — the API surface funnel,
the endpoint's state tab, the request preview, and the run report's blocked
reasons. The run report's sentences name no parameter, because an observation
records the reason and not what it was about; the endpoint page does name it,
because the planner is still there to ask.

### 4.4 The help window, and when an agent earns its place

The owner allowed an AI help window if it is the better answer. It is — for
one job, and the job is not deciding.

**What an agent is good for here:** reading the provider's documentation for
what the machine-readable document omits. The base URL when there is no
`servers` block (8 of the 46 documents this package ships declare none), the
rate limit, the authentication mode, the missing sibling specifications
(Findings 0006 §3: Open-Meteo documents 9 operations, the corpus held 1, and
the other eight were sitting in a public directory nobody read). This is
exactly the work done by hand for the 63-row verified catalog, and the owner
has already said an AI should do it.

**What it must never do:** say something is ready. The rule this repository is
built on is that *a guess must never be indistinguishable from a fact*. An
agent's output is a guess. It lands as a **proposal** — a filled field marked
as proposed, with the source it read — and a person accepts it. The catalog
already marks unverified rate limits `(unverified)`; the Store already
separates `documented` from `ready`. The agent inherits those, it does not get
an exemption from them.

**The failure to design against** is confident wrong data. An empty field is
visible; a wrong field is discovered in production as a 404. So a proposed
value is never silently written, and every one carries what it was read from.

---

## 5. What this must not become

**Not a guess wearing a fact's clothes.** Every sentence on the screen must be
traceable to a block reason, a recorded response, or a document. "Probably the
base URL" is only allowed if the screen shows the six 404s under it.

**Not automatic remediation.** The system does not try other base URLs until
one answers. That is scanning somebody's infrastructure, and the value here is
the diagnosis, not the repair.

**Not a ticket generator.** The output is a sentence a person can copy. Forge
API does not email the provider.

---

## 6. Staging

| # | what | why this order | state |
|---|---|---|---|
| 1 | **The sentences** — the §4.1 table, one module, wired into the existing `blocked_by_reason` render | Pure gain over data that already exists. Nothing new is computed | **done** — `lab/bench/diagnosis.py` |
| 2 | **The specifics** — carry the parameter name and endpoint id through the aggregate, not just the count | The sentences are generic until this lands | **done** — `RequestPlan.subjects` → `EndpointState.block_subjects` → `api_surface["blocked_diagnosis"]` |
| 3 | **The test** — the batch, the pattern rules of §4.2, the conclusion with its evidence | The expensive half, and worth nothing without 1 and 2 | **done 2026-09-09** — `lab/bench/sanity.py`, `POST /api/apis/{id}/test`, "Test this API" on the API screen; runs carry origin `sanity_check` |
| 4 | **The help window** — the agent proposing what a document omits, as proposals | Last, because it is the only part that can be confidently wrong | not built |

### 6.1 How the specifics travel, as built

The complaint in §3 is that the aggregate throws away what the planner knew.
The fix is a route, not a computation:

```
plan()                RequestPlan.subjects   the parameter, the variable,
                                             the host, the verb, the reference
endpoint_state()      EndpointState.block_subjects
api_surface()         blocked_diagnosis[].subjects + .endpoints
```

`blocked_by_reason` is untouched. The histogram is what a machine counts and
the diagnosis is what a person reads, and replacing the first with the second
would have broken every caller to serve a screen.

Two invariants carry into tests. A plan whose credential blocker is lifted by
`with_credential` — the unauthenticated probe of Findings 0006 — drops its
subject with its reason, so the preview cannot name a credential reference as
the cause of a request it is about to send. And a reason with no row in the
table reads badly rather than raising: a blocker that reaches a screen before
its wording does should be visible, not fatal.

---

## 7. Also settled in this session

### 7.1 Home: "Needs attention" counts the wrong things

> Tire a parte de "Needs Attention" no Home. Tem que contar o que está dentro
> de projects, não dentro das APIs disponíveis.

The bug was at `lab/workbench/service.py:3394`. The attention list walked
`self.api_ids()` — **every API in the workspace**, including everything taken
from the Store and never used — and flagged each one that had no endpoints. A
person who takes ten APIs from the Store to look at later got ten warnings
about work they never asked for.

The change: the list is built from **what projects reference**. An API nobody
put in a project is not outstanding work; it is inventory, and the Inventory
strip below already counts it. Credentials, connections and project load errors
stay, because those are about things somebody did commit to.

*As built:* the corpus loop still walks every API — the counts and the
Inventory strip need it — and only the flagging is scoped. The surviving
warning also names which projects are waiting on the API, which is the half
that makes it actionable.

### 7.2 The dashboard should be interactive

> O dashboard tem que ser um pouco interativo.

Deliberately left open — the owner said "um pouco", and the concrete want is
not yet stated. What the screen has today is a 30-day run chart (`runChart`)
that is drawn and inert, an Inventory strip whose numbers are already doors,
and the attention list. The cheapest real interactivity, in the order it
probably pays:

1. **The chart answers a click** — a day selects that day's runs below it.
2. **The range moves** — 7 / 30 / 90 days, since a flat week after a busy one
   is the question the chart exists to raise.
3. **The attention list filters** — blocked only, or everything.

*Settled on 2026-09-09:* the owner wants only the first, and less of it — a
click on a bar shows that day's number, and nothing else. Explicitly not
urgent, so it is recorded here and not built.

### 7.3 Tenants: already built, and here is how to use it

> Quero me certificar de como eu posso criar tenant e disponibilizar para os
> usuários testarem.

**It exists today.** Provisioning is a CLI act, not an HTTP one, and
`lab/bench/cli.py:1040` explains why: a shell on the machine is a stronger gate
than any role, and it is how the first owner is bootstrapped.

```bash
uv run bench db tenant create acme --owner someone@acme.com --name "Acme Ltd"
```

That creates the organisation, its first workspace (`acme-default`), and an
owner invitation good for 14 days. It prints a token, once, and tells you
plainly that **you are not a member of the tenant you just made**. Looking
inside needs `bench db staff-grant`, which expires and records why. That
separation is the design, not an oversight — see §7.3 of Proposal 0013.

```bash
uv run bench db tenant list        # every organisation, its workspaces, who is in them
```

The invitee accepts at `/api/invitations/{token}` (read) and
`/api/invitations/{token}/accept` (POST) — `lab/workbench/app.py:1530`.

**What is missing before real testers can use it**, in order:

1. **A reachable deployment.** This is Proposal 0013 step 7 — the packaging and
   the qa pipeline — and it is the only true blocker. Everything else works on
   a laptop today.
2. **Delivery of the token.** `lab/access/mail.py` sends email when
   `LAB_SMTP_HOST` and friends are set; without it, the token is printed and
   you hand it over yourself. For a first round of testers, printing it is
   fine and one less thing to configure.
3. **A sign-in provider**, if testers should arrive as themselves — Google or
   Microsoft, configured in `.env.local` from `.env.example`.

Nothing here needs a cloud account until (1).

---

## 8. One step earlier: saying what is wrong while the API is being created

*Added 2026-09-09. The owner's second message on the subject:*

> Também crie uma estratégia onde o sistema ajude o usuário a criar as APIs
> dele. Tem que dizer onde estão os erros na hora dele criar a API. Entendeu?
> Por isso mandei a primeira mensagem. Nem que tenhamos que colocar um agente
> numa janela. Mas deixa isso pra depois então.

Sections 1 to 6 say what is missing *after* an API exists — on its screen, its
endpoints, its runs. This section moves the same sentences to the moment the
API is being made, which is where most of the mistakes are made and the
cheapest place to catch them. It is a strategy, not built; the owner said to
leave it until after the ingestion plan's first stage, which has landed.

### 8.1 What the creation flow already catches

More than the complaint suggests, and worth listing so the gap is precise.
"New API" reads a document, proposes a configuration, and creates nothing
until a person confirms it (`lab/discover/analysis.py`, `lab/discover/create.py`,
`Workbench.create_api_from_draft`).

| the flow already says | where |
|---|---|
| the document declares no servers, so the base URL has to be supplied | `analysis.py:324` |
| the document declares no paths, so nothing would be imported | `analysis.py:320` |
| the document declares neither `openapi` nor `swagger` | `analysis.py:329` |
| each security scheme, with whether this build can execute it — `supported`, `unsupported`, or ambiguous; OAuth2, basic and OIDC are reported unsupported and the API is created *executable unauthenticated* | `analysis.py:112–196` |
| every proposed value carries how it was arrived at (`detected`, `default`, …) and the screen says a default is "Forge API's choice, not the provider's" | `analysis.py:83`, `app.js reviewCard` |
| nothing is created until the allowed hosts are read and approved by a person | `service.py create_api_from_draft` |
| more than fifty operations is a menu, not an instruction | `app.js` endpoint selection |
| an API described by hand is entirely operator assertion, and says so | `create.py:354` |

What it does **not** say is the thing §1 asked for: what will be blocked once
the button is pressed, and whom to ask. Today a person confirms a base URL,
an authentication mode and a credential reference, presses *Create API*, and
finds out on the API screen that 59 endpoints are blocked — from the §4.1
sentences, now, but one screen too late.

### 8.2 The idea: run the diagnosis before the API exists

Everything §4.1 says is computed by the planner over endpoint definitions.
Creation already produces those definitions in a staging directory before
committing anything (`Workbench._stage_api`). So the diagnosis can run **over
the staged import, before the commit**, and the review screen can show — under
the configuration the person is about to confirm — exactly what the API screen
would show a second later:

```
With this configuration, 59 of 318 endpoints will not be sendable.

  59  Needs a value for settlementDate, settlementPeriod and 2 more, which the
      specification marks required and publishes no example …
      Who can fix this: you

   4  This API requires a credential, and nothing is stored at elexon/api-key.
      Who can fix this: you, or whoever holds the account
```

Nothing new is computed. `api_surface` over the stage, the same
`blocked_diagnosis`, the same sentences from `lab/bench/diagnosis.py`. The
person can still press *Create*; the point is that they press it knowing.

### 8.3 Checks that need no request, and are not made today

A base URL cannot be proved right without sending something — §4.2 stands.
But several *inconsistencies* between the fields on the review screen are
decidable from the screen alone, and each one today becomes a block reason
after creation instead of a sentence before it:

| the person is about to confirm | what will happen | what to say instead, before |
|---|---|---|
| a base URL whose host is not in the allowed hosts | every endpoint blocks with `host_not_allowed` | "The base URL points at `x`, which is not among the hosts you are approving. Either is fine; both cannot be." |
| an authentication mode with a reference nothing is stored at | every endpoint blocks with `missing_credentials` | the §4.1 sentence, plus: "you can create the API and add the key later; until then nothing sends" |
| an unsupported scheme as the document's only scheme | requests go unauthenticated | "This build cannot present `oauth2`. Requests will be sent without a credential; a 401/403 pattern in the test (§4.2) is the expected result, not a bug." |
| a base URL equal to the host the document was fetched from, when that host answered HTML | the document's URL is not the API — Findings 0005 §3.2 | "The document came from `docs.example.com`, which serves pages, not an API. The base URL is probably elsewhere — the document does not say where." Flagged, never refused: some providers do serve both. |
| a base URL that is relative, or has no scheme | the planner refuses `no_server` | name it as such, on the field |

The rule for all of them is §5's: flag with the evidence, never repair. The
person edits the field; Forge API does not.

### 8.3.1 And the fetch itself

The first thing a person types is the document's URL, and the first error
they saw was `[Errno 8] nodename nor servname provided, or not known` — the
operating system talking. `lab.discover.analysis._fetch_failure` now says which
of four things happened: the host does not exist (check the spelling), it
exists and refused, it answered 404 (the document is elsewhere on that host),
or it will not hand the document over (401/403 — not public; upload a copy).
The original text stays at the end, because sometimes it is the answer.

### 8.4 The test, offered where the mistake was made

§4.2's "Test this API" — a small, budgeted, allowlisted batch read for its
*pattern* — belongs on the API screen; §8.2 makes it belong on the screen
after *Create* too. "Created. 259 endpoints are sendable. Test six of them
now?" is the moment somebody finds out a base URL is wrong at the cost of six
requests rather than of a project.

### 8.5 The agent in the window, and what it may say

The owner allowed it again. The job is unchanged from §4.4: read what the
document omits — the base URL when there is no `servers` block, the
authentication mode when the scheme is unsupported or absent, the rate limit,
the sibling documents — from the provider's documentation page, and land it on
the review screen as a **proposed** value with the page it was read from. It
needs an `origin` of its own beside the ones `analysis.py` already keeps —
`detected` is transcribed from the document, `proposed` is derived from
something detected, `default` is Forge API's own — because a value read off a
web page by a model is none of those three, and it is the only one that
requires the person to look before accepting.

What it must never do is press *Create*, approve a host, or fill a field
silently. An empty field is visible; a wrong one is a 404 in production.

### 8.6 Staging

| # | what | why this order |
|---|---|---|
| 1 | **The diagnosis on the review screen** — §8.2, `api_surface` over the stage, the existing sentences | Pure gain; nothing new is computed and nothing is sent. **Done 2026-09-09**: `POST /api/apis/analyze/{draft}/check`, "Check before creating" on the review screen, and the same sentence on the created card |
| 2 | **The consistency checks** — §8.3, on the fields, before the button | Each is a sentence about two fields the screen already holds. **Done 2026-09-09**, in `Workbench._consistency_findings`; the document-host check fires only when the document declared no servers |
| 3 | **The test, offered after Create** — §8.4 | Is §6 stage 3; this only decides where the button also appears |
| 4 | **The agent** — §8.5 | Last, for the reason it was last in §6 |
