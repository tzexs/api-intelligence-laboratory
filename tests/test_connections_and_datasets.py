"""The source side: a Connection holding credentials, and Datasets on it.

Five properties are asserted throughout, each because it would be easy to lose
and expensive to notice later.

**A credential has nowhere to live.** The connection model forbids a
secret-shaped field, the payload has none, and the preview resolves a password
once and registers it with the redactor before the driver exists.
:func:`test_a_password_never_reaches_a_preview_response` is the one that matters
most.

**The cap is ours.** 100 rows, whatever the query says — including when it says
``LIMIT 5000``.

**Types are declared, not inferred.** Column types come from the driver's
result metadata, so a column of nulls still has one.

**A dataset copies nothing.** It stores a query and a connection id, and neither
the account nor the credential reference appears in its file.

**Deleting a connection deletes its datasets**, and both the warning before
and the response after name them.
"""

from __future__ import annotations

from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from lab.connections import Connection
from lab.connections import registry as connections_mod
from lab.connections.snowflake import test_connection as run_connection_test
from lab.datasets import Dataset, normalised_sql
from lab.datasets import registry as datasets_mod
from lab.datasets.preview import (
    PREVIEW_LIMIT,
    describe,
    preview,
    session_setup_sql,
)
from lab.db.records import Records
from lab.warehouse.snowflake import BLOCKED, FAILED, OK, PROBE, UNSUPPORTED
from lab.workbench.app import create_app

SNOWFLAKE_CONFIG = {"account": "ab12345.eu-west-1", "user": "READER",
                    "warehouse": "COMPUTE_WH", "database": "RAW", "schema": "PUBLIC"}

QUERY = "SELECT C_CUSTKEY, C_NAME FROM CUSTOMER"


@pytest.fixture
def client(root: Path) -> TestClient:
    return TestClient(create_app(root))


# ---------------------------------------------------------------------------
# A fake driver, so every decision tree is exercised without a warehouse
# ---------------------------------------------------------------------------


class FakeMeta:
    """Shaped like the connector's ResultMetadata namedtuple."""

    def __init__(self, name: str, type_code: int, precision=None, scale=None,
                 is_nullable: bool = True) -> None:
        self.name, self.type_code = name, type_code
        self.precision, self.scale, self.is_nullable = precision, scale, is_nullable

    def __getitem__(self, index: int):
        return (self.name, self.type_code)[index]


DESCRIPTION = [
    FakeMeta("C_CUSTKEY", 0, precision=38, scale=0, is_nullable=False),
    FakeMeta("C_NAME", 2),
    FakeMeta("C_ACCTBAL", 0, precision=12, scale=2),
    FakeMeta("FETCHED_AT", 6),
    FakeMeta("NOTHING", 2),
]


class FakeCursor:
    def __init__(self, rows: list[tuple] | None = None, fail: str | None = None) -> None:
        self.executed: list[str] = []
        self.closed = False
        self.fail = fail
        self._rows = rows if rows is not None else []
        self.description = DESCRIPTION

    def execute(self, sql: str, *args: Any) -> None:
        self.executed.append(sql)
        # The session setup must never be the thing that fails a query: only the
        # person's own statement is allowed to raise here.
        if self.fail and not sql.startswith("ALTER SESSION"):
            raise RuntimeError(self.fail)

    def fetchone(self):
        return (1,)

    def fetchmany(self, size: int):
        taken, self._rows = self._rows[:size], self._rows[size:]
        return taken

    def close(self) -> None:
        self.closed = True


class FakeConnection:
    def __init__(self, rows: list[tuple] | None = None, fail: str | None = None) -> None:
        self.cursors: list[FakeCursor] = []
        self.closed = False
        self._rows, self._fail = rows, fail

    def cursor(self) -> FakeCursor:
        made = FakeCursor(list(self._rows) if self._rows is not None else [], self._fail)
        self.cursors.append(made)
        return made

    def close(self) -> None:
        self.closed = True


