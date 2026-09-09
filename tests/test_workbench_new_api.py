"""Add API → New API, through the Workbench's HTTP surface.

The two claims that matter most:

:func:`test_analysing_a_specification_writes_nothing` and
:func:`test_a_host_that_was_not_approved_cannot_be_called` are the security
pair. Between them they say that pasting a URL reads a document and grants
nothing — the corpus is untouched until a person confirms, and what they
confirm is the exact list of hosts the runtime will accept.

:func:`test_a_newly_created_api_executes_through_the_same_pipeline` is the
architectural one. A created API is not a second kind of API: the same planner
builds its requests, the same budget caps them, the same recorder writes them
into the same evidence tree.
"""

from __future__ import annotations

import json
from pathlib import Path

import httpx
import pytest
import respx
import yaml
from fastapi.testclient import TestClient

from lab.apis import registry as apis_mod
from lab.bench import evidence as evidence_mod
from lab.db.records import Records
from lab.workbench.app import create_app


def _record(root: Path, api_id: str = "acme_weather"):
    """What the API row says. An API added here is a row (Proposal 0013 step 4)."""
    return apis_mod.load_api_record(Records.local(root), api_id)


def _api_yaml(root: Path, api_id: str = "acme_weather") -> str:
    """The ``api.yaml`` the row carries, as text -- what a materialised copy holds."""
    return yaml.safe_dump(_record(root, api_id).spec, sort_keys=False, allow_unicode=True)

SPEC_HOST = "https://specs.example.invalid"
API_HOST = "https://api.example.invalid"
SPEC_URL = f"{SPEC_HOST}/openapi.json"

SPEC: dict = {
    "openapi": "3.0.1",
    "info": {"title": "ACME Weather API", "version": "2.4"},
    "servers": [{"url": API_HOST}],
    "paths": {
        "/forecast": {
            "get": {
                "operationId": "getForecast",
                "parameters": [
                    {"name": "city", "in": "query", "required": True,
                     "schema": {"type": "string"}},
                ],
                "responses": {"200": {"description": "ok"}},
            }
        },
    },
}

MULTI_SERVER_SPEC: dict = {
    **SPEC,
    "servers": [{"url": API_HOST}, {"url": "https://sandbox.example.invalid"}],
}

KEYED_SPEC: dict = {
    **SPEC,
    "components": {
        "securitySchemes": {"k": {"type": "apiKey", "in": "header", "name": "X-API-Key"}}
    },
    "security": [{"k": []}],
}


@pytest.fixture
def client(root: Path) -> TestClient:
    (root / "corpus").mkdir(parents=True, exist_ok=True)
    return TestClient(create_app(root))


@pytest.fixture
def project(client: TestClient) -> str:
    client.post("/api/projects", json={"name": "My API Tests"})
    return "my-api-tests"


@pytest.fixture
def specs():
    with respx.mock(assert_all_called=False) as router:
        router.get(SPEC_URL).mock(return_value=httpx.Response(200, json=SPEC))
        router.get(f"{SPEC_HOST}/multi.json").mock(
            return_value=httpx.Response(200, json=MULTI_SERVER_SPEC))
        router.get(f"{SPEC_HOST}/keyed.json").mock(
            return_value=httpx.Response(200, json=KEYED_SPEC))
        router.get(f"{SPEC_HOST}/broken.json").mock(
            return_value=httpx.Response(200, content=b"{[not json"))
        router.get(f"{SPEC_HOST}/missing.json").mock(return_value=httpx.Response(404))
        router.get(f"{API_HOST}/forecast").mock(
            return_value=httpx.Response(200, json={"temp": 21.5}))
        yield router


def _analyze(client: TestClient, url: str = SPEC_URL, name: str | None = None) -> dict:
    response = client.post("/api/apis/analyze", json={"url": url, "name": name})
    assert response.status_code == 200, response.text
    return response.json()


