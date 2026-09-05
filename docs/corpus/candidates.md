# Candidates

APIs that sat in `corpus/` as a shell — an `api.yaml` and one acquired source,
no endpoint definitions, no evidence, no statements — and left when the corpus
became an allowlist (`.gitignore`; Proposal 0010, question 1; decided
2026-09-06). Nothing here is a judgement about the API. It is a record that the
work was not done, and of what the work is.

An API comes back the way every entry arrived: a reviewed commit that adds its
four lines to `.gitignore`, a `corpus/<api>/` directory with endpoint
definitions, evidence from `bench run`, and a cell in `lab coverage` that
nothing else fills — or a sentence in the commit saying why a filled cell is
worth a second occupant.

| API | Tier | Role | Where it sat in `lab coverage` | What it would take |
|---|---|---|---|---|
| ENTSO-E Transparency | B | evaluation | `no_openapi`; `structured` errors; `not_observable` deletion; `none_signalled` rate limit | A security token (`ENTSOE_SECURITY_TOKEN`), endpoint definitions, one `bench run`. Every cell it sat in already has an occupant. |
| OCPP | C | evaluation | the same four cells as ENTSO-E | OCPP is a WebSocket protocol between a charge point and its management system, not an HTTP API. Whether the bench can hold it at all is a question about the bench, and it comes first. |
| Overpass | A | evaluation | `no_openapi`; `unstructured` errors; `not_observable`; `none_signalled` | A query language in a POST body; endpoint definitions and evidence. Would join Open Charge Map and PokéAPI as the third `unstructured` occupant. |

Eight cells were empty the day this was written — `tombstone`, `deletion_feed`
and `postman_only` among them; `lab coverage` lists them all. An API that fills
one of those earns its place on arrival.
