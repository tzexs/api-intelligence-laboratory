"""Where a run's four files live, once one machine's disk is not the answer.

Proposal 0014. On a laptop nothing changes: `evidence/<api>/<run>/` is four
files a person can open, and that is the right answer for one machine. On a
deployment a run recorded on one replica has to be readable from another, and
a container restart must not lose it.

What has to be true:

**The reader does not care.** Four functions are what every one of the thirty
call sites goes through, and they answer the same for a run on disk and a run
in a bucket.

**Nothing is lost when a bucket appears.** A workspace with runs already on
disk keeps them: the bucket is read first and the filesystem underneath it,
because losing the older half because a variable was set is not a migration.

**A run goes up whole, and the manifest goes last.** A process killed
mid-upload leaves a run without a manifest, which is what "did not finish"
looks like — the same rule the filesystem version already relied on.

**An unreachable bucket does not lose a run.** It is on this disk either way,
and an exception at the moment an investigation finished would be the worst
possible time for one.

The S3 half runs against the MinIO in compose.yaml:

    docker compose up -d
    LAB_TEST_S3_ENDPOINT='http://localhost:59000' \
    AWS_ACCESS_KEY_ID=forge AWS_SECRET_ACCESS_KEY=forge-secret \
    AWS_DEFAULT_REGION=us-east-1 \
      uv run --extra s3 pytest tests/test_evidence_store.py
"""

from __future__ import annotations

import contextlib
import json
import os
from pathlib import Path

import pytest

from lab.bench import evidence as evidence_mod
from lab.bench.evidence_store import (
    RUN_FILES,
    BucketEvidence,
    FilesystemEvidence,
    key_for,
    store_for,
)

S3_ENDPOINT = os.environ.get("LAB_TEST_S3_ENDPOINT")
S3_BUCKET = os.environ.get("LAB_TEST_S3_BUCKET", "forge-test")

MANIFEST = {"run_id": "run-1", "api_id": "demo", "request_count": 2}
OBSERVATIONS = '{"experiment": "basic", "status": "ok"}\n'
INTERACTIONS = '{"id": "i1", "response": {"status": 200}}\n'


def _on_disk(root: Path, api_id: str = "demo", run_id: str = "run-1") -> Path:
    run = root / "evidence" / api_id / run_id
    run.mkdir(parents=True)
    (run / "manifest.json").write_text(json.dumps(MANIFEST), encoding="utf-8")
    (run / "observations.jsonl").write_text(OBSERVATIONS, encoding="utf-8")
    (run / "interactions.jsonl").write_text(INTERACTIONS, encoding="utf-8")
    return run


@pytest.fixture
def bucket():
    """A real S3, from compose.yaml. Skipped when it is not up."""
    if not S3_ENDPOINT:
        pytest.skip("no LAB_TEST_S3_ENDPOINT; see compose.yaml")
    from lab.platform.storage import S3Storage

    store = S3Storage(S3_BUCKET, prefix="evidence-tests", endpoint_url=S3_ENDPOINT)
    with contextlib.suppress(Exception):
        store._client.create_bucket(Bucket=S3_BUCKET)  # noqa: SLF001
    return store


# ---------------------------------------------------------------------------
# The filesystem, unchanged
# ---------------------------------------------------------------------------


def test_the_readers_answer_the_same_for_a_path_and_a_reference(root: Path):
    """Thirty call sites pass a directory. They keep working, unchanged."""
    directory = _on_disk(root)
    reference = FilesystemEvidence(root).runs("demo")[0]

    assert evidence_mod.read_manifest(directory) == evidence_mod.read_manifest(reference)
    assert evidence_mod.read_observations(directory) == evidence_mod.read_observations(
        reference
    )
    assert evidence_mod.read_interactions(directory) == evidence_mod.read_interactions(
        reference
    )
    assert reference.name == directory.name


def test_a_missing_file_reads_as_absent_rather_than_raising(root: Path):
    """A run that produced no observations is ordinary, not an error."""
    run = root / "evidence" / "demo" / "run-1"
    run.mkdir(parents=True)
    reference = FilesystemEvidence(root).runs("demo")[0]

    assert evidence_mod.read_observations(reference) == []
    assert evidence_mod.read_manifest(reference) == {}


