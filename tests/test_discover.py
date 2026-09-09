"""Adding an API Forge API does not hold yet.

The claim these tests exist to protect is the one in §3 of the brief:

    acquiring a description of an API is not permission to call one.

:func:`test_the_specifications_own_host_is_not_proposed_as_an_allowed_host` is
the load-bearing one. Every corpus entry written by hand lists the host its
specification came from, because a person adding one reaches for the allowlist
when acquisition fails. Acquisition does not consult the allowlist at all, so
copying that habit into a wizard would widen the *execution* boundary every
time somebody pasted a URL.
"""

from __future__ import annotations

import json
from pathlib import Path

import httpx
import pytest
import respx
import yaml

from lab.acquire.registry import CorpusRole, Curation, load_api
from lab.bench.registry import load_bench_api
from lab.core.context import Environment
from lab.core.store import KnowledgeStore
from lab.discover import (
    ApiConfig,
    DiscoveryError,
    analyse,
    api_slug,
    create_api,
    fetch_spec,
    free_api_id,
    parse_spec,
    propose,
    sniff_media_type,
)

SPEC_HOST = "https://specs.example.invalid"
API_HOST = "https://api.example.invalid"

SPEC: dict = {
    "openapi": "3.0.1",
    "info": {"title": "ACME Weather API", "version": "2.4", "description": "Weather."},
    "servers": [{"url": API_HOST}],
    "paths": {
        "/forecast": {
            "get": {
                "operationId": "getForecast",
                "summary": "A forecast",
                "tags": ["weather"],
                "parameters": [
                    {"name": "city", "in": "query", "required": True,
                     "schema": {"type": "string"}},
                    {"name": "days", "in": "query",
                     "schema": {"type": "integer", "default": 3}},
                ],
                "responses": {
                    "200": {
                        "description": "ok",
                        "content": {"application/json": {
                            "schema": {"type": "object",
                                       "properties": {"temp": {"type": "number"}}}}},
                    },
                    "404": {"description": "no such city"},
                },
            }
        },
        "/stations": {"get": {"operationId": "listStations", "responses": {}}},
    },
}


def _spec(**overrides) -> dict:
    return {**SPEC, **overrides}


def _doc(raw: dict):
    return parse_spec(json.dumps(raw).encode())


@pytest.fixture
def upstream():
    with respx.mock(assert_all_called=False) as router:
        router.get(f"{SPEC_HOST}/openapi.json").mock(
            return_value=httpx.Response(200, json=SPEC)
        )
        yield router


# ---------------------------------------------------------------------------
# Discovery
# ---------------------------------------------------------------------------


def test_a_json_specification_is_fetched_and_parsed(upstream):
    data, media_type = fetch_spec(f"{SPEC_HOST}/openapi.json")
    assert b"ACME" in data
    assert "json" in media_type
    assert parse_spec(data).openapi_version == "3.0.1"


def test_a_yaml_specification_is_parsed_by_the_same_reader():
    """One parser. `OpenAPIDocument` already reads both, so nothing is added."""
    doc = parse_spec(yaml.safe_dump(SPEC).encode())
    assert doc.openapi_version == "3.0.1"
    assert analyse(doc).operation_count == 2


def test_a_relative_server_is_resolved_against_the_specifications_own_location():
    """OpenAPI's own Petstore is written this way; unresolved it yields no host.

    The resolution can make the API's host the same as the specification's --
    which is the document saying so, not Forge API widening anything. It is
    reported as a warning and still has to be approved.
    """
    doc = _doc(_spec(servers=[{"url": "/api/v3"}]))
    a = analyse(doc, spec_url=f"{SPEC_HOST}/api/v3/openapi.json")
    assert a.servers == (f"{SPEC_HOST}/api/v3",)
    assert any("relative server" in w for w in a.warnings)


def test_a_relative_server_with_no_specification_url_is_reported_not_guessed():
    a = analyse(_doc(_spec(servers=[{"url": "/api/v3"}])))
    assert a.servers == ()
    assert any("no specification URL" in w for w in a.warnings)


def test_swagger_2_is_read_including_its_host_style_servers():
    doc = parse_spec(json.dumps({
        "swagger": "2.0",
        "info": {"title": "Old API", "version": "1"},
        "host": "api.example.invalid",
        "basePath": "/v1",
        "schemes": ["https"],
        "paths": {"/things": {"get": {"responses": {}}}},
    }).encode())
    analysis = analyse(doc)
    assert analysis.openapi_version == "2.0"
    assert analysis.servers == ("https://api.example.invalid/v1",)


