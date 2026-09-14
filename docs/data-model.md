# The data model, table by table

*Describes `lab/db/models.py` as it stands after Proposal 0019 stage 1
(2026-09-14): 33 tables, five groups and the Store's four. Proposal [0005](proposals/0005-data-model.md) is the argument for
this shape; this document is the reference for what was actually built, and the
last section lists where the two no longer agree.*

---

## 1. The rule everything else is a consequence of

> **The filesystem is the record. The database is a mirror of it.**

`corpus/`, `runs/` and `evidence/` are the truth.
`lab/db/sync.py` reads them into tables and never writes back — and nothing in
Forge API reads a row to decide anything. A database that is empty, stale or
entirely absent changes **what we can ask**, never what the instrument does.

**And the exception is now most of the schema.** Since
[Proposal 0013](proposals/0013-the-workspace-leaves-the-repository.md) every
workspace object is the record — `connection`, `dataset`, a
declared `secret_ref`, `project`, `project_api`, `project_destination`,
`sync`, `task`, and an `api` whose `origin` is `workspace` — written
by their registries, attributed, never files. The sync counts them, settles
the ids that point at the corpus, and changes nothing else. What it still
mirrors is the research corpus, the people and the evidence tree, and the rule
above holds for those: the research record does not move.

That is why the schema can be discussed calmly: getting a column wrong here
costs a re-sync, not a migration and not a data loss.

Two questions justify its existence, and they are not the usual ones:

| question | what answers it |
|---|---|
| **What did the person actually type?** — not the final configuration, but every input in order, including the ones they deleted | `input_event` + `input_field` |
| **Which kinds of APIs are people integrating?** — protocol, auth mode, pagination, response format, across every workspace | `api_shape`, joined to the rest |

Everything else in the model exists so those two are answerable without guessing.

---

## 2. Three conventions that run through all 29 tables

**`id` is a sequential `BIGINT`, never a UUID.** Declared once on an abstract
`Row` class so no table can quietly disagree. On SQLite it degrades to `INTEGER`,
because only an `INTEGER PRIMARY KEY` gets the rowid alias that makes
autoincrement work — one machine and one product, same code.

**`workspace_id` is on nine tables and deliberately nowhere else.** `api`,
`project`, `secret_ref`, `connection`, `dataset`, `run`,
`input_event`, `change_event` — the tables a query ever *starts from*. Every
other row reaches its workspace through its parent, and therefore **cannot end
up in a different one**. The trade is a join on deep queries; what it buys is
that the disagreement is not representable. `dataset` joined the list when it
became the record (Proposal 0013): "every dataset in the workspace" is a query
that starts there.

**No column can hold a credential.** Not "we are careful not to put one there" —
there is no field shaped like a value. `secret_ref.reference` is a reference,
`connection.secret_ref` is a reference, `app_user.password_ref` is a reference,
`connection.config` is session metadata. The one exception is
`app_user.password_hash`, and §10 explains exactly why the rule bends there and
nowhere else.

---

## 3. The schema, drawn

![The Forge API schema as an isolation tree](data-model.svg)

Two kinds of edge, and the distinction is the design. **Solid** is ownership: a
row's workspace is its parent's workspace, which is why only the tables
marked ◆ carry `workspace_id` at all. **Dashed** is a reference that is allowed
to dangle — the id goes NULL and the slug survives, so "this project references
an API that is gone" stays representable rather than lost. `sync` →
`endpoint` follows the dashed pattern too; it is left out of the drawing only
because the line would cross three boxes.

*(The SVG is standalone — attach it to the Confluence page directly. The mermaid
below is the same relationships in text, for a renderer that prefers it.)*

## 4. The five groups

```mermaid
erDiagram
    ORGANISATION ||--o{ WORKSPACE : owns
    ORGANISATION ||--o{ APP_USER : employs
    APP_USER ||--o{ SESSION : opens
    APP_USER ||--o{ ACCOUNT_IDENTITY : "signs in through"
    APP_USER ||--o{ WORKSPACE_MEMBER : "member of"
    WORKSPACE ||--o{ WORKSPACE_MEMBER : has

    WORKSPACE ||--o{ API : holds
    WORKSPACE ||--o{ SECRET_REF : declares
    WORKSPACE ||--o{ CONNECTION : declares
    WORKSPACE ||--o{ PROJECT : holds
    WORKSPACE ||--o{ RUN : holds
    WORKSPACE ||--o{ INPUT_EVENT : holds

    API ||--o{ API_HOST : allowlists
    API ||--o{ ENDPOINT : declares
    API ||--|| API_SHAPE : "counted by"
    API ||--o{ SPECIFICATION : "acquired from"
    ENDPOINT ||--o{ ENDPOINT_PARAMETER : takes
    CONNECTION ||--o{ DATASET : runs

    PROJECT ||--o{ PROJECT_API : references
    PROJECT ||--o{ PROJECT_DESTINATION : references
    PROJECT ||--o{ SYNC : keeps
    PROJECT ||--o{ INGESTION_PLAN : orders
    INGESTION_PLAN ||--o{ INGESTION_STEP : runs
    INGESTION_STEP ||--o{ STEP_BINDING : binds

    RUN ||--o{ INTERACTION : recorded
    RUN ||--o{ OBSERVATION : produced
    RUN ||--o{ LOAD : wrote
    INTERACTION ||--o{ OBSERVATION : read

    INPUT_EVENT ||--o{ INPUT_FIELD : carries
```

