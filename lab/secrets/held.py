"""A typed password, held by Forge API and sealed with a key that lives elsewhere.

Proposal 0018 §3.4. Every model in this repository is built so that no field a
credential value could occupy exists, and that stays true: a typed password is
not a field on a connection. It is a row of its own, ``held_secret``, holding
ciphertext and the reference of the key that sealed it, and the connection
names it the way it names any other credential -- by reference,
``held:connection/<id>``. Everything downstream (the probe, a dataset preview,
a load, the status pills, the redactor) resolves that reference through the
same resolver as ``env:`` or ``azure:``, so there is no second path a value
could take and nothing to keep in step.

**The key is a secret like every other.** It is reached by reference through
the resolver -- ``env:LAB_HELD_SECRET_KEY`` unless ``LAB_HELD_SECRET_KEY_REF``
names somewhere else, a Key Vault entry in production -- and never held. That
was the owner's answer, *"a chave vive em secrets"*, and it settles the two
questions that stood beside it. A database backup carries ciphertext and no
key, so a restore without the key renders every held password as
*unresolved*, naming the key's reference, and never as *absent*. And a
workspace that must not hold passwords names no key: sealing needs it, so a
typed password is refused at save time with a sentence that says so, and a
reference is the only path -- which is the enterprise setting, with no
setting.

Sealing is Fernet (AES-128-CBC with an HMAC, from ``cryptography``), the key
derived from whatever string the reference holds with HKDF-SHA256. The
material should be long and random; it is not a passphrase anybody remembers.

What this provider is *not*: a vault. It cannot be browsed, it holds nothing
that was not typed on a connection form, and a reference to it in an export
resolves to *absent* on any other installation -- an export never carries a
value, so the password is typed again where it is needed.
"""

from __future__ import annotations

import base64
import os
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from lab.runtime.secrets import (
    MIN_REDACTABLE_LENGTH,
    SecretConfigurationError,
    SecretRef,
    SecretState,
    SecretStatus,
    SecretUnavailable,
    default_resolver,
)
from lab.runtime.secrets.registry import known_providers, register_provider

#: The provider id: ``held:connection/<id>``.
PROVIDER = "held"

#: The environment variable that names *where the key lives*, as a secret
#: reference. Not the key. Locally the default is enough; a deployment points
#: it at a vault entry and the key never touches an environment block.
KEY_REF_VARIABLE = "LAB_HELD_SECRET_KEY_REF"
DEFAULT_KEY_REF = "env:LAB_HELD_SECRET_KEY"

#: A password typed on a form and not saved yet. The form carries the value
#: and the probe is handed it directly; nothing is held under this reference,
#: and resolving it by name is refused.
DRAFT_REFERENCE = f"{PROVIDER}:draft"

#: Domain separation for the derived key. Changing it retires every sealed
#: value, which is why it is versioned.
_INFO = b"forge-api held secret v1"


def now() -> datetime:
    return datetime.now(UTC)


class HeldSecretError(RuntimeError):
    """Sealing or opening could not happen, said readably. Never carries a value."""


# ---------------------------------------------------------------------------
# The key
# ---------------------------------------------------------------------------


def key_reference() -> str:
    """Where the key lives, in provider form. A ``held:`` key would be circular."""
    ref = os.environ.get(KEY_REF_VARIABLE, "").strip() or DEFAULT_KEY_REF
    if ref.startswith(f"{PROVIDER}:"):
        raise HeldSecretError(
            f"{KEY_REF_VARIABLE} names {ref!r}, and the key that seals held passwords "
            f"cannot itself be held. Point it at an environment variable or a vault."
        )
    return ref


def key_state() -> SecretState:
    """Present, absent or unresolved, through the same resolver as everything."""
    try:
        ref = key_reference()
    except HeldSecretError as exc:
        return SecretState(SecretStatus.UNRESOLVED, str(exc), provider=PROVIDER)
    return default_resolver().status(ref)


def _key_material(resolve: Callable[[str], str | None] | None = None) -> tuple[str, str]:
    """The key, resolved now. Raises rather than degrading; the caller says why."""
    ref = key_reference()
    resolver = resolve or default_resolver().resolve
    try:
        material = resolver(ref)
    except (SecretUnavailable, SecretConfigurationError) as exc:
        raise HeldSecretError(
            f"the key at {ref!r} could not be read: {exc}. A typed password is sealed "
            f"with it, so until it resolves, give a reference instead of typing one."
        ) from exc
    if not material:
        raise HeldSecretError(
            f"no key is available at {ref!r}, so a typed password cannot be sealed. "
            f"Set it -- a long random string -- or point {KEY_REF_VARIABLE} at a "
            f"reference where one lives; or give a reference to the password instead "
            f"of typing it. A workspace that must not hold passwords leaves the key "
            f"unset, and this refusal is that setting."
        )
    return ref, material


