"""Credential references, and the guarantees that make them safe.

Every test here is about a boundary rather than a feature. The laboratory can
survive a wrong parameter value; it cannot survive a credential reaching an
evidence file, a log line or a JSON response, because those are committed,
shared and read by people who were never told to treat them as sensitive.

The second theme is the tri-state. ``unresolved`` exists because a provider
that could not answer has told us *nothing*, and reporting that as ``absent``
produces a confident, wrong sentence about an API -- the same failure Findings
0006 documented one layer up, where "nobody counted" was being rendered as
"returned no data".
"""

from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path

import httpx
import pytest
import respx
import yaml
from fastapi.testclient import TestClient

from lab.acquire.registry import CorpusError, load_api
from lab.bench.plan import BlockReason
from lab.bench.plan import plan as build_plan
from lab.bench.registry import load_bench_api
from lab.core.redaction import Redactor
from lab.runtime.auth import AuthConfig, AuthMode
from lab.runtime.secrets import (
    MIN_REDACTABLE_LENGTH,
    SecretConfigurationError,
    SecretRef,
    SecretResolver,
    SecretState,
    SecretStatus,
    SecretUnavailable,
    set_default_resolver,
    vaults,
)
from lab.runtime.secrets.env import EnvSecretProvider, variable_name
from lab.runtime.secrets.registry import build_provider, known_providers
from lab.workbench.app import create_app

SECRET = "tok_live_never_show_me_0000"
BASE = "https://api.demo.invalid"


# ---------------------------------------------------------------------------
# Fakes
# ---------------------------------------------------------------------------


class CountingProvider:
    """Records how often each question was asked, and answers both."""

    id = "counting"
    cacheable = True

    def __init__(self, value: str | None = SECRET) -> None:
        self.value = value
        self.status_calls = 0
        self.resolve_calls = 0

    def status(self, ref: SecretRef) -> SecretState:
        self.status_calls += 1
        return SecretState(
            SecretStatus.PRESENT if self.value else SecretStatus.ABSENT,
            "counted",
            ref=ref.raw,
            provider=self.id,
        )

    def resolve(self, ref: SecretRef) -> str | None:
        self.resolve_calls += 1
        return self.value


class BrokenProvider:
    """A vault that is down. Says nothing about whether a credential exists."""

    id = "broken"
    cacheable = True

    def status(self, ref: SecretRef) -> SecretState:
        raise TimeoutError("vault unreachable")

    def resolve(self, ref: SecretRef) -> str | None:
        raise SecretUnavailable("vault unreachable")


def resolver_with(provider, *, name: str | None = None) -> SecretResolver:
    kind = name or provider.id
    return SecretResolver(providers={kind: provider}, default_provider=kind)


def _broken_auth(spec) -> AuthConfig:
    """The API's own auth configuration, pointed at a vault that is down."""
    return replace(spec.auth.to_config(), resolver=resolver_with(BrokenProvider()))


# ---------------------------------------------------------------------------
# References
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("raw", "provider", "path"),
    [
        ("ocm/api-key", "env", "ocm/api-key"),
        ("env:OCM_API_KEY", "env", "OCM_API_KEY"),
        ("aws:prod/lab/ocm#api_key", "aws", "prod/lab/ocm#api_key"),
        ("databricks:scope/key", "databricks", "scope/key"),
    ],
)
def test_a_reference_names_a_provider_and_a_path(raw: str, provider: str, path: str):
    ref = SecretRef.parse(raw)
    assert (ref.provider, ref.path, ref.raw) == (provider, path, raw)


def test_a_reference_is_not_split_on_a_colon_that_is_not_a_provider():
    """``https://…`` must not parse as provider ``https``."""
    ref = SecretRef.parse("HTTPS://not-a-provider")
    assert ref.provider == "env"
    assert ref.path == "HTTPS://not-a-provider"


@pytest.mark.parametrize("raw", ["", "   ", "aws:"])
def test_an_unusable_reference_is_refused(raw: str):
    with pytest.raises(SecretConfigurationError):
        SecretRef.parse(raw)


@pytest.mark.parametrize(
    ("path", "expected"),
    [("ocm/api-key", "OCM_API_KEY"), ("OCM_API_KEY", "OCM_API_KEY"),
     ("ocpi/acme/token-c", "OCPI_ACME_TOKEN_C")],
)
def test_the_env_provider_derives_the_variable_name(path: str, expected: str):
    assert variable_name(path) == expected


