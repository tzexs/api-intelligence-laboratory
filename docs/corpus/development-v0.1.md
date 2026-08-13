# Development Corpus v0.1 — frozen 2026-08-11

**Members:** `github`, `pokeapi`, `mock_provider`
**Status:** frozen. These three are the corpus that milestone 1's conclusions
([Findings 0001](../findings/0001-milestone-1.md)) were derived from.

Freezing means: the claim set produced by these three is now a **regression
baseline**. It may still be re-derived, but it may not silently change. A
parser change that alters any of them fails
`tests/test_frozen_corpus.py`, which forces the change to be a deliberate,
reviewed act rather than a side effect.

The exact contents are pinned in
[`development-v0.1.lock.json`](development-v0.1.lock.json).

| API | Artifacts | Evidence | Claims | Claim-set digest |
|---|---:|---:|---:|---|
| `github` | 2 | 2,173 | 2,432 | `e7a5c402ef8572c3…` |
| `mock_provider` | 2 | 89 | 107 | `2043d2d172f7fa1e…` |
| `pokeapi` | 1 | 18 | 26 | `5bd0b1835e587d18…` |

The digest is `sha256` over the sorted list of claim ids. Because claim ids are
content-addressed, the digest changes if *any* claim's subject, predicate,
value, evidence, or context changes — and does not change when only timestamps
differ.

---

## Why freeze now

Two reasons, both about not fooling ourselves.

**The corpus is about to grow, and growth is when baselines get lost.** Adding
sources means touching extractors. Without a pinned baseline, a change made for
Elexon that quietly alters what we concluded about GitHub would be invisible,
and Findings 0001 would silently stop describing the repository it was derived
from.

**Findings 0001 §5 lists two model changes we expect to make** — refutation
(§5.2) and canonical subject identity (§5.5). Both will change claims. Having
the before-state pinned is what makes the after-state a measurement rather than
a replacement.

---

## What "frozen" does *not* mean

- **Not immutable inputs.** Sources can still be re-acquired; a provider
  changing their spec produces a *new* artifact alongside the old one, which is
  the point of content-addressing.
- **Not exempt from experiments.** New runs against these APIs are welcome and
  append new runtime evidence. Only the *derived static* claim set is pinned.
- **Not a promotion to regression corpus in the mission §16 sense.** That
  requires a solved case worth defending. This is a baseline, not a guarantee.

---

## Known caveats, carried forward

Recorded here so they are not rediscovered as surprises:

1. **`mock_provider` cannot falsify anything.** Every behaviour it exhibits was
   written to be caught. Its value is enabling experiments impossible against a
   third party; it is not evidence about the framework.
2. **Two of three were chosen by whoever built the extractors.** Selection bias
   is unmeasured and, on this corpus, unmeasurable.
3. **`github` claims are dominated by one path.** 2,432 claims describe
   `/repos/{owner}/{repo}/issues` and the schema reachable from it. Nothing here
   generalises to GitHub as a whole.
4. **All three are competently engineered.** Even the mock is competently
   mendacious. The corpus has no coverage of genuinely sloppy APIs.
