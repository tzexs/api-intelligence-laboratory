"""The Store, the library a person takes from it, and the queue its owner decides.

Five claims, and the tests are grouped around them.

**A catalog is data, and "Varies" is not data.** Five hundred rows arrived with
twelve columns that say nobody checked. Those columns load as *unknown* and are
rendered as unknown -- the same rule as everywhere else in Forge API -- and what
the catalog does know loads whole.

**The Store shows everything, and says what each thing is.** The catalog is
the shelf (Proposal 0012): every entry is on it unless the owner declined it,
as `described` until its document is read and `documented` after, and a
vouched-for corpus API with endpoints is `ready`. The review queue holds what
needs the owner: an entry with nothing read yet, a submission, a vouched-for
API with no endpoints.

**The queue is the application owner's.** Not a workspace admin's, not a tenant
owner's: the Store crosses every organisation on the installation. The local
operator with nobody else on the machine is that owner.

**Preparing reads, and says on what basis.** A document found gives
`documented` cells; words on a documentation page give `heuristic` ones; a
documented value is never overwritten by a guess.

**A library is personal.** Two people taking from the same Store hold two
different libraries, and the Store says to each of them whether *they* hold a
row. That is the relation the database exists to record.
"""

from __future__ import annotations

from pathlib import Path

import httpx
import pytest
import respx
import yaml
from fastapi.testclient import TestClient
from typer.testing import CliRunner

from lab.access import mail
from lab.access.permissions import Capability
from lab.access.permissions import PlatformCapability as P
from lab.bench.cli import app as cli
from lab.store import prepare as prepare_mod
from lab.store import registry as store_mod
from lab.store import search
from lab.store.catalog import (
    bundled_catalogs,
    listing_key,
    load_catalog,
    parse_catalog,
    render_catalog,
)
from lab.workbench.app import create_app
from lab.workbench.authorisation import capability_for


def _stored_api(root, api_id: str):
    """What the API row says. An API added through the interface is a row
    (Proposal 0013 step 4), so this is where its ``api.yaml`` lives now."""
    from lab.apis import registry as apis_mod
    from lab.db.records import Records

    return apis_mod.load_api_record(Records.local(root), api_id)


pytest.importorskip("sqlalchemy")

BASE = "https://api.demo.invalid"

API_YAML = {
    "id": "demo", "provider": "Demo", "name": "Demo API", "tier": "A",
    "base_url": BASE, "allowed_hosts": ["api.demo.invalid"],
    "auth": {"mode": "none", "required": False},
    "budget": {"max_requests": 30, "min_interval_seconds": 0.0},
}

ENDPOINT = {
    "id": "get__things",
    # Imported from a document, as the corpus's are. Without a source an endpoint
    # file is an operator's (`SourceRef.kind` defaults to `manual`), and the row
    # would honestly say `operator` rather than `documented`.
    "source": {"kind": "openapi"},
    "operation": {"method": "GET", "path": "/things", "server": BASE},
    "parameters": [], "responses": [], "declared": {}, "runtime": {},
}

DOCS = "https://portail-api.meteofrance.invalid/"
SPEC_URL = "https://portail-api.meteofrance.invalid/openapi.json"
ARCHIVES_UK = "https://www.nationalarchives.invalid/"
ARCHIVES_US = "https://www.archives.invalid/developer"
PORTAL = "https://portal.archives.invalid/datasets"
PORTAL_SPEC = "https://portal.archives.invalid/openapi.json"

#: Names no bundled row has, so a test catalog cannot rewrite a real listing —
#: which is exactly what happened when it could.
SMALL_CATALOG = f"""
# A small catalog

## Europe

| API | Region | Category | URL | Documentation | Auth | Free/Paid | Rate limit | REST/GraphQL | JSON/XML/CSV | Pagination | Webhook | Streaming | Suggested project | Difficulty |
|-----|--------|----------|-----|---------------|------|-----------|------------|--------------|--------------|------------|---------|-----------|-------------------|------------|
| Météo-France Test API | Europe | Weather / Meteorology | <{DOCS}> | <{DOCS}> | Varies | Varies | N/A | REST/other | JSON/XML/CSV or other | Varies | Varies | Varies | Incremental weather pipeline | 3 — Intermediate |
| Archives Test API | Europe | Government | <{ARCHIVES_UK}> | <{ARCHIVES_UK}> | API key | Free | 60/min | REST | JSON/XML | cursor | yes | no | Catalog | 2 — Basic |

## United States

| API | Region | Category | URL | Documentation | Auth | Free/Paid | Rate limit | REST/GraphQL | JSON/XML/CSV | Pagination | Webhook | Streaming | Suggested project | Difficulty |
|-----|--------|----------|-----|---------------|------|-----------|------------|--------------|--------------|------------|---------|-----------|-------------------|------------|
| Archives Test API | United States | Government | <{ARCHIVES_US}> | <{ARCHIVES_US}> | Varies | Varies | N/A | REST/other | JSON/XML/CSV or other | Varies | Varies | Varies | Catalog | 3 — Intermediate |
| NARA Test Catalog API | United States | Government | <{PORTAL}> | <{PORTAL}> | Varies | Varies | N/A | REST/other | JSON/XML/CSV or other | Varies | Varies | Varies | Catalog | 3 — Intermediate |
| NARA Test Records API | United States | Government | <{PORTAL}> | <{PORTAL}> | Varies | Varies | N/A | REST/other | JSON/XML/CSV or other | Varies | Varies | Varies | Catalog | 3 — Intermediate |
"""

METEO = "meteo-france-test-api"
ARCHIVES_EU = "archives-test-api-europe"
ARCHIVES_USA = "archives-test-api-united-states"
NARA = ("nara-test-catalog-api", "nara-test-records-api")

DOCS_HTML = """<html><body><h1>Météo-France</h1>
<p>Our public API. <a href="/openapi.json">OpenAPI description</a></p></body></html>"""

ARCHIVES_HTML = """<html><body><h1>Discovery API</h1>
<p>Requests need an API key in the X-API-Key header. Results are paged with a
cursor parameter. Webhooks notify you of new records.</p></body></html>"""

