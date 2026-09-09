"""Where uploaded files live: an object store when configured, files when not.

The immediate use is API documentation somebody attaches — the thing a model
will eventually read to propose an API. The AI half does not exist yet, and this
is deliberately only the plumbing: somewhere to put a file, a key to find it
again, and a digest that says it is the same file.

**Content-addressed.** The key is derived from the SHA-256 of the bytes, so the
same document uploaded twice is stored once and a stored object can always be
checked against whatever names it. It is the same property the evidence tree
already has, and the reason the key carries the digest rather than a name. The
``document`` table that would hold those rows arrives with the upload path
(Proposal 0010, step 4); until then this is the seam and nothing more.

**The bytes are never in PostgreSQL.** A row names where they are, the way every
credential in this schema is named rather than copied.

**Two clouds, one interface.** :class:`S3Storage` speaks S3 -- and, through
``endpoint_url``, anything S3-compatible, which is how the tests run against
MinIO. :class:`AzureBlobStorage` speaks Azure Blob, which has no S3 API and
therefore could not be reached through the first one at all. Five methods
separate them, so the rest of Forge API never learns which is underneath: the
evidence tree and the document store both ask :func:`storage_for` and get
whichever this installation configured.
"""

from __future__ import annotations

import hashlib
import os
import shutil
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Stored:
    """What a caller needs to write the row: where it went, and what it was."""

    key: str
    sha256: str
    byte_length: int


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def key_for(workspace_slug: str, sha: str, filename: str) -> str:
    """``documents/<workspace>/<sha>/<name>`` — addressed by content, per tenant.

    The workspace is in the path so a bucket policy can be written per tenant
    later, and so an object found loose is attributable. The digest is the
    directory rather than the filename because two people uploading the same
    file under different names should not store it twice.
    """
    safe = Path(filename).name.replace("/", "_")[:120] or "document"
    return f"documents/{workspace_slug}/{sha}/{safe}"


class Storage:
    """Put, get, delete, and say what you are. That is the whole seam."""

    def put(self, key: str, data: bytes, content_type: str | None = None) -> None: ...
    def get(self, key: str) -> bytes: ...
    def delete(self, key: str) -> None: ...
    def describe(self) -> str: ...

    def list_keys(self, prefix: str) -> list[str]:
        """Every key under ``prefix``. One call, however many keys come back.

        Added for the evidence store (Proposal 0014 §5), where a screen that
        lists runs asks this once per API: a caller that had to ask per run
        would make a listing slow in a way the filesystem never was.
        """
        raise NotImplementedError

    def store(
        self, *, workspace_slug: str, filename: str, data: bytes,
        content_type: str | None = None,
    ) -> Stored:
        """Hash it, put it where the hash says, and report back."""
        sha = digest(data)
        key = key_for(workspace_slug, sha, filename)
        self.put(key, data, content_type)
        return Stored(key=key, sha256=sha, byte_length=len(data))


class LocalStorage(Storage):
    """Files under the workspace. What runs when no bucket is configured.

    Not a lesser S3 — it is the correct answer for one machine, and it is what
    keeps the whole test suite running with no cloud account and no network.
    """

    def __init__(self, root: Path) -> None:
        self.root = Path(root)

    def _path(self, key: str) -> Path:
        # `key` is built by `key_for`, but a caller could pass anything, and a
        # path that escapes the root is the one bug this class must not have.
        target = (self.root / key).resolve()
        if not str(target).startswith(str(self.root.resolve())):
            raise ValueError(f"{key!r} escapes the storage root")
        return target

    def put(self, key: str, data: bytes, content_type: str | None = None) -> None:
        path = self._path(key)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)

    def get(self, key: str) -> bytes:
        return self._path(key).read_bytes()

    def delete(self, key: str) -> None:
        path = self._path(key)
        if path.exists():
            path.unlink()
            with contextlib_suppress():
                shutil.rmtree(path.parent)

    def list_keys(self, prefix: str) -> list[str]:
        base = self.root / prefix
        if not base.exists():
            return []
        return sorted(
            f"{prefix}{p.relative_to(base).as_posix()}"
            for p in base.rglob("*") if p.is_file()
        )

    def describe(self) -> str:
        return f"local files under {self.root}"


