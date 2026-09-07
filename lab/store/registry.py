"""Reading and writing the Store: listings, and who holds which.

The database is the registry here, and that is new. Everything else in Forge API
scans a directory; this scans two tables, because the two things it records --
a catalog of five hundred APIs, and a person having taken one -- are not files
and would only become worse ones. Proposal 0010 draws the line at "whose is
it": a catalog is the platform's, a holding is a person's, and neither is the
research corpus.

Every function takes an engine and opens its own transaction, the way
:mod:`lab.access.accounts` does. Nothing here decides anything about an API:
what a listing *is* comes from the catalog or the corpus, and what a person may
do with one is the workbench's business.

SQLAlchemy is imported inside the functions, like everywhere else outside
``lab.db``: the catalog parser and the search grammar in this package have no
database in them and must import without one.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from lab.store.catalog import Catalog, bundled_catalogs, load_catalog

log = logging.getLogger("lab.store")

#: The `app_setting` key under which a catalog's digest is recorded once seeded.
SETTING_PREFIX = "store.catalog:"

CATALOG = "catalog"
CORPUS = "corpus"

#: What preparing a listing can conclude. Mirrors `lab.store.prepare`.
FOUND = "found"
NOT_FOUND = "not_found"
ERROR = "error"
DOCUMENTED = "documented"
HEURISTIC = "heuristic"
#: The basis a library row reports for an API somebody described by hand: its
#: endpoints are operator assertions (``source.kind: manual``), a document's
#: word and a page's word being the other two. Computed on the row and never
#: written to `store_listing.basis`, which says how the *catalog's* cells were
#: filled; the check constraint on that column agrees.
OPERATOR = "operator"

#: How a holding came to exist. Closed; the check constraint agrees.
ORIGIN_STORE = "store"
ORIGIN_PROJECT = "project"
ORIGIN_OWNER = "owner"
ORIGIN_FILE = "file"
ORIGINS: frozenset[str] = frozenset({ORIGIN_STORE, ORIGIN_PROJECT, ORIGIN_OWNER, ORIGIN_FILE})


class StoreError(RuntimeError):
    """A Store operation that cannot be satisfied, stated readably."""


@dataclass
class SeedReport:
    """What seeding one catalog did, in the words somebody would ask about."""

    catalog: str
    created: int = 0
    updated: int = 0
    unchanged: int = 0
    skipped: bool = False
    errors: list[str] = field(default_factory=list)

    def to_json(self) -> dict[str, Any]:
        return {
            "catalog": self.catalog, "created": self.created, "updated": self.updated,
            "unchanged": self.unchanged, "skipped": self.skipped, "errors": list(self.errors),
        }


# ---------------------------------------------------------------------------
# Seeding
# ---------------------------------------------------------------------------


def _setting(session: Any, key: str) -> str | None:
    from sqlalchemy import select  # noqa: PLC0415

    from lab.db.models import AppSetting  # noqa: PLC0415

    return session.execute(
        select(AppSetting.value).filter_by(key=key)
    ).scalar_one_or_none()


def _set_setting(session: Any, key: str, value: str) -> None:
    from sqlalchemy import select  # noqa: PLC0415

    from lab.db.models import AppSetting  # noqa: PLC0415

    row = session.execute(select(AppSetting).filter_by(key=key)).scalar_one_or_none()
    if row is None:
        session.add(AppSetting(key=key, value=value))
    else:
        row.value = value


#: Columns the catalog file always decides. The rest -- what preparation reads
#: off a document or a page -- the file decides only when it has a value, so a
#: re-seed cannot blank what a `bench store prepare` pass found.
_CATALOG_OWNED: frozenset[str] = frozenset({
    "name", "region", "category", "url", "documentation_url", "suggested_project",
    "difficulty", "difficulty_level",
})


def _upsert_entries(
    session: Any, catalog: Catalog, report: SeedReport
) -> None:
    """Every entry into `store_listing`, matched on its key. Idempotent.

    A new row is a *candidate*: ``published`` off until the application's owner
    approves it. A row that was approved and became corpus-backed keeps its
    ``api_key`` and its standing; the file only refreshes what a catalog knows.
    """
    from sqlalchemy import select  # noqa: PLC0415

    from lab.db.models import StoreListing  # noqa: PLC0415

    existing = {
        row.listing_key: row for row in session.execute(select(StoreListing)).scalars()
    }
    moment = datetime.now(UTC)
    for entry in catalog.entries:
        values = entry.to_row()
        row = existing.get(entry.key)
        if row is None:
            session.add(StoreListing(
                **values, source=CATALOG, catalog=catalog.name, published=False,
                preparation=FOUND if entry.spec_url else None,
                preparation_note="named by the catalog" if entry.spec_url else None,
                created_at=moment, updated_at=moment,
            ))
            report.created += 1
            continue
        changed = False
        for column, value in values.items():
            if column == "listing_key":
                continue
            if column not in _CATALOG_OWNED and value is None:
                continue
            if getattr(row, column) != value:
                setattr(row, column, value)
                changed = True
        if entry.spec_url and row.preparation != FOUND:
            row.preparation = FOUND
            row.preparation_note = "named by the catalog"
            changed = True
        if row.source == CATALOG and row.catalog != catalog.name:
            row.catalog = catalog.name
            changed = True
        if changed:
            row.updated_at = moment
            report.updated += 1
        else:
            report.unchanged += 1


def seed_catalog(engine: Any, catalog: Catalog, *, force: bool = False) -> SeedReport:
    """Put one catalog's rows into the Store, once per version of the file.

    The file's digest is recorded in ``app_setting`` and an unchanged file is
    skipped, so this is safe at every start and costs a single query when
    nothing changed. ``force`` re-applies anyway, for the operator who edited a
    row by hand and wants the file's word back.
    """
    from lab.db.engine import session_scope  # noqa: PLC0415

    report = SeedReport(catalog=catalog.name, errors=list(catalog.errors))
    key = f"{SETTING_PREFIX}{catalog.name}"
    with session_scope(engine) as session:
        if not force and _setting(session, key) == catalog.sha256:
            report.skipped = True
            return report
        _upsert_entries(session, catalog, report)
        _set_setting(session, key, catalog.sha256)
    return report


def seed_bundled(engine: Any, *, force: bool = False) -> list[SeedReport]:
    """Every catalog this package ships, seeded. What the workbench does at start."""
    return [seed_catalog(engine, load_catalog(path), force=force) for path in bundled_catalogs()]


def import_catalog(engine: Any, path: Path, *, name: str | None = None) -> SeedReport:
    """Seed a catalog from a file somebody points at. For `bench store import`."""
    catalog = load_catalog(Path(path))
    if name:
        catalog = Catalog(
            name=name, path=catalog.path, sha256=catalog.sha256,
            entries=catalog.entries, errors=catalog.errors, regions=catalog.regions,
        )
    return seed_catalog(engine, catalog, force=True)


#: Engines this process has already seeded, by URL. Once is enough: the check is
#: one query per catalog and the Store is read on every library screen.
_SEEDED: set[str] = set()


def ensure_seeded(engine: Any) -> None:
    """Seed the bundled catalogs the first time this process reads the Store.

    Lazy rather than at start, so an application that never opens the Store --
    which is most of the test suite -- never pays for it. Swallowed, because a
    catalog that fails to seed must not take the library screen down with it;
    the failure is logged and `bench store seed` says the same thing out loud.
    """
    url = str(engine.url)
    if url in _SEEDED:
        return
    try:
        seed_bundled(engine)
    except Exception:  # pragma: no cover - a seed must never block the instrument
        log.exception("the bundled catalogs could not be seeded")
        return
    _SEEDED.add(url)


# ---------------------------------------------------------------------------
# Listings
# ---------------------------------------------------------------------------


def listing_json(row: Any) -> dict[str, Any]:
    """A listing row as the interface reads it. `kind` is what `source` is called out loud."""
    return {
        "id": row.id,
        "key": row.listing_key,
        "name": row.name,
        "provider": row.provider,
        "region": row.region,
        "category": row.category,
        "url": row.url,
        "documentation_url": row.documentation_url,
        "auth": row.auth,
        "pricing": row.pricing,
        "rate_limit": row.rate_limit,
        "protocol": row.protocol,
        "formats": list(row.formats) if row.formats else None,
        "pagination": row.pagination,
        "webhooks": row.webhooks,
        "streaming": row.streaming,
        "suggested_project": row.suggested_project,
        "difficulty": row.difficulty,
        "difficulty_level": row.difficulty_level,
        "notes": row.notes,
        "kind": row.source,
        "catalog": row.catalog,
        "api_id": row.api_key,
        "published": bool(row.published),
        "spec_url": row.spec_url,
        "preparation": row.preparation,
        "preparation_note": row.preparation_note,
        "prepared_at": row.prepared_at.isoformat() if row.prepared_at else None,
        "basis": row.basis,
        "declined_at": row.declined_at.isoformat() if row.declined_at else None,
        "review_note": row.review_note,
        "created_at": row.created_at.isoformat() if row.created_at else None,
        "updated_at": row.updated_at.isoformat() if row.updated_at else None,
    }


#: The cells preparation fills, in the order the review screen shows them.
FACT_COLUMNS: tuple[str, ...] = (
    "auth", "protocol", "pagination", "formats", "webhooks", "streaming",
)


def record_preparation(
    engine: Any, key: str, *, status: str, spec_url: str | None, note: str,
    facts: Any = None,
) -> dict[str, Any]:
    """Write what preparing a listing found. The cells are filled, never emptied.

    A document beats a page and a page beats nothing: a ``documented`` value is
    not overwritten by a ``heuristic`` one, and a cell the catalog already had a
    word for is kept unless a document says otherwise. A pass that could reach
    nothing (``error``) after an earlier pass found a document keeps the
    document -- the site being down today does not unfind it -- and says so in
    the note. A pass that *answered* and concluded there is no document for this
    listing (``not_found``) is a conclusion, and it replaces the earlier one.
    """
    from sqlalchemy import select  # noqa: PLC0415

    from lab.db.engine import session_scope  # noqa: PLC0415
    from lab.db.models import StoreListing  # noqa: PLC0415

    moment = datetime.now(UTC)
    with session_scope(engine) as session:
        row = session.execute(
            select(StoreListing).filter_by(listing_key=key)
        ).scalar_one_or_none()
        if row is None:
            raise StoreError(f"nothing in the Store is {key!r}")
        row.prepared_at = moment
        if status == FOUND:
            row.preparation = FOUND
            row.spec_url = spec_url
            row.preparation_note = note
        elif status == ERROR and row.preparation == FOUND and row.spec_url:
            row.preparation_note = f"still named at {row.spec_url}; this pass: {note}"
        else:
            row.preparation = status
            row.spec_url = None
            row.preparation_note = note

        if facts is not None:
            filled = False
            for column in FACT_COLUMNS:
                value = getattr(facts, column, None)
                if value is None:
                    continue
                current = getattr(row, column)
                if isinstance(value, tuple):
                    value = list(value)
                documented_now = facts.basis == DOCUMENTED
                if (current is None or documented_now) and current != value:
                    setattr(row, column, value)
                    filled = True
            if filled and (row.basis is None or facts.basis == DOCUMENTED):
                row.basis = facts.basis
        row.updated_at = moment
        session.flush()
        return listing_json(row)


def approve_listing(
    engine: Any, key: str, *, api_key: str, note: str | None = None,
) -> dict[str, Any]:
    """A catalog row becomes the listing of the corpus API built from it.

    The catalog's columns stay -- region, category, what the document said --
    and the row now names the API that was imported, which is what puts it in
    the Store and makes it takeable.
    """
    from sqlalchemy import select  # noqa: PLC0415

    from lab.db.engine import session_scope  # noqa: PLC0415
    from lab.db.models import StoreListing  # noqa: PLC0415

    with session_scope(engine) as session:
        row = session.execute(
            select(StoreListing).filter_by(listing_key=key)
        ).scalar_one_or_none()
        if row is None:
            raise StoreError(f"nothing in the Store is {key!r}")
        row.api_key = api_key
        row.source = CORPUS
        row.published = True
        row.declined_at = None
        row.review_note = note
        row.updated_at = datetime.now(UTC)
        session.flush()
        return listing_json(row)


def decline_listing(engine: Any, key: str, *, note: str | None = None) -> dict[str, Any]:
    """The owner's decision not to offer a catalog entry. A state, kept with its reason."""
    from sqlalchemy import select  # noqa: PLC0415

    from lab.db.engine import session_scope  # noqa: PLC0415
    from lab.db.models import StoreListing  # noqa: PLC0415

    with session_scope(engine) as session:
        row = session.execute(
            select(StoreListing).filter_by(listing_key=key)
        ).scalar_one_or_none()
        if row is None:
            raise StoreError(f"nothing in the Store is {key!r}")
        moment = datetime.now(UTC)
        row.declined_at = moment
        row.review_note = note
        row.published = False
        row.updated_at = moment
        session.flush()
        return listing_json(row)


