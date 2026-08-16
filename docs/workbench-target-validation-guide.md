# Manual validation: Targets

For validating Etapa D against the implementation as it actually stands today.
Everything below was confirmed by running it before this guide was written; where
a test cannot be performed, the guide says so rather than inventing a path.

Companion to [docs/workbench.md](workbench.md) (reference) and
[docs/workbench-operator-guide.md](workbench-operator-guide.md) (the earlier
route). This one has a single subject: does selecting a connection change the
request, and only the request?

---

## 1. Objective

Targets exist because **an API is not a URL**. OCPI is the case that forced them:
peers exchange their roots and their tokens at runtime, every peer is a different
root with a different token, and the documented surface is identical for all of
them. Modelling that by duplicating endpoint definitions would give the corpus
sixteen copies per peer, and the copies would drift.

So the claim under test is narrow and specific:

```text
ONE endpoint definition  +  TWO targets  =  TWO different connections
```

…and the second claim, which matters just as much:

```text
NO target selected  =  byte-for-byte the behaviour that existed before targets
```

You are validating the instrument, not the APIs. A 404 from a demonstration host
is not a failure of Targets — see §9.

---

## 2. Current state

Confirmed at the time of writing:

| | |
|---|---|
| APIs in the corpus | 13, of which 7 have endpoint definitions |
| **APIs declaring targets** | **`ocpi` only** (`corpus/ocpi/targets.yaml`) |
| OCPI targets | `peer-alpha`, `peer-bravo` |
| Endpoints with `runtime.server` | Open-Meteo, 7 of 9 — and Open-Meteo has **no** targets |
| Suite | 386 passing · lint clean · baseline v0.3 unchanged |
| Uncommitted | everything; nothing has been committed |

The two OCPI targets:

```yaml
peer-alpha  base_url  https://ocpi.github.io/openapi-specification
            auth      bearer, scheme Token, secret_ref ocpi/peer-alpha/token
            headers   X-Request-ID: lab-peer-alpha

peer-bravo  base_url  https://raw.githubusercontent.com/ocpi/openapi-specification
            auth      bearer, scheme Token, secret_ref ocpi/peer-bravo/token
            headers   X-Request-ID: lab-peer-bravo
```

**Both roots are demonstration hosts, not OCPI peers.** No public OCPI peer
exists. They were chosen because they are real, reachable, and already on this
API's `allowed_hosts`, which is enough to prove that target selection reaches the
transport. They will answer **404**. That is expected and is not the subject of
these tests.

---

## 3. Prerequisites

Two fake tokens, exported **before** the workbench starts. They are read at
request time and never stored; the workbench inherits its process environment,
so exporting them afterwards has no effect.

```bash
export OCPI_PEER_ALPHA_TOKEN='tok_alpha_pick_something_long'
export OCPI_PEER_BRAVO_TOKEN='tok_bravo_pick_something_else'
```

Pick values **at least 8 characters** long. Shorter than that and the redactor
refuses to register them, which the interface will warn you about — see §9.

The reference `ocpi/peer-alpha/token` addresses `$OCPI_PEER_ALPHA_TOKEN`: the env
provider uppercases the path and turns anything that cannot appear in a shell
variable into an underscore.

Deliberately **do not** export `OCPI_TOKEN`. Test 2 needs the API's own
credential to be absent.

---

## 4. Starting the workbench

```bash
uv run bench serve
```

<http://127.0.0.1:8765>. If the page loads but nothing responds, check the port
in the terminal matches the URL bar — the page is `no-store`, but a tab left open
from an older session is still the most common cause.

Keep the terminal visible. Two tests read the server's stdout.

---

## 5. The tests

Ten tests. Run them in order — 3 and 4 depend on each other, and 8 depends on
both.

---

### Test 1 — An API with no targets

**API:** `elexon` → search `outturn/current` → `get__generation_outturn_current`.

Elexon declares no `targets.yaml`, which is the state the whole corpus was in
before Etapa D.

**What to look at**

