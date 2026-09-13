"""Authentication profiles: the user's side of authentication.

Three claims carry the phase.

:func:`test_a_profile_has_nowhere_to_put_a_credential` is the safety one. A
profile is a committed, shareable file; the only credential-shaped field on it
is a reference.

:func:`test_a_target_that_authenticates_refuses_a_profile_as_well` is the
architectural one. Both are real answers to "which credential does this
connection carry", so the combination is refused rather than ranked — that
refusal is what keeps a fifth precedence chain from existing.

:func:`test_the_preview_never_resolves_the_credential_it_shows` is the one that
would matter most if it broke: the preview renders where a credential goes on a
machine where that credential exists.
"""

from __future__ import annotations

import json
from pathlib import Path

import httpx
import pytest
import respx
import yaml
from fastapi.testclient import TestClient

from lab.bench import evidence as evidence_mod
from lab.db.records import Records
from lab.profiles import AuthProfile
from lab.profiles import registry as reg
from lab.workbench.app import create_app


def _stored_request(corpus: Path, project_id: str, request_id: str) -> dict:
    """What the saved-request row says, read through the export a person would diff."""
    from lab.db.records import Records
    from lab.projects import registry as projects_mod

    request = projects_mod.load_request(Records.local(corpus), project_id, request_id)
    return yaml.safe_load(projects_mod.dump_request(request).split("\n\n", 1)[1])

BASE = "https://api.demo.invalid"

API_YAML = {
    "id": "demo",
    "provider": "Demo",
    "name": "Demo API",
    "tier": "B",
    "base_url": BASE,
    "allowed_hosts": ["api.demo.invalid"],
    "auth": {"mode": "api_key_query", "query_param": "key",
             "env_var": "DEMO_KEY", "required": False},
    "budget": {"max_requests": 30, "min_interval_seconds": 0.0},
}

#: Requires an API key in a header — deliberately NOT what the API is configured
#: with, so a profile is the only thing that can satisfy it.
HEADER_KEY = {
    "id": "get__things",
    "operation": {"method": "GET", "path": "/things", "server": BASE},
    "parameters": [], "responses": [], "declared": {}, "runtime": {},
    "security": [{
        "alternatives": [{"schemes": [
            {"id": "k", "type": "apiKey", "location": "header",
             "parameter": "X-API-Key", "support": "supported"}]}],
        "basis": "spec", "pointer": "#/paths/~1things/get/security",
    }],
}

OAUTH_OR_KEY = {
    "id": "get__either",
    "operation": {"method": "GET", "path": "/either", "server": BASE},
    "parameters": [], "responses": [], "declared": {}, "runtime": {},
    "security": [{
        "alternatives": [
            {"schemes": [{"id": "o", "type": "oauth2", "scopes": ["read"],
                          "support": "unsupported", "detail": "no token flow"}]},
            {"schemes": [{"id": "k", "type": "apiKey", "location": "header",
                          "parameter": "X-API-Key", "support": "supported"}]},
        ],
        "basis": "spec", "pointer": "#/paths/~1either/get/security",
    }],
}

BOTH_KEYS = {
    "id": "get__both",
    "operation": {"method": "GET", "path": "/both", "server": BASE},
    "parameters": [], "responses": [], "declared": {}, "runtime": {},
    "security": [{
        "alternatives": [{"schemes": [
            {"id": "a", "type": "apiKey", "location": "header",
             "parameter": "X-Client-Id", "support": "supported"},
            {"id": "b", "type": "apiKey", "location": "header",
             "parameter": "X-Api-Key", "support": "supported"},
        ]}],
        "basis": "spec", "pointer": "#/paths/~1both/get/security",
    }],
}