def _fernet(material: str) -> Any:
    from cryptography.fernet import Fernet  # noqa: PLC0415
    from cryptography.hazmat.primitives import hashes  # noqa: PLC0415
    from cryptography.hazmat.primitives.kdf.hkdf import HKDF  # noqa: PLC0415

    derived = HKDF(
        algorithm=hashes.SHA256(), length=32, salt=None, info=_INFO,
    ).derive(material.encode("utf-8"))
    return Fernet(base64.urlsafe_b64encode(derived))


# ---------------------------------------------------------------------------
# Sealing
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Sealed:
    """Ciphertext and the reference of the key that made it. Never the value."""

    ciphertext: str
    key_ref: str


def seal(value: str, *, resolve: Callable[[str], str | None] | None = None) -> Sealed:
    """A typed password, sealed under the workspace's key.

    Refuses before touching the key when the value could not be hidden
    afterwards: the redactor cannot mask anything shorter than
    :data:`MIN_REDACTABLE_LENGTH`, and a password it cannot mask is one that
    would be written into evidence and logs verbatim the first time a driver
    quoted it.
    """
    if not value:
        raise HeldSecretError("a typed password cannot be empty")
    if len(value) < MIN_REDACTABLE_LENGTH:
        raise HeldSecretError(
            f"a typed password has to be at least {MIN_REDACTABLE_LENGTH} characters: "
            f"the redactor cannot mask a shorter one, and it would be written into "
            f"evidence and logs verbatim the first time a driver quoted it."
        )
    ref, material = _key_material(resolve)
    token = _fernet(material).encrypt(value.encode("utf-8")).decode("ascii")
    return Sealed(ciphertext=token, key_ref=ref)


def unseal(ciphertext: str, *, resolve: Callable[[str], str | None] | None = None) -> str:
    """The value, opened now. Only ever called from the path that connects."""
    from cryptography.fernet import InvalidToken  # noqa: PLC0415

    ref, material = _key_material(resolve)
    try:
        return _fernet(material).decrypt(ciphertext.encode("ascii")).decode("utf-8")
    except InvalidToken as exc:
        raise HeldSecretError(
            f"the key at {ref!r} does not open this password: it was sealed under a "
            f"different key. Type the password again on the connection, or restore "
            f"the key it was sealed with."
        ) from exc


# ---------------------------------------------------------------------------
# References and rows
# ---------------------------------------------------------------------------


def path_for_connection(connection_id: str) -> str:
    return f"connection/{connection_id}"


def reference_for_connection(connection_id: str) -> str:
    """What a connection with a typed password names as its ``secret_ref``."""
    return f"{PROVIDER}:{path_for_connection(connection_id)}"


def is_held(reference: str | None) -> bool:
    return bool(reference) and str(reference).startswith(f"{PROVIDER}:")


def _find(session: Any, workspace_id: int, path: str) -> Any:
    from sqlalchemy import select  # noqa: PLC0415

    from lab.db.models import HeldSecret  # noqa: PLC0415

    return session.execute(
        select(HeldSecret).filter_by(workspace_id=workspace_id, path=path)
    ).scalar_one_or_none()


def store(
    session: Any, workspace_id: int, path: str, sealed: Sealed, *,
    connection_id: int | None = None, actor: int | None = None,
) -> None:
    """Write or replace the row under ``path``, inside the caller's transaction.

    Inside the caller's transaction on purpose: a connection and the password
    it holds are one write, and a password that landed without its connection
    -- or the reverse -- would be exactly the half-state the reference is
    there to prevent.
    """
    from lab.db.models import HeldSecret  # noqa: PLC0415

    row = _find(session, workspace_id, path)
    if row is None:
        row = HeldSecret(workspace_id=workspace_id, path=path, created_by_id=actor)
        session.add(row)
    row.ciphertext = sealed.ciphertext
    row.key_ref = sealed.key_ref
    row.connection_id = connection_id
    row.updated_by_id = actor
    row.updated_at = now()
    session.flush()


def release(session: Any, workspace_id: int, path: str) -> bool:
    """Delete the row under ``path`` if there is one. ``True`` if there was."""
    row = _find(session, workspace_id, path)
    if row is None:
        return False
    session.delete(row)
    session.flush()
    return True


