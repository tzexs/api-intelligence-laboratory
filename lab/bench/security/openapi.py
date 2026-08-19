"""Authentication requirements from an OpenAPI or Swagger document.

The first implementation of :class:`~lab.bench.security.discovery.SecurityDiscovery`,
not its shape. Everything specific to OpenAPI lives here.

Four rules from the specification, each of which the previous implementation
lost or would have lost:

**A list is OR, an object is AND.** ``security: [{a: []}, {b: []}]`` means
either scheme will do; ``security: [{a: [], b: []}]`` means both are required on
the same request. This corpus contains real examples of the second -- one API
wants ``DB-Client-ID`` *and* ``DB-Api-Key`` together -- and the difference is
the difference between a working request and a 401.

**Scopes are the values.** ``{oauth2: [users:read]}`` names a scheme *and* what
it must be authorised for. Reading only the keys, as the previous code did,
discarded the scopes on 220 operations in this corpus.

**Presence beats truthiness.** An operation's own ``security`` overrides the
document's whenever the key is *present*, including when it is the empty list --
which is precisely how a specification says "this one endpoint is open" inside
an otherwise authenticated API. Testing the value instead of the key would read
that as "said nothing" and silently re-inherit the global requirement.

**A named scheme may not be defined.** Requirements reference
``components.securitySchemes`` by name, and documents in this corpus reference
names they never define. The name is kept and the scheme is reported as
ambiguous, rather than being dropped as if the requirement were not there.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from lab.bench.model import (
    SchemeRequirement,
    SecurityAlternative,
    SecurityRequirement,
)
from lab.bench.security.discovery import DiscoveryContext, register
from lab.bench.security.support import classify

SOURCE_ID = "openapi/v1"


@dataclass(frozen=True)
class OpenApiInput:
    """What this source needs: the document, one operation, and where it is."""

    document: Any
    operation: dict[str, Any]
    base_pointer: str


def _definitions(doc: Any) -> dict[str, Any]:
    components = doc.raw.get("components") or {}
    defined = components.get("securitySchemes") or doc.raw.get("securityDefinitions") or {}
    return defined if isinstance(defined, dict) else {}


def _scheme(doc: Any, name: str, scopes: list[Any], defined: dict[str, Any]) -> SchemeRequirement:
    """One entry of a requirement object, resolved against the definitions."""
    raw = doc.resolve(defined.get(name)) if name in defined else None
    ordered = tuple(str(s) for s in scopes if isinstance(scopes, list))

    if not isinstance(raw, dict):
        support, detail = classify(type="unknown")
        return SchemeRequirement(
            id=name,
            type="unknown",
            scopes=ordered,
            support=support,
            detail=(
                f"the operation requires the security scheme {name!r}, which the document "
                f"names but does not define"
            ),
        )

    # A type the document invented is kept verbatim rather than normalised to
    # "unknown": the file should say what the document said, and `classify`
    # reports anything unrecognised as ambiguous either way.
    declared_type = str(raw.get("type") or "").strip()
    stype = declared_type or "unknown"

    location = str(raw["in"]) if stype == "apiKey" and raw.get("in") else None
    if stype == "apiKey" and location is None:
        location = "unknown"
    parameter = str(raw["name"]) if stype == "apiKey" and raw.get("name") else None
    if stype == "apiKey" and parameter is None:
        parameter = "unknown"

    http_scheme = str(raw["scheme"]) if stype == "http" and raw.get("scheme") else None
    if stype == "http" and http_scheme is None:
        http_scheme = "unknown"

    flows = raw.get("flows")
    support, detail = classify(type=stype, location=location, http_scheme=http_scheme)
    return SchemeRequirement(
        id=name,
        type=stype,
        location=location,
        parameter=parameter,
        http_scheme=http_scheme,
        bearer_format=str(raw["bearerFormat"]) if raw.get("bearerFormat") else None,
        scopes=ordered,
        flows=tuple(str(f) for f in flows) if isinstance(flows, dict) else (),
        openid_connect_url=(
            str(raw["openIdConnectUrl"]) if raw.get("openIdConnectUrl") else None
        ),
        support=support,
        detail=detail,
    )


class OpenApiSecurityDiscovery:
    """Reads ``security`` on an operation, falling back to the document's."""

    id = SOURCE_ID

    def discover(self, ctx: DiscoveryContext) -> tuple[SecurityRequirement, ...]:
        payload = ctx.inputs.get("openapi")
        if not isinstance(payload, OpenApiInput):
            return ()

        doc, operation = payload.document, payload.operation

        # Presence, not truthiness. `security: []` on the operation is a
        # statement, and it must beat a non-empty document-level requirement.
        if "security" in operation:
            requirements = operation["security"]
            pointer = f"{payload.base_pointer}/security"
            inherited = False
        elif "security" in doc.raw:
            requirements = doc.raw["security"]
            pointer = "#/security"
            inherited = True
        else:
            # Nobody said anything. No record at all -- which is not the same as
            # a record saying nothing is required.
            return ()

        if not isinstance(requirements, list):
            return (
                SecurityRequirement(
                    alternatives=(),
                    basis="spec",
                    note=(
                        f"the document's 'security' is a {type(requirements).__name__}, not a "
                        f"list; it could not be read and is NOT evidence that the endpoint "
                        f"is open"
                    ),
                    pointer=pointer,
                ),
            )

        origin = "inherited from the document" if inherited else "declared by the operation"

        if not requirements:
            return (
                SecurityRequirement(
                    alternatives=(),
                    basis="spec",
                    note=f"empty security array, {origin}: explicitly no authentication",
                    pointer=pointer,
                ),
            )

        defined = _definitions(doc)
        alternatives: list[SecurityAlternative] = []
        for entry in requirements:
            if not isinstance(entry, dict):
                continue
            # Object keys are ANDed. Document order is preserved: for OpenAPI
            # the first alternative is the one the provider put first, and
            # sorting would quietly re-rank the provider's preference.
            schemes = tuple(
                _scheme(doc, str(name), scopes if isinstance(scopes, list) else [], defined)
                for name, scopes in entry.items()
            )
            alternatives.append(SecurityAlternative(schemes=schemes))

        if not alternatives:
            return (
                SecurityRequirement(
                    alternatives=(),
                    basis="spec",
                    note=(
                        f"'security' is a non-empty list, {origin}, but names no scheme; "
                        f"nothing could be read from it"
                    ),
                    pointer=pointer,
                ),
            )

        count = sum(len(a.schemes) for a in alternatives)
        return (
            SecurityRequirement(
                alternatives=tuple(alternatives),
                basis="spec",
                note=(
                    f"{len(alternatives)} alternative(s) over {count} scheme(s), {origin}"
                ),
                pointer=pointer,
            ),
        )


register(OpenApiSecurityDiscovery())
