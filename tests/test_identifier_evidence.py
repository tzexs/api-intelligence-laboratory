"""Phase 3.6: what do real APIs actually tell us about entity identity?

An experiment, in the idiom of Phases 3.2 to 3.5. Every assertion is a
measurement. No production code changed, and ``identifier_paths`` is measured as
it stands rather than improved.

Phase 3.5 ended by nominating :meth:`Structure.identifier_paths` as the only
signal that separated two real ambiguous candidates, on a sample of two. This
phase asks the corpus whether that holds, and the short answer is that the
mechanism is much weaker than one endpoint made it look.

What ``identifier_paths`` actually claims, established by probe rather than by
reading (:func:`test_what_the_mechanism_actually_requires`):

* the path must sit inside a collapsed array, so a ``single_object`` candidate
  can never have an identifier at all;
* at least two sampled values are required, so a one-row response has none;
* only ``string`` and ``integer`` survive the type filter -- ISO timestamps and
  plain dates are typed ``timestamp`` and excluded, floats and booleans excluded,
  but **epoch integers, URLs and names are all eligible**;
* **coverage is not considered**: a field present on 2 of 200 records with 2
  distinct values is an identifier;
* values are compared as ``str``, so ``1`` and ``"1"`` collide;
* and ``_samples`` is capped at 200 values per path.

That last one is not hypothetical. :func:`test_the_two_hundred_sample_cap_produces_a_real_false_positive`
shows Open Charge Map's ``$.Operators[].Title`` claimed as an identifier because
its only duplicate pair sits at indices 383 and 384, beyond the cap.

The three results that matter most:

:func:`test_identifier_claims_decay_with_sample_size` -- on real data, two of the
three fields claimed at n=5 for ``DataProviders`` are false, and the truth only
appears at n=100.

:func:`test_real_parent_scoped_keys_look_globally_unique_by_window_luck` -- Elexon
``settlementPeriod`` and ``forecastWeek`` are unique in their responses only
because the requested window happens not to wrap. They are parent-scoped keys
wearing a global-key disguise, and the corpus contains several.

:func:`test_both_poi_candidates_have_strong_identifiers` -- section 19. Where
identifier evidence was supposed to help most, both competing candidates have
identifiers, so it cannot choose between them either.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any

import pytest

from lab.bench.inspect import Structure, inspect_body
from lab.bench.registry import load_endpoint
from lab.extract.responses import detect_type
from tests.conftest import REPO_ROOT
from tests.evidence_snapshot import snapshot_runs

# ---------------------------------------------------------------------------
# Ground truth, measured independently of what the mechanism claims
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class FieldEvidence:
    """Section 7: the numbers under the boolean.

    ``identifier_paths`` answers yes or no. This answers with the counts it
    collapsed, so "unique" and "unique among the three records that had it" stop
    being the same statement.
    """

    field: str
    records: int
    present: int
    non_null: int
    unique_non_null: int
    types: tuple[str, ...]

    @property
    def coverage(self) -> float:
        return self.present / self.records if self.records else 0.0

    @property
    def uniqueness(self) -> float:
        """Uniqueness *among non-null values*, which is the honest denominator."""
        return self.unique_non_null / self.non_null if self.non_null else 0.0

    @property
    def duplicates(self) -> int:
        return self.non_null - self.unique_non_null

    @property
    def complete_and_unique(self) -> bool:
        return (self.present == self.records
                and self.non_null == self.records
                and self.unique_non_null == self.records)


def _scalar_leaves(record: Any, prefix: str = "") -> dict[str, Any]:
    """Scalar fields of one record, nested objects flattened with dots.

    Mirrors what the inspector samples: it descends objects and stops at lists,
    so the field names here line up with ``identifier_paths`` output.
    """
    out: dict[str, Any] = {}
    if not isinstance(record, dict):
        return out
    for key, value in record.items():
        name = f"{prefix}{key}"
        if isinstance(value, dict):
            out.update(_scalar_leaves(value, f"{name}."))
        elif not isinstance(value, list):
            out[name] = value
    return out


def measure(records: list[Any]) -> dict[str, FieldEvidence]:
    total = len(records)
    collected: dict[str, dict[str, Any]] = {}
    for record in records:
        for field, value in _scalar_leaves(record).items():
            entry = collected.setdefault(field, {"present": 0, "values": [], "types": set()})
            entry["present"] += 1
            entry["types"].add(detect_type(value).value)
            if value is not None:
                entry["values"].append(value)
    return {
        field: FieldEvidence(
            field=field,
            records=total,
            present=entry["present"],
            non_null=len(entry["values"]),
            unique_non_null=len({str(v) for v in entry["values"]}),
            types=tuple(sorted(entry["types"])),
        )
        for field, entry in collected.items()
    }


def records_at(body: Any, candidate_path: str) -> list[Any]:
    """The records a candidate path names, resolved out of a real body."""
    steps: list[str] = []
    token, rest, index = "", candidate_path[1:], 0
    while index < len(rest):
        if rest[index] == ".":
            if token:
                steps.append(token)
            token, index = "", index + 1
        elif rest.startswith("[]", index):
            if token:
                steps.append(token)
            token, index = "", index + 2
            steps.append("[]")
        else:
            token, index = token + rest[index], index + 1
    if token:
        steps.append(token)

    current: list[Any] = [body]
    for step in steps:
        following: list[Any] = []
        for value in current:
            if step == "[]":
                if isinstance(value, list):
                    following.extend(value)
            elif isinstance(value, dict) and step in value:
                following.append(value[step])
        current = following

    records: list[Any] = []
    for value in current:
        if isinstance(value, list):
            records.extend(value)
    return records


def claimed_for(structure: Structure, candidate_path: str) -> list[str]:
    """Identifier paths the mechanism claims on this candidate's own records."""
    depth = candidate_path.count("[]") + 1
    return [p for p in structure.identifier_paths()
            if p.startswith(f"{candidate_path}[].") and p.count("[]") == depth]


