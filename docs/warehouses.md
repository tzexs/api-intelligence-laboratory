# Warehouses

The systems a connection can reach: a dataset reads from one, an ingestion plan
lands in one. Six today, and the list is the code's — `lab/warehouse/`, one
module per system and one line in the registry — so what this build supports is
always an honest answer and never a hope.

Every system goes down the same path. **Test connection** opens a session, runs
`SELECT 1`, closes it and reports one of four outcomes; **Preview** runs the
dataset's SQL unmodified and shows at most 100 rows with the types the warehouse
declared; **Run plan** creates the landing table if it is absent and inserts the
records as JSON beside their provenance. What differs per system is a record:
which keys open a session, what the secret is, and the SQL a load needs.

| System | `type` | Driver (`uv sync --extra …`) | Opens a session with | The secret behind `secret_ref` | Records land in |
|---|---|---|---|---|---|
| Snowflake | `snowflake` | `snowflake` | `account`, `user` · `warehouse`, `database`, `schema`, `role` | password | `VARIANT` via `PARSE_JSON` |
| PostgreSQL | `postgres` | `postgres` | `host`, `user`, `database` · `port`, `schema`, `sslmode` | password | `JSONB` via `::jsonb` |
| Amazon Redshift | `redshift` | `redshift` | `host`, `user`, `database` · `port`, `schema` | password | `SUPER` via `JSON_PARSE` |
| Databricks | `databricks` | `databricks` | `server_hostname`, `http_path` · `catalog`, `schema` | personal access token | `VARIANT` via `PARSE_JSON` |
| Google BigQuery | `bigquery` | `bigquery` | `project` · `dataset`, `location` | service-account key, the JSON whole | `JSON` via `PARSE_JSON` |
| Azure Synapse | `synapse` | `synapse` | `server`, `database`, `user` · `port` | password | `NVARCHAR(MAX)`, as text |

Before the dot: required to test. After it: session context, optional. A
Snowflake dataset also needs a `warehouse` before it can preview — the one place
the source side asks for more than the test did, because there is nothing to
execute on otherwise. Every other system's compute is implied by the connection.

## How each system takes a credential

Every method a driver documents is listed. The first in each row is the default,
and what a connection written before methods existed uses. **Interactive**
methods need a browser on the machine running Forge API — a server has none —
so they are offered, for an honest answer to "is it supported", and refused by
name when tested. A method that presents no secret of its own has no reference
field; a method that needs a second secret (a passphrase, a session token, a
certificate) names it as a `*_ref` key, a reference resolved at the moment of
connecting and hidden the same way as the first.

| System | Methods (`auth_method`) | What `secret_ref` holds | Extra keys |
|---|---|---|---|
| Snowflake | `password` · `key_pair` · `pat` · `oauth_token` · `oauth_client_credentials` · `okta` · `workload_identity` · `external_browser` (interactive) | password · private key PEM (+`passphrase_ref`) · programmatic access token · OAuth access token · OAuth client secret · Okta password · nothing (OIDC token for provider OIDC) | `oauth_client_id`, `oauth_token_request_url`, `oauth_scope`; `okta_url`; `workload_identity_provider` |
| PostgreSQL | `password` · `client_certificate` | password (an RDS/Cloud SQL IAM token goes here too) · client key PEM (+`client_cert_ref`, `ca_cert_ref`) | — |
| Amazon Redshift | `password` · `iam_keys` · `iam_profile` · `browser_saml` (interactive) | password · secret access key (+`session_token_ref`) · nothing | `region`, `access_key_id`, `cluster_identifier` or `serverless_work_group`, `profile`; `login_url` |
| Databricks | `pat` · `oauth_m2m` · `azure_service_principal` · `oauth_u2m` (interactive) | personal access token · OAuth client secret · Entra client secret · nothing | `client_id`; `azure_tenant_id`, `azure_client_id` |
| Google BigQuery | `service_account_key` · `credentials_json` · `application_default` · `impersonate_service_account` | service-account JSON key · any google-auth credentials JSON · nothing · nothing | `target_principal` |
| Azure Synapse | `sql_password` · `entra_service_principal` · `entra_managed_identity` · `entra_default` · `access_token` · `entra_interactive` · `entra_device_code` (both interactive) | password · Entra client secret · nothing · nothing · Entra access token · nothing | `user`; `client_id` |

What is deliberately **not** offered, and why:

- **Snowflake `username_password_mfa`.** A passcode is typed per sign-in; a
  server has nobody to type it. Key pair or a programmatic access token is
  Snowflake's own advice for a service.
- **Redshift identity-provider plugins** (Okta, Azure AD, ADFS, Ping) and IAM
  Identity Center. Each wants the IdP user's own password plus an application
  registration, and the driver's browser variants are interactive. IAM with
  access keys or a profile covers the service case.
- **Databricks OAuth M2M through `databricks-sdk`.** The connector's
  documented path imports the SDK, which is not a dependency of the connector.
  Forge API does the same client-credentials exchange itself against the
  workspace's `/oidc/v1/token`, with `httpx`, which it already has.
- **PostgreSQL Kerberos / GSSAPI.** Needs a system Kerberos configuration the
  process cannot carry as a reference.

