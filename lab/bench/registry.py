"""Loading a bench API: the existing corpus entry plus its endpoint surface.

The identity, base URL, host allowlist, auth mode and request budget of an API
are already declared in ``corpus/<api>/api.yaml`` and already validated by
``lab.acquire.registry``. The bench reads that file through the existing loader
rather than inventing a parallel description of the same API -- so an API cannot
be safe for one subsystem and unsafe for the other, and the write-method and
host checks apply here for free.

What the bench adds beside it:

    corpus/<api>/endpoints/*.yaml   the documented surface, one file per operation
    corpus/<api>/bench.yaml         optional defaults for calling it

Nothing in this module writes. Importing is ``lab.bench.importer``; editing is
the engineer's text editor.
"""

from __future__ import annotations

from dataclasses import dataclass
from fnmatch import fnmatch
from pathlib import Path
from typing import Any

import yaml

from lab.acquire.registry import ApiSpec, CorpusError, load_api, load_corpus
from lab.bench.model import (
    BenchConfig,
    Declared,
    EndpointDefinition,
    EndpointRuntime,
    Interpreted,
    Operation,
    Parameter,
    RequestBody,
    ResponseSpec,
    SourceRef,
    is_unknown,
)

ENDPOINTS_DIRNAME = "endpoints"
BENCH_CONFIG_FILENAME = "bench.yaml"


class BenchError(RuntimeError):
    pass


# ---------------------------------------------------------------------------
# Reading
# ---------------------------------------------------------------------------


def _interpreted(raw: Any) -> Interpreted:
    """Accept both the full form and a bare ``unknown``.

    Hand-written files should not have to spell out
    ``{value: unknown, basis: absent}`` for every behaviour nobody documented.
    """
    if raw is None or is_unknown(raw):
        return Interpreted.absent()
    if isinstance(raw, dict) and ("value" in raw or "basis" in raw):
        return Interpreted.model_validate(raw)
    # A bare value written by a human is an operator assertion, and is recorded
    # as one rather than being promoted to something a document said.
    return Interpreted(value=raw, basis="operator", note="written directly in the endpoint file")


def endpoint_from_dict(raw: dict[str, Any], *, api_id: str, path_hint: str) -> EndpointDefinition:
    try:
        operation = Operation.model_validate(raw["operation"])
    except KeyError as exc:
        raise BenchError(f"{path_hint}: missing required 'operation' block") from exc
    except Exception as exc:
        raise BenchError(f"{path_hint}: invalid 'operation' block: {exc}") from exc

    declared_raw = raw.get("declared") or {}
    if not isinstance(declared_raw, dict):
        raise BenchError(f"{path_hint}: 'declared' must be a mapping")
    declared = Declared(
        **{
            field: _interpreted(declared_raw.get(field))
            for field in Declared.model_fields
        }
    )

    body_raw = raw.get("body", "unknown")
    body = "unknown" if is_unknown(body_raw) else RequestBody.model_validate(body_raw)

    try:
        return EndpointDefinition(
            id=str(raw.get("id") or Path(path_hint).stem),
            api_id=api_id,
            source=SourceRef.model_validate(raw.get("source") or {}),
            operation=operation,
            parameters=tuple(Parameter.model_validate(p) for p in raw.get("parameters") or []),
            body=body,
            responses=tuple(ResponseSpec.model_validate(r) for r in raw.get("responses") or []),
            declared=declared,
            runtime=EndpointRuntime.model_validate(raw.get("runtime") or {}),
        )
    except Exception as exc:
        raise BenchError(f"{path_hint}: {exc}") from exc


def load_endpoint(path: Path, api_id: str) -> EndpointDefinition:
    raw = yaml.safe_load(path.read_text("utf-8"))
    if not isinstance(raw, dict):
        raise BenchError(f"{path}: did not parse to a mapping")
    return endpoint_from_dict(raw, api_id=api_id, path_hint=str(path))


