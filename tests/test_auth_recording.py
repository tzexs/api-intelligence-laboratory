"""What the evidence says about the credential a request carried.

One boolean, and it has to be right for every way a credential can travel.
Findings from the Etapa A validation: Open Charge Map sends its key as
``?key=``, the request was recorded with ``auth_present: false``, and the
interface rendered "no credential" beside a 403 that the provider returned
*because the key was rejected*. "The key was never sent" and "the key was sent
and refused" are opposite next actions, and the evidence asserted the first
while the URL in the same record showed ``key=[REDACTED]``.

The second concern here is narrower and worse. ``auth_scheme`` used to be the
first whitespace-delimited token of the ``Authorization`` header. For
``mode: bearer`` that is ``Bearer``. For ``mode: api_key_header`` with the
default header name it is **the entire key**, and that field never passed
through the redactor.
"""

from __future__ import annotations

import json
from pathlib import Path

import httpx
import pytest
import respx
import yaml
from fastapi.testclient import TestClient

from lab.core.context import Environment
from lab.core.redaction import Redactor
from lab.runtime.auth import AuthConfig, AuthMode, CredentialState
from lab.runtime.budget import RequestBudget
from lab.runtime.client import LabClient
from lab.runtime.ratelimit import RateLimiter
from lab.runtime.recorder import Recorder
from lab.workbench.app import create_app

SECRET = "sk_live_a1b2c3d4e5f6g7h8"
BASE = "https://api.demo.invalid"


def _client(root: Path, auth: AuthConfig) -> tuple[LabClient, Recorder]:
    recorder = Recorder(
        root=root,
        api_id="demo",
        environment=Environment.SIMULATED,
        redactor=Redactor(),
        base_dir=root / "evidence",
    )
    return (
        LabClient(
            api_id="demo",
            environment=Environment.SIMULATED,
            budget=RequestBudget(max_requests=4, allowed_hosts=frozenset({"api.demo.invalid"})),
            recorder=recorder,
            redactor=recorder.redactor,
            auth=auth,
            limiter=RateLimiter(min_interval_seconds=0.0),
        ),
        recorder,
    )


# ---------------------------------------------------------------------------
# auth_present is about the credential, not about one header name
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("auth", "expected_scheme", "where"),
    [
        (
            AuthConfig(mode=AuthMode.BEARER, env_var="DEMO_TOKEN", scheme="Bearer"),
            "Bearer",
            "the Authorization header",
        ),
        (
            AuthConfig(mode=AuthMode.BEARER, env_var="DEMO_TOKEN", scheme="Token"),
            "Token",
            "the Authorization header with a non-default scheme (OCPI)",
        ),
        (
            AuthConfig(
                mode=AuthMode.API_KEY_HEADER, env_var="DEMO_TOKEN", header_name="X-API-Key"
            ),
            "api_key_header:X-API-Key",
            "a custom header",
        ),
        (
            AuthConfig(mode=AuthMode.API_KEY_HEADER, env_var="DEMO_TOKEN"),
            "api_key_header:Authorization",
            "a bare Authorization header with no scheme prefix",
        ),
        (
            AuthConfig(mode=AuthMode.API_KEY_QUERY, env_var="DEMO_TOKEN", query_param="key"),
            "api_key_query:key",
            "a query parameter (Open Charge Map)",
        ),
    ],
)
def test_an_attached_credential_is_recorded_as_present_however_it_travelled(
    root: Path, monkeypatch, auth: AuthConfig, expected_scheme: str, where: str
):
    monkeypatch.setenv("DEMO_TOKEN", SECRET)
    client, recorder = _client(root, auth)
    with respx.mock(assert_all_called=False) as router:
        router.get(f"{BASE}/things").mock(return_value=httpx.Response(200, json={}))
        with client:
            interaction = client.get(f"{BASE}/things")

    assert interaction.request.auth_present is True, f"credential sent via {where}"
    assert interaction.request.auth_scheme == expected_scheme
    assert SECRET not in interaction.model_dump_json()