@pytest.mark.parametrize("url", ["file:///etc/passwd", "ftp://x/y", "not-a-url", ""])
def test_a_non_http_url_is_refused(url: str):
    with pytest.raises(DiscoveryError):
        fetch_spec(url)


def test_an_unreachable_url_is_refused_readably():
    with respx.mock:
        respx.get(f"{SPEC_HOST}/gone").mock(return_value=httpx.Response(404))
        # Said for the person who typed it: the host answers, the path does not.
        with pytest.raises(DiscoveryError, match="nothing is at .*/gone \\(404\\)"):
            fetch_spec(f"{SPEC_HOST}/gone")


def test_a_document_that_is_not_json_or_yaml_is_refused():
    with pytest.raises(DiscoveryError, match="not valid JSON or YAML"):
        parse_spec(b"{[this is neither")


def test_a_document_with_no_paths_is_refused():
    with pytest.raises(DiscoveryError, match="declares no 'paths'"):
        parse_spec(json.dumps({"openapi": "3.0.0", "info": {}, "paths": {}}).encode())


def test_a_document_that_is_not_openapi_at_all_is_refused():
    with pytest.raises(DiscoveryError, match="not an OpenAPI specification"):
        parse_spec(json.dumps({"paths": {"/a": {"get": {}}}}).encode())


# ---------------------------------------------------------------------------
# Analysis
# ---------------------------------------------------------------------------


def test_analysis_transcribes_what_the_document_says():
    a = analyse(_doc(SPEC))
    assert a.title == "ACME Weather API"
    assert a.api_version == "2.4"
    assert a.servers == (API_HOST,)
    assert a.path_count == 2
    assert a.operation_count == 2
    assert a.methods == {"GET": 2}


def test_a_document_that_declares_nothing_says_so_rather_than_guessing():
    a = analyse(_doc({
        "openapi": "3.0.0", "info": {}, "paths": {"/a": {"get": {"responses": {}}}},
    }))
    assert a.title is None
    assert a.servers == ()
    assert a.schemes == ()
    assert any("declares no servers" in w for w in a.warnings)


@pytest.mark.parametrize(
    ("scheme", "support", "mode"),
    [
        ({"type": "apiKey", "in": "header", "name": "X-API-Key"},
         "supported", "api_key_header"),
        ({"type": "apiKey", "in": "query", "name": "key"},
         "supported", "api_key_query"),
        ({"type": "http", "scheme": "bearer"}, "supported", "bearer"),
        ({"type": "http", "scheme": "basic"}, "unsupported", None),
        ({"type": "oauth2", "flows": {}}, "unsupported", None),
        ({"type": "openIdConnect"}, "unsupported", None),
        ({"type": "apiKey", "in": "cookie", "name": "sid"}, "unsupported", None),
        ({"type": "somethingNew"}, "ambiguous", None),
    ],
)
def test_security_schemes_are_classified_for_execution(scheme, support, mode):
    """Four states, never two. §9: supported / unsupported / ambiguous / absent."""
    a = analyse(_doc(_spec(components={"securitySchemes": {"s": scheme}})))
    assert a.schemes[0].support == support
    assert (str(a.schemes[0].mode) if a.schemes[0].mode else None) == mode


# ---------------------------------------------------------------------------
# The proposal
# ---------------------------------------------------------------------------


def test_the_specifications_own_host_is_not_proposed_as_an_allowed_host(root: Path):
    """The whole point of §3, asserted.

    The specification lives on specs.example.invalid and the API on
    api.example.invalid. Only the second may be contacted at runtime; the first
    was merely downloaded from, and acquisition never consults this list.
    """
    analysis = analyse(_doc(SPEC))
    proposal = propose(analysis, api_id="acme_weather", name="ACME Weather API")
    assert proposal.allowed_hosts.value == ["api.example.invalid"]
    assert "specs.example.invalid" not in proposal.allowed_hosts.value


def test_defaults_are_labelled_as_defaults():
    """§4: a Forge API default must not look like something the provider said."""
    proposal = propose(analyse(_doc(SPEC)), api_id="x", name="X")
    assert proposal.base_url.origin == "detected"      # the document said it
    assert proposal.allowed_hosts.origin == "proposed"  # derived from that
    assert proposal.budget["max_requests"].origin == "default"
    assert proposal.budget["min_interval_seconds"].origin == "default"