def connection(**overrides: Any) -> Connection:
    fields = {"id": "warehouse", "name": "Warehouse", "type": "snowflake",
              "config": dict(SNOWFLAKE_CONFIG),
              "secret_ref": "env:SNOWFLAKE_PASSWORD"}
    return Connection(**{**fields, **overrides})


def rows(count: int) -> list[tuple]:
    return [(n, f"Customer {n}", Decimal("10.25"), None, None) for n in range(count)]


def run_preview(rows_available: int = 5, **kwargs: Any):
    return preview(
        kwargs.pop("connection", None) or connection(),
        kwargs.pop("sql", QUERY),
        resolve_secret=kwargs.pop("resolve_secret", lambda ref: "s3cret-long-enough"),
        connect=kwargs.pop("connect", lambda **_: FakeConnection(rows(rows_available))),
        **kwargs,
    )


# ---------------------------------------------------------------------------
# The model: what a connection and a dataset may hold
# ---------------------------------------------------------------------------


def test_a_connection_has_nowhere_to_put_a_credential_value():
    """Structural. A hand-written file carrying a password fails at load.

    ``secret_ref`` is absent from this list on purpose: it is a reference, safe
    to commit and render, and it is now the connection's own field. What stays
    refused is every field a *value* could sit in.
    """
    for leaked in ("password", "secret", "token", "private_key", "auth_profile_id"):
        with pytest.raises(ValueError, match=leaked):
            Connection(**{"id": "x", "name": "X", leaked: "hunter2"})


def test_an_unknown_snowflake_config_key_is_refused():
    with pytest.raises(ValueError, match="unknown snowflake config key"):
        Connection(id="x", name="X", config={"account": "a", "password": "hunter2"})


def test_a_connection_that_tests_can_still_be_unable_to_run_a_query():
    """The one real difference from the destination side.

    ``SELECT 1`` needs no warehouse; a person's query does. Two predicates, so a
    half-configured connection is neither refused at save nor silently offered a
    preview that cannot work.
    """
    without = connection(config={"account": "a", "user": "u"})
    assert without.missing_config == ()
    assert without.ready_to_test is True
    assert without.missing_for_query == ("warehouse",)
    assert without.ready_to_query is False

    assert connection().ready_to_query is True


def test_a_dataset_stores_a_reference_and_a_query_and_nothing_else():
    dataset = Dataset(id="d", name="D", connection_id="warehouse", sql=QUERY)
    stored = dataset.model_dump()
    assert set(stored) == {"id", "name", "description", "connection_id", "sql",
                           "notes", "created_at", "updated_at"}
    for leaked in ("account", "user", "warehouse", "config", "auth_profile_id",
                   "secret_ref", "password"):
        assert leaked not in stored


@pytest.mark.parametrize("sql", [
    "SELECT 1;",
    "  select 1  ",
    "-- a comment\nSELECT 1",
    "/* block */ WITH x AS (SELECT 1) SELECT * FROM x",
])
def test_a_read_statement_is_accepted_however_it_is_written(sql: str):
    assert normalised_sql(sql)


@pytest.mark.parametrize(("sql", "expected"), [
    ("", "needs a query"),
    ("   ", "needs a query"),
    ("DELETE FROM CUSTOMER", "must start with"),
    ("INSERT INTO T VALUES (1)", "must start with"),
    ("SELECT 1; DROP TABLE T", "one statement"),
    ("-- only a comment", "must start with"),
])
def test_a_statement_that_is_not_one_read_is_refused(sql: str, expected: str):
    with pytest.raises(ValueError, match=expected):
        normalised_sql(sql)


def test_a_trailing_semicolon_is_a_habit_not_a_second_statement():
    """Stripped rather than refused; the one in the middle is what matters."""
    assert normalised_sql("SELECT 1 ;  ") == "SELECT 1"


