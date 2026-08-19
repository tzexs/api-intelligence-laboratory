"""Authentication requirements: discovery, representation, matching.

The distinction these tests exist to hold is the one a boolean destroys:

    nobody said anything          security: []            (no records)
    a source said "none needed"   alternatives: []        (a record)
    a mechanism we cannot attach  support: unsupported    (never "none")

:func:`test_an_operation_can_override_a_global_requirement_with_an_empty_one`
is the sharpest of them. An empty ``security`` on an operation is how a
specification says "this endpoint is open" inside an otherwise authenticated
API, and reading it by truthiness rather than by presence would silently
re-inherit the global requirement and report the endpoint as protected.
"""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from lab.acquire.registry import AuthSpec
from lab.bench.model import SchemeRequirement, SecurityAlternative, SecurityRequirement
from lab.bench.registry import endpoint_from_dict
from lab.bench.security import (
    AuthCandidate,
    DiscoveryContext,
    Match,
    OpenApiInput,
    best_match,
    discover,
    satisfies,
)
from lab.bench.serialize import dump_endpoint, endpoint_to_dict
from lab.extract.openapi import OpenAPIDocument
from lab.runtime.auth import AuthMode

SCHEMES = {
    "apiKeyHeader": {"type": "apiKey", "in": "header", "name": "X-API-Key"},
    "apiKeyQuery": {"type": "apiKey", "in": "query", "name": "key"},
    "apiKeyCookie": {"type": "apiKey", "in": "cookie", "name": "sid"},
    "bearerAuth": {"type": "http", "scheme": "bearer", "bearerFormat": "JWT"},
    "basicAuth": {"type": "http", "scheme": "basic"},
    "oauth": {
        "type": "oauth2",
        "flows": {"authorizationCode": {"scopes": {"users:read": "", "users:write": ""}}},
    },
    "oidc": {
        "type": "openIdConnect",
        "openIdConnectUrl": "https://issuer.example.invalid/.well-known/openid-configuration",
    },
    "mtls": {"type": "mutualTLS"},
    "weird": {"type": "corporateSSO"},
}


def _requirements(operation: dict, *, document: dict | None = None):
    """Run the discovery seam. Nothing here mentions the source by name."""
    raw = {"openapi": "3.0.0", "info": {}, "paths": {},
           "components": {"securitySchemes": SCHEMES}, **(document or {})}
    return discover(
        DiscoveryContext(
            api_id="demo", method="GET", path="/x",
            inputs={
                "openapi": OpenApiInput(
                    document=OpenAPIDocument(raw),
                    operation=operation,
                    base_pointer="#/paths/~1x/get",
                )
            },
        )
    )


def _one(operation: dict, *, document: dict | None = None) -> SecurityRequirement:
    reqs = _requirements(operation, document=document)
    assert len(reqs) == 1
    return reqs[0]


# ---------------------------------------------------------------------------
# Absent, global, operation, and the empty override
# ---------------------------------------------------------------------------


def test_an_api_that_declares_no_security_produces_no_requirement():
    """Absence of information is an empty list of records, not a record."""
    assert _requirements({}) == ()


def test_a_global_requirement_is_inherited_by_an_operation_that_declares_none():
    req = _one({}, document={"security": [{"apiKeyHeader": []}]})
    assert req.pointer == "#/security"
    assert "inherited from the document" in req.note
    assert req.alternatives[0].schemes[0].id == "apiKeyHeader"


def test_an_operation_declaring_its_own_requirement_overrides_the_global_one():
    req = _one(
        {"security": [{"bearerAuth": []}]},
        document={"security": [{"apiKeyHeader": []}]},
    )
    assert req.pointer == "#/paths/~1x/get/security"
    assert "declared by the operation" in req.note
    assert [s.id for s in req.schemes] == ["bearerAuth"]


def test_an_operation_can_override_a_global_requirement_with_an_empty_one():
    """`security: []` is a statement, and it must beat a non-empty global.

    Read by truthiness instead of by presence, this endpoint would silently
    re-inherit the API-wide requirement and be reported as protected.
    """
    req = _one({"security": []}, document={"security": [{"apiKeyHeader": []}]})
    assert req.requires_nothing is True
    assert req.basis == "spec"
    assert req.pointer == "#/paths/~1x/get/security"
    assert "explicitly no authentication" in req.note


