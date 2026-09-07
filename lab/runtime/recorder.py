"""Interaction recording.

Mission section 11: every experiment must be reproducible, which means the run
must capture enough to reconstruct what was called, with what configuration,
when, what came back, and which headers mattered.

Recording happens at the transport layer (see ``client.py``), so nothing can
reach an artifact without passing through redaction. ``vcrpy`` was considered
and rejected in Proposal 0001 section 1: cassettes are not provenance-aware and
have no redaction model.

Malformed responses are recorded faithfully rather than raised. Mission section
18 lists "malformed JSON", "empty body" and "incorrect content type" as edge
cases that threaten ingestion correctness -- a recorder that throws on them
would destroy exactly the evidence we are trying to collect.
"""

from __future__ import annotations

import json
import logging
import subprocess
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from lab.core.context import Environment
from lab.core.ids import content_id, sha256_bytes
from lab.core.redaction import (
    REQUEST_HEADER_ALLOWLIST,
    RESPONSE_HEADER_ALLOWLIST,
    Redactor,
)

log = logging.getLogger("lab.runtime")

#: Bodies larger than this are truncated in the record. The sha256 is always of
#: the full body, so truncation never breaks reproducibility checks.
MAX_RECORDED_BODY_BYTES = 512 * 1024


class RecordedRequest(BaseModel):
    model_config = ConfigDict(frozen=True)

    method: str
    url: str
    headers: dict[str, str]
    #: Whether a credential was attached to this request, without recording
    #: what it was. Enough to interpret a 401, and it must be true wherever the
    #: credential travelled -- an ``Authorization`` header, a header of any
    #: other name, or a query parameter.
    #:
    #: Supplied by the transport, which is the only layer that knows. It used
    #: to be inferred here by looking for an ``Authorization`` header, and that
    #: inference was wrong for every API that authenticates any other way:
    #: Open Charge Map sends its key as ``?key=`` and every one of its recorded
    #: requests claimed no credential was attached, next to a 403 that was
    #: caused by the credential being rejected. "The key was never sent" and
    #: "the key was sent and refused" are opposite next actions.
    auth_present: bool
    #: How it was attached, from configuration: ``Bearer``, ``Token``,
    #: ``api_key_query:key``. Never a value.
    auth_scheme: str | None = None
    body_sha256: str | None = None


class RecordedResponse(BaseModel):
    model_config = ConfigDict(frozen=True)

    status: int
    headers: dict[str, str]
    elapsed_ms: float
    body_sha256: str
    byte_length: int
    content_type: str | None = None
    #: Parsed and redacted body, when the response was valid JSON.
    json_body: Any | None = None
    #: Set when the body could not be parsed as the content type promised.
    #: A first-class outcome, not an error.
    parse_error: str | None = None
    text_preview: str | None = None
    truncated: bool = False


class Interaction(BaseModel):
    """One HTTP request/response pair, immutable and content-addressed."""

    model_config = ConfigDict(frozen=True)

    id: str
    run_id: str
    sequence: int
    api_id: str
    environment: Environment
    request: RecordedRequest
    response: RecordedResponse | None = None
    #: Transport-level failure: timeout, connection reset, DNS. Also evidence.
    transport_error: str | None = None
    started_at: datetime
    finished_at: datetime
    #: The experiment that issued the request, when there was one.
    experiment_id: str | None = None


class RunManifest(BaseModel):
    """Everything needed to explain, and re-run, one execution."""

    model_config = ConfigDict(frozen=True)

    run_id: str
    api_id: str
    environment: Environment
    lab_version: str
    code_revision: str | None
    code_dirty: bool
    started_at: datetime
    finished_at: datetime | None = None
    budget: dict[str, Any] = Field(default_factory=dict)
    experiments: list[str] = Field(default_factory=list)
    request_count: int = 0
    notes: str | None = None
    #: Whether the run stopped early because the budget was exhausted.
    #:
    #: The runner has always known this — `RunOutcome.aborted` — and it stopped
    #: there, so a run halted by the safety mechanism was indistinguishable on
    #: disk from one that finished its work. That is the difference between "we
    #: know what this API does" and "we ran out of requests before finding out",
    #: and nothing could tell them apart.
    #:
    #: Deliberately not folded into an error: a budget stop is the design
    #: working. Proposal 0005 makes the same distinction one level down, where
    #: `observation.outcome` separates blocked from failed so a budget stop does
    #: not read as an API error.
    aborted: bool = False


