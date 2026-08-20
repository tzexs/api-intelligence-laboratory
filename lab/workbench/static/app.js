/* The workbench UI.
 *
 * Vanilla, one file, no build step. That is a deliberate choice for a research
 * instrument: the whole thing is readable in one sitting and reversible in one
 * `rm`, which matters more here than component ergonomics.
 *
 * Two rules the rendering obeys everywhere:
 *
 *   1. A value the laboratory does not know renders as `unknown`, never as an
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
  // What the left column is showing: the list of projects, one project's APIs,
  // or the whole corpus (reachable from Add API, and the pre-project behaviour).
  view: 'projects',
  projects: [],
  projectId: null,
  project: null,
  // The saved request currently loaded into the workspace, if any. A saved
  // request is not a different screen — it is this workspace with the caller
  // layer filled in from a file instead of from typing.
  savedRequestId: null,
  savedRequestName: null,
  // An analysed specification awaiting confirmation. Lives here and on the
  // server only until the API is created or the draft is discarded.
  draft: null,
  // A chosen file, held in the browser until Analyze posts its bytes. Its name
  // is shown here and goes nowhere else.
  specFile: null,
  // Which profile answers this endpoint, for this request. Explicit: nothing
  // fills it in, and leaving it null is the pre-profile behaviour.
  authProfileId: null,
  profileDraft: null,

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
 * Each workspace area — Projects, APIs, Authentication Profiles, Destinations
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
  if (!res.ok) throw new Error(data.error || data.detail || `HTTP ${res.status}`);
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

/** The basis badge. The only place colour carries meaning. */
function basis(b, title) {
  return el('span', { class: `basis ${b || 'absent'}`, title: title || '' },
    b === 'absent' ? 'unknown' : b);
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
  missing: { tone: 'cred-missing', note: 'not in this laboratory' },
  invalid: { tone: 'cred-missing', note: 'the corpus entry does not load' },
};

// `library` is the APIs area: the corpus, browsable without going through a
// project. It was already reachable by URL (`#/elexon`) and had no way in from
// the interface, which made every API in the corpus invisible until somebody
// added it to a project.
const WORKSPACE_VIEWS = new Set(
  ['projects', 'library', 'workspace-profiles', 'workspace-destinations',
    'workspace-secrets'],
);

function navHead() {
  const head = $('#nav-head');
  if (WORKSPACE_VIEWS.has(S.view)) {
    // Areas only. The create action lives at the top right of the content pane
    // (see `wsHead`), beside the thing it creates into: a button that *makes*
    // something, sitting among five that *go* somewhere, reads as a sixth
    // destination.
    head.replaceChildren(
      el('h2', {}, 'Workspace'),
      el('button', {
        class: 'btn ghost wide' + (S.view === 'projects' ? ' on' : ''),
        onclick: () => backToProjects(),
      }, 'Projects'),
      el('button', {
        class: 'btn ghost wide' + (S.view === 'library' ? ' on' : ''),
        onclick: () => showApis(),
      }, 'APIs'),
      el('button', {
        class: 'btn ghost wide' + (S.view === 'workspace-profiles' ? ' on' : ''),
        onclick: () => showWorkspaceProfiles(),
      }, 'Authentication Profiles'),
      el('button', {
        class: 'btn ghost wide' + (S.view === 'workspace-destinations' ? ' on' : ''),
        onclick: () => showWorkspaceDestinations(),
      }, 'Destinations'),
      el('button', {
        class: 'btn ghost wide' + (S.view === 'workspace-secrets' ? ' on' : ''),
        onclick: () => showSecrets(),
      }, 'Secrets'));
    return;
  }
  head.replaceChildren(
    el('button', { class: 'crumb-back', onclick: () => backToProjects() }, '← Projects'),
    el('h2', {}, S.project ? S.project.name : S.projectId));
}

