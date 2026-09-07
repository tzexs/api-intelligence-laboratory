"""Authentication profiles belong to the workspace, not to a project.

Phase 2 put them under ``projects/<id>/profiles/``. That was wrong in a way that
only shows up with two projects: the same corporate key became two files, and
correcting the one you were looking at left the other stale.

The claim under test is therefore not "profiles exist" but **profiles are one
thing seen from several places**. :func:`test_one_profile_serves_several_projects`
is the whole phase in a single assertion.
"""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml
from fastapi.testclient import TestClient

from lab.connections import Connection, create_connection, load_connections
from lab.db.records import Records
from lab.profiles import AuthProfile, ProfileError
from lab.profiles import registry as profiles
from lab.workbench.app import create_app


def _stored_request(corpus: Path, project_id: str, request_id: str) -> dict:
    """What the saved-request row says, read through the export a person would diff."""
    from lab.db.records import Records
    from lab.projects import registry as projects_mod

    request = projects_mod.load_request(Records.local(corpus), project_id, request_id)
    return yaml.safe_load(projects_mod.dump_request(request).split("\n\n", 1)[1])

BASE = "https://api.demo.invalid"

API_YAML = {
    "id": "demo", "provider": "D", "name": "Demo", "tier": "B",
    "base_url": BASE, "allowed_hosts": ["api.demo.invalid"],
    "auth": {"mode": "none", "required": False},
    "budget": {"max_requests": 5, "min_interval_seconds": 0.0},
}

ENDPOINT = {
    "id": "get__things",
    "operation": {"method": "GET", "path": "/things", "server": BASE},
    "parameters": [], "responses": [], "declared": {}, "runtime": {},
    "security": [{
        "alternatives": [{"schemes": [
            {"id": "k", "type": "apiKey", "location": "header",
             "parameter": "X-API-Key", "support": "supported"}]}],
        "basis": "spec",
    }],
}


@pytest.fixture
def corpus(root: Path) -> Path:
    target = root / "corpus" / "demo"
    (target / "endpoints").mkdir(parents=True)
    (target / "api.yaml").write_text(yaml.safe_dump(API_YAML), encoding="utf-8")
    (target / "endpoints" / "get__things.yaml").write_text(
        yaml.safe_dump(ENDPOINT), encoding="utf-8")
    return root


@pytest.fixture
def client(corpus: Path) -> TestClient:
    return TestClient(create_app(corpus))


def _profile(client: TestClient, **fields):
    return client.post("/api/profiles", json={
        "name": "Company Key", "type": "api_key_header",
        "parameter": "X-API-Key", "secret_ref": "env:COMPANY_KEY", **fields})


# ---------------------------------------------------------------------------
# Ownership
# ---------------------------------------------------------------------------


def test_a_profile_exists_without_any_project(client: TestClient, corpus: Path):
    """No project is created, and none is needed."""
    created = _profile(client).json()
    assert created["id"] == "company-key"
    assert stored_profiles(corpus)[0].id == "company-key"
    assert not (corpus / "profiles").exists()  # a row, not a file (Proposal 0013)
    assert not (corpus / "projects").exists()


def test_profiles_are_listed_without_naming_a_project(client: TestClient):
    _profile(client)
    _profile(client, name="Other Key", parameter="X-Other")
    listed = client.get("/api/profiles").json()["profiles"]
    assert sorted(p["id"] for p in listed) == ["company-key", "other-key"]


def test_a_profile_carries_no_project(client: TestClient, corpus: Path):
    """Not merely unset — the field does not exist, in the file or the view."""
    created = _profile(client).json()
    assert "project_id" not in created
    raw = stored_profiles(corpus)[0].model_dump()
    assert "project_id" not in raw
    assert "project" not in raw