| group | tables | character |
|---|---|---|
| **Identity** — who is asking | 8 | mutable, small, the only group with a credential-derived value in it |
| **Definition** — what an API *is* | 10 | regenerated by the sync; safe to delete and rebuild |
| **Intent** — what a person decided | 7 | somebody's decision, never regenerated by an importer |
| **Evidence** — what actually happened | 4 | append-only; never rewritten by an edit elsewhere |
| **Telemetry** — what they typed on the way | 2 | append-only; the only group that exists purely to be analysed |

The boundary between **Intent** and **Evidence** is the load-bearing one: editing
a sync does not change what a run sent, which is what makes it safe for
a mutable object to be the origin of a permanent one.

---

## 5. Identity — 8 tables

### `organisation`
A customer. The boundary a workspace belongs to and never crosses.

| column | type | note |
|---|---|---|
| `id` | bigint PK | |
| `name` | text | |
| `slug` | varchar(80) **UK** | globally unique |
| `created_at` | timestamptz | |

### `app_user`
A person who may sign in. Named `app_user` because `user` is reserved in
PostgreSQL, and a table called `user` works right up until the first
hand-written query.

| column | type | note |
|---|---|---|
| `organisation_id` | bigint FK → `organisation` (CASCADE) | nullable |
| `user_key` | varchar(80) | **UK** with `organisation_id` |
| `name` | text | |
| `email` | varchar(320) | nullable, **UK when set** — Google sign-in matches on it, and two matches would be a question with two answers |
| `role` | varchar(16) | `user` \| `admin` |
| `password_ref` | text | nullable. Where a *declared* account's password lives (a shell variable, a vault). Empty for an account somebody signed up for |
| `password_hash` | text | nullable. A PBKDF2 digest, for a sign-up account. **Not a password** — see §10 |
| `auth_provider` | varchar(16) | `local` \| `google` \| `microsoft`. Which door the account came through, and the only one it can use |
| `email_confirmed_at` | timestamptz | nullable. Sign-in refuses while NULL: an unverified address is a claim, not an identity |

### `session`
A signed-in browser.

| column | type | note |
|---|---|---|
| `user_id` | bigint FK → `app_user` (CASCADE) | |
| `token_hash` | bytea(32) **UK** | **the token itself is never stored.** A leaked table is not a set of live sessions |
| `issued_at`, `seen_at` | timestamptz | |
| `client_ip` | varchar(45) | nullable |

Sessions are signed JWTs (HS256); signing out revokes the token's `jti`.

### `app_setting`
Install-wide values that must survive a restart. One row today — the JWT signing
secret. It lives here rather than in a file because the thing people reach for
when a secret regenerates on every start is a hard-coded default.

`key` varchar(64) **UK**, `value` text, `created_at`.

### `account_identity`
A Google or Outlook account linked to one workbench account. Separate from
`app_user.auth_provider`, which records how an account was *created* and never
changes; this is which doors it can be **opened** with, and people routinely want
more than one.

| column | type | note |
|---|---|---|
| `user_id` | bigint FK → `app_user` (CASCADE) | |
| `provider` | varchar(16) | |
| `email` | varchar(320) | |
| `subject` | varchar(255) | nullable. The provider's own stable id — an email can be reassigned inside a company, this cannot |
| `linked_at` | timestamptz | |

Two unique constraints, and both are load-bearing: `(provider, email)` so one
Google address opens exactly one account, and `(user_id, provider)` so one
account has at most one identity per provider.

### `email_verification`
One outstanding "confirm your address" link. Stored as a digest for the same
reason a session is: the value that arrives in somebody's inbox is a credential,
and a table full of live confirmation links is a table worth stealing. Single-use
(confirming deletes the row) and expiring.

`user_id` FK, `token_hash` bytea(32) **UK**, `sent_to`, `created_at`, `expires_at`,
and `sent_at` — nullable, set only after a mail server accepted the message. On a
machine with no SMTP the link is shown on the page instead, and "we emailed you"
and "we showed you a link" have to stay distinguishable.

### `workspace`
One place work happens. **The unit isolation is enforced on.**

| column | type | note |
|---|---|---|
| `organisation_id` | bigint FK → `organisation` (CASCADE) | nullable |
| `name` | text | |
| `slug` | varchar(80) **UK** | |
| `root_path` | text | nullable. Where this workspace's files are, when it mirrors a filesystem workspace |

### `workspace_member`
Since Proposal 0013 §5.4 this is what a request scopes to: the middleware
resolves the signed-in person to their workspace through this table, and the
first account on an installation becomes a member of the one that is already
there so nothing made before anybody signed up appears to be lost.

One person's standing in one workspace. `(workspace_id, user_id)` **UK** —
one person, several workspaces, different privileges in each.

---

## 6. Definition — 10 tables

### `secret_ref`
A credential reference. **Never a credential.**

| column | type | note |
|---|---|---|
| `workspace_id` | bigint FK | isolation boundary |
| `reference` | text | `env:SNOWFLAKE_PASSWORD`, `aws:path#key`. **UK** with `workspace_id` |
| `provider` | varchar(32) | `env` \| `aws` \| `azure` \| `gcp` \| `databricks` \| `snowflake` |
| `secret_key` | varchar(80) | nullable. The declaration's id; **UK** with `workspace_id`. NULL for a reference merely seen |
| `name`, `description`, `notes` | text | nullable. The declaration |
| `tags` | json | nullable |
| `updated_at` | timestamptz | nullable; set by a declaration |

