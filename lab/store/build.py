"""Building a catalog entry by hand: what the form starts from, and what it accepts.

The queue knows a good deal about an entry nobody has a document for -- its
name, where its documentation is, and after a preparation pass often how it
authenticates. That is most of a corpus entry. What the queue never knows is
where requests are sent and what the operations are, and those are typed by
a person: a documentation URL is not a base URL, and deriving one from the
other would be the guess this repository is built to refuse.

Nothing here writes anything. :func:`prefill` says what the form should start
with, every value beside where it came from -- a heuristic ``api_key`` must
not look like something the provider said. :func:`endpoint_requests` checks
what was typed before a single file is written, so a slip in the third
endpoint cannot leave an API with two.
"""

from __future__ import annotations

import re
from typing import Any

from lab.bench.model import slugify
from lab.extract.openapi import HTTP_METHODS
from lab.runtime.auth import AuthMode


class BuildError(ValueError):
    """What was typed cannot become an API, said readably."""


#: What each basis means, in the words the form shows beside a value.
BASIS_WORDS: dict[str | None, str] = {
    "documented": "read out of an OpenAPI document",
    "heuristic": "a word on the documentation page, not the provider's statement",
    None: "the catalog's own word",
}

#: The words a listing's authentication cell may carry, to the mode this build
#: attaches. A word this build cannot attach maps to ``none`` and says so.
_API_KEY_WORDS = frozenset({"api_key", "apikey", "api key", "api-key", "key", "x-api-key"})
_BEARER_WORDS = frozenset({"bearer", "token", "jwt", "bearer token"})
_NONE_WORDS = frozenset({"none", "no", "open", "public", "no auth", "sem autenticacao"})


def auth_prefill(word: str | None, api_id: str, *, basis: str | None) -> dict[str, Any]:
    """The ``auth`` block the form starts from, and why.

    A credential is named by reference and never by value, the way every other
    door into the corpus names one: the reference is derived from the id, and
    the value is read from the environment at request time.
    """
    said = " ".join(str(word or "").strip().lower().split())
    mode = str(AuthMode.NONE)
    header: str | None = None
    query: str | None = None
    note: str
    if not said:
        note = "the listing does not say; the documentation does"
    elif said in _NONE_WORDS:
        note = "the listing says no credential is needed"
    elif said == str(AuthMode.API_KEY_HEADER):
        mode = said
        note = (
            "an API key in a header; the header's name is not on the listing, the "
            "documentation has it"
        )
    elif said == str(AuthMode.API_KEY_QUERY):
        mode = said
        note = "an API key in the query string; the parameter's name is on the documentation"
    elif said in _API_KEY_WORDS:
        mode = str(AuthMode.API_KEY_HEADER)
        note = (
            "the listing says an API key and not where it travels; a header is the usual "
            "place, and the documentation says which"
        )
    elif said in _BEARER_WORDS or said == str(AuthMode.BEARER):
        mode = str(AuthMode.BEARER)
        header = "Authorization"
        note = "a bearer token in the Authorization header"
    else:
        note = (
            f"the listing says {said!r}, which this build cannot attach: requests are sent "
            f"unauthenticated and whatever the provider answers is the observation"
        )
    if mode == str(AuthMode.BEARER):
        secret_ref: str | None = f"{api_id}/token"
    elif mode != str(AuthMode.NONE):
        secret_ref = f"{api_id}/api-key"
    else:
        secret_ref = None
    return {
        "mode": mode,
        "header_name": header,
        "query_param": query,
        "secret_ref": secret_ref,
        "required": False,
        "listing_says": word,
        "basis": basis,
        "basis_words": BASIS_WORDS.get(basis, BASIS_WORDS[None]),
        "note": note,
    }


def provider_from_name(name: str) -> str:
    """``Banco Central SGS API`` is provided by ``Banco Central SGS``. A suggestion."""
    return re.sub(r"\s+APIs?$", "", name.strip(), flags=re.IGNORECASE).strip() or name.strip()


def prefill(listing: dict[str, Any], api_id: str) -> dict[str, Any]:
    """Everything the form can start with for one listing. ``base_url`` is ``None``."""
    name = str(listing.get("name") or listing.get("key") or api_id)
    basis = listing.get("basis")
    region, category = listing.get("region"), listing.get("category")
    where = f" ({region}, {category})" if region and category else ""
    return {
        "key": listing.get("key"),
        "api_id": api_id,
        "name": name,
        "provider": listing.get("provider") or provider_from_name(name),
        "documentation_url": listing.get("documentation_url"),
        "url": listing.get("url"),
        "region": region,
        "category": category,
        "protocol": listing.get("protocol"),
        "pagination": listing.get("pagination"),
        "basis": basis,
        "basis_words": BASIS_WORDS.get(basis, BASIS_WORDS[None]),
        "auth": auth_prefill(listing.get("auth"), api_id, basis=basis),
        "notes": f"Built by hand from the Store's catalog entry {listing.get('key')}{where}.",
        # Never derived. The catalog's website is where people read about an
        # API; where requests go is on the documentation, and a person types it.
        "base_url": None,
    }


def endpoint_requests(raw: list[dict[str, Any]] | None) -> list[dict[str, Any]]:
    """The endpoints typed on the form, checked, in the shape the endpoint writer takes.

    Every line is checked before any is written: a method this build sends, a
    path that starts with ``/``, and no two that would become the same file.
    """
    out: list[dict[str, Any]] = []
    seen: dict[str, str] = {}
    for index, item in enumerate(raw or [], start=1):
        if not isinstance(item, dict):
            raise BuildError(f"endpoint {index} is not an object")
        method = str(item.get("method") or "GET").strip().upper()
        path = str(item.get("path") or "").strip()
        if method.lower() not in HTTP_METHODS:
            raise BuildError(
                f"endpoint {index}: {method!r} is not an HTTP method this build sends "
                f"({', '.join(m.upper() for m in sorted(HTTP_METHODS))})"
            )
        if not path.startswith("/"):
            raise BuildError(f"endpoint {index}: the path {path!r} has to start with '/'")
        endpoint_id = slugify(method, path)
        if endpoint_id in seen:
            raise BuildError(
                f"endpoint {index}: {method} {path} would be the same definition as "
                f"{seen[endpoint_id]} ({endpoint_id})"
            )
        seen[endpoint_id] = f"{method} {path}"
        request = {k: v for k, v in item.items() if v is not None}
        request.update({"method": method, "path": path})
        out.append(request)
    return out


__all__ = [
    "BASIS_WORDS",
    "BuildError",
    "auth_prefill",
    "endpoint_requests",
    "prefill",
    "provider_from_name",
]
