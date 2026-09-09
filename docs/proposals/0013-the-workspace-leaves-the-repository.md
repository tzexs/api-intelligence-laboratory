# Proposal 0013 — the workspace leaves the repository

*Status: decided with the owner on 2026-09-07; steps 1 to 4 and §7 question 1
merged that day, step 5 on 2026-09-08. Every workspace object is a row, a
workspace belongs to a person rather than to a directory, and `bench export`
writes the rows back out for a person to read. What remains is designed here
and not built: object storage for evidence, and packaging. This is the plan for
running Forge API for a hundred people, and it is short because 0010 already
did the hard thinking — what it lacked was an order and a target.*

---

## 1. The ask

> Objetos do workspace, evidência e derivados não devem ficar dentro do repo.
> Porque quando a gente começar a colocar mais usuários não vai dar pra criar
> isso tudo lá dentro. Preciso de um sistema que já funcione. Se precisar usar
> nuvem, ok. Mas me diz como a gente pode fazer pra escalar o meu sistema para
> 100 usuários.

Read plainly: nothing a person makes in the product may depend on the
repository, or on the disk of one machine. The corpus is research and stays.
Everything else needs a home that a second instance can reach, and the owner
is willing to pay a cloud for it.

Two things were already true before this proposal, and are worth stating so
nobody re-does them:

- **The repository stopped absorbing user work on 2026-09-06.** `corpus/`,
  `evidence/`, `knowledge/` and `runs/` are allowlists (0010, question 1). An
  API added through the interface is a working copy on one machine and never
  a commit.
- **Every piece of the platform already has a cloud-shaped implementation
  behind the same seam as its laptop fallback.** PostgreSQL behind
  `LAB_DATABASE_URL`, with row-level security. Redis behind `REDIS_URL` for
  the cache, the JWT denylist and the run queue. S3 behind `LAB_S3_BUCKET`
  in `lab/platform/storage.py`, content-addressed and per-tenant. None of it
  is a fork of the code; a variable chooses.

So the gap is not infrastructure. It is that the interface still writes files
and the database still mirrors them. That is what 0010 flips, and this
proposal is its schedule.

---

## 2. What scales, and what does not need to

| what | today | where it lives at 100 users | why |
|---|---|---|---|
| **The research corpus** (11 APIs) | git | **git, unchanged** | Reviewed in a pull request, diffed, 4 MB. A database would cost the review and buy an attribution column that git already has |
| **Workspace objects** — connections, datasets, profiles, secret declarations, projects, saved requests, plans, APIs added in the interface | YAML on disk, mirrored to rows | **PostgreSQL, as the record** | 0010 steps 1–4. Without this a second instance sees an empty workspace |
| **Evidence** — `runs/`, `evidence/` | JSONL on disk | **object storage**, content-addressed; the index stays in PostgreSQL | Append-only, unbounded, never edited. The mirror already parses manifests and observations into rows; only the bytes lack a home |
| **Derived** — `knowledge/`, `reports/` | files | **regenerated**; git for the research corpus, storage or rows for a workspace | For the corpus the diff of a conclusion *is* the output. For a customer it is a build artefact |

Two things not to do, because they come up every time. **Git LFS** solves
blob size; the problem is that the record is bound to a disk, not that it is
large. **Everything into PostgreSQL** breaks the rule that no bytes live in
the database (0005) and would move the corpus off the best audit trail the
project has.

---

## 3. The target

A hundred users is small. Runs are bound by the API on the other end, not by
CPU here, and the fallback-or-real seams mean the shape below is the current
code with its variables set.

| piece | service | holds | state of the code |
|---|---|---|---|
| Web | 2 replicas of `bench serve`, in a container, behind a load balancer | nothing on disk | ready once §5 lands |
| Database | managed PostgreSQL (RDS, Cloud SQL, Neon, Supabase) | identity, workspaces, every workspace object, the run and observation index | schema, migrations and row-level security exist |
| Queue and cache | managed Redis | the run queue, the JWT denylist, the cache | ready; `REDIS_URL` |
| Bytes | S3, or anything with its API (R2, GCS, MinIO) | evidence per run, attached documents | seam ready, no writer yet |
| Workers | 1–2 processes claiming from the queue | execute runs, upload evidence | claim is an atomic `UPDATE … WHERE status = 'queued'` |
| Repository | code plus the research corpus, baked read-only into the image | the 11 APIs | as is |