One row per reference anything names, created on first sight. Since
[Proposal 0013](proposals/0013-the-workspace-leaves-the-repository.md) step 2
a *declaration* is the same row with `secret_key` set — the record, written by
`lab.secrets.registry`, attributed, never a file — so one reference can never
be two rows, and "declared" is a predicate rather than a second table.
Undeclaring clears those columns and keeps the row while an API or a connection
still names the reference.

### `api`
`origin` is `corpus` or `workspace`, and the two are exclusive
([Proposal 0013](proposals/0013-the-workspace-leaves-the-repository.md) step
4): a `corpus` row is the mirror it has always been, regenerated by the sync
from `corpus/<id>/`; a `workspace` row is the record — somebody added the API
through the interface, it is attributed to them, and nothing about it is in
git. `spec` and `bench` carry the `api.yaml` and `bench.yaml` documents for a
workspace API, and `endpoint.definition` each endpoint's, all as JSON. The
columns beside them are the projection a query starts from, read off the
document so the two cannot disagree. `lab.apis.materialise` writes them back
out as a directory when something runs, which is how the runner keeps one way
to read an API.

One API's configuration — the corpus entry, mirrored.

| column | type | note |
|---|---|---|
| `workspace_id` | bigint FK | isolation boundary |
| `api_key` | varchar(80) | the slug. **UK** with `workspace_id` |
| `name`, `provider`, `base_url`, `documentation_url` | text | |
| `tier` | varchar(16) | `A` \| `B` \| `C` \| `simulated` |
| `environment` | varchar(32) | the context a claim is asserted in; `simulated` never satisfies a real one |
| `auth_mode` | varchar(32) | `none` \| `bearer` \| `api_key_header` \| `api_key_query` |
| `auth_required` | boolean | |
| `auth_secret_ref_id` | bigint FK → `secret_ref` (SET NULL) | nullable |
| `budget_max_requests` | int | the hard budget that aborts rather than throttles |
| `budget_min_interval_seconds` | numeric(8,3) | |
| `store_listing_id` | bigint | nullable, and **deliberately not a foreign key** — it points into another service, and an FK would make this database refuse to start while that one is being deployed |
| `library_state` | varchar(16) | `personal` by default |

### `api_host`
One host this API may contact — the allowlist, one row at a time.
`(api_id, host)` **UK**.

### `endpoint`
One operation.

| column | type | note |
|---|---|---|
| `api_id` | bigint FK → `api` (CASCADE) | |
| `endpoint_key` | varchar(160) | **UK** with `api_id` |
| `method`, `path` | | |
| `protocol` | varchar(16) | `rest_get` \| `rest_json` \| `soap`. Indexed |
| `summary` | text | nullable |
| `pagination_style` | varchar(32) | **nullable, and that is load-bearing: NULL means _unknown_, which is not "no pagination".** There is no `"unknown"` string in this column — anything else would make "nobody established it" and "there is none" sort together |
| `pagination_basis` | varchar(24) | `spec` \| `documented` \| `heuristic` \| `operator` \| `observed`. **How we came to believe it** — a guess from a parameter name and a statement in a document must never look alike |
| `response_formats` | json | |
| `enabled` | boolean | |

### `endpoint_parameter`
One parameter. `required` is **nullable**: unknown is a third answer, not a
default of `false`. `basis` carries where the belief came from, same vocabulary
as above.

### `api_shape`
How an API is called, counted. One row per API (`api_id` is both PK-unique and
FK), refreshed on every sync.

`endpoint_count` int, `protocols` json (`{rest_get: 113, soap: 18}`),
`pagination` json, `response_formats` json, `refreshed_at`.

**Denormalised on purpose.** "Which kinds of APIs are people integrating" is the
question this whole database exists for, and it should be a `GROUP BY` over one
row per API rather than a scan of every endpoint in the system.

### `specification`
A document somebody acquired, and where it came from.
`kind` (`openapi` \| `postman` \| `wsdl` \| `manual`), `uri`, `sha256`,
`byte_length`, `fetched_at`. Content-addressed, so "did the spec change" is a
comparison rather than a memory.

### `auth_profile` — gone
Removed by Proposal 0018 stage 5 (revision `02f30fd8f45b`). What a profile
carried — a scheme and a credential reference, reusable across projects — is
what an `api` connection carries; the revision made one connection per API
each profile answered, rewrote every saved request onto it, and wrote a
profile that answered no API to `change_event` as a deletion rather than
dropping it in silence.

### `connection`
How a system is reached. **One table for both directions.**

| column | type | note |
|---|---|---|
| `workspace_id` | bigint FK | isolation boundary |
| `connection_key` | varchar(80) | **UK** with `workspace_id` |
| `direction` | varchar(16) | `source` \| `destination` |
| `type` | varchar(32) | `snowflake` \| `http` |
| `config` | json | account, user, warehouse, database, schema, role. **No credential** |
| `secret_ref` | text | nullable. A reference, never a value — and note it is a *string*, not an FK to `secret_ref`: a connection names its own credential |
| `description`, `notes` | text | nullable. What the file carried and the mirror never copied; here since the row became the record (0013) |
| `updated_at` | timestamptz | |

