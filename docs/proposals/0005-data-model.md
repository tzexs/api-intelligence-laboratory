# Proposal 0005 — the database behind Forge API

*Status: revision 3. The schema, the sync and the input recorder are
**implemented** in `lab/db/`; the filesystem is still the record and the database
is its mirror. Isolation by row-level security is written and runs on
PostgreSQL only — a SQLite file enforces nothing, and the CLI says so.*

## What is live now

- **Accounts are database-first.** Sign up, confirm by email, sign in — all
  against `app_user`, with the password kept as a PBKDF2 verifier and
  `auth_provider` recording which door the account came through (`local`,
  `google`, `microsoft`). `account_identity` holds the addresses that open it,
  attached automatically the first time a provider is used.
- **Sessions are signed JWTs** (HS256, standard library, `lab/access/tokens.py`).
  The signing secret lives in `app_setting`, so a restart does not sign everybody
  out. Signing out revokes the token's `jti`.
- **Every write in the interface reaches the database.** The files stay the
  record; a successful write schedules a mirror pass on a background thread, and
  the pass now *prunes* what the filesystem no longer has. Evidence is never
  pruned — a run outlives the project that asked for it.
- **Every write is also recorded** as an `input_event` with its fields
  classified: enums and references kept, free text hashed, anything
  credential-shaped refused outright.

## How to run it

```bash
uv sync --extra db                      # SQLAlchemy 2, nothing else
bench db init                           # create the tables (SQLite beside the workspace)
bench db sync                           # mirror this workspace into them
bench db stats                          # what is in there, and the two questions
```

For PostgreSQL, point `LAB_DATABASE_URL` at it before `init` — that is also
what turns row-level security on:

```bash
export LAB_DATABASE_URL='postgresql+psycopg://lab@localhost/lab'
bench db init && bench db sync
```

Recording what people type is opt-in for the same reason: it happens only when
`LAB_DATABASE_URL` is set, so an installation with no database configured behaves
exactly as it did before this existed.

| module | what it is |
|---|---|
| `lab/db/models.py` | every table below, in SQLAlchemy. Sequential `BIGINT` ids |
| `lab/db/engine.py` | where the database is; `session_scope` binds a transaction to one workspace |
| `lab/db/sync.py` | filesystem → tables. Idempotent; runs are append-only and synced once |
| `lab/db/telemetry.py` | `record_event`, and `classify` — the retention policy, in one function |
| `tests/test_database.py` | the schema claims, the sync claims, and what telemetry may keep |

Measured on this workspace: 17 APIs, 820 endpoints, 2 092 parameters, 225 runs
and 416 observations, synced in a few seconds; a second sync skips all 225 runs.

## Decisions taken since revision 1

| decision | consequence in this document |
|---|---|
| **Sequential ids, never UUIDs** | every table has `id BIGINT GENERATED ALWAYS AS IDENTITY`. See "Why sequential costs something" below — it is not free, and the price is worth naming. |
| **`workspace_id` on the important tables only** | it is on the tables a query filters by, not on every child row. The rest reach their workspace through their parent. |
| **The Store is its own service** | `library_entry` and the publication flow leave this schema. What stays here is a *reference* to a published API and a cached copy of what the Store said. |
| **One business never sees another's data** | one rule, enforced in one place, and the schema is arranged so a query that forgets it cannot compile. |
| **Transactional now, warehouse later** | this model is OLTP. The analysis tables are a projection of `input_event`, and where they will live is a decision for later. |

## What this is for

Two questions drove it, and they are not the usual ones.

**"What did the user actually put in?"** Not "what is the final configuration" —
the filesystem answers that already — but every input, one by one, in order: the
URL somebody pasted, the auth mode they picked and then changed, the host list
they approved, the parameter they typed and deleted. That trail is the product's
research material. It is how we learn which APIs people are integrating, which
shapes they arrive in, and where the interface makes them guess.

