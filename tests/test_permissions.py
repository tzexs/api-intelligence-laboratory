"""The capability ladder, the staff exception, and the route table.

Three claims that a permission system has to make and that are easy to believe
without checking: the ladder never loses a capability going up, the staff
exception grants only what it says and only while it is live, and **no route
falls through to allowed**.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

import pytest

from lab.access import model as access_model
from lab.access.permissions import (
    PLATFORM_CAPABILITIES,
    ROLE_CAPABILITIES,
    STAFF_CAPABILITIES,
    Capability,
    NotAllowed,
    capabilities_for,
    capabilities_in,
    grant_is_live,
    may,
    platform_capabilities_for,
    require,
    works_for_the_platform,
)
from lab.access.permissions import PlatformCapability as P
from lab.workbench.authorisation import RULES, WRITE_METHODS, capability_for

pytest.importorskip("sqlalchemy")

from lab.db import models as db_models  # noqa: E402

# ---------------------------------------------------------------------------
# The vocabulary, in its two homes
# ---------------------------------------------------------------------------


def test_the_two_role_vocabularies_agree():
    """`lab.access.model` names them; `lab.db.models` constrains the column.

    Declared twice on purpose — importing one from the other would drag the
    whole runtime secrets stack into the schema module — so something has to
    notice when they drift. This is that something.
    """
    assert set(access_model.ROLES) == set(db_models.WORKSPACE_ROLES)


def test_the_old_user_role_maps_to_operator():
    """Nobody's capability changes on the day the vocabulary lands.

    `user` could already execute against real APIs, so it becomes `operator`.
    Mapping it to `member` would be a permission change disguised as a rename.
    """
    assert access_model.USER == db_models.OPERATOR


def test_roles_are_ordered_by_capability():
    """The tuple's order is meaning, not taste — it is the ladder."""
    assert db_models.WORKSPACE_ROLES == (
        db_models.VIEWER, db_models.MEMBER, db_models.OPERATOR,
        db_models.ADMIN, db_models.OWNER,
    )


def test_the_ladder_never_takes_anything_away():
    """Each rung has everything the one below it has, and at least one more.

    Cumulative by construction rather than by inheritance, so this is the check
    that the hand-written sets did not lose something in the middle.
    """
    rungs = list(db_models.WORKSPACE_ROLES)
    for lower, higher in zip(rungs, rungs[1:], strict=False):
        below, above = ROLE_CAPABILITIES[lower], ROLE_CAPABILITIES[higher]
        assert below < above, f"{higher} does not strictly contain {lower}"


def test_no_workspace_role_decides_what_the_store_offers():
    """Credentialing into the Store left the workspace vocabulary on 2026-09-07.

    The Store is offered to every organisation on the installation, so what
    goes into it is the application owner's act — a platform capability — and
    not something a customer's admin, or even its owner, holds.
    """
    for role in db_models.WORKSPACE_ROLES:
        assert not any(c.value == "publish" for c in ROLE_CAPABILITIES[role])
    assert P.CURATE_STORE in platform_capabilities_for("admin")
    assert P.CURATE_STORE not in platform_capabilities_for("support")
    assert P.CURATE_STORE not in platform_capabilities_for(None)


def test_the_local_operator_holds_the_store_and_the_laptops_estate():
    """No account anywhere is somebody on their own laptop: the Store there is
    theirs, the estate is still nobody's to administer."""
    held = platform_capabilities_for(None, unauthenticated_operator=True)
    # The Store, and the estate of the laptop itself (Proposal 0017 (a)): what is
    # on one's own laptop is one's own to provision. Never a grant into a customer.
    assert held == frozenset({P.CURATE_STORE, P.VIEW_ESTATE, P.PROVISION_TENANT})
    assert P.GRANT_ACCESS not in held


def test_what_owner_has_that_admin_does_not():
    difference = ROLE_CAPABILITIES[db_models.OWNER] - ROLE_CAPABILITIES[db_models.ADMIN]
    assert difference == {Capability.MANAGE_ORGANISATION}


@pytest.mark.parametrize(
    ("role", "capability", "allowed"),
    [
        (db_models.VIEWER, Capability.READ, True),
        (db_models.VIEWER, Capability.EDIT, False),
        (db_models.VIEWER, Capability.PLAN, False),
        # The split that earns its place: `plan` sends nothing, `execute` sends.
        (db_models.MEMBER, Capability.PLAN, True),
        (db_models.MEMBER, Capability.EXECUTE, False),
        (db_models.OPERATOR, Capability.EXECUTE, True),
        (db_models.OPERATOR, Capability.MANAGE_SECRETS, False),
        (db_models.ADMIN, Capability.MANAGE_SECRETS, True),
        (db_models.ADMIN, Capability.MANAGE_ORGANISATION, False),
    ],
)
def test_who_may_do_what(role, capability, allowed):
    assert may(role, capability) is allowed


