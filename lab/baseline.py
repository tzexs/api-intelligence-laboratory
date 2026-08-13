"""Historical reproducibility of *derived* conclusions.

`development-v0.1.lock.json` pins claim ids. That protects the extractors and
nothing else. A change to a resolution rule, a confidence table or a gate
definition can rewrite every published number while the claim set is untouched
and every regression test passes -- which is exactly what C3d would have done.

This module closes that hole by pinning four layers instead of one, at a
**fixed resolution context**:

    claims        did the extractors change?
    resolution    did what we believe change?
    capability    did what we consider safe change?
    questions     did what we must ask a human change?

The fixed context is the load-bearing part. Every digest is computed over
claims with ``asserted_at <= as_of``, so a baseline is a statement about a
point in time that must stay true forever:

    same as_of + different digest  ->  a RULE changed. Must be deliberate.
    later as_of + different digest ->  EVIDENCE accumulated. Normal.

Without that, adding one runtime observation to a frozen API would trip the
lock for the wrong reason, and the mechanism would be abandoned within a week.

Baselines are versioned and never edited. ``capture`` refuses to overwrite. A
deliberate change mints a new version beside the old one, so "what did we
conclude under the v0.2 rules" stays answerable.

Nothing here is part of the Knowledge Model. These are regression artefacts
derived from it.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from lab.acquire.registry import ApiSpec, CorpusRole, load_corpus
from lab.capabilities.gates import GATES_VERSION
from lab.capabilities.readiness import evaluate_all
from lab.core.claims import Subject
from lab.core.context import ResolutionContext
from lab.core.ids import canonical_json
from lab.core.predicates import VOCABULARY_VERSION
from lab.core.store import KnowledgeStore
from lab.resolve.conflicts import classify
from lab.resolve.questions import questions_from
from lab.resolve.resolver import RESOLVER_VERSION, ResolvedView, resolve

BASELINES_DIR = Path("docs") / "corpus" / "baselines"
CURRENT_FILE = "CURRENT"

#: Layers pinned, in derivation order. Each has its own digest so a failure
#: says which stage moved.
LAYERS = ("claims", "resolution", "capability", "questions")


def code_versions() -> dict[str, str]:
    """Versions of everything that turns evidence into conclusions.

    Not enforcement -- the digests are. These make a diff explainable.
    """
    from lab.extract.heuristics import HEURISTICS_VERSION
    from lab.extract.openapi import EXTRACTOR_VERSION as OPENAPI_V
    from lab.extract.responses import EXTRACTOR_VERSION as RESPONSES_V
    from lab.extract.statements import EXTRACTOR_VERSION as STATEMENTS_V

    return {
        "vocabulary": VOCABULARY_VERSION,
        "resolver": RESOLVER_VERSION,
        "gates": GATES_VERSION,
        "heuristics": HEURISTICS_VERSION,
        "extractor.openapi": OPENAPI_V,
        "extractor.responses": RESPONSES_V,
        "extractor.statements": STATEMENTS_V,
    }


# ---------------------------------------------------------------------------
# Deterministic serialisation of each layer
# ---------------------------------------------------------------------------


def claim_rows(store: KnowledgeStore, as_of: datetime) -> list[dict[str, Any]]:
    return [
        {"claim_id": c.id}
        for c in sorted(store.claims, key=lambda c: c.id)
        if c.asserted_at <= as_of
    ]


def resolution_rows(view: ResolvedView) -> list[dict[str, Any]]:
    """One row per value group, not per resolution.

    Contradictions live in the losing groups. A digest over accepted values
    alone would miss a change that only alters what was rejected -- and
    rejection is half of what the reports publish.

    ``rationale`` is deliberately excluded: rewording a message must not trip
    the lock. The supporting evidence kinds are included instead, so "same
    answer, different support" is still caught.
    """
    rows: list[dict[str, Any]] = []
    for res in view.resolutions.values():
        classification = str(classify(res).classification)
        for index, group in enumerate(res.groups):
            rows.append(
                {
                    "subject": res.subject.ref,
                    "predicate": str(res.predicate),
                    "group": index,
                    "value": group.value,
                    "status": str(group.status),
                    "confidence": str(group.confidence.level),
                    "kinds": sorted({str(k) for k in group.evidence_kinds}),
                    "classification": classification,
                }
            )
    return sorted(rows, key=lambda r: (r["subject"], r["predicate"], r["group"]))


def capability_rows(view: ResolvedView, spec: ApiSpec) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for collection in spec.collections:
        subject = Subject.collection(collection.method, collection.path)
        for result in evaluate_all(view, subject):
            for report in result.reports:
                rows.append(
                    {
                        "collection": subject.ref,
                        "capability": result.capability,
                        "ready": result.ready,
                        "requirement": report.requirement.id,
                        "satisfied": report.satisfied,
                        "reason": str(report.reason) if report.reason else None,
                    }
                )
    return sorted(rows, key=lambda r: (r["collection"], r["capability"], r["requirement"]))


def question_rows(view: ResolvedView, spec: ApiSpec) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for collection in spec.collections:
        subject = Subject.collection(collection.method, collection.path)
        for result in evaluate_all(view, subject):
            for question in questions_from(result, spec.environment):
                rows.append(
                    {
                        "collection": subject.ref,
                        "capability": question.capability,
                        "requirement": question.blocking_requirement,
                        "addressed_to": str(question.addressed_to),
                    }
                )
    return sorted(rows, key=lambda r: (r["collection"], r["capability"], r["requirement"]))


def digest(rows: list[dict[str, Any]]) -> str:
    return hashlib.sha256(
        "\n".join(canonical_json(r) for r in rows).encode("utf-8")
    ).hexdigest()


# ---------------------------------------------------------------------------
# Capture
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class ApiSnapshot:
    api_id: str
    context: dict[str, Any]
    layers: dict[str, list[dict[str, Any]]]

    @property
    def digests(self) -> dict[str, str]:
        return {name: digest(rows) for name, rows in self.layers.items()}

    @property
    def counts(self) -> dict[str, int]:
        return {name: len(rows) for name, rows in self.layers.items()}


def snapshot_api(root: Path, spec: ApiSpec, as_of: datetime) -> ApiSnapshot:
    store = KnowledgeStore(root, spec.id)
    context = ResolutionContext(
        api_id=spec.id,
        api_version=spec.api_version,
        environment=spec.environment,
        as_of=as_of,
    )
    view = resolve(
        store.all_claims(), {e.id: e for e in store.evidence}, context
    )
    return ApiSnapshot(
        api_id=spec.id,
        context={
            "api_id": context.api_id,
            "api_version": context.api_version,
            "environment": str(context.environment),
            "tenant": context.tenant,
            "as_of": context.as_of.isoformat(),
        },
        layers={
            "claims": claim_rows(store, as_of),
            "resolution": resolution_rows(view),
            "capability": capability_rows(view, spec),
            "questions": question_rows(view, spec),
        },
    )


def baseline_apis(root: Path) -> list[ApiSpec]:
    """APIs a baseline covers: everything in the development corpus."""
    return sorted(
        (s for s in load_corpus(root).values() if s.role is CorpusRole.DEVELOPMENT),
        key=lambda s: s.id,
    )


def capture(
    root: Path, version: str, *, note: str = "", as_of: datetime | None = None
) -> dict[str, Any]:
    """Write a new baseline version. Refuses to touch an existing one."""
    target = root / BASELINES_DIR / version
    if target.exists():
        raise FileExistsError(
            f"baseline {version} already exists at {target}. Baselines are never "
            f"edited -- mint a new version so the previous conclusions stay answerable."
        )

    as_of = as_of or datetime.now(UTC)
    target.mkdir(parents=True)
    manifest: dict[str, Any] = {
        "version": version,
        "created_at": datetime.now(UTC).isoformat(),
        "note": note,
        "code_versions": code_versions(),
        "apis": {},
    }

    for spec in baseline_apis(root):
        snap = snapshot_api(root, spec, as_of)
        for layer, rows in snap.layers.items():
            path = target / f"{spec.id}.{layer}.jsonl"
            body = "\n".join(canonical_json(r) for r in rows)
            path.write_text(body + "\n" if body else "", encoding="utf-8")
        manifest["apis"][spec.id] = {
            "context": snap.context,
            "digests": snap.digests,
            "counts": snap.counts,
        }

    (target / "manifest.json").write_text(
        json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    (root / BASELINES_DIR / CURRENT_FILE).write_text(version + "\n", encoding="utf-8")
    return manifest


# ---------------------------------------------------------------------------
# Verification and diff
# ---------------------------------------------------------------------------


def current_version(root: Path) -> str | None:
    path = root / BASELINES_DIR / CURRENT_FILE
    return path.read_text("utf-8").strip() if path.exists() else None


def load_manifest(root: Path, version: str) -> dict[str, Any]:
    return json.loads((root / BASELINES_DIR / version / "manifest.json").read_text("utf-8"))


def load_layer(root: Path, version: str, api_id: str, layer: str) -> list[dict[str, Any]]:
    path = root / BASELINES_DIR / version / f"{api_id}.{layer}.jsonl"
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text("utf-8").splitlines() if line.strip()]


@dataclass(frozen=True)
class LayerCheck:
    api_id: str
    layer: str
    expected: str
    actual: str

    @property
    def ok(self) -> bool:
        return self.expected == self.actual


def check(root: Path, version: str, api_id: str | None = None) -> list[LayerCheck]:
    """Recompute every layer at the pinned context and compare."""
    manifest = load_manifest(root, version)
    corpus = load_corpus(root)
    out: list[LayerCheck] = []
    for pinned_id, entry in sorted(manifest["apis"].items()):
        if api_id is not None and pinned_id != api_id:
            continue
        spec = corpus.get(pinned_id)
        if spec is None:  # pragma: no cover - api removed from the corpus
            out.append(LayerCheck(pinned_id, "corpus", "present", "missing"))
            continue
        as_of = datetime.fromisoformat(entry["context"]["as_of"])
        snap = snapshot_api(root, spec, as_of)
        actual = snap.digests
        for layer in LAYERS:
            out.append(
                LayerCheck(pinned_id, layer, entry["digests"][layer], actual[layer])
            )
    return out


@dataclass(frozen=True)
class RowDelta:
    api_id: str
    layer: str
    kind: str  # added | removed | changed
    key: str
    before: dict[str, Any] | None
    after: dict[str, Any] | None


def _key(layer: str, row: dict[str, Any]) -> str:
    match layer:
        case "claims":
            return row["claim_id"]
        case "resolution":
            return f"{row['subject']} | {row['predicate']} | {row['group']}"
        case "capability":
            return f"{row['collection']} | {row['capability']} | {row['requirement']}"
        case "questions":
            return f"{row['collection']} | {row['capability']} | {row['requirement']}"
        case _:  # pragma: no cover
            return canonical_json(row)


def diff(
    root: Path, version: str, api_id: str | None = None, layers: tuple[str, ...] = LAYERS
) -> list[RowDelta]:
    """Readable delta between a pinned baseline and the current code."""
    manifest = load_manifest(root, version)
    corpus = load_corpus(root)
    out: list[RowDelta] = []
    for pinned_id, entry in sorted(manifest["apis"].items()):
        if api_id is not None and pinned_id != api_id:
            continue
        spec = corpus.get(pinned_id)
        if spec is None:  # pragma: no cover
            continue
        as_of = datetime.fromisoformat(entry["context"]["as_of"])
        snap = snapshot_api(root, spec, as_of)
        for layer in layers:
            before = {_key(layer, r): r for r in load_layer(root, version, pinned_id, layer)}
            after = {_key(layer, r): r for r in snap.layers[layer]}
            for key in sorted(before.keys() - after.keys()):
                out.append(RowDelta(pinned_id, layer, "removed", key, before[key], None))
            for key in sorted(after.keys() - before.keys()):
                out.append(RowDelta(pinned_id, layer, "added", key, None, after[key]))
            for key in sorted(before.keys() & after.keys()):
                if before[key] != after[key]:
                    out.append(
                        RowDelta(pinned_id, layer, "changed", key, before[key], after[key])
                    )
    return out
