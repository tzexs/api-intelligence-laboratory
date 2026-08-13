"""Request planning, and the blockers that are results rather than failures.

The central requirement under test is section 5 of the PoC brief: a missing
credential must produce ``blocked / missing_credentials``, must keep the
endpoint in the corpus, and must still report the request that *would* have been
sent. An endpoint we are locked out of and an endpoint we know nothing about are
different states, and the difference has to survive into the evidence.
"""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from lab.acquire.registry import ApiSpec, load_api
from lab.bench.model import BenchConfig, EndpointDefinition
from lab.bench.plan import BlockReason, DateWindow, plan, resolve_window
from lab.bench.registry import endpoint_from_dict
from lab.runtime.auth import AuthConfig, AuthMode, CredentialState

API_YAML = {
    "id": "demo",
    "provider": "Demo",
    "name": "Demo API",
    "tier": "A",
    "base_url": "https://api.demo.invalid",
    "allowed_hosts": ["api.demo.invalid"],
    "auth": {"mode": "none", "required": False},
}

ENDPOINT_YAML = {
    "id": "get__things",
    "operation": {
        "method": "GET",
        "path": "/things",
        "server": "https://api.demo.invalid/v1",
    },
    "parameters": [
        {"name": "region", "in": "query", "required": True, "type": "string"},
        {"name": "limit", "in": "query", "required": False, "type": "integer", "default": 10},
        {"name": "from", "in": "query", "type": "string", "format": "date-time"},
        {"name": "to", "in": "query", "type": "string", "format": "date-time"},
    ],
    "declared": {
        "date_params": {"value": ["from", "to"], "basis": "spec"},
    },
    "runtime": {"parameters": {"region": "eu"}},
}


def _spec(root: Path, **overrides) -> ApiSpec:
    data = {**API_YAML, **overrides}
    target = root / "corpus" / "demo"
    target.mkdir(parents=True, exist_ok=True)
    (target / "api.yaml").write_text(yaml.safe_dump(data), encoding="utf-8")
    return load_api(target / "api.yaml")


def _endpoint(**overrides) -> EndpointDefinition:
    data = {**ENDPOINT_YAML, **overrides}
    return endpoint_from_dict(data, api_id="demo", path_hint="test.yaml")


# ---------------------------------------------------------------------------
# Precedence
# ---------------------------------------------------------------------------


def test_the_caller_beats_configuration_which_beats_the_specification(root: Path):
    result = plan(
        endpoint=_endpoint(),
        spec=_spec(root),
        config=BenchConfig(default_parameters={"limit": 50}),
        auth=AuthConfig(),
        overrides={"limit": 3},
    )

    assert result.executable
    assert result.query["limit"] == 3
    assert result.provenance["limit"] == "caller"
    # The endpoint file supplied region; nothing overrode it.
    assert result.query["region"] == "eu"
    assert result.provenance["region"] == "endpoint"


def test_specification_defaults_are_applied_and_labelled(root: Path):
    result = plan(
        endpoint=_endpoint(),
        spec=_spec(root),
        config=BenchConfig(),
        auth=AuthConfig(),
    )
    assert result.query["limit"] == 10
    assert result.provenance["limit"] == "spec_default"


def test_the_server_comes_from_the_specification_not_the_corpus_base_url(root: Path):
    """Elexon's motivating case: base_url is not the API root."""
    result = plan(
        endpoint=_endpoint(), spec=_spec(root), config=BenchConfig(), auth=AuthConfig()
    )
    assert result.url == "https://api.demo.invalid/v1/things"


# ---------------------------------------------------------------------------
# Blockers. Each is a result.
# ---------------------------------------------------------------------------


def test_missing_credentials_blocks_without_losing_the_request(root: Path, monkeypatch):
    monkeypatch.delenv("DEMO_TOKEN", raising=False)
    spec = _spec(
        root,
        auth={"mode": "bearer", "env_var": "DEMO_TOKEN", "required": True},
    )
    result = plan(
        endpoint=_endpoint(),
        spec=spec,
        config=BenchConfig(),
        auth=spec.auth.to_config(),
    )

    assert not result.executable
    assert result.blocked is BlockReason.MISSING_CREDENTIALS
    assert "DEMO_TOKEN" in result.detail
    # The whole point: we still know exactly what we were locked out of.
    assert result.url == "https://api.demo.invalid/v1/things"
    assert result.query["region"] == "eu"


def test_an_unauthenticated_probe_is_still_sendable_when_the_key_is_missing(root: Path, monkeypatch):
    monkeypatch.delenv("DEMO_TOKEN", raising=False)
    spec = _spec(root, auth={"mode": "bearer", "env_var": "DEMO_TOKEN", "required": True})
    blocked = plan(
        endpoint=_endpoint(), spec=spec, config=BenchConfig(), auth=spec.auth.to_config()
    )

    # Characterising the unauthenticated response is the one observation an
    # API we have no key for still permits.
    assert blocked.with_credential(CredentialState.ABSENT).executable
    assert blocked.with_credential(CredentialState.INVALID).executable
    assert not blocked.with_credential(CredentialState.VALID).executable


