# Findings 0007 — Execution states, and what acting on Findings 0006 cost

**Input:** [Findings 0006](0006-executable-surface-audit.md).
**Suite:** 295 tests (258 before, 37 new), lint clean, baseline v0.3 unchanged.
**Not done:** no Knowledge Model change, no new predicate, no resolver change.

Findings 0006 ended with four recommendations. All four are implemented, and
implementing them produced four new findings that no amount of reading would
have surfaced.

---

## 1. The one boolean became eleven states

`lab/bench/state.py` answers eleven questions separately, each `yes` / `no` /
**`unknown`**, where unknown means *nobody has checked*:

```text
documented · acquired · imported · request_constructible · request_blocked
request_sent · http_success · data_returned · data_empty
response_structurally_understood · unresolved
```

The rule that makes it worth having: **`unknown` never degrades to `no`.** A
2xx nobody inspected reports `data_returned: unknown`, not `no`. Before this,
310 Elexon endpoints would have counted as "returned no data" when the truth
was "nobody counted" — the same conflation that produced Findings 0006 in the
first place, one level down.

The funnel now separates the five reasons an endpoint yields nothing:

| | Elexon | Open-Meteo | OCM | SMARD |
|---|---|---|---|---|
| documented | 318 | **9** | 6 | 3 |
| acquired | 318 | **9** | 6 | 3 |
| imported | 318 | **9** | 6 | 3 |
| **constructible** | **314** | **9** | 3 | 1 |
| blocked | 4 | 0 | 3 | 2 |
| requested | 73 | 9 | 3 | 3 |
| http 2xx | 67 | 9 | 2 | 2 |
| returned data | 13 | 9 | 2 | 2 |
| returned empty | 2 | 0 | 0 | 0 |
| **not counted** | **297** | 0 | 3 | 0 |
| unresolved | 7 | 0 | 1 | 2 |

`not counted` is the honest denominator. 297 Elexon endpoints have answered 2xx
without anyone inspecting the payload, and the interface says so rather than
implying they are empty.

**Corpus totals: 336 documented → 336 acquired → 336 imported → 327
constructible.** Up from 328 imported and 264 constructible.

---

## 2. Elexon: 259 → 314 constructible, from values the provider published

`lab/bench/propose.py` is one function, used by both the planner and the UI so
they cannot disagree about what will be sent. Precedence among documented
sources:

```text
example  →  default  →  enum  →  deterministic generation  →  unresolved
```

Applied to **required parameters and path variables only**. An optional
parameter's example is *offered* in the interface with a "use it" button and
not sent, because quietly adding a filter nobody asked for narrows every
baseline request — the same failure as applying a guessed date window.

15 previously-blocked endpoints were probed with their own documented examples:
**15/15 returned HTTP 200**, 11 with records, 2 empty, 2 too large to inspect
(§5). Examples of endpoints that moved from blocked to investigable:

```text
GET /balancing/dynamic/rates          bmUnit=DRAXX-1  snapshotAt=2022-09-01T00:00Z
GET /balancing/settlement/stack/all/{bidOffer}/{settlementDate}/{settlementPeriod}
GET /datasets/B1610                   settlementDate=…  settlementPeriod=10
GET /remit/list/by-publish
GET /forecast/generation/wind/latest
```

The four that remain blocked are the four Findings 0006 identified as genuinely
unfillable, and they stay blocked — correctly. Nothing invents a value.

---

## 3. Open-Meteo: 1 → 9, and the gap was not the only problem

The eight missing specifications were acquired through `lab acquire`, hashed and
provenanced like any other source. That part was four lines of `sources:`.

**Then six of the nine returned HTTP 404.** Open-Meteo's specifications declare
no `servers` at all, so every operation fell back to the corpus `base_url` —
and seven of the nine are served from their own subdomain:

```text
marine-api.open-meteo.com · flood-api.open-meteo.com · climate-api.open-meteo.com
archive-api.open-meteo.com · air-quality-api.open-meteo.com
ensemble-api.open-meteo.com · seasonal-api.open-meteo.com
```

Nothing documentary states this. Each host was established by a request. The fix
is `runtime.server` per endpoint — operator configuration, preserved across
re-import, with the 404 that forced it recorded in the file.

**Then five of the nine returned HTTP 400**, all with the identical message
already recorded for `/v1/forecast` in Findings 0005: `forecast_days` is
mutually exclusive with `start_date`/`end_date`. One constraint, six operations,
five hosts.