# ---------------------------------------------------------------------------
# Connection testing
# ---------------------------------------------------------------------------


def test_a_successful_connection_test_runs_exactly_one_probe():
    seen: dict[str, Any] = {}
    session = FakeConnection()

    def connect(**parameters: Any) -> FakeConnection:
        seen.update(parameters)
        return session

    result = run_connection_test(
        connection(), resolve_secret=lambda ref: "s3cret-long-enough",
        connect=connect)

    assert result.status == OK and result.reached is True
    assert session.cursors[0].executed == [PROBE]
    assert session.cursors[0].closed and session.closed
    assert {k: seen[k] for k in SNOWFLAKE_CONFIG} == SNOWFLAKE_CONFIG
    assert seen["password"] == "s3cret-long-enough"


def test_a_connection_carries_its_own_reference_and_needs_no_profile():
    """The indirection that is gone.

    A connection used to name an AuthProfile, which named a secret_ref. The
    profile contributed one usable field and a category check that hid the
    credential people actually had — so the reference sits on the connection now,
    and there is no profile whose type or side could be the wrong one.
    """
    assert connection().secret_ref == "env:SNOWFLAKE_PASSWORD"
    assert "auth_profile_id" not in Connection.model_fields

    result = run_connection_test(
        connection(), resolve_secret=lambda ref: "s3cret-long-enough",
        connect=lambda **_: FakeConnection())
    assert result.status == OK
    assert result.to_json()["secret_ref"] == "env:SNOWFLAKE_PASSWORD"


def test_a_missing_driver_is_unsupported_not_failed():
    def connect(**_: Any):
        raise ImportError("No module named 'snowflake'")

    result = run_connection_test(
        connection(), resolve_secret=lambda ref: "s3cret-long-enough",
        connect=connect)

    assert result.status == UNSUPPORTED and result.reached is False
    assert "uv sync --extra snowflake" in result.detail


@pytest.mark.parametrize(("conn", "secret", "expected"), [
    (connection(secret_ref=None), "x" * 12, "no credential reference is set"),
    (connection(), None, "no value is available"),
    (connection(config={"user": "U"}), "x" * 12, "not configured yet: account"),
])
def test_every_reason_to_decline_blocks_without_sending_anything(
    conn: Connection, secret: str | None, expected: str
):
    calls: list[Any] = []

    def connect(**parameters: Any):
        calls.append(parameters)
        raise AssertionError("should not have been reached")

    result = run_connection_test(
        conn, resolve_secret=lambda ref: secret, connect=connect)

    assert result.status == BLOCKED and result.reached is False
    assert expected in result.detail
    assert calls == []


# ---------------------------------------------------------------------------
# Preview: the cap, the columns, the errors
# ---------------------------------------------------------------------------


def test_a_preview_shows_at_most_one_hundred_rows():
    result = run_preview(rows_available=5000)
    assert result.status == OK
    assert result.row_count == PREVIEW_LIMIT
    assert result.truncated is True
    assert "returns more" in result.detail


def test_a_query_with_a_bigger_limit_still_shows_one_hundred():
    """The cap is ours, not the SQL's. This is the whole point of not rewriting."""
    result = run_preview(rows_available=5000, sql="SELECT * FROM CUSTOMER LIMIT 5000")
    assert result.row_count == PREVIEW_LIMIT
    assert result.truncated is True


def test_a_short_result_is_reported_as_complete_not_truncated():
    result = run_preview(rows_available=37)
    assert result.row_count == 37
    assert result.truncated is False
    assert "the whole result" in result.detail


def test_the_query_reaches_snowflake_exactly_as_it_was_written():
    """No wrapping. A SQL error has to land on the line the person typed."""
    session = FakeConnection(rows(3))
    run_preview(connect=lambda **_: session, sql=QUERY)

    executed = session.cursors[0].executed
    assert executed[0].startswith("ALTER SESSION SET")
    assert executed[1] == QUERY
    assert len(executed) == 2