**"Which kinds of APIs are being used?"** Protocol, auth mode, pagination style,
response format, the provider itself — measured across every workspace rather
than inferred from one. That is the thing the Store is eventually built on: an
API worth credentialing is one many people are wiring up badly.

Everything else in the model exists to make those two answerable without
guessing.

## The tables, with columns, types and keys

This is the diagram to read for the decision: every table, every column, its
type, and which key points at which. `PK` is the primary key, `FK` a foreign
key, `UK` a unique constraint.

```mermaid
erDiagram
    ORGANISATION {
        bigint id PK "identity"
        text name
        text slug UK
        timestamptz created_at
    }
    APP_USER {
        bigint id PK "identity"
        bigint organisation_id FK
        text name
        citext email UK "nullable · matched for Google sign-in"
        text role "user | admin"
        text password_ref "a reference, never a password"
        timestamptz created_at
        timestamptz updated_at
    }
    SESSION {
        bigint id PK "identity"
        bigint user_id FK
        bytea token_hash UK "the token itself is never stored"
        timestamptz issued_at
        timestamptz seen_at
        inet client_ip
    }
    WORKSPACE {
        bigint id PK "identity"
        bigint organisation_id FK
        text name
        text slug
        timestamptz created_at
    }
    WORKSPACE_MEMBER {
        bigint id PK "identity"
        bigint workspace_id FK
        bigint user_id FK
        text role "user | admin"
    }

    API {
        bigint id PK "identity"
        bigint workspace_id FK "isolation boundary"
        text api_id UK "slug, unique per workspace"
        text name
        text provider
        text base_url
        text tier "A | B | C | simulated"
        text environment
        text auth_mode "none | bearer | api_key_header | api_key_query"
        bigint auth_secret_ref_id FK "nullable"
        boolean auth_required
        int budget_max_requests
        numeric budget_min_interval_seconds
        bigint store_listing_id "nullable · id in the Store service, not a FK"
        timestamptz created_at
        timestamptz updated_at
    }
    API_HOST {
        bigint id PK "identity"
        bigint api_id FK
        text host "the allowlist, one row per host"
    }
    ENDPOINT {
        bigint id PK "identity"
        bigint api_id FK
        text endpoint_id UK "slug, unique per api"
        text method
        text path
        text protocol "rest_get | rest_json | soap"
        text pagination_style "nullable = unknown, not none"
        text pagination_basis "spec | documented | heuristic | operator | observed"
        boolean enabled
        timestamptz updated_at
    }
    ENDPOINT_PARAMETER {
        bigint id PK "identity"
        bigint endpoint_id FK
        text name
        text location "query | path | header | body"
        text type
        boolean required "nullable = unknown"
        text basis
    }
    API_SHAPE {
        bigint api_id PK "also FK · one row per api"
        int endpoint_count
        jsonb protocols "{rest_get: 113, soap: 18}"
        jsonb pagination
        jsonb response_formats
        timestamptz refreshed_at
    }
    SPECIFICATION {
        bigint id PK "identity"
        bigint api_id FK
        text kind "openapi | postman | wsdl | manual"
        text uri
        bytea sha256
        int byte_length
        timestamptz fetched_at
    }
    SECRET_REF {
        bigint id PK "identity"
        bigint workspace_id FK "isolation boundary"
        text reference UK "env:X · aws:path#key — never a value"
        text provider "env | aws | azure | gcp | databricks | snowflake"
        text name
        timestamptz created_at
    }
    AUTH_PROFILE {
        bigint id PK "identity"
        bigint workspace_id FK "isolation boundary"
        text name
        text type "bearer | api_key_header | oauth2_client_credentials | ..."
        text category "source | destination | both"
        bigint bound_api_id FK "nullable"
        bigint secret_ref_id FK "nullable"
        timestamptz created_at
    }
    DESTINATION {
        bigint id PK "identity"
        bigint workspace_id FK "isolation boundary"
        text name
        text type "http | snowflake"
        jsonb config "account, database, schema — no credential"
        bigint auth_profile_id FK "nullable"
        timestamptz created_at
    }

    PROJECT {
        bigint id PK "identity"
        bigint workspace_id FK "isolation boundary"
        text name
        text slug UK "unique per workspace"
        text status "active | paused"
        text description
        text[] tags
        timestamptz created_at
        timestamptz updated_at
    }
    PROJECT_API {
        bigint id PK "identity"
        bigint project_id FK
        bigint api_id FK
        timestamptz added_at
    }
    PROJECT_DESTINATION {
        bigint id PK "identity"
        bigint project_id FK
        bigint destination_id FK
        timestamptz added_at
    }
    SAVED_REQUEST {
        bigint id PK "identity"
        bigint project_id FK
        bigint endpoint_id FK
        bigint auth_profile_id FK "nullable"
        text name
        jsonb parameters "the caller layer only, never a snapshot"
        jsonb headers "credential header names refused"
        text accept
        timestamptz created_at
        timestamptz updated_at
    }
    PLAN {
        bigint id PK "identity"
        bigint project_id FK
        bigint saved_request_id FK
        bigint destination_id FK "nullable"
        text dataset_path "what the user confirmed, not what we concluded"
        text destination_table
        text mode "append | replace"
        timestamptz created_at
    }

    RUN {
        bigint id PK "identity"
        bigint workspace_id FK "isolation boundary"
        bigint api_id FK
        bigint project_id FK "nullable — an unattributed run is a real state"
        bigint saved_request_id FK "nullable"
        bigint user_id FK "nullable"
        text run_key UK "run-20260821T004511Z"
        boolean dry_run
        int request_count
        timestamptz started_at
        timestamptz finished_at
    }
    INTERACTION {
        bigint id PK "identity"
        bigint run_id FK
        bigint endpoint_id FK
        text method
        text url "redacted"
        int status
        int byte_length
        int duration_ms
        timestamptz at
    }
    OBSERVATION {
        bigint id PK "identity"
        bigint run_id FK
        bigint interaction_id FK "nullable"
        text experiment "basic | shape | pagination | filtering"
        text outcome "completed | blocked | refused"
        jsonb findings
    }
    LOAD {
        bigint id PK "identity"
        bigint run_id FK
        bigint destination_id FK
        text table_name
        int row_count
        text mode
        timestamptz at
    }

    INPUT_EVENT {
        bigint id PK "identity"
        bigint workspace_id FK "isolation boundary"
        bigint user_id FK "nullable"
        text surface "add_api | manual_api | profile_form | endpoint_run"
        text action "opened | changed | submitted | refused | abandoned"
        text object_type "api | endpoint | project | profile | destination"
        bigint object_id "nullable until the object exists"
        text outcome "created | updated | error | cancelled"
        text error "the refusal the person actually saw"
        int duration_ms
        timestamptz at
    }
    INPUT_FIELD {
        bigint id PK "identity"
        bigint event_id FK
        text field "base_url | auth_mode | protocol | allowed_hosts"
        text value_class "url | host | enum | number | reference | free_text"
        text value "kept only when value_class is safe"
        bytea value_hash "when it is not"
        int revisions
        boolean from_suggestion
    }

    ORGANISATION ||--o{ APP_USER : "id → organisation_id"
    ORGANISATION ||--o{ WORKSPACE : "id → organisation_id"
    APP_USER ||--o{ SESSION : "id → user_id"
    APP_USER ||--o{ WORKSPACE_MEMBER : "id → user_id"
    WORKSPACE ||--o{ WORKSPACE_MEMBER : "id → workspace_id"
    WORKSPACE ||--o{ API : "id → workspace_id"
    WORKSPACE ||--o{ PROJECT : "id → workspace_id"
    WORKSPACE ||--o{ SECRET_REF : "id → workspace_id"
    WORKSPACE ||--o{ AUTH_PROFILE : "id → workspace_id"
    WORKSPACE ||--o{ DESTINATION : "id → workspace_id"
    WORKSPACE ||--o{ RUN : "id → workspace_id"
    WORKSPACE ||--o{ INPUT_EVENT : "id → workspace_id"
    API ||--o{ API_HOST : "id → api_id"
    API ||--o{ ENDPOINT : "id → api_id"
    API ||--|| API_SHAPE : "id → api_id"
    API ||--o{ SPECIFICATION : "id → api_id"
    API ||--o{ PROJECT_API : "id → api_id"
    API ||--o{ RUN : "id → api_id"
    SECRET_REF ||--o{ API : "id → auth_secret_ref_id"
    SECRET_REF ||--o{ AUTH_PROFILE : "id → secret_ref_id"
    AUTH_PROFILE ||--o{ DESTINATION : "id → auth_profile_id"
    AUTH_PROFILE ||--o{ SAVED_REQUEST : "id → auth_profile_id"
    ENDPOINT ||--o{ ENDPOINT_PARAMETER : "id → endpoint_id"
    ENDPOINT ||--o{ SAVED_REQUEST : "id → endpoint_id"
    ENDPOINT ||--o{ INTERACTION : "id → endpoint_id"
    PROJECT ||--o{ PROJECT_API : "id → project_id"
    PROJECT ||--o{ PROJECT_DESTINATION : "id → project_id"
    PROJECT ||--o{ SAVED_REQUEST : "id → project_id"
    PROJECT ||--o{ PLAN : "id → project_id"
    PROJECT ||--o{ RUN : "id → project_id"
    DESTINATION ||--o{ PROJECT_DESTINATION : "id → destination_id"
    DESTINATION ||--o{ PLAN : "id → destination_id"
    DESTINATION ||--o{ LOAD : "id → destination_id"
    SAVED_REQUEST ||--o{ PLAN : "id → saved_request_id"
    SAVED_REQUEST ||--o{ RUN : "id → saved_request_id"
    RUN ||--o{ INTERACTION : "id → run_id"
    RUN ||--o{ OBSERVATION : "id → run_id"
    RUN ||--o{ LOAD : "id → run_id"
    INTERACTION ||--o{ OBSERVATION : "id → interaction_id"
    APP_USER ||--o{ INPUT_EVENT : "id → user_id"
    INPUT_EVENT ||--o{ INPUT_FIELD : "id → event_id"
```

