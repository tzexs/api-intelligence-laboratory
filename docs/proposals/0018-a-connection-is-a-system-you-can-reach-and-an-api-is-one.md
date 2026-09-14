# Proposal 0018 — a connection is a system you can reach, and an API is one

*Status: design, agreed in conversation on 2026-09-14. Stage 1 of §6 landed
the same day and is described in §8; stages 2–5 are not implemented.
Everything below is either the owner's decision, something the code already
says, or a question that has to be answered before the first line is written.
Written because the session it was designed in had run long, and a design
carried in somebody's head is a design that gets re-litigated.*

---

## 1. What the owner asked for

Three things, in one message, and the second reorganises the others.

> Na parte de criar as conexões, deve ter uma opção de importar a senha ou
> somente digitá-la. Isso porque nem todos os usuários vão querer adicionar os
> secrets. (…) Se for password reference o secret tem que estar em "Secret", se
> o usuário quiser digitar, digita direto na conexão.

> Também temos que definir melhor o que são os Authentication Profiles (…)
> Sinto que quando falamos de Source e Destination no Authentication Profiles
> estamos falando das Connections, que já estão sendo cobertas. (…) Vamos ter 3
> categorias: Source, Destinations e APIs. (…) Na parte de APIs temos que
> conseguir selecionar endpoints específicos. (…) é tipo um subgrupo da
> definição de API mas não necessariamente são endpoints (…) no Projeto podemos
> ter mais de um endpoint de uma mesma API e também outros endpoints de outras
> APIs (…) Como se fossem tasks dentro do Projeto. Mas temos que ter somente um
> Connection Destination (e, se aplicável, um Connection Source).

> "Um perfil é um esquema (nome do header, parâmetro, scheme, scopes, grant
> OAuth); uma conexão é um sistema (usuário + senha por referência)." Mas
> acredito que isso tenha que ser junto.

And, on the third:

> Esquece isso. (…) a parte de APIs vai ser importante para usar alguma das APIs
> da lista ou simplesmente criar uma a partir de documentação ou do outro modo
> que já está disponível.

---

## 2. The confusion was real, and it was leftover

Worth recording because it is the reason to trust the rest of this.

`AuthProfile.category` offered `source`, `destination` and `both`, and the
profiles screen grouped by it. **Nothing read a `destination` profile.**
`usable_for` was called in two tests and nowhere in `lab/`. The connection
model says why, in its own words:

> This used to be `auth_profile_id`, pointing at an `AuthProfile`. That
> indirection came from the source side meaning "an API", where a profile
> carries a whole authentication *scheme* — a header name, a query parameter,
> an OAuth grant. A warehouse has none of that: it wants a user, which is
> already in `config`, and a password. So the profile contributed one field and
> a category check that hid the credential people actually had, and the
> reference now sits here where it belongs.

And the service agrees: *"The connection names its own reference now, so there
is no profile to resolve first."*

So the screen offered a side the product had stopped honouring. The owner did
not misread it; it was wrong. Stage 1 (§8) removed it.

---

## 3. The model

### 3.1 One `Connection`, three kinds

A connection becomes **a system Forge API can reach, and how to authenticate to
it**. `Connection.direction` already holds `source | destination`; a third joins
them.

| kind | what it reaches | what authenticates it |
|---|---|---|
| `source` | a database or warehouse read from | a user in `config`, a password |
| `destination` | a warehouse written to | the same |
| **`api`** | an API in this workspace | **a scheme** — header name, query parameter, scheme word, scopes, grant — **and** a credential |

The `api` kind is what absorbs `AuthProfile`: the owner's *"acredito que isso
tenha que ser junto"*. The scheme fields move onto the connection; the concept
of a profile disappears rather than being renamed.

**Reuse survives, and it was the reason profiles existed.** A profile sat at the
top level because *"the same corporate API key answers endpoints across several
investigations, and copying it per project would make one credential into
several configurations that drift."* A connection is workspace-level too, and
several projects reference one. Nothing is lost by folding them.

The existing `http` connection type is **not** this. It belongs to the
destination spike — posting a recorded response somewhere — and stays where it
is.

### 3.2 An `api` connection selects endpoints

> é tipo um subgrupo da definição de API mas não necessariamente são endpoints

A selection over one API's definition: *these* operations are in play here.
Not a copy of them — the API still owns method, path, parameters, budget and
allowlist, exactly as a project membership never copied an API.

