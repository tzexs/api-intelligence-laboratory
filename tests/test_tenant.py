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


# ---------------------------------------------------------------------------
# Redeeming it — the half that made provisioning a dead end without it
# ---------------------------------------------------------------------------


def _token(output: str) -> str:
    return output.strip().splitlines()[-1].strip()


def test_an_invitation_says_what_it_is_for_before_asking_anything(workspace_root):
    """The page has to render before anybody has an account to render it with."""
    from lab.access import invitations

    result = _create(
        workspace_root, "acme", "--name", "Acme Corporation", "--owner", "ana@acme.com"
    )
    offer = invitations.describe(workspace_root, _token(result.output))
    assert offer is not None
    assert offer.email == "ana@acme.com"
    assert offer.role == OWNER
    assert offer.organisation == "Acme Corporation"
    assert offer.live is True


def test_an_unknown_token_describes_nothing(workspace_root):
    from lab.access import invitations

    assert invitations.describe(workspace_root, "not-a-real-token") is None


def test_accepting_creates_the_account_and_the_membership(workspace_root):
    """The dead end, closed.

    Before this, `tenant create` printed a token that nothing could redeem: a
    customer could be provisioned and then could not get in.
    """
    from lab.access import invitations
    from lab.db.models import AppUser

    result = _create(workspace_root, "acme", "--owner", "ana@acme.com")
    account = invitations.accept(
        workspace_root, _token(result.output),
        password="a-long-enough-password", confirmation="a-long-enough-password",
        name="Ana",
    )
    # The returned account agrees with the row. `sign_up` builds one before the
    # role is corrected, and returning that would say `admin` while the database
    # says `owner`.
    assert (account.email, account.role, account.confirmed) == (
        "ana@acme.com", OWNER, True,
    )

    engine = engine_for(workspace_root)
    with session_scope(engine) as session:
        user = session.execute(
            select(AppUser).filter_by(email="ana@acme.com")
        ).scalar_one()
        # Arriving with the token proves control of the address it was sent to.
        # A second confirmation email would prove what the first one proved.
        assert user.email_confirmed_at is not None
        # `sign_up` makes the first account on an install an admin, which is
        # right for an install and wrong for somebody joining a tenant.
        assert user.role == OWNER
        # She works for a customer, not for the platform.
        assert user.platform_role is None

        membership = session.execute(select(WorkspaceMember)).scalar_one()
        assert membership.user_id == user.id
        assert membership.role == OWNER


def test_an_invitation_is_spent_once(workspace_root):
    from lab.access import invitations

    result = _create(workspace_root, "acme", "--owner", "ana@acme.com")
    token = _token(result.output)
    invitations.accept(
        workspace_root, token, password="a-long-password", confirmation="a-long-password"
    )
    with pytest.raises(invitations.InvitationRefused, match="already been used"):
        invitations.accept(
            workspace_root, token,
            password="another-long-password", confirmation="another-long-password",
        )


def test_an_expired_invitation_is_refused(workspace_root):
    """A link that still worked a month later is a password with no way to change it."""
    from lab.access import invitations

    result = _create(workspace_root, "acme", "--owner", "ana@acme.com", "--days", "0")
    with pytest.raises(invitations.InvitationRefused, match="expired"):
        invitations.accept(
            workspace_root, _token(result.output),
            password="a-long-password", confirmation="a-long-password",
        )


def test_the_address_is_the_invitations_and_not_the_callers(workspace_root):
    """A forwarded link must not become a second way into the organisation.

    The token is a bearer credential, as every invitation link is — but for one
    seat. Nothing in the accept path takes an address from the caller.
    """
    import inspect as inspect_mod

    from lab.access import invitations

    signature = inspect_mod.signature(invitations.accept)
    assert "email" not in signature.parameters


def test_accepting_is_recorded(workspace_root):
    result = _create(workspace_root, "acme", "--owner", "ana@acme.com")
    invitations_module = __import__("lab.access.invitations", fromlist=["accept"])
    invitations_module.accept(
        workspace_root, _token(result.output),
        password="a-long-password", confirmation="a-long-password",
    )
    engine = engine_for(workspace_root)
    with session_scope(engine) as session:
        actions = {
            (event.object_type, event.action)
            for event in session.execute(select(ChangeEvent)).scalars()
        }
    assert ("organisation", "created") in actions
    assert ("invitation", "updated") in actions
