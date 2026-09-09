# Proposal 0017 — someone pays, and a workspace appears

*Status: record of a conversation on 2026-09-08/09, checked against the tree
on 2026-09-09. Nothing here is implemented. Four topics, one of which (§4) is
already designed in Proposal 0015 and is repeated here only to pin a real test
case to it. §6 lists the three candidate next steps; none is chosen.*

---

## 1. Does the access platform have to be built from nothing?

No. Most of it is in this repository, decided in Proposals 0007, 0008 and
0009 and implemented in the parts that matter here:

- **Real multi-tenancy, isolated by PostgreSQL row-level security, forced.**
  `lab/db/engine.py:235` issues `ALTER TABLE … FORCE ROW LEVEL SECURITY` on
  every workspace-scoped table, so one organisation cannot read another's rows
  by accident — not even when the application connects as a database user who
  would otherwise bypass the policy.

- **Two axes of role, not one.** `workspace_member.role` says what a person may
  do *inside* a customer's workspace (viewer / member / operator / admin /
  owner); `app_user.platform_role` says what they may do *over the set of
  tenants* (none / support / admin). A platform admin does not read customer
  data by default. Looking inside needs a `staff_grant` — a row with an expiry
  and a mandatory reason (`bench db staff-grant`, `lab/bench/cli.py:1318`).
  0009 §2 is the argument for a row rather than a role.

- **Provisioning a tenant is already one command:**

  ```bash
  uv run bench db tenant create <slug> --owner email@customer.com
  ```

  `lab/bench/cli.py:1081`. It creates the organisation, its first workspace
  and an owner invitation, and prints the token once. Deliberately CLI-only:
  a shell on the machine is the gate, and making tenants is a dangerous act.
  Proposal 0016 §7.3 records how to use it today.

**What is missing** is the bridge between *somebody paid* and *run that
provisioning automatically, with a two-seat limit*. That is §2.

---

## 2. Payment — the smallest mechanism that can be tested now

### 2.1 The constraint

Without a public HTTPS domain, no real provider — Stripe, Mercado Pago or any
other — can tell the backend that something was paid: they all depend on a
webhook reaching a public URL. That is Proposal 0013 step 7 (packaging and
the `qa` pipeline), still the one open step of that plan, and it is the same
blocker Proposal 0016 §7.3 names for real testers.

### 2.2 What to build so the flow exists before the domain does

1. A `payment` row: status (`pending` / `paid`), amount (50 cents), plan (one
   workspace, owner + 2 seats).
2. A manual command — `bench db payment mark-paid <slug>` — that does what the
   webhook will do later: flips the status to `paid`.
3. That flip runs **the provisioning that exists today** (`tenant create`),
   and records a seat limit that member invitations check from then on.

The point of doing it this way: when the fake `mark-paid` is replaced by a
real webhook, only the trigger changes. The provisioning path is exercised
from day one.

### 2.3 The complete flow, once there is a public domain

1. The customer sees the price page and clicks pay.
2. The backend creates a checkout session at the provider (e.g. Stripe
   Checkout) for 50 cents, with the organisation slug and owner e-mail as
   metadata.
3. The customer pays on the provider's hosted page. Forge API never touches
   the card.
4. The provider posts a webhook (e.g. `checkout.session.completed`) to a
   public endpoint of ours.
5. The endpoint verifies the webhook signature and marks the payment row
   `paid`.
6. That triggers provisioning: organisation + workspace, seat limit recorded,
   owner invited — the same path as `tenant create` today.
7. The owner signs in and invites up to two people; the invitation screen
   refuses the third.

### 2.4 Checked against the tree

Three things the conversation assumed that the code does not yet have:

- **There is no member-invite path.** `Invitation(` is constructed in exactly
  one place, `lab/bench/cli.py:1143`, by `tenant create` for the owner. There
  is no route and no service method for an owner to invite a member. Step 7
  above therefore needs that path built before a seat check has anywhere to
  live — it is part of this work, not a screen that merely gains a check.
- **Nothing records a plan or a seat count.** `Organisation` holds `name`,
  `slug`, `created_at` and its relationships (`lab/db/models.py:154`); the
  two occurrences of the word "seat" in the tree are prose in docstrings. The
  limit is a new column or a new table, not a value waiting to be enforced.
- **Sign-in is not only Google.** `bench db owner` (`cli.py:1229`, 0009 §5)
  creates a Google-backed owner, and the portal also offers Microsoft and an
  e-mail sign-up with a confirmation link (`/api/auth/signup`,
  `lab/workbench/app.py:1180`). The landing page's buttons in §3 point at that
  portal, whichever door the person uses.

---

## 3. A landing page

Yes, and it is the ordinary shape of a SaaS: a public page — proposition,
features, price, documentation link, contact — separate from the platform,
which sits behind sign-in.

- Its *Login* and *Sign up* buttons only have to lead to the platform's own
  portal. The landing page knows nothing about tenants, roles or the
  database; it is a shop window and a redirect.
- It can start small. A real price table comes later; today it would show
  one 50-cent test plan.
- It can live on its own host and be published before dev/qa/prod exists,
  because it depends on nothing — it only needs to know where the sign-in
  button points once the platform is reachable.

---

## 4. The ingestion plan — "the first API feeds the second"

Designed, not implemented: [Proposal 0015](0015-the-ingestion-plan-is-a-graph.md).
The idea, exactly as re-described in this conversation: today a **sync** is
one source, one destination, one call. A **plan** is an ordered list of steps,
where a step may run *once per record* the previous step returned
(`for_each`), and a **binding** says "this parameter of step B comes from
this field of step A's response".