### Where `workspace_id` is, and why not everywhere

It is on **API, PROJECT, SECRET_REF, AUTH_PROFILE, DESTINATION, RUN,
INPUT_EVENT** — the seven tables a query ever starts from. Everything else
(endpoints, parameters, saved requests, plans, interactions, observations,
loads, input fields) reaches its workspace through its parent, and that is the
point: a child row cannot end up in a different workspace from its parent,
because it does not have an opinion about which workspace it is in.

The trade is one join on deep queries. The alternative — the column everywhere —
buys shorter queries and introduces the one bug that must never happen: a row
whose `workspace_id` disagrees with its parent's.

### One business never sees another's

Three layers, and the first two are the ones that hold:

1. **Every query is scoped by a single guard.** The application opens a
   transaction with the caller's workspace set (`SET LOCAL app.workspace_id`),
   and Postgres row-level security applies `workspace_id = current_setting(...)`
   to the seven tables above. A query that forgets the filter returns nothing
   rather than everything — the failure mode points the safe way.
2. **Foreign keys are composite where it matters.** `project_api` references
   `(project_id)` and `(api_id)`, and both parents carry `workspace_id`; a check
   constraint ties them, so an API from workspace 2 cannot be attached to a
   project in workspace 1 even by a bug.
3. **The Store is a separate service** with its own database, and it is the only
   thing that crosses workspaces — by design and by an explicit publication act.