1. The workspace header, between the endpoint title and the credential banner.
2. The `Request` tab.
3. Preview, then Execute.

**Expected**

- **No `Target` selector appears at all.** Not an empty one, not a disabled one —
  absent.
- The header's third line reads:
  ```text
  https://data.elexon.co.uk/bmrs/api/v1/generation/outturn/current  ← operation.server
  ```
  Note `/bmrs/api/v1`: that comes from the specification, not from `api.yaml`.
- Preview shows `target none — the API's own configuration · base URL from operation.server`.
- Execute returns **HTTP 200**, ~4 KB, `object_list`, roughly 20 records.
- The evidence is the same shape as always. `manifest.bench.target` is `null`.

**If it diverges:** a selector appearing here means targets stopped being opt-in.
A changed URL means the precedence chain regressed. Record the header line, the
Preview block and the run id.

---

### Test 2 — OCPI with no target selected

**API:** `ocpi` → `get__versions` (`GET /versions`). Do not touch the selector.

**What to look at**

The credential banner, the header line, and Preview. **Do not execute** — see the
note at the end of this test.

**Expected**

- The endpoint is fully navigable: parameters, Documentation, State, Experiments
  all work.
- Banner: `Credential missing: env:OCPI_TOKEN`, with the reason
  `$OCPI_TOKEN is not set in the workbench's environment.`
- Header line ends `← operation.server`, URL
  `https://ocpi.github.io/openapi-specification/versions`.
- Preview is **blocked**:
  ```text
  BLOCKED — missing_credentials
  ocpi requires a credential at env:OCPI_TOKEN, which is absent: $OCPI_TOKEN is
  not set… The endpoint remains in the corpus and its documentation remains
  investigable.
  ```
- **And the URL it would have called is still shown.** Blocked is a result, not a
  disappearance.

**Note on Execute:** OCPI is `role: evaluation`, and the workbench UI has no
control for the evaluation guard. Pressing Execute here returns a readable
refusal rather than a request:

```text
ocpi is in the evaluation corpus. Pass --allow-evaluation to run against it
deliberately.
```

That is correct behaviour and a real gap in the UI at the same time. §10 carries
it as a decision point, and Tests 3 and 4 tell you how to execute anyway.

---

### Test 3 — OCPI + `peer-alpha`

**Same endpoint.** Do not change it. Use the `Target` selector in the workspace
header and pick `peer-alpha`.

**Preview first. Do not execute yet.**

**Expected on screen**

| | |
|---|---|
| selector | `peer-alpha · https://ocpi.github.io/openapi-specification` |
| header line | `…/openapi-specification/versions  ← target:peer-alpha` |
| banner | `Credential available: ocpi/peer-alpha/token` |
| Preview line 1 | `target peer-alpha · base URL from target:peer-alpha` |
| Preview headers | `X-Request-ID: lab-peer-alpha` |
| Preview footer | `A credential from ocpi/peer-alpha/token will be attached at the transport and is not shown above.` |

**The source line is the point of this test.** It changed from `operation.server`
to `target:peer-alpha`, which is the approved precedence working: a target
outranks the server the specification declares.

**No secret anywhere.** Search the page for your token value. Then, in the
terminal, search the server's output for it. Both must find nothing.

**Then execute.** Because of the evaluation guard, this has to go through the
API rather than the button:

```bash
curl -s -X POST http://127.0.0.1:8765/api/apis/ocpi/endpoints/get__versions/execute -H 'content-type: application/json' -d '{"experiments":["basic"],"target":"peer-alpha","allow_evaluation":true}' | python3 -m json.tool | head -40
```

**Record:**

```text
HTTP status        expect 404 — a demonstration host, not a peer
effective URL      https://ocpi.github.io/openapi-specification/versions
auth_present       expect true
auth_scheme        expect "Token"    ← the scheme, never the value
target             expect "peer-alpha"
requests_spent     expect 1
```

`auth_present: true` next to a 404 is the correct reading: the credential was
attached and the host has no such path. Before Etapa A.1 this field was blind to
anything outside an `Authorization` header.

---

