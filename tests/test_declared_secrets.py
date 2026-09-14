"""Declaring a credential reference, and browsing the store it points at.

Two new abilities on the secrets screen, and both are one step away from the
thing Forge API must never do. So every test here is about the step *not*
taken:

- **declaring** writes a name for where a credential lives. There is no field on
  the model or on the route a value could occupy, and a request that invents one
  is refused rather than accepted-and-ignored -- a 200 for ``{"value": …}`` would
  leave somebody believing the workbench now holds their password;
- **browsing** asks a store what it holds. Each provider implements it on that
  product's own *list* call, none of which returns secret material, and a
  :class:`VaultEntry` has nowhere to put a value even if one arrived.

The third theme is the one the whole package exists for: a store that could not
be asked must never look like a store that is empty. That is asserted here for
listing exactly as ``tests/test_secrets.py`` asserts it for a single reference.
"""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml
from fastapi.testclient import TestClient

from lab.db.records import Records
from lab.runtime.secrets import SecretRef, SecretStatus, SecretUnavailable, vaults
from lab.runtime.secrets.registry import (
    build_provider,
    known_providers,
    register_provider,
    unregister_provider,
)
from lab.secrets import SecretCatalogError, browse, provider_catalog
from lab.secrets.model import DeclaredSecret
from lab.secrets.registry import (
    SecretRegistryError,
    adopt_files,
    create_secret,
    dump_secret,
    load_secret,
    load_secrets,
    secrets_dir,
)
from lab.workbench.app import create_app

BASE = "https://api.demo.invalid"

API_YAML = {
    "id": "demo",
    "provider": "Demo",
    "name": "Demo API",
    "tier": "A",
    "base_url": BASE,
    "allowed_hosts": ["api.demo.invalid"],
    "auth": {"mode": "bearer", "secret_ref": "demo/api-key", "required": True},
    "budget": {"max_requests": 5, "min_interval_seconds": 0.0},
}

ENDPOINT = {
    "id": "get__things",
    "operation": {"method": "GET", "path": "/things", "server": BASE},
    "parameters": [],
    "responses": [{"status": "200", "media_types": ["application/json"]}],
    "declared": {"pagination": {"value": "page_number", "basis": "documented"}},
    "runtime": {},
}

SOAP_ENDPOINT = {
    "id": "post__envelope",
    "operation": {"method": "POST", "path": "/envelope", "server": BASE},
    "parameters": [],
    "responses": [{"status": "200", "media_types": ["application/soap+xml"]}],
    "declared": {},
    "runtime": {"headers": {"SOAPAction": "GetRentRoll"}, "accept": "text/xml"},
}


@pytest.fixture
def corpus(root: Path) -> Path:
    target = root / "corpus" / "demo"
    (target / "endpoints").mkdir(parents=True, exist_ok=True)
    (target / "api.yaml").write_text(yaml.safe_dump(API_YAML), encoding="utf-8")
    for definition in (ENDPOINT, SOAP_ENDPOINT):
        (target / "endpoints" / f"{definition['id']}.yaml").write_text(
            yaml.safe_dump(definition), encoding="utf-8"
        )
    return root


@pytest.fixture
def client(corpus: Path) -> TestClient:
    return TestClient(create_app(corpus))


# ---------------------------------------------------------------------------
# A declaration is a reference
# ---------------------------------------------------------------------------


def test_a_declaration_holds_a_reference_and_has_nowhere_to_put_a_value(root: Path):
    """Structural, not conventional. ``extra="forbid"`` is the whole guarantee."""
    with pytest.raises(Exception) as exc:
        DeclaredSecret(id="x", name="X", ref="env:X", value="hunter2")
    assert "value" in str(exc.value)


def test_the_route_refuses_a_value_rather_than_ignoring_one(client: TestClient):
    """A 200 here would be the worst possible answer.

    FastAPI's default is to drop an unknown field, which for an evolving API is
    right and for this one is not: the client would be told the declaration
    succeeded, and whoever wrote it would believe Forge API is now holding
    their credential.
    """
    response = client.post(
        "/api/secrets",
        json={"name": "Sneaky", "ref": "env:X", "value": "hunter2"},
    )
    assert response.status_code == 422
    assert "extra_forbidden" in response.text
    assert client.get("/api/secrets").json()["declared"] == []


