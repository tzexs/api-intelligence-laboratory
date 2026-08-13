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
  node.replaceChildren(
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

const bytes = (n) =>
  n === null || n === undefined ? 'unknown'
    : n < 1024 ? `${n} B` : `${(n / 1024).toFixed(1)} KB`;

/* ── API catalog ───────────────────────────────────────────── */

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
    const credMissing = a.auth.env_var && !a.auth.credential_present;
    list.append(el('button', {
      class: 'api-item' + (a.id === S.apiId ? ' active' : ''),
      // The visible label lives in nested spans, so the button needs its own
      // name: without one it is anonymous to a screen reader.
      'aria-label': `${a.id}, ${a.endpoint_count} endpoints`
        + (credMissing ? ', credential missing' : ''),
      'aria-current': a.id === S.apiId ? 'true' : null,
      onclick: () => selectApi(a.id),
    },
      el('span', { class: 'name' }, a.id),
      el('span', { class: 'meta' + (credMissing ? ' cred-missing' : '') },
        `${a.endpoint_count} ep`,
        a.specifications.length > 1 ? ` · ${a.specifications.length} specs` : '',
        a.run_count ? ` · ${a.run_count} runs` : '',
        credMissing ? ' · no key' : ''),
    ));
  }
}

async function selectApi(apiId) {
  S.apiId = apiId;
  S.endpointId = null;
  S.detail = null;
  S.offset = 0;
  S.query = '';
  S.methods = new Set();
  S.api = await api(`/api/apis/${apiId}`);
  $('#endpoint-search').value = '';
  $('#endpoint-pane').hidden = false;
  $('#endpoint-pane-title').textContent = `${apiId} · endpoints`;
  await loadApis();
  await loadEndpoints();
  renderMethodFilters();
  await showApiOverview();
  location.hash = `#/${apiId}`;
  crumbs();
}

function crumbs() {
  const c = $('#crumbs');
  c.replaceChildren();
  if (!S.apiId) return;
  c.append(el('b', {}, S.apiId));
  if (S.detail) {
    c.append(' / ', el('span', { class: `method ${S.detail.operation.method}` },
      S.detail.operation.method), ' ', S.detail.operation.path);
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
        e.summary ? el('span', { class: 'sum' }, e.summary) : null),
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

async function showApiOverview() {
  const o = await api(`/api/apis/${S.apiId}/overview`);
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
      el('div', { class: 'card' },
        el('h4', {}, 'Access'),
        el('dl', { class: 'kv' },
          el('dt', {}, 'Auth mode'), el('dd', {}, a.auth.mode),
          el('dt', {}, 'Credential'), el('dd', {},
            a.auth.env_var
              ? el('span', { class: a.auth.credential_present ? '' : 'unknown-val' },
                `$${a.auth.env_var} ${a.auth.credential_present ? 'present' : 'ABSENT'}`)
              : 'none required'),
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

async function openEndpoint(endpointId) {
  S.endpointId = endpointId;
  S.detail = await api(`/api/apis/${S.apiId}/endpoints/${endpointId}`);
  S.values = {};
  S.headers = [];
  S.accept = S.detail.runtime.accept;
  S.experiments = new Set(['basic', 'shape']);
  S.expSettings = {};
  S.lastRun = null;
  S.compareWith = null;
  S.tab = 'request';
  location.hash = `#/${S.apiId}/${endpointId}`;
  renderEndpoints();
  renderWorkspace();
  crumbs();
}

function renderWorkspace() {
  const d = S.detail;
  $('#welcome').hidden = true;
  const ws = $('#workspace');
  ws.hidden = false;

  const tabs = [
    ['request', 'Request'],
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
        isUnknown(d.operation.server) ? d.api.base_url : d.operation.server),
    ),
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
  else if (S.tab === 'documentation') body.replaceChildren(...docTab(d));
  else if (S.tab === 'experiments') body.replaceChildren(...experimentsTab(d));
  else if (S.tab === 'response') body.replaceChildren(...resultTab());
  else if (S.tab === 'history') { body.replaceChildren(el('p', { class: 'muted' }, 'Loading…')); loadHistory(); }
}

function credentialBanner(d) {
  const a = d.api.auth;
  if (!a.env_var) return null;
  if (a.credential_present) {
    return el('div', { class: 'banner info' },
      el('b', {}, `Credential available: $${a.env_var}`),
      'It is applied at the transport and never displayed, logged or recorded.');
  }
  return el('div', { class: 'banner blocked' },
    el('b', {}, `Credential missing: $${a.env_var}`),
    a.required
      ? 'Runtime is blocked. Documentation, parameters, preview and dry run all still work — '
        + 'a missing credential is a recorded result, not a broken endpoint. '
      : 'This API is configured to proceed without one, so requests will be sent '
        + 'unauthenticated and whatever comes back is the observation. ',
    el('br', {}),
    el('span', { class: 'dim' },
      `Set it in the environment before starting the workbench: export ${a.env_var}=…`));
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
    el('span', { class: 'muted' },
      `runs: ${[...S.experiments].join(', ') || 'basic, shape'} · `
      + 'change the set on the Experiments tab'),
  ));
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

    if (p.configured) {
      notes.push(el('span', {}, ' · effective ', val(p.configured.value), ' ',
        basis(p.configured.source === 'spec_default' ? 'spec' : 'operator',
          `from ${p.configured.source}`)));
    }
    if (p.temporal && p.temporal.is_temporal) {
      notes.push(el('span', {}, ' · ', basis(p.temporal.basis, p.temporal.note),
        ` treated as ${p.temporal.kind}`));
    }
    controls.append(el('div', { class: 'field-note' }, notes));
    if (p.description) {
      controls.append(el('div', { class: 'field-note dim' }, p.description));
    }
    if (p.note) controls.append(el('div', { class: 'field-note' }, p.note));
    grid.append(controls);
  }
  return grid;
}

