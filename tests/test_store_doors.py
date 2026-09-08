"""More than one door into the Store.

Proposal 0011: an OpenAPI document found on the listing's own pages is one way
an entry becomes ready, and it covered 13 of 496. Four claims here, one per
door, and a fifth that holds over all of them.

**A document is looked up before it is searched for.** apis.guru is asked for
the listing's provider and answers with a document named like the listing, or
with nothing -- a provider with one document that is not named like the
listing is not a match. A repository the listing points at is tried at its
root. Both are somebody else's publication, and the note says so.

**A document this package ships is a document.** Written by hand from the
provider's documentation, it prepares as ``documented``, is approved through
the same path a found one is, and is recorded as a *local* source, because
there is no URL to go back to. The note says whose word it is.

**An entry can be built by hand from the queue, pre-filled.** What the queue
knows -- name, documentation, authentication with its basis -- is on the form;
the base URL and the endpoints are typed. The API is vouched for and the
listing becomes its, on the shelf when it has an endpoint and in the queue
when it has none. The owner's act, in the route table.

**Nothing derives where requests go from where the documentation is.** Every
door either takes servers from a document or takes a base URL from a person.
"""

from __future__ import annotations

from pathlib import Path

import httpx
import pytest
import respx
import yaml
from fastapi.testclient import TestClient
from typer.testing import CliRunner

from lab.access.permissions import Capability
from lab.access.permissions import PlatformCapability as P
from lab.bench.cli import app as cli
from lab.discover.analysis import parse_spec
from lab.store import build as build_mod
from lab.store import bundled as bundled_mod
from lab.store import prepare as prepare_mod
from lab.store import registry as store_mod
from lab.store.catalog import bundled_catalogs, load_catalog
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

VERCEL_DOCS = "https://vercel.invalid/docs"
VERCEL_ORIGIN = "https://openapi.vercel.invalid/spec.json"
VERCEL_MIRROR = "https://api.apis.guru/v2/specs/vercel.invalid/1/openapi.json"
MAPS_DOCS = "https://maps.provider.invalid/"
REPO = "https://github.com/acme/repo"
REPO_SPEC = "https://raw.githubusercontent.com/acme/repo/HEAD/openapi.json"
SHIPPED_DOCS = "https://portal.shipped.invalid/"
TYPED_SITE = "https://www.typed.invalid/"
TYPED_DOCS = "https://www.typed.invalid/docs"
HOSTLESS_SPEC_URL = "https://hostless.invalid/openapi.json"

#: Names no bundled row has, so a test catalog cannot rewrite a real listing.
DOORS_CATALOG = f"""
# Doors

## Europe

| API | Region | Category | URL | Documentation | Auth | Free/Paid | Rate limit | REST/GraphQL | JSON/XML/CSV | Pagination | Webhook | Streaming | Suggested project | Difficulty |
|-----|--------|----------|-----|---------------|------|-----------|------------|--------------|--------------|------------|---------|-----------|-------------------|------------|
| Vercel Test API | Europe | Developer tools | <{VERCEL_DOCS}> | <{VERCEL_DOCS}> | Varies | Varies | N/A | REST/other | JSON/XML/CSV or other | Varies | Varies | Varies | Deploy pipeline | 2 — Basic |
| Maps Test API | Europe | Geo | <{MAPS_DOCS}> | <{MAPS_DOCS}> | Varies | Varies | N/A | REST/other | JSON/XML/CSV or other | Varies | Varies | Varies | Geocoding | 2 — Basic |
| Repo Test API | Europe | Developer tools | <{REPO}> | <{REPO}> | Varies | Varies | N/A | REST/other | JSON/XML/CSV or other | Varies | Varies | Varies | Catalog | 2 — Basic |
| Shipped Test API | Europe | Government | <{SHIPPED_DOCS}> | <{SHIPPED_DOCS}> | Varies | Varies | N/A | REST/other | JSON/XML/CSV or other | Varies | Varies | Varies | Open data | 3 — Intermediate |
| Typed Test API | Europe | Finance | <{TYPED_SITE}> | <{TYPED_DOCS}> | API key | Free | N/A | REST/other | JSON/XML/CSV or other | Varies | Varies | Varies | Rates | 3 — Intermediate |
| Hostless Test API | Europe | Open data | <{HOSTLESS_SPEC_URL}> | <{HOSTLESS_SPEC_URL}> | Varies | Varies | N/A | REST/other | JSON/XML/CSV or other | Varies | Varies | Varies | Open data | 2 — Basic |
"""

VERCEL, MAPS, REPO_KEY = "vercel-test-api", "maps-test-api", "repo-test-api"
SHIPPED, TYPED, HOSTLESS = "shipped-test-api", "typed-test-api", "hostless-test-api"


def _spec(title: str, server: str) -> dict:
    return {
        "openapi": "3.0.1",
        "info": {"title": title, "version": "1"},
        "servers": [{"url": server}],
        "paths": {"/things": {"get": {
            "operationId": "listThings",
            "responses": {"200": {"description": "ok", "content": {"application/json": {}}}},
        }}},
    }


INDEX = {
    "vercel.invalid": {"preferred": "1", "versions": {"1": {
        "info": {"title": "Vercel Test API",
                 "x-origin": [{"format": "openapi", "url": VERCEL_ORIGIN}]},
        "swaggerUrl": VERCEL_MIRROR,
    }}},
    # One document, and it is not the Maps API: `google.com` in the real index.
    "provider.invalid": {"preferred": "3", "versions": {"3": {
        "info": {"title": "Travel Partner API",
                 "x-origin": [{"format": "google", "url": "https://travel.provider.invalid/$discovery"}]},
        "swaggerUrl": "https://api.apis.guru/v2/specs/provider.invalid/3/openapi.json",
    }}},
}

SHIPPED_SPEC = """\
openapi: 3.0.3
info: {title: Shipped Test API, version: '1'}
servers: [{url: https://api.shipped.invalid/v1}]
security: []
paths:
  /things:
    get:
      operationId: listThings
      responses:
        '200': {description: ok, content: {application/json: {}}}
"""