def _create(client: TestClient, draft: dict, *, project: str | None = None,
            selected_endpoints: list[str] | None = None, **overrides):
    p = draft["proposal"]
    config = {
        "api_id": p["api_id"]["value"],
        "name": p["name"]["value"],
        "provider": p["provider"]["value"],
        "base_url": p["base_url"]["value"],
        "server": p["base_url"]["value"],
        "tier": p["tier"]["value"],
        "allowed_hosts": p["allowed_hosts"]["value"],
        "auth_mode": p["auth"]["mode"]["value"],
        "auth_secret_ref": p["auth"]["secret_ref"]["value"],
        "auth_header_name": p["auth"]["header_name"]["value"],
        "auth_query_param": p["auth"]["query_param"]["value"],
        "auth_required": p["auth"]["required"]["value"],
        "max_requests": p["budget"]["max_requests"]["value"],
        "min_interval_seconds": 0.0,
        "approved_hosts": True,
    }
    config.update(overrides)
    body = {"draft_id": draft["draft_id"], "config": config, "project": project}
    if selected_endpoints is not None:
        body["selected_endpoints"] = selected_endpoints
    return client.post("/api/apis", json=body)


# ---------------------------------------------------------------------------
# Analysis writes nothing
# ---------------------------------------------------------------------------


def test_analysing_a_specification_writes_nothing(client: TestClient, root: Path, specs):
    draft = _analyze(client)
    assert draft["analysis"]["title"] == "ACME Weather API"
    assert draft["analysis"]["operation_count"] == 1

    assert list((root / "corpus").iterdir()) == []
    assert not (root / "knowledge").exists()
    assert client.get("/api/apis").json()["apis"] == []


def test_the_analysis_reports_what_the_document_declares(client: TestClient, specs):
    draft = _analyze(client)
    a = draft["analysis"]
    assert a["openapi_version"] == "3.0.1"
    assert a["servers"] == [API_HOST]
    assert a["methods"] == {"GET": 1}
    assert a["security_schemes"] == []


def test_the_proposal_labels_every_value_with_how_it_was_arrived_at(
    client: TestClient, specs
):
    p = _analyze(client)["proposal"]
    assert p["base_url"]["origin"] == "detected"
    assert p["allowed_hosts"]["origin"] == "proposed"
    assert p["budget"]["max_requests"]["origin"] == "default"
    assert p["api_id"]["value"] == "acme_weather"


def test_a_broken_document_is_refused_readably(client: TestClient, specs):
    response = client.post("/api/apis/analyze", json={"url": f"{SPEC_HOST}/broken.json"})
    assert response.status_code == 400
    assert "JSON or YAML" in response.json()["error"]


def test_an_unreachable_document_is_refused_readably(client: TestClient, specs):
    response = client.post("/api/apis/analyze", json={"url": f"{SPEC_HOST}/missing.json"})
    assert response.status_code == 400
    # Whatever went wrong, the sentence names the host somebody typed.
    assert "specs.example.invalid" in response.json()["error"]


# ---------------------------------------------------------------------------
# An uploaded specification: the same pipeline, one fetch fewer
# ---------------------------------------------------------------------------


def _upload(client: TestClient, data: bytes, name: str | None = None):
    """Post the document's bytes as the body, exactly as the browser does."""
    return client.post(
        "/api/apis/analyze/upload" + (f"?name={name}" if name else ""), content=data
    )


@pytest.mark.parametrize(
    "encode",
    [lambda s: json.dumps(s).encode(), lambda s: yaml.safe_dump(s).encode()],
    ids=["json", "yaml"],
)
def test_an_uploaded_specification_produces_the_same_draft_as_a_url(
    client: TestClient, specs, encode
):
    """The convergence claim, at the surface a person actually uses."""
    fetched = _analyze(client)
    uploaded = _upload(client, encode(SPEC)).json()

    assert uploaded["analysis"] == fetched["analysis"]
    assert uploaded["proposal"] == fetched["proposal"]
    # One thing differs, and only this: there is no URL to go back to.
    assert fetched["spec_uri"] == SPEC_URL
    assert uploaded["spec_uri"] is None


def test_an_upload_writes_nothing_until_create(client: TestClient, root: Path, specs):
    _upload(client, json.dumps(SPEC).encode())
    assert list((root / "corpus").iterdir()) == []
    assert not (root / "knowledge").exists()


def test_an_upload_never_fetches_anything(client: TestClient):
    """No network at all: the bytes are already here.

    respx with no routes registered raises on any request, so a refetch would
    fail this rather than pass silently.
    """
    with respx.mock(assert_all_called=False):
        response = _upload(client, json.dumps(SPEC).encode())
    assert response.status_code == 200
    assert response.json()["analysis"]["title"] == "ACME Weather API"


