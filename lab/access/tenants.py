"""Provisioning: from a slug and an owner to an organisation somebody can enter.

One function, two callers. ``bench db tenant create`` has always done this
inline; ``bench db payment mark-paid`` -- and, once there is a public host, a
provider's webhook -- does the same thing on a different trigger. Proposal
0017 §2 asks for the provisioning path to be one path so that swapping the
trigger changes nothing else, and this module is where that path lives.

Seats are counted here too, because the seat limit is the one thing a payment
adds to provisioning, and the place that counts must be the place that
invites: an invitation is a seat spoken for, and counting members alone would
let ten invitations go out against two seats.

Nothing here sends mail. The token is returned once to the caller, who hands
it over -- the CLI prints it, the route returns it -- exactly as ``tenant
create`` has always done. Delivery is Proposal 0016 §7.3's step 2.
"""

from __future__ import annotations

import hashlib
import secrets
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from lab.db.models import (
    OWNER,
    WORKSPACE_ROLES,
    Invitation,
    Organisation,
    Workspace,
    WorkspaceMember,
)


class TenantError(RuntimeError):
    """A provisioning or seating act that cannot be done, said readably."""


@dataclass(frozen=True)
class Provisioned:
    organisation_id: int
    workspace_id: int
    workspace_slug: str
    owner_email: str
    token: str
    expires_at: datetime


@dataclass(frozen=True)
class Seats:
    """Who holds a seat, and how many are left. ``limit`` None is no limit."""

    limit: int | None
    members: int
    invited: int

    @property
    def taken(self) -> int:
        return self.members + self.invited

    @property
    def remaining(self) -> int | None:
        return None if self.limit is None else max(0, self.limit - self.taken)

    def to_json(self) -> dict[str, Any]:
        return {
            "limit": self.limit, "members": self.members, "invited": self.invited,
            "taken": self.taken, "remaining": self.remaining,
        }


@dataclass(frozen=True)
class Invited:
    email: str
    role: str
    token: str
    expires_at: datetime


def _token() -> tuple[str, bytes]:
    token = secrets.token_urlsafe(32)
    return token, hashlib.sha256(token.encode("utf-8")).digest()


def provision(
    session: Any,
    *,
    slug: str,
    owner: str,
    name: str | None = None,
    actor: str | None = None,
    days: int = 14,
    seat_limit: int | None = None,
) -> Provisioned:
    """An organisation, its first workspace, and an owner invitation.

    The caller is not added to it, and that is the design (``tenant create``
    says why at length). The owner is invited rather than created: an account
    nobody asked for has no identity behind it.
    """
    from sqlalchemy import select  # noqa: PLC0415

    from lab.db.audit import CREATED, record_change  # noqa: PLC0415

    address = owner.strip().lower()
    if not address or "@" not in address:
        raise TenantError(f"{owner!r} is not an address an invitation can go to")
    if session.execute(
        select(Organisation).filter_by(slug=slug)
    ).scalar_one_or_none() is not None:
        raise TenantError(f"organisation {slug!r} already exists")

    org = Organisation(
        name=name or slug.replace("-", " ").title(), slug=slug, seat_limit=seat_limit
    )
    session.add(org)
    session.flush()
    workspace = Workspace(organisation_id=org.id, name=org.name, slug=f"{slug}-default")
    session.add(workspace)
    session.flush()

    token, digest = _token()
    expires = datetime.now(UTC) + timedelta(days=days)
    session.add(Invitation(
        organisation_id=org.id, workspace_id=workspace.id, email=address,
        role=OWNER, token_hash=digest, expires_at=expires,
    ))
    record_change(
        session, workspace_id=workspace.id, object_type="organisation",
        object_id=org.id, object_key=slug, action=CREATED, actor_key=actor,
        after={"slug": slug, "name": org.name, "invited_role": OWNER,
               "seat_limit": seat_limit},
    )
    return Provisioned(
        organisation_id=org.id, workspace_id=workspace.id, workspace_slug=workspace.slug,
        owner_email=address, token=token, expires_at=expires,
    )


def seats(session: Any, organisation_id: int) -> Seats:
    """Members across the organisation's workspaces, plus invitations still live."""
    from sqlalchemy import func, select  # noqa: PLC0415

    org = session.get(Organisation, organisation_id)
    if org is None:
        raise TenantError(f"no organisation {organisation_id}")
    members = session.execute(
        select(func.count(func.distinct(WorkspaceMember.user_id)))
        .join(Workspace, Workspace.id == WorkspaceMember.workspace_id)
        .where(Workspace.organisation_id == organisation_id)
    ).scalar_one()
    now = datetime.now(UTC)
    live = 0
    for invitation in session.execute(
        select(Invitation).filter_by(organisation_id=organisation_id, accepted_at=None)
    ).scalars():
        expires = invitation.expires_at
        if expires.tzinfo is None:
            expires = expires.replace(tzinfo=UTC)
        if expires > now:
            live += 1
    return Seats(limit=org.seat_limit, members=int(members), invited=live)


def invite(
    session: Any,
    *,
    organisation_id: int,
    workspace_id: int,
    email: str,
    role: str,
    invited_by_id: int | None = None,
    actor: str | None = None,
    days: int = 14,
) -> Invited:
    """A seat spoken for. Refused, in a sentence, when there is none left.

    An owner is not invited this way: the owner is whoever the organisation
    was provisioned for, and a second one is a decision for the platform, not
    a button.
    """
    from lab.db.audit import CREATED, record_change  # noqa: PLC0415

    address = email.strip().lower()
    if not address or "@" not in address:
        raise TenantError(f"{email!r} is not an address an invitation can go to")
    if role not in WORKSPACE_ROLES or role == OWNER:
        raise TenantError(
            f"an invitation can make somebody "
            f"{', '.join(r for r in WORKSPACE_ROLES if r != OWNER)}; not {role!r}"
        )
    seating = seats(session, organisation_id)
    if seating.remaining == 0:
        raise TenantError(
            f"no seat left: {seating.members} member(s) and {seating.invited} live "
            f"invitation(s) fill the {seating.limit} this organisation paid for. "
            f"Let an invitation expire, remove a member, or buy a larger plan."
        )
    token, digest = _token()
    expires = datetime.now(UTC) + timedelta(days=days)
    row = Invitation(
        organisation_id=organisation_id, workspace_id=workspace_id, email=address,
        role=role, invited_by_id=invited_by_id, token_hash=digest, expires_at=expires,
    )
    session.add(row)
    session.flush()
    record_change(
        session, workspace_id=workspace_id, object_type="invitation",
        object_id=row.id, object_key=address, action=CREATED,
        actor_user_id=invited_by_id, actor_key=actor,
        after={"role": role, "expires_at": expires.isoformat()},
    )
    return Invited(email=address, role=role, token=token, expires_at=expires)


__all__ = ["Invited", "Provisioned", "Seats", "TenantError", "invite", "provision", "seats"]