def test_a_declaration_names_a_provider_this_build_implements(client: TestClient):
    refused = client.post("/api/secrets", json={"name": "Typo", "ref": "azrue:thing"})
    assert refused.status_code in (400, 422)
    assert "azrue" in refused.text
    # And the message names what *is* implemented, so the typo is fixable from
    # the refusal rather than from the documentation.
    for provider in known_providers():
        assert provider in refused.text


def test_a_declaration_is_a_row_and_its_export_is_committable(
    client: TestClient, corpus: Path
):
    client.post("/api/secrets", json={
        "name": "Yardi SOAP password", "ref": "aws:prod/lab/yardi#password",
        "tags": ["yardi"],
    })
    # A row, not a file (Proposal 0013 step 2) ...
    assert not secrets_dir(corpus).exists()
    stored = load_secret(Records.local(corpus), "yardi-soap-password")
    assert stored.ref == "aws:prod/lab/yardi#password"
    # ... and what an export of it would say answers the question somebody
    # opening that file has.
    text = dump_secret(stored)
    assert "NOT a credential" in text
    assert "EXPORT ONLY" in text
    exported = yaml.safe_load(text.split("\n\n", 1)[1])
    assert set(exported) == {
        "id", "name", "ref", "description", "tags", "notes",
        "created_at", "updated_at",
    }


def test_one_reference_is_one_credential(root: Path):
    """Two names for one reference would be two answers to where it comes from."""
    records = Records.local(root)
    create_secret(records, DeclaredSecret(id="a", name="First", ref="env:SHARED"))
    with pytest.raises(SecretRegistryError) as exc:
        create_secret(records, DeclaredSecret(id="b", name="Second", ref="env:SHARED"))
    assert "already declared" in str(exc.value)
    assert len(load_secrets(records).secrets) == 1


def test_a_duplicate_name_is_refused_rather_than_suffixed(root: Path):
    records = Records.local(root)
    create_secret(records, DeclaredSecret(id="a", name="Yardi", ref="env:ONE"))
    with pytest.raises(SecretRegistryError):
        create_secret(records, DeclaredSecret(id="b", name="Yardi", ref="env:TWO"))


def test_a_broken_file_is_named_at_adoption_rather_than_hiding_the_rest(root: Path):
    """The files a workspace had are taken in once; one that cannot be read is named."""
    secrets_dir(root).mkdir()
    (secrets_dir(root) / "good.yaml").write_text(
        dump_secret(DeclaredSecret(id="good", name="Good", ref="env:GOOD")), "utf-8")
    (secrets_dir(root) / "broken.yaml").write_text("id: broken\nref: ''\n", "utf-8")
    records = Records.local(root)
    report = adopt_files(records, root)
    assert report.adopted == 1
    assert any("broken.yaml" in e for e in report.errors)
    assert [s.id for s in load_secrets(records).secrets] == ["good"]


def test_declaring_a_reference_the_corpus_names_lands_on_its_row(
    client: TestClient, corpus: Path
):
    """One reference is one row, whichever came first.

    The mirror creates a `secret_ref` row for every reference an api.yaml
    names. Declaring that reference afterwards does not make a second row: the
    declaration lands on the one the corpus made, and undeclaring leaves it
    there for as long as the API still names it.
    """
    from sqlalchemy import func, select

    from lab.db.models import SecretRef
    from lab.db.sync import sync_workspace

    records = Records.local(corpus)
    sync_workspace(corpus, records.engine)  # the api.yaml names demo/api-key
    with records.session() as session:
        before = session.execute(
            select(func.count()).select_from(SecretRef)).scalar_one()

    assert client.post("/api/secrets", json={
        "name": "Demo key", "ref": "demo/api-key"}).status_code == 200
    with records.session() as session:
        assert session.execute(
            select(func.count()).select_from(SecretRef)).scalar_one() == before
        row = session.execute(
            select(SecretRef).filter_by(reference="demo/api-key")).scalar_one()
        assert row.secret_key == "demo-key"

    assert client.delete("/api/secrets/demo-key").status_code == 200
    with records.session() as session:
        row = session.execute(
            select(SecretRef).filter_by(reference="demo/api-key")).scalar_one()
        assert row.secret_key is None  # merely seen again; the API still names it


