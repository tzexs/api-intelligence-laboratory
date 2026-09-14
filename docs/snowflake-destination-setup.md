# Snowflake as a destination: users, roles, warehouse, and who is responsible

Written after getting the first real load working end to end, from the errors it
actually produced rather than from documentation. It exists to be handed to a
data engineer, so it states what the platform needs, what it will never ask for,
and where the line between the two sits.

The load that finally worked: 5 records from Open Charge Map into
`DATA_INTEGRATION_PLATFORM.TEST.POIS`, connecting as `APP_TEST_USER` with role
`APP_TEST_ROLE` and warehouse `APP_TEST_WH`.

---

## 1. The four things Snowflake keeps separate

Most of the confusion in the first session came from treating these as one
thing. They are not, and each can be wrong on its own.

```text
USER       who authenticates      APP_TEST_USER + password
ROLE       what may be done       APP_TEST_ROLE
WAREHOUSE  what runs the compute  APP_TEST_WH
OBJECTS    what is touched        DATABASE > SCHEMA > TABLE
```

A user with the right password and no role does nothing. A role with every
privilege and no warehouse runs no query. A role that owns nothing and has no
grants sees an empty account. All four have to line up.

**Privileges attach to roles, never to users.** A user reaches a privilege only
by being granted a role that holds it. This is the single most useful fact for
the group-access question in §6.

---

## 2. Why `ACCOUNTADMIN` did not "just work"

This surprised us and is worth stating plainly, because it will surprise the
next person.

`ACCOUNTADMIN` sits at the top of the *default* hierarchy:

```text
ACCOUNTADMIN
├── SYSADMIN        ← owns objects, by convention
└── SECURITYADMIN   ← manages grants
```

A custom role created on its own — `CREATE ROLE APP_TEST_ROLE` — is **not
attached to that tree**. Objects it creates are owned by it, and `ACCOUNTADMIN`
does not inherit them. Being "the top" is not the same as being an ancestor of
everything.

The fix is one line, and it is the practice Snowflake recommends for every
custom role:

```sql
USE ROLE ACCOUNTADMIN;
GRANT ROLE APP_TEST_ROLE TO ROLE SYSADMIN;
```

Related trap, same session: `USE ROLE APP_TEST_ROLE` failed for the admin user
with *"Requested role is not assigned to the executing user"*. The role had been
granted to `APP_TEST_USER` only. Being an account administrator does not put you
in a role nobody gave you:

```sql
GRANT ROLE APP_TEST_ROLE TO USER <the_admin_user>;
```

---

## 3. Exactly what the platform executes

No more than this, ever. Everything is issued as the destination's configured
role, against the configured warehouse.

| # | Statement | When |
|---|---|---|
| 1 | `SELECT 1` | Test Connection |
| 2 | `CREATE SCHEMA IF NOT EXISTS <db>.<schema>` | before a load, **failure tolerated** |
| 3 | `CREATE TABLE IF NOT EXISTS <db>.<schema>.<table> (...)` | before a load |
| 4 | `TRUNCATE TABLE <table>` | `replace` mode only |
| 5 | `INSERT INTO <table> (...) SELECT PARSE_JSON(column1), ... FROM VALUES (...)` | 500 rows per statement |

The landing table is always the same shape. **No schema is inferred from the
data** — the record arrives as it came back from the API:

```sql
RECORD            VARIANT          -- the record, verbatim
_SOURCE_API       STRING
_SOURCE_ENDPOINT  STRING
_RUN_ID           STRING           -- traces back to the recorded evidence
_INTERACTION_ID   STRING
_DATASET_PATH     STRING
_LOADED_AT        TIMESTAMP_NTZ
```

Step 2 is attempted and its failure is kept rather than raised, because a role
with `USAGE` on an existing schema but no `CREATE SCHEMA` on the database is a
perfectly ordinary setup. If the schema is genuinely absent, step 3 fails with
the message that describes it.

---

## 4. The minimum grant set

Run by someone holding `ACCOUNTADMIN` (or `SECURITYADMIN` plus ownership).
Once per account, not per pipeline.

```sql
USE ROLE ACCOUNTADMIN;

-- 1. Put the role in the hierarchy, so admins can see what it creates.
GRANT ROLE APP_TEST_ROLE TO ROLE SYSADMIN;

-- 2. The user must actually hold the role.
GRANT ROLE APP_TEST_ROLE TO USER APP_TEST_USER;

-- 3. Compute.
GRANT USAGE ON WAREHOUSE APP_TEST_WH TO ROLE APP_TEST_ROLE;

-- 4. Where data lands.
GRANT USAGE          ON DATABASE DATA_INTEGRATION_PLATFORM TO ROLE APP_TEST_ROLE;
GRANT CREATE SCHEMA  ON DATABASE DATA_INTEGRATION_PLATFORM TO ROLE APP_TEST_ROLE;
```