def test_an_api_key_becomes_a_reference_never_a_value():
    analysis = analyse(_doc(_spec(components={
        "securitySchemes": {"k": {"type": "apiKey", "in": "header", "name": "X-API-Key"}}
    })))
    auth = propose(analysis, api_id="acme_weather", name="X").auth
    assert auth["mode"]["value"] == "api_key_header"
    assert auth["secret_ref"]["value"] == "acme_weather/api-key"
    assert auth["header_name"]["value"] == "X-API-Key"
    assert auth["env_var"] == "ACME_WEATHER_API_KEY"
    assert "value" not in str(auth).lower() or "sekrit" not in str(auth)


def test_oauth2_is_detected_reported_and_left_unexecutable():
    """Created, not refused: the unauthenticated response is still an observation."""
    analysis = analyse(_doc(_spec(components={
        "securitySchemes": {"o": {"type": "oauth2", "flows": {}}}
    })))
    auth = propose(analysis, api_id="x", name="X").auth
    assert auth["executable"] is False
    assert auth["mode"]["value"] == "none"
    assert auth["secret_ref"]["value"] is None
    assert "oauth2" in auth["note"]


def test_tier_reflects_whether_a_usable_credential_was_declared():
    plain = propose(analyse(_doc(SPEC)), api_id="x", name="X")
    keyed = propose(analyse(_doc(_spec(components={
        "securitySchemes": {"k": {"type": "apiKey", "in": "header", "name": "K"}}
    }))), api_id="x", name="X")
    assert plain.tier.value == "A"
    assert keyed.tier.value == "B"


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("ACME Weather API", "acme_weather"),
        ("Open-Meteo", "open_meteo"),
        ("  Spaces  ", "spaces"),
        ("REST service", "rest_service"),
        ("!!!", "untitled"),
    ],
)
def test_api_slug_follows_the_corpus_convention(name: str, expected: str):
    """Snake case, like every id already in corpus/. Not the project slug."""
    assert api_slug(name) == expected


def test_an_id_already_in_the_corpus_is_never_reused(root: Path):
    (root / "corpus" / "acme_weather").mkdir(parents=True)
    assert free_api_id(root, "ACME Weather API") == "acme_weather_2"


# ---------------------------------------------------------------------------
# Creation
# ---------------------------------------------------------------------------


def _config(**overrides) -> ApiConfig:
    base = {
        "api_id": "acme_weather",
        "name": "ACME Weather API",
        "provider": "ACME",
        "base_url": API_HOST,
        "allowed_hosts": ("api.example.invalid",),
    }
    return ApiConfig(**{**base, **overrides})


def _create(root: Path, **overrides):
    return create_api(
        root=root,
        config=_config(**overrides),
        spec_bytes=json.dumps(SPEC).encode(),
        spec_uri=f"{SPEC_HOST}/openapi.json",
        server=overrides.get("base_url", API_HOST),
    )


def test_creating_an_api_writes_a_loadable_corpus_entry(root: Path):
    result = _create(root)
    assert result.api_id == "acme_weather"
    assert result.endpoint_count == 2

    spec = load_api(root / "corpus" / "acme_weather" / "api.yaml")
    assert spec.name == "ACME Weather API"
    assert spec.allowed_hosts == ("api.example.invalid",)
    assert spec.budget.max_requests == 20


def test_the_endpoints_are_imported_and_indistinguishable_from_any_other(root: Path):
    _create(root)
    api = load_bench_api(root, "acme_weather")
    assert {e.id for e in api.endpoints} == {"get__forecast", "get__stations"}

    forecast = api.endpoint("get__forecast")
    assert forecast.operation.method == "GET"
    assert forecast.operation.operation_id == "getForecast"
    assert forecast.operation.server == API_HOST
    assert {p.name for p in forecast.parameters} == {"city", "days"}
    assert forecast.parameter("city").is_required is True
    # Provenance survives: the definition points back at the acquired artifact.
    assert forecast.source.kind == "openapi"
    assert forecast.source.artifact_id


def test_the_analysed_bytes_are_the_imported_bytes(root: Path):
    """One retrieval, not two. The document reviewed is the document stored."""
    result = _create(root)
    store = KnowledgeStore(root, "acme_weather")
    artifact = store.artifacts.get(result.artifact_id)
    assert artifact is not None
    assert artifact.verify(root)
    assert json.loads(artifact.read(root))["info"]["title"] == "ACME Weather API"