async function backToProjects() {
  S.view = 'projects';
  S.projectId = null; S.project = null;
  S.apiId = null; S.api = null; S.endpointId = null; S.detail = null;
  S.savedRequestId = null; S.savedRequestName = null;
  $('#endpoint-pane').hidden = true;
  location.hash = '#/';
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
 *  investigate: a request still needs a project, because a saved request
 *  belongs to one, and the workspace says so rather than half-opening a screen
 *  that cannot save.
 */
async function showApis() {
  S.view = 'library';
  S.projectId = null; S.project = null;
  S.apiId = null; S.api = null; S.endpointId = null; S.detail = null;
  S.savedRequestId = null; S.savedRequestName = null;
  $('#endpoint-pane').hidden = true;
  $('#welcome').hidden = true;
  location.hash = '#/apis';
  navHead();
  clearNav();
  crumbs();

  const data = await api('/api/apis');
  S.apis = data.apis;

  const ws = $('#workspace');
  ws.hidden = false;
  ws.replaceChildren(el('div', { class: 'workspace' },
    wsHead('APIs', 'the corpus · shared by every project',
      createAction('+ Add API', () => showNewApi())),
    el('p', { class: 'muted' },
      'Every API the laboratory holds, whether or not a project references it. '
      + 'Pick one to browse its endpoints and what is known about them. Saving a '
      + 'request needs a project, because a saved request belongs to one.'),
    S.apis.length
      ? indexList(S.apis.map((a) => {
        const cred = a.error ? null : credState(a.auth);
        return {
          name: a.id,
          description: a.error ? `invalid: ${a.error}` : a.name,
          warn: Boolean(a.error),
          onclick: () => (a.error ? null : selectApi(a.id)),
          meta: a.error ? [] : [
            el('span', {}, `${a.endpoint_count} ep`),
            a.specifications.length > 1
              ? el('span', {}, `${a.specifications.length} specs`) : null,
            a.run_count ? el('span', {}, `${a.run_count} runs`) : null,
            cred.flag ? el('span', { class: 'cred-missing' }, cred.short) : null,
          ].filter(Boolean),
        };
      }))
      : indexEmpty('No APIs yet. Add one from a document, or describe one by hand.')));
}

/** Every credential reference the workspace declares, and whether it resolves.
 *
 *  An inventory, not a store. There is no form here and no POST behind it: a
 *  credential is *named* in the corpus and *lives* somewhere else, and a screen
 *  that accepted a value would be the one place that invariant broke.
 *
 *  What it answers is the question an operator actually has — which of the
 *  credentials this workspace needs can this machine reach — which is a
 *  property of the machine and changes without the corpus changing at all.
 */
async function showSecrets() {
  S.view = 'workspace-secrets';
  S.projectId = null; S.project = null;
  S.apiId = null; S.api = null; S.endpointId = null; S.detail = null;
  $('#endpoint-pane').hidden = true;
  location.hash = '#/secrets';
  navHead();
  clearNav();
  crumbs();

  $('#welcome').hidden = true;
  const ws = $('#workspace');
  ws.hidden = false;
  ws.replaceChildren(el('div', { class: 'workspace' },
    wsHead('Secrets', 'references · never values'),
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

  ws.replaceChildren(el('div', { class: 'workspace' },
    wsHead('Secrets', 'references · never values'),
    el('p', { class: 'muted' },
      'Every credential this workspace names, and whether this machine can '
      + 'reach it. Nothing here holds a value and nothing here accepts one — a '
      + 'reference is committed, shown and logged; the value is fetched at '
      + 'request time, behind the redactor, and never enters this process’s '
      + 'memory except to be sent.'),
    el('div', { class: 'banner info' },
      el('b', {}, 'absent and unresolved are different answers'),
      '“The store answered and there is nothing there” sends you to add a '
      + 'secret. “We could not ask” sends you to fix a credential, a network or '
      + 'a missing SDK. Reporting the second as the first is how somebody ends '
      + 'up populating a vault entry that already existed.'),
    el('h3', {}, 'Providers'),
    el('p', { class: 'muted' },
      'A reference is ‘provider:path’. With no prefix it is an environment '
      + 'variable, which is what most of the corpus uses.'),
    el('table', { class: 'rows' },
      el('thead', {}, el('tr', {},
        el('th', {}, 'provider'), el('th', {}, 'reference looks like'),
        el('th', {}, 'needs'))),
      el('tbody', {}, SECRET_PROVIDERS.map(([id, example, needs]) => el('tr', {},
        el('td', { class: 'mono' }, id),
        el('td', { class: 'mono dim' }, example),
        el('td', { class: 'dim' }, needs))))),
    el('h3', {}, `In use (${data.secrets.length})`),
    data.secrets.length
      ? el('table', { class: 'rows' },
        el('thead', {}, el('tr', {},
          el('th', {}, 'reference'), el('th', {}, 'provider'),
          el('th', {}, 'state'), el('th', {}, 'used by'))),
        el('tbody', {}, data.secrets.map((s) => el('tr', {},
          el('td', { class: 'mono' }, s.ref),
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
        + 'target or a profile names one.')));
}

/** The workspace's profiles, reached without going through a project. */
async function showWorkspaceProfiles() {
  S.view = 'workspace-profiles';
  S.projectId = null; S.project = null;
  S.apiId = null; S.api = null; S.endpointId = null; S.detail = null;
  $('#endpoint-pane').hidden = true;
  location.hash = '#/profiles';
  navHead();

  const data = await api('/api/profiles');
  clearNav();

  // Grouped by side, and inside the source side by whether a profile is bound
  // to one API. The three headings are the three an operator thinks in; the
  // model underneath still keeps them as two axes, so `usable_for` goes on
  // refusing what it always refused.
  const groups = [
    ['APIs', data.profiles.filter((p) => p.bound_api)],
    ['Source', data.profiles.filter((p) => !p.bound_api && p.category !== 'destination')],
    ['Destination', data.profiles.filter((p) => !p.bound_api && p.category === 'destination')],
  ];

  $('#welcome').hidden = true;
  const ws = $('#workspace');
  ws.hidden = false;
  ws.replaceChildren(el('div', { class: 'workspace' },
    wsHead('Authentication Profiles', 'workspace level · shared by every project',
      createAction('+ Create Profile', () => showProfileForm())),
    el('p', { class: 'muted' },
      'How you authenticate, described once. A profile is owned by nobody: not by '
      + 'an API, whose requirement says what the provider demands, and not by a '
      + 'project, because the same key answers endpoints across several. It names a '
      + 'credential by reference and never holds one.'),
    data.profiles.length
      ? el('table', { class: 'rows' },
        el('thead', {}, el('tr', {},
          el('th', {}, 'name'), el('th', {}, 'type'), el('th', {}, 'sends'),
          el('th', {}, 'credential'), el('th', {}, ''))),
        // One tbody per group, so the three headings an operator asked for are
        // rows in the table they label rather than a second list somewhere else.
        ...groups.filter(([, m]) => m.length).map(([heading, members]) => el('tbody', {},
          el('tr', { class: 'group-row' },
            el('td', { colspan: '5' }, heading)),
          ...members.map((pr) => el('tr', {},
          el('td', {}, el('button', {
            class: 'btn ghost', style: 'padding:1px 8px',
            onclick: () => showProfile(pr.id),
          }, pr.name),
            pr.bound_api
              ? el('div', { class: 'field-note' }, 'answers ', el('code', {}, pr.bound_api))
              : null,
            (pr.tags || []).length
              ? el('div', { class: 'tags' },
                ...pr.tags.map((t) => el('span', { class: 'tag' }, t)))
              : null,
            !pr.executable
              ? el('div', { class: 'field-note unknown-val' },
                'configured · unsupported for execution')
              : null),
          el('td', { class: 'mono' }, pr.type),
          el('td', { class: 'mono' }, profileSends(pr)),
          el('td', {}, credentialPill(pr.credential)),
          el('td', {}, el('button', {
            class: 'btn ghost',
            onclick: async () => {
              if (!confirm(`Delete profile "${pr.name}"?\n\n`
                + 'Saved requests in ANY project that selected it keep the selection '
                + 'and report it as missing — nothing is silently sent '
                + 'unauthenticated.')) return;
              await api(`/api/profiles/${pr.id}`, { method: 'DELETE' });
              showWorkspaceProfiles();
            },
          }, 'delete')))))))
      : el('p', { class: 'muted' }, 'None yet.'),
    ...(data.errors || []).map((e) => el('div', { class: 'banner warn' },
      el('b', {}, 'A profile file could not be read'), e))));
  crumbs();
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
async function showWorkspaceDestinations() {
  S.view = 'workspace-destinations';
  S.projectId = null; S.project = null;
  S.apiId = null; S.api = null; S.endpointId = null; S.detail = null;
  $('#endpoint-pane').hidden = true;
  location.hash = '#/destinations';
  navHead();

  const data = await api('/api/destinations');
  clearNav();

  $('#welcome').hidden = true;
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
          el('th', {}, 'name'), el('th', {}, 'type'), el('th', {}, 'connection'),
          el('th', {}, 'credential'), el('th', {}, ''))),
        el('tbody', {}, data.destinations.flatMap((d) => [el('tr', {
          class: 'clickable' + (S.openDestination === d.id ? ' sel' : ''),
          onclick: (ev) => {
            // A click on `test`, `delete` or the name button is that action,
            // not a row selection.
            if (ev.target.closest('button')) return;
            S.openDestination = S.openDestination === d.id ? null : d.id;
            showWorkspaceDestinations();
          },
        },
          el('td', {},
            el('button', {
              class: 'btn ghost', style: 'padding:1px 8px',
              onclick: () => showDestinationForm(d),
            }, d.name),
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
                (d.auth && d.auth.detail) || 'no profile')),
          el('td', {},
            d.type === 'snowflake'
              ? el('button', {
                class: 'btn ghost',
                onclick: () => testDestination({ ...d, destination_id: d.id }),
              }, 'test')
              : null,
            el('button', {
              class: 'btn ghost',
              onclick: async () => {
                if (!confirm(`Delete destination "${d.name}"?\n\n`
                  + 'Projects and ingestion plans in ANY project that reference it '
                  + 'keep the reference and report it as missing — nothing silently '
                  + 'loses its destination.')) return;
                await api(`/api/destinations/${d.id}`, { method: 'DELETE' });
                showWorkspaceDestinations();
              },
            }, 'delete'))),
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
                  + 'the file behind it — the password is reached through the '
                  + 'profile above, by reference.')))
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
  let data;
  try {
    data = await api('/api/projects');
  } catch (e) {
    // The backend being unreachable is reported in the content area, where the
    // rest of this screen is. Left in place rather than auto-hidden: an empty
    // screen with no explanation reads as "the site is broken".
    $('#welcome').hidden = true;
    $('#workspace').hidden = false;
    $('#workspace').replaceChildren(el('div', { class: 'workspace' },
      el('div', { class: 'banner blocked' },
        el('b', {}, 'Cannot reach the workbench backend'), e.message)));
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
      ? indexList(S.projects.map((p) => ({
        name: p.name,
        description: p.error || p.description,
        tags: p.tags,
        warn: Boolean(p.error),
        onclick: () => openProject(p.id),
        meta: p.error ? [] : [
          el('span', {}, `${p.api_count} API${p.api_count === 1 ? '' : 's'}`),
          el('span', {}, `${p.endpoint_count} ep`),
          p.saved_request_count ? el('span', {}, `${p.saved_request_count} saved`) : null,
          p.run_count ? el('span', {}, `${p.run_count} runs`) : null,
        ].filter(Boolean),
      })))
      : indexEmpty('No projects yet. Create one, then add an API to it.')));
}

/** The create-project screen. A form in the workspace, not a browser prompt:
 *  a project now carries a description and tags, and `prompt()` can collect
 *  exactly one string with no room to say what any of them mean. */
function showCreateProject() {
  S.view = 'projects';
  $('#welcome').hidden = true;
  $('#endpoint-pane').hidden = true;
  const ws = $('#workspace');
  ws.hidden = false;

  const name = el('input', { type: 'text', id: 'np-name', placeholder: 'Rent roll ingestion' });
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
    el('div', { class: 'actions' },
      el('button', { class: 'btn primary', onclick: submit }, 'Create project'),
      el('button', { class: 'btn ghost', onclick: () => backToProjects() }, 'Cancel'))));

  name.focus();
}

async function openProject(projectId) {
  S.projectId = projectId;
  S.view = 'project';
  S.apiId = null; S.api = null; S.endpointId = null; S.detail = null;
  S.savedRequestId = null; S.savedRequestName = null;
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
    list.append(el('button', {
      class: 'api-item' + (m.api_id === S.apiId ? ' active' : ''),
      'aria-label': `${m.api_id}, ${m.endpoint_count} endpoints`,
      onclick: () => {
        if (m.state === 'missing') { toast(m.detail); return; }
        selectApi(m.api_id);
      },
    },
      el('span', { class: 'name' }, m.api_id),
      el('span', { class: `meta ${shape.tone}` },
        shape.note || `${m.endpoint_count} ep`,
        m.state === 'available' && m.run_count ? ` · ${m.run_count} runs` : '')));
  }
}

/* What each tab counts, when the number is worth knowing before you open it.
 * Activity has none on purpose: its count is the run history, which is not on
 * the project payload and would cost a request to put on a tab label. */
const TAB_COUNTS = {
  source: (p) => p.members.length,
  saved: (p) => p.saved_requests.length,
  destinations: (p) => (p.destinations || []).length,
  plans: (p) => (p.plans || []).length,
};

