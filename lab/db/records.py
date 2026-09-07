"""A handle on one workspace's rows: which database, and which workspace.

Proposal 0010 drew the line at *whose* a thing is. The research corpus is
files in git, reviewed in a pull request; what a person makes through the
workbench is the database's. Proposal 0013 ships the first two of those
objects -- ``connection`` and ``dataset`` -- and this is the handle the
registries that write rows take, in place of the ``root: Path`` the file
registries took.

Two values and nothing else, because that is all a scoped write needs: the
engine, and the workspace every session must be bound to so that row-level
security filters it. A registry function that takes a :class:`Records` cannot
forget the workspace, and a session opened through one cannot be unscoped --
which is the property ``root`` never had, since a directory has no opinion
about whose it is.

:meth:`Records.local` is the laptop case, and the one every test uses: the
database beside the workspace, and the workspace row the mirror has always
written for that directory. A deployment where the workspace comes from who
signed in builds the handle from that instead, and nothing in a registry
knows the difference.

SQLAlchemy is imported inside the functions, like everywhere else outside the
``lab.db`` models: the registries must import without a database.
"""

from __future__ import annotations

import contextvars
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any

#: The organisation a workspace on disk belongs to until the product has real
#: ones. Obviously local rather than something that looks like a customer.
LOCAL_ORGANISATION = "local"

#: The workspace this request is for, when a person is signed in.
#:
#: A ``contextvars`` variable rather than an argument, and that is a decision
#: about blast radius: ``Workbench`` is built once per application and read
#: from seventy-odd places, so threading a workspace through every one of them
#: would be seventy chances to forget -- and forgetting would mean reading
#: somebody else's rows, which is the one mistake this must not make easy.
#: Here, forgetting means falling back to the local workspace, which is what a
#: laptop with no accounts wants anyway.
#:
#: Starlette runs a synchronous route in a worker thread through anyio, which
#: copies the context, so a value set in middleware is visible to the service
#: it calls. A background thread started with ``threading.Thread`` is *not*
#: covered, which is correct: the mirror is about this machine's directory and
#: has no signed-in person.
current_workspace: contextvars.ContextVar[int | None] = contextvars.ContextVar(
    "lab_current_workspace", default=None
)

#: `app_setting` key prefix under which a one-time adoption is recorded. See
#: :func:`adopted`.
ADOPTED_PREFIX = "records.adopted:"


def local_workspace_slug(root: Path, organisation: str = LOCAL_ORGANISATION) -> str:
    """``<organisation>-<directory>``: the slug the mirror has always used."""
    return f"{organisation}-{Path(root).resolve().name}"


def ensure_local_workspace(
    engine: Any, root: Path, *, organisation: str = LOCAL_ORGANISATION,
    name: str | None = None,
) -> int:
    """The workspace row for this directory, created if it is not there.

    Its own transaction, and unscoped, and the split is required rather than
    tidy: once row-level security is enforced, a session may only write into
    the workspace it is scoped to, and this has to *create* that workspace
    before anything can scope to it. ``organisation`` and ``workspace`` carry
    no policy, so an unscoped transaction is allowed here and nowhere after.

    Idempotent: the slug is the natural key, and a second call finds the row.
    A name it already has is left alone unless one is passed; see inline.
    """
    from sqlalchemy import select  # noqa: PLC0415

    from lab.db.engine import session_scope  # noqa: PLC0415
    from lab.db.models import Organisation, Workspace  # noqa: PLC0415

    root = Path(root).resolve()
    with session_scope(engine) as session:
        organisation_row = session.execute(
            select(Organisation).filter_by(slug=organisation)
        ).scalar_one_or_none()
        if organisation_row is None:
            organisation_row = Organisation(
                slug=organisation, name=organisation.replace("-", " ").title()
            )
            session.add(organisation_row)
            session.flush()
        slug = local_workspace_slug(root, organisation)
        workspace = session.execute(
            select(Workspace).filter_by(slug=slug)
        ).scalar_one_or_none()
        if workspace is None:
            workspace = Workspace(
                slug=slug, organisation_id=organisation_row.id,
                name=name or root.name, root_path=str(root),
            )
            session.add(workspace)
        else:
            workspace.organisation_id = organisation_row.id
            workspace.root_path = str(root)
            # The name is **not** reset. It is a default at creation and a
            # person's choice afterwards: the mirror runs on every write, so
            # overwriting it here silently undid a rename within seconds of it
            # being made. Only an explicit `name` argument -- which is what
            # `bench db sync --name` is for -- moves it.
            if name:
                workspace.name = name
        session.flush()
        return int(workspace.id)


