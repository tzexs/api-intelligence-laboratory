"""Signing up and signing in against the database.

This is the **platform** login: who may open Forge API. It is not, and must
never be confused with, an authentication profile — the credential
Forge API presents to a provider. An account never reaches an API; a profile
never signs anybody in. Two words that sound alike, two systems that do not
touch.

Three doors, all ending in the same place:

``sign_up`` + ``confirm``
    An address and a password the person invents at the form, then a link in
    their inbox. Until they click it the account exists and cannot sign in: an
    unverified address is a claim, not an identity.

``sign_in``
    Email and password, verified against a PBKDF2 digest.

``sign_in_with_provider``
    Google or Microsoft told us which verified address is knocking. If an
    account has it, they are signed in; if none does, one is created — already
    confirmed, because the provider has done the confirming.

**The password is stored as a verifier, not as a secret.** Everywhere else in
Forge API a credential is *named* rather than kept, because it exists
somewhere else and copying it would be strictly worse. A sign-up password exists
nowhere else — the person made it up at the form — so there is nothing to name.
The choice is a hash or no sign-up, and what is stored cannot be sent anywhere,
cannot authenticate against anything else, and is useless without the password
that produced it.
"""

from __future__ import annotations

import hashlib
import re
import secrets as secrets_mod
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from lab.access.model import ADMIN, ROLES, USER, slugify
from lab.access.registry import AccessError
from lab.access.session import hash_password, verify_password

#: How long a confirmation link works. A day: long enough for somebody to find
#: the email tomorrow morning, short enough that a leaked inbox is not a
#: permanent way in.
CONFIRMATION_TTL = timedelta(hours=24)

#: The shortest password this will accept. Not a policy engine — no character
#: classes, no rotation, no "must contain a symbol", all of which push people
#: towards `Password1!` — just a floor low enough to be honest and high enough
#: to matter.
MIN_PASSWORD_LENGTH = 10

_EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")

LOCAL = "local"
GOOGLE = "google"
MICROSOFT = "microsoft"


class SignUpRefused(AccessError):
    """The account could not be created, and the message says which of the reasons."""


class SignInRefused(AccessError):
    """The sign-in did not succeed. Says which of the reasons, on purpose.

    This is a local research instrument, not a public login form: hiding whether
    the address exists buys nothing against somebody who can read the database
    anyway, and costs the operator the one fact that fixes the problem — most
    often "you have not confirmed your email yet", which no amount of retyping
    will cure.
    """


@dataclass(frozen=True)
class Account:
    """A signed-in identity, from the database. Never carries a password."""

    id: int
    key: str
    name: str
    email: str
    role: str
    provider: str
    confirmed: bool
    #: NULL for everybody who works for a customer, which is almost everybody.
    #: Carried here because the interface and the middleware both ask the
    #: signed-in account what it may do, and a field this object does not have
    #: reads as "no platform role" rather than as a bug — which is exactly what
    #: happened: the Console entry never appeared, and nothing was wrong except
    #: that the answer had nowhere to travel.
    platform_role: str | None = None

    @property
    def is_admin(self) -> bool:
        return self.role == ADMIN

    def to_json(self) -> dict[str, Any]:
        return {
            "id": self.key,
            "name": self.name,
            "email": self.email,
            "role": self.role,
            "is_admin": self.is_admin,
            "platform_role": self.platform_role,
            "provider": self.provider,
            "confirmed": self.confirmed,
            # A database account has no reference to show: its verifier lives in
            # the row, and there is nothing here a value could be read from.
            "password_ref": None,
        }


def _account(row: Any) -> Account:
    # `user` was the name before the vocabulary existed and means operator;
    # the migration that renamed it rewrote the rows it found, and this covers
    # one written since by anything that did not check. A row that cannot be
    # read is a person who cannot sign in, which is the wrong failure.
    return Account(
        id=row.id,
        key=f"db:{row.id}",
        name=row.name,
        email=row.email or "",
        role=USER if row.role == "user" else row.role,
        provider=row.auth_provider,
        confirmed=row.email_confirmed_at is not None,
        platform_role=row.platform_role,
    )


def _digest(token: str) -> bytes:
    return hashlib.sha256(token.encode("utf-8")).digest()


def clean_email(raw: str) -> str:
    address = (raw or "").strip().lower()
    if not _EMAIL.match(address):
        raise SignUpRefused(f"{raw!r} is not an email address")
    return address