# ---------------------------------------------------------------------------
# The inventory
# ---------------------------------------------------------------------------


def test_a_declared_reference_joins_the_inventory_with_its_state(
    client: TestClient, monkeypatch
):
    monkeypatch.setenv("STANDALONE", "a-long-enough-value")
    client.post("/api/secrets", json={"name": "Standalone", "ref": "env:STANDALONE"})
    body = client.get("/api/secrets").json()

    row = next(r for r in body["secrets"] if r["ref"] == "env:STANDALONE")
    assert row["status"] == str(SecretStatus.PRESENT)
    assert {"kind": "declared", "name": "Standalone"} in row["used_by"]
    # And the value is nowhere in the payload, as for every other surface.
    assert "a-long-enough-value" not in client.get("/api/secrets").text


def test_undeclaring_removes_the_note_and_nothing_else(
    client: TestClient, corpus: Path, monkeypatch
):
    """The corpus still names ``demo/api-key``; the declaration was only a label."""
    monkeypatch.setenv("DEMO_API_KEY", "a-long-enough-value")
    client.post("/api/secrets", json={"name": "Demo key", "ref": "demo/api-key"})
    assert client.delete("/api/secrets/demo-key").status_code == 200

    body = client.get("/api/secrets").json()
    assert body["declared"] == []
    row = next(r for r in body["secrets"] if r["ref"] == "demo/api-key")
    assert row["status"] == str(SecretStatus.PRESENT)
    assert [u["kind"] for u in row["used_by"]] == ["api"]


def test_an_id_from_a_url_cannot_escape_the_secrets_directory(client: TestClient):
    assert client.delete("/api/secrets/..%2F..%2Fapi").status_code in (400, 404)


# ---------------------------------------------------------------------------
# Browsing a store: names, never values
# ---------------------------------------------------------------------------


class FakeVault(vaults._Vault):
    """A store with two secrets in it, and no way to return either value."""

    id = "fake"
    label = "Fake vault"
    package = "nothing"
    scope_label = "prefix"

    def entries(self, scope: str = "") -> list[vaults.VaultEntry]:
        rows = [
            vaults.VaultEntry(name="prod/one", ref="fake:prod/one", detail="first"),
            vaults.VaultEntry(name="dev/two", ref="fake:dev/two"),
        ]
        return [e for e in rows if e.name.startswith(scope)]


@pytest.fixture
def fake_vault():
    register_provider("fake", FakeVault)
    yield
    unregister_provider("fake")


def test_browsing_returns_references_ready_to_declare(fake_vault):
    result = browse("fake")
    assert [e.ref for e in result.entries] == ["fake:prod/one", "fake:dev/two"]
    # A `VaultEntry` has four fields and none of them is a value. Asserted on the
    # serialised form, because that is what reaches the browser.
    assert set(result.entries[0].to_json()) == {"name", "ref", "detail", "updated_at"}


def test_a_scope_narrows_what_comes_back(fake_vault):
    assert [e.name for e in browse("fake", "prod/").entries] == ["prod/one"]


def test_a_store_that_could_not_be_asked_is_an_error_never_an_empty_list(fake_vault):
    """The distinction the tri-state draws, applied to listing.

    An empty list means "this store holds nothing", and sends somebody to create
    a secret. A vault that timed out has said nothing at all, and rendering that
    as emptiness is how a duplicate credential gets created beside the one that
    was already there.
    """
    unregister_provider("fake")

    class Unreachable(FakeVault):
        def entries(self, scope: str = ""):
            raise SecretUnavailable("vault unreachable")

    register_provider("fake", Unreachable)
    with pytest.raises(SecretCatalogError) as exc:
        browse("fake")
    assert "unreachable" in str(exc.value)


def test_a_provider_defect_is_also_could_not_ask(fake_vault):
    unregister_provider("fake")

    class Broken(FakeVault):
        def entries(self, scope: str = ""):
            raise ZeroDivisionError("boom")

    register_provider("fake", Broken)
    with pytest.raises(SecretCatalogError) as exc:
        browse("fake")
    assert "failed to list" in str(exc.value)