def git_revision(root: Path) -> tuple[str | None, bool]:
    """Current commit and whether the tree is dirty.

    A dirty tree is recorded rather than refused: during development most runs
    happen on uncommitted code, and pretending otherwise would make the field
    useless. What matters is that a report can say the run is not reproducible
    from a commit alone.
    """
    try:
        rev = subprocess.run(
            ["git", "-C", str(root), "rev-parse", "HEAD"],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
        status = subprocess.run(
            ["git", "-C", str(root), "status", "--porcelain"],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
    except Exception:  # pragma: no cover - git absent
        return None, True
    revision = rev.stdout.strip() if rev.returncode == 0 else None
    dirty = bool(status.stdout.strip()) if status.returncode == 0 else True
    return revision, dirty


#: Runs whose ids would collide are disambiguated rather than merged. Bounded
#: so a filesystem problem cannot become an infinite loop.
MAX_RUN_ID_ATTEMPTS = 1000


def _unique_run_id(api_dir: Path) -> str:
    """A run id that is not already in use under ``api_dir``.

    Ids are second-precision timestamps, which is readable and sorts correctly.
    Two runs starting inside the same second used to receive the *same* id, and
    the consequence was silent evidence corruption rather than an error:
    ``observations.jsonl`` is appended to, while ``finalise`` *rewrites*
    ``interactions.jsonl``, so the second run's directory ended up holding both
    runs' observations and only one run's interactions -- an observation citing
    an interaction id that is no longer anywhere on disk.

    That was latent for as long as runs were only ever started by hand from a
    CLI. Forge API makes two runs a second entirely normal, so the id is
    made unique here instead of relying on a human being slow.
    """
    stamp = datetime.now(UTC).strftime("run-%Y%m%dT%H%M%SZ")
    if not (api_dir / stamp).exists():
        return stamp
    for suffix in range(2, MAX_RUN_ID_ATTEMPTS):
        candidate = f"{stamp}-{suffix}"
        if not (api_dir / candidate).exists():
            return candidate
    raise RuntimeError(  # pragma: no cover - a filesystem problem, not a run problem
        f"could not allocate a free run id under {api_dir}"
    )


class Recorder:
    """Owns one run directory and everything written into it."""

    def __init__(
        self,
        *,
        root: Path,
        api_id: str,
        environment: Environment,
        redactor: Redactor,
        run_id: str | None = None,
        base_dir: Path | None = None,
        store: Any = None,
    ) -> None:
        """``base_dir`` overrides the default ``runs/`` tree.

        The experimental bench writes to ``evidence/`` instead, because
        ``lab report`` treats every directory under ``runs/<api>/`` as a
        milestone-1 experiment run and reads its ``experiments.jsonl``. Sharing
        the tree would silently mix two subsystems' records into one report.

        ``store`` is where the finished run goes as well as to disk (Proposal
        0014). The files are still written locally while the run is open --
        they are appended to as it goes, and a bucket has no append -- and are
        uploaded whole by :meth:`finalise`. Without one, nothing changes: the
        directory is the record, which is what a laptop wants.
        """
        from lab import __version__

        self.root = root
        self.api_id = api_id
        self.environment = environment
        self.redactor = redactor
        base = base_dir or (root / "runs")
        self.run_id = run_id or _unique_run_id(base / api_id)
        self.dir = base / api_id / self.run_id
        self.dir.mkdir(parents=True, exist_ok=True)
        self.store = store
        self._sequence = 0
        self.interactions: list[Interaction] = []

        revision, dirty = git_revision(root)
        self.manifest = RunManifest(
            run_id=self.run_id,
            api_id=api_id,
            environment=environment,
            lab_version=__version__,
            code_revision=revision,
            code_dirty=dirty,
            started_at=datetime.now(UTC),
        )

    # -- recording ---------------------------------------------------------

    def record(
        self,
        *,
        method: str,
        url: str,
        request_headers: dict[str, str],
        status: int | None,
        response_headers: dict[str, str] | None,
        body: bytes | None,
        elapsed_ms: float,
        started_at: datetime,
        transport_error: str | None = None,
        experiment_id: str | None = None,
        auth_present: bool = False,
        auth_scheme: str | None = None,
    ) -> Interaction:
        """Record one interaction.

        ``auth_present`` and ``auth_scheme`` are told to this method rather than
        inferred from the headers. Inference cannot work: a credential that
        travelled as a query parameter leaves no trace in the headers at all,
        and one that travelled as a bare ``Authorization`` value would make the
        secret itself the inferred "scheme". The transport applies the
        credential and is the only layer that knows what it did.
        """
        self._sequence += 1

        request = RecordedRequest(
            method=method.upper(),
            url=self.redactor.url(url),
            headers=self.redactor.headers(request_headers, REQUEST_HEADER_ALLOWLIST),
            auth_present=auth_present,
            # Configuration, not a value -- but scrubbed anyway, so that a
            # careless future caller cannot make this the one field that
            # bypasses the redactor.
            auth_scheme=self.redactor.text(auth_scheme) if auth_scheme else None,
        )

        response: RecordedResponse | None = None
        if status is not None:
            headers = self.redactor.headers(response_headers or {}, RESPONSE_HEADER_ALLOWLIST)
            raw = body or b""
            content_type = (response_headers or {}).get(
                "content-type", (response_headers or {}).get("Content-Type")
            )
            json_body: Any | None = None
            parse_error: str | None = None
            preview: str | None = None

            if raw:
                try:
                    json_body = self.redactor.json(json.loads(raw.decode("utf-8")))
                except Exception as exc:
                    # Not an error condition. An API that promises JSON and
                    # sends something else is exactly the failure mode mission
                    # section 18 asks us to study.
                    parse_error = f"{type(exc).__name__}: {exc}"
                    preview = self.redactor.text(
                        raw[:2000].decode("utf-8", errors="replace")
                    )
            else:
                parse_error = "empty body"

            truncated = len(raw) > MAX_RECORDED_BODY_BYTES
            if truncated and json_body is not None:
                json_body = None
                preview = self.redactor.text(
                    raw[:2000].decode("utf-8", errors="replace")
                )

            response = RecordedResponse(
                status=status,
                headers=headers,
                elapsed_ms=elapsed_ms,
                body_sha256=sha256_bytes(raw),
                byte_length=len(raw),
                content_type=content_type,
                json_body=json_body,
                parse_error=parse_error,
                text_preview=preview,
                truncated=truncated,
            )

        finished_at = datetime.now(UTC)
        interaction = Interaction(
            id=content_id(
                "int",
                {
                    "run_id": self.run_id,
                    "sequence": self._sequence,
                    "method": request.method,
                    "url": request.url,
                },
            ),
            run_id=self.run_id,
            sequence=self._sequence,
            api_id=self.api_id,
            environment=self.environment,
            request=request,
            response=response,
            transport_error=self.redactor.text(transport_error) if transport_error else None,
            started_at=started_at,
            finished_at=finished_at,
            experiment_id=experiment_id,
        )
        self.interactions.append(interaction)
        return interaction

    # -- persistence -------------------------------------------------------

    def append_jsonl(self, filename: str, payload: dict[str, Any]) -> None:
        path = self.dir / filename
        with path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(payload, default=str, ensure_ascii=False) + "\n")

    def log(self, event: str, **fields: Any) -> None:
        self.append_jsonl(
            "log.jsonl",
            {"at": datetime.now(UTC).isoformat(), "event": event, **fields},
        )

    def finalise(
        self,
        budget_snapshot: dict[str, Any],
        experiments: list[str],
        *,
        aborted: bool = False,
    ) -> None:
        (self.dir / "interactions.jsonl").write_text(
            "\n".join(i.model_dump_json() for i in self.interactions) + "\n"
            if self.interactions
            else "",
            encoding="utf-8",
        )
        manifest = self.manifest.model_copy(
            update={
                "finished_at": datetime.now(UTC),
                "budget": budget_snapshot,
                "experiments": experiments,
                "request_count": len(self.interactions),
                "aborted": bool(aborted),
            }
        )
        (self.dir / "manifest.json").write_text(
            manifest.model_dump_json(indent=2) + "\n", encoding="utf-8"
        )
        self.manifest = manifest
        self._upload()

    def _upload(self) -> None:
        """Hand the finished run to the store, if there is one.

        Whole, and at the end, because a bucket has no append and a run is
        already written as a unit (Proposal 0014 §4). Failure is logged and
        swallowed: the run is on this disk either way, and an unreachable
        bucket must not turn a completed investigation into an exception at
        the moment it finished.
        """
        if self.store is None:
            return
        from lab.bench.evidence_store import RUN_FILES  # noqa: PLC0415

        files: dict[str, str] = {}
        for filename in RUN_FILES:
            path = self.dir / filename
            if path.exists():
                files[filename] = path.read_text("utf-8")
        try:
            self.store.put_run(self.api_id, self.run_id, files)
        except Exception:  # pragma: no cover - a bucket that cannot be reached
            log.warning(
                "run %s/%s was recorded on disk but could not be uploaded",
                self.api_id, self.run_id, exc_info=True,
            )