# ---------------------------------------------------------------------------
# Reading the corpus -- read-only, cached, one pass
# ---------------------------------------------------------------------------


def _jsonl(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text("utf-8").splitlines() if line.strip()]


@lru_cache(maxsize=1)
def recorded() -> dict[str, dict[str, Any]]:
    out: dict[str, dict[str, Any]] = {}
    for api_dir in sorted(p for p in (REPO_ROOT / "evidence").iterdir() if p.is_dir()):
        for run in snapshot_runs(api_dir):
            interactions = {i["id"]: i for i in _jsonl(run / "interactions.jsonl")}
            for observation in _jsonl(run / "observations.jsonl"):
                endpoint_id = observation.get("endpoint_id")
                if not endpoint_id:
                    continue
                for interaction_id in observation.get("interaction_ids") or []:
                    response = (interactions.get(interaction_id) or {}).get("response") or {}
                    if response.get("status") == 200 and response.get("json_body") is not None:
                        out.setdefault(f"{api_dir.name}/{endpoint_id}", {}).setdefault(
                            interaction_id, response["json_body"])
    return out


def one_body(key: str) -> Any:
    bodies = recorded().get(key)
    if not bodies:
        pytest.skip(f"no recorded 200 for {key}")
    return next(iter(bodies.values()))


def documented(api_id: str, endpoint_id: str) -> list[str]:
    path = REPO_ROOT / "corpus" / api_id / "endpoints" / f"{endpoint_id}.yaml"
    if not path.exists():
        pytest.skip(f"{api_id}/{endpoint_id} is not in this corpus")
    return load_endpoint(path, api_id).documented_field_paths()


# ---------------------------------------------------------------------------
# Section 5 -- what the mechanism actually requires
# ---------------------------------------------------------------------------


def test_what_the_mechanism_actually_requires():
    """Section 5, established by probe. Six behaviours, three of them surprising."""
    def ids(body):
        return inspect_body(body).identifier_paths()

    # 1. Must be inside an array. A single-object candidate can never qualify.
    root = inspect_body({"id": 1, "name": "x"})
    assert root.candidates[0].kind == "single_object"
    assert root.identifier_paths() == []

    # 2. Needs at least two sampled values.
    assert ids({"d": [{"id": 1}]}) == []
    assert ids({"d": [{"id": 1}, {"id": 2}]}) == ["$.d[].id"]

    # 3. Type filter: timestamps and dates out, epoch integers and URLs in.
    assert ids({"d": [{"t": "2026-08-01T00:00:00Z"}, {"t": "2026-08-02T00:00:00Z"}]}) == []
    assert ids({"d": [{"t": "2026-08-01"}, {"t": "2026-08-02"}]}) == []
    assert ids({"d": [{"v": 1.5}, {"v": 2.5}]}) == []
    assert ids({"d": [{"b": True}, {"b": False}]}) == []
    assert ids({"d": [{"t": 1690000000}, {"t": 1690000001}]}) == ["$.d[].t"]
    assert ids({"d": [{"u": "https://x/1"}, {"u": "https://x/2"}]}) == ["$.d[].u"]

    # 4. Coverage is not considered at all.
    sparse = {"d": [{"i": n, **({"ref": f"r{n}"} if n < 2 else {})} for n in range(200)]}
    assert "$.d[].ref" in ids(sparse)  # present on 2 records of 200

    # 5. Values are compared as strings, so 1 and "1" collide.
    assert ids({"d": [{"k": 1}, {"k": "1"}]}) == []

    # 6. One null is a distinct value; two nulls collide.
    assert ids({"d": [{"r": "a"}, {"r": "b"}, {"r": None}]}) == ["$.d[].r"]
    assert ids({"d": [{"r": "a"}, {"r": "b"}, {"r": None}, {"r": None}]}) == []