function showProjectOverview() {
  const p = S.project;
  $('#welcome').hidden = true;
  const ws = $('#workspace');
  ws.hidden = false;

  // Six sections, one screen each. They were one scroll: Activity sat below
  // Ingestion Plans, which sat below three tables, so the thing a person opens
  // a project to see was the thing furthest from the top.
  const sections = {
    activity: [], source: [], saved: [], profiles: [], destinations: [], plans: [],
  };
  let nodes = sections.source;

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
            + `${p.saved_requests.length} saved `
            + `request${p.saved_requests.length === 1 ? '' : 's'}`),
          p.description ? el('div', { class: 'ws-sub' }, p.description) : null,
          p.notes ? el('div', { class: 'ws-sub' }, p.notes) : null,
          (p.tags || []).length
            ? el('div', { class: 'tags', style: 'margin-top:6px' },
              ...p.tags.map((t) => el('span', { class: 'tag' }, t)))
            : null),
        createAction('+ Add API', showAddApi)));

  // -- source connections -------------------------------------------------
  nodes.push(el('p', { class: 'muted' },
    'Where this project reads from. Each is a reference to an API the laboratory '
    + 'already knows — the base URL, host allowlist, budget and endpoints stay in '
    + 'the corpus, so the same API can serve any number of projects. Which '
    + 'credential a request presents is chosen per saved request, from the '
    + 'authentication profiles below.'));
  if (!p.members.length) {
    nodes.push(el('p', { class: 'muted' },
      'This project has no APIs yet. Add API picks one the laboratory already '
      + 'knows; the project stores a reference to it and nothing else.'));
    nodes.push(el('div', { class: 'actions' },
      el('button', { class: 'btn primary', onclick: showAddApi }, 'Add API')));
  } else {
    nodes.push(el('table', { class: 'rows' },
      el('thead', {}, el('tr', {},
        el('th', {}, 'API'), el('th', {}, 'endpoints'), el('th', {}, 'runs'),
        el('th', {}, 'credential'), el('th', {}, ''))),
      el('tbody', {}, p.members.map((m) => el('tr', {},
        el('td', {},
          m.state === 'missing' || m.state === 'invalid'
            ? el('span', { class: 'unknown-val' }, m.api_id)
            : el('button', {
              class: 'btn ghost', style: 'padding:1px 8px',
              onclick: () => selectApi(m.api_id),
            }, m.api_id),
          m.state !== 'available'
            ? el('div', { class: 'field-note' }, m.detail || m.state)
            : el('div', { class: 'field-note' }, m.name)),
        el('td', {}, String(m.endpoint_count)),
        el('td', {}, String(m.run_count)),
        el('td', {}, m.auth ? credCell(m.auth) : el('span', { class: 'unknown-val' }, 'unknown')),
        el('td', {}, el('button', {
          class: 'btn ghost',
          onclick: async () => {
            if (!confirm(`Remove ${m.api_id} from this project?\n\n`
              + 'The API, its endpoints and its recorded runs are not touched — '
              + 'only this project\'s reference to it.')) return;
            S.project = await api(`/api/projects/${S.projectId}/apis/${m.api_id}`,
              { method: 'DELETE' });
            renderProjectNav();
            showProjectOverview();
          },
        }, 'remove')))))));
  }

  // -- saved requests -----------------------------------------------------
  nodes = sections.saved;
  nodes.push(el('p', { class: 'muted' },
    'A saved request is the top of the planner\'s precedence stack, persisted: '
    + 'only what you overrode. Everything below it — the specification\'s defaults, '
    + 'bench.yaml, the endpoint file — is still resolved fresh on every preview, '
    + 'so a default corrected in the corpus corrects these too.'));

  if (!p.saved_requests.length) {
    nodes.push(el('p', { class: 'muted' },
      'None yet. Open an endpoint, fill it in, and use Save Request.'));
  } else {
    nodes.push(el('table', { class: 'rows' },
      el('thead', {}, el('tr', {},
        el('th', {}, 'name'), el('th', {}, 'endpoint'), el('th', {}, 'overrides'),
        el('th', {}, 'target'), el('th', {}, ''))),
      el('tbody', {}, p.saved_requests.map((r) => {
        const overrides = Object.entries(r.parameters || {});
        return el('tr', {},
          el('td', {},
            el('button', {
              class: 'btn ghost', style: 'padding:1px 8px',
              onclick: () => openSavedRequest(r.id),
            }, r.name),
            r.state !== 'ok'
              ? el('div', { class: 'field-note cred-missing' }, r.detail)
              : null),
          el('td', { class: 'mono' },
            r.endpoint_ref || el('span', { class: 'unknown-val' }, r.endpoint_id),
            el('div', { class: 'field-note' }, r.api_id)),
          el('td', { class: 'mono' },
            overrides.length
              ? overrides.map(([k, v]) => el('div', {}, `${k}=${v}`))
              // Not a defect: inheriting every layer below is the common case.
              : el('span', { class: 'unknown-val' }, 'none — inherits everything')),
          el('td', { class: 'mono' },
            r.target_id || el('span', { class: 'unknown-val' }, 'the API\'s own')),
          el('td', {}, el('button', {
            class: 'btn ghost',
            onclick: async () => {
              if (!confirm(`Delete saved request "${r.name}"?\n\n`
                + 'Recorded runs are not affected: a run stores what it actually '
                + 'sent, and never points back at this file for its content.')) return;
              S.project = await api(`/api/projects/${S.projectId}/requests/${r.id}`,
                { method: 'DELETE' });
              showProjectOverview();
            },
          }, 'delete')));
      }))));
  }

  for (const err of p.saved_request_errors || []) {
    nodes.push(el('div', { class: 'banner warn' },
      el('b', {}, 'A saved request file could not be read'), err));
  }

  // -- authentication profiles --------------------------------------------
  nodes = sections.profiles;
  nodes.push(el('p', { class: 'muted' },
    'Workspace-level, shown here because this is where they get used — this same '
    + 'list appears in every project, and editing one here edits it everywhere. ',
    el('button', {
      class: 'btn ghost', style: 'padding:1px 8px',
      onclick: showWorkspaceProfiles,
    }, 'manage profiles')));

  if (!(p.profiles || []).length) {
    nodes.push(el('p', { class: 'muted' }, 'None yet.'));
  } else {
    nodes.push(el('table', { class: 'rows' },
      el('thead', {}, el('tr', {},
        el('th', {}, 'name'), el('th', {}, 'type'), el('th', {}, 'sends'),
        el('th', {}, 'credential'), el('th', {}, ''))),
      el('tbody', {}, p.profiles.map((pr) => el('tr', {},
        el('td', {},
          el('button', {
            class: 'btn ghost', style: 'padding:1px 8px',
            onclick: () => showProfile(pr.id),
          }, pr.name),
          !pr.executable
            ? el('div', { class: 'field-note unknown-val' },
              'configured · unsupported for execution')
            : null),
        el('td', { class: 'mono' }, pr.type),
        el('td', { class: 'mono' }, profileSends(pr)),
        el('td', {}, credentialPill(pr.credential)),
        el('td', {}, el('button', {
          class: 'btn ghost',
          onclick: async () => {
            if (!confirm(`Delete profile "${pr.name}"?\n\n`
              + 'Saved requests that selected it keep the selection and report it '
              + 'as missing — nothing is silently sent unauthenticated.')) return;
            await api(`/api/profiles/${pr.id}`,
              { method: 'DELETE' });
            S.project = await api(`/api/projects/${S.projectId}`);
            showProjectOverview();
          },
        }, 'delete')))))));
  }
  for (const err of p.profile_errors || []) {
    nodes.push(el('div', { class: 'banner warn' },
      el('b', {}, 'A profile file could not be read'), err));
  }
  nodes.push(el('div', { class: 'actions' },
    el('button', { class: 'btn', onclick: () => showProfileForm() },
      '+ Create Authentication Profile')));

  // -- destination connections --------------------------------------------
  nodes = sections.destinations;
  nodes.push(el('p', { class: 'muted' },
    'Where this project writes to. A destination is defined once for the whole '
    + 'workspace and referenced here, so two projects pointing at one warehouse '
    + 'cannot hold two versions of it. Its credential is a reference to a '
    + 'destination-side authentication profile — no password is stored in the '
    + 'destination, and none is shown here.'));

  const dests = p.destinations || [];
  if (!dests.length) {
    nodes.push(el('p', { class: 'muted' },
      'None yet. Create one, or add a destination that already exists in the '
      + 'workspace.'));
  } else {
    nodes.push(el('table', { class: 'rows' },
      el('thead', {}, el('tr', {},
        el('th', {}, 'name'), el('th', {}, 'type'), el('th', {}, 'connection'),
        el('th', {}, 'credential'), el('th', {}, ''))),
      el('tbody', {}, dests.map((d) => el('tr', {},
        el('td', {},
          d.state === 'missing'
            ? el('span', { class: 'unknown-val' }, d.destination_id)
            : el('button', {
              class: 'btn ghost', style: 'padding:1px 8px',
              onclick: () => showDestinationForm(d),
            }, d.name),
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
              (d.auth && d.auth.detail) || 'no profile')),
        el('td', {},
          d.state !== 'missing' && d.type === 'snowflake'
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
  nodes.push(el('div', { class: 'actions' },
    el('button', { class: 'btn', onclick: () => showDestinationForm() },
      '+ Create Destination Connection'),
    el('button', { class: 'btn ghost', onclick: showAddDestination },
      'Add existing destination'),
    el('button', { class: 'btn ghost', onclick: showWorkspaceDestinations },
      'manage destinations')));

  // -- ingestion plans ----------------------------------------------------
  nodes = sections.plans;
  nodes.push(el('p', { class: 'muted' },
    'A plan points at one saved request and one of this project\'s destinations. '
    + 'Neither configuration is copied into it. The dataset is what you confirm — '
    + 'the laboratory nominates record candidates and deliberately does not pick '
    + 'one for you. Plans are not executable yet.'));

  const plans = p.plans || [];
  if (!plans.length) {
    nodes.push(el('p', { class: 'muted' },
      p.saved_requests.length
        ? 'None yet.'
        : 'None yet — a plan needs a saved request to use as its source.'));
  } else {
    nodes.push(el('table', { class: 'rows' },
      el('thead', {}, el('tr', {},
        el('th', {}, 'name'), el('th', {}, 'source'), el('th', {}, 'destination'),
        el('th', {}, 'dataset'), el('th', {}, 'table'), el('th', {}, ''))),
      el('tbody', {}, plans.map((pl) => el('tr', {},
        el('td', {},
          el('button', {
            class: 'btn ghost', style: 'padding:1px 8px',
            onclick: () => showPlanForm(pl),
          }, pl.name)),
        el('td', { class: 'mono' },
          pl.source.state === 'ok'
            ? el('div', {}, pl.source.name,
              el('div', { class: 'field-note' },
                `${pl.source.api_id} · ${pl.source.endpoint_id}`))
            : el('span', { class: 'unknown-val cred-missing' }, pl.source.detail)),
        el('td', { class: 'mono' },
          pl.destination.state === 'ok'
            ? el('div', {}, pl.destination.name,
              el('div', { class: 'field-note' }, pl.destination.type))
            : el('span', { class: 'unknown-val' }, pl.destination.detail)),
        el('td', { class: 'mono' },
          pl.dataset_path || el('span', { class: 'unknown-val' }, 'not confirmed')),
        el('td', { class: 'mono' },
          pl.destination_table || el('span', { class: 'unknown-val' }, 'not set')),
        el('td', {},
          // A run button appears when everything it needs is linked. When it is
          // not, the row says what is missing instead of offering an action
          // that would only answer with a refusal.
          pl.ready_to_run
            ? el('button', {
              class: 'btn primary',
              onclick: () => runPlan(pl),
            }, 'Run')
            : el('div', { class: 'field-note unknown-val' },
              'needs ', pl.missing.join(', ')),
          el('button', {
            class: 'btn ghost',
            onclick: async () => {
              if (!confirm(`Delete ingestion plan "${pl.name}"?`)) return;
              S.project = await api(`/api/projects/${S.projectId}/plans/${pl.id}`,
                { method: 'DELETE' });
              showProjectOverview();
            },
          }, 'delete')))))));
  nodes.push(el('div', { id: 'plan-run' }));
  }
  for (const err of p.plan_errors || []) {
    nodes.push(el('div', { class: 'banner warn' },
      el('b', {}, 'An ingestion plan file could not be read'), err));
  }
  if (p.saved_requests.length) {
    nodes.push(el('div', { class: 'actions' },
      el('button', { class: 'btn', onclick: () => showPlanForm() },
        '+ Create Ingestion Plan')));
  }

  // -- activity -----------------------------------------------------------
  nodes = sections.activity;
  nodes.push(el('div', { id: 'project-activity' },
    el('p', { class: 'muted' }, 'Loading…')));

  const TABS = [
    ['activity', 'Activity'],
    ['source', 'Source Connections'],
    ['saved', 'Saved Requests'],
    ['profiles', 'Authentication Profiles'],
    ['destinations', 'Destination Connections'],
    ['plans', 'Ingestion Plans'],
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
      el('td', {}, r.origin.kind === 'saved_request'
        ? el('span', {}, r.origin.saved_request)
        : el('span', { class: 'unknown-val' }, r.origin.kind)),
      el('td', {}, String(r.request_count)),
      el('td', {}, Object.entries(r.outcomes).map(([k, v]) =>
        el('span', { class: `outcome o-${k}`, style: 'margin-right:4px' }, `${k} ${v}`))))))));
}

/* ── authentication profiles ───────────────────────────────────
 *
 * A profile is how the *user* authenticates; an endpoint's requirement is what
 * the *provider* demands. The screens below never merge those two, and nothing
 * here selects a profile on anybody's behalf: a selection is an act, recorded
 * on the saved request.
 */

/** Which fields a type gives meaning to. The form shows only these. */
const PROFILE_FIELDS = {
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

const PROFILE_LABELS = {
  none: 'None', api_key_header: 'API Key · header', api_key_query: 'API Key · query',
  bearer: 'Bearer Token', basic: 'Basic Auth', oauth2: 'OAuth2',
  openid_connect: 'OpenID Connect', mtls: 'mTLS',
  oauth2_client_credentials: 'OAuth2 · client credentials',
  basic_composite: 'Basic · compound username',
  body_credential: 'Credential in request body',
};

const EXECUTABLE_TYPES = new Set(['none', 'api_key_header', 'api_key_query', 'bearer']);

/* The stores a reference can address. `needs` is what this machine must have
 * installed to *ask* — its absence reports `unresolved` against the reference,
 * never `absent`, because "we could not ask" is not "there is nothing there". */
const SECRET_PROVIDERS = [
  ['env', 'OCM_API_KEY  ·  env:OCM_API_KEY', 'nothing — the process environment'],
  ['aws', 'aws:prod/lab/ocm#api_key', 'boto3, and ambient AWS credentials'],
  ['azure', 'azure:https://v.vault.azure.net/#ocm-key',
    'azure-keyvault-secrets, azure-identity'],
  ['gcp', 'gcp:projects/123/secrets/ocm/versions/latest',
    'google-cloud-secret-manager'],
  ['databricks', 'databricks:lab-scope#ocm-key', 'databricks-sdk'],
];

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

function profileSends(p) {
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

/** Step 1: the type. Step 2: only the fields that type gives meaning to. */
/* The three choices an operator makes, over the two axes the model keeps.
 *
 * "API" is not a third category — asked whether an api-category profile is
 * usable for `source`, the answer would have to be yes, and a value that can
 * never answer no enforces nothing. So the picker offers three and stores two:
 * which side (category) and how far it reaches (bound_api). */
const PROFILE_SCOPES = [
  ['api', 'One API'],
  ['source', 'Source connections — any API'],
  ['destination', 'Destination connections'],
  ['both', 'Either side'],
];

const profileScope = (d) => {
  if (d.category === 'destination') return 'destination';
  if (d.category === 'both') return 'both';
  return d.bound_api ? 'api' : 'source';
};

function applyProfileScope(d, scope) {
  if (scope === 'api') { d.category = 'source'; d.bound_api = d.bound_api || ''; return; }
  d.category = scope === 'both' ? 'both' : scope;
  d.bound_api = null;
}

async function showProfileForm(existing = null) {
  $('#welcome').hidden = true;
  const ws = $('#workspace');
  ws.hidden = false;
  S.profileDraft = existing
    ? {
      category: 'both', bound_api: null, ...existing,
      scopes: (existing.scopes || []).join(' '),
      tags: (existing.tags || []).join(', '),
    }
    : {
      name: '', type: 'none', category: 'both', bound_api: null, parameter: '',
      scheme: 'Bearer', scopes: '', secret_ref: '', tags: '',
    };

  // The binding picker needs the corpus. Fetched once here rather than per
  // render, and tolerated as empty: a workspace with no APIs can still create a
  // profile, it just has nothing to bind one to.
  if (!S.apis) {
    try { S.apis = (await api('/api/apis')).apis; } catch { S.apis = []; }
  }

  const render = () => {
    const d = S.profileDraft;
    const fields = PROFILE_FIELDS[d.type] || [];
    const grid = el('div', { class: 'grid' },
      el('label', { for: 'pf-name' }, 'Name'),
      el('div', {},
        el('input', {
          type: 'text', id: 'pf-name', value: d.name,
          placeholder: 'OCM Production',
          oninput: (e) => { d.name = e.target.value; },
        }),
        el('div', { class: 'field-note' },
          'Yours to recognise. A filesystem-safe id is derived from it.')),
      el('label', {}, 'Used for'),
      el('div', {},
        el('select', {
          id: 'pf-scope',
          onchange: (e) => { applyProfileScope(d, e.target.value); render(); },
        }, PROFILE_SCOPES.map(([v, label]) => el('option', {
          value: v, selected: v === profileScope(d) ? '' : null,
        }, label))),
        el('div', { class: 'field-note' },
          'A warehouse password and an API key are both credentials and are not '
          + 'interchangeable. A destination will only offer profiles usable on its '
          + 'side, so a source key cannot be selected as a warehouse credential.')),
      // The binding, and only when the scope calls for one. Two axes: which
      // side a profile authenticates, and how far it reaches. Open Charge Map's
      // key answers Open Charge Map and nothing else — that is this field, and
      // it is what stops the key being offered on an Elexon request.
      profileScope(d) === 'api'
        ? el('label', { for: 'pf-bound' }, 'API', el('span', { class: 'req' }, ' *'))
        : null,
      profileScope(d) === 'api'
        ? el('div', {},
          el('select', {
            id: 'pf-bound',
            onchange: (e) => { d.bound_api = e.target.value || null; },
          },
          el('option', { value: '' }, '— choose an API —'),
          (S.apis || []).map((a) => el('option', {
            value: a.id, selected: a.id === d.bound_api ? '' : null,
          }, a.id))),
          el('div', { class: 'field-note' },
            'This profile is offered only for requests against this API. '
            + 'Leave the scope on "Source" instead if the credential answers more '
            + 'than one.'))
        : null,
      el('label', { for: 'pf-tags' }, 'Tags'),
      el('div', {},
        el('input', {
          type: 'text', id: 'pf-tags', value: d.tags || '',
          placeholder: 'prod, billing',
          oninput: (e) => { d.tags = e.target.value; },
        }),
        el('div', { class: 'field-note dim' },
          'Comma separated. Tags filter lists — no tag ever decides which '
          + 'profile answers a request. That is what "Used for" is for, and it '
          + 'is checked.')),
      el('label', {}, 'Authentication type'),
      el('div', {},
        el('select', {
          id: 'pf-type',
          onchange: (e) => { d.type = e.target.value; render(); },
        }, Object.keys(PROFILE_FIELDS).map((t) => el('option', {
          value: t, selected: t === d.type ? '' : null,
        }, PROFILE_LABELS[t]))),
        !EXECUTABLE_TYPES.has(d.type)
          ? el('div', { class: 'banner warn', style: 'margin-top:8px' },
            el('b', {}, 'Configured, unsupported for execution'),
            `${PROFILE_LABELS[d.type]} can be described and kept here, and it will take `
            + 'part in matching. This build\'s transport cannot present it, so a request '
            + 'selecting it is refused rather than sent unauthenticated. That is not the '
            + 'same as the profile being invalid.')
          : null),
    );

    for (const f of fields) {
      grid.append(el('label', { for: `pf-${f}` }, FIELD_LABELS[f]));
      grid.append(el('div', {},
        el('input', {
          type: 'text', id: `pf-${f}`, value: d[f] || '',
          placeholder: f === 'secret_ref' ? 'ocm/prod-key' : '',
          oninput: (e) => { d[f] = e.target.value; },
        }),
        el('div', { class: 'field-note' }, FIELD_HELP[f])));
    }

    ws.replaceChildren(el('div', { class: 'workspace' },
      el('div', { class: 'ws-head' },
        el('div', { class: 'ws-title' },
          existing ? `Edit ${existing.name}` : 'Create Authentication Profile'),
        el('div', { class: 'ws-sub' }, S.project ? S.project.name : S.projectId)),
      el('p', { class: 'muted' },
        'A profile describes what you can present. Which endpoints it satisfies is '
        + 'worked out by matching it against what each endpoint requires — you do not '
        + 'attach it to an API here.'),
      grid,
      el('div', { class: 'actions' },
        el('button', { class: 'btn primary', onclick: () => saveProfile(existing) },
          existing ? 'Save profile' : 'Create Profile'),
        el('button', { class: 'btn ghost', onclick: showProjectOverview }, 'Cancel')),
      el('div', { id: 'profile-error' })));
  };
  render();
}

/* ---------------------------------------------------------------------------
 * Destination connections
 *
 * A destination is workspace-level and reached through a project, so these
 * forms create/edit the shared definition and the project holds a reference.
 * `config` is connection metadata only — the model has no field a credential
 * could occupy, and the password is reached through the selected profile.
 * ------------------------------------------------------------------------- */

const SNOWFLAKE_FIELDS = ['account', 'user', 'warehouse', 'database', 'schema', 'role'];

const SNOWFLAKE_HELP = {
  account: 'Account identifier, e.g. ab12345.eu-west-1. Not a URL.',
  user: 'The Snowflake login name. Its password comes from the profile below.',
  warehouse: 'Optional. Not needed to test the connection.',
  database: 'Optional.',
  schema: 'Optional.',
  role: 'Optional.',
};

/** Return to wherever the form was opened from. */
function leaveDestinationForm() {
  if (S.projectId) showProjectOverview(); else showWorkspaceDestinations();
}

async function showDestinationForm(existing = null) {
  $('#welcome').hidden = true;
  const ws = $('#workspace');
  ws.hidden = false;
  // Read from the workspace rather than the open project's payload: this form
  // is reachable with no project at all, and /api/profiles is the one source
  // either way.
  let allProfiles = [];
  let usableTypes = {};
  try {
    allProfiles = (await api('/api/profiles')).profiles;
    usableTypes = (await api('/api/destinations')).usable_profile_types || {};
  } catch (e) {
    toast(e.message);
  }
  S.destDraft = existing
    ? {
      name: existing.name || '', type: existing.type || 'snowflake',
      auth_profile_id: existing.auth_profile_id || '',
      ...Object.fromEntries(SNOWFLAKE_FIELDS.map((f) => [f, (existing.config || {})[f] || ''])),
    }
    : {
      name: '', type: 'snowflake', auth_profile_id: '',
      ...Object.fromEntries(SNOWFLAKE_FIELDS.map((f) => [f, ''])),
    };

  const render = () => {
    const d = S.destDraft;
    // Two filters, and the second is the one that matters. A profile has to be
    // for this side, AND its type has to be something the destination can
    // actually present: Snowflake authenticates with a user and a password, so
    // an api_key_query profile cannot serve it however it is categorised.
    // Offering one invites somebody to pick a credential that cannot work and
    // read the refusal as their password being wrong.
    const fits = usableTypes[d.type] || null;
    const usable = allProfiles
      .filter((pr) => pr.category === 'destination' || pr.category === 'both')
      .filter((pr) => !fits || fits.includes(pr.type));

    const grid = el('div', { class: 'grid' },
      el('label', { for: 'df-name' }, 'Name'),
      el('div', {},
        el('input', {
          type: 'text', id: 'df-name', value: d.name, placeholder: 'Analytics Warehouse',
          oninput: (e) => { d.name = e.target.value; },
        }),
        el('div', { class: 'field-note' },
          'Yours to recognise. A filesystem-safe id is derived from it.')),
      el('label', {}, 'Type'),
      el('div', {},
        el('select', {
          id: 'df-type', onchange: (e) => { d.type = e.target.value; render(); },
        }, ['snowflake', 'http'].map((t) => el('option', {
          value: t, selected: t === d.type ? '' : null,
        }, t))),
        el('div', { class: 'field-note' },
          'Snowflake is the first warehouse this build can contact. Other '
          + 'destinations are added when an integration needs one.')),
    );

    if (d.type === 'snowflake') {
      for (const f of SNOWFLAKE_FIELDS) {
        grid.append(el('label', { for: `df-${f}` }, f));
        grid.append(el('div', {},
          el('input', {
            type: 'text', id: `df-${f}`, value: d[f] || '',
            oninput: (e) => { d[f] = e.target.value; },
          }),
          el('div', { class: 'field-note' }, SNOWFLAKE_HELP[f])));
      }
    }

    grid.append(el('label', {}, 'Authentication profile'));
    grid.append(el('div', {},
      el('select', {
        id: 'df-profile',
        onchange: (e) => { d.auth_profile_id = e.target.value; },
      },
      el('option', { value: '', selected: d.auth_profile_id ? null : '' }, '— none —'),
      usable.map((pr) => el('option', {
        value: pr.id, selected: pr.id === d.auth_profile_id ? '' : null,
      }, `${pr.name} (${pr.type} · ${pr.category})`))),
      el('div', { class: 'field-note' },
        usable.length
          ? `Destination-side profiles of type ${(fits || ['any']).join(' or ')}. `
            + 'The password itself lives behind the profile\'s secret reference '
            + 'and never in this destination.'
          : `No profile fits yet. ${d.type} authenticates with `
            + `${(fits || ['a credential']).join(' or ')}, so create one of that `
            + 'type with category "destination" and it will appear here.')));

    ws.replaceChildren(el('div', { class: 'workspace' },
      el('div', { class: 'ws-head' },
        el('div', { class: 'ws-title' },
          existing ? `Edit ${existing.name}` : 'Create Destination Connection'),
        el('div', { class: 'ws-sub' },
          S.project ? S.project.name : 'workspace level')),
      el('p', { class: 'muted' },
        'Connection metadata here, credentials behind a profile reference. '
        + 'Creating a destination contacts nothing — use Test Connection when you '
        + 'want to find out whether it answers.',
        S.projectId
          ? ' A new destination is added to this project as well as the workspace.'
          : ' Created at the workspace level; open a project to use it there.'),
      grid,
      el('div', { class: 'actions' },
        el('button', { class: 'btn primary', onclick: () => saveDestination(existing) },
          existing ? 'Save destination' : 'Create Destination'),
        // Testing needs something to test, and the test route addresses a
        // destination by id -- so this saves first and then connects, which is
        // also what somebody means when they press it. The lifecycle stays
        // create -> configure -> test -> ready; this just puts the third step
        // where you are when you finish the second.
        d.type === 'snowflake'
          ? el('button', {
            class: 'btn',
            onclick: () => saveDestination(existing, { thenTest: true }),
          }, existing ? 'Save and test connection' : 'Create and test connection')
          : null,
        el('button', { class: 'btn ghost', onclick: leaveDestinationForm }, 'Cancel')),
      el('div', { id: 'destination-form-test' }),
      el('div', { id: 'destination-error' })));
  };
  render();
}

async function saveDestination(existing, { thenTest = false } = {}) {
  const d = S.destDraft;
  const config = {};
  if (d.type === 'snowflake') {
    for (const f of SNOWFLAKE_FIELDS) if ((d[f] || '').trim()) config[f] = d[f].trim();
  }
  const body = {
    name: d.name, type: d.type, config,
    auth_profile_id: d.auth_profile_id || null,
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
 * Ingestion plans
 * ------------------------------------------------------------------------- */

function showPlanForm(existing = null) {
  $('#welcome').hidden = true;
  const ws = $('#workspace');
  ws.hidden = false;
  const p = S.project;
  S.planDraft = existing
    ? {
      name: existing.name || '',
      saved_request_id: existing.saved_request_id || '',
      destination_id: existing.destination_id || '',
      dataset_path: existing.dataset_path || '',
      destination_table: existing.destination_table || '',
    }
    : {
      name: '',
      saved_request_id: (p.saved_requests[0] || {}).id || '',
      destination_id: '',
      dataset_path: '',
      destination_table: '',
    };

  const d = S.planDraft;
  // Only this project's destinations. Choosing another project's warehouse is
  // refused by the service too; not offering it is the honest interface.
  const choices = (p.destinations || []).filter((x) => x.state !== 'missing');

  const grid = el('div', { class: 'grid' },
    el('label', { for: 'pl-name' }, 'Name'),
    el('div', {},
      el('input', {
        type: 'text', id: 'pl-name', value: d.name, placeholder: 'Charge points nightly',
        oninput: (e) => { d.name = e.target.value; },
      })),
    el('label', {}, 'Source'),
    el('div', {},
      el('select', {
        id: 'pl-source',
        onchange: (e) => { d.saved_request_id = e.target.value; },
      }, p.saved_requests.map((r) => el('option', {
        value: r.id, selected: r.id === d.saved_request_id ? '' : null,
      }, `${r.name} — ${r.api_id}/${r.endpoint_id}`))),
      el('div', { class: 'field-note' },
        'A saved request in this project. The API, endpoint, target and '
        + 'credential all resolve through it rather than being repeated here.')),
    el('label', {}, 'Destination'),
    el('div', {},
      el('select', {
        id: 'pl-dest',
        onchange: (e) => { d.destination_id = e.target.value; },
      },
      el('option', { value: '', selected: d.destination_id ? null : '' },
        '— choose later —'),
      choices.map((x) => el('option', {
        value: x.destination_id, selected: x.destination_id === d.destination_id ? '' : null,
      }, `${x.name} (${x.type})`))),
      el('div', { class: 'field-note' },
        choices.length
          ? 'One of this project\'s destination connections. The plan stores the '
            + 'reference; no account, warehouse or credential is copied into it.'
          : 'This project has no destinations yet. Add one and it will appear here.')),
    el('label', { for: 'pl-dataset' }, 'Dataset path'),
    el('div', {},
      el('input', {
        type: 'text', id: 'pl-dataset', value: d.dataset_path, placeholder: '$.data',
        oninput: (e) => { d.dataset_path = e.target.value; },
      }),
      el('div', { class: 'field-note' },
        'Which records to move, in $.a[].b notation. Your decision: the '
        + 'laboratory nominates candidates with caveats and does not choose one. '
        + 'Leave blank until you have confirmed it.')),
    el('label', { for: 'pl-table' }, 'Destination table'),
    el('div', {},
      el('input', {
        type: 'text', id: 'pl-table', value: d.destination_table,
        placeholder: 'RAW.PUBLIC.CHARGE_POINTS',
        oninput: (e) => { d.destination_table = e.target.value; },
      }),
      el('div', { class: 'field-note' },
        'NAME, SCHEMA.NAME or DATABASE.SCHEMA.NAME. Created if it does not '
        + 'exist, with the record in a VARIANT column plus provenance — no '
        + 'schema is inferred from your data.')),
  );

  ws.replaceChildren(el('div', { class: 'workspace' },
    el('div', { class: 'ws-head' },
      el('div', { class: 'ws-title' },
        existing ? `Edit ${existing.name}` : 'Create Ingestion Plan'),
      el('div', { class: 'ws-sub' }, p.name)),
    el('p', { class: 'muted' },
      'Two references and one decision. This plan is not executable — it records '
      + 'what would move, from where, to where.'),
    grid,
    el('div', { class: 'actions' },
      el('button', { class: 'btn primary', onclick: () => savePlan(existing) },
        existing ? 'Save plan' : 'Create Plan'),
      el('button', { class: 'btn ghost', onclick: showProjectOverview }, 'Cancel')),
    el('div', { id: 'plan-error' })));
}

/** Run a plan: one request to the source, one write to the destination.
 *
 * Confirmed first, because it is the one action in the workbench that both
 * spends request budget against a provider AND writes to somebody's warehouse.
 */
async function runPlan(pl) {
  const mode = confirm(
    `Run "${pl.name}"?\n\n`
    + `This sends a real request to ${pl.source.api_id || 'the source'} and writes `
    + `the result into ${pl.destination_table || 'the destination table'}.\n\n`
    + 'OK = replace (truncate the table first)\n'
    + 'Cancel = append (add to what is there)')
    ? 'replace' : 'append';

  const box = $('#plan-run');
  if (box) box.replaceChildren(el('p', { class: 'muted' }, `Running ${pl.name}…`));
  try {
    const r = await post(`/api/projects/${S.projectId}/plans/${pl.id}/run`, { mode });
    const load = r.load;
    if (box) {
      box.replaceChildren(el('div', { class: `banner ${load.loaded ? 'ok' : 'warn'}` },
        el('b', {}, `${pl.name}: ${load.status}`),
        load.detail,
        el('div', { class: 'field-note mono' },
          `${load.rows_offered} record(s) extracted at ${pl.dataset_path} · `
          + `${load.rows_loaded} written · mode ${load.mode} · run ${r.run_id}`)));
    }
  } catch (e) {
    if (box) {
      box.replaceChildren(el('div', { class: 'banner warn' },
        el('b', {}, 'The plan did not run'), e.message));
    }
  }
}

async function savePlan(existing) {
  const d = S.planDraft;
  const body = {
    name: d.name,
    saved_request_id: d.saved_request_id,
    destination_id: d.destination_id || null,
    dataset_path: d.dataset_path || null,
    destination_table: d.destination_table || null,
  };
  try {
    if (existing) {
      await api(`/api/projects/${S.projectId}/plans/${existing.id}`, {
        method: 'PUT', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(body),
      });
    } else {
      await post(`/api/projects/${S.projectId}/plans`, body);
    }
    S.project = await api(`/api/projects/${S.projectId}`);
    showProjectOverview();
    toast(`Plan "${d.name}" saved.`);
  } catch (e) {
    $('#plan-error').replaceChildren(
      el('div', { class: 'banner warn' }, el('b', {}, 'Not saved'), e.message));
  }
}

async function saveProfile(existing) {
  const d = S.profileDraft;
  const body = {
    name: d.name,
    type: d.type,
    category: d.category || 'both',
    bound_api: d.bound_api || null,
    tags: (d.tags || '').split(',').map((t) => t.trim()).filter(Boolean),
    parameter: d.parameter || null,
    scheme: d.scheme || null,
    scopes: (d.scopes || '').split(/\s+/).filter(Boolean),
    secret_ref: d.secret_ref || null,
  };
  // A scope of "One API" with no API chosen would silently store an unbound
  // profile — the opposite of what was asked for.
  if (profileScope(d) === 'api' && !body.bound_api) {
    $('#profile-error').replaceChildren(
      el('div', { class: 'banner warn' },
        el('b', {}, 'Choose an API'),
        'This profile is scoped to one API, so it needs to say which. Pick one, '
        + 'or change "Used for" to "Source connections — any API".'));
    return;
  }
  try {
    if (existing) {
      await api(`/api/profiles/${existing.id}`, {
        method: 'PUT', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(body),
      });
    } else {
      await post('/api/profiles', body);
    }
    if (S.projectId) {
      S.project = await api(`/api/projects/${S.projectId}`);
      showProjectOverview();
    } else {
      await showWorkspaceProfiles();
    }
    toast(`Profile "${d.name}" saved.`);
  } catch (e) {
    $('#profile-error').replaceChildren(
      el('div', { class: 'banner blocked' },
        el('b', {}, 'The profile was not saved'), String(e.message)));
  }
}

async function showProfile(profileId) {
  const p = await api(`/api/profiles/${profileId}`);
  $('#welcome').hidden = true;
  const ws = $('#workspace');
  ws.hidden = false;
  ws.replaceChildren(el('div', { class: 'workspace' },
    el('div', { class: 'ws-head' },
      el('div', { class: 'ws-title' }, p.name),
      el('div', { class: 'ws-sub' }, PROFILE_LABELS[p.type] || p.type)),
    !p.executable
      ? el('div', { class: 'banner warn' },
        el('b', {}, 'Configured, unsupported for execution'), p.unsupported_detail)
      : null,
    el('dl', { class: 'kv' },
      el('dt', {}, 'Authentication'), el('dd', {}, PROFILE_LABELS[p.type] || p.type),
      p.parameter ? el('dt', {}, 'Parameter') : null,
      p.parameter ? el('dd', {}, p.parameter) : null,
      p.type === 'bearer' ? el('dt', {}, 'Scheme') : null,
      p.type === 'bearer' ? el('dd', {}, p.scheme) : null,
      p.scopes.length ? el('dt', {}, 'Scopes') : null,
      p.scopes.length ? el('dd', {}, p.scopes.join(' ')) : null,
      el('dt', {}, 'Credential'), el('dd', {}, credentialPill(p.credential)),
      el('dt', {}, 'Used by'), el('dd', {},
        p.used_by
          ? `${p.used_by.endpoints} endpoint(s) across ${p.used_by.apis} API(s)`
          : 'unknown')),
    el('p', { class: 'muted' },
      'Used by is worked out now, by matching this profile against every endpoint '
      + 'in this project. It is not stored — a second record of which endpoints a '
      + 'profile fits would be a second thing that can be wrong.'),
    el('div', { class: 'actions' },
      el('button', { class: 'btn', onclick: () => showProfileForm(p) }, 'Edit'),
      el('button', {
        class: 'btn ghost',
        onclick: () => (S.projectId ? showProjectOverview() : showWorkspaceProfiles()),
      }, S.projectId ? '← back to project' : '← back to profiles'))));
}

/* ── Add API ───────────────────────────────────────────────────
 *
 * Two paths. From Library adds a reference to an API the laboratory already
 * holds. New API reads a specification it does not, proposes a configuration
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
    // The third way in. Three of the five partner integrations this laboratory
    // was measured against have no OpenAPI description and two are SOAP; until
    // this existed they could not be entered at all.
    el('button', {
      class: 'tab' + (active === 'manual' ? ' on' : ''),
      onclick: () => showManualApi(),
    }, 'Describe by hand'));
}

/** Create an API from what a person knows, with no document to read. */
function showManualApi() {
  $('#welcome').hidden = true;
  const ws = $('#workspace');
  ws.hidden = false;

  const f = {};
  const field = (id, label, placeholder, note, value = '') => {
    f[id] = el('input', { type: 'text', id: `ma-${id}`, placeholder, value });
    return [
      el('label', { for: `ma-${id}` }, label),
      el('div', {}, f[id], note ? el('div', { class: 'field-note dim' }, note) : null),
    ];
  };

  const submit = async () => {
    const v = (k) => (f[k] ? f[k].value.trim() : '');
    if (!v('api_id') || !v('name') || !v('base_url')) {
      toast('An API needs an id, a name and a base URL.'); return;
    }
    if (!$('#ma-approve').checked) {
      toast('Approve the hosts this API may contact before creating it.'); return;
    }
    try {
      const created = await post('/api/apis/manual', {
        api_id: v('api_id'),
        name: v('name'),
        provider: v('provider') || 'unknown',
        base_url: v('base_url'),
        allowed_hosts: v('hosts').split(',').map((h) => h.trim()).filter(Boolean),
        tier: 'C',
        auth_mode: 'none',
        max_requests: Number(v('max_requests')) || 20,
        min_interval_seconds: Number(v('interval')) || 1.0,
        notes: v('notes') || null,
        approved_hosts: true,
        project: S.projectId,
      });
      if (S.projectId) {
        S.project = await api(`/api/projects/${S.projectId}`);
        renderProjectNav();
      }
      toast(`API "${created.name}" created. Add its endpoints by hand.`);
      await selectApi(created.api_id);
    } catch (e) {
      toast(e.message);
    }
  };

  ws.replaceChildren(el('div', { class: 'workspace' },
    el('div', { class: 'ws-head' },
      el('div', { class: 'ws-title' }, 'Describe an API by hand'),
      el('div', { class: 'ws-sub' },
        S.projectId ? `to ${S.project ? S.project.name : S.projectId}` : 'to the corpus')),
    addApiTabs('manual'),
    el('p', { class: 'muted' },
      'For an API with no OpenAPI document — a SOAP service, an undocumented '
      + 'partner endpoint, anything a person knows and no file describes. '
      + 'Everything entered here is recorded as an operator assertion, so it '
      + 'never gets mistaken later for something a provider stated.'),
    el('div', { class: 'grid' },
      ...field('api_id', 'API id *', 'yardi_residentdata',
        'Lowercase letters, digits and underscores. Becomes corpus/<id>/.'),
      ...field('name', 'Name *', 'Yardi ResidentData'),
      ...field('provider', 'Provider', 'yardi'),
      ...field('base_url', 'Base URL *', 'https://www.yardiasp.com'),
      ...field('hosts', 'Allowed hosts', 'www.yardiasp.com',
        'Comma separated. The only hosts a request may ever be sent to; '
        + 'anything else fails closed.'),
      ...field('max_requests', 'Request budget', '20',
        'The run aborts at this many rather than throttling.', '20'),
      ...field('interval', 'Min seconds between requests', '1.0', '', '1.0'),
      ...field('notes', 'Notes', 'SOAP. Credentials travel inside the envelope.')),
    el('label', { class: 'approve' },
      el('input', { type: 'checkbox', id: 'ma-approve' }),
      ' I have read the hosts above and approve them for runtime execution'),
    el('div', { class: 'actions' },
      el('button', { class: 'btn primary', onclick: submit }, 'Create API'),
      el('button', { class: 'btn ghost', onclick: () => showAddApi() }, 'Cancel'))));
}

/** Add an API the laboratory already holds. A reference; nothing is copied. */
async function showAddApi() {
  $('#welcome').hidden = true;
  const ws = $('#workspace');
  ws.hidden = false;
  ws.replaceChildren(el('div', { class: 'workspace' },
    el('p', { class: 'muted' }, 'Loading the library…')));

  const apis = (await api('/api/apis')).apis;
  const members = new Set((S.project?.members || []).map((m) => m.api_id));

  ws.replaceChildren(el('div', { class: 'workspace' },
    el('div', { class: 'ws-head' },
      el('div', { class: 'ws-title' }, 'Add API'),
      el('div', { class: 'ws-sub' },
        `to ${S.project ? S.project.name : S.projectId}`)),
    addApiTabs('library'),
    el('p', { class: 'muted' },
      'Every API this laboratory already holds. Adding one stores a reference to it '
      + 'in the project — its base URL, host allowlist, budget, credential reference, '
      + 'endpoints and targets stay where they are defined and are not copied.'),
    el('table', { class: 'rows' },
      el('thead', {}, el('tr', {},
        el('th', {}, 'API'), el('th', {}, 'provider'), el('th', {}, 'endpoints'),
        el('th', {}, 'credential'), el('th', {}, ''))),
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
        el('td', {}, a.auth ? credCell(a.auth) : ''),
        el('td', {}, members.has(a.id)
          ? el('span', { class: 'muted' }, 'in this project')
          : el('button', {
            class: 'btn', disabled: a.error ? true : null,
            onclick: async () => {
              try {
                S.project = await post(
                  `/api/projects/${S.projectId}/apis`, { api_id: a.id });
                renderProjectNav();
                showProjectOverview();
                toast(`${a.id} added to ${S.project.name}.`);
              } catch (e) { toast(e.message); }
            },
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
      'Point this at an OpenAPI description. The laboratory reads it, shows you what '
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
        'Use a URL or a file, not both. Clear one of them — the laboratory will not '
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
  default: { cls: 'operator', title: 'the laboratory\'s default — the document said nothing' },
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
    origin('default'), ' is the laboratory\'s choice, not the provider\'s.'));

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
      + 'in the laboratory is refused rather than overwritten.']);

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
          `Export $${auth.env_var} before starting the workbench. Until then requests `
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

  card.append(el('div', { class: 'actions' },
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

async function doCreateApi() {
  const draft = S.draft;
  if (!draft) { toast('Analyze a specification first.'); return; }
  const value = (id) => ($(`#${id}`) ? $(`#${id}`).value.trim() : '');

  const server = $('#cfg-server') ? $('#cfg-server').value : value('cfg-base-url');
  const config = {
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
    approved_hosts: $('#cfg-approve').checked,
  };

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
      el('b', {}, 'Cannot reach the workbench backend'),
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
  S.savedRequestId = null;
  S.savedRequestName = null;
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
  if (S.view === 'project') renderProjectNav(); else await loadApis();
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
  if (S.savedRequestName) {
    c.append(' / ', el('span', { class: 'saved-chip' }, S.savedRequestName));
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
      Object.entries(s.blocked_by_reason).map(([k, v]) => `${k} ${v}`).join(' · ')
      || 'nothing blocked', s.blocked ? 'warn' : null),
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
        countTable(o.blocked_reasons, 'nothing blocked'))),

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

  // A saved request fills the caller layer and nothing else. Every value it
  // does not mention is still resolved by the planner from the layers below,
  // which is why an empty override set is a perfectly ordinary saved request.
  S.savedRequestId = saved ? saved.id : null;
  S.savedRequestName = saved ? saved.name : null;
  S.authProfileId = saved ? (saved.auth_profile_id || null) : null;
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
    ? (saved ? `#/p/${S.projectId}/r/${saved.id}`
      : `#/p/${S.projectId}/a/${S.apiId}/${endpointId}`)
    : `#/${S.apiId}/${endpointId}`;
  renderEndpoints();
  renderWorkspace();
  crumbs();
}

/** Reopen a saved request: the same workspace, with the caller layer restored. */
async function openSavedRequest(requestId) {
  let saved;
  try {
    saved = await api(`/api/projects/${S.projectId}/requests/${requestId}`);
  } catch (e) { toast(e.message); return; }

  if (saved.state === 'api_missing' || saved.state === 'endpoint_missing') {
    // The intent survives; what it points at does not. Say so rather than
    // opening an empty workspace or quietly dropping the saved request.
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
    credentialBanner(d),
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

/** Which profile answers this endpoint, and why each one does or does not. */
function profileChooser(d) {
  const offered = d.auth_profiles;
  if (!offered) return [];
  const nodes = [el('h3', {}, 'Authentication profile')];

  if (!offered.project) {
    nodes.push(el('p', { class: 'muted' },
      'Profiles belong to a project. Open this API inside one to choose how to '
      + 'authenticate; without a project the API\'s own configuration acts, exactly '
      + 'as it always has.'));
    return nodes;
  }

  if (offered.blocked_by_target) {
    nodes.push(el('div', { class: 'banner info' },
      el('b', {}, 'This target provides authentication'),
      offered.blocked_by_target,
      el('div', { class: 'field-note' },
        'Both are real answers to which credential this connection carries, so the '
        + 'laboratory refuses the pair rather than ranking them. Clear the target to '
        + 'choose a profile. The profiles themselves stay valid.')));
    return nodes;
  }

  if (!offered.profiles.length) {
    nodes.push(el('p', { class: 'muted' },
      'This project has no authentication profiles yet.'));
    return nodes;
  }

  nodes.push(el('p', { class: 'muted' },
    S.authProfileId
      ? 'The selection travels with this request and is saved with it.'
      : 'No authentication profile selected — the API\'s own configuration acts, '
        + 'which is what happened before profiles existed.'));

  const verdictShape = {
    compatible: ['will-send', '✓ compatible'],
    incompatible: ['cred-missing', '✕ incompatible'],
    unsupported: ['cred-missing', '⚠ unsupported for execution'],
    unknown: ['unknown-val', '? unknown'],
  };

  for (const p of offered.profiles) {
    const chosen = p.id === S.authProfileId;
    const shape = verdictShape[p.match.verdict] || verdictShape.unknown;
    nodes.push(el('div', { class: 'card tight' + (chosen ? ' chosen' : '') },
      el('div', { style: 'display:flex;gap:10px;align-items:baseline;flex-wrap:wrap' },
        el('strong', {}, chosen ? '● ' : '○ ', p.name),
        el('span', { class: 'mono dim' }, profileSends(p)),
        el('span', { class: shape[0] }, shape[1])),
      el('div', { class: 'field-note' }, p.match.detail),
      el('div', { class: 'field-note' }, 'credential ', credentialPill(p.credential)),
      el('div', { class: 'actions' },
        chosen
          ? el('button', {
            class: 'btn ghost',
            onclick: () => { S.authProfileId = null; renderWorkspace(); },
          }, 'Clear selection')
          : el('button', {
            class: 'btn', disabled: p.selectable ? null : true,
            title: p.selectable ? '' : 'this build cannot present this mechanism',
            onclick: () => { S.authProfileId = p.id; renderWorkspace(); },
          }, `Use ${p.name}`))));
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
    'The workbench refuses Authorization, X-API-Key, Cookie and similar headers. '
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
      'This endpoint declares a request body. The workbench currently sends the body '
      + 'configured in the endpoint file, and non-GET methods are refused against a '
      + 'production environment by the corpus loader in any case.'));
  }

  // -- actions -----------------------------------------------------------
  nodes.push(el('div', { class: 'actions' },
    el('button', { class: 'btn', onclick: doPreview }, 'Preview request'),
    el('button', { class: 'btn primary', onclick: doExecute }, 'Execute'),
    // Only inside a project: a saved request belongs to one, and there is
    // nowhere to put it otherwise.
    S.projectId
      ? el('button', { class: 'btn', onclick: () => doSave(false) },
        S.savedRequestId ? 'Save' : 'Save Request')
      : null,
    S.projectId && S.savedRequestId
      ? el('button', { class: 'btn ghost', onclick: () => doSave(true) }, 'Save as new')
      : null,
    el('span', { class: 'muted' },
      `runs: ${[...S.experiments].join(', ') || 'basic, shape'} · `
      + 'change the set on the Experiments tab'),
  ));
  if (S.savedRequestId) {
    nodes.push(el('div', { class: 'field-note' },
      'Editing saved request ', el('code', {}, S.savedRequestName),
      '. Only what you override is stored; everything else is resolved fresh '
      + 'from the specification, bench.yaml and the endpoint file on every preview. '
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
  // by opening a saved request. It must be rendered, or a reopened saved
  // request would show a blank box and send a value anyway, which is the one
  // thing a request form must never do.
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

function stateTab(d) {
  const nodes = [
    el('p', { class: 'muted' },
      'Eleven questions, answered separately. ',
      el('strong', {}, 'unknown'),
      ' means nobody has checked — it is never rendered as "no". '
      + '"We did not look" and "it does not work" are different research states.'),
    ladder(d.state),
  ];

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
  nodes.push(...profileChooser(d));

  nodes.push(el('h3', {}, 'Declared behaviour'));
  nodes.push(el('p', { class: 'muted' },
    'What a DOCUMENT says. Never what was observed. A heuristic basis means the '
    + 'workbench guessed from a name or a format and the guess has not been tested.'));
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
    saved_request: S.savedRequestId,
    auth_profile: S.authProfileId,
  };
}

/** Persist the caller layer under a name. `asNew` forks instead of updating. */
async function doSave(asNew) {
  const suggested = asNew || !S.savedRequestName
    ? (S.savedRequestName ? `${S.savedRequestName} copy` : S.detail.operation.path)
    : S.savedRequestName;
  const name = prompt('Name this request', suggested);
  if (name === null) return;
  if (!name.trim()) { toast('A saved request needs a name.'); return; }

  const body = {
    name,
    api_id: S.apiId,
    endpoint_id: S.endpointId,
    request: payload(),
  };
  try {
    const saved = (!asNew && S.savedRequestId)
      ? await api(`/api/projects/${S.projectId}/requests/${S.savedRequestId}`,
        { method: 'PUT', headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify(body) })
      : await post(`/api/projects/${S.projectId}/requests`, body);
    S.savedRequestId = saved.id;
    S.savedRequestName = saved.name;
    S.project = await api(`/api/projects/${S.projectId}`);
    const count = Object.keys(saved.parameters || {}).length;
    toast(`Saved "${saved.name}" — `
      + (count ? `${count} override(s) stored` : 'no overrides; it inherits every layer'));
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
    card.append(el('div', { class: 'banner blocked' },
      el('b', {}, `BLOCKED — ${p.blocked}`), p.detail));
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
    ['bad', 'the laboratory found no record location — this is a limit of the inspector '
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
      + 'The workbench does not choose one.'));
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
 *   #/                                projects
 *   #/p/<project>                     one project
 *   #/p/<project>/a/<api>[/<endpoint>]
 *   #/p/<project>/r/<saved request>
 *   #/<api>[/<endpoint>]              the library, and every link made before
 *                                     projects existed
 *
 * An endpoint keeps one URL whichever project you reached it through: the
 * project is navigation context, not a second identity for the API.
 */
(async function boot() {
  // Static markup, so it is wired once here rather than on every render of the
  // projects landing.
  $('#welcome-create').addEventListener('click', () => showCreateProject());

  try {
    const parts = (location.hash || '').replace(/^#\/?/, '').split('/').filter(Boolean);

    if (parts[0] === 'apis') {
      await showApis();
      return;
    }

    if (parts[0] === 'secrets') {
      await showSecrets();
      return;
    }

    if (parts[0] === 'profiles') {
      await showWorkspaceProfiles();
      return;
    }

    if (parts[0] === 'destinations') {
      await showWorkspaceDestinations();
      return;
    }

    if (parts[0] === 'p' && parts[1]) {
      await loadProjects();
      await openProject(parts[1]);
      if (parts[2] === 'a' && parts[3]) {
        await selectApi(parts[3]);
        if (parts[4]) await openEndpoint(parts[4]);
      } else if (parts[2] === 'r' && parts[3]) {
        await openSavedRequest(parts[3]);
      }
      return;
    }

    if (parts[0]) {
      // A pre-project link. Browse the corpus directly, as before.
      S.view = 'library';
      await loadApis();
      navHead();
      await selectApi(parts[0]);
      if (parts[1]) await openEndpoint(parts[1]);
      return;
    }

    await loadProjects();
  } catch (e) {
    toast(e.message, { sticky: true });
  }
})();
