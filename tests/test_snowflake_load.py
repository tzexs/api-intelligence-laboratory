"""Loading records into Snowflake: the last link of the pipeline.

One request, one extraction, one write, on an explicit ask. What this file
mostly asserts is what the load *refuses* to do, because the refusals are the
design:

- it will not guess a dataset. ``dataset_path`` is a decision the plan carries;
- it will not infer a schema. The record lands in a ``VARIANT`` column exactly
  as it came back, and Phase 3.6's measurement of how often type and identity
  inference is wrong on small samples is the reason;
- it will not write when the destination did not answer;
- it will not carry a credential into a result, a log or an exception.

There is no incremental mode here and no retry. Phases 3.4-3.7 measured that the
evidence needed for those is not available, and a load built on a guessed record
identity duplicates or drops rows silently.
"""

from __future__ import annotations

import json
from typing import Any

import pytest

from lab.connections import Connection
from lab.connections.load import (
    APPEND,
    BLOCKED,
    FAILED,
    OK,
    RECORD_COLUMN,
    REPLACE,
    UNSUPPORTED,
    create_schema_sql,
    create_table_sql,
    insert_sql,
    load,
    qualified_parts,
)
from lab.core.paths import records_at, resolve
from lab.profiles import AuthProfile

CONFIG = {"account": "ab12345.eu-west-1", "user": "LOADER", "warehouse": "WH"}
PASSWORD = "a-password-long-enough-to-redact"
TABLE = "RAW.PUBLIC.CHARGE_POINTS"

RECORDS = [{"ID": 1, "Title": "Alpha"}, {"ID": 2, "Title": "Beta"}]


def destination(**overrides: Any) -> Connection:
    fields = {"id": "wh", "name": "Warehouse", "direction": "destination",
              "type": "snowflake", "config": dict(CONFIG),
              "secret_ref": "env:SNOWFLAKE_PASSWORD"}
    return Connection(**{**fields, **overrides})


def profile(**overrides: Any) -> AuthProfile:
    fields = {"id": "wh-login", "name": "WH Login", "type": "basic",
              "category": "destination", "secret_ref": "env:WH_PASSWORD"}
    return AuthProfile(**{**fields, **overrides})


class FakeCursor:
    def __init__(self, owner: FakeConnection) -> None:
        self.owner, self.closed, self.rowcount = owner, False, None

    def execute(self, sql: str, params: list | None = None) -> None:
        self.owner.executed.append(sql)
        if sql.startswith("INSERT"):
            if self.owner.fail_on and self.owner.fail_on in sql:
                raise RuntimeError(f"insert refused: password {PASSWORD} rejected")
            width = 7
            flat = params or []
            rows = [tuple(flat[i:i + width]) for i in range(0, len(flat), width)]
            self.owner.rows.extend(rows)
            self.rowcount = len(rows)
            return
        if self.owner.fail_on and self.owner.fail_on in sql:
            raise RuntimeError(f"SQL compilation error near {self.owner.fail_on}")
        self.rowcount = 1

    def fetchone(self):
        return (1,)

    def close(self) -> None:
        self.closed = True


class FakeConnection:
    def __init__(self, fail_on: str | None = None) -> None:
        self.executed: list[str] = []
        self.rows: list[tuple] = []
        self.closed = False
        self.fail_on = fail_on
        self.opened_with: dict[str, Any] = {}

    def cursor(self) -> FakeCursor:
        return FakeCursor(self)

    def close(self) -> None:
        self.closed = True


def connector(connection: FakeConnection):
    def connect(**parameters: Any) -> FakeConnection:
        connection.opened_with = parameters
        return connection
    return connect


# ---------------------------------------------------------------------------
# Extraction: lab.core.paths
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("document", "path", "expected"),
    [
        ({"data": [{"id": 1}, {"id": 2}]}, "$.data", [{"id": 1}, {"id": 2}]),
        # The trailing [] is optional: a person writes what the candidate is called.
        ({"data": [{"id": 1}, {"id": 2}]}, "$.data[]", [{"id": 1}, {"id": 2}]),
        ([{"id": 1}], "$", [{"id": 1}]),
        # A single resource is one record, not none.
        ({"customer": {"id": 1}}, "$.customer", [{"id": 1}]),
        # Nested collections fan out across their parents.
        ({"d": [{"c": [{"x": 1}]}, {"c": [{"x": 2}]}]}, "$.d[].c", [{"x": 1}, {"x": 2}]),
        # Present and empty is an empty result, not an error.
        ({"data": []}, "$.data", []),
        ({"a": 1}, "$.nope", []),
    ],
)
def test_records_are_extracted_at_the_confirmed_path(document, path, expected):
    assert records_at(document, path) == expected