def load_bench_config(api_dir: Path) -> BenchConfig:
    path = api_dir / BENCH_CONFIG_FILENAME
    if not path.exists():
        return BenchConfig()
    raw = yaml.safe_load(path.read_text("utf-8")) or {}
    if not isinstance(raw, dict):
        raise BenchError(f"{path}: did not parse to a mapping")
    try:
        return BenchConfig.model_validate(raw)
    except Exception as exc:
        raise BenchError(f"{path}: {exc}") from exc


# ---------------------------------------------------------------------------
# The loaded API
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class BenchApi:
    """One API's corpus entry, bench configuration and endpoint surface."""

    spec: ApiSpec
    config: BenchConfig
    endpoints: tuple[EndpointDefinition, ...]
    root: Path

    @property
    def id(self) -> str:
        return self.spec.id

    @property
    def dir(self) -> Path:
        return self.root / "corpus" / self.spec.id

    def endpoint(self, endpoint_id: str) -> EndpointDefinition:
        for e in self.endpoints:
            if e.id == endpoint_id:
                return e
        # A near-miss is far more often a typo than a missing endpoint, so say
        # so instead of just reporting the count.
        close = [e.id for e in self.endpoints if endpoint_id.lower() in e.id.lower()][:8]
        hint = f" Did you mean: {', '.join(close)}?" if close else ""
        raise BenchError(
            f"{self.id} has no endpoint {endpoint_id!r} "
            f"({len(self.endpoints)} defined).{hint}"
        )

    def is_disabled(self, endpoint: EndpointDefinition) -> bool:
        if not endpoint.runtime.enabled:
            return True
        return any(fnmatch(endpoint.id, pattern) for pattern in self.config.disabled)

    def runnable(self) -> list[EndpointDefinition]:
        return [e for e in self.endpoints if not self.is_disabled(e)]

    def search(self, needle: str | None) -> list[EndpointDefinition]:
        """Substring match across every name an endpoint answers to.

        ``operation_id`` is included because it is frequently the only name a
        team actually uses in conversation, and it is often nothing like the
        path -- Elexon's ``listThings``-style ids and its ``/balancing/...``
        paths share no substring at all.
        """
        if not needle:
            return list(self.endpoints)
        n = needle.lower()
        return [
            e
            for e in self.endpoints
            if n in e.id.lower()
            or n in e.operation.path.lower()
            or n in str(e.operation.operation_id).lower()
            or n in (e.operation.summary or "").lower()
            or any(n in t.lower() for t in e.operation.tags)
        ]


def load_bench_api(root: Path, api_id: str) -> BenchApi:
    api_dir = root / "corpus" / api_id
    config_path = api_dir / "api.yaml"
    if not config_path.exists():
        known = sorted(p.name for p in (root / "corpus").iterdir() if (p / "api.yaml").exists())
        raise BenchError(f"unknown API {api_id!r}; known: {', '.join(known) or 'none'}")
    try:
        spec = load_api(config_path)
    except CorpusError as exc:
        raise BenchError(str(exc)) from exc

    endpoints_dir = api_dir / ENDPOINTS_DIRNAME
    endpoints: list[EndpointDefinition] = []
    if endpoints_dir.exists():
        for path in sorted(endpoints_dir.glob("*.yaml")):
            endpoints.append(load_endpoint(path, api_id))

    seen: dict[str, str] = {}
    for e in endpoints:
        if e.id in seen:
            raise BenchError(f"{api_id}: duplicate endpoint id {e.id!r}")
        seen[e.id] = e.ref

    return BenchApi(
        spec=spec,
        config=load_bench_config(api_dir),
        endpoints=tuple(endpoints),
        root=root,
    )


def load_all(root: Path) -> dict[str, BenchApi]:
    """Every API in the corpus, with whatever endpoint surface it has."""
    return {
        api_id: load_bench_api(root, api_id)
        for api_id in sorted(load_corpus(root))
    }