# ---------------------------------------------------------------------------
# Providers that do not exist yet
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("kind", ["hashivault", "onepassword", "cyberark"])
def test_an_unimplemented_provider_fails_explicitly_and_is_never_absent(kind: str):
    """The whole point of the registry.

    A stub answering ``absent`` would report the endpoint as credential-blocked,
    send the operator to populate a vault the laboratory never reads, and point
    at the wrong problem in a message that reads as authoritative.
    """
    with pytest.raises(SecretConfigurationError) as exc:
        build_provider(kind)
    assert "unknown secret provider" in str(exc.value)
    assert kind not in known_providers()


def test_an_unknown_provider_fails_differently_from_an_unimplemented_one():
    with pytest.raises(SecretConfigurationError) as exc:
        build_provider("hashivault")
    assert "unknown secret provider" in str(exc.value)


def test_an_unusable_provider_resolves_to_unresolved_never_absent():
    state = SecretResolver().status("hashivault:prod/lab/ocm")
    assert state.status is SecretStatus.UNRESOLVED
    assert state.status is not SecretStatus.ABSENT


@pytest.mark.parametrize("provider_cls,ref", [
    (vaults.AWSSecretsManagerProvider, "aws:prod/lab/ocm"),
    (vaults.AzureKeyVaultProvider, "azure:https://v.vault.azure.net/#k"),
    (vaults.GCPSecretManagerProvider, "gcp:projects/1/secrets/s"),
    (vaults.DatabricksSecretsProvider, "databricks:scope#key"),
])
def test_a_vault_whose_sdk_is_missing_is_unresolved_never_absent(provider_cls, ref):
    """The distinction the whole package exists for, at the SDK boundary.

    "We cannot ask" must not render as "there is nothing there": the second
    sends an operator to populate a vault entry that may already exist.

    Hermetic on purpose. The real code path decides by trying an import, and
    which SDKs happen to be installed varies by machine — a test that let the
    answer depend on that would also let it depend on a live vault, and a test
    suite must not make network calls to somebody's AWS account.
    """
    provider = provider_cls()
    provider._fetch = lambda r: (_ for _ in ()).throw(
        vaults._SDKMissing(provider_cls.package)
    )
    state = provider.status(SecretRef.parse(ref))
    assert state.status is SecretStatus.UNRESOLVED
    assert state.status is not SecretStatus.ABSENT
    assert "pip install" in state.detail
    assert provider_cls.package in state.detail


@pytest.mark.parametrize("provider_cls", [
    vaults.AWSSecretsManagerProvider,
    vaults.AzureKeyVaultProvider,
    vaults.GCPSecretManagerProvider,
    vaults.DatabricksSecretsProvider,
])
def test_a_vault_that_cannot_be_reached_is_unresolved_never_absent(provider_cls):
    """A vault that times out has told us nothing about whether a secret exists."""
    provider = provider_cls()
    provider._fetch = lambda r: (_ for _ in ()).throw(TimeoutError("no route to host"))
    state = provider.status(SecretRef.parse("x:some/path"))
    assert state.status is SecretStatus.UNRESOLVED
    assert state.status is not SecretStatus.ABSENT


@pytest.mark.parametrize("provider_cls", [
    vaults.AWSSecretsManagerProvider,
    vaults.GCPSecretManagerProvider,
])
def test_a_vault_that_answers_with_nothing_is_absent(provider_cls):
    """The one case that *is* absent: the store answered, and there is no value."""
    provider = provider_cls()
    provider._fetch = lambda r: None
    state = provider.status(SecretRef.parse("x:some/path"))
    assert state.status is SecretStatus.ABSENT


def test_a_json_secret_selects_the_named_key_and_never_shows_a_value():
    ref = SecretRef.parse("aws:prod/lab#api_key")
    payload = '{"api_key": "s3cr3t-value", "other": "also-secret"}'
    assert vaults._select(payload, "api_key", ref=ref) == "s3cr3t-value"

    # A key that is not there is an error, not an absence: the operator named
    # something specific and it is not in the document.
    with pytest.raises(SecretUnavailable) as exc:
        vaults._select(payload, "missing", ref=ref)
    # The key names help; the values must never appear in a message an operator
    # reads or a log records.
    assert "api_key" in str(exc.value)
    assert "s3cr3t-value" not in str(exc.value)
    assert "also-secret" not in str(exc.value)


