"""``bench`` -- the engineer's command line for investigating an API.

Available both as its own entry point and mounted under ``lab bench``. It is a
separate namespace from the milestone-1 pipeline on purpose: ``lab run <api>``
already means "execute the collection experiments and emit claims", and
overloading it would make two subsystems with different outputs share a verb.

The loop the commands are shaped around::

    bench list                     which APIs exist
    bench import <api>             specification -> endpoint definitions
    bench endpoints <api>          which endpoints exist
    bench show <api> <endpoint>    what the documentation says, and what is unknown
    bench plan <api> <endpoint>    the request that would be sent, without sending it
    bench run <api> <endpoint>     investigate
    bench evidence <api>           what the investigation produced
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

import typer

from lab.bench import evidence as evidence_mod
from lab.bench.evidence import RunOrigin
from lab.bench.experiments import EXPERIMENTS, describe
from lab.bench.importer import import_openapi, scaffold_manual
from lab.bench.model import Declared, is_unknown
from lab.bench.registry import BenchApi, BenchError, load_all, load_bench_api
from lab.bench.runner import run_endpoints
from lab.bench.serialize import dump_endpoint

app = typer.Typer(
    add_completion=False,
    help="Investigate real APIs endpoint by endpoint, and keep the evidence.",
    no_args_is_help=True,
)

RootOpt = typer.Option(None, "--root", help="Repository root (defaults to cwd).")


def _root(root: str | None) -> Path:
    return Path(root).resolve() if root else Path.cwd()


def _load(root: Path, api_id: str) -> BenchApi:
    try:
        return load_bench_api(root, api_id)
    except BenchError as exc:
        typer.secho(str(exc), fg=typer.colors.RED)
        raise typer.Exit(2) from exc


def _parse_params(pairs: list[str] | None) -> dict[str, Any]:
    """``--param key=value``. Values stay strings unless they are obviously not.

    Deliberately minimal coercion: an API that wants ``"5"`` and one that wants
    ``5`` are both served by the query encoder, and guessing types here would
    silently change what was sent.
    """
    out: dict[str, Any] = {}
    for pair in pairs or []:
        if "=" not in pair:
            raise typer.BadParameter(f"--param expects key=value, got {pair!r}")
        key, _, value = pair.partition("=")
        out[key.strip()] = value
    return out


# ---------------------------------------------------------------------------


@app.command("list")
def list_apis(root: str = RootOpt) -> None:
    """Every API in the corpus, and how much of it is configured."""
    base = _root(root)
    apis = load_all(base)
    if not apis:
        typer.echo("No APIs under corpus/.")
        return

    typer.echo(f"{'API':<18} {'TIER':<10} {'AUTH':<16} {'ENDPOINTS':>9} {'RUN':>6}  SRC  CRED")
    for api in apis.values():
        auth_config = api.spec.auth.to_config()
        # Three states. `ABSENT` and `UNRESOLVED` are different problems, and a
        # column that shows two of three answers is a column that lies once in
        # every three cases it is asked about.
        credential = (
            "n/a"
            if api.spec.auth.mode == "none"
            else str(auth_config.credential().status).upper()
        )
        colour = typer.colors.GREEN if api.endpoints else typer.colors.YELLOW
        typer.secho(
            f"{api.id:<18} {api.spec.tier:<10} {str(api.spec.auth.mode):<16} "
            f"{len(api.endpoints):>9} {len(api.runnable()):>6}  {len(api.spec.sources):>3}  "
            f"{credential}",
            fg=colour,
        )
    missing = [a.id for a in apis.values() if not a.endpoints]
    if missing:
        typer.secho(
            f"\nNo endpoint definitions yet for: {', '.join(missing)}. "
            f"Run 'bench import <api>'.",
            fg=typer.colors.YELLOW,
        )


@app.command()
def inspect(api_id: str, root: str = RootOpt) -> None:
    """One API: how to reach it, how it authenticates, what it costs."""
    api = _load(_root(root), api_id)
    spec = api.spec

    typer.secho(f"{spec.name}  ({spec.id})", bold=True)
    typer.echo(f"  provider        {spec.provider}")
    typer.echo(f"  tier / role     {spec.tier} / {spec.role}")
    typer.echo(f"  environment     {spec.environment}")
    typer.echo(f"  base_url        {spec.base_url}")
    typer.echo(f"  documentation   {spec.documentation_url or 'unknown'}")
    typer.echo(f"  allowed_hosts   {', '.join(spec.allowed_hosts)}")
    typer.echo(f"  methods         {', '.join(sorted(spec.allowed_methods()))}")

    auth = spec.auth.to_config()
    credential = auth.credential()
    satisfied = auth.available() or spec.auth.mode == "none"
    colour = typer.colors.GREEN if satisfied else typer.colors.YELLOW
    typer.secho(
        f"  auth            {spec.auth.mode}"
        + (f", {auth.ref} {str(credential.status).upper()}" if auth.ref else ""),
        fg=colour,
    )
    if auth.ref:
        # The reason, not just the state. "the provider is not implemented" and
        # "the variable is not exported" are one word apart and worlds apart.
        typer.echo(f"  credential      {credential.detail}")
    typer.echo(
        f"  budget          {spec.budget.max_requests} request(s), "
        f"min {spec.budget.min_interval_seconds}s apart"
    )

    typer.secho("\nSources", bold=True)
    for source in spec.sources:
        typer.echo(f"  {source.kind:<12} {source.uri}")
    if not spec.sources:
        typer.echo("  none declared")

    typer.secho(f"\nEndpoints: {len(api.endpoints)}", bold=True)
    if api.endpoints:
        methods: dict[str, int] = {}
        for endpoint in api.endpoints:
            methods[endpoint.operation.method] = methods.get(endpoint.operation.method, 0) + 1
        typer.echo("  " + ", ".join(f"{m} × {n}" for m, n in sorted(methods.items())))
        typer.echo(f"  runnable: {len(api.runnable())}")
    else:
        typer.secho("  none. Run 'bench import " + api_id + "'.", fg=typer.colors.YELLOW)

    if spec.notes:
        typer.secho("\nNotes", bold=True)
        typer.echo("  " + " ".join(spec.notes.split()))


@app.command()
def endpoints(
    api_id: str,
    grep: str = typer.Option(None, "--grep", "-g", help="Filter by id, path, summary or tag."),
    limit: int = typer.Option(60, "--limit", "-n", help="0 for all."),
    root: str = RootOpt,
) -> None:
    """The documented surface of one API."""
    api = _load(_root(root), api_id)
    matches = api.search(grep)
    if not matches:
        typer.secho(
            f"{api_id}: no endpoint matches {grep!r}" if grep else f"{api_id}: no endpoints "
            f"defined. Run 'bench import {api_id}'.",
            fg=typer.colors.YELLOW,
        )
        return

    shown = matches if limit == 0 else matches[:limit]
    for endpoint in shown:
        disabled = api.is_disabled(endpoint)
        marker = " " if not disabled else "-"
        summary = (endpoint.operation.summary or "")[:52]
        typer.secho(
            f"{marker} {endpoint.id:<44} {endpoint.operation.method:<5} "
            f"{endpoint.operation.path:<42} {summary}",
            fg=typer.colors.BRIGHT_BLACK if disabled else None,
        )
    typer.echo("")
    typer.secho(
        f"{len(shown)} of {len(matches)} shown ({len(api.endpoints)} defined, "
        f"{len(api.runnable())} runnable). '-' marks disabled.",
        fg=typer.colors.GREEN,
    )


@app.command()
def show(
    api_id: str,
    endpoint_id: str,
    raw: bool = typer.Option(False, "--raw", help="Print the definition file verbatim."),
    root: str = RootOpt,
) -> None:
    """One endpoint: what the documentation says, and what nothing says."""
    api = _load(_root(root), api_id)
    try:
        endpoint = api.endpoint(endpoint_id)
    except BenchError as exc:
        typer.secho(str(exc), fg=typer.colors.RED)
        raise typer.Exit(2) from exc

    if raw:
        typer.echo(dump_endpoint(endpoint))
        return

    typer.secho(f"{endpoint.id}", bold=True)
    typer.echo(f"  {endpoint.operation.method} {endpoint.operation.path}")
    typer.echo(f"  server        {endpoint.operation.server}")
    if endpoint.operation.summary:
        typer.echo(f"  summary       {endpoint.operation.summary}")
    typer.echo(
        f"  source        {endpoint.source.kind}"
        + (f" @ {endpoint.source.pointer}" if endpoint.source.pointer else "")
    )
    if endpoint.source.artifact_id:
        typer.echo(f"  artifact      {endpoint.source.artifact_id}")

    typer.secho("\nParameters", bold=True)
    if not endpoint.parameters:
        typer.echo("  none declared")
    for param in endpoint.parameters:
        if param.is_required:
            required = typer.style("required", fg=typer.colors.RED)
        elif param.required is False:
            required = "optional"
        else:
            # Not the same as optional, and the colour says so: nothing stated
            # whether this parameter is needed.
            required = typer.style("unknown", fg=typer.colors.YELLOW)
        extra = []
        if not is_unknown(param.format):
            extra.append(f"format={param.format}")
        if not is_unknown(param.enum) and isinstance(param.enum, list):
            extra.append(f"enum={param.enum[:6]}")
        if not is_unknown(param.default):
            extra.append(f"default={param.default}")
        typer.echo(
            f"  {param.name:<28} {param.location:<7} {str(param.type):<9} {required}"
            + (f"  {' '.join(extra)}" if extra else "")
        )

    typer.secho("\nDeclared behaviour (what a DOCUMENT says — never what was observed)", bold=True)
    for field_name in Declared.model_fields:
        value = getattr(endpoint.declared, field_name)
        if value.known:
            rendered = json.dumps(value.value, default=str)
            if len(rendered) > 90:
                rendered = rendered[:87] + "…"
            typer.secho(f"  {field_name:<20} {rendered}", fg=typer.colors.CYAN)
            note = f" — {value.note}" if value.note else ""
            typer.echo(f"  {'':<20} basis={value.basis}{note}")
        else:
            typer.secho(
                f"  {field_name:<20} unknown" + (f" — {value.note}" if value.note else ""),
                fg=typer.colors.YELLOW,
            )

    typer.secho("\nResponses", bold=True)
    if not endpoint.responses:
        typer.echo("  none documented")
    for response in endpoint.responses:
        typer.echo(
            f"  {response.status:<6} {', '.join(response.media_types) or 'unknown media type':<40} "
            f"{len(response.schema_paths)} declared field path(s)"
        )

    typer.secho("\nRuntime configuration (yours to edit)", bold=True)
    typer.echo(f"  enabled       {endpoint.runtime.enabled}")
    typer.echo(f"  accept        {endpoint.runtime.accept}")
    typer.echo(f"  parameters    {endpoint.runtime.parameters or '{}'}")
    if endpoint.path_variables:
        unresolved = [
            v for v in endpoint.path_variables if v not in endpoint.runtime.parameters
            and v not in api.config.default_parameters
        ]
        colour = typer.colors.YELLOW if unresolved else typer.colors.GREEN
        typer.secho(
            f"  path vars     {endpoint.path_variables}"
            + (f"  UNRESOLVED: {unresolved}" if unresolved else "  all resolved"),
            fg=colour,
        )


@app.command("import")
def import_cmd(
    api_id: str,
    path: list[str] = typer.Option(None, "--path", help="Restrict to these spec paths."),
    root: str = RootOpt,
) -> None:
    """Generate endpoint definitions from the acquired specification."""
    base = _root(root)
    api = _load(base, api_id)
    try:
        report = import_openapi(
            root=base, spec=api.spec, only_paths=list(path) if path else None
        )
    except (FileNotFoundError, ValueError) as exc:
        typer.secho(str(exc), fg=typer.colors.RED)
        raise typer.Exit(1) from exc

    typer.echo(f"  artifact(s)       {', '.join(report.artifact_ids) or 'none'}")
    typer.echo(f"  written           {len(report.written)}")
    typer.echo(f"  unchanged         {len(report.unchanged)}")
    typer.echo(f"  runtime preserved {len(report.preserved_runtime)}")
    for skipped in report.skipped[:10]:
        typer.secho(f"  skipped: {skipped}", fg=typer.colors.YELLOW)
    typer.secho(
        f"{report.total} endpoint definition(s) under corpus/{api_id}/endpoints/",
        fg=typer.colors.GREEN,
    )


@app.command()
def scaffold(
    api_id: str,
    method: str,
    path: str,
    server: str = typer.Option(None, "--server", help="Defaults to the API's base_url."),
    root: str = RootOpt,
) -> None:
    """Write a blank definition for an API with no machine-readable spec."""
    base = _root(root)
    api = _load(base, api_id)
    try:
        written = scaffold_manual(
            root=base,
            api_id=api_id,
            method=method,
            path=path,
            server=server or api.spec.base_url,
            uri=api.spec.documentation_url,
        )
    except FileExistsError as exc:
        typer.secho(str(exc), fg=typer.colors.RED)
        raise typer.Exit(1) from exc
    typer.secho(f"wrote {written.relative_to(base)}", fg=typer.colors.GREEN)
    typer.echo("Fill in only what a source actually states. Leave the rest as 'unknown'.")


@app.command()
def plan(
    api_id: str,
    endpoint_id: str,
    param: list[str] = typer.Option(None, "--param", "-p", help="key=value."),
    start: str = typer.Option(None, "--from", help="Window start, ISO date."),
    end: str = typer.Option(None, "--to", help="Window end, ISO date."),
    allow_evaluation: bool = typer.Option(False, "--allow-evaluation"),
    root: str = RootOpt,
) -> None:
    """Show the request that would be sent. Sends nothing."""
    base = _root(root)
    api = _load(base, api_id)
    try:
        endpoint = api.endpoint(endpoint_id)
    except BenchError as exc:
        typer.secho(str(exc), fg=typer.colors.RED)
        raise typer.Exit(2) from exc
    try:
        outcome = run_endpoints(
            api=api,
            endpoints=[endpoint],
            overrides=_parse_params(param),
            start=start,
            end=end,
            allow_evaluation_corpus=allow_evaluation,
            dry_run=True,
        )
    except RuntimeError as exc:
        typer.secho(str(exc), fg=typer.colors.RED)
        raise typer.Exit(1) from exc
    for observation in outcome.observations:
        blocked = observation.status is evidence_mod.ObservationStatus.BLOCKED
        typer.secho(
            observation.notes[0] if observation.notes else "(no plan)",
            fg=typer.colors.YELLOW if blocked else typer.colors.GREEN,
        )
        for note in observation.notes[1:]:
            typer.echo(f"  {note}")
        if observation.plans:
            typer.secho("\n  value provenance", bold=True)
            for key, source in sorted(observation.plans[0]["provenance"].items()):
                typer.echo(f"    {key:<28} {source}")
    typer.echo(f"\n{outcome.run_dir.relative_to(base)}")


@app.command()
def run(
    api_id: str,
    endpoint_id: str = typer.Argument(None, help="Omit with --all."),
    experiment: list[str] = typer.Option(None, "--experiment", "-x", help="Experiment id."),
    param: list[str] = typer.Option(None, "--param", "-p", help="key=value."),
    start: str = typer.Option(None, "--from", help="Window start, ISO date."),
    end: str = typer.Option(None, "--to", help="Window end, ISO date."),
    run_all: bool = typer.Option(False, "--all", help="Every runnable endpoint."),
    grep: str = typer.Option(None, "--grep", "-g", help="With --all: filter endpoints."),
    limit: int = typer.Option(0, "--limit", "-n", help="With --all: cap the endpoint count."),
    allow_evaluation: bool = typer.Option(False, "--allow-evaluation"),
    root: str = RootOpt,
) -> None:
    """Investigate one endpoint, or a batch of them."""
    base = _root(root)
    api = _load(base, api_id)

    if run_all:
        targets = [e for e in api.search(grep) if not api.is_disabled(e)]
        if limit:
            targets = targets[:limit]
    elif endpoint_id:
        try:
            targets = [api.endpoint(endpoint_id)]
        except BenchError as exc:
            typer.secho(str(exc), fg=typer.colors.RED)
            raise typer.Exit(2) from exc
    else:
        typer.secho("give an endpoint id, or --all", fg=typer.colors.RED)
        raise typer.Exit(2)

    if not targets:
        typer.secho(f"{api_id}: nothing to run", fg=typer.colors.YELLOW)
        raise typer.Exit(1)

    try:
        outcome = run_endpoints(
            api=api,
            endpoints=targets,
            experiment_ids=list(experiment) if experiment else None,
            overrides=_parse_params(param),
            start=start,
            end=end,
            allow_evaluation_corpus=allow_evaluation,
            origin=RunOrigin.cli(),
        )
    except (KeyError, RuntimeError) as exc:
        typer.secho(str(exc), fg=typer.colors.RED)
        raise typer.Exit(1) from exc

    colours = {
        "completed": typer.colors.GREEN,
        "inconclusive": typer.colors.YELLOW,
        "blocked": typer.colors.MAGENTA,
        "not_applicable": typer.colors.BRIGHT_BLACK,
        "error": typer.colors.RED,
    }
    current = None
    for observation in outcome.observations:
        if observation.endpoint_id != current:
            current = observation.endpoint_id
            typer.secho(f"\n{observation.endpoint_id}  ({observation.endpoint_ref})", bold=True)
        typer.secho(
            f"  {observation.experiment:<12} {str(observation.status):<15} "
            f"{len(observation.interaction_ids):>2} request(s)"
            + (f"  [{observation.blocked_reason}]" if observation.blocked_reason else ""),
            fg=colours.get(str(observation.status)),
        )
        for note in observation.notes[:4]:
            typer.echo(f"      {note}")

    typer.echo("")
    counts = {
        status: len([o for o in outcome.observations if str(o.status) == status])
        for status in colours
    }
    typer.echo("  " + "  ".join(f"{k}={v}" for k, v in counts.items() if v))
    typer.secho(
        f"  {outcome.run_dir.relative_to(base)}  "
        f"({outcome.requests_spent}/{outcome.request_budget} requests spent)"
        + ("  ABORTED: budget exhausted" if outcome.aborted else ""),
        fg=typer.colors.RED if outcome.aborted else typer.colors.GREEN,
    )


@app.command()
def evidence(
    api_id: str,
    run_id: str = typer.Argument(None, help="Defaults to the most recent run."),
    endpoint_id: str = typer.Option(None, "--endpoint", "-e"),
    experiment: str = typer.Option(None, "--experiment", "-x"),
    full: bool = typer.Option(False, "--full", help="Print findings as JSON."),
    root: str = RootOpt,
) -> None:
    """What an investigation produced."""
    base = _root(root)
    runs = evidence_mod.run_dirs(base, api_id)
    if not runs:
        typer.secho(f"no evidence for {api_id} yet", fg=typer.colors.YELLOW)
        raise typer.Exit(1)

    if run_id:
        matching = [r for r in runs if r.name == run_id]
        if not matching:
            typer.secho(
                f"no run {run_id!r}; have: {', '.join(r.name for r in runs[-8:])}",
                fg=typer.colors.RED,
            )
            raise typer.Exit(2)
        run_dir = matching[0]
    else:
        run_dir = runs[-1]

    manifest = evidence_mod.read_manifest(run_dir)
    observations = evidence_mod.read_observations(run_dir)
    interactions = evidence_mod.read_interactions(run_dir)

    typer.secho(f"{run_dir.relative_to(base)}", bold=True)
    typer.echo(f"  started       {manifest.get('started_at')}")
    typer.echo(f"  code          {str(manifest.get('code_revision'))[:12]}"
               f"{' (dirty)' if manifest.get('code_dirty') else ''}")
    bench_block = manifest.get("bench") or {}
    typer.echo(f"  credentials   {bench_block.get('credentials', 'unknown')}")
    typer.echo(f"  requests      {manifest.get('request_count', len(interactions))}")
    typer.echo(f"  observations  {len(observations)}")
    typer.echo(f"  other runs    {', '.join(r.name for r in runs if r != run_dir) or 'none'}")

    filtered = [
        o
        for o in observations
        if (endpoint_id is None or o.get("endpoint_id") == endpoint_id)
        and (experiment is None or o.get("experiment") == experiment)
    ]
    current = None
    for observation in filtered:
        if observation.get("endpoint_id") != current:
            current = observation.get("endpoint_id")
            typer.secho(f"\n{current}  ({observation.get('endpoint_ref')})", bold=True)
        typer.echo(
            f"  {observation.get('experiment'):<12} {observation.get('status'):<15} "
            f"{len(observation.get('interaction_ids') or [])} request(s)"
        )
        for note in observation.get("notes") or []:
            typer.echo(f"      {note}")
        if full and observation.get("findings"):
            for line in json.dumps(observation["findings"], indent=2).splitlines():
                typer.secho(f"      {line}", fg=typer.colors.BRIGHT_BLACK)

    if not filtered:
        typer.secho("\nno observation matches that filter", fg=typer.colors.YELLOW)


@app.command()
def drivers(
    check: bool = typer.Option(
        False, "--check",
        help="Exit non-zero if any installed driver cannot be imported.",
    ),
) -> None:
    """Which destination drivers this build can actually use.

    Three answers, and they send you three different places. *missing* is an
    extra nobody installed, which is the ordinary state of a laptop. *usable*
    is the whole story. *unusable* is the one worth a command of its own: the
    driver is installed and importing it kills a process -- a wheel built for
    another architecture -- so no configuration will fix it and the build is
    wrong for this machine.

    Each answer costs one interpreter start, because finding out is the only
    way to know: `find_spec` says the files are there and says nothing about
    whether loading them survives.

    `--check` is the gate an image should pass before it is deployed. It
    ignores *missing* -- not installing an extra is a choice -- and fails on
    *unusable*, which is never one.
    """
    from lab.platform.drivers import MISSING, UNUSABLE, driver_state
    from lab.warehouse import WAREHOUSES

    broken: list[str] = []
    typer.secho(f"{'destination':<16}{'driver':<26}state", bold=True)
    for warehouse in WAREHOUSES.values():
        state = driver_state(warehouse.driver)
        colour = {
            UNUSABLE: typer.colors.RED, MISSING: typer.colors.YELLOW
        }.get(state.status, typer.colors.GREEN)
        typer.secho(
            f"{warehouse.id:<16}{warehouse.driver:<26}{state.status}", fg=colour
        )
        if state.detail:
            typer.echo(f"{'':<42}{state.detail}")
        if state.status == UNUSABLE:
            broken.append(warehouse.id)

    if check and broken:
        typer.echo("")
        typer.secho(
            f"{len(broken)} installed driver(s) cannot be imported: "
            f"{', '.join(broken)}. This build ships them and cannot run them.",
            fg=typer.colors.RED,
        )
        raise typer.Exit(1)


@app.command()
def serve(
    host: str = typer.Option("127.0.0.1", "--host"),
    port: int = typer.Option(8765, "--port"),
    reload: bool = typer.Option(False, "--reload", help="Reload on code changes."),
    root: str = RootOpt,
) -> None:
    """Start the Experimental API Workbench.

    Binds to localhost by default. Forge API reads the corpus, spends a
    request budget against third-party providers and holds credentials in its
    process environment; none of that should become reachable from the network
    by passing a host flag without meaning to.
    """
    try:
        import uvicorn
    except ModuleNotFoundError as exc:  # pragma: no cover - depends on install
        typer.secho(
            "the workbench needs fastapi and uvicorn: uv sync --extra workbench",
            fg=typer.colors.RED,
        )
        raise typer.Exit(1) from exc

    import socket

    from lab.platform.cache import InMemoryCache, cache_for

    base = _root(root)

    # Fail loudly on a taken port rather than letting uvicorn exit with a
    # traceback the user scrolls past, then browse a stale page on the port
    # they expected and conclude the application is broken.
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.settimeout(0.5)
        if probe.connect_ex(("127.0.0.1", port)) == 0:
            typer.secho(
                f"port {port} is already in use — something is listening there.",
                fg=typer.colors.RED,
            )
            typer.echo(
                "  Either stop it, or pick another port with --port. Note that the browser "
                "will happily\n  show a cached page from an instance that is no longer "
                "running, so check the URL bar\n  matches the port printed below."
            )
            raise typer.Exit(1)

    # The same check the application makes at import, made here first so a
    # refused schema is one red line rather than a uvicorn traceback.
    from lab.db.engine import DatabaseUnavailable, database_url, engine_for
    from lab.db.migrate import settle

    try:
        schema = settle(engine_for(base), database_url(base))
    except DatabaseUnavailable as exc:
        typer.secho(str(exc), fg=typer.colors.RED)
        raise typer.Exit(1) from exc

    apis = load_all(base)
    configured = [a for a in apis.values() if a.endpoints]
    typer.secho(f"Forge API  ->  http://{host}:{port}", bold=True)
    typer.echo(f"  root          {base}")
    typer.echo(f"  schema        {schema.describe()}, {_shown(database_url(base))}")
    typer.echo(f"  isolation     {isolation_line(schema.bypasses_isolation)}")
    typer.echo(f"  corpus        {len(apis)} API(s), {len(configured)} with endpoint definitions")
    typer.echo(
        f"  endpoints     {sum(len(a.endpoints) for a in apis.values())} across the corpus"
    )
    typer.echo("  requests      planned, budgeted and recorded by lab/bench — as the CLI does")
    cache = cache_for()
    typer.echo(f"  sign-outs     {cache.describe()}")
    typer.echo("")

    if schema.bypasses_isolation:
        typer.secho(
            "  WARNING: the role this connects as ignores every row-level policy, so "
            "one organisation's rows are readable by another's session. Connect as a "
            "role that is neither SUPERUSER nor BYPASSRLS before anybody but you uses "
            "this.",
            fg=typer.colors.RED,
        )

    exposed = host not in ("127.0.0.1", "localhost", "::1")
    if exposed:
        typer.secho(
            f"  WARNING: binding to {host} exposes the corpus, the request budget and any "
            f"credentials in this process's environment beyond this machine.",
            fg=typer.colors.YELLOW,
        )
    if exposed and isinstance(cache, InMemoryCache):
        # A host beyond this machine is the one signal that this is a deployment
        # rather than a laptop, and a deployment without Redis fails open: a
        # restart forgets every sign-out, and a second process behind the same
        # address keeps accepting a token the first one revoked. Said here, in
        # yellow, because the banner line above is easy to read past.
        typer.secho(
            "  WARNING: sign-outs are held in this process's memory. A restart forgets "
            "every one of them, and a second process behind the same address never "
            "sees them. Set REDIS_URL before serving anybody but yourself.",
            fg=typer.colors.YELLOW,
        )

    import faulthandler
    import os
    import signal

    # A server that stops answering is diagnosable without a debugger: on
    # SIGUSR1 this prints every thread's Python stack to stderr, and it works
    # even when the interpreter lock is held by a thread stuck in native code
    # -- which is what an emulated driver did once, silently, until a restart.
    # `docker kill -s USR1 <container>` or `kill -USR1 1` inside it; the
    # stacks land in the log.
    if hasattr(signal, "SIGUSR1"):
        faulthandler.register(signal.SIGUSR1, all_threads=True)

    os.environ["LAB_WORKBENCH_ROOT"] = str(base)
    uvicorn.run(
        "lab.workbench.app:app",
        host=host,
        port=port,
        reload=reload,
        log_level="info",
    )


@app.command()
def experiments() -> None:
    """The registered experiments."""
    typer.secho(f"{len(EXPERIMENTS)} experiment(s), in execution order", bold=True)
    for experiment_id, title, needs_runtime in describe():
        kind = "runtime" if needs_runtime else "analysis"
        typer.echo(f"  {experiment_id:<12} [{kind:<8}] {title}")
    typer.echo("")
    typer.secho("Not implemented, and why", bold=True)
    typer.echo(
        "  deletion     Detecting a hard delete requires reading a collection twice with a "
        "record removed in between.\n"
        "               Against a third-party production API we can neither remove a record "
        "nor wait for one to vanish\n"
        "               within a run, so the experiment would only ever report 'not "
        "observable'. It is left out\n"
        "               rather than added as a stub that always returns the same answer."
    )


# ---------------------------------------------------------------------------
# The database
# ---------------------------------------------------------------------------
#
# Three commands and no magic: create the tables, mirror the workspace into
# them, say what is in there. The database is a mirror -- nothing in
# Forge API reads it back -- so every one of these is safe to run twice and
# safe never to run at all.

db = typer.Typer(help="The database mirror. Files stay the record.")
app.add_typer(db, name="db")


@app.command("export")
def export_cmd(
    into: str = typer.Argument(..., help="Where to write it. Not the workspace itself."),
    root: str = RootOpt,
    url: str = typer.Option(None, "--url", help="Overrides LAB_DATABASE_URL."),
    force: bool = typer.Option(
        False, "--force", help="Write into a directory that already has files in it."
    ),
) -> None:
    """Write this workspace's rows out as YAML somebody can read and diff.

    Proposal 0010 §4: the record is the database now, and a row is not
    diffable by opening it. This is the answer, and it is **export-only** --
    nothing reads these files back, and there is deliberately no import
    (0010, question 3: an export that can be re-imported is a backup, and a
    backup invites somebody to edit one and load it).

    No credential is written, and that is structural rather than careful: no
    model here has a field a credential value could occupy. Every reference is,
    and a reference is safe to read, commit and log.
    """
    from lab.db.records import Records, ensure_local_workspace
    from lab.export import ExportRefused, export_workspace

    base = _root(root)
    engine = _database(base, url)
    target = Path(into).resolve()
    if target.exists() and any(target.iterdir()) and not force:
        typer.secho(
            f"{target} already has files in it. Pass --force to write anyway, or "
            f"choose an empty directory — an export that quietly merged into "
            f"somebody else's directory would be very hard to read.",
            fg=typer.colors.RED,
        )
        raise typer.Exit(2)

    records = Records(engine, ensure_local_workspace(engine, base))
    try:
        report = export_workspace(records, target, root=base)
    except ExportRefused as exc:
        typer.secho(str(exc), fg=typer.colors.RED)
        raise typer.Exit(2) from exc

    typer.secho(f"exported to {report.target}", bold=True)
    for what, count in sorted(report.counts.items()):
        typer.echo(f"  {what:<22} {count}")
    if not report.total:
        typer.echo("  (this workspace has nothing in it yet)")
    for error in report.errors:
        typer.secho(f"  ! {error}", fg=typer.colors.YELLOW)
    typer.echo(
        "\nNothing reads these files back. The record is the database; this is "
        "what it said just now."
    )

queue_app = typer.Typer(help="The run queue. The rows are the record; Redis is a hint.")
app.add_typer(queue_app, name="queue")


@queue_app.command("enqueue")
def queue_enqueue(
    project: str = typer.Argument(..., help="Project key."),
    plan: str = typer.Argument(..., help="Plan key."),
    root: str = RootOpt,
    url: str = typer.Option(None, "--url"),
) -> None:
    """Write a queued run for one plan, and hand its id to the queue.

    **No HTTP route enqueues yet.** The workbench still executes inline and
    returns the result, which is what the interface expects; changing that is a
    product decision with a UI attached to it. This command is how the queued
    path is exercised in the meantime, and how a scheduler will do it later.
    """
    from datetime import UTC, datetime

    from sqlalchemy import select

    from lab.db.engine import session_scope
    from lab.db.models import Project, Run
    from lab.platform.cache import cache_for
    from lab.platform.queue import queue_for
    from lab.platform.worker import enqueue

    base = _root(root)
    engine = _database(base, url)
    run_queue = queue_for(cache_for())

    with session_scope(engine) as session:
        found = session.execute(
            select(Project).filter_by(project_key=project)
        ).scalar_one_or_none()
        if found is None:
            typer.secho(f"no project {project!r}", fg=typer.colors.RED)
            raise typer.Exit(1)
        stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
        run_id = enqueue(session, run_queue, Run(
            workspace_id=found.workspace_id,
            api_key="", project_id=found.id, project_key=project,
            plan_key=plan, run_key=f"run-{stamp}", trigger="scheduled",
        ))

    typer.secho(f"queued run {run_id}", bold=True)
    typer.echo(f"  plan   {project}/{plan}")
    typer.echo(f"  queue  {run_queue.describe()}")


@queue_app.command("work")
def queue_work(
    once: bool = typer.Option(False, "--once", help="Drain what is there and stop."),
    poll: float = typer.Option(5.0, "--poll", help="Seconds to wait when idle."),
    root: str = RootOpt,
    url: str = typer.Option(None, "--url"),
) -> None:
    """Claim queued runs and execute them.

    Claiming is a conditional UPDATE, so two workers against one queue is safe:
    the loser's statement matches no row and it moves on. Stranded runs — taken
    by a worker that died — are swept back, which is the reason the row is the
    record rather than the queue.

    **Without ``--once`` this does not return.** That is what the flag has always
    said and what the loop did not do: it drained and stopped either way, which
    made a container running it exit a second after starting and look healthy
    doing it. Idle now means wait ``--poll`` seconds and look again, and sweep
    stranded runs while nothing else is happening — the cheapest moment to do
    it, and the one where a worker that died is most likely to be noticed.
    """
    import time

    from lab.db.engine import session_scope
    from lab.platform.cache import cache_for
    from lab.platform.queue import queue_for
    from lab.platform.worker import claim, describe, finish, requeue_stranded

    base = _root(root)
    engine = _database(base, url)
    run_queue = queue_for(cache_for())
    typer.secho(f"worker on {run_queue.describe()}", bold=True)

    def sweep() -> None:
        with session_scope(engine) as session:
            recovered = requeue_stranded(session, run_queue)
        if recovered:
            typer.echo(f"  put back {recovered} stranded run(s)")

    sweep()

    from lab.workbench.service import Workbench  # noqa: PLC0415

    workbench = Workbench(base)
    done = 0
    while True:
        with session_scope(engine) as session:
            run = claim(session, run_queue)
            if run is not None:
                typer.echo(f"  {describe(run)}")
                try:
                    if not run.plan_key:
                        raise RuntimeError(
                            "this run names no plan, and a worker executes plans. "
                            "Endpoint runs are still executed inline by the caller."
                        )
                    workbench.run_plan(run.project_key, run.plan_key, mode="append")
                    finish(session, run)
                    typer.secho("    ok", fg=typer.colors.GREEN)
                except Exception as exc:  # noqa: BLE001 - the failure is the record
                    finish(session, run, error=str(exc))
                    typer.secho(f"    failed: {exc}", fg=typer.colors.YELLOW)
                done += 1
        if run is not None:
            continue
        if once:
            break
        # Idle, and outside the session: sleeping with a transaction open holds
        # a connection for nothing, and an idle worker holds one for hours.
        time.sleep(poll)
        sweep()

    typer.echo(f"  {done} run(s) this pass")


def _database(root: Path, url: str | None):
    from lab.db.engine import DatabaseUnavailable, engine_for

    try:
        return engine_for(root, url=url)
    except DatabaseUnavailable as exc:
        typer.secho(str(exc), fg=typer.colors.RED)
        raise typer.Exit(1) from exc


@db.command("init")
def db_init(
    root: str = RootOpt,
    url: str = typer.Option(None, "--url", help="Overrides LAB_DATABASE_URL."),
) -> None:
    """Create the schema, from nothing — and refuse anything else.

    Migrations, to head, so a database starts life at a revision and `db
    upgrade` knows where it is. This was `create_all` until the chain existed,
    which is why a database built then has tables and no revision: `db stamp`
    records which one, `db upgrade` moves it, and this command is only for the
    empty case. On PostgreSQL the policies that isolate workspaces come with
    the revisions, and the connecting role is checked for the one thing FORCE
    cannot close.
    """
    from lab.db.engine import DatabaseUnavailable, database_url, supports_row_level_security
    from lab.db.migrate import EMPTY, inspect_schema, upgrade

    base = _root(root)
    target = url or database_url(base)
    engine = _database(base, url)
    try:
        state = inspect_schema(engine)
        if state.status != EMPTY:
            typer.secho(f"{_shown(target)} is not empty: {state.describe()}.", fg=typer.colors.RED)
            typer.echo(
                "  `bench db upgrade` moves a database that has a revision; `bench db stamp` "
                "records the revision of one that has none."
            )
            raise typer.Exit(1)
        upgrade(target)
    except DatabaseUnavailable as exc:
        typer.secho(str(exc), fg=typer.colors.RED)
        raise typer.Exit(1) from exc

    typer.secho(f"schema created at {_shown(target)}, head {state.head}", bold=True)
    if supports_row_level_security(engine):
        typer.echo("  row-level security enabled and forced on the workspace-scoped tables")
        if state.bypasses_isolation:
            # The policies exist and this connection ignores all of them. Said
            # as loudly as the SQLite case below, because it is the same class
            # of mistake and much harder to notice: everything works, and one
            # customer can read another's rows.
            typer.secho(
                "  ! this role is a SUPERUSER or has BYPASSRLS, so those policies do "
                "not apply to it. Connect the application as a role with neither — "
                "FORCE cannot close this one.",
                fg=typer.colors.RED,
            )
    else:
        # Said plainly rather than left to be assumed. A SQLite file on a laptop
        # is not enforcing tenancy, and believing it does is worse than knowing
        # it does not.
        typer.secho(
            "  this is SQLite: there is no row-level security here. Isolation is "
            "enforced by the queries only.",
            fg=typer.colors.YELLOW,
        )


def _shown(url: str) -> str:
    """The URL without its password. A terminal is a log line too."""
    from sqlalchemy.engine import make_url

    return make_url(url).render_as_string(hide_password=True)


@db.command("upgrade")
def db_upgrade(
    revision: str = typer.Argument(
        "head", help="Alembic's target syntax: `head`, a revision id, `+1`."
    ),
    root: str = RootOpt,
    url: str = typer.Option(None, "--url", help="Overrides LAB_DATABASE_URL."),
) -> None:
    """Apply the migrations — the path for a database that already has rows.

    `db init` is for an empty database; this is for one with a revision that
    is behind. Until it existed the product shipped migrations with no
    supported way to apply them: an operator had to know to run `alembic
    upgrade head` from the repository root with `LAB_DATABASE_URL` in hand.
    Same revisions, same database resolution as every other command here.

    A database built by `create_all` — what `db init` and the workbench's first
    start were before the chain existed — has tables and no revision, and
    Alembic would try to create what already exists. That is refused by name:
    see `db stamp`.
    """
    from lab.db.engine import DatabaseUnavailable, database_url
    from lab.db.migrate import (
        UNVERSIONED,
        current_revision,
        inspect_schema,
        unversioned_advice,
        upgrade,
    )

    base = _root(root)
    target = url or database_url(base)
    engine = _database(base, url)
    try:
        state = inspect_schema(engine)
        if state.status == UNVERSIONED:
            # Alembic would read this as empty and try to create what exists.
            typer.secho(unversioned_advice(state, target), fg=typer.colors.RED)
            raise typer.Exit(1)
        before = state.revision
        upgrade(target, revision)
        after = current_revision(engine)
        head = state.head
    except DatabaseUnavailable as exc:
        typer.secho(str(exc), fg=typer.colors.RED)
        raise typer.Exit(1) from exc

    typer.secho(f"migrations applied at {_shown(target)}", bold=True)
    typer.echo(f"  from   {before or 'nothing — an empty database'}")
    typer.echo(f"  to     {after}{'  (head)' if after == head else ''}")
    if after == before:
        typer.echo("  already there; nothing was run")


def isolation_line(bypasses: bool) -> str:
    """What the startup report says about row-level security, in one line.

    Beside the schema, where the eye already is. It is logged as a warning too,
    but a warning in a stream nobody reads is a weak place for the one property
    a multi-tenant deployment rests on -- and the connection string most
    quick-start instructions hand you is exactly the one that breaks it. No
    amount of application code can detect the failure from the inside; only
    asking the database can, which is what produced this boolean.
    """
    if bypasses:
        return "NOT ENFORCED — this role is a SUPERUSER or has BYPASSRLS"
    return "row-level security applies to this connection"


@db.command("revision")
def db_revision(
    quiet: bool = typer.Option(
        False, "--quiet", help="Say nothing; the exit code is the answer."
    ),
    root: str = RootOpt,
    url: str = typer.Option(None, "--url", help="Overrides LAB_DATABASE_URL."),
) -> None:
    """Where this database is, and whether that is where the code expects it.

    Exits 0 when the schema is at head and non-zero otherwise, so it can be
    asked rather than read: the worker container waits on `--quiet` before it
    claims a run, because a worker that started against a half-migrated
    database would take work it cannot execute.

    It changes nothing. `db upgrade` is the one that moves a schema, and only
    the web role runs it -- two processes racing for one migration lock is a
    deployment failure with a confusing message.
    """
    from lab.db.engine import DatabaseUnavailable, database_url
    from lab.db.migrate import current_revision, head_revision

    base = _root(root)
    target = url or database_url(base)
    try:
        engine = _database(base, url)
        here = current_revision(engine)
        wanted = head_revision()
    except DatabaseUnavailable as exc:
        if not quiet:
            typer.secho(str(exc), fg=typer.colors.RED)
        raise typer.Exit(1) from exc
    except Exception as exc:
        if not quiet:
            typer.secho(str(exc), fg=typer.colors.RED)
        raise typer.Exit(1) from exc

    if quiet:
        raise typer.Exit(0 if here == wanted else 1)

    typer.secho(_shown(target), bold=True)
    typer.echo(f"  at     {here or 'nothing — no revision recorded'}")
    typer.echo(f"  head   {wanted}")
    if here == wanted:
        typer.secho("  the schema is where the code expects it", fg=typer.colors.GREEN)
        return
    typer.secho(
        f"  {'behind' if here else 'empty'}: run `bench db upgrade`. In a deployment "
        f"the web role does that on start, so this usually means it has not come up "
        f"yet.",
        fg=typer.colors.YELLOW,
    )
    raise typer.Exit(1)


@db.command("stamp")
def db_stamp(
    revision: str = typer.Argument("head", help="The revision this schema already matches."),
    root: str = RootOpt,
    url: str = typer.Option(None, "--url", help="Overrides LAB_DATABASE_URL."),
) -> None:
    """Record which revision a database is at, without running anything.

    For the database `db init` built before there were migrations: its tables
    exist, Alembic does not know that, and `db upgrade` would try to create
    them. Stamping says "this schema is revision X" and nothing else — one row
    in `alembic_version` — so the next `db upgrade` starts from there. Say
    `head` only if the schema was built with this version of the code: a stamp
    that overstates what is there makes every later migration skip a change
    the database never received.
    """
    from lab.db.engine import DatabaseUnavailable, database_url
    from lab.db.migrate import current_revision, stamp

    base = _root(root)
    target = url or database_url(base)
    engine = _database(base, url)
    try:
        before = current_revision(engine)
        stamp(target, revision)
        after = current_revision(engine)
    except DatabaseUnavailable as exc:
        typer.secho(str(exc), fg=typer.colors.RED)
        raise typer.Exit(1) from exc

    typer.secho(f"{_shown(target)} stamped", bold=True)
    typer.echo(f"  from   {before or 'nothing — no revision recorded'}")
    typer.echo(f"  to     {after}")


@db.command("sync")
def db_sync(
    root: str = RootOpt,
    url: str = typer.Option(None, "--url"),
    organisation: str = typer.Option("local", "--organisation"),
    name: str = typer.Option(None, "--name", help="Workspace name; defaults to the directory."),
) -> None:
    """Mirror this workspace into the database. Idempotent, and runs are append-only."""
    from lab.db.sync import sync_workspace

    base = _root(root)
    engine = _database(base, url)
    report = sync_workspace(base, engine, organisation=organisation, name=name)

    typer.secho(f"workspace {report.workspace}", bold=True)
    for table, count in sorted(report.counts.items()):
        typer.echo(f"  {table:<22} {count}")
    if report.skipped_runs:
        typer.echo(f"  {'runs already synced':<22} {report.skipped_runs}")
    for error in report.errors:
        typer.secho(f"  ! {error}", fg=typer.colors.YELLOW)


@db.command("account")
def db_account(
    email: str = typer.Argument(..., help="The address that signs in."),
    password: str = typer.Option(..., "--password", help="Stored as a PBKDF2 digest."),
    name: str = typer.Option(None, "--name"),
    key: str = typer.Option(None, "--key", help="The short name typed at sign-in."),
    role: str = typer.Option(
        "admin", "--role", help="viewer | member | operator | admin | owner"
    ),
    root: str = RootOpt,
) -> None:
    """Create (or reset) an account directly, already confirmed.

    For somebody with a shell on the machine. The sign-up form is the door
    strangers come through and enforces a length floor; this takes you at your
    word, because a password on your own laptop is your business.
    """
    from lab.access import accounts

    base = _root(root)
    try:
        account = accounts.create_account(
            base, email, password, name=name, role=role, key=key
        )
    except Exception as exc:
        typer.secho(str(exc), fg=typer.colors.RED)
        raise typer.Exit(1) from exc

    typer.secho(f"{account.email} can sign in", bold=True)
    typer.echo(f"  role      {account.role}")
    typer.echo(f"  account   {account.key}")
    typer.echo("  password  stored as a PBKDF2 digest, never as itself")


tenant = typer.Typer(help="Customer organisations. A platform act, not a workspace one.")
db.add_typer(tenant, name="tenant")


@tenant.command("create")
def tenant_create(
    slug: str = typer.Argument(..., help="Short name for the organisation."),
    name: str = typer.Option(None, "--name", help="How it is written out."),
    owner: str = typer.Option(..., "--owner", help="The customer's owner, by email."),
    by: str = typer.Option(None, "--by", help="Who provisioned it. Recorded."),
    days: int = typer.Option(14, "--days", help="How long the invitation is good for."),
    root: str = RootOpt,
    url: str = typer.Option(None, "--url"),
) -> None:
    """Create a customer organisation, its first workspace, and invite its owner.

    **You are not added to it, and that is the whole design.** `owner` means
    owner *of a workspace*; if provisioning made the platform operator the
    owner of every customer tenant, then reaching a customer's data would be a
    matter of already being their owner, and `bench db staff-grant` — the
    time-bounded, reasoned, revocable path — would be decoration. There are two
    different owners here and only one of them is the customer's.

    A shell on the machine is the gate. The dangerous platform acts are CLI and
    not HTTP on purpose: it is a stronger gate than any role, and it is how the
    first owner is bootstrapped too. When there is a reason for a provisioning
    screen there will also be a reason for a platform role to put behind it.

    The customer's owner is *invited* rather than created. An account somebody
    never asked for has no identity behind it and no password anybody chose;
    the invitation is what lets them arrive as themselves.
    """
    from lab.access import tenants
    from lab.db.engine import session_scope

    base = _root(root)
    engine = _database(base, url)
    actor = (by or "").strip().lower() or _shell_user()

    # One workspace to start. A customer who later wants prod and sandbox
    # separated gets a second one; the isolation boundary is already the
    # workspace, so that costs nothing structural. The provisioning itself is
    # `lab.access.tenants.provision`, shared with `payment mark-paid`, so the
    # two triggers cannot make two different tenants.
    with session_scope(engine) as session:
        try:
            made = tenants.provision(
                session, slug=slug, name=name, owner=owner, actor=actor, days=days
            )
        except tenants.TenantError as exc:
            typer.secho(str(exc), fg=typer.colors.RED)
            raise typer.Exit(1) from exc

    _say_provisioned(slug, made, days=days, actor=actor)


def _say_provisioned(slug: str, made, *, days: int, actor: str) -> None:
    typer.secho(f"tenant {slug} created", bold=True)
    typer.echo(f"  workspace   {made.workspace_slug}")
    typer.echo(f"  owner       {made.owner_email}, invited for {days} day(s)")
    typer.echo(f"  provisioned by {actor}, recorded in change_event")
    typer.secho(
        "  you are NOT a member of it. Use `bench db staff-grant` to look "
        "inside, which expires and says why.",
        fg=typer.colors.YELLOW,
    )
    typer.echo("")
    typer.secho("  invitation token (send it, do not store it):", bold=True)
    typer.echo(f"  {made.token}")


payment = typer.Typer(
    help="What somebody paid for, and the provisioning it triggers (Proposal 0017 §2)."
)
db.add_typer(payment, name="payment")

#: The one plan there is: one workspace, an owner and two more people, for
#: fifty cents. A price table is a later decision; this is what a tester buys.
TRIAL_PLAN = "trial"
TRIAL_CENTS = 50
TRIAL_SEATS = 3


@payment.command("create")
def payment_create(
    slug: str = typer.Argument(..., help="The organisation being paid for."),
    owner: str = typer.Option(..., "--owner", help="Who is paying, by email."),
    seats: int = typer.Option(TRIAL_SEATS, "--seats", help="Owner included."),
    amount_cents: int = typer.Option(TRIAL_CENTS, "--amount-cents"),
    root: str = RootOpt,
    url: str = typer.Option(None, "--url"),
) -> None:
    """Record a payment as pending. What a checkout session will do, by hand."""
    from lab.db.engine import session_scope
    from lab.db.models import Payment

    engine = _database(_root(root), url)
    with session_scope(engine) as session:
        row = Payment(
            organisation_slug=slug, owner_email=owner.strip().lower(),
            plan_key=TRIAL_PLAN, amount_cents=amount_cents, seat_limit=seats,
        )
        session.add(row)
        session.flush()
        typer.secho(f"payment {row.id} pending", bold=True)
    typer.echo(f"  {slug}, {owner.strip().lower()}, {amount_cents} cents, {seats} seat(s)")
    typer.echo(f"  next: bench db payment mark-paid {slug}")


@payment.command("mark-paid")
def payment_mark_paid(
    slug: str = typer.Argument(..., help="The organisation that was paid for."),
    by: str = typer.Option(None, "--by", help="Who confirmed it. Recorded."),
    days: int = typer.Option(14, "--days"),
    root: str = RootOpt,
    url: str = typer.Option(None, "--url"),
) -> None:
    """Do what the webhook will: mark the payment paid, and provision the tenant.

    The same `provision` as `tenant create`, with the seat limit the payment
    bought. When a real provider's webhook lands, it calls this function's
    body and nothing else changes -- which is why the fake trigger exists.
    """
    from datetime import UTC, datetime

    from sqlalchemy import select

    from lab.access import tenants
    from lab.db.engine import session_scope
    from lab.db.models import PAYMENT_PAID, PAYMENT_PENDING, Payment

    engine = _database(_root(root), url)
    actor = (by or "").strip().lower() or _shell_user()
    with session_scope(engine) as session:
        row = session.execute(
            select(Payment).filter_by(organisation_slug=slug, status=PAYMENT_PENDING)
            .order_by(Payment.id.desc())
        ).scalars().first()
        if row is None:
            typer.secho(f"no pending payment for {slug!r}", fg=typer.colors.RED)
            typer.echo(f"  bench db payment create {slug} --owner someone@example.com")
            raise typer.Exit(1)
        try:
            made = tenants.provision(
                session, slug=slug, owner=row.owner_email, actor=actor, days=days,
                seat_limit=row.seat_limit,
            )
        except tenants.TenantError as exc:
            typer.secho(str(exc), fg=typer.colors.RED)
            raise typer.Exit(1) from exc
        row.status = PAYMENT_PAID
        row.paid_at = datetime.now(UTC)
        row.organisation_id = made.organisation_id
        seats = row.seat_limit
    typer.secho(f"payment for {slug} marked paid by {actor}", bold=True)
    typer.echo(f"  seats       {seats} (owner + {seats - 1})")
    _say_provisioned(slug, made, days=days, actor=actor)


@payment.command("list")
def payment_list(root: str = RootOpt, url: str = typer.Option(None, "--url")) -> None:
    """Every payment, pending and paid."""
    from sqlalchemy import select

    from lab.db.engine import session_scope
    from lab.db.models import Payment

    engine = _database(_root(root), url)
    with session_scope(engine) as session:
        rows = session.execute(select(Payment).order_by(Payment.id)).scalars().all()
        if not rows:
            typer.echo("no payments yet")
            return
        typer.secho(f"{'id':<6}{'organisation':<24}{'owner':<32}{'cents':<8}{'seats':<7}status",
                    bold=True)
        for r in rows:
            typer.echo(f"{r.id:<6}{r.organisation_slug:<24}{r.owner_email:<32}"
                       f"{r.amount_cents:<8}{r.seat_limit:<7}{r.status}")


@tenant.command("list")
def tenant_list(
    root: str = RootOpt,
    url: str = typer.Option(None, "--url"),
) -> None:
    """Every organisation, its workspaces, and who is in them."""
    from sqlalchemy import func, select

    from lab.db.engine import session_scope
    from lab.db.models import Organisation, Workspace, WorkspaceMember

    base = _root(root)
    engine = _database(base, url)
    with session_scope(engine) as session:
        rows = session.execute(
            select(
                Organisation.slug, Workspace.slug, func.count(WorkspaceMember.id)
            )
            .join(Workspace, Workspace.organisation_id == Organisation.id, isouter=True)
            .join(
                WorkspaceMember,
                WorkspaceMember.workspace_id == Workspace.id,
                isouter=True,
            )
            .group_by(Organisation.slug, Workspace.slug)
            .order_by(Organisation.slug, Workspace.slug)
        ).all()

    if not rows:
        typer.echo("no organisations yet")
        return
    typer.secho(f"{'organisation':<24}{'workspace':<32}members", bold=True)
    for org_slug, workspace_slug, members in rows:
        typer.echo(f"{org_slug:<24}{workspace_slug or '(none)':<32}{members}")


def _shell_user() -> str:
    """Who is at the terminal, as far as the terminal can say.

    Not an identity claim — a CLI has no session to check. It is recorded so the
    change log says something rather than nothing, and `--by` is there for when
    somebody wants it to say the right thing.
    """
    import getpass

    try:
        return getpass.getuser()
    except Exception:  # pragma: no cover - depends on the environment
        return "unknown"


@db.command("owner")
def db_owner(
    email: str = typer.Argument(..., help="The address that signs in, via Google."),
    name: str = typer.Option(None, "--name"),
    root: str = RootOpt,
    url: str = typer.Option(None, "--url"),
) -> None:
    """Make this address the owner of every workspace in the installation.

    The bootstrap: somebody has to be the owner before anybody can be invited,
    and the first account cannot invite itself. Takes an address rather than a
    password because the account signs in through Google — there is no password
    to set, and nothing here asks for one.

    Idempotent. Running it twice is running it once, which is what makes it safe
    to put in a deploy script.
    """
    from datetime import UTC, datetime

    from sqlalchemy import select

    from lab.db.engine import session_scope
    from lab.db.models import OWNER, AccountIdentity, AppUser, Workspace, WorkspaceMember

    base = _root(root)
    engine = _database(base, url)
    address = email.strip().lower()
    now = datetime.now(UTC)

    with session_scope(engine) as session:
        user = session.execute(
            select(AppUser).filter_by(email=address)
        ).scalar_one_or_none()
        if user is None:
            user = AppUser(
                user_key=address.split("@")[0][:80],
                name=name or address.split("@")[0].title(),
                email=address,
                # No password and no `password_ref`: this account has neither,
                # and saying so beats a hash of empty string.
                auth_provider="google",
                # Google verified the address; asking the owner to confirm an
                # address Google already confirmed is ceremony.
                email_confirmed_at=now,
            )
            session.add(user)
            session.flush()
            created = True
        else:
            created = False
        user.role = OWNER
        user.updated_at = now

        # The door the account is actually opened with, which is separate from
        # how it was created. Without this row, "sign in with Google" has
        # nothing to match on.
        identity = session.execute(
            select(AccountIdentity).filter_by(provider="google", email=address)
        ).scalar_one_or_none()
        if identity is None:
            session.add(AccountIdentity(
                user_id=user.id, provider="google", email=address
            ))

        workspaces = list(session.execute(select(Workspace)).scalars())
        for workspace in workspaces:
            membership = session.execute(
                select(WorkspaceMember)
                .filter_by(workspace_id=workspace.id, user_id=user.id)
            ).scalar_one_or_none()
            if membership is None:
                session.add(WorkspaceMember(
                    workspace_id=workspace.id, user_id=user.id, role=OWNER
                ))
            else:
                membership.role = OWNER

        typer.secho(
            f"{address} is {'now' if created else 'still'} the owner", bold=True
        )
        typer.echo("  signs in  through Google, with no password to store")
        # The lockout this command can cause, said at the moment it is caused.
        # The account has no password, and the local-operator door closes the
        # instant any account exists -- so on a deployment with no Google
        # configured, this creates the only account and no way to use it.
        if not os.environ.get("LAB_GOOGLE_CLIENT_ID"):
            typer.secho(
                "  WARNING: Google sign-in is not configured in this environment "
                "(LAB_GOOGLE_CLIENT_ID is unset), and this account has no password. "
                "Nobody can sign in: creating any account also closes the local "
                "operator door. Configure Google and restart, or give this address a "
                "password with `bench db account "
                f"{address} --password '...' --role owner`.",
                fg=typer.colors.RED,
            )
        typer.echo(f"  owner of  {len(workspaces)} workspace(s)")
        if not workspaces:
            typer.secho(
                "  ! no workspaces yet — run `bench db sync` and then this again",
                fg=typer.colors.YELLOW,
            )


@db.command("example-plan")
def example_plan(
    root: str = RootOpt,
    project_name: str = typer.Option("Civil lawsuits (example)", "--project"),
) -> None:
    """Seed the CasePortal example of Proposal 0017 §4: a search that feeds a detail.

    Creates a project, two saved requests and one ingestion plan in the local
    workspace -- the "first API feeds the second" chain, with the endpoints
    named exactly as ``corpus/case_portal/`` imports them. It is an example of
    the plan's shape, not a run: nothing is sent.

    The API itself is not created here. If ``case_portal`` is not in this
    workspace yet, the references dangle -- a state the project screen renders
    -- until it is added through Add API from
    https://api.cnscaseportal.com/swagger/Public/swagger.json.
    """
    from lab.db.records import Records
    from lab.projects import ingestion
    from lab.projects import registry as projects_mod

    base = _root(root)
    records = Records.local(base)
    try:
        project = projects_mod.create_project(records, project_name)
    except projects_mod.ProjectError as exc:
        # A project refuses a duplicate id where a sync suffixes one. Said in
        # a sentence with the way out, rather than as a traceback.
        typer.secho(f"  {exc}", fg=typer.colors.RED)
        typer.echo("  already seeded? open #/p/... or pass --project with another name")
        raise typer.Exit(code=1) from exc
    if (base / "corpus" / "case_portal" / "api.yaml").exists():
        projects_mod.add_member(records, project.id, "case_portal")
    else:
        typer.secho(
            "  case_portal is not in this workspace: the plan's references will show as "
            "missing until it is added (Add API → From a document → "
            "https://api.cnscaseportal.com/swagger/Public/swagger.json)",
            fg=typer.colors.YELLOW,
        )

    plan = ingestion.seed_case_portal(records, project.id)
    search, detail = (plan.steps[0].runs, plan.steps[1].runs)
    typer.secho(f"project     {project.id}", bold=True)
    typer.echo(f"requests    {search}, {detail}")
    typer.echo(f"plan        {plan.id}  ({len(plan.steps)} steps, "
               f"{sum(len(s.bindings) for s in plan.steps)} binding)")
    typer.echo(f"open        #/p/{project.id}")
    # Found by resolving the example the first time: the search is a POST that
    # reads, and an API's policy refuses writes until a person permits them.
    typer.echo(
        "note        step 1 is a POST that reads. Forge API sends only read methods "
        "to a production API, so Resolve draws the whole pattern and says step 1 "
        "would not send — which is the panel doing its job before a request is spent"
    )


@db.command("staff-grant")
def db_staff_grant(
    email: str = typer.Argument(..., help="The platform employee."),
    workspace: str = typer.Option(..., "--workspace", help="Workspace slug."),
    reason: str = typer.Option(..., "--reason", help="Why. Recorded, and required."),
    days: int = typer.Option(7, "--days", help="How long. There is no forever."),
    root: str = RootOpt,
    url: str = typer.Option(None, "--url"),
) -> None:
    """Let one platform employee read one customer workspace, until a date.

    The single exception to the rule everything else enforces, so it is a row
    rather than a role: who, which workspace, until when, why, and who allowed
    it. **It grants no database privilege and does not weaken row-level
    security** — it decides which workspace a session may be scoped to, and the
    policy still runs on every row.
    """
    from datetime import UTC, datetime, timedelta

    from sqlalchemy import select

    from lab.db.engine import session_scope
    from lab.db.models import SUPPORT, AppUser, StaffGrant, Workspace

    base = _root(root)
    engine = _database(base, url)
    address = email.strip().lower()

    with session_scope(engine) as session:
        user = session.execute(
            select(AppUser).filter_by(email=address)
        ).scalar_one_or_none()
        if user is None:
            typer.secho(f"no account for {address}", fg=typer.colors.RED)
            raise typer.Exit(1)
        target = session.execute(
            select(Workspace).filter_by(slug=workspace)
        ).scalar_one_or_none()
        if target is None:
            typer.secho(f"no workspace {workspace!r}", fg=typer.colors.RED)
            raise typer.Exit(1)

        # A platform role is what makes somebody *eligible* for a grant. On its
        # own it grants nothing, which is why it is set here rather than being
        # the thing that opens the door. `support` and not `admin`: granting
        # somebody access is not the same as making them able to grant it.
        if user.platform_role is None:
            user.platform_role = SUPPORT
        expires = datetime.now(UTC) + timedelta(days=days)
        session.add(StaffGrant(
            user_id=user.id, workspace_id=target.id, level="read",
            reason=reason, expires_at=expires,
        ))

    typer.secho(f"{address} may read {workspace}", bold=True)
    typer.echo(f"  until   {expires.isoformat(timespec='seconds')}")
    typer.echo(f"  reason  {reason}")
    typer.echo("  level   read. Not executing, not editing, not secrets.")


@db.command("prune")
def db_prune(
    older_than: int = typer.Option(
        365, "--older-than", help="Days. Twelve months is the policy; see the docstring."
    ),
    apply: bool = typer.Option(False, "--apply", help="Delete. Without it, this only counts."),
    root: str = RootOpt,
    url: str = typer.Option(None, "--url", help="Overrides LAB_DATABASE_URL."),
) -> None:
    """The telemetry retention policy: twelve months of raw input, then only the counts.

    `input_field` records what somebody typed into a form — kept verbatim where
    it is vocabulary, hashed where it is free text, refused where it is a
    credential — and a year of it is a competitive-intelligence file about one
    customer's engineering work. Proposal 0005 weighed forever, twelve months
    and ninety days; this is the middle one, decided 2026-09-06. The
    `input_event` rows stay — surface, action, outcome, duration and when,
    which answer "how often" and "how many attempts" without a single value —
    and only the fields of events older than the cutoff go.

    Counts by default; `--apply` deletes. One transaction per workspace, with
    the workspace set, so this runs under row-level security as the operator
    role rather than needing one that bypasses it. A scheduler will call this
    once there is one; until then an operator does, and the count is what they
    read first.
    """
    from datetime import UTC, datetime, timedelta

    from sqlalchemy import delete, func, select

    from lab.db.engine import session_scope
    from lab.db.models import InputEvent, InputField, Workspace

    base = _root(root)
    engine = _database(base, url)
    cutoff = datetime.now(UTC) - timedelta(days=older_than)
    typer.secho(
        f"input fields of events before {cutoff:%Y-%m-%d} ({older_than} days ago)", bold=True
    )

    with session_scope(engine) as session:
        workspaces = session.execute(select(Workspace.id, Workspace.slug)).all()

    total_fields = total_events = 0
    for workspace_id, slug in workspaces:
        with session_scope(engine, workspace_id) as session:
            stale = select(InputEvent.id).where(
                InputEvent.workspace_id == workspace_id, InputEvent.at < cutoff
            )
            fields = session.execute(
                select(func.count())
                .select_from(InputField)
                .where(InputField.event_id.in_(stale))
            ).scalar_one()
            events = session.execute(
                select(func.count()).select_from(stale.subquery())
            ).scalar_one()
            if fields and apply:
                session.execute(delete(InputField).where(InputField.event_id.in_(stale)))
        if fields:
            typer.echo(f"  {slug:<24} {fields:>6} field(s) across {events} event(s)")
        total_fields += fields
        total_events += events

    verb = "deleted" if apply else "would go"
    typer.echo(
        f"  {'total':<24} {total_fields:>6} field(s) {verb}; the {total_events} event(s) stay"
    )
    if total_fields and not apply:
        typer.echo("  nothing was deleted. Run again with --apply to do it.")


@db.command("stats")
def db_stats(
    root: str = RootOpt,
    url: str = typer.Option(None, "--url"),
) -> None:
    """What the mirror holds, and the two questions it exists to answer.

    The one operator question that legitimately spans tenants, which is why it
    is the one command that has to walk the workspaces rather than ask once.
    """
    from collections import Counter

    from sqlalchemy import func, select

    from lab.db.engine import session_scope
    from lab.db.models import Api, Endpoint, InputEvent, Run, Workspace

    engine = _database(_root(root), url)

    # `endpoint` carries no `workspace_id` and therefore no policy: it is visible
    # to an unscoped session and counting it once is right. `api`, `run` and
    # `input_event` are policy tables — an unscoped session sees none of them —
    # so those are summed across workspaces, with the `WHERE` written out rather
    # than left to the policy, so the numbers are the same on SQLite.
    with session_scope(engine) as session:
        def by(column):
            return session.execute(
                select(column, func.count()).group_by(column)
                .order_by(func.count().desc())
            ).all()

        protocols, pagination = by(Endpoint.protocol), by(Endpoint.pagination_style)
        workspaces = list(session.execute(select(Workspace.id)).scalars())

    auth: Counter = Counter()
    runs = events = 0
    for workspace_id in workspaces:
        with session_scope(engine, workspace_id) as session:
            rows = session.execute(
                select(Api.auth_mode, func.count())
                .where(Api.workspace_id == workspace_id).group_by(Api.auth_mode)
            ).all()
            for mode, count in rows:
                auth[mode] += count
            runs += session.execute(
                select(func.count()).select_from(Run)
                .where(Run.workspace_id == workspace_id)
            ).scalar_one()
            events += session.execute(
                select(func.count()).select_from(InputEvent)
                .where(InputEvent.workspace_id == workspace_id)
            ).scalar_one()

    typer.secho("protocols across every endpoint", bold=True)
    for protocol, count in protocols:
        typer.echo(f"  {protocol:<18} {count}")

    typer.secho("\nauthentication across every API", bold=True)
    for mode, count in auth.most_common():
        typer.echo(f"  {mode:<18} {count}")

    typer.secho("\npagination, where a definition declares one", bold=True)
    for style, count in pagination:
        label = style or "unknown — nobody has established it"
        typer.echo(f"  {label:<40} {count}")

    typer.echo(f"\n{runs} run(s) · {events} input event(s) recorded")


def main() -> None:  # pragma: no cover - console entry point
    app()


if __name__ == "__main__":  # pragma: no cover
    main()


# ---------------------------------------------------------------------------
# The Store
# ---------------------------------------------------------------------------

store_app = typer.Typer(
    help="The Store: the catalogs it offers, and who has taken what. The rows are the record."
)
app.add_typer(store_app, name="store")


def _store_engine(base: Path, url: str | None, *, seed: bool = True):
    """The Store's database, settled and seeded — the way the workbench reaches it.

    The file beside the workspace is a mirror and may be brought to head here;
    a database named by URL is an operator's and is left as `db upgrade` finds
    it, which `settle` refuses out loud when it is behind. ``seed=False`` is for
    the one command whose job is the seeding, so it can say what it did.
    """
    from lab.db.engine import database_url
    from lab.db.migrate import settle
    from lab.store import registry as store_mod

    engine = _database(base, url)
    settle(engine, url or database_url(base))
    if seed:
        store_mod.ensure_seeded(engine)
    return engine


@store_app.command("seed")
def store_seed(
    root: str = RootOpt,
    url: str = typer.Option(None, "--url", help="Overrides LAB_DATABASE_URL."),
    force: bool = typer.Option(
        False, "--force", help="Re-apply a catalog whose digest is already recorded."
    ),
) -> None:
    """Put the bundled catalogs into the Store. What the workbench does on first read.

    Idempotent: a catalog file whose digest is already recorded is skipped, so
    this is safe to run at every deploy. `--force` re-applies the file's word
    over rows somebody edited by hand.
    """
    from lab.store import registry as store_mod

    base = _root(root)
    engine = _store_engine(base, url, seed=False)
    reports = store_mod.seed_bundled(engine, force=force)
    if not reports:
        typer.secho("no bundled catalogs", fg=typer.colors.YELLOW)
        return
    for report in reports:
        typer.secho(report.catalog, bold=True)
        if report.skipped:
            typer.echo("  already seeded at this version; --force to re-apply")
            continue
        typer.echo(f"  created    {report.created}")
        typer.echo(f"  updated    {report.updated}")
        typer.echo(f"  unchanged  {report.unchanged}")
        typer.echo(f"  shipped documents read  {report.documents_read}")
        for error in report.errors:
            typer.secho(f"  ! {error}", fg=typer.colors.YELLOW)


@store_app.command("import")
def store_import(
    path: str = typer.Argument(..., help="A markdown catalog: the table the Store reads."),
    name: str = typer.Option(None, "--name", help="Catalog name; defaults to the file's stem."),
    root: str = RootOpt,
    url: str = typer.Option(None, "--url"),
) -> None:
    """Seed a catalog from a file somebody points at. Rows are matched on their key."""
    from lab.store import registry as store_mod
    from lab.store.catalog import CatalogError

    base = _root(root)
    engine = _database(base, url)
    try:
        report = store_mod.import_catalog(engine, Path(path), name=name)
    except CatalogError as exc:
        typer.secho(str(exc), fg=typer.colors.RED)
        raise typer.Exit(1) from exc
    typer.secho(report.catalog, bold=True)
    typer.echo(f"  created    {report.created}")
    typer.echo(f"  updated    {report.updated}")
    typer.echo(f"  unchanged  {report.unchanged}")
    for error in report.errors:
        typer.secho(f"  ! {error}", fg=typer.colors.YELLOW)


@store_app.command("list")
def store_list(
    query: str = typer.Option("", "--q", help='e.g. "weather region:Europe in_use:no"'),
    region: str = typer.Option(None, "--region"),
    category: str = typer.Option(None, "--category"),
    kind: str = typer.Option(None, "--kind", help="catalog | corpus"),
    limit: int = typer.Option(50, "--limit"),
    root: str = RootOpt,
    url: str = typer.Option(None, "--url"),
) -> None:
    """Every listing the Store knows, with its state, and the interface's search.

    `--q "state:documented"` is the documents a pass read; `state:described`
    what only the catalog knows; `state:ready` what can be called.
    """
    from lab.workbench.service import Workbench, WorkbenchError

    base = _root(root)
    if url:
        _store_engine(base, url)
    try:
        result = Workbench(base).listings(
            None, query=query, filters={"region": region, "category": category, "kind": kind},
        )
    except WorkbenchError as exc:
        typer.secho(str(exc), fg=typer.colors.RED)
        raise typer.Exit(2) from exc
    typer.secho(f"{result['matched']} of {result['total']} listing(s)", bold=True)
    for row in result["rows"][:limit]:
        where = " · ".join(p for p in (row.get("region"), row.get("category")) if p)
        state = row.get("state") or ("offered" if row.get("published") else "withdrawn")
        count = row.get("operation_count") or row.get("endpoint_count")
        typer.echo(
            f"  {row['key']:<44} {row['kind']:<8} {state:<11} "
            f"{(str(count) + ' op') if count else '':<8} {where}"
        )
    if result["matched"] > limit:
        typer.echo(f"  … {result['matched'] - limit} more; --limit to see them")


@store_app.command("stats")
def store_stats(
    root: str = RootOpt,
    url: str = typer.Option(None, "--url"),
) -> None:
    """What the Store holds, and how much of it people have taken."""
    from lab.store import registry as store_mod

    base = _root(root)
    engine = _store_engine(base, url)
    report = store_mod.stats(engine)
    typer.secho("listings", bold=True)
    for row in report["listings"]:
        state = "offered" if row["published"] else "waiting"
        typer.echo(f"  {row['kind']:<8} {state:<8} {row['count']}")
    typer.secho("\nby region", bold=True)
    for row in report["regions"]:
        typer.echo(f"  {(row['region'] or 'unknown'):<18} {row['count']}")
    typer.echo(
        f"\n{report['held_listings']} listing(s) held by {report['holders']} holder(s), "
        f"{report['holdings']} holding(s) in all"
    )


@store_app.command("prepare")
def store_prepare(
    keys: list[str] = typer.Argument(None, help="Listing keys. None means every catalog entry."),
    named: bool = typer.Option(
        False, "--named",
        help="Only the entries that already name a document (from the catalog file, or an "
             "earlier pass): one fetch each, read into the Store. What a fresh or migrated "
             "database needs to reach `documented` for them.",
    ),
    workers: int = typer.Option(8, "--workers", help="Listings prepared at once."),
    timeout: float = typer.Option(
        10.0, "--timeout", help="Seconds to wait on each URL. A second pass over the "
        "hosts that answered nothing is the reason to raise it.",
    ),
    write_catalog: str = typer.Option(
        None, "--write-catalog",
        help="A catalog file to put what was found back into, so it ships; "
             "`bundled` means the ones this package carries.",
    ),
    root: str = RootOpt,
    url: str = typer.Option(None, "--url"),
) -> None:
    """Find each listing's OpenAPI document and read off what the catalog left as "Varies".

    Fetches documentation pages and well-known specification paths; calls no
    API. Writes the outcome on each row -- where the document is, or how many
    URLs were tried -- and fills authentication, protocol, pagination, formats,
    webhooks and streaming with their basis: `documented` from a document,
    `heuristic` from words on a page. Approving is a separate act, the owner's.
    """
    from lab.store import prepare as prepare_mod
    from lab.store.catalog import bundled_catalogs

    base = _root(root)
    engine = _store_engine(base, url)
    if named and not keys:
        from lab.store import registry as store_mod

        keys = [
            row["key"] for row in store_mod.listings(engine, published_only=False)
            if row["kind"] == "catalog" and row["spec_url"]
        ]
        if not keys:
            typer.secho("no entry names a document yet", fg=typer.colors.YELLOW)
            raise typer.Exit(0)

    counts: dict[str, int] = {}

    def progress(row: dict) -> None:
        status = row.get("preparation") or "unknown"
        counts[status] = counts.get(status, 0) + 1
        mark = {"found": "+", "not_found": "-", "error": "!"}.get(status, "?")
        note = (row.get("preparation_note") or "")[:90]
        typer.echo(f"  {mark} {row['key']:<44} {note}")

    results = prepare_mod.prepare_all(
        engine, keys=keys or None, workers=workers, progress=progress, timeout=timeout,
    )
    typer.secho(
        f"\n{len(results)} listing(s): "
        + ", ".join(f"{n} {status}" for status, n in sorted(counts.items())),
        bold=True,
    )
    if write_catalog:
        targets = bundled_catalogs() if write_catalog == "bundled" else [Path(write_catalog)]
        for path in targets:
            changed = prepare_mod.write_catalog(engine, path)
            typer.echo(f"  {path.name}: {changed} row(s) updated")


@store_app.command("review")
def store_review(
    query: str = typer.Option("", "--q", help='e.g. "standing:prepared region:Brazil"'),
    limit: int = typer.Option(50, "--limit"),
    root: str = RootOpt,
) -> None:
    """What is waiting on the owner: candidates, prepared or not, and submissions."""
    from lab.workbench.service import Workbench, WorkbenchError

    base = _root(root)
    try:
        result = Workbench(base).review(None, query=query)
    except WorkbenchError as exc:
        typer.secho(str(exc), fg=typer.colors.RED)
        raise typer.Exit(2) from exc
    typer.secho(f"{result['matched']} of {result['total']} waiting", bold=True)
    for row in result["rows"][:limit]:
        where = " · ".join(p for p in (row.get("region"), row.get("category")) if p)
        typer.echo(f"  {row['key']:<44} {row['standing']:<10} {where}")
        if row.get("preparation_note"):
            typer.echo(f"      {row['preparation_note'][:110]}")
    if result["matched"] > limit:
        typer.echo(f"  … {result['matched'] - limit} more; --limit to see them")


@store_app.command("approve")
def store_approve(
    keys: list[str] = typer.Argument(None, help="Listing keys, or corpus ids."),
    all_prepared: bool = typer.Option(
        False, "--all-prepared", help="Every catalog entry whose document was found."
    ),
    skip: list[str] = typer.Option(
        None, "--except", help="A key to leave in the queue; repeat for more.",
    ),
    note: str = typer.Option(None, "--note", help="Why. The listing keeps it."),
    base_url: str = typer.Option(
        None, "--base-url",
        help="Where requests go, for one key whose document declares no server (or a "
             "wrong one). Typed by you, never derived.",
    ),
    root: str = RootOpt,
) -> None:
    """Build the API from the document that was found, vouch for it, and offer it.

    The owner's act, from a shell: the hosts each document declares are approved
    by the person running this, the same way the review screen's button does.
    A document that declares no server is approved with `--base-url`, one key at
    a time.
    """
    from lab.workbench.service import Workbench, WorkbenchError

    base = _root(root)
    workbench = Workbench(base)
    wanted = list(keys or [])
    if all_prepared:
        # Off the shelf, not the queue: a documented listing needs nobody and
        # sits in the Store; approving it is still what builds it into files.
        shelf = workbench.store(None, filters={"state": "documented"})
        wanted.extend(row["key"] for row in shelf["listings"] if row["kind"] == "catalog")
    wanted = [key for key in wanted if key not in set(skip or [])]
    if not wanted:
        typer.secho("nothing to approve: name a key, or --all-prepared", fg=typer.colors.YELLOW)
        raise typer.Exit(1)
    if base_url and (all_prepared or len(dict.fromkeys(wanted)) != 1):
        typer.secho(
            "--base-url is one API's address: name exactly one key with it", fg=typer.colors.RED
        )
        raise typer.Exit(2)
    done = failed = 0
    for key in dict.fromkeys(wanted):
        try:
            row = workbench.approve_listing(key, None, note=note, base_url=base_url)
        except WorkbenchError as exc:
            failed += 1
            typer.secho(f"  ! {key}: {exc}", fg=typer.colors.YELLOW)
            continue
        done += 1
        typer.echo(f"  + {key:<44} {row.get('api_id')} · {row.get('endpoint_count')} endpoint(s)")
    typer.secho(f"\n{done} approved, {failed} refused", bold=True)


@store_app.command("build")
def store_build(
    key: str = typer.Argument(..., help="The listing key, as `bench store review` lists it."),
    base_url: str = typer.Option(
        ..., "--base-url",
        help="Where requests are sent. Typed, never derived from the catalog's website.",
    ),
    host: list[str] = typer.Option(
        None, "--host", help="An allowed host; repeat for more. Defaults to the base URL's.",
    ),
    endpoint: list[str] = typer.Option(
        None, "--endpoint", "-e",
        help='"GET /v1/things", one per flag. With one the API is on the shelf; '
             'without, it waits in the queue until it has one.',
    ),
    api_id: str = typer.Option(None, "--id", help="Corpus id. Defaults to one from the key."),
    name: str = typer.Option(None, "--name", help="Defaults to the listing's."),
    provider: str = typer.Option(None, "--provider"),
    auth: str = typer.Option(
        None, "--auth",
        help="none | api_key_header | api_key_query | bearer. Defaults to what the listing "
             "says, when this build can attach it.",
    ),
    header: str = typer.Option(None, "--header", help="The header an API key travels in."),
    query: str = typer.Option(None, "--query", help="The query parameter it travels in."),
    secret_ref: str = typer.Option(None, "--secret-ref", help="A reference, never a value."),
    note: str = typer.Option(None, "--note", help="Why. The listing keeps it."),
    root: str = RootOpt,
) -> None:
    """Build a catalog entry by hand -- base URL, hosts, first endpoints -- and vouch for it.

    The owner's act, from a shell: the hosts are approved by the person running
    this, the way `approve` approves the ones a document declares. Everything
    the queue knows about the entry is filled in; what it cannot know is typed.
    """
    from urllib.parse import urlsplit

    from lab.workbench.service import Workbench, WorkbenchError

    base = _root(root)
    hosts = list(host or [])
    if not hosts:
        found = urlsplit(base_url).hostname
        if not found:
            typer.secho(f"{base_url!r} has no host", fg=typer.colors.RED)
            raise typer.Exit(2)
        hosts = [found]
    endpoints = []
    for line in endpoint or []:
        parts = line.strip().split(None, 2)
        if len(parts) < 2:
            typer.secho(f'--endpoint takes "METHOD /path", not {line!r}', fg=typer.colors.RED)
            raise typer.Exit(2)
        endpoints.append({
            "method": parts[0], "path": parts[1],
            "summary": parts[2] if len(parts) > 2 else None,
        })
    config = {
        "api_id": api_id, "name": name, "provider": provider, "base_url": base_url,
        "allowed_hosts": hosts, "auth_mode": auth, "auth_header_name": header,
        "auth_query_param": query, "auth_secret_ref": secret_ref, "approved_hosts": True,
    }
    try:
        row = Workbench(base).build_listing(key, config, None, endpoints=endpoints, note=note)
    except WorkbenchError as exc:
        typer.secho(str(exc), fg=typer.colors.RED)
        raise typer.Exit(1) from exc
    created = row["created"]
    typer.secho(f"{row['name']} is built as {created['api_id']}", bold=True)
    for written in created["endpoints"]:
        typer.echo(f"  + {written['method']} {written['path']}  ({written['endpoint_id']})")
    if row.get("offered"):
        typer.echo("  on the shelf: vouched for, with endpoints to call")
    else:
        typer.echo(
            "  in the queue as 'needs endpoints': vouched for, nothing to call yet. "
            f"`bench scaffold {created['api_id']} GET /path` adds one."
        )
    for warning in created["warnings"]:
        typer.secho(f"  ! {warning}", fg=typer.colors.YELLOW)


@db.command("platform-admin")
def db_platform_admin(
    email: str = typer.Argument(..., help="The address of the account."),
    revoke: bool = typer.Option(False, "--revoke", help="Take the platform role away."),
    root: str = RootOpt,
    url: str = typer.Option(None, "--url"),
) -> None:
    """Name the application's owner: the one person who decides what the Store offers.

    A platform role, not a workspace one. It grants nothing inside any customer's
    workspace; what it grants is the review queue, and the estate the console
    shows. Idempotent, so a deploy script can run it every time.
    """
    from datetime import UTC, datetime

    from sqlalchemy import select

    from lab.db.engine import session_scope
    from lab.db.models import PLATFORM_ADMIN, AppUser

    base = _root(root)
    engine = _database(base, url)
    address = email.strip().lower()
    with session_scope(engine) as session:
        user = session.execute(select(AppUser).filter_by(email=address)).scalar_one_or_none()
        if user is None:
            typer.secho(
                f"no account here is {address!r}. Sign up first, or `bench db account`.",
                fg=typer.colors.RED,
            )
            raise typer.Exit(1)
        user.platform_role = None if revoke else PLATFORM_ADMIN
        user.updated_at = datetime.now(UTC)
    if revoke:
        typer.secho(f"{address} no longer works for the platform", bold=True)
    else:
        typer.secho(f"{address} is the application's owner", bold=True)
        typer.echo("  may      review the Store's queue, approve and decline listings")
        typer.echo("  may not  read any customer's workspace without a grant")
