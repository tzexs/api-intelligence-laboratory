"""``lab`` -- the laboratory command line.

The pipeline mirrors Proposal 0001's milestone-1 diagram::

    lab acquire   API sources        -> corpus/<api>/sources/ (content-addressed)
    lab extract   static information -> knowledge/<api>/claims.jsonl
    lab run       controlled experiments, evidence capture, observations
    lab gates     documented vs observed, and what is still missing
    lab report    the API Intelligence Report

``lab verify`` and ``lab rebuild`` exist to keep the store honest: the first
checks referential and content integrity, the second re-derives everything
derivable and reports any drift.
"""

from __future__ import annotations

import sys
from pathlib import Path

import typer

from lab import baseline as baseline_mod
from lab.acquire.fetch import acquire_all
from lab.acquire.registry import (
    COVERAGE_AXES,
    ApiSpec,
    CorpusError,
    coverage_report,
    load_corpus,
)
from lab.capabilities.gates import GATES
from lab.capabilities.readiness import evaluate_all, requirement_frequencies
from lab.core.claims import Subject
from lab.core.predicates import VOCABULARY_CHANGELOG, VOCABULARY_VERSION, Predicate
from lab.core.store import KnowledgeStore
from lab.experiments.runner import describe_experiments, run_api
from lab.extract.pipeline import extract_static
from lab.report.api_report import build_view, render
from lab.resolve.questions import questions_from

app = typer.Typer(
    add_completion=False,
    help="API Intelligence Laboratory — evidence about how APIs can be ingested.",
    no_args_is_help=True,
)


def _root(root: str | None) -> Path:
    return Path(root).resolve() if root else Path.cwd()


def _load(root: Path, api_id: str) -> ApiSpec:
    corpus = load_corpus(root)
    if api_id not in corpus:
        typer.secho(
            f"unknown API {api_id!r}; known: {', '.join(sorted(corpus)) or 'none'}",
            fg=typer.colors.RED,
        )
        raise typer.Exit(2)
    return corpus[api_id]


RootOpt = typer.Option(None, "--root", help="Repository root (defaults to cwd).")


# ---------------------------------------------------------------------------


@app.command("corpus")
def corpus_cmd(root: str = RootOpt) -> None:
    """List the corpus and validate every api.yaml."""
    base = _root(root)
    try:
        corpus = load_corpus(base)
    except CorpusError as exc:
        typer.secho(f"corpus invalid: {exc}", fg=typer.colors.RED)
        raise typer.Exit(1) from exc

    if not corpus:
        typer.echo("No APIs defined under corpus/.")
        return

    typer.echo(f"{'ID':<16} {'TIER':<10} {'ROLE':<12} {'ENV':<11} {'COLLECTIONS':<12} SOURCES")
    for spec in corpus.values():
        typer.echo(
            f"{spec.id:<16} {spec.tier:<10} {spec.role:<12} {spec.environment:<11} "
            f"{len(spec.collections):<12} {len(spec.sources)}"
        )
    typer.secho(f"\n{len(corpus)} API(s) loaded and validated.", fg=typer.colors.GREEN)


@app.command()
def acquire(api_id: str, root: str = RootOpt) -> None:
    """Snapshot every declared source, content-addressed."""
    base = _root(root)
    spec = _load(base, api_id)
    store = KnowledgeStore(base, spec.id)
    results = acquire_all(root=base, spec=spec, store=store)
    store.commit()
    for result in results:
        state = "fetched" if result.fetched else "unchanged"
        typer.echo(
            f"  [{state:9}] {result.artifact.kind:<20} "
            f"{result.artifact.byte_length:>10,} B  {result.artifact.id}"
        )
    typer.secho(f"{len(results)} source(s) recorded for {spec.id}.", fg=typer.colors.GREEN)


@app.command()
def extract(api_id: str, root: str = RootOpt) -> None:
    """Extract claims from acquired artifacts. Deterministic and idempotent."""
    base = _root(root)
    spec = _load(base, api_id)
    store = KnowledgeStore(base, spec.id)
    before = len(store.claims)
    result = extract_static(root=base, spec=spec, store=store)
    store.commit()
    typer.echo(f"  {len(result.claims)} claim(s) emitted, {len(store.claims) - before} new")
    for skipped in result.skipped[:20]:
        typer.secho(f"  skipped: {skipped}", fg=typer.colors.YELLOW)
    typer.secho(f"{len(store.claims)} claim(s) in the store for {spec.id}.", fg=typer.colors.GREEN)