/** The editor for one parameter. A date picker only where something *said* so. */
function inputFor(p) {
  const set = (e) => { S.values[p.name] = e.target.value; };
  const placeholder = p.configured
    ? `${p.configured.value}  (${p.configured.source})`
    : (isUnknown(p.default) ? '' : String(p.default));

  if (Array.isArray(p.enum) && p.enum.length) {
    const sel = el('select', { id: `p-${p.name}`, onchange: set },
      el('option', { value: '' },
        p.configured ? `— ${p.configured.value} (${p.configured.source}) —` : '— not sent —'),
      p.enum.map((v) => el('option', { value: String(v) }, String(v))));
    return sel;
  }
  if (p.temporal && p.temporal.is_temporal && p.temporal.kind === 'date') {
    return el('input', { type: 'date', id: `p-${p.name}`, oninput: set });
  }
  if (p.temporal && p.temporal.is_temporal) {
    return el('input', {
      type: 'text', id: `p-${p.name}`, oninput: set,
      placeholder: placeholder || '2026-08-12T00:00:00Z',
    });
  }
  if (p.type === 'integer' || p.type === 'number') {
    return el('input', { type: 'text', id: `p-${p.name}`, oninput: set, placeholder });
  }
  return el('input', { type: 'text', id: `p-${p.name}`, oninput: set, placeholder });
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
  };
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

  card.append(el('pre', { class: 'code' },
    `${p.method} ${p.full_url}\n\n`
    + Object.entries(p.headers).map(([k, v]) => `${k}: ${v}`).join('\n')
    + `\n\nBody\n${p.body ? JSON.stringify(p.body, null, 2) : 'none'}`));

  card.append(el('div', { class: 'field-note' },
    p.credential.will_attach
      ? `A credential from $${p.credential.env_var} will be attached at the transport `
        + 'and is not shown above.'
      : p.credential.note));

  if (Object.keys(p.provenance).length) {
    card.append(el('h4', {}, 'Where each value came from'));
    card.append(el('table', { class: 'rows' }, el('tbody', {},
      Object.entries(p.provenance).map(([k, v]) => el('tr', {},
        el('td', {}, k),
        el('td', {}, basis(v === 'caller' ? 'operator'
          : v === 'spec_default' ? 'spec'
            : v === 'date_window' ? 'heuristic' : 'operator'), ' ', v))))));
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

function structureBlock(s) {
  const box = el('div', { style: 'margin-top:10px' },
    el('h4', {}, 'Observed structure'),
    el('dl', { class: 'kv' },
      el('dt', {}, 'Parse state'), el('dd', {}, s.parse_state),
      el('dt', {}, 'Top level'), el('dd', {}, s.top_level_type),
      el('dt', {}, 'Field paths'), el('dd', {}, String(s.field_path_count)),
      s.content_type ? el('dt', {}, 'Content-Type') : null,
      s.content_type ? el('dd', {}, s.content_type) : null,
    ));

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

(async function boot() {
  try {
    await loadApis();
    // #/<api>/<endpoint> — so a run an engineer wants to show someone is a link.
    const [apiId, endpointId] = (location.hash || '')
      .replace(/^#\/?/, '').split('/').filter(Boolean);
    if (apiId) {
      await selectApi(apiId);
      if (endpointId) await openEndpoint(endpointId);
    }
  } catch (e) {
    toast(e.message, { sticky: true });
  }
})();
