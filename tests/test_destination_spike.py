"""Phase 3.1: the smallest Source → Destination path, and what it reveals.

This is an experiment, and its output is evidence rather than a feature. Three
findings are asserted here rather than merely described in a report.

:func:`test_what_crosses_the_boundary_is_a_recorded_response_not_records` is the
one that matters. Forge API has no records to send: ``lab.bench.inspect``
produces ranked *candidates*, each carrying a caveat naming why it might be
wrong, because deciding which one holds the data is a conclusion it refuses to
reach from a schema. So the smallest honest payload is the recorded response,
and the destination boundary is exactly where that deferral runs out.

:func:`test_a_destination_failure_cannot_be_reported_as_success` is the safety
one. Extraction succeeding and delivery failing is the state a single boolean
destroys.

:func:`test_the_same_profile_authenticates_a_source_and_a_destination` is the
hypothesis under test from Phase 3.0.
"""

from __future__ import annotations

import json
from pathlib import Path

import httpx
import pytest
import respx

from lab.connections import (
    Connection,
    ConnectionError_,
    create_connection,
    load_connection,
    load_connections,
)
from lab.connections.registry import dump_connection
from lab.core.context import Environment
from lab.core.redaction import Redactor
from lab.db.records import Records
from lab.destinations import DELIVERY_EXPERIMENT, SourcePayload, deliver
from lab.runtime.budget import RequestBudget
from lab.runtime.client import LabClient
from lab.runtime.recorder import Recorder

SOURCE = "https://api.source.invalid"
RECEIVER = "https://receiver.invalid"

#: What the source returned. A list of objects at the root — the shape whose
#: record candidate is least ambiguous, chosen so the experiment is not
#: *also* an argument about where the records are.
BODY = [{"id": 1, "name": "one"}, {"id": 2, "name": "two"}]


@pytest.fixture
def recorder(root: Path) -> Recorder:
    return Recorder(
        root=root, api_id="demo", environment=Environment.SIMULATED,
        redactor=Redactor(),
    )


def _client(recorder: Recorder, *, auth=None, budget: RequestBudget | None = None,
            transport=None) -> LabClient:
    """A client whose envelope describes the DESTINATION, not the source API.

    The same class the source uses. A destination write needs a host allowlist,
    a budget, redaction and recording — all of which this already does — so the
    only thing that differs is what the envelope permits.
    """
    return LabClient(
        api_id="demo",
        environment=Environment.SIMULATED,
        budget=budget or RequestBudget(
            max_requests=10,
            allowed_hosts=frozenset({"receiver.invalid"}),
            allowed_methods=frozenset({"POST"}),
            min_interval_seconds=0.0,
        ),
        recorder=recorder,
        redactor=recorder.redactor,
        auth=auth,
        transport=transport,
    )


def _source_interaction(recorder: Recorder, body=BODY):
    """One real recorded interaction, produced by the existing runtime."""
    with respx.mock(assert_all_called=False) as router:
        router.get(f"{SOURCE}/things").mock(return_value=httpx.Response(200, json=body))
        client = LabClient(
            api_id="demo", environment=Environment.SIMULATED,
            budget=RequestBudget(
                max_requests=5, allowed_hosts=frozenset({"api.source.invalid"}),
                min_interval_seconds=0.0),
            recorder=recorder, redactor=recorder.redactor,
        )
        with client:
            return client.get(f"{SOURCE}/things", experiment_id="basic")


# ---------------------------------------------------------------------------
# Q2 — what crosses the boundary
# ---------------------------------------------------------------------------


def test_what_crosses_the_boundary_is_a_recorded_response_not_records(
    recorder: Recorder,
):
    """The experiment's central finding, asserted.

    The payload is the response the runtime recorded, carried whole, with the
    provenance needed to reconcile it against the evidence tree. Nothing is
    reshaped into "records", because Forge API does not know which part of
    a body the records are — it knows candidates, and it says so.
    """
    interaction = _source_interaction(recorder)
    payload = SourcePayload.from_interaction(interaction, endpoint_id="get__things")

    assert payload.body == BODY
    assert payload.body_sha256 == interaction.response.body_sha256
    assert payload.status == 200

    envelope = payload.to_json()
    assert envelope["body"] == BODY
    # Provenance travels with it: a destination that cannot say which run
    # produced a row cannot be reconciled against evidence afterwards.
    assert envelope["source"]["run_id"] == interaction.run_id
    assert envelope["source"]["interaction_id"] == interaction.id
    assert envelope["source"]["url"].endswith("/things")


