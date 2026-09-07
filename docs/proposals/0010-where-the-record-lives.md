# Proposal 0010 — where the record lives

*Status: design, decided in stages. This one changes the oldest invariant in
the project, so it was written before any code rather than beside it. All five
steps of §5 shipped with
[Proposal 0013](0013-the-workspace-leaves-the-repository.md), on 2026-09-07
and 2026-09-08: everything a customer owns is a row, the corpus is still files
in git, §3's materialisation is `lab.apis.materialise`, and §4's escape hatch
is `bench export`. This proposal is done.*

---

## 1. What is actually wrong

Two things, and only the first one is the one everybody talks about.

### Attribution over an editable record is a fiction

[Proposal 0008](0008-attribution-and-permissions.md) put `created_by`,
`updated_by` and a change log on every object a person makes. All of it is true
for changes made through the interface and **silently false for any other kind**.
If somebody opens `corpus/github/api.yaml` in an editor, the database's answer to
"who changed the base URL" is *nobody*, stated with the same confidence it states
everything else. A wrong attribution is worse than a missing one, because it is
believed.

That was known when 0008 was written. What follows was not.

### `corpus/` is holding two different things, and nobody chose that

There are eighteen directories in `corpus/`. Some are research material —
`github`, `pokeapi`, `elexon`, `mock_provider`, `open_meteo`, `smard` — chosen
deliberately, each one filling a behavioural cell, reviewed and diffed like any
other file in this repository.

And some are `halhsjksa`, `diego_s`, `_dcs_brief`, `case_portal`.

Those arrived through the workbench, because "add an API" writes into `corpus/`,
and **every one of them is tracked by git**: `diego_s` is 225 files, `case_portal`
is 224. So the interface has been committing somebody's working notes into the
research corpus, and the corpus has quietly stopped being a corpus.

This is not a hypothetical about a future customer. It has already happened, on
this branch, and the record flip is the occasion to fix it.

---

## 2. The line that matters is not the one I drew before

Proposal 0008 §4 said: configuration moves to the database, evidence stays in
files. That is too coarse, and the eighteen directories are why. **The useful
split is not configuration-versus-evidence — it is whose it is.**

| | what it is | who reviews it | where it should live |
|---|---|---|---|
| **The research corpus** | `github`, `pokeapi`, `elexon`, `mock_provider`, … — an API earns its place by filling a behavioural cell | a person, in a pull request | **files, in git.** Nothing about this is improved by a database |
| **Workspace objects** | a customer's projects, saved requests, plans, connections, datasets, profiles, secret declarations, and the APIs *they* added | nobody, ever | **the database** |
| **Evidence** | `runs/`, `evidence/` — content-addressed, immutable | a person, by opening it | **files, and eventually object storage.** The method depends on it |

Git is already a better audit trail than the one we built: it has the author, the
time, the diff and the review. `lab rebuild` reporting drift across the corpus is
a research output, and `docs/corpus/baselines/` diffing v0.2 against v0.3 is a
`git diff`. Moving the corpus into a database would cost all of that and buy an
attribution column for changes that already have a better one.

**So the corpus stays in files, and this proposal is narrower than 0008 said.**
What moves is what a customer owns — which is also, exactly, everything the
attribution work in 0008 was built for.

---

## 3. What that means concretely

An API added through the workbench stops being a corpus entry. It becomes a row,
owned by a workspace, attributed to whoever added it, and invisible to git.

Two consequences worth being explicit about.

**`lab` and `bench` read the corpus from disk**, in a dozen modules —
`lab/acquire/`, `lab/extract/`, `lab/experiments/`, `lab/bench/`. If a
customer's API is a row, those cannot run against it without a read path they do
not have. Either they gain one, or a customer's API is materialised to a
temporary directory before a run. **The second is much smaller and is what I
would do**: the runner keeps one way to read an API, and a row is turned into
that shape at the edge, which is what `bench db sync` already does in reverse.

**The research corpus keeps working exactly as it does today.** No milestone-1
command changes, no baseline is invalidated, and `lab coverage` still answers
which behavioural cell is empty.

---

## 4. What gets worse

Worth naming, because both are real and neither is fatal.