**The question this has to answer before anything is built** is how it relates
to a **saved request**, which already exists and is already "one question a
person wants to ask an endpoint". The answer I would defend:

- a **connection's selection** is workspace-level and carries no values: *which
  operations of this API this credential is for*;
- a **saved request** is project-level and carries values: *with these
  parameters*.

If that is right, they compose and neither is redundant. If it is not, one of
them has to go, because two mechanisms for "which endpoint" is the drift this
codebase keeps refusing to accept.

**Answered by the owner on 2026-09-14:** *"Concordo com essas definições."*
The split above is the design. A connection's selection says which operations
a credential is for and carries no values; a saved request asks one of them a
question, with values. Stage 3 builds on that.

### 3.3 A project's cardinality changes

> temos que ter somente um Connection Destination (e, se aplicável, um
> Connection Source)

| | today | proposed |
|---|---|---|
| APIs | `members`, many | many `api` connections — *the tasks* |
| destinations | `destinations`, **many** | **exactly one** |
| source | not modelled | **at most one** |

This is a narrowing, so it needs an answer for a project that already
references two destinations. Refusing to load one would take somebody's project
off every screen; the shape that fits this codebase is to keep both, render the
second as a state to resolve, and refuse to *add* a second from then on.

### 3.4 Two ways to give a password

> Se for password reference o secret tem que estar em "Secret", se o usuário
> quiser digitar, digita direto na conexão.

Two paths on the connection form:

1. **A reference** — `env:…`, `aws:…`, `azure:…`, as today, managed on the
   Secrets screen.
2. **Typed here** — for somebody who will not stand up a vault, which for a
   customer paying fifty cents is the difference between usable and not.

**This is the part that changes a promise the product has been making.** Every
model in this repository is built so that no field a credential value could
occupy exists: `extra="forbid"`, and the docstrings say *"these files are
versioned"*. Two observations:

- That reason no longer describes where a connection lives. Since Proposal
  0013 a connection is a row in PostgreSQL, not a file in git.
- The rule is still worth most of what it bought. A typed value has to be
  encrypted at rest, never rendered, never exported, and deleted with the
  connection that owns it.

**Open, and the owner's to decide:** where the encryption key lives (Key Vault
on Azure, an environment variable locally), what happens to those values in a
database backup, and whether a workspace may be configured to refuse typed
passwords entirely — which is the setting an enterprise customer will ask for
first.

**Answered by the owner on 2026-09-14:** *"A chave vive em secrets."* The key
is a secret like every other: reached by reference through the same resolver
that reaches a warehouse password — `env:` locally, `azure:` a Key Vault entry
in production — and never held by the product. The other two questions follow
from that answer rather than needing one of their own. A backup carries
ciphertext and no key, so a restore without the key renders every typed
password as *unresolved*, with the key's reference named as the reason; and a
workspace that must not hold typed passwords simply names no key, because a
typed password is refused at save time when the key cannot be reached. §9
records how stage 2 built it.

---

## 4. What the APIs screen becomes

Per the owner's third message: unchanged in shape. It is where somebody takes
an API from the list, or creates one from a document, or describes one by hand.
The "which of these can I actually use" question moves to Connections, where
choosing one is the act that needs the answer.

---

## 5. What this must not become

**Not a second way to say which endpoint.** See §3.2. If the selection and the
saved request cannot be told apart in a sentence, only one of them survives.

**Not a place secrets accumulate quietly.** A typed password is a deliberate
convenience with a stated cost, not the default that makes the reference path
wither. The form should make the reference the obvious choice for somebody who
has a vault.

**Not a rename.** `AuthProfile` is removed, not renamed to `ApiConnection`. A
concept that survives under a new name keeps its old screens, its old
confusion, and its old category.

---

## 6. Staging

