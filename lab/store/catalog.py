"""Reading a catalog of APIs -- a markdown table somebody curated -- into listings.

The first catalog (496 APIs across Brazil, Europe and the United States,
September 2026) arrived as a markdown table with fifteen columns, twelve of which
say ``Varies`` or ``N/A`` on every single row. Those columns are kept as
*unknown*, never as the string that was there: "Varies" is not a fact about an
API, it is an admission that nobody checked, and the interface renders it the
way it renders every other thing nobody has established. What the catalog does
know -- the name, the region, the category, where the documentation is, what
kind of project it suits and how hard it is -- is what a listing carries.

Everything in a bundled catalog is English -- the headers, the regions, the
categories, the suggested projects -- and a catalog handed to ``bench store
import`` is expected to be too. The names of the APIs are proper nouns and stay
as their owners spell them.

The file is the reviewable form. A change to the Store's catalog is a change to
a markdown table in a commit, and :func:`load_catalog` is what turns it into
rows. The bundled catalogs live beside this module so an installed package can
seed the Store without a working directory being right.
"""

from __future__ import annotations

import hashlib
import re
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

#: Where the catalogs this package ships live. One markdown file per catalog.
CATALOGS_DIR = Path(__file__).parent / "catalogs"

#: Cell values that mean "the catalog does not know". Compared case-insensitively
#: after whitespace is collapsed. ``REST/other`` and ``JSON/XML/CSV or other``
#: are here because every one of the 496 rows carries exactly those two strings,
#: which makes them a template's placeholder and not an observation.
UNKNOWN_CELLS: frozenset[str] = frozenset({
    "", "-", "—", "n/d", "n/a", "na", "nd", "varies", "unknown", "?",
    "rest/other", "json/xml/csv or other",
})

#: The columns, in the order the table has them. Read by position rather than
#: by header, so a catalog whose header row says ``Country`` where this one says
#: ``Region`` still loads; the header row is recognised by its first cell.
COLUMNS: tuple[str, ...] = (
    "name", "region", "category", "url", "documentation_url", "auth", "pricing",
    "rate_limit", "protocol", "formats", "pagination", "webhooks", "streaming",
    "suggested_project", "difficulty",
    # Two columns the first catalog did not have. `bench store prepare` fills
    # them: where an OpenAPI document was found, and on what basis the cells
    # above were filled -- `documented` (read out of that document) or
    # `heuristic` (keywords on the documentation page). A catalog without them
    # still loads; both are then unknown.
    "spec_url", "basis",
)

#: The header row `render_catalog` writes, one per column, in the same order.
HEADERS: tuple[str, ...] = (
    "API", "Region", "Category", "URL", "Documentation", "Auth", "Free/Paid",
    "Rate limit", "REST/GraphQL", "JSON/XML/CSV", "Pagination", "Webhook",
    "Streaming", "Suggested project", "Difficulty", "OpenAPI", "Basis",
)

#: What `basis` may say. Closed, and the check constraint agrees.
BASES: frozenset[str] = frozenset({"documented", "heuristic"})

_HEADER_FIRST_CELL = re.compile(r"^(api|name)$", re.IGNORECASE)
_SEPARATOR_CELL = re.compile(r"^:?-{2,}:?$")
_LEVEL = re.compile(r"^\s*(\d+)")


class CatalogError(ValueError):
    """A catalog file that cannot be read as one, stated readably."""


def fold(text: str) -> str:
    """Lowercase, accents stripped, whitespace collapsed. For matching, never display."""
    decomposed = unicodedata.normalize("NFKD", str(text or ""))
    stripped = "".join(ch for ch in decomposed if not unicodedata.combining(ch))
    return " ".join(stripped.lower().split())