**Preferred: let the role own its own schema.** With `CREATE SCHEMA` granted,
point the plan at a schema that does not exist yet — say
`DATA_INTEGRATION_PLATFORM.INGESTION.POIS`. The platform creates it, the role
becomes its owner, and an owner holds every privilege on what it owns. No
further grants, now or for any future table.

**Only if you must land in a schema somebody else owns**, two more:

```sql
GRANT USAGE        ON SCHEMA DATA_INTEGRATION_PLATFORM.TEST TO ROLE APP_TEST_ROLE;
GRANT CREATE TABLE ON SCHEMA DATA_INTEGRATION_PLATFORM.TEST TO ROLE APP_TEST_ROLE;
```

This is the arrangement that caused most of the first session's failures, and it
needs revisiting every time a new schema is introduced. The owned-schema route
does not.

### Verifying

```sql
SHOW GRANTS TO ROLE APP_TEST_ROLE;
SHOW GRANTS TO USER APP_TEST_USER;
```

Then, as the service user, the real check:

```sql
USE ROLE APP_TEST_ROLE;
USE WAREHOUSE APP_TEST_WH;
CREATE SCHEMA IF NOT EXISTS DATA_INTEGRATION_PLATFORM.INGESTION;
CREATE TABLE  IF NOT EXISTS DATA_INTEGRATION_PLATFORM.INGESTION.PROBE (X NUMBER);
DROP TABLE DATA_INTEGRATION_PLATFORM.INGESTION.PROBE;
```

Four statements passing means the platform will work. This is worth running
*before* configuring anything in the product.

---

## 5. Responsibility plan

The line is: **the customer's Snowflake administrator provisions identity and
capacity; the platform creates and fills what it was pointed at.** Nothing in
the platform asks for, stores, or needs an administrative credential.

| | Snowflake admin | Platform |
|---|---|---|
| Create the user | ✅ once | ❌ never |
| Create the role | ✅ once | ❌ never |
| Grant role to user | ✅ once | ❌ never |
| Create / size the warehouse | ✅ once | ❌ never |
| Create the database | ✅ once | ❌ never |
| Grant warehouse + database usage | ✅ once | ❌ never |
| **Create the schema** | optional | ✅ per load, tolerated on failure |
| **Create the table** | ❌ | ✅ per load |
| **Truncate / insert** | ❌ | ✅ per load |
| Rotate the password | ✅ | ❌ reads a reference only |

Two boundaries the platform holds deliberately:

**It never creates a database.** A schema is a container a load legitimately
owns; a database is a governance and billing unit an administrator provisions.
Creating one as a side effect of loading a few rows reaches past what was asked.

**It never manages grants.** It has no `GRANT` in it and never will. A tool that
can widen its own access is a tool nobody can reason about.

### Where the password lives

Never in the product as a field. The destination holds `account`, `user`,
`warehouse`, `database`, `schema`, `role` — connection metadata, safe to commit
and share — and either a *reference* (`secret_ref: env:SNOWFLAKE_PASSWORD`),
resolved once at the moment of connecting, behind the redactor, or a password
typed on the form, sealed with the workspace's key and held in a row of its
own that the connection names by reference (Proposal 0018 §3.4). There is no
field on the connection a secret could occupy.

---

## 6. Group access: the question this document exists for

> The customer creates a user and role just for the application. When several
> people use it, must the admin grant something each time?

**No — and it works because privileges attach to roles.**

```sql
GRANT ROLE APP_TEST_ROLE TO USER ANA;
GRANT ROLE APP_TEST_ROLE TO USER BRUNO;
```

Both inherit everything the role holds, including ownership of every schema and
table the platform created under it. No object-level grants, no revisiting when
a new table appears.

This is the concrete reason to prefer the **owned-schema** route in §4. Compare:

| | Role owns the schema | Role is a guest in someone else's |
|---|---|---|
| New table appears | inherited automatically | needs a grant, or `FUTURE GRANTS` set up in advance |
| New person added | one `GRANT ROLE` | one `GRANT ROLE` |
| New schema added | platform creates it, role owns it | admin must grant again |

If landing in a shared schema is unavoidable, the admin should set future grants
once so new tables do not each need attention:

```sql
GRANT SELECT ON FUTURE TABLES IN SCHEMA DATA_INTEGRATION_PLATFORM.TEST
  TO ROLE ANALYST_ROLE;
```

Note the separation worth keeping: the role that **writes** and the role that
**reads** need not be the same. A reasonable shape is `APP_TEST_ROLE` owning and
loading, and an `ANALYST_ROLE` with `SELECT` on what it produces.

---

## 7. Errors seen, and what each actually meant

Kept because the messages are misleading in specific ways.

| Message | What it really meant |
|---|---|
| `002003: Schema '...' does not exist or not authorized` | Snowflake merges two different problems into one sentence. Here: the schema existed and the role could not see it. |
| `003041: Schema 'TEST' already exists, but current role has no privileges on it` | `IF NOT EXISTS` does **not** make `CREATE SCHEMA` safe when the schema exists and is invisible to you. It raises. |
| `Requested role 'APP_TEST_ROLE' is not assigned to the executing user` | Snowsight, not the platform. Being ACCOUNTADMIN does not put you in a role nobody granted you. |
| `252001: Failed to rewrite multi-row insert` | A platform defect, since fixed: the driver's `executemany` only rewrites plain `INSERT ... VALUES`, not `INSERT ... SELECT`. |

Three of these were only ever going to surface against a real account. The test
suite had 908 passing tests and every fake connection accepted statements the
real driver refuses.

---

## 8. What is missing, and should be built

The first load took several rounds of read-an-error, guess-a-grant, try-again.
That is the opposite of organic, and it is a product gap rather than a
Snowflake one.

**A preflight check.** The platform knows exactly which statements it will
issue. It could verify them before a person configures anything and report what
is missing in one screen, instead of one failure at a time:

```text
✅ authenticate as APP_TEST_USER
✅ USAGE on WAREHOUSE APP_TEST_WH
✅ USAGE on DATABASE DATA_INTEGRATION_PLATFORM
❌ CREATE TABLE on SCHEMA DATA_INTEGRATION_PLATFORM.TEST
   → ask your Snowflake administrator for:
     GRANT CREATE TABLE ON SCHEMA ... TO ROLE APP_TEST_ROLE;
```

Generating the exact `GRANT` statements to hand to an administrator is the piece
that would have removed this whole session. It needs no new evidence and no
research — it is a known list, checked.

Also open, and deliberately not built yet:

- **Key-pair authentication.** Snowflake's recommended method for service users,
  and stronger than a password. Available as the `key_pair` authentication method.
- **Warehouse sizing and auto-suspend.** Left entirely to the administrator; the
  platform only names a warehouse.
- **A dedicated read role.** §6 suggests separating writer from reader; nothing
  in the product expresses it.
- **`FUTURE GRANTS` guidance in-product**, so a shared-schema setup does not
  degrade as tables accumulate.

---

## 9. Copy-paste setup for a new customer

```sql
-- Run as ACCOUNTADMIN, once.
USE ROLE ACCOUNTADMIN;

CREATE ROLE IF NOT EXISTS INGESTION_ROLE;
GRANT ROLE INGESTION_ROLE TO ROLE SYSADMIN;

CREATE USER IF NOT EXISTS INGESTION_USER
  PASSWORD = '<set-and-store-in-your-secret-manager>'
  DEFAULT_ROLE = INGESTION_ROLE
  MUST_CHANGE_PASSWORD = FALSE;
GRANT ROLE INGESTION_ROLE TO USER INGESTION_USER;

CREATE WAREHOUSE IF NOT EXISTS INGESTION_WH
  WAREHOUSE_SIZE = XSMALL AUTO_SUSPEND = 60 AUTO_RESUME = TRUE;
GRANT USAGE ON WAREHOUSE INGESTION_WH TO ROLE INGESTION_ROLE;

CREATE DATABASE IF NOT EXISTS INGESTION;
GRANT USAGE, CREATE SCHEMA ON DATABASE INGESTION TO ROLE INGESTION_ROLE;

-- Everyone who should use the application:
-- GRANT ROLE INGESTION_ROLE TO USER <person>;
```

Then in the product: a destination with `account`, `user = INGESTION_USER`,
`warehouse = INGESTION_WH`, `database = INGESTION`, `role = INGESTION_ROLE`, and
`secret_ref` naming the environment variable holding the password, or the
password typed on the form and held sealed. Plans land in
`INGESTION.<schema>.<table>`, where `<schema>` is created and owned by the role.