def test_an_unnormalised_path_is_refused():
    for bad in ("data", ".data", "data[]"):
        with pytest.raises(ValueError, match="not a normalised record path"):
            resolve({"data": []}, bad)


# ---------------------------------------------------------------------------
# The SQL, which is generated and therefore worth pinning
# ---------------------------------------------------------------------------


def test_the_table_holds_the_record_verbatim_plus_provenance():
    ddl = create_table_sql(TABLE)
    assert ddl.startswith(f"CREATE TABLE IF NOT EXISTS {TABLE}")
    assert f"{RECORD_COLUMN} VARIANT" in ddl
    # Provenance, so a row can be traced back to the interaction it came from.
    for column in ("_SOURCE_API", "_SOURCE_ENDPOINT", "_RUN_ID",
                   "_INTERACTION_ID", "_DATASET_PATH", "_LOADED_AT"):
        assert column in ddl
    # Nothing derived from the data: no inferred column, no inferred type.
    assert "STRING" in ddl and ddl.count("VARIANT") == 1
    # IF NOT EXISTS, never OR REPLACE: a load must not drop a table somebody has
    # already granted access to or built a view on.
    assert "OR REPLACE" not in ddl


def test_the_record_is_bound_and_parsed_server_side_never_interpolated():
    sql = insert_sql(TABLE)
    assert sql.startswith(f"INSERT INTO {TABLE} (")
    # PARSE_JSON reads a bound VALUES column, so the JSON crosses as text and
    # becomes a VARIANT server-side without ever being interpolated.
    assert "PARSE_JSON(column1)" in sql
    assert "FROM VALUES" in sql
    assert sql.count("%s") == 7  # the record plus six provenance columns


def test_many_records_travel_in_one_bound_statement():
    """The driver cannot rewrite this shape into a multi-row insert.

    ``executemany`` only handles plain ``INSERT ... VALUES`` and raises
    ``252001: Failed to rewrite multi-row insert`` on an ``INSERT ... SELECT``.
    Binding the rows into one VALUES list does the same job in one round trip.
    """
    sql = insert_sql(TABLE, 3)
    assert sql.count("%s") == 21
    assert sql.count("PARSE_JSON") == 1  # one projection, many rows

    connection = FakeConnection()
    load(destination(), RECORDS, table=TABLE,
         resolve_secret=lambda ref: PASSWORD, connect=connector(connection))
    inserts = [s for s in connection.executed if s.startswith("INSERT")]
    assert len(inserts) == 1
    assert inserts[0].count("%s") == 14  # two records, seven columns each


# ---------------------------------------------------------------------------
# The load
# ---------------------------------------------------------------------------


def test_a_successful_load_writes_one_row_per_record():
    connection = FakeConnection()
    result = load(destination(), RECORDS, table=TABLE,
                  source_api="ocm", source_endpoint="get__poi",
                  run_id="run-1", interaction_id="int-1", dataset_path="$.data",
                  resolve_secret=lambda ref: PASSWORD, connect=connector(connection))

    assert result.status == OK and result.loaded is True
    assert (result.rows_offered, result.rows_loaded) == (2, 2)
    assert result.mode == APPEND

    # The table is created if absent, and nothing is truncated in append mode.
    assert any(s.startswith("CREATE TABLE IF NOT EXISTS") for s in connection.executed)
    assert not any("TRUNCATE" in s for s in connection.executed)

    # Each row: the record as JSON text, then the provenance, in order.
    assert len(connection.rows) == 2
    record, api, endpoint, run, interaction, path, _loaded_at = connection.rows[0]
    assert json.loads(record) == {"ID": 1, "Title": "Alpha"}
    assert (api, endpoint, run, interaction, path) == (
        "ocm", "get__poi", "run-1", "int-1", "$.data")


def test_replace_truncates_first_so_rerunning_is_idempotent():
    connection = FakeConnection()
    result = load(destination(), RECORDS, table=TABLE, mode=REPLACE,
                  resolve_secret=lambda ref: PASSWORD, connect=connector(connection))

    assert result.status == OK and result.mode == REPLACE
    order = [s.split()[0] for s in connection.executed]
    # The probe runs first, before any DDL: a load that cannot reach the
    # warehouse must not have truncated anything on the way to finding out.
    # Then the schema, then the table, then the truncate, then the rows.
    assert order == ["SELECT", "CREATE", "CREATE", "TRUNCATE", "INSERT"]