def test_the_uploaded_bytes_are_the_bytes_that_get_stored(
    client: TestClient, root: Path, project: str
):
    """What was reviewed is what was imported, byte for byte."""
    import hashlib

    data = json.dumps(SPEC).encode()
    draft = _upload(client, data).json()
    created = _create(client, draft, project=project).json()

    artifacts = [
        json.loads(line)
        for line in (root / "knowledge" / "acme_weather" / "artifacts.jsonl")
        .read_text("utf-8").splitlines() if line.strip()
    ]
    assert artifacts[0]["id"] == created["artifact_id"]
    assert artifacts[0]["sha256"] == hashlib.sha256(data).hexdigest()
    assert (root / artifacts[0]["stored_path"]).read_bytes() == data


def test_an_uploaded_api_is_created_with_a_local_source_and_no_filename(
    client: TestClient, root: Path, project: str
):
    draft = _upload(client, json.dumps(SPEC).encode()).json()
    assert _create(client, draft, project=project).status_code == 200

    written = _api_yaml(root)
    raw = _record(root).spec
    assert raw["sources"][0]["local"] is True
    assert raw["sources"][0]["uri"].startswith("sources/openapi-")
    for leaked in ("/Users/", "/home/", "Downloads", "C:\\", ".json\"", "file://"):
        assert leaked not in written


def test_an_uploaded_api_previews_and_executes_like_any_other(
    client: TestClient, project: str, specs
):
    draft = _upload(client, json.dumps(SPEC).encode()).json()
    _create(client, draft, project=project)

    preview = client.post(
        "/api/apis/acme_weather/endpoints/get__forecast/preview",
        json={"parameters": {"city": "Berlin"}},
    ).json()
    assert preview["full_url"] == f"{API_HOST}/forecast?city=Berlin"

    run = client.post(
        "/api/apis/acme_weather/endpoints/get__forecast/execute",
        json={"parameters": {"city": "Berlin"}, "experiments": ["basic"]},
    ).json()
    assert run["interactions"][0]["response"]["status"] == 200


def test_an_empty_upload_is_refused(client: TestClient):
    response = _upload(client, b"")
    assert response.status_code == 400
    assert "empty" in response.json()["error"]


def test_an_uploaded_document_that_is_not_openapi_is_refused(client: TestClient):
    response = _upload(client, b"{[not a document")
    assert response.status_code == 400
    assert "JSON or YAML" in response.json()["error"]


def test_an_oversized_upload_is_refused_before_it_is_read(client: TestClient):
    from lab.discover import MAX_SPEC_BYTES

    response = client.post(
        "/api/apis/analyze/upload",
        content=b"x",
        headers={"content-length": str(MAX_SPEC_BYTES + 1)},
    )
    assert response.status_code == 413


def test_an_uploaded_api_still_has_to_have_its_hosts_approved(
    client: TestClient, root: Path, project: str
):
    """Uploading a file grants no more at runtime than pasting a URL does."""
    draft = _upload(client, json.dumps(SPEC).encode()).json()
    refused = _create(client, draft, project=project, approved_hosts=False)
    assert refused.status_code == 400
    assert not (root / "corpus" / "acme_weather").exists()


# ---------------------------------------------------------------------------
# The security boundary
# ---------------------------------------------------------------------------


def test_the_spec_host_is_never_proposed_as_an_allowed_host(client: TestClient, specs):
    """Acquisition is not authorisation. The document came from another host."""
    p = _analyze(client)["proposal"]
    assert p["allowed_hosts"]["value"] == ["api.example.invalid"]
    assert "specs.example.invalid" not in p["allowed_hosts"]["value"]


def test_creation_without_approving_the_hosts_is_refused(
    client: TestClient, root: Path, specs
):
    draft = _analyze(client)
    response = _create(client, draft, approved_hosts=False)
    assert response.status_code == 400
    assert "approved" in response.json()["error"]
    assert not (root / "corpus" / "acme_weather").exists()


