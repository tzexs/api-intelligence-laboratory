"""Proposal 0013 step 4: an API added through the interface is a row.

The last of the workspace objects to move, and the one Proposal 0010 §3 said
would need a piece nothing else needed: `lab` and `bench` read an API from a
directory in a dozen modules, so a row is written back out as one at the edge
rather than teaching all of them a second source. What that has to keep true:

**An API is a row or a corpus entry, never both.** The corpus is research
material in git; what somebody adds is theirs. A key that was both would send
one person to the file and another to the row.

**The runner still reads a directory.** Materialising is the whole seam, and
the copy it writes is a cache: deleting it costs a rewrite and loses nothing.

**Evidence stays in the workspace.** A run against a workspace API records
where every other run does, not in the temporary directory its definition was
written into.

**The mirror does not delete it.** `bench db sync` prunes what the corpus no
longer has, and a workspace API has no directory to be missing from.
"""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml
from fastapi.testclient import TestClient

from lab.apis import materialise as materialise_mod
from lab.apis import registry as apis_mod
from lab.apis.registry import ApiRecord
from lab.db.records import Records
from lab.workbench.app import create_app

SPEC = {
    "id": "acme", "provider": "Acme", "name": "Acme API", "tier": "C",
    "role": "development", "environment": "production",
    "base_url": "https://api.acme.invalid", "allowed_hosts": ["api.acme.invalid"],
    "auth": {"mode": "none", "required": False},
    "budget": {"max_requests": 5, "min_interval_seconds": 0.0},
}
ENDPOINT = {
    "id": "get__things",
    "operation": {"method": "GET", "path": "/things", "server": "https://api.acme.invalid"},
    "parameters": [], "responses": [], "declared": {}, "runtime": {},
}


@pytest.fixture
def records(root: Path) -> Records:
    return Records.local(root)


def _record(**overrides) -> ApiRecord:
    return ApiRecord(key="acme", spec=dict(SPEC), endpoints={"get__things": dict(ENDPOINT)},
                     **overrides)


# ---------------------------------------------------------------------------
# A row, and never beside the corpus
# ---------------------------------------------------------------------------


def test_a_workspace_api_is_a_row_and_writes_no_corpus_directory(
    records: Records, root: Path
):
    apis_mod.create_api(records, _record(), root=root)

    assert apis_mod.origin_of(records, "acme") == apis_mod.WORKSPACE
    assert apis_mod.api_keys(records) == ["acme"]
    assert not (root / "corpus" / "acme").exists()
    assert apis_mod.load_api_record(records, "acme").spec["base_url"] == SPEC["base_url"]


def test_a_key_the_corpus_owns_is_refused(records: Records, root: Path):
    """An API is a corpus entry or a workspace record, never both (0010 §5)."""
    (root / "corpus" / "acme").mkdir(parents=True)
    (root / "corpus" / "acme" / "api.yaml").write_text(yaml.safe_dump(SPEC), "utf-8")

    with pytest.raises(apis_mod.ApiRecordError, match="corpus entry"):
        apis_mod.create_api(records, _record(), root=root)


def test_the_projection_is_read_off_the_document(records: Records, root: Path):
    """The row and the document it carries cannot disagree about the base URL."""
    from sqlalchemy import select

    from lab.db.models import Api

    apis_mod.create_api(records, _record(), root=root)
    with records.session() as session:
        row = session.execute(select(Api).filter_by(api_key="acme")).scalar_one()
        assert row.base_url == SPEC["base_url"]
        assert row.name == "Acme API"
        assert row.budget_max_requests == 5
        assert [e.endpoint_key for e in row.endpoints] == ["get__things"]
        assert row.endpoints[0].method == "GET"
        assert row.endpoints[0].path == "/things"


# ---------------------------------------------------------------------------
# Materialising: the runner keeps one way to read an API
# ---------------------------------------------------------------------------


def test_a_row_is_written_out_as_a_directory_a_loader_reads(records: Records, root: Path):
    from lab.bench.registry import load_bench_api

    apis_mod.create_api(records, _record(), root=root)
    staged = materialise_mod.materialise(records, "acme")

    api = load_bench_api(staged, "acme")
    assert api.spec.base_url == SPEC["base_url"]
    assert [e.id for e in api.endpoints] == ["get__things"]
    # Nowhere near the workspace: writing into `corpus/` is what 0010 §1 found.
    assert root not in staged.parents and staged != root