SPEC = {
    "openapi": "3.0.1",
    "info": {"title": "Météo-France Public API", "version": "1.2"},
    "servers": [{"url": "https://public-api.meteofrance.invalid/public"}],
    "components": {"securitySchemes": {
        "apikey": {"type": "apiKey", "in": "header", "name": "apikey"},
    }},
    "paths": {
        "/forecast": {
            "get": {
                "operationId": "getForecast",
                "parameters": [
                    {"name": "page", "in": "query", "schema": {"type": "integer"}},
                    {"name": "page_size", "in": "query", "schema": {"type": "integer"}},
                ],
                "responses": {"200": {
                    "description": "ok", "content": {"application/json": {}},
                }},
            },
        },
    },
}


@pytest.fixture
def corpus(root: Path) -> Path:
    _corpus_api(root, "demo")
    return root


def _corpus_api(root: Path, api_id: str, *, endpoints: int = 1) -> None:
    target = root / "corpus" / api_id
    (target / "endpoints").mkdir(parents=True, exist_ok=True)
    (target / "api.yaml").write_text(
        yaml.safe_dump({**API_YAML, "id": api_id, "name": f"{api_id.title()} API"}),
        encoding="utf-8",
    )
    for n in range(endpoints):
        (target / "endpoints" / f"get__things{n}.yaml").write_text(yaml.safe_dump({
            **ENDPOINT, "id": f"get__things{n}",
            "operation": {**ENDPOINT["operation"], "path": f"/things{n}"},
        }), encoding="utf-8")


@pytest.fixture
def client(corpus: Path) -> TestClient:
    return TestClient(create_app(corpus))


@pytest.fixture
def small_catalog(corpus: Path) -> Path:
    """The bundled catalog, plus a small one whose hosts the tests can mock."""
    from lab.db.migrate import settled_engine

    path = corpus / "small.md"
    path.write_text(SMALL_CATALOG, encoding="utf-8")
    engine = settled_engine(corpus)
    store_mod.ensure_seeded(engine)
    store_mod.import_catalog(engine, path)
    return path


def _mock_the_web(router: respx.MockRouter) -> None:
    """Every host the small catalog names, and a 404 for everything else."""
    router.get(DOCS).mock(return_value=httpx.Response(
        200, text=DOCS_HTML, headers={"content-type": "text/html"},
    ))
    router.get(SPEC_URL).mock(return_value=httpx.Response(200, json=SPEC))
    router.get(ARCHIVES_UK).mock(return_value=httpx.Response(
        200, text=ARCHIVES_HTML, headers={"content-type": "text/html"},
    ))
    router.get(ARCHIVES_US).mock(return_value=httpx.Response(
        200, text=ARCHIVES_HTML, headers={"content-type": "text/html"},
    ))
    router.get(PORTAL).mock(return_value=httpx.Response(
        200, text=ARCHIVES_HTML, headers={"content-type": "text/html"},
    ))
    # The portal has an API of its own, at a well-known path. It is the portal's.
    router.get(PORTAL_SPEC).mock(return_value=httpx.Response(200, json={
        **SPEC, "info": {"title": "Open Data Portal API", "version": "1"},
    }))
    router.route().mock(return_value=httpx.Response(404))


def _sign_up(client: TestClient, address: str) -> None:
    """An account that can sign in. No SMTP in the suite, so the link comes back."""
    body = client.post("/api/auth/signup", json={
        "email": address, "password": "a-long-enough-password",
        "confirmation": "a-long-enough-password",
    }).json()
    client.get(f"/api/auth/confirm?token={body['confirm_url'].split('token=')[1]}")


def _sign_in(client: TestClient, address: str) -> None:
    assert client.post("/api/auth/login", json={
        "user": address, "password": "a-long-enough-password",
    }).status_code == 200, address


def _offer(client: TestClient, api_id: str = "demo") -> None:
    """Submit and approve a corpus API: the local operator is the owner here."""
    assert client.post(f"/api/library/{api_id}/submit").status_code == 200
    approved = client.post(f"/api/library/{api_id}/approve")
    assert approved.status_code == 200, approved.text


def _corpus_ids(rows: list[dict]) -> list[str]:
    return sorted(a["api_id"] for a in rows if a["kind"] == "corpus")


def _keys(rows: list[dict]) -> list[str]:
    return sorted(a["key"] for a in rows)


# ---------------------------------------------------------------------------
# A catalog is data, and "Varies" is not data
# ---------------------------------------------------------------------------



#: The catalogs this package ships, by name. There is more than one now: the
#: first is the broad survey (496 entries, five documents), the second is the
#: verified set every row of which carries a document that was fetched and
#: parsed. A test that destructured `bundled_catalogs()` was asserting "there
#: is exactly one", which was never the claim it meant to make.
def catalog_named(stem: str):
    [path] = [p for p in bundled_catalogs() if p.stem == stem]
    return path


SURVEY = "2026-09-brazil-europe-united-states"
VERIFIED = "2026-09-verified-openapi"

def test_the_bundled_catalog_reads_whole():
    """496 rows, three regions, and not one row lost to the parser."""
    catalog = load_catalog(catalog_named(SURVEY))
    assert len(catalog.entries) == 496
    assert catalog.errors == ()
    assert catalog.regions == {"Brazil": 99, "Europe": 200, "United States": 197}
    assert len({e.key for e in catalog.entries}) == 496
    assert all(e.documentation_url and e.url for e in catalog.entries)
    # The bundled copy is English through and through; only the API names,
    # which are proper nouns, keep the spelling their owners use.
    assert {e.difficulty for e in catalog.entries} == {"3 — Intermediate"}
    assert all(e.category and e.category.isascii() for e in catalog.entries)


def test_a_cell_that_says_nobody_checked_loads_as_unknown():
    """`Varies`, `N/A`, `REST/other`, `JSON/XML/CSV or other` are placeholders, not facts."""
    catalog = parse_catalog(SMALL_CATALOG, name="small")
    meteo = next(e for e in catalog.entries if e.key == METEO)
    assert meteo.auth is None and meteo.pricing is None and meteo.rate_limit is None
    assert meteo.protocol is None and meteo.formats is None
    assert meteo.webhooks is None and meteo.streaming is None
    assert meteo.spec_url is None and meteo.basis is None
    # What the row does say is kept, the name's accents included.
    assert meteo.name == "Météo-France Test API"
    assert meteo.category == "Weather / Meteorology"
    assert meteo.suggested_project == "Incremental weather pipeline"
    assert meteo.difficulty == "3 — Intermediate" and meteo.difficulty_level == 3

    # A row that does know things keeps them, typed.
    archives = next(e for e in catalog.entries if e.key == ARCHIVES_EU)
    assert archives.auth == "API key" and archives.pricing == "Free"
    assert archives.protocol == "REST" and archives.formats == ("json", "xml")
    assert archives.webhooks is True and archives.streaming is False
    assert archives.difficulty_level == 2


