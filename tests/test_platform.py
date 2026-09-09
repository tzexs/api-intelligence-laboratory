"""The infrastructure seams, against the fallback *and* against the real thing.

Each of cache, storage and queue has an implementation that needs nothing
installed. That is what keeps the suite runnable, and it is also the failure
this module exists to prevent: "works in memory, breaks on Redis" is exactly
what a seam with only a fallback test invites. So every claim below is made
twice where a service is available, once where it is not, and the parametrised
fixtures are what make the two the same assertions rather than two suites.

    docker compose up -d
    LAB_TEST_REDIS_URL='redis://localhost:56379/0' \
    LAB_TEST_S3_ENDPOINT='http://localhost:59000' \
    AWS_ACCESS_KEY_ID=forge AWS_SECRET_ACCESS_KEY=forge-secret \
    AWS_DEFAULT_REGION=us-east-1 \
      uv run pytest tests/test_platform.py
"""

from __future__ import annotations

import os

import pytest

from lab.platform.cache import InMemoryCache, RedisCache, cache_for
from lab.platform.queue import InProcessQueue, RedisQueue, queue_for
from lab.platform.storage import (
    AzureBlobStorage,
    LocalStorage,
    S3Storage,
    digest,
    key_for,
    storage_configured,
    storage_for,
)

REDIS_URL = os.environ.get("LAB_TEST_REDIS_URL")
S3_ENDPOINT = os.environ.get("LAB_TEST_S3_ENDPOINT")
#: Azurite's own development account, published by Microsoft and identical on
#: every machine. It is a fixture credential in the sense `lab:lab` is one for
#: the compose PostgreSQL: there is nothing behind it to protect.
AZURITE_URL = os.environ.get("LAB_TEST_AZURITE_URL")
AZURITE_CONNECTION = (
    "DefaultEndpointsProtocol=http;AccountName=devstoreaccount1;"
    "AccountKey=Eby8vdM02xNOcqFlqUwJPLlmEtlCDXJ1OUzFT50uSRZ6IFsuFq2UVErCz4I6tq/K1SZFPTOtr/KBHBeksoGMGw==;"
    f"BlobEndpoint={AZURITE_URL}/devstoreaccount1;"
)
AZURE_CONTAINER = os.environ.get("LAB_TEST_AZURE_CONTAINER", "forge-test")
S3_BUCKET = os.environ.get("LAB_TEST_S3_BUCKET", "forge-test")


# ---------------------------------------------------------------------------
# Cache, and the thing it actually fixes
# ---------------------------------------------------------------------------


@pytest.fixture(params=["memory", "redis"])
def cache(request):
    if request.param == "redis":
        if not REDIS_URL:
            pytest.skip("no LAB_TEST_REDIS_URL; see compose.yaml")
        made = RedisCache(REDIS_URL)
        made._client.flushdb()  # noqa: SLF001 - a test database, emptied per test
        return made
    return InMemoryCache()


def test_a_value_comes_back(cache):
    cache.set("k", b"v")
    assert cache.get("k") == b"v"
    cache.delete("k")
    assert cache.get("k") is None


def test_a_missing_key_is_none_rather_than_an_error(cache):
    """A cold cache is slower, never wrong. Nothing here may raise on a miss."""
    assert cache.get("never-written") is None


def test_revoking_a_token_is_visible_to_whoever_asks(cache):
    """The defect this is really for.

    Revocation used to be a Python set in one process: a restart un-revoked
    every token somebody had signed out, and behind two processes signing out
    of one left the other still accepting it.
    """
    assert cache.is_revoked("jti-1") is False
    cache.revoke("jti-1")
    assert cache.is_revoked("jti-1") is True
    assert cache.is_revoked("jti-2") is False


@pytest.mark.skipif(not REDIS_URL, reason="no LAB_TEST_REDIS_URL")
def test_a_second_client_sees_the_same_revocation():
    """The whole reason Redis is worth a dependency, stated as an assertion.

    Two connections stand in for two processes behind a load balancer. The
    in-memory fallback cannot pass this, and that is the point.
    """
    one, two = RedisCache(REDIS_URL), RedisCache(REDIS_URL)
    one._client.flushdb()  # noqa: SLF001
    one.revoke("shared-jti")
    assert two.is_revoked("shared-jti") is True