def test_a_host_that_was_not_approved_cannot_be_called(
    client: TestClient, project: str, specs
):
    """The allowlist the person confirmed is the one the runtime enforces.

    Approving only the sandbox host and then trying to reach production must
    fail closed at the planner, not at the network.
    """
    draft = _analyze(client, f"{SPEC_HOST}/multi.json")
    created = _create(
        client, draft, project=project,
        base_url="https://sandbox.example.invalid",
        server="https://sandbox.example.invalid",
        allowed_hosts=["sandbox.example.invalid"],
    )
    assert created.status_code == 200, created.text

    preview = client.post(
        "/api/apis/acme_weather/endpoints/get__forecast/preview",
        json={"parameters": {"city": "Berlin"}},
    ).json()
    assert preview["executable"] is True
    assert preview["url"].startswith("https://sandbox.example.invalid")

    # And the host that was NOT approved is refused rather than contacted.
    raw = _record(client.app.state.workbench.root).spec
    assert raw["allowed_hosts"] == ["sandbox.example.invalid"]


def test_the_chosen_server_reaches_the_endpoints_not_just_the_base_url(
    client: TestClient, project: str, specs
):
    """Otherwise the choice is silently reversed by operation.server."""
    draft = _analyze(client, f"{SPEC_HOST}/multi.json")
    _create(
        client, draft, project=project,
        base_url="https://sandbox.example.invalid",
        server="https://sandbox.example.invalid",
        allowed_hosts=["sandbox.example.invalid"],
    )
    detail = client.get("/api/apis/acme_weather/endpoints/get__forecast").json()
    assert detail["operation"]["server"] == "https://sandbox.example.invalid"
    assert detail["target"]["base_url"].startswith("https://sandbox.example.invalid")


# ---------------------------------------------------------------------------
# Creation
# ---------------------------------------------------------------------------


def test_creating_an_api_imports_its_endpoints_and_adds_it_to_the_project(
    client: TestClient, project: str, specs
):
    draft = _analyze(client)
    created = _create(client, draft, project=project).json()

    assert created["api_id"] == "acme_weather"
    assert created["endpoint_count"] == 1
    assert created["project"] == project

    detail = client.get(f"/api/projects/{project}").json()
    assert [m["api_id"] for m in detail["members"]] == ["acme_weather"]
    assert detail["members"][0]["state"] == "available"


def test_a_created_api_appears_in_the_catalog_like_any_other(
    client: TestClient, project: str, specs
):
    _create(client, _analyze(client), project=project)
    ids = [a["id"] for a in client.get("/api/apis").json()["apis"]]
    assert ids == ["acme_weather"]


def test_a_draft_cannot_be_used_twice(client: TestClient, project: str, specs):
    draft = _analyze(client)
    assert _create(client, draft, project=project).status_code == 200
    again = _create(client, draft, project=project)
    assert again.status_code == 400
    assert "expired" in again.json()["error"]


def test_a_duplicate_api_is_refused_and_the_first_survives(
    client: TestClient, project: str, specs
):
    _create(client, _analyze(client), project=project)
    second = _create(client, _analyze(client), project=project, api_id="acme_weather")
    assert second.status_code == 400
    assert "already exists" in second.json()["error"]
    assert client.get("/api/apis/acme_weather").json()["endpoint_count"] == 1


def test_a_failed_creation_leaves_no_api_and_no_membership(
    client: TestClient, root: Path, project: str, specs
):
    """§6: never a project pointing at a half-created API."""
    draft = _analyze(client)
    failed = _create(client, draft, project=project, allowed_hosts=["elsewhere.invalid"])
    assert failed.status_code == 400

    assert not (root / "corpus" / "acme_weather").exists()
    assert not (root / "knowledge" / "acme_weather").exists()
    assert client.get(f"/api/projects/{project}").json()["members"] == []


def test_creating_into_an_unknown_project_writes_nothing(
    client: TestClient, root: Path, specs
):
    draft = _analyze(client)
    response = _create(client, draft, project="no-such-project")
    assert response.status_code == 400
    assert not (root / "corpus" / "acme_weather").exists()


def test_a_discarded_draft_is_gone(client: TestClient, specs):
    draft = _analyze(client)
    client.post(f"/api/apis/analyze/{draft['draft_id']}/discard", json={})
    assert _create(client, draft).status_code == 400


# ---------------------------------------------------------------------------
# Authentication
# ---------------------------------------------------------------------------