Sizing: a 2-vCPU PostgreSQL, the smallest Redis, two web replicas, two
workers. Managed, that lands in the low hundreds of dollars a month; on a
platform such as Fly or Railway with Neon and R2, less. Kubernetes and a
service split are not on this list because nothing at this size is improved
by them.

---

## 4. Environments

Three, and the rule is **one image, three configurations**. Nothing may be
true of `prod` that is not also true of `qa` except the data in it and who
holds the credentials.

| | `dev` | `qa` | `prod` |
|---|---|---|---|
| where | a laptop, `bin/serve` | the cloud, one small copy of everything in §3 | the same, sized |
| database | SQLite beside the workspace, or `compose.yaml` for the real thing | managed PostgreSQL, **disposable** — dropped and re-migrated freely | managed PostgreSQL, backups on, the connecting role checked for `BYPASSRLS` at start |
| queue, bytes | in memory, local files | Redis and a bucket, both disposable | Redis and a bucket, the bucket versioned |
| corpus | the checkout | the image | the image |
| accounts | whoever signs up | test accounts, seeded | real |
| deploy | none | every merge to `master`: build the image, `bench db upgrade`, roll | a tagged image that already ran in `qa` |

`dev` is what exists today and does not change: no Docker, no account, no
network. `qa` is where a migration meets PostgreSQL before it meets a
customer — which matters now, because this proposal's own migration reflects
a constraint name PostgreSQL chose and SQLite never had.

**What the owner provides, and when.** Nothing until step 5 of §6 is built:
everything up to a runnable image is exercised locally against `compose.yaml`.
When `qa` is stood up, the owner creates the cloud account and the three
services, and puts their addresses and credentials where the platform keeps
secrets — never in this repository, never in a message, and never typed by an
assistant. The variable names are the ones `.env.example` already documents;
`bin/serve` reads them from `.env.local` on a laptop and the platform's
secret store reads the same names in the cloud. The application never sees a
cloud console; it sees a URL.

---

## 5. What ships with this file — 0010 step 1

`connection` and `dataset` are rows. Concretely:

- **`lab/db/records.py`** is the handle a registry takes where it took
  `root: Path` — an engine and the workspace every session is scoped to. A
  function that takes one cannot forget the workspace. `Records.local(root)`
  is the laptop case; a deployment builds it from who signed in.
- **`lab/connections/registry.py` and `lab/datasets/registry.py`** keep their
  function names and write rows. Each write records who did it, in the same
  transaction, through `lab.db.audit` — the thing the file never had.
- **A deleted connection deletes its datasets.** The owner's decision, made
  on reading the first draft of this section, which had the reference dangle
  by key so a dataset would keep its SQL. Read the other way: a dataset is a
  query *on a connection*, and without one it is a note that would still be
  offered as a pipeline source. So `dataset.connection_id` stays NOT NULL and
  `ON DELETE CASCADE`, the database does the deleting, and what survives from
  the earlier policy is the saying of it — the connection lists its datasets
  before the click and the response names what went. `dataset` gained
  `workspace_id` regardless, because a record is queried by tenant and the
  isolation policy filters on the column rather than through a join.
- **Adoption is once.** The files a workspace had are read into rows on first
  use, attributed to nobody, and the fact is recorded in `app_setting`. After
  that no file is read: a YAML removed by hand removes nothing, and a row
  deleted in the interface is not resurrected by the file it came from.
- **The mirror leaves them alone.** `bench db sync` neither upserts nor prunes
  these two tables; it counts them.
- **`connections/` and `datasets/` are ignored by git**, and CI fails if one is
  forced in. The three connection files and one dataset this repository was
  tracking are untracked, not deleted: the machine that has them adopts them.

What got worse is what 0010 §4 said would: a wrong account id is no longer a
vim edit. The mitigation there — a CLI path that records who used it — is
step 5 below, and the export format is already written (`dump_connection`,
with a header saying nothing reads it).

### 5.1 Step 2, the same day: profiles and declared secrets

`auth_profile` and the declared half of `secret_ref` followed, in the shape
step 1 set: the registries keep their names and write rows, each write is
attributed, the files are adopted once, `profiles/` and `secrets/` are
ignored by git and checked by CI. Two things are specific to this pair.