def test_the_environment_is_not_a_catalogue():
    """Refused with a reason rather than silently returning nothing.

    The names in ``os.environ`` are not secrets, but they are also not this
    workspace's credentials -- they are whatever this machine happens to hold --
    and listing them would answer a question nobody asked with data nobody chose
    to share.
    """
    with pytest.raises(SecretCatalogError) as exc:
        browse("env")
    assert "not a catalogue" in str(exc.value)


@pytest.mark.parametrize("provider_id", ["azure", "gcp"])
def test_a_store_with_no_ambient_default_refuses_to_guess(provider_id: str):
    """Azure has no "current vault" and GCP no "current project"."""
    with pytest.raises(SecretCatalogError) as exc:
        browse(provider_id)
    assert "cannot be listed without" in str(exc.value)
    assert "Nothing was contacted" in str(exc.value)


def test_a_missing_sdk_says_which_package_and_claims_nothing_else():
    provider = vaults.AWSSecretsManagerProvider()
    provider._client = lambda: (_ for _ in ()).throw(vaults._SDKMissing("boto3"))
    with pytest.raises(SecretUnavailable) as exc:
        provider.entries()
    assert "pip install boto3" in str(exc.value)
    assert "Nothing is known" in str(exc.value)


def test_the_provider_table_is_built_from_the_registry():
    """No hand-written list. A store added to the registry appears by itself."""
    assert [p["id"] for p in provider_catalog()] == known_providers()
    aws = next(p for p in provider_catalog() if p["id"] == "aws")
    assert aws["browsable"] is True
    env = next(p for p in provider_catalog() if p["id"] == "env")
    assert env["browsable"] is False and env["detail"]


def test_browsing_is_reachable_over_http_and_reports_a_refusal_readably(
    client: TestClient
):
    response = client.get("/api/secrets/browse", params={"provider": "env"})
    assert response.status_code == 400
    assert "not a catalogue" in response.json()["error"]
    # And "browse" is not read as a declared-secret id.
    assert client.get("/api/secrets/browse", params={"provider": "nope"}).status_code == 400


# ---------------------------------------------------------------------------
# Snowflake: a store that can confirm existence and never hand over a value
# ---------------------------------------------------------------------------


def _snowflake_with(rows):
    provider = vaults.SnowflakeSecretsProvider()
    provider._show = lambda where: rows
    return provider


def test_snowflake_is_implemented_and_says_so():
    assert "snowflake" in known_providers()
    assert build_provider("snowflake") is not None


def test_a_snowflake_secret_that_exists_is_never_reported_as_present():
    """``present`` means "a request will carry this credential". None ever will.

    Snowflake returns a secret's value only to a UDF or procedure handler granted
    it through an external access integration -- there is no client-side read. So
    the honest answer is ``unresolved`` with the reason, and reporting it as
    available would send an operator away believing a run is authenticated.
    """
    provider = _snowflake_with([{"name": "OCM_API_KEY", "secret_type": "GENERIC_STRING"}])
    state = provider.status(SecretRef.parse("snowflake:LAB.PUBLIC.OCM_API_KEY"))
    assert state.status is SecretStatus.UNRESOLVED
    assert state.status is not SecretStatus.PRESENT
    assert "external access integration" in state.detail


def test_a_snowflake_secret_that_is_not_there_is_absent():
    """The one case that is genuinely absent: the account answered."""
    state = _snowflake_with([{"name": "SOMETHING_ELSE"}]).status(
        SecretRef.parse("snowflake:LAB.PUBLIC.OCM_API_KEY")
    )
    assert state.status is SecretStatus.ABSENT


def test_resolving_a_snowflake_reference_always_refuses():
    with pytest.raises(SecretUnavailable) as exc:
        vaults.SnowflakeSecretsProvider().resolve(
            SecretRef.parse("snowflake:LAB.PUBLIC.OCM_API_KEY")
        )
    assert "never returns a secret's value" in str(exc.value)
    assert "Nothing was sent" in str(exc.value)


@pytest.mark.parametrize("path", ["LAB.PUBLIC", "LAB.PUBLIC.KEY.EXTRA", "LAB.PUB LIC.K"])
def test_a_snowflake_reference_is_three_plain_identifiers(path: str):
    """Refused rather than quoted: this is interpolated into ``SHOW SECRETS IN``."""
    with pytest.raises(SecretUnavailable):
        vaults.SnowflakeSecretsProvider().resolve(SecretRef.parse(f"snowflake:{path}"))