def test_a_name_two_regions_share_carries_the_region_in_both_keys():
    """Neither gets the plain slug: the key must not depend on which row was read first."""
    catalog = parse_catalog(SMALL_CATALOG, name="small")
    keys = {e.key for e in catalog.entries}
    assert ARCHIVES_EU in keys and ARCHIVES_USA in keys
    assert "archives-test-api" not in keys
    assert listing_key("Câmara dos Deputados API") == "camara-dos-deputados-api"


def test_the_catalog_file_round_trips_through_render():
    """What `bench store prepare --write-catalog` writes is what the parser reads."""
    path = catalog_named(SURVEY)
    text = path.read_text("utf-8")
    catalog = load_catalog(path)
    again = parse_catalog(render_catalog(text, list(catalog.entries)), name=catalog.name)
    assert [e.to_row() for e in again.entries] == [e.to_row() for e in catalog.entries]
    assert "## Sources verified" in render_catalog(text, list(catalog.entries))


# ---------------------------------------------------------------------------
# One grammar for both libraries
# ---------------------------------------------------------------------------

ROWS = [
    {"key": "inmet", "name": "INMET API", "region": "Brazil", "kind": "catalog",
     "category": "Weather / Meteorology", "auth_mode": None, "in_use": [], "held": False,
     "difficulty_level": 3, "endpoint_count": None},
    {"key": "meteo", "name": "Météo-France", "region": "Europe", "kind": "catalog",
     "category": "Weather / Meteorology", "auth_mode": "api_key", "in_use": [], "held": True,
     "difficulty_level": 2, "endpoint_count": None},
    {"key": "elexon", "name": "Elexon", "region": None, "kind": "corpus",
     "category": None, "auth_mode": "none", "in_use": ["grid"], "held": True,
     "difficulty_level": None, "endpoint_count": 318},
]


def test_words_match_without_accents_and_fields_match_exactly():
    parsed = search.parse('meteo region:Europe -elexon held:yes category:"Weather / Meteorology"')
    assert parsed.words == ("meteo",) and parsed.excluded == ("elexon",)
    assert parsed.fields == {
        "region": ("Europe",), "held": ("yes",), "category": ("Weather / Meteorology",),
    }
    matched = [r["key"] for r in ROWS if search.matches(r, parsed)]
    assert matched == ["meteo"]

    # Words reach the category too, and case and accents do not matter:
    # `meteo` found `Météo-France` above, and `WEATHER` finds `Weather` here.
    assert [r["key"] for r in ROWS if search.matches(r, search.parse("WEATHER"))] == ["inmet", "meteo"]


def test_query_parameters_and_typed_fields_are_one_filter():
    parsed = search.parse("in_use:yes", {"kind": "corpus"})
    assert [r["key"] for r in ROWS if search.matches(r, parsed)] == ["elexon"]
    # `unknown` names the rows where nobody established a value.
    assert [r["key"] for r in ROWS if search.matches(r, search.parse("auth:unknown"))] == ["inmet"]
    assert [r["key"] for r in ROWS if search.matches(r, search.parse("project:grid"))] == ["elexon"]


def test_an_unknown_field_is_refused_rather_than_matching_nothing():
    with pytest.raises(search.SearchError, match="regoin"):
        search.parse("regoin:Europe")
    with pytest.raises(search.SearchError, match="colour"):
        search.parse("", {"colour": "blue"})
    with pytest.raises(search.SearchError, match="sideways"):
        search.sort_rows(list(ROWS), "sideways")


def test_facets_count_unknown_and_sorting_puts_unknown_last():
    facets = search.facets(ROWS, ["region", "auth", "in_use"])
    assert facets["region"] == [
        {"value": "Brazil", "count": 1}, {"value": "Europe", "count": 1},
        {"value": "unknown", "count": 1},
    ]
    assert {f["value"]: f["count"] for f in facets["auth"]}["unknown"] == 1
    assert facets["in_use"] == [{"value": "no", "count": 2}, {"value": "yes", "count": 1}]

    by_level = [r["key"] for r in search.sort_rows(list(ROWS), "difficulty")]
    assert by_level == ["meteo", "inmet", "elexon"]
    reversed_ = [r["key"] for r in search.sort_rows(list(ROWS), "-difficulty")]
    assert reversed_ == ["inmet", "meteo", "elexon"]  # unknown last either way


# ---------------------------------------------------------------------------
# The Store shows everything; the queue holds what needs the owner
# ---------------------------------------------------------------------------