class contextlib_suppress:  # noqa: N801 - tiny, and avoids an import at module top
    """`shutil.rmtree` on a directory somebody else is using is not an error."""

    def __enter__(self) -> None:
        return None

    def __exit__(self, *_exc: object) -> bool:
        return True


class S3Storage(Storage):
    """The real one. `boto3` is already an optional dependency for Secrets Manager."""

    def __init__(
        self, bucket: str, prefix: str = "", endpoint_url: str | None = None
    ) -> None:
        try:
            import boto3  # noqa: PLC0415
        except ImportError as exc:  # pragma: no cover - depends on install
            raise RuntimeError(
                "LAB_S3_BUCKET is set but boto3 is not installed: "
                "uv sync --extra s3"
            ) from exc
        self._bucket = bucket
        self._prefix = prefix.strip("/")
        self._endpoint = endpoint_url
        # `endpoint_url` is what points this at MinIO, or at any other
        # S3-compatible store. boto3 does not know the difference, which is why
        # the tests can exercise this class rather than the filesystem fallback.
        self._client = boto3.client("s3", endpoint_url=endpoint_url)

    def _key(self, key: str) -> str:
        return f"{self._prefix}/{key}" if self._prefix else key

    def put(self, key: str, data: bytes, content_type: str | None = None) -> None:
        extra = {"ContentType": content_type} if content_type else {}
        self._client.put_object(
            Bucket=self._bucket, Key=self._key(key), Body=data, **extra
        )

    def get(self, key: str) -> bytes:
        found = self._client.get_object(Bucket=self._bucket, Key=self._key(key))
        return found["Body"].read()

    def delete(self, key: str) -> None:
        self._client.delete_object(Bucket=self._bucket, Key=self._key(key))

    def list_keys(self, prefix: str) -> list[str]:
        """Paginated, because a bucket does not stop at a thousand keys.

        The prefix this is given already narrows to one API's runs, so the
        common answer is small -- but a customer with a year of them is
        exactly who would find the un-paginated version truncating silently.
        """
        found: list[str] = []
        token: str | None = None
        while True:
            extra = {"ContinuationToken": token} if token else {}
            page = self._client.list_objects_v2(
                Bucket=self._bucket, Prefix=self._key(prefix), **extra
            )
            cut = len(self._prefix) + 1 if self._prefix else 0
            found.extend(item["Key"][cut:] for item in page.get("Contents", ()))
            if not page.get("IsTruncated"):
                return sorted(found)
            token = page.get("NextContinuationToken")

    def describe(self) -> str:
        where = f"s3://{self._bucket}"
        if self._prefix:
            where = f"{where}/{self._prefix}"
        return f"{where} via {self._endpoint}" if self._endpoint else where