def count(records: Any) -> int:
    """How many passwords this workspace holds. A number, for the secrets screen."""
    from sqlalchemy import func, select  # noqa: PLC0415

    from lab.db.models import HeldSecret  # noqa: PLC0415

    with records.session() as session:
        return int(session.execute(
            select(func.count(HeldSecret.id)).filter_by(workspace_id=records.workspace_id)
        ).scalar_one())


# ---------------------------------------------------------------------------
# The provider
# ---------------------------------------------------------------------------

#: How the provider reaches the workspace's rows. Installed by the workbench
#: at construction (:func:`install`); read at call time, so a resolver built
#: before the last install still follows it. ``None`` until then, which the
#: provider reports as *unresolved* rather than guessing a database.
_source: Callable[[], Any] | None = None


class HeldSecretProvider:
    """``held:`` -- what Forge API holds, sealed. Two questions, kept apart.

    ``status`` reads the row and the key's *status*, never the value.
    ``resolve`` opens the row under the key, on the path that connects. The
    resolver holds nothing from here in memory: ``cacheable`` is false because
    a password replaced on the form must be the one the next probe presents.
    """

    id = PROVIDER
    label = "Held by Forge API"
    package = None
    cacheable = False

    def __init__(self, resolve_key: Callable[[str], str | None] | None = None) -> None:
        self._resolve_key = resolve_key

    @staticmethod
    def _row(ref: SecretRef) -> Any:
        if _source is None:
            raise SecretUnavailable(
                f"nothing held can be read here: no workspace is open in this "
                f"process, so {ref.raw!r} has nowhere to be looked up"
            )
        records = _source()
        with records.session() as session:
            row = _find(session, records.workspace_id, ref.path)
            if row is None:
                return None
            return Sealed(ciphertext=row.ciphertext, key_ref=row.key_ref)

    def status(self, ref: SecretRef) -> SecretState:
        if ref.raw == DRAFT_REFERENCE:
            return SecretState(
                SecretStatus.PRESENT, "a password typed on the form, not saved yet",
                ref=ref.raw, provider=self.id,
            )
        try:
            found = self._row(ref)
        except SecretUnavailable as exc:
            return SecretState(SecretStatus.UNRESOLVED, str(exc), ref=ref.raw, provider=self.id)
        if found is None:
            return SecretState(
                SecretStatus.ABSENT,
                f"nothing is held at {ref.raw}: no password was typed for it on this "
                f"installation. An export never carries one, so it is typed again "
                f"where it is needed.",
                ref=ref.raw, provider=self.id,
            )
        key = key_state()
        if key.status is not SecretStatus.PRESENT:
            return SecretState(
                SecretStatus.UNRESOLVED,
                f"a password is held, but the key at {key.ref or key_reference()} that "
                f"sealed it is {key.status}: {key.detail}",
                ref=ref.raw, provider=self.id,
            )
        return SecretState(
            SecretStatus.PRESENT,
            f"held by Forge API, sealed with the key at {found.key_ref}. The value is "
            f"never displayed, logged or exported.",
            ref=ref.raw, provider=self.id,
        )

    def resolve(self, ref: SecretRef) -> str | None:
        if ref.raw == DRAFT_REFERENCE:
            raise SecretUnavailable(
                "a draft password is presented by the form that carries it, and is "
                "never resolved by name"
            )
        found = self._row(ref)
        if found is None:
            return None
        try:
            return unseal(found.ciphertext, resolve=self._resolve_key)
        except HeldSecretError as exc:
            raise SecretUnavailable(str(exc)) from exc


def install(source: Callable[[], Any]) -> None:
    """Point ``held:`` at a workspace's rows, and make the provider known.

    Called by the workbench at construction. Registration is once per
    process; the source follows the latest call, which is what two workbenches
    over one root in a test process want and what a deployment never meets.
    """
    global _source
    _source = source
    if PROVIDER not in known_providers():
        register_provider(PROVIDER, HeldSecretProvider)


__all__ = [
    "DEFAULT_KEY_REF",
    "DRAFT_REFERENCE",
    "KEY_REF_VARIABLE",
    "PROVIDER",
    "HeldSecretError",
    "HeldSecretProvider",
    "Sealed",
    "count",
    "install",
    "is_held",
    "key_reference",
    "key_state",
    "path_for_connection",
    "reference_for_connection",
    "release",
    "seal",
    "store",
    "unseal",
]