def restore_listing(engine: Any, key: str) -> dict[str, Any]:
    """Back into the queue: a declined entry the owner wants to look at again."""
    from sqlalchemy import select  # noqa: PLC0415

    from lab.db.engine import session_scope  # noqa: PLC0415
    from lab.db.models import StoreListing  # noqa: PLC0415

    with session_scope(engine) as session:
        row = session.execute(
            select(StoreListing).filter_by(listing_key=key)
        ).scalar_one_or_none()
        if row is None:
            raise StoreError(f"nothing in the Store is {key!r}")
        row.declined_at = None
        row.review_note = None
        row.updated_at = datetime.now(UTC)
        session.flush()
        return listing_json(row)


def listings(engine: Any, *, published_only: bool = True) -> list[dict[str, Any]]:
    """Every listing, as plain dictionaries, name order."""
    from sqlalchemy import select  # noqa: PLC0415

    from lab.db.engine import session_scope  # noqa: PLC0415
    from lab.db.models import StoreListing  # noqa: PLC0415

    query = select(StoreListing).order_by(StoreListing.name, StoreListing.listing_key)
    if published_only:
        query = query.where(StoreListing.published.is_(True))
    with session_scope(engine) as session:
        return [listing_json(row) for row in session.execute(query).scalars()]


def listing(engine: Any, key: str) -> dict[str, Any] | None:
    """One listing by key, published or not, or ``None``."""
    from sqlalchemy import select  # noqa: PLC0415

    from lab.db.engine import session_scope  # noqa: PLC0415
    from lab.db.models import StoreListing  # noqa: PLC0415

    with session_scope(engine) as session:
        row = session.execute(
            select(StoreListing).filter_by(listing_key=key)
        ).scalar_one_or_none()
        return listing_json(row) if row is not None else None


