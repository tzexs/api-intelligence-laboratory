# Proposal 0011 — getting an API into the Store when there is no OpenAPI document

*Status: written 2026-09-07 at the end of the Store work (PRs #12 and #13) as a
brief for the next session; sections 1–6 are that brief as it was written.
Section 7, added the same day, says what the session built, what it measured,
and what it left. Sections 4.1, 4.2 and 4.5 are implemented, 4.7 in part; 4.3
and 4.4 are not; the two decisions in section 5 are still the owner's.*

---

## 1. Where things stand

Two pull requests, merged the same day.

**#12 — the Store, a personal library, and who holds what.**

- A catalog of 496 APIs (Brazil 99, Europe 200, United States 197) shipped as a
  markdown table in `lab/store/catalogs/`, translated to English, seeded into
  the database on first read and re-applied only when the file's digest changes.
- Two tables, the first in this repository whose rows are the record rather
  than a mirror of a file: `store_listing` (one row per API on offer, `catalog`
  or `corpus`) and `library_entry` (one row per person per listing they hold —
  who, which, when, how). Neither is workspace-scoped: the Store crosses
  organisations, a library follows the person.
- One search grammar for the Store, My Library and the command line
  (`lab/store/search.py`): words, `field:value`, quoted values, exclusions,
  facets counted over the whole tab. My Library adds `in_use`, which projects
  reference an API you hold.
- Activation: `POST /api/auth/resend`, a "send the activation email again"
  link on the sign-in page, and `email_verification.sent_at` recording
  whether the email left or the link was shown on the page.

**#13 — the shelf is what is ready, the queue is the owner's, and a catalog is read.**

- **Entry criterion.** The Store offers an API when it is ready to call (a
  corpus entry with its endpoints imported) and the application's owner has
  approved it. A catalog entry is a candidate: it seeds the review queue, not
  the shelf.
- **Owner-only review.** `PlatformCapability.CURATE_STORE`, held by the
  platform `admin` (`bench db platform-admin <email>`) and by the local operator
  when no account exists. `Capability.PUBLISH` left the workspace vocabulary. The
  Review tab is hidden from everybody else.
- **Prepare** (`lab/store/prepare.py`, `bench store prepare`, the button):
  finds a listing's OpenAPI document — documentation page, specification-shaped
  links on it, well-known paths on its host, at most 14 URLs — and reads off
  what the catalog left as "Varies": authentication from security schemes,
  formats from response media types, pagination from parameter names,
  webhooks and streaming from what is declared. A page with no document is read
  for hints. Every cell says its **basis**, `documented` or `heuristic`; a
  documented value is never overwritten by a guess; a page shared by several
  listings is a portal's and is not read; a document found on a portal is
  reported by title and not recorded as any listing's.
- **Approve** builds the API from the document found, through the same path
  New API uses, writes the `library/<id>.yaml` that says the owner vouched for
  it, and the listing becomes corpus-backed with its catalog columns kept.
- The catalog file gained two columns, `OpenAPI` and `Basis`, and carries what
  a pass found so a fresh database starts from it.

**One pass over the 496, as shipped:**

| outcome | entries |
|---|---|
| OpenAPI document found (approvable with one click) | 13 |
| rows filled from a document (`documented`) | 22 |
| rows filled from a documentation page (`heuristic`) | 96 |
| hosts that answered nothing at all | 115 |
| on the shelf today (corpus, ready, vouched for) | 7 |
| in the queue today | 498 (496 candidates + `github`, `pokeapi` vouched for and empty) |

The 13 is the number this proposal exists to move.

**Where the code is.**

| what | where |
|---|---|
| catalog file, parser, renderer | `lab/store/catalogs/`, `lab/store/catalog.py` |
| listings, holdings, seeding, preparation records | `lab/store/registry.py` |
| discovery, reading a document, reading a page | `lab/store/prepare.py` |
| the search grammar | `lab/store/search.py` |
| rows for the three tabs, approve/decline/take | `lab/workbench/service.py` (`_library_rows`, `review`, `approve_listing`, …) |
| routes | `lab/workbench/app.py` (`/api/store…`, `/api/library/review`, `/api/library/mine`) |
| who may do what | `lab/access/permissions.py`, `lab/workbench/authorisation.py` |
| the screens | `lab/workbench/static/app.js` (`showApis`, `listingTable`, `reviewActions`, `showListingInfo`) |
| command line | `bench store seed / prepare / review / approve / list / stats`, `bench db platform-admin` |
| tests | `tests/test_api_store.py` |
| docs | `docs/workbench.md` §14, `docs/data-model.md` §7b |

---

## 2. The ask

> Não temos que importar automaticamente somente as que forem da OpenAPI. Claro
> que ajuda. Mas quero habilitar mais formas de importar de forma fácil, uma vez
> que já temos informações suficientes.

Read plainly: an OpenAPI document is one way an entry becomes ready, and it
covers 13 of 496. The queue already knows a good deal about the other 483 —
name, region, category, documentation, and after a preparation pass often the
authentication mode, protocol and pagination style. That knowledge should get
an entry most of the way to a corpus entry, and there should be more than one
door in. **Easy** is the operative word: the owner should be able to take an
entry from the queue to the shelf in a few minutes with what is at hand, not
by starting from a blank form.

Two things this must not become:

- **Guessing what a request can be sent to.** A documentation URL is not a base
  URL, and "fetching a description of an API is not permission to call one" is
  the boundary the whole runtime rests on. Every path below either takes the
  base URL and hosts from a document that declares them or asks a person to
  type them; none derives them from the catalog's website column.
- **A second kind of API.** Whatever the door, what comes out is a corpus entry
  the same planner, budget, recorder and redactor read. Today that is
  `lab.discover.create.create_api` (from a document) and
  `create_api_manually` (from a form), and every new door should end in one of
  those two.

---

## 3. What is known per entry, and what a corpus entry needs

| a corpus entry needs | the queue has today | gap |
|---|---|---|
| `id`, `name`, `provider` | name; provider only when a document declared one | derive from the key, as `approve_listing` does |
| `base_url`, `allowed_hosts` | only when a document declared servers | **the gap.** A person, or a document |
| `auth` mode, header/query name, `secret_ref` | mode for 69 rows (`documented` or `heuristic`); header/query name only from a document | name of the credential reference is derivable from the id |
| `budget` | — | defaults (20 requests, 1 s), as New API does |
| at least one endpoint (method, path, parameters) | — | **the other gap.** A document, a collection, a page, or a person |
| `documentation_url`, `notes` | yes | — |
| region, category, suggested project, difficulty | yes | travel on the listing, not the corpus entry |

So there are exactly two gaps — where the API is served, and what its
operations are — and every door in section 4 is a way to close them.

---

## 4. The doors, in the order I would build them

### 4.1 Look the document up before searching for it — apis.guru and the provider's GitHub

The cheapest win. `apis.guru` publishes an index of OpenAPI documents keyed by
provider host (`api.github.com`, `api.twilio.com`, `stripe.com`, …), and many
providers keep their document in a public repository (`Asana/openapi`, which
the pass found only because the documentation page linked to it). Two lookups
in `Probe.discover`, before the well-known paths:

1. the apis.guru list, matched on the host of the listing's URL and
   documentation URL — one fetch per pass, cached;
2. the provider's GitHub organisation, when the documentation URL names one,
   searched for `openapi.*` / `swagger.*` at the repository root.

Both are documents somebody else published, so they carry basis
`documented` and go through the same approval. Expected yield: tens of
entries, mostly in the United States block, at no cost to correctness.

### 4.2 Build by hand from the queue, pre-filled

Everything already exists except the pre-filling and the link back:
`create_api_manually`, the *Describe by hand* screen (`showManualApi`), and
`bench scaffold <api> GET /path`. What is missing:

- an action on a queue row, **Build by hand**, that opens the manual screen with
  name, provider, authentication mode, header/query name and documentation URL
  filled from the listing (and its basis shown beside each, so a heuristic
  `api_key` is not mistaken for something the provider said);
- the owner types the base URL and the first endpoint or two;
- on creation, the listing becomes corpus-backed the way `approve_listing`
  does (`store_mod.approve_listing`, the library file, the catalog columns
  kept) — today the manual path creates a personal API with no tie to the
  listing.

This is the door for the Brazilian public APIs behind shared portals
(`dados.gov.br` is the documentation URL of dozens of them), which no automatic
pass will ever prepare. Ten minutes per API for somebody who has the
documentation open.

### 4.3 Postman collections

`lab/extract/postman.py` already reads a collection — for the milestone-1
pipeline, into claims, not into endpoint definitions. The bench importer knows
one format (`import_openapi`). Work:

- `lab/bench/importer.py`: a collection → `EndpointDefinition` path (method,
  URL path, query and path variables, headers, example bodies; `basis:
  documented` for what the collection states);
- `create_api` accepting a collection as the specification (the artifact kind
  exists: `ArtifactKind`), or a collection → OpenAPI conversion step so one
  importer stays;
- discovery: a `*.postman_collection.json` link on a documentation page, and
  the "Run in Postman" button's collection id, are both findable by
  `page_links` with one more pattern.

Yield: uncertain but real — many SaaS and fintech providers publish
collections and no OpenAPI.

### 4.4 Operations read off the documentation page, as heuristics

A documentation page routinely lists its operations as `GET /v1/things` in
headings and code blocks, and its examples as `curl https://api.host/v1/…`.
Those are extractable: method + path from the headings, base URL from the
example's host (which, unlike the page's host, *is* a place requests are
sent). Recorded with basis `heuristic`, shown on the queue row as "N operations
read off the page", and turned into a corpus entry only when the owner has
looked at the list and confirmed the hosts — the same confirmation New API
asks for.

