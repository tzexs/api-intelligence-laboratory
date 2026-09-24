# Forge API

A browser interface for investigating unfamiliar APIs endpoint by endpoint.

It is a **consumer** of `lab/bench`, not a replacement for it. Every request it
sends goes through the same planner, budget, host allowlist, method allowlist,
rate limiter, recorder and redactor as `bench run` on the command line, and
writes the same evidence into the same tree. There is no HTTP client in
`lab/workbench` — [a test asserts that](../tests/test_workbench.py).

---

## 1. Start it

```bash
bin/serve
```

Then open <http://127.0.0.1:8765>. The script installs what `uv.lock` says,
loads `.env.local` if there is one, names whoever holds the port, and starts
the workbench; anything after it goes to `bench serve`, which is the same thing
without the first three steps:

```bash
uv run bench serve --port 9000 --reload
```

`bin/serve --fresh-db` moves a `workbench.db` aside before starting, for the
day the workbench refuses one from before the migrations. The accounts in it
are lost; everything else in it is a mirror of the files and comes back.

It binds to localhost deliberately. Forge API reads your corpus, spends a
request budget against third-party providers, and holds whatever credentials
are in its process environment. Passing `--host 0.0.0.0` prints a warning
because none of that should reach the network by accident.

Credentials must be exported **before** starting it:

```bash
export OCM_API_KEY=…
uv run bench serve
```

---

## 2. Select an API

The left column is the corpus — every directory under `corpus/` with an
`api.yaml`. Nothing is duplicated into a second registry, so an API added for
the CLI appears here with no extra step.

Each entry shows its endpoint count, how many specifications it was built from,
how many runs it has, and `no key` when a declared credential is absent.

Selecting one opens the **API overview**: its surface, its access rules, its
acquired specifications with hashes, and counts of what has actually been
observed across every recorded run. Those counts are counts. The overview never
turns them into a conclusion — "pagination: unknown, no runtime evidence" is
the honest cell, and it stays that way.

---

## 3. Find an endpoint

The search box matches on path, endpoint id, `operationId`, summary and tags.
Method chips filter by verb.

```text
/generation          →  every path containing it
listThings           →  by operationId
forecast             →  by summary
```

Only the first 100 results are in the page at a time, with **Load more** below.
Elexon has 318 endpoints and the browser is never asked to hold all of them
just because it could.

---

## 4. Configure a request

The form is generated from the endpoint definition. Nothing about any specific
API is hardcoded.

Each field shows the declared type, format, and whether it is required —
including `required unknown`, which is **not** the same as optional. A gap in a
specification is a research question, and rendering it as `false` would answer
it silently.

Where a value is already configured, the field shows what will be sent and where
it comes from:

```text
format      type string · required unknown · effective json  [operator]
pageSize    type integer · required false · effective 5      [operator]
base        type unknown · required false · effective EUR    [spec]
```

Precedence, lowest to highest:

```text
specification default  <  bench.yaml  <  endpoint file  <  what you type
```

**Path parameters** are edited like any other. An endpoint whose URL cannot be
built reports which variables are missing rather than failing obscurely.

**Dates** get a date picker only when something *said* the parameter is
temporal — a declared `format: date`/`date-time`, or an explicit configuration.
The basis is shown next to the field:

```text
start_date  · format date · required true · [spec] treated as date
```

A parameter merely *named* `maybeDate` gets a plain text box. A name is not a
reason to render a calendar and send an ISO string to something that wanted an
integer.

**Headers.** `Accept` is editable because content negotiation is a real
experimental variable. Arbitrary headers can be added, but credential-bearing
names — `Authorization`, `X-API-Key`, `Cookie`, `apikey` and similar — are
**refused**. A secret typed as text is a secret the redactor was never told
about, so it would be written into the evidence tree unredacted. See §8.

---

## 5. Preview

**Preview request** resolves everything and shows exactly what would be sent:

```text
GET https://data.elexon.co.uk/bmrs/api/v1/generation/outturn/current?format=json

Accept: application/json

Body
none
```

…followed by where each value came from. Nothing is sent, and **no run
directory is created** — an engineer adjusting a parameter ten times should not
leave ten empty runs behind.

