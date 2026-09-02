# Proposal 0009 — enforcement, and the three seams under it

*Status: implemented. Everything below is in the tree and tested; the two things
that are **not** done are named in §7 and both are product decisions rather than
missing code.*

This is the record of one working stretch: turning the permission table from
[Proposal 0008](0008-attribution-and-permissions.md) into checks that actually
run, and putting Redis and object storage behind seams that the tests exercise
for real rather than in effigy.

---

## 1. Enforcement is a table, not 56 decorators

There are 56 write routes in the workbench. A decorator on each is a permission
model nobody can read: it is spread across two thousand lines, and its failure
mode is a new route that silently needs nothing.

`lab/workbench/authorisation.py` is an ordered rule list instead — the same shape
`classify` uses for the retention policy, one place that decides so a second
opinion cannot exist. First match wins, and **the last two rules are catch-alls**:
a write nobody classified needs `EDIT`, a read needs `READ`. Nothing falls
through to allowed, and `test_nothing_falls_through_to_allowed` is what keeps
that true.

Two pairs in that table are the whole point:

| looks the same | is not |
|---|---|
| `POST …/preview` vs `POST …/execute` | `preview` resolves the request and **sends nothing**; `execute` sends, spends the budget and reaches a third party's production system. This is the entire reason `member` and `operator` are separate roles. |
| `GET /api/datasets` vs `POST /api/datasets/{id}/preview` | The second reads like a read and **runs SQL on the customer's warehouse**. It needs `EXECUTE`. |

The middleware is registered *before* the telemetry one, so telemetry wraps it
and a refusal is recorded like any other event. "Which of our own sentences send
people in circles" is exactly what `input_event.error` exists to answer, and a
403 nobody logged cannot answer it.

### What the tests caught

`admin` had to keep `PUBLISH`. The first draft moved it to `owner`, and
`tests/test_access.py` failed — credentialing into the Store was the one thing
separating `admin` from `user` before this vocabulary existed, so moving it would
have taken a capability away on the day the vocabulary landed. Proposal 0008 says
that must not happen; the test is what noticed it had.

---

## 2. Staff access: a row, not a role

Reading another organisation's workspace is the single exception to the rule
everything else enforces. So it is `staff_grant`: who, which workspace, until
when, why, and who allowed it.

Three columns carry the design.

- **`expires_at` is NOT NULL.** There are no permanent grants. Access that never
  expires becomes, within a year, the sum of everything anybody ever needed once.
- **`reason` is NOT NULL.** A grant nobody had to justify is a grant nobody will
  review.
- **`level` is `read` and nothing else.** Diagnosing covers nearly all real
  support and it is the only version that is easy to defend to the customer whose
  data it is. Widening it is a value, not a migration.

**It does not weaken row-level security, and that is worth being exact about.** A
grant is not a bypass and carries no database privilege: it decides which
`workspace_id` a session may be scoped to. The policy still runs, unchanged, on
every row. `app_user.is_staff` on its own grants nothing — it makes somebody
*eligible* to hold a grant, which is the difference between this and the "global
staff role that sees everything" that was considered and refused.

---

## 3. The seams, and why they are tested against real services

`lab/platform/` holds three, each an interface with a real implementation and a
local one that needs nothing installed — the shape the Snowflake driver already
uses, so the suite keeps running with none of them configured.

That fallback is also the trap. **"Works in memory, breaks on Redis" is exactly
what a seam with only a fallback test invites**, so `compose.yaml` now brings up
Redis and MinIO, and the fixtures are parametrised: both run the same assertions
rather than becoming two suites. Two claims can only be made against the real
thing, and they are why Redis is worth a dependency at all — *a second client
sees a revocation*, and *two workers cannot claim the same run*.

MinIO matters for the same reason: `S3Storage` takes an `endpoint_url`, so the
tests exercise the class a real bucket would, and boto3 does not know the
difference. Without it those tests would have been about the filesystem fallback
wearing an S3 name.

### Cache: a defect, not just speed

Revoking a JWT's `jti` was a Python set in one process. A restart un-revoked every
token somebody had signed out, and behind two processes signing out of one left
the other still accepting it. That is the concrete thing Redis fixes; the caching
is the part that came along with it.