def test_the_catalog_seeds_the_shelf_and_the_queue_holds_what_needs_the_owner(
    client: TestClient, corpus: Path
):
    from lab.db.migrate import settled_engine
    from lab.store.bundled import bundled_specs

    entries = load_catalog(catalog_named(SURVEY)).entries
    verified = load_catalog(catalog_named(VERIFIED)).entries
    # What gets documented at seed time is the set of documents this package
    # *ships*, matched to rows by key -- not the rows of any one catalog. That
    # distinction is why bundling forty-six documents for the verified catalog
    # also documented twelve rows the survey had listed with no document at
    # all: the survey named those APIs first, and a shipped document answers
    # for whichever listing carries the key.
    shipped = {path.stem for path in bundled_specs()}
    assert len(shipped) == 51

    # Two catalogs, and thirty-one keys in both: the verified one improves
    # those rows rather than duplicating them, which is what makes the union
    # smaller than the sum. A second listing for one API is the thing a Store
    # must not have, and the key is derived from the name, so matching the
    # name is how the second catalog avoids making one.
    both = {e.key for e in entries} | {e.key for e in verified}
    store = client.get("/api/store").json()
    assert store["total"] == len(both) == 528
    # The shipped documents are read at seed time, with no network. A row
    # whose document is named by a URL stays described until a
    # `bench store prepare --named` pass fetches it -- seventeen of the
    # verified rows, which are the ones too large to ship (Microsoft Graph is
    # 33 MB by itself).
    state = {f["value"]: f["count"] for f in store["facets"]["state"]}
    assert state == {"described": len(both) - len(shipped), "documented": len(shipped)}
    documented = client.get("/api/store", params={"state": "documented"}).json()
    assert {a["key"] for a in documented["listings"]} == shipped
    assert all(a["operation_count"] >= 1 for a in documented["listings"])

    queue = client.get("/api/library/review").json()
    assert queue["total"] == len(both) - len(shipped)
    # `prepared` is a row with a document named and not yet read; `candidate`
    # is one with no document at all. A key that is in both catalogs counts
    # once, which is why this is a union rather than a sum.
    named_either = {e.key for e in entries if e.spec_url} | {
        e.key for e in verified if e.spec_url}
    standing = {f["value"]: f["count"] for f in queue["facets"]["standing"]}
    assert standing == {"candidate": len(both) - len(named_either | shipped),
                        "prepared": len(named_either - shipped)}
    assert queue["facets"]["region"][0]["value"] == "Europe"

    # A second pass over an unchanged file writes nothing -- for each of the
    # catalogs this package ships, which is two of them now.
    reports = store_mod.seed_bundled(settled_engine(corpus))
    assert [r.skipped for r in reports] == [True, True]


def test_a_vouched_api_with_endpoints_is_offered_and_one_without_waits(
    client: TestClient, corpus: Path
):
    _corpus_api(corpus, "empty", endpoints=0)
    client.post("/api/library/empty/submit")
    refused = client.post("/api/library/empty/approve")
    assert refused.status_code == 400
    assert "no endpoint definitions" in refused.json()["error"]

    _offer(client, "demo")
    store = client.get("/api/store").json()
    assert _corpus_ids(store["listings"]) == ["demo"]
    row = next(a for a in store["listings"] if a.get("api_id") == "demo")
    assert row["ready"] is True and row["offered"] is True and row["state"] == "ready"
    assert row["auth_mode"] == "none" and row["protocol"] == "rest_get"
    assert row["basis"] == "documented"

    # Vouched for by hand, with nothing to call: the queue says so.
    from lab.library.model import PUBLISHED, LibraryEntry
    from lab.library.registry import save_entry

    save_entry(corpus, LibraryEntry(api_id="empty", state=PUBLISHED))
    queue = client.get("/api/library/review", params={"kind": "corpus"}).json()
    waiting = {r["api_id"]: r["queue"] for r in queue["rows"]}
    assert waiting == {"empty": "needs endpoints"}
    assert _corpus_ids(client.get("/api/store").json()["listings"]) == ["demo"]
    # And it is nobody's library by default: the Store's to hand out, once it can.
    assert _corpus_ids(client.get("/api/library/mine").json()["apis"]) == []


def test_a_vouched_api_leaves_everyones_library_and_waits_on_the_shelf(client: TestClient):
    """Before the Store, an ownerless corpus API was everybody's. Offered, it is taken."""
    assert _keys(client.get("/api/library/mine").json()["apis"]) == ["demo"]
    _offer(client)
    assert _keys(client.get("/api/library/mine").json()["apis"]) == []

    taken = client.post("/api/store/demo/take").json()
    assert taken["already"] is False
    mine = client.get("/api/library/mine").json()["apis"]
    assert _corpus_ids(mine) == ["demo"] and mine[0]["held_origin"] == "store"

    # Withdrawn: off the shelf, and whoever took it keeps it.
    client.post("/api/library/demo/withdraw")
    assert _corpus_ids(client.get("/api/store").json()["listings"]) == []
    assert _corpus_ids(client.get("/api/library/mine").json()["apis"]) == ["demo"]
    refused = client.post("/api/store/demo/take")
    assert refused.status_code == 400
    assert "withdrawn from the Store" in refused.json()["error"]


def test_a_catalog_entry_is_held_as_documentation(client: TestClient):
    taken = client.post("/api/store/ibge-api/take").json()
    assert taken["already"] is False and "as documentation" in taken["detail"]
    detail = client.get("/api/store/ibge-api").json()
    assert detail["offered"] is True and detail["state"] == "described"
    assert detail["standing"] == "candidate" and detail["in_review"] is True
    assert detail["held"] is True and detail["ready"] is False
    assert _keys(client.get("/api/library/mine").json()["apis"]) == ["demo", "ibge-api"]


# ---------------------------------------------------------------------------
# Preparing reads, and says on what basis
# ---------------------------------------------------------------------------


def test_preparing_finds_the_document_and_reads_the_cells_off_it(
    client: TestClient, small_catalog: Path
):
    with respx.mock(assert_all_called=False) as router:
        _mock_the_web(router)
        row = client.post(f"/api/store/{METEO}/prepare").json()

    assert row["preparation"] == "found" and row["spec_url"] == SPEC_URL
    assert "1 operation" in row["preparation_note"]
    assert row["auth_mode"] == "api_key_header"
    assert row["protocol"] == "rest"
    assert row["pagination"] == "page_number"
    assert row["formats"] == ["json"]
    assert row["basis"] == "documented"
    assert row["standing"] == "prepared"
    # Not the document's word, so still unknown rather than "no".
    assert row["webhooks"] is None and row["streaming"] is None
    assert row["discovery"]["facts"]["title"] == "Météo-France Public API"


def test_a_page_with_no_document_is_read_for_hints_and_says_so(
    client: TestClient, small_catalog: Path
):
    with respx.mock(assert_all_called=False) as router:
        _mock_the_web(router)
        row = client.post(f"/api/store/{ARCHIVES_USA}/prepare").json()

    assert row["preparation"] == "not_found"
    assert "read for hints" in row["preparation_note"]
    # Everything the catalog left unknown, filled from the page, and marked.
    assert row["auth_mode"] == "api_key" and row["pagination"] == "cursor"
    assert row["webhooks"] is True and row["streaming"] is None
    assert row["basis"] == "heuristic"


