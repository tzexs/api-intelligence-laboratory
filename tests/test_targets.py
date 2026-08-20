"""One API, several concrete connections.

An API is not a URL. OCPI is the case that forces the distinction: peers
exchange their roots and their tokens at runtime, every peer is a different root
with a different token, and the *documented surface is identical for all of
them*. A corpus that modelled connections by duplicating endpoint definitions
would hold sixteen copies per peer, and the copies would drift.

So a target carries only what differs between connections, the endpoint
definitions stay single, and the thing that has to be true is that selecting a
target changes the request without changing anything else. These tests are the
numbered contract for that, one test per clause.
"""

from __future__ import annotations

import json
from pathlib import Path

import httpx
import pytest
import respx
import yaml
from fastapi.testclient import TestClient

from lab.bench.plan import BlockReason
from lab.bench.plan import plan as build_plan
from lab.bench.registry import BenchError, load_bench_api
from lab.workbench.app import create_app

ALPHA = "https://alpha.peer.invalid"
BRAVO = "https://bravo.peer.invalid"
SPEC_SERVER = "https://spec.declared.invalid/v2"

ALPHA_TOKEN = "tok_alpha_9f3a2b1c8d7e6f5a"
BRAVO_TOKEN = "tok_bravo_1a2b3c4d5e6f7a8b"

API_YAML = {
    "id": "demo",
    "provider": "Demo",
    "name": "An API reachable at several peers",
    "tier": "B",
    "base_url": SPEC_SERVER,
    "allowed_hosts": ["spec.declared.invalid", "alpha.peer.invalid", "bravo.peer.invalid"],
    "auth": {"mode": "bearer", "env_var": "DEMO_TOKEN", "required": True},
    "budget": {"max_requests": 10, "min_interval_seconds": 0.0},
}

TARGETS_YAML = {
    "targets": [
        {
            "id": "peer-alpha",
            "base_url": ALPHA,
            "auth": {
                "mode": "bearer", "scheme": "Token",
                "secret_ref": "peer/alpha/token", "required": True,
            },
            "default_headers": {"X-Peer": "alpha"},
        },
        {
            "id": "peer-bravo",
            "base_url": BRAVO,
            "auth": {
                "mode": "bearer", "scheme": "Token",
                "secret_ref": "peer/bravo/token", "required": True,
            },
            "default_headers": {"X-Peer": "bravo"},
        },
    ]
}

#: The specification declares a server for this operation, as every
#: specification in the corpus does. If a target could not outrank that, targets
#: would be inert for every API the laboratory holds.
ENDPOINT = {
    "id": "get__cdrs",
    "source": {"kind": "openapi", "artifact_id": "src_demo"},
    "operation": {"method": "GET", "path": "/cdrs", "server": SPEC_SERVER},
    "parameters": [],
    "responses": [{"status": "200", "media_types": ["application/json"]}],
    "declared": {},
    "runtime": {},
}

#: Same API, but an operator has established that this operation lives
#: somewhere else. That statement must survive target selection.
PINNED_ENDPOINT = {
    "id": "get__pinned",
    "source": {"kind": "openapi", "artifact_id": "src_demo"},
    "operation": {"method": "GET", "path": "/pinned", "server": SPEC_SERVER},
    "parameters": [],
    "responses": [],
    "declared": {},
    "runtime": {"server": "https://spec.declared.invalid/pinned-root"},
}


def _write(root: Path, *, targets: dict | None = TARGETS_YAML, api: dict | None = None) -> Path:
    target_dir = root / "corpus" / "demo"
    (target_dir / "endpoints").mkdir(parents=True, exist_ok=True)
    (target_dir / "api.yaml").write_text(yaml.safe_dump(api or API_YAML), encoding="utf-8")
    for definition in (ENDPOINT, PINNED_ENDPOINT):
        (target_dir / "endpoints" / f"{definition['id']}.yaml").write_text(
            yaml.safe_dump(definition), encoding="utf-8"
        )
    if targets is not None:
        (target_dir / "targets.yaml").write_text(yaml.safe_dump(targets), encoding="utf-8")
    return root