def test_the_four_managed_stores_are_implemented():
    for kind in ("aws", "azure", "gcp", "databricks"):
        assert kind in known_providers()
        assert build_provider(kind) is not None


def test_a_corpus_entry_naming_an_unknown_provider_is_refused_at_load(root: Path):
    path = root / "api.yaml"
    path.write_text(yaml.safe_dump({
        "id": "demo", "provider": "Demo", "name": "Demo", "tier": "B",
        "base_url": BASE, "allowed_hosts": ["api.demo.invalid"],
        "auth": {"mode": "bearer", "secret_ref": "hashivault:prod/demo",
                 "required": True},
    }), encoding="utf-8")

    with pytest.raises(CorpusError) as exc:
        load_api(path)
    assert "secret_ref" in str(exc.value)


def test_declaring_both_env_var_and_secret_ref_is_refused(root: Path):
    """Two answers to "where does this credential come from" is one too many."""
    path = root / "api.yaml"
    path.write_text(yaml.safe_dump({
        "id": "demo", "provider": "Demo", "name": "Demo", "tier": "B",
        "base_url": BASE, "allowed_hosts": ["api.demo.invalid"],
        "auth": {"mode": "bearer", "env_var": "A", "secret_ref": "env:B"},
    }), encoding="utf-8")

    with pytest.raises(CorpusError) as exc:
        load_api(path)
    assert "not both" in str(exc.value)


# ---------------------------------------------------------------------------
# The three states
# ---------------------------------------------------------------------------


def test_present_absent_and_unresolved_are_three_distinct_answers(monkeypatch):
    monkeypatch.setenv("DEMO_TOKEN", SECRET)
    present = AuthConfig(mode=AuthMode.BEARER, env_var="DEMO_TOKEN")
    assert present.credential().status is SecretStatus.PRESENT

    monkeypatch.delenv("DEMO_TOKEN")
    assert present.credential().status is SecretStatus.ABSENT

    broken = AuthConfig(
        mode=AuthMode.BEARER, secret_ref="broken:x", resolver=resolver_with(BrokenProvider())
    )
    state = broken.credential()
    assert state.status is SecretStatus.UNRESOLVED
    assert "vault unreachable" in state.detail


def test_a_provider_failure_never_becomes_absent():
    """The single rule this package exists to enforce."""
    resolver = resolver_with(BrokenProvider())
    for raw in ("broken:one", "broken:two"):
        assert resolver.status(raw).status is SecretStatus.UNRESOLVED


def test_authentication_configured_and_credential_available_are_separate():
    """A vault outage moves one and never the other."""
    from lab.bench.plan import credential_view

    spec = _api_spec(auth={"mode": "bearer", "secret_ref": "broken:x", "required": True})
    view = credential_view(spec, _broken_auth(spec))

    assert view["authentication"] == {"configured": True, "mode": "bearer", "required": True}
    assert view["credential"]["status"] == "unresolved"
    # The API still requires authentication. Nothing about a broken vault
    # changes what the provider demands.
    assert view["authentication"]["required"] is True


def test_an_api_needing_no_authentication_reports_no_credential_problem():
    from lab.bench.plan import credential_view

    spec = _api_spec(auth={"mode": "none", "required": False})
    view = credential_view(spec, spec.auth.to_config())
    assert view["authentication"]["configured"] is False
    assert "no credential is required" in view["note"]


# ---------------------------------------------------------------------------
# status() and resolve() are different questions
# ---------------------------------------------------------------------------


def test_status_never_returns_the_value():
    resolver = resolver_with(CountingProvider())
    state = resolver.status("counting:x")
    assert SECRET not in json.dumps(state.to_json())
    assert not hasattr(state, "value")


def test_reading_a_status_never_resolves_the_secret():
    provider = CountingProvider()
    auth = AuthConfig(
        mode=AuthMode.BEARER, secret_ref="counting:x", resolver=resolver_with(provider)
    )
    for _ in range(5):
        auth.credential()
        auth.available()
    assert provider.resolve_calls == 0