def test_the_payload_carries_no_derived_interpretation(recorder: Recorder):
    """No record count, no chosen candidate, no shape verdict.

    Every one of those would be this experiment answering a question
    Forge API deliberately leaves open.
    """
    envelope = SourcePayload.from_interaction(_source_interaction(recorder)).to_json()
    assert set(envelope) == {"source", "body"}
    for invented in ("records", "record_count", "structure", "candidate", "rows"):
        assert invented not in json.dumps(envelope)


# ---------------------------------------------------------------------------
# Success
# ---------------------------------------------------------------------------


def test_source_data_reaches_the_destination(recorder: Recorder, root: Path):
    destination = create_connection(
        Records.local(root), Connection(id="pending", name="Receiver", type="http",
                          config={"url": f"{RECEIVER}/ingest"}))
    payload = SourcePayload.from_interaction(_source_interaction(recorder))

    seen: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(json.loads(request.content))
        return httpx.Response(200, json={"ok": True})

    with _client(recorder, transport=httpx.MockTransport(handler)) as client:
        result = deliver(destination=destination, payloads=[payload], client=client)

    assert result.state == "delivered"
    assert result.ok is True
    assert (result.attempted, result.delivered, result.failures) == (1, 1, [])

    # The receiver can prove what it received.
    assert len(seen) == 1
    assert seen[0]["body"] == BODY
    assert seen[0]["source"]["interaction_id"] == payload.interaction_id


def test_each_recorded_response_is_one_request(recorder: Recorder, root: Path):
    """One request per payload. Batching is a decision with no evidence yet."""
    destination = create_connection(
        Records.local(root), Connection(id="pending", name="Receiver", type="http",
                          config={"url": f"{RECEIVER}/ingest"}))
    payloads = [
        SourcePayload.from_interaction(_source_interaction(recorder, body=[{"id": i}]))
        for i in range(3)
    ]
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(200)

    with _client(recorder, transport=httpx.MockTransport(handler)) as client:
        result = deliver(destination=destination, payloads=payloads, client=client)

    assert calls == 3
    assert (result.attempted, result.delivered) == (3, 3)


def test_the_delivery_is_recorded_in_the_evidence_tree(
    recorder: Recorder, root: Path
):
    """The destination half of a run is evidence like the source half.

    Distinguishable by the experiment it was recorded under, so one run
    directory holding both stays readable.
    """
    destination = create_connection(
        Records.local(root), Connection(id="pending", name="Receiver", type="http",
                          config={"url": f"{RECEIVER}/ingest"}))
    payload = SourcePayload.from_interaction(_source_interaction(recorder))

    with _client(
        recorder,
        transport=httpx.MockTransport(lambda r: httpx.Response(200)),
    ) as client:
        deliver(destination=destination, payloads=[payload], client=client)
    recorder.finalise({}, ["basic", DELIVERY_EXPERIMENT])

    written = [
        json.loads(line)
        for line in (recorder.dir / "interactions.jsonl").read_text("utf-8").splitlines()
        if line.strip()
    ]
    kinds = {i["experiment_id"] for i in written}
    assert kinds == {"basic", DELIVERY_EXPERIMENT}
    delivery = next(i for i in written if i["experiment_id"] == DELIVERY_EXPERIMENT)
    assert delivery["request"]["method"] == "POST"


# ---------------------------------------------------------------------------
# Q5 — failure
# ---------------------------------------------------------------------------


