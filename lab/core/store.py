"""The append-only knowledge store.

Layout, one directory per API::

    knowledge/<api-id>/artifacts.jsonl
    knowledge/<api-id>/evidence.jsonl
    knowledge/<api-id>/claims.jsonl

Three deliberate properties:

**Append-only by construction.** ``add`` accepts a record; nothing accepts an
edit. Adding a record whose id already exists is a no-op, because equal content
yields an equal id. Adding one whose id exists with *different* content raises,
because that means a content-addressing bug rather than a knowledge update.

**Deterministic serialisation.** Records are written sorted by id, so the file
contents depend only on the set of records, never on the order they were
discovered. Re-running extraction produces a byte-identical file, which is what
lets ``lab rebuild`` be verifiable as a no-op -- and what makes a real change to
a parser show up in ``git diff`` as exactly the conclusions that moved.

**No derived state.** There is no confidence file and no resolution file. If a
value can be computed from claims, computing it is the only way to get it.
"""

from __future__ import annotations

import json
from collections.abc import Iterable, Iterator
from pathlib import Path
from typing import TypeVar

from pydantic import BaseModel

from lab.core.artifacts import SourceArtifact
from lab.core.claims import Claim
from lab.core.evidence import Evidence

T = TypeVar("T", bound=BaseModel)

#: Fields excluded from the duplicate-content check. Each records *when we
#: first wrote something down*, which is deliberately not part of identity: an
#: evidence record is identified by what it points at, not by when the pointer
#: was created. Two records that agree on everything else but differ here are
#: the same fact seen twice, not a hash collision.
VOLATILE_FIELDS: frozenset[str] = frozenset({"observed_at", "asserted_at", "fetched_at"})


class StoreIntegrityError(RuntimeError):
    """Raised when a content-addressed id does not match its content."""


class _Collection[T: BaseModel]:
    """An id-keyed, append-only set of records backed by one JSONL file."""

    def __init__(self, path: Path, model: type[T]) -> None:
        self._path = path
        self._model = model
        self._records: dict[str, T] = {}
        if path.exists():
            for line_no, line in enumerate(path.read_text("utf-8").splitlines(), start=1):
                if not line.strip():
                    continue
                try:
                    record = model.model_validate_json(line)
                except Exception as exc:  # pragma: no cover - corrupt file path
                    raise StoreIntegrityError(f"{path}:{line_no}: {exc}") from exc
                self._records[record.id] = record  # type: ignore[attr-defined]

    def add(self, record: T) -> T:
        """Add a record. Re-adding identical content is a no-op.

        The first writer wins, so the retained ``observed_at`` is when the fact
        was first recorded rather than when it was last re-derived. That keeps
        the file stable across reruns of a deterministic extractor.
        """
        rid: str = record.id  # type: ignore[attr-defined]
        existing = self._records.get(rid)
        if existing is not None:
            if _stable(existing) != _stable(record):
                # Two genuinely different contents sharing a content-addressed
                # id means identity is being computed from the wrong fields.
                raise StoreIntegrityError(
                    f"id collision for {rid}: identity is not derived from full content"
                )
            return existing
        self._records[rid] = record
        return record

    def __iter__(self) -> Iterator[T]:
        return iter(self._records.values())

    def __len__(self) -> int:
        return len(self._records)

    def get(self, rid: str) -> T | None:
        return self._records.get(rid)

    def write(self) -> None:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        lines = [
            self._records[rid].model_dump_json(exclude_none=False)
            for rid in sorted(self._records)
        ]
        body = "\n".join(lines)
        self._path.write_text(body + "\n" if body else "", encoding="utf-8")


def _stable(record: BaseModel) -> dict:
    """A record's content with volatile bookkeeping fields removed."""
    return record.model_dump(mode="json", exclude=set(VOLATILE_FIELDS))


class KnowledgeStore:
    """Per-API view over artifacts, evidence and claims."""

    def __init__(self, root: Path, api_id: str) -> None:
        self.root = root
        self.api_id = api_id
        base = root / "knowledge" / api_id
        self.artifacts = _Collection(base / "artifacts.jsonl", SourceArtifact)
        self.evidence = _Collection(base / "evidence.jsonl", Evidence)
        self.claims = _Collection(base / "claims.jsonl", Claim)

    # -- writing -----------------------------------------------------------

    def add_artifact(self, artifact: SourceArtifact) -> SourceArtifact:
        return self.artifacts.add(artifact)

    def add_evidence(self, evidence: Evidence) -> Evidence:
        return self.evidence.add(evidence)

    def add_claim(self, claim: Claim) -> Claim:
        for eid in claim.evidence_ids:
            if self.evidence.get(eid) is None:
                raise StoreIntegrityError(
                    f"claim {claim.id} cites evidence {eid} that is not in the store; "
                    "evidence must be added before the claim that rests on it"
                )
        return self.claims.add(claim)

    def add_claims(self, claims: Iterable[Claim]) -> list[Claim]:
        return [self.add_claim(c) for c in claims]

    def commit(self) -> None:
        """Serialise all three collections deterministically."""
        self.artifacts.write()
        self.evidence.write()
        self.claims.write()

    # -- reading -----------------------------------------------------------

    def all_claims(self) -> list[Claim]:
        return list(self.claims)

    def evidence_for(self, claim: Claim) -> list[Evidence]:
        out = []
        for eid in claim.evidence_ids:
            ev = self.evidence.get(eid)
            if ev is not None:
                out.append(ev)
        return out

    def artifact_for(self, evidence: Evidence) -> SourceArtifact | None:
        if evidence.artifact_location is None:
            return None
        return self.artifacts.get(evidence.artifact_location.artifact_id)

    def verify(self) -> list[str]:
        """Check referential integrity. Returns a list of problems."""
        problems: list[str] = []
        for claim in self.claims:
            for eid in claim.evidence_ids:
                if self.evidence.get(eid) is None:
                    problems.append(f"claim {claim.id} -> missing evidence {eid}")
            for cid in claim.derived_from:
                if self.claims.get(cid) is None:
                    problems.append(f"claim {claim.id} -> missing parent claim {cid}")
        for ev in self.evidence:
            location = ev.artifact_location
            if location and self.artifacts.get(location.artifact_id) is None:
                problems.append(
                    f"evidence {ev.id} -> missing artifact {ev.artifact_location.artifact_id}"
                )
        for art in self.artifacts:
            if not art.verify(self.root):
                problems.append(f"artifact {art.id} bytes missing or altered at {art.stored_path}")
        return problems


def known_api_ids(root: Path) -> list[str]:
    """Every API that has a knowledge directory."""
    base = root / "knowledge"
    if not base.exists():
        return []
    return sorted(p.name for p in base.iterdir() if p.is_dir())


def read_jsonl(path: Path) -> Iterator[dict]:
    """Utility for reading run artefacts that are not part of the store."""
    if not path.exists():
        return
    for line in path.read_text("utf-8").splitlines():
        if line.strip():
            yield json.loads(line)