def test_an_unknown_role_may_do_nothing():
    """Never everything. A typo in a role column must fail closed."""
    assert capabilities_for("data-engineer-typo") == frozenset()
    assert capabilities_for(None) == frozenset()
    assert capabilities_for("") == frozenset()


def test_require_names_the_capability_rather_than_the_role():
    """The role is our word for it; the capability is what they tried to do."""
    with pytest.raises(NotAllowed) as raised:
        require(ROLE_CAPABILITIES[db_models.VIEWER], Capability.EXECUTE)
    assert raised.value.capability is Capability.EXECUTE


# ---------------------------------------------------------------------------
# The staff exception
# ---------------------------------------------------------------------------


@dataclass
class _Grant:
    expires_at: datetime | None
    revoked_at: datetime | None = None


def _in(**kw) -> datetime:
    return datetime.now(UTC) + timedelta(**kw)


@pytest.mark.parametrize(
    ("grant", "live"),
    [
        (_Grant(expires_at=_in(days=7)), True),
        (_Grant(expires_at=_in(days=-1)), False),
        (_Grant(expires_at=_in(days=7), revoked_at=datetime.now(UTC)), False),
        # No expiry is not "forever", it is "not a grant". There are no
        # permanent grants, and the column is NOT NULL for that reason.
        (_Grant(expires_at=None), False),
    ],
)
def test_a_grant_is_live_only_while_it_says_it_is(grant, live):
    assert grant_is_live(grant) is live


def test_a_staff_grant_gives_reading_and_nothing_else():
    held = capabilities_in(role=None, staff_grant=_Grant(expires_at=_in(days=1)))
    assert held == STAFF_CAPABILITIES == frozenset({Capability.READ})
    assert Capability.EXECUTE not in held
    assert Capability.EDIT not in held


def test_an_expired_grant_gives_nothing_at_all():
    assert capabilities_in(role=None, staff_grant=_Grant(expires_at=_in(days=-1))) == frozenset()


def test_no_account_anywhere_means_one_local_operator():
    """A deliberate door, not one left ajar.

    It is the same person who could edit the YAML by hand, so refusing them in
    the browser protects nothing. It closes the moment an account exists.
    """
    assert capabilities_in(unauthenticated_operator=True) == frozenset(Capability)


# ---------------------------------------------------------------------------
# The route table
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("method", "path", "expected"),
    [
        # The pair the whole member/operator split exists for.
        ("POST", "/api/apis/x/endpoints/y/preview", Capability.PLAN),
        ("POST", "/api/apis/x/endpoints/y/execute", Capability.EXECUTE),
        ("POST", "/api/apis/x/test", Capability.EXECUTE),
        ("PUT", "/api/apis/x/endpoints/y/reads-despite-method", Capability.EDIT),
        ("POST", "/api/projects/p/ingestion-plans/x/resolve", Capability.PLAN),
        ("POST", "/api/platform/payments", P.PROVISION_TENANT),
        ("POST", "/api/platform/payments/3/mark-paid", P.PROVISION_TENANT),
        ("GET", "/api/platform/payments", P.VIEW_ESTATE),
        # Looks like a read; runs SQL on the customer's warehouse.
        ("POST", "/api/datasets/d1/preview", Capability.EXECUTE),
        ("POST", "/api/projects/p/plans/x/run", Capability.EXECUTE),
        ("POST", "/api/secrets", Capability.MANAGE_SECRETS),
        ("DELETE", "/api/secrets/s1", Capability.MANAGE_SECRETS),
        ("GET", "/api/secrets/browse", Capability.MANAGE_SECRETS),
        ("POST", "/api/destinations/d/test", Capability.MANAGE_CONNECTIONS),
        # Asking to publish is editing; deciding is the application owner's.
        ("POST", "/api/library/a/submit", Capability.EDIT),
        ("POST", "/api/library/a/approve", P.CURATE_STORE),
        ("POST", "/api/library/a/reject", P.CURATE_STORE),
        ("GET", "/api/library/review", P.CURATE_STORE),
        ("POST", "/api/store/a/prepare", P.CURATE_STORE),
        ("POST", "/api/store/a/approve", P.CURATE_STORE),
        ("POST", "/api/store/a/decline", P.CURATE_STORE),
        # Taking from the Store edits the record of who holds what; reading it is reading.
        ("POST", "/api/store/a/take", Capability.EDIT),
        ("GET", "/api/store", Capability.READ),
        ("GET", "/api/library/mine", Capability.READ),
        ("PUT", "/api/users/u1", Capability.MANAGE_MEMBERS),
        ("GET", "/api/apis", Capability.READ),
        # Signing in cannot require being signed in.
        ("POST", "/api/auth/login", None),
        ("GET", "/api/health", None),
        # The interface is not the data.
        ("GET", "/index.html", None),
    ],
)
def test_a_route_needs_what_it_should(method, path, expected):
    assert capability_for(method, path) is expected