def test_one_profile_serves_several_projects(client: TestClient, corpus: Path):
    """The phase, in one assertion.

    Two projects, two saved requests, one profile. Under the old ownership this
    was two files that could drift; here, editing the profile is visible from
    both, because there is only one of it.
    """
    _profile(client)
    for name in ("Alpha", "Beta"):
        pid = name.lower()
        client.post("/api/projects", json={"name": name})
        client.post(f"/api/projects/{pid}/apis", json={"api_id": "demo"})
        client.post(f"/api/projects/{pid}/requests", json={
            "name": "Things", "api_id": "demo", "endpoint_id": "get__things",
            "request": {"auth_profile": "company-key"}})

    assert len(stored_profiles(corpus)) == 1
    for pid in ("alpha", "beta"):
        saved = client.get(f"/api/projects/{pid}").json()["saved_requests"][0]
        assert saved["auth_profile_id"] == "company-key"
        assert saved["state"] == "ok"

    # One edit, seen from both.
    client.put("/api/profiles/company-key", json={
        "name": "Company Key", "type": "api_key_header", "parameter": "X-Renamed"})
    assert client.get("/api/profiles/company-key").json()["parameter"] == "X-Renamed"
    assert len(stored_profiles(corpus)) == 1


def test_deleting_a_project_leaves_the_profile_alone(client: TestClient, corpus: Path):
    _profile(client)
    client.post("/api/projects", json={"name": "Alpha"})
    client.delete("/api/projects/alpha/apis/demo")
    assert [p.id for p in stored_profiles(corpus)] == ["company-key"]


def test_usage_spans_the_workspace_not_one_project(client: TestClient, corpus: Path):
    """A workspace-level profile is not scoped to an investigation.

    Reporting its reach as one project's members would understate what it is
    for -- and would depend on which project you happened to open it from.
    """
    _profile(client)
    usage = client.get("/api/profiles/company-key").json()["used_by"]
    assert usage == {"endpoints": 1, "apis": 1}  # no project exists at all


# ---------------------------------------------------------------------------
# The saved request holds a reference and nothing else
# ---------------------------------------------------------------------------


def test_a_saved_request_persists_only_the_reference(client: TestClient, corpus: Path):
    _profile(client)
    client.post("/api/projects", json={"name": "Alpha"})
    client.post("/api/projects/alpha/apis", json={"api_id": "demo"})
    client.post("/api/projects/alpha/requests", json={
        "name": "Things", "api_id": "demo", "endpoint_id": "get__things",
        "request": {"auth_profile": "company-key"}})

    raw = _stored_request(corpus, "alpha", "things")
    assert raw["auth_profile_id"] == "company-key"
    # The configuration behind that reference is not copied. Any of these
    # appearing would be a second answer to how this request authenticates.
    for leaked in ("secret_ref", "parameter", "type", "scheme", "scopes",
                   "secret", "token", "password"):
        assert leaked not in raw


def test_a_saved_request_cannot_declare_authentication_configuration():
    """Structural: there is no field for it, so no file can carry one."""
    from lab.projects.model import SavedRequest

    for field in ("secret_ref", "auth_type", "parameter", "secret"):
        with pytest.raises(ValueError, match=field):
            SavedRequest(**{"id": "x", "name": "x", "api_id": "a",
                            "endpoint_id": "e", field: "value"})


# ---------------------------------------------------------------------------
# The registry, directly
# ---------------------------------------------------------------------------


def test_the_registry_needs_no_project(root: Path):
    created = profiles.create_profile(
        Records.local(root), AuthProfile(id="pending", name="Company Key", type="none"))
    assert created.id == "company-key"
    assert profiles.load_profile(Records.local(root), "company-key").name == "Company Key"
    assert [p.id for p in profiles.load_profiles(Records.local(root)).profiles] == ["company-key"]

    profiles.delete_profile(Records.local(root), "company-key")
    assert profiles.load_profiles(Records.local(root)).profiles == ()


def test_an_unknown_profile_is_refused_readably(root: Path):
    with pytest.raises(ProfileError, match="nope"):
        profiles.load_profile(Records.local(root), "nope")


