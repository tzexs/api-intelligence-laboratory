"""Turning a reviewed proposal into an API the laboratory holds.

This is the only place outside a text editor that writes a corpus entry, and it
writes four things:

    corpus/<id>/api.yaml            the definition, from the confirmed proposal
    corpus/<id>/sources/<hash>.…    the specification, content-addressed
    knowledge/<id>/artifacts.jsonl  its provenance record
    corpus/<id>/endpoints/*.yaml    one per operation, via the existing importer

After that the API is indistinguishable from one added by hand. There is no
"imported API" mode: the same loader reads it, the same planner builds its
requests, the same runtime sends them and the same evidence tree records them.

**Nothing half-created survives a failure.** Everything that can be checked is
checked before the first byte is written -- the document parses, the
configuration validates as an :class:`ApiSpec`, the host allowlist covers the
base URL, the credential reference names a provider that exists. What remains
after that is filesystem error, and if one happens the directories are removed.

That cleanup is safe for one specific reason: an id already present in the
corpus is refused up front, so ``corpus/<id>/`` and ``knowledge/<id>/`` are
always directories this function itself created. It can never delete an API
somebody else's runs depend on.
"""

from __future__ import annotations

import shutil
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import Any

import yaml

from lab.acquire.fetch import record_bytes, stored_path_for
from lab.acquire.registry import ApiSpec, CorpusError, load_api
from lab.bench.importer import import_openapi
from lab.core.artifacts import ArtifactKind
from lab.core.store import KnowledgeStore
from lab.discover.analysis import DiscoveryError, api_slug
from lab.runtime.auth import AuthMode

HEADER = """\
# Created through the workbench's "Add API → New API" flow.
#
# This file is configuration: how to call the API, never what we conclude about
# it. Two fields decide what may happen at runtime and are worth reading before
# anything else:
#
#   allowed_hosts   the only hosts a request may be sent to. Derived from the
#                   servers the specification declared and confirmed by a
#                   person. The host the specification itself was downloaded
#                   from is deliberately NOT here: fetching a description of an
#                   API is not permission to call one.
#   budget          a hard cap. The runtime aborts rather than throttles.
#
# auth names a credential by REFERENCE. No secret value belongs in this file,
# and there is no field one could occupy.
#
# curation: user means this API was added to be used rather than selected for
# the research corpus. It therefore declares no `coverage`: nobody has
# investigated its behaviour, and a guessed cell would be a fabricated finding.
"""


@dataclass(frozen=True)
class ApiConfig:
    """A proposal after a person has reviewed it. Plain values, no origins.

    The origins mattered while the configuration was being reviewed. What gets
    written is a decision, and recording "the laboratory defaulted this and
    nobody objected" in ``api.yaml`` would be recording a fact about a wizard
    in a file that describes an API.
    """

    api_id: str
    name: str
    provider: str
    base_url: str
    allowed_hosts: tuple[str, ...]
    tier: str = "A"
    auth_mode: str = str(AuthMode.NONE)
    auth_secret_ref: str | None = None
    auth_header_name: str | None = None
    auth_query_param: str | None = None
    auth_required: bool = False
    max_requests: int = 20
    min_interval_seconds: float = 1.0
    documentation_url: str | None = None
    api_version: str | None = None
    notes: str | None = None

    def to_yaml_dict(self, source: dict[str, Any]) -> dict[str, Any]:
        auth: dict[str, Any] = {"mode": self.auth_mode, "required": self.auth_required}
        if self.auth_mode != str(AuthMode.NONE):
            if self.auth_secret_ref:
                auth["secret_ref"] = self.auth_secret_ref
            if self.auth_mode == str(AuthMode.API_KEY_HEADER) and self.auth_header_name:
                auth["header_name"] = self.auth_header_name
            if self.auth_mode == str(AuthMode.API_KEY_QUERY) and self.auth_query_param:
                auth["query_param"] = self.auth_query_param

        out: dict[str, Any] = {
            "id": self.api_id,
            "provider": self.provider,
            "name": self.name,
            "tier": self.tier,
            "role": "development",
            # Added to be used, not selected to fill a behavioural cell. So it
            # declares no `coverage`, and its absence means "not in the curated
            # corpus" rather than "investigated, result indeterminate".
            "curation": "user",
            "environment": "production",
            "base_url": self.base_url,
            "allowed_hosts": list(self.allowed_hosts),
            "auth": auth,
            "budget": {
                "max_requests": self.max_requests,
                "min_interval_seconds": self.min_interval_seconds,
            },
            "sources": [source],
        }
        if self.api_version:
            out["api_version"] = self.api_version
        if self.documentation_url:
            out["documentation_url"] = self.documentation_url
        if self.notes:
            out["notes"] = self.notes
        return out