def test_status_is_cached_for_a_cacheable_provider():
    """``api_surface`` builds one plan per endpoint -- 318 of them for Elexon."""
    provider = CountingProvider()
    resolver = resolver_with(provider)
    for _ in range(50):
        resolver.status("counting:x")
    assert provider.status_calls == 1

    resolver.invalidate()
    resolver.status("counting:x")
    assert provider.status_calls == 2


def test_the_env_provider_is_not_cached(monkeypatch):
    """Reading the environment is free; caching it would only go stale."""
    auth = AuthConfig(mode=AuthMode.BEARER, env_var="DEMO_TOKEN")
    monkeypatch.delenv("DEMO_TOKEN", raising=False)
    assert auth.credential().status is SecretStatus.ABSENT
    monkeypatch.setenv("DEMO_TOKEN", SECRET)
    assert auth.credential().status is SecretStatus.PRESENT


def test_a_resolved_value_is_never_shared_between_resolvers():
    """In-process only. A second resolver re-asks; nothing was written down."""
    provider = CountingProvider()
    first = resolver_with(provider)
    assert first.resolve("counting:x") == SECRET
    assert first.resolve("counting:x") == SECRET
    assert provider.resolve_calls == 1

    second = SecretResolver(providers={"counting": provider}, default_provider="counting")
    assert second.resolve("counting:x") == SECRET
    assert provider.resolve_calls == 2


def test_an_absent_value_is_cached_as_absent_not_as_a_cache_miss():
    provider = CountingProvider(value=None)
    resolver = resolver_with(provider)
    assert resolver.resolve("counting:x") is None
    assert resolver.resolve("counting:x") is None
    assert provider.resolve_calls == 1


def test_resolve_raises_where_status_would_have_said_unresolved():
    """Silence on the execution path would send an unauthenticated request."""
    resolver = resolver_with(BrokenProvider())
    with pytest.raises(SecretUnavailable):
        resolver.resolve("broken:x")


# ---------------------------------------------------------------------------
# The redactor learns the secret before anything is sent
# ---------------------------------------------------------------------------


def test_the_redactor_ignores_values_shorter_than_the_minimum():
    """Pins ``MIN_REDACTABLE_LENGTH`` to the rule it describes.

    ``lab.core.redaction`` states the threshold as a literal inside a
    comprehension, so this asserts the behaviour rather than importing a
    constant that does not exist there.
    """
    short = "x" * (MIN_REDACTABLE_LENGTH - 1)
    long = "y" * MIN_REDACTABLE_LENGTH
    redactor = Redactor()
    redactor.register(short)
    redactor.register(long)
    assert redactor.text(short) == short, "the redactor silently ignores short secrets"
    assert redactor.text(long) == "[REDACTED]"


def test_a_short_credential_is_reported_as_a_redaction_risk(monkeypatch):
    monkeypatch.setenv("DEMO_TOKEN", "short")
    state = AuthConfig(mode=AuthMode.BEARER, env_var="DEMO_TOKEN").credential()
    assert state.status is SecretStatus.PRESENT
    assert state.redaction_risk is True
    assert "short" not in json.dumps(state.to_json())


def test_the_redactor_is_taught_the_secret_before_the_first_request(root: Path):
    """Order matters.

    If the redactor learned the credential after the client could send, the
    first response echoing it back would be written to disk verbatim. The
    client's constructor is where that order is fixed, so the assertion is that
    construction *alone* has already resolved and registered it.
    """
    from lab.core.context import Environment
    from lab.runtime.budget import RequestBudget
    from lab.runtime.client import LabClient
    from lab.runtime.ratelimit import RateLimiter
    from lab.runtime.recorder import Recorder

    provider = CountingProvider()
    auth = AuthConfig(
        mode=AuthMode.BEARER, secret_ref="counting:x", resolver=resolver_with(provider)
    )
    redactor = Redactor()
    recorder = Recorder(
        root=root, api_id="demo", environment=Environment.SIMULATED,
        redactor=redactor, base_dir=root / "evidence",
    )
    assert provider.resolve_calls == 0
    assert redactor.text(SECRET) == SECRET, "nothing is registered before the client exists"

    with LabClient(
        api_id="demo",
        environment=Environment.SIMULATED,
        budget=RequestBudget(max_requests=2, allowed_hosts=frozenset({"api.demo.invalid"})),
        recorder=recorder,
        redactor=redactor,
        auth=auth,
        limiter=RateLimiter(min_interval_seconds=0.0),
    ):
        assert provider.resolve_calls == 1
        assert redactor.text(f"leaked {SECRET}") == "leaked [REDACTED]"