def test_the_chosen_server_reaches_every_endpoint(root: Path):
    """Otherwise picking the second server would be silently reversed.

    `operation.server` outranks `base_url` in the planner, so a server choice
    that only moved `base_url` would leave every request going to the first
    server the document happened to list.
    """
    other = "https://sandbox.example.invalid"
    create_api(
        root=root,
        config=_config(base_url=other, allowed_hosts=("sandbox.example.invalid",)),
        spec_bytes=json.dumps(SPEC).encode(),
        spec_uri=f"{SPEC_HOST}/openapi.json",
        server=other,
    )
    api = load_bench_api(root, "acme_weather")
    assert all(e.operation.server == other for e in api.endpoints)


def test_an_existing_api_is_never_overwritten(root: Path):
    _create(root)
    with pytest.raises(DiscoveryError, match="already exists"):
        _create(root)
    # And the first one is untouched.
    assert load_bench_api(root, "acme_weather").endpoints


def test_a_configuration_that_does_not_validate_leaves_nothing_behind(root: Path):
    """§6: no half-created API. The host allowlist must cover the base URL."""
    with pytest.raises(DiscoveryError, match="not valid"):
        _create(root, allowed_hosts=("somewhere.else.invalid",))
    assert not (root / "corpus" / "acme_weather").exists()
    assert not (root / "knowledge" / "acme_weather").exists()


def test_a_specification_with_no_usable_operations_leaves_nothing_behind(root: Path):
    with pytest.raises(DiscoveryError):
        create_api(
            root=root,
            config=_config(),
            spec_bytes=json.dumps({
                "openapi": "3.0.0", "info": {}, "paths": {"/a": {"description": "no verbs"}},
            }).encode(),
            spec_uri=f"{SPEC_HOST}/openapi.json",
        )
    assert not (root / "corpus" / "acme_weather").exists()


def test_cleanup_cannot_touch_an_api_it_did_not_create(root: Path):
    """The safety property under the cleanup: an existing id is refused first."""
    existing = root / "corpus" / "acme_weather"
    (existing / "endpoints").mkdir(parents=True)
    (existing / "api.yaml").write_text("id: acme_weather\n", encoding="utf-8")

    with pytest.raises(DiscoveryError, match="already exists"):
        _create(root)
    assert (existing / "api.yaml").read_text("utf-8") == "id: acme_weather\n"


@pytest.mark.parametrize(
    ("field", "value", "match"),
    [
        ("allowed_hosts", (), "allowed host"),
        ("base_url", "", "base URL"),
        ("name", "  ", "name"),
        ("max_requests", 0, "at least one request"),
    ],
)
def test_an_unusable_configuration_is_refused_before_anything_is_written(
    root: Path, field: str, value, match: str
):
    with pytest.raises(DiscoveryError, match=match):
        _create(root, **{field: value})
    assert not (root / "corpus" / "acme_weather").exists()


# ---------------------------------------------------------------------------
# An uploaded specification
# ---------------------------------------------------------------------------


def _create_uploaded(root: Path, data: bytes, media_type: str):
    """Creation from bytes with no URL behind them. `spec_uri=None` is upload."""
    return create_api(
        root=root, config=_config(), spec_bytes=data, spec_uri=None,
        media_type=media_type, server=API_HOST,
    )


@pytest.mark.parametrize(
    ("data", "expected"),
    [
        (json.dumps(SPEC).encode(), "application/json"),
        (yaml.safe_dump(SPEC).encode(), "application/yaml"),
        (b"openapi: 3.0.0\npaths: {}\n", "application/yaml"),
    ],
)
def test_the_media_type_comes_from_the_bytes_not_a_filename(data: bytes, expected: str):
    """So nothing about the uploader's machine is needed to read the document."""
    assert sniff_media_type(data) == expected


def test_an_uploaded_specification_is_declared_as_a_local_source(root: Path):
    """No URL to record, so it names the bytes it was written to instead.

    The path is derived from the digest. The file's own name, and where it sat
    on somebody's machine, are absent because they never reached this process.
    """
    data = json.dumps(SPEC).encode()
    _create_uploaded(root, data, "application/json")

    raw = yaml.safe_load(
        (root / "corpus" / "acme_weather" / "api.yaml").read_text("utf-8")
    )
    source = raw["sources"][0]
    assert source["local"] is True
    assert source["kind"] == "openapi"
    assert source["uri"].startswith("sources/openapi-")
    assert source["uri"].endswith(".json")
    # The declared path is the file that was actually written.
    assert (root / "corpus" / "acme_weather" / source["uri"]).exists()