### Test 4 — The same endpoint, `peer-bravo`

**Change nothing but the selector.** Same API, same endpoint, same tab.

**Preview first.**

**Expected — every one of these must differ from Test 3**

| | Test 3 | Test 4 |
|---|---|---|
| target | `peer-alpha` | `peer-bravo` |
| base URL | `ocpi.github.io/openapi-specification` | `raw.githubusercontent.com/ocpi/openapi-specification` |
| source | `target:peer-alpha` | `target:peer-bravo` |
| secret reference | `ocpi/peer-alpha/token` | `ocpi/peer-bravo/token` |
| `X-Request-ID` | `lab-peer-alpha` | `lab-peer-bravo` |

And one thing that must **not** differ: the endpoint definition. There is exactly
one file, `corpus/ocpi/endpoints/get__versions.yaml`, serving both.

**Then execute:**

```bash
curl -s -X POST http://127.0.0.1:8765/api/apis/ocpi/endpoints/get__versions/execute -H 'content-type: application/json' -d '{"experiments":["basic"],"target":"peer-bravo","allow_evaluation":true}' | python3 -m json.tool | head -40
```

**Compare the two runs across every axis:**

```text
URL             different host
target          peer-alpha vs peer-bravo
auth_scheme     "Token" for both — the scheme is configuration, not the key
status          404 for both (both are demonstration hosts)
response size   different: ~9 KB of HTML vs ~14 bytes of text
evidence        two run directories, no overlap
manifest        different target and target_base_url
```

The differing response sizes are worth noticing: two genuinely different hosts
answered, which is the whole claim.

---

### Test 5 — One credential per target

**No new execution needed.** Use the API overview: `ocpi` → the **Targets** card.

**Expected**

```text
TARGET       BASE URL                                            SECRET REFERENCE       CREDENTIAL
peer-alpha   https://ocpi.github.io/openapi-specification         ocpi/peer-alpha/token  present
peer-bravo   https://raw.githubusercontent.com/ocpi/openapi-…     ocpi/peer-bravo/token  present
```

**Then unset one and restart** to see the states separate:

```bash
unset OCPI_PEER_BRAVO_TOKEN
uv run bench serve
```

`peer-alpha` stays `present`; `peer-bravo` becomes `absent`, and its Preview
blocks with `missing_credentials` naming `ocpi/peer-bravo/token` — while still
showing `https://raw.githubusercontent.com/…/versions` as the URL it would have
called.

**The six things to confirm, in order:**

1. the target determines which reference is used — visible in the card;
2. Preview never resolves a secret — §9 explains how to be sure;
3. no secret in the UI — search the page;
4. no secret in evidence — `grep -rF "$OCPI_PEER_ALPHA_TOKEN" evidence/ocpi/`;
5. no secret in logs — search the terminal running the server;
6. `auth_scheme` is `Token`, never the value.

For (4), the strongest version is the whole repository:

```bash
grep -rlF "$OCPI_PEER_ALPHA_TOKEN" . --exclude-dir=.git --exclude-dir=.venv
```

Empty output is the pass.

---

### Test 6 — `runtime.server` versus a target

**NOT EXECUTABLE MANUALLY IN THE CURRENT STATE.**

The combination does not exist in the corpus:

```text
open_meteo   7 endpoints with runtime.server   ·   0 targets
ocpi         0 endpoints with runtime.server   ·   2 targets
```

Producing it manually would mean adding a `targets.yaml` to Open-Meteo, which is
a corpus change, and the brief for this phase forbids creating anything to make a
test possible.

**What you can do instead** — read and run the automated test that covers it:

```bash
uv run pytest tests/test_targets.py::test_an_operator_pinned_server_survives_target_selection -v
```

It builds an endpoint carrying `runtime.server`, selects each target in turn, and
asserts the URL comes from `runtime.server` every time while the plan still
records which target was selected. That is the Open-Meteo subdomain correction
being protected.

**If you want this manually testable later**, the smallest honest way is a
`targets.yaml` for Open-Meteo whose targets point at hosts already on its
allowlist. That is a corpus decision — §10.