def test_the_catalogs_own_word_stands_against_a_hint(client: TestClient, small_catalog: Path):
    """A page saying "API key" corroborates a row that said so; it fills nothing."""
    with respx.mock(assert_all_called=False) as router:
        _mock_the_web(router)
        row = client.post(f"/api/store/{ARCHIVES_EU}/prepare").json()

    assert row["preparation"] == "not_found"
    assert row["auth_mode"] == "API key" and row["pagination"] == "cursor"
    assert row["basis"] is None


def test_a_page_shared_by_several_listings_is_the_portals_not_the_apis(
    corpus: Path, small_catalog: Path
):
    """Whatever a portal says — its words, its own OpenAPI document — is about
    the portal, not about any one API listed on it. Reported by title; not
    recorded as this listing's."""
    from lab.db.migrate import settled_engine

    engine = settled_engine(corpus)
    with respx.mock(assert_all_called=False) as router:
        _mock_the_web(router)
        rows = prepare_mod.prepare_all(engine, keys=list(NARA), workers=2)
    assert len(rows) == 2
    for row in rows:
        assert row["preparation"] == "not_found" and row["spec_url"] is None
        assert "Open Data Portal API" in row["preparation_note"]
        assert "shared with other listings" in row["preparation_note"]
        assert row["auth"] is None and row["basis"] is None


def test_a_document_with_the_wrong_name_on_it_is_flagged(client: TestClient, small_catalog: Path):
    """Found, and said to be found — with the mismatch beside the title."""
    with respx.mock(assert_all_called=False) as router:
        _mock_the_web(router)
        router.get(SPEC_URL).mock(return_value=httpx.Response(200, json={
            **SPEC, "info": {"title": "Something Else Entirely", "version": "1"},
        }))
        row = client.post(f"/api/store/{METEO}/prepare").json()
    assert row["preparation"] == "found"
    assert "does not mention this listing's name" in row["preparation_note"]


def test_a_documented_value_is_never_overwritten_by_a_guess(corpus: Path, small_catalog: Path):
    from lab.db.migrate import settled_engine

    engine = settled_engine(corpus)
    key = METEO
    documented = prepare_mod.Facts(basis="documented", auth="bearer", pagination="cursor")
    store_mod.record_preparation(
        engine, key, status="found", spec_url=SPEC_URL, note="a document", facts=documented,
    )
    hint = prepare_mod.Facts(basis="heuristic", auth="api_key", protocol="soap")
    row = store_mod.record_preparation(
        engine, key, status="error", spec_url=None, note="nothing answered", facts=hint,
    )
    assert row["auth"] == "bearer" and row["pagination"] == "cursor"
    assert row["protocol"] == "soap"  # a gap a hint may fill
    assert row["basis"] == "documented"
    # The document is not unfound by one bad day.
    assert row["preparation"] == "found" and row["spec_url"] == SPEC_URL
    assert "still named at" in row["preparation_note"]

    # But a pass that answered and concluded otherwise is a conclusion.
    row = store_mod.record_preparation(
        engine, key, status="not_found", spec_url=None, note="the document is the portal's",
    )
    assert row["preparation"] == "not_found" and row["spec_url"] is None
    assert row["auth"] == "bearer"  # what was read stays read


def test_the_catalog_file_carries_what_preparation_found(corpus: Path, small_catalog: Path):
    from lab.db.migrate import settled_engine

    engine = settled_engine(corpus)
    with respx.mock(assert_all_called=False) as router:
        _mock_the_web(router)
        prepare_mod.prepare_all(engine, keys=[METEO], workers=1)
    changed = prepare_mod.write_catalog(engine, small_catalog)
    assert changed == 1
    again = load_catalog(small_catalog)
    meteo = next(e for e in again.entries if e.key == METEO)
    assert meteo.spec_url == SPEC_URL and meteo.basis == "documented"
    assert meteo.auth == "api_key_header" and meteo.pagination == "page_number"

    # Seeded again into a fresh database, the file's word is what the row says.
    fresh = corpus / "fresh.db"
    from lab.db.engine import engine_for
    from lab.db.migrate import upgrade

    url = f"sqlite:///{fresh}"
    upgrade(url)
    store_mod.import_catalog(engine_for(url=url), small_catalog)
    row = store_mod.listing(engine_for(url=url), METEO)
    assert row["preparation"] == "found" and row["spec_url"] == SPEC_URL
    assert row["published"] is True  # the shelf is the catalog


# ---------------------------------------------------------------------------
# Approving builds the API, vouches for it, and puts it on the shelf
# ---------------------------------------------------------------------------


def test_approving_a_prepared_entry_builds_the_api_and_offers_it(
    client: TestClient, corpus: Path, small_catalog: Path
):
    with respx.mock(assert_all_called=False) as router:
        _mock_the_web(router)
        refused = client.post(f"/api/store/{METEO}/approve")
        assert refused.status_code == 400
        assert "no OpenAPI document" in refused.json()["error"]

        client.post(f"/api/store/{METEO}/prepare")
        row = client.post(f"/api/store/{METEO}/approve", json={"note": "checked"}).json()

    assert row["kind"] == "corpus" and row["api_id"] == "meteo_france_test"
    assert row["ready"] is True and row["offered"] is True and row["endpoint_count"] == 1
    # The catalog's columns travel with it.
    assert row["region"] == "Europe" and row["category"] == "Weather / Meteorology"
    assert row["standing"] == "published" and row["review_note"] == "checked"

    stored = _stored_api(corpus, "meteo_france_test").spec
    assert stored["base_url"] == "https://public-api.meteofrance.invalid/public"
    assert stored["allowed_hosts"] == ["public-api.meteofrance.invalid"]
    assert stored["auth"]["mode"] == "api_key_header"
    assert stored["auth"]["header_name"] == "apikey"
    assert METEO in stored["notes"]

    ready = client.get("/api/store", params={"state": "ready"}).json()
    assert _keys(ready["listings"]) == [METEO]
    assert METEO not in _keys(client.get("/api/library/review").json()["rows"])

    taken = client.post(f"/api/store/{METEO}/take").json()
    assert taken.get("error") is None, taken
    assert taken["already"] is False
    mine = client.get("/api/library/mine", params={"kind": "corpus"}).json()["apis"]
    # `demo` is there too: personal, never offered, and so still the workspace's.
    assert [(a["api_id"], a["region"]) for a in mine if a["api_id"] != "demo"] == [
        ("meteo_france_test", "Europe"),
    ]


