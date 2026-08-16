"""Secrets must not be able to reach an artifact, whatever route they take."""

from __future__ import annotations

from pathlib import Path

import httpx

from lab.core.context import Environment
from lab.core.redaction import REDACTED, Redactor
from lab.runtime.budget import RequestBudget
from lab.runtime.client import LabClient
from lab.runtime.recorder import Recorder

SECRET = "ghp_A1b2C3d4E5f6G7h8I9j0K1l2M3n4O5p6"


def test_registered_secret_is_scrubbed_everywhere():
    redactor = Redactor([SECRET])
    assert SECRET not in redactor.text(f"token={SECRET} trailing")
    assert SECRET not in redactor.url(f"https://x.example/a?b={SECRET}")
    assert SECRET not in str(redactor.json({"nested": [{"k": SECRET}]}))


def test_credential_shaped_values_are_scrubbed_without_registration():
    """A token we were never told about must still not be recorded."""
    redactor = Redactor()
    assert SECRET not in redactor.text(f"Authorization: Bearer {SECRET}")
    jwt = "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.dBjftJeZ4CVPmB92K27uhbUJU1p1r"
    assert jwt not in redactor.text(jwt)


def test_credential_query_parameters_are_redacted():
    redactor = Redactor()
    out = redactor.url("https://x.example/a?api_key=abcdefghijklmnop&page=2")
    assert "abcdefghijklmnop" not in out
    assert "page=2" in out


def test_userinfo_credentials_are_stripped():
    redactor = Redactor()
    out = redactor.url("https://user:hunter2password@x.example/a")
    assert "hunter2password" not in out


def test_short_strings_are_never_registered_as_secrets():
    """Registering 'a' would redact the corpus."""
    redactor = Redactor(["a", "id"])
    assert redactor.text("a valid id here") == "a valid id here"


def test_the_authentication_challenge_is_captured_and_still_scrubbed(root: Path):
    """``WWW-Authenticate`` is evidence, not a credential — but it is not trusted.

    It travels outward from the provider and carries a scheme, a realm and
    sometimes the scopes that were missing: the only runtime statement there is
    about what an endpoint actually wants. So it is captured.

    It is captured *through the redactor* like everything else, which is the
    half that matters: a provider that echoes a key back inside its own
    challenge must not thereby write one into evidence.
    """
    redactor = Redactor([SECRET])
    recorder = Recorder(
        root=root, api_id="demo", environment=Environment.PRODUCTION, redactor=redactor
    )

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            401,
            json={"error": "unauthorized"},
            headers={
                "WWW-Authenticate": 'Bearer realm="api", scope="users:read"',
                "Proxy-Authenticate": "Basic realm=proxy",
                # A provider that hands the key back inside the challenge.
                "X-Echo-Authenticate": f'Bearer error="invalid_token={SECRET}"',
            },
        )

    client = LabClient(
        api_id="demo",
        environment=Environment.PRODUCTION,
        budget=RequestBudget(
            max_requests=2,
            allowed_hosts=frozenset({"x.example"}),
            min_interval_seconds=0.0,
        ),
        recorder=recorder,
        redactor=redactor,
        transport=httpx.MockTransport(handler),
    )
    interaction = client.get("https://x.example/protected")
    headers = interaction.response.headers

    assert headers["www-authenticate"] == 'Bearer realm="api", scope="users:read"'
    assert headers["proxy-authenticate"] == "Basic realm=proxy"
    # Still an allowlist: a header nobody thought about is dropped, secret or not.
    assert "x-echo-authenticate" not in headers
    assert SECRET not in str(headers)


def test_a_secret_echoed_inside_the_challenge_is_scrubbed(root: Path):
    """The captured header goes through the redactor, not around it."""
    redactor = Redactor([SECRET])
    recorder = Recorder(
        root=root, api_id="demo", environment=Environment.PRODUCTION, redactor=redactor
    )

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            401, headers={"WWW-Authenticate": f'Bearer error="token {SECRET} rejected"'}
        )

    client = LabClient(
        api_id="demo",
        environment=Environment.PRODUCTION,
        budget=RequestBudget(
            max_requests=2,
            allowed_hosts=frozenset({"x.example"}),
            min_interval_seconds=0.0,
        ),
        recorder=recorder,
        redactor=redactor,
        transport=httpx.MockTransport(handler),
    )
    challenge = client.get("https://x.example/protected").response.headers["www-authenticate"]
    assert SECRET not in challenge
    assert REDACTED in challenge


def test_header_capture_is_an_allowlist(root: Path):
    """A header we have not thought about must not be recorded by default."""
    redactor = Redactor([SECRET])
    recorder = Recorder(
        root=root, api_id="demo", environment=Environment.PRODUCTION, redactor=redactor
    )

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={"note": f"leaked {SECRET}"},
            headers={
                "X-RateLimit-Remaining": "58",
                "Set-Cookie": "session=topsecretvalue",
                "X-Invented-Tomorrow": SECRET,
            },
        )

    client = LabClient(
        api_id="demo",
        environment=Environment.PRODUCTION,
        budget=RequestBudget(
            max_requests=5,
            allowed_hosts=frozenset({"api.example.com"}),
            min_interval_seconds=0.0,
        ),
        recorder=recorder,
        redactor=redactor,
        transport=httpx.MockTransport(handler),
    )
    with client:
        interaction = client.get(
            "https://api.example.com/x", headers={"Authorization": f"Bearer {SECRET}"}
        )

    serialised = interaction.model_dump_json()
    assert SECRET not in serialised
    assert "topsecretvalue" not in serialised
    assert "set-cookie" not in interaction.response.headers
    assert "x-invented-tomorrow" not in interaction.response.headers
    # The one fact about the credential we do keep. The header was attached by
    # this caller rather than by the laboratory's auth configuration, and it is
    # still recorded as a credential -- the field answers "did this request
    # carry one". The scheme names the header instead of the first token of its
    # value: deriving it from the value is how a bare API key became the
    # recorded "scheme", in a field that never passed the redactor.
    assert interaction.request.auth_present is True
    assert interaction.request.auth_scheme == "header:Authorization"
    assert interaction.response.json_body["note"] == f"leaked {REDACTED}"


def test_secrets_do_not_survive_into_the_run_directory(root: Path):
    redactor = Redactor([SECRET])
    recorder = Recorder(
        root=root, api_id="demo", environment=Environment.PRODUCTION, redactor=redactor
    )
    client = LabClient(
        api_id="demo",
        environment=Environment.PRODUCTION,
        budget=RequestBudget(
            max_requests=5,
            allowed_hosts=frozenset({"api.example.com"}),
            min_interval_seconds=0.0,
        ),
        recorder=recorder,
        redactor=redactor,
        transport=httpx.MockTransport(
            lambda r: httpx.Response(200, json={"echo": SECRET})
        ),
    )
    with client:
        client.get(f"https://api.example.com/x?token={SECRET}")
    recorder.finalise({}, [])

    for path in recorder.dir.rglob("*"):
        if path.is_file():
            assert SECRET not in path.read_text("utf-8"), f"secret leaked into {path.name}"
