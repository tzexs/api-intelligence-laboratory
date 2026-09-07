"""Recording what changed, and who changed it.

The counterpart to :mod:`lab.db.telemetry`, and deliberately not the same
module, because the two carry opposite guarantees.

``telemetry.record_event``
    Takes an *engine*, opens its own transaction, and **swallows every
    failure**. Telemetry that can break a create flow is worse than no
    telemetry.
``audit.record_change``
    Takes a *session* — the caller's, mid-flight — and **raises**. It is
    written inside the same transaction as the change it describes, so the two
    commit together or neither does. An audit trail that is missing the rows
    somebody would most want to hide is not an audit trail.

That single difference is why this is forty lines rather than a flag on the
other function: a flag would put both behaviours one typo apart.

**No value that could be a credential is stored**, exactly as in telemetry, and
by calling the same :func:`~lab.db.telemetry.classify`. An audit trail is not a
reason to start keeping secrets: "who changed the API key reference, and when"
is answerable without ever holding a value, and two digests differing is proof
that something changed without saying what it became.
"""

from __future__ import annotations

from typing import Any

from lab.db.telemetry import classify

#: What a change can be. Closed, so a free-string action space cannot grow one
#: verb per call site.
CREATED = "created"
UPDATED = "updated"
DELETED = "deleted"
MEMBER_ADDED = "member_added"
MEMBER_REMOVED = "member_removed"
ROLE_CHANGED = "role_changed"

ACTIONS: frozenset[str] = frozenset({
    CREATED, UPDATED, DELETED, MEMBER_ADDED, MEMBER_REMOVED, ROLE_CHANGED,
})


def changed_fields(
    before: dict[str, Any] | None, after: dict[str, Any] | None
) -> dict[str, tuple[Any, Any]]:
    """``{field: (from, to)}`` for the keys whose value actually moved.

    Unchanged fields are left out rather than recorded as no-ops: a change log
    where every row lists forty columns is one nobody reads.
    """
    before, after = before or {}, after or {}
    moved = {}
    for key in sorted(set(before) | set(after)):
        was, now = before.get(key), after.get(key)
        if was != now:
            moved[key] = (was, now)
    return moved


def resolve_user_id(session: Any, actor_key: str | None) -> int | None:
    """The `app_user` row behind a session subject, when there is one.

    ``db:<id>`` names it directly. A declared account's id is its `user_key` in
    the mirror, which the sync writes; before the first sync there is no row,
    and the change keeps the key and no id -- which is the state the column is
    nullable for. One function, so the Store's holdings and the record's
    attribution cannot disagree about who a subject is.
    """
    if not actor_key:
        return None
    from sqlalchemy import select  # noqa: PLC0415

    from lab.db.models import AppUser  # noqa: PLC0415

    if actor_key.startswith("db:"):
        try:
            candidate = int(actor_key.removeprefix("db:"))
        except ValueError:
            return None
        return session.execute(
            select(AppUser.id).filter_by(id=candidate)
        ).scalar_one_or_none()
    return session.execute(
        select(AppUser.id).filter_by(user_key=actor_key).order_by(AppUser.id)
    ).scalars().first()


def record_change(
    session: Any,
    *,
    workspace_id: int,
    object_type: str,
    action: str,
    actor_user_id: int | None = None,
    actor_key: str | None = None,
    actor_agent_id: int | None = None,
    object_id: int | None = None,
    object_key: str | None = None,
    before: dict[str, Any] | None = None,
    after: dict[str, Any] | None = None,
) -> int:
    """Write one change and the fields that moved. Returns the event id.

    Deliberately raises rather than returning ``None``: every caller is inside a
    transaction that should not commit if this row could not be written.
    """
    from lab.db.models import ChangeEvent, ChangeField  # noqa: PLC0415

    if action not in ACTIONS:
        raise ValueError(
            f"{action!r} is not a change action. The vocabulary is closed: "
            f"{', '.join(sorted(ACTIONS))}."
        )

    event = ChangeEvent(
        workspace_id=workspace_id,
        actor_user_id=actor_user_id,
        actor_agent_id=actor_agent_id,
        actor_key=(actor_key or None),
        object_type=object_type[:32],
        object_id=object_id,
        object_key=(object_key or None),
        action=action,
    )
    session.add(event)
    session.flush()

    for field, (was, now) in changed_fields(before, after).items():
        # Classified on the *new* value, and the old one is put through the same
        # decision. A field that is safe to keep is safe in both directions; one
        # that is not is a digest in both, so "it changed" survives even where
        # "to what" does not.
        value_class, to_value, to_hash = classify(str(field), now)
        _, from_value, from_hash = classify(str(field), was)
        session.add(ChangeField(
            event_id=event.id,
            field=str(field)[:80],
            value_class=value_class,
            from_value=from_value,
            to_value=to_value,
            from_hash=from_hash,
            to_hash=to_hash,
        ))
    return int(event.id)


__all__ = [
    "ACTIONS", "CREATED", "DELETED", "MEMBER_ADDED", "MEMBER_REMOVED",
    "ROLE_CHANGED", "UPDATED", "changed_fields", "record_change",
]