def listing_key(name: str, *, region: str | None = None) -> str:
    """A stable slug for a listing, from its display name.

    Kebab-case rather than the corpus's snake_case on purpose: a listing is not a
    corpus entry, and giving the two the same shape would invite somebody to
    treat a catalog key as a directory that exists. ``region`` is appended only
    by the caller that knows two regions share a name -- see
    :func:`load_catalog`.
    """
    base = re.sub(r"[^a-z0-9]+", "-", fold(name)).strip("-") or "listing"
    if region:
        base = f"{base}-{re.sub(r'[^a-z0-9]+', '-', fold(region)).strip('-')}"
    return base[:120]


def _cell(value: str) -> str | None:
    """A cell's text, or ``None`` when the catalog is saying it does not know."""
    text = " ".join(str(value or "").strip().split())
    if fold(text) in UNKNOWN_CELLS:
        return None
    return text


def _url(value: str) -> str | None:
    text = _cell(value)
    if text is None:
        return None
    text = text.strip("<>").strip()
    if not text.startswith(("http://", "https://")):
        return None
    return text


def _spec_url(value: str) -> str | None:
    """The ``OpenAPI`` column: a URL, or the name of a document this package ships.

    ``bundled:<file>`` is a document under ``lab/store/specs/`` -- either the
    provider's own, copied verbatim, or one the maintainers wrote from the
    documentation, and :mod:`lab.store.bundled` records which. Only that column
    accepts the form; a website or a documentation page is always a URL.
    """
    text = _cell(value)
    if text is None:
        return None
    text = text.strip("<>").strip()
    if text.startswith("bundled:"):
        return text
    return _url(text)


def _flag(value: str) -> bool | None:
    """``yes``/``no`` to a boolean; anything else stays unknown."""
    text = _cell(value)
    if text is None:
        return None
    folded = fold(text)
    if folded in {"yes", "true", "y"}:
        return True
    if folded in {"no", "false", "n", "none"}:
        return False
    return None


def _formats(value: str) -> tuple[str, ...] | None:
    """``JSON/XML`` to ``("json", "xml")``: lowercase, the way the corpus names them."""
    text = _cell(value)
    if text is None:
        return None
    parts = [p.strip().lower() for p in re.split(r"[/,;]", text) if p.strip()]
    return tuple(dict.fromkeys(parts)) or None


def _basis(value: str) -> str | None:
    text = _cell(value)
    if text is None:
        return None
    folded = fold(text)
    return folded if folded in BASES else None


def _level(difficulty: str | None) -> int | None:
    if not difficulty:
        return None
    match = _LEVEL.match(difficulty)
    return int(match.group(1)) if match else None


@dataclass(frozen=True)
class CatalogEntry:
    """One row of a catalog, cleaned. Everything unknown is ``None``."""

    key: str
    name: str
    region: str
    category: str | None = None
    url: str | None = None
    documentation_url: str | None = None
    auth: str | None = None
    pricing: str | None = None
    rate_limit: str | None = None
    protocol: str | None = None
    formats: tuple[str, ...] | None = None
    pagination: str | None = None
    webhooks: bool | None = None
    streaming: bool | None = None
    suggested_project: str | None = None
    difficulty: str | None = None
    difficulty_level: int | None = None
    spec_url: str | None = None
    basis: str | None = None
    #: Which section of the catalog the row was under, when the file had them.
    section: str | None = None

    def to_row(self) -> dict[str, Any]:
        """The listing's columns, as :class:`lab.db.models.StoreListing` names them."""
        return {
            "listing_key": self.key,
            "name": self.name,
            "region": self.region,
            "category": self.category,
            "url": self.url,
            "documentation_url": self.documentation_url,
            "auth": self.auth,
            "pricing": self.pricing,
            "rate_limit": self.rate_limit,
            "protocol": self.protocol,
            "formats": list(self.formats) if self.formats else None,
            "pagination": self.pagination,
            "webhooks": self.webhooks,
            "streaming": self.streaming,
            "suggested_project": self.suggested_project,
            "difficulty": self.difficulty,
            "difficulty_level": self.difficulty_level,
            "spec_url": self.spec_url,
            "basis": self.basis,
        }

    def cells(self) -> list[str]:
        """The row as the markdown table writes it, one cell per column."""
        flag = {True: "yes", False: "no", None: "Varies"}
        return [
            self.name,
            self.region,
            self.category or "Varies",
            f"<{self.url}>" if self.url else "N/A",
            f"<{self.documentation_url}>" if self.documentation_url else "N/A",
            self.auth or "Varies",
            self.pricing or "Varies",
            self.rate_limit or "N/A",
            self.protocol or "REST/other",
            "/".join(self.formats) if self.formats else "JSON/XML/CSV or other",
            self.pagination or "Varies",
            flag[self.webhooks],
            flag[self.streaming],
            self.suggested_project or "N/A",
            self.difficulty or "N/A",
            f"<{self.spec_url}>" if self.spec_url else "N/A",
            self.basis or "N/A",
        ]