def test_other_blockers_survive_a_credential_change(root: Path, monkeypatch):
    """Only the credential blocker is cleared by dropping the credential."""
    monkeypatch.delenv("DEMO_TOKEN", raising=False)
    spec = _spec(root, auth={"mode": "bearer", "env_var": "DEMO_TOKEN", "required": True})
    endpoint = _endpoint(
        operation={"method": "GET", "path": "/things", "server": "https://evil.invalid"}
    )
    result = plan(
        endpoint=endpoint, spec=spec, config=BenchConfig(), auth=spec.auth.to_config()
    )
    # The host check runs before the credential check, so this is the blocker
    # reported -- and it is not something an unauthenticated probe can bypass.
    assert result.blocked is BlockReason.HOST_NOT_ALLOWED
    assert not result.with_credential(CredentialState.ABSENT).executable


def test_a_required_parameter_with_no_value_names_itself(root: Path):
    endpoint = _endpoint(runtime={"parameters": {}})
    result = plan(
        endpoint=endpoint, spec=_spec(root), config=BenchConfig(), auth=AuthConfig()
    )
    assert result.blocked is BlockReason.MISSING_REQUIRED_PARAMETER
    assert "region" in result.detail


def test_an_unresolved_path_variable_names_itself(root: Path):
    """SMARD's series endpoint: the URL depends on a prior response."""
    endpoint = _endpoint(
        operation={
            "method": "GET",
            "path": "/series/{timestamp}.json",
            "server": "https://api.demo.invalid",
        },
        parameters=[],
        runtime={"parameters": {}},
    )
    result = plan(
        endpoint=endpoint, spec=_spec(root), config=BenchConfig(), auth=AuthConfig()
    )
    assert result.blocked is BlockReason.UNRESOLVED_PATH_VARIABLE
    assert "timestamp" in result.detail

    supplied = plan(
        endpoint=endpoint,
        spec=_spec(root),
        config=BenchConfig(),
        auth=AuthConfig(),
        overrides={"timestamp": "1786312800000"},
    )
    assert supplied.executable
    assert supplied.url.endswith("/series/1786312800000.json")


def test_a_write_method_against_production_is_refused_before_sending(root: Path):
    endpoint = _endpoint(
        operation={"method": "POST", "path": "/things", "server": "https://api.demo.invalid"},
        parameters=[],
        runtime={"parameters": {}},
    )
    result = plan(
        endpoint=endpoint, spec=_spec(root), config=BenchConfig(), auth=AuthConfig()
    )
    assert result.blocked is BlockReason.METHOD_NOT_ALLOWED


def test_a_host_outside_the_allowlist_fails_closed(root: Path):
    endpoint = _endpoint(
        operation={"method": "GET", "path": "/things", "server": "https://evil.invalid"}
    )
    result = plan(
        endpoint=endpoint, spec=_spec(root), config=BenchConfig(), auth=AuthConfig()
    )
    assert result.blocked is BlockReason.HOST_NOT_ALLOWED


# ---------------------------------------------------------------------------
# Date windows
# ---------------------------------------------------------------------------


def test_a_spec_declared_window_is_applied_by_default(root: Path):
    result = plan(
        endpoint=_endpoint(), spec=_spec(root), config=BenchConfig(), auth=AuthConfig()
    )
    assert result.provenance["from"] == "date_window"
    assert result.query["from"].endswith("T00:00:00Z")  # format: date-time


def test_a_merely_name_guessed_window_is_not_applied_by_default(root: Path):
    """A guessed filter that narrows every baseline request is a silent decision."""
    endpoint = _endpoint(
        declared={"date_params": {"value": ["modifiedsince"], "basis": "heuristic"}},
        parameters=[{"name": "modifiedsince", "in": "query", "type": "string"}],
        runtime={"parameters": {}},
    )
    result = plan(
        endpoint=endpoint, spec=_spec(root), config=BenchConfig(), auth=AuthConfig()
    )
    assert "modifiedsince" not in result.query

    # But an experiment or an engineer may still ask for one explicitly.
    asked = plan(
        endpoint=endpoint,
        spec=_spec(root),
        config=BenchConfig(),
        auth=AuthConfig(),
        start="2026-01-01",
        end="2026-01-02",
    )
    # 'modifiedsince' is a lower bound, so it takes the window's start.
    assert asked.query["modifiedsince"] == "2026-01-01"


def test_an_endpoint_with_no_date_parameters_yields_no_window():
    endpoint = _endpoint(declared={}, parameters=[], runtime={"parameters": {}})
    values, names = resolve_window(endpoint, BenchConfig())
    assert values == {}
    assert names == []


def test_the_default_window_is_offset_from_today():
    """A window ending 'now' returns empty for reasons unrelated to the filter."""
    window = DateWindow.recent()
    assert window.end < DateWindow.recent(days=0, offset_days=0).end
    assert window.start < window.end


@pytest.mark.parametrize("state", list(CredentialState))
def test_a_credential_is_never_part_of_the_planned_query(root: Path, monkeypatch, state):
    monkeypatch.setenv("DEMO_TOKEN", "s3cret-value")
    spec = _spec(
        root, auth={"mode": "api_key_query", "env_var": "DEMO_TOKEN", "required": True}
    )
    result = plan(
        endpoint=_endpoint(),
        spec=spec,
        config=BenchConfig(),
        auth=spec.auth.to_config(),
        credential=state,
    )
    # Credentials are applied by the transport, not by the planner, so they
    # cannot reach a plan that gets written to evidence.
    assert "s3cret-value" not in str(result.query)
    assert "s3cret-value" not in result.url


def test_auth_mode_none_needs_no_credential(root: Path):
    spec = _spec(root)
    assert spec.auth.mode is AuthMode.NONE
    result = plan(
        endpoint=_endpoint(), spec=spec, config=BenchConfig(), auth=spec.auth.to_config()
    )
    assert result.executable
