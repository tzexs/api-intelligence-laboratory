# Operator guide: investigating the four DCS APIs

For the evaluation phase. The Workbench is the instrument under test, not the
subject — you are looking for places where the *tool* misleads you, as much as
places where an API behaves unexpectedly.

Companion to [docs/workbench.md](workbench.md), which is the reference. This is
the route.

---

## 0. Start

```bash
uv run bench serve
```

<http://127.0.0.1:8765>. If the page loads but nothing responds, check the port
printed in the terminal matches the URL bar — the page is `no-store`, but a tab
left open from an older session is still the most common cause.

No credentials are set. That is deliberate for this phase: OCM's blocked state
is one of the things worth evaluating.

---

## 1. The three questions the tool is supposed to answer

Before each endpoint, and again after:

```text
WHAT DO WE KNOW?      Documentation tab · declared block · basis badges
WHAT DON'T WE KNOW?   `unknown` values · State tab rungs answered `unknown`
WHAT CAN WE TRY?      Request tab proposals · Experiments tab applicability
WHAT DID WE TRY?      History tab
WHAT HAPPENED?        Result tab · observed structure · empty verdict
```

If you cannot answer one of those from the screen in front of you, that is a
finding — report it even if the request itself worked.

**The single most important thing to check throughout:** every value and every
claim should carry a **basis badge**. `spec` (blue) means the provider published
it. `operator` (yellow) means a person chose it. `heuristic` (orange) means the
laboratory guessed. `unknown` (grey) means nobody knows. If you ever see a value
with no basis, or a basis you believe is wrong, that is exactly the class of
defect this whole design exists to prevent.

---

## 2. Elexon — 318 endpoints, 314 constructible

The scale case, and the one where the `example`-value machinery does the most
work.

**Start:** `elexon` → search `outturn/current` → open.

1. **Request tab.** Note `format` shows `→ sends json [operator] bench.yaml`.
   Preview. Check the provenance table at the bottom names a source for every
   value.
2. **Execute.** Expect HTTP 200, `object_list`, ~20 records.
3. **Change `format` to `xml`, execute again.** Expect 200 with
   `application/xml` and a `not_json` structure. Content negotiation is a real
   experimental variable here — nothing establishes the three representations
   carry the same records.
4. **History → compare.** Confirm the diff is by body hash, not record count.

**Then the interesting part — endpoints unblocked by spec examples:**

```text
get__balancing_dynamic_rates
get__datasets_B1610
get__balancing_settlement_stack_all_bidOffer_settlementDate_settlementPeriod
```

Open `get__balancing_dynamic_rates`. `bmUnit` and `snapshotAt` should be filled
from the specification's own examples, badged **`spec`**, and the State tab
should say `request constructible: yes`. Execute it.

Watch for: a 200 with an **empty** payload. A 2023 example date is syntactically
valid and may have no data behind it. The Result tab should say *"the provider
returned no records — the endpoint answered, the data is absent"*, not
*"failed"*. If it reads as a failure, report it.

**The 4 still blocked**, and each should explain itself differently:

```text
missing_required_parameter  get__forecast_demand_weekly_evolution   (forecastYear, forecastWeek)
missing_required_parameter  get__forecast_margin_weekly_evolution    (year, week)
missing_required_parameter  get__forecast_surplus_weekly_evolution   (year, week)
unresolved_dependency       get__remit_messageId                     (messageId ← GET /remit)
```

The first three: the specification publishes no example. Supply `year=2026`,
`week=17` yourself and confirm it becomes constructible. The fourth should link
you to `get__remit`.

**Also worth probing:** search `stream`. Several of those return multi-megabyte
bodies. The Result tab should say the response was *valid JSON, too large to
store, structure never inspected* — not that it was non-JSON. That distinction
is new and undertested.

---

## 3. Open-Meteo — 9 endpoints, all newly acquired

The acquisition-gap case. Until this week the corpus held 1 of 9.

**Start:** `open_meteo` → API overview. The surface funnel should read
`documented 9 · acquired 9 · imported 9 · constructible 9`, with no acquisition
gap banner.

1. **`get__v1_forecast`** → Execute. Expect columnar: `$.hourly`, n=48, with
   `time` identified as the time column, and a caveat about positional row
   identity.
