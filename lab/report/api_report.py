"""API Intelligence Report generation.

Mission section 13 lists the questions each report must answer. The structure
below follows them in order, and every claim rendered carries the evidence that
produced it, so a reader can disagree with a conclusion by inspecting its
support rather than by arguing about it.

Two rendering rules earn their place:

- **An unknown is stated, not omitted.** A section with nothing in it says why
  it is empty. "No candidate modification timestamp exists" and "we did not
  look" are different findings and must not render identically.
- **Nothing is presented as settled that a gate would refuse.** The capability
  section is the report's conclusion, and it reports the unsatisfied
  requirements rather than a summary verdict.
"""

from __future__ import annotations

from collections import Counter
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from lab.acquire.registry import ApiSpec
from lab.capabilities.gates import GATES
from lab.capabilities.readiness import GateResult, evaluate_all
from lab.core.claims import Subject
from lab.core.context import ResolutionContext
from lab.core.evidence import EvidenceKind
from lab.core.store import KnowledgeStore, read_jsonl
from lab.resolve.conflicts import Classification, compare_sources
from lab.resolve.questions import OpenQuestion, questions_from
from lab.resolve.resolver import ResolutionStatus, ResolvedView, resolve

STATIC_KINDS = {EvidenceKind.SPECIFIED, EvidenceKind.DOCUMENTED}
HUMAN_KINDS = {EvidenceKind.CUSTOMER_PROVIDED, EvidenceKind.PROVIDER_PROVIDED}
RUNTIME_KINDS = {EvidenceKind.OBSERVED, EvidenceKind.EXPERIMENTAL}


def build_view(store: KnowledgeStore, spec: ApiSpec) -> ResolvedView:
    return resolve(
        store.all_claims(),
        {e.id: e for e in store.evidence},
        ResolutionContext(
            api_id=spec.id,
            api_version=spec.api_version,
            environment=spec.environment,
        ),
    )


def _evidence_line(store: KnowledgeStore, claim: Any) -> str:
    bits = []
    for ev in store.evidence_for(claim):
        where = ""
        if ev.artifact_location:
            artifact = store.artifact_for(ev)
            source = artifact.uri if artifact else ev.artifact_location.artifact_id
            where = f"{source} @ `{ev.artifact_location.pointer}`"
        elif ev.interaction:
            where = f"run `{ev.interaction.run_id}` interaction `{ev.interaction.interaction_id}`"
        elif ev.experiment_id:
            where = f"experiment {ev.experiment_id}"
        note = f" — {ev.note}" if ev.note else ""
        bits.append(f"`{ev.kind}` from {where}{note}")
    return "; ".join(bits)


def _render_resolution_table(view: ResolvedView, subjects: list[Subject]) -> list[str]:
    rows = ["| Subject | Predicate | Value | Confidence | Status | Sources |",
            "|---|---|---|---|---|---|"]
    seen = False
    for subject in subjects:
        for res in sorted(
            (r for r in view.resolutions.values() if r.subject.ref == subject.ref),
            key=lambda r: r.predicate.value,
        ):
            seen = True
            sources = ", ".join(sorted({str(k) for g in res.groups for k in g.evidence_kinds}))
            value = res.value if res.value is not None else "—"
            rows.append(
                f"| `{res.subject.local_ref or res.subject.ref}` | `{res.predicate}` | "
                f"`{value}` | {res.confidence.level} | {res.status} | {sources} |"
            )
    return rows if seen else []