@pytest.fixture
def corpus(root: Path) -> Path:
    return _write(root)


@pytest.fixture
def client(corpus: Path) -> TestClient:
    return TestClient(create_app(corpus))


@pytest.fixture
def tokens(monkeypatch):
    """Both peers' credentials, at the references their targets name."""
    monkeypatch.setenv("PEER_ALPHA_TOKEN", ALPHA_TOKEN)
    monkeypatch.setenv("PEER_BRAVO_TOKEN", BRAVO_TOKEN)
    monkeypatch.delenv("DEMO_TOKEN", raising=False)


def _plan(corpus: Path, endpoint_id: str, target_id: str | None):
    api = load_bench_api(corpus, "demo")
    target = api.target(target_id)
    return build_plan(
        endpoint=api.endpoint(endpoint_id),
        spec=api.spec,
        config=api.config,
        auth=api.auth_for(target),
        target=target,
    )


# ---------------------------------------------------------------------------
# 1. An API with no targets behaves exactly as it did before targets existed
# ---------------------------------------------------------------------------


def test_an_api_without_targets_is_unchanged(root: Path):
    _write(root, targets=None)
    api = load_bench_api(root, "demo")
    assert api.targets == ()
    assert api.target(None) is None

    plan = _plan(root, "get__cdrs", None)
    assert plan.url == f"{SPEC_SERVER}/cdrs"
    assert plan.server_source == "operation.server"
    assert plan.target is None

    client = TestClient(create_app(root))
    assert client.get("/api/apis/demo").json()["targets"] == []
    preview = client.post(
        "/api/apis/demo/endpoints/get__cdrs/preview", json={}
    ).json()
    assert preview["target"] is None
    assert preview["url"] == f"{SPEC_SERVER}/cdrs"


def test_selecting_no_target_on_an_api_that_has_them_uses_the_apis_own_config(
    corpus: Path, monkeypatch
):
    monkeypatch.setenv("DEMO_TOKEN", "tok_the_apis_own_credential")
    plan = _plan(corpus, "get__cdrs", None)
    assert plan.url == f"{SPEC_SERVER}/cdrs"
    assert plan.server_source == "operation.server"
    assert load_bench_api(corpus, "demo").auth_for(None).ref == "env:DEMO_TOKEN"


# ---------------------------------------------------------------------------
# 2 & 3. Two targets, selected independently, with different base URLs
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("target_id", "expected"),
    [("peer-alpha", f"{ALPHA}/cdrs"), ("peer-bravo", f"{BRAVO}/cdrs")],
)
def test_each_target_can_be_selected_independently(
    corpus: Path, tokens, target_id: str, expected: str
):
    plan = _plan(corpus, "get__cdrs", target_id)
    assert plan.url == expected
    assert plan.target == target_id
    assert plan.server_source == f"target:{target_id}"


def test_an_unknown_target_is_refused_readably(client: TestClient):
    body = client.post(
        "/api/apis/demo/endpoints/get__cdrs/preview", json={"target": "peer-charlie"}
    ).json()
    assert "no target 'peer-charlie'" in body["error"]
    assert "peer-alpha" in body["error"]


# ---------------------------------------------------------------------------
# 4. Each target can carry a different credential
# ---------------------------------------------------------------------------


def test_each_target_resolves_its_own_credential(corpus: Path, tokens):
    api = load_bench_api(corpus, "demo")
    alpha = api.auth_for(api.target("peer-alpha"))
    bravo = api.auth_for(api.target("peer-bravo"))

    assert alpha.ref == "peer/alpha/token"
    assert bravo.ref == "peer/bravo/token"
    assert alpha.credential().status.value == "present"
    assert bravo.credential().status.value == "present"
    # Different references, therefore different values -- and the only place
    # that difference is visible is inside the transport.
    assert alpha.secret() != bravo.secret()


