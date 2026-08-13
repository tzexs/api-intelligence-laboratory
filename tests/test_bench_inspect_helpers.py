"""Building a recorded interaction without a network round trip.

Goes through the real ``Recorder``, not a hand-built ``Interaction``: the
distinctions the inspector reads -- ``json_body`` versus ``text_preview``,
``parse_error``, ``truncated`` -- are all produced by the recorder, so a
hand-built object would let a test pass against a shape the recorder never
actually emits.
"""

from __future__ import annotations

import tempfile
from datetime import UTC, datetime
from pathlib import Path

from lab.core.context import Environment
from lab.core.redaction import Redactor
from lab.runtime.recorder import Interaction, Recorder


def interaction_with(
    *,
    status: int,
    body: bytes,
    content_type: str = "application/json",
    url: str = "https://api.demo.invalid/things",
) -> Interaction:
    recorder = Recorder(
        root=Path(tempfile.mkdtemp()),
        api_id="demo",
        environment=Environment.SIMULATED,
        redactor=Redactor(),
    )
    return recorder.record(
        method="GET",
        url=url,
        request_headers={},
        status=status,
        response_headers={"content-type": content_type},
        body=body,
        elapsed_ms=1.0,
        started_at=datetime.now(UTC),
    )