@pytest.fixture
def corpus(root: Path) -> Path:
    target = root / "corpus" / "demo"
    (target / "endpoints").mkdir(parents=True)
    (target / "api.yaml").write_text(yaml.safe_dump(API_YAML), encoding="utf-8")
    for definition in (HEADER_KEY, OAUTH_OR_KEY, BOTH_KEYS):
        (target / "endpoints" / f"{definition['id']}.yaml").write_text(
            yaml.safe_dump(definition), encoding="utf-8")
    return root


@pytest.fixture
def client(corpus: Path) -> TestClient:
    return TestClient(create_app(corpus))


@pytest.fixture
def project(client: TestClient) -> str:
    client.post("/api/projects", json={"name": "My API Tests"})
    client.post("/api/projects/my-api-tests/apis", json={"api_id": "demo"})
    return "my-api-tests"


def _profile(client: TestClient, project_id: str, **fields):
    body = {"name": "Header Key", "type": "api_key_header",
            "parameter": "X-API-Key", "secret_ref": "env:DEMO_KEY", **fields}
    return client.post("/api/profiles", json=body)


@pytest.fixture
def upstream():
    with respx.mock(assert_all_called=False) as router:
        router.get(f"{BASE}/things").mock(return_value=httpx.Response(200, json={"ok": 1}))
        yield router


# ---------------------------------------------------------------------------
# The profile itself
# ---------------------------------------------------------------------------


def test_create_load_update_and_delete_a_profile(client: TestClient, project: str):
    created = _profile(client, project).json()
    assert created["id"] == "header-key"
    assert created["type"] == "api_key_header"
    assert created["parameter"] == "X-API-Key"

    assert client.get("/api/profiles/header-key").json()["name"] \
        == "Header Key"

    updated = client.put(
        "/api/profiles/header-key",
        json={"name": "Header Key", "type": "api_key_header", "parameter": "X-Other"},
    ).json()
    assert updated["parameter"] == "X-Other"

    after = client.delete("/api/profiles/header-key").json()
    assert after["profiles"] == []


def test_a_profile_lives_at_the_workspace_level(
    client: TestClient, corpus: Path, project: str
):
    _profile(client, project)
    stored = reg.load_profile(Records.local(corpus), "header-key")
    assert stored.secret_ref == "env:DEMO_KEY"
    assert not (corpus / "profiles").exists()  # a row, not a file (Proposal 0013)


def test_a_profile_has_nowhere_to_put_a_credential():
    """Structural, not a rule someone has to remember."""
    for field in ("secret", "token", "password", "api_key_value", "credential_value"):
        with pytest.raises(ValueError, match=field):
            AuthProfile(**{"id": "x", "name": "x", "type": "none", field: "hunter2"})


def test_no_credential_value_can_reach_the_stored_file(
    client: TestClient, corpus: Path, project: str
):
    _profile(client, project, secret_ref="env:DEMO_KEY")
    # What an export of the row would say; nothing reads it back.
    written = reg.dump_profile(reg.load_profile(Records.local(corpus), "header-key"))
    assert "env:DEMO_KEY" in written  # the reference is fine
    for leaked in ("hunter2", "secret:", "password", "token:"):
        assert leaked not in written


def test_an_unknown_profile_type_is_refused(client: TestClient, project: str):
    response = _profile(client, project, type="magic")
    assert response.status_code == 400
    assert "unknown profile type" in response.json()["error"]


def test_a_secret_ref_naming_no_provider_is_refused_at_save(
    client: TestClient, root: Path, project: str
):
    """Checked when the file is written, like api.yaml and targets.yaml are."""
    response = _profile(client, project, secret_ref="vault://nope/key")
    assert response.status_code == 400
    assert "secret_ref" in response.json()["error"]
    # Refused before anything was written.
    assert reg.load_profiles(Records.local(root)).profiles == ()


def test_a_profile_needs_a_name(client: TestClient, project: str):
    assert _profile(client, project, name="   ").status_code == 400