- **A declaration is the row the reference already had.** `secret_ref` was
  one row per reference *anything* named, created on first sight by the
  mirror. A declaration is that row with `secret_key` set — the name,
  description, tags and notes somebody wrote down — so one reference can
  never be two rows, and undeclaring clears those columns while an API or a
  profile still names it rather than deleting the row from under them.
- **A profile says two strings and resolves two ids.** `secret_ref` and
  `bound_api_key` are the record; `secret_ref_id` and `bound_api_id` are what
  the database can resolve them to at write time, and either may be NULL —
  a profile bound to a corpus API that has not been mirrored yet is not
  wrong, and the sync settles the id when the corpus arrives.

### 5.2 Step 3: projects, saved requests and plans

The bulk of what a person makes, and five tables at once: `project`, the
memberships and destination references it holds, `saved_request` and `plan`.
Same shape as the two before it, with three things worth stating.

- **A pointer is a string first.** `saved_request.target_key` and
  `auth_profile_key`, `plan.saved_request_key` and `destination_key` are what
  the object *says*; the ids beside them are what the database resolved those
  to. A membership whose API has left the corpus keeps its name and loses its
  id, which is the `missing` state the interface already rendered — and the
  sync settles an id later if the thing named arrives later.
- **Deleting a project takes its requests and plans**, which were always its
  own, and still leaves every run alone. The guard that used to distinguish
  the files Forge API wrote from the ones somebody else left in the directory
  is gone with the directory: a delete removes the row and touches no file.
- **`project_api` and `project_destination` gained the unique constraints they
  never had.** The mirror matched on those columns by query, which was enough
  for one writer; a record needs the database to agree.

### 5.4 And the workspace of a request

Not a step in 0010's list, and the thing that made the four of them add up to
something. A workspace was derived from the *directory name*, so every account
on one installation scoped to the same one: the row-level policies had been
enforced since Proposal 0007 and had nothing to isolate. Now the workspace
comes from whoever is signed in.

- **Set per request, not passed.** `Workbench._records` is read from seventy
  places, and an argument would be seventy chances to forget — where
  forgetting means reading somebody else's rows. A `contextvars` variable set
  by middleware and reset in a `finally` inverts that: forgetting falls back
  to the local workspace, which is what a laptop wants anyway.
- **The first account adopts what is already there.** Every machine that has
  run this has one workspace holding everything made before anybody signed up.
  Handing that person an empty one would look exactly like data loss, so the
  first account becomes a member of it and everybody after gets their own.
- **A membership, once written, is the answer for good.** Nobody is moved
  between workspaces. Choosing among several is a workspace picker, which does
  not exist; until it does the lowest-numbered membership wins, so the answer
  is stable rather than whichever row came back first.
- **Nothing changes with no accounts.** The variable is unset, and the service
  uses the workspace for the directory — the laptop, and every command-line
  path, exactly as before.

`tests/test_workspace_per_person.py` is the proof, and it was checked the only
way that means anything: with the middleware disabled, four of its seven fail.

### 5.5 Step 5: `bench export`

The escape hatch 0010 §4 asked for, and the answer to the one thing that got
worse: a row is not diffable by opening it.

`bench export <dir>` writes everything the workspace owns as the YAML tree it
would have had — connections, datasets, profiles, declared references,
projects with their requests and plans, and the APIs somebody added. Every
registry already knew how to write its own objects (`dump_connection`,
`dump_project` and the rest were kept for this), so the module is composition
plus two decisions.

- **Export-only, and every file says so**, which is 0010 question 3 honoured
  rather than restated. There is no import. The one thing that reads these
  directories is `adopt_files`, and it reads them *once*, before the flip, and
  records that it did — so an export written afterwards is never adopted, and
  "export, edit, restart" is not an import nobody designed. That is asserted.
- **Never into the workspace root.** An export there would write
  `corpus/<id>/api.yaml` beside the research corpus, and every reader that
  tells a workspace API from a research one by that file would stop being able
  to. The refusal lives in `export_workspace`, not in the command, so a second
  entry point cannot get it wrong.

No credential is written, and that is structural: no model here has a field a
value could occupy. `tests/test_export.py` scans the bytes anyway, with values
actually set in the environment, because "there was nothing to leak" is not
the same assertion.