def listing_for_api(engine: Any, api_key: str) -> dict[str, Any] | None:
    """The corpus-backed listing for one API, or ``None`` if it is not offered."""
    from sqlalchemy import select  # noqa: PLC0415

    from lab.db.engine import session_scope  # noqa: PLC0415
    from lab.db.models import StoreListing  # noqa: PLC0415

    with session_scope(engine) as session:
        row = session.execute(
            select(StoreListing).filter_by(api_key=api_key)
        ).scalar_one_or_none()
        return listing_json(row) if row is not None else None


def _free_key(session: Any, wanted: str) -> str:
    from sqlalchemy import select  # noqa: PLC0415

    from lab.db.models import StoreListing  # noqa: PLC0415

    candidate, n = wanted, 2
    while session.execute(
        select(StoreListing.id).filter_by(listing_key=candidate)
    ).scalar_one_or_none() is not None:
        candidate, n = f"{wanted}-{n}", n + 1
    return candidate


def ensure_corpus_listing(engine: Any, api_key: str, **values: Any) -> dict[str, Any]:
    """A `corpus` listing for one API, created or brought up to date. Published.

    Matched on ``api_key`` and never on the display name: an operator renaming
    an API must not create a second listing beside the first. The key is the
    corpus id, which is already unique and already what every link uses; a
    catalog row that happens to have the same slug is given way to rather than
    overwritten.

    Two writers reach for this row -- the request that approved or took the API,
    and the mirror running off its thread -- and both check before inserting.
    The loser of that race hits the unique constraint; it tries once more and
    finds the row the winner wrote, which is the outcome both wanted.
    """
    from sqlalchemy.exc import IntegrityError  # noqa: PLC0415

    try:
        return _write_corpus_listing(engine, api_key, values)
    except IntegrityError:
        return _write_corpus_listing(engine, api_key, values)