def test_the_credential_is_reported_as_a_state_never_a_value(
    client: TestClient, project: str, monkeypatch
):
    created = _profile(client, project).json()
    assert created["credential"]["status"] == "absent"
    assert created["credential"]["ref"] == "env:DEMO_KEY"

    monkeypatch.setenv("DEMO_KEY", "a-real-looking-secret-value")
    present = client.get("/api/profiles/header-key").json()
    assert present["credential"]["status"] == "present"
    assert "a-real-looking-secret-value" not in json.dumps(present)


def test_a_profile_is_not_tied_to_an_api(client: TestClient, corpus: Path, project: str):
    """One profile, several APIs. Nothing about it names one."""
    other = corpus / "corpus" / "other"
    (other / "endpoints").mkdir(parents=True)
    (other / "api.yaml").write_text(
        yaml.safe_dump({**API_YAML, "id": "other", "name": "Other"}), encoding="utf-8")
    (other / "endpoints" / "get__things.yaml").write_text(
        yaml.safe_dump(HEADER_KEY), encoding="utf-8")
    client.post(f"/api/projects/{project}/apis", json={"api_id": "other"})

    _profile(client, project)
    stored = reg.load_profile(Records.local(corpus), "header-key").model_dump()
    assert "api_id" not in stored

    for api_id in ("demo", "other"):
        detail = client.get(
            f"/api/apis/{api_id}/endpoints/get__things?project={project}").json()
        assert detail["auth_profiles"]["profiles"][0]["match"]["verdict"] == "compatible"

    # Derived, not stored. Three endpoints: `get__things` in both APIs, plus
    # `get__either`, whose OR is satisfied by the key alternative.
    usage = client.get("/api/profiles/header-key").json()["used_by"]
    assert usage == {"endpoints": 3, "apis": 2}


# ---------------------------------------------------------------------------
# Matching, through the profile
# ---------------------------------------------------------------------------


def test_a_matching_profile_is_compatible(client: TestClient, project: str):
    _profile(client, project)
    detail = client.get(
        f"/api/apis/demo/endpoints/get__things?project={project}").json()
    offered = detail["auth_profiles"]["profiles"][0]
    assert offered["match"]["verdict"] == "compatible"
    assert offered["selectable"] is True


def test_a_profile_in_the_wrong_place_is_incompatible_with_a_reason(
    client: TestClient, project: str
):
    _profile(client, project, name="Query Key", type="api_key_query", parameter="key")
    detail = client.get(
        f"/api/apis/demo/endpoints/get__things?project={project}").json()
    match = detail["auth_profiles"]["profiles"][0]["match"]
    assert match["verdict"] == "incompatible"
    assert "header" in match["detail"]


def test_an_or_requirement_is_satisfied_by_the_alternative_that_works(
    client: TestClient, project: str
):
    """OAuth2 OR API key, with a key profile: satisfied, not unsupported."""
    _profile(client, project)
    detail = client.get(
        f"/api/apis/demo/endpoints/get__either?project={project}").json()
    assert detail["auth_profiles"]["profiles"][0]["match"]["verdict"] == "compatible"


def test_an_and_requirement_is_not_satisfiable_by_one_profile(
    client: TestClient, project: str
):
    """Two headers, both required. One profile presents one credential."""
    _profile(client, project, name="Client Id", parameter="X-Client-Id")
    detail = client.get(
        f"/api/apis/demo/endpoints/get__both?project={project}").json()
    match = detail["auth_profiles"]["profiles"][0]["match"]
    assert match["verdict"] == "incompatible"
    assert "2 schemes together" in match["detail"]


def test_an_unsupported_profile_is_offered_but_not_selectable(
    client: TestClient, project: str
):
    """Configured and preserved. Not converted to `none`, not called invalid."""
    created = _profile(client, project, name="Petstore OAuth", type="oauth2",
                       parameter=None, scopes=["read"]).json()
    assert created["executable"] is False
    assert "cannot present it" in created["unsupported_detail"]
    assert "valid" in created["unsupported_detail"]   # not "invalid"
    assert created["type"] == "oauth2"               # never degraded to "none"

    detail = client.get(
        f"/api/apis/demo/endpoints/get__things?project={project}").json()
    offered = detail["auth_profiles"]["profiles"][0]
    assert offered["selectable"] is False