# ---------------------------------------------------------------------------
# The planner
# ---------------------------------------------------------------------------


def _api_spec(**overrides):
    from lab.acquire.registry import ApiSpec

    return ApiSpec.model_validate({
        "id": "demo", "provider": "Demo", "name": "Demo", "tier": "B",
        "base_url": BASE, "allowed_hosts": ["api.demo.invalid"],
        **overrides,
    })


def _endpoint():
    from lab.bench.model import EndpointDefinition, Operation

    return EndpointDefinition(
        id="get__things", api_id="demo",
        operation=Operation(method="GET", path="/things", server=BASE),
    )


def test_an_absent_credential_blocks_as_missing_credentials(monkeypatch):
    monkeypatch.delenv("DEMO_TOKEN", raising=False)
    from lab.bench.model import BenchConfig

    spec = _api_spec(auth={"mode": "bearer", "env_var": "DEMO_TOKEN", "required": True})
    result = build_plan(
        endpoint=_endpoint(), spec=spec, config=BenchConfig(), auth=spec.auth.to_config()
    )
    assert result.blocked is BlockReason.MISSING_CREDENTIALS
    assert "absent" in (result.detail or "")


def test_an_unresolved_credential_blocks_differently_and_says_so():
    """Two blockers, because the next action is different for each."""
    from lab.bench.model import BenchConfig

    spec = _api_spec(auth={"mode": "bearer", "secret_ref": "broken:x", "required": True})
    result = build_plan(
        endpoint=_endpoint(), spec=spec, config=BenchConfig(), auth=_broken_auth(spec)
    )
    assert result.blocked is BlockReason.CREDENTIAL_UNRESOLVED
    assert result.blocked is not BlockReason.MISSING_CREDENTIALS
    assert "UNKNOWN, not absent" in (result.detail or "")
    # The request it would have sent survives the blocker, as with every other.
    assert result.url.endswith("/things")


def test_an_unresolved_credential_still_permits_the_unauthenticated_probe():
    """A vault outage must not also cost us the observation that needs no key."""
    from lab.bench.model import BenchConfig
    from lab.runtime.auth import CredentialState

    spec = _api_spec(auth={"mode": "bearer", "secret_ref": "broken:x", "required": True})
    blocked = build_plan(
        endpoint=_endpoint(), spec=spec, config=BenchConfig(), auth=_broken_auth(spec)
    )
    assert blocked.with_credential(CredentialState.ABSENT).executable is True


# ---------------------------------------------------------------------------
# The workbench
# ---------------------------------------------------------------------------

API_YAML = {
    "id": "demo",
    "provider": "Demo",
    "name": "Demo API",
    "tier": "B",
    "base_url": BASE,
    "allowed_hosts": ["api.demo.invalid"],
    "auth": {"mode": "bearer", "secret_ref": "demo/api-key", "required": True},
    "budget": {"max_requests": 5, "min_interval_seconds": 0.0},
}

ENDPOINT = {
    "id": "get__things",
    "source": {"kind": "openapi", "artifact_id": "src_demo"},
    "operation": {"method": "GET", "path": "/things", "server": BASE},
    "parameters": [],
    "responses": [{"status": "200", "media_types": ["application/json"]}],
    "declared": {},
    "runtime": {},
}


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


def _every_credential_surface(client: TestClient) -> list[dict]:
    """Every response that says anything about a credential."""
    return [
        client.get("/api/apis").json(),
        client.get("/api/apis/demo").json(),
        client.get("/api/apis/demo/overview").json(),
        client.get("/api/apis/demo/surface").json(),
        client.get("/api/apis/demo/endpoints/get__things").json(),
        client.get("/api/apis/demo/endpoints/get__things/experiments").json(),
        client.post("/api/apis/demo/endpoints/get__things/preview", json={}).json(),
    ]