def test_the_session_is_bounded_and_tagged():
    """A timeout, because the row cap deliberately does not bound server work."""
    setup = session_setup_sql("customers")
    assert "STATEMENT_TIMEOUT_IN_SECONDS = 30" in setup
    assert "QUERY_TAG = 'forge-api:dataset-preview:customers'" in setup

    # A tag cannot close the quote it is interpolated into.
    assert "'" not in session_setup_sql("no'; DROP TABLE T --").split("QUERY_TAG = '")[1][:-1]


def test_columns_carry_the_type_snowflake_declared():
    """Declared, not inferred. A column of nulls still has a type."""
    result = run_preview(rows_available=3)
    by_name = {c["name"]: c for c in result.columns}

    assert by_name["C_CUSTKEY"]["type"] == "FIXED"
    assert by_name["C_NAME"]["type"] == "TEXT"
    assert by_name["FETCHED_AT"]["type"] == "TIMESTAMP_LTZ"
    # The all-null column is still TEXT, because the driver said so.
    assert by_name["NOTHING"]["type"] == "TEXT"

    # Precision and scale travel too: FIXED alone cannot tell an identifier from
    # a currency amount.
    assert (by_name["C_CUSTKEY"]["precision"], by_name["C_CUSTKEY"]["scale"]) == (38, 0)
    assert (by_name["C_ACCTBAL"]["precision"], by_name["C_ACCTBAL"]["scale"]) == (12, 2)


def test_a_driver_that_returns_plain_tuples_still_describes():
    """Older drivers hand back tuples rather than ResultMetadata."""
    class TupleCursor:
        description = [("ID", 0), ("NAME", 2)]

    assert [c["name"] for c in describe(TupleCursor())] == ["ID", "NAME"]
    assert [c["type"] for c in describe(TupleCursor())] == ["FIXED", "TEXT"]


def test_a_decimal_crosses_as_a_string_not_a_float():
    """A balance rendered through a float is a balance that can come back wrong."""
    result = run_preview(rows_available=1)
    assert result.rows[0][2] == "10.25"


def test_null_stays_null_and_is_not_flattened_into_empty_string():
    result = run_preview(rows_available=1)
    assert result.rows[0][3] is None
    assert result.rows[0][4] is None


def test_a_sql_error_is_failed_and_carries_snowflakes_own_message():
    result = run_preview(
        connect=lambda **_: FakeConnection([], fail="002003: SQL compilation error: "
                                                     "Object 'NAO_EXISTE' does not exist"))
    assert result.status == FAILED and result.ran is False
    assert "002003" in result.detail
    assert "does not exist" in result.detail


def test_a_password_never_reaches_a_preview_response():
    """The property this slice has to get right.

    A driver that quotes the password in its exception is a realistic failure,
    and exactly how a credential escapes into a log or a browser.
    """
    password = "hunter2-but-long-enough-to-redact"

    def connect(**_: Any):
        raise RuntimeError(f"250001: could not connect: password {password} rejected")

    result = run_preview(connect=connect, resolve_secret=lambda ref: password)

    assert result.status == FAILED
    assert password not in result.detail
    assert "[REDACTED]" in result.detail

    payload = result.to_json()
    assert password not in repr(payload)
    for key in ("password", "secret", "credential"):
        assert key not in payload
    assert payload["context"]["account"] == "ab12345.eu-west-1"


def test_a_preview_on_a_connection_with_no_warehouse_is_blocked_before_connecting():
    calls: list[Any] = []

    def connect(**parameters: Any):
        calls.append(parameters)
        raise AssertionError("should not have been reached")

    result = run_preview(connection=connection(config={"account": "a", "user": "u"}),
                         connect=connect)

    assert result.status == BLOCKED
    assert "warehouse" in result.detail
    assert calls == []


# ---------------------------------------------------------------------------
# Through the API
# ---------------------------------------------------------------------------


