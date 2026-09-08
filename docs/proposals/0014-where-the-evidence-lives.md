# Proposal 0014 — where the evidence lives

*Status: decided and implemented on 2026-09-08 — stages 1 and 2 of §6; stage 3
is designed here and not built. This is step 6 of
[Proposal 0013](0013-the-workspace-leaves-the-repository.md), and it gets its
own file because 0013 §6 said it should: it is independent of the five steps
before it, and it is the one that an ephemeral filesystem forces.*

---

## 1. The measurement, first

0013 §7 question 3 said this proposal should start by measuring, because the
size of a run decides whether a bucket is a cost line or a rounding error, and
guessing at it would have decided the retention rule by accident. So: the
existing `evidence/` tree, on 2026-09-08.

| | |
|---|---|
| runs | 224 |
| recorded interactions | 291 |
| total | 6.50 MB |
| mean per run | 29.7 KB |
| median per run | 7.7 KB |
| p90 per run | 35.0 KB |
| largest run | 481.5 KB |

Where the bytes are:

| file | share |
|---|---|
| `interactions.jsonl` | 82% |
| `observations.jsonl` | 10% |
| `manifest.json` | 4% |
| `log.jsonl` | 4% |

So a run *is* its recorded responses, and everything else is rounding. The
distribution is skewed — median 7.7 KB against a mean of 29.7 KB — and one
API, Elexon, is 4.72 MB of the 6.50 MB. Per interaction the median is 1.4 KB,
the 99th percentile 438.6 KB, and the largest 478.6 KB.

**The tail is already bounded.** `lab.runtime.recorder.MAX_RECORDED_BODY_BYTES`
truncates a recorded body at 512 KB and keeps the sha256 of the whole thing, so
no single interaction can exceed that however large the response was. That is
what makes the numbers above projectable rather than a sample of whatever
happened to be small.

### What that projects to

At a hundred people doing twenty runs each a working day — generous for an
instrument somebody uses to investigate an API, not to serve traffic:

| | |
|---|---|
| runs per day | 2 000 |
| per day | ~58 MB |
| per year | ~21 GB |
| S3 standard, end of year | **about $0.50 a month** |

**It is a rounding error.** That is the finding, and it decides two things.

- **No retention rule.** Deleting evidence to save fifty cents would be
  deleting the observations this instrument exists to make. If the number is
  ever wrong it will be wrong slowly, and the same measurement re-run says so.
- **No compression, no packing, no tiering.** All of it would be complexity
  bought with a rounding error, and every one of them makes a run harder to
  read by hand.

The bucket is not why this proposal exists. **An ephemeral filesystem is.**

---

## 2. What is actually wrong

Nothing, on a laptop. `evidence/<api>/<run>/` is four files a person can open,
and that is worth keeping.

On a deployment it is the last thing tying a run to one machine. Every
workspace object became a row in 0013, so two web replicas can serve the same
workspace — but a run recorded on replica A is four files on replica A's disk,
and replica B answers "no runs" for it. A container restart loses them
outright.

Two smaller things follow from the same cause. A worker executing a run from
the queue writes evidence where the worker is, not where the interface will
look for it. And a workspace API materialised into a temporary directory
records to the workspace root only because `Workbench.api` rebinds `api.root`
by hand — a fix that works and that nothing enforces.

---

## 3. What moves, and what does not

| | today | proposed |
|---|---|---|
| The four files of a run | `evidence/<api>/<run>/` on disk | the same four objects in a bucket, same names, same JSONL |
| The index — which runs exist, what each observed | rows already, written by `bench db sync` | unchanged |
| `runs/` — milestone-1 experiment runs | on disk, in git for the research corpus | **unchanged.** Research material, reviewed in a pull request |
| `knowledge/` | derived, on disk, in git for the corpus | **unchanged**, and out of scope |

The layout in the bucket is the layout on disk with a workspace in front of it:

```
evidence/<workspace>/<api>/<run-id>/manifest.json
                                   /interactions.jsonl
                                   /observations.jsonl
                                   /log.jsonl
```

The workspace segment is there for the reason `lab.platform.storage.key_for`
already puts one in a document key: so a bucket policy can be written per
tenant later, and so an object found loose is attributable.

---

## 4. The shape of the change

**A run is uploaded whole, when it closes.** S3 has no append, and a run is
already written as a unit: the recorder holds the run open, and closing it is
where the upload goes. Streaming each line would mean either a request per
interaction or an object per interaction, and both trade a large amount of
machinery for a file that is 29.7 KB.

