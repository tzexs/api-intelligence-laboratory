# Proposal 0008 — who did it, and who is allowed to

*Status: design + schema. The tables, the migration and the recorder are
implemented; enforcement at the write paths and the record flip are staged
behind them and not done.*

---

## 1. The thing worth saying first

The request was two things — *track everything anybody does* and *make the
database the record*. They arrived as separate asks and only one of them is
optional, because **the first forces the second**.

An audit trail over a record that can be edited outside the system is a fiction.
If `corpus/github/api.yaml` is the truth and somebody opens it in an editor, the
database's answer to "who changed the base URL" is *nobody*, stated with total
confidence. That is worse than having no answer, because a wrong attribution is
believed.

So the order below is not a preference. Attribution is only worth building on a
record the system owns.

---

## 2. Attribution — two layers, and they answer different questions

### On the object: who owns this

`created_by_id` and `updated_by_id`, both nullable FKs to `app_user` with
`ON DELETE SET NULL`, on the things a person creates: `api`, `project`,
`connection`, `auth_profile`, `secret_ref`, `saved_request`, `plan`, `dataset`.

Nullable and `SET NULL` for the reason the rest of this schema is: a person can
leave, and "created by somebody who is gone" is a state to render rather than an
error. It also covers every row that already exists, which was created before
anybody was being recorded.

This is denormalised on purpose. "Who configured this API" appears next to the
API on screen, and it should not be a scan of a log.

### In a log: what changed

`change_event` and `change_field`. Immutable, workspace-scoped, and **complete**.

```
change_event   workspace_id · actor_user_id · actor_agent_id · object_type
               object_id · object_key · action · at
change_field   event_id · field · value_class · from_value · to_value · from_hash · to_hash
```

`action` is a closed set: `created`, `updated`, `deleted`, `member_added`,
`member_removed`, `role_changed`.

### Why this is not `input_event`

The two tables look alike and must not be merged. They carry opposite
guarantees, and one table cannot hold both:

| | `input_event` (telemetry) | `change_event` (audit) |
|---|---|---|
| records | what somebody **tried**, abandoned attempts included | what actually **changed** |
| on write failure | **swallowed** — telemetry that breaks a create flow is worse than no telemetry | **the operation fails.** An audit trail with holes in it is not an audit trail |
| retention | 12 months, then aggregate (Proposal 0005) | as long as the account it belongs to |
| exists to | find where the interface makes people guess | answer "who did this" to somebody who is owed an answer |
| free text | hashed | hashed **and** kept as a digest pair, so "it changed" survives even where "to what" does not |

Merging them means either the audit trail is deleted at twelve months or the
research table is kept forever. Both are the wrong answer to a question nobody
asked.

**What they do share is `classify()`.** Values still pass the retention policy in
`lab/db/telemetry.py`: enums, hosts, URLs, numbers and references are kept
verbatim, free text is hashed, and anything credential-shaped is refused. An
audit trail is not a reason to start storing secrets — "who changed the API key,
and when" is answerable without ever holding the value, and `from_hash` /
`to_hash` differing is proof that it changed.

---

## 3. Permission levels

### What is actually dangerous here

A generic viewer/editor/admin ladder would miss what this product does. Four acts
carry real consequence:

1. **naming a credential** — a `secret_ref` is a reference, but it points at a
   live secret;
2. **executing a request against a real third-party API** — spends the budget,
   touches somebody else's production system;
3. **writing to a destination** — real rows land in a real warehouse;
4. **publishing to the Store** — the one act that crosses organisations.

**Today only (4) is gated.** `require_admin` in `lab/workbench/app.py` protects
Store credentialing and user management. Executing a run, declaring a secret
reference and connecting a destination are open to anybody signed in. That is the
gap this proposal is really about; the roles are how it gets closed.

### The vocabulary

Closed and versioned, the same discipline the predicate vocabulary follows:
adding a role requires a case that cannot be expressed without it, and the
addition is recorded.