Medium effort, medium risk, and the risk is the one this repository is
built to name: a guess dressed as a statement. It is acceptable exactly
because the basis travels with it and a person confirms it.

### 4.5 Hand-authored minimal specifications, shipped with the catalog

For the block that matters most and is hardest to prepare — the Brazilian
public APIs (IBGE, BCB SGS and PTAX, ViaCEP, BrasilAPI, Câmara, Senado, Portal
da Transparência) — the platform's owner writes a minimal OpenAPI document
once, by hand, from the documentation: servers, three or four operations, the
security scheme. A directory `lab/store/specs/<key>.yaml`, picked up by
preparation as `spec_url: file:…` with basis `documented` (it *is* a
document, written by us; the note says so), reviewed in git like the catalog.

Highest payoff per hour for the Brazilian block; no code beyond a `file:`
branch in `fetch_spec` and a lookup in `prepare_listing`.

### 4.6 The other description formats, for completeness

| format | how it would enter | worth it |
|---|---|---|
| Swagger 2.0 | already read (`OpenAPIDocument`) | done |
| GraphQL | one endpoint, `POST /graphql`; the schema by introspection, when the server allows it, becomes documentation of the operations | later; the `protocol` column names it for a handful of entries |
| WSDL / SOAP | the manual door (4.2) with `SOAPAction` headers, which the tests already exercise | as needed |
| RAML, API Blueprint, WADL | converters exist; low incidence in this catalog | no |

