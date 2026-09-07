"""`bench export`: what the rows say, in a shape a person can read and diff.

Proposal 0010 §4 named the cost of the record moving into the database — a row
is not diffable by opening it — and named this as what pays it back. Proposal
0013 step 5 is where it got built. What has to be true:

**Everything the workspace owns comes out.** An export that quietly omitted an
entity would be worse than none: somebody would read it and believe it.

**Nothing reads it back.** There is no import, deliberately (0010, question 3),
and every file says so in its header.

**No credential is in it.** Structural rather than careful — no model here has
a field a value could occupy — and asserted against the bytes anyway.

**Never into the workspace itself.** An export written there would put a
workspace API beside the research corpus, where every reader that tells them
apart stops being able to.
"""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml
from fastapi.testclient import TestClient

from lab.db.records import Records
from lab.export import ExportRefused, export_workspace
from lab.workbench.app import create_app

SNOWFLAKE = {"account": "ab12345.eu-west-1", "user": "READER",
             "warehouse": "COMPUTE_WH", "database": "RAW", "schema": "PUBLIC"}


@pytest.fixture
def client(root: Path) -> TestClient:
    (root / "corpus").mkdir(exist_ok=True)
    return TestClient(create_app(root))


@pytest.fixture
def filled(client: TestClient) -> TestClient:
    """One of everything a workspace can own."""
    client.post("/api/connections", json={
        "name": "Analytics", "type": "snowflake", "config": dict(SNOWFLAKE),
        "secret_ref": "env:SNOWFLAKE_PASSWORD"})
    client.post("/api/datasets", json={
        "name": "Customers", "connection_id": "analytics", "sql": "SELECT 1"})
    client.post("/api/profiles", json={
        "name": "Company Key", "type": "api_key_header", "parameter": "X-API-Key",
        "secret_ref": "env:COMPANY_KEY"})
    client.post("/api/secrets", json={
        "name": "Yardi password", "ref": "aws:prod/lab/yardi#password"})
    assert client.post("/api/apis/manual", json={
        "api_id": "acme", "name": "Acme API", "provider": "Acme",
        "base_url": "https://api.acme.invalid",
        "allowed_hosts": ["api.acme.invalid"], "approved_hosts": True,
    }).status_code == 200
    client.post("/api/projects", json={"name": "Rent roll"})
    client.post("/api/projects/rent-roll/apis", json={"api_id": "acme"})
    return client


def _export(root: Path, into: Path):
    return export_workspace(Records.local(root), into, root=root)


def _read(path: Path) -> dict:
    """One exported document, past its header. Comments are dropped by line.

    Splitting on the first blank line would depend on how each header happens
    to end, which is a property of the prose rather than of the format.
    """
    body = "\n".join(
        line for line in path.read_text("utf-8").splitlines()
        if not line.lstrip().startswith("#")
    )
    return yaml.safe_load(body)


def test_everything_the_workspace_owns_comes_out(filled: TestClient, root: Path):
    into = root / "exported"
    report = _export(root, into)

    assert report.counts == {
        "connections": 1, "datasets": 1, "profiles": 1, "declared secrets": 1,
        "projects": 1, "apis": 1,
    }
    written = sorted(str(p.relative_to(into)) for p in into.rglob("*") if p.is_file())
    assert written == [
        "README.md",
        "connections/analytics.yaml",
        "corpus/acme/api.yaml",
        "datasets/customers.yaml",
        "profiles/company-key.yaml",
        "projects/rent-roll/project.yaml",
        "secrets/yardi-password.yaml",
    ]


def test_every_file_says_it_is_export_only(filled: TestClient, root: Path):
    """There is no import. A file that did not say so would invite one."""
    into = root / "exported"
    _export(root, into)

    for path in into.rglob("*.yaml"):
        assert "EXPORT ONLY" in path.read_text("utf-8"), path
    assert "nothing reads it back" in (into / "README.md").read_text("utf-8")


def test_the_content_is_what_the_row_says(filled: TestClient, root: Path):
    into = root / "exported"
    _export(root, into)

    connection = _read(into / "connections" / "analytics.yaml")
    assert connection["config"] == SNOWFLAKE
    assert connection["secret_ref"] == "env:SNOWFLAKE_PASSWORD"

    api = _read(into / "corpus" / "acme" / "api.yaml")
    assert api["base_url"] == "https://api.acme.invalid"

    project = _read(into / "projects" / "rent-roll" / "project.yaml")
    assert [m["api"] for m in project["members"]] == ["acme"]


def test_no_credential_value_is_written(filled: TestClient, root: Path, monkeypatch):
    """The references are there; the values they name are not.

    A value is set in the environment first, so this is a real scan rather
    than a scan of a workspace that never had one to leak.
    """
    monkeypatch.setenv("SNOWFLAKE_PASSWORD", "a-real-looking-secret-value")
    monkeypatch.setenv("COMPANY_KEY", "another-real-looking-value")
    into = root / "exported"
    _export(root, into)

    everything = "\n".join(
        p.read_text("utf-8") for p in into.rglob("*") if p.is_file()
    )
    assert "a-real-looking-secret-value" not in everything
    assert "another-real-looking-value" not in everything
    # The references are the point, and they are safe to read.
    assert "env:SNOWFLAKE_PASSWORD" in everything
    assert "aws:prod/lab/yardi#password" in everything


def test_no_cache_detail_leaks_into_an_export(filled: TestClient, root: Path):
    """The API writer is shared with the runner, which stamps its directories."""
    into = root / "exported"
    _export(root, into)
    assert not list((into / "corpus" / "acme").glob(".*"))


def test_writing_into_the_workspace_itself_is_refused(filled: TestClient, root: Path):
    """It would put a workspace API beside the research corpus."""
    with pytest.raises(ExportRefused, match="workspace itself"):
        _export(root, root)


def test_an_empty_workspace_exports_the_explanation_and_nothing_else(
    client: TestClient, root: Path
):
    into = root / "exported"
    report = _export(root, into)

    assert report.total == 0
    assert [p.name for p in into.rglob("*") if p.is_file()] == ["README.md"]


def test_an_export_is_not_read_back_by_adoption(filled: TestClient, root: Path):
    """The one thing that reads these directories reads them once, before this.

    `adopt_files` takes in the files a workspace had *before* the flip and
    records that it did, so an export written afterwards is never adopted --
    which is what stops "export, edit, restart" from being an import nobody
    designed.
    """
    from lab.connections import registry as connections_mod

    records = Records.local(root)
    _export(root, root / "exported")

    # Move the export where adoption would look, and prove it changes nothing.
    (root / "exported" / "connections").rename(root / "connections")
    (root / "connections" / "analytics.yaml").write_text(
        (root / "connections" / "analytics.yaml").read_text("utf-8").replace(
            "READER", "SOMEBODY_ELSE"
        ),
        encoding="utf-8",
    )
    assert connections_mod.adopt_files(records, root).adopted == 0
    assert connections_mod.load_connection(records, "analytics").config["user"] == "READER"