@pytest.mark.parametrize("bad", ["../escape", "a/b", "", "Not A Slug"])
def test_a_traversal_attempt_is_refused(root: Path, bad: str):
    with pytest.raises(ProfileError):
        profiles.load_profile(Records.local(root), bad)


def test_the_projects_package_no_longer_owns_profiles():
    """The ownership change is structural, not a convention to remember."""
    import lab.projects as projects_pkg
    import lab.projects.registry as registry_mod

    for name in ("AuthProfile", "load_profiles", "create_profile", "PROFILES_DIRNAME"):
        assert not hasattr(projects_pkg, name), f"lab.projects still exports {name}"
        assert not hasattr(registry_mod, name), f"lab.projects.registry still has {name}"


def test_there_is_exactly_one_authentication_profile_model():
    """No SourceAuthProfile, no DestinationAuthProfile. One type, reused."""
    from lab.profiles.model import AuthProfile as Canonical
    from lab.workbench import service

    assert service.AuthProfile is Canonical
    assert "auth_profile_id" not in Connection.model_fields


# ---------------------------------------------------------------------------
# Identity: one id, one profile, and no way back to two
# ---------------------------------------------------------------------------


def test_a_profile_id_cannot_be_taken_twice(client: TestClient, corpus: Path):
    """Refused, not suffixed.

    The repository already has both conventions: a saved request suffixes,
    because two questions with one name are ordinary; a project and an API
    refuse. A profile belongs with the second and more strongly — its value is
    being *one* configuration several requests resolve to, and a silent
    ``…-2`` would hand somebody a second credential while they believed they
    were editing the first.
    """
    assert _profile(client).status_code == 200

    for same in ("Company Key", "company key", "COMPANY-KEY"):
        response = _profile(client, name=same)
        assert response.status_code == 400, f"{same!r} was accepted"
        assert "already exists" in response.json()["error"]

    assert [p.name for p in stored_profiles(corpus)] == ["Company Key"]


def test_a_rejected_creation_leaves_the_existing_profile_untouched(
    client: TestClient, corpus: Path
):
    _profile(client, parameter="X-Original")
    before = stored_profiles(corpus)

    _profile(client, parameter="X-Replacement", secret_ref="env:OTHER")
    assert stored_profiles(corpus) == before


def test_updating_a_profile_never_creates_a_second_one(
    client: TestClient, corpus: Path
):
    _profile(client)
    for parameter in ("X-One", "X-Two", "X-Three"):
        client.put("/api/profiles/company-key", json={
            "name": "Company Key", "type": "api_key_header", "parameter": parameter})

    assert len(stored_profiles(corpus)) == 1
    assert client.get("/api/profiles/company-key").json()["parameter"] == "X-Three"


def test_updating_a_profile_that_does_not_exist_is_refused_not_created(
    client: TestClient, corpus: Path
):
    """Update edits; it does not quietly become a create."""
    response = client.put("/api/profiles/nope", json={"name": "Nope", "type": "none"})
    assert response.status_code == 400
    assert stored_profiles(corpus) == ()


def test_lookup_by_id_is_unambiguous(client: TestClient, corpus: Path):
    """One id, one row, one profile — asserted from all three directions."""
    _profile(client)
    _profile(client, name="Other Key", parameter="X-Other")

    files = sorted(p.id for p in stored_profiles(corpus))
    assert files == ["company-key", "other-key"]

    listed = client.get("/api/profiles").json()["profiles"]
    assert len(listed) == len({p["id"] for p in listed})

    for profile_id in files:
        fetched = client.get(f"/api/profiles/{profile_id}").json()
        assert fetched["id"] == profile_id
        assert profiles.load_profile(Records.local(corpus), profile_id).id == profile_id