A request that cannot be built previews as a blocker *and still shows the
request it would have been*:

```text
BLOCKED unresolved_path_variable
no value for path variable(s) ['filterCopy', 'regionCopy', 'timestamp']
```

---

## 6. Execute

**Execute** runs the selected experiments — `basic` and `shape` by default,
which together cost one HTTP request because `shape` reads the response `basic`
already fetched.

The **Result** tab shows, per request: status, duration, size, content type,
whether a credential was attached, the full URL, response headers, the raw body,
and the body's sha256. Below that, one card per experiment with its hypothesis,
its design, what it observed, and its raw findings.

**Observed structure** is reported as a ranked candidate list, never a single
silent pick. Every candidate carries the reason it was nominated *and* the
reason it might be wrong:

```text
$.hourly   columnar   n=48   score 95
  2 sibling arrays of equal length 48; 'time' parses as timestamps
  row identity is positional across parallel arrays and is asserted by nothing
  in the response. If the arrays are not aligned, every derived row is wrong
  and nothing in the payload would reveal it
```

Non-JSON responses, empty bodies, `204 No Content` and error payloads are all
characterised rather than treated as failures.

---

## 7. Run experiments

The **Experiments** tab lists every registered experiment with:

- whether it applies to this endpoint, **and why or why not**;
- what it will do (its hypothesis);
- roughly how many requests it will spend, against the API's budget;
- whether it needs a credential you do not have.

Some take configuration. `pagination` lets you name the page, size, offset or
cursor parameter when the specification did not make it obvious:

```text
page-number parameter  [ page     ]
page-size parameter    [ pageSize ]
```

Anything you supply is recorded with basis `operator`, and the observation says
so explicitly — it is never folded into what the specification claimed. Supplying
configuration can also make an experiment that was *not applicable* become
applicable, and the tab updates to show that.

`deletion` is deliberately absent. Detecting a hard delete requires reading a
collection twice with a record removed in between, which cannot be arranged
against a third-party production API. It would only ever report "not
observable", so it is not offered rather than shipped as a stub. `bench
experiments` prints the same reasoning.

---

## 8. Credentials

`corpus/<api>/api.yaml` names a **reference**, never a location and never a
value:

```yaml
auth:
  mode: api_key_query
  query_param: key
  secret_ref: ocm/api-key      # resolved by a provider at request time
```

A reference is safe to commit, render and log. `env_var: OCM_API_KEY` is still
accepted and means exactly `secret_ref: env:OCM_API_KEY`; declaring both is
refused, because two answers to "where does this credential come from" is one
too many.

The reference is resolved by `lab/runtime/secrets`. Only the `env` provider is
implemented: `ocm/api-key` addresses `$OCM_API_KEY` — uppercased, with anything
that cannot appear in a shell variable becoming an underscore. `aws:`, `azure:`
and `databricks:` are designed for and **fail explicitly** rather than
answering "absent", which would send you to populate a vault Forge API
never reads.

### Three states, never two

| | means | next action |
|---|---|---|
| `present` | a value exists at the reference | none |
| `absent` | the provider answered, and there is nothing there | supply the credential |
| `unresolved` | the provider could not answer | repair the provider |

`unresolved` never degrades to `absent`. A vault that times out has told us
nothing about whether a credential exists, and "no credential in $X" is a
sentence Forge API would have no grounds for. The planner blocks the two
cases differently — `missing_credentials` and `credential_unresolved` — and the
interface renders them differently:

```text
Credential missing: ocm/api-key
Runtime is blocked. Documentation, parameters, preview and dry run all still
work — a missing credential is a recorded result, not a broken endpoint.