def test_an_explicit_none_is_not_the_same_as_no_information():
    """The whole point of the field's shape."""
    explicit = _requirements({"security": []})
    silent = _requirements({})

    assert len(explicit) == 1 and explicit[0].requires_nothing is True
    assert silent == ()
    # And they must not be confusable after a round trip through YAML either.
    assert _dump({"security": [_as_dict(explicit[0])]}) != _dump({"security": []})


def test_a_global_empty_security_is_inherited_as_an_explicit_none():
    req = _one({}, document={"security": []})
    assert req.requires_nothing is True
    assert req.pointer == "#/security"
    assert "inherited from the document" in req.note


def test_a_malformed_security_block_is_not_read_as_open():
    """A document we could not read says nothing about the endpoint being open."""
    req = _one({"security": {"not": "a list"}})
    assert req.requires_nothing is True  # no alternatives could be built
    assert "NOT evidence that the endpoint is open" in req.note


# ---------------------------------------------------------------------------
# Every scheme type
# ---------------------------------------------------------------------------


def test_api_key_in_a_header():
    s = _one({"security": [{"apiKeyHeader": []}]}).schemes[0]
    assert (s.type, s.location, s.parameter, s.support) == (
        "apiKey", "header", "X-API-Key", "supported")


def test_api_key_in_a_query_parameter():
    s = _one({"security": [{"apiKeyQuery": []}]}).schemes[0]
    assert (s.type, s.location, s.parameter, s.support) == (
        "apiKey", "query", "key", "supported")


def test_api_key_in_a_cookie_is_discovered_but_unsupported():
    s = _one({"security": [{"apiKeyCookie": []}]}).schemes[0]
    assert s.location == "cookie"
    assert s.support == "unsupported"
    assert "cookie" in s.detail


def test_bearer_keeps_its_format():
    s = _one({"security": [{"bearerAuth": []}]}).schemes[0]
    assert (s.type, s.http_scheme, s.bearer_format, s.support) == (
        "http", "bearer", "JWT", "supported")


def test_basic_is_discovered_and_marked_unsupported():
    s = _one({"security": [{"basicAuth": []}]}).schemes[0]
    assert (s.type, s.http_scheme) == ("http", "basic")
    assert s.support == "unsupported"


def test_oauth2_keeps_its_scopes_and_flows():
    s = _one({"security": [{"oauth": ["users:read", "users:write"]}]}).schemes[0]
    assert s.type == "oauth2"
    assert s.scopes == ("users:read", "users:write")
    assert s.flows == ("authorizationCode",)
    assert s.support == "unsupported"


def test_openid_connect_keeps_its_issuer_url():
    s = _one({"security": [{"oidc": ["profile"]}]}).schemes[0]
    assert s.type == "openIdConnect"
    assert s.openid_connect_url.endswith("/.well-known/openid-configuration")
    assert s.scopes == ("profile",)
    assert s.support == "unsupported"


def test_mutual_tls_is_discovered_and_marked_unsupported():
    s = _one({"security": [{"mtls": []}]}).schemes[0]
    assert s.type == "mutualTLS"
    assert s.support == "unsupported"
    assert "client certificate" in s.detail


def test_an_unrecognised_scheme_type_is_kept_verbatim_and_marked_ambiguous():
    s = _one({"security": [{"weird": []}]}).schemes[0]
    assert s.type == "corporateSSO"  # not normalised away
    assert s.support == "ambiguous"


def test_a_scheme_the_document_never_defines_keeps_its_name():
    """Real: one corpus document requires a scheme it does not define."""
    s = _one({"security": [{"AzureADAuth": []}]}).schemes[0]
    assert s.id == "AzureADAuth"
    assert s.type == "unknown"
    assert s.support == "ambiguous"
    assert "does not define" in s.detail


@pytest.mark.parametrize("bad", ["none", "supported-ish", ""])
def test_support_is_a_closed_set(bad: str):
    with pytest.raises(ValueError, match="unknown support"):
        SchemeRequirement(id="x", support=bad)


def test_unsupported_never_becomes_none():
    """The rule the whole model exists to hold."""
    req = _one({"security": [{"oauth": ["admin"]}]})
    assert req.requires_nothing is False
    assert req.schemes[0].support == "unsupported"


# ---------------------------------------------------------------------------
# OR, AND, and the two together
# ---------------------------------------------------------------------------


