"""What each role may do, in one table, checked in one function.

Roles are a vocabulary; **capabilities are the thing code asks about.** A check
written as ``if user.role == "admin"`` spreads the permission model across every
call site and goes stale silently the first time a role is added. Every question
here is instead "may this person do this thing", and the answer comes from one
table that can be read in full on one screen.

**What is actually dangerous in this product** shaped the list, rather than a
generic create/read/update/delete ladder. Four acts carry real consequence:
naming a credential, **executing a request against somebody else's production
API** (it spends the budget and touches their system), writing to a destination,
and publishing to the Store, which is the one act that crosses organisations.
Before this module, only the last of those was gated at all.

**Staff access does not appear here as a role**, and that is deliberate. A
platform employee reading a customer's workspace is the single exception to the
isolation rule, so it is a *grant* — who, which workspace, until when, why,
allowed by whom — resolved in :func:`capabilities_in`. It grants no database
privilege and does not weaken row-level security: it decides which
``workspace_id`` a session may be scoped to, and the policy still runs on every
row.
"""

from __future__ import annotations

from datetime import UTC, datetime
from enum import StrEnum

from lab.access.model import ADMIN, MEMBER, OPERATOR, OWNER, VIEWER


class Capability(StrEnum):
    """The closed set of things a person can be allowed to do."""

    #: See configuration, runs and evidence.
    READ = "read"
    #: Create and change configuration. Sends nothing.
    EDIT = "edit"
    #: Build the exact request and inspect it. **Sends nothing** — this is
    #: `bench plan`, and the reason it is separate from EXECUTE.
    PLAN = "plan"
    #: Send it. Spends the budget, touches a third party's production system,
    #: and writes to a destination.
    EXECUTE = "execute"
    #: Declare a secret reference. A reference, but it points at a live secret.
    MANAGE_SECRETS = "manage_secrets"
    #: Connect a warehouse or a destination.
    MANAGE_CONNECTIONS = "manage_connections"
    #: Invite, remove, and change somebody's role.
    MANAGE_MEMBERS = "manage_members"
    #: Credential an API into the Store, where another organisation can take it.
    PUBLISH = "publish"
    #: Invite into the organisation, grant a platform employee read access to a
    #: workspace, delete a workspace. The things that are about the *account*
    #: rather than about the work, and the reason `owner` is not just a louder
    #: `admin`.
    MANAGE_ORGANISATION = "manage_organisation"


_C = Capability

#: Role → what it may do. Cumulative by construction rather than by inheritance,
#: so reading one row answers the question without following a chain.
ROLE_CAPABILITIES: dict[str, frozenset[Capability]] = {
    VIEWER: frozenset({_C.READ}),
    MEMBER: frozenset({_C.READ, _C.EDIT, _C.PLAN}),
    OPERATOR: frozenset({_C.READ, _C.EDIT, _C.PLAN, _C.EXECUTE}),
    # `admin` keeps PUBLISH because `admin` already had it — Proposal 0005 made
    # credentialing into the Store the one thing that separated `admin` from
    # `user`. Moving it to `owner` would have been a capability somebody lost on
    # the day the vocabulary landed, which is exactly what Proposal 0008 says
    # must not happen. `tests/test_access.py` is what caught it.
    ADMIN: frozenset({
        _C.READ, _C.EDIT, _C.PLAN, _C.EXECUTE,
        _C.MANAGE_SECRETS, _C.MANAGE_CONNECTIONS, _C.MANAGE_MEMBERS, _C.PUBLISH,
    }),
    OWNER: frozenset({
        _C.READ, _C.EDIT, _C.PLAN, _C.EXECUTE,
        _C.MANAGE_SECRETS, _C.MANAGE_CONNECTIONS, _C.MANAGE_MEMBERS, _C.PUBLISH,
        _C.MANAGE_ORGANISATION,
    }),
}

#: What a platform employee gets inside a workspace they were granted. Reading,
#: and nothing else: it covers nearly all real support and it is the only
#: version that is easy to defend to the customer whose data it is. Widening it
#: means widening `staff_grant.level`, which is a value rather than a migration.
STAFF_CAPABILITIES: frozenset[Capability] = frozenset({Capability.READ})


class NotAllowed(PermissionError):
    """The caller may not do this. Carries the capability, not a role name."""

    def __init__(self, capability: Capability, detail: str | None = None) -> None:
        self.capability = capability
        super().__init__(detail or f"this action requires {capability!s}")


def capabilities_for(role: str | None) -> frozenset[Capability]:
    """What a role may do. An unknown role may do nothing, never everything."""
    if not role:
        return frozenset()
    return ROLE_CAPABILITIES.get(str(role), frozenset())


def may(role: str | None, capability: Capability) -> bool:
    return capability in capabilities_for(role)


def grant_is_live(grant: object, moment: datetime | None = None) -> bool:
    """Whether a staff grant is currently good for anything.

    Expiry is checked here rather than by deleting rows, because a grant that
    has expired is still something somebody should be able to look at later and
    see that it happened.
    """
    moment = moment or datetime.now(UTC)
    if getattr(grant, "revoked_at", None) is not None:
        return False
    expires = getattr(grant, "expires_at", None)
    if expires is None:
        return False
    if expires.tzinfo is None:
        expires = expires.replace(tzinfo=UTC)
    return expires > moment


def capabilities_in(
    *,
    role: str | None = None,
    staff_grant: object | None = None,
    unauthenticated_operator: bool = False,
) -> frozenset[Capability]:
    """Everything the caller may do in one workspace, from every source.

    ``unauthenticated_operator`` is the local case, and it is a deliberate
    door rather than an oversight: with no account anywhere, there is one person
    at this installation and they are the same person who could edit the YAML by
    hand. Refusing them in the interface protects nothing and makes `bench serve`
    unusable on a laptop. The checks start applying the moment one account
    exists.
    """
    if unauthenticated_operator:
        return frozenset(Capability)

    granted = set(capabilities_for(role))
    if staff_grant is not None and grant_is_live(staff_grant):
        granted |= STAFF_CAPABILITIES
    return frozenset(granted)


def require(capabilities: frozenset[Capability], capability: Capability) -> None:
    """Raise :class:`NotAllowed` unless the capability is present."""
    if capability not in capabilities:
        raise NotAllowed(capability)


__all__ = [
    "ROLE_CAPABILITIES", "STAFF_CAPABILITIES", "Capability", "NotAllowed",
    "capabilities_for", "capabilities_in", "grant_is_live", "may", "require",
]
