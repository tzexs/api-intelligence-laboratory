"""A typed password: held by Forge API, sealed, and never a field on anything.

Proposal 0018 §3.4 changed a promise this repository had made everywhere --
that no field a credential value could occupy exists -- into a narrower one
that is still worth most of what the first bought: a typed password is sealed
with a key that lives elsewhere, held in a row that goes with its connection,
named by reference like every other credential, never rendered, never
exported, and opened once, behind the redactor, on the path that connects.

Every test here is about one of those clauses, because each is a boundary the
product would fail quietly without. The one that matters most is
:func:`test_a_held_password_reaches_the_driver_once_and_is_redacted`: the real
resolver, the real provider, the real row, and a driver that quotes the
password in its exception -- which is exactly how a credential escapes.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError
from sqlalchemy import inspect

from lab.connections import Connection
from lab.connections import registry as connections_mod
from lab.db.engine import engine_for
from lab.db.migrate import upgrade
from lab.db.records import Records
from lab.runtime.secrets import SecretStatus, SecretUnavailable, default_resolver
from lab.secrets import catalog as secret_catalog
from lab.secrets import held
from lab.warehouse.snowflake import FAILED, OK
from lab.workbench import service as service_mod
from lab.workbench.app import create_app

KEY = "a-long-random-string-nobody-remembers-0123456789abcdef"
PASSWORD = "hunter2-but-long-enough-to-redact"
SNOWFLAKE_CONFIG = {"account": "ab12345.eu-west-1", "user": "READER",
                    "warehouse": "COMPUTE_WH", "database": "RAW", "schema": "PUBLIC"}


@pytest.fixture
def key(monkeypatch: pytest.MonkeyPatch) -> str:
    """The key, where the default reference looks for it."""
    monkeypatch.delenv(held.KEY_REF_VARIABLE, raising=False)
    monkeypatch.setenv("LAB_HELD_SECRET_KEY", KEY)
    return KEY


@pytest.fixture
def client(root: Path) -> TestClient:
    return TestClient(create_app(root))


def make_connection(client: TestClient, **fields: Any) -> dict[str, Any]:
    payload = {"name": "Analytics", "type": "snowflake",
               "config": dict(SNOWFLAKE_CONFIG), "password": PASSWORD, **fields}
    response = client.post("/api/connections", json=payload)
    assert response.status_code == 200, response.text
    return response.json()


class FakeCursor:
    def execute(self, sql: str, *args: Any) -> None:
        pass

    def fetchone(self) -> tuple:
        return (1,)

    def close(self) -> None:
        pass


class FakeSession:
    def cursor(self) -> FakeCursor:
        return FakeCursor()

    def close(self) -> None:
        pass


def probe_through(monkeypatch: pytest.MonkeyPatch, connect: Any) -> None:
    """Route the service's probe through a fake driver, everything else real."""
    original = service_mod.connection_probe.test_connection

    def wrapped(connection: Connection, **kwargs: Any):
        return original(connection, connect=connect, **kwargs)

    monkeypatch.setattr(service_mod.connection_probe, "test_connection", wrapped)


# ---------------------------------------------------------------------------
# Sealing
# ---------------------------------------------------------------------------


def test_seal_and_unseal_round_trip_under_the_key(key: str):
    sealed = held.seal(PASSWORD)
    assert PASSWORD not in sealed.ciphertext
    assert sealed.key_ref == "env:LAB_HELD_SECRET_KEY"
    assert held.unseal(sealed.ciphertext) == PASSWORD


def test_a_different_key_does_not_open_it(key: str, monkeypatch: pytest.MonkeyPatch):
    """A rotated key is a state to name, not a wrong password to report."""
    sealed = held.seal(PASSWORD)
    monkeypatch.setenv("LAB_HELD_SECRET_KEY", "another-key-entirely-0123456789abcdef")
    with pytest.raises(held.HeldSecretError) as refused:
        held.unseal(sealed.ciphertext)
    assert "env:LAB_HELD_SECRET_KEY" in str(refused.value)
    assert PASSWORD not in str(refused.value)


def test_a_short_password_is_refused_before_the_key_is_touched(monkeypatch: pytest.MonkeyPatch):
    """The redactor cannot mask it, so it must never be held. No key needed to say so."""
    monkeypatch.delenv("LAB_HELD_SECRET_KEY", raising=False)
    with pytest.raises(held.HeldSecretError, match="at least 8"):
        held.seal("short")


def test_without_a_key_sealing_is_refused_and_names_the_reference(
    monkeypatch: pytest.MonkeyPatch,
):
    """The enterprise setting, with no setting: no key, no typed passwords."""
    monkeypatch.delenv(held.KEY_REF_VARIABLE, raising=False)
    monkeypatch.delenv("LAB_HELD_SECRET_KEY", raising=False)
    with pytest.raises(held.HeldSecretError) as refused:
        held.seal(PASSWORD)
    assert "env:LAB_HELD_SECRET_KEY" in str(refused.value)
    assert held.KEY_REF_VARIABLE in str(refused.value)


