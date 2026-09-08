"""Specification to endpoint definitions: transcribe, label guesses, keep edits.

The property that matters most here is the one that is easy to lose: a fact the
document did not state must come out as ``unknown``, and a fact this module
worked out for itself must come out labelled ``heuristic``. A definition file in
which a guess is indistinguishable from a transcription would put the guess
underneath every conclusion drawn from it.
"""

from __future__ import annotations

import json
from pathlib import Path

import yaml

from lab.acquire.registry import load_api
from lab.bench.importer import build_definitions, import_openapi
from lab.bench.model import is_unknown
from lab.bench.registry import load_bench_api, load_endpoint
from lab.bench.serialize import dump_endpoint
from lab.core.store import KnowledgeStore
from lab.extract.openapi import OpenAPIDocument
from tests.conftest import make_artifact

SPEC = {
    "openapi": "3.0.0",
    "info": {"title": "Demo", "version": "1.0"},
    "servers": [{"url": "https://api.demo.invalid/v1"}],
    "components": {
        "securitySchemes": {"key": {"type": "apiKey", "in": "query", "name": "apikey"}}
    },
    "paths": {
        "/things": {
            "get": {
                "summary": "List things",
                "operationId": "listThings",
                "security": [{"key": []}],
                "parameters": [
                    {
                        "name": "page",
                        "in": "query",
                        "schema": {"type": "integer", "default": 1},
                    },
                    {"name": "pageSize", "in": "query", "schema": {"type": "integer"}},
                    {
                        "name": "from",
                        "in": "query",
                        "required": True,
                        "schema": {"type": "string", "format": "date-time"},
                    },
                    {"name": "sort", "in": "query", "schema": {"type": "string"}},
                ],
                "responses": {
                    "200": {
                        "description": "ok",
                        "content": {
                            "application/json": {
                                "schema": {
                                    "type": "object",
                                    "properties": {
                                        "items": {
                                            "type": "array",
                                            "items": {
                                                "type": "object",
                                                "properties": {
                                                    "id": {"type": "integer"},
                                                    "updated_at": {
                                                        "type": "string",
                                                        "format": "date-time",
                                                    },
                                                },
                                            },
                                        }
                                    },
                                }
                            }
                        },
                    },
                    "404": {"description": "not found"},
                },
            },
            "post": {"summary": "Create", "responses": {"201": {"description": "made"}}},
        },
        "/things/{id}": {
            "get": {
                "parameters": [
                    {"name": "id", "in": "path", "required": True, "schema": {"type": "string"}}
                ],
                "responses": {"200": {"description": "ok"}},
            }
        },
    },
}

API_YAML = {
    "id": "demo",
    "provider": "Demo",
    "name": "Demo API",
    "tier": "A",
    "base_url": "https://api.demo.invalid",
    "allowed_hosts": ["api.demo.invalid"],
    "auth": {"mode": "none", "required": False},
}


def _corpus(root: Path) -> Path:
    target = root / "corpus" / "demo"
    target.mkdir(parents=True, exist_ok=True)
    (target / "api.yaml").write_text(yaml.safe_dump(API_YAML), encoding="utf-8")
    return target


def _seed(root: Path) -> None:
    """An acquired, hashed artifact, exactly as ``lab acquire`` leaves one."""
    _corpus(root)
    artifact = make_artifact(root, "demo", json.dumps(SPEC).encode())
    store = KnowledgeStore(root, "demo")
    store.add_artifact(artifact)
    store.commit()


def _definitions(root: Path):
    spec = load_api(root / "corpus" / "demo" / "api.yaml")
    doc = OpenAPIDocument.parse(json.dumps(SPEC).encode())
    return {d.id: d for d in build_definitions(doc=doc, spec=spec, artifact=None)}


# ---------------------------------------------------------------------------
# Transcription
# ---------------------------------------------------------------------------


def test_every_operation_is_imported_including_the_ones_we_cannot_call(root: Path):
    _corpus(root)
    defs = _definitions(root)
    assert set(defs) == {"get__things", "post__things", "get__things_id"}


def test_the_server_comes_from_the_document(root: Path):
    _corpus(root)
    assert _definitions(root)["get__things"].operation.server == "https://api.demo.invalid/v1"


def test_a_parameter_the_document_is_silent_about_is_unknown_not_false(root: Path):
    _corpus(root)
    page = _definitions(root)["get__things"].parameter("page")
    # The document does not say whether `page` is required.
    assert page.required == "unknown"
    assert not page.is_required
    assert is_unknown(page.required)
    # But it does say what `from` is.
    assert _definitions(root)["get__things"].parameter("from").required is True