---

## 6. The order of the rest

| # | what | notes |
|---|---|---|
| ~~2~~ | ~~`auth_profile` and `secret_ref` declarations as rows~~ | Shipped, §5.1 |
| ~~3~~ | ~~`project`, `saved_request`, `plan` as rows~~ | Shipped, §5.2 |
| 4 | APIs added in the interface as rows | Materialised to a temporary directory before a run (0010 §3), so the runner keeps one way to read an API |
| 5 | `bench export` | Export-only, header says so (0010, question 3). Also the escape hatch for step 1's "no more vim". `lab.projects.registry.export_project` is the first piece of it |
| ~~6~~ | ~~**Evidence to object storage** — its own proposal~~ | [Proposal 0014](0014-where-the-evidence-lives.md), stages 1 and 2 shipped. The measurement §7 question 3 asked for is its §1: a run is 29.7 KB at the mean, and a year of a hundred people is about fifty cents a month, so there is no retention rule |
| 7 | Packaging — **done 2026-09-09** | `Dockerfile` and `bin/container-start`: the schema is brought to head *before* anything serves, so a rolling deploy cannot put a new image in front of an old database, and a container with no `LAB_DATABASE_URL` refuses by name rather than falling back to a SQLite file it would lose on the next deploy. CI builds the image on every change and proves it migrates an empty PostgreSQL and answers `/api/health` — built is not runnable, and a Dockerfile that only builds on release day breaks on release day. **Two roles, one image** (`FORGE_ROLE`): the web process, and the worker draining the run queue — the plan called it `bench worker` and it is `bench queue work`. The worker waits for the schema instead of migrating, because two processes racing for one migration lock is a deployment failure with a confusing message. Building it found that `queue work` drained and stopped whether or not `--once` was passed, which made a worker container exit a second after starting and look healthy doing it; idle now means wait and sweep stranded runs. `bench db revision` is the question the worker asks, and it is useful to an operator for the same reason. **No deploy step**: pushing needs a registry and a subscription, which are the owner's; when `qa` exists it is added to that job and nothing above it changes. `deploy/azure-container-apps.md` is the other side of it |

Steps 2 to 4 are each one change of the shape of this one. Step 6 is
independent of them and could go first if an ephemeral filesystem forces it;
it is after them only because a second instance with no workspace objects is
useless before it is dangerous.

*Step 7 found one thing this table did not anticipate.* §4 says the bytes go to
"a bucket", and the object store spoke S3 only — which Azure Blob is not, and no
endpoint URL could make it. `lab.platform.storage` now has two implementations
behind its five methods, chosen by which of `LAB_S3_BUCKET` and
`LAB_AZURE_BLOB_CONTAINER` is set, and refusing an installation that sets both.
Azurite joins `compose.yaml` beside MinIO for the same reason MinIO is there: an
interface with two implementations is a promise that they behave alike, and the
only way to keep it is to run one set of tests through both.

---

## 7. Open questions

1. ~~**The workspace of a request.**~~ **Done**, §5.4. It needed no schema:
   `workspace_member` and the row-level policies were already there, and what
   was missing was a second value to scope to.

2. **The connecting role.** Managed PostgreSQL offerings hand out a superuser
   by default, and a superuser ignores every row-level policy however
   carefully written (`lab/db/engine.py`, `bypasses_row_level_security`).
   `qa` must be built with a non-superuser application role from the first
   day, so the check that says so in red is exercised somewhere other than a
   laptop's Docker.

3. **Evidence size per run.** A recorded interaction is a request and a
   response body. Against real APIs that is the one number in this system that
   grows without bound, and it decides whether the bucket is a cost line or a
   rounding error. Step 6's proposal should measure it on the existing
   `evidence/` tree before choosing a retention rule.

   **Measured, 2026-09-08**, in [Proposal 0014](0014-where-the-evidence-lives.md)
   §1: 224 runs, mean 29.7 KB, median 7.7 KB, largest 481.5 KB, and the tail
   already bounded by the recorder's 512 KB body cap. A hundred people at
   twenty runs a day is about 21 GB a year — roughly fifty cents a month. **A
   rounding error**, so no retention rule, no compression and no tiering, and
   the reason to move evidence is the ephemeral filesystem rather than the
   bucket.