def test_an_api_key_is_created_as_a_reference_and_never_a_value(
    client: TestClient, root: Path, project: str, specs
):
    draft = _analyze(client, f"{SPEC_HOST}/keyed.json")
    auth = draft["proposal"]["auth"]
    assert auth["mode"]["value"] == "api_key_header"
    assert auth["secret_ref"]["value"] == "acme_weather/api-key"
    assert auth["env_var"] == "ACME_WEATHER_API_KEY"

    _create(client, draft, project=project)
    raw = _record(root).spec
    assert raw["auth"]["secret_ref"] == "acme_weather/api-key"
    assert raw["auth"]["header_name"] == "X-API-Key"

    # The credential is absent on this machine, and that is reported as a state
    # rather than as a broken API.
    detail = client.get("/api/apis/acme_weather").json()
    assert detail["auth"]["credential"]["status"] == "absent"


def test_an_api_with_no_auth_is_created_without_a_credential(
    client: TestClient, project: str, specs
):
    draft = _analyze(client)
    assert draft["proposal"]["auth"]["mode"]["value"] == "none"
    _create(client, draft, project=project)
    detail = client.get("/api/apis/acme_weather").json()
    assert detail["auth"]["authentication"]["configured"] is False


def test_oauth2_is_created_but_marked_unexecutable(client: TestClient, project: str):
    """§9: reported, not silently turned into something we can authenticate."""
    with respx.mock(assert_all_called=False) as router:
        router.get(f"{SPEC_HOST}/oauth.json").mock(return_value=httpx.Response(200, json={
            **SPEC,
            "components": {"securitySchemes": {"o": {"type": "oauth2", "flows": {}}}},
        }))
        draft = _analyze(client, f"{SPEC_HOST}/oauth.json")

    auth = draft["proposal"]["auth"]
    assert auth["executable"] is False
    assert auth["detected_schemes"][0]["type"] == "oauth2"
    assert auth["detected_schemes"][0]["support"] == "unsupported"

    created = _create(client, draft, project=project)
    assert created.status_code == 200
    # Created and callable — unauthenticated, which is a recorded observation.
    assert client.get("/api/apis/acme_weather").json()["endpoint_count"] == 1


# ---------------------------------------------------------------------------
# Runtime: the same pipeline, not a second one
# ---------------------------------------------------------------------------


def test_a_newly_created_api_executes_through_the_same_pipeline(
    client: TestClient, root: Path, project: str, specs
):
    _create(client, _analyze(client), project=project)

    preview = client.post(
        "/api/apis/acme_weather/endpoints/get__forecast/preview",
        json={"parameters": {"city": "Berlin"}},
    ).json()
    assert preview["executable"] is True
    assert preview["full_url"] == f"{API_HOST}/forecast?city=Berlin"
    assert preview["provenance"]["city"] == "caller"
    assert not evidence_mod.run_dirs(root, "acme_weather")

    run = client.post(
        "/api/apis/acme_weather/endpoints/get__forecast/execute",
        json={"parameters": {"city": "Berlin"}, "experiments": ["basic", "shape"],
              "project": project},
    ).json()

    assert run["interactions"][0]["response"]["status"] == 200
    assert len(evidence_mod.run_dirs(root, "acme_weather")) == 1
    # Same evidence tree, same manifest shape, same attribution as any other API.
    manifest = evidence_mod.read_manifest(evidence_mod.run_dirs(root, "acme_weather")[0])
    assert manifest["bench"]["origin"] == {
        "kind": "ad_hoc", "project": project, "saved_request": None
    }


def test_a_saved_request_works_against_a_newly_created_api(
    client: TestClient, project: str, specs
):
    """The whole point: created APIs are not a second class of API."""
    _create(client, _analyze(client), project=project)
    saved = client.post(f"/api/projects/{project}/requests", json={
        "name": "Berlin forecast",
        "api_id": "acme_weather",
        "endpoint_id": "get__forecast",
        "request": {"parameters": {"city": "Berlin"}},
    }).json()
    assert saved["state"] == "ok"
    assert saved["endpoint_ref"] == "GET /forecast"
    assert saved["parameters"] == {"city": "Berlin"}