@pytest.mark.parametrize(
    ("table", "expected"),
    [
        ("DB.SCH.T", (("DB", "SCH", "T"), "CREATE SCHEMA IF NOT EXISTS DB.SCH")),
        ("SCH.T", ((None, "SCH", "T"), "CREATE SCHEMA IF NOT EXISTS SCH")),
        # Unqualified: the session's own database and schema are inherited from
        # the destination config, so there is nothing here to create.
        ("T", ((None, None, "T"), None)),
    ],
)
def test_the_schema_is_created_when_the_table_name_names_one(table, expected):
    parts, ddl = expected
    assert qualified_parts(table) == parts
    assert create_schema_sql(table) == ddl


def test_a_load_creates_the_schema_before_the_table():
    """The manual step this removes: a table cannot be created in a schema that
    is not there, and making somebody go and create it by hand is exactly the
    work the load exists to do."""
    connection = FakeConnection()
    load(destination(), RECORDS, table="DB.SCH.T",
         resolve_secret=lambda ref: PASSWORD, connect=connector(connection))

    ddl = [s for s in connection.executed if s.startswith("CREATE")]
    assert ddl[0] == "CREATE SCHEMA IF NOT EXISTS DB.SCH"
    assert ddl[1].startswith("CREATE TABLE IF NOT EXISTS DB.SCH.T")


def test_the_database_is_never_created():
    """A schema is a container this load owns; a database is not.

    Provisioning one as a side effect of loading a few rows would reach well past
    what was asked, and a database is a governance and billing unit somebody
    else administers.
    """
    connection = FakeConnection()
    load(destination(), RECORDS, table="DB.SCH.T",
         resolve_secret=lambda ref: PASSWORD, connect=connector(connection))
    assert not any("CREATE DATABASE" in s for s in connection.executed)


def test_the_record_crosses_unchanged_and_no_schema_is_inferred():
    """The decision not to guess, asserted on a record that would break a guess."""
    awkward = [{"id": 1, "nested": {"a": [1, 2]}, "null_field": None, "ratio": 0.5},
               {"id": 2, "extra_field_only_here": True}]
    connection = FakeConnection()
    load(destination(), awkward, table=TABLE,
         resolve_secret=lambda ref: PASSWORD, connect=connector(connection))

    sent = [json.loads(row[0]) for row in connection.rows]
    assert sent == awkward  # byte-for-byte the same records, both shapes
    # No DDL mentions any of the record's own keys.
    ddl = next(s for s in connection.executed if s.startswith("CREATE"))
    for key in ("nested", "null_field", "ratio", "extra_field_only_here"):
        assert key not in ddl


def test_an_empty_dataset_writes_nothing_and_is_not_an_error():
    connection = FakeConnection()
    result = load(destination(), [], table=TABLE,
                  resolve_secret=lambda ref: PASSWORD, connect=connector(connection))

    assert result.status == OK and result.rows_loaded == 0
    assert "left exactly as it was" in result.detail
    assert connection.rows == []
    # And in replace mode too: a load with nothing to write must not empty a
    # table on the strength of a request that returned no rows.
    connection = FakeConnection()
    load(destination(), [], table=TABLE, mode=REPLACE,
         resolve_secret=lambda ref: PASSWORD, connect=connector(connection))
    assert not any("TRUNCATE" in s for s in connection.executed)


# ---------------------------------------------------------------------------
# Refusals
# ---------------------------------------------------------------------------


def test_nothing_is_written_when_the_destination_did_not_answer():
    """The probe runs first, and a failure there stops the write."""
    def refuse(**_: Any):
        raise RuntimeError("250001: could not connect")

    result = load(destination(), RECORDS, table=TABLE,
                  resolve_secret=lambda ref: PASSWORD, connect=refuse)
    assert result.status == FAILED and result.loaded is False
    assert result.rows_loaded == 0
    assert "nothing was written" in result.detail


def test_a_missing_driver_blocks_the_load_as_unsupported():
    def absent(**_: Any):
        raise ImportError("No module named 'snowflake'")

    result = load(destination(), RECORDS, table=TABLE,
                  resolve_secret=lambda ref: PASSWORD, connect=absent)
    assert result.status == UNSUPPORTED and result.rows_loaded == 0


@pytest.mark.parametrize("bad", [
    "DROP TABLE X; --", "RAW.PUBLIC.T; DELETE FROM Y", "a-b", "", "1TABLE",
    "TOO.MANY.PARTS.HERE", 'RAW"."PUBLIC',
])
def test_a_table_name_that_is_not_a_plain_identifier_is_refused(bad: str):
    """The table is interpolated into DDL; there is no bind parameter for one."""
    connection = FakeConnection()
    result = load(destination(), RECORDS, table=bad,
                  resolve_secret=lambda ref: PASSWORD, connect=connector(connection))
    assert result.status == BLOCKED
    assert "plain Snowflake identifier" in result.detail
    assert connection.executed == []