def test_a_target_credential_is_attached_to_the_request_it_belongs_to(
    corpus: Path, client: TestClient, tokens
):
    sent: dict[str, str] = {}

    for target_id, token in (("peer-alpha", ALPHA_TOKEN), ("peer-bravo", BRAVO_TOKEN)):
        host = ALPHA if target_id == "peer-alpha" else BRAVO
        with respx.mock(assert_all_called=False) as router:
            route = router.get(f"{host}/cdrs").mock(
                return_value=httpx.Response(200, json={"data": []})
            )
            client.post(
                "/api/apis/demo/endpoints/get__cdrs/execute",
                json={"experiments": ["basic"], "target": target_id},
            )
        sent[target_id] = route.calls[0].request.headers["authorization"]
        assert sent[target_id] == f"Token {token}"

    assert sent["peer-alpha"] != sent["peer-bravo"]


# ---------------------------------------------------------------------------
# 5, 6, 7. The secret: never shown, never resolved to render, resolved only
#          on the transport path
# ---------------------------------------------------------------------------


def test_no_target_credential_reaches_the_ui_or_the_evidence(
    corpus: Path, client: TestClient, tokens
):
    with respx.mock(assert_all_called=False) as router:
        router.get(f"{ALPHA}/cdrs").mock(
            # The peer echoing the token back is the case redaction exists for.
            return_value=httpx.Response(200, json={"echo": ALPHA_TOKEN, "data": []})
        )
        run = client.post(
            "/api/apis/demo/endpoints/get__cdrs/execute",
            json={"experiments": ["basic", "shape"], "target": "peer-alpha"},
        ).json()

    surfaces = [
        run,
        client.get("/api/apis").json(),
        client.get("/api/apis/demo").json(),
        client.get("/api/apis/demo/targets").json(),
        client.get("/api/apis/demo/endpoints/get__cdrs?target=peer-alpha").json(),
        client.post(
            "/api/apis/demo/endpoints/get__cdrs/preview", json={"target": "peer-alpha"}
        ).json(),
    ]
    for body in surfaces:
        assert ALPHA_TOKEN not in json.dumps(body)

    run_dir = corpus / "evidence" / "demo" / run["run_id"]
    for path in run_dir.iterdir():
        assert ALPHA_TOKEN not in path.read_text("utf-8"), f"{path.name} holds the token"


def test_the_preview_never_resolves_a_target_secret(corpus: Path, monkeypatch):
    """Rendering must not fetch credentials. It reads a status, and nothing more."""
    from lab.runtime.secrets import SecretResolver, SecretState, SecretStatus, set_default_resolver

    class Counting:
        id = "env"
        cacheable = True

        def __init__(self) -> None:
            self.resolve_calls = 0

        def status(self, ref):
            return SecretState(SecretStatus.PRESENT, "counted", ref=ref.raw, provider=self.id)

        def resolve(self, ref):
            self.resolve_calls += 1
            return ALPHA_TOKEN

    provider = Counting()
    set_default_resolver(
        SecretResolver(providers={"env": provider}, default_provider="env")
    )
    client = TestClient(create_app(corpus))

    for target_id in (None, "peer-alpha", "peer-bravo"):
        client.get("/api/apis/demo").json()
        client.get("/api/apis/demo/targets").json()
        client.post(
            "/api/apis/demo/endpoints/get__cdrs/preview",
            json={"target": target_id},
        ).json()
    assert provider.resolve_calls == 0

    with respx.mock(assert_all_called=False) as router:
        router.get(f"{ALPHA}/cdrs").mock(return_value=httpx.Response(200, json={}))
        client.post(
            "/api/apis/demo/endpoints/get__cdrs/execute",
            json={"experiments": ["basic"], "target": "peer-alpha"},
        )
    assert provider.resolve_calls >= 1, "execution must go through the real resolver"


# ---------------------------------------------------------------------------
# 8. allowed_hosts still governs a target
# ---------------------------------------------------------------------------


def test_a_target_pointing_off_the_allowlist_is_refused_at_load(root: Path):
    """One allowlist. A connection file cannot widen the safety envelope."""
    _write(root, targets={
        "targets": [{"id": "rogue", "base_url": "https://elsewhere.invalid/api"}]
    })
    with pytest.raises(BenchError) as exc:
        load_bench_api(root, "demo")
    assert "elsewhere.invalid" in str(exc.value)
    assert "allowed_hosts" in str(exc.value)