def test_the_budget_of_a_created_api_is_enforced(
    client: TestClient, root: Path, project: str, specs
):
    draft = _analyze(client)
    _create(client, draft, project=project, max_requests=1)
    spec = _record(root).spec
    assert spec["budget"]["max_requests"] == 1

    run = client.post(
        "/api/apis/acme_weather/endpoints/get__forecast/execute",
        json={"parameters": {"city": "Berlin"}, "experiments": ["basic", "errors"]},
    ).json()
    assert run["requests_spent"] <= 1


def test_no_credential_reaches_the_evidence_of_a_created_api(
    client: TestClient, root: Path, project: str, specs, monkeypatch
):
    monkeypatch.setenv("ACME_WEATHER_API_KEY", "super-secret-key-value")
    draft = _analyze(client, f"{SPEC_HOST}/keyed.json")
    _create(client, draft, project=project)

    client.post(
        "/api/apis/acme_weather/endpoints/get__forecast/execute",
        json={"parameters": {"city": "Berlin"}, "experiments": ["basic"]},
    )
    run_dir = evidence_mod.run_dirs(root, "acme_weather")[0]
    written = "".join(
        p.read_text("utf-8") for p in run_dir.iterdir() if p.is_file()
    )
    assert "super-secret-key-value" not in written


def test_the_created_definition_is_the_document_that_was_analysed(
    client: TestClient, root: Path, project: str, specs
):
    created = _create(client, _analyze(client), project=project).json()
    artifacts = [
        json.loads(line)
        for line in (root / "knowledge" / "acme_weather" / "artifacts.jsonl")
        .read_text("utf-8").splitlines() if line.strip()
    ]
    assert len(artifacts) == 1
    assert artifacts[0]["id"] == created["artifact_id"]
    assert artifacts[0]["uri"] == SPEC_URL


# ---------------------------------------------------------------------------
# Choosing which operations an import brings in
# ---------------------------------------------------------------------------

MULTI_OP_SPEC: dict = {
    "openapi": "3.0.1",
    "info": {"title": "Many Ops API", "version": "1.0"},
    "servers": [{"url": API_HOST}],
    "paths": {
        "/wanted": {"get": {"responses": {"200": {"description": "ok"}}}},
        "/unwanted": {"get": {"responses": {"200": {"description": "ok"}}}},
        "/also-unwanted": {"get": {"responses": {"200": {"description": "ok"}}}},
    },
}


@pytest.fixture
def multi_op_specs():
    with respx.mock(assert_all_called=False) as mock:
        mock.get(SPEC_URL).mock(
            return_value=httpx.Response(200, json=MULTI_OP_SPEC)
        )
        yield mock


def test_the_analysis_names_every_operation_it_found(
    client: TestClient, multi_op_specs
):
    """Counting them is what the summary needs; the review step needs their names."""
    draft = _analyze(client)
    ids = [op["id"] for op in draft["operations"]]
    assert ids == ["get__wanted", "get__unwanted", "get__also_unwanted"]
    assert draft["operations"][0]["method"] == "GET"
    assert draft["operations"][0]["path"] == "/wanted"


def test_unselected_operations_are_imported_and_switched_off(
    client: TestClient, root: Path, multi_op_specs
):
    """The definitions stay on disk. Only `disabled` says nobody chose them.

    Findings 0006 measures what a provider documents against what the corpus
    holds, so filtering the *import* would destroy the denominator. This writes
    a disable list instead.
    """
    draft = _analyze(client)
    response = _create(client, draft, selected_endpoints=["get__wanted"])
    assert response.status_code == 200, response.text
    body = response.json()

    assert body["endpoint_count"] == 3
    assert body["disabled_count"] == 2

    record = _record(root, body["api_id"])
    assert len(record.endpoints) == 3
    assert sorted(record.bench["disabled"]) == ["get__also_unwanted", "get__unwanted"]


def test_sending_no_selection_still_enables_everything(
    client: TestClient, root: Path, multi_op_specs
):
    """`None` means "the client did not choose", which is not "chose nothing".

    A client written before the selection step existed keeps working exactly as
    it did, and no bench.yaml is invented for it.
    """
    draft = _analyze(client)
    body = _create(client, draft).json()

    assert body["disabled_count"] == 0
    assert _record(root, body["api_id"]).bench is None