@pytest.fixture
def corpus(root: Path) -> Path:
    target = root / "corpus" / "demo"
    (target / "endpoints").mkdir(parents=True)
    (target / "api.yaml").write_text(yaml.safe_dump(API_YAML), encoding="utf-8")
    return root


@pytest.fixture
def client(corpus: Path) -> TestClient:
    return TestClient(create_app(corpus))


@pytest.fixture
def doors(corpus: Path) -> Path:
    """The bundled catalog, plus the small one whose hosts the tests mock."""
    from lab.db.migrate import settled_engine

    path = corpus / "doors.md"
    path.write_text(DOORS_CATALOG, encoding="utf-8")
    engine = settled_engine(corpus)
    store_mod.ensure_seeded(engine)
    store_mod.import_catalog(engine, path)
    return path


@pytest.fixture
def shipped(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A document this package ships for `shipped-test-api`, in a directory of its own."""
    specs = tmp_path / "specs"
    specs.mkdir()
    (specs / f"{SHIPPED}.yaml").write_text(SHIPPED_SPEC, encoding="utf-8")
    monkeypatch.setattr(bundled_mod, "SPECS_DIR", specs)
    return specs


def _mock_the_web(router: respx.MockRouter, *, index: int = 200) -> None:
    html = {"content-type": "text/html"}
    router.get(prepare_mod.APIS_GURU_INDEX).mock(
        return_value=httpx.Response(index, json=INDEX if index == 200 else None)
    )
    router.get(VERCEL_DOCS).mock(return_value=httpx.Response(
        200, text="<html><body><h1>Vercel</h1><p>Deploy things.</p></body></html>", headers=html,
    ))
    router.get(VERCEL_ORIGIN).mock(return_value=httpx.Response(
        200, json=_spec("Vercel Test API", "https://api.vercel.invalid/v2")
    ))
    router.get(VERCEL_MIRROR).mock(return_value=httpx.Response(
        200, json=_spec("Vercel Test API", "https://api.vercel.invalid/v2")
    ))
    router.get(MAPS_DOCS).mock(return_value=httpx.Response(
        200, text="<html><body><h1>Maps</h1></body></html>", headers=html,
    ))
    router.get(REPO).mock(return_value=httpx.Response(
        200, text="<html><body><h1>acme/repo</h1></body></html>", headers=html,
    ))
    router.get(REPO_SPEC).mock(return_value=httpx.Response(
        200, json=_spec("Repo Test API", "https://api.repo.invalid")
    ))
    router.get(TYPED_DOCS).mock(return_value=httpx.Response(
        200, text="<html><body><p>Requests need an API key.</p></body></html>", headers=html,
    ))
    # A document with operations and no `servers`: four of the first catalog's
    # thirty-six are like this.
    router.get(HOSTLESS_SPEC_URL).mock(return_value=httpx.Response(200, json={
        k: v for k, v in _spec("Hostless Test API", "unused").items() if k != "servers"
    }))
    router.route().mock(return_value=httpx.Response(404))


def _sign_up(client: TestClient, address: str) -> None:
    body = client.post("/api/auth/signup", json={
        "email": address, "password": "a-long-enough-password",
        "confirmation": "a-long-enough-password",
    }).json()
    client.get(f"/api/auth/confirm?token={body['confirm_url'].split('token=')[1]}")


def _sign_in(client: TestClient, address: str) -> None:
    assert client.post("/api/auth/login", json={
        "user": address, "password": "a-long-enough-password",
    }).status_code == 200, address


def _keys(rows: list[dict]) -> list[str]:
    return sorted(a["key"] for a in rows)


# ---------------------------------------------------------------------------
# Looked up before searched for
# ---------------------------------------------------------------------------


def test_a_provider_is_its_registered_domain_and_a_name_is_its_own_words():
    assert prepare_mod.registered_domain("developer.twilio.com") == "twilio.com"
    assert prepare_mod.registered_domain("www.bcb.gov.br") == "bcb.gov.br"
    assert prepare_mod.registered_domain("dadosabertos.camara.leg.br") == "camara.leg.br"
    assert prepare_mod.registered_domain("api.gov.uk") == "api.gov.uk"
    assert prepare_mod.registered_domain("localhost") is None
    # "API", "gov" and "io" name nothing; "Polygon" does.
    assert prepare_mod.name_words("Polygon.io API") == {"polygon"}
    assert prepare_mod.name_words("Data.gov API") == set()
    assert prepare_mod.name_words("Météo-France API") == {"meteo", "france"}


def test_the_index_answers_with_one_document_named_like_the_listing_or_with_nothing():
    index = prepare_mod.parse_index({
        "twilio.com:api": {"preferred": "1", "versions": {"1": {
            "info": {"title": "Twilio - Api"}, "swaggerUrl": "https://m/twilio-api.json"}}},
        "twilio.com:twilio_messaging_v1": {"preferred": "1", "versions": {"1": {
            "info": {"title": "Twilio - Messaging"}, "swaggerUrl": "https://m/messaging.json"}}},
        "twilio.com:twilio_video_v1": {"preferred": "1", "versions": {"1": {
            "info": {"title": "Twilio - Video"}, "swaggerUrl": "https://m/video.json"}}},
        "inpe.br:dados-abertos": {"preferred": "1", "versions": {"1": {
            "info": {"title": "Dados Abertos - API", "x-origin": [
                {"format": "swagger", "url": "http://queimadas.dgi.inpe.br/api/swagger.json"}]},
            "swaggerUrl": "https://m/inpe.json"}}},
        "google.com": {"preferred": "3", "versions": {"3": {
            "info": {"title": "Travel Partner API",
                     "x-origin": [{"format": "google", "url": "https://t.googleapis.com/$d"}]},
            "swaggerUrl": "https://m/google.json"}}},
    })
    # One of a provider's many, named like the listing.
    hits, why = prepare_mod.index_lookup(index, "Twilio Messaging API", ["https://www.twilio.com/docs"])
    assert [h.key for h in hits] == ["twilio.com:twilio_messaging_v1"] and why is None
    # None named like it: reported, none taken.
    hits, why = prepare_mod.index_lookup(index, "SendGrid API", ["https://docs.twilio.com/sendgrid"])
    assert hits == [] and "apis.guru lists 3 document(s) for twilio.com" in why
    assert "none named like this listing" in why
    # The origin's own host names the document when the title does not; the
    # provider's domain labels do not, or every INPE listing would match it.
    hits, _ = prepare_mod.index_lookup(index, "INPE Queimadas", ["https://www.inpe.br/queimadas"])
    assert [h.key for h in hits] == ["inpe.br:dados-abertos"]
    hits, why = prepare_mod.index_lookup(index, "INPE TerraBrasilis", ["https://www.inpe.br/tb"])
    assert hits == [] and "Dados Abertos - API" in why
    # A provider with one document that is not this listing is not a match.
    hits, why = prepare_mod.index_lookup(index, "Google Maps API", ["https://developers.google.com/maps"])
    assert hits == [] and "Travel Partner API" in why
    # The provider's own copy is tried before the mirror's; an unreadable
    # origin format leaves only the mirror.
    assert index["inpe.br"][0].candidates() == [
        "http://queimadas.dgi.inpe.br/api/swagger.json", "https://m/inpe.json",
    ]
    assert index["google.com"][0].candidates() == ["https://m/google.json"]
    # Nobody the index knows: nothing, and nothing to say.
    assert prepare_mod.index_lookup(index, "Whatever", ["https://x.invalid/"]) == ([], None)


def test_preparing_asks_the_index_after_the_listings_own_page_and_says_so(
    client: TestClient, doors: Path
):
    with respx.mock(assert_all_called=False) as router:
        _mock_the_web(router)
        row = client.post(f"/api/store/{VERCEL}/prepare").json()
    assert row["preparation"] == "found" and row["basis"] == "documented"
    # The provider's own copy, named by the index, before apis.guru's mirror.
    assert row["spec_url"] == VERCEL_ORIGIN
    assert "listed by apis.guru as vercel.invalid" in row["preparation_note"]
    assert "served at https://api.vercel.invalid/v2" in row["preparation_note"]
    assert row["discovery"]["tried"][:2] == [VERCEL_DOCS, VERCEL_ORIGIN]
    assert row["standing"] == "prepared"


def test_a_document_found_is_read_into_rows_on_the_listing(
    client: TestClient, doors: Path
):
    """Proposal 0012 §3: the bytes and every operation, as the importer reads them."""
    with respx.mock(assert_all_called=False) as router:
        _mock_the_web(router)
        row = client.post(f"/api/store/{VERCEL}/prepare").json()
        hostless = client.post(f"/api/store/{HOSTLESS}/prepare").json()
    assert row["state"] == "documented" and row["operation_count"] == 1
    assert row["offered"] is True and row["in_review"] is False

    detail = client.get(f"/api/store/{VERCEL}").json()
    doc = detail["document"]
    assert doc["uri"] == VERCEL_ORIGIN and doc["title"] == "Vercel Test API"
    assert doc["openapi_version"] == "3.0.1" and doc["operation_count"] == 1
    assert doc["servers"] == ["https://api.vercel.invalid/v2"]
    assert doc["byte_length"] > 0 and len(doc["sha256"]) == 64
    [operation] = detail["operations"]
    assert (operation["method"], operation["path"]) == ("GET", "/things")
    assert operation["key"] == "get__things" and operation["response_formats"] == ["application/json"]
    # The definition is the importer's own: what `bench import` would have written.
    engine = client.app.state.workbench._store_engine()
    [definition] = store_mod.operation_definitions(engine, detail["listing_id"])
    assert definition["id"] == "get__things"
    assert definition["operation"]["server"] == "https://api.vercel.invalid/v2"
    assert definition["source"]["kind"] == "openapi"
    # The bytes are kept, so building later refetches nothing.
    data, media = store_mod.document_bytes(engine, detail["listing_id"])
    assert b"Vercel Test API" in data and media == "application/json"

    # A document that declares no server says so, operation by operation.
    assert hostless["state"] == "documented"
    hostless_detail = client.get(f"/api/store/{HOSTLESS}").json()
    assert hostless_detail["document"]["servers"] == []
    [definition] = store_mod.operation_definitions(engine, hostless_detail["listing_id"])
    assert definition["operation"]["server"] == "unknown"

    # On the shelf as documented, out of the queue; the shelf can filter on it.
    documented = client.get("/api/store", params={"state": "documented"}).json()
    assert {VERCEL, HOSTLESS} <= set(_keys(documented["listings"]))
    assert VERCEL not in _keys(client.get("/api/library/review").json()["rows"])

    # A pass that answers and concludes there is no document forgets the reading.
    with respx.mock(assert_all_called=False) as router:
        _mock_the_web(router, index=500)
        router.get(VERCEL_ORIGIN).mock(return_value=httpx.Response(404))
        gone = client.post(f"/api/store/{VERCEL}/prepare").json()
    assert gone["preparation"] == "not_found" and gone["state"] == "described"
    assert client.get(f"/api/store/{VERCEL}").json()["document"] is None
    assert store_mod.operations(engine, detail["listing_id"]) == []


def test_a_named_document_is_read_as_it_is_before_any_search(client: TestClient, doors: Path):
    """A row that names its document -- from the catalog file, or an earlier pass --
    costs one fetch, not a search."""
    with respx.mock(assert_all_called=False) as router:
        _mock_the_web(router)
        first = client.post(f"/api/store/{VERCEL}/prepare").json()
        assert first["spec_url"] == VERCEL_ORIGIN
        again = client.post(f"/api/store/{VERCEL}/prepare").json()
    assert again["discovery"]["tried"] == [VERCEL_ORIGIN]
    assert "named on the row, read as it is" in again["preparation_note"]
    assert again["state"] == "documented"


def test_a_host_that_answers_by_the_byte_is_cut_off_and_the_pass_goes_on(
    monkeypatch: pytest.MonkeyPatch,
):
    """The client's timeout is per read; a trickle never trips it. The probe has a
    deadline for the whole answer, so one such host cannot hold a pass forever."""
    import contextlib

    clock = {"now": 0.0}
    monkeypatch.setattr(prepare_mod.time, "monotonic", lambda: clock["now"])

    class Trickle:
        status_code = 200
        headers = {"content-type": "application/json"}
        request = httpx.Request("GET", "https://slow.invalid/openapi.json")

        def iter_bytes(self):
            while True:  # a byte every nine seconds, forever
                clock["now"] += 9.0
                yield b"{"

    class Client:
        @contextlib.contextmanager
        def stream(self, method, url):
            yield Trickle()

        def close(self):
            pass

    probe = prepare_mod.Probe(client=Client(), timeout=10.0)
    data, media, error = probe.fetch("https://slow.invalid/openapi.json")
    assert data is None and error == "ReadTimeout"
    assert clock["now"] <= 60.0 + 9.0  # cut off at the deadline, not much after


def test_a_providers_only_document_that_is_not_this_listing_is_not_taken(
    client: TestClient, doors: Path
):
    with respx.mock(assert_all_called=False) as router:
        _mock_the_web(router)
        row = client.post(f"/api/store/{MAPS}/prepare").json()
    assert row["preparation"] == "not_found" and row["spec_url"] is None
    assert "apis.guru lists 1 document(s) for provider.invalid" in row["preparation_note"]
    assert "Travel Partner API" in row["preparation_note"]
    assert "none named like this listing" in row["preparation_note"]


def test_an_index_that_cannot_be_read_is_said_and_the_pages_are_still_searched(
    client: TestClient, doors: Path
):
    with respx.mock(assert_all_called=False) as router:
        _mock_the_web(router, index=500)
        row = client.post(f"/api/store/{MAPS}/prepare").json()
        vercel = client.post(f"/api/store/{VERCEL}/prepare").json()
    assert row["preparation"] == "not_found"
    assert "apis.guru could not be read (HTTP 500)" in row["preparation_note"]
    # "Could not ask" is not "not listed": the page was still read, and the
    # well-known paths still tried.
    assert len(row["discovery"]["tried"]) > 1
    assert vercel["preparation"] == "not_found"


def test_a_repository_the_listing_points_at_is_tried_at_its_root(
    client: TestClient, doors: Path
):
    assert prepare_mod.github_candidates("https://github.com/acme/repo/tree/main/docs")[:2] == [
        "https://raw.githubusercontent.com/acme/repo/HEAD/openapi.json",
        "https://raw.githubusercontent.com/acme/repo/HEAD/openapi.yaml",
    ]
    assert prepare_mod.github_candidates("https://github.com/orgs/acme") == []
    assert prepare_mod.github_candidates("https://docs.github.com/en/rest") == []
    with respx.mock(assert_all_called=False) as router:
        _mock_the_web(router)
        row = client.post(f"/api/store/{REPO_KEY}/prepare").json()
    assert row["preparation"] == "found" and row["spec_url"] == REPO_SPEC
    assert "at the root of the repository" in row["preparation_note"]


# ---------------------------------------------------------------------------
# A document this package ships is a document
# ---------------------------------------------------------------------------


def test_a_shipped_document_prepares_as_documented_and_says_whose_word_it_is(
    client: TestClient, doors: Path, shipped: Path
):
    with respx.mock(assert_all_called=False) as router:
        _mock_the_web(router)
        row = client.post(f"/api/store/{SHIPPED}/prepare").json()
        # No URL was asked for: the document was on the disk.
        assert not any(call.request.url.host.endswith("shipped.invalid") for call in router.calls)
    assert row["preparation"] == "found" and row["spec_url"] == f"bundled:{SHIPPED}.yaml"
    assert row["basis"] == "documented"
    assert row["auth"] == "none"  # `security: []` is a statement; see the next test
    assert "written by hand by the platform's maintainers" in row["preparation_note"]
    assert "not the provider's own document" in row["preparation_note"]
    assert row["discovery"]["tried"] == [f"bundled:{SHIPPED}.yaml"]


def test_an_explicit_empty_security_requirement_is_none_and_an_omitted_one_is_unknown():
    said = parse_spec(SHIPPED_SPEC.encode())
    assert prepare_mod.facts_from_spec(said, None).auth == "none"
    silent = parse_spec(SHIPPED_SPEC.replace("security: []\n", "").encode())
    assert prepare_mod.facts_from_spec(silent, None).auth is None


def test_approving_a_shipped_document_builds_the_api_as_a_local_source(
    client: TestClient, corpus: Path, doors: Path, shipped: Path
):
    with respx.mock(assert_all_called=False) as router:
        _mock_the_web(router)
        client.post(f"/api/store/{SHIPPED}/prepare")
        row = client.post(f"/api/store/{SHIPPED}/approve", json={"note": "read it"}).json()
    assert row["kind"] == "corpus" and row["api_id"] == "shipped_test"
    assert row["ready"] and row["offered"] and row["endpoint_count"] == 1
    assert row["basis"] == "documented"

    stored = _stored_api(corpus, "shipped_test").spec
    assert stored["base_url"] == "https://api.shipped.invalid/v1"
    assert stored["allowed_hosts"] == ["api.shipped.invalid"]
    # Local, content-addressed, under the API's own directory: there is no URL
    # `lab acquire` could go back to, and the file does not pretend there is.
    [source] = stored["sources"]
    assert source["local"] is True and source["uri"].startswith("sources/openapi-")
    assert (corpus / "corpus" / "shipped_test" / source["uri"]).read_text("utf-8") == SHIPPED_SPEC
    assert "wrote by hand" in stored["notes"] and f"bundled:{SHIPPED}.yaml" in stored["notes"]

    # The catalog file carries the name and reads it back.
    prepare_mod.write_catalog(client.app.state.workbench._store_engine(), doors)
    assert f"<bundled:{SHIPPED}.yaml>" in doors.read_text("utf-8")
    entry = next(e for e in load_catalog(doors).entries if e.key == SHIPPED)
    assert entry.spec_url == f"bundled:{SHIPPED}.yaml" and entry.basis == "documented"


def test_a_document_without_servers_is_approved_with_a_base_url_the_owner_types(
    client: TestClient, corpus: Path, doors: Path
):
    with respx.mock(assert_all_called=False) as router:
        _mock_the_web(router)
        row = client.post(f"/api/store/{HOSTLESS}/prepare").json()
        assert row["standing"] == "prepared" and "declares no servers" in row["preparation_note"]

        refused = client.post(f"/api/store/{HOSTLESS}/approve")
        assert refused.status_code == 400
        assert "declares no servers" in refused.json()["error"]
        assert "--base-url" in refused.json()["error"]
        bad = client.post(f"/api/store/{HOSTLESS}/approve", json={"base_url": "api.hostless.invalid"})
        assert bad.status_code == 400 and "not an http(s) URL" in bad.json()["error"]
        assert not (corpus / "corpus" / "hostless_test").exists()

        row = client.post(f"/api/store/{HOSTLESS}/approve", json={
            "base_url": "https://api.hostless.invalid/v1", "note": "typed from the docs",
        }).json()
    assert row["kind"] == "corpus" and row["api_id"] == "hostless_test"
    assert row["ready"] and row["offered"] and row["endpoint_count"] == 1
    assert row["review_note"] == "typed from the docs"

    stored = _stored_api(corpus, "hostless_test").spec
    assert stored["base_url"] == "https://api.hostless.invalid/v1"
    assert stored["allowed_hosts"] == ["api.hostless.invalid"]
    assert "typed by the owner" in stored["notes"] and "declares no server" in stored["notes"]
    endpoint = _stored_api(corpus, "hostless_test").endpoints["get__things"]
    assert endpoint["operation"]["server"] == "https://api.hostless.invalid/v1"


def test_bench_store_approve_takes_a_base_url_for_one_key_only(corpus: Path, doors: Path):
    runner = CliRunner()
    with respx.mock(assert_all_called=False) as router:
        _mock_the_web(router)
        runner.invoke(cli, ["store", "prepare", HOSTLESS, "--workers", "1", "--root", str(corpus)])
        two = runner.invoke(cli, [
            "store", "approve", HOSTLESS, TYPED, "--base-url", "https://api.hostless.invalid",
            "--root", str(corpus),
        ])
        assert two.exit_code == 2 and "exactly one key" in two.output
        every = runner.invoke(cli, [
            "store", "approve", "--all-prepared", "--base-url", "https://api.hostless.invalid",
            "--root", str(corpus),
        ])
        assert every.exit_code == 2
        # `--except` leaves a key in the queue. Named keys rather than
        # `--all-prepared`, which would reach for the bundled catalog's real
        # documents, which this suite does not fetch.
        none = runner.invoke(cli, [
            "store", "approve", HOSTLESS, "--except", HOSTLESS, "--root", str(corpus),
        ])
        assert none.exit_code == 1 and "nothing to approve" in none.output
        one = runner.invoke(cli, [
            "store", "approve", HOSTLESS, "--base-url", "https://api.hostless.invalid",
            "--note", "typed", "--root", str(corpus),
        ])
        assert one.exit_code == 0, one.output
        assert "1 approved, 0 refused" in one.output and "hostless_test" in one.output
    stored = _stored_api(corpus, "hostless_test").spec
    assert stored["allowed_hosts"] == ["api.hostless.invalid"]


def test_approving_absorbs_the_row_the_mirror_wrote_first(corpus: Path, doors: Path):
    """The mirror runs off its thread and may write the corpus row before the
    approval stamps the key on the catalog row. One API, one listing.

    Through the engine and not the app: the app's own mirror would race this
    test the way it raced the approval, by unpublishing a corpus row whose API
    is not on disk."""
    from lab.db.migrate import settled_engine

    engine = settled_engine(corpus)
    # Held as documentation, on the catalog row.
    store_mod.take(engine, listing_key=TYPED, holder_key=None, origin="store")
    twin = store_mod.ensure_corpus_listing(engine, "typed_test", name="Typed Test API")
    store_mod.take(engine, listing_key=twin["key"], holder_key="db:9", origin="store")
    store_mod.take(engine, listing_key=twin["key"], holder_key=None, origin="store")

    row = store_mod.approve_listing(engine, TYPED, api_key="typed_test", note="absorbed")
    assert row["api_id"] == "typed_test" and row["key"] == TYPED
    assert store_mod.listing(engine, twin["key"]) is None
    assert store_mod.listing_for_api(engine, "typed_test")["key"] == TYPED
    holders = sorted(str(h["holder"]) for h in store_mod.holders(engine, row["id"]))
    assert holders == ["None", "db:9"]  # the operator's one holding, not two


def test_a_bundled_name_addresses_one_file_in_one_directory_and_nothing_else(shipped: Path):
    assert bundled_mod.bundled_for(SHIPPED) == f"bundled:{SHIPPED}.yaml"
    assert bundled_mod.bundled_for("nobody") is None
    assert bundled_mod.bundled_path(f"bundled:{SHIPPED}.yaml") == shipped / f"{SHIPPED}.yaml"
    for wrong in ("bundled:../secrets.yaml", "bundled:/etc/passwd", "bundled:x/y.yaml",
                  "bundled:missing.yaml", "https://x.invalid/openapi.json"):
        with pytest.raises(bundled_mod.BundledSpecError):
            bundled_mod.bundled_path(wrong)


def test_a_documented_basis_without_a_document_is_read_as_the_catalogs_own_word():
    """Nine rows of the first catalog carried a portal document's cells as `documented`."""
    from lab.store.catalog import parse_catalog

    columns = ("API | Region | Category | URL | Documentation | Auth | Free/Paid | Rate limit | "
               "REST/GraphQL | JSON/XML/CSV | Pagination | Webhook | Streaming | Suggested project | "
               "Difficulty | OpenAPI | Basis")
    tail = "Free | N/A | rest | json | Varies | Varies | Varies | Catalog | 2 — Basic"
    catalog = parse_catalog("\n".join([
        "## Europe",
        f"| {columns} |",
        "|" + "---|" * 17,
        f"| Portal Fed API | Europe | Government | <https://p.invalid/> | <https://p.invalid/> | api_key_header | {tail} | N/A | documented |",
        f"| Own Doc API | Europe | Government | <https://o.invalid/> | <https://o.invalid/> | api_key_header | {tail} | <https://o.invalid/openapi.json> | documented |",
        f"| Shipped Doc API | Europe | Government | <https://s.invalid/> | <https://s.invalid/> | none | {tail} | <bundled:shipped-doc-api.yaml> | documented |",
        f"| Hinted API | Europe | Government | <https://h.invalid/> | <https://h.invalid/> | api_key | {tail} | N/A | heuristic |",
    ]))
    assert not catalog.errors
    by_key = {e.key: e for e in catalog.entries}
    # The cells stay as the catalog's word; the claim that a document said them does not.
    assert by_key["portal-fed-api"].basis is None
    assert by_key["portal-fed-api"].auth == "api_key_header"
    assert by_key["own-doc-api"].basis == "documented"
    assert by_key["shipped-doc-api"].basis == "documented"
    assert by_key["shipped-doc-api"].spec_url == "bundled:shipped-doc-api.yaml"
    assert by_key["hinted-api"].basis == "heuristic"


def test_the_documents_shipped_for_the_first_catalog_read_whole():
    """Five Brazilian APIs, hand-written: each names servers, operations, no credential."""
    # By name: this package ships more than one catalog, and the shipped
    # documents belong to the first.
    [path] = [p for p in bundled_catalogs() if p.stem == "2026-09-brazil-europe-united-states"]
    keys = {e.key for e in load_catalog(path).entries}
    # The five the *first* catalog ships, hand-written from the documentation.
    # The verified catalog ships forty-six more, which are the providers' own
    # bytes rather than anybody's transcription — a different claim, tested
    # separately below.
    names = {
        "banco-central-ptax-api", "banco-central-sgs-api", "brasilapi",
        "ibge-localidades-api", "viacep",
    }
    assert names <= {p.stem for p in bundled_mod.bundled_specs()}
    for stem in names:
        assert stem in keys, f"{stem} is not a listing of the bundled catalog"
        uri = bundled_mod.bundled_for(stem)
        assert uri == f"bundled:{stem}.yaml"
        discovery = prepare_mod.bundled_discovery(uri)
        assert discovery.status == "found" and discovery.facts is not None
        assert discovery.facts.servers, f"{stem} declares no servers"
        assert discovery.facts.auth == "none", f"{stem} does not say it needs no credential"
        assert (discovery.facts.operations or 0) >= 2, f"{stem} declares too few operations"
        assert "written by hand" in discovery.note


def test_a_second_database_at_a_path_already_seeded_is_seeded_too(tmp_path: Path):
    """The seed memo names a path, and a path is not a database.

    `ensure_seeded` remembers which engine URLs it has seeded, and for SQLite a
    URL is a file path. Delete the file, make another one in its place, and the
    memo still says "seeded" while the Store is empty -- a screen showing
    nothing, with no error anywhere to explain it. pytest reproduces this on
    its own: it numbers temporary directories by counting the ones that exist,
    so removing them hands a later test a path an earlier test used.
    """
    from lab.db.migrate import settled_engine
    from lab.store import registry as store_mod

    engine = settled_engine(tmp_path)
    assert store_mod.listing(engine, "viacep") is None, "this database starts empty"

    # The memo, holding this URL from a database that is gone. Reached for
    # directly because that *is* the condition under test: reproducing it
    # through the filesystem would only be testing that two files can share a
    # name.
    store_mod._SEEDED.add(str(engine.url))
    try:
        store_mod.ensure_seeded(engine)
        assert store_mod.listing(engine, "viacep") is not None, (
            "the memo answered for a database that no longer exists"
        )
    finally:
        store_mod._SEEDED.discard(str(engine.url))


def test_a_shipped_document_is_not_copied_into_every_database(corpus: Path):
    """The package is the copy. A database that repeats it pays for nothing.

    A document fetched from a URL is kept in the row, because the URL may
    answer differently tomorrow and the point is to build from the one a
    person saw. A document this package ships cannot drift, so keeping it
    twice buys nothing and costs its whole size in every database that exists
    -- nine megabytes across the fifty-one shipped, in every database the test
    suite builds. `document_bytes` reads the package for those, so no caller
    can tell the difference.
    """
    from sqlalchemy import select, text

    from lab.db.engine import session_scope
    from lab.db.migrate import settled_engine
    from lab.db.models import StoreDocument
    from lab.store import registry as store_mod

    engine = settled_engine(corpus)
    store_mod.ensure_seeded(engine)

    with session_scope(engine) as session:
        rows = list(session.execute(select(StoreDocument)).scalars())
        shipped = [r for r in rows if r.uri.startswith("bundled:")]
        assert len(shipped) == 51
        # Not one byte of any of them is in the database.
        assert all(len(r.content or b"") == 0 for r in shipped)
        # The row still says how big the document is and which bytes they were.
        assert all(r.byte_length > 0 and len(r.sha256) == 64 for r in shipped)
        stored = session.execute(
            text("select coalesce(sum(length(content)), 0) from store_document")
        ).scalar_one()
    assert stored == 0

    # And the document still comes back whole, from the package.
    listing = store_mod.listing(engine, "viacep")
    data, media = store_mod.document_bytes(engine, listing["id"])
    import hashlib

    with session_scope(engine) as session:
        [row] = [r for r in session.execute(select(StoreDocument)).scalars()
                 if r.uri == "bundled:viacep.yaml"]
        assert hashlib.sha256(data).hexdigest() == row.sha256
        assert len(data) == row.byte_length
    assert media == "application/yaml"


def test_every_shipped_document_says_whose_it_is_and_still_matches_that_record():
    """Provenance is a fact about a file, so it is checked against the file.

    Two claims live in `spec_provenance.json`: whose the document is, and the
    sha256 it had when that was decided. The second is what makes the first
    hold up -- a verbatim copy that quietly stopped being verbatim is exactly
    the failure the record exists to catch, and it is invisible without a
    digest to compare against.
    """
    import hashlib

    from lab.store import bundled as bundled_mod

    shipped = bundled_mod.bundled_specs()
    assert len(shipped) >= 51

    kinds: dict[str, int] = {}
    for path in shipped:
        record = bundled_mod.provenance(f"{bundled_mod.PREFIX}{path.name}")
        origin = record["origin"]
        kinds[origin] = kinds.get(origin, 0) + 1
        assert record.get("sha256") == hashlib.sha256(path.read_bytes()).hexdigest(), (
            f"{path.name}: the file has changed since its provenance was recorded"
        )
        if origin == bundled_mod.PROVIDER:
            # A copy has to say where it was copied from, or it is not a copy
            # anybody can check -- it is just a file with a good reputation.
            assert record.get("url", "").startswith("http"), path.name
            assert record.get("fetched"), path.name

    assert kinds == {bundled_mod.PROVIDER: 46, bundled_mod.MAINTAINERS: 5}


def test_the_note_on_a_prepared_listing_says_whose_document_it_was():
    """Different sentences for the provider's document and the maintainers'.

    An approver is vouching for whose word the cells are, so the two cannot
    read alike. The provider's copy names the URL it came from; the
    maintainers' says outright that it is not the provider's.
    """
    from lab.store import bundled as bundled_mod

    theirs = prepare_mod.bundled_discovery("bundled:gitlab-api.json")
    assert "the provider's own document" in theirs.note
    assert "shipped verbatim" in theirs.note
    assert bundled_mod.provenance("bundled:gitlab-api.json")["url"] in theirs.note

    ours = prepare_mod.bundled_discovery("bundled:viacep.yaml")
    assert "written by hand" in ours.note
    assert "not the provider's own document" in ours.note


def test_a_document_with_no_provenance_record_is_taken_to_be_the_maintainers():
    """The unrecorded case claims less, not more.

    Adding a file and forgetting the record is a mistake somebody will make.
    It must not turn into the Store telling an approver that a document is the
    provider's own when nobody wrote that down.
    """
    from lab.store import bundled as bundled_mod

    assert bundled_mod.provenance("bundled:nothing-ships-this.json") == {
        "origin": bundled_mod.MAINTAINERS
    }


def test_every_shipped_document_reads_without_a_network():
    """The point of shipping one: a row is documented at seed time, not later.

    Forty-six of the verified catalog's sixty-three rows carry the provider's
    own document in this package, so seeding reads them off disk. The other
    seventeen name a URL because the document is too large to ship — Microsoft
    Graph alone is 33 MB — and `bench store prepare --named` fetches those.
    """
    from lab.store.catalog import bundled_catalogs, load_catalog

    [path] = [p for p in bundled_catalogs() if p.stem == "2026-09-verified-openapi"]
    catalog = load_catalog(path)
    shipped = [e for e in catalog.entries if (e.spec_url or "").startswith("bundled:")]
    assert len(shipped) == 46

    for entry in shipped:
        discovery = prepare_mod.bundled_discovery(entry.spec_url)
        assert discovery.status == "found", f"{entry.key}: {discovery.note}"
        assert discovery.facts is not None
        assert (discovery.facts.operations or 0) >= 1, entry.key

    # A row whose document declares no servers still needs a base URL before it
    # can be built, and the catalog carries one read from the provider's
    # documentation. Every row has a URL, so no build starts without a host.
    assert all(e.url for e in catalog.entries)


# ---------------------------------------------------------------------------
# Built by hand from the queue, pre-filled
# ---------------------------------------------------------------------------


def test_the_form_starts_from_what_the_queue_knows_and_never_from_a_base_url(
    client: TestClient, doors: Path
):
    starting = client.get(f"/api/store/{TYPED}/build").json()
    assert starting["api_id"] == "typed_test" and starting["name"] == "Typed Test API"
    assert starting["provider"] == "Typed Test"
    assert starting["documentation_url"] == TYPED_DOCS and starting["url"] == TYPED_SITE
    assert starting["base_url"] is None
    auth = starting["auth"]
    assert auth["mode"] == "api_key_header" and auth["listing_says"] == "API key"
    assert auth["secret_ref"] == "typed_test/api-key" and auth["required"] is False
    assert auth["basis"] is None and auth["basis_words"] == "the catalog's own word"
    assert "not where it travels" in auth["note"]
    assert TYPED in starting["notes"] and "Europe" in starting["notes"]

    # What the listing's word becomes, and what it cannot.
    assert build_mod.auth_prefill("oauth2", "x", basis="heuristic")["mode"] == "none"
    assert "cannot attach" in build_mod.auth_prefill("oauth2", "x", basis="heuristic")["note"]
    assert build_mod.auth_prefill("bearer", "x", basis=None)["secret_ref"] == "x/token"
    assert build_mod.auth_prefill(None, "x", basis=None)["mode"] == "none"
    assert build_mod.auth_prefill("api_key_query", "x", basis="documented")["mode"] == "api_key_query"

    # Already built: nothing to start from.
    refused = client.get("/api/store/demo/build")
    assert refused.status_code == 400 or refused.status_code == 404


def test_building_by_hand_from_the_queue_vouches_for_it_and_offers_it(
    client: TestClient, corpus: Path, doors: Path
):
    row = client.post(f"/api/store/{TYPED}/build", json={
        "base_url": "https://api.typed.invalid/v2",
        "allowed_hosts": ["api.typed.invalid"],
        "approved_hosts": True,
        "endpoints": [
            {"method": "GET", "path": "/rates", "summary": "Every rate"},
            {"method": "get", "path": "/rates/{code}"},
        ],
        "note": "typed in from the documentation",
    })
    assert row.status_code == 200, row.text
    row = row.json()
    assert row["kind"] == "corpus" and row["api_id"] == "typed_test"
    assert row["ready"] and row["offered"] and row["endpoint_count"] == 2
    assert row["standing"] == "published" and row["review_note"] == "typed in from the documentation"
    # The catalog's columns travel; the basis says an operator described it.
    assert row["region"] == "Europe" and row["category"] == "Finance"
    assert row["basis"] == "operator"
    assert [e["endpoint_id"] for e in row["created"]["endpoints"]] == [
        "get__rates", "get__rates_code",
    ]

    stored = _stored_api(corpus, "typed_test").spec
    assert stored["base_url"] == "https://api.typed.invalid/v2"
    assert stored["allowed_hosts"] == ["api.typed.invalid"]
    assert stored["sources"] == []  # nothing was acquired, and the file says so
    assert stored["auth"]["mode"] == "api_key_header"
    assert stored["auth"]["secret_ref"] == "typed_test/api-key"
    assert stored["documentation_url"] == TYPED_DOCS
    assert TYPED in stored["notes"]
    endpoint = _stored_api(corpus, "typed_test").endpoints["get__rates"]
    assert endpoint["source"]["kind"] == "manual"
    assert endpoint["operation"]["summary"] == "Every rate"
    standing = yaml.safe_load((corpus / "library" / "typed_test.yaml").read_text("utf-8"))
    assert standing["state"] == "published"

    ready = client.get("/api/store", params={"state": "ready"}).json()
    assert _keys(ready["listings"]) == [TYPED]
    assert TYPED not in _keys(client.get("/api/library/review").json()["rows"])
    facets = {f["value"]: f["count"] for f in ready["facets"]["basis"]}
    assert facets["operator"] == 1


def test_building_without_an_endpoint_waits_in_the_queue_as_needs_endpoints(
    client: TestClient, doors: Path
):
    row = client.post(f"/api/store/{TYPED}/build", json={
        "base_url": "https://api.typed.invalid", "approved_hosts": True,
        "allowed_hosts": ["api.typed.invalid"], "auth_mode": "none",
    }).json()
    assert row["kind"] == "corpus" and row["api_id"] == "typed_test"
    assert row["ready"] is False and row["offered"] is False
    assert row["queue"] == "needs endpoints" and row["standing"] == "published"
    assert client.get("/api/store", params={"state": "ready"}).json()["matched"] == 0
    queue = client.get("/api/library/review").json()["rows"]
    waiting = next(r for r in queue if r["api_id"] == "typed_test")
    assert waiting["queue"] == "needs endpoints"
    # The one typed override held: none, not the listing's API key.
    assert waiting["auth_mode"] == "none"


def test_a_slip_in_the_endpoints_writes_nothing(client: TestClient, corpus: Path, doors: Path):
    refused = client.post(f"/api/store/{TYPED}/build", json={
        "base_url": "https://api.typed.invalid", "approved_hosts": True,
        "allowed_hosts": ["api.typed.invalid"],
        "endpoints": [{"method": "GET", "path": "/ok"}, {"method": "GET", "path": "no-slash"}],
    })
    assert refused.status_code == 400 and "start with '/'" in refused.json()["error"]
    twice = client.post(f"/api/store/{TYPED}/build", json={
        "base_url": "https://api.typed.invalid", "approved_hosts": True,
        "allowed_hosts": ["api.typed.invalid"],
        "endpoints": [{"method": "GET", "path": "/a/b"}, {"method": "GET", "path": "/a_b"}],
    })
    assert twice.status_code == 400 and "same definition" in twice.json()["error"]
    unapproved = client.post(f"/api/store/{TYPED}/build", json={
        "base_url": "https://api.typed.invalid", "allowed_hosts": ["api.typed.invalid"],
    })
    assert unapproved.status_code == 400 and "not been approved" in unapproved.json()["error"]
    assert not (corpus / "corpus" / "typed_test").exists()
    assert client.get(f"/api/store/{TYPED}").json()["kind"] == "catalog"


def test_building_from_the_queue_is_the_owners_act(client: TestClient, corpus: Path, doors: Path):
    assert capability_for("POST", "/api/store/x/build") is P.CURATE_STORE
    assert capability_for("GET", "/api/store/x/build") is Capability.READ
    _sign_up(client, "ada@example.com")  # the first account: a workspace admin, not the owner
    _sign_in(client, "ada@example.com")
    assert client.get(f"/api/store/{TYPED}/build").status_code == 200
    refused = client.post(f"/api/store/{TYPED}/build", json={
        "base_url": "https://api.typed.invalid", "approved_hosts": True,
        "allowed_hosts": ["api.typed.invalid"],
    })
    assert refused.status_code == 403 and "application owner" in refused.json()["detail"]
    assert not (corpus / "corpus" / "typed_test").exists()


def test_bench_store_build_from_a_shell(corpus: Path, doors: Path):
    runner = CliRunner()
    built = runner.invoke(cli, [
        "store", "build", TYPED, "--base-url", "https://api.typed.invalid/v2",
        "-e", "GET /rates every rate", "-e", "GET /rates/{code}",
        "--auth", "none", "--note", "from a shell", "--root", str(corpus),
    ])
    assert built.exit_code == 0, built.output
    assert "Typed Test API is built as typed_test" in built.output
    assert "+ GET /rates  (get__rates)" in built.output
    assert "on the shelf" in built.output
    stored = _stored_api(corpus, "typed_test").spec
    assert stored["allowed_hosts"] == ["api.typed.invalid"]  # the base URL's, by default
    assert stored["auth"]["mode"] == "none"

    again = runner.invoke(cli, [
        "store", "build", TYPED, "--base-url", "https://api.typed.invalid", "--root", str(corpus),
    ])
    assert again.exit_code == 1 and "already built" in again.output


def test_the_manual_screen_records_the_documentation_url(client: TestClient, corpus: Path):
    created = client.post("/api/apis/manual", json={
        "api_id": "by_hand", "name": "By Hand", "base_url": "https://by.hand.invalid",
        "allowed_hosts": ["by.hand.invalid"], "approved_hosts": True,
        "documentation_url": "https://by.hand.invalid/docs",
    })
    assert created.status_code == 200, created.text
    stored = _stored_api(corpus, "by_hand").spec
    assert stored["documentation_url"] == "https://by.hand.invalid/docs"