def test_a_target_naming_an_unknown_secret_provider_is_refused_at_load(root: Path):
    """A typo in a provider name fails at load, not at request time.

    `aws:` and friends now resolve, so the case worth guarding is the one that
    never will: a provider nobody has written. It must be refused here rather
    than becoming an `absent` credential three screens later.
    """
    _write(root, targets={
        "targets": [{
            "id": "vaulted",
            "base_url": ALPHA,
            "auth": {"mode": "bearer", "secret_ref": "hashivault:prod/peer/token"},
        }]
    })
    with pytest.raises(BenchError) as exc:
        load_bench_api(root, "demo")
    assert "unknown secret provider" in str(exc.value)


# ---------------------------------------------------------------------------
# 9. runtime.server still outranks a target
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("target_id", [None, "peer-alpha", "peer-bravo"])
def test_an_operator_pinned_server_survives_target_selection(
    corpus: Path, tokens, target_id: str | None
):
    """The Open-Meteo fix must not be undone by choosing a connection.

    ``runtime.server`` exists because seven Open-Meteo operations are served
    from their own subdomains and no document says so. That is an operator
    statement about *this operation*, which is more specific than an operator
    statement about the connection.
    """
    plan = _plan(corpus, "get__pinned", target_id)
    assert plan.url == "https://spec.declared.invalid/pinned-root/pinned"
    assert plan.server_source == "runtime.server"
    # The connection is still recorded, even though it did not supply the root.
    assert plan.target == target_id


# ---------------------------------------------------------------------------
# 10. A new API needs no workbench code
# ---------------------------------------------------------------------------


def test_a_previously_unseen_api_with_targets_needs_no_workbench_code(
    root: Path, monkeypatch
):
    monkeypatch.setenv("NEWCO_EU_TOKEN", "tok_newco_eu_00000000")
    other = root / "corpus" / "brandnew"
    (other / "endpoints").mkdir(parents=True, exist_ok=True)
    (other / "api.yaml").write_text(yaml.safe_dump({
        "id": "brandnew", "provider": "Nobody", "name": "Never seen", "tier": "B",
        "base_url": "https://api.brandnew.invalid",
        "allowed_hosts": ["api.brandnew.invalid", "eu.brandnew.invalid"],
        "auth": {"mode": "none", "required": False},
        "budget": {"max_requests": 3, "min_interval_seconds": 0.0},
    }), encoding="utf-8")
    (other / "targets.yaml").write_text(yaml.safe_dump({"targets": [{
        "id": "eu",
        "base_url": "https://eu.brandnew.invalid/v1",
        "auth": {"mode": "api_key_header", "header_name": "X-Key",
                 "secret_ref": "newco/eu/token", "required": True},
    }]}), encoding="utf-8")
    (other / "endpoints" / "get__widgets.yaml").write_text(yaml.safe_dump({
        "id": "get__widgets",
        "source": {"kind": "openapi", "artifact_id": "src_new"},
        "operation": {"method": "GET", "path": "/widgets",
                      "server": "https://api.brandnew.invalid"},
        "parameters": [], "responses": [], "declared": {}, "runtime": {},
    }), encoding="utf-8")

    client = TestClient(create_app(root))
    listed = client.get("/api/apis/brandnew/targets").json()["targets"]
    assert [t["id"] for t in listed] == ["eu"]
    assert listed[0]["auth"]["credential"]["status"] == "present"
    assert listed[0]["auth"]["credential"]["secret_ref"] == "newco/eu/token"

    with respx.mock(assert_all_called=False) as router:
        route = router.get("https://eu.brandnew.invalid/v1/widgets").mock(
            return_value=httpx.Response(200, json={"rows": []})
        )
        run = client.post(
            "/api/apis/brandnew/endpoints/get__widgets/execute",
            json={"experiments": ["basic"], "target": "eu"},
        ).json()

    assert route.called
    assert route.calls[0].request.headers["X-Key"] == "tok_newco_eu_00000000"
    assert run["manifest"]["bench"]["target"] == "eu"
    assert "tok_newco_eu_00000000" not in json.dumps(run)


