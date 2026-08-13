"""Content-addressed identifiers.

Every record in the knowledge store derives its id from its own content. Three
properties follow, all of which the laboratory depends on:

1. Appending is idempotent. Re-running a deterministic extractor over the same
   artifact produces byte-identical ids, so ``lab rebuild`` is a no-op rather
   than a duplication.
2. Provenance is verifiable. If a stored record's id does not match a rehash of
   its content, the record was tampered with or the writer has a bug.
3. Diffs are meaningful. A change to a parser shows up in git as ids appearing
   and disappearing, not as opaque line noise.

Timestamps are deliberately excluded from identity. An observation's identity
comes from the interaction it observed, not from when it was written down.
"""

from __future__ import annotations

import hashlib
import json
from typing import Any

#: Length of the hex digest retained in an id. 32 hex chars = 128 bits, which
#: is far beyond collision risk at laboratory scale and stays readable in a
#: terminal and in a git diff.
_DIGEST_CHARS = 32


def canonical_json(value: Any) -> str:
    """Serialise ``value`` so that equal content always yields equal bytes."""
    return json.dumps(
        value,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        default=str,
    )


def content_id(prefix: str, payload: dict[str, Any]) -> str:
    """Return a stable ``<prefix>_<digest>`` id for ``payload``."""
    digest = hashlib.sha256(canonical_json(payload).encode("utf-8")).hexdigest()
    return f"{prefix}_{digest[:_DIGEST_CHARS]}"


def sha256_bytes(data: bytes) -> str:
    """Full sha256 of raw bytes, used for source artifact fingerprints."""
    return hashlib.sha256(data).hexdigest()