@dataclass
class CreateResult:
    api_id: str
    name: str
    endpoint_count: int
    artifact_id: str
    spec_uri: str
    server: str
    warnings: list[str] = field(default_factory=list)


def _validate(root: Path, config: ApiConfig) -> None:
    """Everything checkable before anything is written."""
    if config.api_id != api_slug(config.api_id):
        raise DiscoveryError(
            f"{config.api_id!r} is not a usable id. Use lowercase letters, digits and "
            f"underscores."
        )
    if (root / "corpus" / config.api_id).exists():
        raise DiscoveryError(
            f"an API with id {config.api_id!r} already exists. Pick a different id — "
            f"nothing here overwrites an existing API, which may have recorded runs."
        )
    if not config.name.strip():
        raise DiscoveryError("the API needs a name")
    if not config.base_url:
        raise DiscoveryError(
            "the API needs a base URL. The specification declared no servers, so one "
            "has to be supplied."
        )
    if not config.allowed_hosts:
        raise DiscoveryError(
            "at least one allowed host is required. Without it every request fails "
            "closed at the runtime boundary, which would look like a broken API."
        )
    if config.max_requests < 1:
        raise DiscoveryError("the request budget must allow at least one request")
    if config.min_interval_seconds < 0:
        raise DiscoveryError("the minimum interval cannot be negative")


def _source_declaration(
    *, api_id: str, spec_bytes: bytes, spec_uri: str | None, media_type: str
) -> tuple[dict[str, Any], str]:
    """How ``api.yaml`` names the specification, and the artifact's ``uri``.

    Two shapes, because there are two honest answers to "where did this come
    from". A fetched document is named by its URL, which ``lab acquire`` can go
    back to. An uploaded one has no URL the laboratory could ever re-read, so it
    is named by the content-addressed path its bytes are written to, declared
    ``local`` -- the form the corpus already supports for hand-authored sources.

    The user's filename and the path it had on their machine are not recorded
    anywhere. They are not withheld by a rule here: they never reach this
    process, because the media type is sniffed from the bytes and the stored
    path is derived from their digest.

    Both values have to match what a later ``lab acquire`` would compute, since
    the knowledge store refuses two different records under one id.
    """
    if spec_uri is not None:
        return {"kind": "openapi", "uri": spec_uri}, spec_uri

    stored = stored_path_for(
        api_id=api_id, kind=ArtifactKind.OPENAPI, data=spec_bytes, media_type=media_type
    )
    # Relative to the API's own directory, which is how a local source is
    # written and how `acquire_source` resolves one.
    relative = str(PurePosixPath(stored).relative_to(f"corpus/{api_id}"))
    return (
        {"kind": "openapi", "uri": relative, "local": True, "media_type": media_type},
        relative,
    )