@app.command()
def run(
    api_id: str,
    experiment: list[str] = typer.Option(None, "--experiment", "-x", help="Experiment id."),
    collection: list[str] = typer.Option(None, "--collection", "-c"),
    allow_evaluation: bool = typer.Option(
        False, "--allow-evaluation", help="Permit running against the evaluation corpus."
    ),
    root: str = RootOpt,
) -> None:
    """Execute controlled experiments and capture evidence."""
    base = _root(root)
    spec = _load(base, api_id)
    outcome = run_api(
        root=base,
        spec=spec,
        experiment_ids=list(experiment or []) or None,
        collection_ids=list(collection or []) or None,
        allow_evaluation_corpus=allow_evaluation,
    )
    for result in outcome.results:
        colour = {
            "completed": typer.colors.GREEN,
            "inconclusive": typer.colors.YELLOW,
            "aborted": typer.colors.RED,
            "skipped": typer.colors.BLUE,
        }.get(str(result.status))
        typer.secho(
            f"  {result.experiment_id}/{result.collection_id:<12} {result.status:<13} "
            f"{len(result.interaction_ids):>3} request(s)  {len(result.claim_ids):>3} claim(s)",
            fg=colour,
        )
        if result.actual:
            typer.echo(f"      {result.actual}")
    typer.echo("")
    typer.secho(
        f"{outcome.run_dir}  ({outcome.requests_spent}/{outcome.request_budget} requests spent)"
        + ("  ABORTED" if outcome.aborted else ""),
        fg=typer.colors.RED if outcome.aborted else typer.colors.GREEN,
    )


@app.command()
def gates(api_id: str, root: str = RootOpt) -> None:
    """Evaluate capability readiness and show exactly what is missing."""
    base = _root(root)
    spec = _load(base, api_id)
    store = KnowledgeStore(base, spec.id)
    view = build_view(store, spec)

    all_results = []
    for collection in spec.collections:
        subject = Subject.collection(collection.method, collection.path)
        typer.secho(f"\n{subject.ref}", bold=True)
        for result in evaluate_all(view, subject):
            all_results.append(result)
            state = "READY  " if result.ready else "BLOCKED"
            colour = typer.colors.GREEN if result.ready else typer.colors.YELLOW
            typer.secho(
                f"  {state} {result.capability:<20} "
                f"{len(result.satisfied)}/{len(result.reports)} requirements",
                fg=colour,
            )
            for report in result.missing:
                typer.echo(
                    f"      {report.requirement.id} [{report.requirement.satisfiability}] "
                    f"{report.reason}: {report.detail}"
                )
            for question in questions_from(result, spec.environment):
                if question.needs_human:
                    typer.secho(
                        f"      -> HUMAN: {question.how_to_answer}", fg=typer.colors.MAGENTA
                    )

    if all_results:
        typer.secho("\nRequirement block rates across this API:", bold=True)
        for frequency in requirement_frequencies(all_results):
            if frequency.blocked:
                typer.echo(
                    f"  {frequency.requirement_id:<6} {frequency.block_rate:>5.0%} blocked  "
                    f"[{frequency.satisfiability}] {frequency.description}"
                )


@app.command()
def report(api_id: str, out: str = typer.Option(None, "--out"), root: str = RootOpt) -> None:
    """Generate the API Intelligence Report."""
    base = _root(root)
    spec = _load(base, api_id)
    store = KnowledgeStore(base, spec.id)
    text = render(root=base, spec=spec, store=store)
    target = Path(out) if out else base / "reports" / f"{spec.id}.md"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text, encoding="utf-8")
    typer.secho(f"wrote {target.relative_to(base) if target.is_relative_to(base) else target}",
                fg=typer.colors.GREEN)


@app.command()
def coverage(root: str = RootOpt) -> None:
    """Which behavioural cells the corpus fills, and which are still empty."""
    base = _root(root)
    corpus = load_corpus(base)
    report_data = coverage_report(corpus)
    empty = 0
    for axis in COVERAGE_AXES:
        typer.secho(f"\n{axis}", bold=True)
        for cell, apis in report_data[axis].items():
            if apis:
                typer.secho(f"  {cell:<22} {', '.join(apis)}", fg=typer.colors.GREEN)
            else:
                empty += 1
                typer.secho(f"  {cell:<22} —", fg=typer.colors.YELLOW)
    typer.echo("")
    typer.secho(
        f"{empty} behavioural cell(s) still empty. An API earns its place in the corpus by "
        f"filling one.",
        fg=typer.colors.YELLOW if empty else typer.colors.GREEN,
    )