def test_a_destination_failure_cannot_be_reported_as_success(
    recorder: Recorder, root: Path
):
    """Source succeeded. Destination answered 500. The execution is not ok.

    The state a single boolean destroys, and the one §16 of the brief is about.
    """
    destination = create_connection(
        Records.local(root), Connection(id="pending", name="Receiver", type="http",
                          config={"url": f"{RECEIVER}/ingest"}))
    interaction = _source_interaction(recorder)
    assert interaction.response.status == 200  # the source half really did work

    payload = SourcePayload.from_interaction(interaction)
    with _client(
        recorder,
        transport=httpx.MockTransport(lambda r: httpx.Response(500, text="boom")),
    ) as client:
        result = deliver(destination=destination, payloads=[payload], client=client)

    assert result.ok is False
    assert result.state == "failed"
    assert result.delivered == 0
    assert result.attempted == 1
    assert result.failures[0].status == 500
    assert "500" in result.failures[0].detail


def test_a_partial_delivery_is_neither_success_nor_total_failure(
    recorder: Recorder, root: Path
):
    """Which ones landed is the fact a retry policy would need. It is kept."""
    destination = create_connection(
        Records.local(root), Connection(id="pending", name="Receiver", type="http",
                          config={"url": f"{RECEIVER}/ingest"}))
    payloads = [
        SourcePayload.from_interaction(_source_interaction(recorder, body=[{"id": i}]))
        for i in range(3)
    ]
    seen = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal seen
        seen += 1
        return httpx.Response(500) if seen == 2 else httpx.Response(200)

    with _client(recorder, transport=httpx.MockTransport(handler)) as client:
        result = deliver(destination=destination, payloads=payloads, client=client)

    assert result.state == "partial"
    assert result.ok is False
    assert (result.delivered, len(result.failures)) == (2, 1)
    assert result.failures[0].payload.interaction_id == payloads[1].interaction_id


def test_a_transport_failure_is_a_failure_not_an_absence(
    recorder: Recorder, root: Path
):
    destination = create_connection(
        Records.local(root), Connection(id="pending", name="Receiver", type="http",
                          config={"url": f"{RECEIVER}/ingest"}))
    payload = SourcePayload.from_interaction(_source_interaction(recorder))

    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("connection refused")

    with _client(recorder, transport=httpx.MockTransport(handler)) as client:
        result = deliver(destination=destination, payloads=[payload], client=client)

    assert result.ok is False
    assert result.state == "failed"
    assert result.failures[0].status is None
    assert "refused" in result.failures[0].detail


def test_delivering_nothing_is_not_success(recorder: Recorder, root: Path):
    """An execution that found nothing to deliver has delivered nothing.

    Calling that ok is how a broken extraction becomes a green pipeline.
    """
    destination = create_connection(
        Records.local(root), Connection(id="pending", name="Receiver", type="http",
                          config={"url": f"{RECEIVER}/ingest"}))
    with _client(recorder) as client:
        result = deliver(destination=destination, payloads=[], client=client)

    assert result.ok is False
    assert result.state == "nothing_to_deliver"


def test_a_destination_the_envelope_refuses_aborts_rather_than_failing(
    recorder: Recorder, root: Path
):
    """Refused before sending is not the same as attempted and rejected.

    The host allowlist governs a destination exactly as it governs a source.
    """
    destination = create_connection(
        Records.local(root), Connection(id="pending", name="Elsewhere", type="http",
                          config={"url": "https://elsewhere.invalid/ingest"}))
    payload = SourcePayload.from_interaction(_source_interaction(recorder))

    with _client(recorder) as client:
        result = deliver(destination=destination, payloads=[payload], client=client)

    assert result.state == "aborted"
    assert result.ok is False
    assert result.attempted == 0          # nothing was sent
    assert "elsewhere.invalid" in result.aborted


def test_a_destination_with_no_url_aborts_before_anything_is_sent(
    recorder: Recorder, root: Path
):
    destination = create_connection(
        Records.local(root), Connection(id="pending", name="Unconfigured", type="http"))
    with _client(recorder) as client:
        result = deliver(
            destination=destination,
            payloads=[SourcePayload.from_interaction(_source_interaction(recorder))],
            client=client,
        )
    assert result.state == "aborted"
    assert "no url" in result.aborted


