"""Proposal 0017 §2: someone pays, and a workspace appears -- with seats.

Three things pinned. **One provisioning path**: `tenant create` and
`payment mark-paid` make the same tenant, and only the trigger differs.
**A seat is spoken for by an invitation**, not only by a member: counting
members alone lets ten invitations go out against two seats. **The refusal is
a sentence** with the way out in it.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from typer.testing import CliRunner

from lab.access import tenants
from lab.bench.cli import app
from lab.db.engine import engine_for, session_scope
from lab.db.models import Invitation, Organisation, Payment
from lab.workbench.app import create_app


def _db(root: Path, *args: str):
    return CliRunner().invoke(app, ["db", *args, "--root", str(root)])


@pytest.fixture
def workspace(root: Path) -> Path:
    (root / "corpus").mkdir(exist_ok=True)
    assert _db(root, "init").exit_code == 0
    return root


def test_marking_a_payment_paid_provisions_the_tenant_with_its_seats(workspace: Path):
    created = _db(workspace, "payment", "create", "acme", "--owner", "Ada@Acme.com")
    assert created.exit_code == 0, created.output
    assert "50 cents, 3 seat(s)" in created.output

    paid = _db(workspace, "payment", "mark-paid", "acme", "--by", "thiago")
    assert paid.exit_code == 0, paid.output
    assert "tenant acme created" in paid.output
    assert "seats       3 (owner + 2)" in paid.output
    assert "invitation token" in paid.output

    with session_scope(engine_for(workspace)) as session:
        org = session.execute(select(Organisation).filter_by(slug="acme")).scalar_one()
        assert org.seat_limit == 3
        payment = session.execute(select(Payment)).scalar_one()
        assert (payment.status, payment.organisation_id) == ("paid", org.id)
        assert payment.paid_at is not None
        invitation = session.execute(select(Invitation)).scalar_one()
        assert (invitation.email, invitation.role) == ("ada@acme.com", "owner")
        # The owner's own invitation is a seat spoken for.
        assert tenants.seats(session, org.id).to_json() == {
            "limit": 3, "members": 0, "invited": 1, "taken": 1, "remaining": 2}


def test_a_tenant_made_by_hand_has_no_seat_limit(workspace: Path):
    """Every organisation before payments had none; the CLI path keeps that."""
    made = _db(workspace, "tenant", "create", "beta", "--owner", "b@beta.com")
    assert made.exit_code == 0, made.output
    with session_scope(engine_for(workspace)) as session:
        org = session.execute(select(Organisation).filter_by(slug="beta")).scalar_one()
        assert org.seat_limit is None
        assert tenants.seats(session, org.id).remaining is None


def test_marking_paid_twice_or_without_a_payment_is_refused_in_a_sentence(workspace: Path):
    assert "no pending payment" in _db(workspace, "payment", "mark-paid", "nobody").output
    _db(workspace, "payment", "create", "acme", "--owner", "a@acme.com")
    assert _db(workspace, "payment", "mark-paid", "acme").exit_code == 0
    _db(workspace, "payment", "create", "acme", "--owner", "a@acme.com")
    again = _db(workspace, "payment", "mark-paid", "acme")
    assert again.exit_code == 1
    assert "already exists" in again.output


def test_the_third_invitation_is_refused_and_says_why(workspace: Path):
    _db(workspace, "payment", "create", "acme", "--owner", "a@acme.com")
    _db(workspace, "payment", "mark-paid", "acme")
    with session_scope(engine_for(workspace)) as session:
        org = session.execute(select(Organisation).filter_by(slug="acme")).scalar_one()
        ws = org.workspaces[0]
        first = tenants.invite(session, organisation_id=org.id, workspace_id=ws.id,
                               email="b@acme.com", role="member")
        assert first.token
        tenants.invite(session, organisation_id=org.id, workspace_id=ws.id,
                       email="c@acme.com", role="operator")
        with pytest.raises(tenants.TenantError, match="no seat left: 0 member"):
            tenants.invite(session, organisation_id=org.id, workspace_id=ws.id,
                           email="d@acme.com", role="member")
        with pytest.raises(tenants.TenantError, match="not 'owner'"):
            tenants.invite(session, organisation_id=org.id, workspace_id=ws.id,
                           email="e@acme.com", role="owner")


def test_the_route_invites_into_the_local_workspace_and_counts(root: Path):
    """The laptop's own organisation has no limit; the route still counts."""
    (root / "corpus").mkdir(exist_ok=True)
    client = TestClient(create_app(root))
    invited = client.post("/api/users/invite", json={"email": "Bob@example.com"})
    assert invited.status_code == 200, invited.text
    body = invited.json()
    assert body["email"] == "bob@example.com"
    assert body["role"] == "member"
    assert body["accept_path"] == f"/api/invitations/{body['token']}"
    assert body["seats"]["invited"] == 1
    assert body["seats"]["remaining"] is None

    seats = client.get("/api/users/seats").json()
    assert [i["email"] for i in seats["invitations"]] == ["bob@example.com"]
    # And the token opens the door it was made for.
    offer = client.get(body["accept_path"]).json()
    assert offer["email"] == "bob@example.com"
    assert offer["live"] is True


# ---------------------------------------------------------------------------
# From the console, not the shell
# ---------------------------------------------------------------------------


def test_a_payment_is_recorded_and_marked_paid_from_the_console(root: Path):
    """The laptop's one operator provisions on their own laptop, as they curate its Store."""
    (root / "corpus").mkdir(exist_ok=True)
    client = TestClient(create_app(root))
    created = client.post("/api/platform/payments", json={"slug": "acme", "owner": "Ada@acme.com"})
    assert created.status_code == 200, created.text
    assert created.json()["status"] == "pending"
    assert created.json()["seat_limit"] == 3

    paid = client.post(f"/api/platform/payments/{created.json()['id']}/mark-paid")
    assert paid.status_code == 200, paid.text
    body = paid.json()
    assert body["status"] == "paid"
    assert body["workspace"] == "acme-default"
    token = body["owner_invitation"]["token"]
    assert body["owner_invitation"]["accept_path"] == f"/api/invitations/{token}"
    # The token opens the door it was made for.
    offer = client.get(f"/api/invitations/{token}").json()
    assert (offer["email"], offer["role"], offer["live"]) == ("ada@acme.com", "owner", True)

    listed = client.get("/api/platform/payments").json()["payments"]
    assert [p["status"] for p in listed] == ["paid"]
    again = client.post(f"/api/platform/payments/{created.json()['id']}/mark-paid")
    assert again.status_code == 409
    assert "already paid" in again.text