---

### Test 7 — A target's default headers and parameters

**Headers: exercisable. Parameters: not exercised by any real target.**

`peer-alpha` and `peer-bravo` each declare one default header and **no** default
parameters:

```yaml
default_headers:  { X-Request-ID: lab-peer-alpha }
default_parameters: {}
```

**For headers** — Preview `get__versions` under each target and confirm the
header block shows the target's own value, changing when you switch targets.

**For parameters** — mark as *not manually exercised*. The code path exists and
is covered by tests, but no target in the corpus uses it, and inventing one to
exercise it is exactly what this phase forbids.

**The precedence you would be checking**, for the record:

```text
spec_default  <  bench.yaml  <  target  <  endpoint  <  caller
```

Every value in the `Request` tab already carries its source badge, so if a target
ever does declare defaults, the field will read `target:<id>` and be visible
without any new interface.

---

### Test 8 — Evidence

**No new execution needed** if you did Tests 3 and 4. Three OCPI runs already
exist, two of them from the target validation.

**The question the evidence has to answer:** *which target produced this run?*

**In the interface:** `ocpi` → `get__versions` → **History** → **open** a run →
scroll to the **Run manifest** block at the bottom.

```json
"bench": {
  "target": "peer-alpha",
  "target_base_url": "https://ocpi.github.io/openapi-specification",
  "credentials": "authentication is required for this API; credential present at ocpi/peer-alpha/token (value never recorded)"
}
```

**Also confirm, in the observation's `Planned requests` block:**

```json
"target": "peer-alpha",
"server_source": "target:peer-alpha"
```

That second location matters: a run read back from disk answers the question from
its own observation, without needing the manifest.

**Known rough edge:** the History **list** does not show the target — only
`run_id`, time, experiments and statuses. You have to open a run. Record whether
that bothers you; it is §10 material, not a bug.

**From the shell, if you prefer:**

```bash
for r in evidence/ocpi/run-*/; do python3 -c "import json,sys;m=json.load(open('$r/manifest.json'))['bench'];print('$r', m.get('target'), m.get('target_base_url'))"; done
```

---

### Test 9 — State and Funnel are target-unaware

**This test exists to let you see a known limitation, not to find a bug. Do not
expect it to pass.**

With `peer-alpha` selected on `get__versions`, look at two places on the same
screen:

**The banner, at the top:**

```text
Credential available: ocpi/peer-alpha/token
```

**The State tab, immediately below:**

```text
request constructible   no
request blocked         yes
   ocpi requires a credential at env:OCPI_TOKEN, which is absent:
   $OCPI_TOKEN is not set in the workbench's environment.
```

**Two contradictory statements about the same endpoint, at the same moment.**

**Why:** `endpoint_state` and `api_surface` call the planner with no target, so
they describe the API's own configuration. The API's credential
(`env:OCPI_TOKEN`) really is absent; the *connection's* credential is present.
Both sentences are true about different things, and nothing on screen says which.

The API-level funnel says the same:

```text
constructible   0
blocked        16   missing_credentials 4 · unresolved_path_variable 12
credential     absent @ env:OCPI_TOKEN
```

Record this as **`target-unaware state/funnel`**. Judge how misleading it is in
practice — that judgement is the input to the decision in §10, and the fix is
deliberately not being made in this phase.

---

### Test 10 — Regression

Nothing here involves targets. This is the check that Etapa D changed nothing
for the APIs that do not use it.

**Elexon** → `get__generation_outturn_current`:

- Preview: URL from `operation.server`, `/bmrs/api/v1` intact, no target selector.
- Execute: HTTP 200, ~20 records, `object_list`.

**Open-Meteo** → `get__v1_marine`:

- Preview: the URL must be **`https://marine-api.open-meteo.com/v1/marine`**, and
  the source must read **`runtime.server`**.
- This is the single most important regression line in the guide. Seven
  Open-Meteo operations live on their own subdomains, no specification says so,
  and each was established by a 404. If that URL ever falls back to
  `api.open-meteo.com`, the correction has been undone.
