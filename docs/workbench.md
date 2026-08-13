# The Experimental API Workbench

A browser interface for investigating unfamiliar APIs endpoint by endpoint.

It is a **consumer** of `lab/bench`, not a replacement for it. Every request it
sends goes through the same planner, budget, host allowlist, method allowlist,
rate limiter, recorder and redactor as `bench run` on the command line, and
writes the same evidence into the same tree. There is no HTTP client in
`lab/workbench` — [a test asserts that](../tests/test_workbench.py).

---

## 1. Start it

```bash
uv run bench serve
```

Then open <http://127.0.0.1:8765>.

```bash
uv run bench serve --port 9000 --reload
```

It binds to localhost deliberately. The workbench reads your corpus, spends a
request budget against third-party providers, and holds whatever credentials
are in its process environment. Passing `--host 0.0.0.0` prints a warning
because none of that should reach the network by accident.

Credentials must be exported **before** starting it:

```bash
export OCM_API_KEY=…
uv run bench serve
```

---

## 2. Select an API

The left column is the corpus — every directory under `corpus/` with an
`api.yaml`. Nothing is duplicated into a second registry, so an API added for
the CLI appears here with no extra step.

Each entry shows its endpoint count, how many specifications it was built from,
how many runs it has, and `no key` when a declared credential is absent.

Selecting one opens the **API overview**: its surface, its access rules, its
acquired specifications with hashes, and counts of what has actually been
observed across every recorded run. Those counts are counts. The overview never
turns them into a conclusion — "pagination: unknown, no runtime evidence" is
the honest cell, and it stays that way.

---

## 3. Find an endpoint

The search box matches on path, endpoint id, `operationId`, summary and tags.
Method chips filter by verb.

```text
/generation          →  every path containing it
listThings           →  by operationId
forecast             →  by summary
```

Only the first 100 results are in the page at a time, with **Load more** below.
Elexon has 318 endpoints and the browser is never asked to hold all of them
just because it could.

---

## 4. Configure a request

The form is generated from the endpoint definition. Nothing about any specific
API is hardcoded.

Each field shows the declared type, format, and whether it is required —
including `required unknown`, which is **not** the same as optional. A gap in a
specification is a research question, and rendering it as `false` would answer
it silently.

Where a value is already configured, the field shows what will be sent and where
it comes from:

```text
format      type string · required unknown · effective json  [operator]
pageSize    type integer · required false · effective 5      [operator]
base        type unknown · required false · effective EUR    [spec]
```

Precedence, lowest to highest:

```text
specification default  <  bench.yaml  <  endpoint file  <  what you type
```

**Path parameters** are edited like any other. An endpoint whose URL cannot be
built reports which variables are missing rather than failing obscurely.

**Dates** get a date picker only when something *said* the parameter is
temporal — a declared `format: date`/`date-time`, or an explicit configuration.
The basis is shown next to the field:

```text
start_date  · format date · required true · [spec] treated as date
```

A parameter merely *named* `maybeDate` gets a plain text box. A name is not a
reason to render a calendar and send an ISO string to something that wanted an
integer.

**Headers.** `Accept` is editable because content negotiation is a real
experimental variable. Arbitrary headers can be added, but credential-bearing
names — `Authorization`, `X-API-Key`, `Cookie`, `apikey` and similar — are
**refused**. A secret typed as text is a secret the redactor was never told
about, so it would be written into the evidence tree unredacted. See §8.

---

## 5. Preview

**Preview request** resolves everything and shows exactly what would be sent:

```text
GET https://data.elexon.co.uk/bmrs/api/v1/generation/outturn/current?format=json

Accept: application/json

Body
none
```

…followed by where each value came from. Nothing is sent, and **no run
directory is created** — an engineer adjusting a parameter ten times should not
leave ten empty runs behind.

A request that cannot be built previews as a blocker *and still shows the
request it would have been*:

```text
BLOCKED unresolved_path_variable
no value for path variable(s) ['filterCopy', 'regionCopy', 'timestamp']
```

---

## 6. Execute

**Execute** runs the selected experiments — `basic` and `shape` by default,
which together cost one HTTP request because `shape` reads the response `basic`
already fetched.

The **Result** tab shows, per request: status, duration, size, content type,
whether a credential was attached, the full URL, response headers, the raw body,
and the body's sha256. Below that, one card per experiment with its hypothesis,
its design, what it observed, and its raw findings.

**Observed structure** is reported as a ranked candidate list, never a single
silent pick. Every candidate carries the reason it was nominated *and* the
reason it might be wrong:

```text
$.hourly   columnar   n=48   score 95
  2 sibling arrays of equal length 48; 'time' parses as timestamps
  row identity is positional across parallel arrays and is asserted by nothing
  in the response. If the arrays are not aligned, every derived row is wrong
  and nothing in the payload would reveal it
```

