"""The change log: what it records, what it refuses, and when it raises.

One property matters more than the rest and it is the one that separates this
from telemetry: **`record_change` raises.** `record_event` swallows every
failure on purpose, because telemetry that breaks a create flow is worse than no
telemetry. An audit trail behaves the other way round — if the row cannot be
written, the change it describes must not commit either.
"""

from __future__ import annotations

import pytest
from sqlalchemy import select

pytest.importorskip("sqlalchemy")

from lab.db.audit import (  # noqa: E402
    CREATED,
    UPDATED,
    changed_fields,
    record_change,
)
from lab.db.engine import create_all, engine_for, session_scope  # noqa: E402
from lab.db.models import ChangeEvent, ChangeField, Organisation, Workspace  # noqa: E402


@pytest.fixture
def workspace_id(tmp_path):
    engine = engine_for(tmp_path)
    create_all(engine)
    with session_scope(engine) as session:
        org = Organisation(name="Acme", slug="acme")
        session.add(org)
        session.flush()
        workspace = Workspace(organisation_id=org.id, name="acme", slug="acme-ws")
        session.add(workspace)
        session.flush()
        return engine, workspace.id


def _fields(session, event_id):
    return {
        row.field: row
        for row in session.execute(
            select(ChangeField).filter_by(event_id=event_id)
        ).scalars()
    }


def test_only_the_fields_that_moved_are_recorded():
    """A log where every row lists forty columns is one nobody reads."""
    moved = changed_fields(
        {"base_url": "https://a.invalid", "tier": "A", "name": "same"},
        {"base_url": "https://b.invalid", "tier": "A", "name": "same"},
    )
    assert moved == {"base_url": ("https://a.invalid", "https://b.invalid")}


def test_a_change_records_its_actor_and_its_object(workspace_id):
    engine, wid = workspace_id
    with session_scope(engine, wid) as session:
        event_id = record_change(
            session, workspace_id=wid, object_type="api", object_key="github",
            action=CREATED, actor_key="ana", after={"base_url": "https://api.invalid"},
        )
    with session_scope(engine, wid) as session:
        event = session.get(ChangeEvent, event_id)
        assert event.action == CREATED
        assert event.object_type == "api"
        assert event.object_key == "github"
        assert event.actor_key == "ana"


def test_a_credential_shaped_field_is_neither_stored_nor_hashed(workspace_id):
    """The audit trail is not a reason to start keeping secrets.

    "Who changed the API key, and when" is answerable without ever holding the
    value — the event and the field name carry it.
    """
    engine, wid = workspace_id
    with session_scope(engine, wid) as session:
        event_id = record_change(
            session, workspace_id=wid, object_type="auth_profile",
            object_key="gh", action=UPDATED, actor_key="ana",
            before={"api_key": "old-secret-value"},
            after={"api_key": "new-secret-value"},
        )
    with session_scope(engine, wid) as session:
        field = _fields(session, event_id)["api_key"]
        assert field.value_class == "refused"
        assert field.from_value is None and field.to_value is None
        assert field.from_hash is None and field.to_hash is None


def test_free_text_survives_as_a_digest_pair(workspace_id):
    """"It changed" outlives "to what", which is the point of two hashes."""
    engine, wid = workspace_id
    with session_scope(engine, wid) as session:
        event_id = record_change(
            session, workspace_id=wid, object_type="project", object_key="p1",
            action=UPDATED, actor_key="ana",
            before={"description": "a sentence somebody wrote"},
            after={"description": "a different sentence entirely"},
        )
    with session_scope(engine, wid) as session:
        field = _fields(session, event_id)["description"]
        assert field.value_class == "free_text"
        assert field.from_value is None and field.to_value is None
        assert field.from_hash and field.to_hash
        assert field.from_hash != field.to_hash


def test_an_enum_is_kept_in_both_directions(workspace_id):
    """The columns worth having: what it was, and what somebody made it."""
    engine, wid = workspace_id
    with session_scope(engine, wid) as session:
        event_id = record_change(
            session, workspace_id=wid, object_type="api", object_key="github",
            action=UPDATED, actor_key="ana",
            before={"auth_mode": "none"}, after={"auth_mode": "bearer"},
        )
    with session_scope(engine, wid) as session:
        field = _fields(session, event_id)["auth_mode"]
        assert (field.from_value, field.to_value) == ("none", "bearer")


def test_the_action_vocabulary_is_closed(workspace_id):
    """A free-string action space grows one verb per call site."""
    engine, wid = workspace_id
    with session_scope(engine, wid) as session:
        with pytest.raises(ValueError, match="closed"):
            record_change(
                session, workspace_id=wid, object_type="api",
                action="frobnicated", actor_key="ana",
            )


def test_a_failed_audit_row_takes_the_transaction_down_with_it(workspace_id):
    """The difference from telemetry, asserted rather than trusted.

    `record_event` returns None on any failure, by design. This must not: a
    change whose audit row could not be written is a change that must not
    commit. So the assertion is about the *transaction*, not just the call —
    nothing at all is left behind.
    """
    engine, wid = workspace_id
    with pytest.raises(Exception):  # noqa: B017 - any failure, never silence
        with session_scope(engine, wid) as session:
            record_change(
                session, workspace_id=wid, object_type="api", action=CREATED,
                # No such person. The foreign key is what has to stop this, and
                # it has to surface rather than be swallowed.
                actor_user_id=999_999_999,
            )

    with session_scope(engine, wid) as session:
        assert session.execute(select(ChangeEvent)).scalars().all() == []
