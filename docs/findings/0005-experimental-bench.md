# Findings 0005 — The experimental bench, and what adding a fifth API cost

**Input:** [Proposal 0002](../proposals/0002-poc-requirements.md), and the PoC brief.
**Suite:** 204 tests (139 before, 65 new), lint clean, store integrity ok, all
four baseline layers still match v0.3.
**Not done:** no Knowledge Model change, no new predicate, no claim emitted by
anything in `lab/bench/`.

The bench is a second subsystem beside the milestone-1 pipeline, not a
replacement for it. It stops one layer earlier:

```text
DOCUMENTATION / CONFIGURATION -> REQUEST -> RUNTIME EVIDENCE -> OBSERVATION
```

and deliberately does not continue into resolution, confidence or capability.

---

## 1. What exists now

| | Before | After |
|---|---|---|
| Endpoints addressable per API | 1 hand-picked `collection` | every operation in the specification |
| Endpoint definitions in the corpus | 0 | **352** across 6 APIs |
| Response shapes recognised | list-of-objects | object list, envelope, columnar, positional tuple, empty array, single object, non-JSON, 204 |
| "We are locked out" | indistinguishable from "untested" | `blocked` + a machine-readable reason + the request that would have been sent |

Reused wholesale, not reimplemented: `lab.runtime` (budget, host and method
allowlists, rate limiting, recording) and `lab.core.redaction`. The bench
inherits every safety property the milestone-1 pipeline has, and there is one
implementation of each to get wrong.

Changed in existing code: **one line**. `Recorder.__init__` gained an optional
`base_dir`, because `lab report` treats every directory under `runs/<api>/` as a
milestone-1 experiment run and reads its `experiments.jsonl`. The bench writes
to `evidence/` instead.

---

## 2. The four shapes, on real responses

Findings 0003 §6.2 falsified "a record is an object in a list" and §2.2 recorded
a complete Open-Meteo response being read as an empty collection. Both cases are
now tests, and both resolve:

```text
Elexon   /generation/outturn/current   $        object_list       n=20
Open-Meteo /v1/forecast                $.hourly columnar          n=48   time column found
SMARD    …_{timestamp}.json            $.series positional_tuple  n=168  width 2, types [integer, null|number]
Elexon   /datasets/NONBM               $.data   empty_array       n=0
OCM      /poi                          —        not_json          text/plain, HTTP 403
Nager    /IsTodayPublicHoliday/{cc}    —        empty             HTTP 204
```

The inspector never picks one silently. It emits a ranked candidate list where
every candidate carries a `reason` **and** a `caveat`, and it flags when the top
two are within ten points of each other. The columnar caveat is the one that
matters most:

> row identity is positional across parallel arrays and is asserted by nothing
> in the response. If the arrays are not aligned, every derived row is wrong and
> nothing in the payload would reveal it

---

## 3. Three things the bench found that no document stated

**3.1 Open-Meteo's specification is internally unsatisfiable as written.** It
declares `forecast_days` with a default of `7` and declares `start_date` /
`end_date` with `format: date`. Sending the request the specification describes
returns:

```text
HTTP 400  {"error": true, "reason": "Parameter 'forecast_days' is mutually
           exclusive with 'start_date' and 'end_date'"}
```