def test_an_unknown_write_mode_is_refused_before_connecting():
    connection = FakeConnection()
    result = load(destination(), RECORDS, table=TABLE, mode="upsert",
                  resolve_secret=lambda ref: PASSWORD, connect=connector(connection))
    assert result.status == BLOCKED
    assert "unknown write mode" in result.detail
    assert connection.executed == []


def test_a_load_without_a_credential_reference_writes_nothing():
    """The side check this replaced.

    A source-side profile offered as a warehouse credential used to be the
    refusal here. A connection names its own reference now, so the mis-selection
    has no form to take; what remains is the honest gap — no reference, nothing
    sent.
    """
    calls: list[Any] = []

    def connect(**parameters: Any):
        calls.append(parameters)
        raise AssertionError("should not have been reached")

    result = load(destination(secret_ref=None), RECORDS, table=TABLE,
                  resolve_secret=lambda ref: "s3cret-value-long", connect=connect)

    assert result.status == BLOCKED
    assert result.rows_loaded == 0
    assert calls == []



def test_a_password_never_reaches_a_load_result():
    """The property that matters most, on the write path as well as the test path."""
    connection = FakeConnection(fail_on="INSERT")
    result = load(destination(), RECORDS, table=TABLE,
                  resolve_secret=lambda ref: PASSWORD, connect=connector(connection))

    assert result.status == FAILED
    assert PASSWORD not in result.detail
    assert "[REDACTED]" in result.detail
    assert PASSWORD not in repr(result.to_json())
    # The connection did get the password; it simply never comes back out.
    assert connection.opened_with["password"] == PASSWORD


def test_the_result_reports_what_the_driver_said_not_what_we_sent():
    """A partial write must not be reported as a whole one."""
    connection = FakeConnection()
    result = load(destination(), RECORDS, table=TABLE,
                  resolve_secret=lambda ref: PASSWORD, connect=connector(connection))
    assert result.rows_loaded == 2

    payload = result.to_json()
    assert payload["rows_offered"] == 2 and payload["rows_loaded"] == 2
    assert payload["loaded"] is True
    for absent in ("password", "secret", "credential"):
        assert absent not in payload


class SchemaRefusingConnection(FakeConnection):
    """A warehouse where the schema exists and the role cannot create schemas.

    An ordinary, working setup: USAGE on the schema, no CREATE SCHEMA on the
    database. Snowflake raises 003041 rather than passing, so IF NOT EXISTS does
    not cover it.
    """

    def cursor(self) -> FakeCursor:
        owner = self

        class Cursor(FakeCursor):
            def execute(self, sql: str, params: list | None = None) -> None:
                if sql.startswith("CREATE SCHEMA"):
                    owner.executed.append(sql)
                    raise RuntimeError(
                        "003041 (42710): Schema 'TEST' already exists, but current "
                        "role has no privileges on it")
                super().execute(sql, params)

        return Cursor(self)


def test_a_schema_that_cannot_be_created_does_not_fail_the_load():
    """The regression this guards against was introduced by the fix before it.

    Creating the schema is a convenience. A role with USAGE on an existing schema
    but no CREATE SCHEMA on the database is a normal setup, and failing there
    would break precisely the case that needed no help.
    """
    connection = SchemaRefusingConnection()
    result = load(destination(), RECORDS, table="DB.TEST.T",
                  resolve_secret=lambda ref: PASSWORD, connect=connector(connection))

    assert result.status == OK and result.rows_loaded == 2
    assert "the schema was not created" in result.detail
    # It tried, was refused, and carried on to the statements that matter.
    assert any(s.startswith("CREATE SCHEMA") for s in connection.executed)
    assert any(s.startswith("CREATE TABLE") for s in connection.executed)


def test_a_genuinely_absent_schema_still_fails_on_the_table():
    """Tolerating the schema refusal must not hide a real problem.

    When the schema truly is not there, the table statement fails next with the
    message that describes it, and that is the accurate one to show.
    """
    connection = SchemaRefusingConnection(fail_on="CREATE TABLE")
    result = load(destination(), RECORDS, table="DB.TEST.T",
                  resolve_secret=lambda ref: PASSWORD, connect=connector(connection))

    assert result.status == FAILED and result.rows_loaded == 0
    assert "CREATE TABLE" in result.detail
    # Both facts are reported: what failed, and that the schema step was refused.
    assert "the schema was not created" in result.detail
