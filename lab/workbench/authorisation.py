"""Which capability each route needs, as one table rather than 56 decorators.

A decorator per route is a permission model you cannot read: it is spread over
two thousand lines, and the failure mode is a new route that silently needs
nothing. This is the same shape `lab.db.telemetry.classify` uses for the
retention policy — one place that decides, so a second opinion cannot exist.

**First match wins, so order is meaning.** The specific rules are above the
general ones, and the last two are catch-alls: a write nobody classified needs
``EDIT``, and a read needs ``READ``. Nothing falls through to "allowed".

The rules worth reading twice are the ones that separate acts that look alike:

``preview`` vs ``execute``
    ``preview`` resolves the request and sends nothing — ``PLAN``. ``execute``
    sends, spends the budget and touches a third party's production system —
    ``EXECUTE``. That distinction is the whole reason `member` and `operator`
    are different roles.
``datasets/preview``
    Looks like a read and runs SQL on the customer's warehouse. ``EXECUTE``.
``library/submit`` vs ``library/approve``
    Asking to publish is editing. Approving is ``CURATE_STORE``, a *platform*
    capability: the Store is offered to every organisation on the installation,
    so what goes into it is the application owner's decision and not a
    workspace admin's.
"""

from __future__ import annotations

from dataclasses import dataclass

from lab.access.permissions import Capability, PlatformCapability

_C = Capability

#: Methods that change something. Everything else is a read.
WRITE_METHODS: frozenset[str] = frozenset({"POST", "PUT", "PATCH", "DELETE"})

#: Any method.
ANY: frozenset[str] = frozenset()


@dataclass(frozen=True)
class Rule:
    """``capability is None`` means the route needs none — it is how you sign in.

    The capability may be a :class:`PlatformCapability` instead, and the two are
    deliberately not interchangeable: one is what somebody may do inside a
    customer's workspace, the other is what they may do to the estate of
    workspaces. Keeping them in separate enums is what stops a workspace role
    from accidentally satisfying a platform check.
    """

    methods: frozenset[str]
    pattern: tuple[str, ...]
    capability: Capability | PlatformCapability | None


def _rule(
    methods: frozenset[str],
    path: str,
    capability: Capability | PlatformCapability | None,
) -> Rule:
    return Rule(methods, tuple(s for s in path.strip("/").split("/") if s), capability)


W = WRITE_METHODS

RULES: tuple[Rule, ...] = (
    # -- open: signing in cannot require being signed in -------------------
    _rule(ANY, "health", None),
    _rule(ANY, "auth", None),
    _rule(ANY, "account", None),
    # Somebody arriving on an invitation link has no account yet. Requiring one
    # would close the only door into a tenant that was just provisioned for
    # them; the token in the path is the credential, matched against a digest.
    _rule(ANY, "invitations", None),

    # -- the console: metadata about customers, never customers' data ------
    #
    # Above everything else, because `/api/platform/...` must never fall through
    # to a workspace rule. A platform route is answered by a platform role or by
    # nobody.
    # Recording a payment and marking it paid is provisioning a customer.
    _rule(W, "platform/payments", PlatformCapability.PROVISION_TENANT),
    _rule(ANY, "platform", PlatformCapability.VIEW_ESTATE),

    # -- the acts that reach somebody else's system ------------------------
    _rule(W, "apis/*/endpoints/*/execute", _C.EXECUTE),
    # The sanity check of 0016 §4.2: six requests are still requests.
    _rule(W, "apis/*/test", _C.EXECUTE),
    _rule(W, "apis/*/endpoints/*/preview", _C.PLAN),
    # Saying a POST reads widens, by one endpoint, what may be sent. Named
    # here rather than left to the catch-all, because "who may do this" is
    # the first question anybody asks of an exception to the method rule.
    _rule(W, "apis/*/endpoints/*/reads-despite-method", _C.EDIT),
    # Resolving a plan is the preview over several requests, and sends nothing.
    _rule(W, "projects/*/ingestion-plans/*/resolve", _C.PLAN),
    _rule(W, "projects/*/plans/*/run", _C.EXECUTE),
    _rule(W, "datasets/preview", _C.EXECUTE),
    _rule(W, "datasets/*/preview", _C.EXECUTE),

    # -- credentials and the systems they open -----------------------------
    _rule(ANY, "secrets/browse", _C.MANAGE_SECRETS),
    _rule(W, "secrets", _C.MANAGE_SECRETS),
    _rule(W, "connections", _C.MANAGE_CONNECTIONS),
    _rule(W, "destinations", _C.MANAGE_CONNECTIONS),
    _rule(W, "profiles", _C.MANAGE_SECRETS),

    # -- crossing the organisation boundary --------------------------------
    #
    # Everything that decides what the Store offers. Platform capabilities,
    # because the Store crosses every organisation on the installation; the
    # review queue is read under the same rule, since it lists what has not
    # been decided yet and that is the curator's to see.
    _rule(ANY, "library/review", PlatformCapability.CURATE_STORE),
    _rule(W, "library/*/approve", PlatformCapability.CURATE_STORE),
    _rule(W, "library/*/reject", PlatformCapability.CURATE_STORE),
    _rule(W, "store/*/prepare", PlatformCapability.CURATE_STORE),
    _rule(W, "store/*/approve", PlatformCapability.CURATE_STORE),
    _rule(W, "store/*/decline", PlatformCapability.CURATE_STORE),
    # Building a catalog entry by hand, from the queue, is approving it: the
    # API it creates is vouched for and the listing becomes its. Reading what
    # the form would start from is a read, and falls through to the catch-all.
    _rule(W, "store/*/build", PlatformCapability.CURATE_STORE),

    # -- the Store -----------------------------------------------------------
    #
    # Taking a listing into your own library, and putting it back, are edits to
    # the workspace's record of who holds what. Written out even though the
    # catch-all would say the same, because "what does the take button need" is
    # a question this table should answer by name.
    _rule(W, "store/*/take", _C.EDIT),
    _rule(W, "store/*/release", _C.EDIT),

    # -- people ------------------------------------------------------------
    _rule(W, "users", _C.MANAGE_MEMBERS),

    # -- the catch-alls. Nothing falls past these. -------------------------
    _rule(W, "", _C.EDIT),
    _rule(ANY, "", _C.READ),
)


def _matches(rule: Rule, method: str, segments: tuple[str, ...]) -> bool:
    if rule.methods and method not in rule.methods:
        return False
    if len(rule.pattern) > len(segments):
        return False
    return all(p in ("*", s) for p, s in zip(rule.pattern, segments, strict=False))


def capability_for(
    method: str, path: str
) -> Capability | PlatformCapability | None:
    """What this request needs, or ``None`` for a route that needs nothing.

    ``path`` is the full request path; anything outside ``/api/`` is the static
    interface and needs nothing — the data behind it is what is protected, not
    the page that draws it.
    """
    if not path.startswith("/api/"):
        return None
    segments = tuple(s for s in path.removeprefix("/api/").split("/") if s)
    for rule in RULES:
        if _matches(rule, method.upper(), segments):
            return rule.capability
    # Unreachable: the last rule matches everything. Kept as a refusal rather
    # than a fall-through, because "unreachable" is a claim and this is cheap.
    return Capability.READ


__all__ = ["ANY", "RULES", "WRITE_METHODS", "Rule", "capability_for"]
