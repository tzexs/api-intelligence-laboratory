"""The Store, and the library a person takes from it.

Four claims, and the tests are grouped around them.

**A catalog is data, and "Varies" is not data.** Five hundred rows arrived with
twelve columns that say nobody checked. Those columns load as *unknown* and are
rendered as unknown -- the same rule as everywhere else in Forge API -- and what
the catalog does know loads whole.

**A library is personal.** Two people taking from the same Store hold two
different libraries, and the Store says to each of them whether *they* hold a
row. That is the relation the database exists to record.

**An API the team vouched for is the Store's to hand out.** Before the Store
existed an ownerless corpus API was everybody's. One that is offered in the
Store is yours when you took it -- and using it in a project counts as taking
it, because "in use" is the question My Library exists to answer.

**Activation is a fact the database keeps.** A link that was emailed and a link
that was shown on the page are different things to have told somebody, and a
person whose link expired has a way to ask for another.
"""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml
from fastapi.testclient import TestClient
from typer.testing import CliRunner

from lab.access import mail
from lab.access.permissions import Capability
from lab.bench.cli import app as cli
from lab.store import search
from lab.store.catalog import bundled_catalogs, listing_key, load_catalog, parse_catalog
from lab.workbench.app import create_app
from lab.workbench.authorisation import capability_for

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
    "operation": {"method": "GET", "path": "/things", "server": BASE},
    "parameters": [], "responses": [], "declared": {}, "runtime": {},
}

SMALL_CATALOG = """
# A small catalog

## Europe

| API | Region | Category | URL | Documentation | Auth | Free/Paid | Rate limit | REST/GraphQL | JSON/XML/CSV | Pagination | Webhook | Streaming | Suggested project | Difficulty |
|-----|--------|----------|-----|---------------|------|-----------|------------|--------------|--------------|------------|---------|-----------|-------------------|------------|
| Météo-France API | Europe | Weather / Meteorology | <https://portail-api.meteofrance.fr/> | <https://portail-api.meteofrance.fr/> | Varies | Varies | N/A | REST/other | JSON/XML/CSV or other | Varies | Varies | Varies | Incremental weather pipeline | 3 — Intermediate |
| National Archives API | Europe | Government | <https://www.nationalarchives.gov.uk/> | <https://www.nationalarchives.gov.uk/> | API key | Free | 60/min | REST | JSON/XML | cursor | yes | no | Catalog | 2 — Basic |

## United States

| API | Region | Category | URL | Documentation | Auth | Free/Paid | Rate limit | REST/GraphQL | JSON/XML/CSV | Pagination | Webhook | Streaming | Suggested project | Difficulty |
|-----|--------|----------|-----|---------------|------|-----------|------------|--------------|--------------|------------|---------|-----------|-------------------|------------|
| National Archives API | United States | Government | <https://www.archives.gov/developer> | <https://www.archives.gov/developer> | Varies | Varies | N/A | REST/other | JSON/XML/CSV or other | Varies | Varies | Varies | Catalog | 3 — Intermediate |
"""


@pytest.fixture
def corpus(root: Path) -> Path:
    target = root / "corpus" / "demo"
    (target / "endpoints").mkdir(parents=True, exist_ok=True)
    (target / "api.yaml").write_text(yaml.safe_dump(API_YAML), encoding="utf-8")
    (target / "endpoints" / "get__things.yaml").write_text(
        yaml.safe_dump(ENDPOINT), encoding="utf-8"
    )
    return root


@pytest.fixture
def client(corpus: Path) -> TestClient:
    return TestClient(create_app(corpus))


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


def _corpus_ids(rows: list[dict]) -> list[str]:
    return sorted(a["api_id"] for a in rows if a["kind"] == "corpus")


def _keys(rows: list[dict]) -> list[str]:
    return sorted(a["key"] for a in rows)


# ---------------------------------------------------------------------------
# A catalog is data, and "Varies" is not data
# ---------------------------------------------------------------------------


def test_the_bundled_catalog_reads_whole():
    """496 rows, three regions, and not one row lost to the parser."""
    [path] = bundled_catalogs()
    catalog = load_catalog(path)
    assert len(catalog.entries) == 496
    assert catalog.errors == ()
    assert catalog.regions == {"Brazil": 99, "Europe": 200, "United States": 197}
    # The bundled copy is English through and through; only the API names,
    # which are proper nouns, keep the spelling their owners use.
    assert {e.difficulty for e in catalog.entries} == {"3 — Intermediate"}
    assert all(e.category and e.category.isascii() for e in catalog.entries)
    assert len({e.key for e in catalog.entries}) == 496
    assert all(e.documentation_url and e.url for e in catalog.entries)