def test_or_is_several_alternatives():
    req = _one({"security": [{"oauth": ["users:read"]}, {"apiKeyHeader": []}]})
    assert len(req.alternatives) == 2
    assert [len(a.schemes) for a in req.alternatives] == [1, 1]
    assert [a.schemes[0].id for a in req.alternatives] == ["oauth", "apiKeyHeader"]


def test_and_is_several_schemes_in_one_alternative():
    """Real: one corpus API requires DB-Client-ID and DB-Api-Key together."""
    req = _one({"security": [{"apiKeyHeader": [], "apiKeyQuery": []}]})
    assert len(req.alternatives) == 1
    assert [s.id for s in req.alternatives[0].schemes] == ["apiKeyHeader", "apiKeyQuery"]


def test_or_of_ands_keeps_both_axes():
    req = _one({
        "security": [
            {"oauth": ["payments:write"], "apiKeyHeader": []},
            {"bearerAuth": []},
        ]
    })
    assert len(req.alternatives) == 2
    assert len(req.alternatives[0].schemes) == 2
    assert len(req.alternatives[1].schemes) == 1
    assert req.alternatives[0].schemes[0].scopes == ("payments:write",)


def test_alternatives_keep_document_order():
    """The provider put its preferred way in first; sorting would re-rank it."""
    req = _one({"security": [{"bearerAuth": []}, {"apiKeyHeader": []}, {"apiKeyQuery": []}]})
    assert [a.schemes[0].id for a in req.alternatives] == [
        "bearerAuth", "apiKeyHeader", "apiKeyQuery"]


def test_scopes_survive_on_every_alternative():
    req = _one({"security": [{"oauth": ["a", "b"]}, {"oidc": ["c"]}]})
    assert req.alternatives[0].schemes[0].scopes == ("a", "b")
    assert req.alternatives[1].schemes[0].scopes == ("c",)


# ---------------------------------------------------------------------------
# Serialisation and re-import
# ---------------------------------------------------------------------------


ENDPOINT = {
    "id": "get__x",
    "operation": {"method": "GET", "path": "/x", "server": "https://api.demo.invalid"},
    "parameters": [], "responses": [], "declared": {}, "runtime": {},
}


def _as_dict(req: SecurityRequirement) -> dict:
    from lab.bench.serialize import _security_to_dict
    return _security_to_dict(req)


def _dump(extra: dict) -> str:
    return dump_endpoint(endpoint_from_dict({**ENDPOINT, **extra}, api_id="demo", path_hint="x"))


def test_a_requirement_round_trips_through_yaml():
    req = _one({"security": [{"oauth": ["users:read"]}, {"apiKeyHeader": []}]})
    original = endpoint_from_dict(
        {**ENDPOINT, "security": [_as_dict(req)]}, api_id="demo", path_hint="x")

    reloaded = endpoint_from_dict(
        yaml.safe_load(dump_endpoint(original)), api_id="demo", path_hint="x")

    assert reloaded.security == original.security
    assert dump_endpoint(reloaded) == dump_endpoint(original)


def test_inapplicable_fields_are_omitted_and_applicable_gaps_are_unknown():
    """`location` on oauth2 is not a question; on an apiKey with no `in` it is."""
    oauth = _as_dict(_one({"security": [{"oauth": []}]}))["alternatives"][0]["schemes"][0]
    assert "location" not in oauth
    assert "parameter" not in oauth

    raw = {"openapi": "3.0.0", "info": {}, "paths": {},
           "components": {"securitySchemes": {"k": {"type": "apiKey", "name": "K"}}}}
    partial = discover(DiscoveryContext(
        api_id="demo", method="GET", path="/x",
        inputs={"openapi": OpenApiInput(
            document=OpenAPIDocument(raw), operation={"security": [{"k": []}]},
            base_pointer="#/p")}))[0]
    assert partial.schemes[0].location == "unknown"
    assert partial.schemes[0].support == "ambiguous"


def test_an_endpoint_with_no_security_serialises_as_an_empty_list():
    text = _dump({})
    assert "security: []" in text