| role | read | edit configuration | **run against a real API** | **secrets · destinations** | members | Store | the organisation |
|---|:--:|:--:|:--:|:--:|:--:|:--:|:--:|
| `viewer` | ✅ | | | | | | |
| `member` | ✅ | ✅ | dry-run only | | | | |
| `operator` | ✅ | ✅ | ✅ | | | | |
| `admin` | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | |
| `owner` | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ |

*Corrected after implementation.* The first draft of this table gave the Store
only to `owner`, and `tests/test_access.py` failed: `admin` could already
credential an API into the Store — Proposal 0005 made that the one thing
separating `admin` from `user`. Moving it would have taken a capability away on
the day the vocabulary landed, which §3 of this document says must not happen.
`owner` earns its rung with `manage_organisation` instead: inviting into the
organisation, granting a platform employee access, deleting a workspace. Things
about the account rather than about the work.

**The `member` / `operator` split is the one that earns its place**, and it is
specific to this product rather than borrowed from a template: `bench plan`
builds the exact request and **sends nothing**; `bench run` sends. That boundary
is already in the code and already in the interface — this makes it a permission
as well.

`owner` is organisation-level and the rest are per workspace, which is where
`workspace_member.role` already lives.

### Migrating the two roles that exist

`user` and `admin` today. `user` becomes `operator` and not `member`, because
that is what people can do right now — demoting everybody silently would be a
permission change disguised as a rename. `admin` stays `admin`. Nobody's
capability changes on the day this lands, which is the only safe way to introduce
a permission system to a system that had none.

---

## 4. The record flip, staged

Configuration moves; evidence does not.

| what | today | after |
|---|---|---|
| `corpus/`, `connections/`, `datasets/`, `projects/`, `profiles/` | the record | **the database is the record**; files become an export |
| `runs/`, `evidence/` | the record | **still the record.** Content-addressed, immutable, reviewable by a person — the method depends on being able to open them. The database holds the pointer and the `sha256` |

This is the "deliberate switch rather than a drift" Proposal 0005 asked for, and
it is what makes §2 trustworthy rather than decorative.

---

## 5. Order, because it is forced

1. **Alembic** — R4 from [Proposal 0007](0007-tenancy-and-company-operations.md).
   Nothing below can change a schema that already exists without it. *Done here:
   `lab/db/migrations/`, two revisions, no URL in `alembic.ini` because a second
   place to point at a database is how a migration reaches the wrong one.*
2. **Schema** — roles, attribution columns, the change log. *Done here.*
3. **Enforcement** — the capability checks at every write path in the workbench,
   replacing the single `require_admin`. *Next.*
4. **The record flip** — writes land in the database first and the files become
   an export of it. *After 3, and the biggest of the four.*

Steps 3 and 4 are deliberately not in this change. A permission table nobody
checks is worse than no permission table, so 3 should follow immediately — but
it touches every route in the workbench and wants its own diff.

---

## 6. What building it turned up

Two things the design did not predict, both found by a test rather than by
reading.

**The migration path had no row-level security.** `create_all` applies the
policies; `alembic upgrade head` is a different code path and autogenerate
cannot see them — it compares tables and columns, not row security. So a
database built the way production builds one came up with **every policy
missing**, while a database built with `bench db init` came up correct. The one
nobody runs locally was the one with no isolation. Fixed in the baseline
revision, and `tests/test_tenancy.py` now asserts the two paths agree by
comparing `pg_class` against `WORKSPACE_SCOPED`.

**The credential-column guard was a rule about spelling.**
`test_no_table_has_a_column_a_password_could_live_in` banned any column ending
`_value` and silently permitted a column named exactly `value`. Rewriting it as
an allowlist — these columns may hold a value, and each one is classified —
immediately surfaced `app_setting.value`, which holds the JWT signing secret and
had never been named as an exception anywhere. It is a legitimate one, for the
same reason `app_user.password_hash` is: an *install* secret that exists nowhere
else, as opposed to a customer credential, which is always named rather than
copied. Both are now written down in `DELIBERATE_SECRET_COLUMNS` with the case
for them, and a new value column fails the test until somebody argues for it.
