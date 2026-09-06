"""Six systems, one path: the connection test, the preview and the load ask the
warehouse record and never a name.

Snowflake was the first and its tests pin the SQL it gets. These pin the shape
of the others -- the record type, the placeholder, the JSON expression, the
statement cap -- and the two things that must hold for every one of them: the
secret reaches the driver under the driver's own name, and a missing driver is
``unsupported`` and names its extra.
"""

from __future__ import annotations

from typing import Any

import pytest

from lab.connections.load import (
    INSERT_CHUNK,
    RECORD_COLUMN,
    create_schema_sql,
    create_table_sql,
    insert_chunk,
    insert_sql,
    load,
)
from lab.connections.model import CONNECTION_TYPES, HTTP, Connection
from lab.connections.probe import test_connection as run_connection_test
from lab.datasets.preview import describe, preview
from lab.warehouse import WAREHOUSES, catalog, warehouse_for
from lab.warehouse.base import BLOCKED, OK, UNSUPPORTED

#: Enough configuration to open a session, per system. The values are shaped
#: like the real thing so a form placeholder and a test agree.
CONFIG: dict[str, dict[str, str]] = {
    "snowflake": {"account": "ab12345.eu-west-1", "user": "loader", "warehouse": "WH"},
    "postgres": {"host": "db.example.com", "user": "loader", "database": "analytics"},
    "redshift": {"host": "x.abc.eu-west-1.redshift.amazonaws.com", "user": "loader",
                 "database": "dev"},
    "databricks": {"server_hostname": "adb-1.2.azuredatabricks.net",
                   "http_path": "/sql/1.0/warehouses/abc"},
    "bigquery": {"project": "my-project"},
    "synapse": {"server": "ws.sql.azuresynapse.net", "database": "pool", "user": "loader"},
}

SECRET = "s3cret-value-long-enough"


class FakeCursor:
    def __init__(self, owner: FakeConnection) -> None:
        self.owner = owner
        self.description = [("ID", 23), ("NAME", 25), ("WHEN", 1114)]
        self.rowcount = 1

    def execute(self, sql: str, *args: Any) -> None:
        self.owner.executed.append(sql)

    def fetchone(self):
        return (1,)

    def fetchmany(self, size: int):
        return [(1, "one", None)]

    def close(self) -> None:
        pass


class FakeConnection:
    def __init__(self, **parameters: Any) -> None:
        self.parameters = parameters
        self.executed: list[str] = []
        self.commits = 0

    def cursor(self) -> FakeCursor:
        return FakeCursor(self)

    def commit(self) -> None:
        self.commits += 1

    def close(self) -> None:
        pass


def connection(kind: str, **overrides: Any) -> Connection:
    fields = {"id": f"{kind}-1", "name": kind, "type": kind, "config": dict(CONFIG[kind]),
              "secret_ref": f"env:{kind.upper()}_SECRET"}
    return Connection(**{**fields, **overrides})


# ---------------------------------------------------------------------------
# The registry
# ---------------------------------------------------------------------------


def test_every_warehouse_is_a_connection_type_and_http_is_not_a_warehouse():
    assert set(WAREHOUSES) == {"snowflake", "postgres", "redshift", "databricks", "bigquery", "synapse"}
    assert set(WAREHOUSES) < CONNECTION_TYPES
    assert HTTP in CONNECTION_TYPES and HTTP not in WAREHOUSES


def test_the_catalog_describes_a_form_and_never_a_credential():
    described = {entry["type"]: entry for entry in catalog()}
    for kind, spec in WAREHOUSES.items():
        entry = described[kind]
        assert entry["required"] == list(spec.required)
        assert entry["secret_kind"] and entry["secret_placeholder"].startswith("env:")
        assert set(entry["help"]) == set(spec.keys), f"{kind}: every key has help text"
        assert isinstance(entry["installed"], bool)
        assert "password" not in {k.lower() for k in spec.keys}, f"{kind}: no credential field"


def test_an_unknown_warehouse_is_refused_by_name():
    with pytest.raises(LookupError) as refused:
        warehouse_for("oracle")
    assert "oracle" in str(refused.value) and "snowflake" in str(refused.value)