def make_connection(client: TestClient, **fields: Any) -> dict[str, Any]:
    payload = {"name": "Analytics", "type": "snowflake",
               "config": dict(SNOWFLAKE_CONFIG),
               "secret_ref": "env:SNOWFLAKE_PASSWORD", **fields}
    return client.post("/api/connections", json=payload).json()


def make_dataset(client: TestClient, connection_id: str, **fields: Any) -> dict[str, Any]:
    payload = {"name": "Customers", "connection_id": connection_id, "sql": QUERY,
               **fields}
    return client.post("/api/datasets", json=payload).json()


def test_a_connection_persists_its_configuration_and_no_credential(
    client: TestClient, root: Path
):
    created = make_connection(client)

    assert created["type"] == "snowflake"
    assert created["missing_config"] == []
    assert created["ready_to_query"] is True

    stored = connections_mod.load_connection(Records.local(root), created["id"])
    raw = stored.model_dump()
    assert raw["config"] == SNOWFLAKE_CONFIG
    assert raw["secret_ref"] == "env:SNOWFLAKE_PASSWORD"
    assert raw["direction"] == "source"
    # The reference is here and is meant to be. No value is, anywhere.
    for leaked in ("password", "secret", "token", "private_key"):
        assert leaked not in raw
        assert leaked not in raw["config"]
    # And no file: the row is the record (Proposal 0013).
    assert not (root / "connections").exists()


def test_a_connection_payload_has_no_field_a_secret_could_occupy(client: TestClient):
    for field in ("password", "secret", "secret_ref", "token"):
        response = client.post("/api/connections", json={
            "name": "Sneaky", "type": "snowflake",
            "config": {"account": "a", "user": "u", field: "hunter2"}})
        assert response.status_code == 400, field
        assert "unknown snowflake config key" in response.json()["error"]


def test_a_dataset_persists_a_reference_and_duplicates_nothing(
    client: TestClient, root: Path
):
    conn = make_connection(client)
    dataset = make_dataset(client, conn["id"])

    assert dataset["connection_id"] == conn["id"]
    assert dataset["connection"]["state"] == "ok"

    raw = datasets_mod.load_dataset(Records.local(root), dataset["id"]).model_dump()
    assert raw["connection_id"] == conn["id"]
    assert raw["sql"] == QUERY
    assert set(raw) == {"id", "name", "description", "connection_id", "sql",
                        "notes", "created_at", "updated_at"}
    for leaked in ("account", "user", "warehouse", "config", "auth_profile_id",
                   "secret_ref", "password"):
        assert leaked not in raw
    assert not (root / "datasets").exists()


def test_a_dataset_needs_a_connection_that_exists(client: TestClient):
    response = client.post("/api/datasets", json={
        "name": "Orphan", "connection_id": "nope", "sql": QUERY})
    assert response.status_code == 400
    assert "no connection 'nope'" in response.json()["error"]


def test_deleting_a_connection_deletes_its_datasets_and_names_them(
    client: TestClient, root: Path
):
    """The delete policy, decided by the owner (Proposal 0013 §5).

    It began as a refusal, became a dangling reference, and is a cascade now:
    a dataset is a query on a connection, and without one it is a note that
    would still be offered as a pipeline source. What the earlier rounds
    left behind is the saying of it — the connection lists its datasets
    before the click, and the response names what went.
    """
    conn = make_connection(client)
    make_dataset(client, conn["id"], name="Customers")
    make_dataset(client, conn["id"], name="Orders", sql="SELECT 1")
    assert client.get(f"/api/connections/{conn['id']}").json()["dataset_ids"] == [
        "customers", "orders",
    ]

    response = client.delete(f"/api/connections/{conn['id']}")
    assert response.status_code == 200
    assert sorted(d["name"] for d in response.json()["deleted_datasets"]) == [
        "Customers", "Orders",
    ]

    # The connection is gone, and so is everything that ran on it.
    records = Records.local(root)
    with pytest.raises(connections_mod.ConnectionError_, match="no connection"):
        connections_mod.load_connection(records, conn["id"])
    assert datasets_mod.load_datasets(records).datasets == ()
    for dataset_id in ("customers", "orders"):
        assert client.get(f"/api/datasets/{dataset_id}").status_code == 400