def render(
    *,
    root: Path,
    spec: ApiSpec,
    store: KnowledgeStore,
) -> str:
    view = build_view(store, spec)
    claims = store.all_claims()
    generated = datetime.now(UTC).isoformat(timespec="seconds")

    gate_results: list[GateResult] = []
    questions: list[OpenQuestion] = []
    for collection in spec.collections:
        subject = Subject.collection(collection.method, collection.path)
        for result in evaluate_all(view, subject):
            gate_results.append(result)
            questions.extend(questions_from(result, spec.environment))

    out: list[str] = []
    w = out.append

    # -- header ------------------------------------------------------------
    w(f"# API Intelligence Report — {spec.name}")
    w("")
    w(f"**Generated:** {generated}  ")
    w(f"**Provider:** {spec.provider}  ")
    w(f"**API version:** {spec.api_version or 'not declared'}  ")
    w(f"**Environment:** `{spec.environment}`  ")
    w(f"**Corpus tier / role:** {spec.tier} / {spec.role}  ")
    w(f"**Base URL:** `{spec.base_url}`  ")
    if spec.documentation_url:
        w(f"**Documentation:** {spec.documentation_url}  ")
    w("")
    if spec.environment.value == "simulated":
        w(
            "> **Simulated provider.** Every claim below is asserted in "
            "`environment: simulated` and cannot support a conclusion about any real API. "
            "This entry exists to make experiments possible that would be unsafe or "
            "impossible against a third party."
        )
        w("")

    w(_summary_line(view, claims, gate_results, questions))
    w("")

    # -- 1. sources --------------------------------------------------------
    w("## 1. What sources do we have?")
    w("")
    artifacts = sorted(store.artifacts, key=lambda a: (str(a.kind), a.uri))
    if artifacts:
        w("| Kind | Source | Declared version | Bytes | sha256 | Acquired |")
        w("|---|---|---|---|---|---|")
        for artifact in artifacts:
            w(
                f"| `{artifact.kind}` | {artifact.uri} | "
                f"{artifact.declared_version or '—'} | {artifact.byte_length:,} | "
                f"`{artifact.sha256[:12]}…` | {artifact.fetched_at:%Y-%m-%d} |"
            )
    else:
        w("No source artifacts have been acquired. Every claim below, if any, is runtime-only.")
    w("")

    counts = Counter(str(e.kind) for e in store.evidence)
    rendered = ", ".join(f"`{k}` × {v}" for k, v in sorted(counts.items())) or "none"
    w(f"**Evidence by kind:** {rendered}")
    w("")

    # -- 2. specification --------------------------------------------------
    w("## 2. What did the machine-readable specification tell us?")
    w("")
    spec_claims = [c for c in claims if _has_kind(store, c, {EvidenceKind.SPECIFIED})]
    if spec_claims:
        w(f"{len(spec_claims)} claim(s) were extracted deterministically from specifications.")
        w("")
        w(_predicate_breakdown(spec_claims))
    else:
        w(
            "**Nothing.** No machine-readable specification is published for this API, so "
            "every structural fact below had to be established another way. The size of "
            "this gap, compared with an API that publishes OpenAPI, is a direct measure of "
            "what a specification is worth."
        )
    w("")

    # -- 3. documentation and humans ---------------------------------------
    w("## 3. What did documentation, the provider and the customer tell us?")
    w("")
    human_claims = [
        c for c in claims if _has_kind(store, c, {EvidenceKind.DOCUMENTED} | HUMAN_KINDS)
    ]
    if human_claims:
        for claim in sorted(human_claims, key=lambda c: (c.subject.ref, str(c.predicate))):
            w(f"- **`{claim.predicate}`** on `{claim.subject.ref}` = `{claim.value}`  ")
            w(f"  {_evidence_line(store, claim)}")
    else:
        w("No documentation or human statements have been transcribed for this API.")
    w("")

    # -- 4. runtime --------------------------------------------------------
    w("## 4. What did runtime experiments reveal?")
    w("")
    experiments = _load_experiments(root, spec.id)
    if experiments:
        for record in experiments:
            w(f"### {record['experiment_id']} — {record.get('collection_id', '')} "
              f"({record.get('status')})")
            w("")
            w(f"**Hypothesis.** {record.get('hypothesis', '')}")
            w("")
            if record.get("expected"):
                w(f"**Expected.** {record['expected']}")
                w("")
            if record.get("actual"):
                w(f"**Actual.** {record['actual']}")
                w("")
            observations = record.get("observations") or []
            if observations:
                w("**Observations.**")
                w("")
                for observation in observations:
                    w(f"- {observation}")
                w("")
            if record.get("interpretation"):
                w(f"**Interpretation.** {record['interpretation']}")
                w("")
            w(
                f"*Reproducibility: {len(record.get('interaction_ids') or [])} request(s), "
                f"{len(record.get('claim_ids') or [])} claim(s); evidence strength: "
                f"{record.get('evidence_strength') or 'unstated'}.*"
            )
            w("")
    else:
        w("No experiments have been run against this API yet.")
        w("")

    # -- 5. discrepancies --------------------------------------------------
    w("## 5. What contradicted the documentation?")
    w("")
    comparisons = compare_sources(view)
    contradictions = [c for c in comparisons if c.classification is Classification.CONTRADICTION]
    if contradictions:
        for contradiction in contradictions:
            res = view.resolutions.get(
                (contradiction.subject_ref, str(contradiction.predicate))
            )
            if res is None:
                continue
            w(f"### `{contradiction.predicate}` on `{contradiction.subject_ref}`")
            w("")
            w("```text")
            for group in res.groups:
                label = ", ".join(sorted({str(k) for k in group.evidence_kinds}))
                w(f"{label}:")
                w(f"    {group.value}")
            w("")
            w("Evidence:")
            for group in res.groups:
                for claim in group.claims:
                    w(f"    {_evidence_line(store, claim)}")
            w("")
            w("Potential ingestion impact:")
            w(f"    {_impact(contradiction.predicate, res.value)}")
            w("")
            w("Confidence:")
            w(f"    {res.confidence.level} — {res.confidence.rationale}")
            w("```")
            w("")
    else:
        w(
            "No contradictions were found. Note what this does and does not mean: sources "
            "can only contradict each other where two sources spoke about the same thing. "
            "The single-source facts in section 6 are unchallenged, not corroborated."
        )
        w("")

    # -- 6. static vs runtime ----------------------------------------------
    w("## 6. What could only be learned by calling the API?")
    w("")
    by_class = Counter(str(c.classification) for c in comparisons)
    w("| Classification | Count | Meaning |")
    w("|---|---|---|")
    meanings = {
        "agreement": "corroborated across source families",
        "contradiction": "sources disagree; all values retained",
        "static_only": "asserted by spec or docs, never verified at runtime",
        "runtime_only": "**discoverable only by calling the API**",
        "human_only": "asserted by a person, never verified",
        "computed_only": "derived or inferred; not directly evidenced",
    }
    for name, count in sorted(by_class.items()):
        w(f"| `{name}` | {count} | {meanings.get(name, '')} |")
    w("")
    runtime_only = [c for c in comparisons if c.classification is Classification.RUNTIME_ONLY]
    if runtime_only:
        w("Facts no amount of specification reading would have produced:")
        w("")
        for item in runtime_only[:20]:
            w(f"- `{item.predicate}` on `{item.subject_ref}` = `{item.accepted_value}`")
        w("")

    # -- 7. capabilities ---------------------------------------------------
    w("## 7. What can we safely do? (capability gates)")
    w("")
    if gate_results:
        for result in gate_results:
            gate = GATES[result.capability]
            state = "READY" if result.ready else "BLOCKED"
            w(f"### `{result.capability}` on `{result.collection.ref}` — **{state}**")
            w("")
            w(f"{gate.description} Requirements satisfied: "
              f"{len(result.satisfied)}/{len(result.reports)}.")
            if result.blocked_by:
                w("")
                w(f"Also blocked by unmet prerequisite gate(s): {', '.join(result.blocked_by)}.")
            w("")
            if result.missing:
                w("| Requirement | Why it is unsatisfied | Who can settle it |")
                w("|---|---|---|")
                for report in result.missing:
                    w(
                        f"| **{report.requirement.id}** {report.requirement.description} | "
                        f"{report.reason}: {report.detail} | "
                        f"`{report.requirement.satisfiability}` |"
                    )
                w("")
            if result.satisfied:
                w("<details><summary>Satisfied requirements</summary>")
                w("")
                for report in result.satisfied:
                    w(f"- **{report.requirement.id}** {report.requirement.description} — "
                      f"{report.detail}")
                w("")
                w("</details>")
                w("")
    else:
        w("No collections are configured for this API, so no capability can be evaluated.")
        w("")

    # -- 8. open questions --------------------------------------------------
    w("## 8. What requires a human?")
    w("")
    human_questions = [q for q in questions if q.needs_human]
    machine_questions = [q for q in questions if not q.needs_human]
    if human_questions:
        w(
            f"{len(human_questions)} question(s) cannot be answered by any experiment we are "
            f"permitted to run against this API:"
        )
        w("")
        for question in human_questions:
            w(f"- **{question.blocking_requirement}** — {question.question}  ")
            w(f"  *Why:* {question.why_it_matters}  ")
            w(f"  *How to answer:* {question.how_to_answer}")
        w("")
    else:
        w("No question currently requires human confirmation.")
        w("")

    if machine_questions:
        w(f"A further {len(machine_questions)} question(s) are answerable by experiment:")
        w("")
        for question in machine_questions:
            w(f"- **{question.blocking_requirement}** ({question.addressed_to}) — "
              f"{question.how_to_answer}")
        w("")

    # -- 9. what remains unknown -------------------------------------------
    w("## 9. What remains unknown?")
    w("")
    unknowns = _unknowns(view, spec)
    if unknowns:
        for unknown in unknowns:
            w(f"- {unknown}")
    else:
        w("Every predicate in vocabulary v0 has at least one claim for this API.")
    w("")

    # -- 10. knowledge detail ----------------------------------------------
    w("## 10. Resolved knowledge")
    w("")
    for collection in spec.collections:
        subject = Subject.collection(collection.method, collection.path)
        w(f"### Collection `{subject.ref}`")
        w("")
        rows = _render_resolution_table(view, [subject])
        if rows:
            out.extend(rows)
        else:
            w("Nothing is known about this collection itself.")
        w("")
        fields = view.fields_under(subject)
        if fields:
            w(f"**Fields ({len(fields)})**")
            w("")
            out.extend(_render_resolution_table(view, fields))
            w("")

    w("---")
    w("")
    w(
        f"*Derived from {len(claims)} immutable claim(s) and {len(store.evidence)} evidence "
        f"record(s). Nothing in this report is stored: re-running `lab report` recomputes "
        f"every conclusion from the claim set, so a change to a parser or a resolution rule "
        f"is visible as a change here.*"
    )
    return "\n".join(out) + "\n"