**This table is the record, not a mirror** (Proposal 0013). The registry
writes it, `created_by_id` and `updated_by_id` are filled from the session,
and every write has a `change_event`. The sync counts these rows and never
touches them.

There was briefly a separate `destination` table. It went when the file model
merged, for the reason the merge happened at all: keeping them apart made
`auth_profile` — an entity built to describe *API* authentication — the only way
a warehouse could name its password. A source and a destination were always the
same shape (an account, a user, some session context, a credential by reference);
`direction` is the only thing that ever differed.

`endpoints` (json, nullable) is the `api` kind's selection (Proposal 0018
§3.2): which of the API's operations this credential is for, by endpoint id,
NULL or empty meaning every operation. A selection over the API's definition,
never a copy of it. `direction` is `source` \| `destination` \| `api`, and an
`api` connection is the `api` type: its `config` carries the scheme (`api`,
`auth`, `parameter`, `scheme`, `scopes`). Revision `4e830842f081`.

`project.source_connection_key` and `source_connection_id` (varchar(80) and
bigint FK → `connection`, SET NULL, both nullable) name the one connection a
project reads from (Proposal 0018 §3.3, revision `6985f2a1ac4a`): what the
project *says*, and what that resolved to. The destination side stays
`project_destination`, one row per project since the same stage refuses a
second; rows from before it are kept and rendered as a state to resolve.

### `held_secret`
A password somebody typed on a connection form, sealed. The one place a
value's ciphertext lives, and deliberately not a column on `connection`
(Proposal 0018 §3.4): no model has a field a value could occupy, and the
connection names this row by reference, `held:connection/<id>`.

| column | type | note |
|---|---|---|
| `workspace_id` | bigint FK | isolation boundary |
| `path` | varchar(200) | **UK** with `workspace_id`; what the reference addresses after `held:` |
| `connection_id` | bigint FK → `connection` (CASCADE) | nullable; the password goes with the connection that owns it |
| `ciphertext` | text | Fernet, under a key derived from the material at `key_ref` |
| `key_ref` | text | where the key lives, in provider form. **The key is never in this database** |
| `created_at`, `updated_at` | timestamptz | |

A backup restored without the key holds ciphertext nobody can open; the
product reports every such password as *unresolved* and names the key's
reference, never as a missing password. Revision `3e7b84796603`.

### `dataset` *(class `SourceDataset`)*
One saved SQL query, and the connection it runs on.

| column | type | note |
|---|---|---|
| `workspace_id` | bigint FK | isolation boundary — the eighth table to carry it, see below |
| `connection_id` | bigint FK → `connection` (CASCADE) | **NOT NULL** |
| `dataset_key` | varchar(80) | **UK** with `workspace_id` |
| `sql` | text | must begin `SELECT` or `WITH`, single statement |
| `description`, `notes` | text | nullable |
| `updated_at` | timestamptz | |

The record, not a mirror, since Proposal 0013 — the same as `connection`
above. Two things worth knowing.

**The name used to collide.** `dataset` had an older, unrelated sense in this
schema — `plan.dataset_path`, the JSON path inside an API response where records
live (`$.data`). That column is `sync.record_path` now (§12, question 4). The table
name stays plain because that is what somebody writing SQL reaches for; the
Python class is `SourceDataset`.

**`connection_id` is the one place this schema departs from "a reference may
dangle", and it is a decision rather than an accident.** The service once
refused to delete a connection with datasets, then briefly let the reference
dangle so a dataset would keep its SQL; the owner settled it on 2026-09-07
(Proposal 0013 §5): a dataset is a query *on a connection*, and it goes with
it. The database cascades, and the interface names the datasets before the
click and after. `workspace_id` is here because a record is queried by
tenant — "every dataset in the workspace" starts at this table, and the
isolation policy filters on the column rather than through a join.

---

## 7. Intent — 7 tables

### `project`
An investigation. `status` (`active` \| `paused`) **carries the pause lock**, and
it is checked where a request is sent rather than where a button is drawn.
`project_key` **UK** with `workspace_id`. `tags` json, `notes` text.

The record since Proposal 0013 step 3, and the parent of the tables that go
with it: deleting a project deletes its memberships, its destination
references, its syncs and its tasks, and leaves every run alone —
a run recorded what actually happened, and deleting whoever asked cannot make
it un-happen.

### `project_api`
A project calling an API through an api connection (Proposal 0019 §3.5) — a
reference, never a copy. `connection_key` / `connection_id` (FK → `connection`,
SET NULL) name the connection; `api_key` / `api_id` (FK → `api`, SET NULL) the
API it is for, written beside it because that is what a listing shows and what
an endpoint resolves against. **UK** on (`project_id`, `connection_key`): a
project may call one API through two connections. `notes` beside `added_at`.

`connection_key` is **nullable** on purpose: a membership whose API declares a
key the stage-2 migration could not place, or one added by API before the
workspace had a connection for it, is a state to render — *needs an API
connection* — and nothing is sent through it. `api_id` is nullable for the
older reason: a project is allowed to reference an API that is no longer in the
corpus. Both keys are stored beside their FK so the slug survives the id going
NULL: **"this project references an API that is gone" is representable rather
than lost.** The same pattern appears on `run`, and on every pointer the record
grew in step 3.

### `project_destination`
A project referencing a connection it writes to. **UK** on (`project_id`,
`destination_key`). `destination_id` points at `connection` — a destination *is*
a connection with `direction='destination'` — and the column keeps its name
because that is what the sync screens call it.