def test_a_connection_with_no_datasets_deletes_cleanly(client: TestClient, root: Path):
    conn = make_connection(client)
    response = client.delete(f"/api/connections/{conn['id']}")
    assert response.status_code == 200
    with pytest.raises(connections_mod.ConnectionError_, match="no connection"):
        connections_mod.load_connection(Records.local(root), conn["id"])


def test_a_delete_with_no_datasets_takes_nothing_else(client: TestClient):
    conn = make_connection(client)
    assert client.delete(f"/api/connections/{conn['id']}").json()["deleted_datasets"] == []


def test_a_connection_deleted_behind_the_interface_takes_its_datasets_too(
    client: TestClient, root: Path
):
    """The cascade is the database's, so it holds whichever door the delete came through."""
    conn = make_connection(client)
    dataset = make_dataset(client, conn["id"])

    connections_mod.delete_connection(Records.local(root), conn["id"])

    assert client.get(f"/api/datasets/{dataset['id']}").status_code == 400
    assert client.get("/api/datasets").json()["datasets"] == []


def test_creating_or_editing_a_connection_contacts_nothing(client: TestClient):
    """No outbound call happens as a side effect of configuration."""
    created = make_connection(client, secret_ref=None)
    assert created["ready_to_test"] is False  # no credential named yet

    # The only paths that can connect are the explicit ones, and with no
    # credential they refuse before sending.
    result = client.post(f"/api/connections/{created['id']}/test").json()
    assert result["status"] == BLOCKED
    assert result["reached"] is False


def test_no_connection_response_can_carry_a_credential(client: TestClient):
    created = make_connection(client)

    for body in (
        client.get("/api/connections").json(),
        client.get(f"/api/connections/{created['id']}").json(),
    ):
        rendered = repr(body)
        assert "SNOWFLAKE_PASSWORD" in rendered  # the reference is fine to show
        # A *key* named password, in either rendering, or the value itself. The
        # word may appear as a label -- the warehouse catalog says what kind of
        # secret a reference points at -- and that is not a leak.
        for leaked in ("hunter2", "password\":", "'password':"):
            assert leaked not in rendered


def test_the_interface_is_told_what_a_connection_needs(client: TestClient):
    listing = client.get("/api/connections").json()
    assert listing["snowflake_query_required"] == ["warehouse"]
    assert listing["directions"] == ["api", "destination", "source"]
    # No profile vocabulary is offered any more, because none is consulted.
    assert "usable_profile_types" not in listing


def test_a_dataset_picker_asks_only_for_sources(client: TestClient):
    """A query reads, so a destination is not a candidate to run it on."""
    make_connection(client, name="Reader", direction="source")
    make_connection(client, name="Writer", direction="destination")

    both = client.get("/api/connections").json()["connections"]
    sources = client.get("/api/connections?direction=source").json()["connections"]

    assert {c["name"] for c in both} == {"Reader", "Writer"}
    assert [c["name"] for c in sources] == ["Reader"]


def test_a_draft_preview_refuses_a_write_before_reaching_a_warehouse(
    client: TestClient
):
    """Step three happens before saving, and the same rule applies to it."""
    conn = make_connection(client)

    response = client.post("/api/datasets/preview", json={
        "connection_id": conn["id"], "sql": "DELETE FROM CUSTOMER"})
    assert response.status_code == 400
    assert "must start with" in response.json()["error"]