| # | what | why this order | state |
|---|---|---|---|
| 1 | **Drop `destination` from `AuthProfile`** — the category, the screen's grouping, the form's scope | Independent of everything else, agreed, and removes a lie the screen tells today | **done 2026-09-14** — §8; revision `dac41eeeb270` |
| 2 | **Two password models on the connection form** | Self-contained, and the one the owner wants soonest. Needs the key decision of §3.4 answered first | **done 2026-09-14** — §9; revision `3e7b84796603` |
| 3 | **The `api` connection kind**, with its scheme fields and its endpoint selection | The heart. Needs §3.2 answered first | **done 2026-09-14** — §10; revision `4e830842f081` |
| 4 | **Project cardinality** — one destination, at most one source, many API connections | Depends on 3 existing | **done 2026-09-15** — §11; revision `6985f2a1ac4a` |
| 5 | **Remove `AuthProfile`** and migrate what exists onto `api` connections | Last: it is the removal that only becomes safe once 3 and 4 carry what it carried | **done 2026-09-15** — §12; revision `02f30fd8f45b` |

---

## 7. Where the repository stands, for whoever picks this up

- Branch `claude/proposal-0018-connections-apis-a14290`, from `master` at
  `56a840c`. PR #30 — `minio/minio` stopped being pullable from Docker Hub and
  `compose.yaml` now uses `quay.io/minio/minio`, pinned — merged on
  2026-09-13, so the fixture starts and the suite tests something again.
- Recently merged: Proposal 0016 (the diagnosis, the pre-create check, "Test
  this API"), 0015 stages 1/2/4 (ingestion plan rows, the read-only panel,
  resolution), 0017 (a) (payments, seats, invitations), 0013 step 7 (the image,
  the worker role, Azure Blob storage), and the driver probe that stops an
  unimportable driver from killing the web process.
- **Deployment is unblocked in code.** `deploy/azure-container-apps.md` is the
  sequence; the subscription and the four services are the owner's. Nothing in
  this proposal blocks it, and it does not block this proposal.
- Open and not started: 0015 stage 5 (executing a plan — needs the budget
  question of its §7), 0016 §8 stages 3–4 (the agent proposing what a document
  omits), 0017 §2 step 2 (mailing the invitation token).

---

## 8. Stage 1, as built (2026-09-14)

**The field went, not just the value.** Stage 1 said "drop `destination`".
Dropping the value alone would have left `category` with `source` and `both`,
two values that answer every question the same way. Proposal 0004 §1 refused
to add a value that can never answer no; the same argument retires a field
that cannot. So `category`, `usable_for` and the three constants went
together, and with them the column: revision `dac41eeeb270` drops it, and its
downgrade restores it as `both`, which is what every row would have said once
nothing chose otherwise. No row is lost. A profile that said `destination` is
a profile, and it is offered exactly where every profile already was, because
`_profiles_for_endpoint` never filtered by side (§2).
`test_the_0018_revision_keeps_a_destination_profile_as_a_profile` pins the
drop on a row that said `destination`.

**Files still adopt.** A `profiles/<id>.yaml` written between 0004 and 0013
carries `category`, and the model forbids unknown keys so that a credential
value cannot hide in one. Adoption drops that one key before validating: a
workspace's profiles should not be lost to a word nothing consults.
`test_a_profile_file_written_with_a_side_still_adopts` is the pin.

**The screen offers what is true.** The profiles list groups by reach — *One
API* and *Any API* — and "Used for" offers the same two. The intro says where
a warehouse password lives instead: on its connection. A client that still
posts `category` is ignored, not refused.

**A picker bug went with it.** Choosing "One API" left `bound_api` as an empty
string, which the scope function read as *unbound*, so the select flipped back
to "Source" on the next render and the API picker never appeared; the "choose
an API" refusal on save could not be reached. The scope now distinguishes
*unbound* (`null`) from *bound, none chosen yet* (`''`).

**Found and left alone: the binding is not enforced either.**
`AuthProfile.answers_api` is defined and called nowhere in `lab/`;
`_profiles_for_endpoint` offers every profile in the workspace for every
endpoint, bound or not. The form's note claimed "Used for" is checked; the
claim was removed rather than made true, because making it true belongs to
stage 3, where an `api` connection's endpoint selection is what decides which
credential is offered for which operation, and `bound_api` is what that
selection replaces. Until then a profile bound to Open Charge Map is offered on
an Elexon request, and the operator is what prevents the mis-selection — as
before this stage.

---

## 9. Stage 2, as built (2026-09-14)

**A typed password is a row, not a field.** Every model keeps its
`extra="forbid"` and its absence of a value-shaped field. What a person
types on the connection form is sealed and written to `held_secret` — the
ciphertext and the reference of the key that sealed it — in the same
transaction as the connection, and the connection names it exactly as it
would name an environment variable: `secret_ref: held:connection/<id>`. The
row carries `connection_id` with `ON DELETE CASCADE`, and the registry
releases it explicitly as well, so "deleted with the connection that owns
it" is a promise in code and not only in a constraint.