def test_a_secret_ref_configures_an_api_with_no_workbench_code(
    client: TestClient, monkeypatch
):
    """``secret_ref: demo/api-key`` addresses ``$DEMO_API_KEY`` through the env provider."""
    monkeypatch.setenv("DEMO_API_KEY", SECRET)
    catalog = client.get("/api/apis").json()["apis"][0]
    assert catalog["auth"]["credential"]["status"] == "present"
    assert catalog["auth"]["credential"]["secret_ref"] == "demo/api-key"
    assert catalog["auth"]["credential"]["provider"] == "env"


@pytest.mark.parametrize("status", ["present", "absent"])
def test_the_workbench_reports_the_credential_state_on_every_surface(
    client: TestClient, monkeypatch, status: str
):
    """One state, reported identically everywhere it is reported at all."""
    if status == "present":
        monkeypatch.setenv("DEMO_API_KEY", SECRET)
    else:
        monkeypatch.delenv("DEMO_API_KEY", raising=False)

    catalog, api, overview, surface, detail, experiments, preview = (
        _every_credential_surface(client)
    )
    assert catalog["apis"][0]["auth"]["credential"]["status"] == status
    assert api["auth"]["credential"]["status"] == status
    assert overview["credential"]["credential"]["status"] == status
    assert surface["credential"]["credential"]["status"] == status
    assert detail["api"]["auth"]["credential"]["status"] == status
    assert experiments["experiments"][0]["credential_status"] == status
    assert preview["credential"]["credential"]["status"] == status
    assert preview["credential"]["will_attach"] is (status == "present")


def test_the_workbench_reports_unresolved_without_calling_it_absent(
    corpus: Path, monkeypatch
):
    set_default_resolver(resolver_with(BrokenProvider(), name="env"))
    client = TestClient(create_app(corpus))

    detail = client.get("/api/apis/demo/endpoints/get__things").json()
    assert detail["api"]["auth"]["credential"]["status"] == "unresolved"
    assert detail["api"]["auth"]["authentication"]["required"] is True

    surface = client.get("/api/apis/demo/surface").json()
    assert surface["credential"]["credential"]["status"] == "unresolved"

    preview = client.post(
        "/api/apis/demo/endpoints/get__things/preview", json={}
    ).json()
    assert preview["blocked"] == "credential_unresolved"
    assert preview["credential"]["will_attach"] is False
    assert preview["url"], "a blocked preview must still show what would have been called"


def test_no_credential_value_reaches_any_workbench_response(
    client: TestClient, monkeypatch
):
    monkeypatch.setenv("DEMO_API_KEY", SECRET)
    for body in _every_credential_surface(client):
        assert SECRET not in json.dumps(body)


def test_no_credential_value_reaches_evidence_written_through_a_secret_ref(
    client: TestClient, corpus: Path, monkeypatch
):
    monkeypatch.setenv("DEMO_API_KEY", SECRET)
    with respx.mock(assert_all_called=False) as router:
        # The provider echoing the key back is the case redaction exists for.
        router.get(f"{BASE}/things").mock(
            return_value=httpx.Response(200, json={"echo": SECRET, "items": []})
        )
        body = client.post(
            "/api/apis/demo/endpoints/get__things/execute", json={"experiments": ["basic"]}
        ).json()

    run_dir = corpus / "evidence" / "demo" / body["run_id"]
    for path in run_dir.iterdir():
        assert SECRET not in path.read_text("utf-8"), f"{path.name} holds the credential"
    assert SECRET not in json.dumps(body)
    assert body["interactions"][0]["request"]["auth_present"] is True


def test_the_secret_is_never_written_anywhere_under_the_root(
    client: TestClient, corpus: Path, monkeypatch
):
    """No cache file, no manifest, no log. The value lives in memory only."""
    monkeypatch.setenv("DEMO_API_KEY", SECRET)
    with respx.mock(assert_all_called=False) as router:
        router.get(f"{BASE}/things").mock(return_value=httpx.Response(200, json={"items": []}))
        client.post(
            "/api/apis/demo/endpoints/get__things/execute", json={"experiments": ["basic"]}
        )

    offenders = [
        path
        for path in corpus.rglob("*")
        if path.is_file() and SECRET in path.read_bytes().decode("utf-8", "replace")
    ]
    assert offenders == []