# ---------------------------------------------------------------------------
# Selection
# ---------------------------------------------------------------------------


def _save(client: TestClient, project_id: str, **request):
    return client.post(f"/api/projects/{project_id}/requests", json={
        "name": request.pop("name", "Things"),
        "api_id": "demo", "endpoint_id": "get__things", "request": request,
    })


def test_the_selection_is_persisted_on_the_saved_request(
    client: TestClient, corpus: Path, project: str
):
    _profile(client, project)
    saved = _save(client, project, auth_profile="header-key").json()
    assert saved["auth_profile_id"] == "header-key"

    stored = _stored_request(corpus, project, "things")
    assert stored["auth_profile_id"] == "header-key"
    # The selection is a reference. The profile's configuration is not copied.
    assert "parameter" not in stored
    assert "secret_ref" not in stored


def test_no_selection_is_an_explicit_null(client: TestClient, project: str):
    saved = _save(client, project).json()
    assert saved["auth_profile_id"] is None


def test_a_saved_request_naming_a_deleted_profile_says_so(
    client: TestClient, project: str
):
    """The intent survives the configuration it pointed at."""
    _profile(client, project)
    saved = _save(client, project, auth_profile="header-key").json()
    client.delete("/api/profiles/header-key")

    reopened = client.get(f"/api/projects/{project}/requests/{saved['id']}").json()
    assert reopened["state"] == "profile_missing"
    assert reopened["auth_profile_id"] == "header-key"
    assert "no longer exists" in reopened["detail"]


def test_the_selection_never_reaches_the_corpus(
    client: TestClient, corpus: Path, project: str
):
    _profile(client, project)
    _save(client, project, auth_profile="header-key")
    endpoint = (corpus / "corpus" / "demo" / "endpoints" / "get__things.yaml").read_text(
        "utf-8")
    assert "header-key" not in endpoint
    assert "auth_profile" not in endpoint


# ---------------------------------------------------------------------------
# Target × profile
# ---------------------------------------------------------------------------


@pytest.fixture
def targets(corpus: Path) -> Path:
    (corpus / "corpus" / "demo" / "targets.yaml").write_text(
        yaml.safe_dump({"targets": [
            {"id": "plain", "base_url": BASE},
            {"id": "authed", "base_url": BASE,
             "auth": {"mode": "bearer", "env_var": "PEER_TOKEN"}},
        ]}),
        encoding="utf-8",
    )
    return corpus


def test_a_target_without_authentication_accepts_a_profile(
    client: TestClient, targets: Path, project: str
):
    _profile(client, project)
    response = client.post(
        "/api/apis/demo/endpoints/get__things/preview",
        json={"project": project, "auth_profile": "header-key", "target": "plain"},
    )
    assert response.status_code == 200
    assert response.json()["credential_placement"]["name"] == "X-API-Key"


def test_a_target_that_authenticates_refuses_a_profile_as_well(
    client: TestClient, targets: Path, project: str
):
    """Refused, not ranked. Both are real answers to the same question."""
    _profile(client, project)
    response = client.post(
        "/api/apis/demo/endpoints/get__things/preview",
        json={"project": project, "auth_profile": "header-key", "target": "authed"},
    )
    assert response.status_code == 400
    error = response.json()["error"]
    assert "provides its own authentication" in error
    assert "will not choose" in error


def test_a_target_with_authentication_works_as_before_without_a_profile(
    client: TestClient, targets: Path, project: str
):
    response = client.post(
        "/api/apis/demo/endpoints/get__things/preview", json={"target": "authed"})
    assert response.status_code == 200
    assert response.json()["credential"]["authentication"]["from_target"] == "authed"