def test_the_key_cannot_itself_be_held(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv(held.KEY_REF_VARIABLE, "held:connection/anything")
    with pytest.raises(held.HeldSecretError, match="cannot itself be held"):
        held.key_reference()
    assert held.key_state().status is SecretStatus.UNRESOLVED


# ---------------------------------------------------------------------------
# Through the API: a row, a reference, and never a value
# ---------------------------------------------------------------------------


def test_a_typed_password_becomes_a_reference_and_never_a_field(
    client: TestClient, key: str, root: Path
):
    created = make_connection(client)

    assert created["secret_ref"] == "held:connection/analytics"
    assert created["password_held"] is True
    assert created["auth"]["credential"]["status"] == "present"
    assert created["ready_to_test"] is True
    assert PASSWORD not in client.get("/api/connections").text
    assert PASSWORD not in client.get("/api/connections/analytics").text

    records = Records.local(root)
    assert held.count(records) == 1
    stored = connections_mod.load_connection(records, "analytics")
    assert stored.secret_ref == "held:connection/analytics"
    exported = connections_mod.dump_connection(stored)
    assert "held:connection/analytics" in exported
    assert PASSWORD not in exported


def test_the_connection_model_still_has_no_field_for_a_value():
    """Structural: the promise every model makes survives the feature."""
    assert "password" not in Connection.model_fields
    with pytest.raises(ValidationError):
        Connection(id="x", name="x", config=dict(SNOWFLAKE_CONFIG), password=PASSWORD)


def test_a_held_password_reaches_the_driver_once_and_is_redacted(
    client: TestClient, key: str, monkeypatch: pytest.MonkeyPatch
):
    """The property this stage has to get right, through the real path.

    The saved connection names ``held:connection/analytics``; the probe asks
    the default resolver; the resolver asks the held provider; the provider
    opens the row under the key. The driver then quotes the password in its
    exception, which is how a credential escapes into a browser -- and it must
    not.
    """
    seen: dict[str, Any] = {}

    def connect(**parameters: Any):
        seen.update(parameters)
        raise RuntimeError(f"250001: could not connect: password {PASSWORD} rejected")

    probe_through(monkeypatch, connect)
    make_connection(client)

    result = client.post("/api/connections/analytics/test").json()
    assert seen["password"] == PASSWORD
    assert result["status"] == FAILED
    assert PASSWORD not in result["detail"]
    assert "[REDACTED]" in result["detail"]
    assert PASSWORD not in repr(result)


def test_a_draft_with_a_typed_password_is_tested_and_stored_nowhere(
    client: TestClient, key: str, monkeypatch: pytest.MonkeyPatch, root: Path
):
    seen: dict[str, Any] = {}

    def connect(**parameters: Any):
        seen.update(parameters)
        return FakeSession()

    probe_through(monkeypatch, connect)
    result = client.post("/api/connections/test", json={
        "name": "Draft", "type": "snowflake", "config": dict(SNOWFLAKE_CONFIG),
        "password": PASSWORD}).json()

    assert result["status"] == OK
    assert seen["password"] == PASSWORD
    assert result["secret_ref"] == held.DRAFT_REFERENCE
    assert PASSWORD not in repr(result)
    assert held.count(Records.local(root)) == 0


def test_a_draft_reference_is_never_resolved_by_name(client: TestClient, key: str):
    """What a form carries is presented by the form. Asking the resolver is refused."""
    with pytest.raises(SecretUnavailable):
        default_resolver().resolve(held.DRAFT_REFERENCE)


# ---------------------------------------------------------------------------
# Keep, replace, release, delete
# ---------------------------------------------------------------------------


def _ciphertext(root: Path) -> str:
    from sqlalchemy import select

    from lab.db.models import HeldSecret

    records = Records.local(root)
    with records.session() as session:
        return session.execute(
            select(HeldSecret.ciphertext).filter_by(workspace_id=records.workspace_id)
        ).scalar_one()


def test_sending_the_held_reference_back_keeps_the_password(
    client: TestClient, key: str, root: Path
):
    """The form cannot show what is held, so it sends the reference to mean "keep"."""
    make_connection(client)
    before = _ciphertext(root)

    updated = client.put("/api/connections/analytics", json={
        "name": "Analytics", "type": "snowflake",
        "config": {**SNOWFLAKE_CONFIG, "warehouse": "BIGGER_WH"},
        "secret_ref": "held:connection/analytics"}).json()

    assert updated["password_held"] is True
    assert updated["config"]["warehouse"] == "BIGGER_WH"
    assert _ciphertext(root) == before


def test_a_new_password_replaces_the_held_one(client: TestClient, key: str, root: Path):
    make_connection(client)
    before = _ciphertext(root)

    updated = client.put("/api/connections/analytics", json={
        "name": "Analytics", "type": "snowflake", "config": dict(SNOWFLAKE_CONFIG),
        "password": "a-different-password-also-long"}).json()

    assert updated["password_held"] is True
    assert held.count(Records.local(root)) == 1
    assert _ciphertext(root) != before
    assert default_resolver().resolve("held:connection/analytics") == "a-different-password-also-long"


def test_switching_to_a_reference_releases_the_held_password(
    client: TestClient, key: str, root: Path
):
    """A password nothing names is a password that accumulates quietly."""
    make_connection(client)

    updated = client.put("/api/connections/analytics", json={
        "name": "Analytics", "type": "snowflake", "config": dict(SNOWFLAKE_CONFIG),
        "secret_ref": "env:SNOWFLAKE_PASSWORD"}).json()

    assert updated["password_held"] is False
    assert updated["secret_ref"] == "env:SNOWFLAKE_PASSWORD"
    assert held.count(Records.local(root)) == 0


def test_deleting_the_connection_deletes_its_password(
    client: TestClient, key: str, root: Path
):
    make_connection(client)
    assert held.count(Records.local(root)) == 1
    client.delete("/api/connections/analytics")
    assert held.count(Records.local(root)) == 0


# ---------------------------------------------------------------------------
# The key: where it lives, and what its absence means
# ---------------------------------------------------------------------------


def test_without_a_key_a_typed_password_is_refused_at_save(
    client: TestClient, monkeypatch: pytest.MonkeyPatch, root: Path
):
    """Refused with the sentence, and nothing written -- not a connection without
    the password it was given."""
    monkeypatch.delenv(held.KEY_REF_VARIABLE, raising=False)
    monkeypatch.delenv("LAB_HELD_SECRET_KEY", raising=False)

    response = client.post("/api/connections", json={
        "name": "Analytics", "type": "snowflake", "config": dict(SNOWFLAKE_CONFIG),
        "password": PASSWORD})

    assert response.status_code in (400, 422)
    assert "env:LAB_HELD_SECRET_KEY" in response.text
    assert client.get("/api/connections").json()["connections"] == []
    assert held.count(Records.local(root)) == 0


def test_a_restore_without_the_key_is_unresolved_and_names_it(
    client: TestClient, key: str, monkeypatch: pytest.MonkeyPatch
):
    """Ciphertext without its key is not a missing password. It is one nobody can
    open, and the difference sends somebody to the vault rather than the form."""
    make_connection(client)
    monkeypatch.delenv("LAB_HELD_SECRET_KEY", raising=False)

    shown = client.get("/api/connections/analytics").json()
    credential = shown["auth"]["credential"]
    assert credential["status"] == "unresolved"
    assert "env:LAB_HELD_SECRET_KEY" in credential["detail"]
    assert shown["password_held"] is True


def test_a_held_reference_elsewhere_is_absent_with_the_reason(key: str, tmp_path: Path):
    """An export carries the reference and not the value: on another
    installation it says so, rather than reporting a vault that never answered."""
    here, there = tmp_path / "here", tmp_path / "there"
    here.mkdir()
    there.mkdir()
    held.install(lambda: Records.local(here))
    connections_mod.create_connection(Records.local(here), Connection(
        id="pending", name="Analytics", config=dict(SNOWFLAKE_CONFIG)),
        held_password=PASSWORD)
    assert default_resolver().status("held:connection/analytics").status is SecretStatus.PRESENT

    held.install(lambda: Records.local(there))
    state = default_resolver().status("held:connection/analytics")
    assert state.status is SecretStatus.ABSENT
    assert "typed again" in state.detail
    assert default_resolver().resolve("held:connection/analytics") is None


def test_the_secrets_screen_says_where_the_key_is_and_lists_the_provider(
    client: TestClient, key: str
):
    make_connection(client)
    data = client.get("/api/secrets").json()

    assert data["held"]["count"] == 1
    assert data["held"]["key_ref"] == "env:LAB_HELD_SECRET_KEY"
    assert data["held"]["key"]["status"] == "present"
    assert data["held"]["variable"] == held.KEY_REF_VARIABLE
    entry = next(p for p in secret_catalog.provider_catalog() if p["id"] == "held")
    assert entry["browsable"] is False
    assert "typed on a connection form" in entry["detail"]
    assert PASSWORD not in repr(data)


def test_a_destination_can_hold_a_typed_password_too(client: TestClient, key: str):
    response = client.post("/api/destinations", json={
        "name": "Warehouse", "type": "snowflake", "config": dict(SNOWFLAKE_CONFIG),
        "password": PASSWORD})
    assert response.status_code == 200, response.text
    created = response.json()
    assert created["secret_ref"] == "held:connection/warehouse"
    assert created["password_held"] is True
    assert PASSWORD not in response.text


# ---------------------------------------------------------------------------
# The table
# ---------------------------------------------------------------------------


def test_the_migration_creates_the_held_secret_table(root: Path):
    url = f"sqlite:///{(root / 'held.sqlite3').resolve()}"
    upgrade(url, "head")
    engine = engine_for(url=url)
    columns = {c["name"] for c in inspect(engine).get_columns("held_secret")}
    engine.dispose()
    assert {"workspace_id", "path", "connection_id", "ciphertext", "key_ref",
            "created_at", "updated_at"} <= columns
    assert "password" not in columns and "value" not in columns