Credential state unknown: env:OCPI_TOKEN
The secret provider could not answer, so whether a credential exists is
UNKNOWN — not absent.
```

Kept separate throughout: **authentication configured** is what the API
declares and does not move when a provider fails; **credential available** is a
fact about this machine right now.

Blocked means blocked, not broken. In either state you can still browse the
endpoint, read its documentation, edit parameters, preview the exact request,
and see the blocker recorded as evidence with the request that would have been
sent. Only the request itself is withheld.

When a credential *is* present, the preview says one will be attached and which
reference it came from — enough to interpret a 401 — without ever showing the
value. Forge API never obtains it: it is handed a status, a reason and a
reference, and [a test asserts](../tests/test_secrets.py) that the machinery
producing a value is not reachable from that package. Resolution happens at the
transport, after the redactor has been taught the value and before the first
byte is sent.

---

## 9. Evidence and history

The **History** tab lists every run this endpoint has been through, newest
first, including runs produced by the CLI. Same tree, same format:

```text
evidence/<api>/<run-id>/manifest.json        what ran, on what code revision
evidence/<api>/<run-id>/interactions.jsonl   every request/response, sanitised
evidence/<api>/<run-id>/observations.jsonl   what each experiment saw
evidence/<api>/<run-id>/log.jsonl            the run's event stream
```

**open** loads a run's full evidence. **compare** puts a second run beside it
and diffs byte-for-byte:

```text
request     run-…144942Z                    run-…144901Z
basic:1     HTTP 200 · 7.1 KB · sha 6f7d…   HTTP 200 · 4.3 KB · sha d06a…
```

Hashes rather than record counts, because two pages of equal length holding
entirely different records are common and a count-based comparison calls them
identical.

---

## 10. Add a new API

No code, and no change to `lab/bench` or `lab/workbench`.

```bash
# 1. Describe it. Credentials are named here, never stored here.
cat > corpus/myapi/api.yaml <<'YAML'
id: myapi
provider: Example
name: Example API
tier: A
base_url: https://api.example.com
allowed_hosts: [api.example.com]
auth: { mode: none, required: false }
budget: { max_requests: 20, min_interval_seconds: 1.0 }
sources:
  - kind: openapi
    uri: https://api.example.com/openapi.json
    media_type: application/json
YAML

# 2. Acquire the specification, content-addressed and hashed.
uv run lab acquire myapi

# 3. Generate one endpoint definition per operation.
uv run bench import myapi

# 4. Optional: defaults for calling it.
cat > corpus/myapi/bench.yaml <<'YAML'
default_parameters:
  countryCode: DE
YAML
```

Refresh the browser. The API is in the catalog.

Two things worth knowing, both learned the hard way from real APIs:

- **The specification is often not served by the API's own host.** Both
  Nager.Date and Frankfurter serve theirs from a different domain. Add that
  host to `allowed_hosts`.
- **An API is not one document.** OCPI publishes one specification per module
  and role; the importer reads every acquired artifact and presents them as one
  surface, keeping each endpoint's origin addressable.

No machine-readable specification? Scaffold definitions by hand:

```bash
uv run bench scaffold myapi GET /things
```

The file records `source.kind: manual`, and everything the documentation does
not state stays `unknown`. Manual endpoints are first-class everywhere in the
workbench.

---

## 11. Execution states

Every endpoint has a **State** tab answering eleven questions separately:

```text
documented · acquired · imported · request constructible · request blocked
request sent · http success · data returned · data empty
response structurally understood · unresolved
```

`unknown` means *nobody has checked*. It is never rendered as `no`. An endpoint
that answered 2xx which nobody inspected reports `data returned: unknown`, not
`data returned: no` — because "we did not look" and "there was nothing" are
different research states with different next actions.

The API overview carries the same ladder as a **surface funnel**, which keeps
five different reasons for "no data" apart: the endpoint does not work; we never
acquired the specification; we never supplied the parameter; the credential is
missing; the provider returned nothing.

## 12. Cross-parameter constraints

Some providers reject combinations that OpenAPI cannot describe. Those rules are
declared in the endpoint file, or in `bench.yaml` when they hold API-wide:

```yaml
constraints:
  - kind: mutually_exclusive          # or required_together, max_range_days
    parameters: [forecast_days, start_date, end_date]
    basis: observed
    note: HTTP 400 "…is mutually exclusive with…"
    evidence: evidence/open_meteo/run-…