def test_the_written_directory_is_a_cache_and_survives_being_deleted(
    records: Records, root: Path
):
    import shutil

    apis_mod.create_api(records, _record(), root=root)
    staged = materialise_mod.materialise(records, "acme")
    shutil.rmtree(staged)

    again = materialise_mod.materialise(records, "acme")
    assert (again / "corpus" / "acme" / "api.yaml").exists()


def test_an_endpoint_that_left_the_row_does_not_survive_as_a_file(
    records: Records, root: Path
):
    apis_mod.create_api(records, _record(), root=root)
    materialise_mod.materialise(records, "acme")

    apis_mod.update_api(records, ApiRecord(
        key="acme", spec=dict(SPEC),
        endpoints={"get__other": {**ENDPOINT, "id": "get__other"}},
    ))
    staged = materialise_mod.materialise(records, "acme")
    written = sorted(p.stem for p in (staged / "corpus" / "acme" / "endpoints").glob("*.yaml"))
    assert written == ["get__other"]


def test_two_workspaces_in_two_databases_do_not_share_a_directory(root: Path):
    """The id is only unique within one database, and the cache is shared."""
    (root / "one").mkdir()
    (root / "two").mkdir()
    one = Records.local(root / "one")
    two = Records.local(root / "two")

    assert one.workspace_id == two.workspace_id  # both are the first workspace
    assert materialise_mod.workspace_root(one) != materialise_mod.workspace_root(two)


# ---------------------------------------------------------------------------
# Through the interface
# ---------------------------------------------------------------------------


def test_an_api_created_in_the_interface_runs_and_records_where_runs_go(
    root: Path,
):
    """The whole point of materialising, asserted end to end.

    The definition is a row, the runner reads a directory, and the evidence
    lands in the workspace rather than in the directory the definition was
    written into.
    """
    (root / "corpus").mkdir()
    client = TestClient(create_app(root))
    created = client.post("/api/apis/manual", json={
        "api_id": "acme", "name": "Acme API", "provider": "Acme",
        "base_url": "https://api.acme.invalid", "allowed_hosts": ["api.acme.invalid"],
        "approved_hosts": True,
    })
    assert created.status_code == 200, created.text

    assert not (root / "corpus" / "acme" / "api.yaml").exists()
    assert client.get("/api/apis/acme").json()["base_url"] == "https://api.acme.invalid"
    assert "acme" in [a["id"] for a in client.get("/api/apis").json()["apis"]]

    workbench = client.app.state.workbench
    assert workbench.api("acme").root == root  # evidence goes to the workspace


def test_deleting_a_workspace_api_removes_the_row_and_keeps_its_runs(root: Path):
    (root / "corpus").mkdir()
    client = TestClient(create_app(root))
    client.post("/api/apis/manual", json={
        "api_id": "acme", "name": "Acme API", "provider": "Acme",
        "base_url": "https://api.acme.invalid", "allowed_hosts": ["api.acme.invalid"],
        "approved_hosts": True,
    })

    result = client.delete("/api/apis/acme")
    assert result.status_code == 200, result.text
    assert result.json()["runs_kept"] == 0
    assert apis_mod.origin_of(Records.local(root), "acme") is None
    assert client.get("/api/apis/acme").status_code == 400


def test_the_mirror_counts_a_workspace_api_and_never_prunes_it(root: Path):
    """`bench db sync` prunes what the corpus no longer has. This has no directory."""
    from lab.db.sync import sync_workspace

    (root / "corpus").mkdir()
    client = TestClient(create_app(root))
    client.post("/api/apis/manual", json={
        "api_id": "acme", "name": "Acme API", "provider": "Acme",
        "base_url": "https://api.acme.invalid", "allowed_hosts": ["api.acme.invalid"],
        "approved_hosts": True,
    })

    records = Records.local(root)
    report = sync_workspace(root, records.engine)
    assert report.counts["apis"] == 1
    assert "apis_removed" not in report.counts
    assert apis_mod.origin_of(records, "acme") == apis_mod.WORKSPACE