### Why sequential costs something, and what to do about it

Sequential ids are what you asked for and they are the right default: they are
half the size of a UUID, they cluster well in an index, and they are readable in
a URL and in a log. Two consequences worth naming rather than discovering:

- **They leak volume.** `/projects/41` tells a customer they are the
  forty-first. If that matters commercially, the fix is a public-facing slug on
  the tables that appear in URLs — `project.slug` and `api.api_id` are already
  there — and the integer stays internal.
- **They are guessable.** Which is exactly why the isolation rule above is
  enforced by the database and not by "the id is unguessable". Guessing id 42
  gets you nothing if row-level security is on.

`session.token_hash` is the one place a random value is used, and the token
itself is never stored — only its hash, so a leaked database is not a set of
live sessions.

## The five groups

Five groups, and the boundaries between them are the point.

- **Identity** — who is asking. Accounts, sessions, roles, organisations.
- **Definition** — what an API *is*. The corpus, moved into tables.
- **Intent** — what a person decided. Projects, saved requests, plans, library
  standing. Owned by people, never regenerated.
- **Evidence** — what actually happened. Runs, interactions, observations.
  Append-only.
- **Telemetry** — what somebody typed on the way there. Append-only, and the
  only group that exists purely to be analysed.

```mermaid
erDiagram
    ORGANISATION ||--o{ USER : "employs"
    ORGANISATION ||--o{ WORKSPACE : "owns"
    USER ||--o{ SESSION : "opens"
    USER ||--o{ INPUT_EVENT : "produces"
    USER ||--o{ LIBRARY_ENTRY : "owns"
    USER }o--o{ WORKSPACE : "member of"

    WORKSPACE ||--o{ PROJECT : "holds"
    WORKSPACE ||--o{ API : "holds"
    WORKSPACE ||--o{ SECRET_REF : "declares"
    WORKSPACE ||--o{ AUTH_PROFILE : "declares"
    WORKSPACE ||--o{ DESTINATION : "declares"

    API ||--o{ ENDPOINT : "declares"
    API ||--o{ API_TARGET : "declares"
    API ||--o| API_SHAPE : "summarised by"
    API ||--o{ SPECIFICATION : "acquired from"
    API ||--o| LIBRARY_ENTRY : "standing"
    API_TARGET }o--o| SECRET_REF : "credential by reference"
    API }o--o| SECRET_REF : "credential by reference"
    AUTH_PROFILE }o--o| SECRET_REF : "credential by reference"
    DESTINATION }o--o| AUTH_PROFILE : "authenticated by"

    PROJECT ||--o{ PROJECT_API : "references"
    PROJECT_API }o--|| API : "points at"
    PROJECT ||--o{ SAVED_REQUEST : "keeps"
    SAVED_REQUEST }o--|| ENDPOINT : "points at"
    SAVED_REQUEST }o--o| AUTH_PROFILE : "presents"
    PROJECT ||--o{ PROJECT_DESTINATION : "references"
    PROJECT_DESTINATION }o--|| DESTINATION : "points at"
    PROJECT ||--o{ PLAN : "defines"
    PLAN }o--|| SAVED_REQUEST : "source"
    PLAN }o--o| DESTINATION : "target"

    PROJECT ||--o{ RUN : "asked for"
    RUN }o--|| API : "observed"
    RUN ||--o{ INTERACTION : "recorded"
    RUN ||--o{ OBSERVATION : "produced"
    INTERACTION }o--|| ENDPOINT : "called"
    OBSERVATION }o--|| INTERACTION : "read"
    RUN ||--o{ LOAD : "wrote"
    LOAD }o--|| DESTINATION : "into"

    INPUT_EVENT }o--o| PROJECT : "in context of"
    INPUT_EVENT }o--o| API : "about"
    INPUT_EVENT ||--o{ INPUT_FIELD : "carries"
```

