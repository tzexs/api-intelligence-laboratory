# Putting Forge API on Azure Container Apps

Proposal 0013 step 7, from the side of whoever runs it. Everything here is one
`az` session and four services; nothing in it is in the repository, and nothing
in it should be.

**What this repository provides:** an image that migrates its own schema and
serves (`Dockerfile`, `bin/container-start`), the configuration seams
(`LAB_*`), and a CI job that proves the image runs before anybody deploys it.

**What you provide:** the subscription, the four services, and the values. They
go in the platform's own secret store — never in this repository, never in a
message, and never typed by an assistant.

---

## The four services

| what | Azure service | why this one |
|---|---|---|
| the app | **Container Apps** | Managed TLS on `*.azurecontainerapps.io`, custom domains, revisions, scale rules. The nearest thing to "run this image and give me a URL" |
| the database | **Azure Database for PostgreSQL — Flexible Server** | PostgreSQL is not a preference. Row-level security — the thing that keeps one organisation out of another's rows — does not exist in SQLite |
| the bytes | **Storage account → a blob container** | Container Apps has an ephemeral filesystem. Without this, every run's evidence disappears on the next deploy |
| the secrets | **Key Vault** | Already spoken: a credential reference of the form `azure:https://<vault>.vault.azure.net/#<secret>` resolves through `DefaultAzureCredential` |

| the queue and sign-outs | **Azure Cache for Redis** | Needed the moment there is a second replica, and needed by the worker at all — see below |

One image, two roles. `FORGE_ROLE=web` (the default) migrates and serves;
`FORGE_ROLE=worker` waits for the schema and drains the run queue. Deploy them
as two container apps from the same image, and give the worker **no ingress**:
it answers nobody.

---

## The database role

The application must **not** connect as a role that can bypass row-level
security. `bench db init` checks and says so in red, but the check is not the
protection; the role is.

On Flexible Server the admin you create is not a superuser, which helps. Still
make a second role for the application, and give it no more than it needs:

```sql
CREATE ROLE forge_app LOGIN PASSWORD '…';
GRANT CONNECT ON DATABASE forge TO forge_app;
GRANT USAGE ON SCHEMA public TO forge_app;
GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO forge_app;
GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO forge_app;
ALTER DEFAULT PRIVILEGES IN SCHEMA public
  GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO forge_app;
ALTER DEFAULT PRIVILEGES IN SCHEMA public
  GRANT USAGE, SELECT ON SEQUENCES TO forge_app;
```

`NOSUPERUSER` and `NOBYPASSRLS` are the defaults for a role created this way,
and that is exactly what is wanted. `docker/postgres-init.sql` is the same
arrangement for the test PostgreSQL, and the reasoning is written there.