### 4.7 The 115 that answered nothing

Timeouts and bot protection. A second pass with a longer timeout and a browser
user agent would recover some; the ones behind a WAF will not answer a script
and should be marked as such rather than retried forever. Cheap, and it is
information: "could not reach" is a different queue state from "no document".

---

## 5. Loose ends from #12 and #13

Things decided one way that could be decided the other, and things not done.

- **Store visibility.** The Store shows what is ready and approved: 7 APIs
  today. The alternative is the open catalog — every entry visible to
  everybody as `catalog entry`, takeable as documentation only, with `kind`
  separating what is ready. #12 did that, #13 reversed it on the entry-criterion
  ask. If the goal is browsing the whole catalog, the open catalog is the right
  design and the change is small (the `offered` rule in `_library_rows`, the
  seed's `published` default, `take` for catalog rows). **Decide.**
- **The catalog's documentation URLs.** Dozens of Brazilian rows point at the
  same portal page. Those rows cannot be prepared automatically until the
  catalog names each API's own documentation — a research task on the file,
  not a code task.
- **Title mismatch is a hint, not a gate.** Approving builds whatever the
  document declares. `european-parliament-api` found an internal "Contact
  Application API"; the queue flags it and would still build it on Approve.
- **Heuristic reading is keyword lists** (English, Portuguese, some French).
  No rate limit, pricing or streaming detail is read off a page.
- **`github` and `pokeapi`** are vouched for and empty. `bench import github`
  writes 1 220 endpoint files (a `study_paths` subset is the decision to make);
  `pokeapi` declares no OpenAPI source at all.
- **Bulk approval** exists on the command line (`--all-prepared`) and not on
  the screen; approving by key is the careful path either way.
- **The first account** on an install is a workspace admin, not the
  application's owner; `bench db platform-admin` is an explicit step. On a
  single-tenant install it could be automatic. Decide.
- **A converted listing keeps its catalog key** (`asana-api`) beside the corpus
  id (`asana`); links carry either.
- **`prepare_all` has no test at scale**; the network is mocked with `respx`
  for four hosts.
- **Performance.** The corpus is cached per file signature; a search answers in
  about 80 ms warm. `_library_rows` still reads all ~500 listings per request,
  which is fine at this size and worth a query with filters at ten times it.

---

## 6. A plan for the session

1. **4.1** apis.guru and GitHub lookup in discovery, then one more `bench store
   prepare --write-catalog bundled`. Measure the 13 again.
2. **4.2** Build by hand from the queue, pre-filled, linked back to the listing.
3. **4.5** A `specs/` directory and the first five Brazilian documents.
4. **4.3** Postman collections, if the catalog's providers turn out to publish
   them (check the documentation pages of the SaaS block first).
5. **4.4** Operations off the page, last, and only with the confirmation step.
6. Decide the two open questions in section 5 — Store visibility and the
   first account — before any of it, because both change what the queue is
   for.

Everything in this repository stays in English, the catalog's rows included;
the conversation may be in Portuguese. (`working-language` in memory.)

---

## 7. What the session built (2026-09-07)

Three doors, in the plan's order, and one pass. Every one ends in
`create_api` or `create_api_manually`; none derives a base URL from the
catalog's website column.

### 7.1 Looked up before searched for (4.1)

`Probe.discover` now takes the listing's name and asks apis.guru for its
provider before trying the well-known paths (`lab/store/prepare.py`:
`parse_index`, `index_lookup`, `registered_domain`, `name_words`). The index
(`https://api.apis.guru/v2/list.json`, 2 529 providers) is fetched once per
pass. The match is twofold and deliberately strict, because a found document
is one click from the shelf:

- the **registered domain** of the listing's URLs says which provider
  (`developer.twilio.com` → `twilio.com`, `www.bcb.gov.br` → `bcb.gov.br`);
- the **listing's name** says which of the provider's documents, and it has to
  say it. A provider with one document not named like the listing is not a
  match (`google.com` lists exactly one, "Travel Partner API", and thirteen
  Google rows would otherwise have got it). Among several, the provider's own
  name is on every one, so only the listing's other words count: "Twilio
  Messaging" is one of Twilio's forty-four, "Twilio API" is none of them, and
  the note says so rather than picking.

The provider's own copy (`x-origin`, when its format is swagger/openapi) is
tried before apis.guru's mirror, so the URL recorded is the provider's where
it still answers. A repository the listing points at (`github.com/<org>/
<repo>`) is tried at its root for the five conventional names; the catalog
has three GitHub URLs and none is a repository root, so that door's yield on
this catalog is zero and it is kept for the next catalog. Every document found
this way says in its note where it came from ("listed by apis.guru as
`vercel.com`"; "at the root of the repository"). An unreachable index is said
on every row nothing was found for, so "could not ask" and "not listed" stay
apart.

A document that declares no security scheme *and* an explicit top-level
`security: []` now reads as `auth: none` with basis `documented`; one that
merely omits both stays unknown, as before.

### 7.2 Built by hand from the queue, pre-filled (4.2)

- `GET /api/store/<key>/build` says what the form starts from
  (`lab/store/build.py`: `prefill`, `auth_prefill`): id from the key, name,
  provider, documentation, and the authentication mode the listing carries
  mapped to one this build attaches — with the listing's own word, its basis
  and a note beside it, so a heuristic `api_key` reads as "a word on the
  documentation page" and `oauth2` reads as "cannot attach; sent
  unauthenticated". `base_url` is `null` in that payload on purpose.
- `POST /api/store/<key>/build` (`Workbench.build_listing`) takes the base
  URL, the hosts, the first endpoints (`METHOD /path`, checked all together
  before anything is written) and a note; creates the API through
  `create_api_manual`, writes each endpoint through `create_endpoint_manual`
  (`source.kind: manual`), writes `library/<id>.yaml` as published, and makes
  the listing corpus-backed with its catalog columns kept — the same three
  writes `approve_listing` does. With an endpoint the row is on the shelf;
  with none it waits as *needs endpoints*.
- The route table gates the POST with `CURATE_STORE`, beside Approve. The
  GET is a read. Anybody else pressing *Build it by hand* on a Store page gets
  the same pre-filled form and an API of their own.
- The screen: `showManualApi(build)` in `app.js`, opened by *Build it by hand*
  on the queue row's menu, the review card and the entry's page. New fields on
  the describe-by-hand form for everybody: authentication (mode, header,
  query parameter, credential reference), documentation URL, and *First
  endpoints* (one per line). The hosts follow the base URL until edited.
- `bench store build <key> --base-url … -e "GET /path"` from a shell.
- A row whose every endpoint is an operator's says `operator` where a
  document-built one says `documented` (`store_mod.OPERATOR`, computed on the
  row, never written to `store_listing.basis`).

### 7.3 Documents shipped with the catalog (4.5)

`lab/store/specs/<key>.yaml`, addressed as `bundled:<key>.yaml` wherever a
listing names its document — the catalog's `OpenAPI` column, `spec_url`, the
note. Not `file:`: a bare file name under one directory is the whole address
space, so no `spec_url` a row could carry reads anything outside it
(`lab/store/bundled.py`). Preparation looks here first; approval reads it off
the disk and records it on the API as a *local* content-addressed source,
because there is no URL `lab acquire` could go back to, and the API's notes
say whose word it is.

Five, written from the providers' documentation: `ibge-localidades-api` (6
operations), `banco-central-sgs-api` (2), `banco-central-ptax-api` (5, the
OData function paths kept literal), `viacep` (3), `brasilapi` (11). Each
declares its server and `security: []`. Câmara dos Deputados was not needed:
the earlier pass had already found its document.

### 7.4 The measure

From the two passes this session ran — `bench store prepare --write-catalog
bundled` over the 496, then the 115 hosts that had answered nothing again with
`--timeout 25` — and written into the catalog file this commit carries.

| outcome | before | after |
|---|---|---|
| OpenAPI document found (approvable with one click) | 13 | **36** |
| of which named by apis.guru (the provider's own copy, or the mirror) | — | 20 |
| of which shipped with the catalog, written by hand | — | 5 |
| of which on the listing's own pages or well-known paths | 13 | 11 |
| documents lost against the earlier pass | — | 0 |
| rows filled from a document (`documented`) | 22 | 36 |
| rows filled from a documentation page (`heuristic`) | 96 | 87 |
| hosts that answered nothing at all | 115 | 113 |

Of the 36, four declare no servers (INPE Queimadas, SmartDublin, TheTVDB,
data.europa.eu) and are approved with a base URL the owner types (`bench
store approve <key> --base-url`, or the review screen's prompt, added the
same day); seven carry the title-mismatch flag, GitLab's among them
(apis.guru lists a third-party document served at `localhost`, which the
same typed base URL overrides), which is the loose end in section 5 doing
its job. The `documented` count
equals the found count now because the nine rows below were cleared. The
longer timeout recovered nothing: 113 hosts do not answer a script, which is
now recorded as such rather than retried.

### 7.5 Not built, and why

- **4.3 Postman collections.** Not started; the SaaS block's documentation
  pages were not surveyed for collections this session. The importer path
  (collection → `EndpointDefinition`) is the work, and it is unchanged.
- **4.4 Operations read off the page.** Not started, on the plan's own
  ordering (last, and only with the confirmation step).
- **4.7 The unreachable hosts, in part.** `bench store prepare --timeout`
  exists now, and a second pass with 25 s over the 115 ran: 113 still answered
  nothing, 2 answered with no document. A browser user agent was **not** added:
  presenting a script as a browser to get past bot protection is the kind of
  thing this repository does not do, and a host that will not answer a script
  is a fact worth recording as one.
- **The two decisions in section 5** — Store visibility, and whether the
  first account on a single-tenant install is the owner — are untouched and
  still the owner's. Nothing here depends on either.
- **Nine rows carried a portal's cells, fixed.** `brasilapi`,
  `banco-central-pix`, five more rows behind `dados.gov.br` and the two BEA
  rows behind its sign-up page carried `documented` cells (`api_key_header`,
  `rest`, `json`) and no document of their own: a pass before #13 had read the
  shared page's document as theirs (#13 fixed the reading, not the rows). The
  shipped BrasilAPI document's `security: []` overwrote the first with `none`;
  the other eight were cleared by hand in the catalog file with this change,
  back to the catalog's own word. The rule that found them — `documented` with
  no `spec_url` is a portal's word — is now the catalog loader's: such a row
  loads with its cells and without the basis.