def test_the_two_hundred_sample_cap_produces_a_real_false_positive():
    """Sections 8 and 9, on real data. The sharpest defect found.

    ``_walk`` stores at most 200 sampled values per path. Open Charge Map lists
    982 operators; two of them share the title "EVPower (MY)" at indices 383 and
    384. Both duplicates fall beyond the cap, so the mechanism sees 200 distinct
    values and reports ``Title`` as an identifier for a field that is not unique.

    ``ID`` on the same records genuinely is unique across all 982. So the response
    contains a true identifier and a false one, reported identically.
    """
    body = one_body("open_charge_map/get__referencedata")
    operators = body["Operators"]
    assert len(operators) == 982

    titles = [o["Title"] for o in operators]
    assert len(set(titles)) == 981
    duplicated = next(t for t in titles if titles.count(t) > 1)
    assert [i for i, t in enumerate(titles) if t == duplicated] == [383, 384]
    assert len(set(titles[:200])) == 200  # unique within the cap

    structure = inspect_body(body, status=200)
    claimed = claimed_for(structure, "$.Operators")
    assert "$.Operators[].Title" in claimed  # false
    assert "$.Operators[].ID" in claimed     # true

    ground_truth = measure(operators)
    assert not ground_truth["Title"].complete_and_unique
    assert ground_truth["Title"].duplicates == 1
    assert ground_truth["ID"].complete_and_unique


# ---------------------------------------------------------------------------
# Sections 6, 7 -- the corpus-wide survey
# ---------------------------------------------------------------------------


def test_corpus_wide_identifier_survey():
    """Section 6. How much of the corpus has anything identifier-shaped at all.

    104 candidates across 88 recorded endpoints. **66 have no identifier path**,
    and the reasons are structural rather than accidental: every ``empty_array``,
    ``single_object``, ``columnar`` and ``positional_tuple`` candidate is excluded
    by construction, plus 35 object lists whose fields all repeat.

    So identifier evidence is absent for roughly two candidates in three, before
    any question of whether the ones it finds are trustworthy.
    """
    with_ids, without_ids = 0, 0
    kinds_without: dict[str, int] = {}
    kinds_all: dict[str, int] = {}

    for _key, per_call in sorted(recorded().items()):
        structure = inspect_body(next(iter(per_call.values())), status=200)
        for candidate in structure.candidates:
            kinds_all[candidate.kind] = kinds_all.get(candidate.kind, 0) + 1
            if claimed_for(structure, candidate.path):
                with_ids += 1
            else:
                without_ids += 1
                kinds_without[candidate.kind] = kinds_without.get(candidate.kind, 0) + 1

    assert with_ids + without_ids == 104
    assert (with_ids, without_ids) == (38, 66)
    assert kinds_all == {"empty_array": 14, "object_list": 73,
                         "single_object": 14, "columnar": 2, "positional_tuple": 1}
    # Only object lists ever produce one; every other kind produces none.
    assert kinds_without["object_list"] == 35
    for kind in ("empty_array", "single_object", "columnar", "positional_tuple"):
        assert kinds_without[kind] == kinds_all[kind]


def test_most_claimed_identifiers_are_complete_and_unique_and_four_are_not():
    """Section 7. Ground truth behind all 88 claimed identifier fields.

    84 of 88 are present on every record, non-null and genuinely unique. The four
    exceptions are the interesting ones: three are Elexon fields present on half
    or three-quarters of the records, and the fourth is the sample-cap false
    positive.
    """
    imperfect = []
    total_claimed = 0
    for key, per_call in sorted(recorded().items()):
        body = next(iter(per_call.values()))
        structure = inspect_body(body, status=200)
        for candidate in structure.candidates:
            if candidate.kind != "object_list":
                continue
            ground_truth = measure(records_at(body, candidate.path))
            for path in claimed_for(structure, candidate.path):
                field = path[len(candidate.path) + 3:]
                total_claimed += 1
                evidence = ground_truth.get(field)
                if evidence and not evidence.complete_and_unique:
                    imperfect.append((key, field, evidence.present, evidence.records,
                                      evidence.unique_non_null))

    assert total_claimed == 88
    assert sorted(imperfect) == [
        ("elexon/get__remit", "affectedUnitEIC", 3, 4, 3),
        ("elexon/get__remit", "durationUncertainty", 2, 4, 2),
        ("elexon/get__remit", "relatedInformation", 2, 4, 2),
        ("open_charge_map/get__referencedata", "Title", 982, 982, 981),
    ]


def test_coverage_is_invisible_to_the_mechanism_on_real_data():
    """Sections 12 and 18. Half-covered fields are called identifiers.

    Elexon REMIT has four records. ``durationUncertainty`` appears on two of them
    and ``relatedInformation`` on two. Both are reported as identifiers, on the
    strength of two values each.
    """
    body = one_body("elexon/get__remit")
    structure = inspect_body(body, status=200)
    ground_truth = measure(body["data"])

    for field in ("durationUncertainty", "relatedInformation"):
        evidence = ground_truth[field]
        assert evidence.records == 4 and evidence.present == 2
        assert evidence.coverage == 0.5
        assert evidence.uniqueness == 1.0  # unique among the two that had it
        assert f"$.data[].{field}" in structure.identifier_paths()

    assert ground_truth["affectedUnitEIC"].coverage == 0.75
    # And the honest reading: uniqueness of 1.0 over n=2 is not evidence of much.
    assert ground_truth["durationUncertainty"].non_null == 2