### 4.1 A real case, from the corpus

The CasePortal document is in the tree as `case_portal` (222 operations,
`corpus/case_portal/`), and every endpoint below is an imported definition.

Step 1, the search, paginated:

```
POST /api/1/search/civil-litigation      parameters Page, PageSize
      $.meta.totalCount                   how many pages remain
      $.responseData[].civilLawsuitId     one per case
```

Step 2, the detail, one per record:

```
GET  /api/1/civil-lawsuit/{civilLawsuitId}
```

The same id also serves `/docket-entries`, `/complaint-file` and `/trackers`
of the same case. The pattern repeats across the API:

- `POST /api/1/search/bankruptcies` → `GET /api/1/bankruptcy/{bankruptcyId}`
- `POST /api/1/search/opinions` → `GET /api/1/opinions/{opinionId}`
- A three-level chain: `GET /api/1/dingers` → `GET /api/1/dingers/{id}/hits`
  → `GET /api/1/dingers/{id}/hit/{hitId}/bankruptcy/{bankruptcyId}`
  (or `…/opinion/{opinionId}`)

### 4.2 Two things about this API in particular

- **Authentication.** The conversation called it OAuth2 client-credentials.
  The document says otherwise: `BifrostOAuth` is an **authorization-code**
  flow against `login.cnscaseportal.com`, and `BifrostToken` is a Bearer JWT
  in the `Authorization` header, obtained through an "API Key feature" of that
  login service. The corpus's `api.yaml` takes the second path
  (`mode: api_key_header`, `secret_ref: case_portal/api-key`). Either way the
  point stands: every step depends on a connection or profile that is already
  configured. The plan does not resolve credentials.
- **The search is a POST that reads, and there is no way to say so.** The
  first reading of this was wrong and worth correcting: it is not that a
  person "permits POST on the API screen". There is no such control, and for
  an API whose environment is `production` there could not be — the corpus
  loader refuses `write_methods` outright, which is the rule that keeps Forge
  API from changing somebody's data. So resolving this example ends at "step 1
  would not send", and that is the honest state of the product, not a
  misconfiguration. It is written up as 0015 §7 question 3, which proposed the
  narrow way out — and, since the owner said to build it, an operator can now
  say on the endpoint that this POST reads, in a sentence somebody can later
  weigh. With that recorded the example resolves end to end. The panel found
  the problem before a request was spent, which is what stage 4 of 0015 is for.
- **Two levels of repetition.** Step 1's pagination is itself a loop
  (`meta.totalCount` says when to stop), and each page then loops over its
  records. A plan has to say which of the two a `for_each` is.

### 4.3 State, per 0015 itself

Ready: the rows underneath (project, API, saved request, dataset, sync).
Missing: the binding, the multi-step container, and the panel. Order of
construction, 0015 §6: (1) the model and its rows, no interface; (2) the
panel, read-only; (3) editing in the panel; (4) resolution — what would be
sent, without sending; (5) execution, its own proposal, gated on the budget
question of 0015 §7.3.

---

## 5. What this must not become

**Not a card form.** Forge API never handles a card number. The provider's
hosted page does, and the only thing that crosses back is a signed webhook.

**Not a second provisioning path.** `mark-paid`, and later the webhook, call
the code `tenant create` already runs. Two ways to make a tenant is two ways
for them to differ.

**Not a landing page that knows things.** It links to the portal and stops.
The moment it reads a tenant, a role or a price from the database it has
become part of the platform without the platform's isolation.

---

## 6. Candidate next steps — (b) chosen on 2026-09-09; (b)'s stages 1, 2 and 4 and (a) landed the same night

| | what | what it needs first |
|---|---|---|
| (a) | The `payment` row, `mark-paid`, the seat limit, and the member-invite path it checks — **done 2026-09-09** | Decided: the limit is `organisation.seat_limit` (NULL for every organisation that predates payments, meaning none); a `payment` row is a platform row keyed by the slug bought, because the organisation it buys does not exist until `paid`. `lab/access/tenants.py` is the one provisioning path, called by `tenant create` and by `payment mark-paid` alike, and it counts a live invitation as a seat spoken for. `POST /api/users/invite` is the member-invite route; the third invitation against three seats is refused in a sentence with the way out in it. The token is returned once and not mailed — §2's step 2. **In the platform, not the shell**: payments are recorded and marked paid in the Console (`#/console`), seats and invitations live on the Accounts screen, and the laptop's one operator holds `VIEW_ESTATE` and `PROVISION_TENANT` on their own laptop for the reason they curate its Store — a grant into a customer stays closed to them |
| (b) | 0015 stage 1 — the step and binding rows — using §4.1 as the test case | Nothing. Fully specified, and the data is in the corpus |
| (c) | The landing page — content, and the two buttons — **done 2026-09-09**, `site/index.html` | One file, no build step, importing nothing from `lab/`: it reads no database and knows nothing about tenants, so moving it to its own repository later costs nothing. `data-app` on `<body>` points the two buttons at a deployment; unset, they point at the `bin/serve` on a laptop. Every claim on it is something the product does today, and the price is §2's — a landing page is the easiest place to break the rule the instrument itself keeps |

The owner also asked for a strategy by which the system points at the
errors while somebody is *creating* an API — with an agent in a window if
that is what it takes — and said to leave it until after (b). It is the same
theme as Proposal 0016 one step earlier in an API's life, and is written up
as a continuation of it.

Also settled in the same conversation, and recorded in Proposal 0016 §7.2:
the Home chart's interactivity is "clicking a bar shows its number", and it
is not urgent.
