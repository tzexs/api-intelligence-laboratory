"""Postman collection extraction (schema v2.x).

Discovery 01 section 18 rates Postman high for endpoint existence, methods,
parameters and business semantics, and low for pagination, timestamps and
incremental safety. Extracting it lets the corpus score that prediction instead
of assuming it.

Saved example responses are treated as ``SPECIFIED`` evidence, not
``OBSERVED``. They *were* real responses once, but not ours, at an unknown time,
against an unknown account -- Discovery 01 section 43 Risk 3 exactly. Recording
them as our own observations would launder someone else's stale context into
runtime authority.
"""

from __future__ import annotations

import json
from typing import Any

from lab.core.claims import Subject
from lab.core.context import ValidityContext
from lab.core.evidence import EvidenceKind
from lab.core.paths import ROOT, child, element
from lab.core.predicates import FieldType, Predicate
from lab.extract.base import Emitter, ExtractionResult
from lab.extract.responses import detect_type

EXTRACTOR = "postman"
EXTRACTOR_VERSION = "v0"


class PostmanCollection:
    def __init__(self, raw: dict[str, Any]) -> None:
        self.raw = raw

    @staticmethod
    def parse(data: bytes) -> PostmanCollection:
        raw = json.loads(data.decode("utf-8"))
        if not isinstance(raw, dict) or "item" not in raw:
            raise ValueError("not a Postman collection: no 'item' array")
        return PostmanCollection(raw)

    @property
    def name(self) -> str:
        info = self.raw.get("info") or {}
        return str(info.get("name", "unnamed collection"))


def _iter_items(
    items: list[Any], trail: tuple[str, ...] = ()
) -> list[tuple[tuple[str, ...], dict]]:
    """Flatten Postman's arbitrarily nested folder structure."""
    out: list[tuple[tuple[str, ...], dict]] = []
    for item in items or []:
        if not isinstance(item, dict):
            continue
        name = str(item.get("name", ""))
        if isinstance(item.get("item"), list):
            out.extend(_iter_items(item["item"], trail + (name,)))
        elif isinstance(item.get("request"), dict):
            out.append((trail + (name,), item))
    return out


def _url_path(url: Any) -> tuple[str, list[dict[str, Any]]]:
    """Return ``(path, query_params)`` from Postman's two URL encodings."""
    if isinstance(url, str):
        raw = url
        query: list[dict[str, Any]] = []
    elif isinstance(url, dict):
        segments = url.get("path")
        if isinstance(segments, list):
            raw = "/" + "/".join(str(s) for s in segments)
        else:
            raw = str(url.get("raw", ""))
        query = [q for q in (url.get("query") or []) if isinstance(q, dict)]
    else:
        return "", []

    if "://" in raw:
        raw = "/" + raw.split("://", 1)[1].split("/", 1)[-1]
    raw = raw.split("?", 1)[0]
    # Postman writes :param; OpenAPI and this laboratory write {param}.
    parts = [
        "{" + seg[1:] + "}" if seg.startswith(":") else seg for seg in raw.split("/")
    ]
    normalised = "/".join(parts)
    return normalised or "/", query


def _walk_example(value: Any, path: str, out: list[tuple[str, FieldType]], depth: int = 0) -> None:
    if depth > 12:
        return
    if path != ROOT:
        out.append((path, detect_type(value)))
    if isinstance(value, dict):
        for key, sub in value.items():
            _walk_example(sub, child(path, str(key)), out, depth + 1)
    elif isinstance(value, list):
        for item in value[:3]:
            _walk_example(item, element(path), out, depth + 1)