def test_a_cell_that_says_nobody_checked_loads_as_unknown():
    """`Varies`, `N/A`, `REST/other`, `JSON/XML/CSV or other` are placeholders, not facts."""
    catalog = parse_catalog(SMALL_CATALOG, name="small")
    meteo = next(e for e in catalog.entries if e.key == "meteo-france-api")
    assert meteo.auth is None and meteo.pricing is None and meteo.rate_limit is None
    assert meteo.protocol is None and meteo.formats is None
    assert meteo.webhooks is None and meteo.streaming is None
    # What the row does say is kept, the name's accents included.
    assert meteo.name == "Météo-France API"
    assert meteo.category == "Weather / Meteorology"
    assert meteo.suggested_project == "Incremental weather pipeline"
    assert meteo.difficulty == "3 — Intermediate" and meteo.difficulty_level == 3

    # A row that does know things keeps them, typed.
    archives = next(e for e in catalog.entries if e.key == "national-archives-api-europe")
    assert archives.auth == "API key" and archives.pricing == "Free"
    assert archives.protocol == "REST" and archives.formats == ("JSON", "XML")
    assert archives.webhooks is True and archives.streaming is False
    assert archives.difficulty_level == 2


def test_a_name_two_regions_share_carries_the_region_in_both_keys():
    """Neither gets the plain slug: the key must not depend on which row was read first."""
    catalog = parse_catalog(SMALL_CATALOG, name="small")
    keys = {e.key for e in catalog.entries}
    assert "national-archives-api-europe" in keys
    assert "national-archives-api-united-states" in keys
    assert "national-archives-api" not in keys
    assert listing_key("Câmara dos Deputados API") == "camara-dos-deputados-api"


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
# The Store ships seeded, and a library is personal
# ---------------------------------------------------------------------------


def test_the_store_is_seeded_on_first_read_and_only_once(client: TestClient, corpus: Path):
    from lab.db.migrate import settled_engine
    from lab.store import registry as store_mod

    store = client.get("/api/store").json()
    assert store["total"] == 496
    assert {f["value"] for f in store["facets"]["kind"]} == {"catalog"}
    assert store["facets"]["region"][0]["value"] == "Europe"

    # A second pass over an unchanged file writes nothing.
    reports = store_mod.seed_bundled(settled_engine(corpus))
    assert [r.skipped for r in reports] == [True]


def test_taking_puts_a_listing_in_my_library_and_releasing_takes_it_out(client: TestClient):
    """The button, for the local operator: no accounts, one person, a NULL holder."""
    assert client.get("/api/library/mine").json()["total"] == 1  # the demo API, personal
    taken = client.post("/api/store/ibge-api/take").json()
    assert taken["already"] is False and "in your library now" in taken["detail"]

    mine = client.get("/api/library/mine").json()
    assert _keys(mine["apis"]) == ["demo", "ibge-api"]
    row = next(a for a in mine["apis"] if a["key"] == "ibge-api")
    assert row["kind"] == "catalog" and row["held"] is True
    assert row["held_origin"] == "store" and row["in_use"] == []
    assert row["region"] == "Brazil" and row["endpoint_count"] is None

    # Twice is the button pressed twice, and one row.
    again = client.post("/api/store/ibge-api/take").json()
    assert again["already"] is True
    assert client.get("/api/store/ibge-api").json()["holders"] == 1

    released = client.post("/api/store/ibge-api/release").json()
    assert released["released"] is True
    assert _keys(client.get("/api/library/mine").json()["apis"]) == ["demo"]
    # Still in the Store: releasing is about your shelf.
    assert client.get("/api/store/ibge-api").json()["held"] is False


def test_a_library_is_personal(client: TestClient):
    _sign_up(client, "ada@example.com")
    _sign_up(client, "bob@example.com")

    _sign_in(client, "ada@example.com")
    client.post("/api/store/ibge-api/take")
    assert _keys(client.get("/api/library/mine").json()["apis"]) == ["demo", "ibge-api"]
    client.post("/api/auth/logout")

    _sign_in(client, "bob@example.com")
    assert _keys(client.get("/api/library/mine").json()["apis"]) == ["demo"]
    # The Store tells Bob it is *not* his, and that one person holds it.
    row = client.get("/api/store/ibge-api").json()
    assert row["held"] is False and row["holders"] == 1
    assert [h["holder"] for h in row["holder_list"]] == ["db:1"]
    # `held:no` is the filter for what he has not taken yet.
    not_held = client.get("/api/store", params={"held": "no"}).json()
    assert not_held["matched"] == 496
    client.post("/api/store/ibge-api/take")
    assert client.get("/api/store/ibge-api").json()["holders"] == 2


def test_a_viewer_may_read_the_store_and_not_take_from_it(client: TestClient, corpus: Path):
    from lab.access import accounts

    _sign_up(client, "ada@example.com")
    accounts.create_account(corpus, "vic@example.com", "a-long-enough-password", role="viewer")
    _sign_in(client, "vic@example.com")
    assert client.get("/api/store").status_code == 200
    refused = client.post("/api/store/ibge-api/take")
    assert refused.status_code == 403