@dataclass(frozen=True)
class Catalog:
    """A catalog file, read. ``sha256`` is what decides whether it was seeded already."""

    name: str
    path: Path | None
    sha256: str
    entries: tuple[CatalogEntry, ...] = ()
    #: Rows that could not be read, with why. Returned rather than raised, so one
    #: broken line does not stop the other 495 from loading -- but returned, so
    #: nobody believes the catalog is whole when it is not.
    errors: tuple[str, ...] = ()
    regions: dict[str, int] = field(default_factory=dict)


def _split_row(line: str) -> list[str]:
    inner = line.strip()
    if inner.startswith("|"):
        inner = inner[1:]
    if inner.endswith("|"):
        inner = inner[:-1]
    return [cell.strip() for cell in inner.split("|")]


def parse_catalog(text: str, *, name: str = "catalog") -> Catalog:
    """Read a markdown catalog. Never raises for a bad row; see :class:`Catalog`."""
    digest = hashlib.sha256(text.encode("utf-8")).hexdigest()
    entries: list[CatalogEntry] = []
    errors: list[str] = []
    section: str | None = None
    seen_by_name: dict[str, set[str]] = {}

    raw_rows: list[tuple[int, str | None, list[str]]] = []
    for number, line in enumerate(text.splitlines(), start=1):
        stripped = line.strip()
        if stripped.startswith("## "):
            section = stripped[3:].strip() or None
            continue
        if not stripped.startswith("|"):
            continue
        cells = _split_row(stripped)
        if not cells or all(_SEPARATOR_CELL.match(c) for c in cells if c):
            continue
        if _HEADER_FIRST_CELL.match(cells[0]):
            continue
        raw_rows.append((number, section, cells))

    # First pass: which display names appear under more than one region. Those
    # get the region in their key, all of them, so the key does not depend on
    # which row happened to be read first.
    for _, section_name, cells in raw_rows:
        if len(cells) < 2:
            continue
        display, region = _cell(cells[0]), _cell(cells[1]) or section_name
        if display and region:
            seen_by_name.setdefault(fold(display), set()).add(fold(region))

    regions: dict[str, int] = {}
    keys: set[str] = set()
    for number, section_name, cells in raw_rows:
        if len(cells) < 3:
            errors.append(f"line {number}: {len(cells)} cell(s), expected at least 3")
            continue
        padded = cells + [""] * (len(COLUMNS) - len(cells))
        values = dict(zip(COLUMNS, padded, strict=False))
        display = _cell(values["name"])
        region = _cell(values["region"]) or section_name
        if not display:
            errors.append(f"line {number}: a row with no API name")
            continue
        if not region:
            errors.append(f"line {number}: {display!r} has no region and no section")
            continue
        ambiguous = len(seen_by_name.get(fold(display), ())) > 1
        key = listing_key(display, region=region if ambiguous else None)
        if key in keys:
            errors.append(f"line {number}: {display!r} repeats an earlier row ({key})")
            continue
        keys.add(key)
        difficulty = _cell(values["difficulty"])
        spec_url = _spec_url(values["spec_url"])
        basis = _basis(values["basis"])
        if basis == "documented" and not spec_url:
            # A document's word with no document named is a portal's document
            # read as this listing's -- what a pass before the shared-page rule
            # did to nine rows. The cells stay, as the catalog's word; the claim
            # that a document said them does not.
            basis = None
        entries.append(CatalogEntry(
            key=key,
            name=display,
            region=region,
            category=_cell(values["category"]),
            url=_url(values["url"]),
            documentation_url=_url(values["documentation_url"]),
            auth=_cell(values["auth"]),
            pricing=_cell(values["pricing"]),
            rate_limit=_cell(values["rate_limit"]),
            protocol=_cell(values["protocol"]),
            formats=_formats(values["formats"]),
            pagination=_cell(values["pagination"]),
            webhooks=_flag(values["webhooks"]),
            streaming=_flag(values["streaming"]),
            suggested_project=_cell(values["suggested_project"]),
            difficulty=difficulty,
            difficulty_level=_level(difficulty),
            spec_url=spec_url,
            basis=basis,
            section=section_name,
        ))
        regions[region] = regions.get(region, 0) + 1

    return Catalog(
        name=name, path=None, sha256=digest, entries=tuple(entries),
        errors=tuple(errors), regions=regions,
    )