**The reader is four functions.** `run_dirs`, `read_manifest`,
`read_observations`, `read_interactions` in `lab/bench/evidence.py` are what
every one of the thirty-odd call sites goes through. They gain a store behind
them; nothing else changes. That is the same trick step 4 used for APIs, and
it works here for the same reason: one seam, already there.

**The store is the seam that exists.** `lab/platform/storage.py` has
`LocalStorage` and `S3Storage` behind one interface, chosen by
`LAB_S3_BUCKET`, and `compose.yaml` runs a MinIO so the real path is exercised
in tests. Nothing new is needed to decide where bytes go.

**The filesystem stays the default.** With no bucket configured a run is four
files under `evidence/`, exactly as now, and `lab run` on a laptop behaves as
it always has. This is a deployment concern and should read as one.

---

## 5. What gets worse

**Opening a run is no longer `cat`.** On a deployment the files are in a
bucket, and reading one by hand means the interface, the CLI, or the AWS
console. The mitigation is that the CLI already prints a run
(`bench evidence`), and it goes through the four functions, so it keeps
working — but somebody used to `less evidence/elexon/run-…/interactions.jsonl`
will notice.

**A read is a network call.** The interface reads runs on screens that list
them, and a listing that made one request per run would be slow in a way the
filesystem never was. `run_dirs` returning keys from one prefix listing rather
than one call per run is the mitigation, and it is a real constraint on the
design rather than an optimisation to add later.

**A partial upload is representable.** A process killed between writing the
first object and the last leaves a run that exists and is incomplete. The
manifest is written **last**, so a run without one is a run that did not
finish — which is the same rule the filesystem version already relies on, made
explicit.

---

## 6. Staging

| # | what | why this order |
|---|---|---|
| 1 | **An evidence store behind the four readers** | The seam, with the filesystem as its only implementation. Nothing changes behaviour; everything after it is a store swap |
| 2 | **Upload on close, read from the bucket** | The actual move. Guarded by `LAB_S3_BUCKET` being set, so an unconfigured install is untouched |
| 3 | **The worker and the materialised-API case** | A run executed off the request thread, and the `api.root` rebinding, both stop mattering once the destination is a bucket rather than a directory |

Each is shippable alone, and step 1 is worth having even if 2 never happens: a
named seam is where the next person looks.

---

## 6b. What building it found

**A zero-length upload costs the next request thirty seconds.** A run with no
interactions — a dry run, or one that aborted before sending — writes an empty
`interactions.jsonl`. Uploading it against MinIO leaves the connection in a
state the *next* request waits out: measured at 30.26 s for the request after
it, reproducibly, and 0.00 s when the empty one is skipped.

Nothing is lost by not uploading it. An object that is absent and an object
that is empty read identically — both become an empty list — which is also
true of the file on disk this mirrors. So `put_run` skips an empty file, and
`test_an_empty_file_is_not_uploaded` holds it there with a time bound rather
than a comment.

Worth stating because it would not have shown up in review: it is invisible
until something actually uploads to something, and the run it slows down is
the boring one that recorded nothing.

---

## 7. Open questions

1. **Does `run_dirs` list, or does the database answer?** The runs of an API
   are already rows — `bench db sync` writes them — so "which runs exist" has
   two possible answers, and two answers is the thing this repository keeps
   refusing to have. Listing the bucket is honest and slow; asking the
   database is fast and can disagree with the bucket. My position is to list
   the bucket, because the bucket is the record and the index is a mirror, and
   to revisit only if it measures badly.

2. **What happens to a run recorded before the bucket existed?** A workspace
   with runs on disk and a bucket newly configured has evidence in two places.
   Adoption — upload once, on first read, the way every registry in 0013
   adopts its files — is the obvious answer and is not free: 224 runs is
   nothing, a customer with a year of them is not. The alternative is to read
   both, filesystem first, forever. I lean to adoption with a command rather
   than on first read, so it is a thing somebody chooses at a moment they pick.

   **Decided by building, 2026-09-08: read both.** The bucket is listed and
   the disk is read underneath it, so a workspace that gains a bucket loses
   nothing and needs no migration step to be safe. A command that uploads the
   backlog is still worth having — without one those runs stay on one
   machine — but it is now an improvement rather than a prerequisite, which is
   the right order for something with a customer's evidence in it.

3. **Should `runs/` follow?** It is the milestone-1 experiment tree, it is
   research material, and it is in git for the eleven corpus APIs. I say no,
   and that it stays exactly where it is — but a workspace API that somebody
   runs `lab run` against produces one, and that directory is nobody's
   research. Worth deciding before step 2 rather than after.