def _write_corpus_listing(engine: Any, api_key: str, values: dict[str, Any]) -> dict[str, Any]:
    from sqlalchemy import select  # noqa: PLC0415

    from lab.db.engine import session_scope  # noqa: PLC0415
    from lab.db.models import StoreListing  # noqa: PLC0415

    moment = datetime.now(UTC)
    with session_scope(engine) as session:
        row = session.execute(
            select(StoreListing).filter_by(api_key=api_key)
        ).scalar_one_or_none()
        if row is None:
            row = StoreListing(
                listing_key=_free_key(session, api_key), api_key=api_key,
                source=CORPUS, name=values.get("name") or api_key,
                created_at=moment,
            )
            session.add(row)
        for column, value in values.items():
            if hasattr(row, column):
                setattr(row, column, value)
        row.published = True
        row.updated_at = moment
        session.flush()
        return listing_json(row)


def retire_corpus_listing(engine: Any, api_key: str, *, drop: bool = False) -> bool:
    """Take a corpus API off the shelf: unpublish it, or drop the row entirely.

    Withdrawing unpublishes and keeps the row, so the people who took it keep a
    holding that points at something. Deleting the API drops it: a listing for
    an API that is no longer in the corpus offers a shelf with nothing on it.
    """
    from sqlalchemy import select  # noqa: PLC0415

    from lab.db.engine import session_scope  # noqa: PLC0415
    from lab.db.models import StoreListing  # noqa: PLC0415

    with session_scope(engine) as session:
        row = session.execute(
            select(StoreListing).filter_by(api_key=api_key)
        ).scalar_one_or_none()
        if row is None:
            return False
        if drop:
            session.delete(row)
        else:
            row.published = False
            row.updated_at = datetime.now(UTC)
        return True


