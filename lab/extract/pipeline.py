"""Static extraction pipeline: acquired artifacts -> claims.

Deterministic and idempotent. Running it twice over the same artifacts produces
byte-identical files, because artifact ids, evidence ids and claim ids are all
content-addressed and none of them involves a timestamp.
"""

from __future__ import annotations

from pathlib import Path

from lab.acquire.registry import ApiSpec
from lab.core.artifacts import ArtifactKind
from lab.core.store import KnowledgeStore
from lab.extract import openapi as openapi_extractor
from lab.extract import postman as postman_extractor
from lab.extract import statements as statements_extractor
from lab.extract.base import ExtractionResult


def extract_static(*, root: Path, spec: ApiSpec, store: KnowledgeStore) -> ExtractionResult:
    """Extract from every acquired artifact for one API."""
    combined = ExtractionResult()
    context = spec.validity_context()
    study_paths = list(spec.study_paths) or None

    for artifact in sorted(store.artifacts, key=lambda a: a.id):
        try:
            data = artifact.read(root)
        except FileNotFoundError:
            combined.skipped.append(
                f"{artifact.id}: stored bytes missing at {artifact.stored_path}"
            )
            continue

        match artifact.kind:
            case ArtifactKind.OPENAPI:
                try:
                    document = openapi_extractor.OpenAPIDocument.parse(data)
                except (ValueError, UnicodeDecodeError) as exc:
                    combined.skipped.append(
                        f"{artifact.id}: not a parseable OpenAPI document ({exc})"
                    )
                    continue
                combined.extend(
                    openapi_extractor.extract(
                        doc=document,
                        api_id=spec.id,
                        artifact_id=artifact.id,
                        context=context,
                        only_paths=study_paths,
                    )
                )
            case ArtifactKind.POSTMAN:
                try:
                    collection = postman_extractor.PostmanCollection.parse(data)
                except (ValueError, UnicodeDecodeError) as exc:
                    combined.skipped.append(f"{artifact.id}: not a Postman collection ({exc})")
                    continue
                combined.extend(
                    postman_extractor.extract(
                        collection=collection,
                        api_id=spec.id,
                        artifact_id=artifact.id,
                        context=context,
                        only_paths=study_paths,
                    )
                )
            case (
                ArtifactKind.DOCUMENTATION
                | ArtifactKind.CUSTOMER_STATEMENT
                | ArtifactKind.PROVIDER_STATEMENT
            ):
                # Only structured transcriptions are extractable. Raw HTML
                # documentation is stored for provenance and awaits the
                # interpretation layer mission section 9 assigns to AI.
                if not artifact.uri.endswith((".yaml", ".yml")):
                    combined.skipped.append(
                        f"{artifact.id}: prose documentation is preserved but not parsed; "
                        f"transcribe the relevant sentences into statements.yaml"
                    )
                    continue
                combined.extend(
                    statements_extractor.extract(
                        data=data,
                        api_id=spec.id,
                        artifact_id=artifact.id,
                        context=context,
                    )
                )
            case _:
                combined.skipped.append(f"{artifact.id}: no extractor for kind {artifact.kind}")

    combined.commit_to(store)
    return combined