def test_declining_keeps_the_entry_with_its_reason_and_out_of_the_queue(
    client: TestClient, small_catalog: Path
):
    key = NARA[0]
    declined = client.post(f"/api/store/{key}/decline", json={"note": "duplicate"}).json()
    assert declined["standing"] == "declined" and declined["review_note"] == "duplicate"
    assert key not in _keys(client.get("/api/library/review").json()["rows"])
    shown = client.get("/api/library/review", params={"standing": "declined"}).json()
    assert _keys(shown["rows"]) == [key]


# ---------------------------------------------------------------------------
# The queue is the application owner's
# ---------------------------------------------------------------------------


def test_the_review_queue_is_the_application_owners(client: TestClient, corpus: Path):
    _sign_up(client, "ada@example.com")  # the first account: a workspace admin
    _sign_up(client, "bob@example.com")

    _sign_in(client, "ada@example.com")
    assert client.get("/api/auth/me").json()["user"]["role"] == "admin"
    refused = client.get("/api/library/review")
    assert refused.status_code == 403
    assert "application owner" in refused.json()["detail"]
    assert client.post("/api/store/ibge-api/prepare").status_code == 403
    assert "curate_store" not in client.get("/api/auth/me").json()["platform_capabilities"]

    named = CliRunner().invoke(cli, ["db", "platform-admin", "ada@example.com", "--root", str(corpus)])
    assert named.exit_code == 0, named.output
    assert "application's owner" in named.output
    assert client.get("/api/library/review").status_code == 200
    assert "curate_store" in client.get("/api/auth/me").json()["platform_capabilities"]
    client.post("/api/auth/logout")

    _sign_in(client, "bob@example.com")
    assert client.get("/api/library/review").status_code == 403
    assert client.post("/api/store/ibge-api/decline").status_code == 403
    client.post("/api/auth/logout")

    revoked = CliRunner().invoke(cli, [
        "db", "platform-admin", "ada@example.com", "--revoke", "--root", str(corpus),
    ])
    assert revoked.exit_code == 0
    _sign_in(client, "ada@example.com")
    assert client.get("/api/library/review").status_code == 403


def test_the_local_operator_is_the_owner_of_the_store_on_their_own_machine(client: TestClient):
    me = client.get("/api/auth/me").json()
    assert me["required"] is False
    # The Store, and -- since Proposal 0017 (a) -- the estate of the laptop
    # itself, which is theirs to see and to provision on. Never a grant into a
    # customer: `grant_access` is what somebody else records.
    assert set(me["platform_capabilities"]) == {
        "curate_store", "provision_tenant", "view_estate"}
    assert client.get("/api/library/review").status_code == 200
    assert client.get("/api/platform/organisations").status_code == 200


def test_the_route_table_names_every_act_on_the_store():
    assert capability_for("POST", "/api/store/x/take") is Capability.EDIT
    assert capability_for("POST", "/api/store/x/release") is Capability.EDIT
    assert capability_for("GET", "/api/store") is Capability.READ
    assert capability_for("GET", "/api/library/mine") is Capability.READ
    assert capability_for("GET", "/api/library/review") is P.CURATE_STORE
    assert capability_for("POST", "/api/store/x/prepare") is P.CURATE_STORE
    assert capability_for("POST", "/api/store/x/approve") is P.CURATE_STORE
    assert capability_for("POST", "/api/library/x/approve") is P.CURATE_STORE


# ---------------------------------------------------------------------------
# A library is personal
# ---------------------------------------------------------------------------


def test_taking_puts_a_listing_in_my_library_and_releasing_takes_it_out(client: TestClient):
    """The button, for the local operator: no accounts, one person, a NULL holder."""
    _offer(client)
    assert client.get("/api/library/mine").json()["total"] == 0
    taken = client.post("/api/store/demo/take").json()
    assert taken["already"] is False and "in your library now" in taken["detail"]

    mine = client.get("/api/library/mine").json()
    assert _keys(mine["apis"]) == ["demo"]
    row = mine["apis"][0]
    assert row["kind"] == "corpus" and row["held"] is True
    assert row["held_origin"] == "store" and row["in_use"] == []

    # Twice is the button pressed twice, and one row.
    assert client.post("/api/store/demo/take").json()["already"] is True
    assert client.get("/api/store/demo").json()["holders"] == 1

    released = client.post("/api/store/demo/release").json()
    assert released["released"] is True
    assert client.get("/api/library/mine").json()["apis"] == []
    # Still in the Store: releasing is about your shelf.
    assert client.get("/api/store/demo").json()["held"] is False


def test_a_library_is_personal(client: TestClient):
    _offer(client)  # the local operator, before anybody signs up, is the owner
    _sign_up(client, "ada@example.com")
    _sign_up(client, "bob@example.com")

    _sign_in(client, "ada@example.com")
    client.post("/api/store/demo/take")
    assert _keys(client.get("/api/library/mine").json()["apis"]) == ["demo"]
    client.post("/api/auth/logout")

    _sign_in(client, "bob@example.com")
    assert client.get("/api/library/mine").json()["apis"] == []
    # The Store tells Bob it is *not* his, and that one person holds it.
    row = client.get("/api/store/demo").json()
    assert row["held"] is False and row["holders"] == 1
    assert [h["holder"] for h in row["holder_list"]] == ["db:1"]
    assert client.get("/api/store", params={"held": "no", "kind": "corpus"}).json()["matched"] == 1
    client.post("/api/store/demo/take")
    assert client.get("/api/store/demo").json()["holders"] == 2


def test_a_viewer_may_read_the_store_and_not_take_from_it(client: TestClient, corpus: Path):
    from lab.access import accounts

    _sign_up(client, "ada@example.com")
    accounts.create_account(corpus, "vic@example.com", "a-long-enough-password", role="viewer")
    _sign_in(client, "vic@example.com")
    assert client.get("/api/store").status_code == 200
    assert client.post("/api/store/demo/take").status_code == 403


def test_the_old_import_route_is_the_take_button(client: TestClient):
    _offer(client)
    imported = client.post("/api/library/demo/import").json()
    assert imported["already"] is False
    assert _corpus_ids(client.get("/api/library/mine").json()["apis"]) == ["demo"]