### `sync`
One call a person wants made, and where its records land. **Never a snapshot of
the endpoint.**

| column | type | note |
|---|---|---|
| `project_id` | bigint FK → `project` (CASCADE) | |
| `sync_key` | varchar(120) | **UK** with `project_id` |
| `name`, `description`, `notes` | text | |
| `api_key`, `endpoint_key`, `target_key`, `connection_key` | varchar | what the call *says*. `target_key` NULL means the API's own configuration, explicitly; `connection_key` is the `api` connection it presents |
| `endpoint_id` | bigint FK → `endpoint` (SET NULL) | nullable; resolved from the two keys above |
| `connection_id` | bigint FK → `connection` (SET NULL) | nullable; resolved from `connection_key` |
| `parameters`, `headers` | json | credential-shaped header names are refused before they arrive |
| `accept` | varchar(120) | |
| `body`, `date_window`, `experiments`, `experiment_config` | json | the rest of the caller layer |
| `destination_key` | varchar(80) | nullable: a sync with no destination chosen yet is a **draft** |
| `destination_id` | bigint FK → `connection` (SET NULL) | nullable; resolved from the key |
| `record_path` | text | **what the user confirmed, not what we concluded** |
| `destination_table` | text | |
| `updated_at` | timestamptz | |

"Never a snapshot" is the point: it stores what the *caller* chose, so
re-importing a spec corrects every sync at once instead of leaving a hundred
stale copies of an endpoint definition. Until Proposal 0019 this was two
tables, `saved_request` (the call) and `plan` (the landing, pointing at a
request by key); revision `1541d6ab67e4` joined them, giving each plan its
request's values, making a request no plan named a draft sync under its own
key, and writing a plan whose request was already gone to `change_event`
before dropping it. The string-before-id rule the pointers follow is the one
`project_api` set.

### `task`, `task_step`, `step_binding`
A task: an ordered chain of syncs, and the values that flow between them.
Built by Proposal 0015 as "the ingestion plan"; named a task by 0019 §3.2
(revision `774f53681fde`), one chain inside the project's ingestion plan.

`task`: `project_id` FK (CASCADE), `task_key` **UK** with `project_id`,
`name`, `description`, `notes`. `task_step`: `task_id` FK (CASCADE),
`step_key` and `position` each **UK** with `task_id`, `kind` (`sync` \|
`dataset`, a CHECK — no `write` kind, because every sync writes), `runs_key`
(what it runs, by key) beside two nullable FKs of which exactly one is set by
kind — `sync_id` → `sync`, `dataset_id` → `dataset`, both SET NULL — and
`for_each`, a record path in the previous step's output. `step_binding`:
`step_id` FK (CASCADE), `into_parameter` **UK** with `step_id`,
`from_step_key` (a key on purpose: a binding may only read from an earlier
step, and that is a rule of the model, not of the schema), `path`. A write
step that existed before the rename is on the change log under its task.

---

## 7b. The Store — 4 tables

The first group whose rows are **the record and not a mirror**. A holding is
about a person and a listing, and neither is a file; Proposal 0010 draws the
line at "whose is it", and a catalog is the platform's while a holding is a
person's. Neither table carries `workspace_id`, on purpose: Proposal 0005 made
the Store the one place that crosses organisations, and a person's library
follows the person. So neither has a row-security policy, and `WORKSPACE_SCOPED`
did not change.

### `store_listing`
One API on offer. Two kinds share the table and `source` says which.