@app.command()
def verify(api_id: str = typer.Argument(None), root: str = RootOpt) -> None:
    """Check store integrity: every claim traceable, every artifact intact."""
    base = _root(root)
    corpus = load_corpus(base)
    targets = [corpus[api_id]] if api_id else list(corpus.values())
    problems = 0
    for spec in targets:
        store = KnowledgeStore(base, spec.id)
        issues = store.verify()
        problems += len(issues)
        state = "ok" if not issues else f"{len(issues)} problem(s)"
        typer.secho(
            f"{spec.id:<16} {len(store.artifacts):>3} artifact(s) "
            f"{len(store.evidence):>5} evidence {len(store.claims):>5} claim(s)   {state}",
            fg=typer.colors.GREEN if not issues else typer.colors.RED,
        )
        for issue in issues:
            typer.secho(f"    {issue}", fg=typer.colors.RED)
    raise typer.Exit(1 if problems else 0)


@app.command()
def rebuild(api_id: str, root: str = RootOpt) -> None:
    """Re-derive static claims from artifacts and report any drift.

    Static extraction is fully deterministic, so a clean rebuild must produce
    exactly the claims already present. Runtime claims are *not* rebuilt: they
    are anchored to interactions in immutable run directories, and re-deriving
    them would require replaying those runs through the experiment logic, which
    milestone 1 does not implement. They are reported separately so the
    distinction stays visible rather than assumed.
    """
    base = _root(root)
    spec = _load(base, api_id)
    store = KnowledgeStore(base, spec.id)

    existing_static = {
        c.id
        for c in store.claims
        if all(
            (ev := store.evidence.get(eid)) is not None and ev.artifact_location is not None
            for eid in c.evidence_ids
        )
    }
    runtime_count = len(store.claims) - len(existing_static)

    fresh = KnowledgeStore(base, f".rebuild-{spec.id}")
    for artifact in store.artifacts:
        fresh.add_artifact(artifact)
    result = extract_static(root=base, spec=spec, store=fresh)
    rebuilt = {c.id for c in result.claims}

    missing = existing_static - rebuilt
    added = rebuilt - existing_static
    if missing or added:
        typer.secho(
            f"DRIFT: {len(missing)} claim(s) no longer produced, {len(added)} newly produced.",
            fg=typer.colors.RED,
        )
        for cid in sorted(missing)[:10]:
            claim = store.claims.get(cid)
            typer.echo(f"  gone:  {claim.predicate} on {claim.subject.ref} = {claim.value}")
        for cid in sorted(added)[:10]:
            claim = next(c for c in result.claims if c.id == cid)
            typer.echo(f"  new:   {claim.predicate} on {claim.subject.ref} = {claim.value}")
        raise typer.Exit(1)

    typer.secho(
        f"{len(rebuilt)} static claim(s) rebuilt identically; "
        f"{runtime_count} runtime claim(s) preserved from immutable runs.",
        fg=typer.colors.GREEN,
    )


@app.command()
def predicates() -> None:
    """Show the closed predicate vocabulary and its change history."""
    typer.secho(f"Predicate vocabulary {VOCABULARY_VERSION} — {len(list(Predicate))} members",
                bold=True)
    for predicate in Predicate:
        typer.echo(f"  {predicate}")
    typer.secho("\nChangelog", bold=True)
    for entry in VOCABULARY_CHANGELOG:
        typer.echo(f"  {entry['version']}  {entry['date']}  {entry['change']}")
        typer.echo(f"          forced by: {entry['forced_by']}")
    typer.echo(
        "\nPredicate churn per newly added API is a research output: if it decays toward "
        "zero across a diverse corpus, the API Knowledge Model is small and closable."
    )


@app.command()
def experiments() -> None:
    """List registered experiments."""
    for experiment_id, title, needs_runtime in describe_experiments():
        kind = "runtime" if needs_runtime else "offline"
        typer.echo(f"  {experiment_id:<6} {title:<34} ({kind})")
    typer.secho("\nCapability gates", bold=True)
    for name, gate in GATES.items():
        requires = f" requires {list(gate.requires)}" if gate.requires else ""
        typer.echo(f"  {name:<22} {len(gate.requirements)} requirement(s){requires}")


# ---------------------------------------------------------------------------
# Baseline of the derived view. Proposal 0002 section 5.3: the claim lock pins
# extractors and nothing else, so a resolution-rule change can rewrite every
# published conclusion with the whole suite green.
# ---------------------------------------------------------------------------

baseline_app = typer.Typer(
    help="Freeze and verify derived conclusions, not just claims.", no_args_is_help=True
)
app.add_typer(baseline_app, name="baseline")