def test_in_use_is_which_projects_reference_it_and_is_a_filter(client: TestClient, corpus: Path):
    _corpus_api(corpus, "other")
    client.post("/api/projects", json={"name": "Grid"})
    client.post("/api/projects/grid/apis", json={"api_id": "demo"})

    mine = {a["key"]: a for a in client.get("/api/library/mine").json()["apis"]}
    assert mine["demo"]["in_use"] == ["grid"]
    assert mine["other"]["in_use"] == []

    used = client.get("/api/library/mine", params={"in_use": "yes"}).json()
    assert _keys(used["apis"]) == ["demo"]
    idle = client.get("/api/library/mine", params={"in_use": "no"}).json()
    assert _keys(idle["apis"]) == ["other"]
    by_project = client.get("/api/library/mine", params={"q": "project:grid"}).json()
    assert _keys(by_project["apis"]) == ["demo"]
    assert used["facets"]["in_use"] == [{"value": "no", "count": 1}, {"value": "yes", "count": 1}]


def test_using_an_offered_api_in_a_project_is_holding_it(client: TestClient):
    _offer(client)
    assert client.get("/api/library/mine").json()["apis"] == []

    client.post("/api/projects", json={"name": "Grid"})
    client.post("/api/projects/grid/apis", json={"api_id": "demo"})

    mine = client.get("/api/library/mine").json()["apis"]
    assert _corpus_ids(mine) == ["demo"]
    assert mine[0]["held_origin"] == "project" and mine[0]["in_use"] == ["grid"]


def test_an_unknown_filter_is_refused_readably_over_http(client: TestClient):
    refused = client.get("/api/store", params={"regoin": "Europe"})
    assert refused.status_code == 400
    assert "regoin" in refused.json()["error"]
    assert "region" in refused.json()["error"]


def test_facets_count_the_whole_tab_and_the_search_counts_the_matches(client: TestClient):
    found = client.get("/api/library/review", params={"q": "weather", "region": "Brazil"}).json()
    # Both catalogs, 528 rows between them, minus the fifty-one shipped
    # documents, which are documented and therefore out of the queue.
    assert 0 < found["matched"] < found["total"] == 477
    assert all(r["region"] == "Brazil" for r in found["rows"])
    assert all("weather" in (r["category"] or "").lower() for r in found["rows"])
    # The facets still offer the other regions, so the select can switch.
    # Australia is one row -- Atlassian, whose API the verified catalog carries
    # -- and it is here because the column says where a provider is, not which
    # of the product's three markets it serves.
    assert {f["value"] for f in found["facets"]["region"]} == {
        "Australia", "Brazil", "Europe", "United States"}


def test_a_listing_detail_carries_what_the_catalog_knew(client: TestClient):
    detail = client.get("/api/store/ibge-api").json()
    assert detail["name"] == "IBGE API" and detail["region"] == "Brazil"
    assert detail["category"] == "Open data / Statistics"
    assert detail["documentation_url"].startswith("https://")
    assert detail["difficulty_level"] == 3
    # Unknown stays unknown, never a word that sounds like an answer.
    assert detail["auth_mode"] is None and detail["pricing"] is None
    assert detail["basis"] is None and detail["preparation"] is None
    assert detail["holder_list"] == []
    missing = client.get("/api/store/nothing-here")
    assert missing.status_code == 400


# ---------------------------------------------------------------------------
# The mirror
# ---------------------------------------------------------------------------


def test_the_mirror_carries_published_apis_and_file_members_into_the_store(corpus: Path):
    from sqlalchemy import select

    from lab.db.engine import create_all, engine_for, session_scope
    from lab.db.models import Api, LibraryEntry, StoreListing
    from lab.db.sync import sync_workspace
    from lab.library.model import PUBLISHED
    from lab.library.model import LibraryEntry as FileEntry
    from lab.library.registry import save_entry

    save_entry(corpus, FileEntry(api_id="demo", state=PUBLISHED, members=("ada",)))
    engine = engine_for(url=f"sqlite:///{corpus / 'mirror.db'}")
    create_all(engine)

    report = sync_workspace(corpus, engine)
    assert report.counts["store_listings"] == 1
    assert report.counts["library_entries"] == 1

    with session_scope(engine) as session:
        listing = session.execute(select(StoreListing)).scalar_one()
        assert listing.source == "corpus" and listing.api_key == "demo"
        assert listing.published is True and listing.auth == "none"
        api = session.execute(select(Api)).scalar_one()
        assert api.store_listing_id == listing.id
        held = session.execute(select(LibraryEntry)).scalar_one()
        assert held.holder_key == "ada" and held.origin == "file"

    # Twice changes nothing; withdrawn unpublishes rather than deletes.
    sync_workspace(corpus, engine)
    save_entry(corpus, FileEntry(api_id="demo", state="personal", members=("ada",)))
    sync_workspace(corpus, engine)
    with session_scope(engine) as session:
        assert session.execute(select(StoreListing)).scalar_one().published is False
        assert session.execute(select(LibraryEntry)).scalar_one().holder_key == "ada"


# ---------------------------------------------------------------------------
# Activation is a fact the database keeps
# ---------------------------------------------------------------------------


def test_resend_issues_a_fresh_activation_link_and_the_old_one_dies(client: TestClient):
    first = client.post("/api/auth/signup", json={
        "email": "ada@example.com", "password": "a-long-enough-password",
        "confirmation": "a-long-enough-password",
    }).json()
    # Signing up again is refused; this is the door that was missing.
    assert "already has an account" in client.post("/api/auth/signup", json={
        "email": "ada@example.com", "password": "a-long-enough-password",
        "confirmation": "a-long-enough-password",
    }).json()["detail"]

    second = client.post("/api/auth/resend", json={"email": "Ada@Example.com"}).json()
    assert second["sent"] is False and second["confirm_url"] != first["confirm_url"]

    stale = client.get(first["confirm_url"], follow_redirects=False)
    assert "error=" in stale.headers["location"]
    fresh = client.get(second["confirm_url"], follow_redirects=False)
    assert "confirmed=ada%40example.com" in fresh.headers["location"]

    done = client.post("/api/auth/resend", json={"email": "ada@example.com"})
    assert done.status_code == 400 and "already active" in done.json()["detail"]
    nobody = client.post("/api/auth/resend", json={"email": "nobody@example.com"})
    assert nobody.status_code == 400 and "Sign up first" in nobody.json()["detail"]