# ---------------------------------------------------------------------------
# Sections 8, 9 -- sample size and false identifiers
# ---------------------------------------------------------------------------


def test_identifier_claims_decay_with_sample_size():
    """Section 8, on the real collections large enough to subsample.

    ``DataProviders`` claims ID, Title and WebsiteURL at n=5 and holds that
    through n=25. At n=50 Title falls away; at n=100 WebsiteURL does. Only ``ID``
    survives the full 58 records -- so **two of three claims at n=5 were false**,
    and Phase 3.5's warning about five-record samples is now a number.
    """
    body = one_body("open_charge_map/get__referencedata")

    def claims(collection: str, n: int) -> list[str]:
        sub = {collection: body[collection][:n]}
        return sorted(p.rsplit(".", 1)[-1] for p in inspect_body(sub).identifier_paths())

    assert claims("DataProviders", 5) == ["ID", "Title", "WebsiteURL"]
    assert claims("DataProviders", 25) == ["ID", "Title", "WebsiteURL"]
    assert claims("DataProviders", 50) == ["ID", "WebsiteURL"]
    assert claims("DataProviders", 58) == ["ID"]

    # ConnectionTypes loses one of three between n=5 and n=10.
    assert claims("ConnectionTypes", 5) == ["FormalName", "ID", "Title"]
    assert claims("ConnectionTypes", 10) == ["ID", "Title"]
    assert claims("ConnectionTypes", 43) == ["ID", "Title"]

    # Countries is stable, so decay is a property of the data and not universal.
    assert claims("Countries", 5) == claims("Countries", 250) == ["ID", "ISOCode", "Title"]


def test_real_measurement_values_are_claimed_as_identifiers():
    """Section 9. The clearest false positives in the corpus are not names.

    Elexon's weekly demand forecast reports 51 rows of megawatt readings.
    ``nationalDemand`` and ``transmissionSystemDemand`` are integers that happen
    never to repeat across a smoothly varying curve, so both are reported as
    identifiers. They are measurements -- the quantity the endpoint exists to
    return -- and nothing about them identifies anything.
    """
    body = one_body("elexon/get__forecast_demand_weekly")
    rows = body["data"]
    structure = inspect_body(body, status=200)
    claimed = {p.rsplit(".", 1)[-1] for p in structure.identifier_paths()}

    assert len(rows) == 51
    assert {"nationalDemand", "transmissionSystemDemand"} <= claimed

    ground_truth = measure(rows)
    for field in ("nationalDemand", "transmissionSystemDemand"):
        assert ground_truth[field].complete_and_unique  # genuinely unique
        assert ground_truth[field].types == ("integer",)

    # The same pattern on wind generation: the measured MW value as "identifier".
    wind = one_body("elexon/get__forecast_generation_wind_latest")
    assert "generation" in {p.rsplit(".", 1)[-1]
                            for p in inspect_body(wind, status=200).identifier_paths()}


def test_accidentally_unique_names_and_urls_on_real_records():
    """Section 9, the name and URL cases, both real.

    Five charging points have five distinct street addresses, so every address
    field is "unique". ``AddressInfo.Title``, ``AddressLine1``, ``Postcode`` and
    ``StateOrProvince`` are all reported as identifiers of the POI records.
    """
    structure = inspect_body(one_body("open_charge_map/get__poi"), status=200)
    claimed = set(structure.identifier_paths())

    for field in ("Title", "AddressLine1", "Postcode", "StateOrProvince"):
        assert f"$[].AddressInfo.{field}" in claimed
    assert "$[].ID" in claimed and "$[].UUID" in claimed

    # Five records. Every one of those claims rests on five values.
    assert len(one_body("open_charge_map/get__poi")) == 5

    # And a real URL claimed as an identifier, which n=58 later refutes.
    providers = one_body("open_charge_map/get__referencedata")["DataProviders"]
    assert "$.DataProviders[].WebsiteURL" in inspect_body(
        {"DataProviders": providers[:25]}).identifier_paths()
    assert not measure(providers)["WebsiteURL"].complete_and_unique


def test_field_names_do_not_predict_identifier_behaviour():
    """Section 10. The same field name behaves oppositely on two real endpoints.

    ``documentId`` is unique across all 25 rows of ``ATL``, and takes a **single
    value across all 48 rows** of ``DATL`` -- where it is the parent document the
    rows belong to, not their identity.
    """
    atl = one_body("elexon/get__datasets_ATL")["data"]
    datl = one_body("elexon/get__datasets_DATL")["data"]

    assert measure(atl)["documentId"].complete_and_unique
    assert measure(datl)["documentId"].unique_non_null == 1
    assert measure(datl)["documentId"].records == 48

    assert "$.data[].documentId" in inspect_body(
        one_body("elexon/get__datasets_ATL"), status=200).identifier_paths()
    assert "$.data[].documentId" not in inspect_body(
        one_body("elexon/get__datasets_DATL"), status=200).identifier_paths()