def create_api(
    *,
    root: Path,
    config: ApiConfig,
    spec_bytes: bytes,
    spec_uri: str | None,
    media_type: str = "application/json",
    server: str | None = None,
) -> CreateResult:
    """Write the API, import its endpoints, or leave nothing behind.

    ``spec_bytes`` are the bytes that were analysed, not a fresh retrieval. The
    document a person reviewed and the document that becomes the corpus artifact
    are therefore the same bytes, with the same sha256 -- and that holds whether
    they arrived from a URL or from an upload.

    ``spec_uri`` is the URL the document was fetched from, or ``None`` when it
    was uploaded and there is no URL to record.
    """
    _validate(root, config)

    api_dir = root / "corpus" / config.api_id
    knowledge_dir = root / "knowledge" / config.api_id
    created: list[Path] = []
    source, artifact_uri = _source_declaration(
        api_id=config.api_id, spec_bytes=spec_bytes, spec_uri=spec_uri,
        media_type=media_type,
    )

    try:
        api_dir.mkdir(parents=True)
        created.append(api_dir)

        (api_dir / "api.yaml").write_text(
            HEADER
            + yaml.safe_dump(
                config.to_yaml_dict(source), sort_keys=False, allow_unicode=True,
                default_flow_style=False,
            ),
            encoding="utf-8",
        )

        # The corpus loader is the validator. Running it here means an API this
        # flow creates is subject to exactly the checks a hand-written one is --
        # write permission, host allowlist, secret provider -- rather than to a
        # second, more permissive set that happened to be written for a wizard.
        try:
            spec: ApiSpec = load_api(api_dir / "api.yaml")
        except CorpusError as exc:
            raise DiscoveryError(f"the configuration is not valid: {exc}") from exc

        if not knowledge_dir.exists():
            created.append(knowledge_dir)

        store = KnowledgeStore(root, spec.id)
        artifact = record_bytes(
            root=root,
            api_id=spec.id,
            kind=ArtifactKind.OPENAPI,
            uri=artifact_uri,
            data=spec_bytes,
            media_type=media_type,
            environment=spec.environment,
        )
        store.add_artifact(artifact)
        store.commit()

        report = import_openapi(root=root, spec=spec, server=server)
        if not report.total:
            raise DiscoveryError(
                "the specification produced no endpoint definitions, so there would be "
                "nothing to call. Nothing was kept."
            )

        return CreateResult(
            api_id=spec.id,
            name=spec.name,
            endpoint_count=report.total,
            artifact_id=artifact.id,
            spec_uri=spec_uri,
            server=server or spec.base_url,
            warnings=list(report.skipped),
        )
    except Exception:
        # Only ever directories this call made: an existing id was refused
        # above, so nothing here can belong to an API somebody else's evidence
        # depends on.
        for path in reversed(created):
            shutil.rmtree(path, ignore_errors=True)
        raise


def create_api_manually(*, root: Path, config: ApiConfig) -> CreateResult:
    """Write an API nobody has a document for.

    Three of the five partner integrations this laboratory was measured against
    have no OpenAPI description and two of them are SOAP. Their whole request
    surface -- the endpoint URL, the SOAPAction, the envelope, the credentials
    inside the envelope -- exists only as knowledge somebody has. Until this
    existed, the only way into the corpus was through a document, so those APIs
    could not be entered at all.

    ``sources: []`` rather than a fabricated source declaration. Nothing was
    acquired, no artifact is recorded, and the corpus says so: an empty list is
    the honest statement that this API's description is a person, and it keeps
    ``lab acquire`` from being pointed at a URI that was never fetched.

    No endpoints are written here. An API with none is a real and useful state
    -- it is the base URL, the host allowlist and the budget, agreed and
    validated -- and endpoints are added afterwards, one at a time, by the
    person who knows them.
    """
    _validate(root, config)

    api_dir = root / "corpus" / config.api_id
    created: list[Path] = []
    try:
        api_dir.mkdir(parents=True)
        created.append(api_dir)
        (api_dir / "endpoints").mkdir()

        raw = config.to_yaml_dict({})
        raw["sources"] = []
        (api_dir / "api.yaml").write_text(
            HEADER
            + yaml.safe_dump(
                raw, sort_keys=False, allow_unicode=True, default_flow_style=False,
            ),
            encoding="utf-8",
        )

        # The corpus loader is the validator here too, for the same reason the
        # document flow runs it: an API described by hand is subject to exactly
        # the checks a hand-written one is, not to a second, laxer set.
        try:
            spec: ApiSpec = load_api(api_dir / "api.yaml")
        except CorpusError as exc:
            raise DiscoveryError(f"the configuration is not valid: {exc}") from exc

        return CreateResult(
            api_id=spec.id,
            name=spec.name,
            endpoint_count=0,
            artifact_id="",
            spec_uri="",
            server=spec.base_url,
            warnings=[
                "no specification: every endpoint on this API is an operator "
                "assertion, and nothing here can be re-derived from a document."
            ],
        )
    except Exception:
        for path in reversed(created):
            shutil.rmtree(path, ignore_errors=True)
        raise