def test_declared_defaults_are_transcribed(root: Path):
    _corpus(root)
    assert _definitions(root)["get__things"].parameter("page").default == 1
    assert is_unknown(_definitions(root)["get__things"].parameter("pageSize").default)


def test_response_schema_paths_use_the_shared_notation(root: Path):
    _corpus(root)
    paths = _definitions(root)["get__things"].documented_field_paths()
    assert "$.items" in paths
    assert "$.items[].id" in paths
    assert "$.items[].updated_at" in paths


def test_error_statuses_are_transcribed(root: Path):
    _corpus(root)
    declared = _definitions(root)["get__things"].declared.error_statuses
    assert declared.value == ["404"]
    assert declared.basis == "spec"


# ---------------------------------------------------------------------------
# Interpretation, labelled
# ---------------------------------------------------------------------------


def test_a_paging_nomination_is_labelled_a_guess_and_says_why(root: Path):
    _corpus(root)
    pagination = _definitions(root)["get__things"].declared.pagination
    assert pagination.value == "page_number"
    assert pagination.basis == "heuristic"
    assert "parameter name" in pagination.note
    assert pagination.pointer


def test_a_declared_date_format_is_spec_not_heuristic(root: Path):
    _corpus(root)
    dates = _definitions(root)["get__things"].declared.date_params
    assert dates.value == ["from"]
    assert dates.basis == "spec"


def test_a_security_requirement_is_transcribed_with_its_scheme(root: Path):
    _corpus(root)
    auth = _definitions(root)["get__things"].declared.authentication
    assert auth.basis == "spec"
    assert auth.value["key"]["type"] == "apiKey"


def test_nothing_is_claimed_when_nothing_is_declared(root: Path):
    _corpus(root)
    declared = _definitions(root)["get__things_id"].declared
    assert not declared.pagination.known
    assert not declared.ordering.known
    assert not declared.date_params.known
    # An absent value still explains itself.
    assert declared.pagination.note


def test_the_response_shape_records_only_the_top_level(root: Path):
    """Where the records are is not decided from a schema."""
    _corpus(root)
    shape = _definitions(root)["get__things"].declared.response_shape
    assert shape.value == "object_at_root"
    assert "where the records are is not decided here" in shape.note


# ---------------------------------------------------------------------------
# Round trip and re-import
# ---------------------------------------------------------------------------


def test_a_definition_round_trips_through_yaml(root: Path):
    _corpus(root)
    original = _definitions(root)["get__things"]
    path = root / "rt.yaml"
    path.write_text(dump_endpoint(original), encoding="utf-8")
    reloaded = load_endpoint(path, "demo")

    assert reloaded.operation == original.operation
    assert reloaded.parameters == original.parameters
    assert reloaded.declared.pagination == original.declared.pagination
    assert reloaded.documented_field_paths() == original.documented_field_paths()


def test_import_is_idempotent(root: Path):
    _seed(root)
    spec = load_api(root / "corpus" / "demo" / "api.yaml")

    first = import_openapi(root=root, spec=spec)
    assert len(first.written) == 3
    second = import_openapi(root=root, spec=spec)
    assert second.written == []
    assert len(second.unchanged) == 3


def test_re_import_preserves_the_operator_block(root: Path):
    _seed(root)
    spec = load_api(root / "corpus" / "demo" / "api.yaml")
    import_openapi(root=root, spec=spec)

    path = root / "corpus" / "demo" / "endpoints" / "get__things.yaml"
    raw = yaml.safe_load(path.read_text("utf-8"))
    raw["runtime"]["parameters"] = {"from": "2026-01-01", "page": None}
    raw["runtime"]["notes"] = "page is dropped because sending it 400s"
    path.write_text(yaml.safe_dump(raw), encoding="utf-8")

    report = import_openapi(root=root, spec=spec)
    assert "get__things" in report.preserved_runtime

    reloaded = load_endpoint(path, "demo")
    assert reloaded.runtime.parameters == {"from": "2026-01-01", "page": None}
    assert reloaded.runtime.notes == "page is dropped because sending it 400s"