# ---------------------------------------------------------------------------
# Sections 12, 13 -- parent-scoped and composite keys, in real data
# ---------------------------------------------------------------------------


def test_real_parent_scoped_keys_look_globally_unique_by_window_luck():
    """Sections 12 and 13. The corpus has these, and they are disguised.

    ``settlementPeriod`` numbers the half-hours of a settlement day, 1 to 48. It
    is unique within a day and meaningless across days. Elexon's DATL response
    carries 48 rows spanning two dates -- 46 periods of one day and 2 of the next
    -- so the numbers happen not to collide and the mechanism reports the field as
    an identifier.

    Request one more period and it repeats. The real key is
    ``(settlementDate, settlementPeriod)``, and nothing in the laboratory can
    express a two-field key.
    """
    body = one_body("elexon/get__datasets_DATL")
    rows = body["data"]
    assert len(rows) == 48

    periods = [r["settlementPeriod"] for r in rows]
    pairs = [(r["settlementDate"], r["settlementPeriod"]) for r in rows]
    assert len(set(periods)) == 48       # apparently a global key
    assert len(set(pairs)) == 48         # and the composite key agrees, here
    dates = {d for d, _p in pairs}
    assert len(dates) == 2               # because the window straddles midnight
    assert sorted(sum(1 for d, _p in pairs if d == date) for date in dates) == [2, 46]

    assert "$.data[].settlementPeriod" in inspect_body(body, status=200).identifier_paths()


def test_a_second_real_parent_scoped_key_with_the_same_disguise():
    """Section 12. ``forecastWeek`` is unique only within ``forecastYear``.

    51 rows: 19 weeks of 2026 and 32 of 2027. Week numbers 34-52 and 1-32 do not
    overlap, so the field looks global. It is not.
    """
    rows = one_body("elexon/get__forecast_demand_weekly")["data"]
    assert len(rows) == 51

    years = {r["forecastYear"] for r in rows}
    assert years == {2026, 2027}
    assert len({r["forecastWeek"] for r in rows}) == 51
    assert len({(r["forecastYear"], r["forecastWeek"]) for r in rows}) == 51
    assert sorted(sum(1 for r in rows if r["forecastYear"] == y) for y in years) == [19, 32]


#: SYNTHETIC. Section 24.6 and 24.7: the same key when the window *does* wrap.
SYNTHETIC_WRAPPED_WINDOW = {"data": [
    {"settlementDate": "2026-08-11", "settlementPeriod": 47, "quantity": 10},
    {"settlementDate": "2026-08-11", "settlementPeriod": 48, "quantity": 11},
    {"settlementDate": "2026-08-12", "settlementPeriod": 47, "quantity": 12},
    {"settlementDate": "2026-08-12", "settlementPeriod": 48, "quantity": 13},
]}


def test_synthetic_the_same_key_stops_looking_unique_when_the_window_wraps():
    """SYNTHETIC. The disguise removed: two days, the same two periods.

    The scoped field now repeats and is correctly not claimed. Nothing was
    reported about it before that was wrong -- the mechanism said "unique in this
    sample" and it was. The evidence changed because the window changed, which is
    the whole hazard.
    """
    structure = inspect_body(SYNTHETIC_WRAPPED_WINDOW)
    ground_truth = measure(SYNTHETIC_WRAPPED_WINDOW["data"])

    assert ground_truth["settlementPeriod"].unique_non_null == 2
    assert ground_truth["settlementPeriod"].records == 4
    assert "$.data[].settlementPeriod" not in structure.identifier_paths()

    # And the true composite key is unique -- expressible in the data, not in the
    # laboratory, which has no representation for a two-field key.
    pairs = {(r["settlementDate"], r["settlementPeriod"])
             for r in SYNTHETIC_WRAPPED_WINDOW["data"]}
    assert len(pairs) == 4

    # The outcome is worse than silence. The real key is now unclaimable and the
    # only field the mechanism does claim is `quantity` -- the measurement. It
    # declined the key and nominated the payload, which is the same failure mode
    # as Elexon's nationalDemand on real data.
    assert structure.identifier_paths() == ["$.data[].quantity"]


#: SYNTHETIC. Section 24.12: child ids unique only within their parent.
SYNTHETIC_PARENT_SCOPED_CHILD = {"customers": [
    {"customer_id": 1, "orders": [{"order_no": 1, "total": 10},
                                  {"order_no": 2, "total": 20}]},
    {"customer_id": 2, "orders": [{"order_no": 1, "total": 30},
                                  {"order_no": 2, "total": 40}]},
]}