def test_no_target_identifier_appears_in_workbench_code():
    """Targets are configuration. The workbench must not learn any peer's name.

    Comments and docstrings are excluded, matching
    ``test_no_api_identifier_appears_in_workbench_code``: naming OCPI as the
    reason connections exist at all is motivation worth keeping written down.
    What must not exist is a peer name the *code* can branch on.
    """
    import io
    import tokenize

    import lab.workbench.app as app_mod
    import lab.workbench.service as service_mod

    names = ("peer-alpha", "peer_alpha", "peer-bravo", "peer_bravo", "partner",
             "production", "sandbox", "ocpi")

    for module in (app_mod, service_mod):
        source = Path(module.__file__).read_text("utf-8")
        code = " ".join(
            tok.string
            for tok in tokenize.generate_tokens(io.StringIO(source).readline)
            if tok.type not in (tokenize.COMMENT, tokenize.STRING)
        ).lower()
        for name in names:
            assert name not in code, (
                f"{module.__name__} references {name!r} in executable code: a target "
                f"is configuration and the workbench must not know which ones exist"
            )


# ---------------------------------------------------------------------------
# 11 & 12. The same endpoint, two connections, two separable runs
# ---------------------------------------------------------------------------


def test_one_endpoint_definition_serves_both_targets(corpus: Path, client: TestClient, tokens):
    """The clause that makes targets worth having: no duplication per peer."""
    definitions = list((corpus / "corpus" / "demo" / "endpoints").glob("*.yaml"))
    assert len(definitions) == 2, "one file per operation, not one per operation per peer"

    runs = {}
    for target_id, host in (("peer-alpha", ALPHA), ("peer-bravo", BRAVO)):
        with respx.mock(assert_all_called=False) as router:
            router.get(f"{host}/cdrs").mock(
                return_value=httpx.Response(200, json={"data": [{"id": target_id}]})
            )
            runs[target_id] = client.post(
                "/api/apis/demo/endpoints/get__cdrs/execute",
                json={"experiments": ["basic"], "target": target_id},
            ).json()

    assert runs["peer-alpha"]["run_id"] != runs["peer-bravo"]["run_id"]
    for target_id, host in (("peer-alpha", ALPHA), ("peer-bravo", BRAVO)):
        run = runs[target_id]
        assert run["manifest"]["bench"]["target"] == target_id
        assert run["manifest"]["bench"]["target_base_url"] == host
        assert run["interactions"][0]["request"]["url"].startswith(host)
        # …and the observation's own plan record says so too, so a run read
        # back from disk needs no manifest to answer "which peer was this?".
        assert run["observations"][0]["plans"][0]["target"] == target_id


def test_the_run_history_distinguishes_the_two_connections(
    corpus: Path, client: TestClient, tokens
):
    for target_id, host in (("peer-alpha", ALPHA), ("peer-bravo", BRAVO)):
        with respx.mock(assert_all_called=False) as router:
            router.get(f"{host}/cdrs").mock(return_value=httpx.Response(200, json={}))
            client.post(
                "/api/apis/demo/endpoints/get__cdrs/execute",
                json={"experiments": ["basic"], "target": target_id},
            )

    runs = client.get("/api/apis/demo/runs", params={"endpoint": "get__cdrs"}).json()["runs"]
    assert len(runs) == 2
    recorded = set()
    for row in runs:
        detail = client.get(f"/api/apis/demo/runs/{row['run_id']}").json()
        recorded.add(detail["manifest"]["bench"]["target"])
    assert recorded == {"peer-alpha", "peer-bravo"}


# ---------------------------------------------------------------------------
# 13. The tri-state survives per target
# ---------------------------------------------------------------------------