### Identity

| table | what it holds | why |
|---|---|---|
| `organisation` | a customer or a team | the isolation boundary a workspace belongs to |
| `app_user` | id, name, email, role, `password_ref` | **no password column, ever** — the reference names where it lives. Named `app_user` because `user` is reserved in Postgres |
| `session` | token hash, user, issued/seen, ip | so "who was signed in when this happened" is answerable, and a leaked table is not a set of live sessions |
| `workspace_member` | user × workspace × role | one person, several workspaces, different privileges |

The role vocabulary stays the two we have: `user` and `admin`, where admin is the
only one that may credential an API into the Store.

### Definition

`api`, `endpoint`, `api_target`, `specification` are the corpus, normalised. Two
columns deserve a note:

- `endpoint.declared_*` keeps the **basis** beside every interpreted value
  (`spec`, `documented`, `heuristic`, `operator`, `observed`, `unknown`). A
  column that stored the value without the basis would lose the one distinction
  Findings 0003 was written about.
- `api_shape` is a derived row per API — protocol counts, pagination counts,
  response formats, endpoint totals — refreshed on import and on edit. It exists
  so the "which kinds of APIs" question is a `GROUP BY` rather than a scan of
  every endpoint in the system.

### Intent

`project`, `project_api`, `saved_request`, `project_destination`, `plan`,
`library_entry`. All of it is somebody's decision and none of it is regenerated
by an importer. `project.status` carries the pause lock, and it is checked where
a request is sent rather than where a button is drawn.