| column | type | note |
|---|---|---|
| `listing_key` | varchar(120) **UK** | kebab-case slug; the region is appended when two regions share a name |
| `name`, `provider`, `region`, `category` | text | `region` and `category` are the catalog's words, free text |
| `url`, `documentation_url` | text | nullable |
| `auth`, `pricing`, `rate_limit`, `protocol`, `pagination` | varchar / text | **nullable means unknown**, never "none". The first catalog says `Varies` on every row |
| `formats` | jsonb | nullable list |
| `webhooks`, `streaming` | boolean | nullable — a third value, unknown |
| `suggested_project`, `difficulty`, `difficulty_level`, `notes` | text / int | |
| `source` | varchar(16) | `catalog` \| `corpus`, check-constrained |
| `catalog` | varchar(120) | which catalog file a `catalog` row came from |
| `api_key` | varchar(80) | **UK** when set: the corpus id of a `corpus` row. Two listings for one API would be two answers to "is this in the Store" |
| `published` | boolean | on the shelf. A catalog row is on it from the seed — the Store shows the catalog (Proposal 0012) — and `declined_at` is what takes one off; a withdrawn corpus row keeps its row with this off, so a holding keeps pointing at something |
| `spec_url` | text | where an OpenAPI document was found: named by the catalog, or by `bench store prepare`. `bundled:<file>` names a document this package ships under `lab/store/specs/`, written by hand from the provider's documentation — one file name, no directory, so nothing outside that directory can be named |
| `preparation` | varchar(16) | `found` \| `not_found` \| `error`; NULL is "nobody looked", which is not "looked and found nothing" |
| `preparation_note`, `prepared_at` | text, timestamptz | what the search concluded, and when |
| `basis` | varchar(16) | `documented` (the cells above were read out of the document) \| `heuristic` (words on the documentation page) \| NULL (the catalog's own word). One per row, because the cells are filled in one pass from one source. A library *row* may also say `operator` — an API whose every endpoint is an operator's assertion — but that is read off the corpus and never written here |
| `declined_at`, `review_note` | timestamptz, text | the owner's decision not to offer this one, and why. A state, not a deletion |

A catalog row becomes a `corpus` row when the owner approves it: the API is
built from `spec_url`, `api_key` names it, `source` flips, and the catalog's
columns — region, category, what the document said — stay on the row. The
owner building it by hand from the queue (`POST /api/store/<key>/build`) ends
in the same state: the base URL and the endpoints are typed rather than read
off a document, and the row names the API the same way.

A `corpus` row is written when an admin approves an API and kept in step by the
sync from `library/<id>.yaml`; the file is still the record of the vouching. A
`catalog` row is written by `bench store seed` from a markdown table under
`lab/store/catalogs/`, and the file's digest is recorded in `app_setting` so an
unchanged catalog costs one query at start. `api.store_listing_id` is filled
from this table by the sync — the column Proposal 0005 reserved for exactly this.

### `library_entry`
One person holding one listing.

| column | type | note |
|---|---|---|
| `listing_id` | bigint FK → `store_listing` (CASCADE) | |
| `user_id` | bigint FK → `app_user` (CASCADE) | nullable: resolved when the holder is an account the mirror knows |
| `holder_key` | varchar(80) | the session subject — `db:<id>` or a declared id — kept beside the FK like every other reference. **NULL is the local operator**: an install with no accounts has one person |
| `origin` | varchar(16) | `store` (the button) \| `project` (added to a project) \| `owner` \| `file` (a `members:` line from before this table) |
| `added_at` | timestamptz | |

`(holder_key, listing_id)` is **UK**. Two NULLs are distinct to a unique
constraint, so the local operator's one-row rule is kept by the code that writes
the row. This table is what answers "what are people bringing in".

### `store_document`
The OpenAPI document a listing's operations were read from, kept whole. One
per listing (`listing_id` **UK**, CASCADE).

| column | type | note |
|---|---|---|
| `uri` | text | where the bytes came from: a URL, or `bundled:<file>` |
| `media_type`, `sha256`, `byte_length` | | content-addressed, so "did it change" is a comparison |
| `content` | bytea | the document itself. Kept so building the API later refetches nothing and builds from what a person saw |
| `title`, `openapi_version`, `api_version` | text | what the document says about itself |
| `servers` | jsonb | the servers it **declares**. Unconfirmed; nothing can be called from this row |
| `operation_count`, `read_at` | int, timestamptz | |

### `store_operation`
One operation the document declares, as the importer read it. `(document_id,
operation_key)` **UK**; `listing_id` indexed.

| column | type | note |
|---|---|---|
| `operation_key` | varchar(160) | the endpoint id `bench import` would have used |
| `method`, `path`, `summary`, `tags`, `deprecated` | | `deprecated` nullable: unknown is a third answer |
| `parameter_count` | int | |
| `pagination_style`, `pagination_basis` | varchar | NULL means unknown, the rule `endpoint` follows |
| `response_formats` | jsonb | |
| `definition` | jsonb | the importer's own `EndpointDefinition`, exactly the file it would have written. A document that declares no server leaves `operation.server` as `unknown` |

Written by preparation and by the seed (the shipped documents). Not
workspace-scoped: a document read once is read for everybody. What makes one
of these an API somebody can call — a workspace's `api` row with confirmed
hosts, its `endpoint` rows written from `definition` — is Proposal 0012's
stage (c), not built.

---

## 8. Evidence — 4 tables

Append-only, and never rewritten by an edit elsewhere. Deleting a project leaves
its runs standing and unattributed — the sync prunes definitions and intent, and
**never prunes evidence**.

### `run`
One execution.

| column | type | note |
|---|---|---|
| `workspace_id` | bigint FK | isolation boundary |
| `api_id` / `api_key` | FK (SET NULL) / varchar(80) | id may go, slug stays |
| `project_id` / `project_key` | FK (SET NULL) / varchar(80) | **nullable, and it means _unattributed_ rather than "nobody"** — a run recorded before origins existed, or one whose project has since been deleted |
| `sync_key` | varchar(120) | nullable. A key, not an FK: the sync this run was made from, or the one a queued run should execute. Was `saved_request_key` and `plan_key` until 0019 |
| `user_id` | bigint FK (SET NULL) | nullable |
| `run_key` | varchar(64) | `run-20260821T004511Z`. **UK** with `(workspace_id, api_key)` |
| `dry_run` | boolean | |
| `request_count` | int | |
| `started_at` | timestamptz | indexed |

### `interaction`

> **Declared, not yet populated.** `lab/db/sync.py` does not import `Interaction`
> or `Load` and never writes either table — both are empty in a synced database.
> The redaction rule below is a property of the column, not a description of
> rows that exist. The recorded request/response pairs live in `runs/` and
> `evidence/` as files, and nothing mirrors them yet.

One request/response pair. **`url` is stored redacted** — the transport redacts
before anything is written, so there is no window in which an unredacted URL
exists in a row.

`endpoint_id` FK (SET NULL) + `endpoint_key`, `method`, `status`, `byte_length`,
`duration_ms`, `at`.

### `observation`
What an experiment read.

`experiment` (`basic` \| `shape` \| `pagination` \| `filtering`, indexed),
`findings` json, and `outcome` — which **distinguishes blocked from failed**.
`completed`, `blocked` and `refused` are three different facts, and collapsing
them would make a budget stop look like an API error.

### `load`
*Declared, not yet populated — same as `interaction` above.*

A write into a destination: what went where, and how many rows.
`destination_id` FK → `connection` (SET NULL), `table_name`, `row_count`,
`mode` (`append` \| `replace`), `at`.

---

## 9. Telemetry — 2 tables

> The reason this database exists. A final configuration says what somebody
> *arrived at*; this says what they tried, in what order, and what Forge API told
> them when it refused.

### `input_event`
One thing a person did in the interface, and how it ended.

| column | type | note |
|---|---|---|
| `workspace_id` | bigint FK (CASCADE) | **nullable** — see §12, question 2 |
| `user_id` | bigint FK (SET NULL) | nullable |
| `surface` | varchar(48) | `add_api`, `manual_api`, `profile_form`, `endpoint_run`, … |
| `action` | varchar(24) | `opened` \| `changed` \| `submitted` \| `refused` \| `abandoned` |
| `object_type` / `object_key` | | `api`, `endpoint`, `project`, `profile`, `connection`, `secret` |
| `outcome` | varchar(24) | `created` \| `updated` \| `error` \| `cancelled` |
| `error` | text | **the refusal the person actually saw.** Kept because our own error sentences are the thing most likely to be sending somebody in circles |
| `duration_ms` | int | how long the form was open |

Indexed on `(surface, action)` and on `at`.

### `input_field`
One field within one event.

| column | type | note |
|---|---|---|
| `event_id` | bigint FK → `input_event` (CASCADE) | |
| `field` | varchar(80) | `base_url`, `auth_mode`, `protocol`, `allowed_hosts` |
| `value_class` | varchar(16) | `url` \| `host` \| `enum` \| `number` \| `reference` \| `free_text` \| `refused` |
| `value` | text | kept **only** when the class is safe |
| `value_hash` | bytea(32) | when it is not |
| `revisions` | int | how many times they changed it before submitting |
| `from_suggestion` | boolean | did they take what we proposed |

**How long the rows live:** twelve months, then `bench db prune` removes the
fields and keeps the events (§12, question 1).

**`value_class` is the entire retention policy, decided in one function**
(`lab/db/telemetry.py::classify`) rather than a rule per call site — a second
opinion about what counts as free text is how a password ends up in a column.

| class | what happens | why |
|---|---|---|
| `enum`, `number`, `host`, `url` | kept verbatim | none of them can be a secret; they are the vocabulary of an integration |
| `reference` | kept verbatim | safe by construction, and it is the difference between knowing which vault people use and not |
| `free_text` | **hashed, never stored** | a notes box is where somebody writes something personal without thinking about it |
| `refused` | **neither stored nor hashed** | a field whose *name* looks like a credential is recorded as having been present, and nothing else. A hash of a password is still a password-shaped thing to attack |

Two details from the implementation worth carrying into any review of this:

- The first version of the credential pattern matched any `auth*`, and so refused
  `auth_mode` — one of the most interesting columns in the table. The test suite
  caught it. **Refusing too much is not free**: it looks safe and quietly
  destroys the measurement.
- `revisions` and `from_suggestion` are the columns that make this table worth
  having. "They changed the auth mode four times before submitting" and "they
  overrode our proposed pagination style" are measurements of where the
  *interface* is wrong, and a final configuration cannot tell you either.

What it answers directly: which providers and protocols people actually
integrate; which auth modes cost the most attempts before a first successful run;
which endpoints get saved and never run; and **which API is being independently
re-added by different workspaces** — the strongest signal for what belongs in the
Store.

---

## 10. Isolation, and the one place the credential rule bends

### How one business is kept from seeing another's

1. **One guard.** `session_scope` opens a transaction with `SET LOCAL
   app.workspace_id`, and PostgreSQL row-level security applies
   `workspace_id = current_setting(...)` to the seven scoped tables. A query that
   forgets the filter **returns nothing rather than everything** — the failure
   mode points the safe way. The setting is on the *transaction*, not the
   connection, so a pooled connection handed to the next request cannot carry
   somebody else's tenancy with it.
2. **Children have no opinion.** Everything else reaches its workspace through
   its parent, so a row whose `workspace_id` disagrees with its parent's is not a
   bug that can happen.
3. **SQLite enforces nothing, and the CLI says so out loud** rather than letting
   anybody believe a laptop file is enforcing tenancy.

### Why `app_user.password_hash` exists at all

Every other credential in this system is *borrowed*: a provider's key exists
somewhere else, and naming it is strictly better than copying it. A sign-up
password exists nowhere else — the person invented it at the form. There is
nothing to name, so the only two options are storing a verifier or not having
sign-up at all. A PBKDF2 digest cannot be sent to anybody, cannot authenticate
anywhere else, and is useless without the password that produced it.

---

## 11. Where the schema and Proposal 0005 no longer agree

Proposal 0005 is at revision 3 and its ER diagram has drifted from the code.
Reading them side by side, these are the differences — listed here because
anybody reviewing the model will otherwise read the diagram and believe it.

| the proposal says | the code does | verdict |
|---|---|---|
| a `destination` table, with `auth_profile_id` | merged into `connection`, with `direction` and its own `secret_ref` | **code is right**; the proposal diagram is stale |
| `api_target` declares hosts | the table is `api_host` | naming drift only |
| `library_entry` in the group diagram | a table since 2026-09-07, beside `store_listing` (§7b) — but a person's holding of a listing, not the review standing the proposal drew, which stays in `library/<id>.yaml` | the diagram was right about the name and wrong about the contents |
| `api.api_id`, `endpoint.endpoint_id`, `project.slug`, `input_event.object_id` | `api_key`, `endpoint_key`, `project_key`, `object_key` | naming drift; the `_key` suffix is the better one |
| `run.saved_request_id` FK | `run.sync_key`, a string | intentional — a run must outlive the sync that caused it |
| `plan.mode` | not present | `load.mode` exists; a sync does not carry one yet |
| — | `app_setting`, `account_identity`, `email_verification` | three real tables the diagram never got |
| `input_event.workspace_id` as the isolation boundary | **nullable** | see below |

**The proposal's ERD should be regenerated from `models.py` rather than
hand-maintained.** That is the cheapest way to stop this recurring.

---

## 12. Open questions — the ones that want your input

1. **Retention on `input_field`.** The proposal recommends *keep 12 months raw,
   then aggregate*. The instinct is "forever", because this table is the
   product's research material — but it is also a record of one customer's
   engineering work, and a year of it is a competitive-intelligence file about
   them.

   **Decided, 2026-09-06.** Twelve months, then only the counts. `bench db
   prune` is the mechanism: it deletes the `input_field` rows of events older
   than the cutoff and keeps every `input_event` — surface, action, outcome,
   duration, when — so "how often" and "how many attempts" stay answerable
   without a single typed value. It counts by default and deletes with
   `--apply`, one transaction per workspace so it runs under row-level security
   as the operator role. A scheduler calls it once there is one; until then an
   operator does. The projection tables the proposal mentions are still to come
   and are not needed for the policy to hold.

2. **`input_event.workspace_id` is nullable, and the RLS policy compares it with
   `=`.** A NULL never equals anything, so an event recorded without a workspace
   is invisible to every scoped query on PostgreSQL. If pre-sign-in telemetry is
   meant to be readable, the policy needs an `OR workspace_id IS NULL` branch —
   or the column needs to stop being nullable. **Worth confirming which was
   intended.**

3. **RLS and table ownership.** `apply_row_level_security` issues `ENABLE ROW
   LEVEL SECURITY`, not `FORCE`. In PostgreSQL a table's **owner bypasses its own
   policies** unless `FORCE ROW LEVEL SECURITY` is set — so if the application
   connects with the same role that ran `bench db init`, every policy is a no-op.
   Either add `FORCE`, or document that the app role must not own the tables.
   `tests/test_database.py` asserts *where* `workspace_id` lives, but nothing
   asserts that isolation actually holds — the fixture is SQLite, which enforces
   none of it.

4. **`plan.dataset_path` → `record_path`.** Done. The column, the sync field,
   the API and the interface all say `record_path`; a file written under
   the old name still loads and is written back under the new one, and the API
   still accepts the old key. The one `dataset_path` left is the Snowflake
   provenance column `_DATASET_PATH`, because a column in somebody's warehouse
   is not ours to rename.

5. **What the mirror drops.** `connection` and `dataset` files carry
   `description`, `notes` and `updated_at`; the tables keep only some of them.
   Fine while the files are the record — worth deciding before that stops being
   true.

6. **When the filesystem stops being the record.** Per the proposal: the moment a
   second person needs to see somebody else's run. It should be a deliberate
   switch rather than a drift.

7. **Warehouse, later.** This model is OLTP. The analysis side is a projection of
   `input_event` and `api_shape`; where it lives (Snowflake, BigQuery, a read
   replica) is a decision for when there is enough data to make it worth moving.

---

## 13. Running it

```bash
uv sync                                 # the `app` group carries SQLAlchemy and Alembic
bench db init                           # create the tables (SQLite beside the workspace)
bench db sync                           # mirror this workspace into them
bench db stats                          # what is in there
bench db upgrade                        # later: apply the migrations to a database with rows in it
```

For PostgreSQL — which is also what turns row-level security on:

```bash
export LAB_DATABASE_URL='postgresql+psycopg://lab@localhost/lab'
bench db init && bench db sync
```

Recording what people type is opt-in for the same reason: it happens only when
`LAB_DATABASE_URL` is set, so an installation with no database configured behaves
exactly as it did before any of this existed.

| module | what it is |
|---|---|
| `lab/db/models.py` | every table above, in SQLAlchemy |
| `lab/db/engine.py` | where the database is; `session_scope` binds a transaction to one workspace |
| `lab/db/sync.py` | filesystem → tables. Idempotent; runs are append-only and synced once |
| `lab/db/telemetry.py` | `record_event`, and `classify` — the retention policy, in one function |
| `tests/test_database.py` | the schema claims, the sync claims, and what telemetry may keep |

`bench db init` is Alembic too: it migrates an empty database to head and
refuses anything else, so a database starts life at a revision and
`bench db upgrade` knows where it is. The revisions live in
[lab/db/migrations](../lab/db/migrations), baselined from what `create_all`
produced the day the chain began. The workbench's first start runs the same
path, and a deployment that is behind is refused at start rather than migrated
by whichever process noticed. A database from before the chain has tables and
no revision; `bench db stamp` is how it is told which one.