def test_rendering_the_corpus_resolves_the_secret_zero_times(corpus: Path, monkeypatch):
    """A laboratory that fetches credentials in order to draw a list will log one."""
    provider = CountingProvider()
    set_default_resolver(resolver_with(provider, name="env"))
    client = TestClient(create_app(corpus))

    _every_credential_surface(client)
    assert provider.resolve_calls == 0
    # And the status question was asked once, not once per surface per endpoint.
    assert provider.status_calls == 1


def test_a_run_manifest_records_the_credential_state_not_the_credential(
    client: TestClient, corpus: Path, monkeypatch
):
    monkeypatch.setenv("DEMO_API_KEY", SECRET)
    with respx.mock(assert_all_called=False) as router:
        router.get(f"{BASE}/things").mock(return_value=httpx.Response(200, json={"items": []}))
        body = client.post(
            "/api/apis/demo/endpoints/get__things/execute", json={"experiments": ["basic"]}
        ).json()

    note = body["manifest"]["bench"]["credentials"]
    assert "demo/api-key" in note
    assert SECRET not in note
    assert "authentication is required" in note


def test_the_workbench_package_never_resolves_a_secret():
    """Structural, because a future edit is what this guards against.

    The companion of ``test_the_workbench_package_contains_no_http_client``: the
    workbench may read a credential's *status* and must never be able to obtain
    its value, so the machinery that produces one is not reachable from here.
    """
    import lab.workbench.app as app_mod
    import lab.workbench.service as service_mod

    for module in (app_mod, service_mod):
        source = Path(module.__file__).read_text("utf-8")
        for forbidden in (".secret()", "default_resolver", "SecretResolver", "SecretRef"):
            assert forbidden not in source, (
                f"{module.__name__} references {forbidden!r}: the workbench may read a "
                f"credential's STATUS and must never obtain its value"
            )

    # The service reads no environment at all; the only `os.environ` in the
    # package is the app's repository root, which is a path and not a secret.
    service_source = Path(service_mod.__file__).read_text("utf-8")
    assert "os.environ" not in service_source and "getenv" not in service_source


def test_a_new_api_with_a_secret_ref_needs_no_workbench_code(root: Path, monkeypatch):
    """The generic-API guarantee, extended to credentials."""
    monkeypatch.setenv("BRANDNEW_TOKEN", SECRET)
    other = root / "corpus" / "brandnew"
    (other / "endpoints").mkdir(parents=True, exist_ok=True)
    (other / "api.yaml").write_text(yaml.safe_dump({
        "id": "brandnew", "provider": "Nobody", "name": "Never seen", "tier": "B",
        "base_url": "https://api.brandnew.invalid",
        "allowed_hosts": ["api.brandnew.invalid"],
        "auth": {"mode": "api_key_header", "header_name": "X-Key",
                 "secret_ref": "brandnew/token", "required": True},
        "budget": {"max_requests": 3, "min_interval_seconds": 0.0},
    }), encoding="utf-8")
    (other / "endpoints" / "get__widgets.yaml").write_text(yaml.safe_dump({
        "id": "get__widgets",
        "source": {"kind": "openapi", "artifact_id": "src_new"},
        "operation": {"method": "GET", "path": "/widgets",
                      "server": "https://api.brandnew.invalid"},
        "parameters": [], "responses": [], "declared": {}, "runtime": {},
    }), encoding="utf-8")

    client = TestClient(create_app(root))
    detail = client.get("/api/apis/brandnew/endpoints/get__widgets").json()
    assert detail["api"]["auth"]["credential"]["status"] == "present"

    with respx.mock(assert_all_called=False) as router:
        route = router.get("https://api.brandnew.invalid/widgets").mock(
            return_value=httpx.Response(200, json={"rows": []})
        )
        run = client.post("/api/apis/brandnew/endpoints/get__widgets/execute",
                          json={"experiments": ["basic"]}).json()

    assert route.called
    assert route.calls[0].request.headers["X-Key"] == SECRET
    assert SECRET not in json.dumps(run)


def test_the_bench_loader_accepts_a_secret_ref_corpus(corpus: Path, monkeypatch):
    monkeypatch.setenv("DEMO_API_KEY", SECRET)
    api = load_bench_api(corpus, "demo")
    auth = api.spec.auth.to_config()
    assert auth.ref == "demo/api-key"
    assert auth.available() is True
    assert isinstance(EnvSecretProvider().status(SecretRef.parse("demo/api-key")), SecretState)