```

Preview checks them and **warns without blocking**. A constraint recorded from
one observation can be wrong, and violating it deliberately is a valid
experiment — the response is the evidence either way.

One check needs no declaration: sending a date lower bound with no upper bound.
The planner sends neither rather than half a window, because half a window turns
a working request into a rejection that reads like the endpoint's fault.

## 13. Connections: the two sides of a project

A project associates a source side and a destination side. Both are references;
neither is a copy. Since Proposal 0018 §3.3 a project writes to **one**
destination and reads from **at most one** source connection; the APIs it
calls are as many as it needs, and each sync names the one it calls.

```text
Project
├── APIs                      → the API connections this project calls through
├── Source Connection         → at most one workspace connection that reads
├── Destination Connection    → exactly one workspace connection that writes
├── Syncs                     → one call each, and where its records land
└── Ingestion Plan            → one per project, nothing to create: its tasks in order, and a sync no task runs as a task of one step
```

A project that referenced two destinations before the narrowing keeps both:
the screen names the count, marks every reference after the first as one to
remove, and refuses to add another until one is left.

**APIs** lists the API connections this project calls through (Proposal 0019
§3.5). An API's base URL, host allowlist, budget and endpoints stay in the
corpus; the connection carries the scheme, the key and the operations it is for,
and a sync calls through one of them. *Add API connection* offers the
workspace's API connections the project has not imported, a *New API
connection* form opened with the API's declared scheme filled in, and the
library — adding an API from there takes the workspace's connection for it when
there is exactly one, makes a connection of scheme `none` when the API declares
no authentication, and otherwise adds the membership as one that still *needs an
API connection*, through which nothing is sent.

**Ingestion Plan** is one per project and not something to create (Proposal
0019 §3.3): it is the project's tasks, drawn in the order they were made. A task
is an ordered chain of syncs, each step running a sync of this project or a
dataset on its source, a later step once per record of the one before it, a
binding carrying one field of the earlier output into a parameter of the later.
A sync no task runs is a task of one step and is drawn as one, with what it
still needs said on the card; from there the call opens, or a task starts with
that sync as its first step. Deleting a task gives its syncs back to the plan,
each alone again. The plan has no schedule and no run history (Proposal 0015
§5 stands): the tab draws what would be ingested, and sends nothing.

**Destination Connections** are defined once for the whole workspace and
referenced from a project, for the reason connections are: two projects pointing at
one warehouse must not be able to hold two versions of it. Six systems can be
reached — Snowflake, PostgreSQL, Amazon Redshift, Databricks, Google BigQuery
and Azure Synapse — and [warehouses.md](warehouses.md) says what each needs.
The form asks for each system's own keys; the secret (a password, a token, a
service-account key) is never configuration. The field is called what it is —
*password*, *private key (PEM)* — and it is given one of two ways (Proposal
0018 §3.4). **Typing it** is the default: a typed password is sealed with the
workspace's key and held in a row of its own that goes with the connection;
the connection names it by reference, `held:connection/<id>`, so no model
gains a field a value could occupy. It is never shown again and does not
travel with an export. **By reference** — `secret_ref`, an environment
variable or a vault entry, which is what an export carries — is the other way,
and *Choose from Secrets…* beside the field lists what the workspace has
declared or already uses, so a reference is picked rather than typed from
memory. The key is a secret like every other, reached by reference —
`env:LAB_HELD_SECRET_KEY` unless `LAB_HELD_SECRET_KEY_REF` names a vault entry
— and never held; without a reachable key, typing a password is refused and
a reference is the only path, which is how a workspace that must not hold
passwords says so. The Secrets screen shows the key's state.

**Test connection runs in a child process.** The driver is imported, the
session opened and the probe run by a process that is allowed to hang or die;
the server reads one answer from it, through a redactor, with a 90-second
limit. A driver that freezes on this machine — an emulated image once froze
every thread of the server this way — costs one sentence on the screen and
nothing else.

**New connection walks three steps.** Direction first — a source that datasets
read from, a destination that syncs write to, or an API that requests
call — then the system (or the API), each with its mark and a note when its
driver is not installed, then the details: name, description, the system's own
keys, the authentication method and what it needs, and the credential. Editing
an existing connection opens the details directly; `change` beside the system
goes back a step.

**An API connection** (Proposal 0018 §3.1) is how a request to an API
authenticates: an API in this workspace, the scheme its requests carry — which
header or query parameter, the word before a bearer token, the scopes — the
credential, and **which of the API's operations this credential is for**. That
selection is over the API's definition and never a copy of it; empty means
every operation, and it is enforced: an endpoint outside the selection is not
offered the connection, and a request that names one anyway is refused by
name. On an endpoint inside a project, the call goes through the project's
connection for that API when exactly one is for the operation — *Calls
through …*, not a choice; with several, *Credential* offers them and a call
through none is refused rather than sent without a key; with none, the page
says so and offers to add one. A sync records the connection it calls through,
and carries its own values — the connection says *which operations*, the sync
says *with what* (§3.2). Outside a project the API's own configuration acts,
as it always has.
Authentication profiles, which used to carry the scheme, were turned into API
connections by stage 5 and are gone.

There are two places to reach them, and the difference matters:

| | |
|---|---|
| **Workspace → Destinations** | every destination, including ones no project has adopted. Create, edit, test, delete. Creating here associates nothing. |
| **Project → Destination Connections** | only this project's. Creating here also adds the reference to the project; `Add existing destination` adopts one that already exists. |
| **Workspace → Syncs** | every sync in the workspace, whichever project owns it, with its call, its destination and what it still needs; open the call, run or delete from the row. *New sync* asks which project first, because the references a sync holds are the project's, then opens that project's sync form: the API, the endpoint and where the records land. A task chains these. |

A destination deleted from the workspace screen is reported as `missing` by every
project and sync that referenced it, rather than silently removed from them.


Setting Snowflake up — the user, the role, the warehouse, and who grants what —
is in [snowflake-destination-setup.md](snowflake-destination-setup.md). It also
covers the group-access question: privileges attach to roles, so adding a person
is one `GRANT ROLE` and never an object-level grant. The other five systems are
in [warehouses.md](warehouses.md).

**Test Connection is explicit.** Nothing contacts a destination because one was
created or edited. The test opens a session, runs `SELECT 1`, closes it, and
reports one of four outcomes:

| | |
|---|---|
| `ok` | the warehouse answered the probe |
| `failed` | it was contacted and refused, or the probe failed |
| `blocked` | we declined to try: no credential, missing config |
| `unsupported` | the driver is not installed in this build |

`blocked` and `unsupported` are statements about *us*, not about the warehouse.
Collapsing either into `failed` would report "your warehouse is unreachable"
about a warehouse nobody contacted. Every driver is an optional extra, named
after the system, and `bin/serve` prints which are installed:

```bash
uv sync --extra snowflake
```

**A sync** (Proposal 0019 §3.1) is one call and one landing. The call is the
endpoint, the values you typed on its page, the target and the credential it
presents — only what you overrode is stored, and every layer below is resolved
fresh on every preview. The landing is the project's destination, the table
and the record path. The record path is what *you* confirm: Phases 3.2–3.7
established that structure, documentation, repeated observation, containment
and identifier evidence together still do not identify which record candidate
a person wants. *Save as sync* on an endpoint page lands the call in the
project's destination when it has one, in a table named after the endpoint,
and waits for the record path; without a destination it is a draft, and the
Syncs tab says so. *Run* on a ready sync makes the call and loads the records;
nothing runs on save. Until 0019 a sync pointed at a separate "saved request";
the two are one row now.

## 14. The Store, and My Library

Two libraries, one screen, and the difference between them is who has vouched
for what.

**The Store** shows every API it knows, and says of each what it is. The
catalog it ships with — 496 APIs across Brazil, Europe and the United States,
a markdown table in `lab/store/catalogs/` — is the shelf: it is seeded the
first time anybody opens the Store, and every row is on it unless the owner
declined it (Proposal 0012). Each listing carries a **state**:

```text
ready        a corpus API with its endpoints imported and vouched for: callable
documented   its OpenAPI document was found and read; its operations are rows
             in the database, its servers are known, nothing is confirmed and
             nothing can be called yet