def test_synthetic_child_key_unique_within_parent_is_not_claimed():
    """SYNTHETIC. ``order_no`` restarts per customer, so it repeats globally.

    The mechanism correctly declines it -- and declines it for the right reason
    only by luck: it flattens all children of all parents into one pool, which
    happens to expose the collision here and would hide it if each parent had one
    child.
    """
    structure = inspect_body(SYNTHETIC_PARENT_SCOPED_CHILD)
    assert [c.path for c in structure.candidates] == [
        "$.customers", "$.customers[].orders"]
    assert "$.customers[].orders[].order_no" not in structure.identifier_paths()
    assert "$.customers[].customer_id" in structure.identifier_paths()

    # One child each and the same scoped key is claimed, wrongly.
    thinner = {"customers": [{"customer_id": 1, "orders": [{"order_no": 1}]},
                             {"customer_id": 2, "orders": [{"order_no": 1}]}]}
    assert "$.customers[].orders[].order_no" not in inspect_body(thinner).identifier_paths()
    one_each = {"customers": [{"customer_id": 1, "orders": [{"order_no": 1}]},
                              {"customer_id": 2, "orders": [{"order_no": 2}]}]}
    assert "$.customers[].orders[].order_no" in inspect_body(one_each).identifier_paths()


# ---------------------------------------------------------------------------
# Sections 11, 19, 21 -- nested candidates and the two real cases
# ---------------------------------------------------------------------------


def test_both_poi_candidates_have_strong_identifiers():
    """Section 19, and the answer to what Phase 3.5 hoped for.

    Phase 3.5 nominated identifier evidence because it separated Open Charge Map's
    nested collection from Elexon's. On the case that actually needed
    disambiguating -- ``$`` against ``$[].Connections`` -- **both** candidates have
    identifiers, so it separates nothing.

    Worse, the parent's identifier list is mostly address fields that n=5 made
    look unique. The one measurement that discriminated in Phase 3.5 discriminates
    here in the wrong direction.
    """
    body = one_body("open_charge_map/get__poi")
    structure = inspect_body(body, status=200)

    outer = claimed_for(structure, "$")
    inner = claimed_for(structure, "$[].Connections")
    assert "$[].ID" in outer and "$[].UUID" in outer
    assert inner == ["$[].Connections[].ID"]

    # Ground truth: both are genuinely unique in this sample.
    assert measure(body)["ID"].complete_and_unique
    connectors = records_at(body, "$[].Connections")
    assert measure(connectors)["ID"].complete_and_unique
    assert len(connectors) == 5

    # Both candidates have identifiers, so identifier evidence cannot choose.
    assert bool(outer) and bool(inner)


def test_elexon_nested_collection_has_no_identifier_of_any_kind():
    """Section 11. The Phase 3.5 asymmetry, re-measured with the counts.

    ``outageProfile`` rows are ``{startTime, endTime, capacity}``. The two times
    are typed ``timestamp`` and excluded by the filter; ``capacity`` is a float and
    excluded too. So the absence has two independent causes and is not simply
    "nothing was unique".
    """
    body = one_body("elexon/get__remit")
    structure = inspect_body(body, status=200)
    assert claimed_for(structure, "$.data[].outageProfile") == []

    profile = records_at(body, "$.data[].outageProfile")
    assert len(profile) == 14
    ground_truth = measure(profile)
    assert set(ground_truth) == {"startTime", "endTime", "capacity"}
    assert ground_truth["startTime"].types == ("timestamp",)
    assert ground_truth["capacity"].types == ("number",)
    # startTime IS unique across the fourteen entries -- it is excluded by type,
    # not by repetition. A different filter would have claimed it.
    assert ground_truth["startTime"].complete_and_unique


def test_neither_nested_collection_carries_its_parent_key():
    """Section 11 and section 21. Containment says related; identifiers say orphan.

    A connector row has its own ``ID`` and nothing naming the charging point. An
    outage-profile row has neither. So identifier evidence tells us something
    containment did not: whether the child could stand alone *if* the relationship
    were materialised -- and for one of the two the answer is no.
    """
    poi = one_body("open_charge_map/get__poi")
    connector_fields = set(measure(records_at(poi, "$[].Connections")))
    parent_ids = {p["ID"] for p in poi}
    assert "ID" in connector_fields
    assert not any(f for f in connector_fields if "poi" in f.lower() or "parent" in f.lower())
    connectors = records_at(poi, "$[].Connections")
    assert not any(v in parent_ids for c in connectors for v in c.values()
                   if isinstance(v, int) and not isinstance(v, bool))

    remit = one_body("elexon/get__remit")
    assert set(measure(records_at(remit, "$.data[].outageProfile"))) == {
        "startTime", "endTime", "capacity"}


# ---------------------------------------------------------------------------
# Sections 14, 15, 16 -- stability across calls
# ---------------------------------------------------------------------------


