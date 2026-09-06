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

from lab.warehouse.base import Dialect, Warehouse


def _connect(config: dict[str, Any], secret: str) -> Any:  # pragma: no cover - needs the driver
    from google.cloud import bigquery  # noqa: PLC0415  (optional extra, imported on use)
    from google.cloud.bigquery import dbapi  # noqa: PLC0415
    from google.oauth2 import service_account  # noqa: PLC0415

    try:
        info = json.loads(secret)
    except ValueError as exc:
        # The redactor has the whole value; this names the shape, not the bytes.
        raise ValueError(
            "the value behind secret_ref is not a service-account JSON key. BigQuery "
            "wants the key file's contents, whole, as the secret"
        ) from exc
    credentials = service_account.Credentials.from_service_account_info(info)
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
    secret_kind="service-account key",
    secret_placeholder="env:BIGQUERY_SERVICE_ACCOUNT_JSON",
    secret_help="The service account's JSON key, whole, as the value behind the "
                "reference. Grant it BigQuery Job User plus what the datasets need.",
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
    notes="Records land in a JSON column. A load names its table as dataset.table; "
          "a project id with a hyphen cannot appear unquoted, so the project stays "
          "on the connection.",
)

__all__ = ["WAREHOUSE"]