def test_no_credential_is_recorded_as_absent(root: Path, monkeypatch):
    monkeypatch.delenv("DEMO_TOKEN", raising=False)
    client, _ = _client(root, AuthConfig(mode=AuthMode.BEARER, env_var="DEMO_TOKEN"))
    with respx.mock(assert_all_called=False) as router:
        router.get(f"{BASE}/things").mock(return_value=httpx.Response(200, json={}))
        with client:
            interaction = client.get(f"{BASE}/things")

    assert interaction.request.auth_present is False
    assert interaction.request.auth_scheme is None


def test_an_api_needing_no_authentication_records_no_credential(root: Path):
    client, _ = _client(root, AuthConfig(mode=AuthMode.NONE))
    with respx.mock(assert_all_called=False) as router:
        router.get(f"{BASE}/things").mock(return_value=httpx.Response(200, json={}))
        with client:
            interaction = client.get(f"{BASE}/things")

    assert interaction.request.auth_present is False
    assert interaction.request.auth_scheme is None


def test_the_absent_credential_state_records_no_credential(root: Path, monkeypatch):
    """The unauthenticated probe must not claim to have carried a key."""
    monkeypatch.setenv("DEMO_TOKEN", SECRET)
    client, _ = _client(root, AuthConfig(mode=AuthMode.BEARER, env_var="DEMO_TOKEN"))
    with respx.mock(assert_all_called=False) as router:
        router.get(f"{BASE}/things").mock(return_value=httpx.Response(401, json={}))
        with client:
            interaction = client.get(f"{BASE}/things", credential=CredentialState.ABSENT)

    assert interaction.request.auth_present is False


def test_the_invalid_credential_state_records_a_credential_as_present(
    root: Path, monkeypatch
):
    """A deliberately-wrong key is still a key: a 401 here means "rejected"."""
    monkeypatch.setenv("DEMO_TOKEN", SECRET)
    client, _ = _client(root, AuthConfig(mode=AuthMode.BEARER, env_var="DEMO_TOKEN"))
    with respx.mock(assert_all_called=False) as router:
        router.get(f"{BASE}/things").mock(return_value=httpx.Response(401, json={}))
        with client:
            interaction = client.get(f"{BASE}/things", credential=CredentialState.INVALID)

    assert interaction.request.auth_present is True


# ---------------------------------------------------------------------------
# The scheme label can never be a secret
# ---------------------------------------------------------------------------


def test_the_scheme_label_comes_from_configuration_and_never_from_a_header_value(
    root: Path, monkeypatch
):
    """The regression this fix exists for, at its worst.

    ``api_key_header`` with the default header name sends the bare key as the
    whole ``Authorization`` value. Deriving the "scheme" from that value --
    which is what the recorder used to do -- makes the recorded scheme the key
    itself, in a field that never passed through the redactor.
    """
    monkeypatch.setenv("DEMO_TOKEN", SECRET)
    auth = AuthConfig(mode=AuthMode.API_KEY_HEADER, env_var="DEMO_TOKEN")
    headers, _ = auth.apply()
    assert headers["Authorization"] == SECRET, "the header value is the bare key"
    # The old inference, reproduced, to show what it would have recorded.
    assert headers["Authorization"].split(" ", 1)[0] == SECRET

    client, _ = _client(root, auth)
    with respx.mock(assert_all_called=False) as router:
        router.get(f"{BASE}/things").mock(return_value=httpx.Response(200, json={}))
        with client:
            interaction = client.get(f"{BASE}/things")

    assert interaction.request.auth_scheme == "api_key_header:Authorization"
    assert SECRET not in json.dumps(interaction.model_dump(mode="json"))


def test_the_scheme_is_scrubbed_even_if_a_caller_passes_a_secret(root: Path):
    """Defence in depth: this field must not be the one that skips the redactor."""
    redactor = Redactor()
    redactor.register(SECRET)
    recorder = Recorder(
        root=root, api_id="demo", environment=Environment.SIMULATED,
        redactor=redactor, base_dir=root / "evidence",
    )
    interaction = recorder.record(
        method="GET", url=f"{BASE}/things", request_headers={}, status=200,
        response_headers={}, body=b"{}", elapsed_ms=1.0,
        started_at=recorder.manifest.started_at,
        auth_present=True, auth_scheme=SECRET,
    )
    assert interaction.request.auth_scheme == "[REDACTED]"