def test_identifier_evidence_is_unstable_across_real_repeated_calls():
    """Section 14. The same endpoint yields an identifier, or none, by row count.

    Elexon ``/generation/outturn/current`` was called five times. Three responses
    carried 20 rows and reported ``fuelType`` as the identifier; two carried one
    row and reported nothing, because a single sampled value fails the two-value
    minimum.

    So identifier evidence is not a property of the endpoint. It is a property of
    how much data a particular call returned.
    """
    calls = recorded()["elexon/get__generation_outturn_current"]
    assert len(calls) == 5

    seen = []
    for body in calls.values():
        structure = inspect_body(body, status=200)
        seen.append((len(body), tuple(structure.identifier_paths())))

    assert sorted(seen) == [
        (1, ()), (1, ()),
        (20, ("$[].fuelType",)), (20, ("$[].fuelType",)), (20, ("$[].fuelType",)),
    ]
    assert len({paths for _n, paths in seen}) == 2  # not stable

    # And the field it does claim is a fuel category -- BIOMASS, CCGT, COAL --
    # which is the natural key of a "generation by fuel type" row rather than an
    # entity id. Correct as a key, and not what the word identifier suggests.
    twenty = next(b for b in calls.values() if len(b) == 20)
    assert {"BIOMASS", "CCGT", "COAL"} <= {r["fuelType"] for r in twenty}


def test_identifier_paths_are_stable_where_the_responses_are():
    """Section 14. Two endpoints where repeated calls agree, and why that is weak.

    Both agree because both returned the same body. Stability across identical
    responses is not evidence about the API.
    """
    for key in ("open_charge_map/get__poi", "elexon/get__datasets_ATL_stream"):
        calls = recorded()[key]
        assert len(calls) == 2
        claims = {tuple(inspect_body(b, status=200).identifier_paths())
                  for b in calls.values()}
        assert len(claims) == 1


#: SYNTHETIC. Section 15 and 24.9: the same entity under a different id.
SYNTHETIC_ID_CHANGED = [
    {"rows": [{"id": 1, "sku": "A-100", "price": 10},
              {"id": 2, "sku": "B-200", "price": 10}]},
    {"rows": [{"id": 77, "sku": "A-100", "price": 11},
              {"id": 78, "sku": "B-200", "price": 11}]},
]


def test_synthetic_a_changed_identifier_is_invisible_to_the_mechanism():
    """SYNTHETIC. Not a claim that any API in this corpus behaves this way.

    Two calls. ``id`` is unique in both and its values change completely between
    them, while ``sku`` is unique in both and stable. Both are reported
    identically, in both responses, with nothing distinguishing the field that
    would survive a re-sync from the field that would duplicate every row.

    Establishing that difference needs values compared *across* calls, which no
    part of the laboratory does.
    """
    claims = [tuple(inspect_body(b).identifier_paths()) for b in SYNTHETIC_ID_CHANGED]
    assert claims[0] == claims[1] == ("$.rows[].id", "$.rows[].sku")

    first = {r["id"] for r in SYNTHETIC_ID_CHANGED[0]["rows"]}
    second = {r["id"] for r in SYNTHETIC_ID_CHANGED[1]["rows"]}
    assert first.isdisjoint(second)  # every id changed
    assert ({r["sku"] for r in SYNTHETIC_ID_CHANGED[0]["rows"]}
            == {r["sku"] for r in SYNTHETIC_ID_CHANGED[1]["rows"]})  # skus stable


def test_real_duplicate_identifiers_are_common_and_correctly_declined():
    """Section 16. Repeating id-named fields, and what the repetition means.

    Three different meanings, all in real responses, and the mechanism declines
    all three identically -- which is right, and is also all it can say.
    """
    stack = one_body(
        "elexon/get__balancing_settlement_stack_all_bidOffer_settlementDate_settlementPeriod")
    rows = stack["data"]
    ground_truth = measure(rows)

    # A unit appearing on many stack rows: a dimension, not an identity.
    assert (ground_truth["id"].records, ground_truth["id"].non_null) == (360, 360)
    assert ground_truth["id"].unique_non_null == 95
    # A bid-offer pair number reused across every acceptance: a small enumeration,
    # and one that is null on six rows -- so it is incomplete as well as repeated.
    assert ground_truth["bidOfferPairId"].unique_non_null == 3
    assert ground_truth["bidOfferPairId"].non_null == 354
    assert ground_truth["bidOfferPairId"].types == ("integer", "null")
    # An acceptance id repeated because one acceptance spans several stack rows.
    assert ground_truth["acceptanceId"].unique_non_null == 289

    claimed = inspect_body(stack, status=200).identifier_paths()
    for field in ("id", "bidOfferPairId", "acceptanceId"):
        assert f"$.data[].{field}" not in claimed


# ---------------------------------------------------------------------------
# Sections 20, 23 -- documentation, and ingestion without an identifier
# ---------------------------------------------------------------------------


def test_documentation_says_a_path_exists_and_nothing_about_identity():
    """Section 20. There is no per-field description to read.

    ``ResponseSpec`` carries a response-level ``description`` and a list of
    ``schema_paths``. No per-field description, type or key annotation reaches the
    endpoint definition, so documentation can confirm that ``$.Operators[].ID``
    is declared and cannot say it is the key -- and it declares the false
    ``Title`` in exactly the same way.
    """
    declared = set(documented("open_charge_map", "get__referencedata"))
    assert "$.Operators[].ID" in declared
    assert "$.Operators[].Title" in declared  # the false identifier, equally declared

    from lab.bench.model import ResponseSpec

    fields = set(ResponseSpec.model_fields)
    assert "description" in fields and "schema_paths" in fields
    for absent in ("field_descriptions", "primary_key", "identifiers", "keys"):
        assert absent not in fields


