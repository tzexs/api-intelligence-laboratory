"""Recording what somebody put in, one input at a time.

The reason the database exists. A stored configuration says what a person
arrived at; this says what they tried, which form they were on, how it ended,
and — when it ended badly — the sentence Forge API showed them.

**What is kept, and what is not.** Every field goes through :func:`classify`
before it is written:

``enum``/``number``/``host``/``url``/``reference``
    kept verbatim. None of them can be a secret: a reference is safe by
    construction, and the rest are the vocabulary of an integration.
``free_text``
    hashed, never stored. A notes box is where somebody writes something
    personal without thinking about it.
``refused``
    neither stored nor hashed. A field whose *name* looks like a credential is
    recorded as having been present and nothing else — not the value, not a
    digest of it. A hash of a password is still a password-shaped thing to
    attack, and there is no research question that needs one.

**It never gets in the way.** A failure to record is swallowed: telemetry that
can break a create flow is worse than no telemetry. And with no database
configured, every function here is a no-op — the instrument works identically
with the mirror switched off.

**Every event belongs to a workspace, including the ones nobody can attribute.**
An event recorded before ``bench db sync`` has run has no workspace to name, and
it is still a true event. It goes to the unattributed workspace rather than to
NULL, because NULL is the one value the isolation column cannot hold — see
:data:`lab.db.engine.UNATTRIBUTED_SLUG`.
"""

from __future__ import annotations

import hashlib
import re
from datetime import UTC, datetime
from typing import Any

#: Field names whose value never reaches this module twice: `password`,
#: `client_secret`, `api_key`, `token`, `authorization`.
#:
#: Narrower than the first version of this pattern, which matched any `auth*`
#: and so refused `auth_mode` — an enum, and one of the most interesting columns
#: in the whole table. Refusing too much is not free: it looks safe and quietly
#: destroys the measurement the table exists to make.
_CREDENTIAL_NAME = re.compile(
    r"(pass(word|wd)?|secret|token|credential|api[_-]?key|^authorization$)", re.I
)

#: Field names whose value is a *reference*, which is safe to keep whole. Checked
#: after the credential test, because `auth_secret_ref` matches both and the
#: safer reading has to win... except that a reference genuinely is safe, and
#: keeping it is the difference between knowing which vault people use and not.
_REFERENCE_NAME = re.compile(r"(_ref$|_reference$|^ref$|secret_ref)", re.I)

_HOST = re.compile(r"^[a-z0-9.-]+\.[a-z]{2,}$", re.I)
_ENUMISH = re.compile(r"^[a-z0-9_.:-]{1,48}$", re.I)

#: Enough of a value to be worth analysing, short enough not to become storage.
MAX_VALUE_LENGTH = 200


def _digest(value: str) -> bytes:
    return hashlib.sha256(value.encode("utf-8")).digest()


def classify(field: str, value: Any) -> tuple[str, str | None, bytes | None]:
    """``(value_class, value, value_hash)`` — the whole retention policy, once.

    Called before anything is written, and the only place that decides what a
    value is. One function rather than a rule per call site: a second opinion
    about what counts as free text is how a password ends up in a column.
    """
    if value is None or isinstance(value, bool):
        return "enum", str(value).lower() if value is not None else None, None
    if isinstance(value, (int, float)):
        return "number", str(value), None

    if isinstance(value, (list, tuple)):
        # A list of hosts or scopes. Classified by its members, joined, so the
        # shape survives without inventing a second table.
        parts = [str(v) for v in value][:12]
        classes = {classify(field, part)[0] for part in parts}
        if classes <= {"host", "enum", "number", "url"}:
            return "enum", ", ".join(parts)[:MAX_VALUE_LENGTH], None
        return "free_text", None, _digest(", ".join(parts))

    if isinstance(value, dict):
        # Keys are structure, values are anything. Only the keys are kept.
        return "enum", ", ".join(sorted(map(str, value))[:12])[:MAX_VALUE_LENGTH], None

    text = str(value)
    if _REFERENCE_NAME.search(field):
        return "reference", text[:MAX_VALUE_LENGTH], None
    if _CREDENTIAL_NAME.search(field):
        # Present, and that is all this table will ever know about it.
        return "refused", None, None
    if not text.strip():
        return "enum", "", None
    if text.startswith(("http://", "https://")):
        return "url", text[:MAX_VALUE_LENGTH], None
    if _HOST.match(text):
        return "host", text[:MAX_VALUE_LENGTH], None
    if _ENUMISH.match(text):
        return "enum", text, None
    return "free_text", None, _digest(text)


def record_event(
    engine: Any,
    *,
    workspace_id: int | None = None,
    user_key: str | None = None,
    surface: str,
    action: str,
    object_type: str | None = None,
    object_key: str | None = None,
    outcome: str | None = None,
    error: str | None = None,
    duration_ms: int | None = None,
    fields: dict[str, Any] | None = None,
) -> int | None:
    """Write one event and its fields. Returns the id, or ``None`` if it could not.

    Never raises. Telemetry that can break a create flow is worse than no
    telemetry, so a database that is down loses the observation and nothing
    else — the same trade the redactor makes when a value is too short to mask:
    say less rather than do damage.
    """
    if engine is None:
        return None
    try:
        from sqlalchemy import select

        from lab.db.engine import session_scope, unattributed_workspace_id
        from lab.db.models import AppUser, InputEvent, InputField

        # An event with no workspace still has to land in one: `workspace_id` is
        # what row-level security filters on, and an enforced policy refuses a
        # NULL rather than storing an invisible row. See `UNATTRIBUTED_SLUG`.
        if workspace_id is None:
            workspace_id = unattributed_workspace_id(engine)

        with session_scope(engine, workspace_id) as session:
            # The caller passes whatever identifies the person in *their* store:
            # `db:<id>` for a database account, a slug for a declared one. Both
            # resolve here rather than at four call sites, and an id that
            # resolves to nobody leaves the event attributed to nobody — which
            # is true, and better than dropping the event.
            user_id = None
            if user_key and str(user_key).startswith("db:"):
                try:
                    user_id = int(str(user_key).removeprefix("db:"))
                except ValueError:
                    user_id = None
            elif user_key:
                user_id = session.execute(
                    select(AppUser.id).filter_by(user_key=user_key)
                ).scalar_one_or_none()

            event = InputEvent(
                workspace_id=workspace_id,
                user_id=user_id,
                surface=surface[:48],
                action=action[:24],
                object_type=(object_type or None),
                object_key=(object_key or None),
                outcome=(outcome or None),
                error=(error or None)[:2000] if error else None,
                duration_ms=duration_ms,
                at=datetime.now(UTC),
            )
            session.add(event)
            session.flush()

            for name, raw in (fields or {}).items():
                value_class, value, digest = classify(str(name), raw)
                session.add(InputField(
                    event_id=event.id,
                    field=str(name)[:80],
                    value_class=value_class,
                    value=value,
                    value_hash=digest,
                    revisions=0,
                ))
            return event.id
    except Exception:
        # Deliberately silent, and deliberately broad. See the docstring.
        return None


__all__ = ["MAX_VALUE_LENGTH", "classify", "record_event"]