# ---------------------------------------------------------------------------
# Open Charge Map, as an integration case. Nothing here is OCM-specific.
# ---------------------------------------------------------------------------

OCM_LIKE = {
    "id": "demo",
    "provider": "Demo",
    "name": "An API that authenticates by query parameter",
    "tier": "B",
    "base_url": BASE,
    "allowed_hosts": ["api.demo.invalid"],
    "auth": {
        "mode": "api_key_query",
        "query_param": "key",
        "secret_ref": "demo/api-key",
        "required": False,
    },
    "budget": {"max_requests": 5, "min_interval_seconds": 0.0},
}

ENDPOINT = {
    "id": "get__poi",
    "source": {"kind": "openapi", "artifact_id": "src_demo"},
    "operation": {"method": "GET", "path": "/poi", "server": BASE},
    "parameters": [],
    "responses": [{"status": "200", "media_types": ["application/json"]}],
    "declared": {},
    "runtime": {},
}


@pytest.fixture
def corpus(root: Path) -> Path:
    target = root / "corpus" / "demo"
    (target / "endpoints").mkdir(parents=True, exist_ok=True)
    (target / "api.yaml").write_text(yaml.safe_dump(OCM_LIKE), encoding="utf-8")
    (target / "endpoints" / "get__poi.yaml").write_text(
        yaml.safe_dump(ENDPOINT), encoding="utf-8"
    )
    return root


def test_a_query_parameter_credential_reaches_evidence_as_present_and_redacted(
    corpus: Path, monkeypatch
):
    """The exact case the validation caught, end to end through the workbench."""
    monkeypatch.setenv("DEMO_API_KEY", SECRET)
    client = TestClient(create_app(corpus))

    with respx.mock(assert_all_called=False) as router:
        route = router.get(f"{BASE}/poi").mock(
            return_value=httpx.Response(403, text="Invalid API key.")
        )
        body = client.post(
            "/api/apis/demo/endpoints/get__poi/execute", json={"experiments": ["basic"]}
        ).json()

    # The credential really did travel.
    assert route.calls[0].request.url.params["key"] == SECRET

    interaction = body["interactions"][0]
    assert interaction["request"]["auth_present"] is True, (
        "a 403 beside 'no credential' reads as 'the key was never sent'; it was sent "
        "and rejected, which is a different problem with a different fix"
    )
    assert interaction["request"]["auth_scheme"] == "api_key_query:key"
    # …and it is nowhere to be seen.
    assert "key=%5BREDACTED%5D" in interaction["request"]["url"]
    assert SECRET not in json.dumps(body)

    run_dir = corpus / "evidence" / "demo" / body["run_id"]
    for path in run_dir.iterdir():
        assert SECRET not in path.read_text("utf-8"), f"{path.name} holds the credential"


def test_the_workbench_still_has_no_access_to_the_value(corpus: Path, monkeypatch):
    monkeypatch.setenv("DEMO_API_KEY", SECRET)
    client = TestClient(create_app(corpus))
    surfaces = [
        client.get("/api/apis").json(),
        client.get("/api/apis/demo").json(),
        client.get("/api/apis/demo/overview").json(),
        client.get("/api/apis/demo/surface").json(),
        client.get("/api/apis/demo/endpoints/get__poi").json(),
        client.post("/api/apis/demo/endpoints/get__poi/preview", json={}).json(),
    ]
    for body in surfaces:
        assert SECRET not in json.dumps(body)
    assert surfaces[1]["auth"]["credential"]["status"] == "present"


# ---------------------------------------------------------------------------
# A dead end is observed once, not twice
# ---------------------------------------------------------------------------