def test_cache_for_never_raises_when_nothing_is_configured(monkeypatch):
    monkeypatch.delenv("REDIS_URL", raising=False)
    monkeypatch.delenv("LAB_REDIS_URL", raising=False)
    assert isinstance(cache_for(), InMemoryCache)


@pytest.mark.skipif(not REDIS_URL, reason="no LAB_TEST_REDIS_URL")
def test_describe_never_leaks_the_password():
    """A URL can carry a credential and a log line has no business holding one."""
    described = RedisCache(REDIS_URL).describe()
    assert "://" not in described


# ---------------------------------------------------------------------------
# Object storage
# ---------------------------------------------------------------------------


@pytest.fixture(params=["local", "s3", "azure"])
def storage(request, tmp_path):
    """One set of assertions, three backends.

    Parametrised rather than duplicated on purpose: an interface with two
    implementations is a promise that they behave alike, and the only way to
    keep that promise is to run the same tests through both. Azure Blob has no
    S3 API, so MinIO cannot stand in for it -- Azurite is a second server for a
    second implementation, and skipping when it is absent keeps the suite
    runnable on a machine with nothing installed.
    """
    if request.param == "azure":
        if not AZURITE_URL:
            pytest.skip("no LAB_TEST_AZURITE_URL; see compose.yaml")
        store = AzureBlobStorage(
            AZURE_CONTAINER, prefix="tests", connection_string=AZURITE_CONNECTION)
        with __import__("contextlib").suppress(Exception):
            store._container.create_container()  # noqa: SLF001
        return store
    if request.param == "s3":
        if not S3_ENDPOINT:
            pytest.skip("no LAB_TEST_S3_ENDPOINT; see compose.yaml")
        store = S3Storage(S3_BUCKET, prefix="tests", endpoint_url=S3_ENDPOINT)
        # The compose MinIO keeps its data on a tmpfs, so the bucket is gone
        # after every `docker compose down`. Creating it here rather than in a
        # setup step nobody remembers is what makes these tests runnable from a
        # clean machine.
        with __import__("contextlib").suppress(Exception):
            store._client.create_bucket(Bucket=S3_BUCKET)  # noqa: SLF001
        return store
    return LocalStorage(tmp_path / "uploads")


def test_a_document_round_trips(storage):
    stored = storage.store(
        workspace_slug="acme-ws", filename="api-docs.pdf",
        data=b"%PDF-1.4 pretend", content_type="application/pdf",
    )
    assert storage.get(stored.key) == b"%PDF-1.4 pretend"
    assert stored.byte_length == 16
    assert stored.sha256 == digest(b"%PDF-1.4 pretend")


def test_the_same_bytes_land_in_the_same_place(storage):
    """Content-addressed: two people uploading one file store it once."""
    first = storage.store(workspace_slug="w", filename="a.pdf", data=b"same")
    second = storage.store(workspace_slug="w", filename="a.pdf", data=b"same")
    assert first.key == second.key


def test_different_bytes_land_somewhere_else(storage):
    first = storage.store(workspace_slug="w", filename="a.pdf", data=b"one")
    second = storage.store(workspace_slug="w", filename="a.pdf", data=b"two")
    assert first.key != second.key


def test_the_key_carries_the_workspace_and_the_digest():
    """So an object found loose is attributable, and a bucket policy is writable."""
    key = key_for("acme-ws", "a" * 64, "docs.pdf")
    assert key == f"documents/acme-ws/{'a' * 64}/docs.pdf"


def test_a_filename_cannot_climb_out_of_the_workspace():
    key = key_for("acme-ws", "b" * 64, "../../etc/passwd")
    assert ".." not in key


def test_local_storage_refuses_a_key_that_escapes_the_root(tmp_path):
    """The one bug this class must not have."""
    store = LocalStorage(tmp_path / "uploads")
    with pytest.raises(ValueError, match="escapes"):
        store.put("../../escaped", b"x")