def test_a_candidate_with_no_identifier_can_still_be_perfectly_ingestible():
    """Section 23. The counterexample to "no identifier means cannot ingest".

    Open-Meteo's forecast is a columnar block with no entity id anywhere -- every
    column is timestamps or floats, both excluded. It is also about the most
    ingestible payload in the corpus: ``(time, variable)`` addresses every value
    exactly once, and re-fetching a window replaces it deterministically.

    So absence of an identifier says nothing about ingestibility. It says the
    identity is compositional and lives outside this mechanism's reach.
    """
    body = one_body("open_meteo/get__v1_forecast")
    structure = inspect_body(body, status=200)

    assert [c.kind for c in structure.candidates] == ["columnar"]
    assert structure.identifier_paths() == []

    hourly = body["hourly"]
    assert set(hourly) == {"time", "temperature_2m"}
    assert len(hourly["time"]) == len(hourly["temperature_2m"]) == 48
    assert len(set(hourly["time"])) == 48  # the natural key, unique and unclaimed


# ---------------------------------------------------------------------------
# Section 24 -- remaining synthetic fixtures
# ---------------------------------------------------------------------------


def test_synthetic_perfect_duplicate_and_missing_identifier_cases():
    """SYNTHETIC. Sections 24.1 to 24.3, the three baseline shapes."""
    perfect = inspect_body({"d": [{"id": 1}, {"id": 2}, {"id": 3}]})
    assert perfect.identifier_paths() == ["$.d[].id"]
    assert measure([{"id": 1}, {"id": 2}, {"id": 3}])["id"].complete_and_unique

    duplicated = inspect_body({"d": [{"id": 1}, {"id": 2}, {"id": 1}]})
    assert duplicated.identifier_paths() == []

    missing = [{"id": 1, "ref": "a"}, {"id": 2, "ref": "b"}, {"id": 3}]
    evidence = measure(missing)["ref"]
    assert (evidence.coverage, evidence.uniqueness) == (2 / 3, 1.0)
    assert "$.d[].ref" in inspect_body({"d": missing}).identifier_paths()


def test_synthetic_two_candidates_both_with_strong_identifiers():
    """SYNTHETIC. Section 24.11, as siblings rather than nested.

    The real ``/poi`` case is the nested version. Here two unrelated collections
    each carry a clean id, and identifier evidence again ranks nothing.
    """
    structure = inspect_body({"customers": [{"id": 1}, {"id": 2}],
                              "invoices": [{"id": 10}, {"id": 20}, {"id": 30}]})
    assert claimed_for(structure, "$.customers") == ["$.customers[].id"]
    assert claimed_for(structure, "$.invoices") == ["$.invoices[].id"]
    assert len(structure.candidates) == 2


# ---------------------------------------------------------------------------
# Sections 27.18-21 -- earlier phases intact
# ---------------------------------------------------------------------------


def test_earlier_phase_behaviour_is_unchanged():
    """Phases 3.2 to 3.5, re-asserted. No production code changed."""
    import inspect as py_inspect

    from lab.bench.inspect import RecordCandidate
    from tests.test_documentation_evidence import CORROBORATED, documentary_evidence
    from tests.test_structural_containment import containments

    assert list(py_inspect.signature(inspect_body).parameters) == [
        "body", "status", "content_type", "byte_length"]
    fields = set(RecordCandidate.__dataclass_fields__)
    assert fields == {"path", "kind", "count", "score", "reason", "caveat", "keys"}
    for absent in ("identifier", "key", "identifiers", "primary_key"):
        assert absent not in fields

    # 3.2: cardinality still saturates.
    small = inspect_body({"things": [{"id": i} for i in range(20)]}).candidates[0]
    large = inspect_body({"things": [{"id": i} for i in range(2000)]}).candidates[0]
    assert small.score == large.score

    poi = inspect_body(one_body("open_charge_map/get__poi"), status=200)
    # 3.3: documentation still corroborates both candidates.
    assert len([e for e in documentary_evidence(poi, documented("open_charge_map", "get__poi"))
                if e.verdict == CORROBORATED]) == 2
    # 3.4: two distinct recorded calls.
    assert len(recorded()["open_charge_map/get__poi"]) == 2
    # 3.5: the containment relation is unchanged.
    assert [(c.outer, c.inner) for c in containments(poi)] == [("$", "$[].Connections")]


def test_phase_3_1_destination_boundary_is_still_untouched():
    """Identifiers invented no records[] either."""
    from lab.destinations import SourcePayload

    fields = set(SourcePayload.__dataclass_fields__)
    assert "body" in fields
    for invented in ("records", "dataset", "rows", "candidate", "identifier", "key"):
        assert invented not in fields