def engine(root: Path):
    """The accounts database, its schema settled on first use.

    Uses ``LAB_DATABASE_URL`` when set and a SQLite file beside the workspace
    otherwise, so signing up works out of the box on somebody's laptop and
    points at PostgreSQL in a deployment without a line of code changing.

    ``settle`` migrates an empty database to head and refuses one that is out
    of date, once per process. This was ``create_all`` on every call — on
    PostgreSQL as much as on a laptop file — which is how a deployment's schema
    became whatever the last process to start happened to believe.
    """
    from lab.db.migrate import settled_engine

    return settled_engine(root)


def _organisation(session: Any) -> Any:
    """The default organisation. One per install until there are customers."""
    from sqlalchemy import select

    from lab.db.models import Organisation

    row = session.execute(
        select(Organisation).filter_by(slug="local")
    ).scalar_one_or_none()
    if row is None:
        row = Organisation(slug="local", name="Local")
        session.add(row)
        session.flush()
    return row


def _by_email(session: Any, address: str) -> Any:
    from sqlalchemy import select

    from lab.db.models import AppUser

    return session.execute(
        select(AppUser).filter_by(email=address)
    ).scalar_one_or_none()


def _free_key(session: Any, address: str) -> str:
    """A readable key derived from the address, unique within the table."""
    from sqlalchemy import select

    from lab.db.models import AppUser

    base = slugify(address.split("@", 1)[0])[:60] or "member"
    candidate, n = base, 2
    while session.execute(
        select(AppUser.id).filter_by(user_key=candidate)
    ).scalar_one_or_none() is not None:
        candidate, n = f"{base}-{n}", n + 1
    return candidate


def sign_up(
    root: Path, email: str, password: str, confirmation: str, *, name: str | None = None
) -> tuple[Account, str]:
    """Create an account and return it with the raw confirmation token.

    The token is returned rather than stored in the clear: the caller emails it
    and forgets it, and what the database keeps is a digest. The account cannot
    sign in until that link is followed.

    The **first** account on an install is an admin, because somebody has to be
    able to credential an API into the Store and to manage everybody else.
    """
    from sqlalchemy import func, select

    from lab.db.engine import session_scope
    from lab.db.models import AppUser, EmailVerification

    address = clean_email(email)
    if password != confirmation:
        raise SignUpRefused("the two passwords do not match")
    if len(password or "") < MIN_PASSWORD_LENGTH:
        raise SignUpRefused(
            f"a password needs at least {MIN_PASSWORD_LENGTH} characters. Length is "
            f"the only thing that reliably helps; there are no other rules here."
        )

    with session_scope(engine(root)) as session:
        if _by_email(session, address) is not None:
            raise SignUpRefused(
                f"{address} already has an account. Sign in instead, or ask for a "
                f"sign-in link if the password is gone."
            )
        first = session.execute(select(func.count()).select_from(AppUser)).scalar_one() == 0
        row = AppUser(
            organisation_id=_organisation(session).id,
            user_key=_free_key(session, address),
            name=name or address.split("@", 1)[0],
            email=address,
            role=ADMIN if first else USER,
            password_hash=hash_password(password),
            auth_provider=LOCAL,
            email_confirmed_at=None,
        )
        session.add(row)
        session.flush()

        token = secrets_mod.token_urlsafe(32)
        session.add(EmailVerification(
            user_id=row.id,
            token_hash=_digest(token),
            sent_to=address,
            expires_at=datetime.now(UTC) + CONFIRMATION_TTL,
        ))
        return _account(row), token


def resend_confirmation(root: Path, email: str) -> tuple[Account, str]:
    """A fresh activation link for an address that has not confirmed yet.

    The one thing :func:`confirm` could tell somebody to do and nothing let them
    do: the first link expired, or never arrived, and signing up again is
    refused because the address already has an account. Every earlier link for
    the account stops working when a new one is issued -- one live link at a
    time, so a forwarded inbox is not a set of them.

    Refused for an address that is already confirmed, because the only thing
    the email would say is "sign in", and refused for an account that came
    through Google or Microsoft, which has nothing left to confirm.
    """
    from sqlalchemy import delete

    from lab.db.engine import session_scope
    from lab.db.models import EmailVerification

    address = clean_email(email)
    with session_scope(engine(root)) as session:
        row = _by_email(session, address)
        if row is None:
            raise SignUpRefused(f"no account here is {address!r}. Sign up first.")
        if row.email_confirmed_at is not None:
            raise SignUpRefused(f"{address} is already active. Sign in.")
        if row.auth_provider != LOCAL:
            raise SignUpRefused(
                f"that account came through {row.auth_provider.title()}, which already "
                f"confirmed the address. Use the button to sign in."
            )
        session.execute(
            delete(EmailVerification).where(EmailVerification.user_id == row.id)
        )
        token = secrets_mod.token_urlsafe(32)
        session.add(EmailVerification(
            user_id=row.id,
            token_hash=_digest(token),
            sent_to=address,
            expires_at=datetime.now(UTC) + CONFIRMATION_TTL,
        ))
        return _account(row), token