**Result: 9/9 return 200, 7/9 carry columnar multi-record data.**

---

## 4. Constraints: declared, checked, never enforced

`lab/bench/constraints.py` supports three kinds, each forced by a real
rejection: `mutually_exclusive`, `required_together`, `max_range_days`. They can
be declared per endpoint or per API in `bench.yaml` — the Open-Meteo exclusion
is declared once and applies to the six operations that carry the parameters.

Two properties are deliberate:

- **A violation warns and never blocks.** A constraint recorded from one
  observation can be wrong, and violating it deliberately is a valid
  experiment. The interface shows the rule, its basis, and the evidence path,
  and leaves Execute enabled.
- **`observed` is a valid basis for a constraint and not for a `declared`
  field.** The strongest reason to believe two parameters conflict is a
  recorded 400 saying so. Keeping `BASES` free of `observed` protects the
  `declared` block from ever holding a runtime fact; `CONSTRAINT_BASES` extends
  it for exactly this case.

The generic check needs no declaration: an unpaired date bound. Findings 0006
§6.1 counted 14 endpoints receiving a lower bound with no upper bound. The
planner now sends **neither bound** when it cannot identify both, because half a
window converts a working request into a 400 that reads like the endpoint's
fault.

---

## 5. New findings, produced by doing the work

**5.1 An API-level default can be endpoint-inappropriate.** `hourly:
temperature_2m` in Open-Meteo's `bench.yaml` was correct for two operations and
produced HTTP 400 on the rest — marine wants `wave_height`, air-quality wants
`pm10`, flood wants `daily=river_discharge`. `bench.yaml.default_parameters`
applies to any endpoint declaring a parameter of that name, and a name is not a
contract. Weather variables now live per endpoint.

**5.2 Valid JSON was being reported as non-JSON.** The recorder parses a body,
then discards `json_body` when it exceeds the storage cap. The inspector saw no
parsed body and reported `not_json` — putting a 25 MB well-formed Elexon
response in the same bucket as an HTML error page. There is now an
`oversized_json` parse state and a `not_inspected` verdict: *we chose not to
store it* is not *we could not understand it*. Two Elexon endpoints were
affected in a 15-endpoint sample, so this is not rare.

**5.3 `Element.append(null)` inserts the literal string "null".** A DOM
foot-gun that put stray `null` text into the parameter form. Trivial, and worth
recording because it was invisible in tests and obvious on screen — the reason
this phase was verified in a browser and not only by assertion.

**5.4 The value-source badge was lying.** Every non-default source rendered as
`operator`, so a provider-published example looked like an engineer's choice.
That is precisely the conflation the interface exists to prevent, sitting in the
interface. Now `spec_example`/`spec_default`/`spec_enum` render as `spec`,
operator inputs as `operator`, generated values as `heuristic`.

---

## 6. Dependencies are stated, never resolved

`unresolved_dependency` is now a distinct blocker from
`unresolved_path_variable`. The difference is actionable: no amount of reading
the specification produces the value, and the engineer has to fetch it.

```text
SMARD  chart_data/…{timestamp}  ← get__chart_data…index…  $.timestamps[]
SMARD  table_data/…{timestamp}  ← same
Elexon /remit/{messageId}       ← get__remit                $.data[].id
```

Each is declared in the endpoint file with a basis and a note, preserved across
re-import, shown in the State tab with a link to the source endpoint, and
satisfiable by pasting a value into the Request tab. No resolution heuristic was
added, as instructed.

---

## 7. Remaining limitations

- **297 Elexon endpoints have never been structurally inspected.** They answer
  2xx; nobody has run `shape` against them. The funnel reports this as
  `not counted` rather than pretending either way.
- **Open Charge Map remains 0 of 6 usable.** Three POSTs are refused by policy;
  three GETs 403 without a credential. `auth.required: false` still makes the
  planner call those three constructible — Findings 0006 §4.1 called this out
  and it is unchanged, because changing it is a corpus decision, not a bug fix.
- **SMARD `table_data` is still unexplained.** Dependency satisfied, 404 across
  every combination tried.
- **Request bodies remain uneditable.** Non-GET is policy-refused anyway.
- **Constraints are hand-declared.** Nothing mines recorded 400s to propose
  them, which is the obvious next step and deliberately not taken here.
- **`documented` still means "what we acquired"** unless an operator sets
  `expected_documented`. The laboratory cannot discover specifications it has
  never seen; it can only report the gap once told.