def test_draft_routes_are_not_read_as_ids(client: TestClient):
    """`/connections/test` and `/datasets/preview` must not resolve as entities."""
    assert client.post("/api/connections/test", json={
        "name": "Draft", "type": "snowflake",
        "config": dict(SNOWFLAKE_CONFIG)}).status_code == 200

    conn = make_connection(client)
    assert client.post("/api/datasets/preview", json={
        "connection_id": conn["id"], "sql": QUERY}).status_code == 200


def test_the_registry_round_trips_a_connection_and_a_dataset(root: Path):
    """Directly, without the service, so persistence is pinned on its own."""
    records = Records.local(root)
    connections_mod.create_connection(records, Connection(
        id="pending", name="Analytics", config=dict(SNOWFLAKE_CONFIG),
        secret_ref="env:SNOWFLAKE_PASSWORD"))
    datasets_mod.create_dataset(records, Dataset(
        id="pending", name="Customers", connection_id="analytics", sql=QUERY))

    stored = connections_mod.load_connection(records, "analytics")
    assert stored.config == SNOWFLAKE_CONFIG

    on_it = datasets_mod.datasets_on_connection(records, "analytics")
    assert [d.id for d in on_it] == ["customers"]
    assert datasets_mod.datasets_on_connection(records, "other") == ()


def test_a_duplicate_connection_name_is_refused_rather_than_suffixed(root: Path):
    """A silent `-2` would produce a second credential somebody thinks they edited."""
    records = Records.local(root)
    connections_mod.create_connection(records, Connection(
        id="pending", name="Analytics", config=dict(SNOWFLAKE_CONFIG)))
    with pytest.raises(connections_mod.ConnectionError_, match="already exists"):
        connections_mod.create_connection(records, Connection(
            id="pending", name="Analytics", config=dict(SNOWFLAKE_CONFIG)))


@pytest.mark.parametrize("bad", ["../escape", "a/b", "..", ""])
def test_an_id_that_is_not_a_slug_is_refused_before_any_query(root: Path, bad: str):
    """A key is not a path any more, but an export is, and one rule beats two."""
    records = Records.local(root)
    with pytest.raises(connections_mod.ConnectionError_, match="invalid connection id"):
        connections_mod.load_connection(records, bad)
    with pytest.raises(datasets_mod.DatasetError, match="invalid dataset id"):
        datasets_mod.load_dataset(records, bad)


def test_a_connection_names_its_own_credential_whichever_way_it_points(
    client: TestClient
):
    """What the AuthProfile detour used to cost.

    A workspace whose only Snowflake credential was declared for the destination
    side had no profile to offer a source connection at all — the credential was
    there and hidden by a category. Both directions now name the same reference
    directly, and neither can hide it from the other.
    """
    reader = make_connection(client, name="Reader", direction="source")
    writer = make_connection(client, name="Writer", direction="destination")

    for c in (reader, writer):
        assert c["secret_ref"] == "env:SNOWFLAKE_PASSWORD"
        assert c["auth"]["state"] == "ok"
        assert c["ready_to_test"] is True

    # And no profile was created or consulted to get there: there is no such
    # thing to create (Proposal 0018 stage 5), and the route is gone with it.
    assert client.get("/api/profiles").status_code == 404


def test_the_home_screen_reads_a_workspace_of_connections(client: TestClient):
    """The screen that surveys everything, over the merged model.

    Regression: this went on asking a connection for `auth_profile_id` after the
    field was removed, so `/api/home` — the landing screen — returned 500 while
    every other test passed. Nothing had exercised home with a connection in the
    workspace.
    """
    make_connection(client, name="Ready One")
    make_connection(client, name="No Credential", secret_ref=None)
    make_connection(client, name="Half Configured",
                    config={"account": "a"}, secret_ref="env:SNOWFLAKE_PASSWORD")

    home = client.get("/api/home")
    assert home.status_code == 200

    titles = [item["title"] for item in home.json()["attention"]]
    assert "Half Configured is not configured" in titles
    assert "No Credential has no credential" in titles
    assert not any(t.startswith("Ready One") for t in titles)