def mark_confirmation_sent(root: Path, token: str) -> bool:
    """Record that the email carrying this link actually left.

    Called by the route after the mail server accepted the message, and not
    before: ``sent_at`` is what separates "we emailed you" from "we showed you a
    link because this machine cannot send email", and a column set on issue
    would say the first in both cases.
    """
    from sqlalchemy import select

    from lab.db.engine import session_scope
    from lab.db.models import EmailVerification

    with session_scope(engine(root)) as session:
        row = session.execute(
            select(EmailVerification).filter_by(token_hash=_digest(token or ""))
        ).scalar_one_or_none()
        if row is None:
            return False
        row.sent_at = datetime.now(UTC)
        return True


def confirm(root: Path, token: str) -> Account:
    """Spend a confirmation link. Once, and only while it is fresh."""
    from sqlalchemy import select

    from lab.db.engine import session_scope
    from lab.db.models import AppUser, EmailVerification

    with session_scope(engine(root)) as session:
        verification = session.execute(
            select(EmailVerification).filter_by(token_hash=_digest(token or ""))
        ).scalar_one_or_none()
        if verification is None:
            raise SignInRefused(
                "that confirmation link is not valid. It may have been used "
                "already — try signing in."
            )
        expires = verification.expires_at
        if expires.tzinfo is None:
            expires = expires.replace(tzinfo=UTC)
        if expires < datetime.now(UTC):
            session.delete(verification)
            raise SignInRefused(
                "that confirmation link has expired. Sign up again, or ask for a "
                "new one."
            )

        row = session.execute(
            select(AppUser).filter_by(id=verification.user_id)
        ).scalar_one()
        row.email_confirmed_at = datetime.now(UTC)
        row.updated_at = datetime.now(UTC)
        session.delete(verification)
        return _account(row)


def _by_email_or_key(session: Any, given: str) -> Any:
    """An account by address or by its short name.

    Both, because both are things a person types. The address is what the sign-up
    form asked for; the short name is what somebody who created the account from
    a shell remembers. Neither is ambiguous — an address contains ``@`` and a key
    cannot.
    """
    from sqlalchemy import select

    from lab.db.models import AppUser

    handle = (given or "").strip().lower()
    row = _by_email(session, handle)
    if row is not None:
        return row
    return session.execute(
        select(AppUser).filter_by(user_key=handle)
    ).scalar_one_or_none()


def sign_in(root: Path, email: str, password: str) -> Account:
    """Address or short name, and a password, against the stored verifier."""
    from lab.db.engine import session_scope

    address = (email or "").strip().lower()
    with session_scope(engine(root)) as session:
        row = _by_email_or_key(session, address)
        if row is None:
            raise SignInRefused(f"no account here is {address!r}.")
        if row.auth_provider != LOCAL or not row.password_hash:
            raise SignInRefused(
                f"that account signs in with {row.auth_provider.title()}. Use the "
                f"button rather than a password — it has none here."
            )
        if row.email_confirmed_at is None:
            raise SignInRefused(
                "that address has not been confirmed yet. The link is in the email "
                "we sent when the account was created."
            )
        if not verify_password(row.password_hash, password or ""):
            raise SignInRefused("that password does not match.")
        return _account(row)


def _identity(session: Any, provider: str, address: str) -> Any:
    from sqlalchemy import select

    from lab.db.models import AccountIdentity

    return session.execute(
        select(AccountIdentity).filter_by(provider=provider, email=address)
    ).scalar_one_or_none()


