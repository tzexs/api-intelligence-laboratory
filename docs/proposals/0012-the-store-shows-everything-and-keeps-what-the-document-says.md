# Proposal 0012 — the Store shows everything, and keeps what the document says

*Status: decided with the owner on 2026-09-07 and implemented in stages. Stages
(a) and (b) are in the change this file arrives with; stage (c) is designed
here and not built.*

---

## 1. The ask

> Não quero que subam com um comando. Elas têm que estar lá. Catalogadas no
> banco de dados. E se por acaso for mais fácil armazenar em algum outro lugar
> me diz que podemos trabalhar nisso.

Read plainly: the APIs the catalog names should *be in the Store*, present
and catalogued in the database, without an owner running an approve command
per row. And if the database is a better place than files for what a document
says, the database it is.

Proposal 0011 built three doors into the Store and left two decisions open.
This closes both:

- **Store visibility.** #13 made the shelf what is ready and approved (7 APIs);
  the catalog seeded a queue. That was the wrong shape for this owner: a
  catalog of 496 APIs that shows 7 is a catalog that hides 489. The Store now
  shows every listing, and says of each what it is.
- **Where the record lives.** Proposal 0010 drew the line at *whose it is*: the
  research corpus stays in files and git; what people add through the
  workbench is the database's. What a preparation pass reads out of a
  provider's document is nobody's hand-written research; it is 3 448 rows for
  Cloudflare and 6 for INPE, and it belongs in the database, not in a pull
  request.

---

## 2. What a listing is now

Every listing is in the Store unless the owner declined it. Each one carries
a **state**, which is what the shelf sorts and filters by:

```text
ready        a corpus API with its endpoints imported and vouched for: callable
             today, through the planner, the budget and the recorder
documented   a catalog entry whose OpenAPI document was found and read: its
             operations are rows in the database, its servers are known,
             nothing has been confirmed and nothing can be called yet
described    a catalog entry with only the catalog's description: name,
             region, category, documentation, whatever a page said in words
declined     the owner said no; kept with the reason, out of the shelf
```

The old `kind` (catalog | corpus) and `standing` (candidate | prepared |
declined | personal | submitted | published) stay as what they were --
where a row came from, and where it sits in the vouching -- and the state is
the third axis, the one the Store shows.

What needs the owner is what the review queue holds, and it is smaller: an
entry with nothing read yet (prepare it, build it by hand, or decline it), an
API somebody submitted, a vouched-for API with no endpoints. A documented
entry needs nobody; it is on the shelf saying what its document says.

**Taking** a listing into a library holds it whatever its state. A `ready`
one can be used in a project today. A `documented` or `described` one is held
as documentation, which is what #12 had and #13 removed; stage (c) is what
makes holding a documented one lead somewhere.

---

## 3. What the database keeps

Two tables, in the Store group beside `store_listing` and `library_entry`:
neither is workspace-scoped, because the Store crosses organisations and a
document read once is read for everybody.

```text
store_document    one per listing: the document's bytes, sha256, media type,
                  where it came from (a URL, or bundled:<file>), its title
                  and version, the servers it declares, how many operations,
                  when it was read
store_operation   one per operation: key, method, path, summary, tags,
                  parameter count, pagination style and its basis, response
                  formats -- and `definition`, the importer's own
                  EndpointDefinition as JSON, exactly what it would have
                  written to corpus/<id>/endpoints/<key>.yaml
```

The bytes are kept so that building the API later refetches nothing and
builds from the document a person saw. The definition is kept as the
importer's own object rather than a summary, so there is one reader of
documents in this repository and a row is the file it would have been --
Proposal 0010's "a row is turned into that shape at the edge" needs exactly
this. A document that declares no server gets `operation.server: unknown`,
which is what the corpus already says when it does not know.

`store_listing.published` goes back to *true* for a catalog row: the shelf is
the catalog, and `declined_at` is what takes a row off it.

Preparation writes these. Finding a document (through any of 0011's doors)
records it and its operations; concluding there is none removes them; a pass
that could reach nothing keeps what an earlier pass read. A document the
catalog names -- a `spec_url` on the row from the file -- is read directly
before any search, so a fresh database reaches `documented` for the 36 with
one cheap pass, and the five shipped documents are read at seed time with no
network at all.

---

## 4. The boundary does not move; the confirmation does

"Fetching a description of an API is not permission to call one" is the rule
the runtime rests on, and nothing here touches it. A documented listing is
not callable: it has no `allowed_hosts`, it is not in the corpus, the planner
has never seen it. The servers on `store_document` are what the document
declares, shown as such, and nobody has confirmed them.

The confirmation that Approve used to give -- the owner reading the servers
and pressing the button -- moves to the person who takes the API to use it.
That is stage (c).

---

## 5. Stages

**(a) The Store shows everything.** `offered` for a catalog row is "not
declined"; the seed publishes; a migration publishes the rows already there.
The state is computed on the row and is a filter and a facet. The queue
narrows to what needs the owner. `bench store approve --all-prepared` reads
the documented listings off the shelf rather than the queue. *Built.*

**(b) The document is read into the database.** The two tables; the reader
(`lab/store/documents.py`), which is the importer's `build_definitions` run
against a transient spec; preparation records and clears; the listing page
shows the document (title, version, servers, count) and its operations. The
five shipped documents are read at seed time. *Built.*

**(c) Taking a documented listing builds it.** When a person adds a
documented listing to a project (or takes it with the intent to use it), they
are shown the servers the document declares and confirm them -- the same
confirmation New API asks for -- and the rows are materialised: an `api` row
of their workspace and its `endpoint` rows, written from `definition`, with
the confirmed hosts. For a run, the workspace API is written to a temporary
directory in the corpus's shape, which is what `bench db sync` already does
in reverse and what 0010 §3 chose. A document that declares no server asks
for a base URL at that moment, the way Approve does today. *Not built.* Until
it is, Approve (files, git) remains the way a documented listing becomes
ready, and the owner's by-hand door remains for entries with no document.

---

## 6. What stays as it was

- The research corpus: files, git, `lab`/`bench` unchanged.
- Approve: builds a documented listing into `corpus/` and vouches for it. It
  is no longer the only way onto the shelf, and it is still the way onto the
  research corpus.
- Decline, prepare, build by hand, submit and withdraw for corpus APIs, the
  three bases, the search grammar (plus `state`).

---

## 7. Open

- **Bytes in the database.** Cloudflare's document is about 10 MB; the 36
  together are tens of megabytes; a thousand listings would be hundreds. Fine
  for Postgres and SQLite today; object storage (the `s3` extra already
  exists for uploaded documents) is the move if it stops being fine.
- **Re-reading.** A document changes under its URL. Preparation replaces the
  rows when the sha256 changes; nothing here tells a person who took the
  listing that it did. Stage (c) should.
- **The workspace `api` row versus the Store's operations.** After (c) an API
  exists twice: as the Store's reading of the document, and as a workspace's
  confirmed configuration built from it. That is one document and two
  decisions about it, and they should stay two rows.