OpenAPI cannot express mutual exclusion between parameters, so no amount of
reading would have found this. The resolution was one line of configuration
(`forecast_days: null` in the endpoint's `runtime` block) and no code. That is
the seam Proposal 0002 §0 said the laboratory lacked.

**3.2 A specification is not necessarily served by the API.** Nager.Date's
`/swagger/v3/swagger.json` returns **HTTP 200 with an HTML documentation shell**.
The real document is a 301 away, on a different domain. The bench refused to
import the HTML and named the artifact rather than parsing it into nonsense.

**3.3 Elexon's `base_url` is not its API root.** `api.yaml` says
`https://data.elexon.co.uk`; every operation lives under `/bmrs/api/v1`. An
endpoint definition therefore records the server from the *specification*, not
derived from the corpus entry. Deriving it would have produced 404s for 318
operations.

---

## 4. Two defects in the bench, found by its own tests

Recorded because both were the same mistake and it is a tempting one.

**4.1 The pagination fingerprint could not tell two pages apart.** It compared
record count, path, kind and byte length. Two pages of equal size holding
entirely different records — *which is what a page is* — compared equal, and the
experiment reported `pages_identical`, meaning "the parameter was ignored". That
is a false negative pointing an engineer at a non-existent bug and away from a
working read. Now the discriminator is the recorded `body_sha256`.

**4.2 The ordering signature had the identical flaw**, and worse: a reordering
leaves count and key set untouched, so the coarse signature would report
"stable" for precisely the case the experiment exists to catch.

Both now state their asymmetry. A hash difference proves something moved; hash
sameness across two calls seconds apart is very weak evidence of stability, and
a response carrying a request id or generation timestamp differs every time for
reasons that have nothing to do with paging.

---

## 5. Blocked is a result

Four blockers, all recorded with the request that would have been sent:

| Reason | Seen on |
|---|---|
| `missing_credentials` | OCPI — `$OCPI_TOKEN` unset |
| `method_not_allowed` | OCM's three POST operations, refused against production |
| `unresolved_path_variable` | SMARD's series endpoint — Findings 0003 **L8**, now stated precisely |
| `missing_required_parameter` | 10 of 12 sampled Elexon endpoints, each naming its own parameters |

L8 is worth dwelling on. The endpoint whose URL embeds a timestamp only
obtainable from the index response is no longer unrepresentable. It is in the
corpus, fully documented, and reports exactly what it needs:

```text
BLOCKED unresolved_path_variable: no value for path variable(s)
['filterCopy', 'regionCopy', 'timestamp']
```

Supply them and it runs — which is how the positional-tuple shape in §2 was
observed at all.

---

## 6. The extensibility claim, tested

**Adding Nager.Date required zero changes to `lab/bench/`.** Eight endpoints,
imported and investigated, entirely from:

```bash
corpus/nager_date/api.yaml   +   lab acquire   +   bench import   +   bench.yaml
```

**Adding OCPI required one.** Its corpus entry declares four specifications, one
per module and role, and the importer read only the most recently fetched — so
it produced 2 endpoints where the sources hold 16. Reported here rather than
hidden, per §10 of the brief: the coupling was real, the fix was general (read
every OpenAPI artifact, share the id namespace across them), and it was forced
by an API whose surface is split across documents rather than by anything about
OCPI specifically. Open-Meteo has the same property — nine specifications, of
which the corpus declares one.

So the honest score for the extensibility claim is **one core change across two
new APIs**, and the change generalised.

---

## 7. What is deliberately still missing

**`deletion` is not implemented.** Detecting a hard delete requires reading a
collection twice with a record removed in between. Against a third-party
production API we can neither remove a record nor wait for one to vanish within
a run, so the experiment could only ever report "not observable". A stub that
always returns the same answer would look like a capability. It is absent, and
`bench experiments` says why.

**Boundary inclusivity is not tested.** The window experiment records
`boundary_inclusivity: not_tested` rather than guessing. Deciding whether a
record exactly at the boundary instant falls in the earlier window, the later
one, both, or neither needs a record whose timestamp *is* the boundary. Getting
it wrong silently loses one instant's records on every incremental run, so a
guess here is worse than an absence.

**Nothing here becomes a claim.** Observations live in `evidence/` and cite
interactions. Whether any of them should enter the knowledge store, and under
what predicate, is the question this bench exists to inform — and answering it
now would be answering it from intuition, which is what the whole project is
organised to avoid.

---

## 8. Open questions this produced

1. **The record-candidate ranking is a heuristic with a score.** It is currently
   unvalidated. Across 352 endpoints there is now enough surface to ask how
   often the top candidate is the one an engineer would pick — which is a
   measurable question and was not one before.
2. **`schema` disagreement is uninterpreted.** Open-Meteo declares 1,266 field
   paths and returned 15; Elexon's NONBM declares 8 and returned 1. Both look
   alarming and are probably just optional fields absent from a sample. The
   corpus-wide distribution would say which.
3. **Response-body volatility is unmeasured.** Four experiments now rest on the
   recorded `body_sha256` to separate "the parameter was ignored" from "the
   parameter changed which records came back". That inference is wrong for any
   API whose responses carry a request id, a server timestamp, or an unordered
   serialisation — every response would differ and every parameter would look
   effective. Sending the *same* request twice and comparing hashes measures
   exactly this, `ordering` already does it, and its result should gate the
   other three rather than being reported beside them.