def test_with_no_bucket_configured_the_store_is_the_filesystem(root: Path, monkeypatch):
    monkeypatch.delenv("LAB_S3_BUCKET", raising=False)
    store = store_for(root, workspace="acme-lab")
    assert isinstance(store, FilesystemEvidence)


def test_a_workspace_with_no_slug_stays_on_the_filesystem(root: Path, monkeypatch):
    """Without a slug there is no safe key: two tenants would share a prefix."""
    monkeypatch.setenv("LAB_S3_BUCKET", "forge-test")
    assert isinstance(store_for(root, workspace=None), FilesystemEvidence)


# ---------------------------------------------------------------------------
# The bucket
# ---------------------------------------------------------------------------


def test_a_run_uploaded_whole_reads_back_the_same(root: Path, bucket):
    store = BucketEvidence(bucket, "acme-lab", FilesystemEvidence(root))
    store.put_run("demo", "run-9", {
        "manifest.json": json.dumps(MANIFEST),
        "observations.jsonl": OBSERVATIONS,
        "interactions.jsonl": INTERACTIONS,
    })

    reference = next(r for r in store.runs("demo") if r.run_id == "run-9")
    assert reference.in_bucket
    assert evidence_mod.read_manifest(reference)["request_count"] == 2
    assert evidence_mod.read_observations(reference) == [
        {"experiment": "basic", "status": "ok"}
    ]
    assert evidence_mod.read_interactions(reference)[0]["id"] == "i1"


def test_runs_on_disk_are_not_lost_when_a_bucket_appears(root: Path, bucket):
    """Losing the older half because a variable was set is not a migration."""
    _on_disk(root, run_id="run-old")
    store = BucketEvidence(bucket, "acme-lab", FilesystemEvidence(root))
    store.put_run("demo", "run-new", {"manifest.json": json.dumps(MANIFEST)})

    found = {r.run_id: r for r in store.runs("demo")}
    assert set(found) >= {"run-old", "run-new"}
    assert not found["run-old"].in_bucket and found["run-new"].in_bucket
    # And the older one still reads, from where it actually is.
    assert evidence_mod.read_interactions(found["run-old"])[0]["id"] == "i1"


def test_the_manifest_is_uploaded_last(root: Path, bucket):
    """"Has a manifest" is what tells a finished run from an interrupted one."""
    assert RUN_FILES[-1] == "manifest.json"

    seen: list[str] = []
    original = bucket.put

    def watched(key, data, content_type=None):
        seen.append(key.rsplit("/", 1)[-1])
        return original(key, data, content_type)

    bucket.put = watched
    BucketEvidence(bucket, "acme-lab", FilesystemEvidence(root)).put_run(
        "demo", "run-order", {name: "{}" for name in RUN_FILES}
    )
    assert seen[-1] == "manifest.json"


def test_the_key_carries_the_workspace(root: Path):
    """So a bucket policy can be per tenant, and a loose object is attributable."""
    assert key_for("acme-lab", "demo", "run-1", "manifest.json") == (
        "evidence/acme-lab/demo/run-1/manifest.json"
    )


# ---------------------------------------------------------------------------
# What a run does when the bucket is not there
# ---------------------------------------------------------------------------


def test_an_unreachable_bucket_does_not_lose_the_run(root: Path):
    """It is on this disk either way. An exception here is the worst timing."""
    from lab.core.context import Environment
    from lab.core.redaction import Redactor
    from lab.runtime.recorder import Recorder

    class Broken(FilesystemEvidence):
        def put_run(self, api_id, run_id, files):
            raise RuntimeError("the bucket is not reachable")

    recorder = Recorder(
        root=root, api_id="demo", environment=Environment.SIMULATED,
        redactor=Redactor(), base_dir=root / "evidence", store=Broken(root),
    )
    recorder.finalise({"max_requests": 1}, ["basic"])

    assert (recorder.dir / "manifest.json").exists()
    assert evidence_mod.read_manifest(recorder.dir)["run_id"] == recorder.run_id