def sign_in_with_provider(
    root: Path, email: str, *, provider: str, name: str | None = None,
    subject: str | None = None,
) -> Account:
    """Google or Outlook has verified who this is. Sign them in, or sign them up.

    Three cases, in the order that keeps them unambiguous:

    1. **The identity is linked.** Somebody connected this Google address to an
       account, so it opens that account — whatever address the account itself
       carries. This is what makes a work Outlook usable on an account signed up
       with a personal address.
    2. **An account has this address.** They signed up with it and are now
       arriving through the provider. The identity is linked as a side effect,
       so case 1 answers next time.
    3. **Nobody has it.** An account is created, already confirmed: the
       provider has done the confirming, which is what the email step exists for.

    What it never does is promote anybody — a returning account keeps its role.
    """
    from lab.db.engine import session_scope
    from lab.db.models import AccountIdentity, AppUser

    address = clean_email(email)
    with session_scope(engine(root)) as session:
        from sqlalchemy import func, select

        linked = _identity(session, provider, address)
        if linked is not None:
            row = session.execute(
                select(AppUser).filter_by(id=linked.user_id)
            ).scalar_one()
            row.updated_at = datetime.now(UTC)
            return _account(row)

        row = _by_email(session, address)
        if row is not None:
            if row.email_confirmed_at is None:
                # They signed up with a password and never confirmed, then came
                # back through the provider. The provider's word is enough.
                row.email_confirmed_at = datetime.now(UTC)
            row.updated_at = datetime.now(UTC)
            session.add(AccountIdentity(
                user_id=row.id, provider=provider, email=address, subject=subject,
            ))
            return _account(row)

        first = session.execute(
            select(func.count()).select_from(AppUser)
        ).scalar_one() == 0
        row = AppUser(
            organisation_id=_organisation(session).id,
            user_key=_free_key(session, address),
            name=name or address.split("@", 1)[0],
            email=address,
            role=ADMIN if first else USER,
            password_hash=None,
            auth_provider=provider,
            email_confirmed_at=datetime.now(UTC),
        )
        session.add(row)
        session.flush()
        session.add(AccountIdentity(
            user_id=row.id, provider=provider, email=address, subject=subject,
        ))
        return _account(row)


def identities(root: Path, key: str) -> list[dict[str, Any]]:
    """Which providers open this account, for the settings screen."""
    from sqlalchemy import select

    from lab.db.engine import session_scope
    from lab.db.models import AccountIdentity

    if not key.startswith("db:"):
        return []
    try:
        with session_scope(engine(root)) as session:
            rows = session.execute(
                select(AccountIdentity)
                .filter_by(user_id=int(key.removeprefix("db:")))
                .order_by(AccountIdentity.provider)
            ).scalars()
            return [
                {
                    "provider": row.provider,
                    "email": row.email,
                    "linked_at": row.linked_at.isoformat(),
                }
                for row in rows
            ]
    except Exception:
        return []


def link_identity(
    root: Path, key: str, *, provider: str, email: str, subject: str | None = None
) -> dict[str, Any]:
    """Attach a Google or Outlook address to the signed-in account.

    Refused when that address already opens a different account: one identity,
    one account, or "sign in with Google" becomes a question with two answers.
    Re-linking the same address to the same account is a no-op rather than an
    error — it is a button somebody pressed twice.
    """
    from lab.db.engine import session_scope
    from lab.db.models import AccountIdentity

    address = clean_email(email)
    with session_scope(engine(root)) as session:
        user_id = int(key.removeprefix("db:"))
        existing = _identity(session, provider, address)
        if existing is not None:
            if existing.user_id != user_id:
                raise SignUpRefused(
                    f"{address} is already linked to another account here. Sign in "
                    f"as that one, or unlink it there first."
                )
            return {"provider": provider, "email": address, "already": True}

        from sqlalchemy import select

        from lab.db.models import AppUser

        clash = session.execute(
            select(AccountIdentity).filter_by(user_id=user_id, provider=provider)
        ).scalar_one_or_none()
        if clash is not None:
            # One per provider: two Google addresses on one account would make
            # "unlink Google" ambiguous, and nobody has asked for it.
            clash.email = address
            clash.subject = subject
            clash.linked_at = datetime.now(UTC)
            return {"provider": provider, "email": address, "replaced": True}

        if session.execute(
            select(AppUser).filter_by(id=user_id)
        ).scalar_one_or_none() is None:
            raise AccessError(f"no account {key!r}")

        session.add(AccountIdentity(
            user_id=user_id, provider=provider, email=address, subject=subject,
        ))
        return {"provider": provider, "email": address}


def unlink_identity(root: Path, key: str, provider: str) -> dict[str, Any]:
    """Detach a provider — unless it is the only way into the account.

    Removing the last door is the one thing this refuses. An account with no
    password and no linked identity cannot be signed into by anybody, and the
    person doing it would find that out after they had already left.
    """
    from sqlalchemy import select

    from lab.db.engine import session_scope
    from lab.db.models import AccountIdentity, AppUser

    with session_scope(engine(root)) as session:
        user_id = int(key.removeprefix("db:"))
        row = session.execute(
            select(AccountIdentity).filter_by(user_id=user_id, provider=provider)
        ).scalar_one_or_none()
        if row is None:
            raise AccessError(f"no {provider} account is linked to this one")

        user = session.execute(select(AppUser).filter_by(id=user_id)).scalar_one()
        others = session.execute(
            select(AccountIdentity).filter_by(user_id=user_id)
        ).scalars().all()
        if not user.password_hash and len(others) <= 1:
            raise SignUpRefused(
                "that is the only way into this account. Set a password first, or "
                "link another provider, and then unlink this one."
            )
        session.delete(row)
        return {"unlinked": provider}