# ---------------------------------------------------------------------------
# Q4 — authentication reuse
# ---------------------------------------------------------------------------


def test_a_destination_names_a_reference_and_a_request_names_a_connection(root: Path):
    """The claim this phase retired, stated as what replaced it.

    One AuthProfile used to answer a source API *and* a destination — the point
    being that authentication is one idea across the pipeline. It is not: an API
    is authenticated by a scheme, and a warehouse by a user and a password. So a
    request calls through an ``api`` connection that carries the scheme, a
    destination names a secret reference, and neither borrows the other's
    shape -- both are connections, and that is the one entity (Proposal 0018).
    """
    caller = create_connection(
        Records.local(root), Connection(id="pending", name="Company Key", direction="api",
                         type="api", config={"api": "demo", "auth": "api_key_header",
                                             "parameter": "X-API-Key"},
                         secret_ref="env:COMPANY_KEY"))
    destination = create_connection(
        Records.local(root), Connection(id="pending", name="Sink", direction="destination",
                         type="http", config={"url": "https://sink.invalid"},
                         secret_ref="env:COMPANY_KEY"))

    assert destination.secret_ref == "env:COMPANY_KEY"
    assert "auth_profile_id" not in Connection.model_fields
    # The same *reference* can still serve both, which was the useful half of
    # the original claim -- it is the entity that stopped being two.
    assert caller.secret_ref == destination.secret_ref



def test_a_destination_holds_a_reference_never_a_credential(root: Path):
    records = Records.local(root)
    create_connection(
        records, Connection(id="pending", name="Receiver", type="http",
                            config={"url": f"{RECEIVER}/ingest"},
                            secret_ref="env:COMPANY_KEY"))
    # The row is the record; this is what an export of it says.
    written = dump_connection(load_connection(records, "receiver"))
    assert "secret_ref: env:COMPANY_KEY" in written  # the reference is safe to export

    # Checked against the data, not the file: the header comment explains that a
    # password is never stored here, and a literal scan of the whole text would
    # be tripped by the explanation rather than by a leak.
    data = "\n".join(line for line in written.splitlines()
                     if not line.startswith("#"))
    for leaked in ("token", "password", "X-API-Key: "):
        assert leaked not in data


def test_no_second_authentication_model_was_introduced():
    """One credential shape, the connection's. No warehouse variant, no profile beside it.

    The original property was "no SourceAuthProfile, no DestinationAuthProfile"
    — one model for both sides. The resolution went the other way: a warehouse
    stopped using the model at all rather than gaining a parallel one. Both
    readings forbid the same thing, which is a second authentication *entity*.
    """
    import lab.connections as connections_pkg
    import lab.destinations as destinations_pkg

    for invented in ("DestinationAuthProfile", "SourceAuthProfile", "DestinationAuth",
                     "ConnectionAuthProfile", "WarehouseCredential"):
        assert not hasattr(destinations_pkg, invented)
        assert not hasattr(connections_pkg, invented)

    # A connection names a reference and holds nothing else credential-shaped.
    assert "secret_ref" in Connection.model_fields
    assert not any(f.startswith("auth_") for f in Connection.model_fields)


# ---------------------------------------------------------------------------
# The destination itself
# ---------------------------------------------------------------------------


def test_a_destination_needs_only_a_url_for_this_experiment(root: Path):
    """Q3: the smallest configuration that ran the experiment."""
    destination = create_connection(
        Records.local(root), Connection(id="pending", name="Receiver", type="http",
                          config={"url": f"{RECEIVER}/ingest"}))
    assert destination.config == {"url": f"{RECEIVER}/ingest"}
    assert load_connection(Records.local(root), "receiver").config["url"] == f"{RECEIVER}/ingest"


def test_a_destination_id_is_rejected_rather_than_suffixed(root: Path):
    """Chosen for safety, not settled by evidence — see the registry docstring."""
    create_connection(Records.local(root), Connection(id="pending", name="Receiver"))
    with pytest.raises(ConnectionError_, match="already exists"):
        create_connection(Records.local(root), Connection(id="pending", name="receiver"))
    assert len(load_connections(Records.local(root)).connections) == 1
