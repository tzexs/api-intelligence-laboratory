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
    #: Shipped documents read into the Store at seed time.
    documents_read: int = 0
    errors: list[str] = field(default_factory=list)

    def to_json(self) -> dict[str, Any]:
        return {
            "catalog": self.catalog, "created": self.created, "updated": self.updated,
            "unchanged": self.unchanged, "skipped": self.skipped,
            "documents_read": self.documents_read, "errors": list(self.errors),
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

    A new row is on the shelf: the Store shows the catalog, and only the owner
    declining a row takes it off (Proposal 0012). A row that was approved and
    became corpus-backed keeps its ``api_key`` and its standing; the file only
    refreshes what a catalog knows.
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
                **values, source=CATALOG, catalog=catalog.name, published=True,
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
        else:
            _upsert_entries(session, catalog, report)
            _set_setting(session, key, catalog.sha256)
    # The documents this package ships are read at seed time: five local files,
    # no network, and the listings they describe reach `documented` before
    # anybody opens the Store. Read even when the file is unchanged -- a
    # database migrated to this revision has the rows and no reading, and an
    # unchanged document is a comparison, not a rewrite. Everything named by a
    # URL waits for a pass.
    from lab.store import prepare as prepare_mod  # noqa: PLC0415

    try:
        report.documents_read = prepare_mod.read_shipped_documents(
            engine, [e.key for e in catalog.entries if e.spec_url]
        )
    except Exception as exc:  # noqa: BLE001 - a shipped document must not block a seed
        report.errors.append(f"shipped documents: {type(exc).__name__}: {exc}")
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


#: Engines this process has already seeded, by URL. A memo, not the answer:
#: see :func:`ensure_seeded` for why the database is asked as well.
_SEEDED: set[str] = set()


def _has_listings(engine: Any) -> bool:
    """Whether this database already holds a Store. One indexed query."""
    from sqlalchemy import select  # noqa: PLC0415

    from lab.db.engine import session_scope  # noqa: PLC0415
    from lab.db.models import StoreListing  # noqa: PLC0415

    try:
        with session_scope(engine) as session:
            return session.execute(select(StoreListing.id).limit(1)).first() is not None
    except Exception:  # pragma: no cover - an unreadable Store is an unseeded one
        return False


def ensure_seeded(engine: Any) -> None:
    """Seed the bundled catalogs the first time this process reads the Store.

    Lazy rather than at start, so an application that never opens the Store --
    which is most of the test suite -- never pays for it. Swallowed, because a
    catalog that fails to seed must not take the library screen down with it;
    the failure is logged and `bench store seed` says the same thing out loud.

    **The memo is checked against the database, not trusted on its own.** It is
    keyed by the engine's URL, and for SQLite a URL is a *path* -- which names
    a place, not a database. Delete the file and make another one there and the
    memo still says "seeded" while the Store is empty, and the screen shows
    nothing with no error anywhere. That is not hypothetical: pytest numbers
    its temporary directories by counting the ones that exist, so a policy of
    removing them hands a later test a path an earlier one used, and ten tests
    failed that way with no shared explanation. One indexed query on a path
    already being read is worth more than the risk of answering from a memo
    about a database that no longer exists.
    """
    url = str(engine.url)
    if url in _SEEDED and _has_listings(engine):
        return
    _SEEDED.discard(url)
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


def document_json(row: Any) -> dict[str, Any]:
    """A document row as the interface reads it. The bytes stay in the database."""
    return {
        "id": row.id,
        "listing_id": row.listing_id,
        "uri": row.uri,
        "media_type": row.media_type,
        "sha256": row.sha256,
        "byte_length": row.byte_length,
        "title": row.title,
        "openapi_version": row.openapi_version,
        "api_version": row.api_version,
        "servers": list(row.servers) if row.servers else [],
        "operation_count": int(row.operation_count or 0),
        "read_at": row.read_at.isoformat() if row.read_at else None,
    }


def operation_json(row: Any) -> dict[str, Any]:
    """One operation, without its definition: what a shelf shows."""
    return {
        "key": row.operation_key,
        "method": row.method,
        "path": row.path,
        "summary": row.summary,
        "tags": list(row.tags) if row.tags else [],
        "deprecated": row.deprecated,
        "parameter_count": int(row.parameter_count or 0),
        "pagination_style": row.pagination_style,
        "pagination_basis": row.pagination_basis,
        "response_formats": list(row.response_formats) if row.response_formats else [],
    }


def record_document(
    engine: Any, key: str, *, data: bytes, facts: dict[str, Any],
    operations: list[dict[str, Any]],
) -> dict[str, Any]:
    """Keep one listing's document and its operations. Replaces what was there.

    Replaced whole rather than merged: the operations are one reading of one
    document, and a document that changed under its URL is a new reading. An
    unchanged document (same sha256) is not rewritten -- the rows stay, and so
    does ``read_at``, which then honestly says when it was last *read*.
    """
    from sqlalchemy import select  # noqa: PLC0415

    from lab.db.engine import session_scope  # noqa: PLC0415
    from lab.db.models import StoreDocument, StoreListing, StoreOperation  # noqa: PLC0415

    with session_scope(engine) as session:
        listing = session.execute(
            select(StoreListing).filter_by(listing_key=key)
        ).scalar_one_or_none()
        if listing is None:
            raise StoreError(f"nothing in the Store is {key!r}")
        row = session.execute(
            select(StoreDocument).filter_by(listing_id=listing.id)
        ).scalar_one_or_none()
        if row is not None and row.sha256 == facts["sha256"] and row.uri == facts["uri"]:
            return document_json(row)
        if row is not None:
            session.delete(row)
            session.flush()
        # A document this package ships is not copied into the database. The
        # bytes are already on this disk, addressed by the ``uri`` and pinned
        # by the ``sha256`` beside it, so a second copy per database buys
        # nothing and costs the document's whole size every time a database is
        # made -- nine megabytes across the fifty-one shipped, in every test
        # database the suite builds. ``document_bytes`` reads the package for
        # these, so nothing downstream can tell the difference.
        from lab.store import bundled as bundled_mod  # noqa: PLC0415

        content = b"" if bundled_mod.is_bundled(str(facts["uri"])) else data
        row = StoreDocument(
            listing_id=listing.id, uri=str(facts["uri"]), media_type=str(facts["media_type"]),
            sha256=str(facts["sha256"]), byte_length=int(facts["byte_length"]), content=content,
            title=facts.get("title"), openapi_version=facts.get("openapi_version"),
            api_version=facts.get("api_version"), servers=list(facts.get("servers") or []),
            operation_count=len(operations), read_at=datetime.now(UTC),
        )
        session.add(row)
        session.flush()
        for operation in operations:
            session.add(StoreOperation(
                document_id=row.id, listing_id=listing.id, **operation,
            ))
        session.flush()
        return document_json(row)


def drop_document(engine: Any, key: str) -> bool:
    """Forget a listing's document and operations: a pass concluded there is none."""
    from sqlalchemy import select  # noqa: PLC0415

    from lab.db.engine import session_scope  # noqa: PLC0415
    from lab.db.models import StoreDocument, StoreListing  # noqa: PLC0415

    with session_scope(engine) as session:
        listing = session.execute(
            select(StoreListing).filter_by(listing_key=key)
        ).scalar_one_or_none()
        if listing is None:
            return False
        row = session.execute(
            select(StoreDocument).filter_by(listing_id=listing.id)
        ).scalar_one_or_none()
        if row is None:
            return False
        session.delete(row)
        return True


def documents(engine: Any) -> dict[int, dict[str, Any]]:
    """Every document, by listing id, without bytes or operations. For the shelf."""
    from sqlalchemy import select  # noqa: PLC0415

    from lab.db.engine import session_scope  # noqa: PLC0415
    from lab.db.models import StoreDocument  # noqa: PLC0415

    with session_scope(engine) as session:
        return {
            row.listing_id: document_json(row)
            for row in session.execute(select(StoreDocument)).scalars()
        }


def document(engine: Any, listing_id: int) -> dict[str, Any] | None:
    from sqlalchemy import select  # noqa: PLC0415

    from lab.db.engine import session_scope  # noqa: PLC0415
    from lab.db.models import StoreDocument  # noqa: PLC0415

    with session_scope(engine) as session:
        row = session.execute(
            select(StoreDocument).filter_by(listing_id=listing_id)
        ).scalar_one_or_none()
        return document_json(row) if row is not None else None


def document_bytes(engine: Any, listing_id: int) -> tuple[bytes, str] | None:
    """The document itself, for building from it. ``(bytes, media_type)``.

    One document a caller can build from, wherever it is kept. A document
    fetched from a URL is kept in the row, because the URL may answer
    differently tomorrow and the point is to build from the one a person saw.
    A document this package ships is read back out of the package: it cannot
    drift, it is addressed by the ``uri``, and copying it into every database
    would cost its whole size for nothing.
    """
    from sqlalchemy import select  # noqa: PLC0415

    from lab.db.engine import session_scope  # noqa: PLC0415
    from lab.db.models import StoreDocument  # noqa: PLC0415
    from lab.store import bundled as bundled_mod  # noqa: PLC0415

    with session_scope(engine) as session:
        row = session.execute(
            select(StoreDocument).filter_by(listing_id=listing_id)
        ).scalar_one_or_none()
        if row is None:
            return None
        if bundled_mod.is_bundled(row.uri):
            try:
                return bundled_mod.read_spec(row.uri)
            except bundled_mod.BundledSpecError:
                # The row names a document this package no longer ships. Say
                # nothing rather than something wrong; the listing can be
                # prepared again.
                return None
        return (bytes(row.content), row.media_type)


def operations(engine: Any, listing_id: int) -> list[dict[str, Any]]:
    """A listing's operations, document order, without their definitions."""
    from sqlalchemy import select  # noqa: PLC0415

    from lab.db.engine import session_scope  # noqa: PLC0415
    from lab.db.models import StoreOperation  # noqa: PLC0415

    with session_scope(engine) as session:
        return [
            operation_json(row)
            for row in session.execute(
                select(StoreOperation).filter_by(listing_id=listing_id)
                .order_by(StoreOperation.id)
            ).scalars()
        ]


def operation_definitions(engine: Any, listing_id: int) -> list[dict[str, Any]]:
    """The definitions themselves: what materialising the API writes out."""
    from sqlalchemy import select  # noqa: PLC0415

    from lab.db.engine import session_scope  # noqa: PLC0415
    from lab.db.models import StoreOperation  # noqa: PLC0415

    with session_scope(engine) as session:
        return [
            dict(row.definition)
            for row in session.execute(
                select(StoreOperation).filter_by(listing_id=listing_id)
                .order_by(StoreOperation.id)
            ).scalars()
        ]


def approve_listing(
    engine: Any, key: str, *, api_key: str, note: str | None = None,
) -> dict[str, Any]:
    """A catalog row becomes the listing of the corpus API built from it.

    The catalog's columns stay -- region, category, what the document said --
    and the row now names the API that was imported, which is what puts it in
    the Store and makes it takeable.

    The mirror runs off its own thread and may have written a `corpus` row for
    the new API from its library file before this ran; the key is unique, and
    that row is the same API. It is absorbed: whoever holds it holds the
    catalog row from now on, and it goes, so the API has one listing -- the
    one with the catalog's columns and the document read for it.
    """
    from sqlalchemy import select  # noqa: PLC0415

    from lab.db.engine import session_scope  # noqa: PLC0415
    from lab.db.models import LibraryEntry, StoreListing  # noqa: PLC0415

    with session_scope(engine) as session:
        row = session.execute(
            select(StoreListing).filter_by(listing_key=key)
        ).scalar_one_or_none()
        if row is None:
            raise StoreError(f"nothing in the Store is {key!r}")
        twin = session.execute(
            select(StoreListing).where(
                StoreListing.api_key == api_key, StoreListing.id != row.id
            )
        ).scalar_one_or_none()
        if twin is not None:
            held_here = {
                h.holder_key for h in session.execute(
                    select(LibraryEntry).filter_by(listing_id=row.id)
                ).scalars()
            }
            for holding in session.execute(
                select(LibraryEntry).filter_by(listing_id=twin.id)
            ).scalars():
                if holding.holder_key in held_here:
                    session.delete(holding)
                else:
                    holding.listing_id = row.id
            session.flush()
            session.delete(twin)
            session.flush()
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
    from lab.db.audit import resolve_user_id  # noqa: PLC0415

    return resolve_user_id(session, holder_key)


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
    "document",
    "document_bytes",
    "document_json",
    "documents",
    "drop_document",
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
    "operation_definitions",
    "operation_json",
    "operations",
    "record_document",
    "record_preparation",
    "release",
    "restore_listing",
    "retire_corpus_listing",
    "seed_bundled",
    "seed_catalog",
    "stats",
    "take",
]
