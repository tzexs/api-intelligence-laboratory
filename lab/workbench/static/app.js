/* The Forge API UI.
 *
 * Vanilla, one file, no build step. That is a deliberate choice for a research
 * instrument: the whole thing is readable in one sitting and reversible in one
 * `rm`, which matters more here than component ergonomics.
 *
 * Two rules the rendering obeys everywhere:
 *
 *   1. A value Forge API does not know renders as `unknown`, never as an
 *      empty cell, `none` or `false`.
 *   2. A value that was interpreted renders with the basis it rests on, so a
 *      guess from a parameter name never looks like something the provider
 *      stated.
 *
 * All state lives in `S`. There is no router and no framework; the URL hash
 * carries api/endpoint so a run is linkable.
 */

'use strict';

const S = {
  // Who is using Forge API, from `/api/auth/me`. With no accounts declared
  // `required` is false and `is_admin` is true: one local operator on their own
  // machine, which is what this instrument was before accounts existed.
  me: { required: false, user: null, is_admin: true },
  // Which workspace this browser is in, from `/api/home`. The switcher at the
  // top of the column reads it; everything below the switcher is scoped to it.
  workspace: null,
  // The systems this build can reach, as the server describes them: which keys,
  // what the secret is, whether the driver is installed. Filled from whichever
  // connections or destinations payload arrives first; every form reads it
  // rather than knowing a system by name.
  warehouses: [],
  // Which library is on screen: mine, the Store, or the review queue.
  libraryTab: 'mine',
  library: null,
  // What the left column is showing: the list of projects, one project's APIs,
  // or the whole corpus (reachable from Add API, and the pre-project behaviour).
  view: 'projects',
  projects: [],
  projectId: null,
  project: null,
  // The sync whose call is loaded into the workspace, if any. An opened sync
  // is not a different screen — it is this workspace with the caller layer
  // filled in from a row instead of from typing.
  syncId: null,
  syncName: null,
  // An analysed specification awaiting confirmation. Lives here and on the
  // server only until the API is created or the draft is discarded.
  draft: null,
  // A chosen file, held in the browser until Analyze posts its bytes. Its name
  // is shown here and goes nowhere else.
  specFile: null,
  // Which api connection the request calls through (Proposal 0018 §3.1).
  // Explicit: nothing fills it in, and leaving it null is the API's own
  // configuration acting, as before a credential could be chosen.
  connectionId: null,
  // Operations per API, fetched once for the selection picker on the form.
  connEndpoints: {},

  apis: [],
  apiId: null,
  api: null,
  endpoints: [],
  matched: 0,
  total: 0,
  offset: 0,
  limit: 100,
  query: '',
  methods: new Set(),
  endpointId: null,
  targetId: null,      // selected connection, or null for the API's own config
  detail: null,
  tab: 'request',
  values: {},          // parameter name -> string typed by the engineer
  headers: [],         // [{name, value}]
  accept: null,
  experiments: new Set(),
  expSettings: {},     // experiment id -> {setting: value}
  lastRun: null,
  runs: [],
  compareWith: null,
};

const $ = (sel, el = document) => el.querySelector(sel);

/** `Element.append(null)` inserts the literal string "null". Always use this. */
const append = (node, ...kids) => {
  for (const kid of kids.flat()) {
    if (kid === null || kid === undefined || kid === false) continue;
    node.append(kid);
  }
  return node;
};
const el = (tag, attrs = {}, ...kids) => {
  const n = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (v === null || v === undefined || v === false) continue;
    if (k === 'class') n.className = v;
    else if (k === 'html') n.innerHTML = v;
    else if (k.startsWith('on')) n.addEventListener(k.slice(2), v);
    else n.setAttribute(k, v === true ? '' : String(v));
  }
  for (const kid of kids.flat()) {
    if (kid === null || kid === undefined || kid === false) continue;
    n.append(kid.nodeType ? kid : document.createTextNode(String(kid)));
  }
  return n;
};

/* ── the index of an area ──────────────────────────────────────
 *
 * Each workspace area — Projects, APIs, Connections, Destinations
 * — opens on a list of what it holds, and that list belongs in the content
 * area rather than in the nav column. The column is 200px wide: it can hold a
 * name and a truncated count, which is enough to *switch* between things you
 * already know and nowhere near enough to *choose* among them. Reading a
 * description, a set of tags and a row of counts is choosing.
 *
 * The nav column keeps what it is good at — moving between areas, and once you
 * are inside one, moving between its members.
 */

const indexList = (rows) => el('div', { class: 'index' },
  ...rows.map((r) => el('button', {
    class: 'index-row' + (r.warn ? ' warn' : ''),
    onclick: r.onclick,
  },
    el('div', { class: 'index-main' },
      el('span', { class: 'index-name' }, r.name),
      r.description ? el('span', { class: 'index-desc' }, r.description) : null,
      (r.tags || []).length
        ? el('span', { class: 'tags' }, ...r.tags.map((t) => el('span', { class: 'tag' }, t)))
        : null),
    el('div', { class: 'index-meta' }, ...(r.meta || [])))));

const indexEmpty = (text) => el('p', { class: 'muted' }, text);

/* ── the pieces every table is built from ──────────────────────
 *
 * Four areas list things a person acts on — projects, APIs, connections,
 * destinations — and until now each one invented its own row: a button here, a
 * link there, `delete` as bare text at the end of a line. Four dialects of the
 * same sentence. These are the words all four use now, so a row learned in one
 * area reads in the next.
 */

//: The menu currently open, if any. One at a time: two open menus over a table
//: is two sets of actions with no way to tell which row either belongs to.
let openMenu = null;

function closeRowMenu() {
  if (openMenu) { openMenu.hidden = true; openMenu = null; }
}
document.addEventListener('click', closeRowMenu);
document.addEventListener('keydown', (ev) => { if (ev.key === 'Escape') closeRowMenu(); });

/** The ⋯ at the end of a row: everything you can do to that row, in one place.
 *
 *  Actions live behind it rather than along the row because a table is read to
 *  *find* something, and a line of four buttons per row is four decisions
 *  offered before anybody has chosen the thing they apply to. `danger` marks the
 *  ones that remove something; `disabled` keeps an action visible with the
 *  reason it cannot be used, which is more useful than an item that is not
 *  there at all.
 */
function rowMenu(items, { vertical = false } = {}) {
  const panel = el('div', { class: 'row-menu-panel', hidden: true },
    ...items.filter(Boolean).map((item) => el('button', {
      class: 'row-menu-item' + (item.danger ? ' danger' : '')
        + (item.disabled ? ' off' : ''),
      title: item.title || null,
      onclick: (ev) => {
        ev.stopPropagation();
        if (item.disabled) return;
        closeRowMenu();
        item.onclick();
      },
    }, item.label,
      item.note ? el('span', { class: 'row-menu-note' }, item.note) : null)));

  const dots = el('button', {
    class: 'btn ghost row-dots', title: 'More',
    onclick: (ev) => {
      ev.stopPropagation();
      const wasOpen = !panel.hidden;
      closeRowMenu();
      if (!wasOpen) { panel.hidden = false; openMenu = panel; }
    },
  }, vertical ? '⋮' : '···');

  return el('div', { class: 'row-menu' }, dots, panel);
}

/** A state, with its colour carrying the meaning rather than decorating it.
 *
 *  `ok` runs, `bad` is stopped on purpose, `warn` is unfinished. Three tones for
 *  three different next actions — and the dot is there so the state survives
 *  being read by somebody who cannot tell the three colours apart. */
const STATE_HELP = {
  active: 'Has an API, something saved to run, and somewhere to put the result.',
  paused: 'Locked. Nothing may be sent on this project’s behalf — not a request, '
    + 'not a plan, and not a schedule when schedules exist.',
  missing_apis: 'No API is set, so there is nothing to call.',
  missing_source: 'No sync, so there is nothing to run yet.',
  missing_destination: 'No destination, so a result has nowhere to land.',
  missing_source_and_destination: 'Nothing saved to run, and nowhere to put a '
    + 'result. The APIs are there.',
};

const statusPill = (state) => el('span', {
  class: `pill ${state.tone}`, title: STATE_HELP[state.id] || null,
},
  el('span', { class: `dot ${state.tone}` }, ''), state.label);

/** Names as blocks, with the whole set on hover.
 *
 *  A project with nine APIs cannot show nine names in a column and stay a table.
 *  It shows the first two and says how many more; resting on the cell opens the
 *  full list. `-` for none, because an empty cell reads as a rendering fault
 *  and "none yet" is a sentence where the rest of the row is data. */
function chipList(items, { limit = 2 } = {}) {
  if (!items.length) return el('span', { class: 'dim' }, '-');
  const chip = (item) => el('span', {
    class: 'chip' + (item.tone ? ` ${item.tone}` : ''),
    title: item.title || null,
  }, item.label);
  const rest = items.length - limit;
  return el('span', { class: 'chips' },
    ...items.slice(0, limit).map(chip),
    rest > 0 ? el('span', { class: 'chip more' }, `+${rest}`) : null,
    rest > 0
      ? el('span', { class: 'chips-all' }, ...items.map(chip))
      : null);
}

/** A number that is zero, shown as `-`.
 *
 *  Zero endpoints and zero runs are true, and a column of noughts is still a
 *  column somebody has to read past to find the rows that have something in
 *  them. `-` is the same fact, quieter. */
const count = (n) => (n ? String(n) : el('span', { class: 'dim' }, '-'));

/** An area's heading, with its create action on the right of the same line.
 *
 *  The action belongs beside the thing it creates into, not in the nav column:
 *  the column is for moving between areas, and a button that *makes* something
 *  sitting among four that *go* somewhere reads as a fifth destination. Top
 *  right of the content pane is also where it stays put — one position, on
 *  every screen, rather than one that moves as the list below it grows. */
const wsHead = (title, sub, action = null) => el('div', { class: 'ws-head' },
  el('div', { class: 'ws-head-row' },
    el('div', { class: 'ws-head-text' },
      el('div', { class: 'ws-title' }, title),
      sub ? el('div', { class: 'ws-sub' }, sub) : null),
    action));

/** The create button an area's heading carries. */
const createAction = (label, onclick) =>
  el('button', { class: 'btn primary ws-action', onclick }, label);

/** A destination's connection in one line: what identifies it, nothing else.
 *
 *  The keys that say *which* warehouse — account and database — and not the six
 *  that say how to sit inside it. A table of destinations is read to find one,
 *  and role/schema/warehouse/user never help with that. */
const connectionSummary = (d) => {
  const c = d.config || {};
  const parts = [c.account, c.database].filter(Boolean);
  if (!parts.length) {
    return el('span', { class: 'unknown-val' }, 'nothing configured');
  }
  const rest = Object.keys(c).length - parts.length;
  return el('span', {},
    parts.join(' · '),
    rest > 0 ? el('span', { class: 'dim' }, `  +${rest} more`) : null);
};

/** Empty the nav column. Called by every area that lists into the content pane,
 *  so a list left over from the previous area cannot sit under the wrong one. */
const clearNav = () => $('#api-list').replaceChildren();

/* ── what any of this means ────────────────────────────────────
 *
 * Connecting to an API is a small pile of vocabulary — protocol, auth mode,
 * pagination style, media type — and every one of those words decides something
 * about the request that gets sent. Somebody meeting them at the moment they
 * have to fill in a form is being asked to choose between things they have not
 * been told apart.
 *
 * So the explanations live *in* the create flows rather than in a manual: each
 * form carries the concepts it asks about, closed by default, one click from
 * open. Two rules keep them honest:
 *
 *   1. every entry says what Forge API *does* with the answer, not just
 *      what the word means. "SOAP is XML over POST" is trivia; "we will send an
 *      envelope and a SOAPAction header, and the credential travels inside the
 *      body" is what changes what you type;
 *   2. where the answer is genuinely unknown, it says so. Pagination declared by
 *      a parameter name is a guess, and the form that collects it says as much.
 */

const LEARN = {
  protocol: {
    title: 'Protocol — how the request is shaped',
    body: [
      ['rest_get', 'Everything travels in the URL: path and query parameters. '
        + 'Nothing has a body. This is most public APIs, and it is the only '
        + 'shape that is safe to retry blindly, because a GET is not supposed '
        + 'to change anything.'],
      ['rest_json', 'A POST, PUT or PATCH with a JSON body. The parameters you '
        + 'fill in become fields in that document rather than query string '
        + 'entries. Forge API will not send one unless the API declares '
        + 'the method as permitted — write methods are refused by default.'],
      ['soap', 'An XML envelope posted to one URL, with the operation named in '
        + 'a SOAPAction header rather than in the path. Yardi and RealPage are '
        + 'both this. Two consequences: the credential usually travels *inside* '
        + 'the envelope rather than in a header, and the response is XML, so '
        + 'the record you want is somewhere in a nested document.'],
    ],
  },
  authentication: {
    title: 'Authentication — what the provider demands',
    body: [
      ['none', 'The API answers without a credential. Not the same as "we have '
        + 'no key": if the provider requires one and you say none, every request '
        + 'comes back 401 and Forge API will report it as a provider '
        + 'refusal rather than as your configuration.'],
      ['api_key_header', 'A key in a named header — X-API-Key, Ocp-Apim-'
        + 'Subscription-Key. You name the header; the value comes from a '
        + 'reference at request time.'],
      ['api_key_query', 'A key as a query parameter. Worth knowing: it ends up '
        + 'in URLs, so Forge API redacts it before writing evidence, and '
        + 'you should assume the provider logs it.'],
      ['bearer', 'Authorization: Bearer <token>. The scheme word varies — OCPI '
        + 'sends Token, some providers want ApiKey — which is why it is a field '
        + 'rather than a constant.'],
      ['basic', 'A user and a password, base64 in the Authorization header. '
        + 'Some providers make the "user" a compound of several fields; that is '
        + 'the basic_composite scheme.'],
      ['oauth2 / client credentials', 'You exchange an id and a secret for a '
        + 'short-lived token, then send the token. Two calls where the others '
        + 'need one, and the token expires — which is why it is a scheme of its '
        + 'own and not something you paste in.'],
    ],
  },
  credentials: {
    title: 'Credentials — references, never values',
    body: [
      ['What you type here', 'A reference: env:OCM_API_KEY, aws:prod/lab/ocm'
        + '#api_key, azure:<vault-url>#name. It is committed, shown and logged '
        + 'safely, because it is not the secret.'],
      ['Where the value lives', 'In your shell, or in AWS, Azure, GCP, '
        + 'Databricks or Snowflake. Forge API reads it once, at the moment '
        + 'a request is built, behind the redactor, and never writes it down.'],
      ['absent vs unresolved', '"The store answered and there is nothing there" '
        + 'sends you to create a secret. "We could not ask" sends you to fix a '
        + 'credential, a network or a missing SDK. Forge API never merges '
        + 'the two — populating a vault entry that already existed is the '
        + 'mistake that distinction prevents.'],
    ],
  },
  pagination: {
    title: 'Pagination — how a list is broken up',
    body: [
      ['page_number / offset', 'You ask for page 3, or for records starting at '
        + '200. Simple, and quietly unreliable while the underlying data '
        + 'changes: a record inserted between two calls shifts everything.'],
      ['cursor / continuation token', 'The provider hands back an opaque marker '
        + 'to send next time. Stable across changes, and the only thing you can '
        + 'do with the marker is send it back.'],
      ['link header', 'The next URL is in a Link header rather than in the body. '
        + 'GitHub does this while also accepting a page parameter, which is '
        + 'exactly why a parameter name is not evidence of a mechanism.'],
      ['unknown', 'The default, and an honest one. A style guessed from a '
        + 'parameter name is a candidate the pagination experiment is meant to '
        + 'try to falsify — not a fact about the API.'],
    ],
  },
  response: {
    title: 'Response — what comes back, and where the records are',
    body: [
      ['json / xml / csv', 'One operation often serves several. Elexon serves '
        + 'all three from the same path, so the Accept header is an '
        + 'experimental variable here rather than a constant.'],
      ['Where the records are', 'A 2xx with a body is not "data": the records '
        + 'may be under results, items, data, or nested three levels down. The '
        + 'Forge API records candidates and asks you to confirm which one is '
        + 'the dataset — it does not guess, because guessing is how a pipeline '
        + 'silently loads the wrong rows.'],
      ['Empty is a finding', '"Answered 2xx with no records" and "nobody looked '
        + 'at the payload" are different states, and the surface funnel keeps '
        + 'them apart.'],
    ],
  },
  hosts: {
    title: 'Allowed hosts — the thing that fails closed',
    body: [
      ['What it does', 'Every request is checked against this list before it '
        + 'leaves. A base URL typo, a redirect to somewhere else, an endpoint '
        + 'with its own server — all of them are refused unless the host is '
        + 'here.'],
      ['Why you approve it explicitly', 'It is the one setting whose absence '
        + 'has no safe default. The form asks you to confirm the list rather '
        + 'than deriving it from the base URL, because deriving it would make '
        + 'the check agree with the typo.'],
    ],
  },
  budget: {
    title: 'Request budget — how much this may cost',
    body: [
      ['max requests', 'The run aborts at this many. It does not throttle and '
        + 'then continue: a run that quietly spent 900 requests instead of 20 '
        + 'is how a rate limit becomes a bill.'],
      ['minimum interval', 'Seconds between requests. Politeness, and the '
        + 'cheapest way to avoid being the reason a partner turns the key off.'],
    ],
  },
  destination: {
    title: 'Destinations — where the result lands',
    body: [
      ['Configuration, not credentials', 'Account, warehouse, database, schema, '
        + 'role. The password is the connection\'s own: a reference, or typed '
        + 'and held sealed — never a field beside the configuration.'],
      ['append vs replace', 'Replace truncates first, so re-running leaves the '
        + 'table holding exactly what this load put there. There is no '
        + 'incremental mode, because incremental needs a record identity the '
        + 'Forge API has measured it cannot yet establish.'],
    ],
  },
  project: {
    title: 'Projects — what they are and what they are not',
    body: [
      ['A project references APIs', 'Nothing about an API is copied into it, so '
        + 'the same API can sit in as many projects as you like without them '
        + 'being able to disagree about what it is.'],
      ['A sync is your layer', 'It stores what *you* chose — parameters, '
        + 'headers, the window — on top of the endpoint definition, and where the '
        + 'records land. Correct a default in the corpus and every sync that '
        + 'relied on it is corrected too.'],
      ['Paused is a lock', 'Not a label. Nothing may be sent on a paused '
        + 'project’s behalf, including by a schedule.'],
    ],
  },
};

/** The explainer a form carries: closed, one click from open, never in the way.
 *
 *  An accordion rather than a link to documentation, because the question is
 *  asked *while filling in the field* and a new tab is where that question goes
 *  to die. */
function learnPanel(ids, { title = 'What do these mean?' } = {}) {
  const topics = ids.map((id) => [id, LEARN[id]]).filter(([, t]) => t);
  if (!topics.length) return null;
  S.learnOpen = S.learnOpen || {};

  const body = el('div', { class: 'learn-body', hidden: !S.learnPanelOpen });
  for (const [id, topic] of topics) {
    const detail = el('div', { class: 'learn-detail', hidden: !S.learnOpen[id] },
      ...topic.body.map(([term, text]) => el('div', { class: 'learn-item' },
        el('span', { class: 'learn-term' }, term),
        el('span', { class: 'learn-text' }, text))));
    body.append(el('div', { class: 'learn-topic' },
      el('button', {
        class: 'learn-head',
        onclick: () => {
          S.learnOpen[id] = !S.learnOpen[id];
          detail.hidden = !S.learnOpen[id];
        },
      }, topic.title),
      detail));
  }

  return el('div', { class: 'learn' },
    el('button', {
      class: 'learn-toggle',
      onclick: () => {
        S.learnPanelOpen = body.hidden;
        body.hidden = !S.learnPanelOpen;
      },
    }, `? ${title}`),
    body);
}

/* ── transport ─────────────────────────────────────────────── */

async function api(path, options) {
  let res;
  try {
    res = await fetch(path, options);
  } catch (cause) {
    // Nothing answered. Almost always the page is a cached shell and the
    // server behind it is gone, or is listening on a different port -- which
    // looks exactly like "the site loaded but nothing works".
    throw new Error(
      `No backend at ${location.origin}. The page you are looking at may be a cached `
      + `copy from an earlier session. Check the port 'bench serve' printed when it `
      + `started, and open that one.`);
  }
  const text = await res.text();
  let data;
  try { data = text ? JSON.parse(text) : {}; } catch { data = { error: text }; }
  // A session that has expired, or an installation that gained accounts while this
  // page was open. Both look the same from here and have the same answer: show
  // the door rather than a screen full of failed panels.
  if (res.status === 401 && !path.startsWith('/api/auth/')) {
    S.me = { ...S.me, required: true, user: null, is_admin: false };
    renderPortal(data.error || 'Sign in to use Forge API.');
  }
  if (!res.ok) {
    const failure = new Error(data.error || data.detail || `HTTP ${res.status}`);
    // Tagged so a caller's own error banner does not paint over the portal we
    // just rendered. "Cannot reach the backend" is a lie about a 401, and it is
    // the lie that sends somebody to check whether the server is running.
    failure.unauthorized = res.status === 401;
    throw failure;
  }
  return data;
}

const post = (path, body) => api(path, {
  method: 'POST',
  headers: { 'Content-Type': 'application/json' },
  body: JSON.stringify(body),
});

let toastTimer;
function toast(message, { sticky = false } = {}) {
  const node = $('#toast');
  // `replaceChildren(null)` inserts the literal string "null" — the same trap
  // `append` exists to avoid, so go through it rather than around it.
  node.replaceChildren();
  append(node,
    document.createTextNode(message),
    sticky ? el('button', {
      class: 'btn ghost', style: 'margin-left:12px;padding:2px 8px',
      onclick: () => { node.hidden = true; },
    }, 'dismiss') : null,
  );
  node.hidden = false;
  clearTimeout(toastTimer);
  // A failure that hides itself after a few seconds is a failure the engineer
  // will not see. Only transient messages expire.
  if (!sticky) toastTimer = setTimeout(() => { node.hidden = true; }, 9000);
}

/* ── shared bits ───────────────────────────────────────────── */

const UNKNOWN = 'unknown';
const isUnknown = (v) => v === null || v === undefined || v === UNKNOWN;

/** A value, or the word `unknown` styled so it cannot be mistaken for a value. */
function val(v) {
  if (isUnknown(v)) return el('span', { class: 'unknown-val' }, 'unknown');
  if (typeof v === 'object') return el('code', {}, JSON.stringify(v));
  return el('code', {}, String(v));
}

/** How each value source maps onto a basis badge. Spec-published values read as
 *  `spec`; anything a person chose reads as `operator`; anything we generated
 *  reads as `heuristic`. Conflating the three is the failure this UI exists to
 *  avoid. */
const SOURCE_BASIS = {
  caller: 'operator', endpoint: 'operator', 'bench.yaml': 'operator',
  spec_default: 'spec', spec_example: 'spec', spec_enum: 'spec',
  date_window: 'heuristic', generated: 'heuristic', unresolved: 'absent',
};

/** What each basis actually claims, in one sentence.
 *
 *  This used to be a permanent legend in the top bar — six chips naming a
 *  vocabulary most screens never use. It reads better here: attached to the
 *  badge, so the explanation arrives with the thing it explains and costs
 *  nothing on a screen where no value carries a basis. */
const BASIS_MEANING = {
  spec: 'From the specification document. The provider wrote this down.',
  documented: 'From prose documentation, not from a machine-readable schema.',
  heuristic: 'Forge API inferred this. It is a guess, and it is labelled as one.',
  operator: 'A person chose this. It reflects intent, not evidence.',
  observed: 'Seen in a real response. This is the only basis backed by a request.',
  absent: 'Not known. Deliberately not rendered as none, empty or false.',
};

/** The basis badge. The only place colour carries meaning. */
function basis(b, title) {
  const key = b || 'absent';
  return el('span', {
    class: `basis ${key}`,
    // The caller's own explanation wins when there is one; otherwise the
    // vocabulary explains itself.
    title: title || BASIS_MEANING[key] || '',
  }, key === 'absent' ? 'unknown' : key);
}

/** An `Interpreted` from the service: value + basis + why. */
function interpreted(name, o) {
  return el('div', { class: 'card tight' },
    el('div', { style: 'display:flex;gap:8px;align-items:baseline' },
      el('strong', { style: 'min-width:150px' }, name),
      o.known ? val(o.value) : el('span', { class: 'unknown-val' }, 'unknown'),
      el('span', { style: 'margin-left:auto' }, basis(o.basis)),
    ),
    o.note ? el('div', { class: 'field-note' }, o.note) : null,
    o.pointer ? el('div', { class: 'field-note' }, el('code', {}, o.pointer)) : null,
  );
}

const statusClass = (s) =>
  s === null || s === undefined ? 's-none' : `s-${Math.floor(s / 100)}xx`;

/** The execution-state ladder. Eleven answers, never collapsed into one. */
function ladder(state) {
  const cls = { yes: 'a-yes', no: 'a-no', unknown: 'a-unknown' };
  return el('table', { class: 'rows ladder' },
    el('tbody', {}, state.rungs.map((r) => el('tr', {},
      el('td', { class: 'lad-stage' }, r.stage.replace(/_/g, ' ')),
      el('td', {}, el('span', { class: `answer ${cls[r.answer]}` }, r.answer)),
      el('td', {},
        el('div', { class: 'dim' }, r.meaning),
        r.detail ? el('div', { class: 'field-note' }, r.detail) : null)))));
}

/** A funnel row: label, count, and what the count is of. */
function funnelRow(label, value, note, tone) {
  return el('tr', {},
    el('td', { class: 'lad-stage' }, label),
    el('td', { style: `text-align:right;font-weight:600;${tone ? `color:var(--${tone})` : ''}` },
      String(value)),
    el('td', { class: 'dim' }, note));
}

const bytes = (n) =>
  n === null || n === undefined ? 'unknown'
    : n < 1024 ? `${n} B` : `${(n / 1024).toFixed(1)} KB`;

/** A block reason in words: what is wrong, what to do, and whom to ask.
 *
 * The sentences come from the server — `lab/bench/diagnosis.py` — and not from
 * here, deliberately. The API screen, the endpoint screen and the run report
 * all show this, and a reader who meets three wordings for one state learns
 * only that the instrument is guessing. This file decides how it looks; it
 * does not get an opinion about what it says.
 *
 * `count` and `endpoints` are optional: a single blocked endpoint already knows
 * which endpoint it is.
 */
function diagnosisRow(d) {
  const subjects = d.subjects || [];
  const endpoints = d.endpoints || [];
  // The sentence names up to four subjects itself, so this repeats them only
  // when the sentence had to stop and count. Endpoints it never names, and one
  // reason can hold 116 of them — so a short list sits inline and a long one
  // folds. Folded, not dropped: the person who has to go and ask needs the
  // whole list, and should not have to run anything to get it.
  //
  // Both are labelled either way. "get__remit · get__remit_messageId" makes a
  // reader work out which of the two is the endpoint they have to run.
  const lists = [
    subjects.length > 4 ? [d.subject_noun, subjects] : null,
    endpoints.length ? ['endpoints', endpoints] : null,
  ].filter(Boolean);
  const long = lists.some(([, v]) => v.length > 6);

  return el('div', { class: 'diag-row' },
    d.count === undefined ? null : el('div', { class: 'diag-n' }, String(d.count)),
    el('div', { class: 'diag-text' },
      el('div', { class: 'diag-say' }, d.sentence),
      el('div', { class: 'diag-fix' }, d.fix),
      el('div', { class: 'diag-who' }, 'Who can fix this: ', el('b', {}, d.audience_label)),
      !lists.length ? null
        : long
          ? el('details', { class: 'diag-all' },
            el('summary', {}, lists.map(([k, v]) => `all ${v.length} ${k}`).join(' · ')),
            ...lists.map(([k, v]) => el('div', { class: 'diag-where' }, `${k}: ${v.join(', ')}`)))
          : el('div', { class: 'diag-where' },
            lists.map(([k, v]) => `${k}: ${v.join(', ')}`).join(' · ')),
      el('div', { class: 'diag-where dim' }, d.reason)));
}

function diagnosisList(rows, empty) {
  if (!rows || !rows.length) return el('p', { class: 'muted' }, empty);
  return el('div', { class: 'diag-list' }, ...rows.map(diagnosisRow));
}

/* ── API catalog ───────────────────────────────────────────── */

/* ── projects ──────────────────────────────────────────────────
 *
 * The entry point of the product. A project references APIs and owns saved
 * requests; it never owns an endpoint, a target, a credential or a run. The
 * left column shows projects until one is open, then that project's APIs — and
 * the corpus itself is reachable only through Add API, so "which API from the
 * corpus?" is never the first question anybody is asked.
 */

const MEMBER_STATE = {
  available: { tone: '', note: null },
  not_imported: { tone: 'unknown-val', note: 'no endpoints imported yet' },
  missing: { tone: 'cred-missing', note: 'not in Forge API' },
  invalid: { tone: 'cred-missing', note: 'the corpus entry does not load' },
  // 0019 §3.5: a project calls an API through a connection, and until this
  // membership has one nothing is sent through it.
  no_connection: { tone: 'cred-missing', note: 'needs an API connection' },
  connection_missing: { tone: 'cred-missing', note: 'its connection is gone' },
};

/** The connection config an API's declared auth block starts from. */
function apiSchemeFrom(a) {
  const ds = a && a.declared_scheme;
  const config = { api: a ? a.id : '', auth: ds ? ds.type : 'api_key_header' };
  if (ds && ds.parameter) config.parameter = ds.parameter;
  if (ds && ds.scheme && ds.scheme !== 'Bearer') config.scheme = ds.scheme;
  return config;
}

/** New API connection for `apiId`, from inside a project: the form opens at
 *  the details with the API and its declared scheme filled in, and saving
 *  adds the connection to the project and comes back to its APIs tab. */
async function showNewApiConnection(apiId) {
  const projectId = S.projectId;
  if (!S.apis || !S.apis.length) {
    try { S.apis = (await api('/api/apis')).apis; } catch { S.apis = []; }
  }
  const a = apiId ? (S.apis || []).find((x) => x.id === apiId) : null;
  S.connAfterSave = async (saved) => {
    S.projectId = projectId;
    try {
      S.project = await post(`/api/projects/${projectId}/apis`, { connection_id: saved.id });
    } catch (e) { toast(e.message, { sticky: true }); }
    S.view = 'project';
    S.projectTab = 'apis';
    await openProject(projectId);
    toast(`"${saved.name}" added to ${S.project ? S.project.name : projectId}.`);
  };
  await showConnectionForm(null, 'api', a ? {
    config: apiSchemeFrom(a),
    name: a.name || a.id,
    secret_ref: (a.declared_scheme && a.declared_scheme.secret_ref) || '',
  } : { config: { api: '', auth: 'api_key_header' } });
}

// `library` is the APIs area: the corpus, browsable without going through a
// project. It was already reachable by URL (`#/elexon`) and had no way in from
// the interface, which made every API in the corpus invisible until somebody
// added it to a project.
const WORKSPACE_VIEWS = new Set(
  ['home', 'projects', 'library', 'workspace-destinations',
    'workspace-connections', 'workspace-datasets', 'workspace-syncs',
    'workspace-secrets', 'workspace-access', 'account', 'console'],
);

/* ── the profile menu ──────────────────────────────────────────
 *
 * Everything about *you* is here and nowhere else: your details, the role you
 * are working as, and the way out. It left the nav column deliberately — that
 * column moves you between areas, and an account is not an area. A role badge
 * sitting among six destinations reads like a seventh.
 */

const initials = (name) => (name || '?')
  .split(/\s+/).filter(Boolean).slice(0, 2).map((w) => w[0].toUpperCase()).join('');

/** The role this session is working as. One place, so nothing can disagree. */
const workingRole = () => (S.me.is_admin ? 'admin' : 'user');

/* ── what this person may do ───────────────────────────────────
 *
 * Asked of the server, never derived from a role name here. `/api/auth/me`
 * resolves it with the same function the middleware refuses with, so the
 * interface and the guard cannot disagree — and they would, on the first role
 * anybody adds, if this file worked it out for itself.
 *
 * Two different treatments, on purpose:
 *
 *   hide      what is not yours at all. Somebody who works for a customer has
 *             no business seeing a console entry; drawing it and refusing it
 *             tells them a thing exists that they will never reach.
 *   disable   what is yours but not yet. A button that vanishes teaches
 *             nothing. One that is dim and says "sending a request needs the
 *             operator role" teaches exactly what to ask for, from whom.
 */

const can = (capability) => (S.me.capabilities || []).includes(capability);
const canPlatform = (capability) =>
  (S.me.platform_capabilities || []).includes(capability);

/** Why a capability is missing, in the words somebody would use to ask for it. */
const NEEDS = {
  edit: 'changing this needs the member role or above.',
  plan: 'previewing a request needs the member role or above.',
  execute: 'sending a request needs the operator role. It spends the request '
    + 'budget and reaches a third party.',
  manage_secrets: 'naming a credential needs the admin role.',
  manage_connections: 'connecting a system needs the admin role.',
  manage_members: 'managing people needs the admin role.',
  manage_organisation: 'this needs the owner role.',
};

/** Props for a control the person may not use: dim, and honest about why.
 *
 *  Spread onto an element — `el('button', { ...gate('execute'), onclick }, 'Run')`
 *  — so the reason travels with the control instead of living in a comment. */
function gate(capability) {
  if (can(capability)) return {};
  return {
    disabled: true,
    'aria-disabled': 'true',
    title: NEEDS[capability] || `this needs the ${capability} capability.`,
  };
}

/** Switch role, and be honest about which kind of switch it was.
 *
 *  Signed in: it writes the role onto the account, so a reload keeps it.
 *  No accounts: there is nothing to write to, so it changes only what this page
 *  shows — enough to walk through the admin screens and see what is missing,
 *  which is exactly what it is for. The interface says which of the two
 *  happened rather than letting somebody assume it was stored. */
async function setRole(role) {
  if (role === workingRole()) return;
  if (S.me.user) {
    try {
      await post('/api/auth/role', { role });
      S.me = await api('/api/auth/me');
      toast(`You are working as ${role} now.`);
    } catch (e) {
      toast(e.message, { sticky: true });
      return;
    }
  } else {
    S.me = { ...S.me, is_admin: role === 'admin' };
    toast(`Previewing the interface as ${role}. Nothing is stored — no `
      + 'accounts are declared here yet.');
  }
  renderIdentity();
  // The areas gate on the role, so whatever is on screen is drawn again.
  if (S.view === 'library') await showApis();
  else if (S.view === 'workspace-access') await showAccess();
  else navHead();
}

function renderIdentity() {
  const slot = $('#identity');
  if (!slot) return;

  const user = S.me.user;
  const label = user ? user.name : 'Local operator';
  const panel = el('div', { class: 'identity-panel', hidden: true },
    el('div', { class: 'identity-who' },
      el('div', { class: 'identity-name' }, label),
      user
        ? el('div', { class: 'field-note' }, user.email || user.id)
        : el('div', { class: 'field-note' }, 'no accounts declared · every privilege'),
      el('span', { class: `pill ${S.me.is_admin ? 'ok' : 'dim'}` }, workingRole())),

    el('div', { class: 'identity-section' },
      el('div', { class: 'identity-label' }, 'Working as'),
      el('div', { class: 'role-switch' },
        // The vocabulary, ordered by capability. `user` was the old name for
        // operator; the server still accepts it and writes operator.
        ...['viewer', 'member', 'operator', 'admin', 'owner'].map((role) => el('button', {
          class: 'role-option' + (workingRole() === role ? ' on' : ''),
          onclick: (ev) => { ev.stopPropagation(); setRole(role); },
        }, role))),
      el('div', { class: 'field-note' }, S.me.user
        ? 'Stored on your account, so a reload keeps it. Only an admin may '
          + 'credential an API into the Store.'
        : 'Preview only, because there is no account to store it on. It changes '
          + 'what this page shows and nothing else.')),

    el('div', { class: 'identity-section' },
      el('button', {
        class: 'identity-item',
        onclick: (ev) => { ev.stopPropagation(); closeRowMenu(); showAccount(); },
      }, 'Account settings — password, Google, Outlook'),
      // Accounts left the nav column: who may sign in is not one of the things
      // the work is made of. It is here, with everything else about people.
      (!S.me.required || S.me.is_admin)
        ? el('button', {
          class: 'identity-item',
          onclick: (ev) => { ev.stopPropagation(); closeRowMenu(); showAccess(); },
        }, 'Accounts — who may sign in')
        : null,
      // Always here, signed in or not. Working without an account is still a
      // state somebody is *in* — the way out is back to the portal, where the
      // other ways in are — and a menu that offers no exit leaves reloading the
      // page as the only idea.
      el('button', {
        class: 'identity-item danger',
        onclick: (ev) => { ev.stopPropagation(); closeRowMenu(); signOut(); },
      }, user ? 'Sign out' : 'Leave local mode — back to sign in')));

  const button = el('button', {
    class: 'identity-button', title: `${label} · working as ${workingRole()}`,
    onclick: (ev) => {
      ev.stopPropagation();
      const wasOpen = !panel.hidden;
      closeRowMenu();
      if (!wasOpen) { panel.hidden = false; openMenu = panel; }
    },
  }, user ? initials(user.name) : '◉');

  slot.replaceChildren(el('div', { class: 'identity-wrap' }, button, panel));
}


/** Give this workspace a name, and redraw everything that shows it. */
async function renameWorkspace(name) {
  try {
    // `api` hands its options straight to `fetch`, so a body is a *string*
    // with a content type -- an object here is stringified as
    // "[object Object]" and the route answers with a validation error nobody
    // can read.
    S.workspace = await api('/api/workspaces/current', {
      method: 'PUT',
      headers: { 'content-type': 'application/json' },
      body: JSON.stringify({ name }),
    });
  } catch (e) {
    if (e.unauthorized) return;
    toast(e.message, { sticky: true });
    return;
  }
  navHead();
  toast(`This workspace is "${S.workspace.name}" now.`);
}

/** The workspace this browser is in, and the way to another one.
 *
 *  At the top of the column because it is the frame everything below it sits
 *  in: which projects, which connections, which runs -- all of it is "in this
 *  workspace", and a person who does not know which one they are in cannot
 *  read the rest of the screen.
 *
 *  **A workspace is not a level of power.** It is tempting to read a switcher
 *  as a hierarchy -- one workspace above the others -- and the schema
 *  deliberately refuses that: what somebody may do to the *estate* of
 *  workspaces is a `platform_role` on their account, and
 *  `lab.access.permissions` keeps the two capability sets in separate enums so
 *  that one cannot satisfy the other. So this shows a badge when the person
 *  signed in works for the platform, and the badge is about *them*, not about
 *  the workspace they happen to be looking at. */
function workspaceSwitch() {
  const name = (S.workspace && S.workspace.name) || '…';
  const platform = !!(S.me && S.me.platform_role);

  const button = el('button', {
    class: 'ws-switch',
    title: 'The workspace everything below is in',
    onclick: (ev) => {
      ev.stopPropagation();
      const panel = $('#ws-panel');
      if (panel) panel.hidden = !panel.hidden;
      if (panel && !panel.hidden) loadWorkspaces();
    },
  },
    el('span', { class: 'ws-name' }, name),
    platform ? el('span', { class: 'pill platform' }, S.me.platform_role) : null,
    el('span', { class: 'ws-caret' }, '⌄'));

  return el('div', { class: 'ws-wrap' }, button,
    el('div', { class: 'ws-panel', id: 'ws-panel', hidden: true },
      el('div', { class: 'field-note' }, 'Reading…')));
}

/** Fill the switcher's panel. One call, and only when it is opened. */
async function loadWorkspaces() {
  const panel = $('#ws-panel');
  if (!panel) return;
  let data;
  try {
    data = await api('/api/workspaces');
  } catch (e) {
    if (e.unauthorized) return;
    panel.replaceChildren(el('div', { class: 'field-note' }, e.message));
    return;
  }
  const rows = data.workspaces.map((w) => el('button', {
    class: 'ws-option' + (w.current ? ' on' : ''),
    disabled: w.current ? '' : null,
    title: w.current ? 'You are in this workspace' : w.slug,
  }, el('span', {}, w.name), w.current ? el('span', { class: 'pill ok' }, 'here') : null));

  // Renaming lives here because this is where somebody reads the name and
  // decides it is wrong. A name grants nothing: what a person may do to the
  // estate is a role on their account, and the note below says so rather than
  // leaving a well-named workspace to be misread as a privileged one.
  const nameInput = el('input', {
    type: 'text', class: 'ws-rename', value: (S.workspace && S.workspace.name) || '',
    'aria-label': 'Workspace name',
    onclick: (ev) => ev.stopPropagation(),
    onkeydown: (ev) => { if (ev.key === 'Enter') renameWorkspace(ev.target.value); },
  });

  // Filtered, because `replaceChildren` is not `el`: it inserts a literal
  // "null" for a null child rather than skipping it. The same trap this file
  // documents at `navHead`, met again the first time somebody built a list
  // with a conditional tail.
  panel.replaceChildren(...[
    el('div', { class: 'ws-panel-label' }, 'Workspaces'),
    ...rows,
    el('div', { class: 'ws-panel-label' }, 'Rename this one'),
    el('div', { class: 'ws-rename-row' }, nameInput,
      el('button', {
        class: 'btn',
        onclick: (ev) => { ev.stopPropagation(); renameWorkspace(nameInput.value); },
      }, 'Save')),
    // Said plainly rather than left to be inferred from a switcher that does
    // not switch: one account is in one workspace until somebody is invited to
    // a second, and pretending otherwise with a disabled list would be worse.
    el('div', { class: 'field-note' },
      data.workspaces.length > 1
        ? 'Switching between them is not built yet.'
        : 'You are a member of one workspace. An invitation adds another.'),
    (S.me && S.me.platform_role)
      ? el('div', { class: 'field-note' },
        'Your ' + S.me.platform_role + ' role is on your account, not on this '
        + 'workspace: it travels with you and no workspace grants it.')
      : null,
  ].filter(Boolean));
}

function navHead() {
  const head = $('#nav-head');
  if (WORKSPACE_VIEWS.has(S.view)) {
    // Areas only. The create action lives at the top right of the content pane
    // (see `wsHead`), beside the thing it creates into: a button that *makes*
    // something, sitting among five that *go* somewhere, reads as a sixth
    // destination.
    // `replaceChildren(null)` inserts the literal string "null" — the same trap
    // `append` exists to avoid. Filtered here because one of these entries is
    // conditional on the role.
    // Eight flat entries became three groups, because eight things at one level
    // is a list to read rather than a structure to learn. The groups are the
    // mental model: one place that summarises, the things the work is made of,
    // and the things that let you reach them.
    //
    // Destinations is gone from here on purpose. Since a destination became a
    // connection with a direction, a separate entry offered a second door to
    // rows the first door already shows -- so it is a filter on Connections
    // now, and `#/destinations` still opens exactly that.
    const item = (view, label, go, hint = null) => el('button', {
      class: 'nav-item' + (S.view === view ? ' on' : ''),
      onclick: go,
      title: hint,
      'aria-current': S.view === view ? 'page' : null,
    }, label);

    head.replaceChildren(...[
      workspaceSwitch(),
      item('home', 'Home', () => showHome()),

      el('div', { class: 'nav-group' }, 'Workspace'),
      item('projects', 'Projects', () => backToProjects(),
        'Investigations. A project references APIs and owns syncs.'),
      item('library', 'APIs', () => showApis(),
        'The corpus: every API Forge API knows how to describe.'),
      item('workspace-datasets', 'Datasets', () => showWorkspaceDatasets(),
        'Saved queries. Each one runs on a connection.'),
      item('workspace-syncs', 'Syncs', () => showWorkspaceSyncs(),
        'What moves where: an API call into a table of a project\'s destination.'),

      // Integrations is the umbrella: the three things that are about
      // *reaching* something outside this workspace. They were spread across
      // two groups called Workspace and Access, which put Connections beside
      // Projects — one is a thing you investigate, the other is a wire — and
      // Authentication beside Secrets without saying why either was there.
      // A profile is how you authenticate, a connection is what you
      // authenticate to, and a secret is where the value lives: one idea, three
      // steps of it.
      el('div', { class: 'nav-group' }, 'Integrations'),
      item('workspace-connections', 'Connections', () => showWorkspaceConnections(),
        'Systems you read from and write to, and the credentials that reach them.'),
      item('workspace-secrets', 'Secrets', () => showSecrets(),
        'Where credential values live, and whether this machine can reach them.'),

      // Hidden rather than dimmed, and it is the one place in this column that
      // is. The console is not a thing a customer's person may not do yet — it
      // is not theirs, and an entry they will never reach is only a question
      // they cannot get answered.
      ...(canPlatform('view_estate') ? [
        el('div', { class: 'nav-group' }, 'Platform'),
        item('console', 'Console', () => showConsole(),
          'Which customers exist, and who has been let into them.'),
      ] : []),
      // Accounts are deliberately not an area. This column is the workspace —
      // the things the work is made of — and who may sign in is not one of
      // them. It lives behind the profile menu, with everything else about
      // people, and the portal is where somebody meets it first.
    ].filter(Boolean));
    renderIdentity();
    return;
  }
  renderIdentity();
  head.replaceChildren(
    el('button', { class: 'crumb-back', onclick: () => backToProjects() }, '← Projects'),
    el('h2', {}, S.project ? S.project.name : S.projectId));
}

/** Everything an area screen has to forget before it draws.
 *
 *  Six screens were each clearing the same seven fields, which is six places
 *  for one of them to be missed — and a stale `S.apiId` under a new area is how
 *  a screen ends up rendering one thing and linking to another. */
function leaveForArea(view, hash) {
  S.view = view;
  S.projectId = null; S.project = null;
  S.apiId = null; S.api = null; S.endpointId = null; S.detail = null;
  S.syncId = null; S.syncName = null;
  $('#endpoint-pane').hidden = true;
  $('#welcome').hidden = true;
  location.hash = hash;
  navHead();
  clearNav();
  crumbs();
}

/** The workspace in one screen: what exists, what is wrong, what happened.
 *
 *  The landing screen, and the counts are the least of it. What makes a home
 *  worth the pane is the middle section: a credential this machine cannot
 *  reach, a destination half configured, a project pointing at an API that is
 *  no longer in the corpus. Every one of those is invisible from an area list
 *  until you open the exact row it lives on, and every one of them is a run
 *  that fails later rather than a mistake caught now.
 *
 *  Nothing here is a new fact — `/api/home` is assembled from the same calls
 *  the areas use — so a state repaired anywhere disappears from here without
 *  this screen being told, and it can never develop its own opinion about the
 *  workspace.
 */

/** "Welcome back, Thiago" — or something true when nobody is signed in.
 *
 *  The first name only. A greeting that says "Welcome back,
 *  someone@example.com" is a mail merge, not a greeting. */
function greeting() {
  const user = S.me && S.me.user;
  if (!user) return 'Welcome back';
  const name = String(user.name || '').trim();
  const first = name ? name.split(/\s+/)[0] : '';
  return first ? `Welcome back, ${first}` : 'Welcome back';
}

/** Runs per day, drawn as stacked bars. No chart library, and no axis labels.
 *
 *  Thirty numbers do not need a dependency, and the only questions this answers
 *  are "is anything happening" and "did something start failing" -- both of
 *  which are shape rather than value. The exact counts are in the title
 *  attribute, where somebody who wants one can hover for it rather than read
 *  thirty of them they did not ask for. */
function runChart(days) {
  const total = days.reduce((n, d) => n + d.ok + d.failed, 0);
  // Thirty flat bars and an empty chart look identical, and only one of them
  // is true. Said in words instead.
  if (!total) {
    return el('div', { class: 'chart' },
      el('div', { class: 'chart-empty' }, 'Nothing has run in the last 30 days'));
  }
  const peak = Math.max(1, ...days.map((d) => d.ok + d.failed));
  // The one piece of interactivity the owner asked for (0016 §7.2): a click
  // on a bar says its number, in the axis line, and stays said until another
  // bar is clicked. The title attribute still answers a hover; this answers a
  // finger, where there is no hover.
  const readout = el('span', {}, `peak ${peak}`);
  const columns = days.map((d) => {
    const total = d.ok + d.failed;
    const label = total
      ? `${d.date}: ${d.ok} succeeded, ${d.failed} failed`
      : `${d.date}: nothing ran`;
    const col = el('button', {
      class: 'chart-col', title: label, type: 'button', 'aria-label': label,
      onclick: () => {
        for (const c of columns) c.classList.toggle('on', c === col);
        readout.textContent = label;
      },
    },
      el('div', {
        class: 'chart-bar',
        style: `height:${total ? Math.max(4, (total / peak) * 100) : 2}%`,
      },
        d.failed
          ? el('div', {
            class: 'chart-bad',
            style: `height:${(d.failed / total) * 100}%`,
          })
          : null));
    return col;
  });
  return el('div', { class: 'chart' },
    el('div', { class: 'chart-bars' }, ...columns),
    el('div', { class: 'chart-axis' },
      el('span', {}, days[0].date),
      readout,
      el('span', {}, days[days.length - 1].date)));
}

async function showHome() {
  leaveForArea('home', '#/home');

  const ws = $('#workspace');
  ws.hidden = false;
  ws.replaceChildren(el('div', { class: 'workspace' },
    wsHead('Overview', 'the workspace, and what it needs from you'),
    el('p', { class: 'muted' }, el('span', { class: 'spinner' }), ' Reading…')));

  let data;
  try {
    data = await api('/api/home');
  } catch (e) {
    // A 401 has already rendered the portal. Reporting it as an unreachable
    // backend as well would send somebody to restart a server that is fine.
    if (e.unauthorized) return;
    ws.replaceChildren(el('div', { class: 'workspace' },
      el('div', { class: 'banner blocked' },
        el('b', {}, 'Cannot reach the Forge API backend'), e.message)));
    return;
  }

  const c = data.counts;
  if (data.workspace) { S.workspace = data.workspace; navHead(); }

  // Where an attention item sends you. The area that owns the fact, opened at
  // it where opening at it is possible — a connection is a row on a list, a
  // project is a screen of its own.
  const GO = {
    projects: (it) => (it.project_id ? openProject(it.project_id) : backToProjects()),
    apis: (it) => (it.api_id ? selectApi(it.api_id) : showApis()),
    connections: (it) => (it.connection_id ? showConnection(it.connection_id)
      : showWorkspaceConnections()),
    destinations: () => showWorkspaceConnections('destination'),
    secrets: () => showSecrets(),
  };

  const blocked = data.attention.filter((a) => a.severity === 'blocked');
  const rest = data.attention.filter((a) => a.severity !== 'blocked');

  // One inventory line, not six cards. A count is orientation, not the reason
  // anybody opened this screen — six boxes competing for the eye put the least
  // actionable thing on the page in the most prominent position.
  const inv = (n, label, go) => el('button', {
    class: 'inv-item', onclick: go || null, disabled: go ? null : '',
  },
    el('span', { class: 'inv-n' }, String(n)),
    el('span', { class: 'inv-l' }, label));

  const attnRow = (it) => el('button', {
    class: 'attn-row',
    onclick: () => (GO[it.view] || (() => {}))(it),
  },
    el('span', {
      class: `status ${it.severity === 'blocked' ? 'bad' : 'warn'}`,
      'aria-label': it.severity === 'blocked' ? 'will stop a run' : 'configuration',
    }, ''),
    el('span', { class: 'attn-text' },
      el('span', { class: 'attn-title' }, it.title),
      el('span', { class: 'attn-detail' }, it.detail)),
    el('span', { class: 'attn-where' }, it.view));

  /* ── the three ways in ──────────────────────────────────────────
     A project is where work is organised, a connection is what work
     reaches, and a sync is what moves what it found. Somebody arriving
     with nothing needs the first; somebody arriving with a project needs
     the second; and the third is the only one that produces a result
     outside this tool. Three, in that order, because that is the order
     they are needed in -- not because three is a pleasing number. */
  const startCard = (kind, title, sub, go) => el('button', {
    class: `start-card start-${kind}`, onclick: go,
  },
    el('span', { class: 'start-kind' }, kind),
    el('span', { class: 'start-title' }, title),
    el('span', { class: 'start-sub' }, sub));

  ws.replaceChildren(el('div', { class: 'workspace' },
    el('div', { class: 'page-head' },
      el('div', { class: 'page-head-text' },
        el('h1', {}, greeting()),
        el('p', { class: 'page-sub' },
          'What this workspace holds, and what it needs from you before a run '
          + 'can succeed.')),
      el('div', { class: 'page-actions' },
        el('button', { class: 'btn', onclick: () => showHome() }, 'Refresh'))),

    el('div', { class: 'start-row' },
      startCard('project', 'Create a project',
        'Organise an investigation around the APIs it uses',
        () => showCreateProject()),
      startCard('connection', 'Add a connection',
        'A system to read from or write to, and the credential that reaches it',
        () => showWorkspaceConnections()),
      startCard('sync', 'Build a sync',
        'Move what an API call returns into a destination table',
        () => showWorkspaceSyncs())),

    /* ── what has been happening ───────────────────────────────────
       A count is orientation; a shape is a question. A flat week after
       a busy one is something somebody wants to know, and no number on
       this screen said it. Thirty days, every one of them drawn --
       skipping the empty ones would make a quiet fortnight and a busy
       one the same picture. */
    (data.activity || []).length
      ? el('section', { class: 'activity-chart' },
        el('div', { class: 'attn-head' },
          el('h3', { style: 'margin-top:0' }, 'Runs over time'),
          el('span', { class: 'field-note' }, 'last 30 days, this workspace')),
        runChart(data.activity))
      : null,

    /* ── what needs attention ──────────────────────────────────────
       First, because it is the only reason to open this screen twice.
       Everything below it is orientation; this is work. A screen that
       leads with counts makes somebody scroll past the numbers they
       already knew to reach the one fact they did not. */
    data.attention.length
      ? el('section', {},
        el('div', { class: 'attn-head' },
          el('h3', { style: 'margin-top:0' }, 'Needs attention'),
          blocked.length
            ? el('span', { class: 'status bad' },
              `${blocked.length} will stop a run`)
            : el('span', { class: 'status warn' },
              `${rest.length} to finish`)),
        blocked.length
          ? el('div', { class: 'attn-list' }, ...blocked.map(attnRow))
          : null,
        rest.length
          ? el('div', { class: 'attn-list' + (blocked.length ? ' secondary' : '') },
            ...rest.map(attnRow))
          : null)
      : el('section', {},
        el('h3', { style: 'margin-top:0' }, 'Needs attention'),
        el('div', { class: 'empty' },
          el('div', { class: 'empty-title' },
            el('span', { class: 'status ok' }, 'Nothing outstanding')),
          el('p', {},
            'Every credential this workspace names resolves, every connection '
            + 'is configured, and every reference points at something that '
            + 'exists.'))),

    /* ── inventory ─────────────────────────────────────────────────
       A quiet strip. Each number is a door, and the credential
       tri-state stays three numbers because "9 of 11 available"
       would hide the distinction that decides what you do about the
       other two. */
    el('h3', {}, 'Inventory'),
    el('div', { class: 'inventory' },
      inv(c.projects, 'projects', () => backToProjects()),
      inv(c.apis, 'APIs', () => showApis()),
      inv(c.endpoints, 'endpoints', null),
      inv(c.connections, 'connections', () => showWorkspaceConnections()),
      inv(c.runs, 'runs', null)),

    el('div', { class: 'inventory credentials' },
      el('span', { class: 'inv-caption' }, 'Credentials'),
      el('span', {
        class: `status ${data.credentials.present ? 'ok' : 'none'}`,
      }, `${data.credentials.present} available`),
      el('span', {
        class: `status ${data.credentials.absent ? 'warn' : 'none'}`,
      }, `${data.credentials.absent} absent`),
      el('span', {
        class: `status ${data.credentials.unresolved ? 'unknown' : 'none'}`,
      }, `${data.credentials.unresolved} unresolved`)),
    el('p', { class: 'field-note' },
      'Absent means the store answered and there is nothing there. Unresolved '
      + 'means this machine could not ask.'),

    /* ── activity ──────────────────────────────────────────────── */
    el('h3', {}, 'Recent runs'),
    data.recent_runs.length
      ? el('table', { class: 'rows' },
        el('thead', {}, el('tr', {},
          el('th', {}, 'Started'), el('th', {}, 'API'), el('th', {}, 'Asked by'),
          el('th', {}, 'Requests'), el('th', {}, 'Run'))),
        el('tbody', {}, data.recent_runs.map((r) => el('tr', {
          class: 'row-link', tabindex: '0',
          onclick: () => selectApi(r.api_id),
          onkeydown: (ev) => {
            if (ev.key === 'Enter') { ev.preventDefault(); selectApi(r.api_id); }
          },
        },
          el('td', { class: 'mono' }, (r.started_at || '').replace('T', ' ').slice(0, 19)
            || el('span', { class: 'unknown-val' }, 'unknown')),
          el('td', { class: 'mono' }, r.api_id),
          // A run recorded before origins existed carries no project. That is
          // unknown, and it is rendered as unknown rather than as "nobody".
          el('td', {}, r.project
            ? el('span', {}, r.project,
              r.sync
                ? el('span', { class: 'dim' }, ` · ${r.sync}`) : null)
            : el('span', { class: 'unknown-val' }, 'unknown')),
          el('td', { class: 'mono' }, String(r.request_count),
            r.dry_run ? el('span', { class: 'dim' }, ' dry') : null),
          el('td', { class: 'mono dim' }, r.run_id.replace('run-', ''))))))
      : el('div', { class: 'empty' },
        el('p', {}, 'No runs yet. Open a project, pick an endpoint, and execute one.')),

    /* The guarantees are genuinely load-bearing — they are what makes a value
       on any other screen trustworthy — but they are first-visit reading, and
       on the fiftieth visit they are a wall of prose between you and the work.
       Disclosed, not deleted. */
    el('details', { class: 'more' },
      el('summary', {}, 'What this instrument guarantees'),
      el('ul', { class: 'welcome-rules' },
        el('li', {}, el('strong', {}, 'Unknown is shown as unknown.'),
          ' A gap in a specification is never rendered as none or false.'),
        el('li', {}, el('strong', {}, 'Interpretation is labelled.'),
          ' A value guessed from a parameter name and a value the provider stated '
          + 'never look alike.'),
        el('li', {}, el('strong', {}, 'Blocked is a result.'),
          ' A missing credential does not make an endpoint disappear.'),
        el('li', {}, el('strong', {}, 'Secrets stay where they live.'),
          ' Forge API holds references and never values — not in a file, not '
          + 'in a form, not in this page.')))));
}

/* ── who is using this ─────────────────────────────────────────
 *
 * Authentication is on exactly when an account exists. With none declared this
 * is what it has always been: one local operator, every screen open. The
 * interface says which of the two it is rather than leaving somebody to guess
 * from the absence of a login form.
 */

/* The two provider marks, inline.
 *
 * Colour in this interface is semantic — basis, method, status and outcome own
 * the palette — and these are the one exception. They are not Forge API
 * saying anything; they are somebody else's identity mark, and a "Sign in with
 * Google" button without the G is a button people hesitate over.
 *
 * Inline SVG rather than a URL: the page must not fetch anything from a third
 * party to draw itself, least of all the screen where somebody is about to
 * type a password. Nothing here phones home. */
const PROVIDER_MARK = {
  google: '<svg viewBox="0 0 48 48" aria-hidden="true">'
    + '<path fill="#EA4335" d="M24 9.5c3.54 0 6.71 1.22 9.21 3.6l6.85-6.85C35.9 2.38 '
    + '30.47 0 24 0 14.62 0 6.51 5.38 2.56 13.22l7.98 6.19C12.43 13.72 17.74 9.5 24 '
    + '9.5z"/>'
    + '<path fill="#4285F4" d="M46.98 24.55c0-1.57-.15-3.09-.38-4.55H24v9.02h12.94c-'
    + '.58 2.96-2.26 5.48-4.78 7.18l7.73 6c4.51-4.18 7.09-10.36 7.09-17.65z"/>'
    + '<path fill="#FBBC05" d="M10.53 28.59c-.48-1.45-.76-2.99-.76-4.59s.27-3.14.76-'
    + '4.59l-7.98-6.19C.92 16.46 0 20.12 0 24s.92 7.54 2.56 10.78l7.97-6.19z"/>'
    + '<path fill="#34A853" d="M24 48c6.48 0 11.93-2.13 15.89-5.81l-7.73-6c-2.15 '
    + '1.45-4.92 2.3-8.16 2.3-6.26 0-11.57-4.22-13.47-9.91l-7.98 6.19C6.51 42.62 '
    + '14.62 48 24 48z"/></svg>',
  microsoft: '<svg viewBox="0 0 23 23" aria-hidden="true">'
    + '<path fill="#f25022" d="M1 1h10v10H1z"/>'
    + '<path fill="#7fba00" d="M12 1h10v10H12z"/>'
    + '<path fill="#00a4ef" d="M1 12h10v10H1z"/>'
    + '<path fill="#ffb900" d="M12 12h10v10H12z"/></svg>',
};

/** Whether this browser has chosen to work without an account.
 *
 *  Only meaningful while no account exists. It lives in `sessionStorage` rather
 *  than in a cookie or a file: it is a decision about *this sitting*, not a
 *  configuration, and it should not quietly outlive the tab it was made in. */
const LOCAL_MODE = 'lab_local_operator';
const localMode = () => sessionStorage.getItem(LOCAL_MODE) === '1';

/** The portal: what somebody meets before the platform.
 *
 *  Every way in is here and nowhere else — a password, Google, a one-time link,
 *  and on an installation with no accounts yet, the form that creates the first one.
 *  It replaces the whole screen rather than sitting inside it, because there is
 *  nothing behind it to look at: the nav column and the workspace are what you
 *  get *after* this.
 *
 *  The setup case is the one worth designing carefully. A fresh install has no
 *  account, so requiring a sign-in would leave nobody able to sign in; offering
 *  only "continue" would mean nobody ever creates one. So it offers both, says
 *  what each does, and the local-operator route is explicit rather than a
 *  default that quietly leaves the door open.
 */
function showPortal(message = null) {
  if (S.me.required || !localMode()) return renderPortal(message);
  return renderPortal(message);
}

function renderPortal(message = null, tone = 'warn') {
  S.view = 'portal';
  $('#endpoint-pane').hidden = true;
  $('#welcome').hidden = true;
  $('#nav-head').replaceChildren();
  clearNav();
  $('#crumbs').replaceChildren();
  $('#identity').replaceChildren();
  document.body.classList.add('portal-open');
  return renderSignInPortal(message, tone);
}


/** The portal: sign in, or sign up. Nothing else is on this screen.
 *
 *  Two tabs, because they are two intentions and a person arrives with exactly
 *  one of them. Sign in asks for an address and a password and nothing more —
 *  every earlier version of this screen also explained the account model, which
 *  is the right content in the wrong place: somebody at a login form wants to
 *  get in, and the explanation belongs where the decision is made.
 *
 *  Google and Outlook do both jobs with one button. The provider proves the
 *  address; if no account has it, one is created, already confirmed — there is
 *  nothing left for a confirmation email to establish.
 */
function renderSignInPortal(message = null, tone = 'warn') {
  const mode = S.portalTab === 'signup' ? 'signup' : 'signin';

  const email = el('input', {
    type: 'text', id: 'li-user', placeholder: 'you@company.com',
    value: S.portalEmail || '',
  });
  const password = el('input', { type: 'password', id: 'li-password' });
  const confirmation = el('input', { type: 'password', id: 'li-confirm' });

  const remember = () => { S.portalEmail = email.value.trim(); };

  const signIn = async () => {
    if (!email.value.trim()) { toast('Which account?'); return; }
    remember();
    try {
      await post('/api/auth/login', {
        user: email.value.trim(), password: password.value,
      });
    } catch (e) {
      // The one refusal a retype cannot cure. Offer the way out where the
      // person is standing, rather than in a toast that fades.
      if (/not been confirmed/.test(e.message)) {
        S.portalPendingEmail = email.value.trim();
        renderPortal(e.message);
        return;
      }
      toast(e.message, { sticky: true });
      return;
    } finally {
      // Out of the DOM the moment the request is made, whatever happened. This
      // field is the only place in this page a password ever exists.
      password.value = '';
    }
    S.me = await api('/api/auth/me');
    await enterPlatform();
  };

  const signUp = async () => {
    if (!email.value.trim()) { toast('An account needs an email address.'); return; }
    if (password.value !== confirmation.value) {
      toast('The two passwords do not match.');
      return;
    }
    remember();
    try {
      const result = await post('/api/auth/signup', {
        email: email.value.trim(),
        password: password.value,
        confirmation: confirmation.value,
        // The browser knows which address Forge API was actually reached
        // on; a link to 127.0.0.1 is useless in an inbox on another machine.
        origin: location.origin,
      });
      S.portalTab = 'signin';
      S.portalPendingEmail = result.email;
      // No email on this machine? The link is shown, and shown as a link —
      // "check your email" when nothing was sent is the worst possible answer,
      // and a URL buried in a paragraph is barely better. On a local install
      // this *is* the activation step.
      S.portalConfirmUrl = result.confirm_url || null;
      renderPortal(
        result.sent
          ? result.detail
          : 'The account exists, but this machine cannot send email. Activate it '
            + 'with the link below, then sign in.',
        result.sent ? 'info' : 'warn');
    } catch (e) {
      toast(e.message, { sticky: true });
    } finally {
      password.value = '';
      confirmation.value = '';
    }
  };

  // A fresh activation link, for the address that signed up and never got
  // through: the first email expired, or never arrived, and signing up again is
  // refused because the address already has an account.
  const resend = async () => {
    const address = S.portalPendingEmail || email.value.trim();
    if (!address) { toast('Type the email address first.'); return; }
    try {
      const result = await post('/api/auth/resend', { email: address, origin: location.origin });
      S.portalPendingEmail = address;
      S.portalConfirmUrl = result.confirm_url || null;
      renderPortal(
        result.sent
          ? result.detail
          : 'This machine cannot send email. Activate the account with the link '
            + 'below, then sign in.',
        result.sent ? 'info' : 'warn');
    } catch (e) {
      toast(e.message, { sticky: true });
    }
  };

  const submit = () => (mode === 'signup' ? signUp() : signIn());
  for (const field of [email, password, confirmation]) {
    field.addEventListener('keydown', (ev) => { if (ev.key === 'Enter') submit(); });
  }

  // A one-time link by email, for somebody who cannot remember their password.
  const forgot = async () => {
    if (!email.value.trim()) {
      toast('Type the email address first.');
      return;
    }
    try {
      const result = await post('/api/auth/forgot', {
        user: email.value.trim(), origin: location.origin,
      });
      toast(result.detail, { sticky: true });
    } catch (e) {
      toast(e.message, { sticky: true });
    }
  };

  // Both buttons, always. Hiding the one this machine has not been configured
  // for made the feature look missing rather than unconfigured — which is
  // exactly what happened, and it took a screenshot to find out. A disabled
  // button that says what to set is a worse-looking screen and a better one.
  const provider = (id, label) => {
    const ready = Boolean(S.me[id]);
    return el('button', {
      class: 'provider-btn' + (ready ? '' : ' off'),
      title: ready
        ? null
        : `${label} sign-in is not configured here`,
      // A full navigation rather than a fetch: the flow *is* a redirect, and
      // an XHR cannot show somebody a consent screen.
      onclick: () => {
        if (!ready) {
          toast(`${label} sign-in is not configured here. Set `
            + `LAB_${id === 'google' ? 'GOOGLE' : 'MICROSOFT'}_CLIENT_ID and the `
            + 'matching client secret in the shell that starts it, then restart.',
          { sticky: true });
          return;
        }
        location.href = `/api/auth/${id}/start`;
      },
    },
      el('span', { class: 'provider-mark', html: PROVIDER_MARK[id] }),
      el('span', { class: 'provider-label' },
        `${mode === 'signup' ? 'Sign up' : 'Sign in'} with ${label}`),
      ready ? null : el('span', { class: 'provider-note' }, 'not configured'));
  };

  const ws = $('#workspace');
  ws.hidden = false;
  ws.replaceChildren(el('div', { class: 'portal' },
    // The switch between the two intentions, top right, where somebody who came
    // to the wrong one looks first. It replaced a pair of tabs: tabs say "these
    // are two views of the same thing", and signing in and signing up are not.
    el('div', { class: 'portal-switch' },
      mode === 'signup' ? 'Already have an account? ' : 'Don’t have an account? ',
      el('button', {
        class: 'link-button strong',
        onclick: () => {
          S.portalTab = mode === 'signup' ? 'signin' : 'signup';
          renderPortal();
        },
      }, mode === 'signup' ? 'Sign in' : 'Sign up now')),

    el('div', { class: 'portal-card' },
      el('div', { class: 'portal-brand' },
        el('strong', {}, 'FORGE'), ' API'),
      el('h1', {}, mode === 'signup'
        ? 'Create your account'
        : 'Sign into Forge API'),
      message ? el('div', { class: `banner ${tone}` }, message) : null,
      S.portalConfirmUrl && mode === 'signin'
        ? el('p', { class: 'field-note' },
          el('a', { href: S.portalConfirmUrl }, 'Activate this account now'))
        : null,
      S.portalPendingEmail && mode === 'signin'
        ? el('p', { class: 'field-note' },
          `${S.portalPendingEmail} is waiting for its activation link. `,
          el('button', { class: 'link-button', onclick: resend },
            'Send the activation email again'))
        : null,

      // Providers first, and that is the whole point of the layout: for most
      // people the fastest true answer to "who are you" is an account they are
      // already signed in to somewhere else. The password is the fallback, and
      // it reads as one.
      el('div', { class: 'providers' },
        provider('google', 'Google'),
        provider('microsoft', 'Microsoft')),

      el('div', { class: 'or-rule' }, 'or'),

      el('div', { class: 'portal-fields' },
        el('label', { for: 'li-user' }, 'Email'),
        email,
        el('label', { for: 'li-password' }, 'Password'),
        password,
        ...(mode === 'signup' ? [
          el('label', { for: 'li-confirm' }, 'Confirm password'),
          confirmation,
          el('div', { class: 'field-note dim' },
            'At least 10 characters. Length is the only rule — there are no '
            + 'symbol requirements here, because they push everybody towards '
            + 'the same six passwords.'),
        ] : [
          el('button', {
            class: 'link-button portal-forgot', onclick: forgot,
            title: S.me.email
              ? 'Sends a one-time link that signs you in'
              : 'Email is not configured here',
          }, 'Forgot your password?'),
        ])),

      el('button', { class: 'btn primary wide-action portal-submit', onclick: submit },
        mode === 'signup' ? 'Create account' : 'Sign in'),

      mode === 'signup'
        ? el('p', { class: 'field-note dim' },
          'We email an activation link to that address. Follow it to confirm the '
          + 'address is yours; until then the account exists and cannot sign in.')
        : null,

      // Kept while the product is being built, and deliberately the quietest
      // thing on the screen: it is a way past the door, not a way through it.
      !S.me.required
        ? el('p', { class: 'field-note dim portal-local' },
          el('button', {
            class: 'link-button',
            onclick: async () => {
              sessionStorage.setItem(LOCAL_MODE, '1');
              await enterPlatform();
            },
          }, 'Continue as the local operator'),
          ' — no account, every privilege. None are declared here yet.')
        : null)));

  email.focus();
}

/** Out of the portal and into the platform. The one place that transition lives. */
async function enterPlatform() {
  document.body.classList.remove('portal-open');
  await showHome();
}

/** Out of the platform and back to the portal. Both kinds of "in" end here.
 *
 *  Signed in with an account: the session is dropped server-side, so the cookie
 *  left in the browser is worth nothing. Working as the local operator: there is
 *  no session to drop, and what ends is this browser's decision to work without
 *  one — the same door either way. */
async function signOut() {
  const local = !S.me.user;
  try {
    await post('/api/auth/logout', {});
  } catch {
    // A logout that cannot reach the server still has to let go of this side:
    // leaving somebody inside a screen they asked to leave is the worse
    // failure, and the token dies with the process anyway.
  }
  sessionStorage.removeItem(LOCAL_MODE);
  S.me = await api('/api/auth/me');
  renderPortal(local ? null : 'Signed out.', 'info');
}

/** Your own account: who you are, and which doors open it.
 *
 *  The linking screen. An account is one identity with several ways in — a
 *  password you chose, a Google address, an Outlook address — and which of them
 *  you use on a given morning should be whichever your browser is already
 *  signed in to. Linking is done through the same OAuth flow as signing in,
 *  because proving you hold the address is the same act either way.
 */
async function showAccount(message = null, tone = 'info') {
  leaveForArea('account', '#/account');

  let data;
  try {
    data = await api('/api/account');
  } catch (e) {
    if (e.unauthorized) return;
    throw e;
  }

  const user = data.user;
  const linked = new Map((data.identities || []).map((i) => [i.provider, i]));

  const ws = $('#workspace');
  ws.hidden = false;
  ws.replaceChildren(el('div', { class: 'workspace' },
    wsHead('Your account', user ? user.email || user.id : 'no account — local operator'),
    message ? el('div', { class: `banner ${tone}` }, message) : null,

    user
      ? el('table', { class: 'rows' },
        el('tbody', {},
          el('tr', {}, el('td', { class: 'w-name' }, 'name'), el('td', {}, user.name)),
          el('tr', {}, el('td', { class: 'w-name' }, 'email'),
            el('td', { class: 'mono' }, user.email || el('span', { class: 'dim' }, '-'))),
          el('tr', {}, el('td', { class: 'w-name' }, 'role'),
            el('td', {}, el('span', { class: `pill ${user.is_admin ? 'ok' : 'dim'}` },
              user.role))),
          el('tr', {}, el('td', { class: 'w-name' }, 'password'),
            el('td', {}, data.database_account
              ? (user.provider === 'local'
                ? 'set — verified against a stored digest, never a stored password'
                : el('span', { class: 'dim' },
                  'none — this account signs in through a provider'))
              : el('span', { class: 'mono' }, user.password_ref || '-')))))
      : el('p', { class: 'muted' },
        'You are working without an account. Sign out to reach the portal, where '
        + 'you can create one or sign in with Google or Outlook.'),

    el('h3', {}, 'Ways in'),
    // Read-only, and deliberately. There is no "link your Google account"
    // button because there is nothing for a person to decide: somebody who
    // signs up with their work address and then arrives through that same work
    // account is one person, and asking them to confirm it would be asking them
    // to do the join by hand. The first time you use a provider whose address
    // matches this account, it is attached, and this table says so afterwards.
    el('p', { class: 'muted' },
      'Sign in with any of these. A provider is attached the first time you use '
      + 'it with an address this account already has — automatically, with '
      + 'nothing to confirm — and from then on it opens this account whatever '
      + 'address the account itself carries.'),
    el('table', { class: 'rows' },
      el('thead', {}, el('tr', {},
        el('th', { class: 'w-name' }, 'way in'), el('th', {}, 'address'),
        el('th', {}, 'state'), el('th', {}, 'since'))),
      el('tbody', {},
        el('tr', {},
          el('td', { class: 'w-name' }, el('div', { class: 'index-name' }, 'Password')),
          el('td', { class: 'mono' }, user ? user.email || '-' : '-'),
          el('td', {}, data.database_account && user && user.provider === 'local'
            ? el('span', { class: 'pill ok' }, 'set')
            : el('span', { class: 'pill dim' }, 'none')),
          el('td', { class: 'mono dim' }, '-')),
        ...(data.providers || []).map((p) => {
          const identity = linked.get(p.id);
          return el('tr', {},
            el('td', { class: 'w-name' }, el('div', { class: 'index-name' }, p.label)),
            el('td', { class: 'mono' }, identity
              ? identity.email
              : el('span', { class: 'dim' }, '-')),
            el('td', {},
              identity
                ? el('span', { class: 'pill ok' }, 'attached')
                : el('span', { class: `pill ${p.configured ? 'dim' : 'warn'}` },
                  p.configured ? 'not used yet' : 'not configured here'),
              // The one setup step people get wrong, and get wrong invisibly:
              // the provider rejects a mismatched callback with a message about
              // a URI nobody can see. So the URI is here, ready to paste.
              p.configured
                ? null
                : el('div', { class: 'field-note dim' },
                  'Set ', el('code', {}, p.client_id_env),
                  ' and its client secret, and register this redirect URI:',
                  el('div', { class: 'mono' }, p.redirect_uri))),
            el('td', { class: 'mono dim' }, identity
              ? day(identity.linked_at) : el('span', { class: 'dim' }, '-')));
        }))),

    el('p', { class: 'field-note dim' },
      'One address opens exactly one account here, so a provider that is already '
      + 'attached somewhere else is refused rather than moved — otherwise '
      + '“sign in with Google” would be a question with two answers.')));
}

/** Accounts and roles: who may sign in, and who may credential an API. */
/** Who holds a seat, and inviting somebody into one (Proposal 0017 §2).
 *
 *  The token is shown once and never again: it is a bearer credential for
 *  one seat, and whoever invited hands it over. Sending it is a later step. */
function seatsCard(seats) {
  const box = el('div', {});
  const limitText = seats.limit === null
    ? `${seats.taken} in use · no limit on this organisation`
    : `${seats.taken} of ${seats.limit} in use · ${seats.remaining} left`;
  const form = el('div', { class: 'grid' },
    el('label', { for: 'inv-email' }, 'Email'),
    el('div', {}, el('input', { type: 'email', id: 'inv-email', placeholder: 'ada@example.com' })),
    el('label', { for: 'inv-role' }, 'Role'),
    el('div', {}, el('select', { id: 'inv-role' },
      ...['viewer', 'member', 'operator', 'admin'].map((r) =>
        el('option', { value: r, selected: r === 'member' ? '' : null }, r)))));
  const result = el('div', {});
  const invite = async () => {
    result.replaceChildren();
    try {
      const r = await post('/api/users/invite', {
        email: $('#inv-email').value.trim(), role: $('#inv-role').value,
      });
      result.replaceChildren(el('div', { class: 'banner ok' },
        el('b', {}, `${r.email} invited as ${r.role} — this token is shown once`),
        el('div', { class: 'mono', style: 'word-break:break-all;margin:6px 0' }, r.token),
        el('div', { class: 'field-note' },
          'They accept at ', el('code', {}, `${location.origin}${r.accept_path}`),
          ` · expires ${day(r.expires_at)} · seats now: ${r.seats.taken}`
          + (r.seats.limit === null ? '' : ` of ${r.seats.limit}`))));
      showAccess();
    } catch (e) {
      result.replaceChildren(el('div', { class: 'banner warn' },
        el('b', {}, 'Not invited'), String(e.message)));
    }
  };
  box.append(
    el('h3', {}, 'Seats'),
    el('p', { class: 'muted' }, limitText
      + '. A member holds a seat; so does an invitation until it expires or is accepted.'),
    seats.invitations.length
      ? el('table', { class: 'rows' },
        el('thead', {}, el('tr', {},
          el('th', {}, 'invited'), el('th', {}, 'role'), el('th', {}, 'expires'))),
        el('tbody', {}, seats.invitations.map((i) => el('tr', {},
          el('td', { class: 'mono' }, i.email), el('td', {}, i.role),
          el('td', { class: 'mono dim' }, day(i.expires_at))))))
      : el('p', { class: 'muted' }, 'No invitation open.'),
    el('h4', {}, 'Invite somebody'),
    form,
    el('div', { class: 'actions' },
      el('button', { class: 'btn primary', onclick: invite }, 'Invite')),
    result);
  return box;
}

async function showAccess() {
  leaveForArea('workspace-access', '#/access');

  const data = await api('/api/users');
  // Seats need an organisation behind the workspace; a laptop has one, and a
  // deployment always does. Unavailable is rendered, not thrown.
  let seats = null;
  try { seats = await api('/api/users/seats'); } catch (e) { seats = { error: e.message }; }
  const ws = $('#workspace');
  ws.hidden = false;
  ws.replaceChildren(el('div', { class: 'workspace' },
    wsHead('Accounts', 'who may sign in to Forge API · references, never passwords',
      createAction('+ Add account', () => showUserForm())),
    el('p', { class: 'field-note dim' },
      'This is the platform login and nothing else. It is not related to '
      + 'Connections, which carry the credentials a request presents to a '
      + 'provider — an account never reaches an API, and a connection never signs '
      + 'anybody in.'),
    el('div', { class: data.enabled ? 'banner info' : 'banner warn' },
      el('b', {}, data.enabled
        ? 'Authentication is on'
        : 'Authentication is off — this is a single-operator installation'),
      data.enabled
        ? 'Every route needs a session. Deleting the last account turns it off '
          + 'again, which is stated rather than prevented: locking somebody out '
          + 'of a tool on their own laptop is the worse failure.'
        : 'No account is declared, so there is one local operator with every '
          + 'privilege — including credentialing APIs into the Store. Declare an '
          + 'account and the door closes for everybody, including you.'),
    el('p', { class: 'muted' },
      'A password is a credential, so an account names where it lives and never '
      + 'holds it: env:LAB_PASSWORD_ADA, or a vault reference. It is read at the '
      + 'moment somebody signs in, compared, and dropped.'),
    el('div', { class: 'banner info' },
      el('b', {}, 'Declaring an account is one step; the password is the other'),
      'Forge API reads the value at the reference — it cannot write it. '
      + 'Export it in the shell that starts the process (it reads the '
      + 'environment at request time, so a variable exported afterwards is not '
      + 'visible until you restart), or put it in the vault the reference names. '
      + 'The “can sign in” column below says which accounts are ready.'),
    seats && !seats.error ? seatsCard(seats)
      : el('p', { class: 'muted' }, `Seats: ${(seats || {}).error || 'unavailable'}`),
    el('h3', {}, `Accounts (${data.users.length})`),
    data.users.length
      ? el('table', { class: 'rows' },
        el('thead', {}, el('tr', {},
          el('th', { class: 'w-name' }, 'account'), el('th', {}, 'role'),
          el('th', {}, 'email'), el('th', {}, 'password reference'),
          el('th', {}, 'can sign in'), el('th', {}, 'created'),
          el('th', { class: 'w-menu' }, ''))),
        el('tbody', {}, data.users.map((u) => el('tr', {},
          el('td', { class: 'w-name' },
            el('div', { class: 'index-name' }, u.name),
            el('div', { class: 'index-desc plain' }, u.description || u.id),
            S.me.user && S.me.user.id === u.id
              ? el('div', { class: 'field-note' }, 'this is you') : null),
          el('td', {}, el('span', { class: `pill ${u.is_admin ? 'ok' : 'dim'}` }, u.role)),
          el('td', { class: 'mono dim' },
            u.email || el('span', { class: 'dim' }, '-')),
          el('td', { class: 'mono dim' }, u.password_ref),
          // The answer to "I declared an account and cannot sign in". The
          // account is almost never the problem; the environment is.
          el('td', {}, credentialPill({ ...u.credential, ref: null }),
            (u.credential || {}).status === 'absent'
              ? el('div', { class: 'field-note' },
                'export ',
                el('code', {},
                  `${(u.password_ref || '').replace(/^env:/, '')}='…'`),
                ' in the shell that starts Forge API, then restart it.')
              : null),
          el('td', { class: 'mono dim', title: u.created_at }, day(u.created_at)),
          el('td', { class: 'w-menu' }, rowMenu([
            { label: 'Edit', onclick: () => showUserForm(u) },
            {
              label: 'Delete',
              danger: true,
              onclick: async () => {
                if (!confirm(`Delete the account "${u.name}"?\n\n`
                  + 'Any browser signed in as them is signed out immediately. The '
                  + 'password itself, wherever it lives, is untouched.')) return;
                const result = await api(`/api/users/${u.id}`, { method: 'DELETE' });
                if (result.detail) toast(result.detail, { sticky: true });
                S.me = await api('/api/auth/me');
                await showAccess();
              },
            },
          ]))))))
      : el('p', { class: 'muted' }, 'None yet.'),
    ...(data.errors || []).map((e) => el('div', { class: 'banner blocked' },
      el('b', {}, 'An account file could not be read'), e,
      el('div', { class: 'field-note' },
        'A users directory whose only file is broken reads as no users, which '
        + 'would turn authentication off. Repair it.')))));
}

function showUserForm(existing = null) {
  $('#welcome').hidden = true;
  const ws = $('#workspace');
  ws.hidden = false;

  const name = el('input', {
    type: 'text', id: 'us-name', value: existing ? existing.name : '',
    placeholder: 'Ada',
  });
  const ref = el('input', {
    type: 'text', id: 'us-ref', value: existing ? existing.password_ref : '',
    placeholder: 'env:LAB_PASSWORD_ADA',
  });
  const ROLE_NOTES = {
    viewer: 'viewer · reads, runs nothing',
    member: 'member · edits configuration, dry-run only',
    operator: 'operator · executes against real APIs and writes to destinations',
    admin: 'admin · also secrets, connections and members',
    owner: 'owner · organisation level; the only role that may publish',
  };
  const role = el('select', { id: 'us-role' },
    ...Object.keys(ROLE_NOTES).map((r) => el('option', {
      value: r, selected: existing && existing.role === r ? '' : null,
    }, ROLE_NOTES[r])));
  const email = el('input', {
    type: 'text', id: 'us-email',
    value: existing && existing.email ? existing.email : '',
    placeholder: 'ada@example.com',
  });
  const description = el('input', {
    type: 'text', id: 'us-description',
    value: existing && existing.description ? existing.description : '',
  });

  const submit = async () => {
    if (!name.value.trim()) { toast('An account needs a name.'); return; }
    if (!ref.value.trim()) { toast('An account needs a password reference.'); return; }
    const body = {
      name: name.value.trim(),
      role: role.value,
      password_ref: ref.value.trim(),
      email: email.value.trim() || null,
      description: description.value.trim() || null,
    };
    try {
      if (existing) {
        await api(`/api/users/${existing.id}`, {
          method: 'PUT',
          headers: { 'content-type': 'application/json' },
          body: JSON.stringify(body),
        });
      } else {
        await post('/api/users', body);
      }
      S.me = await api('/api/auth/me');
      await showAccess();
      toast(existing ? `${body.name} updated.` : `${body.name} can sign in once the `
        + `password exists at ${body.password_ref}.`);
    } catch (e) {
      toast(e.message, { sticky: true });
    }
  };

  ws.replaceChildren(el('div', { class: 'workspace' },
    el('div', { class: 'ws-head' },
      el('div', { class: 'ws-title' }, existing ? `Edit ${existing.id}` : 'Add an account'),
      el('div', { class: 'ws-sub' }, 'a reference to a password, never a password')),
    el('div', { class: 'banner info' },
      el('b', {}, 'This form cannot accept a password, and that is deliberate'),
      'Put the value where the reference points — export LAB_PASSWORD_ADA=… in '
      + 'the shell that starts Forge API, or in a vault. It is read at the '
      + 'moment somebody signs in and never written anywhere.'),
    !S.me.required && !existing
      ? el('div', { class: 'banner warn' },
        el('b', {}, 'This is the first account'),
        'Creating it turns authentication on for everybody, including you. Make '
        + 'sure the password exists at the reference before you save, or nobody '
        + 'can sign in.')
      : null,
    el('div', { class: 'grid', style: 'margin-top:18px' },
      el('label', { for: 'us-name' }, 'Name', el('span', { class: 'req' }, ' *')),
      el('div', {}, name),
      el('label', { for: 'us-role' }, 'Role'),
      el('div', {}, role),
      el('label', { for: 'us-ref' }, 'Password reference', el('span', { class: 'req' }, ' *')),
      el('div', {}, ref,
        el('div', { class: 'field-note dim' },
          'provider:path. With no prefix it is an environment variable.')),
      el('label', { for: 'us-email' }, 'Email'),
      el('div', {}, email,
        el('div', { class: 'field-note dim' },
          'What Google must return for this person, and where a sign-in link is '
          + 'sent. Matched, never trusted on its own — an account without one '
          + 'simply cannot use either of those doors.')),
      el('label', { for: 'us-description' }, 'Description'),
      el('div', {}, description)),
    el('div', { class: 'actions' },
      el('button', { class: 'btn primary', onclick: submit },
        existing ? 'Save account' : 'Create account'),
      el('button', { class: 'btn ghost', onclick: () => showAccess() }, 'Cancel'))));
  name.focus();
}

async function backToProjects() {
  S.view = 'projects';
  S.projectId = null; S.project = null;
  S.apiId = null; S.api = null; S.endpointId = null; S.detail = null;
  S.syncId = null; S.syncName = null;
  $('#endpoint-pane').hidden = true;
  location.hash = '#/projects';
  // `loadProjects` owns both panes now — it renders the index into the content
  // area, so hiding the workspace here would blank the screen it is about to
  // fill.
  await loadProjects();
  crumbs();
}

/** The corpus, browsable without a project.
 *
 *  An API exists whether or not any project references it -- `corpus/` says so
 *  on disk -- and until this area existed the interface could only reach one
 *  through a project that had already adopted it. Read-and-configure, not
 *  investigate: a request still needs a project, because a sync belongs to
 *  one, and the workspace says so rather than half-opening a screen that
 *  cannot save.
 */
const LIBRARY_TABS = [
  ['mine', 'My library'],
  ['store', 'Store'],
  ['review', 'Review'],
];

const LIBRARY_BLURB = {
  mine: 'The APIs you hold: the ones you built, and the ones you took from the '
    + 'Store. Pick one to see everything known about it; opening its endpoints '
    + 'and saving a request need a project. "In use" says which projects '
    + 'reference it — filter on it to find what you took and never used.',
  store: 'Every API the Store knows, and what each one is: ready to call (a '
    + 'vouched-for API with its endpoints), documented (its OpenAPI document was '
    + 'read — the operations are here, nothing has been confirmed), or described '
    + '(the catalog\'s word only). Add one to your library and it appears under '
    + 'My library — nothing is copied, nothing is sent, and taking it back out '
    + 'is one click.',
  review: 'What is waiting on you, as the application\'s owner: entries whose '
    + 'document has not been read, APIs somebody submitted, and vouched-for APIs '
    + 'with no endpoints to call. Prepare finds an entry\'s OpenAPI document, '
    + 'reads its operations into the Store and fills what the catalog left as '
    + '"Varies"; Build it by hand takes an entry no document describes — the base '
    + 'URL and the first endpoints are yours to type. Approve, on a documented '
    + 'entry\'s page, builds it into the corpus; the hosts the document declares '
    + 'are what you approve. `bench store prepare` reads the whole catalog.',
};

/** The application's owner, or the local operator with nobody else here. */
const canCurate = () => canPlatform('curate_store');

/* ── searching the two libraries ────────────────────────────────
 *
 * What was typed, which filters are on and how the rows are ordered, kept per
 * tab so switching to the Store and back does not lose a search. The server
 * does the matching — `lab.store.search` is the one grammar both tabs and the
 * command line share — and this file only builds the query string and draws
 * what comes back. A second implementation of "does this row match" here would
 * drift from the first on the day either grew a field.
 */
const LIBRARY_SEARCH = {
  mine: { q: '', filters: {}, sort: 'name' },
  store: { q: '', filters: {}, sort: 'name' },
  review: { q: '', filters: {}, sort: 'name' },
};

//: Which facets each tab offers, in the order they are drawn. `held` only
//: makes sense in the Store and `in_use` only in a library you hold.
const LIBRARY_FACETS = {
  store: ['state', 'region', 'category', 'auth', 'difficulty', 'held'],
  mine: ['state', 'region', 'category', 'auth', 'in_use', 'standing'],
  review: ['standing', 'preparation', 'basis', 'region', 'category', 'auth'],
};

const FACET_LABELS = {
  state: 'State', kind: 'Kind', region: 'Region', category: 'Category',
  auth: 'Authentication', protocol: 'Protocol', difficulty: 'Difficulty',
  held: 'In my library', in_use: 'In a project', standing: 'Standing',
  preparation: 'Document', basis: 'Basis',
};

const KIND_LABELS = { catalog: 'catalog entry', corpus: 'ready to call' };

//: What a listing is on the shelf (Proposal 0012 §2), and the tone it is drawn in.
const STATE_LABELS = {
  ready: { label: 'ready to call', tone: 'ok' },
  documented: { label: 'documented', tone: 'info' },
  described: { label: 'described', tone: 'dim' },
  declined: { label: 'declined', tone: 'bad' },
};

const PREPARATION_LABELS = {
  found: 'document found', not_found: 'no document found', error: 'could not reach',
  unknown: 'not looked for yet',
};

const BASIS_LABELS = {
  documented: 'from the OpenAPI document',
  heuristic: 'from words on the documentation page',
  operator: 'described by hand — an operator\'s assertion',
  unknown: 'the catalog\'s own word',
};

const LIBRARY_SORTS = {
  store: [['name', 'Name'], ['state', 'State'], ['region', 'Region'], ['category', 'Category'],
    ['difficulty', 'Difficulty'], ['-operations', 'Most operations'],
    ['-endpoints', 'Most endpoints']],
  mine: [['name', 'Name'], ['-added', 'Recently added'], ['region', 'Region'],
    ['category', 'Category'], ['-endpoints', 'Most endpoints'], ['kind', 'Kind']],
  review: [['name', 'Name'], ['region', 'Region'], ['category', 'Category'],
    ['kind', 'Kind']],
};

/** A facet value, in words. `yes`/`no` and `unknown` come back as themselves. */
function facetLabel(name, value) {
  if (name === 'kind') return KIND_LABELS[value] || value;
  if (name === 'state' && STATE_LABELS[value]) return STATE_LABELS[value].label;
  if (name === 'standing' && LIBRARY_STATE[value]) return LIBRARY_STATE[value].label;
  if (name === 'preparation') return PREPARATION_LABELS[value] || value;
  if (name === 'basis') return BASIS_LABELS[value] || value;
  return value;
}

/** The two libraries and the queue between them.
 *
 *  One area rather than two, because they are two readings of one set of APIs
 *  and a person moves between them constantly: this is mine, that one is the
 *  Store's, this one of mine is waiting to become the Store's. Two nav entries
 *  would make them look like two catalogues that could disagree.
 *
 *  The header, the tabs and the toolbar are drawn once per visit; the table
 *  under them is redrawn on every search, so the box somebody is typing into is
 *  never the thing being replaced.
 */
async function showApis(tab = null) {
  const first = S.view !== 'library';
  if (tab) S.libraryTab = tab;
  if (first && !tab) S.libraryTab = S.libraryTab || 'mine';
  // The queue is the owner's. Hidden rather than dimmed, like the console:
  // it is not a thing somebody else may not do yet, it is not theirs.
  if (S.libraryTab === 'review' && !canCurate()) S.libraryTab = 'mine';
  const current = S.libraryTab;
  leaveForArea('library', current === 'store' ? '#/store' : '#/apis');
  const tabs = LIBRARY_TABS.filter(([id]) => id !== 'review' || canCurate());

  const ws = $('#workspace');
  ws.hidden = false;
  const results = el('div', { id: 'library-results' },
    el('p', { class: 'muted' }, 'Loading…'));
  const count = el('span', { class: 'toolbar-count', id: 'library-count' });
  ws.replaceChildren(el('div', { class: 'workspace' },
    wsHead('API Library', 'what you hold · what the Store offers',
      createAction('+ Add API', () => showNewApi())),
    el('div', { class: 'tabs', id: 'library-tabs' }, ...tabs.map(([id, label]) =>
      el('button', {
        class: 'tab' + (current === id ? ' on' : ''),
        onclick: () => showApis(id),
      }, label, el('span', { class: 'badge', 'data-tab': id })))),
    el('p', { class: 'muted' }, LIBRARY_BLURB[current]),
    libraryToolbar(current, count),
    results));

  await loadLibraryTab(current, results);
}

const LIBRARY_PATHS = {
  mine: '/api/library/mine', store: '/api/store', review: '/api/library/review',
};

const EMPTY_LIBRARY = {
  mine: 'Nothing in your library yet. Take an API from the Store, add one from '
    + 'a document, or describe one by hand.',
  store: 'Nothing on the shelf. The Store shows every catalog entry and every '
    + 'vouched-for API; seed a catalog with `bench store seed`.',
  review: 'Nothing is waiting. An entry appears here when its document has not '
    + 'been read yet, when somebody submits an API, or when a vouched-for API '
    + 'has no endpoints.',
};

/** Search box, facet selects, order and count. One row, no card. */
function libraryToolbar(tab, countNode) {
  const state = LIBRARY_SEARCH[tab];
  const search = el('input', {
    type: 'search', class: 'search-input', id: 'library-search', autocomplete: 'off',
    value: state.q,
    placeholder: {
      store: 'Search the Store — words, or region:Brazil category:"Weather / Meteorology"',
      mine: 'Search your library — words, or in_use:no kind:corpus',
      review: 'Search the queue — words, or standing:prepared region:Brazil',
    }[tab],
    title: 'Words match name, provider, region, category and documentation. '
      + 'field:value narrows one field: region, category, kind, auth, protocol, '
      + 'difficulty, in_use, held, project, standing. -word excludes.',
  });
  let timer;
  search.addEventListener('input', () => {
    state.q = search.value;
    clearTimeout(timer);
    timer = setTimeout(() => loadLibraryTab(tab), 220);
  });
  search.addEventListener('keydown', (ev) => {
    if (ev.key === 'Enter') { clearTimeout(timer); loadLibraryTab(tab); }
  });

  const sort = el('select', {
    class: 'filter', title: 'Order',
    onchange: () => { state.sort = sort.value; loadLibraryTab(tab); },
  }, ...LIBRARY_SORTS[tab].map(([value, label]) => el('option', {
    value, selected: state.sort === value ? '' : null,
  }, label)));

  return el('div', { class: 'toolbar library-toolbar' },
    search,
    el('div', { class: 'facets', id: 'library-facets' }),
    el('span', { class: 'spacer' }),
    sort,
    countNode,
    el('button', {
      class: 'btn ghost', title: 'Forget the search and every filter',
      onclick: () => {
        LIBRARY_SEARCH[tab] = { q: '', filters: {}, sort: 'name' };
        showApis(tab);
      },
    }, 'Clear'));
}

/** One select per facet, with the count beside each value.
 *
 *  Counted over the whole tab rather than the matched rows, so a select keeps
 *  offering what a person could switch to. `unknown` is a value like any other:
 *  the number of listings whose authentication nobody has established is a
 *  fact this screen should show, not hide. */
function renderFacets(tab, data) {
  const box = $('#library-facets');
  if (!box) return;
  const state = LIBRARY_SEARCH[tab];
  box.replaceChildren(...LIBRARY_FACETS[tab].map((name) => {
    const options = (data.facets || {})[name] || [];
    if (!options.length) return null;
    const select = el('select', {
      class: 'filter' + (state.filters[name] ? ' on' : ''), title: FACET_LABELS[name],
      onchange: () => {
        if (select.value) state.filters[name] = select.value;
        else delete state.filters[name];
        loadLibraryTab(tab);
      },
    },
      el('option', { value: '' }, `${FACET_LABELS[name]}: all`),
      ...options.map((o) => el('option', {
        value: o.value, selected: state.filters[name] === o.value ? '' : null,
      }, `${facetLabel(name, o.value)} (${o.count})`)));
    return select;
  }).filter(Boolean));
}

/** Fetch one tab with its search, and redraw the table under the toolbar. */
async function loadLibraryTab(tab, results = null) {
  const box = results || $('#library-results');
  if (!box) return;
  const state = LIBRARY_SEARCH[tab];
  const params = new URLSearchParams();
  if (state.q) params.set('q', state.q);
  if (state.sort && state.sort !== 'name') params.set('sort', state.sort);
  for (const [name, value] of Object.entries(state.filters)) {
    if (value) params.set(name, value);
  }
  const query = params.toString();
  const path = LIBRARY_PATHS[tab] + (query ? `?${query}` : '');

  let data;
  try {
    data = await api(path);
  } catch (e) {
    if (e.unauthorized) return;
    box.replaceChildren(el('div', { class: 'banner warn' },
      el('b', {}, 'That search could not be run'), e.message));
    return;
  }
  // The person may have moved on while the request was out.
  if (S.view !== 'library' || S.libraryTab !== tab) return;

  const rows = data.listings || data.apis || data.rows || [];
  S.library = { ...(S.library || {}), [tab]: rows };
  const count = $('#library-count');
  if (count) {
    count.textContent = data.matched === data.total
      ? `${data.total} API${data.total === 1 ? '' : 's'}`
      : `${data.matched} of ${data.total}`;
  }
  const badge = document.querySelector(`#library-tabs .badge[data-tab="${tab}"]`);
  if (badge) badge.textContent = String(data.total);
  renderFacets(tab, data);

  box.replaceChildren(
    rows.length
      ? listingTable(rows, tab)
      : indexEmpty(data.total
        ? 'Nothing matches that search. Clear a filter, or try a broader word.'
        : EMPTY_LIBRARY[tab]),
    ...(data.errors || []).map((e) => el('div', { class: 'banner warn' },
      el('b', {}, 'A library file could not be read'), e)));
}

/** A cell that says nothing is known, in the one way this UI says it everywhere. */
const unknownCell = () => el('span', { class: 'unknown-val' }, 'unknown');

/** A value with where it came from underneath, when it came from somewhere.
 *
 *  The catalog's own word carries no note. A value read out of an OpenAPI
 *  document, or guessed from words on a documentation page, says so — the same
 *  rule the endpoint screens follow: a guess must never look like a statement. */
function basisCell(value, basis) {
  if (!value) return unknownCell();
  return el('span', {}, value,
    basis ? el('div', { class: 'field-note', title: BASIS_LABELS[basis] || basis },
      basis) : null);
}

/** Where a review row stands, in one line, with what to do about it under it. */
function queueCell(a) {
  if (a.kind === 'corpus') {
    if (a.queue === 'needs endpoints') {
      return el('span', {},
        el('span', { class: 'pill warn' }, 'vouched · no endpoints'),
        el('div', { class: 'field-note' },
          `nothing to call yet — bench import ${a.api_id}`));
    }
    return el('span', {},
      el('span', { class: 'pill warn' }, 'submitted'),
      el('div', { class: 'field-note' },
        (a.library && a.library.submitted_by ? `by ${a.library.submitted_by} · ` : '')
        + `${a.endpoint_count} endpoint(s)`));
  }
  if (a.standing === 'declined') {
    return el('span', {},
      el('span', { class: 'pill bad' }, 'declined'),
      a.review_note ? el('div', { class: 'field-note' }, a.review_note) : null);
  }
  if (a.standing === 'prepared') {
    return el('span', {},
      el('span', { class: 'pill ok' }, 'document found'),
      el('div', { class: 'field-note' }, a.preparation_note || a.spec_url));
  }
  const status = a.preparation || 'unknown';
  return el('span', {},
    el('span', { class: 'pill dim' }, PREPARATION_LABELS[status] || status),
    a.preparation_note ? el('div', { class: 'field-note' }, a.preparation_note) : null);
}

/** What a listing is on the shelf, and how much of it there is.
 *
 *  Ready: a vouched-for API with endpoints, and how many. Documented: its
 *  document was read, and how many operations it declares — nothing confirmed,
 *  nothing callable. Described: the catalog's word only. */
function kindCell(a) {
  const shape = STATE_LABELS[a.state] || STATE_LABELS.described;
  const pill = el('span', { class: `pill ${shape.tone}` }, shape.label);
  if (a.state === 'ready') {
    return el('span', {}, pill,
      el('div', { class: 'field-note' }, a.endpoint_count
        ? `${a.endpoint_count} endpoint${a.endpoint_count === 1 ? '' : 's'}`
        : 'no endpoints imported yet'));
  }
  if (a.state === 'documented') {
    const n = a.operation_count || 0;
    return el('span', {}, pill,
      el('div', { class: 'field-note' },
        `${n} operation${n === 1 ? '' : 's'} read from its document · not confirmed`));
  }
  if (a.state === 'declined') {
    return el('span', {}, pill,
      a.review_note ? el('div', { class: 'field-note' }, a.review_note) : null);
  }
  return el('span', {}, pill,
    el('div', { class: 'field-note' }, a.spec_url
      ? 'a document is named; not read here yet' : 'documentation only'));
}

/** Which projects use it, as chips, or the honest `not in a project`. */
function inUseCell(a) {
  const used = a.in_use || [];
  if (!used.length) return el('span', { class: 'dim' }, 'not in a project');
  return chipList(used.map((id) => ({ label: id, title: `project ${id}` })), { limit: 2 });
}

/** In your library, or the button that puts it there. */
function heldCell(a, tab) {
  if (a.held) {
    return el('span', {},
      el('span', { class: 'held-mark' }, '✓ in your library'),
      (a.in_use || []).length
        ? el('div', { class: 'field-note' },
          `in ${a.in_use.length} project${a.in_use.length === 1 ? '' : 's'}`)
        : null);
  }
  return el('button', {
    class: 'btn take', ...gate('edit'),
    onclick: (ev) => { ev.stopPropagation(); takeListing(a, tab); },
  }, 'Add to my library');
}

/** Every listing in a tab, one row each, whichever kind it is.
 *
 *  Not `apiTable`: that table is built around a corpus API's calling surface —
 *  credential state, pagination, response — and half of what the Store offers
 *  has none of those yet. The columns here are the ones that answer "is this the
 *  API I mean, and can I use it": what it is, where it is from, whether it can
 *  be called today, and whether it is already yours. */
function listingTable(rows, tab) {
  const mine = tab === 'mine';
  const review = tab === 'review';
  return el('table', { class: 'rows listings' },
    el('thead', {}, el('tr', {},
      el('th', { class: 'w-name' }, 'api'),
      el('th', {}, 'category'),
      el('th', {}, review ? 'status' : 'kind'),
      el('th', {}, 'authentication'),
      el('th', {}, 'protocol'),
      el('th', {}, review ? 'pagination' : 'difficulty'),
      review ? null : el('th', {}, mine ? 'in use' : 'in my library'),
      mine ? el('th', {}, 'standing') : null,
      el('th', { class: 'w-menu' }, ''))),
    el('tbody', {}, rows.map((a) => el('tr', {
      class: 'clickable', onclick: () => showListingInfo(a.key),
    },
      el('td', { class: 'w-name' },
        el('div', { class: 'index-name' }, a.name),
        el('div', { class: 'index-desc plain mono' },
          [a.kind === 'corpus' ? a.api_id : a.key, a.provider, a.region]
            .filter(Boolean).join(' · ')),
        a.error ? el('div', { class: 'field-note cred-missing' }, `invalid: ${a.error}`) : null),
      el('td', {}, a.category || unknownCell()),
      el('td', {}, review ? queueCell(a) : kindCell(a)),
      el('td', { class: 'mono' }, basisCell(a.auth_mode, a.basis)),
      el('td', { class: 'mono' }, basisCell(a.protocol, a.basis)),
      review
        ? el('td', { class: 'mono' }, basisCell(a.pagination, a.basis))
        : el('td', {}, a.difficulty || unknownCell()),
      review ? null : el('td', {}, mine ? inUseCell(a) : heldCell(a, tab)),
      mine
        ? el('td', {}, a.kind === 'corpus'
          ? libraryCell(a) : el('span', { class: 'dim' }, 'catalog entry'))
        : null,
      el('td', { class: 'w-menu' }, rowMenu(listingMenu(a, tab), { vertical: true }))))));
}

/** What you can do to one listing, which depends on its kind and on where you are. */
function listingMenu(a, tab) {
  const corpus = a.kind === 'corpus';
  const entry = a.library || { state: 'personal' };
  const items = [{ label: 'Details', onclick: () => showListingInfo(a.key) }];

  if (tab === 'review') return items.concat(reviewActions(a));

  if (corpus) {
    items.push({ label: 'Open its endpoints →', onclick: () => selectApi(a.api_id) });
  } else {
    items.push({ label: 'Build it from its documentation →', onclick: () => showNewApiFor(a) });
    items.push({ label: 'Build it by hand →', onclick: () => showManualApiFor(a) });
  }

  if (a.held) {
    items.push({
      label: 'Remove from my library', danger: true,
      disabled: !can('edit'), note: can('edit') ? null : 'needs the member role',
      onclick: () => releaseListing(a, tab),
    });
  } else if (a.offered) {
    items.push({
      label: 'Add to my library',
      disabled: !can('edit'), note: can('edit') ? null : 'needs the member role',
      onclick: () => takeListing(a, tab),
    });
  }

  if (corpus && tab === 'mine') {
    items.push({ label: 'Edit', onclick: () => showApiSettings(a.api_id) });
    items.push(entry.state === 'submitted' || entry.state === 'published'
      ? { label: 'Withdraw from the Store', onclick: () => libraryAction(a, 'withdraw') }
      : { label: 'Submit to the Store', onclick: () => libraryAction(a, 'submit') });
    items.push({ label: 'Delete', danger: true, onclick: () => deleteApi(a) });
  }
  if (corpus && tab === 'store' && canCurate()) {
    items.push({
      label: 'Withdraw from the Store', danger: true,
      onclick: () => libraryAction(a, 'withdraw'),
    });
  }
  return items;
}

/** What the owner can do to one row of the queue. Each says why it is off. */
function reviewActions(a) {
  const corpus = a.kind === 'corpus';
  const items = [];
  if (!corpus) {
    items.push({
      label: a.preparation ? 'Prepare again' : 'Prepare',
      note: 'finds its OpenAPI document',
      onclick: () => curate(a, 'prepare'),
    });
  }
  const canApprove = corpus
    ? (a.queue === 'submitted' && a.ready)
    : (a.state === 'documented' || a.standing === 'prepared');
  items.push({
    label: 'Approve into the Store',
    disabled: !canApprove,
    note: canApprove ? null
      : (corpus ? 'needs endpoints first' : 'needs its document found first'),
    onclick: () => curate(a, 'approve', 'Why this is fit to offer (optional)'),
  });
  if (a.standing !== 'declined') {
    items.push({
      label: 'Decline', danger: true,
      onclick: () => curate(a, 'decline', corpus
        ? 'Why — the submitter reads this' : 'Why — kept with the entry (optional)'),
    });
  }
  if (!corpus) {
    items.push({
      label: 'Build it by hand →',
      note: 'you type the base URL and the first endpoints; the rest is filled from the queue',
      onclick: () => showManualApiFor(a),
    });
    items.push({ label: 'Build it from a document →', onclick: () => showNewApiFor(a) });
  }
  return items;
}

/** One of the owner's three acts on a listing, then the queue again. */
async function curate(a, action, prompt_for = null) {
  let note = null;
  let baseUrl = null;
  // A document that declares no server cannot say where requests go. The
  // owner does, here, before anything is built — typed, never derived.
  if (action === 'approve' && a.kind !== 'corpus'
      && /declares no servers/.test(a.preparation_note || '')) {
    baseUrl = prompt(`${a.name}: its document declares no server. Where is it served? `
      + 'Paste the base URL from its documentation — requests go there and nowhere else.');
    if (baseUrl === null) return;
    baseUrl = baseUrl.trim();
    if (!baseUrl) {
      toast('A base URL is needed: the document does not say where requests go.');
      return;
    }
  }
  if (prompt_for) {
    note = prompt(prompt_for);
    if (note === null) return;
  }
  const verb = { prepare: 'Preparing', approve: 'Approving', decline: 'Declining' }[action];
  toast(`${verb} ${a.name}…`);
  try {
    const result = await post(`/api/store/${encodeURIComponent(a.key)}/${action}`,
      { ...(note ? { note } : {}), ...(baseUrl ? { base_url: baseUrl } : {}) });
    if (action === 'prepare') {
      const d = result.discovery || {};
      toast(d.status === 'found'
        ? `${a.name}: ${result.preparation_note}`
        : `${a.name}: ${result.preparation_note || 'nothing found'}`, { sticky: true });
    } else if (action === 'approve') {
      toast(`${a.name} is in the Store now`
        + (result.endpoint_count ? ` with ${result.endpoint_count} endpoint(s).` : '.'));
    } else {
      toast(`${a.name}: declined.`);
    }
    if (S.view === 'library') await loadLibraryTab(S.libraryTab);
    else await showListingInfo(a.key);
  } catch (e) {
    toast(e.message, { sticky: true });
  }
}

/** The button. Puts a listing in your library; copies nothing, sends nothing. */
async function takeListing(a, tab = null) {
  try {
    const result = await post(`/api/store/${encodeURIComponent(a.key)}/take`, {});
    toast(result.detail);
    if (tab) await loadLibraryTab(tab);
    else await showListingInfo(a.key);
  } catch (e) {
    toast(e.message, { sticky: true });
  }
}

/** Out of your library. The Store and everybody else are untouched. */
async function releaseListing(a, tab = null) {
  const used = (a.in_use || []).length;
  if (used && !confirm(`${a.name} is used by ${used} project${used === 1 ? '' : 's'}.\n\n`
    + 'Removing it from your library does not remove it from them — a project holds '
    + 'a reference of its own. Remove it anyway?')) return;
  try {
    const result = await post(`/api/store/${encodeURIComponent(a.key)}/release`, {});
    toast(result.detail);
    if (tab) await loadLibraryTab(tab);
    else await showListingInfo(a.key);
  } catch (e) {
    toast(e.message, { sticky: true });
  }
}

/** Everything known about one listing, without leaving the library.
 *
 *  Both kinds land here. A catalog entry shows what the catalog knew and where
 *  to go next; an API that is ready to call adds its configuration and its
 *  surface, the same cards the old Info screen drew. Underneath either: who
 *  holds it, which projects use it, and the buttons that change that. */
async function showListingInfo(key) {
  let a;
  try {
    a = await api(`/api/store/${encodeURIComponent(key)}`);
  } catch (e) {
    if (!e.unauthorized) toast(e.message, { sticky: true });
    return;
  }
  S.view = 'library';
  $('#welcome').hidden = true;
  $('#endpoint-pane').hidden = true;
  location.hash = `#/store/${encodeURIComponent(a.key)}`;
  navHead();
  clearNav();

  const corpus = a.kind === 'corpus';
  const link = (url) => (url
    ? el('a', { href: url, target: '_blank', rel: 'noopener' }, url)
    : unknownCell());
  const flag = (v) => (v === null || v === undefined
    ? unknownCell() : (v ? 'yes' : 'no'));
  const kv = (...pairs) => el('dl', { class: 'kv' },
    ...pairs.flatMap(([k, v]) => [el('dt', {}, k), el('dd', {}, v)]));

  const listingCard = el('div', { class: 'card' },
    el('h4', {}, corpus ? 'Listing' : 'What the catalog knows'),
    kv(
      ['kind', kindCell(a)],
      ['region', a.region || unknownCell()],
      ['category', a.category || unknownCell()],
      ['website', link(a.url)],
      ['documentation', link(a.documentation_url)],
      ['authentication', a.auth_mode || unknownCell()],
      ['pricing', a.pricing || unknownCell()],
      ['rate limit', a.rate_limit || unknownCell()],
      ['protocol', a.protocol || unknownCell()],
      ['formats', (a.formats || []).length ? a.formats.join(', ') : unknownCell()],
      ['pagination', a.pagination || unknownCell()],
      ['webhooks', flag(a.webhooks)],
      ['streaming', flag(a.streaming)],
      ['basis', a.basis
        ? el('span', {}, a.basis, el('div', { class: 'field-note' }, BASIS_LABELS[a.basis]))
        : el('span', { class: 'dim' }, BASIS_LABELS.unknown)],
      ['OpenAPI document', link(a.spec_url)],
      ['suggested project', a.suggested_project || unknownCell()],
      ['difficulty', a.difficulty || unknownCell()],
      ['source', corpus ? 'the corpus — vouched for by the application\'s owner'
        : `catalog ${a.catalog || ''}`.trim()]),
    !corpus ? el('p', { class: 'field-note dim' },
      '"unknown" is the catalog saying nobody checked, not that there is nothing '
      + 'there. Authentication, pricing and limits change by plan and version; '
      + 'read the documentation before building on any of them.') : null);

  // What the document declares, as the importer read it: the servers it names
  // (unconfirmed, and said so), and every operation. Not a call surface — that
  // is what building it makes — but the whole of what the provider wrote down.
  const doc = a.document;
  const ops = a.operations || [];
  const documentCard = !corpus && doc ? el('div', { class: 'card' },
    el('h4', {}, 'What its document declares'),
    kv(
      ['document', link(doc.uri && !doc.uri.startsWith('bundled:') ? doc.uri : null)
        || el('span', { class: 'mono' }, doc.uri)],
      ['title', doc.title || unknownCell()],
      ['version', [doc.openapi_version ? `OpenAPI ${doc.openapi_version}` : null,
        doc.api_version ? `API ${doc.api_version}` : null].filter(Boolean).join(' · ')
        || unknownCell()],
      ['servers', doc.servers && doc.servers.length
        ? el('span', {}, doc.servers.join(', '),
          el('div', { class: 'field-note' },
            'declared by the document; nobody has confirmed them here. Building the API '
            + 'is where a person confirms where requests may go.'))
        : el('span', { class: 'unknown-val' }, 'none declared — a base URL is typed when it is built')],
      ['operations', String(doc.operation_count)],
      ['read', doc.read_at ? doc.read_at.slice(0, 16).replace('T', ' ') : unknownCell()]),
    ops.length ? el('table', { class: 'rows compact' },
      el('thead', {}, el('tr', {},
        el('th', {}, 'method'), el('th', {}, 'path'), el('th', {}, 'summary'),
        el('th', {}, 'pagination'))),
      el('tbody', {}, ops.slice(0, 200).map((o) => el('tr', {},
        el('td', { class: 'mono' }, o.method),
        el('td', { class: 'mono' }, o.path,
          o.deprecated ? el('div', { class: 'field-note' }, 'deprecated') : null),
        el('td', {}, o.summary || el('span', { class: 'dim' }, '-')),
        el('td', { class: 'mono' }, o.pagination_style
          ? el('span', {}, o.pagination_style,
            el('div', { class: 'field-note' }, o.pagination_basis || ''))
          : unknownCell()))))) : null,
    ops.length > 200
      ? el('p', { class: 'field-note dim' }, `and ${ops.length - 200} more`) : null)
    : null;

  // The owner's view of where this sits in the queue, and the acts. Every
  // catalog entry has one: Approve builds a documented entry into the corpus
  // from here even though it no longer waits in the queue.
  const reviewCard = canCurate() && (!corpus || a.in_review || a.standing === 'declined')
    ? el('div', { class: 'card' },
      el('h4', {}, 'Review'),
      kv(
        ['status', queueCell(a)],
        ['document', a.spec_url ? link(a.spec_url)
          : el('span', { class: 'dim' }, PREPARATION_LABELS[a.preparation || 'unknown'])],
        ['last prepared', a.prepared_at ? a.prepared_at.slice(0, 16).replace('T', ' ')
          : el('span', { class: 'dim' }, 'never')]),
      el('div', { class: 'actions' },
        ...reviewActions(a).map((item) => el('button', {
          class: 'btn' + (item.danger ? ' danger' : ''),
          disabled: item.disabled ? true : null,
          title: item.note || null,
          onclick: item.onclick,
        }, item.label))))
    : null;

  const corpusCards = corpus && !a.error ? el('div', { class: 'split' },
    el('div', { class: 'card' },
      el('h4', {}, 'Configuration'),
      kv(
        ['base URL', a.base_url],
        ['allowed hosts', (a.allowed_hosts || []).join(', ')],
        ['methods', (a.allowed_methods || []).join(' ')],
        ['budget', `${a.budget.max_requests} requests · ${a.budget.min_interval_seconds}s apart`],
        ['credential', credentialPill({
          status: a.auth.authentication.configured
            ? (a.auth.credential || {}).status : 'not_required',
          ref: a.auth.authentication.configured ? credRef(a.auth) : null,
        })],
        ['environment', a.environment],
        ['curation', a.role])),
    el('div', { class: 'card' },
      el('h4', {}, 'Surface'),
      kv(
        ['endpoints', String(a.endpoint_count)],
        ['runnable', String(a.runnable_count)],
        ['runs', String(a.run_count)],
        ['protocol', shapeCell(a.shape.protocols)],
        ['pagination', shapeCell(a.shape.pagination)],
        ['response', shapeCell(a.shape.response_formats)],
        ['specifications', String((a.specifications || []).length)])))
    : null;

  const entry = a.library || {};
  const holdingCard = el('div', { class: 'card' },
    el('h4', {}, 'Holding'),
    kv(
      ['in your library', a.held
        ? el('span', { class: 'held-mark' },
          `yes${a.held_at ? ` · since ${a.held_at.slice(0, 10)}` : ''}`
          + `${a.held_origin ? ` · via ${a.held_origin}` : ''}`)
        : el('span', { class: 'dim' }, 'no')],
      ['held by', a.holders
        ? `${a.holders} ${a.holders === 1 ? 'person' : 'people'}`
        : el('span', { class: 'dim' }, 'nobody yet')],
      ['in use', inUseCell(a)],
      ...(corpus ? [
        ['standing', libraryCell(a)],
        ['owner', entry.owner || el('span', { class: 'unknown-val' },
          'the workspace — it predates accounts')],
        ['reviewed by', entry.reviewed_by || el('span', { class: 'dim' }, '-')],
        ['note', entry.review_note || el('span', { class: 'dim' }, '-')],
      ] : [])));

  const back = () => showApis(a.held ? 'mine' : 'store');
  const ws = $('#workspace');
  ws.hidden = false;
  ws.replaceChildren(el('div', { class: 'workspace' },
    el('div', { class: 'ws-head' },
      el('div', { class: 'ws-title' }, a.name),
      el('div', { class: 'ws-sub' },
        [corpus ? a.api_id : a.key, a.provider, a.region, a.category]
          .filter(Boolean).join(' · '))),
    a.error ? el('div', { class: 'banner blocked' },
      el('b', {}, 'This API does not load'), a.error) : null,
    corpus ? el('div', { class: 'split' }, listingCard, holdingCard) : listingCard,
    corpusCards,
    documentCard,
    corpus ? null : holdingCard,
    reviewCard,
    a.notes ? el('p', { class: 'muted' }, a.notes) : null,
    el('div', { class: 'actions' },
      a.held
        ? el('button', { class: 'btn', ...gate('edit'), onclick: () => releaseListing(a) },
          'Remove from my library')
        : (a.offered
          ? el('button', { class: 'btn primary', ...gate('edit'), onclick: () => takeListing(a) },
            'Add to my library')
          : el('span', { class: 'muted', style: 'margin:0' },
            a.state === 'declined'
              ? 'Declined by the application\'s owner; not on the shelf.'
              : 'Withdrawn from the Store.')),
      corpus && !a.error
        ? el('button', { class: 'btn' + (a.held ? ' primary' : ''),
          onclick: () => selectApi(a.api_id) }, 'Open its endpoints →')
        : null,
      corpus ? null
        : el('button', { class: 'btn', onclick: () => showNewApiFor(a) },
          'Build it from its documentation →'),
      corpus ? null
        : el('button', { class: 'btn', onclick: () => showManualApiFor(a) },
          'Build it by hand →'),
      el('button', { class: 'btn ghost', onclick: back },
        a.held ? '← My library' : '← Store'))));
}

/** New API, with the catalog entry's name filled in and its documentation to hand.
 *
 *  A catalog knows where the documentation is, not where an OpenAPI document
 *  is — those are usually different pages — so the URL field is left for the
 *  person and the documentation link is put beside it. */
function showNewApiFor(a) {
  showNewApi();
  const name = $('#new-api-name');
  if (name) name.value = a.name;
  const note = $('#spec-source-note');
  if (note && a.documentation_url) {
    note.replaceChildren(el('div', { class: 'banner info' },
      el('b', {}, `From the Store: ${a.name}`),
      'The catalog points at its documentation, which is where an OpenAPI '
      + 'document is usually linked from: ',
      el('a', { href: a.documentation_url, target: '_blank', rel: 'noopener' },
        a.documentation_url),
      '. Paste the specification URL above, or upload the file.'));
  }
}

/** Describe by hand, starting from what the queue knows about a catalog entry.
 *
 *  The server says what the form starts from — `/api/store/<key>/build` — so
 *  the id it proposes is one the corpus does not have yet, and the
 *  authentication it fills in carries its basis. */
async function showManualApiFor(a) {
  let build;
  try {
    build = await api(`/api/store/${encodeURIComponent(a.key)}/build`);
  } catch (e) {
    if (!e.unauthorized) toast(e.message, { sticky: true });
    return;
  }
  showManualApi(build);
}

async function libraryAction(a, action, prompt_for = null) {
  let note = null;
  if (prompt_for) {
    note = prompt(prompt_for);
    if (note === null) return;
  }
  const id = a.api_id || a.id;
  try {
    await post(`/api/library/${id}/${action}`, note ? { note } : {});
    await showApis();
    toast(`${id}: ${action} recorded.`);
  } catch (e) {
    toast(e.message, { sticky: true });
  }
}

const TIERS = [['A', 'A · public, low friction'], ['B', 'B · public, credentials required'],
  ['C', 'C · customer / consulting'], ['simulated', 'simulated · our own provider']];

const AUTH_MODES = [['none', 'None'], ['bearer', 'Bearer token'],
  ['api_key_header', 'API key · header'], ['api_key_query', 'API key · query']];

/** Edit what an API *is*, which is not the same screen as what it offers.
 *
 *  "Edit" used to open the endpoint explorer, and that answers a different
 *  question from the one somebody asks when they click it: the endpoints are
 *  the API's request surface, mostly written by an importer, and what a person
 *  wants to change by hand is the configuration around them — where it lives,
 *  what it may contact, what it costs, how it authenticates.
 *
 *  Nothing an importer owns is on this form. Sources, collections and coverage
 *  are not shown and not sent, so saving cannot quietly delete the provenance of
 *  a document somebody fetched.
 */
async function showApiSettings(apiId) {
  const a = await api(`/api/apis/${apiId}`);
  $('#welcome').hidden = true;
  $('#endpoint-pane').hidden = true;
  const ws = $('#workspace');
  ws.hidden = false;

  const f = {};
  const input = (id, value, placeholder = '') => {
    f[id] = el('input', { type: 'text', id: `ae-${id}`, value: value ?? '', placeholder });
    return f[id];
  };
  const row = (id, label, node, note = null) => [
    el('label', { for: `ae-${id}` }, label),
    el('div', {}, node, note ? el('div', { class: 'field-note dim' }, note) : null),
  ];

  const auth = { ...(a.auth.authentication || {}), ...(a.auth_placement || {}) };
  const mode = el('select', { id: 'ae-auth-mode' },
    ...AUTH_MODES.map(([v, label]) => el('option', {
      value: v, selected: (auth.mode || 'none') === v ? '' : null,
    }, label)));
  const tier = el('select', { id: 'ae-tier' },
    ...TIERS.map(([v, label]) => el('option', {
      value: v, selected: a.tier === v ? '' : null,
    }, label)));
  const required = el('input', {
    type: 'checkbox', id: 'ae-auth-required', checked: auth.required ? '' : null,
  });

  const save = async () => {
    const v = (k) => (f[k] ? f[k].value.trim() : '');
    try {
      await api(`/api/apis/${apiId}`, {
        method: 'PUT',
        headers: { 'content-type': 'application/json' },
        body: JSON.stringify({
          name: v('name'),
          provider: v('provider'),
          base_url: v('base_url'),
          documentation_url: v('documentation_url'),
          allowed_hosts: v('hosts').split(',').map((h) => h.trim()).filter(Boolean),
          tier: tier.value,
          notes: v('notes'),
          auth: {
            mode: mode.value,
            secret_ref: v('secret_ref'),
            header_name: v('header_name'),
            query_param: v('query_param'),
            required: required.checked,
          },
          budget: {
            max_requests: Number(v('max_requests')) || 1,
            min_interval_seconds: Number(v('interval')) || 0,
          },
        }),
      });
      await showApis('mine');
      toast(`${apiId} updated. Its endpoints are untouched.`);
    } catch (e) {
      toast(e.message, { sticky: true });
    }
  };

  ws.replaceChildren(el('div', { class: 'workspace' },
    el('div', { class: 'ws-head' },
      el('div', { class: 'ws-title' }, `Edit ${a.id}`),
      el('div', { class: 'ws-sub' },
        'the API\'s own configuration · its endpoints are a different screen')),
    el('div', { class: 'banner info' },
      el('b', {}, 'This edits what the API is, not what it offers'),
      `Its ${a.endpoint_count} endpoint definition(s) are not touched, and neither `
      + 'is anything an importer wrote — sources, collections, coverage. The file '
      + 'is validated by the corpus loader before it is kept: if the result would '
      + 'not load, the edit is refused and the old file stays.'),
    el('div', { class: 'grid', style: 'margin-top:16px' },
      ...row('name', 'Name', input('name', a.name)),
      ...row('provider', 'Provider', input('provider', a.provider)),
      ...row('base_url', 'Base URL', input('base_url', a.base_url)),
      ...row('documentation_url', 'Documentation URL',
        input('documentation_url', a.documentation_url)),
      ...row('hosts', 'Allowed hosts',
        input('hosts', (a.allowed_hosts || []).join(', ')),
        'Comma separated. The only hosts a request may ever be sent to; anything '
        + 'else fails closed. Emptying this is refused.'),
      ...row('tier', 'Tier', tier),
      ...row('auth-mode', 'Authentication', mode,
        'What the provider demands. Changing it does not change what a saved '
        + 'request sends — a credential still has to be chosen.'),
      ...row('secret_ref', 'Credential reference',
        input('secret_ref', a.auth.credential ? a.auth.credential.secret_ref : '',
          'ocm/api-key · aws:prod/lab/ocm#api_key'),
        'A reference, never a value. Setting one clears any env_var: two '
        + 'references would be two answers to where the credential comes from.'),
      ...row('header_name', 'Header name', input('header_name', auth.header_name)),
      ...row('query_param', 'Query parameter', input('query_param', auth.query_param)),
      ...row('auth-required', 'Credential required',
        el('label', { class: 'approve' }, required,
          ' the API cannot be called without one'),
        'Off means Forge API proceeds unauthenticated rather than failing — '
        + 'GitHub at 60 requests an hour is the motivating case.'),
      ...row('max_requests', 'Request budget',
        input('max_requests', String(a.budget.max_requests)),
        'The run aborts at this many rather than throttling.'),
      ...row('interval', 'Min seconds between requests',
        input('interval', String(a.budget.min_interval_seconds))),
      ...row('notes', 'Notes', input('notes', a.notes))),
    learnPanel(['authentication', 'credentials', 'hosts', 'budget'],
      { title: 'What do these settings decide?' }),
    el('div', { class: 'actions' },
      el('button', { class: 'btn primary', onclick: save }, 'Save configuration'),
      el('button', { class: 'btn ghost', onclick: () => showApis('mine') }, 'Cancel'),
      el('button', {
        class: 'btn ghost', onclick: () => selectApi(apiId),
      }, 'Open its endpoints →'))));
}

/** Everything known about one API, without leaving the library.
 *
 *  Info rather than Open: opening an API switches the whole screen into the
 *  endpoint explorer, which is the right move when you are about to work on it
 *  and far too much when you are deciding whether it is the one you meant. */
async function showApiInfo(apiId) {
  const a = await api(`/api/apis/${apiId}`);
  const entry = a.library || {};
  const ws = $('#workspace');
  ws.hidden = false;
  ws.replaceChildren(el('div', { class: 'workspace' },
    el('div', { class: 'ws-head' },
      el('div', { class: 'ws-title' }, a.name),
      el('div', { class: 'ws-sub' }, `${a.id} · ${a.provider} · tier ${a.tier}`)),
    el('div', { class: 'split' },
      el('div', { class: 'card' },
        el('h4', {}, 'Configuration'),
        el('dl', { class: 'kv' },
          el('dt', {}, 'base URL'), el('dd', {}, a.base_url),
          el('dt', {}, 'documentation'),
          el('dd', {}, a.documentation_url || el('span', { class: 'unknown-val' }, 'unknown')),
          el('dt', {}, 'allowed hosts'), el('dd', {}, (a.allowed_hosts || []).join(', ')),
          el('dt', {}, 'methods'), el('dd', {}, (a.allowed_methods || []).join(' ')),
          el('dt', {}, 'budget'),
          el('dd', {}, `${a.budget.max_requests} requests · `
            + `${a.budget.min_interval_seconds}s apart`),
          el('dt', {}, 'environment'), el('dd', {}, a.environment),
          el('dt', {}, 'curation'), el('dd', {}, a.role))),
      el('div', { class: 'card' },
        el('h4', {}, 'Surface'),
        el('dl', { class: 'kv' },
          el('dt', {}, 'endpoints'), el('dd', {}, String(a.endpoint_count)),
          el('dt', {}, 'runnable'), el('dd', {}, String(a.runnable_count)),
          el('dt', {}, 'runs'), el('dd', {}, String(a.run_count)),
          el('dt', {}, 'protocol'), el('dd', {}, shapeCell(a.shape.protocols)),
          el('dt', {}, 'pagination'), el('dd', {}, shapeCell(a.shape.pagination)),
          el('dt', {}, 'response'), el('dd', {}, shapeCell(a.shape.response_formats)),
          el('dt', {}, 'specifications'),
          el('dd', {}, String(a.specifications.length))))),
    el('div', { class: 'card' },
      el('h4', {}, 'Library standing'),
      el('dl', { class: 'kv' },
        el('dt', {}, 'state'), el('dd', {}, libraryCell(a)),
        el('dt', {}, 'owner'),
        el('dd', {}, entry.owner || el('span', { class: 'unknown-val' },
          'the workspace — it predates accounts')),
        el('dt', {}, 'submitted by'),
        el('dd', {}, entry.submitted_by || el('span', { class: 'dim' }, '-')),
        el('dt', {}, 'reviewed by'),
        el('dd', {}, entry.reviewed_by || el('span', { class: 'dim' }, '-')),
        el('dt', {}, 'note'),
        el('dd', {}, entry.review_note || el('span', { class: 'dim' }, '-')))),
    a.notes ? el('p', { class: 'muted' }, a.notes) : null,
    el('div', { class: 'actions' },
      el('button', { class: 'btn primary', onclick: () => selectApi(a.id) },
        'Open its endpoints →'),
      el('button', { class: 'btn ghost', onclick: () => showApiSettings(a.id) }, 'Edit'),
      el('button', { class: 'btn ghost', onclick: () => showApis() }, 'Back to the library'))));
}

async function deleteApi(a) {
  if (!confirm(`Delete "${a.name}" (${a.id})?\n\n`
    + `Its ${a.endpoint_count} endpoint definition(s) and its corpus entry are `
    + `removed.\n\nIts ${a.run_count} recorded run(s) stay: a run is what happened, `
    + `not what we say about the API.\n\nProjects that reference it will show it as `
    + 'missing.')) return;
  try {
    const result = await api(`/api/apis/${a.id}`, { method: 'DELETE' });
    await showApis();
    toast(result.detail);
  } catch (e) {
    toast(e.message, { sticky: true });
  }
}

/** How an API answers, in one cell, without pretending it answers one way.
 *
 *  An API is routinely more than one shape — Elexon serves JSON, XML and CSV
 *  from the same operations, and a provider with two SOAP operations and six
 *  REST ones is a fact a single label would hide. So the most common value
 *  leads and the rest are counted beside it, with the full breakdown on hover.
 *
 *  `unknown` is rendered as unknown here as everywhere: an endpoint whose
 *  definition declares no pagination style is not an endpoint without
 *  pagination. */
function shapeCell(list) {
  if (!list || !list.length) return el('span', { class: 'unknown-val' }, 'unknown');
  const [first, ...rest] = list;
  const all = list.map((e) => `${e.name} ${e.count}`).join('\n');
  const tone = first.name === 'unknown' ? 'unknown-val' : '';
  return el('span', { title: all },
    el('span', { class: tone }, first.name),
    rest.length
      ? el('span', { class: 'dim' }, ` +${rest.length}`)
      : null);
}

/** The type of authentication the API declares, which is not its state.
 *
 *  Two different facts, kept in two columns for the reason `lab.runtime.secrets`
 *  states at length: *authentication configured* is a property of the API and
 *  does not change when a vault goes down; *credential available* is a property
 *  of this machine right now. One column showing "ok" would merge them. */
const authType = (a) => (a.auth.authentication.configured
  ? (a.auth.authentication.mode || 'unknown')
  : 'none');

/** What the team has said about an API, if anything. */
const LIBRARY_STATE = {
  personal: { label: 'personal', tone: 'dim' },
  submitted: { label: 'submitted', tone: 'warn' },
  published: { label: 'in the Store', tone: 'ok' },
  rejected: { label: 'declined', tone: 'bad' },
};

/** Every API in a library, with what calling one actually involves.
 *
 *  `menu` builds the row's actions, because the same table is the personal
 *  library, the Store and the review queue — and what you can do to a row is the
 *  only thing that differs between those three. */
function apiTable(apis, { menu = null, showLibrary = false } = {}) {
  return el('table', { class: 'rows' },
    el('thead', {}, el('tr', {},
      el('th', { class: 'w-name' }, 'api'), el('th', { class: 'n' }, 'endpoints'),
      el('th', {}, 'protocol'), el('th', {}, 'authentication'),
      el('th', {}, 'credential'), el('th', {}, 'pagination'),
      el('th', {}, 'response'), el('th', { class: 'n' }, 'runs'),
      showLibrary ? el('th', {}, 'library') : null,
      el('th', { class: 'w-menu' }, ''))),
    el('tbody', {}, apis.map((a) => (a.error
      ? el('tr', {},
        el('td', { class: 'mono' }, a.id),
        el('td', { colspan: showLibrary ? '8' : '7' },
          el('span', { class: 'cred-missing' }, `invalid: ${a.error}`)),
        el('td', {}, menu ? rowMenu(menu(a), { vertical: true }) : null))
      : el('tr', { class: 'clickable', onclick: () => selectApi(a.id) },
        el('td', { class: 'w-name' },
          el('div', { class: 'index-name mono' }, a.id),
          el('div', { class: 'index-desc plain' }, a.name),
          a.specifications.length > 1
            ? el('div', { class: 'field-note' }, `${a.specifications.length} specifications`)
            : null),
        el('td', { class: 'n mono' }, a.endpoint_count
          ? String(a.endpoint_count)
          : el('span', { class: 'unknown-val', title: 'not imported yet' }, '-')),
        el('td', { class: 'mono' }, shapeCell(a.shape.protocols)),
        el('td', { class: 'mono' }, authType(a),
          a.auth.authentication.required === false && a.auth.authentication.configured
            ? el('div', { class: 'field-note' }, 'optional')
            : null),
        el('td', {}, credentialPill({
          status: a.auth.authentication.configured
            ? (a.auth.credential || {}).status : 'not_required',
          ref: a.auth.authentication.configured ? credRef(a.auth) : null,
        })),
        el('td', { class: 'mono' }, shapeCell(a.shape.pagination)),
        el('td', { class: 'mono' }, shapeCell(a.shape.response_formats)),
        el('td', { class: 'n mono' }, count(a.run_count)),
        showLibrary
          ? el('td', {}, libraryCell(a))
          : null,
        el('td', { class: 'w-menu' },
          menu ? rowMenu(menu(a), { vertical: true }) : null))))));
}

function libraryCell(a) {
  const entry = a.library || { state: 'personal' };
  const shape = LIBRARY_STATE[entry.state] || LIBRARY_STATE.personal;
  return el('span', {},
    el('span', { class: shape.tone === 'dim' ? 'dim' : `pill ${shape.tone}` },
      shape.label),
    entry.owner ? el('div', { class: 'field-note' }, `owner ${entry.owner}`) : null,
    entry.review_note
      ? el('div', { class: 'field-note' }, entry.review_note) : null);
}

/** Every credential reference the workspace declares, and whether it resolves.
 *
 *  An inventory, not a store. The one write on this screen adds a *reference*:
 *  a name for where a credential lives, which is the only form of one anything
 *  here may hold. There is no field on that form a value could go in, and the
 *  route behind it refuses a request that invents one — a 200 for
 *  `{"value": …}` would leave somebody believing Forge API now keeps their
 *  password.
 *
 *  What it answers is the question an operator actually has — which of the
 *  credentials this workspace needs can this machine reach — which is a
 *  property of the machine and changes without the corpus changing at all.
 */
/* ── the platform console ──────────────────────────────────────
 *
 * Metadata about customers, and never a customer's data. That is not a
 * restraint this screen exercises — it is a boundary it could not cross if it
 * tried: the two endpoints behind it read platform tables only, and a console
 * deployment connects to PostgreSQL as a role with no privilege at all on
 * anything workspace-scoped.
 *
 * So the honest thing for this page to do is say so. Somebody looking at a list
 * of customers should know, without asking, that clicking a customer will not
 * open their APIs — because the way in is a grant that expires and says why,
 * and it is the same way in for everybody including whoever built this.
 */

function paymentsCard(data) {
  const box = el('div', {});
  const result = el('div', {});
  const rows = data.payments || [];
  const markPaid = async (p) => {
    result.replaceChildren();
    try {
      const r = await post(`/api/platform/payments/${p.id}/mark-paid`, {});
      S.consoleNotice = el('div', { class: 'banner ok' },
        el('b', {}, `${r.organisation_slug} provisioned — workspace ${r.workspace}, `
          + `${r.seat_limit} seat(s). The owner's token, shown once:`),
        el('div', { class: 'mono', style: 'word-break:break-all;margin:6px 0' },
          r.owner_invitation.token),
        el('div', { class: 'field-note' },
          `${r.owner_invitation.email} accepts at `,
          el('code', {}, `${location.origin}${r.owner_invitation.accept_path}`),
          ` · expires ${day(r.owner_invitation.expires_at)}. You are not a member of it.`));
      showConsole();
    } catch (e) {
      result.replaceChildren(el('div', { class: 'banner warn' },
        el('b', {}, 'Not marked paid'), String(e.message)));
    }
  };
  const create = async () => {
    result.replaceChildren();
    try {
      await post('/api/platform/payments', {
        slug: $('#pay-slug').value.trim(), owner: $('#pay-owner').value.trim(),
        seats: Number($('#pay-seats').value) || 3,
        amount_cents: Number($('#pay-cents').value) || 0,
      });
      const fresh = await api('/api/platform/payments');
      box.replaceChildren(paymentsCard(fresh));
    } catch (e) {
      result.replaceChildren(el('div', { class: 'banner warn' },
        el('b', {}, 'Not recorded'), String(e.message)));
    }
  };
  // `el` drops a null child; the native `append` would write the word.
  box.append(el('div', {},
    data.error ? el('div', { class: 'banner warn' }, data.error) : null,
    rows.length
      ? el('table', { class: 'rows' },
        el('thead', {}, el('tr', {},
          el('th', {}, 'organisation'), el('th', {}, 'owner'), el('th', { class: 'num' }, 'cents'),
          el('th', { class: 'num' }, 'seats'), el('th', {}, 'status'), el('th', {}, ''))),
        el('tbody', {}, rows.map((p) => el('tr', {},
          el('td', { class: 'mono' }, p.organisation_slug),
          el('td', { class: 'mono dim' }, p.owner_email),
          el('td', { class: 'num' }, String(p.amount_cents)),
          el('td', { class: 'num' }, String(p.seat_limit)),
          el('td', {}, el('span', { class: `status ${p.status === 'paid' ? 'ok' : 'warn'}` },
            p.status)),
          el('td', {}, p.status === 'pending'
            ? el('button', { class: 'btn', onclick: () => markPaid(p) }, 'Mark paid')
            : el('span', { class: 'dim' }, day(p.paid_at)))))))
      : el('p', { class: 'muted' }, 'No payment recorded.'),
    el('h4', {}, 'Record a payment'),
    el('div', { class: 'grid' },
      el('label', { for: 'pay-slug' }, 'Organisation'),
      el('div', {}, el('input', { type: 'text', id: 'pay-slug', placeholder: 'acme' })),
      el('label', { for: 'pay-owner' }, 'Owner email'),
      el('div', {}, el('input', { type: 'email', id: 'pay-owner', placeholder: 'ada@acme.com' })),
      el('label', { for: 'pay-seats' }, 'Seats'),
      el('div', {}, el('input', { type: 'number', id: 'pay-seats', value: '3', min: '1' }),
        el('div', { class: 'field-note' }, 'Owner included. The trial plan is an owner and two more.')),
      el('label', { for: 'pay-cents' }, 'Amount (cents)'),
      el('div', {}, el('input', { type: 'number', id: 'pay-cents', value: '50', min: '0' }))),
    el('div', { class: 'actions' },
      el('button', { class: 'btn primary', onclick: create }, 'Record as pending')),
    data.keep || result));
  return box;
}

async function showConsole() {
  leaveForArea('console', '#/console');

  const ws = $('#workspace');
  ws.hidden = false;
  ws.replaceChildren(el('div', { class: 'workspace' },
    el('p', { class: 'muted' }, el('span', { class: 'spinner' }), ' Reading the estate…')));

  let estate; let access; let payments = { payments: [] };
  try {
    [estate, access] = await Promise.all([
      api('/api/platform/organisations'),
      api('/api/platform/access'),
    ]);
    try { payments = await api('/api/platform/payments'); } catch (e) { payments = { payments: [], error: e.message }; }
  } catch (e) {
    ws.replaceChildren(el('div', { class: 'workspace' },
      el('div', { class: 'banner blocked' },
        el('b', {}, 'Could not read the estate'), e.message)));
    return;
  }

  const organisations = estate.organisations || [];
  const grants = access.grants || [];

  const customerRow = (o) => el('tr', {},
    el('td', {}, el('b', {}, o.name || o.slug),
      el('div', { class: 'muted small' }, o.slug)),
    el('td', { class: 'num' }, String(o.workspaces)),
    el('td', { class: 'num' }, String(o.members)),
    el('td', { class: 'muted small' }, (o.created_at || '').slice(0, 10)));

  const grantRow = (g) => el('tr', { class: g.live ? '' : 'dim' },
    el('td', {}, g.email || '—'),
    el('td', {}, el('code', {}, g.workspace || '—')),
    el('td', {}, el('span', { class: `status ${g.live ? 'ok' : 'none'}` },
      g.live ? 'live' : 'ended')),
    el('td', { class: 'muted small' }, (g.expires_at || '').slice(0, 10)),
    el('td', {}, g.reason || ''));

  ws.replaceChildren(el('div', { class: 'workspace' },
    el('div', { class: 'page-head' },
      el('div', { class: 'page-head-text' },
        el('h1', {}, 'Console'),
        el('p', { class: 'page-sub' },
          'Which customers exist, and who has been let into them. This screen '
          + 'reads metadata about customers and never a customer\'s data — not '
          + 'by restraint, but because the database role behind it has no '
          + 'privilege on anything inside a workspace.'))),

    el('div', { class: 'inventory' },
      el('span', { class: `status ${organisations.length ? 'ok' : 'none'}` },
        `${organisations.length} customer${organisations.length === 1 ? '' : 's'}`),
      el('span', { class: `status ${access.live ? 'warn' : 'none'}` },
        `${access.live} live access grant${access.live === 1 ? '' : 's'}`)),

    el('h2', { class: 'section' }, 'Customers'),
    organisations.length
      ? el('table', { class: 'rows' },
        el('thead', {}, el('tr', {},
          el('th', {}, 'Organisation'), el('th', { class: 'num' }, 'Workspaces'),
          el('th', { class: 'num' }, 'Members'), el('th', {}, 'Since'))),
        el('tbody', {}, ...organisations.map(customerRow)))
      : el('p', { class: 'muted' },
        'None yet. `bench db tenant create <slug> --owner <email>` provisions one.'),

    S.consoleNotice ? (() => { const n = S.consoleNotice; S.consoleNotice = null; return n; })() : null,
    el('h2', { class: 'section' }, 'Payments'),
    el('p', { class: 'page-sub' },
      'What somebody paid for, and the provisioning it triggers. Until there is a '
      + 'public host for a provider\'s webhook, “mark paid” does by hand what the '
      + 'webhook will: the same provisioning as a tenant made from the shell, with '
      + 'the seats the plan bought.'),
    paymentsCard(payments),

    el('h2', { class: 'section' }, 'Access into customers'),
    el('p', { class: 'page-sub' },
      'Every time somebody from the platform was let into a customer workspace, '
      + 'until when, and why. This list is the thing worth reviewing — a grant '
      + 'nobody had to justify is a grant nobody will.'),
    grants.length
      ? el('table', { class: 'rows' },
        el('thead', {}, el('tr', {},
          el('th', {}, 'Who'), el('th', {}, 'Workspace'), el('th', {}, 'State'),
          el('th', {}, 'Until'), el('th', {}, 'Why'))),
        el('tbody', {}, ...grants.map(grantRow)))
      : el('p', { class: 'muted' },
        'Nobody has been let into a customer workspace.'),

    el('div', { class: 'banner' },
      el('b', {}, 'Reading a customer\'s data is not something this screen does.'),
      'It goes through `bench db staff-grant`, which expires and records a '
      + 'reason — for everybody, including whoever runs the platform. A console '
      + 'that could open any tenant would make that grant decoration.')));
}

async function showSecrets() {
  leaveForArea('workspace-secrets', '#/secrets');

  const ws = $('#workspace');
  ws.hidden = false;
  ws.replaceChildren(el('div', { class: 'workspace' },
    el('p', { class: 'muted' }, el('span', { class: 'spinner' }), ' Checking…')));

  let data;
  try {
    data = await api('/api/secrets');
  } catch (e) {
    ws.replaceChildren(el('div', { class: 'workspace' },
      el('div', { class: 'banner blocked' },
        el('b', {}, 'Could not list secrets'), e.message)));
    return;
  }

  S.secretsData = data;
  const declaredById = new Map(data.declared.map((d) => [d.ref, d]));

  // The counts somebody came for, before the prose that explains them.
  const tally = { available: 0, absent: 0, unresolved: 0 };
  for (const item of data.secrets) {
    if (item.status === 'available') tally.available += 1;
    else if (item.status === 'absent') tally.absent += 1;
    else tally.unresolved += 1;
  }

  ws.replaceChildren(el('div', { class: 'workspace' },
    el('div', { class: 'page-head' },
      el('div', { class: 'page-head-text' },
        el('h1', {}, 'Secrets'),
        el('p', { class: 'page-sub' },
          'Every credential this workspace names, and whether this machine can '
          + 'reach it. Nothing here holds a value and nothing here accepts one.')),
      el('div', { class: 'page-actions' },
        el('button', {
          class: 'btn primary', ...gate('manage_secrets'),
          onclick: () => showDeclareSecret(),
        }, 'Add secret'))),

    el('div', { class: 'inventory credentials' },
      el('span', {
        class: `status ${tally.available ? 'ok' : 'none'}`,
      }, `${tally.available} available`),
      el('span', {
        class: `status ${tally.absent ? 'warn' : 'none'}`,
      }, `${tally.absent} absent`),
      el('span', {
        class: `status ${tally.unresolved ? 'unknown' : 'none'}`,
      }, `${tally.unresolved} unresolved`)),

    /* The distinction is the most important sentence on this screen and it is
       also the one somebody needs exactly once. Disclosed rather than banner-ed
       above every visit. */
    el('details', { class: 'more' },
      el('summary', {}, 'Why absent and unresolved are different answers'),
      el('p', { class: 'field-note dim' },
        '“The store answered and there is nothing there” sends you to add a '
        + 'secret. “We could not ask” sends you to fix a credential, a network '
        + 'or a missing SDK. Reporting the second as the first is how somebody '
        + 'ends up populating a vault entry that already existed.'),
      el('p', { class: 'field-note dim' },
        'A reference is committed, shown and logged; the value is fetched at '
        + 'request time, behind the redactor, and never enters this process’s '
        + 'memory except to be sent.')),

    el('details', { class: 'more' },
      el('summary', {}, `Stores this build can reach (${data.providers.length})`),
      el('p', { class: 'field-note dim' },
        'A reference is ‘provider:path’. With no prefix it is an environment '
        + 'variable, which is what most of the corpus uses. Browse asks a store '
        + 'what it holds — names and timestamps, through each product’s own '
        + 'list API — so a reference can be picked rather than typed from memory.'),
    el('table', { class: 'rows' },
      el('thead', {}, el('tr', {},
        el('th', {}, 'store'), el('th', {}, 'a reference looks like'),
        el('th', {}, 'needs'), el('th', {}, ''))),
      el('tbody', {}, data.providers.map((p) => el('tr', {},
        el('td', { class: 'mono' }, p.id,
          p.never_resolves
            ? el('div', { class: 'field-note unknown-val' }, 'existence only')
            : null),
        el('td', { class: 'mono dim' }, p.example),
        el('td', { class: 'dim' },
          p.package || 'nothing — the process environment',
          p.detail ? el('div', { class: 'field-note' }, p.detail) : null,
          p.never_resolves
            ? el('div', { class: 'field-note unknown-val' }, p.never_resolves)
            : null),
        el('td', {}, p.browsable
          ? el('button', {
            class: 'btn ghost',
            onclick: () => browseStore(p),
          }, 'browse')
          : null))))),
      el('div', { id: 'secret-browse' })),

    // Typed passwords (Proposal 0018 §3.4). The key is a reference like every
    // other row on this screen; what differs is that without it there is
    // nothing to type into, which is how a workspace refuses typed passwords.
    data.held
      ? el('details', { class: 'more' },
        el('summary', {}, `Typed passwords (${data.held.count} held)`),
        el('p', { class: 'field-note dim' },
          'A password typed on a connection form is sealed with a key and held by '
          + 'Forge API in a row that goes with the connection. The key is a secret '
          + 'like every other: reached by reference, never held, and never in the '
          + 'database — a backup carries ciphertext and no key.'),
        el('div', { class: 'detail-grid' },
          el('div', { class: 'detail-label' }, 'Key'),
          el('div', { class: 'detail-value mono' }, data.held.key_ref),
          el('div', { class: 'detail-label' }, 'Resolves'),
          el('div', { class: 'detail-value' },
            credentialPill({ ...data.held.key, ref: null }),
            el('div', { class: 'field-note' }, data.held.key.detail))),
        el('p', { class: 'field-note dim' },
          `${data.held.variable} names where the key lives, as a reference — a `
          + 'vault entry in production. Without a reachable key, typing a password '
          + 'is refused and a reference is the only path, which is how a workspace '
          + 'that must not hold passwords says so.'))
      : null,

    // Declared before "in use", because this is the half a person owns. The
    // other table is a consequence of what the corpus and the connections name.
    el('h3', {}, `Declared (${data.declared.length})`),
    el('p', { class: 'muted' },
      'References written down here, whether or not anything uses one yet. '
      + 'Declaring is how you record a decision — “the Yardi password is this '
      + 'reference” — before the API that will use it exists. It creates '
      + 'nothing in any store and grants nothing at runtime.'),
    data.declared.length
      ? el('table', { class: 'rows' },
        el('thead', {}, el('tr', {},
          el('th', {}, 'name'), el('th', {}, 'reference'), el('th', {}, 'store'),
          el('th', {}, 'state'), el('th', {}, 'declared'), el('th', {}, ''))),
        el('tbody', {}, data.declared.map((d) => {
          const state = data.secrets.find((s) => s.ref === d.ref);
          return el('tr', {},
            el('td', {},
              el('div', { class: 'index-name' }, d.name),
              d.description ? el('div', { class: 'index-desc plain' }, d.description) : null,
              (d.tags || []).length
                ? el('div', { class: 'tags' },
                  ...d.tags.map((t) => el('span', { class: 'tag' }, t)))
                : null),
            el('td', { class: 'mono' }, d.ref),
            el('td', { class: 'mono dim' }, d.provider),
            el('td', {}, state ? credentialPill({ ...state, ref: null })
              : el('span', { class: 'unknown-val' }, 'unknown')),
            el('td', { class: 'mono dim', title: d.created_at }, day(d.created_at)),
            el('td', {}, el('button', {
              class: 'btn ghost',
              onclick: async () => {
                if (!confirm(`Remove the declaration "${d.name}"?\n\n`
                  + 'This deletes the note, not the credential. Whatever lives at '
                  + `${d.ref} is untouched, and anything that names that reference `
                  + 'goes on resolving it exactly as before.')) return;
                await api(`/api/secrets/${d.id}`, { method: 'DELETE' });
                showSecrets();
              },
            }, 'remove')));
        })))
      : el('p', { class: 'muted' },
        'None yet. Add one to record a credential this workspace will need.'),

    el('h3', {}, `In use (${data.secrets.length})`),
    data.secrets.length
      ? el('table', { class: 'rows' },
        el('thead', {}, el('tr', {},
          el('th', {}, 'reference'), el('th', {}, 'provider'),
          el('th', {}, 'state'), el('th', {}, 'used by'))),
        el('tbody', {}, data.secrets.map((s) => el('tr', {},
          el('td', { class: 'mono' }, s.ref,
            declaredById.has(s.ref)
              ? el('div', { class: 'field-note' }, declaredById.get(s.ref).name)
              : null),
          el('td', { class: 'mono dim' }, s.provider || '—'),
          el('td', {},
            credentialPill(s),
            s.redaction_risk
              ? el('div', { class: 'field-note cred-missing' },
                'too short for the redactor to mask — it would be written into '
                + 'evidence verbatim')
              : null,
            s.detail ? el('div', { class: 'field-note' }, s.detail) : null),
          el('td', { class: 'dim' },
            ...s.used_by.map((u) => el('div', {}, `${u.kind} · ${u.name}`)))))))
      : el('p', { class: 'muted' },
        'No credential references yet. They appear here as soon as an API, a '
        + 'target or a connection names one.'),

    ...(data.errors || []).map((e) => el('div', { class: 'banner warn' },
      el('b', {}, 'A declared secret file could not be read'), e))));
}

/** Ask a store what it holds, and let a row become a declaration.
 *
 *  The point of this panel is that the operator leaves it holding a *reference*.
 *  Getting a vault path exactly right from memory is how somebody ends up with
 *  `prod/lab/yardi#pass` reported as absent beside the `#password` that was
 *  there all along — and then creates a second secret to fix it.
 *
 *  A failure is always a sentence, never an empty list: "the vault is
 *  unreachable" and "the vault is empty" are the same distinction `absent` and
 *  `unresolved` draw for a single reference, one level up. */
async function browseStore(provider) {
  const panel = $('#secret-browse');
  const scope = el('input', {
    type: 'text', id: 'browse-scope', value: S.browseScope || '',
    placeholder: provider.scope_example || '',
  });

  const run = async () => {
    S.browseScope = scope.value.trim();
    body.replaceChildren(el('p', { class: 'muted' },
      el('span', { class: 'spinner' }), ` Asking ${provider.label}…`));
    let data;
    try {
      data = await api(`/api/secrets/browse?provider=${encodeURIComponent(provider.id)}`
        + `&scope=${encodeURIComponent(S.browseScope)}`);
    } catch (e) {
      body.replaceChildren(el('div', { class: 'banner warn' },
        el('b', {}, 'Nothing was read'), e.message,
        el('div', { class: 'field-note' },
          'Nothing is known about what is there. This is not “the store is '
          + 'empty”.')));
      return;
    }
    body.replaceChildren(
      el('p', { class: 'muted' },
        `${data.entries.length} secret${data.entries.length === 1 ? '' : 's'}`
        + `${data.truncated ? ` (the first ${data.limit}; narrow the scope)` : ''}`
        + '. Names and timestamps only — no value was fetched.'),
      ...(data.warnings || []).map((w) => el('div', { class: 'banner warn' },
        el('b', {}, 'This store cannot hand over a value'), w)),
      data.entries.length
        ? el('table', { class: 'rows' },
          el('thead', {}, el('tr', {},
            el('th', {}, 'name'), el('th', {}, 'reference'),
            el('th', {}, 'updated'), el('th', {}, ''))),
          el('tbody', {}, data.entries.map((e) => el('tr', {},
            el('td', {}, e.name,
              e.detail ? el('div', { class: 'field-note' }, e.detail) : null),
            el('td', { class: 'mono dim' }, e.ref),
            el('td', { class: 'mono dim', title: e.updated_at || '' },
              e.updated_at ? day(e.updated_at) : el('span', { class: 'dim' }, '—')),
            el('td', {}, el('button', {
              class: 'btn ghost',
              onclick: () => showDeclareSecret({ ref: e.ref, name: e.name }),
            }, 'declare'))))))
        : el('p', { class: 'muted' },
          `${provider.label} answered, and there is nothing at this scope.`));
  };
  scope.addEventListener('keydown', (ev) => { if (ev.key === 'Enter') run(); });

  const body = el('div', {});
  panel.replaceChildren(el('div', { class: 'card' },
    el('h4', {}, `Browse ${provider.label}`),
    el('p', { class: 'muted' },
      `Through ${provider.package || 'the process environment'}, with whatever `
      + 'credentials this machine already has. Forge API sends nothing of '
      + 'its own and fetches no value.'),
    provider.scope_label
      ? el('div', { class: 'grid' },
        el('label', { for: 'browse-scope' }, provider.scope_label,
          provider.scope_required ? el('span', { class: 'req' }, ' *') : null),
        el('div', {}, scope,
          el('div', { class: 'field-note' }, provider.scope_required
            ? 'Required: this store has no ambient default, so asking without one '
              + 'would be guessing which store to read.'
            : 'Optional. Narrows what comes back.')))
      : null,
    el('div', { class: 'actions' },
      el('button', { class: 'btn primary', onclick: run }, 'Browse'),
      el('button', {
        class: 'btn ghost',
        onclick: () => panel.replaceChildren(),
      }, 'Close')),
    body));
  panel.scrollIntoView({ block: 'nearest' });
  if (!provider.scope_required || S.browseScope) run();
}

/** Declare a reference. The one write on this screen, and it writes a name.
 *
 *  There is deliberately no value field, and no “test” that fetches one: the
 *  state column already answers whether this machine can reach the reference,
 *  through the same status call every other screen uses. A form that could
 *  accept a secret would be the single place Forge API's central invariant
 *  broke, and it would break it in the most convenient possible way. */
function showDeclareSecret(prefill = {}) {
  S.view = 'workspace-secrets';
  $('#welcome').hidden = true;
  $('#endpoint-pane').hidden = true;
  const ws = $('#workspace');
  ws.hidden = false;

  const name = el('input', {
    type: 'text', id: 'ds-name', value: prefill.name || '',
    placeholder: 'Yardi SOAP password',
  });
  const ref = el('input', {
    type: 'text', id: 'ds-ref', value: prefill.ref || '',
    placeholder: 'aws:prod/lab/yardi#password',
  });
  const description = el('input', {
    type: 'text', id: 'ds-description',
    placeholder: 'One line. What this credential is for.',
  });
  const tags = el('input', { type: 'text', id: 'ds-tags', placeholder: 'yardi, prod' });

  const submit = async () => {
    if (!name.value.trim()) { toast('A declared secret needs a name.'); return; }
    if (!ref.value.trim()) { toast('A declared secret needs a reference.'); return; }
    try {
      await post('/api/secrets', {
        name: name.value.trim(),
        ref: ref.value.trim(),
        description: description.value.trim() || null,
        tags: tags.value.split(',').map((t) => t.trim()).filter(Boolean),
      });
      await showSecrets();
      toast(`Declared "${name.value.trim()}". Its value stays where it lives.`);
    } catch (e) {
      toast(e.message, { sticky: true });
    }
  };
  for (const field of [name, ref, description, tags]) {
    field.addEventListener('keydown', (ev) => { if (ev.key === 'Enter') submit(); });
  }

  const providers = (S.secretsData && S.secretsData.providers) || [];

  ws.replaceChildren(el('div', { class: 'workspace' },
    el('div', { class: 'ws-head' },
      el('div', { class: 'ws-title' }, 'Declare a secret'),
      el('div', { class: 'ws-sub' },
        'A reference to where a credential lives. Never the credential.')),
    el('div', { class: 'banner info' },
      el('b', {}, 'This form cannot accept a value, and that is deliberate'),
      'Put the value in the store with its own tool — aws secretsmanager '
      + 'put-secret-value, az keyvault secret set, gcloud secrets versions add, '
      + 'databricks secrets put, CREATE SECRET, or an export in the shell that '
      + 'starts this process. Forge API then reads whether it is there, and '
      + 'resolves it once, at the transport, behind the redactor.'),
    el('div', { class: 'grid', style: 'margin-top:18px' },
      el('label', { for: 'ds-name' }, 'Name', el('span', { class: 'req' }, ' *')),
      el('div', {}, name),
      el('label', { for: 'ds-ref' }, 'Reference', el('span', { class: 'req' }, ' *')),
      el('div', {}, ref,
        el('div', { class: 'field-note dim' },
          'provider:path. With no prefix it is an environment variable.'),
        providers.length
          ? el('div', { class: 'field-note dim' },
            ...providers.map((p) => el('div', { class: 'mono' }, p.example)))
          : null),
      el('label', { for: 'ds-description' }, 'Description'),
      el('div', {}, description),
      el('label', { for: 'ds-tags' }, 'Tags'),
      el('div', {}, tags,
        el('div', { class: 'field-note dim' },
          'Comma separated. Tags filter lists and nothing else — no tag ever '
          + 'selects a credential.'))),
    learnPanel(['credentials'], { title: 'How credentials work here' }),
    el('div', { class: 'actions' },
      el('button', { class: 'btn primary', onclick: submit }, 'Declare'),
      el('button', { class: 'btn ghost', onclick: () => showSecrets() }, 'Cancel'))));

  (prefill.ref ? name : ref).focus();
}

/** The workspace's destinations, reached without going through a project.
 *
 * Same standing as the profiles screen, and for the same reason: a destination
 * is stored once for the whole workspace and referenced from projects, so there
 * has to be somewhere to see and edit one that no project has adopted yet. What
 * this screen deliberately does NOT do is associate anything — adding a
 * destination to a project stays inside that project, which is where the
 * decision belongs.
 */
/** Kept as an entry point, not as an area.
 *
 *  A destination is a connection with a direction, so a second screen listing
 *  them would be a second door onto rows the first door already shows — and two
 *  lists of one thing drift. Project screens and old links land here and get
 *  Connections, filtered. */
async function showWorkspaceDestinations() {
  return showWorkspaceConnections('destination');
}

async function _retiredWorkspaceDestinations() {
  leaveForArea('workspace-destinations', '#/destinations');

  const data = await api('/api/destinations');
  rememberWarehouses(data);

  const ws = $('#workspace');
  ws.hidden = false;
  ws.replaceChildren(el('div', { class: 'workspace' },
    wsHead('Destinations', 'workspace level · referenced by projects',
      createAction('+ Create Destination', () => showDestinationForm())),
    el('p', { class: 'muted' },
      'Where ingested data is meant to land, described once. A destination is '
      + 'owned by nobody: two projects writing to one warehouse reference the same '
      + 'definition, so neither can hold a version the other does not know about. '
      + 'It names a credential by reference and never holds one. To use one, open a '
      + 'project and add it there.'),
    data.destinations.length
      ? el('table', { class: 'rows' },
        el('thead', {}, el('tr', {},
          el('th', { class: 'w-name' }, 'destination'), el('th', {}, 'type'),
          el('th', {}, 'connection'), el('th', {}, 'credential'),
          el('th', { class: 'w-menu' }, ''))),
        el('tbody', {}, data.destinations.flatMap((d) => [el('tr', {
          class: 'clickable' + (S.openDestination === d.id ? ' sel' : ''),
          onclick: (ev) => {
            // A click inside the row menu is that action, not a row selection.
            if (ev.target.closest('button')) return;
            S.openDestination = S.openDestination === d.id ? null : d.id;
            showWorkspaceDestinations();
          },
        },
          el('td', { class: 'w-name' },
            el('div', { class: 'index-name' }, d.name),
            d.description
              ? el('div', { class: 'index-desc plain' }, d.description) : null,
            d.missing_config.length
              ? el('div', { class: 'field-note cred-missing' },
                `not configured yet: ${d.missing_config.join(', ')}`)
              : null),
          el('td', { class: 'mono' }, d.type),
          // Collapsed by default. Six connection keys per row turned a list of
          // two destinations into forty lines, and the question this table
          // answers — which destinations exist, and can they be reached — needs
          // none of them. The detail is one click away and stays out of the way
          // until somebody is looking at that row.
          el('td', { class: 'mono' }, connectionSummary(d)),
          el('td', {},
            d.auth && d.auth.state === 'ok'
              ? credentialPill(d.auth.credential)
              : el('span', { class: 'unknown-val' },
                (d.auth && d.auth.detail) || 'no credential named')),
          el('td', { class: 'w-menu' }, rowMenu([
            { label: 'Edit', onclick: () => showDestinationForm(d) },
            isWarehouse(d.type)
              ? {
                label: 'Test connection',
                note: d.ready_to_test ? null : 'not configured',
                disabled: !d.ready_to_test,
                onclick: () => testDestination({ ...d, destination_id: d.id }),
              }
              : null,
            {
              label: 'Delete',
              danger: true,
              onclick: async () => {
                if (!confirm(`Delete destination "${d.name}"?\n\n`
                  + 'Projects and syncs in ANY project that reference it '
                  + 'keep the reference and report it as missing — nothing silently '
                  + 'loses its destination.')) return;
                await api(`/api/destinations/${d.id}`, { method: 'DELETE' });
                showWorkspaceDestinations();
              },
            },
          ]))),
          // The detail, only for the row that is open.
          S.openDestination === d.id
            ? el('tr', { class: 'detail-row' },
              el('td', { colspan: '5' },
                el('h4', {}, 'Connection'),
                Object.entries(d.config || {}).length
                  ? el('dl', { class: 'kv' },
                    ...Object.entries(d.config).flatMap(([k, v]) => [
                      el('dt', {}, k), el('dd', {}, v),
                    ]))
                  : el('p', { class: 'muted' }, 'Nothing configured yet.'),
                el('p', { class: 'field-note' },
                  'Connection metadata only. No credential appears here or in '
                  + 'the file behind it — the password is the connection\'s own, '
                  + 'by reference or held sealed.')))
            : null,
        ].filter(Boolean))))
      : el('p', { class: 'muted' }, 'None yet.'),
    el('div', { id: 'destination-test' }),
    ...(data.errors || []).map((e) => el('div', { class: 'banner warn' },
      el('b', {}, 'A destination file could not be read'), e))));
  crumbs();
}

async function loadProjects() {
  navHead();
  clearNav();
  crumbs();
  let data;
  try {
    data = await api('/api/projects');
  } catch (e) {
    // A 401 has already put the portal on screen; anything else is reported in
    // the content area, where the rest of this screen is. Left in place rather
    // than auto-hidden: an empty screen with no explanation reads as "the site
    // is broken".
    if (e.unauthorized) throw e;
    $('#welcome').hidden = true;
    $('#workspace').hidden = false;
    $('#workspace').replaceChildren(el('div', { class: 'workspace' },
      el('div', { class: 'banner blocked' },
        el('b', {}, 'Cannot reach the Forge API backend'), e.message)));
    throw e;
  }
  S.projects = data.projects;

  $('#welcome').hidden = true;
  const ws = $('#workspace');
  ws.hidden = false;
  ws.replaceChildren(el('div', { class: 'workspace' },
    wsHead('Projects', 'your investigations',
      createAction('+ New project', showCreateProject)),
    el('p', { class: 'muted' },
      'A project is your investigation: which APIs it concerns, and the requests '
      + 'you want to keep. It references APIs — nothing about an API is copied '
      + 'into it, so the same API can sit in as many projects as you like '
      + 'without them being able to disagree about what it is.'),
    S.projects.length
      ? projectTable(S.projects)
      : indexEmpty('No projects yet. Create one, then add an API to it.')));
}

/** A date as a date. The time is kept in the tooltip, not in the column.
 *
 *  Two timestamp columns at full ISO precision are 50 characters of noise for a
 *  question — "is this recent?" — that the day answers. The full value is one
 *  hover away for the rare case where the minute matters. */
const day = (iso) => (iso || '').slice(0, 10);

/** Every project, as a table: what it is, what is in it, and when it moved.
 *
 *  A list of names and counts answers "how many projects are there". The
 *  question actually being asked at this screen is "which one is mine", and
 *  that is settled by the APIs a project holds and by when it was last touched
 *  — so both are columns rather than something you learn by opening each one.
 *
 *  The member APIs are *names*, resolved through the same call the project
 *  screen uses, so a reference that no longer resolves is shown as broken here
 *  too instead of quietly thinning the list. */
function projectTable(projects) {
  return el('table', { class: 'rows' },
    el('thead', {}, el('tr', {},
      el('th', { class: 'w-name' }, 'project'), el('th', {}, 'status'),
      el('th', {}, 'APIs'), el('th', { class: 'n' }, 'API quantity'),
      el('th', { class: 'n' }, 'endpoints'), el('th', { class: 'n' }, 'runs'),
      el('th', {}, 'created'), el('th', {}, 'updated'), el('th', { class: 'w-menu' }, ''))),
    el('tbody', {}, projects.map((p) => (p.error
      ? el('tr', {},
        el('td', {}, el('span', { class: 'index-name' }, p.name)),
        el('td', { colspan: '7' }, el('span', { class: 'cred-missing' }, p.error)),
        el('td', {}, rowMenu([deleteProjectItem(p)])))
      : el('tr', { class: 'clickable', onclick: () => openProject(p.id) },
        el('td', { class: 'w-name' },
          el('div', { class: 'index-name' }, p.name),
          p.description ? el('div', { class: 'index-desc plain' }, p.description) : null,
          (p.tags || []).length
            ? el('div', { class: 'tags' },
              ...p.tags.map((t) => el('span', { class: 'tag' }, t)))
            : null,
          p.sync_count
            ? el('div', { class: 'field-note' },
              `${p.sync_count} sync${p.sync_count === 1 ? '' : 's'}`)
            : null),
        el('td', {}, statusPill(p.state)),
        el('td', {}, chipList(p.apis.map((m) => ({
          label: m.name,
          tone: m.state === 'available' ? null : 'warn',
          title: m.state === 'available' ? m.api_id : `${m.api_id} — ${m.state}`,
        })))),
        el('td', { class: 'n mono' }, count(p.api_count)),
        el('td', { class: 'n mono' }, count(p.endpoint_count)),
        el('td', { class: 'n mono' }, count(p.run_count)),
        el('td', { class: 'mono dim w-date', title: p.created_at }, day(p.created_at)),
        el('td', { class: 'mono dim w-date', title: p.updated_at }, day(p.updated_at)),
        el('td', { class: 'w-menu' }, rowMenu([
          {
            label: 'Status',
            disabled: true,
            note: p.state.id === 'paused' ? 'paused' : 'not wired yet',
            title: 'Pausing locks a project: nothing may be sent on its behalf. '
              + 'The switch is not wired to this menu yet.',
            onclick: () => {},
          },
          deleteProjectItem(p),
        ])))))));
}

/** Delete, with what it does and does not touch said before it happens.
 *
 *  A project owns its syncs, and those go with it. It
 *  does not own its runs: a run recorded what was actually sent and what came
 *  back, and deleting the asker cannot make that un-happen. The confirmation
 *  says so, because "delete project" reads like it takes the history too. */
const deleteProjectItem = (p) => ({
  label: 'Delete',
  danger: true,
  onclick: async () => {
    if (!confirm(`Delete project "${p.name}"?\n\n`
      + `Its ${p.sync_count || 0} sync(s) go with it.\n\n`
      + `Its ${p.run_count || 0} recorded run(s) stay: a run is what `
      + `happened, not what the project says. They become unattributed.\n\n`
      + 'This cannot be undone.')) return;
    try {
      await api(`/api/projects/${p.id}`, { method: 'DELETE' });
      await loadProjects();
      toast(`Project "${p.name}" deleted. Its runs are still in the evidence tree.`);
    } catch (e) {
      toast(e.message, { sticky: true });
    }
  },
});

/** The create-project screen. A form in the workspace, not a browser prompt:
 *  a project now carries a description and tags, and `prompt()` can collect
 *  exactly one string with no room to say what any of them mean. */
function showCreateProject() {
  S.view = 'projects';
  $('#welcome').hidden = true;
  $('#endpoint-pane').hidden = true;
  const ws = $('#workspace');
  ws.hidden = false;

  const name = el('input', { type: 'text', id: 'np-name', placeholder: 'Rent roll to Snowflake' });
  const description = el('input', {
    type: 'text', id: 'np-description',
    placeholder: 'One line. Shown wherever this project is listed.',
  });
  const tags = el('input', {
    type: 'text', id: 'np-tags', placeholder: 'billing, eu, spike',
  });

  const submit = async () => {
    if (!name.value.trim()) { toast('A project needs a name.'); return; }
    try {
      const created = await post('/api/projects', {
        name: name.value.trim(),
        description: description.value.trim() || null,
        tags: tags.value.split(',').map((t) => t.trim()).filter(Boolean),
      });
      await loadProjects();
      await openProject(created.id);
      toast(`Project "${created.name}" created.`);
    } catch (e) {
      toast(e.message);
    }
  };
  // Enter submits from any field: this form is three inputs and a button, and
  // reaching for the mouse to finish it is friction with no purpose.
  for (const field of [name, description, tags]) {
    field.addEventListener('keydown', (ev) => { if (ev.key === 'Enter') submit(); });
  }

  ws.replaceChildren(el('div', { class: 'workspace' },
    el('div', { class: 'ws-head' },
      el('div', { class: 'ws-title' }, 'New project'),
      el('div', { class: 'ws-sub' },
        'A project references APIs. Nothing about an API is copied into it.')),
    el('div', { class: 'grid', style: 'margin-top:18px' },
      el('label', { for: 'np-name' }, 'Name', el('span', { class: 'req' }, ' *')),
      el('div', {}, name),
      el('label', { for: 'np-description' }, 'Description'),
      el('div', {}, description),
      el('label', { for: 'np-tags' }, 'Tags'),
      el('div', {}, tags,
        el('div', { class: 'field-note dim' },
          'Comma separated. Tags filter lists and nothing else — no tag ever '
          + 'selects a credential or decides what gets sent.'))),
    learnPanel(['project'], { title: 'What a project is, and is not' }),
    el('div', { class: 'actions' },
      el('button', { class: 'btn primary', onclick: submit }, 'Create project'),
      el('button', { class: 'btn ghost', onclick: () => backToProjects() }, 'Cancel'))));

  name.focus();
}

async function openProject(projectId) {
  S.projectId = projectId;
  S.view = 'project';
  S.apiId = null; S.api = null; S.endpointId = null; S.detail = null;
  S.syncId = null; S.syncName = null;
  S.project = await api(`/api/projects/${projectId}`);
  $('#endpoint-pane').hidden = true;
  location.hash = `#/p/${projectId}`;
  renderProjectNav();
  showProjectOverview();
  crumbs();
}

/** The project's APIs, in the left column. Members, not the corpus. */
function renderProjectNav() {
  navHead();
  const list = $('#api-list');
  list.replaceChildren();
  const members = S.project ? S.project.members : [];

  // Labelled, because this column holds one kind of thing inside a project and
  // several kinds outside it. Without the heading, an API id sitting alone
  // under a project name reads as part of the project's own identity.
  list.append(el('h2', { class: 'group' }, 'APIs'));

  if (!members.length) {
    list.append(el('p', { class: 'muted', style: 'padding:0 6px' },
      'No APIs in this project yet.'));
    return;
  }
  for (const m of members) {
    const shape = MEMBER_STATE[m.state] || MEMBER_STATE.invalid;
    // Named for the connection the project calls through, with the API
    // under it; a membership still without one is named for the API.
    list.append(el('button', {
      class: 'api-item' + (m.api_id === S.apiId ? ' active' : ''),
      'aria-label': `${m.connection ? m.connection.name : m.api_id}, ${m.endpoint_count} endpoints`,
      onclick: () => {
        if (m.state === 'missing') { toast(m.detail); return; }
        selectApi(m.api_id);
      },
    },
      el('span', { class: 'name' }, m.connection ? m.connection.name : m.api_id),
      el('span', { class: `meta ${shape.tone}` },
        m.connection ? `${m.api_id} · ` : '',
        shape.note || `${m.endpoint_count} ep`,
        m.state === 'available' && m.run_count ? ` · ${m.run_count} runs` : '')));
  }
}

/* What each tab counts, when the number is worth knowing before you open it.
 * Activity has none on purpose: its count is the run history, which is not on
 * the project payload and would cost a request to put on a tab label. */
const TAB_COUNTS = {
  apis: (p) => p.members.length,
  destinations: (p) => (p.destinations || []).length,
  syncs: (p) => (p.syncs || []).length,
  ingestion: (p) => (p.plan || []).length,
};

/** One task as a column of steps, top to bottom, in the order they run.
 *
 *  What the picture has to make obvious, and a form never does (0015 §4):
 *  where a value comes from, how many times a step runs, and where it stops.
 *  A binding is a line between two cards labelled with the field it carries;
 *  a target that no longer exists is a line ending in nothing.
 *
 *  A sync no task runs is drawn the same way, as a task of one step (0019
 *  §3.3, the owner's first answer). Such an entry has no task row: `alone`
 *  says so, `sync_id` says which sync, and its actions open the call or
 *  start a chain from it rather than edit a task that does not exist. */
function taskPanel(task) {
  const kindLabel = { sync: 'sync', dataset: 'dataset' };
  const cards = task.steps.map((step, i) => {
    const runs = step.runs;
    const target = runs.state === 'ok'
      ? el('span', { class: 'mono' }, runs.name || runs.key,
        runs.endpoint_id ? el('span', { class: 'dim' }, ` · ${runs.endpoint_id}`) : null)
      : el('span', { class: 'unknown-val', title: runs.detail || '' },
        `${runs.key} — ${runs.state.replace(/_/g, ' ')}`);
    return el('div', { class: 'ip-step' + (runs.state === 'ok' ? '' : ' broken') },
      el('div', { class: 'ip-num' }, String(i + 1)),
      el('div', { class: 'ip-body' },
        el('div', { class: 'ip-title' },
          el('span', { class: 'ip-kind' }, kindLabel[runs.kind] || runs.kind),
          ' ', target),
        el('div', { class: 'ip-runs' },
          step.loops
            ? ['runs ', el('b', {}, 'once per record'), ' in ',
              el('code', {}, step.for_each), ' of step ', String(i)]
            : ['runs ', el('b', {}, 'once')]),
        step.bindings.length
          ? el('div', { class: 'ip-bindings' }, ...step.bindings.map((b) => {
            const from = task.steps.findIndex((s) => s.id === b.from_step) + 1;
            return el('div', { class: 'ip-binding' },
              el('code', {}, b.into), ' ← ', el('code', {}, b.path),
              el('span', { class: 'dim' }, ` from step ${from} (${b.from_step})`),
              b.note ? el('div', { class: 'field-note' }, b.note) : null);
          }))
          : null,
        step.note ? el('div', { class: 'field-note' }, step.note) : null));
  });
  const column = [];
  cards.forEach((card, i) => {
    if (i) column.push(el('div', { class: 'ip-link' + (task.steps[i].loops ? ' loop' : '') }));
    column.push(card);
  });
  const box = el('div', {});
  if (task.alone) {
    // A sync in no task. The sync's own state is said here, where the plan
    // draws it, so "what would this project ingest" is answered on one tab.
    return el('div', { class: 'card ip-plan alone' },
      el('h4', {}, task.name,
        el('span', { class: 'pill', title: 'A sync no task runs is a task of one step' },
          'one sync, in no task'),
        task.draft ? el('span', { class: 'pill' }, 'draft') : null),
      task.description ? el('p', { class: 'muted' }, task.description) : null,
      task.state !== 'ok'
        ? el('div', { class: 'field-note cred-missing' }, task.detail)
        : null,
      el('div', { class: 'ip-column' }, ...column),
      el('div', { class: 'field-note' },
        task.ready_to_run
          ? '1 step · lands on its own · run it from Syncs, or from the call'
          : `1 step · needs ${task.missing.join(', ')}`),
      el('div', { class: 'actions' },
        el('button', { class: 'btn', onclick: () => openSync(task.sync_id) }, 'Open the call'),
        el('span', { class: 'muted' }, 'Its values, preview and run.'),
        el('span', { style: 'flex:1' }),
        el('button', {
          class: 'btn ghost',
          title: 'A new task whose first step is this sync',
          onclick: () => showTaskForm(null, { sync: task.sync_id, name: task.name }),
        }, 'Chain it — start a task from this sync')));
  }
  return el('div', { class: 'card ip-plan' },
    el('h4', {}, task.name),
    task.description ? el('p', { class: 'muted' }, task.description) : null,
    el('div', { class: 'ip-column' }, ...column),
    el('div', { class: 'field-note' },
      `${task.steps.length} step(s) · `
      + `${task.steps.reduce((n, s) => n + s.bindings.length, 0)} binding(s) · `
      + `${task.steps.filter((s) => s.loops).length} loop(s) · not executable`),
    // The preview over the task (0015 stage 4). What each step would send,
    // with a bound value shown as where it comes from, and every binding
    // checked against the earlier step's document -- before a request is spent.
    el('div', { class: 'actions' },
      el('button', { class: 'btn', onclick: () => resolveTask(task.id, box) },
        'Resolve — what would be sent'),
      el('span', { class: 'muted' }, 'Sends nothing.'),
      el('span', { style: 'flex:1' }),
      el('button', { class: 'btn ghost', onclick: () => showTaskForm(task) }, 'Edit'),
      el('button', {
        class: 'btn ghost',
        onclick: async () => {
          if (!confirm(`Delete the task "${task.name}"? Its steps and bindings go with it. `
            + 'The syncs it ran stay, each as a task of one step.')) return;
          try {
            S.project = await api(`/api/projects/${S.projectId}/tasks/${task.id}`,
              { method: 'DELETE' });
            showProjectOverview();
          } catch (e) { toast(String(e.message), { sticky: true }); }
        },
      }, 'Delete')),
    box);
}

/* ── the task editor (Proposal 0015, stage 3) ─────────────────────
 *
 * A form, deliberately: steps in order, each one pointing at something the
 * project already holds, with a loop path and bindings typed as paths. The
 * three rules the model enforces are stated inline and refused by the server
 * in the model's own sentence, which the form shows unchanged. */

function showTaskForm(existing = null, preset = null) {
  $('#welcome').hidden = true;
  const ws = $('#workspace');
  ws.hidden = false;
  const p = S.project;
  // `preset` starts a new task from a sync the plan drew alone: that sync is
  // step 1, and the person adds what runs after it.
  const d = existing
    ? {
      name: existing.name, description: existing.description || '', notes: existing.notes || '',
      steps: existing.steps.map((s) => ({
        id: s.id, kind: s.runs.kind, runs: s.runs.key, for_each: s.for_each || '',
        note: s.note || '',
        bindings: s.bindings.map((b) => ({ ...b, note: b.note || '' })),
      })),
    }
    : {
      name: (preset && preset.name) || '', description: '', notes: '',
      steps: preset && preset.sync
        ? [{ id: 'step-1', kind: 'sync', runs: preset.sync, for_each: '', note: '', bindings: [] }]
        : [],
    };
  S.taskDraft = d;

  // What a step may run: this project's syncs, the workspace's datasets,
  // this project's destinations. Fetched once for the form.
  const targets = { sync: [], dataset: [] };
  targets.sync = (p.syncs || []).map((r) => ({
    key: r.id, label: `${r.name} — ${r.api_id}/${r.endpoint_id}` }));

  const stepsBox = el('div', {});
  const error = el('div', { id: 'ip-error' });

  const stepCard = (step, i) => {
    const earlier = d.steps.slice(0, i).map((s) => s.id);
    // What was typed is kept even when no option matches it; the server
    // says if it does not exist.
    const options = targets[step.kind] || [];
    const bindingRow = (b, j) => el('div', { class: 'grid', style: 'margin-left:24px' },
      el('label', {}, `binding ${j + 1}`),
      el('div', { style: 'display:flex;gap:6px;flex-wrap:wrap;align-items:center' },
        el('input', { type: 'text', value: b.into, placeholder: 'parameter (e.g. civilLawsuitId)',
          style: 'width:180px', oninput: (e) => { b.into = e.target.value; } }),
        '←',
        el('select', { onchange: (e) => { b.from_step = e.target.value; } },
          ...(earlier.length ? earlier : ['']).map((id) =>
            el('option', { value: id, selected: id === b.from_step ? '' : null },
              id || '— no earlier step —'))),
        el('input', { type: 'text', value: b.path, placeholder: '$.responseData[].civilLawsuitId',
          style: 'width:260px', oninput: (e) => { b.path = e.target.value; } }),
        el('button', { class: 'btn ghost', onclick: () => { step.bindings.splice(j, 1); redraw(); } },
          'remove')));
    return el('div', { class: 'card', style: 'margin:8px 0' },
      el('div', { class: 'grid' },
        el('label', {}, `step ${i + 1}`),
        el('div', { style: 'display:flex;gap:6px;flex-wrap:wrap;align-items:center' },
          el('input', { type: 'text', value: step.id, placeholder: 'id (a slug: search)',
            style: 'width:140px', oninput: (e) => { step.id = e.target.value; } }),
          el('select', { onchange: (e) => { step.kind = e.target.value; step.runs = ''; redraw(); } },
            ...['sync', 'dataset'].map((k) =>
              el('option', { value: k, selected: k === step.kind ? '' : null }, k))),
          step.kind === 'dataset'
            ? el('input', { type: 'text', value: step.runs, placeholder: 'dataset id',
              style: 'width:220px', oninput: (e) => { step.runs = e.target.value; } })
            : el('select', { onchange: (e) => { step.runs = e.target.value; } },
              el('option', { value: '', selected: step.runs ? null : '' }, '— choose —'),
              ...options.map((o) => el('option',
                { value: o.key, selected: o.key === step.runs ? '' : null }, o.label))),
          el('button', { class: 'btn ghost', onclick: () => { d.steps.splice(i, 1); redraw(); } },
            'remove step')),
        el('label', {}, 'runs'),
        el('div', { style: 'display:flex;gap:6px;align-items:center;flex-wrap:wrap' },
          i === 0
            ? el('span', { class: 'dim' }, 'once — the first step has nothing to loop over')
            : [el('span', {}, 'once per record in '),
              el('input', { type: 'text', value: step.for_each, placeholder: '$.responseData[]  (empty = once)',
                style: 'width:260px', oninput: (e) => { step.for_each = e.target.value; } }),
              el('span', { class: 'dim' }, ` of step ${i}`)]),
        el('label', {}, 'note'),
        el('div', {}, el('input', { type: 'text', value: step.note, placeholder: 'optional',
          oninput: (e) => { step.note = e.target.value; } }))),
      ...step.bindings.map(bindingRow),
      i > 0
        ? el('div', { class: 'actions' }, el('button', {
          class: 'btn ghost',
          onclick: () => { step.bindings.push({ into: '', from_step: earlier[earlier.length - 1] || '', path: '' }); redraw(); },
        }, '+ binding — a parameter of this step from a field of an earlier one'))
        : null);
  };
  const redraw = () => {
    stepsBox.replaceChildren(...d.steps.map(stepCard),
      el('div', { class: 'actions' }, el('button', {
        class: 'btn',
        onclick: () => {
          d.steps.push({ id: `step-${d.steps.length + 1}`, kind: 'sync', runs: '',
            for_each: '', note: '', bindings: [] });
          redraw();
        },
      }, '+ Add step')));
  };
  redraw();

  ws.replaceChildren(el('div', { class: 'workspace' },
    el('div', { class: 'ws-head' },
      el('div', { class: 'ws-title' }, existing ? `Edit “${existing.name}”` : 'New task'),
      el('div', { class: 'ws-sub' }, `in ${p.name} · an ordered list of steps; a binding reads from an earlier step only`)),
    el('div', { class: 'grid' },
      el('label', { for: 'ip-name' }, 'Name'),
      el('div', {}, el('input', { type: 'text', id: 'ip-name', value: d.name,
        placeholder: 'Lawsuits and their details', oninput: (e) => { d.name = e.target.value; } })),
      el('label', { for: 'ip-desc' }, 'Description'),
      el('div', {}, el('input', { type: 'text', id: 'ip-desc', value: d.description,
        oninput: (e) => { d.description = e.target.value; } }))),
    el('h3', {}, 'Steps'),
    targets.sync.length
      ? null
      : el('div', { class: 'banner warn' },
        el('b', {}, 'This project has no syncs'),
        'A sync step points at one. Create a sync on the Syncs tab first.'),
    stepsBox,
    error,
    el('div', { class: 'actions' },
      el('button', { class: 'btn primary', onclick: () => saveTask(existing) }, 'Save task'),
      el('button', { class: 'btn ghost', onclick: () => { S.projectTab = 'ingestion'; showProjectOverview(); } }, 'Cancel'))));
}

async function saveTask(existing) {
  const d = S.taskDraft;
  const body = {
    name: d.name, description: d.description || null, notes: d.notes || null,
    steps: d.steps.map((s) => ({
      id: s.id.trim(), kind: s.kind, runs: s.runs.trim(),
      for_each: s.for_each && s.for_each.trim() ? s.for_each.trim() : null,
      note: s.note || null,
      bindings: s.bindings.map((b) => ({
        into: b.into.trim(), from_step: b.from_step, path: b.path.trim(), note: b.note || null })),
    })),
  };
  try {
    if (existing) {
      await api(`/api/projects/${S.projectId}/tasks/${existing.id}`, {
        method: 'PUT', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(body),
      });
    } else {
      await post(`/api/projects/${S.projectId}/tasks`, body);
    }
    S.project = await api(`/api/projects/${S.projectId}`);
    S.projectTab = 'ingestion';
    showProjectOverview();
    toast(`Task "${d.name}" saved. It is in the plan.`);
  } catch (e) {
    $('#ip-error').replaceChildren(
      el('div', { class: 'banner warn' }, el('b', {}, 'Not saved'), String(e.message)));
  }
}

async function resolveTask(taskId, box) {
  box.replaceChildren(el('p', { class: 'muted' }, el('span', { class: 'spinner' }), ' Resolving…'));
  try {
    const r = await post(`/api/projects/${S.projectId}/tasks/${taskId}/resolve`, {});
    box.replaceChildren(resolutionCard(r));
  } catch (e) {
    box.replaceChildren(el('div', { class: 'banner blocked' }, String(e.message)));
  }
}

function resolutionCard(r) {
  const card = el('div', { class: 'card' },
    el('h4', {}, r.sendable ? 'Every step resolves' : 'Not everything resolves'));
  for (const problem of r.problems) {
    card.append(el('div', { class: 'banner warn' }, problem));
  }
  for (const step of r.steps) {
    const p = step.preview || {};
    card.append(el('div', { class: 'ip-resolved' },
      el('div', { class: 'ip-title' }, el('span', { class: 'ip-kind' }, step.kind), ' ', step.id),
      p.state === 'ok' || p.state === 'blocked'
        ? el('div', { class: 'mono', style: 'word-break:break-all' },
          `${p.method} ${p.full_url}`)
        : el('div', { class: 'dim' }, p.detail || 'not resolved'),
      p.state === 'blocked' && p.diagnosis
        ? diagnosisList([p.diagnosis], '')
        : null,
      step.for_each
        ? el('div', { class: 'field-note' },
          `loops over ${step.for_each.path} of step ${step.for_each.of_step} — `,
          step.for_each.documented === true ? 'declared by its document'
            : step.for_each.documented === false ? 'NOT declared by its document'
              : 'nothing to check it against')
        : null,
      ...step.bindings.map((b) => el('div', { class: 'field-note' },
        el('code', {}, b.into), ' ← ', el('code', {}, b.path), ` from ${b.from_step} — `,
        b.parameter_known ? '' : 'no such parameter; ',
        b.documented === true ? 'field declared' : b.documented === false
          ? 'field NOT declared' : 'nothing to check against'))));
  }
  if (r.budget_note) card.append(el('p', { class: 'muted' }, r.budget_note));
  return card;
}

function showProjectOverview() {
  const p = S.project;
  $('#welcome').hidden = true;
  const ws = $('#workspace');
  ws.hidden = false;

  // Six sections, one screen each. They were one scroll: Activity sat below
  // Syncs, which sat below three tables, so the thing a person opens
  // a project to see was the thing furthest from the top.
  const sections = {
    activity: [], source: [], apis: [], destinations: [], syncs: [], ingestion: [],
  };
  let nodes = sections.apis;

  const head = el('div', { class: 'ws-head' },
      el('div', { class: 'ws-head-row' },
        el('div', { class: 'ws-head-text' },
          // Clickable: from an endpoint three panes deep, the project name is
          // the way back to the project itself, and it is the only word on the
          // screen that already means "this project".
          el('button', { class: 'ws-title ws-title-link',
            title: 'Back to this project',
            onclick: () => { S.projectTab = 'activity'; openProject(p.id); } }, p.name),
          el('div', { class: 'ws-sub' },
            `${p.members.length} API${p.members.length === 1 ? '' : 's'} · `
            + `${(p.syncs || []).length} sync${(p.syncs || []).length === 1 ? '' : 's'}`),
          p.description ? el('div', { class: 'ws-sub' }, p.description) : null,
          p.notes ? el('div', { class: 'ws-sub' }, p.notes) : null,
          (p.tags || []).length
            ? el('div', { class: 'tags', style: 'margin-top:6px' },
              ...p.tags.map((t) => el('span', { class: 'tag' }, t)))
            : null),
        createAction('+ Add API connection', showAddApi)));

  // -- the API connections this project calls through (0019 §3.5) -----------
  nodes.push(el('p', { class: 'muted' },
    'The API connections this project calls through. Each names an API already known '
    + 'here — its base URL, host allowlist, budget and endpoints stay in the corpus — '
    + 'and carries the scheme, the key and the operations it is for. A sync calls '
    + 'through one of these; a call through a membership with no connection is refused '
    + 'rather than sent without a key.'));
  if (!p.members.length) {
    nodes.push(el('p', { class: 'muted' },
      'This project calls no API yet. Add an API connection: one that exists, or a new '
      + 'one for an API in your library.'));
    nodes.push(el('div', { class: 'actions' },
      el('button', { class: 'btn primary', onclick: showAddApi }, 'Add API connection')));
  } else {
    nodes.push(el('table', { class: 'rows' },
      el('thead', {}, el('tr', {},
        el('th', {}, 'connection'), el('th', {}, 'API'), el('th', {}, 'credential'),
        el('th', {}, 'operations'), el('th', {}, 'runs'), el('th', {}, ''))),
      el('tbody', {}, p.members.map((m) => el('tr', {},
        el('td', {},
          m.connection
            ? el('div', {}, m.connection.name,
              el('div', { class: 'field-note mono' }, schemeSends(m.connection)))
            : el('div', {},
              el('span', { class: 'cred-missing' },
                m.state === 'no_connection' ? 'no connection yet' : (m.detail || m.state)),
              m.state === 'no_connection' || m.state === 'connection_missing'
                ? el('div', {}, el('button', {
                  class: 'btn', style: 'margin-top:4px',
                  onclick: () => showNewApiConnection(m.api_id),
                }, 'Add a connection'))
                : null)),
        el('td', {},
          m.state === 'missing' || m.state === 'invalid'
            ? el('span', { class: 'unknown-val' }, m.api_id)
            : el('button', {
              class: 'btn ghost', style: 'padding:1px 8px',
              onclick: () => selectApi(m.api_id),
            }, m.api_id),
          m.state === 'missing' || m.state === 'invalid' || m.state === 'not_imported'
            ? el('div', { class: 'field-note' }, m.detail || m.state)
            : el('div', { class: 'field-note' }, `${m.name} · ${m.endpoint_count} endpoints`)),
        el('td', {}, m.connection
          ? credentialPill(m.connection.credential.credential || {
            status: m.connection.credential.state === 'ok' ? 'not_required' : 'absent',
            detail: m.connection.credential.detail, ref: m.connection.credential.secret_ref })
          : el('span', { class: 'unknown-val' }, '—')),
        el('td', {}, m.connection
          ? ((m.connection.endpoints || []).length
            ? `${m.connection.endpoints.length} operation${m.connection.endpoints.length === 1 ? '' : 's'}`
            : 'every operation')
          : ''),
        el('td', {}, String(m.run_count)),
        el('td', {}, el('button', {
          class: 'btn ghost',
          onclick: async () => {
            const what = m.connection ? `${m.connection.name} (${m.api_id})` : m.api_id;
            if (!confirm(`Remove ${what} from this project?\n\n`
              + 'The connection, the API, its endpoints and its recorded runs are not '
              + 'touched — only this project\'s reference. Syncs calling through it are '
              + 'kept and say what they lost.')) return;
            const ref = m.connection_id || m.api_id;
            S.project = await api(`/api/projects/${S.projectId}/apis/${encodeURIComponent(ref)}`,
              { method: 'DELETE' });
            renderProjectNav();
            showProjectOverview();
          },
        }, 'remove')))))));
    nodes.push(el('div', { class: 'actions' },
      el('button', { class: 'btn', onclick: showAddApi }, '+ Add API connection')));
  }

  // -- the source connection (Proposal 0018 §3.3: at most one) ---------------
  nodes = sections.source;
  nodes.push(el('p', { class: 'muted' },
    'The one connection this project reads from — a warehouse or database at '
    + 'the workspace level, referenced here. Datasets are saved queries on it. '
    + 'A project may have no source side at all; the APIs it calls are under APIs.'));
  const src = p.source;
  if (!src) {
    nodes.push(el('p', { class: 'muted' }, 'No source connection chosen.'));
  } else {
    nodes.push(el('table', { class: 'rows' },
      el('thead', {}, el('tr', {},
        el('th', {}, 'connection'), el('th', {}, 'system'), el('th', {}, 'state'),
        el('th', {}, 'credential'))),
      el('tbody', {}, el('tr', {},
        el('td', {},
          src.state === 'missing'
            ? el('span', { class: 'unknown-val' }, src.connection_id)
            : el('button', {
              class: 'btn ghost', style: 'padding:1px 8px',
              onclick: () => showConnection(src.connection_id),
            }, src.name),
          src.detail ? el('div', { class: 'field-note cred-missing' }, src.detail) : null),
        el('td', { class: 'mono' }, src.type || el('span', { class: 'unknown-val' }, '—')),
        el('td', {}, src.state === 'available'
          ? statusEl(connectionState(src))
          : el('span', { class: 'unknown-val' }, src.state.replace('_', ' '))),
        el('td', {}, src.auth && src.auth.credential
          ? credentialPill(src.auth.credential)
          : el('span', { class: 'unknown-val' }, 'none needed'))))));
  }
  nodes.push(el('div', { class: 'actions' },
    el('button', { class: 'btn', onclick: showChooseSource },
      src ? 'Change source connection' : 'Choose source connection'),
    src ? el('button', {
      class: 'btn ghost',
      onclick: async () => {
        if (!confirm('Clear this project\'s source connection?\n\nThe connection '
          + 'itself stays in the workspace; only this project\'s reference goes.')) return;
        S.project = await api(`/api/projects/${S.projectId}/source`, {
          method: 'PUT', headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ connection_id: null }),
        });
        showProjectOverview();
      },
    }, 'clear') : null,
    el('button', { class: 'btn ghost', onclick: () => showWorkspaceConnections('source') },
      'manage connections')));

  // -- the destination connection (Proposal 0018 §3.3: exactly one) ----------
  nodes = sections.destinations;
  nodes.push(el('p', { class: 'muted' },
    'The one destination this project writes to. A destination is defined once '
    + 'for the whole workspace and referenced here, so two projects pointing at '
    + 'one warehouse cannot hold two versions of it. Its credential is the '
    + 'connection\'s own — a reference, or a password typed on it and held sealed; '
    + 'none is shown here.'));

  const dests = p.destinations || [];
  if (p.destination_conflict) {
    nodes.push(el('div', { class: 'banner warn' },
      el('b', {}, `${p.destination_conflict.count} destinations, and a project writes to one`),
      p.destination_conflict.detail));
  }
  if (!dests.length) {
    nodes.push(el('p', { class: 'muted' },
      'None yet. Create one, or choose a destination that already exists in the '
      + 'workspace.'));
  } else {
    nodes.push(el('table', { class: 'rows' },
      el('thead', {}, el('tr', {},
        el('th', {}, 'name'), el('th', {}, 'type'), el('th', {}, 'connection'),
        el('th', {}, 'credential'), el('th', {}, ''))),
      el('tbody', {}, dests.map((d) => el('tr', { class: d.extra ? 'extra-destination' : '' },
        el('td', {},
          d.state === 'missing'
            ? el('span', { class: 'unknown-val' }, d.destination_id)
            : el('button', {
              class: 'btn ghost', style: 'padding:1px 8px',
              onclick: () => showDestinationForm(d),
            }, d.name),
          d.extra
            ? el('div', { class: 'field-note cred-missing' },
              'a second destination — keep one, remove the others')
            : null,
          d.state === 'missing'
            ? el('div', { class: 'field-note cred-missing' }, d.detail)
            : null,
          (d.missing_config || []).length
            ? el('div', { class: 'field-note cred-missing' },
              `not configured yet: ${d.missing_config.join(', ')}`)
            : null),
        el('td', { class: 'mono' }, d.type || el('span', { class: 'unknown-val' }, '—')),
        el('td', { class: 'mono' },
          Object.entries(d.config || {}).length
            ? Object.entries(d.config).map(([k, v]) => el('div', {}, `${k}=${v}`))
            : el('span', { class: 'unknown-val' }, 'nothing configured')),
        el('td', {},
          d.auth && d.auth.state === 'ok'
            ? credentialPill(d.auth.credential)
            : el('span', { class: 'unknown-val' },
              (d.auth && d.auth.detail) || 'no credential named')),
        el('td', {},
          d.state !== 'missing' && isWarehouse(d.type)
            ? el('button', {
              class: 'btn ghost',
              onclick: () => testDestination(d),
            }, 'test')
            : null,
          el('button', {
            class: 'btn ghost',
            onclick: async () => {
              if (!confirm(`Remove "${d.name || d.destination_id}" from this project?\n\n`
                + 'The destination itself stays in the workspace and any other '
                + 'project keeps using it — only this project\'s reference goes.')) return;
              S.project = await api(
                `/api/projects/${S.projectId}/destinations/${d.destination_id}`,
                { method: 'DELETE' });
              showProjectOverview();
            },
          }, 'remove')))))));
  }
  nodes.push(el('div', { id: 'destination-test' }));
  // One destination: the ways to add appear only while there is none. With
  // one chosen, replacing it is remove then add, and the server refuses a
  // second by name either way.
  nodes.push(el('div', { class: 'actions' },
    dests.length ? null : el('button', { class: 'btn', onclick: () => showDestinationForm() },
      '+ Create Destination Connection'),
    dests.length ? null : el('button', { class: 'btn ghost', onclick: showAddDestination },
      'Choose existing destination'),
    el('button', { class: 'btn ghost', onclick: showWorkspaceDestinations },
      'manage destinations')));

  // -- syncs (Proposal 0019 §3.1: one call, and where it lands) ------------
  nodes = sections.syncs;
  nodes.push(el('p', { class: 'muted' },
    'A sync is one call to an API — the endpoint, the values you typed, the '
    + 'credential it presents — and where its records land: a table in this '
    + 'project\'s destination, at the record path you confirmed. Only what you '
    + 'override is stored; the specification, bench.yaml and the endpoint file are '
    + 'resolved fresh every time. A sync with no destination yet is a draft.'));

  const syncs = p.syncs || [];
  if (!syncs.length) {
    nodes.push(el('p', { class: 'muted' },
      p.members.length
        ? 'None yet. Open an endpoint under APIs, fill it in, and use Save as sync — '
          + 'or create one below and fill in its values afterwards.'
        : 'None yet — a sync calls one of this project\'s APIs. Add an API first.'));
  } else {
    nodes.push(el('table', { class: 'rows' },
      el('thead', {}, el('tr', {},
        el('th', {}, 'name'), el('th', {}, 'call'), el('th', {}, 'destination'),
        el('th', {}, 'record path'), el('th', {}, 'table'), el('th', {}, ''))),
      el('tbody', {}, syncs.map((sy) => {
        const overrides = Object.keys(sy.parameters || {}).length;
        return el('tr', {},
          el('td', {},
            el('button', {
              class: 'btn ghost', style: 'padding:1px 8px',
              title: 'Open the call: its values, preview and execute',
              onclick: () => openSync(sy.id),
            }, sy.name),
            sy.draft ? el('span', { class: 'pill' }, 'draft') : null,
            sy.state !== 'ok'
              ? el('div', { class: 'field-note cred-missing' }, sy.detail)
              : null),
          el('td', { class: 'mono' },
            sy.endpoint_ref || el('span', { class: 'unknown-val' }, sy.endpoint_id),
            el('div', { class: 'field-note' }, sy.api_id
              + (sy.connection_name ? ` · through ${sy.connection_name}` : '')
              + (overrides ? ` · ${overrides} override${overrides === 1 ? '' : 's'}` : ' · inherits everything'))),
          el('td', { class: 'mono' },
            sy.destination.state === 'ok'
              ? el('div', {}, sy.destination.name,
                el('div', { class: 'field-note' }, sy.destination.type))
              : el('span', { class: 'unknown-val' }, sy.destination.detail)),
          el('td', { class: 'mono' },
            sy.record_path || el('span', { class: 'unknown-val' }, 'not confirmed')),
          el('td', { class: 'mono' },
            sy.destination_table || el('span', { class: 'unknown-val' }, 'not set')),
          el('td', {},
            // A run button appears when everything it needs is linked. When it
            // is not, the row says what is missing instead of offering an
            // action that would only answer with a refusal.
            sy.ready_to_run
              ? el('button', { class: 'btn primary', onclick: () => runSync(sy) }, 'Run')
              : el('div', { class: 'field-note unknown-val' }, 'needs ', sy.missing.join(', ')),
            el('button', {
              class: 'btn ghost', title: 'Where it lands: destination, table, record path',
              onclick: () => showSyncForm(sy),
            }, 'landing'),
            el('button', {
              class: 'btn ghost',
              onclick: async () => {
                if (!confirm(`Delete sync "${sy.name}"?\n\n`
                  + 'Recorded runs are not affected: a run stores what it actually '
                  + 'sent, and never points back at this sync for its content.')) return;
                S.project = await api(`/api/projects/${S.projectId}/syncs/${sy.id}`,
                  { method: 'DELETE' });
                showProjectOverview();
              },
            }, 'delete')));
      }))));
    nodes.push(el('div', { id: 'sync-run' }));
  }
  for (const err of p.sync_errors || []) {
    nodes.push(el('div', { class: 'banner warn' },
      el('b', {}, 'A sync could not be read'), err));
  }
  if (p.members.length) {
    nodes.push(el('div', { class: 'actions' },
      el('button', { class: 'btn', onclick: () => showSyncForm() }, '+ New sync')));
  }

  // -- the ingestion plan: one per project, and it is the tasks (0019 §3.3) --
  nodes = sections.ingestion;
  const plan = p.plan || [];
  nodes.push(el('p', { class: 'muted' },
    'This project has one ingestion plan, and it is nothing to create: it is the '
    + 'project\'s tasks, in the order they were made. A task is an ordered chain of '
    + 'syncs — each step runs a sync of this project, or a dataset on its source; a '
    + 'later step runs once per record of the one before it; a line between two steps '
    + 'carries one field of the earlier output into a parameter of the later. Every '
    + 'sync lands where it says. A sync no task runs is a task of one step, and is '
    + 'drawn as one. Nothing here is scheduled or sent — the panel draws what the '
    + 'plan says.'));
  for (const entry of plan) nodes.push(taskPanel(entry));
  for (const err of p.task_errors || []) {
    nodes.push(el('div', { class: 'banner warn' },
      el('b', {}, 'A task could not be read'), err));
  }
  if (!plan.length) {
    nodes.push(el('div', { class: 'empty' },
      el('div', { class: 'empty-title' }, 'The plan is empty'),
      el('p', {}, 'It fills itself: every sync of this project is a task of one step '
        + 'until a task chains it. Create a sync on the Syncs tab, or start from the '
        + 'CasePortal example — a search whose records feed a detail call.')));
  }
  nodes.push(el('div', { class: 'actions' },
    el('button', {
      class: 'btn' + ((p.tasks || []).length ? '' : ' primary'),
      onclick: () => showTaskForm(),
    }, '+ New task'),
    el('button', {
      class: 'btn',
      onclick: async () => {
        try {
          S.project = await post(`/api/projects/${S.projectId}/tasks/example`, {});
          showProjectOverview();
          toast('The CasePortal example is in this project. Resolve it to see what it would send.');
        } catch (e) { toast(String(e.message), { sticky: true }); }
      },
    }, 'Add the CasePortal example')));

  // -- activity -----------------------------------------------------------
  nodes = sections.activity;
  nodes.push(el('div', { id: 'project-activity' },
    el('p', { class: 'muted' }, 'Loading…')));

  const TABS = [
    ['activity', 'Activity'],
    ['apis', 'APIs'],
    ['source', 'Source Connection'],
    ['destinations', 'Destination Connection'],
    ['syncs', 'Syncs'],
    ['ingestion', 'Ingestion Plan'],
  ];
  const active = sections[S.projectTab] ? S.projectTab : 'activity';

  ws.replaceChildren(el('div', { class: 'workspace' },
    head,
    el('div', { class: 'tabs' }, ...TABS.map(([id, label]) => el('button', {
      class: 'tab' + (id === active ? ' on' : ''),
      onclick: () => { S.projectTab = id; showProjectOverview(); },
    }, label, TAB_COUNTS[id]
      ? el('span', { class: 'badge' }, ` ${TAB_COUNTS[id](p)}`)
      : null))),
    ...sections[active].filter(Boolean)));
  loadProjectActivity();
}

async function loadProjectActivity() {
  const box = $('#project-activity');
  if (!box) return;
  let runs;
  try {
    runs = (await api(`/api/projects/${S.projectId}/runs?limit=25`)).runs;
  } catch (e) {
    box.replaceChildren(el('p', { class: 'muted' }, e.message));
    return;
  }
  box.replaceChildren();
  box.append(el('p', { class: 'muted' },
    'Runs this project asked for, read out of the evidence tree by the origin each '
    + 'run recorded. Evidence stays partitioned by API — a run observed an API, and '
    + 'the project is only who asked. A run that recorded no origin is unattributed, '
    + 'which is unknown rather than "no project", and is not listed here.'));

  if (!runs.length) {
    box.append(el('p', { class: 'muted' }, 'Nothing executed from this project yet.'));
    return;
  }
  box.append(el('table', { class: 'rows' },
    el('thead', {}, el('tr', {},
      el('th', {}, 'run'), el('th', {}, 'api'), el('th', {}, 'endpoint'),
      el('th', {}, 'origin'), el('th', {}, 'req'), el('th', {}, 'outcomes'))),
    el('tbody', {}, runs.map((r) => el('tr', {},
      el('td', { class: 'mono' }, r.run_id.replace('run-', '')),
      el('td', {}, r.api_id),
      el('td', { class: 'mono' }, r.endpoints.join(', ') || '—'),
      // `saved_request` is the word a manifest written before 0019 uses.
      el('td', {}, (r.origin.kind === 'sync' || r.origin.kind === 'saved_request')
        ? el('span', {}, r.origin.sync || r.origin.saved_request)
        : el('span', { class: 'unknown-val' }, r.origin.kind)),
      el('td', {}, String(r.request_count)),
      el('td', {}, Object.entries(r.outcomes).map(([k, v]) =>
        el('span', { class: `outcome o-${k}`, style: 'margin-right:4px' }, `${k} ${v}`))))))));
}

/* ── authentication schemes ────────────────────────────────────
 *
 * The scheme an api connection carries: how the *user* authenticates. An
 * endpoint's requirement is what the *provider* demands, and nothing here
 * merges the two or selects a credential on anybody's behalf: a selection is
 * an act, recorded on the sync.
 */

/** Which fields a type gives meaning to. The form shows only these. */
const SCHEME_FIELDS = {
  none: [],
  api_key_header: ['parameter', 'secret_ref'],
  api_key_query: ['parameter', 'secret_ref'],
  bearer: ['scheme', 'secret_ref'],
  basic: ['secret_ref'],
  oauth2: ['scopes', 'secret_ref'],
  openid_connect: ['scopes', 'secret_ref'],
  mtls: [],
  oauth2_client_credentials: ['scopes', 'secret_ref'],
  basic_composite: ['secret_ref'],
  body_credential: ['secret_ref'],
};

const SCHEME_LABELS = {
  none: 'None', api_key_header: 'API Key · header', api_key_query: 'API Key · query',
  bearer: 'Bearer Token', basic: 'Basic Auth', oauth2: 'OAuth2',
  openid_connect: 'OpenID Connect', mtls: 'mTLS',
  oauth2_client_credentials: 'OAuth2 · client credentials',
  basic_composite: 'Basic · compound username',
  body_credential: 'Credential in request body',
};

const EXECUTABLE_TYPES = new Set(['none', 'api_key_header', 'api_key_query', 'bearer']);

/* The stores a reference can address used to be listed here. They come from
 * `/api/secrets` now — the server builds that table by constructing each
 * provider it has registered, so a store added to the registry appears in the
 * interface with no edit here, and one removed cannot linger as a store this
 * page still offers. */

const FIELD_LABELS = {
  parameter: 'Parameter',
  scheme: 'Scheme word',
  scopes: 'Scopes',
  secret_ref: 'Secret reference',
};

const FIELD_HELP = {
  parameter: 'The header or query parameter the key travels in.',
  scheme: 'The word before the token. Usually Bearer; OCPI sends Token.',
  scopes: 'Space separated. Leave blank if undeclared — that is not the same as none, '
    + 'and a requirement naming scopes will read it as unknown rather than satisfied.',
  secret_ref: 'A reference, never a value. Resolved at the transport, behind the '
    + 'redactor, and never stored here.',
};

function schemeSends(p) {
  if (p.type === 'api_key_header') return `${p.parameter} header`;
  if (p.type === 'api_key_query') return `${p.parameter} query`;
  if (p.type === 'bearer') return `Authorization: ${p.scheme}`;
  return '—';
}

/** The credential, tri-state, never a value. */
function credentialPill(c) {
  if (!c) return el('span', { class: 'unknown-val' }, 'unknown');
  const shape = { present: ['will-send', '✓ available'],
    absent: ['cred-missing', '○ absent'],
    unresolved: ['unknown-val', '? unresolved'],
    not_required: ['dim', 'none needed'] }[c.status] || ['unknown-val', c.status];
  return el('span', {},
    el('span', { class: shape[0] }, shape[1]),
    c.ref ? el('div', { class: 'field-note mono' }, c.ref) : null);
}

/** Return to wherever the form was opened from. */
function leaveDestinationForm() {
  if (S.projectId) showProjectOverview(); else showWorkspaceDestinations();
}

async function showDestinationForm(existing = null) {
  $('#welcome').hidden = true;
  const ws = $('#workspace');
  ws.hidden = false;
  await ensureWarehouses();
  const held = Boolean(existing && existing.password_held);
  S.destDraft = {
    name: (existing && existing.name) || '',
    description: (existing && existing.description) || '',
    type: (existing && existing.type) || null,
    // The same two ways a source connection has, because a destination is a
    // connection: typed by default, or a reference picked from Secrets.
    credential: held ? 'held' : ((existing && existing.secret_ref) ? 'reference' : 'held'),
    held_ref: held ? existing.secret_ref : null,
    password: '',
    secret_ref: held ? '' : ((existing && existing.secret_ref) || ''),
    config: { ...((existing && existing.config) || {}) },
  };
  const steps = [{ id: 'system', label: 'System' }, { id: 'details', label: 'Details' }];
  const wizard = { step: existing ? 'details' : 'system' };

  const shell = (sub, ...body) => ws.replaceChildren(el('div', { class: 'workspace' },
    el('div', { class: 'ws-head' },
      el('div', { class: 'ws-title' },
        existing ? `Edit ${existing.name}` : 'New destination'),
      el('div', { class: 'ws-sub' }, S.project ? S.project.name : 'workspace level')),
    el('p', { class: 'muted' }, sub),
    existing ? null : wizardSteps(steps, wizard.step),
    ...body));

  const render = () => {
    const d = S.destDraft;

    if (wizard.step === 'system') {
      shell('Which system will syncs write to? Describing it contacts nothing.',
        systemPicker((t) => {
          if (t !== d.type) d.config = {};
          d.type = t; wizard.step = 'details'; render();
        }, d.type),
        el('div', { class: 'actions' },
          el('button', { class: 'btn ghost', onclick: leaveDestinationForm }, 'Cancel')));
      return;
    }

    const spec = warehouseSpec(d.type);
    const method = authMethod(spec, d.config);
    const grid = el('div', { class: 'grid' },
      el('label', {}, 'System'),
      chosenSystem(d.type, () => { wizard.step = 'system'; render(); }),
      el('label', { for: 'df-name' }, 'Name'),
      el('div', {},
        el('input', {
          type: 'text', id: 'df-name', value: d.name, placeholder: 'Analytics Warehouse',
          oninput: (e) => { d.name = e.target.value; },
        }),
        el('div', { class: 'field-note' },
          'Yours to recognise. A filesystem-safe id is derived from it.')),
      el('label', { for: 'df-description' }, 'Description (optional)'),
      el('div', {},
        el('input', {
          type: 'text', id: 'df-description', value: d.description,
          placeholder: 'The warehouse the nightly loads land in',
          oninput: (e) => { d.description = e.target.value; },
        })),
    );

    if (spec) {
      for (const f of spec.required) {
        grid.append(...configField(spec, f, d.config, { id: `df-${f}`, required: true }));
      }
      for (const f of spec.optional) {
        grid.append(...configField(spec, f, d.config, { id: `df-${f}` }));
      }
      grid.append(el('label', {}, 'Authentication'));
      grid.append(authMethodSelect('df-auth', spec, d.config,
        (v) => { d.config.auth_method = v; render(); }));
      methodFields(grid, method, d.config, 'df', null);
    }

    grid.append(...secretField('df-secret', method, d, null,
      'Same field a source connection has, because a destination is a connection: '
      + 'one entity, two directions. `env:NAME` reads it from the environment the '
      + 'server was started with; a vault reference reads it there.',
      { rerender: render }));

    shell(
      'Connection metadata here, the credential behind a reference. Creating a '
      + 'destination contacts nothing — use Test Connection when you want to find '
      + 'out whether it answers.'
      + (S.projectId
        ? ' A new destination is added to this project as well as the workspace.'
        : ' Created at the workspace level; open a project to use it there.'),
      grid,
      spec && spec.notes ? el('p', { class: 'field-note' }, spec.notes) : null,
      learnPanel(['destination', 'credentials'],
        { title: 'What a destination holds, and what it does not' }),
      el('div', { class: 'actions' },
        el('button', { class: 'btn primary', onclick: () => saveDestination(existing) },
          existing ? 'Save destination' : 'Create Destination'),
        // Testing needs something to test, and the test route addresses a
        // destination by id -- so this saves first and then connects, which is
        // also what somebody means when they press it. The lifecycle stays
        // create -> configure -> test -> ready; this just puts the third step
        // where you are when you finish the second.
        spec
          ? el('button', {
            class: 'btn',
            onclick: () => saveDestination(existing, { thenTest: true }),
          }, existing ? 'Save and test connection' : 'Create and test connection')
          : null,
        el('button', { class: 'btn ghost', onclick: leaveDestinationForm }, 'Cancel')),
      el('div', { id: 'destination-form-test' }),
      el('div', { id: 'destination-error' }));
  };
  render();
}

async function saveDestination(existing, { thenTest = false } = {}) {
  const d = S.destDraft;
  const config = configFromDraft(warehouseSpec(d.type), d.config);
  const typed = d.credential !== 'reference';
  const body = {
    name: d.name, type: d.type, config,
    description: (d.description || '').trim() || null,
    // Typed: a new password travels once, write-only; none typed sends the held
    // reference back to mean "keep it". By reference: the reference, no password.
    secret_ref: typed ? (d.password ? null : d.held_ref) : ((d.secret_ref || '').trim() || null),
    password: typed && d.password ? d.password : null,
  };
  try {
    let saved;
    // A destination reached from a project carries `destination_id`; one reached
    // from the workspace list carries `id`. Either identifies the same file.
    const editing = existing && (existing.destination_id || existing.id);
    if (editing) {
      saved = await api(`/api/destinations/${editing}`, {
        method: 'PUT', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(body),
      });
    } else {
      saved = await post('/api/destinations', body);
      // Created inside a project, it is associated with that project too. The
      // definition stays workspace-level; this is only the reference.
      if (S.projectId) {
        await post(`/api/projects/${S.projectId}/destinations`,
          { destination_id: saved.id });
      }
    }
    if (thenTest) {
      // Stay on the form: a test that sends you to another screen makes you
      // navigate back to fix whatever it just told you about.
      if (S.projectId) S.project = await api(`/api/projects/${S.projectId}`);
      toast(`Destination "${saved.name}" saved. Testing…`);
      await testDestinationInto('#destination-form-test',
        { ...saved, destination_id: saved.id });
      return;
    }
    if (S.projectId) {
      S.project = await api(`/api/projects/${S.projectId}`);
      showProjectOverview();
    } else {
      await showWorkspaceDestinations();
    }
    toast(`Destination "${saved.name}" saved.`);
  } catch (e) {
    $('#destination-error').replaceChildren(
      el('div', { class: 'banner warn' }, el('b', {}, 'Not saved'), e.message));
  }
}

/** Associate a destination that already exists in the workspace. */
async function showAddDestination() {
  let listed;
  try {
    listed = (await api('/api/destinations')).destinations;
  } catch (e) { toast(e.message); return; }

  const already = new Set((S.project.destinations || []).map((d) => d.destination_id));
  const free = listed.filter((d) => !already.has(d.id));
  if (!free.length) {
    toast(listed.length
      ? 'Every workspace destination is already in this project.'
      : 'No destinations exist yet. Create one first.');
    return;
  }
  const choice = prompt(
    'Destination id to add:\n\n'
    + free.map((d) => `  ${d.id}  (${d.type})`).join('\n'));
  if (!choice) return;
  try {
    S.project = await post(`/api/projects/${S.projectId}/destinations`,
      { destination_id: choice.trim() });
    showProjectOverview();
    toast(`Added "${choice.trim()}" to this project.`);
  } catch (e) { toast(e.message); }
}

/** Pick the one connection this project reads from, among the workspace's sources. */
async function showChooseSource() {
  let listed;
  try {
    listed = (await api('/api/connections?direction=source')).connections;
  } catch (e) { toast(e.message); return; }
  if (!listed.length) {
    toast('No source connections exist yet. Create one under Connections first.');
    return;
  }
  const current = S.project.source ? S.project.source.connection_id : null;
  const choice = prompt(
    'Source connection id:\n\n'
    + listed.map((c) => `  ${c.id}  (${c.type})${c.id === current ? '  ← current' : ''}`).join('\n'),
    current || '');
  if (!choice) return;
  try {
    S.project = await api(`/api/projects/${S.projectId}/source`, {
      method: 'PUT', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ connection_id: choice.trim() }),
    });
    showProjectOverview();
    toast(`This project reads from "${choice.trim()}".`);
  } catch (e) { toast(e.message, { sticky: true }); }
}

/** Contact the destination, once, on an explicit click. */
async function testDestination(d) {
  return testDestinationInto('#destination-test', d);
}

async function testDestinationInto(selector, d) {
  const box = $(selector);
  if (box) {
    box.replaceChildren(el('p', { class: 'muted' },
      `Testing ${d.name}…`));
  }
  try {
    const result = await post(`/api/destinations/${d.destination_id}/test`, {});
    const tone = result.status === 'ok' ? 'ok' : 'warn';
    if (box) {
      box.replaceChildren(el('div', { class: `banner ${tone}` },
        el('b', {}, `${d.name}: ${result.status}`),
        result.detail,
        el('div', { class: 'field-note mono' },
          `probe ${result.probe} · `
          + Object.entries(result.context || {}).map(([k, v]) => `${k}=${v}`).join(' '))));
    }
  } catch (e) {
    if (box) {
      box.replaceChildren(el('div', { class: 'banner warn' },
        el('b', {}, 'Test failed to run'), e.message));
    }
  }
}

/* ---------------------------------------------------------------------------
 * Connections and Datasets — the source side
 *
 * Two areas, because they are two things:
 *
 *   Connection   how to reach a system. Credentials, by reference.
 *   Dataset      one saved query on a connection. No credential, no config.
 *
 * Both flows reach their outbound step BEFORE saving — "test the credentials
 * are right", "see what the query returns" — so both talk to a draft route that
 * takes a body rather than an id. Nothing is written to get an answer.
 * ------------------------------------------------------------------------- */

function rememberWarehouses(data) {
  if (data && Array.isArray(data.warehouses) && data.warehouses.length) {
    S.warehouses = data.warehouses;
  }
}

/** The catalog, fetched if no list has loaded it yet: a form can be the first
 *  screen somebody opens. */
async function ensureWarehouses() {
  if (!S.warehouses.length) rememberWarehouses(await api('/api/connections'));
  return S.warehouses;
}

function warehouseSpec(type) {
  return S.warehouses.find((w) => w.type === type) || null;
}

function warehouseLabel(type) {
  const spec = warehouseSpec(type);
  return spec ? spec.label : type;
}

function isWarehouse(type) {
  return warehouseSpec(type) !== null;
}

/* ── System marks ──────────────────────────────────────────────
 *
 * Brand marks from simple-icons (CC0 1.0), one path each on a 24×24 canvas,
 * inline so the interface loads nothing from anywhere. Azure's mark stands for
 * Synapse, which has none of its own in that set. A system without a mark gets
 * its initial in a tile rather than a broken image.
 */
const BRAND_ICONS = {
  snowflake: { color: '#29B5E8', path: 'M24 3.459c0 .646-.418 1.18-1.141 1.18-.723 0-1.142-.534-1.142-1.18 0-.647.419-1.18 1.142-1.18.723 0 1.141.533 1.141 1.18zm-.228 0c0-.533-.38-.951-.913-.951s-.913.38-.913.95c0 .533.38.952.913.952.57 0 .913-.419.913-.951zm-1.37-.533h.495c.266 0 .456.152.456.38 0 .153-.076.229-.19.305l.19.266v.038h-.266l-.19-.266h-.229v.266h-.266zm.495.228h-.229v.267h.229c.114 0 .152-.038.152-.114.038-.077-.038-.153-.152-.153zM7.602 12.4c.038-.151.076-.304.076-.456 0-.114-.038-.228-.038-.342-.114-.343-.304-.647-.646-.838l-4.87-2.777c-.685-.38-1.56-.152-1.94.533-.381.685-.153 1.56.532 1.94l2.701 1.56-2.701 1.56c-.685.38-.913 1.256-.533 1.94.38.685 1.256.914 1.94.533l4.832-2.777c.343-.267.571-.533.647-.876zm1.332 2.626c-.266-.038-.57.038-.837.19l-4.832 2.777c-.685.38-.913 1.256-.532 1.94.38.686 1.255.914 1.94.533l2.701-1.56v3.12c0 .8.647 1.408 1.446 1.408.799 0 1.407-.647 1.407-1.408v-5.592c0-.761-.57-1.37-1.293-1.408zm4.946-6.088c.266.038.57-.038.837-.19l4.832-2.777c.685-.38.913-1.256.532-1.94-.38-.686-1.255-.914-1.94-.533l-2.701 1.56V1.975c0-.799-.647-1.408-1.446-1.408-.799 0-1.446.609-1.446 1.408V7.53c0 .76.609 1.37 1.332 1.407zM3.265 5.97l4.832 2.777c.266.152.533.19.837.19.723-.038 1.331-.684 1.331-1.407V1.975c0-.799-.646-1.408-1.407-1.408-.799 0-1.446.647-1.446 1.408v3.12l-2.701-1.56c-.685-.38-1.56-.152-1.94.533-.419.646-.19 1.521.494 1.902zm9.093 6.011a.412.412 0 00-.114-.266l-.57-.571a.346.346 0 00-.267-.114.412.412 0 00-.266.114l-.571.57a.411.411 0 00-.114.267c0 .076.038.19.114.267l.57.57a.345.345 0 00.267.114c.076 0 .19-.038.266-.114l.571-.57a.412.412 0 00.114-.267zm1.598.533L11.94 14.53c-.039.038-.153.114-.229.114h-.608a.411.411 0 01-.267-.114L8.82 12.514a.408.408 0 01-.076-.229v-.608c0-.076.038-.19.114-.267l2.016-2.016a.41.41 0 01.267-.114h.608a.41.41 0 01.267.114l2.016 2.016a.347.347 0 01.114.267v.608c-.076.077-.114.19-.19.229zm5.593 5.44l-4.832-2.777c-.266-.152-.57-.19-.837-.152-.723.038-1.332.684-1.332 1.408v5.554c0 .8.647 1.408 1.408 1.408.799 0 1.446-.647 1.446-1.408v-3.12l2.7 1.56c.686.38 1.561.152 1.941-.533.419-.646.19-1.521-.494-1.94zm2.549-7.533l-2.701 1.56 2.7 1.56c.686.38.914 1.256.533 1.94-.38.685-1.255.913-1.94.533l-4.832-2.778a1.644 1.644 0 01-.647-.798c-.037-.153-.076-.305-.076-.457 0-.114.039-.228.039-.342.114-.343.342-.647.646-.837l4.832-2.778c.685-.38 1.56-.152 1.94.533.457.609.19 1.484-.494 1.864' },
  postgres: { color: '#4169E1', path: 'M23.5594 14.7228a.5269.5269 0 0 0-.0563-.1191c-.139-.2632-.4768-.3418-1.0074-.2321-1.6533.3411-2.2935.1312-2.5256-.0191 1.342-2.0482 2.445-4.522 3.0411-6.8297.2714-1.0507.7982-3.5237.1222-4.7316a1.5641 1.5641 0 0 0-.1509-.235C21.6931.9086 19.8007.0248 17.5099.0005c-1.4947-.0158-2.7705.3461-3.1161.4794a9.449 9.449 0 0 0-.5159-.0816 8.044 8.044 0 0 0-1.3114-.1278c-1.1822-.0184-2.2038.2642-3.0498.8406-.8573-.3211-4.7888-1.645-7.2219.0788C.9359 2.1526.3086 3.8733.4302 6.3043c.0409.818.5069 3.334 1.2423 5.7436.4598 1.5065.9387 2.7019 1.4334 3.582.553.9942 1.1259 1.5933 1.7143 1.7895.4474.1491 1.1327.1441 1.8581-.7279.8012-.9635 1.5903-1.8258 1.9446-2.2069.4351.2355.9064.3625 1.39.3772a.0569.0569 0 0 0 .0004.0041 11.0312 11.0312 0 0 0-.2472.3054c-.3389.4302-.4094.5197-1.5002.7443-.3102.064-1.1344.2339-1.1464.8115-.0025.1224.0329.2309.0919.3268.2269.4231.9216.6097 1.015.6331 1.3345.3335 2.5044.092 3.3714-.6787-.017 2.231.0775 4.4174.3454 5.0874.2212.5529.7618 1.9045 2.4692 1.9043.2505 0 .5263-.0291.8296-.0941 1.7819-.3821 2.5557-1.1696 2.855-2.9059.1503-.8707.4016-2.8753.5388-4.1012.0169-.0703.0357-.1207.057-.1362.0007-.0005.0697-.0471.4272.0307a.3673.3673 0 0 0 .0443.0068l.2539.0223.0149.001c.8468.0384 1.9114-.1426 2.5312-.4308.6438-.2988 1.8057-1.0323 1.5951-1.6698zM2.371 11.8765c-.7435-2.4358-1.1779-4.8851-1.2123-5.5719-.1086-2.1714.4171-3.6829 1.5623-4.4927 1.8367-1.2986 4.8398-.5408 6.108-.13-.0032.0032-.0066.0061-.0098.0094-2.0238 2.044-1.9758 5.536-1.9708 5.7495-.0002.0823.0066.1989.0162.3593.0348.5873.0996 1.6804-.0735 2.9184-.1609 1.1504.1937 2.2764.9728 3.0892.0806.0841.1648.1631.2518.2374-.3468.3714-1.1004 1.1926-1.9025 2.1576-.5677.6825-.9597.5517-1.0886.5087-.3919-.1307-.813-.5871-1.2381-1.3223-.4796-.839-.9635-2.0317-1.4155-3.5126zm6.0072 5.0871c-.1711-.0428-.3271-.1132-.4322-.1772.0889-.0394.2374-.0902.4833-.1409 1.2833-.2641 1.4815-.4506 1.9143-1.0002.0992-.126.2116-.2687.3673-.4426a.3549.3549 0 0 0 .0737-.1298c.1708-.1513.2724-.1099.4369-.0417.156.0646.3078.26.3695.4752.0291.1016.0619.2945-.0452.4444-.9043 1.2658-2.2216 1.2494-3.1676 1.0128zm2.094-3.988-.0525.141c-.133.3566-.2567.6881-.3334 1.003-.6674-.0021-1.3168-.2872-1.8105-.8024-.6279-.6551-.9131-1.5664-.7825-2.5004.1828-1.3079.1153-2.4468.079-3.0586-.005-.0857-.0095-.1607-.0122-.2199.2957-.2621 1.6659-.9962 2.6429-.7724.4459.1022.7176.4057.8305.928.5846 2.7038.0774 3.8307-.3302 4.7363-.084.1866-.1633.3629-.2311.5454zm7.3637 4.5725c-.0169.1768-.0358.376-.0618.5959l-.146.4383a.3547.3547 0 0 0-.0182.1077c-.0059.4747-.054.6489-.115.8693-.0634.2292-.1353.4891-.1794 1.0575-.11 1.4143-.8782 2.2267-2.4172 2.5565-1.5155.3251-1.7843-.4968-2.0212-1.2217a6.5824 6.5824 0 0 0-.0769-.2266c-.2154-.5858-.1911-1.4119-.1574-2.5551.0165-.5612-.0249-1.9013-.3302-2.6462.0044-.2932.0106-.5909.019-.8918a.3529.3529 0 0 0-.0153-.1126 1.4927 1.4927 0 0 0-.0439-.208c-.1226-.4283-.4213-.7866-.7797-.9351-.1424-.059-.4038-.1672-.7178-.0869.067-.276.1831-.5875.309-.9249l.0529-.142c.0595-.16.134-.3257.213-.5012.4265-.9476 1.0106-2.2453.3766-5.1772-.2374-1.0981-1.0304-1.6343-2.2324-1.5098-.7207.0746-1.3799.3654-1.7088.5321a5.6716 5.6716 0 0 0-.1958.1041c.0918-1.1064.4386-3.1741 1.7357-4.4823a4.0306 4.0306 0 0 1 .3033-.276.3532.3532 0 0 0 .1447-.0644c.7524-.5706 1.6945-.8506 2.802-.8325.4091.0067.8017.0339 1.1742.081 1.939.3544 3.2439 1.4468 4.0359 2.3827.8143.9623 1.2552 1.9315 1.4312 2.4543-1.3232-.1346-2.2234.1268-2.6797.779-.9926 1.4189.543 4.1729 1.2811 5.4964.1353.2426.2522.4522.2889.5413.2403.5825.5515.9713.7787 1.2552.0696.087.1372.1714.1885.245-.4008.1155-1.1208.3825-1.0552 1.717-.0123.1563-.0423.4469-.0834.8148-.0461.2077-.0702.4603-.0994.7662zm.8905-1.6211c-.0405-.8316.2691-.9185.5967-1.0105a2.8566 2.8566 0 0 0 .135-.0406 1.202 1.202 0 0 0 .1342.103c.5703.3765 1.5823.4213 3.0068.1344-.2016.1769-.5189.3994-.9533.6011-.4098.1903-1.0957.333-1.7473.3636-.7197.0336-1.0859-.0807-1.1721-.151zm.5695-9.2712c-.0059.3508-.0542.6692-.1054 1.0017-.055.3576-.112.7274-.1264 1.1762-.0142.4368.0404.8909.0932 1.3301.1066.887.216 1.8003-.2075 2.7014a3.5272 3.5272 0 0 1-.1876-.3856c-.0527-.1276-.1669-.3326-.3251-.6162-.6156-1.1041-2.0574-3.6896-1.3193-4.7446.3795-.5427 1.3408-.5661 2.1781-.463zm.2284 7.0137a12.3762 12.3762 0 0 0-.0853-.1074l-.0355-.0444c.7262-1.1995.5842-2.3862.4578-3.4385-.0519-.4318-.1009-.8396-.0885-1.2226.0129-.4061.0666-.7543.1185-1.0911.0639-.415.1288-.8443.1109-1.3505.0134-.0531.0188-.1158.0118-.1902-.0457-.4855-.5999-1.938-1.7294-3.253-.6076-.7073-1.4896-1.4972-2.6889-2.0395.5251-.1066 1.2328-.2035 2.0244-.1859 2.0515.0456 3.6746.8135 4.8242 2.2824a.908.908 0 0 1 .0667.1002c.7231 1.3556-.2762 6.2751-2.9867 10.5405zm-8.8166-6.1162c-.025.1794-.3089.4225-.6211.4225a.5821.5821 0 0 1-.0809-.0056c-.1873-.026-.3765-.144-.5059-.3156-.0458-.0605-.1203-.178-.1055-.2844.0055-.0401.0261-.0985.0925-.1488.1182-.0894.3518-.1226.6096-.0867.3163.0441.6426.1938.6113.4186zm7.9305-.4114c.0111.0792-.049.201-.1531.3102-.0683.0717-.212.1961-.4079.2232a.5456.5456 0 0 1-.075.0052c-.2935 0-.5414-.2344-.5607-.3717-.024-.1765.2641-.3106.5611-.352.297-.0414.6111.0088.6356.1851z' },
  redshift: { color: '#8C4FFF', path: 'M16.639 9.932a.822.822 0 0 1-.822-.82.823.823 0 0 1 1.645 0c0 .452-.37.82-.823.82m-2.086 4.994a.823.823 0 0 1-.822-.822.822.822 0 0 1 1.645 0 .822.822 0 0 1-.823.822m-5.004-.833a.822.822 0 1 1 .002-1.644.822.822 0 0 1-.002 1.644m-2.083 4.578a.823.823 0 0 1-.823-.82.823.823 0 0 1 1.645 0c0 .452-.37.82-.822.82m9.173-11.236a1.68 1.68 0 0 0-1.68 1.676c0 .566.285 1.066.718 1.37l-.782 1.982a1.674 1.674 0 0 0-1.923 1.104l-1.753-.398a1.675 1.675 0 0 0-3.348.103c0 .432.169.823.438 1.12l-.764 1.79c-.028-.001-.053-.008-.08-.008a1.68 1.68 0 0 0-1.68 1.676 1.68 1.68 0 0 0 3.36 0c0-.593-.312-1.112-.778-1.41l.674-1.579c.161.052.33.088.508.088.661 0 1.228-.386 1.502-.94l1.856.42a1.68 1.68 0 0 0 3.327-.325c0-.5-.224-.943-.574-1.25l.822-2.083c.053.005.104.016.157.016a1.68 1.68 0 0 0 1.68-1.676 1.68 1.68 0 0 0-1.68-1.676M12 23.145c-4.17 0-7.286-1.252-7.286-2.37V4.79C6.14 5.938 9.131 6.547 12 6.547c2.869 0 5.86-.609 7.286-1.756v15.983c0 1.12-3.116 2.37-7.286 2.37M12 .856c4.293 0 7.286 1.274 7.286 2.419 0 1.143-2.993 2.418-7.286 2.418-4.293 0-7.286-1.275-7.286-2.418C4.714 2.129 7.707.855 12 .855m8.143 2.419C20.143 1.147 15.947 0 12 0 8.052 0 3.857 1.147 3.857 3.274l.002.01h-.002v17.49C3.857 22.87 8.052 24 12 24c3.947 0 8.143-1.13 8.143-3.226V3.284h-.002l.002-.01' },
  databricks: { color: '#FF3621', path: 'M.95 14.184L12 20.403l9.919-5.55v2.21L12 22.662l-10.484-5.96-.565.308v.77L12 24l11.05-6.218v-4.317l-.515-.309L12 19.118l-9.867-5.653v-2.21L12 16.805l11.05-6.218V6.32l-.515-.308L12 11.974 2.647 6.681 12 1.388l7.76 4.368.668-.411v-.566L12 0 .95 6.27v.72L12 13.207l9.919-5.55v2.26L12 15.52 1.516 9.56l-.565.308Z' },
  bigquery: { color: '#669DF6', path: 'M5.676 10.595h2.052v5.244a5.892 5.892 0 0 1-2.052-2.088v-3.156zm18.179 10.836a.504.504 0 0 1 0 .708l-1.716 1.716a.504.504 0 0 1-.708 0l-4.248-4.248a.206.206 0 0 1-.007-.007c-.02-.02-.028-.045-.043-.066a10.736 10.736 0 0 1-6.334 2.065C4.835 21.599 0 16.764 0 10.799S4.835 0 10.8 0s10.799 4.835 10.799 10.8c0 2.369-.772 4.553-2.066 6.333.025.017.052.028.074.05l4.248 4.248zm-5.028-10.632a8.015 8.015 0 1 0-8.028 8.028h.024a8.016 8.016 0 0 0 8.004-8.028zm-4.86 4.98a6.002 6.002 0 0 0 2.04-2.184v-1.764h-2.04v3.948zm-4.5.948c.442.057.887.08 1.332.072.4.025.8.025 1.2 0V7.692H9.468v9.035z' },
  synapse: { color: '#0078D4', path: 'M22.379 23.343a1.62 1.62 0 0 0 1.536-2.14v.002L17.35 1.76A1.62 1.62 0 0 0 15.816.657H8.184A1.62 1.62 0 0 0 6.65 1.76L.086 21.204a1.62 1.62 0 0 0 1.536 2.139h4.741a1.62 1.62 0 0 0 1.535-1.103l.977-2.892 4.947 3.675c.28.208.618.32.966.32m-3.084-12.531 3.624 10.739a.54.54 0 0 1-.51.713v-.001h-.03a.54.54 0 0 1-.322-.106l-9.287-6.9h4.853m6.313 7.006c.116-.326.13-.694.007-1.058L9.79 1.76a1.722 1.722 0 0 0-.007-.02h6.034a.54.54 0 0 1 .512.366l6.562 19.445a.54.54 0 0 1-.338.684' },
};

function systemIcon(type, size = 28) {
  const icon = BRAND_ICONS[type];
  const box = `width:${size}px;height:${size}px`;
  if (!icon) {
    return el('span', { class: 'system-logo fallback', style: box },
      (warehouseLabel(type) || '?')[0].toUpperCase());
  }
  return el('span', {
    class: 'system-logo', style: box,
    html: `<svg viewBox="0 0 24 24" width="${size}" height="${size}" aria-hidden="true">`
      + `<path fill="${icon.color}" d="${icon.path}"/></svg>`,
  });
}

/** The steps of a new connection, with where you are. */
function wizardSteps(steps, current) {
  const at = steps.findIndex((s) => s.id === current);
  return el('ol', { class: 'wizard-steps' }, ...steps.map((s, i) => el('li', {
    class: (s.id === current ? 'on' : '') + (i < at ? ' done' : ''),
  }, `${i + 1}. ${s.label}`)));
}

/** Step one: which way data will move through the connection. */
function directionPicker(onPick) {
  const card = (value, title, text) => el('button', {
    class: 'choice-card', 'aria-label': title, onclick: () => onPick(value),
  }, el('div', { class: 'choice-title' }, title), el('div', { class: 'choice-text' }, text));
  return el('div', { class: 'choice-grid' },
    card('source', 'Source',
      'Datasets read from it. A saved query runs here and shows its rows, and an '
      + 'sync can start from what it returns.'),
    card('destination', 'Destination',
      'Syncs write to it. Records land in a table with their provenance — '
      + 'which API, which run, which interaction.'),
    card('api', 'API',
      'Requests call it. An API in this workspace, the scheme its requests carry, '
      + 'and which of its operations this credential is for.'));
}

/** Step two for an API connection: which API. Every API this workspace can
 *  open, corpus or its own; a workspace with none has nothing to connect to. */
function apiPicker(onPick, current = null) {
  if (!S.apis.length) {
    return el('div', { class: 'empty' },
      el('p', {}, 'No APIs in this workspace yet. Add one under APIs first.'));
  }
  return el('div', { class: 'choice-grid' }, ...S.apis.map((a) => el('button', {
    class: 'choice-card' + (a.id === current ? ' on' : ''),
    'aria-label': a.id, onclick: () => onPick(a.id),
  },
    el('div', { class: 'choice-title' }, a.name || a.id),
    el('div', { class: 'choice-text' }, a.id))));
}

/** The scheme, shaped like a warehouse method so the credential block can be
 *  worded by it. A scheme that presents nothing has no box to fill. */
function apiMethod(config) {
  const auth = (config || {}).auth || 'none';
  const secretless = auth === 'none' || auth === 'mtls';
  return {
    id: auth, label: SCHEME_LABELS[auth] || auth, required: [], optional: [],
    secret_kind: secretless ? null : 'credential',
    secret_placeholder: 'env:OCM_API_KEY',
    secret_help: secretless
      ? 'This scheme presents no secret of its own.'
      : 'The key, token or password this scheme sends.',
  };
}

/** Step two: which system. Every warehouse this build knows, with its mark. A
 *  missing driver is said on the card and does not hide it: describing a
 *  connection contacts nothing, and the extra is one command. */
function systemPicker(onPick, current = null) {
  return el('div', { class: 'choice-grid' }, ...S.warehouses.map((w) => el('button', {
    class: 'choice-card system' + (w.type === current ? ' on' : ''),
    'aria-label': w.label, onclick: () => onPick(w.type),
  },
    systemIcon(w.type, 32),
    el('div', { class: 'choice-title' }, w.label),
    el('div', { class: 'choice-text' },
      `Records land in ${w.record_type}. `
      + `${w.auth_methods.filter((m) => !m.interactive).length} ways to sign in.`),
    w.installed ? null : el('span', { class: 'pill warn' },
      `driver missing · uv sync --extra ${w.extra}`))));
}

/** The chosen system, as a header on the details step, with the way back. */
function chosenSystem(type, onChange) {
  const spec = warehouseSpec(type);
  return el('div', { class: 'chosen-system' },
    systemIcon(type, 28),
    el('span', { class: 'name' }, warehouseLabel(type)),
    spec && !spec.installed
      ? el('span', { class: 'pill warn' }, 'driver not installed')
      : null,
    el('button', { class: 'linkish', onclick: onChange }, 'change'));
}

/** The authentication method a draft names: the system's first when it names
 *  none, which is what every connection written before methods existed uses. */
function authMethod(spec, draftConfig) {
  if (!spec || !spec.auth_methods || !spec.auth_methods.length) return null;
  const wanted = (draftConfig || {}).auth_method;
  return spec.auth_methods.find((m) => m.id === wanted) || spec.auth_methods[0];
}

/** The authentication control: every method the driver documents, the ones
 *  that need a browser said so. Changing it re-renders the fields below it. */
function authMethodSelect(id, spec, draftConfig, onchange) {
  const method = authMethod(spec, draftConfig);
  if (!method) return null;
  return el('div', {},
    el('select', { id, onchange: (e) => onchange(e.target.value) },
      ...spec.auth_methods.map((m) => el('option', {
        value: m.id, selected: m.id === method.id ? '' : null,
      }, m.interactive ? `${m.label} — needs a browser here` : m.label))),
    el('div', { class: 'field-note' },
      method.interactive
        ? `${method.label} opens a sign-in in a browser on the machine running Forge API, `
          + 'which a server does not have. It is listed so the answer to "is it '
          + 'supported" is honest; testing it will say so.'
        : method.notes || 'How the credential is presented. The keys and the reference '
          + 'below follow the method.'));
}

/** One configuration field, from the spec or the method: label, placeholder, help. */
function configField(source, key, draftConfig, { id, gates = null, required = false } = {}) {
  const isRef = key.endsWith('_ref');
  return [
    el('label', { for: id }, required ? key : `${key} (optional)`),
    el('div', {},
      el('input', {
        type: 'text', id, value: draftConfig[key] || '',
        placeholder: (source.placeholders || {})[key] || (isRef ? 'env:NAME' : ''),
        oninput: (e) => { draftConfig[key] = e.target.value; if (gates) gates(); },
      }),
      el('div', { class: 'field-note' },
        ((source.help || {})[key] || '')
        + (isRef ? ' A reference to where the value lives, never the value.' : ''))),
  ];
}

/** The fields a method adds: its required keys, its optional keys, its further
 *  references. Appended to whichever grid the form puts them in. */
function methodFields(grid, method, draftConfig, prefix, gates) {
  if (!method) return;
  for (const key of method.required) {
    grid.append(...configField(method, key, draftConfig, { id: `${prefix}-${key}`, gates, required: true }));
  }
  for (const key of [...method.optional, ...(method.references || [])]) {
    grid.append(...configField(method, key, draftConfig, { id: `${prefix}-${key}` }));
  }
}

/** The credential, named by what it is -- "password", "private key (PEM)" --
 *  and absent when the method wants no secret, because a box for a value that
 *  does not exist is a lie.
 *
 *  Two ways to give it (Proposal 0018 §3.4). Typing it is the default, by the
 *  owner's decision after testing: a person arrives with a password, not with
 *  a vault. A typed password is sealed with the workspace's key and held in a
 *  row that goes with the connection; it is never shown again and does not
 *  travel with an export. Beside it, "Choose from Secrets" is the other path:
 *  a reference picked from what the workspace has declared or already uses,
 *  which is what an export carries, and which anybody with a vault wants. */
function secretField(id, method, draft, gates, extraNote, { rerender = null } = {}) {
  if (!method || method.secret_kind === null) {
    return method ? [
      el('label', {}, 'Secret'),
      el('div', {}, el('div', { class: 'field-note' },
        method.secret_help || 'This method presents no secret of its own.')),
    ] : [];
  }
  const typed = draft.credential !== 'reference';
  const switchTo = (value) => {
    draft.credential = value;
    draft.pickingSecret = false;
    if (rerender) rerender(); else if (gates) gates();
  };
  const seg = (value, label) => el('button', {
    class: 'seg-item' + ((typed ? 'held' : 'reference') === value ? ' on' : ''),
    role: 'radio', 'aria-checked': String((typed ? 'held' : 'reference') === value),
    onclick: () => switchTo(value),
  }, label);
  const chooser = el('div', { class: 'cred-chooser' },
    el('div', { class: 'seg', role: 'radiogroup', 'aria-label': 'Credential' },
      seg('held', 'Type it'), seg('reference', 'By reference')),
    el('button', {
      class: 'btn ghost', type: 'button',
      onclick: () => { draft.pickingSecret = !draft.pickingSecret; if (rerender) rerender(); },
    }, draft.pickingSecret ? 'Close' : 'Choose from Secrets…'));
  const picker = draft.pickingSecret
    ? secretPicker((ref) => { draft.secret_ref = ref; switchTo('reference'); })
    : null;

  if (!typed) {
    return [
      el('label', { for: id }, method.secret_kind),
      el('div', {},
        chooser,
        picker,
        el('input', {
          type: 'text', id, value: draft.secret_ref || '',
          placeholder: method.secret_placeholder || 'env:NAME',
          oninput: (e) => { draft.secret_ref = e.target.value; if (gates) gates(); },
        }),
        el('div', { class: 'field-note' },
          `A reference to where the ${method.secret_kind} lives, never the value. `
          + `${extraNote}`)),
    ];
  }
  return [
    el('label', { for: id }, method.secret_kind),
    el('div', {},
      chooser,
      picker,
      el('input', {
        type: 'password', id, value: draft.password || '', autocomplete: 'new-password',
        placeholder: draft.held_ref ? '•••••••• (held — leave empty to keep it)' : '',
        oninput: (e) => { draft.password = e.target.value; if (gates) gates(); },
      }),
      el('div', { class: 'field-note' },
        (draft.held_ref
          ? 'A password is held for this connection. Leave this empty to keep it, '
            + 'or type a new one to replace it. '
          : `${method.secret_help || ''} `)
        + 'Sealed with the workspace\'s key before it is stored, held in a row that '
        + 'goes with this connection, and never shown again. It does not travel with '
        + 'an export; choose a reference from Secrets if you keep a vault.')),
  ];
}

/** The workspace's secrets, to pick a reference from rather than type one from
 *  memory. Declared references first -- the half a person wrote down -- then
 *  the ones the corpus and the profiles already use. Names and states only;
 *  no value is fetched, and the stores themselves are browsed on the Secrets
 *  screen, where a browse becomes a declaration. */
function secretPicker(onPick) {
  const box = el('div', { class: 'card tight secret-picker' });
  const render = (data) => {
    const declared = data.declared || [];
    const inUse = (data.secrets || []).filter((s) =>
      !declared.some((d) => d.ref === s.ref) && !(s.ref || '').startsWith('held:'));
    const stateOf = (ref) => (data.secrets || []).find((s) => s.ref === ref);
    const row = (ref, name, provider) => el('div', { class: 'secret-row' },
      el('div', {},
        name ? el('div', { class: 'index-name' }, name) : null,
        el('div', { class: 'mono dim' }, ref)),
      el('div', {}, stateOf(ref)
        ? credentialPill({ ...stateOf(ref), ref: null })
        : el('span', { class: 'unknown-val' }, 'unknown')),
      el('button', { class: 'btn', type: 'button', onclick: () => onPick(ref) }, 'Use'));
    box.replaceChildren(
      declared.length ? el('h3', {}, `Declared (${declared.length})`) : null,
      ...declared.map((d) => row(d.ref, d.name, d.provider)),
      inUse.length ? el('h3', {}, `In use (${inUse.length})`) : null,
      ...inUse.map((s) => row(s.ref, null, s.provider)),
      declared.length || inUse.length ? null : el('p', { class: 'muted' },
        'Nothing declared yet, and nothing in use. A reference can still be typed '
        + 'in the box below.'),
      el('p', { class: 'field-note dim' },
        'To browse a vault for a name, or to declare a new reference, use ',
        el('button', { class: 'link-button', type: 'button', onclick: () => showSecrets() },
          'Secrets'),
        '. Nothing here fetches a value.'));
  };
  if (S.secretsData) {
    render(S.secretsData);
  } else {
    box.replaceChildren(el('p', { class: 'muted' }, el('span', { class: 'spinner' }), ' Reading…'));
    api('/api/secrets')
      .then((data) => { S.secretsData = data; render(data); })
      .catch((e) => box.replaceChildren(el('div', { class: 'banner warn' },
        el('b', {}, 'Could not list secrets'), e.message)));
  }
  return box;
}

/** The draft's configuration as the API takes it: the spec's keys, the method's
 *  keys, trimmed, empties dropped -- and the method itself when it is not the
 *  default. One place, so the test and the save cannot disagree. */
function configFromDraft(spec, draftConfig) {
  const config = {};
  if (!spec) return config;
  const method = authMethod(spec, draftConfig);
  const keys = [...spec.required, ...spec.optional];
  if (method) keys.push(...method.required, ...method.optional, ...(method.references || []));
  for (const key of keys) {
    const value = (draftConfig[key] || '').trim();
    if (value) config[key] = value;
  }
  if (method && method.id !== spec.auth_methods[0].id) config.auth_method = method.id;
  return config;
}

/** Four outcomes, four tones. `blocked` and `unsupported` are statements about
 *  Forge API, not about the warehouse, and colouring them like a failure sends
 *  somebody to check a warehouse nobody contacted. */
const WAREHOUSE_TONE = {
  ok: 'ok', failed: 'warn', blocked: 'blocked', unsupported: 'info',
};

/* ── Connections ───────────────────────────────────────────── */

/** One connection's state, in the product's own vocabulary.
 *
 *  Derived in one place so the list, the detail view and the dataset picker
 *  cannot disagree about whether a connection is usable. `blocked` is kept
 *  distinct from `failed` for the reason the transport keeps them apart: one is
 *  a statement about us, the other about the warehouse.
 */
function connectionState(c) {
  if (!c.secret_ref) {
    return { tone: 'none', label: 'No credential',
      detail: 'Names no password reference, so nothing can be presented.' };
  }
  const cred = (c.auth && c.auth.credential) || {};
  if (cred.status === 'absent') {
    return { tone: 'warn', label: c.password_held ? 'Password not held here' : 'Credential absent',
      detail: c.password_held
        ? 'No password is held on this installation. A typed password does not '
          + 'travel with an export; type it again.'
        : `Nothing is available at ${c.secret_ref}.` };
  }
  if (cred.status === 'unresolved') {
    return { tone: 'unknown', label: 'Unresolved',
      detail: c.password_held
        ? `The held password cannot be opened: ${cred.detail}`
        : `This machine could not check ${c.secret_ref}.` };
  }
  if (c.missing_for_query && c.missing_for_query.length) {
    return { tone: 'warn', label: 'Incomplete',
      detail: `Still needs ${c.missing_for_query.join(', ')} before a query can run.` };
  }
  return { tone: 'ok', label: 'Ready',
    detail: 'Configured, and the credential resolves. Not yet contacted.' };
}

const statusEl = (state, extra = '') =>
  el('span', { class: `status ${state.tone} ${extra}`, title: state.detail }, state.label);

/* ── Connections: the list ───────────────────────────────────────
 *
 * A connection is an object with relationships, so the table shows the
 * relationships rather than the raw record. What somebody scans for, in order:
 * can I use this, which system is it, which way does it point, and what depends
 * on it. Account and warehouse sit under the name as identity rather than in
 * six columns of their own — the detail view is one click away and that is
 * where the full configuration belongs.
 */
async function showWorkspaceConnections(direction = null) {
  leaveForArea('workspace-connections', direction === 'destination'
    ? '#/destinations' : '#/connections');
  S.connFilter = direction;
  S.connSearch = S.connSearch || '';

  const ws = $('#workspace');
  ws.hidden = false;
  ws.replaceChildren(el('div', { class: 'workspace' },
    el('p', { class: 'muted' }, el('span', { class: 'spinner' }), ' Reading…')));

  let data;
  try {
    data = await api('/api/connections');
    rememberWarehouses(data);
  } catch (e) {
    if (e.unauthorized) return;
    ws.replaceChildren(el('div', { class: 'workspace' },
      el('div', { class: 'banner warn' }, el('b', {}, 'Could not load'), e.message)));
    return;
  }

  const render = () => {
    const q = (S.connSearch || '').trim().toLowerCase();
    const shown = data.connections
      .filter((c) => !S.connFilter || c.direction === S.connFilter)
      .filter((c) => !q || `${c.name} ${c.type} ${JSON.stringify(c.config)}`
        .toLowerCase().includes(q));

    const seg = (value, label) => el('button', {
      class: 'seg-item' + (S.connFilter === value ? ' on' : ''),
      onclick: () => { S.connFilter = value; render(); },
    }, label);

    ws.replaceChildren(el('div', { class: 'workspace' },
      el('div', { class: 'page-head' },
        el('div', { class: 'page-head-text' },
          el('h1', {}, 'Connections'),
          el('p', { class: 'page-sub' },
            'A system Forge API can reach, and the credential that reaches it. '
            + 'Datasets read from a source; syncs write to a destination; requests '
            + 'call an API. One definition, referenced everywhere — correcting it '
            + 'here corrects everything built on it.')),
        el('div', { class: 'page-actions' },
          el('button', {
            class: 'btn primary', ...gate('manage_connections'),
            onclick: () => showConnectionForm(null, S.connFilter || 'source'),
          }, 'New connection'))),

      el('div', { class: 'toolbar' },
        el('div', { class: 'seg', role: 'tablist' },
          seg(null, 'All'), seg('source', 'Sources'), seg('destination', 'Destinations'),
          seg('api', 'APIs')),
        el('input', {
          type: 'search', class: 'search-input', value: S.connSearch,
          placeholder: 'Filter by name, account, warehouse…',
          'aria-label': 'Filter connections',
          oninput: (e) => {
            S.connSearch = e.target.value;
            const t = $('#conn-table-slot');
            if (t) t.replaceChildren(tableFor(currentRows()));
          },
        }),
        el('div', { class: 'spacer' }),
        el('div', { class: 'toolbar-count' },
          `${shown.length} of ${data.connections.length}`)),

      data.errors.length
        ? el('div', { class: 'banner warn' },
          el('b', {}, `${data.errors.length} file(s) could not be read`),
          el('div', { class: 'mono', style: 'white-space:pre-wrap' },
            data.errors.join('\n')))
        : null,

      el('div', { id: 'conn-table-slot' }, tableFor(shown)),
      el('div', { id: 'connection-test' })));
  };

  const currentRows = () => {
    const q = (S.connSearch || '').trim().toLowerCase();
    return data.connections
      .filter((c) => !S.connFilter || c.direction === S.connFilter)
      .filter((c) => !q || `${c.name} ${c.type} ${JSON.stringify(c.config)}`
        .toLowerCase().includes(q));
  };

  function tableFor(rows) {
    if (!rows.length) {
      return el('div', { class: 'empty' },
        el('div', { class: 'empty-title' },
          data.connections.length ? 'Nothing matches those filters.'
            : 'No connections yet.'),
        el('p', {}, data.connections.length
          ? 'Clear the search or switch to All.'
          : 'A connection is how Forge API reaches a warehouse — where it is, who '
            + 'connects, and a reference to where the secret lives. Creating one '
            + 'contacts nothing; testing it is a separate, explicit act.'),
        data.connections.length ? null : el('button', {
          class: 'btn primary', onclick: () => showConnectionForm(null, 'source'),
        }, 'New connection'));
    }

    return el('table', { class: 'rows' },
      el('thead', {}, el('tr', {},
        el('th', { style: 'width:130px' }, 'Status'),
        el('th', {}, 'Connection'),
        el('th', { style: 'width:110px' }, 'Direction'),
        el('th', { style: 'width:120px' }, 'Used by'),
        el('th', { class: 'w-menu' }, ''))),
      el('tbody', {}, rows.map((c) => {
        const state = connectionState(c);
        const open = () => showConnection(c.id);
        return el('tr', {
          class: 'row-link', tabindex: '0', role: 'link',
          'aria-label': `${c.name}, ${state.label}`,
          onclick: (ev) => { if (!ev.target.closest('button')) open(); },
          onkeydown: (ev) => {
            if (ev.key === 'Enter' || ev.key === ' ') { ev.preventDefault(); open(); }
          },
        },
          el('td', {}, statusEl(state)),
          el('td', {},
            el('div', { class: 'cell-name' }, c.name),
            el('div', { class: 'cell-sub' },
              (c.direction === 'api'
                ? [c.config.api, SCHEME_LABELS[c.config.auth] || c.config.auth,
                  (c.endpoints || []).length
                    ? `${c.endpoints.length} operation${c.endpoints.length === 1 ? '' : 's'}`
                    : 'every operation']
                : [c.type, c.config.account, c.config.warehouse]).filter(Boolean).join(' · ')
              || 'nothing configured')),
          el('td', {}, el('span', { class: 'tag' }, c.direction)),
          el('td', {},
            c.dataset_count
              ? el('button', {
                class: 'link-button',
                onclick: (ev) => { ev.stopPropagation(); showWorkspaceDatasets(); },
              }, `${c.dataset_count} dataset${c.dataset_count === 1 ? '' : 's'}`)
              : el('span', { class: 'unknown-val' }, '—')),
          el('td', { class: 'w-menu' },
            el('div', { class: 'row-actions' }, rowMenu([
              { label: 'Open', onclick: open },
              {
                label: 'Test connection',
                note: c.direction === 'api' ? 'from a request that selects it'
                  : (c.ready_to_test ? null : 'not configured'),
                disabled: c.direction === 'api' || !c.ready_to_test,
                onclick: () => testConnectionInto('#connection-test', { id: c.id }),
              },
              { label: 'Edit', onclick: () => showConnectionForm(c) },
              { label: 'Delete', danger: true, onclick: () => deleteConnection(c) },
            ]))));
      })));
  }

  render();
}

/** Remove a connection, naming what goes with it before the click. */
async function deleteConnection(c) {
  const n = c.dataset_count;
  const warning = n
    ? `\n\n${n} dataset${n === 1 ? '' : 's'} run${n === 1 ? 's' : ''} on it `
      + `(${c.dataset_ids.join(', ')}). ${n === 1 ? 'It' : 'They'} will be deleted too, `
      + `quer${n === 1 ? 'y' : 'ies'} included. Move ${n === 1 ? 'it' : 'them'} to `
      + 'another connection first if you want to keep the SQL.'
    : '';
  if (!confirm(`Delete connection "${c.name}"?${warning}`)) return;
  try {
    const after = await api(`/api/connections/${c.id}`, { method: 'DELETE' });
    await showWorkspaceConnections(S.connFilter);
    const gone = (after.deleted_datasets || []).length;
    toast(gone
      ? `"${c.name}" deleted, with ${gone} dataset${gone === 1 ? '' : 's'}.`
      : `"${c.name}" deleted.`);
  } catch (e) {
    toast(e.message, { sticky: true });
  }
}

/* ── Connections: one connection ─────────────────────────────────
 *
 * The object, not the record. Essentials are open; session context and the
 * credential are behind a summary, because the visit where you need the role
 * and the schema is the visit where something is already wrong. What is *not*
 * hidden is the relationship: which datasets run on this, because that is what
 * makes a connection matter and it is the thing a delete would strand.
 */
async function showConnection(connectionId) {
  leaveForArea('workspace-connections', `#/connections/${connectionId}`);

  const ws = $('#workspace');
  ws.hidden = false;
  ws.replaceChildren(el('div', { class: 'workspace' },
    el('p', { class: 'muted' }, el('span', { class: 'spinner' }), ' Reading…')));

  let c;
  let spec = null;
  let datasets = [];
  try {
    c = await api(`/api/connections/${connectionId}`);
    await ensureWarehouses();
    spec = warehouseSpec(c.type);
    datasets = (await api(`/api/datasets?connection_id=${connectionId}`)).datasets;
  } catch (e) {
    if (e.unauthorized) return;
    ws.replaceChildren(el('div', { class: 'workspace' },
      el('div', { class: 'banner warn' }, el('b', {}, 'Could not load'), e.message)));
    return;
  }

  const state = connectionState(c);
  const row = (label, value) => [
    el('div', { class: 'detail-label' }, label),
    el('div', { class: 'detail-value' }, value),
  ];
  const optional = (v) => v || el('span', { class: 'unknown-val' }, 'not set');

  ws.replaceChildren(el('div', { class: 'workspace' },
    el('button', {
      class: 'crumb-back', onclick: () => showWorkspaceConnections(S.connFilter),
    }, '← Connections'),

    el('div', { class: 'detail-head' },
      el('div', {},
        el('div', { class: 'detail-title' }, c.name),
        el('div', { style: 'margin-top:6px' }, statusEl(state)),
        el('p', { class: 'page-sub', style: 'margin-top:10px' }, state.detail)),
      el('div', { class: 'page-actions' },
        c.direction === 'api' ? null : el('button', {
          class: 'btn primary', disabled: !c.ready_to_test ? '' : null,
          title: c.ready_to_test ? null : 'Not configured enough to attempt',
          onclick: () => testConnectionInto('#connection-test', { id: c.id }),
        }, 'Test connection'),
        el('button', { class: 'btn', onclick: () => showConnectionForm(c) }, 'Edit'),
        rowMenu([
          { label: 'Delete', danger: true, onclick: () => deleteConnection(c) },
        ]))),

    el('div', { id: 'connection-test' }),

    // Essentials: which system, which way, who connects. The keys are the
    // spec's, in its order, so a system with a host and no account shows a host.
    el('div', { class: 'detail-grid' },
      ...(c.direction === 'api'
        ? [
          ...row('API', el('span', { class: 'mono' }, c.config.api)),
          ...row('Direction', 'api · requests call it'),
          ...row('Scheme', SCHEME_LABELS[c.config.auth] || c.config.auth),
          ...row('Sends', c.sends || el('span', { class: 'unknown-val' }, 'nothing')),
          ...row('Operations', (c.endpoints || []).length
            ? el('span', { class: 'mono' }, c.endpoints.join(', '))
            : 'every operation of the API'),
        ]
        : [...row('System', warehouseLabel(c.type)), ...row('Direction', c.direction)]),
      ...(c.direction === 'api' ? [] : (spec ? spec.required : Object.keys(c.config)))
        .flatMap((key) => row(key, optional(c.config[key]))),
      ...(spec ? row('Authentication', (authMethod(spec, c.config) || {}).label || '—') : []),
      ...(spec ? [...(authMethod(spec, c.config) || { required: [] }).required,
        ...((authMethod(spec, c.config) || { references: [] }).references || [])]
        .flatMap((key) => row(key, optional(c.config[key]))) : [])),

    spec && spec.optional.length
      ? el('details', { class: 'more' },
        el('summary', {}, 'Session context'),
        el('div', { class: 'detail-grid' },
          ...spec.optional.flatMap((key) => row(key, optional(c.config[key])))),
        el('p', { class: 'field-note' },
          'Defaults for the session this connection opens. A query may name '
          + 'anything the credential can reach; these only decide what it can '
          + 'leave out.'))
      : null,

    el('details', { class: 'more' },
      el('summary', {}, 'Credential'),
      el('div', { class: 'detail-grid' },
        ...row(c.password_held ? 'Password' : 'Reference',
          c.password_held ? 'typed here · held by Forge API, sealed' : optional(c.secret_ref)),
        ...row('Resolves', c.auth && c.auth.credential
          ? credentialPill(c.auth.credential)
          : el('span', { class: 'unknown-val' }, 'nothing to resolve'))),
      el('p', { class: 'field-note' },
        c.password_held
          ? 'The password was typed on this form and is held sealed, in a row that '
            + 'goes with this connection. There is still no field on the connection '
            + 'a value could occupy: it names the row by reference, and the value is '
            + 'opened once, at the moment of connecting, behind the redactor. It is '
            + 'never shown, and it does not travel with an export.'
          : 'The reference is stored; the password is not, and there is no field on '
            + 'this connection a value could occupy. It is read once, at the moment '
            + 'of connecting, behind the redactor.')),

    // The relationship, deliberately not hidden.
    c.direction === 'api'
      ? el('p', { class: 'field-note' },
        'Syncs in any project may call through this connection: choose it under '
        + 'Credential on an endpoint. Only the operations above are offered it.')
      : el('h3', {}, `Used by ${datasets.length} dataset${datasets.length === 1 ? '' : 's'}`),
    c.direction === 'api' ? null : datasets.length
      ? el('table', { class: 'rows' },
        el('tbody', {}, datasets.map((d) => el('tr', { class: 'row-link',
          onclick: () => showDatasetForm(d) },
          el('td', {},
            el('div', { class: 'cell-name' }, d.name),
            el('div', { class: 'cell-sub' }, oneLine(d.sql, 72))),
          el('td', { style: 'width:120px' },
            d.can_preview
              ? statusEl({ tone: 'ok', label: 'Runnable', detail: d.connection.detail })
              : statusEl({ tone: 'warn', label: 'Blocked', detail: d.connection.detail }))))))
      : el('div', { class: 'empty' },
        el('p', {}, c.direction === 'source'
          ? 'No dataset reads from this connection yet. A dataset is a saved '
            + 'query — it is how this connection becomes something a pipeline '
            + 'can use.'
          : 'Nothing writes to this connection yet. Syncs in a project '
            + 'choose a destination.'),
        c.direction === 'source'
          ? el('button', { class: 'btn', onclick: () => showDatasetForm() },
            'New dataset')
          : null)));
}

/* Which fields a person must answer before anything can be attempted, and which
 * are defaults for the session. The split is the form: everything in the second
 * group is a thing a query may name for itself, so asking for it up front makes
 * six optional questions look like six required ones. */
async function showConnectionForm(existing = null, direction = 'source', preset = null) {
  $('#welcome').hidden = true;
  const ws = $('#workspace');
  ws.hidden = false;
  await ensureWarehouses();

  const held = Boolean(existing && existing.password_held);
  S.connDraft = {
    name: (existing && existing.name) || '',
    description: (existing && existing.description) || '',
    direction: (existing && existing.direction) || direction,
    type: (existing && existing.type) || null,
    // Which of the two ways the credential is given. Typing is the default
    // (the owner's decision, 2026-09-14); an existing reference keeps its way.
    // A held password is not shown, so the form remembers only that there is
    // one, and sends its reference back to mean "keep it".
    credential: held ? 'held' : ((existing && existing.secret_ref) ? 'reference' : 'held'),
    held_ref: held ? existing.secret_ref : null,
    password: '',
    secret_ref: held ? '' : ((existing && existing.secret_ref) || ''),
    config: { ...((existing && existing.config) || {}) },
    // Which operations an api connection is for. Empty means every operation.
    endpoints: [...((existing && existing.endpoints) || [])],
  };
  if (preset) {
    // Opened for one API, from a project: the scheme its definition declares
    // is the starting point, and the key is the person's to give.
    S.connDraft.direction = 'api';
    S.connDraft.type = 'api';
    S.connDraft.config = { ...preset.config };
    S.connDraft.name = preset.name || '';
    if (preset.secret_ref) S.connDraft.secret_ref = preset.secret_ref;
  }
  // Asked every time the form opens, not once per page load: an API added
  // under APIs a minute ago is the one this connection is most likely for,
  // and a list remembered from before it existed would leave it off the
  // picker while the APIs screen shows it. On failure the last list stands.
  try { S.apis = (await api('/api/apis')).apis; } catch { /* keep what we had */ }
  const steps = [
    { id: 'direction', label: 'Direction' },
    { id: 'system', label: 'System' },
    { id: 'details', label: 'Details' },
  ];
  // Editing goes straight to the details; a new connection walks the steps.
  const wizard = { step: (existing || (preset && preset.config.api)) ? 'details' : 'direction' };
  const leave = () => {
    if (S.connAfterSave) { S.connAfterSave = null; }
    return existing ? showConnection(existing.id) : showWorkspaceConnections(S.connFilter);
  };

  /** What is still missing, in the order somebody would fill it in.
   *
   *  Said continuously rather than on submit: a form that waits until you press
   *  the button to tell you what it wanted has made you guess. The list is the
   *  spec's, so a system with a token and no user asks for exactly that. */
  const missing = () => {
    const d = S.connDraft;
    const isApi = d.direction === 'api';
    const spec = isApi ? null : warehouseSpec(d.type);
    const method = isApi ? apiMethod(d.config) : authMethod(spec, d.config);
    const gaps = [];
    if (!d.name.trim()) gaps.push('a name');
    if (isApi) {
      if (!d.config.api) gaps.push('an API');
      if (!d.config.auth) gaps.push('an authentication scheme');
    }
    const required = [...(spec ? spec.required : []), ...(method ? method.required : [])];
    for (const key of required) {
      if (!(d.config[key] || '').trim()) gaps.push(`a ${key.replace(/_/g, ' ')}`);
    }
    if (method && method.secret_kind !== null) {
      if (d.credential === 'held') {
        if (!d.password && !d.held_ref) gaps.push(`a ${method.secret_kind}`);
      } else if (!(d.secret_ref || '').trim()) {
        gaps.push(`a ${method.secret_kind} reference`);
      }
    }
    return gaps;
  };
  const refreshGate = () => {
    const slot = $('#cf-gate');
    if (!slot) return;
    const gaps = missing();
    slot.replaceChildren(gaps.length
      ? el('span', { class: 'status none' },
        `Needs ${gaps.join(', ')} before it can be tested`)
      : el('span', { class: 'status ok' }, 'Ready to test'));
    const test = $('#cf-test');
    if (test) test.disabled = gaps.length > 0;
  };

  const shell = (title, sub, ...body) => ws.replaceChildren(el('div', { class: 'workspace' },
    el('button', { class: 'crumb-back', onclick: leave },
      existing ? `← ${existing.name}` : '← Connections'),
    el('div', { class: 'page-head' },
      el('div', { class: 'page-head-text' },
        el('h1', {}, title),
        el('p', { class: 'page-sub' }, sub))),
    existing ? null : wizardSteps(steps, wizard.step),
    ...body));

  const render = () => {
    const d = S.connDraft;

    if (wizard.step === 'direction') {
      shell('New connection',
        'Which way will data move through it? The same credential and session work '
        + 'either way; this decides what you may do with it.',
        directionPicker((v) => { d.direction = v; wizard.step = 'system'; render(); }),
        el('div', { class: 'actions' },
          el('button', { class: 'btn ghost', onclick: leave }, 'Cancel')));
      return;
    }

    if (wizard.step === 'system') {
      shell(`New ${d.direction}`,
        d.direction === 'api'
          ? 'Which API? The API keeps its base URL, its hosts, its budget and its '
            + 'operations; this connection is how requests to it authenticate, and '
            + 'which of its operations that credential is for.'
          : 'Which system? Describing it contacts nothing; testing is its own act, '
            + 'and it works before you save.',
        d.direction === 'api'
          ? apiPicker((id) => {
            if (id !== d.config.api) {
              // The scheme the API declares, as the starting point. Never a value.
              d.config = apiSchemeFrom((S.apis || []).find((x) => x.id === id) || { id });
              d.endpoints = [];
            }
            d.type = 'api'; wizard.step = 'details'; render();
          }, d.config.api)
          : systemPicker((t) => {
            if (t !== d.type) d.config = {};
            d.type = t; wizard.step = 'details'; render();
          }, d.type),
        el('div', { class: 'actions' },
          el('button', {
            class: 'btn ghost', onclick: () => { wizard.step = 'direction'; render(); },
          }, '← Direction'),
          el('button', { class: 'btn ghost', onclick: leave }, 'Cancel')));
      return;
    }

    const isApi = d.direction === 'api';
    const spec = isApi ? null : warehouseSpec(d.type);
    const method = isApi ? apiMethod(d.config) : authMethod(spec, d.config);
    const grid = el('div', { class: 'grid' },
      el('label', {}, isApi ? 'API' : 'System'),
      isApi
        ? el('div', { class: 'chosen-system' },
          el('span', { class: 'name mono' }, d.config.api || '—'),
          existing ? null : el('button', {
            class: 'linkish', onclick: () => { wizard.step = 'system'; render(); },
          }, 'change'))
        : chosenSystem(d.type, () => { wizard.step = 'system'; render(); }),
      el('label', {}, 'Direction'),
      isApi
        ? el('div', {},
          el('span', { class: 'tag' }, 'api'),
          el('div', { class: 'field-note' },
            'Requests call it. An API connection neither reads nor writes data.'))
        : el('div', {},
          // Two mutually exclusive options, so a segmented control rather than a
          // dropdown: both choices are visible, and the difference between them
          // is the thing being explained below.
          el('div', { class: 'seg', role: 'radiogroup', 'aria-label': 'Direction' },
            ...['source', 'destination'].map((v) => el('button', {
              class: 'seg-item' + (d.direction === v ? ' on' : ''),
              role: 'radio', 'aria-checked': String(d.direction === v),
              onclick: () => { d.direction = v; render(); },
            }, v))),
          el('div', { class: 'field-note' },
            d.direction === 'source'
              ? 'Datasets read from a source.'
              : 'Syncs write to a destination.')),
      el('label', { for: 'cf-name' }, 'Name'),
      el('div', {},
        el('input', {
          type: 'text', id: 'cf-name', value: d.name, placeholder: 'Analytics Warehouse',
          oninput: (e) => { d.name = e.target.value; refreshGate(); },
        }),
        el('div', { class: 'field-note' },
          'Yours to recognise. A filesystem-safe id is derived from it.')),
      el('label', { for: 'cf-description' }, 'Description (optional)'),
      el('div', {},
        el('input', {
          type: 'text', id: 'cf-description', value: d.description,
          placeholder: 'What this connection is for, in a sentence',
          oninput: (e) => { d.description = e.target.value; },
        })),
    );

    if (isApi) {
      // The scheme: what a profile carried, on the connection now. The fields
      // are the ones the scheme gives meaning to, and nothing else is shown.
      grid.append(el('label', { for: 'cf-scheme' }, 'Authentication scheme'));
      grid.append(el('div', {},
        el('select', {
          id: 'cf-scheme',
          onchange: (e) => { d.config.auth = e.target.value; render(); },
        }, Object.keys(SCHEME_FIELDS).map((t) => el('option', {
          value: t, selected: t === (d.config.auth || 'api_key_header') ? '' : null,
        }, SCHEME_LABELS[t]))),
        !EXECUTABLE_TYPES.has(d.config.auth || 'api_key_header')
          ? el('div', { class: 'field-note unknown-val' },
            'Configurable and preserved; this build\'s transport cannot present it.')
          : el('div', { class: 'field-note' },
            'The shape of authentication: where the credential goes, never the '
            + 'credential.')));
      for (const key of (SCHEME_FIELDS[d.config.auth || 'api_key_header'] || [])) {
        if (key === 'secret_ref') continue;
        grid.append(el('label', { for: `cf-${key}` }, FIELD_LABELS[key] || key));
        grid.append(el('div', {},
          el('input', {
            type: 'text', id: `cf-${key}`, value: d.config[key] || '',
            placeholder: key === 'parameter' ? 'X-API-Key' : key === 'scheme' ? 'Bearer' : 'read write',
            oninput: (e) => { d.config[key] = e.target.value; refreshGate(); },
          }),
          el('div', { class: 'field-note' }, FIELD_HELP[key] || '')));
      }
    } else if (spec) {
      for (const key of spec.required) {
        grid.append(...configField(spec, key, d.config,
          { id: `cf-${key}`, gates: refreshGate, required: true }));
      }
      grid.append(el('label', {}, 'Authentication'));
      grid.append(authMethodSelect('cf-auth', spec, d.config,
        (v) => { d.config.auth_method = v; render(); }));
      methodFields(grid, method, d.config, 'cf', refreshGate);
    }
    grid.append(...secretField('cf-secret', method, d, refreshGate,
      'Where it lives — not the value. `env:NAME` reads it from the environment '
      + 'the server was started with; a vault reference reads it there. A '
      + 'reference is what an export carries, and it never enters this process '
      + 'except to be sent.', { rerender: render }));

    const sessionGrid = el('div', { class: 'grid' });
    if (spec) {
      for (const key of spec.optional) {
        sessionGrid.append(...configField(spec, key, d.config, { id: `cf-${key}` }));
      }
    }

    shell(existing ? 'Edit connection' : `New ${d.direction}`,
      isApi
        ? 'Creating a connection contacts nothing. Which of the API\'s operations this '
          + 'credential is for is a selection over the API\'s definition, never a copy '
          + 'of it; a sync is what asks one of them a question, with values.'
        : 'Creating a connection contacts nothing. Testing is its own act, and it works '
          + 'before you save — so you can confirm the details are right while you still '
          + 'have them in front of you.',
      grid,
      isApi ? operationsPicker(d, refreshGate) : null,
      spec && spec.optional.length
        ? el('details', { class: 'more' },
          el('summary', {}, `Session context — ${spec.optional.join(', ')}`),
          sessionGrid,
          el('p', { class: 'field-note' },
            'Defaults for the session this connection opens. A query may name '
            + 'anything the credential can reach; these only decide what it can '
            + 'leave out.'))
        : null,
      spec && spec.notes ? el('p', { class: 'field-note' }, spec.notes) : null,
      el('div', { class: 'form-gate', id: 'cf-gate' }),
      el('div', { class: 'actions' },
        el('button', { class: 'btn primary', onclick: () => saveConnection(existing) },
          existing ? 'Save' : 'Create connection'),
        isApi ? null : el('button', {
          class: 'btn', id: 'cf-test',
          onclick: () => testConnectionInto('#connection-form-test', { draft: true }),
        }, 'Test connection'),
        existing ? null : el('button', {
          class: 'btn ghost', onclick: () => { wizard.step = 'system'; render(); },
        }, '← System'),
        el('button', { class: 'btn ghost', onclick: leave }, 'Cancel')),
      el('div', { id: 'connection-form-test' }),
      el('div', { id: 'connection-error' }));
    refreshGate();
  };
  render();
}

/** Which of the API's operations this credential is for. A checkbox per
 *  operation, fetched once per API; none ticked means every operation, and the
 *  gate says so rather than leaving an empty list to be read as nothing. */
function operationsPicker(d, gates) {
  const box = el('div', { class: 'card tight', id: 'cf-operations' });
  const apiId = d.config.api;
  const renderList = (endpoints) => {
    const chosen = new Set(d.endpoints);
    box.replaceChildren(
      el('h3', {}, 'Operations'),
      el('p', { class: 'field-note' },
        chosen.size
          ? `${chosen.size} of ${endpoints.length} selected. Only these are offered this `
            + 'credential; a request against any other is refused by name.'
          : `None selected — every one of the ${endpoints.length} operations of `
            + `${apiId}. Tick some to narrow which this credential is for.`),
      ...endpoints.map((e) => el('label', { class: 'check-row' },
        el('input', {
          type: 'checkbox', checked: chosen.has(e.id) ? '' : null,
          onchange: (ev) => {
            if (ev.target.checked) d.endpoints = [...d.endpoints, e.id];
            else d.endpoints = d.endpoints.filter((id) => id !== e.id);
            renderList(endpoints); if (gates) gates();
          },
        }),
        el('span', { class: 'mono' }, `${e.method} ${e.path}`),
        e.summary ? el('span', { class: 'dim' }, ` — ${e.summary}`) : null)));
  };
  if (!apiId) {
    box.replaceChildren(el('p', { class: 'muted' }, 'Choose an API first.'));
    return box;
  }
  if (S.connEndpoints[apiId]) {
    renderList(S.connEndpoints[apiId]);
  } else {
    box.replaceChildren(el('p', { class: 'muted' }, el('span', { class: 'spinner' }), ' Reading operations…'));
    api(`/api/apis/${encodeURIComponent(apiId)}/endpoints?limit=1000`)
      .then((data) => { S.connEndpoints[apiId] = data.endpoints; renderList(data.endpoints); })
      .catch((e) => box.replaceChildren(el('div', { class: 'banner warn' },
        el('b', {}, 'Could not read the operations'), e.message)));
  }
  return box;
}

/** The draft as the API takes it. One place, so the test and the save cannot
 *  disagree about what is being configured. */
function connectionBody() {
  const d = S.connDraft;
  const isApi = d.direction === 'api';
  const config = isApi
    ? Object.fromEntries(['api', 'auth', 'parameter', 'scheme', 'scopes']
      .map((k) => [k, (d.config[k] || '').trim()]).filter(([, v]) => v))
    : configFromDraft(warehouseSpec(d.type), d.config);
  const typed = d.credential === 'held';
  return {
    name: d.name || 'Untitled', direction: d.direction, type: isApi ? 'api' : d.type, config,
    endpoints: isApi ? d.endpoints : [],
    description: (d.description || '').trim() || null,
    // Typed: a new password travels once, write-only, and the server names the
    // held row; none typed sends the held reference back, which means "keep
    // it". By reference: the reference, and no password.
    secret_ref: typed ? (d.password ? null : d.held_ref) : ((d.secret_ref || '').trim() || null),
    password: typed && d.password ? d.password : null,
  };
}

async function saveConnection(existing) {
  try {
    const saved = existing
      ? await api(`/api/connections/${existing.id}`, {
        method: 'PUT', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(connectionBody()),
      })
      : await post('/api/connections', connectionBody());
    // Opened from a project's APIs tab: the connection goes into the project
    // and the person lands back there.
    if (S.connAfterSave) {
      const after = S.connAfterSave; S.connAfterSave = null;
      await after(saved);
      return;
    }
    // Land on the object, not back in the list: you almost always want to test
    // the thing you just described.
    await showConnection(saved.id);
    toast(`Connection "${saved.name}" saved.`);
  } catch (e) {
    $('#connection-error').replaceChildren(
      el('div', { class: 'banner warn' }, el('b', {}, 'Not saved'), e.message));
  }
}

/** Contact the connection, once, on an explicit click.
 *
 *  `draft` posts the form as it stands, so the credentials can be confirmed
 *  before anything is written. Without it the saved connection is tested by id. */
async function testConnectionInto(selector, { id = null, draft = false } = {}) {
  const box = $(selector);
  const button = $('#cf-test');
  if (button) button.disabled = true;
  if (box) {
    box.replaceChildren(el('p', { class: 'muted' },
      el('span', { class: 'spinner' }), ' Opening a session…'));
  }
  try {
    const result = draft
      ? await post('/api/connections/test', connectionBody())
      : await post(`/api/connections/${id}/test`, {});
    if (box) {
      box.replaceChildren(el('div', { class: `banner ${WAREHOUSE_TONE[result.status] || 'warn'}` },
        el('b', {}, result.status === 'ok' ? 'Connected' : `Not connected — ${result.status}`),
        result.detail,
        el('div', { class: 'field-note mono' },
          `probe ${result.probe} · `
          + Object.entries(result.context || {}).map(([k, v]) => `${k}=${v}`).join(' '))));
    }
  } catch (e) {
    if (box) {
      box.replaceChildren(el('div', { class: 'banner warn' },
        el('b', {}, 'The test could not run'), e.message));
    }
  } finally {
    if (button) button.disabled = false;
  }
}

/* ── Datasets ──────────────────────────────────────────────── */

/** A dataset's state: can this run, and if not, why not.
 *
 *  Derived from the connection rather than stored, so a credential repaired on
 *  the connection screen fixes every dataset on it without anything being told.
 */
function datasetState(d) {
  if (d.can_preview) {
    return { tone: 'ok', label: 'Runnable',
      detail: `Runs on ${d.connection.name}.` };
  }
  if (d.connection.state === 'missing') {
    return { tone: 'bad', label: 'No connection', detail: d.connection.detail };
  }
  return { tone: 'warn', label: 'Blocked', detail: d.connection.detail };
}

/* ── Datasets ────────────────────────────────────────────────────
 *
 * The same shape as Connections, because they are the same kind of thing: an
 * object with a state and a relationship. What somebody scans for is whether a
 * query can run and what it runs on — the SQL itself is identity, so it sits
 * under the name rather than in a column competing with it.
 */
/* ── Syncs: every sync in the workspace ───────────────────────────
 *
 * A sync belongs to a project, and until now the only way to one was through
 * its project. This is the other door: the same rows, listed together, so
 * "what moves where" is one screen -- the owner's point that the Ingestion
 * Plan only ever works through syncs. Creating one still starts by choosing
 * the project, because the references a sync holds are the project's.
 */
async function showWorkspaceSyncs() {
  leaveForArea('workspace-syncs', '#/syncs');
  S.syncSearch = S.syncSearch || '';

  const ws = $('#workspace');
  ws.hidden = false;
  ws.replaceChildren(el('div', { class: 'workspace' },
    el('p', { class: 'muted' }, el('span', { class: 'spinner' }), ' Reading…')));

  let data;
  try {
    data = await api('/api/syncs');
  } catch (e) {
    if (e.unauthorized) return;
    ws.replaceChildren(el('div', { class: 'workspace' },
      el('div', { class: 'banner warn' }, el('b', {}, 'Could not load'), e.message)));
    return;
  }

  const notReady = data.syncs.filter((s) => !s.ready_to_run).length;
  const canHold = data.projects.filter((p) => p.api_count > 0);

  const render = () => {
    const q = (S.syncSearch || '').trim().toLowerCase();
    const shown = data.syncs.filter((s) => !q
      || `${s.name} ${s.project_name} ${s.api_id} ${s.endpoint_ref || s.endpoint_id} `
        + `${s.destination.name || ''} ${s.destination_table || ''}`.toLowerCase().includes(q));

    ws.replaceChildren(el('div', { class: 'workspace' },
      el('div', { class: 'page-head' },
        el('div', { class: 'page-head-text' },
          el('h1', {}, 'Syncs'),
          el('p', { class: 'page-sub' },
            'What moves where. Each sync is one call to one of a project\'s APIs, '
            + 'landing in a table of that project\'s destination at the record path '
            + 'you confirmed. The Ingestion Plan orders these.')),
        el('div', { class: 'page-actions' },
          el('button', { class: 'btn primary', onclick: () => showSyncFromWorkspace(data) },
            'New sync'))),

      data.syncs.length
        ? el('div', { class: 'toolbar' },
          el('input', {
            type: 'search', class: 'search-input', value: S.syncSearch,
            placeholder: 'Filter by name, project, API, endpoint, destination…',
            'aria-label': 'Filter syncs',
            oninput: (e) => { S.syncSearch = e.target.value; render(); },
          }),
          notReady
            ? el('span', { class: 'status warn' }, `${notReady} not ready`)
            : null,
          el('div', { class: 'spacer' }),
          el('div', { class: 'toolbar-count' }, `${shown.length} of ${data.syncs.length}`))
        : null,

      shown.length
        ? el('table', { class: 'rows' },
          el('thead', {}, el('tr', {},
            el('th', { style: 'width:130px' }, 'Status'),
            el('th', {}, 'Sync'),
            el('th', {}, 'Call'),
            el('th', {}, 'Destination'),
            el('th', { class: 'w-menu' }, ''))),
          el('tbody', {}, shown.map((sy) => {
            const state = sy.ready_to_run
              ? { tone: 'ok', label: 'Ready', detail: 'Everything it needs is linked.' }
              : { tone: 'warn', label: 'Not ready', detail: `Needs ${sy.missing.join(', ')}.` };
            const openProject = async () => {
              S.projectTab = 'syncs';
              await openProject(sy.project_id);
            };
            const openCall = async () => {
              await openProject(sy.project_id);
              await openSync(sy.id);
            };
            return el('tr', {
              class: 'row-link', tabindex: '0', role: 'link',
              'aria-label': `${sy.name}, ${state.label}`,
              onclick: (ev) => { if (!ev.target.closest('button')) openProject(); },
              onkeydown: (ev) => {
                if (ev.key === 'Enter' || ev.key === ' ') { ev.preventDefault(); openProject(); }
              },
            },
              el('td', {},
                statusEl(state),
                sy.ready_to_run ? null
                  : el('div', { class: 'field-note unknown-val' }, `needs ${sy.missing.join(', ')}`)),
              el('td', {},
                el('div', { class: 'cell-name' }, sy.name),
                el('div', { class: 'cell-sub' }, `project · ${sy.project_name}`
                  + (sy.project_status === 'paused' ? ' · paused' : ''))),
              el('td', { class: 'mono' },
                el('div', {}, sy.endpoint_ref || sy.endpoint_id,
                  el('div', { class: 'field-note' }, sy.api_id)),
                sy.state !== 'ok'
                  ? el('span', { class: 'unknown-val cred-missing' }, sy.detail) : null),
              el('td', { class: 'mono' },
                sy.destination.state === 'ok'
                  ? el('div', {}, sy.destination.name,
                    el('div', { class: 'field-note' },
                      sy.destination_table || 'table not set'))
                  : el('span', { class: 'unknown-val' }, sy.destination.detail)),
              el('td', { class: 'w-menu' },
                el('div', { class: 'row-actions' }, rowMenu([
                  { label: 'Open the call', onclick: openCall },
                  { label: 'Open project', onclick: openProject },
                  {
                    label: 'Run',
                    note: sy.ready_to_run ? null : 'not ready',
                    disabled: !sy.ready_to_run || sy.project_status === 'paused',
                    onclick: () => { S.projectId = sy.project_id; runSync(sy); },
                  },
                  {
                    label: 'Delete',
                    danger: true,
                    onclick: async () => {
                      if (!confirm(`Delete sync "${sy.name}" from project "${sy.project_name}"?`)) return;
                      await api(`/api/projects/${sy.project_id}/syncs/${sy.id}`, { method: 'DELETE' });
                      showWorkspaceSyncs();
                      toast(`"${sy.name}" deleted.`);
                    },
                  },
                ]))));
          })))
        : el('div', { class: 'empty' },
          el('div', { class: 'empty-title' },
            data.syncs.length ? 'Nothing matches that filter.' : 'No syncs yet.'),
          el('p', {}, data.syncs.length
            ? 'Clear the search to see them all.'
            : (canHold.length
              ? 'A sync moves what an API call returns into a project\'s destination. '
                + 'Create one: choose the project, then the endpoint and the table.'
              : 'A sync calls one of a project\'s APIs. Open a project, add an API to '
                + 'it, and come back here.')),
          data.syncs.length ? null : el('button', {
            class: 'btn primary', onclick: () => showSyncFromWorkspace(data),
          }, 'New sync')),
      el('div', { id: 'sync-run' })));
  };

  render();
}

/** New sync, from the workspace: choose the project first, then the form the
 *  project's own Syncs tab uses. The references a sync holds are the
 *  project's, so there is no form that skips the choice. */
async function showSyncFromWorkspace(data) {
  const candidates = (data.projects || []).filter((p) => p.api_count > 0);
  if (!candidates.length) {
    toast('No project has an API yet. Open a project and add one first.');
    return;
  }
  let projectId = candidates[0].id;
  if (candidates.length > 1) {
    const choice = prompt(
      'Which project will this sync belong to?\n\n'
      + candidates.map((p) => `  ${p.id}  (${p.api_count} API${p.api_count === 1 ? '' : 's'}`
        + `, ${p.sync_count} sync${p.sync_count === 1 ? '' : 's'}`
        + `${p.destination_id ? `, writes to ${p.destination_id}` : ', no destination yet'})`).join('\n'),
      projectId);
    if (!choice) return;
    projectId = choice.trim();
    if (!candidates.some((p) => p.id === projectId)) {
      toast(`No project "${projectId}" with an API.`);
      return;
    }
  }
  try {
    S.project = await api(`/api/projects/${projectId}`);
  } catch (e) { toast(e.message); return; }
  S.projectId = projectId;
  S.projectTab = 'syncs';
  showSyncForm();
}

async function showWorkspaceDatasets() {
  leaveForArea('workspace-datasets', '#/datasets');
  S.dsSearch = S.dsSearch || '';

  const ws = $('#workspace');
  ws.hidden = false;
  ws.replaceChildren(el('div', { class: 'workspace' },
    el('p', { class: 'muted' }, el('span', { class: 'spinner' }), ' Reading…')));

  let data;
  try {
    data = await api('/api/datasets');
  } catch (e) {
    if (e.unauthorized) return;
    ws.replaceChildren(el('div', { class: 'workspace' },
      el('div', { class: 'banner warn' }, el('b', {}, 'Could not load'), e.message)));
    return;
  }

  const blocked = data.datasets.filter((d) => !d.can_preview).length;

  const render = () => {
    const q = (S.dsSearch || '').trim().toLowerCase();
    const shown = data.datasets.filter((d) => !q
      || `${d.name} ${d.sql} ${d.connection.name || ''}`.toLowerCase().includes(q));

    ws.replaceChildren(el('div', { class: 'workspace' },
      el('div', { class: 'page-head' },
        el('div', { class: 'page-head-text' },
          el('h1', {}, 'Datasets'),
          el('p', { class: 'page-sub' },
            'A saved query, and the connection it runs on. The query is yours; '
            + 'the system and the credential belong to the connection. A preview '
            + `shows at most ${data.preview_limit} rows, whatever the query asks for.`)),
        el('div', { class: 'page-actions' },
          el('button', { class: 'btn primary', onclick: () => showDatasetForm() },
            'New dataset'))),

      data.datasets.length
        ? el('div', { class: 'toolbar' },
          el('input', {
            type: 'search', class: 'search-input', value: S.dsSearch,
            placeholder: 'Filter by name, query, connection…',
            'aria-label': 'Filter datasets',
            oninput: (e) => { S.dsSearch = e.target.value; render(); },
          }),
          blocked
            ? el('span', { class: 'status warn' },
              `${blocked} cannot run`)
            : null,
          el('div', { class: 'spacer' }),
          el('div', { class: 'toolbar-count' },
            `${shown.length} of ${data.datasets.length}`))
        : null,

      data.errors.length
        ? el('div', { class: 'banner warn' },
          el('b', {}, `${data.errors.length} file(s) could not be read`),
          el('div', { class: 'mono', style: 'white-space:pre-wrap' },
            data.errors.join('\n')))
        : null,

      shown.length
        ? el('table', { class: 'rows' },
          el('thead', {}, el('tr', {},
            el('th', { style: 'width:130px' }, 'Status'),
            el('th', {}, 'Dataset'),
            el('th', { style: 'width:200px' }, 'Runs on'),
            el('th', { class: 'w-menu' }, ''))),
          el('tbody', {}, shown.map((d) => {
            const state = datasetState(d);
            const open = () => showDatasetForm(d);
            return el('tr', {
              class: 'row-link', tabindex: '0', role: 'link',
              'aria-label': `${d.name}, ${state.label}`,
              onclick: (ev) => { if (!ev.target.closest('button')) open(); },
              onkeydown: (ev) => {
                if (ev.key === 'Enter' || ev.key === ' ') { ev.preventDefault(); open(); }
              },
            },
              el('td', {}, statusEl(state)),
              el('td', {},
                el('div', { class: 'cell-name' }, d.name),
                el('div', { class: 'cell-sub' }, oneLine(d.sql, 78))),
              el('td', {},
                d.connection.state === 'missing'
                  ? el('span', { class: 'unknown-val' }, d.connection_id)
                  : el('button', {
                    class: 'link-button',
                    onclick: (ev) => {
                      ev.stopPropagation(); showConnection(d.connection_id);
                    },
                  }, d.connection.name)),
              el('td', { class: 'w-menu' },
                el('div', { class: 'row-actions' }, rowMenu([
                  { label: 'Open', onclick: open },
                  {
                    label: 'Preview',
                    note: d.can_preview ? null : 'connection not ready',
                    disabled: !d.can_preview,
                    onclick: () => previewInto('#dataset-preview', { dataset_id: d.id }),
                  },
                  {
                    label: 'Delete',
                    danger: true,
                    onclick: async () => {
                      if (!confirm(`Delete dataset "${d.name}"?\n\n`
                        + 'The query is deleted with it. The connection is '
                        + 'untouched.')) return;
                      await api(`/api/datasets/${d.id}`, { method: 'DELETE' });
                      showWorkspaceDatasets();
                    },
                  },
                ]))));
          })))
        : el('div', { class: 'empty' },
          el('div', { class: 'empty-title' },
            data.datasets.length ? 'Nothing matches that filter.'
              : 'No datasets yet.'),
          el('p', {}, data.datasets.length
            ? 'Clear the search to see all of them.'
            : 'A dataset is a query you save against a connection — it is how a '
              + 'system becomes something a pipeline can read from. You can '
              + 'preview one before saving it.'),
          data.datasets.length ? null : el('button', {
            class: 'btn primary', onclick: () => showDatasetForm(),
          }, 'New dataset')),

      el('div', { id: 'dataset-preview' })));
  };

  render();
}

/** A query on one line, for a table cell. The whole thing is one click away. */
const oneLine = (sql, max = 60) => {
  const flat = (sql || '').replace(/\s+/g, ' ').trim();
  return flat.length > max ? `${flat.slice(0, max - 1)}…` : flat;
};

async function showDatasetForm(existing = null) {
  $('#welcome').hidden = true;
  const ws = $('#workspace');
  ws.hidden = false;

  let connections = [];
  try {
    connections = (await api('/api/connections?direction=source')).connections;
  } catch (e) {
    // Same reason as the connection form: do not draw over the portal.
    if (e.unauthorized) return;
    toast(e.message);
  }

  S.dsDraft = {
    name: (existing && existing.name) || '',
    connection_id: (existing && existing.connection_id)
      || ((connections.find((c) => c.ready_to_query) || connections[0] || {}).id) || '',
    sql: (existing && existing.sql) || '',
  };

  const d = S.dsDraft;
  const chosen = () => connections.find((c) => c.id === d.connection_id) || null;

  const grid = el('div', { class: 'grid' },
    el('label', { for: 'ds-name' }, 'Name'),
    el('div', {},
      el('input', {
        type: 'text', id: 'ds-name', value: d.name, placeholder: 'Customers',
        oninput: (e) => { d.name = e.target.value; },
      }),
      el('div', { class: 'field-note' },
        'Yours to recognise. A filesystem-safe id is derived from it.')),
    el('label', { for: 'ds-connection' }, 'Connection'),
    el('div', {},
      el('select', {
        id: 'ds-connection',
        onchange: (e) => {
          d.connection_id = e.target.value;
          $('#ds-connection-note').replaceChildren(...connectionNote(chosen()));
        },
      }, connections.length
        ? connections.map((c) => el('option', {
          value: c.id, selected: c.id === d.connection_id ? '' : null,
        }, `${c.name} (${c.type})`))
        : [el('option', { value: '' }, '— no connections yet —')]),
      el('div', { class: 'field-note', id: 'ds-connection-note' },
        ...connectionNote(chosen()))),
  );

  ws.replaceChildren(el('div', { class: 'workspace' },
    wsHead(existing ? `Edit ${existing.name}` : 'Create Dataset', 'workspace level'),
    el('p', { class: 'muted' },
      'A query and the connection it runs on. Nothing about the connection is '
      + 'copied here — correcting it there corrects this dataset too.'),
    grid,
    el('div', { style: 'margin-top:16px' },
      el('label', { for: 'ds-sql', class: 'field-label' }, 'Query'),
      el('textarea', {
        id: 'ds-sql', class: 'sql', spellcheck: 'false',
        placeholder: 'SELECT id, name\nFROM analytics.customers',
        oninput: (e) => { d.sql = e.target.value; },
        // Tab indents rather than leaving the field. In a box whose only job is
        // writing SQL, the browser default is the wrong one.
        onkeydown: (e) => {
          if (e.key !== 'Tab') return;
          e.preventDefault();
          const t = e.target;
          const { selectionStart: from, selectionEnd: to } = t;
          t.value = `${t.value.slice(0, from)}  ${t.value.slice(to)}`;
          t.selectionStart = t.selectionEnd = from + 2;
          d.sql = t.value;
        },
      }, d.sql),
      el('div', { class: 'field-note' },
        'One SELECT (or WITH). Several statements separated by semicolons are '
        + 'refused, because a preview that runs two statements is a preview that '
        + 'can write. That check catches mistakes — the real guarantee is the '
        + 'role this connection signs in with, so grant it SELECT only.')),
    el('div', { class: 'actions' },
      el('button', {
        class: 'btn', id: 'ds-preview',
        onclick: () => previewInto('#dataset-form-preview', {
          connection_id: d.connection_id, sql: d.sql,
        }),
      }, 'Preview'),
      el('button', { class: 'btn primary', onclick: () => saveDataset(existing) },
        existing ? 'Save dataset' : 'Create Dataset'),
      el('button', { class: 'btn ghost', onclick: () => showWorkspaceDatasets() },
        'Cancel')),
    el('div', { id: 'dataset-error' }),
    el('div', { id: 'dataset-form-preview' })));
}

function connectionNote(connection) {
  if (!connection) {
    return [el('span', { class: 'cred-missing' },
      'No connection exists yet. Create one first — a dataset is a query on a '
      + 'system, and there is nothing to run it on.')];
  }
  if (!connection.ready_to_query) {
    return [el('span', { class: 'cred-missing' },
      `${connection.name} cannot run a query yet: `
      + (connection.missing_for_query.length
        ? connection.missing_for_query.join(', ')
        : (connection.auth && connection.auth.detail) || 'no credential')
      + '. You can still save the dataset; the preview will stay unavailable.')];
  }
  return [el('span', {}, `Runs on ${connection.name}. `),
    el('span', { class: 'dim mono' },
      Object.entries(connection.config || {}).map(([k, v]) => `${k}=${v}`).join(' '))];
}

async function saveDataset(existing) {
  const d = S.dsDraft;
  const body = { name: d.name, connection_id: d.connection_id, sql: d.sql };
  try {
    const saved = existing
      ? await api(`/api/datasets/${existing.id}`, {
        method: 'PUT', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(body),
      })
      : await post('/api/datasets', body);
    await showWorkspaceDatasets();
    toast(`Dataset "${saved.name}" saved.`);
  } catch (e) {
    $('#dataset-error').replaceChildren(
      el('div', { class: 'banner warn' }, el('b', {}, 'Not saved'), e.message));
  }
}

/** Run the query and render what came back.
 *
 *  `dataset_id` previews a saved dataset; a `connection_id` + `sql` pair
 *  previews what is in the editor right now, which is the step the flow
 *  actually reaches third — before there is anything to save. */
async function previewInto(selector, { dataset_id = null, connection_id = null, sql = '' } = {}) {
  const box = $(selector);
  const button = $('#ds-preview');
  if (button) button.disabled = true;
  if (box) {
    box.replaceChildren(el('p', { class: 'muted' },
      el('span', { class: 'spinner' }), ' Running the query…'));
  }
  try {
    const result = dataset_id
      ? await post(`/api/datasets/${dataset_id}/preview`, {})
      : await post('/api/datasets/preview', { connection_id, sql });
    if (box) box.replaceChildren(previewResult(result));
  } catch (e) {
    // A refusal before anything ran — an unparseable statement, a connection
    // that is gone. It belongs where the query is, not in a toast that vanishes
    // while somebody is still reading it.
    if (box) {
      box.replaceChildren(el('div', { class: 'banner warn' },
        el('b', {}, 'Not run'), e.message));
    }
  } finally {
    if (button) button.disabled = false;
  }
}

function previewResult(result) {
  if (result.status !== 'ok') {
    return el('div', { class: `banner ${WAREHOUSE_TONE[result.status] || 'warn'}` },
      el('b', {}, result.status === 'failed'
        ? 'The warehouse refused the query'
        : `Nothing ran — ${result.status}`),
      // The driver's own message, in full. It is the entire value of the
      // button: a SQL error you cannot read is a SQL error you cannot fix.
      el('div', { class: 'mono', style: 'white-space:pre-wrap' }, result.detail));
  }

  const table = el('table', { class: 'preview' },
    el('thead', {}, el('tr', {}, result.columns.map((c) => el('th', {},
      el('div', { class: 'preview-col-name' }, c.name),
      el('div', { class: 'preview-col-type' }, columnType(c)))))),
    el('tbody', {}, result.rows.map((row) => el('tr', {}, row.map((value) =>
      el('td', {}, value === null
        // Absent and empty are different, and this product does not collapse
        // them anywhere else either.
        ? el('span', { class: 'null' }, 'null')
        : String(value)))))));

  return el('div', {},
    el('div', { class: 'preview-wrap' }, table),
    el('p', { class: 'preview-note' },
      result.truncated
        ? `${result.row_count} rows shown — the query returns more. `
          + `Every preview stops at ${result.limit}, whatever the query asks for.`
        : `${result.row_count} row${result.row_count === 1 ? '' : 's'} — `
          + 'the whole result.'));
}

/** The type as somebody would write it in DDL.
 *
 *  `FIXED` alone cannot tell an identifier from a currency amount, so it carries
 *  its precision and scale — that pair is the whole difference between
 *  NUMBER(38,0) and NUMBER(12,2).
 *
 *  Every other type is where a blanket "show precision and scale" rule goes
 *  wrong. Snowflake reports a timestamp as precision 0, scale 9 — the 9 being
 *  fractional-second digits — and rendering that as `TIMESTAMP_NTZ(0,9)` reads
 *  like a malformed type rather than the ordinary nanosecond timestamp it is.
 *  So the temporal types show their scale alone, and everything else shows
 *  nothing: a bare `TEXT` is the honest rendering of a type that has no
 *  parameters worth printing. */
const SCALED_ONLY = /^(TIME|TIMESTAMP)/;

function columnType(c) {
  const { type, precision, scale } = c;
  if (type === 'FIXED' || type === 'REAL') {
    if (precision === null || precision === undefined) return type;
    return scale === null || scale === undefined
      ? `${type}(${precision})`
      : `${type}(${precision},${scale})`;
  }
  if (SCALED_ONLY.test(type || '') && scale !== null && scale !== undefined) {
    return `${type}(${scale})`;
  }
  return type;
}

/* ---------------------------------------------------------------------------
 * Syncs
 * ------------------------------------------------------------------------- */

/** The landing half of a sync, and -- for a new one -- which call it is.
 *
 *  A sync's values are filled in on the endpoint page, where they can be
 *  previewed; this form owns the name, the API and endpoint of a new sync,
 *  and where the records go. Editing an existing sync here changes only the
 *  landing: the call is opened from the Syncs tab. */
function showSyncForm(existing = null) {
  $('#welcome').hidden = true;
  const ws = $('#workspace');
  ws.hidden = false;
  const p = S.project;
  // A sync calls through one of the project's connections (0019 §3.5): only a
  // membership with a connection and an API with endpoint definitions.
  const members = (p.members || []).filter((m) => m.state === 'available' && m.connection);
  S.syncDraft = existing
    ? {
      name: existing.name || '',
      api_id: existing.api_id, endpoint_id: existing.endpoint_id,
      connection_id: existing.connection_id || '',
      destination_id: existing.destination_id || '',
      record_path: existing.record_path || '',
      destination_table: existing.destination_table || '',
    }
    : {
      name: '',
      api_id: (members[0] || {}).api_id || '', endpoint_id: '',
      connection_id: (members[0] || {}).connection_id || '',
      // The project's destination, when it has one: nine syncs in ten land
      // there, and a draft is one click away from a table anyway.
      destination_id: (p.destination && p.destination.state !== 'missing')
        ? p.destination.destination_id : '',
      record_path: '',
      destination_table: '',
    };
  const d = S.syncDraft;
  S.connEndpoints = S.connEndpoints || {};

  // Only this project's destinations. Choosing another project's warehouse is
  // refused by the service too; not offering it is the honest interface.
  const choices = (p.destinations || []).filter((x) => x.state !== 'missing');

  const endpointBox = el('div', {});
  const renderEndpoints = () => {
    const list = S.connEndpoints[d.api_id];
    if (!d.api_id) {
      endpointBox.replaceChildren(el('p', { class: 'muted' }, 'Choose an API first.'));
      return;
    }
    if (!list) {
      endpointBox.replaceChildren(el('p', { class: 'muted' },
        el('span', { class: 'spinner' }), ' Reading operations…'));
      api(`/api/apis/${encodeURIComponent(d.api_id)}/endpoints?limit=1000`)
        .then((data) => { S.connEndpoints[d.api_id] = data.endpoints; renderEndpoints(); })
        .catch((e) => endpointBox.replaceChildren(el('div', { class: 'banner warn' },
          el('b', {}, 'Could not read the operations'), e.message)));
      return;
    }
    // Only the operations the connection is for; empty means every operation.
    const member = members.find((m) => m.connection_id === d.connection_id);
    const selected = new Set((member && member.connection.endpoints) || []);
    const offered = selected.size ? list.filter((x) => selected.has(x.id)) : list;
    endpointBox.replaceChildren(
      el('select', {
        id: 'sy-endpoint',
        onchange: (e) => {
          d.endpoint_id = e.target.value;
          const picked = list.find((x) => x.id === d.endpoint_id);
          if (!d.name && picked) d.name = `${picked.method} ${picked.path}`;
          if (!d.destination_table && d.endpoint_id) d.destination_table = d.endpoint_id.toLowerCase();
          $('#sy-name').value = d.name; $('#sy-table').value = d.destination_table;
        },
      },
      el('option', { value: '', selected: d.endpoint_id ? null : '' }, '— choose —'),
      ...offered.map((x) => el('option', {
        value: x.id, selected: x.id === d.endpoint_id ? '' : null,
      }, `${x.method} ${x.path}${x.summary ? ` — ${x.summary}` : ''}`))),
      el('div', { class: 'field-note' },
        'The values it sends are filled in on the endpoint page after it is created; '
        + 'a sync with none inherits every default, which is common.'));
  };

  const callRows = existing
    ? [
      el('label', {}, 'Call'),
      el('div', {},
        el('div', { class: 'mono' }, existing.endpoint_ref || existing.endpoint_id,
          el('span', { class: 'dim' }, ` · ${existing.api_id}`)),
        el('div', { class: 'field-note' },
          'Its values, credential and preview are on the endpoint page. ',
          el('button', { class: 'btn ghost', style: 'padding:1px 8px',
            onclick: () => openSync(existing.id) }, 'Open the call'))),
    ]
    : [
      el('label', {}, 'API connection'),
      el('div', {},
        el('select', {
          id: 'sy-api',
          onchange: (e) => {
            const m = members.find((x) => x.connection_id === e.target.value);
            d.connection_id = e.target.value;
            d.api_id = m ? m.api_id : '';
            d.endpoint_id = '';
            renderEndpoints();
          },
        }, ...members.map((m) => el('option', {
          value: m.connection_id, selected: m.connection_id === d.connection_id ? '' : null,
        }, `${m.connection.name} — ${m.api_id}`))),
        el('div', { class: 'field-note' },
          members.length
            ? 'One of this project\'s API connections: the API and the key the call presents.'
            : 'This project has no API connection with endpoint definitions. Add one under APIs first.')),
      el('label', {}, 'Endpoint'),
      endpointBox,
    ];

  const grid = el('div', { class: 'grid' },
    el('label', { for: 'sy-name' }, 'Name'),
    el('div', {},
      el('input', {
        type: 'text', id: 'sy-name', value: d.name, placeholder: 'Charge points nightly',
        oninput: (e) => { d.name = e.target.value; },
      })),
    ...callRows,
    el('label', {}, 'Destination'),
    el('div', {},
      el('select', {
        id: 'sy-dest',
        onchange: (e) => { d.destination_id = e.target.value; },
      },
      el('option', { value: '', selected: d.destination_id ? null : '' },
        '— none yet: a draft —'),
      choices.map((x) => el('option', {
        value: x.destination_id, selected: x.destination_id === d.destination_id ? '' : null,
      }, `${x.name} (${x.type})`))),
      el('div', { class: 'field-note' },
        choices.length
          ? 'This project\'s destination connection. The sync stores the reference; '
            + 'no account, warehouse or credential is copied into it.'
          : 'This project has no destination yet. Add one and it will appear here.')),
    el('label', { for: 'sy-record' }, 'Record path'),
    el('div', {},
      el('input', {
        type: 'text', id: 'sy-record', value: d.record_path, placeholder: '$.data',
        oninput: (e) => { d.record_path = e.target.value; },
      }),
      el('div', { class: 'field-note' },
        'Which records to move, in $.a[].b notation. Your decision: '
        + 'Forge API nominates candidates with caveats and does not choose one. '
        + 'Leave blank until you have confirmed it.')),
    el('label', { for: 'sy-table' }, 'Destination table'),
    el('div', {},
      el('input', {
        type: 'text', id: 'sy-table', value: d.destination_table,
        placeholder: 'RAW.PUBLIC.CHARGE_POINTS',
        oninput: (e) => { d.destination_table = e.target.value; },
      }),
      el('div', { class: 'field-note' },
        'NAME, SCHEMA.NAME or DATABASE.SCHEMA.NAME. Created if it does not '
        + 'exist, with the record in a VARIANT column plus provenance — no '
        + 'schema is inferred from your data.')),
  );
  if (!existing) renderEndpoints();

  ws.replaceChildren(el('div', { class: 'workspace' },
    el('div', { class: 'ws-head' },
      el('div', { class: 'ws-title' },
        existing ? `Where ${existing.name} lands` : 'New sync'),
      el('div', { class: 'ws-sub' }, p.name)),
    el('p', { class: 'muted' },
      existing
        ? 'The destination, the table and the record path. Nothing runs when this is saved.'
        : 'Which call, and where its records land. Nothing runs when this is saved.'),
    grid,
    el('div', { class: 'actions' },
      el('button', { class: 'btn primary', onclick: () => saveSync(existing) },
        existing ? 'Save' : 'Create sync'),
      el('button', { class: 'btn ghost', onclick: showProjectOverview }, 'Cancel')),
    el('div', { id: 'sync-error' })));
}

/** Run a sync: one request to the API, one write to the destination.
 *
 * Confirmed first, because it is the one action in Forge API that both
 * spends request budget against a provider AND writes to somebody's warehouse.
 */
async function runSync(sy) {
  const mode = confirm(
    `Run "${sy.name}"?\n\n`
    + `This sends a real request to ${sy.api_id || 'the API'} and writes `
    + `the result into ${sy.destination_table || 'the destination table'}.\n\n`
    + 'OK = replace (truncate the table first)\n'
    + 'Cancel = append (add to what is there)')
    ? 'replace' : 'append';

  const box = $('#sync-run');
  if (box) box.replaceChildren(el('p', { class: 'muted' }, `Running ${sy.name}…`));
  try {
    const r = await post(`/api/projects/${S.projectId}/syncs/${sy.id}/run`, { mode });
    const load = r.load;
    if (box) {
      box.replaceChildren(el('div', { class: `banner ${load.loaded ? 'ok' : 'warn'}` },
        el('b', {}, `${sy.name}: ${load.status}`),
        load.detail,
        el('div', { class: 'field-note mono' },
          `${load.rows_offered} record(s) extracted at ${sy.record_path} · `
          + `${load.rows_loaded} written · mode ${load.mode} · run ${r.run_id}`)));
    }
  } catch (e) {
    if (box) {
      box.replaceChildren(el('div', { class: 'banner warn' },
        el('b', {}, 'The sync did not run'), e.message));
    }
  }
}

async function saveSync(existing) {
  const d = S.syncDraft;
  const body = {
    name: d.name,
    destination_id: d.destination_id || null,
    record_path: d.record_path || null,
    destination_table: d.destination_table || null,
  };
  try {
    if (existing) {
      await api(`/api/projects/${S.projectId}/syncs/${existing.id}`, {
        method: 'PUT', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(body),
      });
    } else {
      if (!d.endpoint_id) throw new Error('choose the endpoint this sync calls');
      await post(`/api/projects/${S.projectId}/syncs`,
        { ...body, api_id: d.api_id, endpoint_id: d.endpoint_id, connection_id: d.connection_id || null });
    }
    S.project = await api(`/api/projects/${S.projectId}`);
    S.projectTab = 'syncs';
    showProjectOverview();
    toast(`Sync "${d.name}" saved${d.destination_id ? '' : ' as a draft: no destination yet'}.`);
  } catch (e) {
    $('#sync-error').replaceChildren(
      el('div', { class: 'banner warn' }, el('b', {}, 'Not saved'), e.message));
  }
}

/* ── Add API ───────────────────────────────────────────────────
 *
 * Two paths. From Library adds a reference to an API already in Forge API.
 *  New API reads a specification it does not, proposes a configuration
 * from it, and creates the API once a person has confirmed it.
 *
 * The second path never silently widens what may be called at runtime: the
 * hosts come from the servers the document declares, and they have to be
 * approved before anything is written.
 */

function addApiTabs(active) {
  return el('div', { class: 'tabs' },
    el('button', {
      class: 'tab' + (active === 'library' ? ' on' : ''),
      onclick: () => showAddApi(),
    }, 'From Library'),
    el('button', {
      class: 'tab' + (active === 'new' ? ' on' : ''),
      onclick: () => showNewApi(),
    }, 'From a document'),
    // The third way in. Three of the five partner integrations Forge API
    // was measured against have no OpenAPI description and two are SOAP; until
    // this existed they could not be entered at all.
    el('button', {
      class: 'tab' + (active === 'manual' ? ' on' : ''),
      onclick: () => showManualApi(),
    }, 'Describe by hand'));
}

/** Create an API from what a person knows, with no document to read.
 *
 *  `build` is a catalog entry from the Store, as `/api/store/<key>/build`
 *  describes it: everything the queue knows is filled in beside where it came
 *  from, and the two things it never knows — where requests go, and what the
 *  operations are — are left for the person. The application's owner building
 *  one this way vouches for it and the listing becomes its; anybody else gets
 *  an API of their own, with the same fields filled in. */
function showManualApi(build = null) {
  $('#welcome').hidden = true;
  const ws = $('#workspace');
  ws.hidden = false;
  const owner = Boolean(build) && canCurate();
  const auth = (build && build.auth) || {};

  const f = {};
  const row = (id, label, control, note) => {
    f[id] = control;
    return [
      el('label', { for: `ma-${id}` }, label),
      el('div', {}, control, note ? el('div', { class: 'field-note dim' }, note) : null),
    ];
  };
  const field = (id, label, placeholder, note, value = '', extra = {}) => row(id, label,
    el('input', { type: 'text', id: `ma-${id}`, placeholder, value: value || '', ...extra }),
    note);
  const select = (id, label, options, value, note) => row(id, label,
    el('select', { id: `ma-${id}` }, ...options.map(([v, text]) =>
      el('option', { value: v, selected: v === value ? '' : null }, text))),
    note);

  // The hosts follow the base URL until somebody edits them by hand: the one
  // host requests go to is the usual answer, and typing it twice is how a typo
  // gets into an allowlist.
  let hostsTouched = false;
  const syncHosts = () => {
    if (hostsTouched) return;
    try { f.hosts.value = new URL(f.base_url.value.trim()).hostname; } catch (e) { /* not a URL yet */ }
  };

  /** `GET /v1/things  a summary`, one per line. */
  const endpointLines = () => f.endpoints.value.split('\n')
    .map((line) => line.trim()).filter(Boolean)
    .map((line) => {
      const m = line.match(/^([A-Za-z]+)\s+(\S+)(?:\s+(.*))?$/);
      return m
        ? { method: m[1].toUpperCase(), path: m[2], summary: m[3] || null }
        : { method: 'GET', path: line, summary: null };
    });

  const submit = async () => {
    const v = (k) => (f[k] ? f[k].value.trim() : '');
    if (!v('api_id') || !v('name') || !v('base_url')) {
      toast('An API needs an id, a name and a base URL.'); return;
    }
    if (!$('#ma-approve').checked) {
      toast('Approve the hosts this API may contact before creating it.'); return;
    }
    const payload = {
      api_id: v('api_id'),
      name: v('name'),
      provider: v('provider') || 'unknown',
      base_url: v('base_url'),
      allowed_hosts: v('hosts').split(',').map((h) => h.trim()).filter(Boolean),
      tier: 'C',
      auth_mode: v('auth_mode') || 'none',
      auth_header_name: v('auth_header') || null,
      auth_query_param: v('auth_query') || null,
      auth_secret_ref: v('auth_secret') || null,
      auth_required: false,
      documentation_url: v('documentation_url') || null,
      max_requests: Number(v('max_requests')) || 20,
      min_interval_seconds: Number(v('interval')) || 1.0,
      notes: v('notes') || null,
      approved_hosts: true,
    };
    const endpoints = endpointLines();
    try {
      if (owner) {
        const result = await post(`/api/store/${encodeURIComponent(build.key)}/build`,
          { ...payload, endpoints });
        const n = ((result.created || {}).endpoints || []).length;
        toast(n
          ? `${result.name} is in the Store with ${n} endpoint${n === 1 ? '' : 's'}.`
          : `${result.name} is built and vouched for. It reaches the shelf when it has an `
            + 'endpoint — add one from its endpoints screen.', { sticky: !n });
        await showListingInfo(build.key);
        return;
      }
      const created = await post('/api/apis/manual', { ...payload, project: S.projectId });
      for (const ep of endpoints) {
        await post(`/api/apis/${encodeURIComponent(created.api_id)}/endpoints`, ep);
      }
      if (S.projectId) {
        S.project = await api(`/api/projects/${S.projectId}`);
        renderProjectNav();
      }
      toast(`API "${created.name}" created.`
        + (endpoints.length ? ` ${endpoints.length} endpoint(s) described by hand.`
          : ' Add its endpoints by hand.'));
      await selectApi(created.api_id);
    } catch (e) {
      toast(e.message, { sticky: true });
    }
  };

  const link = (url) => el('a', { href: url, target: '_blank', rel: 'noopener' }, url);
  const fromStore = build ? el('div', { class: 'banner info' },
    el('b', {}, `From the Store: ${build.name}`),
    ' What the queue knows is filled in. The base URL is not: the catalog\'s website (',
    build.url ? link(build.url) : 'none',
    ') is where people read about this API, not where requests are sent. The '
    + 'documentation says where that is: ',
    build.documentation_url ? link(build.documentation_url) : 'no documentation URL',
    owner ? '. Building it here vouches for it, and the listing becomes this API\'s.'
      : '. The API you build here is yours; the Store\'s owner decides what the Store offers.')
    : null;

  const authNote = build
    ? `The listing says ${auth.listing_says ? `"${auth.listing_says}"` : 'nothing'}`
      + ` (${auth.basis_words || BASIS_LABELS.unknown})${auth.note ? ` — ${auth.note}` : ''}.`
    : 'How a credential travels. It is named by reference below; the value is read from '
      + 'the environment at request time and never enters this form.';

  const endpointsBox = el('textarea', {
    id: 'ma-endpoints', rows: 4, class: 'endpoint-lines',
    placeholder: 'GET /v1/things  a summary\nGET /v1/things/{id}',
  });

  ws.replaceChildren(el('div', { class: 'workspace' },
    el('div', { class: 'ws-head' },
      el('div', { class: 'ws-title' }, build ? `Build ${build.name} by hand` : 'Describe an API by hand'),
      el('div', { class: 'ws-sub' }, build
        ? (owner ? `from the Store's queue · ${build.key}` : `from the Store · ${build.key}`)
        : (S.projectId ? `to ${S.project ? S.project.name : S.projectId}` : 'to the corpus'))),
    build ? null : addApiTabs('manual'),
    fromStore,
    el('p', { class: 'muted' },
      'For an API with no OpenAPI document — a SOAP service, an undocumented '
      + 'partner endpoint, anything a person knows and no file describes. '
      + 'Everything entered here is recorded as an operator assertion, so it '
      + 'never gets mistaken later for something a provider stated.'),
    el('div', { class: 'grid' },
      ...field('api_id', 'API id *', 'yardi_residentdata',
        'Lowercase letters, digits and underscores. Becomes corpus/<id>/.',
        build ? build.api_id : ''),
      ...field('name', 'Name *', 'Yardi ResidentData', null, build ? build.name : ''),
      ...field('provider', 'Provider', 'yardi', null, build ? build.provider : ''),
      ...field('base_url', 'Base URL *', 'https://api.example.com',
        build ? 'Read it off the documentation. Requests are sent here; nothing else on this '
          + 'screen decides that.' : null,
        '', { oninput: syncHosts }),
      ...field('hosts', 'Allowed hosts', 'api.example.com',
        'Comma separated. The only hosts a request may ever be sent to; '
        + 'anything else fails closed.', '', { oninput: () => { hostsTouched = true; } }),
      ...field('documentation_url', 'Documentation', 'https://developer.example.com/docs',
        null, build ? (build.documentation_url || '') : ''),
      ...select('auth_mode', 'Authentication', [
        ['none', 'none — sent unauthenticated'],
        ['api_key_header', 'API key in a header'],
        ['api_key_query', 'API key in a query parameter'],
        ['bearer', 'bearer token'],
      ], auth.mode || 'none', authNote),
      ...field('auth_header', 'Header name', 'X-API-Key',
        'For an API key in a header. Authorization for a bearer token.',
        auth.header_name || ''),
      ...field('auth_query', 'Query parameter', 'api_key',
        'For an API key in the query string.', auth.query_param || ''),
      ...field('auth_secret', 'Credential reference', 'my_api/api-key',
        'A reference, never a value: resolved from the environment at request time.',
        auth.secret_ref || ''),
      ...field('max_requests', 'Request budget', '20',
        'The run aborts at this many rather than throttling.', '20'),
      ...field('interval', 'Min seconds between requests', '1.0', '', '1.0'),
      ...field('notes', 'Notes', 'SOAP. Credentials travel inside the envelope.',
        null, build ? build.notes : ''),
      ...row('endpoints', 'First endpoints', endpointsBox,
        'One per line: METHOD /path, then a summary if you like. Each becomes an '
        + 'endpoint described by hand; more can be added from the endpoints screen.'
        + (owner ? ' With at least one the API is on the shelf; with none it waits in '
          + 'the queue as "needs endpoints".' : ''))),
    el('label', { class: 'approve' },
      el('input', { type: 'checkbox', id: 'ma-approve' }),
      ' I have read the hosts above and approve them for runtime execution'),
    learnPanel(['protocol', 'authentication', 'credentials', 'hosts', 'budget'],
      { title: 'New to this? What each of these decides' }),
    el('div', { class: 'actions' },
      el('button', { class: 'btn primary', onclick: submit },
        owner ? 'Build it and vouch for it' : 'Create API'),
      el('button', { class: 'btn ghost', onclick: () => (build ? showListingInfo(build.key) : showAddApi()) },
        'Cancel'))));
}

/** Add an API already held here. A reference; nothing is copied. */
async function showAddApi() {
  $('#welcome').hidden = true;
  const ws = $('#workspace');
  ws.hidden = false;
  ws.replaceChildren(el('div', { class: 'workspace' },
    el('p', { class: 'muted' }, 'Loading…')));

  // What a project imports is an API connection (0019 §3.5): the API, the
  // scheme, the key, the operations. The library is the second way in, kept
  // for an API that has no connection yet: adding it resolves to the
  // workspace's connection when there is one, makes a `none` connection when
  // the API declares no authentication, and otherwise adds the membership as
  // one still needing a connection.
  const [conns, mine] = await Promise.all([
    api('/api/connections?direction=api'),
    api('/api/library/mine?kind=corpus&sort=name'),
  ]);
  const apis = mine.apis.map((a) => ({ ...a, id: a.api_id }));
  const members = S.project ? S.project.members : [];
  const inProject = new Set(members.map((m) => m.connection_id).filter(Boolean));
  const apisInProject = new Set(members.map((m) => m.api_id));
  const available = (conns.connections || []).filter((c) => !inProject.has(c.id));

  const addConnection = async (c) => {
    try {
      S.project = await post(`/api/projects/${S.projectId}/apis`, { connection_id: c.id });
      renderProjectNav();
      S.projectTab = 'apis';
      showProjectOverview();
      toast(`${c.name} added to ${S.project.name}.`);
    } catch (e) { toast(e.message, { sticky: true }); }
  };
  const addApi = async (a) => {
    try {
      S.project = await post(`/api/projects/${S.projectId}/apis`, { api_id: a.id });
      renderProjectNav();
      S.projectTab = 'apis';
      showProjectOverview();
      const member = (S.project.members || []).find((m) => m.api_id === a.id);
      toast(member && member.state === 'no_connection'
        ? `${a.id} added; it still needs an API connection — its key goes on the connection.`
        : `${a.id} added to ${S.project.name}.`, { sticky: Boolean(member && member.state === 'no_connection') });
    } catch (e) { toast(e.message, { sticky: true }); }
  };

  ws.replaceChildren(el('div', { class: 'workspace' },
    el('div', { class: 'ws-head' },
      el('div', { class: 'ws-title' }, 'Add API connection'),
      el('div', { class: 'ws-sub' },
        `to ${S.project ? S.project.name : S.projectId}`)),
    addApiTabs('library'),
    el('p', { class: 'muted' },
      'A project calls an API through a connection: the API, the scheme its requests '
      + 'carry, the key — typed, or a reference to a Secret — and which of its '
      + 'operations that key is for. Adding one stores a reference to it; nothing is copied.'),
    el('div', { class: 'actions' },
      el('button', { class: 'btn primary', onclick: () => showNewApiConnection(null) },
        '+ New API connection')),
    el('h3', {}, 'API connections in this workspace'),
    available.length
      ? el('table', { class: 'rows' },
        el('thead', {}, el('tr', {},
          el('th', {}, 'connection'), el('th', {}, 'API'), el('th', {}, 'scheme'),
          el('th', {}, 'operations'), el('th', {}, ''))),
        el('tbody', {}, available.map((c) => el('tr', {},
          el('td', {}, c.name,
            c.description ? el('div', { class: 'field-note' }, c.description) : null),
          el('td', { class: 'mono' }, c.api || (c.config || {}).api || '?'),
          el('td', { class: 'mono' }, c.sends || '—'),
          el('td', {}, (c.endpoints || []).length
            ? `${c.endpoints.length} operation${c.endpoints.length === 1 ? '' : 's'}`
            : 'every operation'),
          el('td', {}, el('button', { class: 'btn', onclick: () => addConnection(c) }, 'add'))))))
      : el('p', { class: 'muted' },
        (conns.connections || []).length
          ? 'Every API connection in this workspace is already in this project.'
          : 'No API connection in this workspace yet. Create one above.'),
    el('h3', {}, 'Or an API from your library'),
    el('p', { class: 'muted' },
      'An API with no connection here yet. Adding it takes the workspace\'s connection '
      + 'for it when there is exactly one, makes a connection with no authentication '
      + 'when the API declares none, and otherwise adds it as needing a connection. ',
      el('button', { class: 'link-button', onclick: () => showApis('store') },
        'Not here? Take it from the Store first'),
      ' — a catalog entry with no endpoints has to be built from its documentation '
      + 'before a project can use it.'),
    el('table', { class: 'rows' },
      el('thead', {}, el('tr', {},
        el('th', {}, 'API'), el('th', {}, 'provider'), el('th', {}, 'endpoints'),
        el('th', {}, 'declares'), el('th', {}, ''))),
      el('tbody', {}, apis.map((a) => el('tr', {},
        el('td', {}, a.id, a.name ? el('div', { class: 'field-note' }, a.name) : null),
        el('td', {}, a.provider || el('span', { class: 'unknown-val' }, 'unknown')),
        el('td', {},
          a.error
            ? el('span', { class: 'cred-missing' }, 'entry does not load')
            : String(a.endpoint_count),
          !a.error && !a.endpoint_count
            ? el('div', { class: 'field-note' },
              'no endpoints imported; bench import first')
            : null),
        el('td', { class: 'mono' },
          a.declared_scheme ? a.declared_scheme.type : (a.auth ? credCell(a.auth) : '')),
        el('td', {}, apisInProject.has(a.id)
          ? el('span', { class: 'muted' }, 'in this project')
          : el('button', {
            class: 'btn', disabled: a.error ? true : null,
            onclick: () => addApi(a),
          }, 'add')))))),
    el('div', { class: 'actions' },
      el('button', { class: 'btn ghost', onclick: showProjectOverview }, '← back to project')),
  ));
}

/** Step 1 of New API: what to read. */
function showNewApi() {
  $('#welcome').hidden = true;
  const ws = $('#workspace');
  ws.hidden = false;
  ws.replaceChildren(el('div', { class: 'workspace' },
    el('div', { class: 'ws-head' },
      el('div', { class: 'ws-title' }, 'Add API'),
      el('div', { class: 'ws-sub' },
        `to ${S.project ? S.project.name : S.projectId}`)),
    addApiTabs('new'),
    el('p', { class: 'muted' },
      'Point this at an OpenAPI description. Forge API reads it, shows you what '
      + 'it found, and proposes a configuration — nothing is created until you confirm it.'),

    el('div', { class: 'grid' },
      el('label', { for: 'new-api-name' }, 'API name'),
      el('div', {},
        el('input', { type: 'text', id: 'new-api-name',
          placeholder: 'left blank, the specification\'s own title is used' }),
        el('div', { class: 'field-note' },
          'The display name. A filesystem-safe id is derived from it and shown for '
          + 'you to correct before anything is written.')),

      el('label', { for: 'new-api-url' }, 'OpenAPI specification'),
      el('div', {},
        el('input', { type: 'text', id: 'new-api-url',
          placeholder: 'https://example.com/openapi.json',
          oninput: renderSpecSource }),
        el('div', { class: 'or-rule' }, el('span', {}, 'or')),
        el('div', { class: 'file-pick' },
          // A real button rather than a styled <label for>: every button rule
          // in the stylesheet is scoped `button.btn`, so a label wearing the
          // class renders as bare text — which is exactly what it did.
          el('button', {
            class: 'btn', type: 'button',
            onclick: () => $('#new-api-file').click(),
          }, 'Choose JSON/YAML file'),
          el('input', {
            type: 'file', id: 'new-api-file', accept: '.json,.yaml,.yml',
            style: 'display:none',
            onchange: (e) => { S.specFile = e.target.files[0] || null; renderSpecSource(); },
          }),
          el('span', { id: 'spec-file-name', class: 'muted' })),
        el('div', { class: 'field-note' },
          'JSON or YAML, OpenAPI 3.x or Swagger 2.0. Use one source, not both. '
          + 'A file is read from its contents, so its name and where it sits on your '
          + 'machine are never sent and never recorded.'),
        el('div', { class: 'field-note' },
          'A specification is frequently served from a different host than the API '
          + 'itself, which is fine either way — reading a description of an API is not '
          + 'permission to call one.'),
        el('div', { id: 'spec-source-note' })),
    ),
    el('div', { class: 'actions' },
      el('button', { class: 'btn primary', id: 'analyze-btn', onclick: doAnalyze },
        'Analyze API'),
      el('button', { class: 'btn ghost', onclick: showProjectOverview }, 'Cancel')),
    el('div', { id: 'analyze-box' }),
  ));
  renderSpecSource();
}

const bytesLabel = (n) =>
  n < 1024 ? `${n} B` : n < 1024 * 1024 ? `${(n / 1024).toFixed(1)} KB`
    : `${(n / 1024 / 1024).toFixed(1)} MB`;

/** Which source is selected, and whether that is a usable answer.
 *
 * Two sources filled is not resolved by preferring one: which one was meant is
 * genuinely unknown, and silently analysing the URL while a file sits selected
 * is how somebody creates an API from a document they did not intend.
 */
function specSource() {
  const url = ($('#new-api-url')?.value || '').trim();
  if (url && S.specFile) return { state: 'both' };
  if (url) return { state: 'url', url };
  if (S.specFile) return { state: 'file' };
  return { state: 'none' };
}

function renderSpecSource() {
  const name = $('#spec-file-name');
  if (name) {
    name.replaceChildren();
    if (S.specFile) {
      append(name,
        el('code', {}, S.specFile.name), ` · ${bytesLabel(S.specFile.size)} `,
        el('button', {
          class: 'btn ghost', style: 'padding:1px 8px;margin-left:6px',
          onclick: () => {
            S.specFile = null;
            const input = $('#new-api-file');
            if (input) input.value = '';
            renderSpecSource();
          },
        }, 'clear'));
    }
  }

  const source = specSource();
  const note = $('#spec-source-note');
  if (note) {
    note.replaceChildren();
    if (source.state === 'both') {
      note.append(el('div', { class: 'banner warn' },
        el('b', {}, 'Two sources given'),
        'Use a URL or a file, not both. Clear one of them — Forge API will not '
        + 'pick for you, because which document you meant is not something it can know.'));
    }
  }
  const button = $('#analyze-btn');
  if (button) button.disabled = source.state === 'none' || source.state === 'both';
}

async function doAnalyze() {
  const source = specSource();
  if (source.state === 'none') {
    toast('Give a specification URL, or choose a JSON/YAML file.');
    return;
  }
  if (source.state === 'both') {
    toast('Use one source, not both. Clear the URL or the file.');
    return;
  }
  const name = $('#new-api-name').value.trim();
  const box = $('#analyze-box');
  box.replaceChildren(el('p', { class: 'muted' },
    el('span', { class: 'spinner' }),
    source.state === 'url'
      ? ' Fetching and reading the specification…'
      : ' Reading the specification…'));

  try {
    // Both branches end at the same handler, because from the bytes onward the
    // backend runs one implementation.
    S.draft = source.state === 'url'
      ? await post('/api/apis/analyze', { url: source.url, name: name || null })
      : await api(
        `/api/apis/analyze/upload${name ? `?name=${encodeURIComponent(name)}` : ''}`,
        { method: 'POST', body: S.specFile });
    box.replaceChildren(reviewCard(S.draft));
  } catch (e) {
    box.replaceChildren(el('div', { class: 'banner blocked' },
      el('b', {}, 'The specification could not be used'), String(e.message)));
  }
}

/** How a proposed value was arrived at. Defaults must look like defaults. */
const ORIGIN_LABEL = {
  detected: { cls: 'spec', title: 'read straight out of the specification' },
  proposed: { cls: 'heuristic', title: 'derived from what the specification declared' },
  default: { cls: 'operator', title: 'Forge API\'s default — the document said nothing' },
  user: { cls: 'operator', title: 'you supplied it' },
};

function origin(o) {
  const shape = ORIGIN_LABEL[o] || ORIGIN_LABEL.default;
  return el('span', { class: `basis ${shape.cls}`, title: shape.title }, o);
}

/** Step 2 of New API: what was found, what is proposed, and the boundary. */
function reviewCard(draft) {
  const a = draft.analysis;
  const p = draft.proposal;
  const card = el('div', {});

  // -- what the document says --------------------------------------------
  card.append(el('h3', {}, 'Detected'));
  card.append(el('p', { class: 'muted' },
    draft.spec_uri
      ? ['fetched from ', el('code', {}, draft.spec_uri)]
      // No filename: it never left the browser, so there is none to show.
      : ['uploaded document · ', bytesLabel(draft.byte_length), ' · ',
        el('code', {}, draft.media_type)]));
  if (a.warnings.length) {
    for (const w of a.warnings) {
      card.append(el('div', { class: 'banner warn' }, w));
    }
  }
  card.append(el('dl', { class: 'kv' },
    el('dt', {}, 'OpenAPI version'), el('dd', {}, a.openapi_version),
    el('dt', {}, 'title'), el('dd', {}, a.title || el('span', { class: 'unknown-val' }, 'not declared')),
    el('dt', {}, 'API version'), el('dd', {}, a.api_version || el('span', { class: 'unknown-val' }, 'not declared')),
    el('dt', {}, 'operations'), el('dd', {},
      `${a.operation_count} across ${a.path_count} path(s)`
      + (Object.keys(a.methods).length
        ? ` · ${Object.entries(a.methods).map(([m, n]) => `${m} ${n}`).join(', ')}` : '')),
    el('dt', {}, 'servers'), el('dd', {},
      a.servers.length
        ? a.servers.map((s) => el('div', {}, s))
        : el('span', { class: 'unknown-val' }, 'none declared')),
    el('dt', {}, 'security'), el('dd', {},
      a.security_schemes.length
        ? a.security_schemes.map((s) => el('div', {},
          `${s.name}: ${s.type}${s.scheme ? ` (${s.scheme})` : ''} — `,
          el('span', { class: s.support === 'supported' ? '' : 'unknown-val' }, s.support)))
        : el('span', { class: 'unknown-val' }, 'none declared')),
  ));

  // -- the proposal -------------------------------------------------------
  card.append(el('h3', {}, 'Proposed configuration'));
  card.append(el('p', { class: 'muted' },
    'Every value below says how it was arrived at. Anything marked ',
    origin('default'), ' is Forge API\'s choice, not the provider\'s.'));

  const grid = el('div', { class: 'grid' });
  const row = (label, node, note) => {
    grid.append(el('label', {}, label));
    grid.append(el('div', {}, node, note ? el('div', { class: 'field-note' }, note) : null));
  };

  row('Display name',
    el('input', { type: 'text', id: 'cfg-name', value: p.name.value }),
    [origin(p.name.origin), ' ', p.name.note || '']);
  row('API id',
    el('input', { type: 'text', id: 'cfg-api-id', value: p.api_id.value }),
    [origin(p.api_id.origin),
      ' the directory and URL name. Lowercase, digits and underscores; an id already '
      + 'in Forge API is refused rather than overwritten.']);

  // Server choice. It reaches every endpoint's `operation.server`, which
  // outranks base_url in the planner — so choosing here actually decides where
  // requests go, rather than being contradicted by the endpoint files.
  if (p.servers.length > 1) {
    const sel = el('select', { id: 'cfg-server' },
      p.servers.map((s, i) => el('option',
        { value: s, selected: i === 0 ? '' : null }, s)));
    row('Server', sel,
      [origin('detected'),
        ` the document declares ${p.servers.length} servers. The one you pick becomes `
        + 'the base URL and the root of every imported endpoint.']);
  } else {
    row('Base URL',
      el('input', { type: 'text', id: 'cfg-base-url', value: p.base_url.value }),
      [origin(p.base_url.origin), ' ', p.base_url.note || '']);
  }

  const auth = p.auth;
  row('Authentication',
    el('div', { class: 'mono' }, auth.mode.value),
    [origin(auth.mode.origin), ' ', auth.mode.note || '']);
  if (auth.secret_ref.value) {
    row('Credential reference',
      el('div', { class: 'mono' }, auth.secret_ref.value),
      [origin(auth.secret_ref.origin), ' ', auth.secret_ref.note || '']);
  }

  row('Request budget',
    el('div', {},
      el('input', { type: 'text', id: 'cfg-max-requests',
        value: String(p.budget.max_requests.value), style: 'width:80px' }),
      ' requests, minimum ',
      el('input', { type: 'text', id: 'cfg-interval',
        value: String(p.budget.min_interval_seconds.value), style: 'width:80px' }),
      ' s apart'),
    [origin('default'),
      ' a hard cap. The runtime aborts rather than throttles when it is reached.']);

  card.append(grid);

  if (!auth.executable) {
    card.append(el('div', { class: 'banner warn' },
      el('b', {}, 'Authentication detected, not supported for execution'),
      auth.note));
  } else if (auth.secret_ref.value) {
    card.append(el('div', { class: 'banner info' },
      el('b', {}, `Credential required: ${auth.secret_ref.value}`),
      auth.note,
      auth.env_var
        ? el('div', { class: 'field-note' },
          `Export $${auth.env_var} before starting Forge API. Until then requests `
          + 'go out unauthenticated and whatever comes back is the observation.')
        : null));
  }

  // -- which operations to bring in --------------------------------------
  //
  // Everything the document declares is imported either way; this chooses what
  // is *enabled*. Deselecting writes bench.yaml's `disabled`, so the surface
  // audit can still report what the provider documents against what we call.
  const ops = draft.operations || [];
  if (ops.length) {
    S.draftSelection = new Set(ops.map((o) => o.id));
    card.append(el('h3', {}, 'Endpoints'));
    card.append(el('p', { class: 'muted' },
      `This document declares ${ops.length} operation${ops.length === 1 ? '' : 's'}. `
      + 'Choose the ones this project will actually call. The rest stay on disk '
      + 'and stay counted — they are simply switched off, and you can turn any of '
      + 'them back on later.'));

    const count = el('span', { class: 'dim' });
    const list = el('div', { class: 'op-picker' });
    const sync = () => {
      count.textContent =
        `${S.draftSelection.size} of ${ops.length} selected`;
    };
    for (const op of ops) {
      const box = el('input', {
        type: 'checkbox', checked: true,
        onchange: (e) => {
          if (e.target.checked) S.draftSelection.add(op.id);
          else S.draftSelection.delete(op.id);
          sync();
        },
      });
      list.append(el('label', { class: 'op-row' + (op.deprecated ? ' dep' : '') },
        box,
        el('span', { class: `method ${op.method}` }, op.method),
        el('span', { class: 'op-path' }, op.path),
        op.summary ? el('span', { class: 'op-sum' }, op.summary) : null));
    }
    const setAll = (on) => {
      S.draftSelection = new Set(on ? ops.map((o) => o.id) : []);
      for (const box of list.querySelectorAll('input')) box.checked = on;
      sync();
    };
    card.append(el('div', { class: 'actions', style: 'margin:6px 0 8px' },
      el('button', { class: 'btn ghost', onclick: () => setAll(true) }, 'Select all'),
      el('button', { class: 'btn ghost', onclick: () => setAll(false) }, 'Select none'),
      count));
    card.append(list);
    sync();
    if (ops.length > 50) {
      card.append(el('div', { class: 'banner info' },
        el('b', {}, `${ops.length} operations is a menu, not an instruction`),
        'Importing every one of them is how a project ends up with hundreds of '
        + 'endpoints nobody chose. Narrowing now costs nothing later — the '
        + 'definitions stay on disk either way.'));
    }
  }

  // -- the security boundary ---------------------------------------------
  card.append(el('h3', {}, 'Security boundary'));
  card.append(el('p', { class: 'muted' },
    'The only hosts a request may be sent to. Read from the servers the document '
    + 'declares — not from where the specification itself was downloaded, because '
    + 'fetching a description of an API grants nothing at runtime. A request to any '
    + 'other host fails closed.'));
  card.append(el('div', { class: 'grid' },
    el('label', { for: 'cfg-hosts' }, 'Allowed hosts'),
    el('div', {},
      el('input', { type: 'text', id: 'cfg-hosts',
        value: (p.allowed_hosts.value || []).join(', ') }),
      el('div', { class: 'field-note' },
        origin(p.allowed_hosts.origin), ' ', p.allowed_hosts.note || '',
        ' Comma separated; edit deliberately.'))));
  card.append(el('label', { class: 'approve' },
    el('input', { type: 'checkbox', id: 'cfg-approve' }),
    ' I have read the hosts above and approve them for runtime execution'));

  card.append(el('div', { id: 'check-box' }));
  card.append(el('div', { class: 'actions' },
    el('button', { class: 'btn', onclick: doCheckDraft }, 'Check before creating'),
    el('button', { class: 'btn primary', onclick: doCreateApi }, 'Create API'),
    el('button', {
      class: 'btn ghost',
      onclick: async () => {
        await post(`/api/apis/analyze/${draft.draft_id}/discard`, {});
        S.draft = null;
        showNewApi();
      },
    }, 'Cancel')));
  return card;
}

/** The review form as a configuration. One reading, so the check and Create
 *  cannot disagree about what the person is confirming. */
function reviewConfig(draft) {
  const value = (id) => ($(`#${id}`) ? $(`#${id}`).value.trim() : '');
  const server = $('#cfg-server') ? $('#cfg-server').value : value('cfg-base-url');
  return {
    api_id: value('cfg-api-id'),
    name: value('cfg-name'),
    provider: draft.proposal.provider.value,
    base_url: server,
    server,
    tier: draft.proposal.tier.value,
    allowed_hosts: value('cfg-hosts').split(',').map((h) => h.trim()).filter(Boolean),
    auth_mode: draft.proposal.auth.mode.value,
    auth_secret_ref: draft.proposal.auth.secret_ref.value,
    auth_header_name: draft.proposal.auth.header_name.value,
    auth_query_param: draft.proposal.auth.query_param.value,
    auth_required: draft.proposal.auth.required.value,
    max_requests: Number(value('cfg-max-requests')),
    min_interval_seconds: Number(value('cfg-interval')),
    approved_hosts: $('#cfg-approve') ? $('#cfg-approve').checked : false,
  };
}

/** What this configuration would leave unsendable — said before the button.
 *
 *  Proposal 0016 §8. The server runs the same import Create would, into a
 *  scratch directory it throws away, and reads it with the same funnel the API
 *  screen uses. Nothing is created and nothing is sent; the person presses
 *  Create knowing, instead of finding out on the next screen. */
async function doCheckDraft() {
  const draft = S.draft;
  if (!draft) { toast('Analyze a specification first.'); return; }
  const box = $('#check-box');
  box.replaceChildren(el('p', { class: 'muted' },
    el('span', { class: 'spinner' }), ' Importing into a scratch directory and reading it…'));
  try {
    const result = await post(`/api/apis/analyze/${draft.draft_id}/check`, {
      config: reviewConfig(draft),
      selected_endpoints: S.draftSelection ? [...S.draftSelection] : null,
    });
    box.replaceChildren(checkCard(result));
  } catch (e) {
    box.replaceChildren(el('div', { class: 'banner blocked' }, String(e.message)));
  }
}

function checkCard(result) {
  const card = el('div', { class: 'card' },
    el('h4', {}, 'Before you create it'),
    el('p', {}, result.sentence));
  // The fields read against each other. Each is a flag on something the
  // person can still edit above; none of them is repaired for them.
  if (result.findings.length) {
    card.append(diagnosisList(result.findings, ''));
  }
  // The funnel over the staged import: what the API screen would show.
  if (result.surface && result.surface.blocked) {
    card.append(
      el('h4', { style: 'margin-top:var(--s5)' }, 'What is missing, and who can supply it'),
      diagnosisList(result.surface.blocked_diagnosis, 'nothing blocked'));
  }
  card.append(el('p', { class: 'muted' },
    'Nothing was created and nothing was sent. Edit the fields above and check again, '
    + 'or create it as it is — a blocked endpoint stays in the corpus and its '
    + 'documentation stays investigable.'));
  return card;
}

async function doCreateApi() {
  const draft = S.draft;
  if (!draft) { toast('Analyze a specification first.'); return; }
  const config = reviewConfig(draft);

  const box = $('#analyze-box');
  const busy = el('p', { class: 'muted' },
    el('span', { class: 'spinner' }), ' Creating the API and importing its endpoints…');
  box.append(busy);
  try {
    const created = await post('/api/apis', {
      draft_id: draft.draft_id,
      config,
      project: S.projectId,
      // `null`, not an empty array: "the client did not choose" and "the client
      // chose nothing" are different, and only the first should mean "all".
      selected_endpoints: S.draftSelection ? [...S.draftSelection] : null,
    });
    S.draftSelection = null;
    S.draft = null;
    S.project = await api(`/api/projects/${S.projectId}`);
    renderProjectNav();

    box.replaceChildren(el('div', { class: 'card' },
      el('h4', {}, 'API created'),
      el('dl', { class: 'kv' },
        el('dt', {}, 'name'), el('dd', {}, created.name),
        el('dt', {}, 'id'), el('dd', {}, created.api_id),
        el('dt', {}, 'endpoints'), el('dd', {},
          `${created.endpoint_count} imported`,
          created.disabled_count
            ? `, ${created.disabled_count} left switched off`
            : ''),
        el('dt', {}, 'specification'), el('dd', {},
          created.spec_uri
            || 'uploaded document, stored content-addressed in the corpus'),
        el('dt', {}, 'artifact'), el('dd', {}, created.artifact_id)),
      // What will not send, and whom to ask, on the screen the person is
      // already looking at — not on the one they would have to go and find.
      created.diagnosis
        ? el('div', { style: 'margin:var(--s4) 0' },
          el('p', {}, created.diagnosis.sentence),
          created.diagnosis.blocked
            ? diagnosisList(created.diagnosis.blocked_diagnosis, '')
            : null)
        : null,
      el('p', { class: 'muted' },
        'It is now an API like any other: the same loader reads it, the same planner '
        + 'builds its requests and the same evidence tree records them.'),
      el('div', { class: 'actions' },
        el('button', {
          class: 'btn primary', onclick: () => selectApi(created.api_id),
        }, 'Open API'),
        el('button', { class: 'btn ghost', onclick: showProjectOverview },
          '← back to project'))));
    toast(`${created.name} created — ${created.endpoint_count} endpoints imported.`);
  } catch (e) {
    busy.remove();
    box.append(el('div', { class: 'banner blocked' },
      el('b', {}, 'The API was not created'), String(e.message),
      el('div', { class: 'field-note' },
        'Nothing was kept: a failure part-way through removes whatever it had written.')));
  }
}

/* ── the corpus, as a browsable list ───────────────────────── */

async function loadApis() {
  const list = $('#api-list');
  let data;
  try {
    data = await api('/api/apis');
  } catch (e) {
    // Left in place, not auto-hidden: the catalog is the entry point, and an
    // empty sidebar with no explanation is the state that reads as "the site
    // is broken and I cannot navigate".
    list.replaceChildren(el('div', { class: 'banner blocked', style: 'margin:8px' },
      el('b', {}, 'Cannot reach the Forge API backend'),
      e.message,
      el('div', { style: 'margin-top:8px' },
        el('button', { class: 'btn', onclick: () => location.reload() }, 'Retry'))));
    throw e;
  }
  S.apis = data.apis;
  list.replaceChildren();

  for (const a of S.apis) {
    if (a.error) {
      list.append(el('div', { class: 'api-item' },
        el('span', { class: 'name' }, a.id),
        el('span', { class: 'meta cred-missing' }, 'invalid: ' + a.error)));
      continue;
    }
    // Three states, never two. `no key` and `key state unknown` send an
    // operator to two different places, and a boolean can only say one of them.
    const cred = credState(a.auth);
    list.append(el('button', {
      class: 'api-item' + (a.id === S.apiId ? ' active' : ''),
      // The visible label lives in nested spans, so the button needs its own
      // name: without one it is anonymous to a screen reader.
      'aria-label': `${a.id}, ${a.endpoint_count} endpoints`
        + (cred.flag ? `, credential ${cred.status}` : ''),
      'aria-current': a.id === S.apiId ? 'true' : null,
      onclick: () => selectApi(a.id),
    },
      el('span', { class: 'name' }, a.id),
      el('span', { class: 'meta' + (cred.flag ? ' cred-missing' : '') },
        `${a.endpoint_count} ep`,
        a.specifications.length > 1 ? ` · ${a.specifications.length} specs` : '',
        a.run_count ? ` · ${a.run_count} runs` : '',
        cred.flag ? ` · ${cred.short}` : ''),
    ));
  }
}

async function selectApi(apiId) {
  S.apiId = apiId;
  S.endpointId = null;
  S.targetId = null;
  S.detail = null;
  S.syncId = null;
  S.syncName = null;
  S.offset = 0;
  S.query = '';
  S.methods = new Set();
  S.api = await api(`/api/apis/${apiId}`);
  $('#endpoint-search').value = '';
  $('#endpoint-pane').hidden = false;
  $('#endpoint-pane-title').textContent = `${apiId} · endpoints`;
  // The left column keeps showing whatever context we came in through: a
  // project's members, or the library. Re-deriving it from the corpus here
  // would silently drop the user out of their project.
  if (S.view === 'project') {
    renderProjectNav();
  } else {
    // Reached from Home — a recent run, or an API that needs attention. What
    // is now on screen is the corpus, so the area marked in the column has to
    // be the corpus too: leaving `Home` highlighted over a list of APIs marks
    // a place the user is no longer standing.
    S.view = 'library';
    navHead();
    await loadApis();
  }
  await loadEndpoints();
  renderMethodFilters();
  await showApiOverview();
  location.hash = S.projectId ? `#/p/${S.projectId}/a/${apiId}` : `#/${apiId}`;
  crumbs();
}

function crumbs() {
  const c = $('#crumbs');
  c.replaceChildren();
  if (S.projectId) {
    c.append(el('b', {}, S.project ? S.project.name : S.projectId));
    if (S.apiId) c.append(' / ');
  }
  if (!S.apiId) return;
  c.append(el('b', {}, S.apiId));
  if (S.detail) {
    c.append(' / ', el('span', { class: `method ${S.detail.operation.method}` },
      S.detail.operation.method), ' ', S.detail.operation.path);
  }
  if (S.syncName) {
    c.append(' / ', el('span', { class: 'saved-chip' }, S.syncName));
  }
}

/* ── endpoint explorer ─────────────────────────────────────── */

function renderMethodFilters() {
  const box = $('#method-filters');
  box.replaceChildren();
  const methods = S.api?.methods ? Object.keys(S.api.methods) : [];
  if (methods.length < 2) return;
  for (const m of methods) {
    box.append(el('button', {
      class: 'chip' + (S.methods.has(m) ? ' on' : ''),
      onclick: () => {
        S.methods.has(m) ? S.methods.delete(m) : S.methods.add(m);
        S.offset = 0;
        renderMethodFilters();
        loadEndpoints();
      },
    }, `${m} ${S.api.methods[m]}`));
  }
}

async function loadEndpoints(append = false) {
  const params = new URLSearchParams({ offset: S.offset, limit: S.limit });
  if (S.query) params.set('q', S.query);
  for (const m of S.methods) params.append('method', m);

  const data = await api(`/api/apis/${S.apiId}/endpoints?${params}`);
  S.matched = data.matched;
  S.total = data.total;
  S.endpoints = append ? S.endpoints.concat(data.endpoints) : data.endpoints;
  renderEndpoints();
}

function renderEndpoints() {
  const list = $('#endpoint-list');
  if (S.offset === 0) list.replaceChildren();

  // Only the current window is in the DOM. Elexon has 318 endpoints and the
  // browser should never hold all of them at once just because it could.
  const start = list.childElementCount;
  for (const e of S.endpoints.slice(start)) {
    list.append(el('button', {
      class: 'endpoint-item' + (e.id === S.endpointId ? ' active' : '')
        + (e.disabled ? ' disabled' : ''),
      'aria-label': `${e.method} ${e.path}${e.disabled ? ' (disabled)' : ''}`,
      'aria-current': e.id === S.endpointId ? 'true' : null,
      'data-endpoint-id': e.id,
      onclick: () => openEndpoint(e.id),
      title: e.disabled ? 'disabled in bench.yaml — still fully inspectable' : '',
    },
      el('span', { class: `method ${e.method}` }, e.method),
      el('span', {},
        el('span', { class: 'path' }, e.path),
        e.summary ? el('span', { class: 'sum' }, e.summary) : null,
        // A compact signal so 318 endpoints can be scanned for the ones whose
        // authentication needs attention. `unknown` is left blank rather than
        // marked: it is the common state and a badge on every row is noise.
        e.security_state && e.security_state !== 'unknown'
          ? el('span', { class: `sec-tag ${e.security_state}` },
            (SECURITY_STATE[e.security_state] || {}).label || e.security_state)
          : null),
    ));
  }

  $('#endpoint-count').textContent =
    `${list.childElementCount} of ${S.matched} shown · ${S.total} defined`;

  const more = $('#endpoint-more');
  more.replaceChildren();
  if (list.childElementCount < S.matched) {
    more.append(el('button', {
      class: 'btn ghost', onclick: () => { S.offset += S.limit; loadEndpoints(true); },
    }, `Load ${Math.min(S.limit, S.matched - list.childElementCount)} more`));
  }
}

let searchTimer;
$('#endpoint-search').addEventListener('input', (ev) => {
  S.query = ev.target.value.trim();
  S.offset = 0;
  clearTimeout(searchTimer);
  searchTimer = setTimeout(() => loadEndpoints(), 130);
});

/* ── API overview ──────────────────────────────────────────── */

/** The funnel. Its whole job is keeping five reasons for "no data" apart. */
function surfaceCard(s) {
  const rows = [
    funnelRow('documented', s.documented, s.documented_basis),
    funnelRow('acquired', s.acquired,
      `${s.acquired_artifacts} specification artifact(s) in the corpus`),
    funnelRow('imported', s.imported, 'endpoint definitions on disk'),
    funnelRow('constructible', s.constructible, 'the planner can build a full request'),
    funnelRow('blocked', s.blocked,
      s.blocked
        ? `${s.blocked_diagnosis.length} reason(s), written out below with who can `
          + 'lift each one'
        : 'nothing blocked', s.blocked ? 'warn' : null),
    funnelRow('requested', s.requested, `${s.never_requested} never tried`),
    funnelRow('http success', s.http_success, 'some request returned 2xx'),
    funnelRow('returned data', s.returned_data, 'a 2xx payload held record candidates',
      s.returned_data ? 'ok' : null),
    funnelRow('returned empty', s.returned_empty,
      'answered 2xx with a payload containing no records — a fact about the data'),
    funnelRow('not counted', s.data_uncounted,
      'answered 2xx and nobody inspected the payload. NOT the same as "no data"',
      s.data_uncounted ? 'warn' : null),
    funnelRow('structurally understood', s.structurally_understood,
      'the inspector characterised the body'),
    funnelRow('unresolved', s.unresolved, 'something is unaccounted for',
      s.unresolved ? 'bad' : null),
  ];

  const card = el('div', { class: 'card' },
    el('h4', {}, 'Surface funnel'),
    el('table', { class: 'rows ladder' }, el('tbody', {}, rows)));

  if (s.acquisition_gap > 0) {
    card.append(el('div', { class: 'banner warn' },
      el('b', {}, `Acquisition gap: ${s.acquisition_gap} operation(s) documented but not acquired`),
      s.acquisition_gap_note
      || 'The provider documents more than the corpus holds. This is not "the endpoint '
      + 'does not work" — it is "we never fetched the specification".'));
  }
  // The part the funnel could never say. A count tells somebody that endpoints
  // are stuck; this tells them which parameter, on which endpoint, and whom to
  // ask — which is the only version of this screen they can act on.
  if (s.blocked) {
    card.append(
      el('h4', { style: 'margin-top:var(--s5)' }, 'What is missing, and who can supply it'),
      diagnosisList(s.blocked_diagnosis, 'nothing blocked'));
  }

  const cred = credState(s.credential);
  if (cred.flag) {
    card.append(el('div', { class: `banner ${cred.tone}` },
      el('b', {}, `Credential ${cred.label}: ${credRef(s.credential)}`),
      cred.status === 'unresolved'
        ? 'The secret provider could not answer. Whether a credential exists is UNKNOWN — '
          + 'the funnel below cannot be read as "we have no key".'
        : s.credential.authentication.required
          ? 'Runtime is blocked for this API. Nothing below the "requested" row can move '
            + 'until it is set.'
          : 'This API is configured to proceed without one. Note that a provider may still '
            + 'refuse — check the observed statuses rather than this flag.',
      el('br', {}), el('span', { class: 'dim' }, s.credential.credential.detail)));
  }
  return card;
}

/** Diagnose by the pattern, not by one request.
 *
 *  A wrong base URL and a wrong parameter both look like a failed request;
 *  one endpoint cannot tell them apart and six can. The server picks the
 *  sample, sends it through the same planner, budget and recorder as any
 *  run, and states a conclusion with the evidence under it. */
async function doSanityCheck() {
  const box = $('#sanity-box');
  box.replaceChildren(el('div', { class: 'card' },
    el('p', { class: 'muted' }, el('span', { class: 'spinner' }),
      ' Sending a small batch and reading the pattern…')));
  try {
    const result = await post(`/api/apis/${S.apiId}/test`, { project: S.projectId || null });
    box.replaceChildren(sanityCard(result));
  } catch (e) {
    box.replaceChildren(el('div', { class: 'banner blocked' },
      el('b', {}, 'The test could not run'), String(e.message)));
  }
}

function sanityCard(r) {
  const v = r.verdict;
  const tone = { bad: 'blocked', warn: 'warn', ok: 'ok', unknown: 'info' }[v.tone] || 'info';
  const card = el('div', { class: 'card' },
    el('h4', {}, 'What the pattern says'),
    el('div', { class: `banner ${tone}` },
      el('b', {}, v.sentence),
      v.fix,
      el('div', { class: 'field-note' },
        'Who can fix this: ', el('b', { style: 'display:inline' }, v.audience_label),
        ` · ${r.requests_spent} request(s) sent`,
        r.run_id ? [' · run ', el('code', {}, r.run_id)] : null,
        v.evidence_note ? ` · ${v.evidence_note}` : '')));
  // A verdict that rests on block reasons rather than on responses shows them
  // in the same words as everywhere else.
  if (v.blocked_diagnosis && v.blocked_diagnosis.length) {
    card.append(diagnosisList(v.blocked_diagnosis, ''));
  }
  if (r.evidence.length) {
    card.append(el('table', { class: 'rows' },
      el('thead', {}, el('tr', {},
        el('th', {}, 'endpoint'), el('th', {}, 'status'),
        el('th', {}, 'answered with'), el('th', {}, 'note'))),
      el('tbody', {}, r.evidence.map((e) => el('tr', {},
        el('td', { class: 'mono' }, `${e.method} ${e.path}`),
        el('td', { class: 'mono' }, e.status === null ? '—' : String(e.status)),
        el('td', { class: 'dim' }, e.answered_with || '—'),
        el('td', { class: 'dim' }, e.note || ''))))));
  }
  card.append(el('p', { class: 'muted' },
    'A conclusion drawn from the pattern across a small sample, with the responses '
    + 'recorded as evidence. It is not a green tick: it says what the sample can say.'));
  return card;
}

async function showApiOverview() {
  const [o, surface] = await Promise.all([
    api(`/api/apis/${S.apiId}/overview`),
    api(`/api/apis/${S.apiId}/surface`),
  ]);
  S.surface = surface;
  const a = S.api;
  $('#welcome').hidden = true;
  const ws = $('#workspace');
  ws.hidden = false;
  ws.replaceChildren(el('div', { class: 'workspace' },
    el('div', { class: 'ws-head' },
      el('div', { class: 'ws-title' }, a.name),
      el('div', { class: 'ws-sub' },
        `${a.provider} · tier ${a.tier} · ${a.environment} · ${a.base_url}`)),

    a.notes ? el('div', { class: 'banner info' }, a.notes) : null,

    // Proposal 0016 §4.2. Primary when something is stuck or nothing has ever
    // been tried, because that is when "is the base URL even right" is the
    // question; quiet otherwise.
    el('div', { class: 'actions', style: 'margin:var(--s3) 0' },
      el('button', {
        class: 'btn' + ((surface.blocked || !surface.requested) ? ' primary' : ''),
        onclick: doSanityCheck,
      }, 'Test this API'),
      el('span', { class: 'muted' },
        'Sends a handful of requests within the budget and reads the pattern across them.')),
    el('div', { id: 'sanity-box' }),

    surfaceCard(surface),

    el('div', { class: 'split' },
      el('div', { class: 'card' },
        el('h4', {}, 'Surface'),
        el('dl', { class: 'kv' },
          el('dt', {}, 'Endpoints'), el('dd', {}, String(o.endpoint_count)),
          el('dt', {}, 'Investigated'), el('dd', {}, String(o.investigated_count)),
          el('dt', {}, 'Runs'), el('dd', {}, String(o.run_count)),
          el('dt', {}, 'Requests recorded'), el('dd', {}, String(o.request_count)),
          el('dt', {}, 'Last run'), el('dd', {}, o.last_run || 'never'),
        )),
      targetsCard(a),
      el('div', { class: 'card' },
        el('h4', {}, 'Access'),
        el('dl', { class: 'kv' },
          el('dt', {}, 'Authentication'), el('dd', {},
            a.auth.authentication.configured
              ? `${a.auth.authentication.mode}, `
                + (a.auth.authentication.required ? 'required' : 'optional')
              : 'not configured for this API'),
          el('dt', {}, 'Credential'), el('dd', {}, credCell(a.auth)),
          el('dt', {}, 'Methods allowed'), el('dd', {}, a.allowed_methods.join(', ')),
          el('dt', {}, 'Hosts allowed'), el('dd', {}, a.allowed_hosts.join(', ')),
          el('dt', {}, 'Budget'), el('dd', {},
            `${a.budget.max_requests} req, ≥${a.budget.min_interval_seconds}s apart`),
        )),
    ),

    el('h3', {}, 'Specifications'),
    a.specifications.length
      ? el('table', { class: 'rows' },
        el('thead', {}, el('tr', {},
          el('th', {}, 'artifact'), el('th', {}, 'kind'),
          el('th', {}, 'bytes'), el('th', {}, 'uri'))),
        el('tbody', {}, a.specifications.map((s) => el('tr', {},
          el('td', {}, s.artifact_id.slice(0, 16) + '…'),
          el('td', {}, s.kind),
          el('td', {}, String(s.byte_length)),
          el('td', {}, s.uri || 'unknown')))))
      : el('p', { class: 'muted' }, 'No acquired specification.'),

    el('h3', {}, 'Observed at runtime'),
    el('p', { class: 'muted' },
      'Counts of what happened, across every recorded run. Not conclusions about the API.'),
    el('div', { class: 'split' },
      el('div', { class: 'card' },
        el('h4', {}, 'Top response structure per observation'),
        countTable(o.observed_shapes, 'nothing observed yet')),
      el('div', { class: 'card' },
        el('h4', {}, 'HTTP statuses seen'),
        countTable(o.observed_statuses, 'nothing observed yet'))),
    el('div', { class: 'split' },
      el('div', { class: 'card' },
        el('h4', {}, 'Experiment outcomes'),
        countTable(o.observation_outcomes, 'no experiments run yet')),
      el('div', { class: 'card' },
        el('h4', {}, 'Blocked reasons'),
        diagnosisList(o.blocked_diagnosis, 'nothing blocked'))),

    el('h3', {}, 'Declared behaviour across endpoints'),
    el('p', { class: 'muted' },
      'How many endpoints have each behaviour stated, and on what basis. This counts '
      + 'what documents claim — it establishes nothing about the API.'),
    el('table', { class: 'rows' },
      el('thead', {}, el('tr', {}, el('th', {}, 'property'), el('th', {}, 'basis counts'))),
      el('tbody', {}, Object.entries(o.declared_summary).map(([k, counts]) =>
        el('tr', {},
          el('td', {}, k),
          el('td', {}, Object.entries(counts).map(([b, n]) =>
            el('span', { style: 'margin-right:8px' }, basis(b), ' ', String(n)))))))),
  ));
  crumbs();
}

function countTable(obj, empty) {
  const entries = Object.entries(obj || {});
  if (!entries.length) return el('p', { class: 'muted' }, empty);
  return el('table', { class: 'rows' }, el('tbody', {}, entries.map(([k, v]) =>
    el('tr', {}, el('td', {}, k), el('td', {}, String(v))))));
}

/* ── endpoint workspace ────────────────────────────────────── */

async function openEndpoint(endpointId, saved = null) {
  S.endpointId = endpointId;
  if (saved) S.targetId = saved.target_id || null;
  const q = new URLSearchParams();
  if (S.targetId) q.set('target', S.targetId);
  // The project is context, not identity: a query parameter, so the endpoint
  // keeps one URL whichever project you reached it through.
  if (S.projectId) q.set('project', S.projectId);
  S.detail = await api(`/api/apis/${S.apiId}/endpoints/${endpointId}`
    + (q.toString() ? `?${q}` : ''));

  // A sync fills the caller layer and nothing else. Every value it does not
  // mention is still resolved by the planner from the layers below, which is
  // why an empty override set is a perfectly ordinary sync.
  S.syncId = saved ? saved.id : null;
  S.syncName = saved ? saved.name : null;
  // The connection the call goes through: the sync's, else the one of the
  // project's that is for this operation when there is exactly one (0019
  // §3.5). Several, or none: no selection, and the page says which.
  const offered = S.detail.credentials || {};
  S.connectionId = (saved && saved.connection_id) || offered.default || null;
  S.values = saved ? { ...saved.parameters } : {};
  S.headers = saved
    ? Object.entries(saved.headers || {}).map(([name, value]) => ({ name, value }))
    : [];
  S.accept = (saved && saved.accept) || S.detail.runtime.accept;
  S.experiments = new Set(saved && saved.experiments && saved.experiments.length
    ? saved.experiments : ['basic', 'shape']);
  S.expSettings = saved ? { ...(saved.experiment_config || {}) } : {};
  S.lastRun = null;
  S.compareWith = null;
  S.tab = 'request';
  location.hash = S.projectId
    ? (saved ? `#/p/${S.projectId}/s/${saved.id}`
      : `#/p/${S.projectId}/a/${S.apiId}/${endpointId}`)
    : `#/${S.apiId}/${endpointId}`;
  renderEndpoints();
  renderWorkspace();
  crumbs();
}

/** Open a sync's call: the same workspace, with the caller layer restored. */
async function openSync(syncId) {
  let saved;
  try {
    saved = await api(`/api/projects/${S.projectId}/syncs/${syncId}`);
  } catch (e) { toast(e.message); return; }

  if (saved.state === 'api_missing' || saved.state === 'endpoint_missing') {
    // The intent survives; what it points at does not. Say so rather than
    // opening an empty workspace or quietly dropping the sync.
    toast(saved.detail, { sticky: true });
    return;
  }
  if (S.apiId !== saved.api_id) await selectApi(saved.api_id);
  await openEndpoint(saved.endpoint_id, saved);
  if (saved.state === 'target_missing') toast(saved.detail, { sticky: true });
}

function renderWorkspace() {
  const d = S.detail;
  $('#welcome').hidden = true;
  const ws = $('#workspace');
  ws.hidden = false;

  const tabs = [
    ['request', 'Request'],
    ['state', 'State'],
    ['documentation', 'Documentation'],
    ['experiments', `Experiments`],
    ['response', 'Result'],
    ['history', 'History'],
  ];

  ws.replaceChildren(el('div', { class: 'workspace' },
    el('div', { class: 'ws-head' },
      el('div', { class: 'ws-title' },
        el('span', { class: `method ${d.operation.method}` }, d.operation.method),
        d.operation.path),
      el('div', { class: 'ws-sub' },
        d.operation.summary || 'no summary in the specification'),
      el('div', { class: 'ws-sub mono' },
        d.target.base_url,
        el('span', { class: 'dim' }, `  ← ${d.target.server_source}`)),
    ),
    targetSelector(d.api.targets, async (id) => {
      S.targetId = id;
      // Re-fetch: the credential state, the effective root and every value the
      // planner would send can all differ per connection, and showing a stale
      // one is how a preview stops matching the request it describes.
      await openEndpoint(S.endpointId);
    }),
    callBanner(d),
    d.disabled ? el('div', { class: 'banner warn' },
      el('b', {}, 'Disabled for batch runs'),
      'This endpoint is excluded from `--all` by bench.yaml. It remains fully '
      + 'inspectable and can still be executed from here.') : null,

    el('div', { class: 'tabs' }, tabs.map(([id, label]) =>
      el('button', {
        class: 'tab' + (S.tab === id ? ' on' : ''),
        onclick: () => { S.tab = id; renderWorkspace(); },
      }, label))),

    el('div', { id: 'tab-body' }),
  ));

  const body = $('#tab-body');
  if (S.tab === 'request') body.replaceChildren(...requestTab(d));
  else if (S.tab === 'state') body.replaceChildren(...stateTab(d));
  else if (S.tab === 'documentation') body.replaceChildren(...docTab(d));
  else if (S.tab === 'experiments') body.replaceChildren(...experimentsTab(d));
  else if (S.tab === 'response') body.replaceChildren(...resultTab());
  else if (S.tab === 'history') { body.replaceChildren(el('p', { class: 'muted' }, 'Loading…')); loadHistory(); }
}

/* ── credentials ───────────────────────────────────────────────
 *
 * A credential has three states and the UI renders three. `absent` and
 * `unresolved` are different problems with different next actions — "export the
 * variable" versus "the secret provider could not answer" — and merging them
 * would send an operator to add a key that may already be there. The value
 * itself never arrives here: the API hands over a status, a reason and a
 * reference, and there is nowhere in that payload for a secret to sit.
 */

const CRED = {
  present: { tone: 'info', label: 'available', short: 'key set', flag: false },
  absent: { tone: 'blocked', label: 'missing', short: 'no key', flag: true },
  unresolved: { tone: 'warn', label: 'state unknown', short: 'key unknown', flag: true },
};

function credState(auth) {
  const status = (auth.credential && auth.credential.status) || 'absent';
  const shape = CRED[status] || CRED.absent;
  // An API that declares no authentication has no credential problem to report.
  const flag = shape.flag && auth.authentication.configured;
  return { status, ...shape, flag };
}

/** The reference, never the value. */
function credRef(auth) {
  const c = auth.credential || {};
  return c.secret_ref || (c.env_var ? `env:${c.env_var}` : 'no reference declared');
}

function credCell(auth) {
  if (!auth.authentication.configured) return 'none required';
  const c = credState(auth);
  return el('span', { class: c.status === 'present' ? '' : 'unknown-val' },
    `${credRef(auth)} — ${c.status}`);
}

/** Pick a connection. Absent for an API that declares none. */
function targetSelector(targets, onchange) {
  if (!targets || !targets.length) return null;
  return el('div', { class: 'grid' },
    el('label', { for: 'target-select' }, 'Target'),
    el('div', {},
      el('select', {
        id: 'target-select',
        onchange: (e) => onchange(e.target.value || null),
      },
        el('option', { value: '', selected: !S.targetId ? '' : null },
          '— the API\'s own configuration —'),
        targets.map((t) => el('option', {
          value: t.id, selected: S.targetId === t.id ? '' : null,
        }, `${t.id}${t.base_url ? ` · ${t.base_url}` : ''}`))),
      el('div', { class: 'field-note' },
        'A target is one concrete connection: a base URL, a credential reference '
        + 'and defaults. The endpoint definitions are the same for every target — '
        + 'nothing is duplicated per connection.')));
}

/** One row per connection: where it points, and the state of its credential. */
function targetsCard(a) {
  if (!a.targets.length) return null;
  return el('div', { class: 'card' },
    el('h4', {}, `Targets (${a.targets.length})`),
    el('p', { class: 'muted' },
      'Concrete connections to this API. Each names a secret by reference; no value '
      + 'is stored here, shown here, or resolved to draw this list.'),
    el('table', { class: 'rows' },
      el('thead', {}, el('tr', {},
        el('th', {}, 'target'), el('th', {}, 'base URL'),
        el('th', {}, 'secret reference'), el('th', {}, 'credential'))),
      el('tbody', {}, a.targets.map((t) => {
        const c = credState(t.auth);
        return el('tr', { class: S.targetId === t.id ? 'sel' : '' },
          el('td', {}, el('button', {
            class: 'btn ghost', style: 'padding:1px 8px',
            onclick: () => { S.targetId = (S.targetId === t.id) ? null : t.id; showApiOverview(); },
          }, S.targetId === t.id ? `${t.id} ✓` : t.id)),
          el('td', { class: 'mono' }, t.base_url || el('span', { class: 'unknown-val' }, 'inherits')),
          el('td', { class: 'mono' }, credRef(t.auth)),
          el('td', {}, el('span', { class: c.status === 'present' ? '' : 'unknown-val' },
            c.status)));
      }))));
}

/** Inside a project, which connection this call goes through (0019 §3.5);
 *  outside one, the API's own credential, as it always was. */
function callBanner(d) {
  const offered = d.credentials;
  if (!offered || !offered.project || offered.blocked_by_target) return credentialBanner(d);
  const through = (offered.offered || []).find((c) => c.id === S.connectionId);
  if (through) {
    return el('div', { class: 'banner info' },
      el('b', {}, `Calls through ${through.name}`),
      ` · ${schemeSends(through)} · credential `, credentialPill(through.credential),
      el('div', { class: 'field-note' },
        offered.offered.length > 1
          ? 'Chosen among this project\'s connections for this API; change it under '
            + 'Documentation → Credential.'
          : 'The project\'s connection for this API. The key is resolved at the transport '
            + 'and never displayed, logged or recorded.'));
  }
  return el('div', { class: 'banner warn' },
    el('b', {}, offered.offered.length
      ? 'Choose which connection this call goes through'
      : 'This project has no connection for this call'),
    offered.detail || 'No API connection of this project covers this endpoint.',
    el('div', { class: 'actions' },
      offered.offered.length
        ? el('button', { class: 'btn', onclick: () => { S.tab = 'documentation'; renderWorkspace(); } },
          'Choose a credential')
        : el('button', { class: 'btn', onclick: () => showNewApiConnection(S.apiId) },
          'Add an API connection')));
}

function credentialBanner(d) {
  const auth = d.api.auth;
  if (!auth.authentication.configured) return null;
  const c = credState(auth);
  const detail = (auth.credential && auth.credential.detail) || '';

  if (c.status === 'present') {
    return el('div', { class: 'banner info' },
      el('b', {}, `Credential available: ${credRef(auth)}`),
      'It is resolved at the transport, and never displayed, logged or recorded. ',
      auth.credential.redaction_risk
        ? el('span', { class: 'unknown-val' },
          'Warning: this value is too short for the redactor to register, so it would be '
          + 'written into evidence verbatim if the API echoed it back.')
        : null);
  }

  if (c.status === 'unresolved') {
    return el('div', { class: 'banner warn' },
      el('b', {}, `Credential state unknown: ${credRef(auth)}`),
      'The secret provider could not answer, so whether a credential exists is '
      + 'UNKNOWN — not absent. ',
      el('br', {}), el('span', { class: 'dim' }, detail));
  }

  return el('div', { class: 'banner blocked' },
    el('b', {}, `Credential missing: ${credRef(auth)}`),
    auth.authentication.required
      ? 'Runtime is blocked. Documentation, parameters, preview and dry run all still work — '
        + 'a missing credential is a recorded result, not a broken endpoint. '
      : 'This API is configured to proceed without one, so requests will be sent '
        + 'unauthenticated and whatever comes back is the observation. ',
    el('br', {}), el('span', { class: 'dim' }, detail));
}

/* ── authentication requirements ───────────────────────────────
 *
 * What an endpoint needs in order to be called, per source, with the basis it
 * rests on. Read-only in this phase: nothing here selects a credential, and the
 * planner does not consult it.
 *
 * Six states, never a boolean. "nobody said" and "the document said none" are
 * different research states with different next actions, and `unsupported` is
 * never rendered as "no authentication" — that would say the endpoint is open.
 */

const SECURITY_STATE = {
  unknown: { tone: 'unknown-val', label: 'unknown',
    note: 'no source has said anything about authentication for this endpoint' },
  none_declared: { tone: '', label: 'none required',
    note: 'a source states, explicitly, that no credential is needed' },
  satisfiable: { tone: 'will-send', label: 'satisfiable',
    note: "the API's configured authentication fits this requirement" },
  unsupported: { tone: 'cred-missing', label: 'unsupported',
    note: 'the mechanism is documented and this build cannot attach it' },
  unsatisfied: { tone: 'cred-missing', label: 'no match',
    note: "the API's configured authentication does not fit this requirement" },
  ambiguous: { tone: 'unknown-val', label: 'ambiguous',
    note: 'the document does not say enough to tell' },
};

const MATCH_TONE = {
  compatible: 'will-send', incompatible: 'cred-missing',
  unsupported: 'cred-missing', unknown: 'unknown-val',
};

/** One scheme, as a line. */
function schemeLine(s) {
  return el('div', { class: 'scheme' },
    el('code', {}, s.type),
    s.parameter ? el('span', { class: 'mono' }, ` ${s.parameter}`) : null,
    s.location ? el('span', { class: 'dim' }, ` in ${s.location}`) : null,
    s.http_scheme ? el('span', { class: 'mono' }, ` ${s.http_scheme}`) : null,
    s.bearer_format ? el('span', { class: 'dim' }, ` · ${s.bearer_format}`) : null,
    s.scopes.length
      ? el('span', {}, ' · scopes ', el('code', {}, s.scopes.join(' ')))
      : null,
    el('span', { class: `outcome o-${s.support === 'supported' ? 'completed' : 'blocked'}`,
      style: 'margin-left:8px' }, s.support),
    el('div', { class: 'field-note' },
      el('span', { class: 'dim' }, s.id),
      s.detail ? ` — ${s.detail}` : '',
      s.openid_connect_url ? el('div', { class: 'mono' }, s.openid_connect_url) : null));
}

function securityBlock(security) {
  if (!security) return [];
  const shape = SECURITY_STATE[security.state] || SECURITY_STATE.unknown;
  const nodes = [el('h3', {}, 'Authentication required')];

  nodes.push(el('p', { class: 'muted' },
    el('span', { class: shape.tone }, shape.label), ' — ', shape.note, '. ',
    'A requirement is what the endpoint asks for; whether a credential for it exists '
    + 'on this machine is a separate question, answered above. Nothing here changes '
    + 'what the planner sends in this phase.'));

  if (!security.requirements.length) {
    nodes.push(el('p', { class: 'muted' },
      'No source declared a requirement. That is not the same as the endpoint being '
      + 'open — it means nobody has said.'));
    return nodes;
  }

  for (const r of security.requirements) {
    const card = el('div', { class: 'card tight' });
    card.append(el('div', { class: 'field-note' },
      basis(r.basis, r.note), ' ', r.note || '',
      r.pointer ? el('span', { class: 'dim mono' }, ` ${r.pointer}`) : null,
      r.evidence ? el('div', { class: 'mono' }, r.evidence) : null));

    if (r.requires_nothing) {
      card.append(el('div', {}, el('b', {}, 'No authentication required'),
        el('div', { class: 'field-note' },
          'Stated by the source. Distinct from nobody having said.')));
    } else {
      r.alternatives.forEach((alt, i) => {
        if (i) card.append(el('div', { class: 'or-rule' }, el('span', {}, 'or')));
        const box = el('div', {});
        alt.schemes.forEach((s, j) => {
          if (j) box.append(el('div', { class: 'and-mark' }, 'and'));
          box.append(schemeLine(s));
        });
        card.append(box);
      });
    }

    const m = r.match;
    card.append(el('div', { class: 'field-note' },
      el('span', { class: MATCH_TONE[m.verdict] || '' }, m.verdict),
      ' against the API\'s own configuration — ', m.detail));
    nodes.push(card);
  }
  return nodes;
}

/** Which api connection answers this endpoint, and why each one does or does not. */
function credentialChooser(d) {
  const offered = d.credentials;
  if (!offered) return [];
  const nodes = [el('h3', {}, 'Credential')];

  if (!offered.project) {
    nodes.push(el('p', { class: 'muted' },
      'A credential is chosen on a project\'s request. Open this API inside one to '
      + 'choose how to authenticate; without a project the API\'s own configuration '
      + 'acts, exactly as it always has.'));
    return nodes;
  }

  if (offered.blocked_by_target) {
    nodes.push(el('div', { class: 'banner info' },
      el('b', {}, 'This target provides authentication'),
      offered.blocked_by_target,
      el('div', { class: 'field-note' },
        'Both are real answers to which credential this connection carries, so '
        + 'Forge API refuses the pair rather than ranking them. Clear the target to '
        + 'choose a connection. The connections themselves stay valid.')));
    return nodes;
  }

  if (!offered.offered.length) {
    // Nothing of this project's is for this operation. Said in the sentence a
    // run would refuse with, and with the way to fix it.
    nodes.push(el('div', { class: 'banner warn' },
      el('b', {}, 'This project has no connection for this call'),
      offered.detail || 'No API connection of this project covers this endpoint.',
      el('div', { class: 'actions' },
        el('button', { class: 'btn', onclick: () => showNewApiConnection(S.apiId) },
          'Add an API connection'))));
    return nodes;
  }

  if (offered.offered.length === 1 && offered.default && S.connectionId === offered.default) {
    // The common case: one connection of the project's is for this operation,
    // and the call goes through it. Not a choice, so not a chooser.
    const c = offered.offered[0];
    nodes.push(el('div', { class: 'card tight chosen' },
      el('div', { style: 'display:flex;gap:10px;align-items:baseline;flex-wrap:wrap' },
        el('strong', {}, 'Calls through ', c.name),
        el('span', { class: 'mono dim' }, schemeSends(c)),
        el('span', { class: 'field-note' }, 'credential ', credentialPill(c.credential))),
      el('div', { class: 'field-note' },
        'The project\'s connection for this API. Another one added under APIs would '
        + 'make this a choice.')));
    return nodes;
  }

  nodes.push(el('p', { class: 'muted' },
    S.connectionId
      ? 'The selection travels with this request and is saved with it.'
      : 'Several of this project\'s connections are for this operation. Choose one — '
        + 'a call through none of them is refused rather than sent without a key.'));

  const verdictShape = {
    compatible: ['will-send', '✓ compatible'],
    incompatible: ['cred-missing', '✕ incompatible'],
    unsupported: ['cred-missing', '⚠ unsupported for execution'],
    unknown: ['unknown-val', '? unknown'],
  };

  for (const c of offered.offered) {
    const chosen = c.id === S.connectionId;
    const shape = verdictShape[c.match.verdict] || verdictShape.unknown;
    nodes.push(el('div', { class: 'card tight' + (chosen ? ' chosen' : '') },
      el('div', { style: 'display:flex;gap:10px;align-items:baseline;flex-wrap:wrap' },
        el('strong', {}, chosen ? '● ' : '○ ', c.name),
        el('span', { class: 'mono dim' }, schemeSends(c)),
        el('span', { class: shape[0] }, shape[1]),
        el('span', { class: 'field-note' },
          (c.endpoints || []).length
            ? `for ${c.endpoints.length} operation${c.endpoints.length === 1 ? '' : 's'}`
            : 'for every operation')),
      el('div', { class: 'field-note' }, c.match.detail),
      el('div', { class: 'field-note' }, 'credential ', credentialPill(c.credential)),
      el('div', { class: 'actions' },
        chosen
          ? el('button', {
            class: 'btn ghost',
            onclick: () => { S.connectionId = null; renderWorkspace(); },
          }, 'Clear selection')
          : el('button', {
            class: 'btn', disabled: c.selectable ? null : true,
            title: c.selectable ? '' : 'this build cannot present this mechanism',
            onclick: () => { S.connectionId = c.id; renderWorkspace(); },
          }, `Use ${c.name}`))));
  }
  return nodes;
}

/* ── request tab ───────────────────────────────────────────── */

function requestTab(d) {
  const nodes = [];
  const byLocation = { path: [], query: [], header: [], cookie: [], unknown: [] };
  for (const p of d.parameters) (byLocation[p.location] || byLocation.unknown).push(p);
  for (const v of d.unlisted_path_variables) byLocation.path.push(v);

  if (byLocation.path.length) {
    nodes.push(el('h3', {}, 'Path parameters'));
    nodes.push(paramGrid(byLocation.path, d));
  }
  if (byLocation.query.length) {
    nodes.push(el('h3', {}, `Query parameters (${byLocation.query.length})`));
    nodes.push(paramGrid(byLocation.query, d));
  }
  if (byLocation.header.length) {
    nodes.push(el('h3', {}, 'Header parameters'));
    nodes.push(paramGrid(byLocation.header, d));
  }
  if (byLocation.unknown.length) {
    nodes.push(el('h3', {}, 'Parameters with no declared location'));
    nodes.push(paramGrid(byLocation.unknown, d));
  }
  if (!d.parameters.length && !d.unlisted_path_variables.length) {
    nodes.push(el('p', { class: 'muted' }, 'The specification declares no parameters.'));
  }

  // -- headers -----------------------------------------------------------
  nodes.push(el('h3', {}, 'Headers'));
  nodes.push(el('div', { class: 'grid' },
    el('label', {}, 'Accept'),
    el('div', {},
      el('input', {
        type: 'text', value: S.accept ?? d.runtime.accept,
        oninput: (e) => { S.accept = e.target.value; },
      }),
      el('div', { class: 'field-note' },
        'Content negotiation is an experimental variable, not a constant. An API that '
        + 'serves several representations from one operation has not thereby established '
        + 'that they carry the same records.',
        d.responses.length
          ? ` Documented media types here: ${
            [...new Set(d.responses.flatMap((r) => r.media_types))].join(', ') || 'unknown'}.`
          : '')),
  ));
  nodes.push(headerEditor());
  nodes.push(el('div', { class: 'banner info' },
    el('b', {}, 'Credentials are not typed here'),
    'Forge API refuses Authorization, X-API-Key, Cookie and similar headers. '
    + 'A secret typed as text would be recorded into evidence unredacted, because the '
    + 'redactor only knows values it was handed from the environment.'));

  // -- body --------------------------------------------------------------
  if (d.body.declared) {
    nodes.push(el('h3', {}, 'Request body'));
    nodes.push(el('p', { class: 'muted' },
      `declared media types: ${d.body.media_types.join(', ') || 'unknown'}; `
      + `required: ${isUnknown(d.body.required) ? 'unknown' : d.body.required}`));
    nodes.push(el('div', { class: 'banner warn' },
      el('b', {}, 'Not editable in this iteration'),
      'This endpoint declares a request body. Forge API currently sends the body '
      + 'configured in the endpoint file, and non-GET methods are refused against a '
      + 'production environment by the corpus loader in any case.'));
  }

  // -- actions -----------------------------------------------------------
  nodes.push(el('div', { class: 'actions' },
    el('button', { class: 'btn', ...gate('plan'), onclick: doPreview },
      'Preview request'),
    // The pair the member/operator split exists for, and the one place on this
    // screen where a dimmed button says something worth reading: preview
    // resolves the request and sends nothing, execute sends.
    el('button', { class: 'btn primary', ...gate('execute'), onclick: doExecute },
      'Execute'),
    // Only inside a project: a sync belongs to one, and there is nowhere to
    // put it otherwise.
    S.projectId
      ? el('button', { class: 'btn', onclick: () => doSave(false) },
        S.syncId ? 'Save' : 'Save as sync')
      : null,
    S.projectId && S.syncId
      ? el('button', { class: 'btn ghost', onclick: () => doSave(true) }, 'Save as new')
      : null,
    el('span', { class: 'muted' },
      `runs: ${[...S.experiments].join(', ') || 'basic, shape'} · `
      + 'change the set on the Experiments tab'),
  ));
  if (S.syncId) {
    nodes.push(el('div', { class: 'field-note' },
      'Editing sync ', el('code', {}, S.syncName),
      '. Only what you override is stored; everything else is resolved fresh '
      + 'from the specification, bench.yaml and the endpoint file on every preview. '
      + 'Where it lands is set on the project\'s Syncs tab. '
      + 'Saving cannot change a run that has already been recorded.'));
  }
  nodes.push(el('div', { id: 'preview-box' }));
  return nodes;
}

function paramGrid(params, d) {
  const grid = el('div', { class: 'grid' });
  for (const p of params) {
    const required = p.required === true;
    grid.append(el('label', { for: `p-${p.name}` },
      p.name,
      required ? el('span', { class: 'req' }, ' *') : null));

    const controls = el('div', {});
    controls.append(inputFor(p));

    const notes = [];
    notes.push(el('span', {},
      'type ', val(p.type),
      p.format && !isUnknown(p.format) ? [' · format ', val(p.format)] : null,
      ' · required ',
      p.required === true ? el('code', {}, 'true')
        : p.required === false ? el('code', {}, 'false')
          : el('span', { class: 'unknown-val' }, 'unknown')));

    if (p.temporal && p.temporal.is_temporal) {
      notes.push(el('span', {}, ' · ', basis(p.temporal.basis, p.temporal.note),
        ` treated as ${p.temporal.kind}`));
    }
    append(controls, el('div', { class: 'field-note' }, notes));

    // What will actually be sent, and on whose authority. Never a bare value:
    // a provider's published example and an operator's choice must not look
    // alike, and a value nothing supplies must read as `unresolved`.
    const pr = p.proposal;
    if (pr) {
      const sourceBasis = SOURCE_BASIS[pr.source] || 'absent';
      append(controls, el('div', { class: 'field-note' },
        el('span', { class: pr.will_send ? 'will-send' : 'wont-send' },
          pr.will_send ? '→ sends ' : '○ offers '),
        pr.value === 'unresolved'
          ? el('span', { class: 'unknown-val' }, 'unresolved')
          : val(pr.value),
        ' ', basis(sourceBasis, pr.note), ' ',
        el('span', { class: 'dim' }, pr.source),
        pr.value !== 'unresolved' && !pr.will_send
          ? el('button', {
            class: 'btn ghost', style: 'padding:1px 7px;margin-left:8px',
            onclick: (ev) => {
              S.values[p.name] = String(pr.value);
              const input = document.getElementById(`p-${p.name}`);
              if (input) input.value = String(pr.value);
              ev.target.textContent = 'accepted';
            },
          }, 'use it')
          : null),
        pr.note && pr.value === 'unresolved'
          ? el('div', { class: 'field-note' }, pr.note)
          : null);
    }

    if (p.dependency) {
      append(controls, el('div', { class: 'banner blocked', style: 'margin:6px 0;padding:7px 9px' },
        el('b', {}, 'Unresolved dependency'),
        `This value exists only in ${p.dependency.source_endpoint || 'another endpoint'}`
        + `${p.dependency.source_path ? ` at ${p.dependency.source_path}` : ''}. `
        + 'The bench does not fetch it — supply it here.'));
    }
    if (p.description) {
      append(controls, el('div', { class: 'field-note dim' }, p.description));
    }
    if (p.note) append(controls, el('div', { class: 'field-note' }, p.note));
    grid.append(controls);
  }
  return grid;
}

/** The editor for one parameter. A date picker only where something *said* so. */
function inputFor(p) {
  const set = (e) => {
    // An emptied box is not an override of "", it is the absence of one: the
    // value falls back to whatever layer supplied it before.
    if (e.target.value === '') delete S.values[p.name];
    else S.values[p.name] = e.target.value;
  };
  const placeholder = p.configured
    ? `${p.configured.value}  (${p.configured.source})`
    : (isUnknown(p.default) ? '' : String(p.default));

  // The caller layer, which is empty until something fills it -- by typing, or
  // by opening a sync. It must be rendered, or a reopened sync would show a
  // blank box and send a value anyway, which is the one thing a request form
  // must never do.
  //
  // Blank therefore means exactly one thing: nothing is overridden here, and
  // the placeholder beside it names the layer that will supply the value.
  const current = S.values[p.name];

  if (Array.isArray(p.enum) && p.enum.length) {
    return el('select', { id: `p-${p.name}`, onchange: set },
      el('option', { value: '', selected: current === undefined ? '' : null },
        p.configured ? `— ${p.configured.value} (${p.configured.source}) —` : '— not sent —'),
      p.enum.map((v) => el('option', {
        value: String(v), selected: String(v) === String(current) ? '' : null,
      }, String(v))));
  }
  const common = { id: `p-${p.name}`, oninput: set, value: current ?? '' };
  if (p.temporal && p.temporal.is_temporal && p.temporal.kind === 'date') {
    return el('input', { type: 'date', ...common });
  }
  if (p.temporal && p.temporal.is_temporal) {
    return el('input', {
      type: 'text', ...common, placeholder: placeholder || '2026-08-12T00:00:00Z',
    });
  }
  return el('input', { type: 'text', ...common, placeholder });
}

function headerEditor() {
  const box = el('div', {});
  const rerender = () => { box.replaceChildren(...rows()); };
  const rows = () => {
    const out = S.headers.map((h, i) => el('div', {
      style: 'display:flex;gap:8px;margin:5px 0',
    },
      el('input', {
        type: 'text', value: h.name, placeholder: 'Header-Name',
        oninput: (e) => { S.headers[i].name = e.target.value; },
      }),
      el('input', {
        type: 'text', value: h.value, placeholder: 'value',
        oninput: (e) => { S.headers[i].value = e.target.value; },
      }),
      el('button', {
        class: 'btn ghost', onclick: () => { S.headers.splice(i, 1); rerender(); },
      }, '×'),
    ));
    out.push(el('button', {
      class: 'btn ghost', style: 'margin-top:6px',
      onclick: () => { S.headers.push({ name: '', value: '' }); rerender(); },
    }, '+ header'));
    return out;
  };
  rerender();
  return box;
}

/* ── state tab ─────────────────────────────────────────────── */

/** Say that this endpoint's POST is a search — or withdraw it.
 *
 *  Forge API sends only read methods to an API. A POST that *reads* is the one
 *  case the rule cannot express, and nothing here can check the claim, so what
 *  is stored is a person's sentence rather than a checkbox: it buys this one
 *  endpoint's POST, it is recorded with their name against it, and a reviewer
 *  later reads the reason and decides whether they were right. */
function readsDespiteMethodForm(d) {
  const said = d.runtime.reads_despite_method;
  const box = el('div', {});
  const error = el('div', {});
  const field = el('textarea', {
    rows: '2', id: 'rdm-reason', style: 'width:100%',
    placeholder: 'Why does this POST read? e.g. the search filter does not fit in a '
      + 'query string; it returns a page and writes nothing.',
  }, said || '');
  const save = async (reason) => {
    error.replaceChildren();
    try {
      S.detail = await api(
        `/api/apis/${S.apiId}/endpoints/${S.endpointId}/reads-despite-method`,
        { method: 'PUT', headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ reason }) });
      S.tab = 'state';
      renderWorkspace();
      toast(reason ? 'Recorded. This endpoint\'s POST may now be sent.'
        : 'Withdrawn. This endpoint\'s POST is refused again.');
    } catch (e) {
      error.replaceChildren(el('div', { class: 'banner warn' },
        el('b', {}, 'Not recorded'), String(e.message)));
    }
  };
  box.append(
    el('div', { class: 'field-note' },
      'Only a POST can be claimed to read, and only this endpoint. Every other '
      + 'non-read method stays refused, and so does POST on every other endpoint.'),
    field,
    el('div', { class: 'actions' },
      el('button', { class: 'btn primary', onclick: () => save($('#rdm-reason').value) },
        said ? 'Update the reason' : 'This POST reads — record it'),
      said
        ? el('button', { class: 'btn ghost', onclick: () => save(null) }, 'Withdraw')
        : null),
    error);
  return box;
}

function stateTab(d) {
  const nodes = [
    el('p', { class: 'muted' },
      'Eleven questions, answered separately. ',
      el('strong', {}, 'unknown'),
      ' means nobody has checked — it is never rendered as "no". '
      + '"We did not look" and "it does not work" are different research states.'),
    // Above the ladder, not inside it. The ladder answers eleven questions and
    // this answers the one somebody opened the tab with: what is stopping this,
    // and who can lift it.
    d.state.diagnosis
      ? el('div', { class: 'card', style: 'margin-bottom:var(--s4)' },
        el('h4', {}, 'Why this cannot be sent'),
        diagnosisList([d.state.diagnosis], ''),
        // The one blocker with a control beside it. A POST may be a search,
        // and only a person can say so — see Proposal 0015 §7 question 3.
        d.state.block_reason === 'method_not_allowed'
          && d.operation.method.toUpperCase() === 'POST'
          ? readsDespiteMethodForm(d)
          : null)
      : null,
    // `replaceChildren` is native and writes a null out as the word, so this
    // list holds elements only -- unlike `el`, which drops them.
    ...(d.runtime.reads_despite_method && d.state.block_reason !== 'method_not_allowed'
      ? [el('div', { class: 'card', style: 'margin-bottom:var(--s4)' },
        el('h4', {}, 'This POST is sent because somebody said it reads'),
        readsDespiteMethodForm(d))]
      : []),
    ladder(d.state),
  ].filter(Boolean);

  if (d.dependencies.length) {
    nodes.push(el('h3', {}, 'Unresolved dependencies'));
    nodes.push(el('p', { class: 'muted' },
      'These values exist only in another endpoint\'s response. The bench does not '
      + 'resolve them automatically — fetch one and paste it into the Request tab.'));
    for (const dep of d.dependencies) {
      nodes.push(el('div', { class: 'card tight' },
        el('div', {},
          el('strong', {}, dep.parameter), ' ← ',
          dep.source_endpoint
            ? el('button', {
              class: 'btn ghost', style: 'padding:2px 8px',
              onclick: () => openEndpoint(dep.source_endpoint),
            }, dep.source_endpoint)
            : el('span', { class: 'unknown-val' }, 'source endpoint unknown'),
          dep.source_path ? el('code', { style: 'margin-left:8px' }, dep.source_path) : null,
          el('span', { style: 'margin-left:auto' }, basis(dep.basis))),
        dep.note ? el('div', { class: 'field-note' }, dep.note) : null));
    }
  }

  if (d.constraints.length) {
    nodes.push(el('h3', {}, 'Known cross-parameter constraints'));
    nodes.push(el('p', { class: 'muted' },
      'OpenAPI cannot express any of these, so each was either asserted by an operator '
      + 'or forced by a recorded rejection. They are checked before a request is spent, '
      + 'and they never prevent one: a constraint recorded from one observation can be '
      + 'wrong, and violating it deliberately is a valid experiment.'));
    for (const c of d.constraints) {
      nodes.push(el('div', { class: 'card tight' },
        el('div', { style: 'display:flex;gap:8px;align-items:baseline' },
          el('strong', {}, c.kind.replace(/_/g, ' ')),
          el('code', {}, c.parameters.join(', ')),
          c.value !== 'unknown' && c.value !== null ? el('code', {}, `≤ ${c.value}`) : null,
          el('span', { style: 'margin-left:auto' }, basis(c.basis))),
        c.note ? el('div', { class: 'field-note' }, c.note) : null,
        c.evidence ? el('div', { class: 'field-note mono' }, c.evidence) : null));
    }
  }
  return nodes;
}

/* ── documentation tab ─────────────────────────────────────── */

function docTab(d) {
  const nodes = [];

  nodes.push(el('h3', {}, 'Provenance'));
  nodes.push(el('dl', { class: 'kv' },
    el('dt', {}, 'Source kind'), el('dd', {}, d.source.kind),
    el('dt', {}, 'Artifact'), el('dd', {}, d.source.artifact_id || 'unknown'),
    el('dt', {}, 'Document'), el('dd', {}, d.source.uri || 'unknown'),
    el('dt', {}, 'Pointer'), el('dd', {}, d.source.pointer || 'unknown'),
    el('dt', {}, 'Importer'), el('dd', {}, d.source.importer || 'unknown'),
    el('dt', {}, 'Operation id'), el('dd', {}, isUnknown(d.operation.operation_id)
      ? el('span', { class: 'unknown-val' }, 'unknown') : d.operation.operation_id),
    el('dt', {}, 'Deprecated'), el('dd', {}, isUnknown(d.operation.deprecated)
      ? el('span', { class: 'unknown-val' }, 'unknown') : String(d.operation.deprecated)),
  ));

  if (d.operation.description) {
    nodes.push(el('h3', {}, 'Description'));
    nodes.push(el('p', { class: 'dim' }, d.operation.description));
  }

  nodes.push(...securityBlock(d.security));
  nodes.push(...credentialChooser(d));

  nodes.push(el('h3', {}, 'Declared behaviour'));
  nodes.push(el('p', { class: 'muted' },
    'What a DOCUMENT says. Never what was observed. A heuristic basis means '
    + 'Forge API guessed from a name or a format and the guess has not been tested.'));
  for (const [name, o] of Object.entries(d.declared)) nodes.push(interpreted(name, o));

  nodes.push(el('h3', {}, 'Documented responses'));
  if (!d.responses.length) nodes.push(el('p', { class: 'muted' }, 'None documented.'));
  else {
    nodes.push(el('table', { class: 'rows' },
      el('thead', {}, el('tr', {},
        el('th', {}, 'status'), el('th', {}, 'media types'),
        el('th', {}, 'declared fields'), el('th', {}, 'description'))),
      el('tbody', {}, d.responses.map((r) => el('tr', {},
        el('td', {}, r.status),
        el('td', {}, r.media_types.join(', ') || 'unknown'),
        el('td', {}, String(r.schema_path_count)),
        el('td', {}, r.description || 'unknown'))))));
  }

  nodes.push(el('h3', {}, 'Runtime configuration'));
  nodes.push(el('p', { class: 'muted' },
    'From the endpoint file and bench.yaml. Operator input, not documentation.'));
  nodes.push(el('dl', { class: 'kv' },
    el('dt', {}, 'Enabled'), el('dd', {}, String(d.runtime.enabled)),
    el('dt', {}, 'Accept'), el('dd', {}, d.runtime.accept),
    el('dt', {}, 'Parameters'), el('dd', {}, JSON.stringify(d.runtime.parameters)),
    el('dt', {}, 'bench.yaml defaults'), el('dd', {},
      JSON.stringify(d.bench_defaults.parameters)),
  ));
  if (d.runtime.notes) {
    nodes.push(el('div', { class: 'banner warn' },
      el('b', {}, 'Operator note on this endpoint'), d.runtime.notes));
  }

  nodes.push(el('h3', {}, 'Definition file'));
  const pre = el('pre', { class: 'code tall' }, 'Loading…');
  nodes.push(pre);
  api(`/api/apis/${S.apiId}/endpoints/${d.id}/source`)
    .then((r) => { pre.textContent = r.source; })
    .catch((e) => { pre.textContent = String(e); });
  return nodes;
}

/* ── experiments tab ───────────────────────────────────────── */

function experimentsTab(d) {
  const nodes = [el('p', { class: 'muted' },
    'Each experiment states what it will do, whether it applies, and roughly how '
    + 'many requests it spends. Analysis experiments cost nothing: they read a '
    + 'response the run already has.')];

  let cost = 0;
  for (const x of d.experiments) {
    if (S.experiments.has(x.id)) cost += x.estimated_requests;

    const box = el('div', { class: 'exp' + (x.applicable ? '' : ' na') });
    box.append(el('div', { class: 'exp-head' },
      el('input', {
        type: 'checkbox', id: `x-${x.id}`,
        checked: S.experiments.has(x.id),
        disabled: !x.applicable,
        onchange: (e) => {
          e.target.checked ? S.experiments.add(x.id) : S.experiments.delete(x.id);
          renderWorkspace();
        },
      }),
      el('label', { class: 't', for: `x-${x.id}` }, x.id),
      el('span', { class: 'dim' }, x.title),
      el('span', { class: 'cost' },
        x.requires_runtime ? `~${x.estimated_requests} req` : 'analysis, 0 req'),
    ));

    const body = el('div', { class: 'exp-body' },
      el('div', {}, el('em', {}, 'Hypothesis: '), x.hypothesis),
      el('div', { style: 'margin-top:5px' },
        x.applicable
          ? el('span', { class: 'outcome o-completed' }, 'available')
          : el('span', { class: 'outcome o-not_applicable' }, 'not applicable'),
        ' ', x.reason),
      x.needs_credential
        ? el('div', { class: 'field-note' },
          'This API requires a credential that is not set; runtime will be blocked.')
        : null,
    );

    const schema = x.settings_schema || [];
    if (schema.length) {
      const grid = el('div', { class: 'exp-settings' });
      for (const field of schema) {
        grid.append(el('label', { for: `xs-${x.id}-${field.name}` }, field.label));
        grid.append(el('div', {},
          el('input', {
            type: 'text', id: `xs-${x.id}-${field.name}`,
            value: x.settings[field.name] ?? '',
            placeholder: x.settings[field.name] ? '' : 'not set',
            oninput: (e) => {
              S.expSettings[x.id] = S.expSettings[x.id] || {};
              S.expSettings[x.id][field.name] = e.target.value;
            },
          }),
          field.help ? el('div', { class: 'field-note' }, field.help) : null));
      }
      body.append(el('div', {},
        el('div', { class: 'field-note', style: 'margin-top:9px' },
          'Anything you set here is recorded as ',
          basis('operator'),
          ' — it will not be mistaken for something the specification stated.'),
        grid));
    }

    box.append(body);
    nodes.push(box);
  }

  nodes.push(el('div', { class: 'actions' },
    el('button', { class: 'btn primary', onclick: doExecute },
      `Run ${S.experiments.size} experiment(s)`),
    el('span', { class: 'muted' },
      `≈${cost} request(s) of a ${S.api.budget.max_requests} budget, `
      + `≥${S.api.budget.min_interval_seconds}s apart`)));
  return nodes;
}

/* ── actions ───────────────────────────────────────────────── */

function payload() {
  const settings = {};
  for (const [id, obj] of Object.entries(S.expSettings)) {
    const clean = Object.fromEntries(Object.entries(obj).filter(([, v]) => v !== ''));
    if (Object.keys(clean).length) settings[id] = clean;
  }
  const headers = {};
  for (const h of S.headers) if (h.name.trim()) headers[h.name.trim()] = h.value;
  return {
    parameters: S.values,
    headers,
    accept: S.accept || null,
    experiments: [...S.experiments],
    experiment_config: settings,
    target: S.targetId,
    // Attribution, for the manifest. Neither field reaches the planner or
    // changes a value that is sent; a run that does not record who asked can
    // never be attributed afterwards, so it is recorded at the point of asking.
    project: S.projectId,
    sync: S.syncId,
    connection: S.connectionId,
  };
}

/** Persist the caller layer as a sync. `asNew` forks instead of updating.
 *
 *  A new sync lands in the project's destination when it has one, in a table
 *  named after the endpoint; the record path waits for the person to confirm
 *  it on the Syncs tab. Without a destination it is a draft, and the toast
 *  says so. Updating sends the call only: where it lands is the Syncs tab's. */
async function doSave(asNew) {
  const suggested = asNew || !S.syncName
    ? (S.syncName ? `${S.syncName} copy` : S.detail.operation.path)
    : S.syncName;
  const name = prompt('Name this sync', suggested);
  if (name === null) return;
  if (!name.trim()) { toast('A sync needs a name.'); return; }

  const body = { name, request: payload() };
  const updating = !asNew && S.syncId;
  if (!updating) {
    const p = S.project || {};
    body.api_id = S.apiId;
    body.endpoint_id = S.endpointId;
    body.destination_id = (p.destination && p.destination.state !== 'missing')
      ? p.destination.destination_id : null;
    body.destination_table = S.endpointId.toLowerCase();
  }
  try {
    const saved = updating
      ? await api(`/api/projects/${S.projectId}/syncs/${S.syncId}`,
        { method: 'PUT', headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify(body) })
      : await post(`/api/projects/${S.projectId}/syncs`, body);
    S.syncId = saved.id;
    S.syncName = saved.name;
    S.project = await api(`/api/projects/${S.projectId}`);
    const count = Object.keys(saved.parameters || {}).length;
    toast(`Saved sync "${saved.name}" — `
      + (count ? `${count} override(s) stored` : 'no overrides; it inherits every layer')
      + (saved.draft ? '. A draft: choose where it lands on the Syncs tab.'
        : (saved.ready_to_run ? '' : `. Needs ${saved.missing.join(', ')}.`)));
    location.hash = `#/p/${S.projectId}/s/${saved.id}`;
    renderWorkspace();
    crumbs();
  } catch (e) {
    toast(e.message, { sticky: true });
  }
}

async function doPreview() {
  const box = $('#preview-box') || $('#tab-body');
  box.replaceChildren(el('p', { class: 'muted' }, el('span', { class: 'spinner' }), ' Resolving…'));
  try {
    const p = await post(
      `/api/apis/${S.apiId}/endpoints/${S.endpointId}/preview`, payload());
    box.replaceChildren(previewCard(p));
  } catch (e) {
    box.replaceChildren(el('div', { class: 'banner blocked' }, String(e.message)));
    toast(String(e.message));
  }
}

function previewCard(p) {
  const card = el('div', { class: 'card' },
    el('h4', {}, p.executable ? 'Request that would be sent' : 'Request could not be built'));

  if (!p.executable) {
    // The sentence first, the slug last. Two readers stand here: the person who
    // has to go and ask another team, and the engineer who has to edit a file.
    // `diagnosis` is for the first and `detail` names the file for the second,
    // so both stay and neither is made to read the other's language.
    const d = p.diagnosis;
    card.append(el('div', { class: 'banner blocked' },
      el('b', {}, d ? d.sentence : `BLOCKED — ${p.blocked}`),
      d ? el('div', {}, d.fix) : null,
      d ? el('div', { class: 'field-note' },
        'Who can fix this: ', el('b', { style: 'display:inline' }, d.audience_label)) : null,
      el('div', { class: 'field-note' }, `${p.blocked} · ${p.detail || ''}`)));
  }

  // Advisory. Sending anyway is a valid experiment — a constraint recorded from
  // one observation can be wrong — so this warns and never disables Execute.
  for (const v of p.violations || []) {
    card.append(el('div', { class: v.certain ? 'banner warn' : 'banner info' },
      el('b', {},
        v.certain ? 'Known to be rejected: ' : 'Likely to be rejected: ',
        v.kind.replace(/_/g, ' '), ' — ', v.parameters.join(', ')),
      v.message,
      el('div', { class: 'field-note' },
        'basis ', basis(v.basis), v.evidence ? ` · ${v.evidence}` : '',
        ' · you can still execute; the response is the evidence')));
  }

  card.append(el('div', { class: 'field-note' },
    'target ',
    p.target
      ? el('code', {}, p.target)
      : el('span', { class: 'unknown-val' }, 'none — the API\'s own configuration'),
    ' · base URL from ', el('code', {}, p.server_source)));

  // The credential's placement, with a literal placeholder. Derived from the
  // configuration on the server — the value is never resolved to build this.
  const place = p.credential_placement || {};
  const attaching = p.credential.will_attach && place.kind;
  const url = attaching && place.kind === 'query'
    ? `${p.full_url}${p.full_url.includes('?') ? '&' : '?'}${place.rendered}`
    : p.full_url;
  const headers = Object.entries(p.headers).map(([k, v]) => `${k}: ${v}`);
  if (attaching && place.kind === 'header') headers.push(place.rendered);

  card.append(el('pre', { class: 'code' },
    `${p.method} ${url}\n\n`
    + headers.join('\n')
    + `\n\nBody\n${p.body ? JSON.stringify(p.body, null, 2) : 'none'}`));

  if (place.kind) {
    card.append(el('div', { class: 'field-note' },
      attaching
        ? ['The credential is attached at the transport as ',
          el('code', {}, place.rendered),
          '. The placeholder is literal — nothing resolved a secret to render this.']
        : ['It would travel as ', el('code', {}, place.rendered),
          ', but no credential will be attached: ', p.credential.note]));
  }

  card.append(el('div', { class: 'field-note' },
    p.credential.will_attach
      ? `A credential from ${credRef(p.credential)} will be attached at the transport `
        + 'and is not shown above.'
      : p.credential.note));

  if (Object.keys(p.provenance).length) {
    card.append(el('h4', {}, 'Where each value came from'));
    card.append(el('table', { class: 'rows' }, el('tbody', {},
      Object.entries(p.provenance).map(([k, v]) => el('tr', {},
        el('td', {}, k),
        el('td', {}, basis(SOURCE_BASIS[v] || 'operator'), ' ', v))))));
  }
  return card;
}

async function doExecute() {
  S.tab = 'response';
  renderWorkspace();
  const body = $('#tab-body');
  body.replaceChildren(el('p', { class: 'muted' },
    el('span', { class: 'spinner' }), ' Executing through lab/bench — rate limited, budgeted…'));
  try {
    S.lastRun = await post(
      `/api/apis/${S.apiId}/endpoints/${S.endpointId}/execute`, payload());
    body.replaceChildren(...resultTab());
  } catch (e) {
    body.replaceChildren(el('div', { class: 'banner blocked' },
      el('b', {}, 'The run was refused'), String(e.message)));
    toast(String(e.message));
  }
}

/* ── result tab ────────────────────────────────────────────── */

function resultTab() {
  if (!S.lastRun) {
    return [el('p', { class: 'muted' },
      'No run in this session yet. Execute from the Request tab, or open one from History.')];
  }
  return runView(S.lastRun, S.compareWith);
}

function runView(run, other) {
  const nodes = [];
  const interactions = run.interactions;

  nodes.push(el('div', { class: 'card tight' },
    el('div', { style: 'display:flex;gap:14px;align-items:center;flex-wrap:wrap' },
      el('strong', {}, run.run_id),
      el('span', { class: 'muted' },
        `${run.requests_spent} request(s)`
        + (run.request_budget ? ` of ${run.request_budget}` : '')),
      run.aborted ? el('span', { class: 'outcome o-error' }, 'ABORTED: budget') : null,
      el('span', { class: 'muted' }, run.evidence_path),
      other ? el('span', { class: 'outcome o-blocked' }, `comparing with ${other.run_id}`) : null,
    )));

  // -- per interaction ----------------------------------------------------
  for (const i of interactions) {
    const r = i.response;
    nodes.push(el('div', { class: 'card' },
      el('div', { style: 'display:flex;gap:12px;align-items:center;flex-wrap:wrap' },
        el('span', { class: `status-pill ${statusClass(r && r.status)}` },
          r ? `HTTP ${r.status}` : 'no response'),
        r ? el('span', { class: 'muted' }, `${r.elapsed_ms.toFixed(0)} ms`) : null,
        r ? el('span', { class: 'muted' }, bytes(r.byte_length)) : null,
        r ? el('span', { class: 'muted mono' }, r.content_type || 'no content-type') : null,
        el('span', { class: 'muted' }, `experiment: ${i.experiment_id || 'n/a'}`),
        i.request.auth_present
          ? el('span', { class: 'basis observed' }, 'credential attached')
          : el('span', { class: 'basis absent' }, 'no credential'),
      ),
      el('pre', { class: 'code' }, `${i.request.method} ${i.request.url}`),
      i.transport_error
        ? el('div', { class: 'banner blocked' },
          el('b', {}, 'Transport failure'), i.transport_error)
        : null,
      r ? detailsBlock('Response headers',
        el('table', { class: 'rows' }, el('tbody', {},
          Object.entries(r.headers).map(([k, v]) =>
            el('tr', {}, el('td', {}, k), el('td', {}, v)))))) : null,
      r ? detailsBlock('Raw response',
        el('pre', { class: 'code tall' },
          r.json_text || r.text_preview || '(no body recorded)'),
        true) : null,
      r && r.parse_error
        ? el('div', { class: 'field-note' }, `parse: ${r.parse_error}`)
        : null,
      r ? el('div', { class: 'field-note mono' }, `sha256 ${r.body_sha256}`) : null,
    ));
  }

  // -- observations -------------------------------------------------------
  nodes.push(el('h3', {}, 'Observations'));
  nodes.push(el('p', { class: 'muted' },
    'What each experiment saw. An observation is about this run — it is not a '
    + 'conclusion about the API.'));

  for (const o of run.observations) {
    const card = el('div', { class: 'card' },
      el('div', { style: 'display:flex;gap:10px;align-items:center' },
        el('strong', {}, o.experiment),
        el('span', { class: `outcome o-${o.status}` }, o.status),
        o.blocked_reason ? el('span', { class: 'outcome o-blocked' }, o.blocked_reason) : null,
        el('span', { class: 'muted', style: 'margin-left:auto' },
          `${(o.interaction_ids || []).length} request(s)`)),
      el('div', { class: 'field-note' }, el('em', {}, 'Hypothesis: '), o.hypothesis),
      o.design ? el('div', { class: 'field-note' }, el('em', {}, 'Design: '), o.design) : null,
      el('ul', { class: 'dim', style: 'margin:8px 0;padding-left:18px;line-height:1.65' },
        (o.notes || []).map((n) => el('li', {}, n))),
    );

    const structure = (o.findings || {}).structure;
    if (structure) card.append(structureBlock(structure));

    if (o.findings && Object.keys(o.findings).length) {
      card.append(detailsBlock('Findings (raw)',
        el('pre', { class: 'code' }, JSON.stringify(o.findings, null, 2))));
    }
    if ((o.plans || []).length) {
      card.append(detailsBlock('Planned requests',
        el('pre', { class: 'code' }, JSON.stringify(o.plans, null, 2))));
    }
    nodes.push(card);
  }

  if (other) nodes.push(...compareBlock(run, other));

  nodes.push(detailsBlock('Run manifest',
    el('pre', { class: 'code' }, JSON.stringify(run.manifest, null, 2))));
  return nodes;
}

/** Which kind of "nothing" a response is. Five outcomes, never merged. */
const VERDICT_LABEL = {
  records_found: ['ok', 'records found'],
  provider_returned_no_records:
    ['warn', 'the provider returned no records — the endpoint answered, the data is absent'],
  response_is_empty: ['warn', 'the response body was empty'],
  no_candidate_found:
    ['bad', 'Forge API found no record location — this is a limit of the inspector '
      + 'as much as a fact about the response'],
  not_inspected:
    ['warn', 'valid JSON, too large to store — its structure was never inspected'],
  not_applicable: ['dim', 'not applicable'],
};

function structureBlock(s) {
  const box = el('div', { style: 'margin-top:10px' },
    el('h4', {}, 'Observed structure'));

  if (s.empty_verdict) {
    const [tone, label] = VERDICT_LABEL[s.empty_verdict.verdict] || ['dim', s.empty_verdict.verdict];
    box.append(el('div', { class: `banner ${tone === 'ok' ? 'info' : tone === 'dim' ? 'info' : tone}` },
      el('b', {}, label),
      s.empty_verdict.detail));
  }

  box.append(el('dl', { class: 'kv' },
    el('dt', {}, 'Parse state'), el('dd', {}, s.parse_state),
    el('dt', {}, 'Top level'), el('dd', {}, s.top_level_type),
    el('dt', {}, 'Field paths'), el('dd', {}, String(s.field_path_count)),
    s.content_type ? el('dt', {}, 'Content-Type') : null,
    s.content_type ? el('dd', {}, s.content_type) : null,
  ));

  if ((s.timestamp_paths || []).length || (s.identifier_paths || []).length) {
    box.append(el('h4', {}, 'Detected fields'));
    box.append(el('p', { class: 'muted' },
      'Both are computed from the values, not from field names. A timestamp is not a '
      + 'watermark and a unique value is not a primary key — these are candidates.'));
    box.append(el('dl', { class: 'kv' },
      el('dt', {}, 'Timestamps'),
      el('dd', {}, (s.timestamp_paths || []).join(', ') || el('span', { class: 'unknown-val' }, 'none')),
      el('dt', {}, 'Unique-valued'),
      el('dd', {}, (s.identifier_paths || []).join(', ') || el('span', { class: 'unknown-val' }, 'none')),
    ));
  }

  if ((s.record_candidates || []).length) {
    box.append(el('h4', {}, 'Record candidates'));
    box.append(el('p', { class: 'muted' },
      'Ranked, with the reason each was nominated and the reason it may be wrong. '
      + 'Forge API does not choose one.'));
    box.append(el('table', { class: 'rows' },
      el('thead', {}, el('tr', {},
        el('th', {}, 'path'), el('th', {}, 'kind'), el('th', {}, 'n'),
        el('th', {}, 'score'), el('th', {}, 'why / caveat'))),
      el('tbody', {}, s.record_candidates.map((c, idx) => el('tr', { class: idx === 0 ? 'sel' : '' },
        el('td', {}, c.path),
        el('td', {}, c.kind),
        el('td', {}, String(c.count)),
        el('td', {}, String(c.score)),
        el('td', {},
          el('div', {}, c.reason),
          el('div', { class: 'field-note' }, c.caveat)))))));
  }

  if ((s.columnar_groups || []).length) {
    box.append(el('h4', {}, 'Columnar groups'));
    for (const g of s.columnar_groups) {
      box.append(el('pre', { class: 'code' },
        `columnar\nlocation: ${g.parent}\nlength:   ${g.length}\n`
        + `time column: ${g.time_column || 'unknown'}\ncolumns:\n`
        + g.columns.map((c) => `  ${c}[]`).join('\n')));
    }
  }
  if ((s.positional_sites || []).length) {
    box.append(el('h4', {}, 'Positional tuple sites'));
    box.append(el('pre', { class: 'code' }, s.positional_sites.join('\n')));
  }
  if ((s.envelope_keys || []).length) {
    box.append(el('div', { class: 'field-note' },
      'envelope keys alongside the array: ' + s.envelope_keys.join(', ')));
  }
  for (const n of s.notes || []) {
    box.append(el('div', { class: 'banner info' }, n));
  }
  return box;
}

function compareBlock(a, b) {
  const summarise = (run) => {
    const rows = {};
    for (const i of run.interactions) {
      const r = i.response;
      rows[`${i.experiment_id}:${i.sequence}`] = r
        ? `HTTP ${r.status} · ${bytes(r.byte_length)} · sha ${String(r.body_sha256).slice(0, 12)}`
        : `no response (${i.transport_error || 'unknown'})`;
    }
    return rows;
  };
  const left = summarise(a);
  const right = summarise(b);
  const keys = [...new Set([...Object.keys(left), ...Object.keys(right)])].sort();

  return [
    el('h3', {}, 'Comparison'),
    el('p', { class: 'muted' },
      'Byte-level. Two responses with equal record counts and different hashes are '
      + 'not the same response — which is the distinction a count would lose.'),
    el('table', { class: 'rows' },
      el('thead', {}, el('tr', {},
        el('th', {}, 'request'), el('th', {}, a.run_id), el('th', {}, b.run_id))),
      el('tbody', {}, keys.map((k) => {
        const same = left[k] === right[k];
        return el('tr', {},
          el('td', {}, k),
          el('td', { style: same ? '' : 'color:var(--warn)' }, left[k] || '—'),
          el('td', { style: same ? '' : 'color:var(--warn)' }, right[k] || '—'));
      }))),
  ];
}

function detailsBlock(summary, node, open = false) {
  const d = el('details', open ? { open: true } : {});
  d.append(el('summary', { style: 'cursor:pointer;color:var(--fg-dim);margin-top:10px' }, summary));
  d.append(node);
  return d;
}

/* ── history tab ───────────────────────────────────────────── */

async function loadHistory() {
  const data = await api(
    `/api/apis/${S.apiId}/runs?endpoint=${encodeURIComponent(S.endpointId)}&limit=60`);
  S.runs = data.runs;
  const body = $('#tab-body');
  body.replaceChildren();

  if (!S.runs.length) {
    body.append(el('p', { class: 'muted' }, 'No runs recorded for this endpoint yet.'));
    return;
  }

  body.append(el('p', { class: 'muted' },
    'Every run this endpoint has been through, newest first. Open one to inspect its '
    + 'evidence; pick a second to compare byte-for-byte.'));

  body.append(el('table', { class: 'rows' },
    el('thead', {}, el('tr', {},
      el('th', {}, 'run'), el('th', {}, 'started'), el('th', {}, 'experiments'),
      el('th', {}, 'statuses'), el('th', {}, 'req'), el('th', {}, 'outcomes'), el('th', {}, ''))),
    el('tbody', {}, S.runs.map((r) => el('tr', { class: 'clickable' },
      el('td', {}, r.run_id.replace('run-', '')),
      el('td', {}, (r.started_at || '').slice(11, 19) || 'unknown'),
      el('td', {}, [...new Set(r.experiments)].join(', ')),
      el('td', {}, r.statuses.join(', ') || '—'),
      el('td', {}, String(r.request_count)),
      el('td', {}, Object.entries(r.outcomes)
        .map(([k, v]) => el('span', { class: `outcome o-${k}`, style: 'margin-right:4px' },
          `${k} ${v}`))),
      el('td', {},
        el('button', {
          class: 'btn ghost', onclick: async () => {
            S.lastRun = await api(`/api/apis/${S.apiId}/runs/${r.run_id}`);
            S.compareWith = null;
            S.tab = 'response';
            renderWorkspace();
          },
        }, 'open'),
        el('button', {
          class: 'btn ghost', style: 'margin-left:5px',
          onclick: async () => {
            if (!S.lastRun) { toast('Open a run first, then compare a second against it.'); return; }
            S.compareWith = await api(`/api/apis/${S.apiId}/runs/${r.run_id}`);
            S.tab = 'response';
            renderWorkspace();
          },
        }, 'compare')),
    )))));
}

/* ── boot ──────────────────────────────────────────────────── */

/* Routes, all linkable:
 *
 *   #/                                home
 *   #/home                            home
 *   #/projects                        projects
 *   #/apis                            the library: what you hold
 *   #/store                           the Store: what is on offer
 *   #/store/<key>                     one listing
 *   #/connections                     every connection
 *   #/connections/<id>                one connection
 *   #/destinations                    connections, filtered to the writing half
 *   #/datasets                        saved queries
 *   #/p/<project>                     one project
 *   #/p/<project>/a/<api>[/<endpoint>]
 *   #/p/<project>/s/<sync>            a sync's call (and #/r/, its old spelling)
 *   #/<api>[/<endpoint>]              the library, and every link made before
 *                                     projects existed
 *
 * An endpoint keeps one URL whichever project you reached it through: the
 * project is navigation context, not a second identity for the API.
 */
(async function boot() {
  try {
    // Before anything else: is there a door, and are we through it? Every other
    // call in this file assumes an answer to that, and a screen full of 401s is
    // a worse way to find out than being shown the login form.
    S.me = await api('/api/auth/me');

    // The portal is the front door, and it is the *first* thing rendered. Two
    // cases reach it: nobody is signed in, and nobody has an account yet. The
    // third — a browser that already chose to work without accounts, this
    // sitting — goes straight through.
    const failure = (location.hash.match(/[?&]error=([^&]*)/) || [])[1];
    const confirmed = (location.hash.match(/[?&]confirmed=([^&]*)/) || [])[1];
    if ((S.me.required && !S.me.user) || (!S.me.required && !localMode())) {
      if (confirmed) {
        S.portalEmail = decodeURIComponent(confirmed);
        renderPortal(
          `${S.portalEmail} is confirmed. Sign in with the password you chose.`,
          'info');
      } else {
        renderPortal(failure ? decodeURIComponent(failure) : null);
      }
      return;
    }
    document.body.classList.remove('portal-open');

    const parts = (location.hash || '').replace(/^#\/?/, '').split('/').filter(Boolean);
    // The area is named, with an empty-string default, rather than read out of
    // `parts` at each test. `#/` and a bare URL both filter down to nothing --
    // and that is the front door, the most common way anybody opens Forge API.
    // Reading `parts[0]` directly made the one route that calls a string method
    // on it throw before a single screen rendered, which leaves the pane on
    // "Reading the workspace…" with a toast, permanently. A default keeps every
    // test below a comparison against a string that exists.
    const area = parts[0] || '';

    if (area === 'access') {
      await showAccess();
      return;
    }

    // `startsWith`, because an area reached with a hash query -- `#/account?...`
    // -- carries it in the same segment.
    if (area.startsWith('account')) {
      await showAccount();
      return;
    }

    if (area === 'home') {
      await showHome();
      return;
    }

    if (area === 'projects') {
      await loadProjects();
      return;
    }

    if (area === 'apis') {
      await showApis();
      return;
    }

    // `#/store` is the Store tab; `#/store/<key>` is one listing, linkable.
    if (area === 'store') {
      if (parts[1]) await showListingInfo(decodeURIComponent(parts[1]));
      else await showApis('store');
      return;
    }

    if (area === 'secrets') {
      await showSecrets();
      return;
    }

    // `#/console` for somebody who does not work for the platform lands on the
    // front door rather than on a 403. The URL is not secret and nothing is
    // hidden by not routing it — the endpoints behind it refuse on their own,
    // and the database role behind those refuses again. This only avoids
    // answering a question with an error page when "that is not yours" is the
    // whole of the answer.
    if (area === 'console') {
      if (canPlatform('view_estate')) {
        await showConsole();
        return;
      }
      await showHome();
      return;
    }

    if (area === 'destinations') {
      await showWorkspaceDestinations();
      return;
    }

    if (area === 'connections') {
      // `#/connections/<id>` is a linkable object, not a state of the list.
      if (parts[1]) await showConnection(parts[1]);
      else await showWorkspaceConnections();
      return;
    }

    if (area === 'datasets') {
      await showWorkspaceDatasets();
      return;
    }

    if (area === 'syncs') {
      await showWorkspaceSyncs();
      return;
    }

    if (area === 'p' && parts[1]) {
      await loadProjects();
      await openProject(parts[1]);
      if (parts[2] === 'a' && parts[3]) {
        await selectApi(parts[3]);
        if (parts[4]) await openEndpoint(parts[4]);
      } else if ((parts[2] === 's' || parts[2] === 'r') && parts[3]) {
        await openSync(parts[3]);
      }
      return;
    }

    if (area) {
      // A pre-project link. Browse the corpus directly, as before.
      S.view = 'library';
      await loadApis();
      navHead();
      await selectApi(area);
      if (parts[1]) await openEndpoint(parts[1]);
      return;
    }

    // `#/` is the home now, and every link written before it existed still
    // works: those all carry a path, and a bare hash was the one route with
    // nothing in it to preserve.
    await showHome();
  } catch (e) {
    toast(e.message, { sticky: true });
  }
})();