def corpus_listings(engine: Any) -> dict[str, dict[str, Any]]:
    """Every corpus-backed listing by its api key, published or not."""
    from sqlalchemy import select  # noqa: PLC0415

    from lab.db.engine import session_scope  # noqa: PLC0415
    from lab.db.models import StoreListing  # noqa: PLC0415

    with session_scope(engine) as session:
        return {
            row.api_key: listing_json(row)
            for row in session.execute(
                select(StoreListing).where(StoreListing.source == CORPUS)
            ).scalars()
        }


# ---------------------------------------------------------------------------
# Holdings
# ---------------------------------------------------------------------------


def holding_json(row: Any) -> dict[str, Any]:
    return {
        "listing_id": row.listing_id,
        "holder": row.holder_key,
        "origin": row.origin,
        "added_at": row.added_at.isoformat() if row.added_at else None,
    }


def _holder_filter(column: Any, holder_key: str | None):
    return column.is_(None) if holder_key is None else column == holder_key


def _resolve_user_id(session: Any, holder_key: str | None) -> int | None:
    """The `app_user` row behind a session subject, when there is one.

    ``db:<id>`` names it directly. A declared account's id is its `user_key` in
    the mirror, which the sync writes; before the first sync there is no row,
    and the holding keeps the key and no id -- which is the state the column is
    nullable for.
    """
    if not holder_key:
        return None
    from sqlalchemy import select  # noqa: PLC0415

    from lab.db.models import AppUser  # noqa: PLC0415

    if holder_key.startswith("db:"):
        try:
            candidate = int(holder_key.removeprefix("db:"))
        except ValueError:
            return None
        return session.execute(
            select(AppUser.id).filter_by(id=candidate)
        ).scalar_one_or_none()
    return session.execute(
        select(AppUser.id).filter_by(user_key=holder_key).order_by(AppUser.id)
    ).scalars().first()