def test_import_refuses_an_artifact_whose_bytes_changed(root: Path):
    _seed(root)
    spec = load_api(root / "corpus" / "demo" / "api.yaml")
    (root / "corpus" / "demo" / "sources" / "openapi-test.json").write_text("tampered")

    try:
        import_openapi(root=root, spec=spec)
    except ValueError as exc:
        assert "sha256" in str(exc)
    else:  # pragma: no cover
        raise AssertionError("a tampered artifact must not silently produce definitions")


def test_the_bench_reads_the_definitions_it_wrote(root: Path):
    _seed(root)
    spec = load_api(root / "corpus" / "demo" / "api.yaml")
    import_openapi(root=root, spec=spec)

    api = load_bench_api(root, "demo")
    assert len(api.endpoints) == 3
    assert api.endpoint("get__things").ref == "GET /things"
    assert [e.id for e in api.search("things_id")] == ["get__things_id"]


def test_a_disabled_glob_removes_an_endpoint_from_batch_runs(root: Path):
    _seed(root)
    spec = load_api(root / "corpus" / "demo" / "api.yaml")
    import_openapi(root=root, spec=spec)
    (root / "corpus" / "demo" / "bench.yaml").write_text(
        yaml.safe_dump({"disabled": ["post__*"]}), encoding="utf-8"
    )

    api = load_bench_api(root, "demo")
    assert len(api.endpoints) == 3
    assert "post__things" not in [e.id for e in api.runnable()]


# ---------------------------------------------------------------------------
# A schema that contains itself
# ---------------------------------------------------------------------------

#: The shape every chat API has: a message whose reply is a message. Two
#: mutually recursive types as well, because one self-reference is the easy
#: case and a cycle through a second type is the one a naive guard misses.
RECURSIVE_SPEC = {
    "openapi": "3.0.0",
    "info": {"title": "Recursive", "version": "1.0"},
    "servers": [{"url": "https://api.recursive.invalid/v1"}],
    "components": {
        "schemas": {
            "Message": {
                "type": "object",
                "properties": {
                    "id": {"type": "integer"},
                    "text": {"type": "string"},
                    "reply_to": {"$ref": "#/components/schemas/Message"},
                    "author": {"$ref": "#/components/schemas/User"},
                    "forwards": {
                        "type": "array",
                        "items": {"$ref": "#/components/schemas/Message"},
                    },
                },
            },
            "User": {
                "type": "object",
                "properties": {
                    "name": {"type": "string"},
                    "last_message": {"$ref": "#/components/schemas/Message"},
                },
            },
        }
    },
    "paths": {
        "/messages": {
            "get": {
                "operationId": "getMessage",
                "responses": {
                    "200": {
                        "description": "one message",
                        "content": {
                            "application/json": {
                                "schema": {"$ref": "#/components/schemas/Message"}
                            }
                        },
                    }
                },
            }
        }
    },
}


def test_a_schema_that_contains_itself_is_imported_and_does_not_run_away(root: Path):
    """The guard is a cycle guard, not a depth cap, and the difference is real.

    A depth cap terminates but does not bound the work: every level multiplies
    by the number of properties, so a self-referential object with five fields
    is millions of paths twelve levels down. Bundling Telegram's document --
    where a `Message` carries a `reply_to_message` that is a `Message` -- turned
    a seed into something that outlived every timeout in the project.

    So this asserts the two things that were both wrong: it finishes, and it
    finishes with the fields the document actually declares.
    """
    import time

    from lab.acquire.registry import load_api

    _corpus(root)
    spec = load_api(root / "corpus" / "demo" / "api.yaml")
    doc = OpenAPIDocument.parse(json.dumps(RECURSIVE_SPEC).encode())

    started = time.perf_counter()
    defs = {d.id: d for d in build_definitions(doc=doc, spec=spec, artifact=None)}
    elapsed = time.perf_counter() - started

    # Generous by three orders of magnitude against the failure it guards, which
    # did not finish at all. Tight enough that a return to exponential fails.
    assert elapsed < 5.0, f"importing a recursive schema took {elapsed:.1f}s"

    [definition] = defs.values()
    [ok] = [r for r in definition.responses if r.status == "200"]
    paths = set(ok.schema_paths)

    # One level of the cycle is described, because that is where the field is.
    assert {"$.id", "$.text", "$.reply_to", "$.author", "$.forwards"} <= paths
    # And the branch stops there rather than unrolling the loop forever.
    assert "$.reply_to.reply_to" not in paths
    assert "$.author.last_message.reply_to" not in paths
    # A cycle through a second type is caught the same way as a direct one.
    assert "$.author.name" in paths