def test_a_uniformly_failing_endpoint_is_not_re_requested_by_an_analysis(
    corpus: Path, monkeypatch
):
    """``basic`` then ``shape`` cost two identical 403s. It should cost one.

    The failed response is still *inspected* -- the ``not_json`` / ``text/plain``
    / 403 shape is a real observation -- it is simply inspected from the
    interaction the run already has.
    """
    monkeypatch.delenv("DEMO_API_KEY", raising=False)
    client = TestClient(create_app(corpus))

    with respx.mock(assert_all_called=False) as router:
        route = router.get(f"{BASE}/poi").mock(
            return_value=httpx.Response(403, text="You must specify an API key.")
        )
        body = client.post(
            "/api/apis/demo/endpoints/get__poi/execute",
            json={"experiments": ["basic", "shape"]},
        ).json()

    assert route.call_count == 1, "the same failure was requested twice"
    assert body["requests_spent"] == 1

    shape = next(o for o in body["observations"] if o["experiment"] == "shape")
    assert any("returned HTTP 403" in n for n in shape["notes"])
    # The error body is still characterised, and cites the interaction it used.
    assert shape["findings"]["structure"]["parse_state"] == "not_json"
    assert shape["interaction_ids"] == [body["interactions"][0]["id"]]


def test_a_successful_response_is_still_reused_without_a_second_request(
    corpus: Path, monkeypatch
):
    monkeypatch.delenv("DEMO_API_KEY", raising=False)
    client = TestClient(create_app(corpus))

    with respx.mock(assert_all_called=False) as router:
        route = router.get(f"{BASE}/poi").mock(
            return_value=httpx.Response(200, json={"items": [{"id": 1}, {"id": 2}]})
        )
        body = client.post(
            "/api/apis/demo/endpoints/get__poi/execute",
            json={"experiments": ["basic", "shape"]},
        ).json()

    assert route.call_count == 1
    shape = next(o for o in body["observations"] if o["experiment"] == "shape")
    assert shape["findings"]["structure"]["record_candidates"][0]["path"] == "$.items"


def test_a_mixed_history_is_not_treated_as_a_dead_end(root: Path, monkeypatch):
    """Only a *uniform* failure is terminal; one bad response is not.

    ``dead_end`` already draws this line -- a transient error must not silently
    curtail an investigation -- and ``sample`` inherits it rather than inventing
    a second rule.
    """
    from lab.acquire.registry import ApiSpec
    from lab.bench.experiments.base import Bench
    from lab.bench.model import BenchConfig, EndpointDefinition, Operation

    spec = ApiSpec.model_validate(OCM_LIKE | {"auth": {"mode": "none", "required": False}})
    endpoint = EndpointDefinition(
        id="get__poi", api_id="demo",
        operation=Operation(method="GET", path="/poi", server=BASE),
    )
    client, recorder = _client(root, AuthConfig())
    bench = Bench(
        endpoint=endpoint, spec=spec, config=BenchConfig(), auth=AuthConfig(),
        client=client, recorder=recorder, overrides={},
    )

    with respx.mock(assert_all_called=False) as router:
        router.get(f"{BASE}/poi").mock(
            side_effect=[
                httpx.Response(500, text="boom"),
                httpx.Response(200, json={"items": []}),
            ]
        )
        with client:
            first = client.get(f"{BASE}/poi")
            bench.history.append(first)
            assert bench.dead_end() == 500

            second = client.get(f"{BASE}/poi")
            bench.history.append(second)
            # Statuses differ, so nothing is terminal and `sample` reuses the
            # successful one rather than declaring the endpoint dead.
            assert bench.dead_end() is None

    observation = bench.observation("shape", "hypothesis")
    assert bench.sample(observation) is second


def test_a_credential_the_caller_attached_by_hand_is_still_a_credential(
    root: Path, monkeypatch
):
    """The field answers "did this request carry one", not "did we supply it".

    Reported by header name rather than by parsing the value, so the bare-key
    case cannot make the secret the recorded scheme.
    """
    client, _ = _client(root, AuthConfig(mode=AuthMode.NONE))
    with respx.mock(assert_all_called=False) as router:
        router.get(f"{BASE}/things").mock(return_value=httpx.Response(200, json={}))
        with client:
            interaction = client.get(
                f"{BASE}/things", headers={"Authorization": f"Bearer {SECRET}"}
            )

    assert interaction.request.auth_present is True
    assert interaction.request.auth_scheme == "header:Authorization"
    assert SECRET not in interaction.model_dump_json()