def holdings(engine: Any, holder_key: str | None) -> dict[int, dict[str, Any]]:
    """What one person holds, by listing id. ``None`` is the local operator."""
    from sqlalchemy import select  # noqa: PLC0415

    from lab.db.engine import session_scope  # noqa: PLC0415
    from lab.db.models import LibraryEntry  # noqa: PLC0415

    with session_scope(engine) as session:
        rows = session.execute(
            select(LibraryEntry).where(_holder_filter(LibraryEntry.holder_key, holder_key))
        ).scalars()
        return {row.listing_id: holding_json(row) for row in rows}


def holder_counts(engine: Any) -> dict[int, int]:
    """How many people hold each listing. For the detail screen and the facets."""
    from sqlalchemy import func, select  # noqa: PLC0415

    from lab.db.engine import session_scope  # noqa: PLC0415
    from lab.db.models import LibraryEntry  # noqa: PLC0415

    with session_scope(engine) as session:
        rows = session.execute(
            select(LibraryEntry.listing_id, func.count()).group_by(LibraryEntry.listing_id)
        ).all()
        return {listing_id: int(count) for listing_id, count in rows}


def holders(engine: Any, listing_id: int) -> list[dict[str, Any]]:
    """Who holds one listing, oldest first."""
    from sqlalchemy import select  # noqa: PLC0415

    from lab.db.engine import session_scope  # noqa: PLC0415
    from lab.db.models import LibraryEntry  # noqa: PLC0415

    with session_scope(engine) as session:
        return [
            holding_json(row)
            for row in session.execute(
                select(LibraryEntry).filter_by(listing_id=listing_id)
                .order_by(LibraryEntry.added_at, LibraryEntry.id)
            ).scalars()
        ]


def take(
    engine: Any, *, listing_key: str, holder_key: str | None, origin: str = ORIGIN_STORE,
) -> dict[str, Any]:
    """Put one listing in one person's library. Idempotent; refuses the unpublished.

    A second take is the button pressed twice and returns the holding that
    already exists. The unique constraint holds that for a named person; for the
    local operator -- ``NULL``, which a constraint does not compare -- the check
    is here, which is the one place a holding is written.
    """
    if origin not in ORIGINS:
        raise StoreError(f"{origin!r} is not how a holding comes to exist: {sorted(ORIGINS)}")
    from sqlalchemy import select  # noqa: PLC0415

    from lab.db.engine import session_scope  # noqa: PLC0415
    from lab.db.models import LibraryEntry, StoreListing  # noqa: PLC0415

    with session_scope(engine) as session:
        row = session.execute(
            select(StoreListing).filter_by(listing_key=listing_key)
        ).scalar_one_or_none()
        if row is None:
            raise StoreError(f"nothing in the Store is {listing_key!r}")
        if not row.published:
            raise StoreError(
                f"{row.name} has been withdrawn from the Store, so it cannot be taken. "
                f"Whoever took it before still has it."
            )
        existing = session.execute(
            select(LibraryEntry).where(
                LibraryEntry.listing_id == row.id,
                _holder_filter(LibraryEntry.holder_key, holder_key),
            )
        ).scalar_one_or_none()
        if existing is not None:
            return {**holding_json(existing), "already": True, "listing": listing_json(row)}
        entry = LibraryEntry(
            listing_id=row.id, holder_key=holder_key,
            user_id=_resolve_user_id(session, holder_key), origin=origin,
            added_at=datetime.now(UTC),
        )
        session.add(entry)
        session.flush()
        return {**holding_json(entry), "already": False, "listing": listing_json(row)}


