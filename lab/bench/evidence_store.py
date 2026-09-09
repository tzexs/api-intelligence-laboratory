"""Where a run's four files are, when they are not on this machine's disk.

Proposal 0014, stages 1 and 2. `evidence/<api>/<run>/` is four files a person
can open, and on a laptop that is exactly right and does not change. On a
deployment it is the last thing tying a run to one machine: every workspace
object became a row in Proposal 0013, so two replicas can serve one workspace,
but a run recorded on one of them is four files on that replica's disk and the
other answers "no runs".

So a run gets a store. The seam is deliberately small, because the measurement
said it could be (0014 §1): a run is 29.7 KB at the mean, its recorded
responses are 82% of that, the recorder already caps a body at 512 KB, and a
year of a hundred people costs about fifty cents a month in S3. There is no
retention rule, no compression and no packing here, and their absence is a
decision rather than an omission.

**A run is uploaded whole, when it closes.** S3 has no append and a run is
already written as a unit. Streaming each line would mean a request or an
object per interaction, which is a large amount of machinery for a 29.7 KB
file.

**The manifest goes last.** A process killed mid-upload leaves a run that
exists and is incomplete, and "has a manifest" is what tells the two apart --
the same rule the filesystem version already relied on, made explicit.

**Reading falls back to the disk.** A workspace that has runs on disk and a
bucket newly configured has evidence in two places, and losing the older half
because a variable was set is not an acceptable way to migrate. Uploading them
is 0014 question 2 and is a command somebody chooses to run, not a surprise on
first read.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

#: The four files a run is made of, in the order they are uploaded. The
#: manifest is last on purpose: see the module docstring.
RUN_FILES: tuple[str, ...] = (
    "interactions.jsonl",
    "observations.jsonl",
    "log.jsonl",
    "manifest.json",
)

EVIDENCE_PREFIX = "evidence"


def configured() -> bool:
    """Whether an object store is meant to hold evidence on this install.

    Asks :func:`lab.platform.storage.storage_configured` rather than reading a
    variable of its own: an installation on Azure sets a container and no
    bucket, and evidence that silently kept going to a disk nobody backs up
    would be the worst possible way to find that out.
    """
    from lab.platform.storage import storage_configured  # noqa: PLC0415

    return storage_configured()


def key_for(workspace: str, api_id: str, run_id: str, filename: str) -> str:
    """``evidence/<workspace>/<api>/<run>/<file>``.

    The workspace segment is there for the reason
    :func:`lab.platform.storage.key_for` already puts one in a document key: a
    bucket policy can be written per tenant later, and an object found loose is
    attributable.
    """
    return f"{EVIDENCE_PREFIX}/{workspace}/{api_id}/{run_id}/{filename}"


@dataclass(frozen=True)
class RunRef:
    """One run, wherever it is. What the readers take instead of a path.

    A ``Path`` for a run on disk, a key prefix for one in a bucket. Both carry
    the api and run id, because every caller that has a run wants to name it --
    the interface renders ``run_id``, and the mirror keys rows on it.
    """

    api_id: str
    run_id: str
    directory: Path | None = None
    workspace: str | None = None
    #: The store that produced this reference, so a reader handed one alone --
    #: which is how every one of the thirty-odd call sites takes a run -- can
    #: fetch its files without being told where evidence lives. Out of
    #: comparison and repr: it is a handle, not part of what a run *is*.
    store: Any = field(default=None, compare=False, repr=False)

    @property
    def name(self) -> str:
        """What a run is called. ``run_dir.name`` was this, and callers use it."""
        return self.run_id

    @property
    def in_bucket(self) -> bool:
        return self.directory is None


class EvidenceStore:
    """Read a run's files, and write a finished one. Two implementations."""

    def runs(self, api_id: str) -> list[RunRef]:
        raise NotImplementedError

    def read(self, ref: RunRef, filename: str) -> str | None:
        raise NotImplementedError

    def put_run(self, api_id: str, run_id: str, files: dict[str, str]) -> None:
        raise NotImplementedError

    def describe(self) -> str:
        raise NotImplementedError


class FilesystemEvidence(EvidenceStore):
    """The tree as it has always been. What runs when no bucket is configured.

    Not a lesser bucket -- it is the right answer for one machine, and it is
    what keeps a run four files somebody can open.
    """

    def __init__(self, root: Path, dirname: str = "evidence") -> None:
        self.base = Path(root) / dirname

    def runs(self, api_id: str) -> list[RunRef]:
        directory = self.base / api_id
        if not directory.exists():
            return []
        return [
            RunRef(api_id=api_id, run_id=p.name, directory=p, store=self)
            for p in sorted(directory.iterdir(), key=lambda p: p.name)
            if p.is_dir()
        ]

    def read(self, ref: RunRef, filename: str) -> str | None:
        directory = ref.directory or (self.base / ref.api_id / ref.run_id)
        path = directory / filename
        return path.read_text("utf-8") if path.exists() else None

    def put_run(self, api_id: str, run_id: str, files: dict[str, str]) -> None:
        """A no-op: the recorder already wrote these files where they belong."""

    def describe(self) -> str:
        return f"filesystem ({self.base})"