def test_the_conflict_is_contextual_and_the_profile_stays_valid(
    client: TestClient, targets: Path, project: str
):
    _profile(client, project)
    client.post(
        "/api/apis/demo/endpoints/get__things/preview",
        json={"project": project, "auth_profile": "header-key", "target": "authed"})
    # Still listed, still usable elsewhere.
    assert client.get("/api/profiles").json()["profiles"][0]["id"] \
        == "header-key"
    detail = client.get(
        f"/api/apis/demo/endpoints/get__things?project={project}&target=authed").json()
    assert detail["auth_profiles"]["blocked_by_target"] is not None
    assert detail["auth_profiles"]["profiles"][0]["selectable"] is False


# ---------------------------------------------------------------------------
# Preview
# ---------------------------------------------------------------------------


def test_the_preview_never_resolves_the_credential_it_shows(
    client: TestClient, project: str, monkeypatch
):
    """The machine where the credential exists is the one where this matters."""
    monkeypatch.setenv("DEMO_KEY", "a-real-looking-secret-value")
    _profile(client, project)
    out = client.post(
        "/api/apis/demo/endpoints/get__things/preview",
        json={"project": project, "auth_profile": "header-key"},
    ).json()

    assert out["credential_placement"]["rendered"] == "X-API-Key: [REDACTED]"
    assert "a-real-looking-secret-value" not in json.dumps(out)


@pytest.mark.parametrize(
    ("kind", "fields", "rendered"),
    [
        ("header", {"type": "api_key_header", "parameter": "X-API-Key"},
         "X-API-Key: [REDACTED]"),
        ("query", {"type": "api_key_query", "parameter": "key"}, "key=[REDACTED]"),
        ("header", {"type": "bearer", "parameter": None},
         "Authorization: Bearer [REDACTED]"),
    ],
)
def test_the_preview_shows_where_the_credential_goes(
    client: TestClient, project: str, kind: str, fields: dict, rendered: str
):
    _profile(client, project, **fields)
    out = client.post(
        "/api/apis/demo/endpoints/get__things/preview",
        json={"project": project, "auth_profile": "header-key"},
    ).json()
    assert out["credential_placement"]["kind"] == kind
    assert out["credential_placement"]["rendered"] == rendered


def test_the_preview_reports_the_profile_and_its_verdict(
    client: TestClient, project: str
):
    _profile(client, project)
    auth = client.post(
        "/api/apis/demo/endpoints/get__things/preview",
        json={"project": project, "auth_profile": "header-key"},
    ).json()["authentication"]
    assert auth["acting"]["kind"] == "profile"
    assert auth["selected_profile"] == "header-key"
    assert auth["verdicts"][0]["verdict"] == "compatible"


def test_a_missing_credential_blocks_even_where_the_api_calls_auth_optional(
    client: TestClient, project: str
):
    """Selecting a profile is saying "authenticate this". `required: false` on
    the API does not quietly turn that into an unauthenticated request."""
    _profile(client, project)
    out = client.post(
        "/api/apis/demo/endpoints/get__things/preview",
        json={"project": project, "auth_profile": "header-key"},
    ).json()
    assert out["executable"] is False
    assert out["blocked"] == "missing_credentials"


def test_without_a_profile_the_api_configuration_acts_exactly_as_before(
    client: TestClient, project: str
):
    out = client.post("/api/apis/demo/endpoints/get__things/preview", json={}).json()
    assert out["executable"] is True  # the API declares auth optional
    assert out["credential_placement"]["rendered"] == "key=[REDACTED]"
    assert out["authentication"]["acting"]["kind"] == "api"


def test_selecting_an_unsupported_profile_is_refused_honestly(
    client: TestClient, project: str
):
    _profile(client, project, name="Petstore OAuth", type="oauth2", parameter=None)
    response = client.post(
        "/api/apis/demo/endpoints/get__things/preview",
        json={"project": project, "auth_profile": "petstore-oauth"},
    )
    assert response.status_code == 400
    error = response.json()["error"]
    assert "oauth2" in error
    assert "cannot present" in error
    assert "valid" in error  # not "invalid"