def test_snowflake_listing_names_the_fully_qualified_reference():
    provider = _snowflake_with([
        {"name": "OCM_API_KEY", "database_name": "LAB", "schema_name": "PUBLIC",
         "secret_type": "GENERIC_STRING", "comment": "for the OCM run"},
    ])
    entry = provider.entries("LAB.PUBLIC")[0]
    assert entry.ref == "snowflake:LAB.PUBLIC.OCM_API_KEY"
    assert "GENERIC_STRING" in entry.detail


def test_snowflake_without_configuration_says_nothing_was_contacted(monkeypatch):
    for variable in vaults.SNOWFLAKE_ENV.values():
        monkeypatch.delenv(variable, raising=False)
    state = vaults.SnowflakeSecretsProvider().status(
        SecretRef.parse("snowflake:LAB.PUBLIC.OCM_API_KEY")
    )
    assert state.status is SecretStatus.UNRESOLVED
    assert "SNOWFLAKE_ACCOUNT" in state.detail


# ---------------------------------------------------------------------------
# The home screen, and the two lists it summarises
# ---------------------------------------------------------------------------


def test_home_counts_what_exists_and_reports_what_is_wrong(client: TestClient):
    client.post("/api/projects", json={"name": "Rent roll"})
    client.post("/api/projects/rent-roll/apis", json={"api_id": "demo"})

    home = client.get("/api/home").json()
    assert home["counts"] == {
        "projects": 1, "apis": 1, "endpoints": 2, "runs": 0, "syncs": 0,
        "connections": 0, "destinations": 0, "secrets": 1,
        "declared_secrets": 0,
    }
    # `demo/api-key` is not in the environment, which is a real blocker and the
    # kind of thing that is otherwise invisible until a run fails.
    blocked = [a for a in home["attention"] if a["severity"] == "blocked"]
    assert any("demo/api-key" in a["title"] for a in blocked)
    assert blocked[0]["view"] == "secrets"


def test_home_puts_what_blocks_a_run_first(client: TestClient):
    client.post("/api/destinations", json={"name": "Warehouse", "type": "snowflake"})
    severities = [a["severity"] for a in client.get("/api/home").json()["attention"]]
    assert severities == sorted(severities, key=lambda s: s != "blocked")


def test_home_never_carries_a_credential(client: TestClient, monkeypatch):
    monkeypatch.setenv("DEMO_API_KEY", "a-long-enough-value")
    assert "a-long-enough-value" not in client.get("/api/home").text


def test_a_project_row_names_the_apis_it_holds(client: TestClient, corpus: Path):
    client.post("/api/projects", json={"name": "Rent roll"})
    client.post("/api/projects/rent-roll/apis", json={"api_id": "demo"})

    # A membership whose API has since left the corpus. Written through the
    # registry rather than posted, because adding one is refused at the
    # boundary — which is exactly why the dangling case has to be constructed.
    from lab.db.records import Records
    from lab.projects import registry as projects_mod

    records = Records.local(corpus)
    projects_mod.save_project(
        records, projects_mod.load_project(records, "rent-roll").with_member("gone")
    )

    row = client.get("/api/projects").json()["projects"][0]
    assert row["api_count"] == 2
    assert [a["name"] for a in row["apis"]] == ["Demo API", "gone"]
    # A dangling reference is a rendered state, not a name quietly dropped --
    # and so is a membership of a keyed API that has no connection yet
    # (0019 §3.5): `demo` declares a bearer token, and where it goes is on
    # the connection somebody still has to add.
    assert [a["state"] for a in row["apis"]] == ["no_connection", "missing"]
    assert row["created_at"] and row["updated_at"]


def test_an_api_row_says_how_the_api_is_actually_called(client: TestClient):
    api = client.get("/api/apis").json()["apis"][0]
    shape = api["shape"]
    assert {p["name"]: p["count"] for p in shape["protocols"]} == {
        "rest_get": 1, "soap": 1,
    }
    # An endpoint whose definition declares no pagination is not an endpoint
    # without pagination.
    assert {p["name"]: p["count"] for p in shape["pagination"]} == {
        "page_number": 1, "unknown": 1,
    }
    assert {p["name"] for p in shape["response_formats"]} == {"json", "xml"}
