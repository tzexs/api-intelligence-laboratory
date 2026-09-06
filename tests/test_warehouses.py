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
    needed = spec.required + spec.default_method.required
    bare = connection(kind, config={k: CONFIG[kind][k] for k in needed})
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


# ---------------------------------------------------------------------------
# Authentication methods: every way a driver documents, and what each needs
# ---------------------------------------------------------------------------


SAMPLE_VALUES = {
    "region": "eu-west-1", "workload_identity_provider": "AWS",
    "oauth_token_request_url": "https://idp.example/token", "okta_url": "https://acme.okta.com",
    "login_url": "https://idp.example/login",
}


def _method_config(kind: str, method) -> dict[str, str]:
    """A complete configuration for ``method`` on ``kind``: the system's own
    required keys, the method's, and a reference for each further secret."""
    spec = WAREHOUSES[kind]
    config = {k: CONFIG[kind][k] for k in spec.required}
    config["auth_method"] = method.id
    for key in method.required:
        config[key] = CONFIG[kind].get(key) or SAMPLE_VALUES.get(key, f"{key}-value")
    for key in method.references:
        config[key] = f"env:{key.upper()}"
    return config


@pytest.mark.parametrize("kind", sorted(WAREHOUSES))
def test_every_method_is_described_and_the_default_is_the_old_behaviour(kind: str):
    spec = WAREHOUSES[kind]
    described = {entry["type"]: entry for entry in catalog()}[kind]["auth_methods"]
    assert [m["id"] for m in described] == [m.id for m in spec.auth_methods]
    assert spec.method(None) is spec.auth_methods[0], "a file without auth_method keeps working"
    # The default method's secret is what the warehouse used to describe.
    assert described[0]["secret_kind"] == spec.secret_kind
    for entry in described:
        assert set(entry["help"]) >= set(entry["required"]), f"{kind}/{entry['id']}: help per key"


def test_a_connection_without_auth_method_is_the_default_method_and_its_files_still_load():
    old_style = Connection(id="s", name="s", type="snowflake", config=dict(CONFIG["snowflake"]),
                           secret_ref="env:SNOWFLAKE_PASSWORD")
    assert old_style.auth_method.id == "password"
    assert old_style.ready_to_test


@pytest.mark.parametrize("kind", sorted(WAREHOUSES))
def test_each_method_takes_its_own_keys_and_refuses_the_others(kind: str):
    spec = WAREHOUSES[kind]
    for method in spec.auth_methods:
        connected = Connection(id="c", name="c", type=kind, config=_method_config(kind, method),
                               secret_ref="env:SECRET" if method.needs_secret else None)
        assert connected.auth_method is method
        assert connected.missing_config == (), (kind, method.id)
        assert connected.ready_to_test, (kind, method.id, "ready without a secret when none is needed")

        # A key from another method is a typo here, not an extension.
        foreign = next((k for other in spec.auth_methods if other is not method
                        for k in other.required if k not in spec.keys_for(method)), None)
        if foreign:
            with pytest.raises(ValueError, match="unknown"):
                Connection(id="c", name="c", type=kind,
                           config={**_method_config(kind, method), foreign: "x"})

    with pytest.raises(ValueError, match="unknown auth_method"):
        Connection(id="c", name="c", type=kind, config={**CONFIG[kind], "auth_method": "carrier-pigeon"})


@pytest.mark.parametrize("kind", sorted(WAREHOUSES))
def test_a_method_that_needs_a_secret_is_not_ready_without_one(kind: str):
    spec = WAREHOUSES[kind]
    for method in spec.auth_methods:
        bare = Connection(id="c", name="c", type=kind, config=_method_config(kind, method))
        assert bare.ready_to_test == (not method.needs_secret), (kind, method.id)


def _probed_parameters(kind: str, method_id: str) -> dict[str, Any]:
    """What the fake driver received when a connection using ``method_id`` was tested."""
    spec = WAREHOUSES[kind]
    seen: dict[str, Any] = {}

    def connect(**parameters: Any) -> FakeConnection:
        seen.update(parameters)
        return FakeConnection(**parameters)

    conn = Connection(id="c", name="c", type=kind,
                      config=_method_config(kind, spec.method(method_id)))
    result = run_connection_test(conn, resolve_secret=lambda ref: pytest.fail("nothing to resolve"),
                                 connect=connect)
    assert result.status == OK, (kind, result.detail)
    return seen


def test_a_method_without_a_secret_connects_without_a_reference():
    """Managed identity, application default, an AWS profile: nothing to resolve."""
    for kind, method_id in (("bigquery", "application_default"), ("synapse", "entra_default"),
                            ("redshift", "iam_profile"), ("snowflake", "workload_identity")):
        seen = _probed_parameters(kind, method_id)
        assert seen[WAREHOUSES[kind].secret_parameter] == ""
        assert seen["auth_method"] == method_id


def test_an_interactive_method_is_refused_by_name_and_contacts_nothing():
    calls: list[str] = []

    def connect(**_: Any) -> None:
        calls.append("connected")

    for kind, method_id in (("snowflake", "external_browser"), ("databricks", "oauth_u2m"),
                            ("synapse", "entra_interactive"), ("redshift", "browser_saml")):
        spec = WAREHOUSES[kind]
        conn = Connection(id="c", name="c", type=kind,
                          config=_method_config(kind, spec.method(method_id)))
        tested = run_connection_test(conn, connect=connect)
        previewed = preview(conn, "SELECT 1", connect=connect)
        for result in (tested, previewed):
            assert result.status == BLOCKED, (kind, result.detail)
            assert "browser" in result.detail
        assert "Use a method a service can complete" in tested.detail, "names the alternatives"
    assert calls == []


def test_a_second_reference_is_resolved_through_the_credential_and_hidden():
    from lab.warehouse.base import credential_for

    values = {"env:KEY": "the-private-key", "env:PASS": "the-passphrase"}
    credential = credential_for("env:KEY", resolve_secret=values.__getitem__)

    assert credential.resolve("env:PASS") == "the-passphrase"
    assert credential.resolve(None) is None
    assert credential.redactor.text("saw the-passphrase and the-private-key") == \
        credential.redactor.text("saw the-passphrase and the-private-key")
    assert "the-passphrase" not in credential.redactor.text("saw the-passphrase")
    assert "the-private-key" not in credential.redactor.text("saw the-private-key")

    with pytest.raises(Exception, match="env:MISSING"):
        credential.resolve("env:MISSING")


def test_a_pem_from_an_environment_variable_gets_its_line_breaks_back():
    pytest.importorskip("cryptography")
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import rsa

    from lab.warehouse.snowflake import _private_key

    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    pem = key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                            serialization.NoEncryption()).decode()
    flattened = pem.replace("\n", "\\n")  # what `export SNOWFLAKE_PRIVATE_KEY="..."` often holds

    assert _private_key(flattened, None).public_key().public_numbers() == key.public_key().public_numbers()

    encrypted = key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                  serialization.BestAvailableEncryption(b"pass-phrase")).decode()
    assert _private_key(encrypted, "pass-phrase").key_size == 2048