def test_selecting_a_profile_that_does_not_exist_is_refused(
    client: TestClient, project: str
):
    response = client.post(
        "/api/apis/demo/endpoints/get__things/preview",
        json={"project": project, "auth_profile": "nope"},
    )
    assert response.status_code == 400


# ---------------------------------------------------------------------------
# Execute
# ---------------------------------------------------------------------------


def test_the_profiles_credential_reaches_the_transport(
    client: TestClient, corpus: Path, project: str, upstream, monkeypatch
):
    monkeypatch.setenv("DEMO_KEY", "a-real-looking-secret-value")
    _profile(client, project)
    run = client.post(
        "/api/apis/demo/endpoints/get__things/execute",
        json={"project": project, "auth_profile": "header-key",
              "experiments": ["basic"]},
    ).json()

    assert run["interactions"][0]["response"]["status"] == 200
    assert run["interactions"][0]["request"]["auth_present"] is True

    run_dir = evidence_mod.run_dirs(corpus, "demo")[0]
    written = "".join(p.read_text("utf-8") for p in run_dir.iterdir() if p.is_file())
    assert "a-real-looking-secret-value" not in written


def test_the_manifest_records_the_profile_by_name_only(
    client: TestClient, corpus: Path, project: str, upstream, monkeypatch
):
    monkeypatch.setenv("DEMO_KEY", "a-real-looking-secret-value")
    _profile(client, project)
    client.post(
        "/api/apis/demo/endpoints/get__things/execute",
        json={"project": project, "auth_profile": "header-key",
              "experiments": ["basic"]},
    )
    manifest = evidence_mod.read_manifest(evidence_mod.run_dirs(corpus, "demo")[0])
    assert manifest["bench"]["auth_profile"] == "header-key"
    assert "a-real-looking-secret-value" not in json.dumps(manifest)


def test_a_run_without_a_profile_records_none(
    client: TestClient, corpus: Path, upstream
):
    client.post("/api/apis/demo/endpoints/get__things/execute",
                json={"experiments": ["basic"]})
    manifest = evidence_mod.read_manifest(evidence_mod.run_dirs(corpus, "demo")[0])
    assert manifest["bench"]["auth_profile"] is None


# ---------------------------------------------------------------------------
# The model layer, directly
# ---------------------------------------------------------------------------


def test_an_unsupported_type_resolves_to_no_auth_config_rather_than_none_auth():
    """`None` so the caller blocks. Never `AuthMode.NONE`, which would send
    the request unauthenticated as though nothing were required."""
    for kind in ("basic", "oauth2", "openid_connect", "mtls"):
        profile = AuthProfile(id="x", name="x", type=kind)
        assert profile.to_auth_config() is None
        assert profile.executable is False
        assert profile.to_candidate() is not None  # still matchable


def test_a_none_profile_offers_no_candidate_and_an_empty_config():
    profile = AuthProfile(id="x", name="x", type="none")
    assert profile.to_candidate() is None
    assert str(profile.to_auth_config().mode) == "none"


def test_a_bearer_profile_keeps_the_scheme_word_it_sends():
    profile = AuthProfile(id="x", name="x", type="bearer", scheme="Token")
    assert profile.to_candidate().http_scheme == "token"
    assert profile.to_auth_config().scheme == "Token"


def test_a_broken_profile_file_is_reported_at_adoption_not_hidden(root: Path):
    """The files a workspace had are taken in once (Proposal 0013); one that
    cannot be read is named, and the readable ones still arrive."""
    (root / "profiles").mkdir()
    (root / "profiles" / "good.yaml").write_text(
        reg.dump_profile(AuthProfile(id="good", name="Good", type="none")), encoding="utf-8")
    (root / "profiles" / "broken.yaml").write_text("this: [is not\n", encoding="utf-8")
    records = Records.local(root)
    report = reg.adopt_files(records, root)
    assert report.adopted == 1
    assert len(report.errors) == 1 and "broken.yaml" in report.errors[0]
    assert [p.name for p in reg.load_profiles(records).profiles] == ["Good"]