## The rules that hold for all six

**The secret is never configuration.** A connection names where its secret lives
(`env:NAME`, a vault reference) and the value is resolved once, at the moment of
connecting, behind a redactor armed before the driver is imported. There is no
field on any form a value could occupy, because the files are versioned. What
the secret *is* differs — a password, a token, a JSON key — and the method's
label says which. A second secret is a second reference, resolved and hidden the
same way; a token Forge API mints for a session (OAuth client credentials) is
registered with the redactor the moment it exists and kept nowhere.

**Four outcomes, not two.** `ok` and `failed` are the obvious pair. `blocked`
means Forge API declined to try: no reference, no secret, missing configuration.
`unsupported` means the driver is not installed in this build. Both are
statements about us, and neither is reported as "your warehouse is unreachable"
about a warehouse nobody contacted. `bin/serve` prints which drivers are
installed at start; `uv sync --extra <name>` installs one, and the script keeps
it across starts.

**The load does not infer a schema.** The record lands in the system's own
semi-structured type — or as text where there is none — and shaping it is a
modelling step downstream with the whole dataset in view. Six provenance columns
travel with every row: source API, endpoint, run, interaction, the record path
that was confirmed, and when. Snowflake's insert goes through
`INSERT … SELECT … FROM VALUES` because it will not take `PARSE_JSON` inside
`VALUES`; every other system takes a multi-row `VALUES`. Statements carry no more
bound parameters than the driver allows — 255 on Databricks, 2 100 on SQL Server
— so a load of a thousand records is several statements there and two on
Snowflake. PostgreSQL, Redshift and T-SQL do not autocommit, and the load
commits.

**Table names are plain identifiers**, up to three dotted parts, and are
validated before they reach DDL, because there is no bind parameter for an
identifier. BigQuery names a table `dataset.table` and takes the project from
the connection; a project id with a hyphen cannot appear unquoted.

## Per system, what is worth knowing before the first test

**Snowflake.** Setting up the user, the role and the warehouse is
[snowflake-destination-setup.md](snowflake-destination-setup.md). A preview
sets a 30-second statement timeout and a `QUERY_TAG` so it is identifiable in
`QUERY_HISTORY`.

**PostgreSQL.** The platform's own driver; the extra costs nothing new. `schema`
sets the session's `search_path`; a query may still name any schema. A preview
sets `statement_timeout` to 30 seconds. Grant the role `SELECT` only where
read-only should be the database's rule rather than ours.

**Amazon Redshift.** Amazon's driver rather than PostgreSQL's — Redshift has
drifted far enough that the PostgreSQL driver works until the first thing that
matters. A database user and password; IAM and identity-centre sign-in are not
offered yet. Serverless workgroups and provisioned clusters take the same
connection. Records are `SUPER`, queryable with PartiQL dot notation.

**Databricks.** The `http_path` is the SQL warehouse's, from its connection
details, and names the compute — which is why nothing is needed for a query that
the test did not have. The secret is a personal access token or a service
principal's OAuth token; there is no user field because the token is the
identity. `VARIANT` needs Databricks Runtime 15.3 or a current SQL warehouse; an
older one refuses the table with its own message, which is the accurate one to
show.

**Google BigQuery.** The secret is the service account's JSON key, whole, as the
value behind the reference — the same rule as everywhere, applied to a credential
that happens to be a document. Grant it *BigQuery Job User* on the project plus
what the datasets need. `dataset` becomes the default dataset for queries and
table names. The load's timestamp is a `DATETIME` because it is recorded without
a zone, which is what the driver binds a naive value as.

**Azure Synapse.** Microsoft's pure-Python driver (`mssql-python`) bundles the
ODBC driver, so the extra is one `uv sync` and not a system package. The same
module reaches Azure SQL Database and SQL Server. T-SQL has no
`CREATE … IF NOT EXISTS`, so the load says `IF OBJECT_ID(...) IS NULL` instead;
it has no semi-structured type in a dedicated pool, so records land as JSON text
and `JSON_VALUE` / `OPENJSON` read them. A serverless pool cannot create tables
at all and will say so.

## What was verified, and what was not

The decision tree — configuration, credential, driver present or absent, probe,
preview, load SQL — is exercised for all six systems in
[tests/test_warehouses.py](../tests/test_warehouses.py) against a fake driver, the
way Snowflake's always was. Each real driver has been installed and asked to
connect to a closed port, and each refused within seconds with its own message,
classified `failed` — so the import, the connection parameters and the timeouts
are known to be right. **Snowflake is the only system that has been run against
a real account.** The other five produce the SQL their documentation says they
accept; the first real connection to each will be the first time that claim is
tested, and the driver's own message is shown in full when it is wrong.

## Adding a seventh

One module in `lab/warehouse/` with a `WAREHOUSE = Warehouse(...)` record — its
keys, its secret kind, a `connect(config, secret)` that imports the driver
inside, a `Dialect` — one line in `lab/warehouse/__init__.py`, one extra in
`pyproject.toml`, one row in the table above. The model, the test, the preview,
the load and the interface read the record and need no change.