def test_re_import_regenerates_spec_records_and_keeps_the_others(root: Path, tmp_path: Path):
    """Per-record merge: the document owns `spec`, the operator owns the rest."""
    import json

    from lab.acquire.fetch import record_bytes
    from lab.acquire.registry import load_api
    from lab.bench.importer import import_openapi
    from lab.core.artifacts import ArtifactKind
    from lab.core.store import KnowledgeStore

    spec_doc = {
        "openapi": "3.0.0", "info": {"title": "D", "version": "1"},
        "servers": [{"url": "https://api.demo.invalid"}],
        "components": {"securitySchemes": {"k": SCHEMES["apiKeyHeader"]}},
        "paths": {"/x": {"get": {"security": [{"k": []}], "responses": {}}}},
    }
    api_dir = root / "corpus" / "demo"
    (api_dir / "endpoints").mkdir(parents=True)
    (api_dir / "api.yaml").write_text(yaml.safe_dump({
        "id": "demo", "provider": "D", "name": "D", "tier": "A",
        "base_url": "https://api.demo.invalid", "allowed_hosts": ["api.demo.invalid"],
        "coverage": {"auth": "api_key"},
    }), encoding="utf-8")

    store = KnowledgeStore(root, "demo")
    store.add_artifact(record_bytes(
        root=root, api_id="demo", kind=ArtifactKind.OPENAPI, uri="https://s.invalid/o.json",
        data=json.dumps(spec_doc).encode(), media_type="application/json"))
    store.commit()
    spec = load_api(api_dir / "api.yaml")

    import_openapi(root=root, spec=spec)
    path = api_dir / "endpoints" / "get__x.yaml"
    written = yaml.safe_load(path.read_text("utf-8"))
    assert len(written["security"]) == 1

    # An operator adds a second record by hand, and an observation is recorded.
    written["security"].append({
        "alternatives": [{"schemes": [
            {"id": "observed", "type": "http", "http_scheme": "bearer",
             "support": "supported"}]}],
        "basis": "observed",
        "note": "HTTP 401 with WWW-Authenticate: Bearer",
        "evidence": "evidence/demo/run-20260815T000000Z",
    })
    path.write_text(yaml.safe_dump(written), encoding="utf-8")

    import_openapi(root=root, spec=spec)
    after = yaml.safe_load(path.read_text("utf-8"))
    bases = [r["basis"] for r in after["security"]]
    assert bases == ["spec", "observed"]
    assert after["security"][1]["evidence"] == "evidence/demo/run-20260815T000000Z"


def test_an_observation_is_never_written_into_the_documented_record(root: Path):
    """Two records, side by side. Neither rewrites the other."""
    documented = _one({"security": [{"oauth": ["users:read"]}]})
    observed = SecurityRequirement(
        alternatives=(SecurityAlternative(schemes=(
            SchemeRequirement(id="observed", type="http", http_scheme="bearer",
                              support="supported"),)),),
        basis="observed",
        evidence="evidence/demo/run-1",
    )
    endpoint = endpoint_from_dict(
        {**ENDPOINT, "security": [_as_dict(documented), _as_dict(observed)]},
        api_id="demo", path_hint="x")

    assert [r.basis for r in endpoint.security] == ["spec", "observed"]
    assert endpoint.security[0].schemes[0].type == "oauth2"
    assert endpoint.security[1].schemes[0].http_scheme == "bearer"


def test_declared_authentication_still_exists_for_the_existing_ui():
    """Phase 1 keeps it, so the Documentation tab does not regress."""
    endpoint = endpoint_from_dict(
        {**ENDPOINT, "declared": {"authentication": {"value": "x", "basis": "spec"}}},
        api_id="demo", path_hint="x")
    assert endpoint.declared.authentication.known is True
    assert "authentication" in endpoint_to_dict(endpoint)["declared"]


# ---------------------------------------------------------------------------
# Matching
# ---------------------------------------------------------------------------


def _alt(**scheme) -> SecurityAlternative:
    return SecurityAlternative(schemes=(SchemeRequirement(**scheme),))


KEY_HEADER = _alt(id="k", type="apiKey", location="header",
                  parameter="X-API-Key", support="supported")


def test_satisfies_compatible():
    candidate = AuthCandidate.from_auth_spec(
        AuthSpec(mode=AuthMode.API_KEY_HEADER, header_name="X-API-Key", env_var="D"))
    assert satisfies(KEY_HEADER, candidate).verdict is Match.COMPATIBLE


def test_satisfies_is_case_insensitive_about_header_names():
    candidate = AuthCandidate.from_auth_spec(
        AuthSpec(mode=AuthMode.API_KEY_HEADER, header_name="x-api-key", env_var="D"))
    assert satisfies(KEY_HEADER, candidate).verdict is Match.COMPATIBLE