### Storage: content-addressed, and empty of bytes

The key is derived from the SHA-256, so the same document uploaded twice is
stored once and a stored object can always be checked against what the row
claims. The bytes never reach PostgreSQL — a `document` row *names* where they
are, the way every credential in this schema is named rather than copied.

The immediate use is API documentation somebody attaches, which a model will
eventually read to propose an API. That half does not exist, and this is
deliberately only the plumbing.

---

## 4. The run lifecycle

`run` gains `status`, `trigger`, `queued_at`, `error` and `plan_key`.

Every run recorded before this was executed inline and was over by the time its
row was written, so `status` would have been derivable from `finished_at`. It
stops being derivable the moment a run is queued: `queued` and `running` are
different facts, and **a run that failed to start never gets a `finished_at` at
all**.

- **Claiming is a conditional `UPDATE`**, not a read followed by a write. Two
  workers popping different ids is ordinary; two workers racing on one id is the
  case that has to be impossible, and `WHERE status = 'queued'` matching no rows
  is how the loser finds out. `test_only_one_claim_can_win` makes that race
  happen on purpose.
- **`requeue_stranded` is why the row is the record and the queue is a hint.** A
  worker that dies leaves its row `running` with no queue entry to find it by, and
  nothing else would ever notice. Time-based rather than heartbeat-based: a
  heartbeat is a second thing that can be wrong.

---

## 5. Bootstrapping the owner

Somebody has to be the owner before anybody can be invited, and the first account
cannot invite itself. `bench db owner <email>` takes an address rather than a
password, because the account signs in through Google — there is no password to
set, and nothing in the command asks for one. It writes the `account_identity`
row too, which is what "sign in with Google" matches on; without it the account
exists and no door opens onto it.

Idempotent, so it is safe in a deploy script.

---

## 6. What building it turned up

**The test suite was not hermetic.** `engine_for` prefers `LAB_DATABASE_URL` over
the SQLite file beside the workspace, so anybody with one exported — which is
anybody working on migrations — ran the entire suite against a shared PostgreSQL.
It did not fail. It passed differently and left rows behind. I did exactly that
while writing this, and 287 tests failed in a way that looked like a code defect
and was a shell variable. `conftest.py` now clears the redirecting variables for
the session; the opt-in integration variables have different names on purpose, so
clearing these cannot switch those off.

**redis-py deprecated `setex`**, and the suite turns warnings into errors — which
is the setting working as intended.

---

## 7. What is deliberately not done

1. **Interactive execution stays synchronous. Decided, not deferred.** A person
   who clicked "execute" is watching, and handing them a run id to poll is worse
   for the one case the interface exists to serve. The queue is for what nobody
   is watching — scheduled work, and eventually an agent — and the schema
   already separates the two as `trigger`. `bench queue enqueue` and
   `bench queue work` are that path; no HTTP route enqueues, on purpose.

   **That decision made a defect urgent**, and it is fixed here. If inline is the
   main path then its recorded outcome has to be true, and it was not: `_sync_runs`
   built every `Run` without a `status`, so all 227 took the column default and
   were recorded as `succeeded` — including any that had crashed. Worse, there
   was nothing to derive a better answer from: the manifest recorded no outcome
   at all, though `RunOutcome.aborted` had always existed in the runner and
   stopped there. So `aborted` now reaches the manifest, and `_run_status` reads
   three endings out of it: no `finished_at` is `failed` (the field is written
   last, so its absence means the process never got there), `aborted` is
   `cancelled` rather than failed — a budget stop is the safety mechanism
   working, the same distinction `observation.outcome` makes one level down —
   and everything else is `succeeded`. Whether the API answered usefully is a
   different question and a different column.

2. **Staff cannot yet choose which workspace they are acting in.** The grant is
   resolved for the workspace the request is already in. A platform employee with
   grants on three tenants needs a way to say which one, and that is interface
   work.

3. **The record flip.** Configuration still lives in files with the database
   mirroring it. Until that changes, the attribution in Proposal 0008 is
   trustworthy only for changes made through the interface — somebody editing a
   YAML by hand is still recorded as nobody. That is the thing that makes the
   audit trail worth having, and it is the next large piece.
