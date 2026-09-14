"""The connection test happens somewhere it is allowed to hang or die.

An amd64 image under emulation froze every thread of the web process during a
Snowflake session: the driver hung in native code holding the interpreter
lock, health checks stopped answering, and the only remedy was a restart.
Nothing in Python can interrupt that from inside the process, so the attempt
moves to a child, exactly as importing a driver already had (Proposal 0016's
driver probe). What these tests pin is the seam: the child gets the values it
needs on stdin and nowhere else, its answer comes back in the same shape,
and each way it can fail -- hanging, dying, crashing -- becomes a sentence
that names the driver and says the server is unaffected.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from typing import Any

import pytest

from lab.connections import Connection, probe
from lab.warehouse.base import BLOCKED, FAILED, UNSUPPORTED

PASSWORD = "hunter2-but-long-enough-to-redact"


def postgres_connection(**overrides: Any) -> Connection:
    fields: dict[str, Any] = {
        "id": "pg", "name": "PG", "type": "postgres",
        "config": {"host": "127.0.0.1", "port": "1", "user": "u", "database": "d"},
        "secret_ref": "env:PG_PROBE_PASSWORD",
    }
    return Connection(**{**fields, **overrides})


@pytest.fixture
def password(monkeypatch: pytest.MonkeyPatch) -> str:
    monkeypatch.setenv("PG_PROBE_PASSWORD", PASSWORD)
    return PASSWORD


def test_a_real_child_answers_in_the_same_shape(password: str):
    """Through the real child: nothing listens on port 1, and the child says so."""
    pytest.importorskip("psycopg")
    result = probe.test_connection(postgres_connection())
    assert result.status == FAILED
    assert "refused" in result.detail or "failed" in result.detail
    assert result.connection_id == "pg"
    assert result.context["host"] == "127.0.0.1"
    assert PASSWORD not in repr(result.to_json())


def test_refusals_that_need_no_driver_never_spawn_a_child(monkeypatch: pytest.MonkeyPatch):
    def never(*args: Any, **kwargs: Any):
        raise AssertionError("a child was spawned for a connection nothing could attempt")

    monkeypatch.setattr(probe.subprocess, "run", never)
    unconfigured = probe.test_connection(postgres_connection(config={"host": "h"}))
    assert unconfigured.status == BLOCKED
    no_credential = probe.test_connection(postgres_connection(secret_ref=None))
    assert no_credential.status == BLOCKED
    assert "no credential reference" in no_credential.detail


def test_the_secret_travels_on_stdin_and_never_in_argv_or_the_environment(
    password: str, monkeypatch: pytest.MonkeyPatch
):
    seen: dict[str, Any] = {}

    def fake_run(args: list[str], **kwargs: Any) -> subprocess.CompletedProcess:
        seen["args"] = list(args)
        seen["input"] = kwargs.get("input")
        seen["env"] = kwargs.get("env")
        answer = {"status": "ok", "detail": "connected and SELECT 1 returned",
                  "connection_id": "pg", "context": {}, "secret_ref": "env:PG_PROBE_PASSWORD"}
        return subprocess.CompletedProcess(args, 0, stdout=json.dumps(answer), stderr="")

    monkeypatch.setattr(probe.subprocess, "run", fake_run)
    result = probe.test_connection(postgres_connection())

    assert result.status == "ok"
    assert PASSWORD not in " ".join(seen["args"])
    assert seen["env"] is None  # the process environment, unchanged: nothing added to it
    handed = json.loads(seen["input"])
    assert handed["secrets"] == {"env:PG_PROBE_PASSWORD": PASSWORD}
    assert handed["connection"]["id"] == "pg"
    assert "password" not in handed["connection"]


def test_a_child_that_hangs_is_stopped_and_said(password: str, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(probe, "_CHILD_COMMAND", [sys.executable, "-c", "import time; time.sleep(30)"])
    monkeypatch.setattr(probe, "CHILD_TIMEOUT_SECONDS", 1.0)
    result = probe.test_connection(postgres_connection())
    assert result.status == UNSUPPORTED
    assert "did not answer within 1s" in result.detail
    assert "server is unaffected" in result.detail


def test_a_child_killed_by_a_signal_is_said(password: str, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(
        probe, "_CHILD_COMMAND",
        [sys.executable, "-c", "import os, signal; os.kill(os.getpid(), signal.SIGKILL)"],
    )
    result = probe.test_connection(postgres_connection())
    assert result.status == UNSUPPORTED
    assert "SIGKILL" in result.detail
    assert "wrong for this CPU" in result.detail


def test_a_child_that_crashes_is_reported_without_the_secret(
    password: str, monkeypatch: pytest.MonkeyPatch
):
    """A traceback that quoted the password would be the leak the redactor exists for."""
    monkeypatch.setattr(
        probe, "_CHILD_COMMAND",
        [sys.executable, "-c",
         f"import sys; print('boom {PASSWORD}', file=sys.stderr); sys.exit(3)"],
    )
    result = probe.test_connection(postgres_connection())
    assert result.status == UNSUPPORTED
    assert "probe itself failed" in result.detail
    assert PASSWORD not in result.detail
    assert "[REDACTED]" in result.detail


def test_an_injected_connect_stays_in_this_process(monkeypatch: pytest.MonkeyPatch):
    """A fake cannot cross into a child, so the tests that inject one run here."""
    def never(*args: Any, **kwargs: Any):
        raise AssertionError("spawned a child although a connect was injected")

    monkeypatch.setattr(probe.subprocess, "run", never)
    seen: dict[str, Any] = {}

    class Session:
        def cursor(self):
            class Cursor:
                def execute(self, sql, *a): seen["sql"] = sql
                def fetchone(self): return (1,)
                def close(self): pass
            return Cursor()
        def close(self): pass

    result = probe.test_connection(
        postgres_connection(), resolve_secret=lambda _ref: PASSWORD,
        connect=lambda **parameters: (seen.update(parameters), Session())[1],
    )
    assert result.status == "ok"
    assert seen["sql"] == "SELECT 1"


def test_the_child_module_reads_stdin_and_writes_one_document():
    """The child end, run for real: a warehouse the parent refused before spawning
    is refused by the child the same way, and the answer is one JSON object."""
    payload = {"connection": postgres_connection(config={"host": "h"}).model_dump(mode="json"),
               "secrets": {}}
    done = subprocess.run(
        [sys.executable, "-m", "lab.connections.probe_child"], input=json.dumps(payload),
        capture_output=True, text=True, timeout=60, env={**os.environ},
    )
    assert done.returncode == 0, done.stderr
    answer = json.loads(done.stdout)
    assert answer["status"] == BLOCKED
    assert "not configured yet" in answer["detail"]