described    the catalog's word only: name, region, category, documentation
declined     the owner said no; kept with the reason, off the shelf
```

A change to the catalog is a change to that file, in a commit somebody
reviews; `bench store seed` applies it and does nothing when the file has not
changed. Nine research-corpus APIs are vouched for by a `library/<id>.yaml`
each; the ones with endpoints are on the shelf as `ready`, the ones without
wait in the queue and say so.

Twelve of the catalog's fifteen columns say `Varies` or `N/A` on every row.
Those load as **unknown** and are rendered as unknown, the way everything nobody
has established is rendered here. "Varies" is not a fact about an API.

**The review queue** is the application owner's — a platform role, named with
`bench db platform-admin <email>`, and not a workspace admin's, because the
Store is offered to every organisation on the installation. (With no account
anywhere, the local operator is that owner.) Three kinds of row wait in it:
a catalog entry whose document has not been read, an API somebody submitted,
a vouched-for API with nothing to call. A documented entry needs nobody and
is not in the queue; its page still offers the owner Approve. Four acts, per
row or from the command line:

```text
Prepare    find the entry's OpenAPI document — one shipped with the catalog,
           one apis.guru lists, the documentation page and the links on it,
           the well-known paths on its host — and read off what the catalog
           left as "Varies"                             bench store prepare