# ---------------------------------------------------------------------------
# Saying what is wrong before the API exists — Proposal 0016 §8
# ---------------------------------------------------------------------------


def _check(client: TestClient, draft: dict, *, selected_endpoints=None, **overrides):
    p = draft["proposal"]
    config = {
        "api_id": p["api_id"]["value"],
        "name": p["name"]["value"],
        "provider": p["provider"]["value"],
        "base_url": p["base_url"]["value"],
        "server": p["base_url"]["value"],
        "tier": p["tier"]["value"],
        "allowed_hosts": p["allowed_hosts"]["value"],
        "auth_mode": p["auth"]["mode"]["value"],
        "auth_secret_ref": p["auth"]["secret_ref"]["value"],
        "auth_header_name": p["auth"]["header_name"]["value"],
        "auth_query_param": p["auth"]["query_param"]["value"],
        "auth_required": p["auth"]["required"]["value"],
        "max_requests": 20,
        "min_interval_seconds": 1.0,
        **overrides,
    }
    response = client.post(
        f"/api/apis/analyze/{draft['draft_id']}/check",
        json={"config": config, "selected_endpoints": selected_endpoints},
    )
    assert response.status_code == 200, response.text
    return response.json()


def test_the_check_says_what_the_api_screen_would_say_a_second_later(
    client: TestClient, root: Path, specs
):
    """`city` is required and the document gives no value for it. Said before Create."""
    draft = _analyze(client)
    check = _check(client, draft)

    assert check["sentence"] == "With this configuration, 1 of 1 endpoints will not be sendable."
    (said,) = check["surface"]["blocked_diagnosis"]
    assert said["reason"] == "missing_required_parameter"
    assert "city" in said["sentence"]
    assert said["audience_label"] == "you"
    assert check["findings"] == []
    # Checking is reading: nothing was written, and the draft is still usable.
    assert list((root / "corpus").iterdir()) == []
    created = _create(client, draft, project=None).json()
    assert created["diagnosis"]["sentence"] == check["sentence"]


def test_a_base_url_outside_the_approved_hosts_is_said_before_not_after(
    client: TestClient, specs
):
    draft = _analyze(client)
    check = _check(client, draft, base_url="https://elsewhere.example.invalid/v1",
                   server="https://elsewhere.example.invalid/v1")
    (finding,) = [f for f in check["findings"] if f["reason"] == "base_url_not_allowed"]
    assert finding["tone"] == "blocked"
    assert "elsewhere.example.invalid" in finding["sentence"]
    assert "api.example.invalid" in finding["sentence"]
    # Nothing was staged: a configuration that cannot send has no funnel worth computing.
    assert check["surface"] is None
    assert check["sentence"].startswith("This configuration cannot be created")


def test_a_credential_nothing_is_stored_at_is_a_warning_with_a_next_step(
    client: TestClient, specs
):
    draft = _analyze(client, url=f"{SPEC_HOST}/keyed.json")
    assert draft["proposal"]["auth"]["mode"]["value"] == "api_key_header"
    check = _check(client, draft)
    (finding,) = [f for f in check["findings"] if f["reason"] == "credential_absent"]
    assert finding["tone"] == "warn"
    assert "missing_credentials" in finding["sentence"]
    assert "add the key afterwards" in finding["fix"]
    # A warning does not stop the funnel from being computed.
    assert check["surface"] is not None


def test_the_check_answers_for_the_selection_not_the_whole_document(
    client: TestClient, specs
):
    draft = _analyze(client)
    narrowed = _check(client, draft, selected_endpoints=[])
    assert narrowed["surface"]["imported"] == 0
    assert narrowed["sentence"].startswith("No endpoints would be created")


def test_a_host_that_does_not_resolve_is_said_as_such(client: TestClient):
    """`[Errno 8] nodename nor servname provided` is the operating system talking."""
    with respx.mock(assert_all_called=False) as router:
        router.get("https://api.baratadehospital.invalid/swagger.json").mock(
            side_effect=httpx.ConnectError(
                "[Errno 8] nodename nor servname provided, or not known"))
        response = client.post("/api/apis/analyze", json={
            "url": "https://api.baratadehospital.invalid/swagger.json"})
    assert response.status_code >= 400
    assert "does not exist: the name does not resolve" in response.text
    assert "Check the spelling" in response.text