The migrations need DDL, so `bench db upgrade` in the entrypoint runs as
whichever role `LAB_DATABASE_URL` names. Two honest options: point the app at
the owner role and accept that `FORCE ROW LEVEL SECURITY` is what protects you
(it removes the owner's exemption — that is why it is forced), or run migrations
as the owner in a separate job and serve as `forge_app`. Start with the first;
the second is a hardening step, not a prerequisite.

---

## Signing in for the first time

Three doors, and the deployment has to be given one before it is opened:

| | |
|---|---|
| **`bench db account … --role owner`** | Email and password, already confirmed. Nothing else to configure, so this is the one for the first deploy |
| **`bench db owner …`** | Google, no password to store. Better, once `LAB_GOOGLE_CLIENT_ID` and the matching secret are set and the callback is registered at `https://<your-domain>/api/auth/google/callback` |
| **Signing up on the portal** | The *first* account to sign up becomes the administrator. That is why the ingress stays internal until one of the two above has run |

The local operator — "Continue as the local operator", every privilege and no
account — exists **only while no account does**. It is how a laptop works and
it closes for good the moment the first account is written, which is what makes
the ordering above matter.

---

## Which destinations this build can actually use

The image ships every warehouse driver, because which system a customer writes
to is a choice they make in the interface and not one an image should have
made for them. Ask it:

```bash
az containerapp exec -g forge -n forge-api --command "bench drivers"
```

```
destination     driver                    state
snowflake       snowflake.connector       usable
postgres        psycopg                   usable
...
```

**`unusable` is the one to read.** It means the driver is installed and
importing it kills a process — a wheel built for another architecture — so no
configuration fixes it and the build is wrong for that CPU. Container Apps runs
**amd64** unless you ask for something else; building the image on an Apple
Silicon machine without `--platform linux/amd64` produces one where three
drivers do exactly this. CI gates on it (`bench drivers --check`), so an image
that reaches you has already answered.

Nothing takes the process down either way: the import is tried in a child, and
a driver that dies there becomes `unsupported` on the screen rather than a dead
server.

---

## The one thing to verify by hand

Ask the database, from the app's own connection:

```sql
SELECT rolsuper, rolbypassrls FROM pg_roles WHERE rolname = current_user;
```

Two `f`s is what you want. Either `t` means the row-level policies **do not
apply to this connection at all** — one organisation's rows are readable by
another's session, however carefully the policies were written, and no amount
of application code can detect it from the inside.

The application says so on start, next to the schema line:

```
  isolation     row-level security applies to this connection
```

and in red when it does not. It is worth reading once on the first deploy,
because the connection string most quick-start instructions hand you is exactly
the one that breaks this: on a laptop the compose PostgreSQL runs as a
superuser, so a local smoke test proves the app works and proves *nothing*
about isolation.

---

## Identity, so the bytes need no password

Give the container app a **system-assigned managed identity**, then grant it:

- **Storage Blob Data Contributor** on the storage account, and
- **Key Vault Secrets User** on the vault.

`DefaultAzureCredential` picks the identity up with no configuration, which is
why `LAB_AZURE_STORAGE_ACCOUNT_URL` names an account and no key appears
anywhere. The connection-string variable exists for a laptop and for Azurite;
it is a credential, and a deployment should not use it.

---

## The environment

| variable | value | |
|---|---|---|
| `LAB_DATABASE_URL` | `postgresql+psycopg://forge_app:…@<server>.postgres.database.azure.com:5432/forge?sslmode=require` | **required** — the image refuses to start without it |
| `LAB_AZURE_BLOB_CONTAINER` | e.g. `forge` | without it, evidence is written to a disk that disappears |
| `LAB_AZURE_STORAGE_ACCOUNT_URL` | `https://<account>.blob.core.windows.net` | |
| `LAB_AZURE_BLOB_PREFIX` | optional | one account shared between `qa` and `prod` |
| `REDIS_URL` | `rediss://…` | sign-outs shared between replicas, and the run queue the worker drains |
| `LAB_SMTP_HOST` and friends | Communication Services speaks SMTP | sends the invitation token; without it the token is shown once on screen |
| `LAB_GOOGLE_CLIENT_ID` / `_SECRET` | | register the callback at `https://<your-domain>/api/auth/google/callback` |
| `LAB_HELD_SECRET_KEY_REF` | `azure:https://<vault>.vault.azure.net/#held-secret-key` | where the key that seals passwords typed on connection forms lives (Proposal 0018 §3.4). A reference, not the key: the managed identity reads it from the vault. Leave it unset and typed passwords are refused — references only — which is the setting for a customer who must not hold passwords |

Set `LAB_DATABASE_URL` and the SMTP password as Container Apps **secrets**, not
plain environment variables. The held-secret key is not an environment
variable at all in a deployment: it is a vault entry, named by reference, and
the database that holds the sealed passwords never holds it.

**If the server stops answering.** A warehouse driver can hang or die inside
native code, and the web process serves every request. Two defences are built
in. *Test connection* runs in a child process with a 90-second limit, so a
driver that hangs or dies takes the child and the screen gets a sentence. And
the server dumps every thread's Python stack to its log on `SIGUSR1`, which
works even when the interpreter is stuck in native code:

```bash
az containerapp exec -g forge -n forge-api --command "kill -USR1 1"
```

Locally, `docker kill -s USR1 forge-web`, then `docker logs forge-web`. Read
the stacks before restarting; a restart is the cure, the stacks are the cause.

---

## Redis, and what it is actually for

Two different things, and only one of them is about scale.

**Sign-outs.** The image says so on start, and it is worth reading:

> sign-outs are held in this process's memory. A restart forgets every one of
> them, and a second process behind the same address never sees them. Set
> `REDIS_URL` before serving anybody but yourself.

Without it, signing out on one replica leaves the session live on the other.
Keep **min 1, max 1** until `REDIS_URL` is set, then raise it. With Redis
configured the process says `sign-outs   redis at <host>` instead, which is how
you know it took.

**The queue.** `FORGE_ROLE=worker` runs `bench queue work`, which claims runs
with a conditional UPDATE — so two workers against one queue is safe, the
loser's statement matches no row and it moves on — and puts back runs stranded
by a worker that died. Without `REDIS_URL` the queue is in-process, which for a
separate worker container means a queue nobody else can see: set it.

**One honest caveat.** *No HTTP route enqueues yet.* The workbench executes a
sync inline and returns the result, which is what the interface expects;
changing that is a product decision with a screen attached. So a worker
deployed today drains what `bench queue enqueue` — or a scheduler — puts there,
and idles otherwise. It is here because the plan is real and the container costs
nothing while it waits, not because there is a backlog for it.

The other warning on start is also true:

> binding to 0.0.0.0 exposes the corpus, the request budget and any credentials
> in this process's environment beyond this machine

Correct, and it is what the ingress is for. Nothing else should reach the port.

---

## The sequence

```bash
az group create -n forge -l westeurope

az acr create -g forge -n forgeregistry --sku Basic
az acr build -r forgeregistry -t forge-api:$(git rev-parse --short HEAD) .

az containerapp env create -g forge -n forge-env -l westeurope

az containerapp create -g forge -n forge-api --environment forge-env \
  --image forgeregistry.azurecr.io/forge-api:<tag> \
  --registry-server forgeregistry.azurecr.io \
  --target-port 8765 --ingress internal \
  --min-replicas 1 --max-replicas 1 \
  --system-assigned \
  --secrets db-url="postgresql+psycopg://…" \
  --env-vars LAB_DATABASE_URL=secretref:db-url \
             LAB_AZURE_BLOB_CONTAINER=forge \
             LAB_AZURE_STORAGE_ACCOUNT_URL=https://<account>.blob.core.windows.net
```

Note `--ingress internal`. **That is not a detail, and getting it wrong hands
your installation to a stranger.**

On a fresh deployment nobody has an account, and the first person to sign up
becomes the administrator and adopts the workspace — which is right on a laptop
and catastrophic on a public URL. Between the moment the app answers the
internet and the moment an owner exists, the door is open to whoever finds it.

So: create it internal, make yourself the owner, and only then open it.

```bash
az containerapp exec -g forge -n forge-api \
  --command "bench db account you@example.com --password '…' --role owner"
az containerapp ingress update -g forge -n forge-api --type external
```

**`bench db account`, not `bench db owner`, unless Google is already
configured.** `owner` writes an account that signs in through Google and has
no password — which is the better arrangement once `LAB_GOOGLE_CLIENT_ID` is
set, and a lockout before it is: the account exists, so the local-operator door
closes, and there is no password to sign in with. The command says so in red
when it would happen. `bench db account` takes a password and marks the
address confirmed, so it works on the first deploy with nothing else
configured; run `bench db owner` for the same address later, when Google is
in place.

Everybody who signs up after that gets their own workspace, and the row-level
policies keep them apart — which is the next section, and the one thing worth
checking by hand.

The worker, when you want it — same image, no ingress, and it does not migrate:

```bash
az containerapp create -g forge -n forge-worker --environment forge-env \
  --image forgeregistry.azurecr.io/forge-api:<tag> \
  --registry-server forgeregistry.azurecr.io \
  --ingress disabled --min-replicas 1 --max-replicas 1 --system-assigned \
  --secrets db-url="postgresql+psycopg://…" redis-url="rediss://…" \
  --env-vars FORGE_ROLE=worker \
             LAB_DATABASE_URL=secretref:db-url \
             REDIS_URL=secretref:redis-url \
             LAB_AZURE_BLOB_CONTAINER=forge \
             LAB_AZURE_STORAGE_ACCOUNT_URL=https://<account>.blob.core.windows.net
```

It waits for the schema rather than migrating: two processes racing for one
migration lock is a deployment failure with a confusing message, so the web
role does it and the worker asks `bench db revision --quiet` until the answer
is yes.

`bench db tenant create <slug> --owner …` provisions a customer from the same
place, and the Console does it from the browser.

---

## What is deliberately not here

**No deploy step in CI.** The `image` job in `.github/workflows/ci.yml` builds
the image and proves it migrates an empty database and answers `/api/health`. It
does not push anywhere: that needs a registry and a subscription, which are
yours. When `qa` exists, a push-and-roll step is added to that job and nothing
above it changes.

**No autoscaling on the worker.** It claims one run at a time and the claim is
safe against a second worker, so scaling it is a matter of raising the replica
count. Whether that helps depends on what is queued, and nothing is queued from
the interface yet.

**No autoscaling advice.** Read the run history first. A request budget is per
API and per run, and the interesting limit is almost never CPU.
