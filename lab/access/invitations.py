"""Redeeming an invitation: the other half of provisioning a tenant.

`bench db tenant create` makes an organisation, a workspace and an invitation,
and prints a token once. Without this module that token redeemed nothing — a
customer could be provisioned and then could not get in, which made the whole
provisioning path a dead end.

**Arriving with the token confirms the address.** The link was sent to that
inbox and nowhere else, so somebody holding it controls the address. Sending a
second confirmation email to prove what the first one already proved is
ceremony, and the account is marked confirmed on acceptance for that reason —
not as a shortcut.

**The invited address is the account's address.** The token is a bearer
credential, as every invitation link is, but it is a bearer credential *for one
seat*: it cannot be used to bring in a different address than the one somebody
was asked to. That is what stops a forwarded link from becoming an open door
into the organisation.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any


class InvitationRefused(RuntimeError):
    """The token is unknown, spent, expired, or is not for this person."""


@dataclass(frozen=True)
class Offer:
    """What an invitation is for, safe to show before anybody has signed in."""

    email: str
    role: str
    organisation: str
    workspace: str | None
    expires_at: datetime
    accepted: bool

    @property
    def live(self) -> bool:
        expires = self.expires_at
        if expires.tzinfo is None:
            expires = expires.replace(tzinfo=UTC)
        return not self.accepted and expires > datetime.now(UTC)

    def to_json(self) -> dict[str, Any]:
        return {
            "email": self.email,
            "role": self.role,
            "organisation": self.organisation,
            "workspace": self.workspace,
            "expires_at": self.expires_at.isoformat(),
            "accepted": self.accepted,
            "live": self.live,
        }


def digest(token: str) -> bytes:
    return hashlib.sha256((token or "").encode("utf-8")).digest()


def _row(session: Any, token: str):
    from sqlalchemy import select  # noqa: PLC0415

    from lab.db.models import Invitation  # noqa: PLC0415

    return session.execute(
        select(Invitation).filter_by(token_hash=digest(token))
    ).scalar_one_or_none()


def describe(root: Path, token: str) -> Offer | None:
    """What this token is for, or ``None``.

    Deliberately says nothing about *why* a token is no good beyond `live`:
    "expired" and "already accepted" are useful to the person holding a real
    link and useful to somebody guessing, and only one of them should be helped.
    """
    from lab.db.engine import engine_for, session_scope  # noqa: PLC0415
    from lab.db.models import Organisation, Workspace  # noqa: PLC0415

    with session_scope(engine_for(root)) as session:
        invitation = _row(session, token)
        if invitation is None:
            return None
        org = session.get(Organisation, invitation.organisation_id)
        workspace = (
            session.get(Workspace, invitation.workspace_id)
            if invitation.workspace_id
            else None
        )
        return Offer(
            email=invitation.email,
            role=invitation.role,
            organisation=getattr(org, "name", "") or "",
            workspace=getattr(workspace, "slug", None),
            expires_at=invitation.expires_at,
            accepted=invitation.accepted_at is not None,
        )


def accept(
    root: Path, token: str, *, password: str, confirmation: str,
    name: str | None = None,
) -> Any:
    """Spend an invitation and arrive as the person it was addressed to.

    Reuses :func:`lab.access.accounts.sign_up` rather than creating the account
    here, so the password rules have one home. What differs is the ending: the
    confirmation link `sign_up` produces is spent immediately, because the
    invitation already proved the address.
    """
    from lab.access import accounts  # noqa: PLC0415
    from lab.db.audit import UPDATED, record_change  # noqa: PLC0415
    from lab.db.engine import engine_for, session_scope  # noqa: PLC0415
    from lab.db.models import (  # noqa: PLC0415
        AppUser,
        Invitation,
        WorkspaceMember,
    )

    engine = engine_for(root)
    with session_scope(engine) as session:
        invitation = _row(session, token)
        if invitation is None:
            raise InvitationRefused("this invitation link is not one we issued")
        if invitation.accepted_at is not None:
            raise InvitationRefused("this invitation has already been used")
        expires = invitation.expires_at
        if expires.tzinfo is None:
            expires = expires.replace(tzinfo=UTC)
        if expires <= datetime.now(UTC):
            raise InvitationRefused(
                "this invitation has expired. Ask whoever sent it for a new one."
            )
        address, role = invitation.email, invitation.role
        workspace_id, invitation_id = invitation.workspace_id, invitation.id

    # Outside the transaction above: `sign_up` opens its own, and nesting them
    # would hold a write lock across a password hash.
    _, confirmation_token = accounts.sign_up(
        root, address, password, confirmation, name=name
    )
    # The invitation was sent to this address and nowhere else, so holding it is
    # control of the address. The second proof would prove nothing new.
    accounts.confirm(root, confirmation_token)

    with session_scope(engine) as session:
        from sqlalchemy import select  # noqa: PLC0415

        user = session.execute(
            select(AppUser).filter_by(email=address)
        ).scalar_one()
        # `sign_up` makes the first account on an install an admin, which is
        # right for an install and wrong for somebody arriving into a tenant.
        # The invitation says what they are.
        user.role = role
        if workspace_id is not None:
            session.add(WorkspaceMember(
                workspace_id=workspace_id, user_id=user.id, role=role
            ))
        invitation = session.get(Invitation, invitation_id)
        invitation.accepted_at = datetime.now(UTC)
        invitation.accepted_user_id = user.id

        if workspace_id is not None:
            record_change(
                session, workspace_id=workspace_id, object_type="invitation",
                object_id=invitation_id, object_key=address, action=UPDATED,
                actor_user_id=user.id, actor_key=address,
                before={"accepted": False},
                after={"accepted": True, "joined_as": role},
            )
        # Built here rather than returned from `sign_up`, whose account was made
        # before the role was corrected and would say `admin` while the row says
        # `owner`. A return value that disagrees with the database is worse than
        # no return value.
        return accounts._account(user)  # noqa: SLF001 - same subsystem, one owner


__all__ = ["InvitationRefused", "Offer", "accept", "describe", "digest"]