def test_storage_for_falls_back_to_files(monkeypatch, tmp_path):
    monkeypatch.delenv("LAB_S3_BUCKET", raising=False)
    assert isinstance(storage_for(tmp_path), LocalStorage)


# ---------------------------------------------------------------------------
# Queue
# ---------------------------------------------------------------------------


@pytest.fixture(params=["memory", "redis"])
def run_queue(request):
    if request.param == "redis":
        if not REDIS_URL:
            pytest.skip("no LAB_TEST_REDIS_URL; see compose.yaml")
        cache = RedisCache(REDIS_URL)
        cache._client.flushdb()  # noqa: SLF001
        return RedisQueue(cache)
    return InProcessQueue()


def test_runs_come_back_in_the_order_they_went_in(run_queue):
    run_queue.push(7)
    run_queue.push(8)
    assert run_queue.depth() == 2
    assert (run_queue.claim(), run_queue.claim()) == (7, 8)


def test_an_empty_queue_claims_nothing_rather_than_blocking(run_queue):
    assert run_queue.claim() is None
    assert run_queue.depth() == 0


@pytest.mark.skipif(not REDIS_URL, reason="no LAB_TEST_REDIS_URL")
def test_a_second_worker_does_not_get_the_same_run():
    """Two workers, one run. Exactly one of them may claim it."""
    one = RedisQueue(RedisCache(REDIS_URL))
    two = RedisQueue(RedisCache(REDIS_URL))
    one._client.flushdb()  # noqa: SLF001
    one.push(42)
    claimed = [one.claim(), two.claim()]
    assert sorted(c for c in claimed if c is not None) == [42]


def test_queue_for_follows_the_cache(monkeypatch):
    monkeypatch.delenv("REDIS_URL", raising=False)
    monkeypatch.delenv("LAB_REDIS_URL", raising=False)
    assert isinstance(queue_for(), InProcessQueue)


# ---------------------------------------------------------------------------
# Which store an installation uses, and the one it must not use two of
# ---------------------------------------------------------------------------


def test_an_azure_container_selects_the_azure_backend(monkeypatch, tmp_path):
    monkeypatch.delenv("LAB_S3_BUCKET", raising=False)
    monkeypatch.setenv("LAB_AZURE_BLOB_CONTAINER", "evidence")
    monkeypatch.setenv("LAB_AZURE_STORAGE_CONNECTION_STRING", AZURITE_CONNECTION)
    assert storage_configured() is True
    assert isinstance(storage_for(tmp_path), AzureBlobStorage)


def test_two_stores_configured_is_refused_rather_than_resolved(monkeypatch, tmp_path):
    """Somebody mid-migration. Picking one would scatter half a workspace."""
    monkeypatch.setenv("LAB_S3_BUCKET", "forge")
    monkeypatch.setenv("LAB_AZURE_BLOB_CONTAINER", "forge")
    with pytest.raises(RuntimeError, match="Objects go to one store"):
        storage_for(tmp_path)


def test_an_azure_container_with_no_account_says_which_half_is_missing(monkeypatch):
    monkeypatch.delenv("LAB_S3_BUCKET", raising=False)
    monkeypatch.delenv("LAB_AZURE_STORAGE_ACCOUNT_URL", raising=False)
    monkeypatch.delenv("LAB_AZURE_STORAGE_CONNECTION_STRING", raising=False)
    monkeypatch.setenv("LAB_AZURE_BLOB_CONTAINER", "evidence")
    with pytest.raises(RuntimeError, match="LAB_AZURE_STORAGE_ACCOUNT_URL"):
        storage_for(None)


def test_evidence_follows_the_same_answer(monkeypatch):
    """An installation on Azure must not silently keep evidence on a disk."""
    from lab.bench import evidence_store

    monkeypatch.delenv("LAB_S3_BUCKET", raising=False)
    monkeypatch.delenv("LAB_AZURE_BLOB_CONTAINER", raising=False)
    assert evidence_store.configured() is False
    monkeypatch.setenv("LAB_AZURE_BLOB_CONTAINER", "evidence")
    assert evidence_store.configured() is True
