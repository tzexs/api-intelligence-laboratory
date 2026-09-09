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

A fifth, **Azure Cache for Redis**, is optional and becomes necessary the moment
there is more than one replica — see *Before more than one person* below.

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
| `REDIS_URL` | `rediss://…` | see below |
| `LAB_SMTP_HOST` and friends | Communication Services speaks SMTP | sends the invitation token; without it the token is shown once on screen |
| `LAB_GOOGLE_CLIENT_ID` / `_SECRET` | | register the callback at `https://<your-domain>/api/auth/google/callback` |

Set `LAB_DATABASE_URL` and the SMTP password as Container Apps **secrets**, not
plain environment variables.

---

## Before more than one person

The image says two things on start, and both are true:

> **binding to 0.0.0.0 exposes the corpus, the request budget and any
> credentials in this process's environment beyond this machine**

Correct, and it is what the ingress is for. Nothing else should be able to reach
the container.

> **sign-outs are held in this process's memory. A restart forgets every one of
> them, and a second process behind the same address never sees them. Set
> `REDIS_URL` before serving anybody but yourself.**

Also correct, and it is the one thing to fix before a second replica: without it,
signing out on one replica leaves the session live on the other. Set a scale rule
of **min 1, max 1** until Redis is configured, then raise it.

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
  --target-port 8765 --ingress external \
  --min-replicas 1 --max-replicas 1 \
  --system-assigned \
  --secrets db-url="postgresql+psycopg://…" \
  --env-vars LAB_DATABASE_URL=secretref:db-url \
             LAB_AZURE_BLOB_CONTAINER=forge \
             LAB_AZURE_STORAGE_ACCOUNT_URL=https://<account>.blob.core.windows.net
```

Then, once — this is how the first owner exists at all, and it is deliberately
not an HTTP route:

```bash
az containerapp exec -g forge -n forge-api --command "bench db owner you@example.com"
```

`bench db tenant create <slug> --owner …` provisions a customer from the same
place, and the Console does it from the browser.

---

## What is deliberately not here

**No deploy step in CI.** The `image` job in `.github/workflows/ci.yml` builds
the image and proves it migrates an empty database and answers `/api/health`. It
does not push anywhere: that needs a registry and a subscription, which are
yours. When `qa` exists, a push-and-roll step is added to that job and nothing
above it changes.

**No worker.** Proposal 0013 named `bench worker` as a second entrypoint. Nothing
is enqueued today — runs and syncs are synchronous — so the image has one process
and the plan will get its second when there is work for it.

**No autoscaling advice.** Read the run history first. A request budget is per
API and per run, and the interesting limit is almost never CPU.