### Evidence

`run`, `interaction`, `observation`, `load`. Append-only, and never rewritten by
an edit elsewhere: a saved request that changes does not change what a run sent,
which is what makes it safe for a mutable artifact to be the origin of a
permanent one. Deleting a project leaves its runs standing and unattributed.

### Telemetry — the part this proposal is really about

```mermaid
erDiagram
    INPUT_EVENT {
        bigint id PK "identity · sequential"
        bigint workspace_id FK "isolation boundary"
        bigint user_id FK "nullable"
        text surface "add_api · manual_api · profile_form · endpoint_run · secret_declare"
        text action "opened · changed · submitted · abandoned · refused"
        text object_type "api · endpoint · project · profile · destination · secret"
        bigint object_id "nullable until the object exists"
        text outcome "created · updated · error · cancelled"
        text error "the refusal the person actually saw"
        int duration_ms "how long the form was open"
        timestamptz at
    }
    INPUT_FIELD {
        bigint id PK "identity · sequential"
        bigint event_id FK
        text field "base_url · auth_mode · protocol · allowed_hosts · accept"
        text value_class "url · host · enum · number · free_text · reference"
        text value "kept only when value_class is safe"
        bytea value_hash "when it is not"
        int revisions "how many times they changed it before submitting"
        boolean from_suggestion "did they take what we proposed"
    }
    INPUT_EVENT ||--o{ INPUT_FIELD : "id → event_id"
```

Three rules make this table safe to keep, and they are the whole design:

1. **No value that could be a credential is stored.** `value_class` decides:
   an enum, a URL, a host, a number and a media type are kept verbatim; a
   `reference` is kept because a reference is safe by construction; anything
   classified `free_text` is hashed, not stored. A field named like a credential
   never reaches the table at all — the same allowlist the redactor uses.
2. **`revisions` and `from_suggestion` are the interesting columns.** "They
   changed the auth mode four times before submitting" and "they overrode our
   proposed pagination style" are measurements of where the interface is wrong.
   A final configuration cannot tell you either.
3. **Refusals are events too.** `action='refused'` with the message the person
   saw is how we find out which of our own error sentences send people in
   circles.

What it answers directly:

- which providers and which protocols people actually integrate (`api_shape`
  joined to `input_event` by workspace);
- which auth modes cost the most attempts before a first successful run
  (`input_field.revisions` against the first `run` for that API);
