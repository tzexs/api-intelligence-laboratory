"""Provisioning a customer, and the membership it deliberately does not create.

One property matters more than the rest: **the platform operator is not a member
of what they provision.** `owner` means owner of a workspace, so if provisioning
made the operator the owner of every customer tenant, reaching a customer's data
would be a matter of already being their owner — and `staff_grant`, the
time-bounded and reasoned path, would be decoration.
"""

from __future__ import annotations

import hashlib

import pytest
from sqlalchemy import select
from typer.testing import CliRunner

pytest.importorskip("sqlalchemy")

from lab.bench.cli import app  # noqa: E402
from lab.db.engine import create_all, engine_for, session_scope  # noqa: E402
from lab.db.models import (  # noqa: E402
    OWNER,
    ChangeEvent,
    ChangeField,
    Invitation,
    Organisation,
    Workspace,
    WorkspaceMember,
)


@pytest.fixture
def workspace_root(tmp_path, monkeypatch):
    monkeypatch.setenv("LAB_DATABASE_URL", f"sqlite:///{tmp_path / 'db.sqlite'}")
    create_all(engine_for(tmp_path))
    return tmp_path


def _create(root, *args):
    return CliRunner().invoke(app, ["db", "tenant", "create", *args, "--root", str(root)])


def test_a_tenant_arrives_with_an_organisation_and_a_workspace(workspace_root):
    result = _create(
        workspace_root, "acme", "--name", "Acme Corporation",
        "--owner", "ana@acme.com", "--by", "operator@forge.invalid",
    )
    assert result.exit_code == 0, result.output

    engine = engine_for(workspace_root)
    with session_scope(engine) as session:
        org = session.execute(
            select(Organisation).filter_by(slug="acme")
        ).scalar_one()
        assert org.name == "Acme Corporation"
        workspace = session.execute(
            select(Workspace).filter_by(organisation_id=org.id)
        ).scalar_one()
        assert workspace.slug == "acme-default"
        # No filesystem behind it: a provisioned tenant is not a mirrored
        # directory, and pretending it has a path would be inventing one.
        assert workspace.root_path is None


def test_provisioning_makes_nobody_a_member(workspace_root):
    """The property the whole design rests on.

    If this ever passes with a member in it, `staff_grant` has stopped being
    the way into a customer's workspace and become one of two ways.
    """
    _create(workspace_root, "acme", "--owner", "ana@acme.com", "--by", "op@forge.invalid")

    engine = engine_for(workspace_root)
    with session_scope(engine) as session:
        assert session.execute(select(WorkspaceMember)).scalars().all() == []


def test_the_owner_is_invited_rather_than_created(workspace_root):
    """An account nobody asked for has no identity behind it."""
    _create(workspace_root, "acme", "--owner", "ana@acme.com")

    engine = engine_for(workspace_root)
    with session_scope(engine) as session:
        from lab.db.models import AppUser

        invitation = session.execute(select(Invitation)).scalar_one()
        assert invitation.email == "ana@acme.com"
        assert invitation.role == OWNER
        assert invitation.accepted_at is None
        # No account exists for her yet, and will not until she accepts.
        assert session.execute(
            select(AppUser).filter_by(email="ana@acme.com")
        ).scalar_one_or_none() is None


def test_the_token_is_printed_and_never_stored(workspace_root):
    """A table of live invitations is a table worth stealing."""
    result = _create(workspace_root, "acme", "--owner", "ana@acme.com")
    token = result.output.strip().splitlines()[-1].strip()
    assert len(token) > 20

    engine = engine_for(workspace_root)
    with session_scope(engine) as session:
        invitation = session.execute(select(Invitation)).scalar_one()
        assert invitation.token_hash == hashlib.sha256(token.encode()).digest()
        assert token.encode() not in bytes(invitation.token_hash)


def test_provisioning_is_recorded_with_who_did_it(workspace_root):
    _create(
        workspace_root, "acme", "--owner", "ana@acme.com",
        "--by", "operator@forge.invalid",
    )
    engine = engine_for(workspace_root)
    with session_scope(engine) as session:
        event = session.execute(select(ChangeEvent)).scalar_one()
        assert (event.object_type, event.object_key) == ("organisation", "acme")
        assert event.action == "created"
        assert event.actor_key == "operator@forge.invalid"


def test_the_change_log_does_not_pretend_to_say_who_was_invited(workspace_root):
    """`classify` hashes an email as free text, which is the right policy.

    A field called `owner_invited` holding an unreadable digest would look like
    it answered "who" and would not. The change log records the role; the
    `invitation` row holds the address, in the clear, and outlives acceptance.
    """
    _create(workspace_root, "acme", "--owner", "ana@acme.com")
    engine = engine_for(workspace_root)
    with session_scope(engine) as session:
        fields = {
            row.field: row
            for row in session.execute(select(ChangeField)).scalars()
        }
        assert "invited_role" in fields
        assert fields["invited_role"].to_value == OWNER
        assert not any(
            row.to_value and "@" in row.to_value for row in fields.values()
        ), "an address reached the change log"


def test_the_same_slug_twice_is_refused(workspace_root):
    assert _create(workspace_root, "acme", "--owner", "a@acme.com").exit_code == 0
    second = _create(workspace_root, "acme", "--owner", "b@acme.com")
    assert second.exit_code == 1
    assert "already exists" in second.output