@dataclass(frozen=True)
class Records:
    """One workspace's rows. Pass this where a file registry took ``root``."""

    engine: Any
    workspace_id: int

    @classmethod
    def local(cls, root: Path) -> Records:
        """The database beside ``root``, scoped to the workspace for ``root``.

        Settles the schema on the way, the way every other writer of rows
        does, so a laptop file from before a migration is refused by name
        rather than on the first missing column.
        """
        from lab.db.migrate import settled_engine  # noqa: PLC0415

        engine = settled_engine(root)
        return cls(engine=engine, workspace_id=ensure_local_workspace(engine, root))

    @contextmanager
    def session(self) -> Iterator[Any]:
        """A transaction bound to this workspace. Commits, or rolls back."""
        from lab.db.engine import session_scope  # noqa: PLC0415

        with session_scope(self.engine, self.workspace_id) as session:
            yield session


def reference_row(session: Any, workspace_id: int, raw: str | None) -> Any:
    """The `secret_ref` row for a reference string, created on first sight.

    A reference is a row the moment anything names it -- an API in the
    corpus, a profile, a declaration -- so "which credentials does this
    workspace use" is one query. Naming one grants nothing and stores no
    value; the row is the string and its provider. One function, shared by
    the registries and the mirror, so a reference cannot be two rows.
    """
    if not raw:
        return None
    from sqlalchemy import select  # noqa: PLC0415

    from lab.db.models import SecretRef  # noqa: PLC0415

    row = session.execute(
        select(SecretRef).filter_by(workspace_id=workspace_id, reference=raw)
    ).scalar_one_or_none()
    if row is None:
        provider = raw.split(":", 1)[0] if ":" in raw else "env"
        row = SecretRef(workspace_id=workspace_id, reference=raw, provider=provider)
        session.add(row)
        session.flush()
    return row


def adopted(session: Any, workspace_id: int, entity: str) -> bool:
    """Whether ``entity``'s files have already been taken into rows, once.

    Adoption is the migration of Proposal 0010 §6 for the objects a workspace
    had as files before the flip: read them into rows one time, attributed to
    nobody, and never read them again. *Once* is the whole point. If the files
    were re-read on every sync, a connection somebody deleted in the interface
    would come back from a YAML file the next time the mirror ran -- a
    confident resurrection of a decision, which is worse than the file being
    ignored. So the fact of having adopted is a row too, and a file that
    appears afterwards is a working note, not the record.
    """
    from sqlalchemy import select  # noqa: PLC0415

    from lab.db.models import AppSetting  # noqa: PLC0415

    key = f"{ADOPTED_PREFIX}{workspace_id}:{entity}"
    return session.execute(
        select(AppSetting.id).filter_by(key=key)
    ).scalar_one_or_none() is not None


def mark_adopted(session: Any, workspace_id: int, entity: str, note: str = "") -> None:
    from datetime import UTC, datetime  # noqa: PLC0415

    from lab.db.models import AppSetting  # noqa: PLC0415

    key = f"{ADOPTED_PREFIX}{workspace_id}:{entity}"
    session.add(AppSetting(key=key, value=f"{datetime.now(UTC).isoformat()} {note}".strip()))
    session.flush()