- which endpoints get saved and never run;
- which API in the corpus is being independently re-added by different
  workspaces — the strongest possible signal for what belongs in the Store.

## What deliberately stays on disk

The corpus and the evidence tree stay files, and the database mirrors them. Two
reasons: a run directory is reviewable and diffable by a person, and
Forge API's whole method rests on evidence somebody can open. The database is
for questions across many workspaces; the files stay the record.

## The Store, now that it is its own service

It keeps its own database and this one holds a reference:

- `api.store_listing_id` — the listing this API came from, or `NULL` for one
  somebody built themselves. Deliberately **not** a foreign key: it points into
  another service, and a foreign key would make this database refuse to start
  when that service is being deployed.
- Publication is a call, not a write. "Submit", "approve" and "import" are the
  Store's API; what lands back here is the listing id and a cached label for the
  interface to draw.

That is also what makes the isolation rule survive: the Store is the one place
where something crosses from one business to another, and it does so only
because an admin performed an explicit act on an API whose configuration was
reviewed.

## The retention question, put plainly

Revision 1 asked about "retention on `input_field`" and that was too compressed.
Concretely, this is the question:

> `input_field` records what somebody typed into a form. Some of it we keep
> verbatim (an auth mode, a protocol, a host name); some of it we hash rather
> than keep (anything free-text, in case they typed something personal into a
> notes box). **How long do we keep the rows at all — a month, a year, forever?**

Why it needs an answer rather than a default: this table is the product's
research material, so the instinct is "forever". But it is also a record of one
customer's engineering work — which APIs they are wiring up, when, and how badly
it went. A year of it is a competitive intelligence file about them. Three
options:

| option | what it costs |
|---|---|
| Keep everything, forever | the most complete research; the biggest thing to answer for in a security review |
| Keep 12 months, then aggregate | still answers every product question, since the interesting queries are "how often" and "how many attempts"; the raw trail is gone |
| Keep 90 days raw, aggregate forever | safest to explain to a customer; loses the ability to re-ask an old question in a new way |

The middle one is my recommendation. Nothing in the schema forces the choice —
it is a scheduled delete plus the projection tables — so it can be decided when
there is a customer to have the conversation with.

## What the implementation decided, that the diagram does not show

- **`app_user`, not `user`.** `user` is reserved in PostgreSQL, and a table
  called `user` works until the first hand-written query.
- **Natural keys are kept beside the foreign keys.** `project_api` stores both
  `api_id` and `api_key`; `run` stores `project_id` and `project_key`. That is
  what lets a reference survive its target being deleted — the id goes NULL, the
  slug stays, and "this project references an API that is gone" is representable
  rather than lost. The files behave that way already; the tables now match.
- **`endpoint.pagination_style` is NULL for unknown**, and there is no
  `"unknown"` string anywhere in the column. Anything else would make "nobody
  established it" and "no pagination" sort together.
- **Telemetry classification is one function.** `classify(field, value)` decides
  what is kept verbatim, what is hashed and what is refused outright — a second
  opinion about what counts as free text is how a password ends up in a column.
  The first version of its credential pattern matched any `auth*` and so refused
  `auth_mode`, one of the most interesting columns in the table; the test suite
  caught it. Refusing too much is not free.

## Still open

1. **Warehouse, later.** This model is transactional. The analysis side is a
   projection of `input_event` and `api_shape` — the same numbers, arranged for
   asking "which auth modes cost the most attempts across every customer". Where
   it lives (Snowflake, BigQuery, a read replica) is a decision for when there
   is enough data to make it worth moving.
2. **Retention**, per the section above. *Decided 2026-09-06: the middle
   option; `bench db prune` applies it. See docs/data-model.md §12.*
3. **When to move off the filesystem.** The corpus and the evidence tree stay
   files in this proposal, with the database mirroring them; the moment that
   stops being true is the moment a second person needs to see somebody else's
   run, and it should be a deliberate switch rather than a drift.