class BucketEvidence(EvidenceStore):
    """A run in object storage, with the filesystem read underneath it.

    The fallback is not belt-and-braces. A workspace that has runs on disk and
    a bucket newly configured has evidence in two places, and a read that only
    looked in the bucket would report every earlier run as gone.
    """

    def __init__(self, storage: Any, workspace: str, fallback: FilesystemEvidence) -> None:
        self.storage = storage
        self.workspace = workspace
        self.fallback = fallback

    def runs(self, api_id: str) -> list[RunRef]:
        """Every run for this API, the bucket's and the disk's, run id order.

        One prefix listing rather than a call per run -- 0014 §5 names that as
        a constraint on the design rather than an optimisation, because a
        listing screen makes this call for every API it shows.
        """
        found: dict[str, RunRef] = {}
        prefix = f"{EVIDENCE_PREFIX}/{self.workspace}/{api_id}/"
        for key in self.storage.list_keys(prefix):
            rest = key[len(prefix):]
            run_id = rest.split("/", 1)[0]
            if run_id:
                found.setdefault(
                    run_id,
                    RunRef(
                        api_id=api_id, run_id=run_id, workspace=self.workspace,
                        store=self,
                    ),
                )
        for ref in self.fallback.runs(api_id):
            found.setdefault(ref.run_id, ref)
        return [found[run_id] for run_id in sorted(found)]

    def read(self, ref: RunRef, filename: str) -> str | None:
        if ref.directory is not None:
            return self.fallback.read(ref, filename)
        try:
            data = self.storage.get(key_for(self.workspace, ref.api_id, ref.run_id, filename))
        except Exception:
            # A file a run does not have -- `observations.jsonl` for a run that
            # produced none -- reads as absent on the filesystem and must read
            # the same way here.
            return None
        return data.decode("utf-8")

    def put_run(self, api_id: str, run_id: str, files: dict[str, str]) -> None:
        """Upload one finished run. The manifest last, so a partial one is visible.

        **An empty file is not uploaded**, and that is a fix rather than a
        tidy-up. A run with no interactions -- a dry run, or one that aborted
        before sending -- writes an empty ``interactions.jsonl``, and a
        zero-length PUT against MinIO leaves the connection in a state that
        costs the *next* request thirty seconds before it recovers. Measured:
        an empty put followed by a small one took 30.26s for the second.

        Nothing is lost by skipping it. An object that is absent and an object
        that is empty read identically -- :meth:`read` returns ``None`` for
        the first and an empty string for the second, and both become an empty
        list -- which is also true of the file on disk this mirrors.
        """
        for filename in RUN_FILES:
            body = files.get(filename)
            if not body:
                continue
            self.storage.put(
                key_for(self.workspace, api_id, run_id, filename),
                body.encode("utf-8"),
                "application/json",
            )

    def describe(self) -> str:
        return f"bucket ({self.storage.describe()}), falling back to {self.fallback.describe()}"


def store_for(
    root: Path, *, workspace: str | None = None, dirname: str = "evidence"
) -> EvidenceStore:
    """The store this installation should use. The filesystem unless told otherwise.

    ``workspace`` is the slug the keys are grouped under. Without one there is
    no safe key to write -- two tenants would share a prefix -- so an
    unconfigured workspace stays on the filesystem even when a bucket is set.
    """
    disk = FilesystemEvidence(root, dirname)
    if not configured() or not workspace:
        return disk
    try:
        from lab.platform.storage import storage_for  # noqa: PLC0415

        return BucketEvidence(storage_for(root), workspace, disk)
    except Exception:  # pragma: no cover - a bucket that cannot be reached
        # Falling back rather than raising: evidence that cannot be uploaded is
        # a deployment problem, and refusing to record anything would turn it
        # into a lost run.
        return disk


def read_json(store: EvidenceStore, ref: RunRef, filename: str) -> dict[str, Any]:
    body = store.read(ref, filename)
    return json.loads(body) if body else {}


def read_jsonl(store: EvidenceStore, ref: RunRef, filename: str) -> list[dict[str, Any]]:
    body = store.read(ref, filename)
    if not body:
        return []
    return [json.loads(line) for line in body.splitlines() if line.strip()]


__all__ = [
    "EVIDENCE_PREFIX",
    "RUN_FILES",
    "BucketEvidence",
    "EvidenceStore",
    "FilesystemEvidence",
    "RunRef",
    "configured",
    "key_for",
    "read_json",
    "read_jsonl",
    "store_for",
]