def test_satisfies_incompatible_on_location():
    """The §6 example: same mechanism, wrong place."""
    candidate = AuthCandidate.from_auth_spec(
        AuthSpec(mode=AuthMode.API_KEY_QUERY, query_param="key", env_var="D"))
    result = satisfies(KEY_HEADER, candidate)
    assert result.verdict is Match.INCOMPATIBLE
    assert "header" in result.detail


def test_satisfies_incompatible_on_missing_scope():
    alt = _alt(id="o", type="oauth2", scopes=("admin",), support="supported")
    candidate = AuthCandidate(type="oauth2", scopes=frozenset({"users:read"}))
    result = satisfies(alt, candidate)
    assert result.verdict is Match.INCOMPATIBLE
    assert "admin" in result.detail


def test_satisfies_compatible_when_the_candidate_has_a_superset_of_scopes():
    alt = _alt(id="o", type="oauth2", scopes=("users:read",), support="supported")
    candidate = AuthCandidate(type="oauth2", scopes=frozenset({"users:read", "users:write"}))
    assert satisfies(alt, candidate).verdict is Match.COMPATIBLE


def test_satisfies_unknown_when_the_candidates_scopes_are_undeclared():
    """Undeclared scopes are not "no scopes". Never answered as compatible."""
    alt = _alt(id="o", type="oauth2", scopes=("users:read",), support="supported")
    assert satisfies(alt, AuthCandidate(type="oauth2")).verdict is Match.UNKNOWN


def test_satisfies_unknown_for_an_ambiguous_scheme():
    alt = _alt(id="?", type="corporateSSO", support="ambiguous")
    assert satisfies(alt, AuthCandidate(type="apiKey")).verdict is Match.UNKNOWN


def test_satisfies_unsupported_regardless_of_the_candidate():
    alt = _alt(id="o", type="oauth2", support="unsupported", detail="no token flow")
    assert satisfies(alt, AuthCandidate(type="oauth2")).verdict is Match.UNSUPPORTED
    assert satisfies(alt, None).verdict is Match.UNSUPPORTED


def test_an_and_of_two_schemes_cannot_be_met_by_one_configuration():
    """The halhsjksa shape: two headers, both required, one credential."""
    both = SecurityAlternative(schemes=(
        SchemeRequirement(id="a", type="apiKey", location="header",
                          parameter="DB-Client-ID", support="supported"),
        SchemeRequirement(id="b", type="apiKey", location="header",
                          parameter="DB-Api-Key", support="supported"),
    ))
    candidate = AuthCandidate.from_auth_spec(
        AuthSpec(mode=AuthMode.API_KEY_HEADER, header_name="DB-Client-ID", env_var="D"))
    result = satisfies(both, candidate)
    assert result.verdict is Match.INCOMPATIBLE
    assert "2 schemes together" in result.detail


def test_an_api_declaring_no_auth_offers_no_candidate():
    assert AuthCandidate.from_auth_spec(AuthSpec(mode=AuthMode.NONE)) is None
    assert satisfies(KEY_HEADER, None).verdict is Match.INCOMPATIBLE


def test_a_bearer_candidate_keeps_the_scheme_word_it_actually_sends():
    """OCPI sends `Authorization: Token …`; calling that bearer would mislead."""
    candidate = AuthCandidate.from_auth_spec(
        AuthSpec(mode=AuthMode.BEARER, scheme="Token", env_var="D"))
    assert candidate.http_scheme == "token"
    bearer = _alt(id="b", type="http", http_scheme="bearer", support="supported")
    assert satisfies(bearer, candidate).verdict is Match.INCOMPATIBLE


def test_best_match_prefers_the_alternative_that_works():
    """OAuth2 OR api key, with a key configured, is satisfiable — not unsupported."""
    req = _one({"security": [{"oauth": ["users:read"]}, {"apiKeyHeader": []}]})
    candidate = AuthCandidate.from_auth_spec(
        AuthSpec(mode=AuthMode.API_KEY_HEADER, header_name="X-API-Key", env_var="D"))
    assert best_match(req, candidate).verdict is Match.COMPATIBLE


def test_best_match_on_an_explicit_none_is_compatible():
    assert best_match(_one({"security": []}), None).verdict is Match.COMPATIBLE


def test_a_verdict_cannot_be_used_as_a_boolean():
    """Four values. `if result:` would silently mean "not incompatible"."""
    with pytest.raises(TypeError, match="four values"):
        bool(satisfies(KEY_HEADER, None))