def load_catalog(path: Path) -> Catalog:
    path = Path(path)
    if not path.exists():
        raise CatalogError(f"no catalog at {path}")
    parsed = parse_catalog(path.read_text("utf-8"), name=path.stem)
    return Catalog(
        name=parsed.name, path=path, sha256=parsed.sha256, entries=parsed.entries,
        errors=parsed.errors, regions=parsed.regions,
    )


def bundled_catalogs() -> list[Path]:
    """The catalogs this package ships, oldest name first."""
    if not CATALOGS_DIR.exists():
        return []
    return sorted(CATALOGS_DIR.glob("*.md"))


def _table(rows: list[list[str]]) -> str:
    widths = [max(len(h), *(len(r[i]) for r in rows)) for i, h in enumerate(HEADERS)]

    def line(cells: list[str]) -> str:
        return "| " + " | ".join(c.ljust(w) for c, w in zip(cells, widths, strict=True)) + " |"

    return "\n".join([
        line(list(HEADERS)),
        "|" + "|".join("-" * (w + 2) for w in widths) + "|",
        *(line(r) for r in rows),
    ])


def render_catalog(text: str, entries: list[CatalogEntry]) -> str:
    """The catalog file again, with its tables rebuilt from ``entries``.

    Everything that is not a table -- the title, the notes above, the sources
    below -- is kept from ``text`` as it was. The tables are regenerated, one per
    region in the order the file had them, so ``bench store prepare
    --write-catalog`` changes cells and never prose. What it writes is what
    ``parse_catalog`` reads back; the round trip is the test.
    """
    lines = text.splitlines()
    by_region: dict[str, list[CatalogEntry]] = {}
    for entry in entries:
        by_region.setdefault(entry.region, []).append(entry)

    out: list[str] = []
    section: str | None = None
    in_table = False
    written: set[str] = set()
    for line in lines:
        stripped = line.strip()
        if stripped.startswith("## "):
            section = stripped[3:].strip()
            in_table = False
            out.append(line)
            continue
        if stripped.startswith("|"):
            if section in by_region and section not in written:
                out.append(_table([e.cells() for e in by_region[section]]))
                written.add(section)
            in_table = True
            continue
        if in_table and not stripped:
            in_table = False
        out.append(line)
    return "\n".join(out).rstrip("\n") + "\n"


__all__ = [
    "BASES",
    "CATALOGS_DIR",
    "COLUMNS",
    "HEADERS",
    "UNKNOWN_CELLS",
    "Catalog",
    "CatalogEntry",
    "CatalogError",
    "bundled_catalogs",
    "fold",
    "listing_key",
    "load_catalog",
    "parse_catalog",
    "render_catalog",
]