def _summary_line(
    view: ResolvedView,
    claims: list[Any],
    gate_results: list[GateResult],
    questions: list[OpenQuestion],
) -> str:
    ready = [g.capability for g in gate_results if g.ready]
    blocked = [g.capability for g in gate_results if not g.ready]
    human = len([q for q in questions if q.needs_human])
    return (
        f"> **Summary.** {len(claims)} claim(s) resolved into {len(view.resolutions)} "
        f"conclusion(s). Capabilities ready: "
        f"{', '.join(sorted(set(ready))) or 'none'}. Blocked: "
        f"{', '.join(sorted(set(blocked))) or 'none'}. "
        f"{human} question(s) require human confirmation."
    )


def _has_kind(store: KnowledgeStore, claim: Any, kinds: set[EvidenceKind]) -> bool:
    return any(ev.kind in kinds for ev in store.evidence_for(claim))


def _predicate_breakdown(claims: list[Any]) -> str:
    counts = Counter(str(c.predicate) for c in claims)
    return ", ".join(f"`{k}` × {v}" for k, v in sorted(counts.items()))


def _load_experiments(root: Path, api_id: str) -> list[dict]:
    runs = root / "runs" / api_id
    if not runs.exists():
        return []
    records: list[dict] = []
    for run_dir in sorted(runs.iterdir()):
        records.extend(read_jsonl(run_dir / "experiments.jsonl"))
    # Latest result per (experiment, collection) wins for display; earlier runs
    # remain on disk and are never rewritten.
    latest: dict[tuple[str, str], dict] = {}
    for record in records:
        latest[(record.get("experiment_id", ""), record.get("collection_id", ""))] = record
    return [latest[k] for k in sorted(latest)]