def test_a_finished_run_is_handed_to_the_store(root: Path):
    from lab.core.context import Environment
    from lab.core.redaction import Redactor
    from lab.runtime.recorder import Recorder

    handed: dict = {}

    class Watching(FilesystemEvidence):
        def put_run(self, api_id, run_id, files):
            handed.update({"api": api_id, "run": run_id, "files": sorted(files)})

    recorder = Recorder(
        root=root, api_id="demo", environment=Environment.SIMULATED,
        redactor=Redactor(), base_dir=root / "evidence", store=Watching(root),
    )
    recorder.log("started")
    recorder.finalise({"max_requests": 1}, ["basic"])

    assert handed["api"] == "demo" and handed["run"] == recorder.run_id
    assert "manifest.json" in handed["files"] and "log.jsonl" in handed["files"]


def test_a_run_recorded_here_is_readable_from_another_machine(root: Path, bucket, tmp_path):
    """The whole proposal, in one assertion.

    A run recorded on one replica has to be readable from another, and a
    container restart must not lose it. The second store is given an empty
    directory, so nothing it finds can have come from the first one's disk.
    """
    from lab.core.context import Environment
    from lab.core.redaction import Redactor
    from lab.runtime.recorder import Recorder

    here = BucketEvidence(bucket, "acme-lab", FilesystemEvidence(root))
    recorder = Recorder(
        root=root, api_id="demo", environment=Environment.SIMULATED,
        redactor=Redactor(), base_dir=root / "evidence", store=here,
    )
    recorder.log("started")
    recorder.finalise({"max_requests": 5}, ["basic"])

    elsewhere = BucketEvidence(
        bucket, "acme-lab", FilesystemEvidence(tmp_path / "another-machine")
    )
    found = [r for r in elsewhere.runs("demo") if r.run_id == recorder.run_id]
    assert found and found[0].in_bucket
    assert evidence_mod.read_manifest(found[0])["run_id"] == recorder.run_id


def test_one_workspace_cannot_read_another_workspaces_runs(root: Path, bucket):
    """The workspace is in the key, and that is what keeps two tenants apart."""
    from lab.core.context import Environment
    from lab.core.redaction import Redactor
    from lab.runtime.recorder import Recorder

    theirs = BucketEvidence(bucket, "their-workspace", FilesystemEvidence(root))
    recorder = Recorder(
        root=root, api_id="demo", environment=Environment.SIMULATED,
        redactor=Redactor(), base_dir=root / "evidence", store=theirs,
    )
    recorder.finalise({"max_requests": 1}, ["basic"])

    ours = BucketEvidence(bucket, "our-workspace", FilesystemEvidence(root / "empty"))
    assert [r.run_id for r in ours.runs("demo")] == []


def test_an_empty_file_is_not_uploaded(root: Path, bucket):
    """A fix, not a tidy-up: a zero-length PUT costs the next request 30 seconds.

    A run with no interactions — a dry run, or one that aborted before
    sending — writes an empty `interactions.jsonl`. Against MinIO a
    zero-length PUT leaves the connection in a state the next request waits
    out: measured at 30.26s for the request after it. Nothing is lost by
    skipping it, because an absent object and an empty one read the same.
    """
    import time

    store = BucketEvidence(bucket, "acme-lab", FilesystemEvidence(root))
    started = time.monotonic()
    store.put_run("demo", "run-empty", {
        "interactions.jsonl": "",
        "log.jsonl": '{"event": "started"}\n',
        "manifest.json": json.dumps(MANIFEST),
    })
    assert time.monotonic() - started < 10, "an empty upload stalled the next request"

    reference = next(r for r in store.runs("demo") if r.run_id == "run-empty")
    # The run is there, and the file that was not written reads as no rows —
    # exactly as an empty file on disk does.
    assert evidence_mod.read_manifest(reference)["request_count"] == 2
    assert evidence_mod.read_interactions(reference) == []