def extract(
    *,
    collection: PostmanCollection,
    api_id: str,
    artifact_id: str,
    context: ValidityContext,
    only_paths: list[str] | None = None,
) -> ExtractionResult:
    em = Emitter(
        api_id=api_id,
        context=context,
        extractor=EXTRACTOR,
        extractor_version=EXTRACTOR_VERSION,
        default_kind=EvidenceKind.SPECIFIED,
        artifact_id=artifact_id,
    )

    _extract_auth(em, collection)

    items = collection.raw.get("item")
    for index, (trail, item) in enumerate(_iter_items(items if isinstance(items, list) else [])):
        request = item.get("request") or {}
        method = str(request.get("method", "GET")).upper()
        path, query = _url_path(request.get("url"))
        if not path:
            em.skip(f"item {'/'.join(trail)!r}: URL could not be parsed")
            continue
        if only_paths is not None and path not in only_paths:
            continue

        pointer = f"#/item/{index}"
        em.emit(
            subject=Subject.operation(method, path),
            predicate=Predicate.OPERATION_EXISTS,
            value=True,
            pointer=pointer,
            note=f"Postman request {'/'.join(t for t in trail if t)!r}",
        )

        for q in query:
            name = str(q.get("key", ""))
            if not name or q.get("disabled") is True:
                continue
            em.emit(
                subject=Subject.parameter(method, path, name),
                predicate=Predicate.FILTER_SUPPORTED,
                value=True,
                pointer=f"{pointer}/request/url/query",
                note=f"query parameter present in saved request: {q.get('description') or ''}"[
                    :300
                ],
            )

        for r_index, example in enumerate(item.get("response") or []):
            if not isinstance(example, dict):
                continue
            body = example.get("body")
            if not isinstance(body, str) or not body.strip():
                continue
            try:
                parsed = json.loads(body)
            except json.JSONDecodeError:
                em.skip(f"{method} {path}: saved example {r_index} is not JSON")
                continue
            fields: list[tuple[str, FieldType]] = []
            _walk_example(parsed, ROOT, fields)
            for record_path, ftype in fields:
                subject = Subject.field(method, path, record_path)
                em.emit(
                    subject=subject,
                    predicate=Predicate.FIELD_EXISTS,
                    value=True,
                    pointer=f"{pointer}/response/{r_index}/body",
                    note=(
                        "present in a saved Postman example (captured elsewhere, at an "
                        "unknown time)"
                    ),
                )
                em.emit(
                    subject=subject,
                    predicate=Predicate.FIELD_TYPE,
                    value=ftype,
                    pointer=f"{pointer}/response/{r_index}/body",
                    note="type of the value in a saved Postman example",
                )

    return em.result


#: Where each Postman auth type puts the credential.
_AUTH_LOCATION: dict[str, str] = {
    "bearer": "header:Authorization",
    "basic": "header:Authorization",
    "oauth2": "header:Authorization",
    "apikey": "header:unspecified",
    "jwt": "header:Authorization",
}


def _extract_auth(em: Emitter, collection: PostmanCollection) -> None:
    """Collection-level auth. Per-request overrides are common but rarer."""
    auth = collection.raw.get("auth")
    if not isinstance(auth, dict):
        return
    auth_type = str(auth.get("type", "")).lower()
    if not auth_type:
        return
    subject = Subject.api(em.api_id)
    em.emit(
        subject=subject,
        predicate=Predicate.AUTH_SCHEME_REQUIRED,
        value=auth_type,
        pointer="#/auth",
        note=f"collection-level auth declared as {auth_type}",
    )

    location = _AUTH_LOCATION.get(auth_type)
    if auth_type == "apikey":
        # Postman stores apikey placement as a list of {key, value} entries.
        entries = {
            str(e.get("key")): e.get("value")
            for e in (auth.get("apikey") or [])
            if isinstance(e, dict)
        }
        where = str(entries.get("in", "header"))
        name = str(entries.get("key", "unspecified"))
        location = f"{where}:{name}"
    if location:
        em.emit(
            subject=subject,
            predicate=Predicate.AUTH_CREDENTIAL_LOCATION,
            value=location,
            pointer="#/auth",
            note="credential placement declared by the collection",
        )