def test_the_database_records_whether_the_activation_email_left(
    client: TestClient, corpus: Path, monkeypatch
):
    from sqlalchemy import select

    from lab.db.engine import session_scope
    from lab.db.migrate import settled_engine
    from lab.db.models import EmailVerification

    # No SMTP: the link is shown, and the row says nothing left.
    monkeypatch.delenv("LAB_SMTP_HOST", raising=False)
    shown = client.post("/api/auth/signup", json={
        "email": "ada@example.com", "password": "a-long-enough-password",
        "confirmation": "a-long-enough-password",
    }).json()
    assert shown["sent"] is False
    with session_scope(settled_engine(corpus)) as session:
        assert session.execute(select(EmailVerification)).scalar_one().sent_at is None

    # A mail server that accepts the message: the row says when it left.
    delivered: list[tuple[str, str]] = []

    def accept(email, name, link, **_):
        delivered.append((email, link))
        return email

    monkeypatch.setattr(mail, "send_confirmation", accept)
    sent = client.post("/api/auth/resend", json={
        "email": "ada@example.com", "origin": "https://forge.example",
    }).json()
    assert sent["sent"] is True and sent["confirm_url"] is None
    assert "activation link is on its way" in sent["detail"]
    assert delivered[0][0] == "ada@example.com"
    assert delivered[0][1].startswith("https://forge.example/api/auth/confirm?token=")
    with session_scope(settled_engine(corpus)) as session:
        assert session.execute(select(EmailVerification)).scalar_one().sent_at is not None


def test_the_activation_email_says_what_it_is_for(monkeypatch):
    captured = {}

    def sender(config, message):
        captured["subject"] = message["Subject"]
        captured["body"] = message.get_content()

    monkeypatch.setenv("LAB_SMTP_HOST", "smtp.example")
    monkeypatch.setenv("LAB_MAIL_FROM", "forge@example.com")
    mail.send_confirmation("ada@example.com", "Ada", "https://x/confirm?token=t", sender=sender)
    assert captured["subject"] == "Activate your Forge API account"
    assert "activate the account" in captured["body"]
    assert "https://x/confirm?token=t" in captured["body"]
    assert "cannot sign in" in captured["body"]


# ---------------------------------------------------------------------------
# The command line
# ---------------------------------------------------------------------------


def test_bench_store_seeds_lists_and_counts(corpus: Path):
    runner = CliRunner()
    seeded = runner.invoke(cli, ["store", "seed", "--root", str(corpus)])
    assert seeded.exit_code == 0, seeded.output
    assert "created    496" in seeded.output
    # Seventeen, not five: a shipped document is matched to a listing by key,
    # so the twelve APIs the survey named without a document are documented by
    # the copies bundled for the verified catalog.
    assert "shipped documents read  17" in seeded.output
    # The second catalog is seeded in the same pass: thirty-two rows it alone
    # has, and thirty-one it improves by giving them a verified document.
    assert "created    32" in seeded.output and "updated    31" in seeded.output
    assert "shipped documents read  46" in seeded.output

    again = runner.invoke(cli, ["store", "seed", "--root", str(corpus)])
    assert "already seeded" in again.output

    listed = runner.invoke(cli, [
        "store", "list", "--root", str(corpus), "--q", "weather", "--region", "Brazil",
    ])
    assert listed.exit_code == 0, listed.output
    # 528 catalog rows across two catalogs, and the demo corpus API: every
    # listing, offered or not.
    assert "of 529 listing(s)" in listed.output
    assert "inmet-api" in listed.output and "described" in listed.output

    refused = runner.invoke(cli, ["store", "list", "--root", str(corpus), "--q", "regoin:x"])
    assert refused.exit_code == 2

    stats = runner.invoke(cli, ["store", "stats", "--root", str(corpus)])
    assert stats.exit_code == 0, stats.output
    assert "catalog  offered  528" in stats.output


def test_bench_store_prepares_reviews_and_approves(corpus: Path, small_catalog: Path):
    runner = CliRunner()
    with respx.mock(assert_all_called=False) as router:
        _mock_the_web(router)
        prepared = runner.invoke(cli, [
            "store", "prepare", METEO, ARCHIVES_EU, "--workers", "1",
            "--write-catalog", str(small_catalog), "--root", str(corpus),
        ])
        assert prepared.exit_code == 0, prepared.output
        assert "1 found" in prepared.output and "1 not_found" in prepared.output
        assert "1 row(s) updated" in prepared.output

        # `--named` reads what the rows already name -- Météo-France's, and the
        # bundled catalog's -- one fetch each; here every real host is a mocked 404.
        again = runner.invoke(cli, ["store", "prepare", "--named", "--workers", "2", "--root", str(corpus)])
        assert again.exit_code == 0, again.output
        assert f"+ {METEO}" in again.output
        from lab.db.migrate import settled_engine

        note = store_mod.listing(settled_engine(corpus), METEO)["preparation_note"]
        assert "named on the row, read as it is" in note

        # Read, the entry is on the shelf as documented and out of the queue.
        shelf = runner.invoke(cli, [
            "store", "list", "--q", "state:documented", "--root", str(corpus),
        ])
        assert shelf.exit_code == 0, shelf.output
        assert METEO in shelf.output and "documented" in shelf.output
        assert ARCHIVES_EU not in shelf.output
        queue = runner.invoke(cli, ["store", "review", "--root", str(corpus)])
        assert METEO not in queue.output and ARCHIVES_EU in queue.output

        # By key. `--all-prepared` would also reach for the bundled catalog's
        # real documents, which this suite does not fetch.
        approved = runner.invoke(cli, [
            "store", "approve", METEO, ARCHIVES_EU, "--note", "batch", "--root", str(corpus),
        ])
        assert approved.exit_code == 0, approved.output
        assert "1 approved, 1 refused" in approved.output
        assert "meteo_france_test" in approved.output
        assert "no OpenAPI document" in approved.output

    assert _stored_api(corpus, "meteo_france_test").endpoints
    nothing = runner.invoke(cli, ["store", "approve", "--root", str(corpus)])
    assert nothing.exit_code == 1