def test_nothing_about_the_uploaders_machine_is_persisted(root: Path):
    """The whole file is searched, not just the fields we remembered to check."""
    data = json.dumps(SPEC).encode()
    _create_uploaded(root, data, "application/json")
    written = (root / "corpus" / "acme_weather" / "api.yaml").read_text("utf-8")

    for leaked in ("/Users/", "/home/", "Downloads", "C:\\", "petstore.json", "file://"):
        assert leaked not in written


def test_re_acquiring_an_uploaded_specification_reproduces_the_same_artifact(root: Path):
    """`lab acquire` must be able to revalidate it without the original file.

    This is not a nicety. The knowledge store refuses two different records
    under one content-addressed id, so a stored path or media type that did not
    match what acquisition recomputes would turn `lab acquire` into an
    integrity error rather than a no-op.
    """
    from lab.acquire.fetch import acquire_all

    data = json.dumps(SPEC).encode()
    result = _create_uploaded(root, data, "application/json")

    spec = load_api(root / "corpus" / "acme_weather" / "api.yaml")
    store = KnowledgeStore(root, "acme_weather")
    again = acquire_all(root=root, spec=spec, store=store)
    store.commit()

    assert len(again) == 1
    assert again[0].artifact.id == result.artifact_id
    assert len(list(store.artifacts)) == 1
    assert again[0].artifact.verify(root)


def test_an_uploaded_specification_imports_the_same_endpoints_as_a_fetched_one(
    root: Path, tmp_path: Path
):
    """The convergence claim, checked against the two artefacts side by side."""
    data = json.dumps(SPEC).encode()
    _create_uploaded(root, data, "application/json")

    other = tmp_path / "fetched"
    other.mkdir()
    create_api(root=other, config=_config(), spec_bytes=data,
               spec_uri=f"{SPEC_HOST}/openapi.json", server=API_HOST)

    uploaded = load_bench_api(root, "acme_weather")
    fetched = load_bench_api(other, "acme_weather")
    assert {e.id for e in uploaded.endpoints} == {e.id for e in fetched.endpoints}
    assert [e.operation.server for e in uploaded.endpoints] == \
           [e.operation.server for e in fetched.endpoints]


def test_a_relative_server_cannot_be_resolved_from_an_upload(root: Path):
    """Reported, never invented.

    A relative server means "relative to where this document was served from",
    and an uploaded document was not served from anywhere. Guessing a host from
    a local file is exactly the silent widening the flow exists to prevent, so
    the operator supplies the base URL instead.
    """
    a = analyse(_doc(_spec(servers=[{"url": "/api/v3"}])), spec_url=None)
    assert a.servers == ()
    proposal = propose(a, api_id="x", name="X")
    assert proposal.base_url.value == ""
    assert proposal.allowed_hosts.value == []


def test_a_created_api_is_marked_user_and_declares_no_coverage(root: Path):
    """It was added to be called, not selected to fill a behavioural cell.

    The absence of `coverage` means "not in the curated corpus". It must not be
    written as `coverage: unknown`, which would say something quite different --
    that a cell was investigated and came back indeterminate.
    """
    _create(root)
    raw = yaml.safe_load(
        (root / "corpus" / "acme_weather" / "api.yaml").read_text("utf-8")
    )
    assert raw["curation"] == "user"
    assert "coverage" not in raw

    spec = load_api(root / "corpus" / "acme_weather" / "api.yaml")
    assert spec.curation is Curation.USER
    assert spec.coverage == {}


def test_a_created_api_gets_no_relaxation_of_any_safety_rule(root: Path):
    """`user` exempts it from coverage. From nothing else."""
    _create(root)
    spec = load_api(root / "corpus" / "acme_weather" / "api.yaml")
    assert spec.allowed_methods() == frozenset({"GET", "HEAD", "OPTIONS"})
    assert spec.write_methods == ()
    assert spec.role is CorpusRole.DEVELOPMENT  # the guard's axis is untouched
    assert spec.environment is Environment.PRODUCTION
    assert spec.budget.max_requests == 20


def test_no_secret_value_can_reach_the_written_api_yaml(root: Path):
    """A credential is named by reference. There is no field for a value."""
    _create(root, auth_mode="api_key_header", auth_secret_ref="acme_weather/api-key",
            auth_header_name="X-API-Key", tier="B")
    raw = yaml.safe_load(
        (root / "corpus" / "acme_weather" / "api.yaml").read_text("utf-8")
    )
    assert raw["auth"]["secret_ref"] == "acme_weather/api-key"
    assert "value" not in raw["auth"]
    assert "token" not in raw["auth"]
    assert "key" not in raw["auth"] or raw["auth"].get("key") is None