**One resolver, no second path.** `held:` is a secret provider like `env:`
or `azure:`, registered by the workbench at construction and pointed at its
rows. The probe, a dataset preview, a load, the status pills and the
redactor all reach a held password through the same `credential_for` and
`AuthConfig.credential()` they already used; nothing downstream learned that
typed passwords exist. `status` reads the row and the key's *status*, never
the value; `resolve` opens it on the path that connects, and the redactor is
armed before any driver sees it — the property
`test_a_password_never_reaches_a_preview_response` pins for references
holds for held values by the same code.

**The key lives in secrets, as the owner said.** `LAB_HELD_SECRET_KEY_REF`
names *where the key lives*, as a reference — `env:LAB_HELD_SECRET_KEY` by
default, a Key Vault entry in production — and the key is derived from that
material with HKDF-SHA256 into a Fernet key. It is never in the database.
The two questions beside it answer themselves: a backup restored without the
key reports every held password as *unresolved*, naming the key's reference,
and never as *absent*; and a workspace that must not hold passwords names no
key, because sealing needs one and a typed password is refused at save time
with the sentence that says so. That refusal is the enterprise setting, with
no setting to add.

**Typed is the default, by the owner's decision.** As first built, the form
offered *By reference* first, on §5's argument that the convenience should
stay a deliberate choice. The owner tested it and reversed that on
2026-09-14: the field is called what it is — *password*, *private key (PEM)*
— typing is the default, and beside it *Choose from Secrets…* lists what the
workspace has declared or already uses, so a reference is picked rather than
typed from memory. The argument of §5 survives in a different place: the
picker is the door to the reference path, and the Secrets screen is where a
vault is browsed and a reference declared. A password shorter than the
redactor's minimum is still refused before the key is touched, because a
password the redactor cannot mask is one that would be written into evidence
verbatim the first time a driver quoted it. A draft is tested with its typed
password presented once, under `held:draft`, and stored nowhere.

**What an export says.** `secret_ref: held:connection/<id>` — a reference,
committable, and one that resolves to *absent* on any other installation with
the sentence "no password was typed for it here". The value never leaves the
row.

**Not done here.** The Secrets screen's "In use" table still lists what APIs,
targets, profiles and declarations name, not what connections name; the new
"Typed passwords" panel shows the count and the key's state instead. Listing
connections' references there is a small, separate change.

---

## 10. Stage 3, as built (2026-09-14)

**One entity, three kinds.** `Connection.direction` gained `api`, and
`Connection.type` gained `api` with it; a validator keeps the two from
disagreeing, because they answer different questions elsewhere — what you may
*do* with a connection, and what is at the other end — and coincide only
here. An `api` connection's `config` carries the scheme under five keys
(`api`, `auth`, `parameter`, `scheme`, `scopes`), validated per type the way a
warehouse's keys are, and its credential is the same `secret_ref` — or the
same held password of stage 2 — every connection has.

**The scheme moved, and the profile follows it.** The vocabulary
`AuthProfile` carried — the eleven types, which four the transport can
present, the matching candidate, the `AuthConfig` — lives in
`lab/connections/scheme.py` now. The profile delegates to it rather than
keeping a copy, so the two cannot drift while both exist, and stage 5 deletes
the profile without touching the vocabulary. This is what "not a rename"
looks like in code: the concept moved to where it belonged, and the old name
became a thin reference to it.

**The selection is a column and a rule.** `connection.endpoints` holds
endpoint ids; empty means every operation. It is workspace-level and carries
no values, as §3.2 said and the owner agreed. It is *enforced*, which
`bound_api` never was: an endpoint outside the selection is not offered the
connection on the endpoint screen, and a request that names one anyway is
refused with the endpoint and the connection named. The same refusal meets
a connection for a different API, and a warehouse connection offered as a
credential.

**A saved request calls through one.** `saved_request.connection_key` and
`connection_id` sit beside `auth_profile_key` and `auth_profile_id`, with
the same rule: what the request *says*, and what the database resolved it
to. A request names one credential or the other, never both — the model
refuses the pair, and so does the run. A connection deleted under a request
leaves the request intact and reported as `connection_missing`; a selection
narrowed under one reports `outside_selection`. Neither is repaired silently.

