"""Google BigQuery, through its DB-API adapter and a service-account key.

The secret is not a password: it is the JSON key of a service account, whole,
and ``secret_ref`` names where that JSON lives. That is the same rule as
everywhere else — the value is resolved once, behind the redactor, at the moment
of connecting — applied to a credential that happens to be a document.

Tables are ``dataset.table``; the project comes from the connection. Records land
in a ``JSON`` column through ``PARSE_JSON``, and the load's timestamp is a
``DATETIME`` because it is recorded without a zone, which is what the driver
binds a naive value as.
"""

from __future__ import annotations

import json
from typing import Any

from lab.warehouse.base import AuthMethod, Credential, Dialect, Warehouse

SCOPES = ("https://www.googleapis.com/auth/bigquery",)


def _credentials(config: dict[str, Any], credential: Credential) -> Any:
    """google-auth credentials for the method the connection names."""
    import google.auth  # noqa: PLC0415
    from google.auth import impersonated_credentials  # noqa: PLC0415

    method = config.get("auth_method") or "service_account_key"
    if method in ("service_account_key", "credentials_json"):
        try:
            info = json.loads(credential.password)
        except ValueError as exc:
            # The redactor has the whole value; this names the shape, not the bytes.
            raise ValueError(
                "the value behind secret_ref is not a credentials JSON document. "
                "BigQuery wants the key file's contents, whole, as the secret"
            ) from exc
        # One loader for every JSON google-auth understands: a service-account
        # key, an authorized user, workload identity federation (external
        # account), an impersonated service account.
        loaded, _project = google.auth.load_credentials_from_dict(info, scopes=list(SCOPES))
        return loaded
    if method == "application_default":
        loaded, _project = google.auth.default(scopes=list(SCOPES))
        return loaded
    if method == "impersonate_service_account":
        source, _project = google.auth.default(scopes=list(SCOPES))
        return impersonated_credentials.Credentials(
            source_credentials=source,
            target_principal=config["target_principal"],
            target_scopes=list(SCOPES),
        )
    raise LookupError(f"unknown auth_method {method!r} for bigquery")


def _connect(  # pragma: no cover - needs the driver
    config: dict[str, Any], credential: Credential
) -> Any:
    from google.cloud import bigquery  # noqa: PLC0415  (optional extra, imported on use)
    from google.cloud.bigquery import dbapi  # noqa: PLC0415

    credentials = _credentials(config, credential)
    client = bigquery.Client(
        project=config["project"],
        credentials=credentials,
        location=config.get("location") or None,
    )
    # Every query this connection runs is bounded: the same thirty seconds a
    # Snowflake preview gets from its session parameter, set where BigQuery
    # takes it. A default dataset lets a query and a table name leave it out.
    job_config = bigquery.QueryJobConfig(job_timeout_ms=30_000)
    if config.get("dataset"):
        job_config.default_dataset = f"{config['project']}.{config['dataset']}"
    client.default_query_job_config = job_config
    return dbapi.connect(client=client)


WAREHOUSE = Warehouse(
    id="bigquery",
    label="Google BigQuery",
    extra="bigquery",
    driver="google.cloud.bigquery",
    required=("project",),
    optional=("dataset", "location"),
    query_required=(),
    help={
        "project": "The Google Cloud project that is billed and that holds the datasets.",
        "dataset": "Optional. The default dataset, so a query and a table name may leave it out.",
        "location": "Optional. Where jobs run, e.g. EU or us-central1; BigQuery infers it "
                    "from the dataset when left out.",
    },
    placeholders={"project": "my-project-123456", "dataset": "analytics", "location": "EU"},
    secret_parameter="credentials_json",
    connect=_connect,
    dialect=Dialect(
        record_type="JSON",
        string_type="STRING",
        timestamp_type="DATETIME",
        placeholder="%s",
        json_expression="PARSE_JSON({p})",
        max_parameters=10_000,
    ),
    auth_methods=(
        AuthMethod(
            id="service_account_key", label="Service-account key",
            secret_kind="service-account key (JSON)",
            secret_placeholder="env:BIGQUERY_SERVICE_ACCOUNT_JSON",
            secret_help="The service account's JSON key, whole, as the value behind the "
                        "reference. Grant it BigQuery Job User plus what the datasets need.",
        ),
        AuthMethod(
            id="credentials_json", label="Credentials JSON (any google-auth type)",
            secret_kind="credentials JSON",
            secret_placeholder="env:GOOGLE_CREDENTIALS_JSON",
            secret_help="Any credentials file google-auth loads: an authorized user, a "
                        "workload identity federation (external account) configuration, "
                        "or an impersonated service account -- whole, as the value.",
        ),
        AuthMethod(
            id="application_default", label="Application default credentials",
            secret_kind=None,
            secret_help="No secret here: whatever this machine has -- gcloud auth "
                        "application-default login, GOOGLE_APPLICATION_CREDENTIALS, or the "
                        "metadata server on GCE, Cloud Run and GKE.",
        ),
        AuthMethod(
            id="impersonate_service_account", label="Impersonate a service account",
            required=("target_principal",),
            help={"target_principal": "The service account to act as, by email. The "
                                      "machine's default credentials need Service Account "
                                      "Token Creator on it."},
            placeholders={"target_principal": "loader@my-project.iam.gserviceaccount.com"},
            secret_kind=None,
            secret_help="No secret here: the machine's default credentials mint tokens "
                        "for the target.",
        ),
    ),
    notes="Records land in a JSON column. A load names its table as dataset.table; "
          "a project id with a hyphen cannot appear unquoted, so the project stays "
          "on the connection.",
)

__all__ = ["WAREHOUSE"]