- Execute: HTTP 200, columnar, `$.hourly`.

**Across both:**

- Preview sends nothing — watch the terminal; no request is logged and no run
  directory appears.
- Execute goes through the bench: a run directory with `manifest.json`,
  `interactions.jsonl`, `observations.jsonl`, `log.jsonl`.
- Budgets are respected: `requests_spent` never exceeds the API's cap.

---

## 6. What to record if something diverges

One observation per report:

```text
WHICH TEST     the number
WHAT I DID     API, endpoint, target, button
WHAT I SAW     the exact line on screen, or the JSON
WHAT I EXPECTED per this guide
RUN ID         if a request was sent
```

Raw is fine — screenshots, pasted JSON, run ids. Do not summarise a URL; paste
it, since the whole subject is which URL was built.

**Report even if the request worked.** A correct request under a wrong label is
the failure mode this interface exists to prevent.

---

## 7. Known limitations

Established before you start, so you do not spend time rediscovering them:

1. **The OCPI targets are demonstration hosts, not peers.** They answer 404. No
   public OCPI peer exists to point them at.
2. **The UI cannot execute against an evaluation-corpus API.** OCPI is
   `role: evaluation` and the workbench has no control for the guard. Preview
   works; Execute needs `allow_evaluation` through the API.
3. **State and Funnel ignore the selected target** (Test 9).
4. **The History list does not show the target** — you must open a run.
5. **`target.default_parameters` is not exercised** by any target in the corpus.
6. **`runtime.server` versus a target is not manually testable** (Test 6).
7. **The CLI has no `--target`.** `bench run` and `bench plan` reach only the
   API's own configuration.
8. **A credential shorter than 8 characters is not redactable.** The interface
   warns, and the value would reach evidence verbatim if a provider echoed it
   back. Use long fake tokens.

---

## 8. Decision points

Bring your judgement on each of these back; none is being decided in this phase.

### 8.1 Target-aware State and Funnel

Test 9 makes the contradiction visible. Three shapes are possible:

| option | what it would mean |
|---|---|
| **global per API** (today) | the funnel describes the corpus entry; a target-specific state is invisible |
| **per target** | the funnel becomes N funnels; every number in Findings 0007 acquires a qualifier |
| **both** | an API-level funnel plus a per-target view; more surface, and two numbers to keep consistent |

The cost of "per target" is not the code — it is that "314 of 318 constructible"
stops being a single fact about Elexon. Worth deciding deliberately.

### 8.2 CLI `--target`

`bench run` and `bench plan` cannot select a connection. The brief for Etapa D
asked for target selection in the workbench and said nothing about the CLI, so
nothing was added. Whether the CLI should reach the same connections is open.

### 8.3 `target.default_parameters`

Implemented and tested, unused by any real target. Either a target in the corpus
should exercise it, or it should be reconsidered — an unexercised path is a path
whose behaviour nobody has seen.

### 8.4 Target auth inheritance

Currently: a target's `auth` **replaces** the API's block whole. A target with no
`auth` inherits the API's. Merging was rejected because "which fields inherit?"
has no obvious answer. If you want a target to override only the `secret_ref`
while keeping the mode and scheme, that is a change to this rule.

### 8.5 Execute against an evaluation-corpus API from the UI

The guard is correct and the UI has no way to satisfy it deliberately. Options:
leave it (evaluation APIs are CLI-only), add an explicit confirmation in the UI,
or make the guard a per-run acknowledgement. Today it makes OCPI —
the acceptance case for targets — only half-testable in the interface.

### 8.6 `target` in `observations[].plans[]`

Etapa D added `target` and `server_source` to the recorded plan, alongside the
manifest. It is additive and changes no existing field's meaning, but it is the
evidence format. Confirm you are content with it there as well as in the
manifest.

### 8.7 Anything you find

Any behaviour not predicted by this guide belongs here. The guide was written
against the running implementation, so a divergence is either a real defect or a
gap in what was checked before writing it — both are worth knowing.