2. **`get__v1_marine`**, **`get__v1_flood`**, **`get__v1_air_quality`.** Each is
   served from a *different subdomain* which no specification states. Check the
   Request tab header shows the right host, and the Documentation tab explains
   why (`runtime.server`, operator override, forced by a 404).
3. **The constraint.** On any of them, State tab → *Known cross-parameter
   constraints* should show `mutually_exclusive [forecast_days, start_date,
   end_date]` with basis **`observed`** and an evidence path.
   Now type a value into `forecast_days` and Preview. You should get a warning
   that the combination is known to be rejected — **and Execute should still be
   enabled.** Execute it. Confirm you get the provider's 400 and that the
   warning matched reality.
4. **`get__v1_elevation`** returns a 20-byte single object. Check the empty
   verdict reads sensibly for a legitimately tiny response.

---

## 4. SMARD — 3 endpoints, the dependency case

**Start:** `smard` → `get__chart_data_filter_region_index_resolution_json`.
Execute. Expect 200 and ~607 timestamps.

Then open either of the other two. Both are **`unresolved_dependency`**. Check:

- the State tab names the source endpoint and the path `$.timestamps[]`, and
  links to it;
- the Request tab shows a blocked banner *on the `timestamp` field itself*;
- Preview still shows the URL it *would* have called.

Copy a timestamp from the index run and paste it into `timestamp`, with
`filterCopy=1223` and `regionCopy=DE`. Execute.

- `chart_data` should return 200 with `$.series`, `positional_tuple`, n=168,
  per-position types `[integer, null|number]`, and a caveat that positions have
  no names.
- `table_data` should return **404**. This is unexplained — Findings 0006 §6.3.
  Try other filter/region combinations if you like; if you find one that works,
  that is a genuine discovery.

---

## 5. Open Charge Map — 6 endpoints, the credential case

**No key is set.** That is the point.

**Start:** `open_charge_map` → overview. Expect a credential banner naming the
reference `ocm/api-key` and reporting it **absent** — specifically absent, with
the env provider naming `$OCM_API_KEY` as what it looked for. `absent` and
`unresolved` are different states now; if you ever see one where you expect the
other, that is a finding.

1. **`get__poi`** → Execute. Expect **HTTP 403**, `text/plain`, with the
   provider's own message. Verify the endpoint remains fully browsable:
   documentation, parameters, preview all still work. Blocked ≠ broken.
2. **`post__comment`** → the plan should be refused as `method_not_allowed`
   *before anything is sent*. Confirm zero requests were spent.
3. **Try to type a credential.** Add a header `X-API-Key: anything`. The
   workbench must refuse it with an explanation. Then check
   `evidence/open_charge_map/` contains no trace of what you typed.

**Known tension worth your judgement:** `api.yaml` sets `auth.required: false`,
so the planner calls three 403-ing endpoints *constructible*. Findings 0006 §4.1
flagged this and it is unchanged. Decide whether the interface makes that
misleading, and say so.

---

## 6. What to look for beyond "did it work"

- A number with no denominator. *"data returned: 13"* out of what?
- An `unknown` rendered as `no`, or a blank cell where `unknown` belongs.
- A basis badge that overstates — anything reading `spec` that we actually
  guessed.
- A blocked state whose message does not tell you the next action.
- Two different problems shown identically.
- Anything that made you open a terminal to answer a question the screen should
  have answered.

---

## 7. How to report

One observation per report. What you did, what you expected, what you saw. Raw
is fine — screenshots, run ids, pasted JSON.

**I will not implement a fix on first report.** For each one I will:

1. **Classify it** into exactly one of:
   `missing documentation acquisition` · `parameter/value problem` ·
   `dependency problem` · `authentication problem` ·
   `request construction problem` · `response inspection problem` ·
   `evidence problem` · `UI/usability problem` · `API behavior` ·
   `genuinely unknown`.
2. **Preserve the observation** — the run id, the exact request, the response,
   and what the interface said — so it survives independently of whatever we
   conclude.
3. **State the competing causes** and, for each, **what evidence would
   distinguish them**. Frequently that is a specific second request, or reading
   a stored artifact, not a code change.

Only after that, and only if you want it, a fix.

The classification is itself under evaluation. If a report does not fit cleanly
into one category, that is a finding about the taxonomy — Findings 0006 §5
already split one category (`parameter-blocked`) into two once, and §7 corrected
a misfiled case.