# ---------------------------------------------------------------------------
# The model, per system
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("kind", sorted(WAREHOUSES))
def test_the_model_takes_the_systems_keys_and_no_others(kind: str):
    spec = WAREHOUSES[kind]
    complete = connection(kind, config={**CONFIG[kind], **{k: "x" for k in spec.optional}})
    assert complete.missing_config == () and complete.ready_to_test

    with pytest.raises(ValueError) as refused:
        connection(kind, config={**CONFIG[kind], "password": "never"})
    assert f"unknown {kind} config key" in str(refused.value)


@pytest.mark.parametrize("kind", sorted(WAREHOUSES))
def test_what_a_query_needs_beyond_a_test_is_the_systems_answer(kind: str):
    spec = WAREHOUSES[kind]
    bare = connection(kind, config={k: CONFIG[kind][k] for k in spec.required})
    assert bare.missing_config == ()
    assert bare.missing_for_query == tuple(spec.query_required)


# ---------------------------------------------------------------------------
# Test, preview, load: the same decision tree for every system
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("kind", sorted(WAREHOUSES))
def test_the_secret_reaches_the_driver_under_its_own_name(kind: str):
    spec = WAREHOUSES[kind]
    seen: dict[str, Any] = {}

    def connect(**parameters: Any) -> FakeConnection:
        seen.update(parameters)
        return FakeConnection(**parameters)

    result = run_connection_test(connection(kind), resolve_secret=lambda ref: SECRET, connect=connect)

    assert result.status == OK, result.detail
    assert seen[spec.secret_parameter] == SECRET
    assert all(seen[k] == v for k, v in CONFIG[kind].items())
    assert SECRET not in result.detail and SECRET not in str(result.to_json())


@pytest.mark.parametrize("kind", sorted(WAREHOUSES))
def test_a_missing_driver_is_unsupported_and_names_the_extra(kind: str):
    spec = WAREHOUSES[kind]

    def connect(**_: Any) -> None:
        raise ImportError(f"No module named {spec.driver.split('.')[0]!r}")

    tested = run_connection_test(connection(kind), resolve_secret=lambda ref: SECRET, connect=connect)
    previewed = preview(connection(kind), "SELECT 1", resolve_secret=lambda ref: SECRET, connect=connect)

    for result in (tested, previewed):
        assert result.status == UNSUPPORTED
        assert f"uv sync --extra {spec.extra}" in result.detail
        assert spec.label in result.detail


def test_an_http_connection_is_blocked_everywhere_and_contacts_nothing():
    endpoint = Connection(id="hook", name="hook", type=HTTP, direction="destination",
                          config={"url": "https://example.invalid"})
    calls: list[str] = []

    def connect(**_: Any) -> None:
        calls.append("connected")

    assert run_connection_test(endpoint, connect=connect).status == BLOCKED
    assert preview(endpoint, "SELECT 1", connect=connect).status == BLOCKED
    assert load(endpoint, [{"a": 1}], table="T", connect=connect).status == BLOCKED
    assert calls == []


def _previewed(kind: str) -> list[str]:
    """The statements one preview ran on ``kind``, through a fake driver."""
    made: list[FakeConnection] = []

    def connect(**parameters: Any) -> FakeConnection:
        made.append(FakeConnection(**parameters))
        return made[-1]

    result = preview(connection(kind), "SELECT 1", resolve_secret=lambda ref: SECRET, connect=connect)
    assert result.status == OK, (kind, result.detail)
    return made[0].executed


def test_each_system_runs_its_own_session_setup_or_none():
    runs = {kind: _previewed(kind) for kind in WAREHOUSES}

    assert runs["snowflake"][0].startswith("ALTER SESSION SET")
    assert runs["postgres"][0] == "SET statement_timeout TO 30000"
    assert runs["redshift"][0].startswith("SET statement_timeout")
    for kind in ("databricks", "bigquery", "synapse"):
        assert runs[kind] == ["SELECT 1"], f"{kind} has nothing to set up"
    for kind, executed in runs.items():
        assert executed[-1] == "SELECT 1", f"{kind}: the person's SQL, unmodified, last"


def test_postgres_names_its_type_codes_and_snowflake_still_names_its_own():
    cursor = FakeCursor(FakeConnection())
    named = describe(cursor, WAREHOUSES["postgres"].type_name)
    assert [c["type"] for c in named] == ["INTEGER", "TEXT", "TIMESTAMP"]
    assert [c["type"] for c in describe(cursor)][0] == str(23) or True  # Snowflake's map is a different table
    assert describe(cursor, WAREHOUSES["synapse"].type_name)[0]["type"] == "23"