class AzureBlobStorage(Storage):
    """The Azure one. Azure Blob has no S3 API, so it cannot be an endpoint URL.

    Authenticated by ``DefaultAzureCredential`` when given an account URL --
    which on Container Apps is the managed identity, so nothing about this
    installation's storage is a secret anybody has to hold. A connection string
    is accepted too, for a laptop and for Azurite; it is a credential, so it is
    read from the environment and never written anywhere.
    """

    def __init__(
        self,
        container: str,
        prefix: str = "",
        account_url: str | None = None,
        connection_string: str | None = None,
    ) -> None:
        try:
            from azure.storage.blob import BlobServiceClient  # noqa: PLC0415
        except ImportError as exc:  # pragma: no cover - depends on install
            raise RuntimeError(
                "LAB_AZURE_BLOB_CONTAINER is set but azure-storage-blob is not "
                "installed: uv sync --extra azure"
            ) from exc

        if connection_string:
            service = BlobServiceClient.from_connection_string(connection_string)
        elif account_url:
            try:
                from azure.identity import DefaultAzureCredential  # noqa: PLC0415
            except ImportError as exc:  # pragma: no cover
                raise RuntimeError(
                    "an account URL needs azure-identity: uv sync --extra azure"
                ) from exc
            service = BlobServiceClient(account_url, credential=DefaultAzureCredential())
        else:
            raise RuntimeError(
                "LAB_AZURE_BLOB_CONTAINER is set but neither "
                "LAB_AZURE_STORAGE_ACCOUNT_URL nor LAB_AZURE_STORAGE_CONNECTION_STRING "
                "is. One says which account, and the second is only for a laptop."
            )
        self._container = service.get_container_client(container)
        self._name = container
        self._prefix = prefix.strip("/")
        self._account_url = account_url

    def _key(self, key: str) -> str:
        return f"{self._prefix}/{key}" if self._prefix else key

    def put(self, key: str, data: bytes, content_type: str | None = None) -> None:
        from azure.storage.blob import ContentSettings  # noqa: PLC0415

        self._container.upload_blob(
            name=self._key(key), data=data, overwrite=True,
            content_settings=ContentSettings(content_type=content_type)
            if content_type else None,
        )

    def get(self, key: str) -> bytes:
        return self._container.download_blob(self._key(key)).readall()

    def delete(self, key: str) -> None:
        self._container.delete_blob(self._key(key))

    def list_keys(self, prefix: str) -> list[str]:
        """Paginated by the SDK's iterator, for the reason S3's is paginated here."""
        cut = len(self._prefix) + 1 if self._prefix else 0
        return sorted(
            blob.name[cut:]
            for blob in self._container.list_blobs(name_starts_with=self._key(prefix))
        )

    def describe(self) -> str:
        where = f"azure-blob://{self._name}"
        if self._prefix:
            where = f"{where}/{self._prefix}"
        return f"{where} at {self._account_url}" if self._account_url else where


def storage_configured() -> bool:
    """Whether this installation keeps objects somewhere other than the disk.

    Asked by the evidence store before it uploads a run. One question with one
    answer, so "where do documents go" and "where does evidence go" cannot
    drift apart on an installation that configured only one of them.
    """
    return bool(
        os.environ.get("LAB_S3_BUCKET") or os.environ.get("LAB_AZURE_BLOB_CONTAINER")
    )


def storage_for(root: Path | None = None) -> Storage:
    """The configured object store, or files beside the workspace when none is."""
    bucket = os.environ.get("LAB_S3_BUCKET")
    container = os.environ.get("LAB_AZURE_BLOB_CONTAINER")
    if bucket and container:
        # Refused rather than resolved by precedence. Two stores configured is
        # somebody mid-migration, and quietly picking one scatters half a
        # workspace's evidence into a bucket nobody goes on to read.
        raise RuntimeError(
            "both LAB_S3_BUCKET and LAB_AZURE_BLOB_CONTAINER are set. Objects go to "
            "one store; unset whichever this installation is not using."
        )
    if container:
        return AzureBlobStorage(
            container,
            os.environ.get("LAB_AZURE_BLOB_PREFIX", ""),
            os.environ.get("LAB_AZURE_STORAGE_ACCOUNT_URL") or None,
            os.environ.get("LAB_AZURE_STORAGE_CONNECTION_STRING") or None,
        )
    if bucket:
        return S3Storage(
            bucket,
            os.environ.get("LAB_S3_PREFIX", ""),
            os.environ.get("LAB_S3_ENDPOINT_URL") or None,
        )
    return LocalStorage(Path(root or ".") / "uploads")


__all__ = [
    "AzureBlobStorage", "LocalStorage", "S3Storage", "Storage", "Stored", "digest",
    "key_for", "storage_configured", "storage_for",
]
