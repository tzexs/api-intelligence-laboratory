"""Who is using the workbench, and what they are allowed to do.

Two roles, and the distinction between them is the one the product needs
rather than a general permission system:

``user``
    Works in their own library: adds APIs, runs them, keeps projects. Can
    *submit* an API to the Store and can import from it.

``admin``
    Everything a user can do, plus the one thing a user cannot: **credentialing**
    an API into the Store, where anybody can pick it up. That review is the whole
    reason the role exists — a published API carries the team's word that it is
    what it says it is, and a word anybody can give is not worth anything.

**Authentication is off until a user is declared.** With no ``users/`` directory
the workbench behaves exactly as it always has: one local operator, every route
open, admin privileges. That is not a loophole -- it is the honest description
of a tool bound to localhost on somebody's own machine, and making the login
mandatory before anybody has an account would just mean inventing a default
password. Declare one user and authentication turns on for everything.

**A password is a credential, so it is named and never stored.** A user file
carries a ``password_ref`` -- ``env:LAB_PASSWORD_ADA``, ``aws:lab/ada`` -- read
through the same resolver an API credential goes through, at the moment of
comparison. There is no password field in the model, no password column in any
payload, and nothing on disk to leak. The one place a password value exists in
this process is the body of ``POST /api/auth/login``, on its way into a
constant-time comparison; see :mod:`lab.access.session`.
"""

from __future__ import annotations

from lab.access import accounts, google, mail, microsoft, oauth
from lab.access.model import ADMIN, ROLES, USER, User, slugify
from lab.access.registry import (
    AccessError,
    LoadedUsers,
    create_user,
    delete_user,
    load_user,
    load_users,
    update_user,
    users_dir,
)
from lab.access.session import (
    SESSION_COOKIE,
    Session,
    SessionStore,
    authenticate,
    hash_password,
    verify_password,
)

__all__ = [
    "ADMIN",
    "ROLES",
    "SESSION_COOKIE",
    "USER",
    "AccessError",
    "LoadedUsers",
    "Session",
    "SessionStore",
    "User",
    "accounts",
    "authenticate",
    "google",
    "mail",
    "microsoft",
    "oauth",
    "create_user",
    "delete_user",
    "hash_password",
    "load_user",
    "load_users",
    "slugify",
    "update_user",
    "users_dir",
    "verify_password",
]