__all__ = [
    "ADOPTED_PREFIX",
    "LOCAL_ORGANISATION",
    "Records",
    "adopted",
    "ensure_local_workspace",
    "local_workspace_slug",
    "mark_adopted",
]


def workspace_for_user(engine: Any, root: Path, user: Any) -> int:
    """The workspace a signed-in person works in, created on first sight.

    Two rules, and the first one is what makes an existing install keep
    working.

    **The first account adopts the workspace that is already there.** Every
    laptop that has ever run this has one workspace, named for its directory,
    holding everything the person made before they signed up. Handing them a
    fresh empty one would look exactly like data loss. So the first account to
    sign in becomes a member of it.

    **Everybody after that gets their own.** That is the whole point: two
    people on one deployment are two workspaces, and the row-level policies
    that have been enforced since Proposal 0007 finally have two things to
    keep apart.

    A membership, once written, is the answer for good -- this never moves
    somebody between workspaces. Choosing among several is a workspace picker,
    which does not exist yet; until it does, the lowest-numbered membership is
    used, so the answer is stable rather than whichever row came back first.
    """
    from sqlalchemy import func, select  # noqa: PLC0415

    from lab.db.models import AppUser, Workspace, WorkspaceMember  # noqa: PLC0415

    user_id = _user_row_id(engine, user)
    if user_id is None:
        return ensure_local_workspace(engine, root)

    with session_scope_unscoped(engine) as session:
        existing = session.execute(
            select(WorkspaceMember.workspace_id)
            .filter_by(user_id=user_id)
            .order_by(WorkspaceMember.workspace_id)
        ).scalars().first()
        if existing is not None:
            return int(existing)

        members = session.execute(
            select(func.count()).select_from(WorkspaceMember)
        ).scalar_one()
        if members == 0:
            workspace_id = ensure_local_workspace(engine, root)
        else:
            account = session.get(AppUser, user_id)
            slug = _free_slug(session, f"user-{account.user_key if account else user_id}")
            workspace = Workspace(
                name=(account.name if account and account.name else slug),
                slug=slug,
                organisation_id=account.organisation_id if account else None,
            )
            session.add(workspace)
            session.flush()
            workspace_id = int(workspace.id)

        session.add(WorkspaceMember(workspace_id=workspace_id, user_id=user_id))
        session.flush()
        return workspace_id


def _user_row_id(engine: Any, user: Any) -> int | None:
    """The ``app_user`` id behind a signed-in account, or ``None``."""
    if user is None:
        return None
    key = getattr(user, "key", None) or str(getattr(user, "id", "") or "")
    with session_scope_unscoped(engine) as session:
        from lab.db.audit import resolve_user_id  # noqa: PLC0415

        return resolve_user_id(session, key)


def _free_slug(session: Any, wanted: str) -> str:
    """``wanted``, or ``wanted-2``… The column is globally unique."""
    from sqlalchemy import select  # noqa: PLC0415

    from lab.db.models import Workspace  # noqa: PLC0415

    taken = set(session.execute(select(Workspace.slug)).scalars())
    if wanted not in taken:
        return wanted
    for n in range(2, 1000):
        candidate = f"{wanted}-{n}"
        if candidate not in taken:
            return candidate
    raise RuntimeError(f"could not derive a free workspace slug from {wanted!r}")


@contextmanager
def session_scope_unscoped(engine: Any) -> Iterator[Any]:
    """A transaction with no workspace bound to it.

    For the two questions that have to be answered *before* a workspace is
    known: which one is this person's, and does it exist yet. Neither table it
    touches -- ``workspace``, ``workspace_member``, ``app_user`` -- carries a
    row-security policy, precisely because reading them is how a session
    decides what to scope to.
    """
    from lab.db.engine import session_scope  # noqa: PLC0415

    with session_scope(engine) as session:
        yield session