Approve    build the API from that document, vouch for it, put it on the
           shelf. The hosts the document declares are what you approve;
           when it declares none, you type the base URL
                                                       bench store approve
Build      describe it by hand from what the queue knows — the base URL and
           the first endpoints are yours to type — vouch for it, and make
           the listing its                             bench store build
Decline    not this one; kept as a state with its reason, not deleted
```

Preparing says on what **basis** each cell was filled, and the interface shows
it under the value: `documented` (read out of the OpenAPI document: security
schemes, response media types, parameter names, declared webhooks) or
`heuristic` (words on the documentation page — "API key", "cursor", "webhook").
A documented value is never overwritten by a guess, the catalog's own word is
kept unless a document says otherwise, and a page that several listings share
— an open-data portal — is not read at all, because whatever it says is about
the portal. `bench store prepare --write-catalog bundled` puts what was found
back into the catalog file, so the next fresh database starts from it.

**More than one door.** A document found on the listing's own pages is one way
an entry becomes ready, and on the first catalog it covered 13 of 496.
Preparing looks in four places, in this order, and the note on the row says
which one answered:

```text
shipped     a document Forge API's maintainers wrote by hand from the
            provider's documentation — lab/store/specs/<key>.yaml, named
            `bundled:<key>.yaml` wherever a listing names its document. For
            the APIs behind one shared portal page that no pass will ever
            prepare: the Brazilian public APIs. Reviewed in git like the
            catalog, and deleted the day the provider publishes its own
apis.guru   the index of published documents, asked for the listing's
            provider (the registered domain of its URLs) and answered with a
            document named like the listing. A provider with forty documents
            is not a match; one of its forty named like the listing is. One
            document not named like the listing is not a match either —
            google.com lists exactly one, and it is not the Maps API
its pages   the documentation URL, the specification-shaped links on it, the
            root of a GitHub repository it points at
well-known  /openapi.json, /swagger.json, /v3/api-docs … on its hosts
```

Each of those is a document, prepares as `documented`, and is **read into the
database**: the bytes, and every operation as the importer reads it — method,
path, parameters, what it says about pagination, and the definition
`bench import` would have written — in `store_document` and
`store_operation`. The listing's page shows the servers the document declares
(unconfirmed, and said so) and the operations. A document the catalog file
names is read as it is, one fetch, before any search; the five shipped ones
are read at seed time with no network. Every one is approved through the same
button. A shipped one is recorded on the API as a *local* source,
because there is no URL to go back to, and the note on the API says whose
word it is. A document that declares no server — or declares one that is
plainly not the API's, the way a third party's copy can say `localhost` —
is approved with the base URL you type, on the review screen's prompt or
with `bench store approve <key> --base-url URL`; the API's notes say it was
typed, and by whom. A document that declares no security scheme and an explicitly
empty top-level `security: []` has said something — no credential — and the
authentication cell says `none`; one that simply omits both stays unknown.

For an entry no document describes there is **Build it by hand**, on the
queue row and on the entry's page. It opens the describe-by-hand form with
everything the queue knows filled in and its basis beside each value: the
name, the documentation, the authentication a pass read off a document or a
page — a heuristic `api_key` is shown as a word on a page, never as the
provider's statement. Two things are never filled in. The base URL, because
the catalog's website is where people read about an API and not where
requests are sent; and the endpoints, because a listing has none. You type
both — `GET /v1/things`, one per line — and the API is built through the
same writer the endpoint screen uses (`source.kind: manual`), vouched for,
and the listing becomes its, keeping its catalog columns. With an endpoint
it is on the shelf; with none it waits in the queue as *needs endpoints*.
The owner's act, gated in the route table beside Approve; anybody else
pressing the same button on a Store page gets an API of their own. From a
shell:

```bash
uv run bench store build banco-central-sgs-api \
    --base-url https://api.bcb.gov.br/dados/serie \
    -e "GET /bcdata.sgs.{codigo}/dados" \
    -e "GET /bcdata.sgs.{codigo}/dados/ultimos/{n}"