@baseline_app.command("capture")
def baseline_capture(
    version: str,
    note: str = typer.Option("", "--note", help="Why this version exists."),
    root: str = RootOpt,
) -> None:
    """Write a new baseline version. Never overwrites an existing one."""
    base = _root(root)
    try:
        manifest = baseline_mod.capture(base, version, note=note)
    except FileExistsError as exc:
        typer.secho(str(exc), fg=typer.colors.RED)
        raise typer.Exit(1) from exc
    for api_id, entry in sorted(manifest["apis"].items()):
        counts = entry["counts"]
        typer.echo(
            f"  {api_id:<17} claims={counts['claims']:<6} resolution={counts['resolution']:<6} "
            f"capability={counts['capability']:<4} questions={counts['questions']}"
        )
    typer.secho(
        f"baseline {version} captured at as_of "
        f"{next(iter(manifest['apis'].values()))['context']['as_of']}",
        fg=typer.colors.GREEN,
    )


@baseline_app.command("check")
def baseline_check(
    api_id: str = typer.Argument(None),
    version: str = typer.Option(None, "--version"),
    root: str = RootOpt,
) -> None:
    """Recompute every layer at the pinned context and compare."""
    base = _root(root)
    version = version or baseline_mod.current_version(base)
    if version is None:
        typer.secho("no baseline captured yet", fg=typer.colors.RED)
        raise typer.Exit(1)
    results = baseline_mod.check(base, version, api_id)
    failed = [r for r in results if not r.ok]
    by_api: dict[str, list] = {}
    for r in results:
        by_api.setdefault(r.api_id, []).append(r)
    for api, rows in sorted(by_api.items()):
        bad = [r.layer for r in rows if not r.ok]
        typer.secho(
            f"  {api:<17} " + ("ok" if not bad else f"CHANGED: {', '.join(bad)}"),
            fg=typer.colors.GREEN if not bad else typer.colors.RED,
        )
    typer.echo("")
    if failed:
        typer.secho(
            f"{len(failed)} layer(s) differ from baseline {version}. Run "
            f"'lab baseline diff' to see what moved, then decide whether it was intended.",
            fg=typer.colors.RED,
        )
        raise typer.Exit(1)
    typer.secho(f"all layers match baseline {version}", fg=typer.colors.GREEN)


@baseline_app.command("diff")
def baseline_diff(
    api_id: str = typer.Argument(None),
    version: str = typer.Option(None, "--version"),
    layer: list[str] = typer.Option(None, "--layer", "-l"),
    limit: int = typer.Option(40, "--limit"),
    root: str = RootOpt,
) -> None:
    """Show which conclusions moved since a baseline."""
    base = _root(root)
    version = version or baseline_mod.current_version(base)
    if version is None:
        typer.secho("no baseline captured yet", fg=typer.colors.RED)
        raise typer.Exit(1)
    layers = tuple(layer or []) or baseline_mod.LAYERS
    deltas = baseline_mod.diff(base, version, api_id, layers)
    if not deltas:
        typer.secho(f"no change since baseline {version}", fg=typer.colors.GREEN)
        return

    summary: dict[tuple[str, str, str], int] = {}
    for d in deltas:
        key = (d.api_id, d.layer, d.kind)
        summary[key] = summary.get(key, 0) + 1
    typer.secho(f"delta vs baseline {version}", bold=True)
    for (api, lay, kind), n in sorted(summary.items()):
        typer.echo(f"  {api:<17} {lay:<11} {kind:<8} {n}")
    typer.echo("")
    for d in deltas[:limit]:
        typer.secho(f"  [{d.kind}] {d.api_id} / {d.layer}", fg=typer.colors.YELLOW)
        typer.echo(f"      {d.key}")
        if d.kind == "changed":
            for field in sorted(set(d.before) | set(d.after)):
                b, a = d.before.get(field), d.after.get(field)
                if b != a:
                    typer.echo(f"        {field}: {b!r} -> {a!r}")
        elif d.after is not None:
            typer.echo(f"        {d.after}")
        else:
            typer.echo(f"        {d.before}")
    if len(deltas) > limit:
        typer.echo(f"  … {len(deltas) - limit} more")


# ---------------------------------------------------------------------------
# The experimental bench. A sub-application rather than new top-level commands:
# `lab run <api>` already means "execute the collection experiments and emit
# claims", and the bench's `run` investigates a single endpoint and emits
# observations. Two different outputs should not share a verb.
# ---------------------------------------------------------------------------

from lab.bench.cli import app as bench_app  # noqa: E402  (kept beside its mount)

app.add_typer(bench_app, name="bench")


def main() -> None:  # pragma: no cover - console entry point
    try:
        app()
    except CorpusError as exc:
        typer.secho(f"corpus error: {exc}", fg=typer.colors.RED)
        sys.exit(1)


if __name__ == "__main__":  # pragma: no cover
    main()