**You can no longer fix a broken workspace object with an editor.** Today, a
connection with a wrong account identifier is a two-second edit in vim. After
this it is a form, or a CLI command. For a research instrument that is a genuine
loss, and the mitigation is that the CLI keeps a path — one that records who used
it, which vim never did.

**A row is not diffable by opening it.** The change log answers "what changed"
better than a diff does, and answers "what does this look like now" worse.
`bench export`, writing the YAML tree a person can read and diff, is the answer,
and it should exist from the first day rather than be added after somebody asks.

*Built, 2026-09-08.* `lab/export.py` and `bench export <dir>`, export-only,
refusing to write into the workspace itself. Proposal 0013 §5.5.

---

## 5. Staging

Not one switch. Five, smallest first, and each one shippable alone.

| # | what | why this order |
|---|---|---|
| 1 | **`connection` and `dataset`** | Newest, smallest, three files, and already the most database-shaped — `SourceDataset.connection_id` is the one non-nullable reference in the mirror. If the pattern is wrong, it is wrong here for the price of three objects. |
| 2 | **`auth_profile` and `secret_ref` declarations** | Small, and the ones where attribution matters most: who named a credential is a question somebody will be asked. |
| 3 | **`project`, `saved_request`, `plan`** | The bulk of what a person makes, and where "who changed this" is asked most often. |
| 4 | **APIs added through the interface** | The largest, and the one that needs §3's materialisation. Ships with the corpus split: an API is a row or a corpus entry, never both. |
| 5 | **`bench export`** | The escape hatch. Last only because it is not blocking; first if anybody flinches at 1. |

Each step is: write to the database, read from the database, and leave the files
as an export. The sync inverts direction one entity at a time, and
`bench db sync` keeps working for the entities that have not moved — which is
what makes this five changes instead of one.

---

## 6. Migration

There is nothing to migrate for anybody who has run `bench db sync`: the rows are
already there, and the tables have carried natural keys beside the ids since
0005 for exactly this reason. The step that matters is the verification —
**re-read every object from the database and compare it against the file it came
from**, per entity, before the read path switches. A mismatch there is the whole
risk of this proposal, and it is cheap to check.

---

## 7. Open questions

1. **What happens to `halhsjksa`, `diego_s`, `_dcs_brief`, `case_portal`?** They
   are somebody's working notes, committed to the research repository by
   accident. They can be moved into the database as workspace objects and
   deleted from git, or left where they are and grandfathered. I would move them
   — leaving them means the corpus is still two things, and the next person to
   read `lab coverage` still gets a wrong answer.

   **Decided, 2026-09-06.** Out of git, not off the disk: untracked, so the
   machine that has them keeps working until step 4 makes them rows. And the
   rule inverted rather than patched — `corpus/`, `evidence/`, `knowledge/` and
   `runs/` are allowlists in `.gitignore`, eleven names, and CI fails if a file
   outside them was forced in. Three shells with no endpoints and no evidence
   (`entsoe`, `ocpp`, `overpass`) left under the same rule;
   `docs/corpus/candidates.md` says what it takes to return.

2. **Does the corpus need attribution at all?** My position is no: git has it,
   and better. But if a corpus entry is ever edited through the interface, that
   edit has no author unless the interface refuses to make it — which might be
   the right answer, and is a one-line refusal rather than a feature.

   **Decided, 2026-09-06.** No attribution for the corpus while it is files:
   git has author, time, diff and review, and better. What the interface writes
   into `corpus/` today is ignored by git under the rule above, so it is a
   working copy on one machine and not the record; attribution for it arrives
   with step 4, when it becomes rows, and not before.

3. **Where does `bench export` write, and is it round-trippable?** An export that
   cannot be re-imported is a report; one that can is a backup, and a backup
   invites somebody to edit it and import it back, which is the editable record
   again by another name. I lean to export-only, and to saying so in the file it
   writes.

   **Decided, 2026-09-06.** Export-only, and the file says so in its header.
   Binding on step 5 when it is built.

4. **Object storage for evidence, now or later?** Independent of everything
   above, and it is what an ephemeral filesystem forces. The seam exists
   (`lab/platform/storage.py`); pointing the evidence tree at it is its own
   change and should not ride along with this one.

   **Decided, 2026-09-06.** Later, and separately: after the flip, as its own
   proposal. Nothing in steps 1 to 5 depends on it.