```

A row built by hand says `operator` where a document-built one says
`documented`: every endpoint on it is an operator's assertion, and the basis
column says so rather than letting it pass for a document's word.

**My Library** is what you hold: the APIs you built, and the ones you took from
the Store. Taking is one button — *Add to my library* — and copies nothing: the
API stays defined once, and what is recorded is that you hold it. Taking it back
out is one click too, and touches nobody else's shelf.

An API that is in the Store is **not** automatically in anyone's library. Before
the Store existed an ownerless corpus API was everybody's; one the owner has
vouched for is yours when you took it — and using it in a project counts as
taking it. What was never vouched for keeps the old rule, so an API you wrote
into `corpus/` by hand is still yours on the next start.

**Search and filters** are the same on both tabs, and the same grammar the
command line uses (`bench store list --q …`):

```text
weather                          a word: name, provider, region, category, documentation
"open data" region:Europe        a phrase, and one field
category:"Weather / Meteorology" a field with spaces in its value
kind:corpus auth:none            ready to call, and needs no credential
in_use:no                        My Library: what you hold and no project uses
project:ev-charging              My Library: what that project uses
held:no                          the Store: what you have not taken yet
-varies                          exclude a word
```

The selects beside the search box are the same filters, counted over the whole
tab so a select keeps offering what you could switch to. `unknown` is a value
in them: the number of listings whose authentication nobody has established is
a fact, not a gap to hide.

**What the database records.** Two tables, and for the first time the rows are
the record rather than a mirror of a file — a holding is about a person and a
listing, neither of which is a file (Proposal 0010 draws this line):

```text
store_listing    one row per API on offer, catalog or corpus, published or withdrawn
library_entry    one row per person per listing they hold: who, which, when, how
```

`how` is `store` (the button), `project` (added to a project), `owner` (built
it) or `file` (a `members:` line in a library file from before the table). That
is what answers *what are people bringing in*, which is the question the Store
exists to be asked. Every take and release also lands in `input_event` like any
other write, so the history survives a release.

**Adding an API to a project** offers your library — the half of it that is
ready to call. A catalog entry has no endpoints until the owner builds it;
*Build it from its documentation* opens New API with the name filled in and the
documentation to hand, and the API you build that way is yours rather than the
Store's.

**Accounts.** Signing up emails an activation link; until it is followed the
account exists and cannot sign in. The link expires in a day and works once. A
person whose link expired, or never arrived, asks for another from the sign-in
page — *Send the activation email again* — and every earlier link stops working
when the new one is issued. On a machine with no SMTP configured the link is
shown on the page instead, and the database records which of the two happened
(`email_verification.sent_at`), because "we emailed you" and "we showed you a
link" are different things to have told somebody.

## 15. What Forge API will not do

It does not infer an incremental strategy, a primary key, deletion semantics,
a pagination contract, or a task. It collects the evidence those
decisions will eventually be made from, and keeps five things apart while it
does:

```text
documented   ·   observed   ·   operator supplied   ·   heuristic   ·   unknown
```

An observation is about the run that produced it. A specification claim is
about a document. A guess from a parameter name is a guess. The interface shows
which is which everywhere, because conflating them is the failure mode
all of Forge API exists to avoid.