def create_account(
    root: Path, email: str, password: str, *, name: str | None = None,
    role: str = ADMIN, confirmed: bool = True, key: str | None = None,
) -> Account:
    """Create an account directly, already confirmed. For an operator, not a form.

    Deliberately not the sign-up path, and the difference is the point:
    :func:`sign_up` is the door strangers come through, so it enforces the
    length floor and insists on a confirmed address. This is somebody with a
    shell on the machine creating an account for themselves, and it takes them
    at their word — including a short password, which the sign-up form would
    refuse and which is nobody's business but theirs on their own laptop.
    """
    from sqlalchemy import select

    from lab.db.engine import session_scope
    from lab.db.models import AppUser

    address = clean_email(email)
    if not password:
        raise SignUpRefused("an account needs a password")

    with session_scope(engine(root)) as session:
        row = _by_email(session, address)
        if row is not None:
            # Idempotent on purpose: running the bootstrap twice should leave
            # one account, not fail halfway through a setup script.
            row.password_hash = hash_password(password)
            row.role = role
            row.auth_provider = LOCAL
            if confirmed and row.email_confirmed_at is None:
                row.email_confirmed_at = datetime.now(UTC)
            row.updated_at = datetime.now(UTC)
            return _account(row)

        row = AppUser(
            organisation_id=_organisation(session).id,
            # The short name somebody will actually type at the form.
            user_key=_free_key(session, key or name or address),
            name=name or address.split("@", 1)[0],
            email=address,
            role=role,
            password_hash=hash_password(password),
            auth_provider=LOCAL,
            email_confirmed_at=datetime.now(UTC) if confirmed else None,
        )
        session.add(row)
        session.flush()
        _ = session.execute(select(AppUser.id).filter_by(id=row.id)).scalar_one()
        return _account(row)


def load(root: Path, key: str) -> Account | None:
    """The account behind a session key (``db:<id>``), or ``None``."""
    if not key.startswith("db:"):
        return None
    from sqlalchemy import select

    from lab.db.engine import session_scope
    from lab.db.models import AppUser

    try:
        row_id = int(key.removeprefix("db:"))
    except ValueError:
        return None
    try:
        with session_scope(engine(root)) as session:
            row = session.execute(
                select(AppUser).filter_by(id=row_id)
            ).scalar_one_or_none()
            return _account(row) if row is not None else None
    except Exception:
        return None


def set_role(root: Path, key: str, role: str) -> Account:
    """Change a database account's role. Only to a role the model knows.

    A row holding a role outside the vocabulary is a row :func:`load` cannot
    turn into an account, and that account is then signed out of everything
    with no message. Refusing here keeps the store loadable whoever calls it.
    """
    from sqlalchemy import select

    from lab.db.engine import session_scope
    from lab.db.models import AppUser

    if role not in ROLES:
        raise AccessError(f"unknown role {role!r}; known: {sorted(ROLES)}")
    with session_scope(engine(root)) as session:
        row = session.execute(
            select(AppUser).filter_by(id=int(key.removeprefix("db:")))
        ).scalar_one_or_none()
        if row is None:
            raise AccessError(f"no account {key!r}")
        row.role = role
        row.updated_at = datetime.now(UTC)
        return _account(row)


def accounts(root: Path) -> list[Account]:
    """Every database account, for the Accounts screen."""
    from sqlalchemy import select

    from lab.db.engine import session_scope
    from lab.db.models import AppUser

    try:
        with session_scope(engine(root)) as session:
            return [
                _account(row)
                for row in session.execute(
                    select(AppUser).order_by(AppUser.id)
                ).scalars()
            ]
    except Exception:
        return []


def available(root: Path) -> bool:
    """Whether sign-up and database sign-in can work on this install."""
    try:
        from lab.db.engine import configured

        if not configured(root):
            return False
        engine(root)
        return True
    except Exception:
        return False


__all__ = [
    "CONFIRMATION_TTL",
    "GOOGLE",
    "LOCAL",
    "MICROSOFT",
    "MIN_PASSWORD_LENGTH",
    "Account",
    "SignInRefused",
    "SignUpRefused",
    "accounts",
    "available",
    "clean_email",
    "confirm",
    "create_account",
    "identities",
    "link_identity",
    "load",
    "mark_confirmation_sent",
    "resend_confirmation",
    "unlink_identity",
    "set_role",
    "sign_in",
    "sign_in_with_provider",
    "sign_up",
]