def test_a_targets_credential_keeps_the_three_states(corpus: Path, monkeypatch):
    """Present, absent and unresolved, per connection and never merged."""
    monkeypatch.setenv("PEER_ALPHA_TOKEN", ALPHA_TOKEN)
    monkeypatch.delenv("PEER_BRAVO_TOKEN", raising=False)
    client = TestClient(create_app(corpus))

    by_id = {t["id"]: t for t in client.get("/api/apis/demo/targets").json()["targets"]}
    assert by_id["peer-alpha"]["auth"]["credential"]["status"] == "present"
    assert by_id["peer-bravo"]["auth"]["credential"]["status"] == "absent"

    blocked = client.post(
        "/api/apis/demo/endpoints/get__cdrs/preview", json={"target": "peer-bravo"}
    ).json()
    assert blocked["blocked"] == "missing_credentials"
    assert "peer/bravo/token" in blocked["detail"]
    # Blocked is a result: the request it would have sent is still shown, and
    # it is the *peer's* URL rather than the API's.
    assert blocked["url"] == f"{BRAVO}/cdrs"

    ok = client.post(
        "/api/apis/demo/endpoints/get__cdrs/preview", json={"target": "peer-alpha"}
    ).json()
    assert ok["executable"] is True
    assert ok["credential"]["will_attach"] is True


def test_a_target_credential_can_be_unresolved_without_becoming_absent(corpus: Path):
    from lab.runtime.secrets import SecretResolver, SecretUnavailable, set_default_resolver

    class Broken:
        id = "env"
        cacheable = True

        def status(self, ref):
            raise TimeoutError("vault unreachable")

        def resolve(self, ref):
            raise SecretUnavailable("vault unreachable")

    set_default_resolver(SecretResolver(providers={"env": Broken()}, default_provider="env"))
    client = TestClient(create_app(corpus))

    by_id = {t["id"]: t for t in client.get("/api/apis/demo/targets").json()["targets"]}
    for target_id in ("peer-alpha", "peer-bravo"):
        assert by_id[target_id]["auth"]["credential"]["status"] == "unresolved"

    preview = client.post(
        "/api/apis/demo/endpoints/get__cdrs/preview", json={"target": "peer-alpha"}
    ).json()
    assert preview["blocked"] == "credential_unresolved"
    assert preview["url"] == f"{ALPHA}/cdrs"


# ---------------------------------------------------------------------------
# Per-connection defaults
# ---------------------------------------------------------------------------


def test_a_targets_default_headers_are_sent(corpus: Path, client: TestClient, tokens):
    with respx.mock(assert_all_called=False) as router:
        route = router.get(f"{ALPHA}/cdrs").mock(return_value=httpx.Response(200, json={}))
        client.post(
            "/api/apis/demo/endpoints/get__cdrs/execute",
            json={"experiments": ["basic"], "target": "peer-alpha"},
        )
    assert route.calls[0].request.headers["X-Peer"] == "alpha"


def test_a_target_declaring_no_base_url_inherits_the_specs(root: Path, monkeypatch):
    """A connection may exist purely to carry a different credential."""
    monkeypatch.setenv("PEER_ALPHA_TOKEN", ALPHA_TOKEN)
    _write(root, targets={"targets": [{
        "id": "same-host-other-key",
        "auth": {"mode": "bearer", "scheme": "Token",
                 "secret_ref": "peer/alpha/token", "required": True},
    }]})
    plan = _plan(root, "get__cdrs", "same-host-other-key")
    assert plan.url == f"{SPEC_SERVER}/cdrs"
    assert plan.server_source == "operation.server"
    assert plan.target == "same-host-other-key"


def test_a_target_without_its_own_auth_inherits_the_apis(root: Path, monkeypatch):
    monkeypatch.setenv("DEMO_TOKEN", "tok_the_apis_own_credential")
    _write(root, targets={"targets": [{"id": "plain", "base_url": ALPHA}]})
    api = load_bench_api(root, "demo")
    assert api.auth_for(api.target("plain")).ref == "env:DEMO_TOKEN"


def test_duplicate_target_ids_are_refused(root: Path):
    _write(root, targets={"targets": [{"id": "same"}, {"id": "same"}]})
    with pytest.raises(BenchError) as exc:
        load_bench_api(root, "demo")
    assert "duplicate target id" in str(exc.value)


def test_a_blocked_target_plan_still_reports_which_connection_it_was_for(corpus: Path):
    plan = _plan(corpus, "get__cdrs", "peer-alpha")
    assert plan.blocked is BlockReason.MISSING_CREDENTIALS
    assert plan.target == "peer-alpha"
    assert plan.url == f"{ALPHA}/cdrs"