def release(engine: Any, *, listing_key: str, holder_key: str | None) -> bool:
    """Take one listing out of one person's library. Nothing else changes.

    The listing stays in the Store, everybody else's holding stays, and any
    project that references the API keeps the reference: releasing is about the
    person's own shelf and nothing further.
    """
    from sqlalchemy import delete, select  # noqa: PLC0415

    from lab.db.engine import session_scope  # noqa: PLC0415
    from lab.db.models import LibraryEntry, StoreListing  # noqa: PLC0415

    with session_scope(engine) as session:
        row = session.execute(
            select(StoreListing).filter_by(listing_key=listing_key)
        ).scalar_one_or_none()
        if row is None:
            raise StoreError(f"nothing in the Store is {listing_key!r}")
        result = session.execute(
            delete(LibraryEntry).where(
                LibraryEntry.listing_id == row.id,
                _holder_filter(LibraryEntry.holder_key, holder_key),
            )
        )
        return bool(result.rowcount)


def stats(engine: Any) -> dict[str, Any]:
    """What the Store holds and how much of it people have taken."""
    from sqlalchemy import func, select  # noqa: PLC0415

    from lab.db.engine import session_scope  # noqa: PLC0415
    from lab.db.models import LibraryEntry, StoreListing  # noqa: PLC0415

    with session_scope(engine) as session:
        by_source = session.execute(
            select(StoreListing.source, StoreListing.published, func.count())
            .group_by(StoreListing.source, StoreListing.published)
        ).all()
        by_region = session.execute(
            select(StoreListing.region, func.count())
            .where(StoreListing.published.is_(True))
            .group_by(StoreListing.region).order_by(func.count().desc())
        ).all()
        held = session.execute(
            select(func.count(func.distinct(LibraryEntry.listing_id)))
        ).scalar_one()
        holders_n = session.execute(
            select(func.count(func.distinct(LibraryEntry.holder_key)))
        ).scalar_one()
        entries = session.execute(select(func.count()).select_from(LibraryEntry)).scalar_one()
    return {
        "listings": [
            {"kind": source, "published": bool(published), "count": int(count)}
            for source, published, count in by_source
        ],
        "regions": [{"region": region, "count": int(count)} for region, count in by_region],
        "held_listings": int(held),
        "holders": int(holders_n),
        "holdings": int(entries),
    }


__all__ = [
    "CATALOG",
    "CORPUS",
    "DOCUMENTED",
    "ERROR",
    "FACT_COLUMNS",
    "FOUND",
    "HEURISTIC",
    "NOT_FOUND",
    "OPERATOR",
    "ORIGINS",
    "ORIGIN_FILE",
    "ORIGIN_OWNER",
    "ORIGIN_PROJECT",
    "ORIGIN_STORE",
    "SETTING_PREFIX",
    "SeedReport",
    "StoreError",
    "approve_listing",
    "corpus_listings",
    "decline_listing",
    "ensure_corpus_listing",
    "ensure_seeded",
    "holder_counts",
    "holders",
    "holdings",
    "import_catalog",
    "listing",
    "listing_for_api",
    "listing_json",
    "listings",
    "record_preparation",
    "release",
    "restore_listing",
    "retire_corpus_listing",
    "seed_bundled",
    "seed_catalog",
    "stats",
    "take",
]
