"""Forgot your password: a sign-in link by email, because there is nothing to reset.

Worth being exact about, because "reset password" is the expected phrase and it
would be a lie here. Forge API does not store passwords. An account names a
reference — ``env:LAB_PASSWORD_ADA``, ``aws:lab/ada`` — and the value lives in a
shell or a vault that Forge API can read and cannot write. There is no field
to overwrite, so a reset form would have to invent one, and inventing it would
put the first stored credential into Forge API.

So the flow does the thing the person actually wants: it emails them a one-time
**sign-in link**. Clicking it signs them in without a password; changing the
password afterwards is done where the password lives, which the interface says.

The link is a single-use token with a short life, held in memory. It dies with
the process, cannot be found on disk, and cannot be replayed.

**SMTP is configured from the environment, and the SMTP password is a
reference** like every other credential here. Nothing is sent if the
configuration is incomplete: the route says so rather than silently doing
nothing, because "an email is on its way" when none is, is the worst possible
answer to somebody locked out.
"""

from __future__ import annotations

import os
import secrets
import smtplib
import time
from dataclasses import dataclass
from email.message import EmailMessage

from lab.access.model import User
from lab.access.registry import AccessError

#: How long a sign-in link works. Short: it is a credential in an inbox.
LINK_TTL_SECONDS = 15 * 60


class MailUnavailable(AccessError):
    """Email is not configured, or the server refused. Nothing was sent."""


@dataclass(frozen=True)
class SmtpSettings:
    host: str
    port: int
    sender: str
    username: str | None = None
    password_ref: str | None = None
    starttls: bool = True

    @property
    def authenticated(self) -> bool:
        return bool(self.username and self.password_ref)


def settings() -> SmtpSettings | None:
    """The SMTP configuration, or ``None`` if this build cannot send email."""
    host = os.environ.get("LAB_SMTP_HOST")
    sender = os.environ.get("LAB_MAIL_FROM")
    if not host or not sender:
        return None
    return SmtpSettings(
        host=host,
        port=int(os.environ.get("LAB_SMTP_PORT") or 587),
        sender=sender,
        username=os.environ.get("LAB_SMTP_USER") or None,
        password_ref=(
            os.environ.get("LAB_SMTP_PASSWORD_REF")
            or ("env:LAB_SMTP_PASSWORD" if os.environ.get("LAB_SMTP_PASSWORD") else None)
        ),
        starttls=(os.environ.get("LAB_SMTP_STARTTLS", "1") != "0"),
    )


def configured() -> bool:
    return settings() is not None


class LinkStore:
    """One-shot, expiring sign-in links. In memory, like sessions.

    Single-use is the property that matters: an email sits in an inbox, gets
    forwarded, gets indexed by a mail client. A link that still worked the second
    time would be a password with a long tail and no way to change it.
    """

    def __init__(self, *, ttl_seconds: float = LINK_TTL_SECONDS) -> None:
        self.ttl_seconds = ttl_seconds
        self._links: dict[str, tuple[float, str]] = {}

    def issue(self, user_id: str) -> str:
        token = secrets.token_urlsafe(32)
        self._links[token] = (time.monotonic(), user_id)
        return token

    def take(self, token: str | None) -> str | None:
        """The account this link signs in, once."""
        if not token:
            return None
        entry = self._links.pop(token, None)
        if entry is None:
            return None
        issued, user_id = entry
        if time.monotonic() - issued > self.ttl_seconds:
            return None
        return user_id


def _deliver(config: SmtpSettings, message: EmailMessage, *, resolve=None) -> None:
    """Open a connection, send, close. The only place SMTP is spoken."""
    password = None
    if config.authenticated:
        if resolve is None:
            from lab.runtime.secrets import default_resolver

            resolve = default_resolver().resolve
        try:
            password = resolve(config.password_ref)
        except Exception as exc:
            raise MailUnavailable(
                f"the SMTP password behind {config.password_ref!r} could not be "
                f"read: {type(exc).__name__}. Nothing was sent."
            ) from exc

    try:
        with smtplib.SMTP(config.host, config.port, timeout=15) as smtp:
            if config.starttls:
                smtp.starttls()
            if password:
                smtp.login(config.username, password)
            smtp.send_message(message)
    except MailUnavailable:
        raise
    except Exception as exc:
        raise MailUnavailable(
            f"the mail server refused: {type(exc).__name__}. Nothing was sent."
        ) from exc


def send_confirmation(
    email: str, name: str, link: str, *, resolve=None, sender=None
) -> str:
    """Email the link that turns a sign-up into an account that can sign in.

    Until it is followed the account exists and cannot be used: an address
    nobody has proved is a claim, not an identity. The link is single-use and
    expires — see :data:`lab.access.accounts.CONFIRMATION_TTL`.
    """
    config = settings()
    if config is None:
        raise MailUnavailable(
            "email is not configured, so no confirmation could be sent. Set "
            "LAB_SMTP_HOST and LAB_MAIL_FROM (plus LAB_SMTP_USER and "
            "LAB_SMTP_PASSWORD) to send one."
        )

    message = EmailMessage()
    message["Subject"] = "Activate your Forge API account"
    message["From"] = config.sender
    message["To"] = email
    message.set_content(
        f"Hello {name},\n\n"
        f"An account was created for this address on Forge API. Follow the link "
        f"below to confirm it is yours and activate the account:\n\n"
        f"{link}\n\n"
        f"The link works once and expires in 24 hours. Until you follow it the "
        f"account exists and cannot sign in. If it has expired, ask for a new "
        f"one from the sign-in page.\n\n"
        f"If you did not create an account, ignore this — nothing happens "
        f"without the link, and the account cannot be used.\n"
    )

    if sender is not None:  # pragma: no cover - exercised via injection in tests
        sender(config, message)
        return email
    _deliver(config, message, resolve=resolve)
    return email


def send_sign_in_link(user: User, link: str, *, resolve=None, sender=None) -> str:
    """Email one sign-in link. Returns the address it went to.

    ``sender`` is injectable so the whole path is testable without an SMTP
    server; the default opens a connection, sends, and closes.
    """
    config = settings()
    if config is None:
        raise MailUnavailable(
            "email is not configured, so no link could be sent. Set LAB_SMTP_HOST "
            "and LAB_MAIL_FROM (plus LAB_SMTP_USER and LAB_SMTP_PASSWORD) — or ask "
            "an admin, who can read the account's password reference."
        )
    if not user.email:
        raise MailUnavailable(
            f"the account {user.id!r} has no email address on it, so there is "
            f"nowhere to send a link."
        )

    message = EmailMessage()
    message["Subject"] = "Your sign-in link for Forge API"
    message["From"] = config.sender
    message["To"] = user.email
    message.set_content(
        f"Hello {user.name},\n\n"
        f"Here is a one-time link that signs you in. It works once and expires in "
        f"{int(LINK_TTL_SECONDS // 60)} minutes:\n\n"
        f"{link}\n\n"
        f"There is no password to reset: Forge API never stores one. Your "
        f"account names a reference ({user.password_ref}) and the value lives "
        f"wherever that points — change it there.\n\n"
        f"If you did not ask for this, ignore it. The link signs in one account "
        f"and nothing else.\n"
    )

    if sender is not None:  # pragma: no cover - exercised via injection in tests
        sender(config, message)
        return user.email
    _deliver(config, message, resolve=resolve)
    return user.email