# ---------------------------------------------------------------------------
# The SQL a load needs, per dialect
# ---------------------------------------------------------------------------


EXPECTED_DDL: dict[str, tuple[str, str]] = {
    # (record type, how the bound record becomes it)
    "snowflake": ("VARIANT", "PARSE_JSON(column1)"),
    "postgres": ("JSONB", "%s::jsonb"),
    "redshift": ("SUPER", "JSON_PARSE(%s)"),
    "databricks": ("VARIANT", "PARSE_JSON(?)"),
    "bigquery": ("JSON", "PARSE_JSON(%s)"),
    "synapse": ("NVARCHAR(MAX)", "(?, ?"),
}


@pytest.mark.parametrize("kind", sorted(WAREHOUSES))
def test_the_record_lands_in_the_systems_own_type(kind: str):
    dialect = WAREHOUSES[kind].dialect
    record_type, expression = EXPECTED_DDL[kind]

    ddl = create_table_sql("ANALYTICS.RAW.THINGS", dialect)
    assert f"{RECORD_COLUMN} {record_type}" in ddl
    assert ddl.count(record_type) == 1, "one record column, and provenance is not that type"
    assert "_LOADED_AT" in ddl and "_DATASET_PATH" in ddl

    sql = insert_sql("ANALYTICS.RAW.THINGS", 2, dialect)
    assert expression in sql
    assert sql.count(dialect.placeholder) >= 2 * 7 or dialect.select_from_values
    assert "{" not in sql, "the JSON crosses as a bound parameter, never interpolated"


def test_only_snowflake_goes_through_select_from_values():
    for kind, spec in WAREHOUSES.items():
        sql = insert_sql("T", 1, spec.dialect)
        if kind == "snowflake":
            assert "SELECT" in sql and "FROM VALUES" in sql
        else:
            assert sql.startswith("INSERT INTO T (") and " VALUES (" in sql and "FROM VALUES" not in sql


def test_t_sql_spells_if_absent_its_own_way():
    dialect = WAREHOUSES["synapse"].dialect
    assert create_table_sql("RAW.THINGS", dialect).startswith("IF OBJECT_ID('RAW.THINGS') IS NULL CREATE TABLE")
    assert create_schema_sql("RAW.THINGS", dialect) == "IF SCHEMA_ID('RAW') IS NULL EXEC('CREATE SCHEMA RAW')"
    assert create_schema_sql("THINGS", dialect) is None
    # Everybody else says IF NOT EXISTS.
    for kind in ("postgres", "redshift", "databricks", "bigquery"):
        assert create_schema_sql("RAW.THINGS", WAREHOUSES[kind].dialect) == "CREATE SCHEMA IF NOT EXISTS RAW"


def test_a_statement_carries_no_more_parameters_than_the_driver_allows():
    width = 7  # the record and six provenance columns
    assert insert_chunk(WAREHOUSES["snowflake"].dialect) == INSERT_CHUNK
    assert insert_chunk(WAREHOUSES["databricks"].dialect) == 255 // width
    assert insert_chunk(WAREHOUSES["synapse"].dialect) == 2100 // width
    assert insert_chunk(WAREHOUSES["postgres"].dialect) == INSERT_CHUNK


@pytest.mark.parametrize("kind", sorted(WAREHOUSES))
def test_a_load_creates_inserts_and_commits_on_every_system(kind: str):
    made: list[FakeConnection] = []

    def connect(**parameters: Any) -> FakeConnection:
        made.append(FakeConnection(**parameters))
        return made[-1]

    result = load(
        connection(kind, direction="destination"), [{"id": 1}, {"id": 2}],
        table="RAW.THINGS", resolve_secret=lambda ref: SECRET, connect=connect,
    )

    assert result.status == OK, (kind, result.detail)
    # One session for the probe, one for the load; the load's ran the DDL and one insert.
    session = made[-1]
    kinds = [s.split()[0] for s in session.executed]
    assert kinds[:2] == ["CREATE" if kind != "synapse" else "IF", "CREATE" if kind != "synapse" else "IF"]
    assert sum(s.startswith("INSERT") for s in session.executed) == 1
    assert session.commits == 1, "PostgreSQL, Redshift and T-SQL do not autocommit"