def _impact(predicate: Any, accepted: Any) -> str:
    text = {
        "collection.pagination_style": (
            "An extractor built from the contradicted source would page incorrectly — "
            "typically re-reading page one indefinitely or terminating after one page."
        ),
        "collection.max_page_size": (
            "Batch sizing taken from the wrong value either errors on every request or "
            "silently under-reads while reporting success."
        ),
        "filter.boundary_inclusive": (
            "Getting this wrong either re-reads every record at the watermark instant on "
            "each run, or silently skips them forever."
        ),
        "field.semantic_role": (
            "Using a field as a watermark that does not track modification time causes "
            "permanent, silent data loss."
        ),
        "field.nullable": (
            "Records with a null watermark never appear in any incremental run."
        ),
    }.get(str(predicate))
    return text or (
        f"Downstream logic depending on this value would behave as though it were "
        f"something other than {accepted!r}."
    )


def _unknowns(view: ResolvedView, spec: ApiSpec) -> list[str]:
    from lab.core.predicates import Predicate

    out: list[str] = []
    present = {r.predicate for r in view.resolutions.values()}
    for predicate in Predicate:
        if predicate not in present:
            out.append(f"`{predicate}` — no claim from any source")
    for res in view.resolutions.values():
        if res.status is ResolutionStatus.DISPUTED:
            out.append(
                f"`{res.predicate}` on `{res.subject.ref}` — sources disagree with "
                f"indistinguishable evidence strength; the tie is deliberately not broken"
            )
    return out
