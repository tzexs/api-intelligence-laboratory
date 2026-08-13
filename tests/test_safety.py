"""Mission section 10 and Proposal 0001 section 5, as executable checks.

Every rule here fails closed. A test that passes because a request happened to
be refused for the wrong reason would be worse than no test, so each asserts on
the specific refusal.
"""

from __future__ import annotations

from pathlib import Path

import httpx
import pytest

from lab.acquire.registry import CorpusError, load_api, load_corpus
from lab.core.context import Environment
from lab.core.redaction import Redactor
from lab.runtime.auth import INVALID_CREDENTIAL, AuthConfig, AuthMode, CredentialState
from lab.runtime.budget import BudgetExhausted, PolicyViolation, RequestBudget
from lab.runtime.client import LabClient
from lab.runtime.recorder import Recorder
from tests.conftest import REPO_ROOT


def _client(root: Path, budget: RequestBudget, **kwargs) -> LabClient:
    redactor = Redactor()
    recorder = Recorder(
        root=root, api_id="demo", environment=Environment.PRODUCTION, redactor=redactor
    )
    transport = httpx.MockTransport(lambda request: httpx.Response(200, json={"ok": True}))
    return LabClient(
        api_id="demo",
        environment=Environment.PRODUCTION,
        budget=budget,
        recorder=recorder,
        redactor=redactor,
        transport=transport,
        **kwargs,
    )


def _budget(**kwargs) -> RequestBudget:
    return RequestBudget(
        max_requests=kwargs.pop("max_requests", 10),
        allowed_hosts=frozenset({"api.example.com"}),
        min_interval_seconds=0.0,
        **kwargs,
    )


def test_unlisted_host_fails_closed(root: Path):
    with _client(root, _budget()) as client, pytest.raises(PolicyViolation, match="allowlist"):
        client.get("https://other.example.net/x")


def test_write_methods_refused_by_default(root: Path):
    with _client(root, _budget()) as client:
        for method in ("POST", "PUT", "PATCH", "DELETE"):
            with pytest.raises(PolicyViolation, match="not permitted"):
                client.request(method, "https://api.example.com/x")


def test_budget_aborts_rather_than_throttling(root: Path):
    budget = _budget(max_requests=2)
    with _client(root, budget) as client:
        client.get("https://api.example.com/x")
        client.get("https://api.example.com/x")
        with pytest.raises(BudgetExhausted, match="aborting the run"):
            client.get("https://api.example.com/x")
    assert budget.spent == 2


def test_a_refused_request_is_never_sent(root: Path):
    sent: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        sent.append(str(request.url))
        return httpx.Response(200, json={})

    redactor = Redactor()
    recorder = Recorder(
        root=root, api_id="demo", environment=Environment.PRODUCTION, redactor=redactor
    )
    client = LabClient(
        api_id="demo",
        environment=Environment.PRODUCTION,
        budget=_budget(),
        recorder=recorder,
        redactor=redactor,
        transport=httpx.MockTransport(handler),
    )
    with client, pytest.raises(PolicyViolation):
        client.get("https://evil.example.net/x")
    assert sent == []


def test_invalid_credential_is_a_single_fixed_value():
    """Behaviour characterisation, never credential guessing."""
    auth = AuthConfig(mode=AuthMode.BEARER, env_var="DEMO_TOKEN")
    headers, _ = auth.apply(CredentialState.INVALID)
    assert headers["Authorization"] == f"Bearer {INVALID_CREDENTIAL}"
    again, _ = auth.apply(CredentialState.INVALID)
    assert again == headers


def test_absent_credential_sends_no_header():
    auth = AuthConfig(mode=AuthMode.BEARER, env_var="DEMO_TOKEN")
    headers, params = auth.apply(CredentialState.ABSENT)
    assert headers == {} and params == {}


# -- corpus-level policy ----------------------------------------------------


def test_write_methods_refused_for_production_corpus(tmp_path: Path):
    config = tmp_path / "api.yaml"
    config.write_text(
        """
id: bad
provider: X
name: X
tier: A
environment: production
base_url: https://api.example.com
allowed_hosts: ["api.example.com"]
write_methods: ["DELETE"]
""",
        encoding="utf-8",
    )
    with pytest.raises(CorpusError, match="permitted only"):
        load_api(config)


def test_mutation_hook_refused_for_production_corpus(tmp_path: Path):
    config = tmp_path / "api.yaml"
    config.write_text(
        """
id: bad
provider: X
name: X
tier: A
environment: production
base_url: https://api.example.com
allowed_hosts: ["api.example.com"]
collections:
  - id: things
    path: /things
    url: https://api.example.com/things
    mutation_hook:
      url_template: "https://api.example.com/_touch/{id}"
""",
        encoding="utf-8",
    )
    with pytest.raises(CorpusError, match="Modifying records is permitted only"):
        load_api(config)


def test_collection_url_must_be_on_the_allowlist(tmp_path: Path):
    config = tmp_path / "api.yaml"
    config.write_text(
        """
id: bad
provider: X
name: X
tier: A
environment: production
base_url: https://api.example.com
allowed_hosts: ["api.example.com"]
collections:
  - id: things
    path: /things
    url: https://elsewhere.example.net/things
""",
        encoding="utf-8",
    )
    with pytest.raises(CorpusError, match="not in allowed_hosts"):
        load_api(config)


def test_the_real_corpus_is_valid_and_safe():
    """The corpus in this repository must satisfy every policy above."""
    corpus = load_corpus(REPO_ROOT)
    assert corpus, "no corpus found"
    for spec in corpus.values():
        if spec.write_methods or any(c.mutation_hook for c in spec.collections):
            assert spec.environment in (Environment.SANDBOX, Environment.SIMULATED), (
                f"{spec.id} may mutate a {spec.environment} API"
            )