def test_the_route_table_names_the_take_button():
    assert capability_for("POST", "/api/store/x/take") is Capability.EDIT
    assert capability_for("POST", "/api/store/x/release") is Capability.EDIT
    assert capability_for("GET", "/api/store") is Capability.READ
    assert capability_for("GET", "/api/library/mine") is Capability.READ


# ---------------------------------------------------------------------------
# An API the team vouched for is the Store's to hand out
# ---------------------------------------------------------------------------


def test_a_vouched_api_leaves_everyones_library_and_waits_on_the_shelf(client: TestClient):
    """Before the Store, an ownerless corpus API was everybody's. Offered, it is taken."""
    assert _keys(client.get("/api/library/mine").json()["apis"]) == ["demo"]

    client.post("/api/library/demo/submit")
    client.post("/api/library/demo/approve", json={"note": "checked"})

    assert _keys(client.get("/api/library/mine").json()["apis"]) == []
    store = client.get("/api/store", params={"kind": "corpus"}).json()
    assert _corpus_ids(store["listings"]) == ["demo"]
    row = store["listings"][0]
    assert row["key"] == "demo" and row["endpoint_count"] == 1
    assert row["auth_mode"] == "none" and row["protocol"] == "rest_get"
    assert row["standing"] == "published" and row["held"] is False

    # Taking it — by its corpus id, which is what every link carries.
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
    assert "still has it" in refused.json()["error"]


def test_the_old_import_route_is_the_take_button(client: TestClient):
    client.post("/api/library/demo/submit")
    client.post("/api/library/demo/approve")
    imported = client.post("/api/library/demo/import").json()
    assert imported["already"] is False
    assert _corpus_ids(client.get("/api/library/mine").json()["apis"]) == ["demo"]


def test_in_use_is_which_projects_reference_it_and_is_a_filter(client: TestClient):
    client.post("/api/store/ibge-api/take")
    client.post("/api/projects", json={"name": "Grid"})
    client.post("/api/projects/grid/apis", json={"api_id": "demo"})

    mine = {a["key"]: a for a in client.get("/api/library/mine").json()["apis"]}
    assert mine["demo"]["in_use"] == ["grid"]
    assert mine["ibge-api"]["in_use"] == []

    used = client.get("/api/library/mine", params={"in_use": "yes"}).json()
    assert _keys(used["apis"]) == ["demo"]
    idle = client.get("/api/library/mine", params={"in_use": "no"}).json()
    assert _keys(idle["apis"]) == ["ibge-api"]
    by_project = client.get("/api/library/mine", params={"q": "project:grid"}).json()
    assert _keys(by_project["apis"]) == ["demo"]
    assert used["facets"]["in_use"] == [{"value": "no", "count": 1}, {"value": "yes", "count": 1}]


def test_using_an_offered_api_in_a_project_is_holding_it(client: TestClient):
    client.post("/api/library/demo/submit")
    client.post("/api/library/demo/approve")
    assert _corpus_ids(client.get("/api/library/mine").json()["apis"]) == []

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
    found = client.get("/api/store", params={"q": "weather", "region": "Brazil"}).json()
    assert 0 < found["matched"] < found["total"] == 496
    assert all(r["region"] == "Brazil" for r in found["listings"])
    assert all("weather" in (r["category"] or "").lower() for r in found["listings"])
    # The facets still offer the other regions, so the select can switch.
    assert {f["value"] for f in found["facets"]["region"]} == {"Brazil", "Europe", "United States"}


def test_a_listing_detail_carries_what_the_catalog_knew(client: TestClient):
    detail = client.get("/api/store/ibge-api").json()
    assert detail["name"] == "IBGE API" and detail["region"] == "Brazil"
    assert detail["category"] == "Open data / Statistics"
    assert detail["documentation_url"].startswith("https://")
    assert detail["difficulty_level"] == 3
    # Unknown stays unknown, never a word that sounds like an answer.
    assert detail["auth_mode"] is None and detail["pricing"] is None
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

    again = runner.invoke(cli, ["store", "seed", "--root", str(corpus)])
    assert "already seeded" in again.output

    listed = runner.invoke(cli, [
        "store", "list", "--root", str(corpus), "--q", "weather", "--region", "Brazil",
    ])
    assert listed.exit_code == 0, listed.output
    assert "of 496 listing(s)" in listed.output
    assert "inmet-api" in listed.output

    refused = runner.invoke(cli, ["store", "list", "--root", str(corpus), "--q", "regoin:x"])
    assert refused.exit_code == 2

    stats = runner.invoke(cli, ["store", "stats", "--root", str(corpus)])
    assert stats.exit_code == 0, stats.output
    assert "catalog  published  496" in stats.output