Non-JSON responses, empty bodies, `204 No Content` and error payloads are all
characterised rather than treated as failures.

---

## 7. Run experiments

The **Experiments** tab lists every registered experiment with:

- whether it applies to this endpoint, **and why or why not**;
- what it will do (its hypothesis);
- roughly how many requests it will spend, against the API's budget;
- whether it needs a credential you do not have.

Some take configuration. `pagination` lets you name the page, size, offset or
cursor parameter when the specification did not make it obvious:

```text
page-number parameter  [ page     ]
page-size parameter    [ pageSize ]
```

Anything you supply is recorded with basis `operator`, and the observation says
so explicitly — it is never folded into what the specification claimed. Supplying
configuration can also make an experiment that was *not applicable* become
applicable, and the tab updates to show that.

`deletion` is deliberately absent. Detecting a hard delete requires reading a
collection twice with a record removed in between, which cannot be arranged
against a third-party production API. It would only ever report "not
observable", so it is not offered rather than shipped as a stub. `bench
experiments` prints the same reasoning.

---

## 8. Credentials

Credentials live in environment variables named in `corpus/<api>/api.yaml`. The
workbench never accepts one as text and never displays one.

The endpoint header shows the state:

```text
Credential missing: $OCM_API_KEY
Runtime is blocked. Documentation, parameters, preview and dry run all still
work — a missing credential is a recorded result, not a broken endpoint.
```

Blocked means blocked, not broken. With no key you can still browse the
endpoint, read its documentation, edit parameters, preview the exact request,
and see `blocked / missing_credentials` recorded as evidence with the request
that would have been sent. Only the request itself is withheld.

When a credential *is* present, the preview says a credential will be attached
and which variable it came from — enough to interpret a 401 — without ever
showing the value. It is applied at the transport layer, where the redactor
already knows it and can scrub it from every recorded artifact.

---

## 9. Evidence and history

The **History** tab lists every run this endpoint has been through, newest
first, including runs produced by the CLI. Same tree, same format:

```text
evidence/<api>/<run-id>/manifest.json        what ran, on what code revision
evidence/<api>/<run-id>/interactions.jsonl   every request/response, sanitised
evidence/<api>/<run-id>/observations.jsonl   what each experiment saw
evidence/<api>/<run-id>/log.jsonl            the run's event stream
```

**open** loads a run's full evidence. **compare** puts a second run beside it
and diffs byte-for-byte:

```text
request     run-…144942Z                    run-…144901Z
basic:1     HTTP 200 · 7.1 KB · sha 6f7d…   HTTP 200 · 4.3 KB · sha d06a…
```

Hashes rather than record counts, because two pages of equal length holding
entirely different records are common and a count-based comparison calls them
identical.

---

## 10. Add a new API

No code, and no change to `lab/bench` or `lab/workbench`.

```bash
# 1. Describe it. Credentials are named here, never stored here.
cat > corpus/myapi/api.yaml <<'YAML'
id: myapi
provider: Example
name: Example API
tier: A
base_url: https://api.example.com
allowed_hosts: [api.example.com]
auth: { mode: none, required: false }
budget: { max_requests: 20, min_interval_seconds: 1.0 }
sources:
  - kind: openapi
    uri: https://api.example.com/openapi.json
    media_type: application/json
YAML

# 2. Acquire the specification, content-addressed and hashed.
uv run lab acquire myapi

# 3. Generate one endpoint definition per operation.
uv run bench import myapi

# 4. Optional: defaults for calling it.
cat > corpus/myapi/bench.yaml <<'YAML'
default_parameters:
  countryCode: DE
YAML
```

Refresh the browser. The API is in the catalog.

Two things worth knowing, both learned the hard way from real APIs:

- **The specification is often not served by the API's own host.** Both
  Nager.Date and Frankfurter serve theirs from a different domain. Add that
  host to `allowed_hosts`.
- **An API is not one document.** OCPI publishes one specification per module
  and role; the importer reads every acquired artifact and presents them as one
  surface, keeping each endpoint's origin addressable.

No machine-readable specification? Scaffold definitions by hand:

```bash
uv run bench scaffold myapi GET /things
```

The file records `source.kind: manual`, and everything the documentation does
not state stays `unknown`. Manual endpoints are first-class everywhere in the
workbench.

---

## 11. What the Workbench will not do

It does not infer an incremental strategy, a primary key, deletion semantics,
a pagination contract, or an ingestion plan. It collects the evidence those
decisions will eventually be made from, and keeps five things apart while it
does:

```text
documented   ·   observed   ·   operator supplied   ·   heuristic   ·   unknown
```

An observation is about the run that produced it. A specification claim is
about a document. A guess from a parameter name is a guess. The interface shows
which is which everywhere, because conflating them is the failure mode this
whole laboratory exists to avoid.