def test_a_deleted_profile_frees_its_id_but_only_after_deletion(
    client: TestClient, corpus: Path
):
    """Deletion is the only thing that releases an id, and it is explicit.

    Removing a *project* never does: profiles do not live in projects, so no
    project operation can make a workspace id available again.
    """
    _profile(client, parameter="X-First")
    assert _profile(client, parameter="X-Second").status_code == 400

    client.delete("/api/profiles/company-key")
    recreated = _profile(client, parameter="X-Second")
    assert recreated.status_code == 200
    assert recreated.json()["parameter"] == "X-Second"
    assert len(stored_profiles(corpus)) == 1


def stored_profiles(corpus: Path):
    """Every profile as it is stored, bypassing the service."""
    return profiles.load_profiles(Records.local(corpus)).profiles


# ---------------------------------------------------------------------------
# Destination preparation
# ---------------------------------------------------------------------------


def test_a_destination_names_its_own_credential_and_not_a_profile(root: Path):
    """The claim this phase *retired*.

    A destination used to reference the same AuthProfile a request does — one
    profile, either side of the pipeline. That was right while both sides were
    APIs and wrong once one side was a warehouse: a profile describes an
    authentication *scheme*, and a warehouse has none. It wants a user, which is
    connection metadata, and a password, which is a reference. So the reference
    lives on the connection and the profile is left to the APIs it was built for.
    """
    destination = create_connection(
        Records.local(root),
        Connection(id="pending", name="Warehouse", direction="destination",
                   type="snowflake",
                   config={"account": "ab12345", "user": "LOADER"},
                   secret_ref="env:COMPANY_KEY"))

    assert destination.secret_ref == "env:COMPANY_KEY"
    assert destination.direction == "destination"
    assert "auth_profile_id" not in Connection.model_fields


def test_a_destination_has_nowhere_to_put_a_credential_value():
    """``secret_ref`` is absent from this list: it is a reference, and it is now
    the connection's own field. What stays refused is every field a *value*
    could sit in."""
    for field in ("secret", "token", "password", "auth_profile_id"):
        with pytest.raises(ValueError, match=field):
            Connection(**{"id": "x", "name": "x", field: "hunter2"})


def test_an_unknown_destination_type_is_refused():
    """The closed set still refuses what this build cannot reach.

    ``snowflake`` was the example here until it became the first warehouse
    Forge API can actually contact; then ``databricks``, until it joined too.
    The examples move as the list grows, which is the point: it stays an honest
    answer to "what is supported?", and a type joins it when an integration
    needs it rather than in advance.
    """
    for absent in ("oracle", "teradata", "clickhouse", "s3"):
        with pytest.raises(ValueError, match="unknown connection type"):
            Connection(id="x", name="x", type=absent)


def test_snowflake_is_supported_and_its_config_keys_are_known():
    """The extension point, exercised. A typo is caught; a credential has nowhere to go."""
    warehouse = Connection(id="wh", name="Warehouse", type="snowflake",
                            config={"account": "ab12345", "user": "LOADER"})
    assert warehouse.missing_config == ()

    with pytest.raises(ValueError, match="unknown snowflake config key"):
        Connection(id="wh", name="W", type="snowflake",
                    config={"account": "a", "user": "u", "passwrod": "oops"})
    # Not even under a plausible name: config is metadata, credentials are not.
    with pytest.raises(ValueError, match="unknown snowflake config key"):
        Connection(id="wh", name="W", type="snowflake",
                    config={"account": "a", "user": "u", "password": "hunter2"})


def test_connections_are_rows_beside_profiles_not_inside_a_project(root: Path):
    """One registry for both directions, since there is one entity now.

    And it is the database's (Proposal 0013): creating a connection writes no
    file anywhere -- not beside the profiles, not under a project.
    """
    records = Records.local(root)
    create_connection(records, Connection(id="pending", name="Warehouse",
                                          direction="destination"))
    assert not (root / "connections").exists()
    assert not (root / "destinations").exists()
    assert not (root / "projects").exists()
    assert [d.id for d in load_connections(records).connections] == ["warehouse"]