**What the screens do.** Connections has an *APIs* segment; *New connection*
offers *API* as a third direction, then which API, then the scheme, its
fields, the credential and a checkbox per operation. The endpoint screen's
chooser is called *Credential* and offers profiles and covering connections
side by side, each tagged with its kind; the JSON keeps the key
`auth_profiles.profiles` until stage 5 renames it, so nothing that read it
had to change today. *Test connection* is not offered for the api kind — an
API is tested from its own screen, with a request that selects the
connection.

**Not done here.** A project's cardinality (§3.3, stage 4) is untouched:
projects still reference APIs through `members` and destinations through
`destinations`, and an `api` connection is not yet "a task" in a project. The
profile screens still exist (stage 5). `SanityCheckPayload` accepts
`connection` so the batch test can run through one, but the API screen's
button does not offer the choice yet.

---

## 11. Stage 4, as built (2026-09-15)

**One destination.** `Project.destinations` stays a tuple, because a project
written before this stage may reference two and refusing to load it would
take somebody's work off every screen (§3.3). What changes is the rule:
`with_destination` refuses a second by name — *remove the current one first*
— and the project screen shows the ways to add only while there is none. A
project that already has two shows a banner naming the count, marks every
reference after the first as *a second destination — keep one, remove the
others*, and refuses to add a third. No migration touches a row.

**At most one source.** `Project.source` is a new reference to a workspace
connection that reads (`project.source_connection_key`, resolved to
`source_connection_id`, revision `6985f2a1ac4a`). One slot, so setting it is
replacing it; `PUT /api/projects/{id}/source` with `null` clears it. The
service refuses a connection that does not read — a destination, an `api`
connection — with a sentence; a reference that later stops resolving is
rendered as *missing*, never repaired. The project screen gained a *Source
Connection* tab beside *Destination Connection*, both singular.

**Many API connections: already true, and derived.** §3.3 wrote "many `api`
connections — the tasks" against `members`. Building a second membership
list for connections would have been the second way to say which endpoint
that §5 forbids: a saved request already names its endpoint and, since stage
3, the connection it calls through. So the tasks *are* the saved requests, an
API connection is in a project by being called from one, and `members` keeps
its narrower job — which APIs this investigation concerns, with or without a
credential. The tab that listed them was called *Source Connections*; it is
called *APIs* now, because that is what it lists.

---

## 12. Stage 5, as built (2026-09-15)

**Removed, not renamed.** `lab/profiles/` is gone, with its routes, its
screens, its tab on the project, its nav entry and its tests. Nothing called
`ApiConnection` or `Profile` survives; the scheme vocabulary had already
moved to `lab/connections/scheme.py` in stage 3, and the connection is the
one entity that authenticates anything.

**Migrated, not dropped.** Revision `02f30fd8f45b` turns every profile into
`api` connections: one per API it answered — the API it was bound to, and
every API a saved request used it against — selecting no operations (the
whole API), keeping the profile's name, reference, description and notes,
and every saved request that named the profile is rewritten to call through
the connection made for its API. A profile that answered no API and was
named by no request has no connection to become; its fields are written to
`change_event` as a deletion, so what was configured is on the record even
though nothing used it. Then `saved_request.auth_profile_key` and
`auth_profile_id` go, and the `auth_profile` table with them.

**What a request selects.** `RunRequest.connection`, `SavedRequest.connection_id`,
`SanityCheckPayload.connection`. The endpoint's JSON says `credentials`
with an `offered` list — the `auth_profiles.profiles` key stage 3 kept for
compatibility is retired here — and the chooser is called *Credential*. The
run manifest records the label under `credential`, where `auth_profile`
was. The Secrets screen's "In use" now lists what connections name, which
§9 had left for later; a held password shows as what it is.

**What did not move.** `Connection.model_fields` still has no
`auth_profile_id`, and no model has a field a value could occupy; both are
pinned by tests that survived the removal. Every behaviour worth keeping
from the profile tests — verdicts against alternatives, an unsupported
scheme offered but not selectable, a missing credential blocking even where
the API calls auth optional, the credential reaching the transport and never
the evidence, the manifest recording a name only — is asserted again in
`tests/test_api_connections.py`, against connections.