# ---------------------------------------------------------------------------
# Binding: how far a profile reaches, which is not which side it authenticates
# ---------------------------------------------------------------------------


def test_an_unbound_profile_answers_every_api():
    """The default. A corporate key that serves several APIs is the common case."""
    profile = AuthProfile(id="x", name="x", type="bearer")
    assert profile.bound_api is None
    assert profile.answers_api("elexon")
    assert profile.answers_api("open_charge_map")
    assert profile.answers_api(None)


def test_a_bound_profile_answers_only_its_own_api():
    """Open Charge Map's key answers Open Charge Map and nothing else."""
    profile = AuthProfile(
        id="x", name="x", type="api_key_query", bound_api="open_charge_map",
    )
    assert profile.answers_api("open_charge_map")
    assert not profile.answers_api("elexon")


def test_a_bound_profile_answers_nothing_when_no_api_is_named():
    """"Which API is this for?" being unknown is not a reason to offer a
    credential that only works for one."""
    profile = AuthProfile(id="x", name="x", type="bearer", bound_api="elexon")
    assert not profile.answers_api(None)


def test_a_profile_has_no_side():
    """Proposal 0018 stage 1, pinned structurally.

    ``category`` said which side a profile authenticated, from the time a
    warehouse reached its password through one. A connection names its own
    reference now, so nothing read the field and it could only answer yes; it
    is gone rather than narrowed, and ``usable_for`` with it. The binding is
    the one axis left, and it is untouched.
    """
    from pydantic import ValidationError

    assert "category" not in AuthProfile.model_fields
    assert not hasattr(AuthProfile, "usable_for")
    with pytest.raises(ValidationError):
        AuthProfile(id="x", name="x", type="bearer", category="destination")
    profile = AuthProfile(id="x", name="x", type="api_key_header", bound_api="elexon")
    assert profile.answers_api("elexon") and not profile.answers_api("open_charge_map")


def test_profile_tags_are_normalised_like_a_project_s():
    profile = AuthProfile(
        id="x", name="x", type="none", tags=["Prod", " prod ", "", "billing"],
    )
    assert profile.tags == ("Prod", "billing")


# ---------------------------------------------------------------------------
# The three types the partner evidence forced
# ---------------------------------------------------------------------------


def test_the_three_partner_types_are_representable():
    """Recording a requirement we cannot satisfy beats not recording it.

    All three are configurable and none is executable by this build, which is
    the state `oauth2` and `mtls` have always been in.
    """
    for kind in ("oauth2_client_credentials", "basic_composite", "body_credential"):
        profile = AuthProfile(id="x", name="x", type=kind)
        assert profile.executable is False
        assert profile.to_auth_config() is None
        assert profile.unsupported_detail is not None


def test_a_compound_basic_still_matches_a_plain_basic_requirement():
    """MRI's username is assembled differently; the wire format is unchanged.

    An endpoint requiring `http`/`basic` is satisfied by this exactly as it is
    by `basic` — how the username is built is configuration, not matching.
    """
    composite = AuthProfile(id="x", name="x", type="basic_composite").to_candidate()
    plain = AuthProfile(id="y", name="y", type="basic").to_candidate()
    assert composite.type == plain.type == "http"
    assert composite.http_scheme == plain.http_scheme == "basic"


def test_a_body_credential_claims_no_scheme_it_cannot_prove():
    """The credential is not in a header at all, so there is no scheme to name.

    `unknown` rather than a guess, so matching reports "cannot tell" instead of
    a false fit against some header-based requirement.
    """
    candidate = AuthProfile(id="x", name="x", type="body_credential").to_candidate()
    assert candidate.type == "unknown"