def test_no_write_route_settles_for_read():
    """The hole this table exists to close.

    Before it, `require_admin` gated two things and every other write was open
    to anybody signed in. A write that resolves to READ would be that hole
    reopened, quietly.
    """
    for rule in RULES:
        if rule.capability is Capability.READ:
            assert not (rule.methods & WRITE_METHODS), (
                f"rule {rule.pattern} lets a write through on READ"
            )


def test_nothing_falls_through_to_allowed():
    """A route nobody classified must still need something.

    The last rule is a catch-all on purpose; this asserts it is still there,
    because the failure mode of losing it is a new endpoint that needs nothing.
    """
    for path in ("/api/something/nobody/wrote", "/api/x", "/api/"):
        for method in ("GET", "POST", "PUT", "DELETE"):
            assert capability_for(method, path) is not None, f"{method} {path}"


# ---------------------------------------------------------------------------
# The platform, which is not a workspace
# ---------------------------------------------------------------------------


def test_working_for_a_customer_is_the_common_case():
    """NULL is almost every row, and it may do nothing to the platform."""
    assert platform_capabilities_for(None) == frozenset()
    assert works_for_the_platform(None) is False


def test_support_can_look_at_the_estate_and_change_nothing():
    """The person who answers the customer.

    Notably cannot grant themselves access: granting is what somebody else does
    for them, which is the whole reason it is worth recording.
    """
    held = platform_capabilities_for("support")
    assert held == frozenset({P.VIEW_ESTATE})
    assert P.GRANT_ACCESS not in held
    assert P.PROVISION_TENANT not in held


def test_platform_admin_provisions_and_grants():
    held = platform_capabilities_for("admin")
    assert {
        P.PROVISION_TENANT, P.GRANT_ACCESS, P.MANAGE_PLATFORM_PEOPLE, P.CURATE_STORE,
    } <= held


def test_no_platform_role_can_read_customer_data():
    """The property the whole arrangement exists for.

    Platform capabilities and workspace capabilities are separate enums, so a
    platform role cannot satisfy a workspace check even by accident. Reading a
    customer's configuration goes through a staff grant — for `admin` too.
    """
    for role in PLATFORM_CAPABILITIES:
        held = platform_capabilities_for(role)
        assert not (set(held) & set(Capability)), (
            f"{role} holds something from the workspace vocabulary"
        )


def test_the_two_vocabularies_do_not_overlap():
    """If a value appeared in both, one check could satisfy the other."""
    assert not ({c.value for c in Capability} & {p.value for p in P})


def test_the_platform_namespace_is_gated_by_a_platform_capability():
    """And never falls through to a workspace rule, whatever the method."""
    for method in ("GET", "POST", "PUT", "DELETE"):
        needed = capability_for(method, "/api/platform/organisations")
        assert isinstance(needed, P), f"{method} fell through to {needed!r}"


# ---------------------------------------------------------------------------
# The console route, refused before the database ever has to refuse
# ---------------------------------------------------------------------------


def test_the_console_routes_refuse_somebody_who_works_for_a_customer(tmp_path):
    """Refused by the route, before the database role ever has to refuse.

    Two layers, and this is the outer one. It exists so the answer is a sentence
    rather than a driver error — the layer that *holds* is the grant, which is
    the subject of every other test in this file.
    """
    from fastapi.testclient import TestClient

    from lab.access import accounts
    from lab.workbench.app import create_app

    if not accounts.available(tmp_path):
        pytest.skip("needs the db extra")

    client = TestClient(create_app(tmp_path))
    accounts.create_account(
        tmp_path, "customer@acme.invalid", "a-long-enough-password", name="Ana"
    )
    client.post("/api/auth/login", json={
        "user": "customer@acme.invalid", "password": "a-long-enough-password",
    })

    for path in ("/api/platform/organisations", "/api/platform/access"):
        refused = client.get(path)
        assert refused.status_code == 403, path
        assert "work for a customer" in refused.json()["detail"]


def test_the_console_of_a_laptop_is_its_operators(tmp_path):
    """The "no accounts, one local operator" door reaches the laptop's estate.

    An installation with nobody in it is somebody on their own laptop, and the
    estate on it -- the organisations it provisions, the payments it records --
    is theirs, for the reason the Store on it is (Proposal 0017 (a)). What stays
    closed is a grant into a customer: that is what somebody *else* records.
    """
    from fastapi.testclient import TestClient

    from lab.workbench.app import create_app

    client = TestClient(create_app(tmp_path))
    assert client.get("/api/apis").status_code == 200, "the local door should be open"
    assert client.get("/api/platform/organisations").status_code == 200
    assert client.get("/api/platform/payments").status_code == 200
