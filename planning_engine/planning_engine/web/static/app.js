'use strict';
/* Reorder Planner — single-page UI.
 *
 * Security note: every node is built with el()/svg() and text nodes.
 * Nothing from the ERP export is ever parsed as HTML.
 */
(() => {
  // ------------------------------------------------------------------ DOM
  function append(node, kids) {
    for (const kid of kids.flat(Infinity)) {
      if (kid == null || kid === false) continue;
      node.append(kid.nodeType ? kid : document.createTextNode(String(kid)));
    }
    return node;
  }

  /** Append children; accepts nested arrays and null like el(). */
  const add = (node, ...kids) => append(node, kids);

  /** Replace a node's children; accepts nested arrays and null like el(). */
  function fill(node, ...kids) {
    node.replaceChildren();
    return append(node, kids);
  }

  function el(tag, attrs, ...kids) {
    const node = document.createElement(tag);
    let value;
    for (const [key, val] of Object.entries(attrs || {})) {
      if (val == null || val === false) continue;
      if (key === 'class') node.className = val;
      else if (key === 'value') value = val;
      else if (key.startsWith('on')) node.addEventListener(key.slice(2), val);
      else if (key in node && key !== 'list' && key !== 'form') node[key] = val;
      else node.setAttribute(key, val === true ? '' : val);
    }
    append(node, kids);
    if (value !== undefined) node.value = value;  // after options exist
    return node;
  }

  const SVG_NS = 'http://www.w3.org/2000/svg';
  function svg(tag, attrs, ...kids) {
    const node = document.createElementNS(SVG_NS, tag);
    for (const [key, val] of Object.entries(attrs || {})) {
      if (val == null || val === false) continue;
      if (key.startsWith('on')) node.addEventListener(key.slice(2), val);
      else node.setAttribute(key, val);
    }
    return append(node, kids);
  }

  const $ = (selector, root = document) => root.querySelector(selector);

  // ------------------------------------------------------------ formatting
  const nf0 = new Intl.NumberFormat('da-DK', { maximumFractionDigits: 0 });
  const nf1 = new Intl.NumberFormat('da-DK', { maximumFractionDigits: 1 });
  const nf2 = new Intl.NumberFormat('da-DK', { minimumFractionDigits: 2, maximumFractionDigits: 2 });
  const fmtInt = (v) => (v == null ? '—' : nf0.format(v));
  const fmtMoney = (v) => (v == null ? '—' : nf0.format(Math.round(v)));
  const fmtPrice = (v) => (v == null ? '—' : nf2.format(v));
  const fmtDays = (v) => (v == null ? '∞' : nf0.format(Math.round(v)));
  const fmtDate = (iso) => new Date(iso).toLocaleString('en-GB', {
    day: '2-digit', month: 'short', year: 'numeric', hour: '2-digit', minute: '2-digit',
  });
  const plural = (n, one, many) => `${fmtInt(n)} ${n === 1 ? one : many}`;

  const URGENCY = {
    CRITICAL: { label: 'Critical', icon: '▲', hint: 'Stock runs out before a new delivery can arrive' },
    SOON: { label: 'Soon', icon: '◆', hint: 'Runs out within lead time plus one order cycle' },
    NEXT_CYCLE: { label: 'Next cycle', icon: '●', hint: 'Below target days of stock' },
    ADEQUATE: { label: 'Adequate', icon: '✓', hint: 'At target' },
    EXCESS: { label: 'Excess', icon: '■', hint: 'More than twice the target days of stock' },
    DEAD: { label: 'Dead stock', icon: '✕', hint: 'Stock on hand, no sales in 16 weeks' },
  };
  const GATE = { stock: 'Stocked', review: 'Needs review', no_stock: 'Not stocked' };
  const PATTERN = { smooth: 'Smooth', erratic: 'Erratic', intermittent: 'Intermittent', lumpy: 'Lumpy', no_demand: 'No demand' };
  const TREND = { rising: 'Rising', declining: 'Declining', stable: 'Stable', new_item: 'New item', end_of_life: 'End of life' };
  const FLAG = {
    overridden: 'Planner override', mismatch: 'ROP differs >5× from ERP', capped: 'Sales spike capped',
    npi: 'New item', low_confidence: 'Low confidence', lead_time_flagged: 'Lead time suspect',
    zero_cost: 'Zero cost price', negative_inventory: 'Negative inventory',
  };
  const MODEL = {
    mean: 'Constant level', ses: 'Exponential smoothing', damped_trend: 'Damped trend',
    croston: 'Croston', sba: 'Croston (SBA)',
  };
  const PROFILE = { statistical: 'Statistical', classic: 'Classic' };

  function urgencyChip(code) {
    const meta = URGENCY[code] || { label: code, icon: '●' };
    return el('span', { class: `chip u-${code}`, title: meta.hint },
      el('span', { class: 'chip-icon', 'aria-hidden': 'true' }, meta.icon), meta.label);
  }

  // ------------------------------------------------------------------- API
  async function api(path, options = {}) {
    const init = { method: options.method || 'GET', headers: {} };
    if (init.method !== 'GET') init.headers['X-Requested-With'] = 'planning-ui';
    if (options.json !== undefined) {
      init.headers['Content-Type'] = 'application/json';
      init.body = JSON.stringify(options.json);
    }
    if (options.form) init.body = options.form;
    let response;
    try {
      response = await fetch(path, init);
    } catch (_) {
      throw new Error('Could not reach the planning server. Check your connection and try again.');
    }
    if (!response.ok) {
      let message = `The server could not complete this (error ${response.status}).`;
      try { message = (await response.json()).error || message; } catch (_) { /* not JSON */ }
      const error = new Error(message);
      error.status = response.status;
      throw error;
    }
    return response.json();
  }

  function toast(message, kind) {
    const node = el('div', { class: `toast ${kind || ''}`, role: kind === 'error' ? 'alert' : 'status' }, message);
    $('#toasts').append(node);
    setTimeout(() => node.remove(), kind === 'error' ? 9000 : 4000);
  }

  // ----------------------------------------------------------------- state
  const state = { me: null, runs: [], runId: null, summary: null, facets: null, refresh: null };
  let renderToken = 0;

  const remember = (id) => { try { localStorage.setItem('planner.run', id); } catch (_) { /* private mode */ } };
  const recall = () => { try { return localStorage.getItem('planner.run'); } catch (_) { return null; } };

  function parseHash() {
    const raw = location.hash.replace(/^#\/?/, '');
    const [name, query = ''] = raw.split('?');
    return { name: name || 'dashboard', params: new URLSearchParams(query) };
  }
  function href(name, params) {
    const clean = {};
    for (const [k, v] of Object.entries(params || {})) if (v != null && v !== '') clean[k] = v;
    const query = new URLSearchParams(clean).toString();
    return `#/${name}${query ? `?${query}` : ''}`;
  }
  const runUrl = (suffix = '') => `/api/runs/${encodeURIComponent(state.runId)}${suffix}`;

  async function loadRuns() {
    state.runs = (await api('/api/runs')).runs;
    const ids = state.runs.map((r) => r.id);
    if (!ids.includes(state.runId)) {
      const stored = recall();
      state.runId = ids.includes(stored) ? stored : (ids[0] || null);
    }
  }

  async function loadRun() {
    state.summary = null;
    state.facets = null;
    if (!state.runId) return;
    [state.summary, state.facets] = await Promise.all([api(runUrl()), api(runUrl('/facets'))]);
    remember(state.runId);
  }

  async function switchRun(id, route) {
    state.runId = id;
    await loadRun();
    if (route && parseHash().name !== route) location.hash = href(route);
    else render();
  }

  // ----------------------------------------------------------------- shell
  const NAV = [
    { group: 'Plan' },
    { name: 'dashboard', label: 'Overview' },
    { name: 'orders', label: 'Purchase orders', count: (s) => s.counts.po_items, alert: (s) => s.counts.critical > 0 },
    { name: 'items', label: 'All items' },
    { name: 'compare', label: 'Plan vs ERP' },
    { group: 'Review' },
    { name: 'exceptions', label: 'Exceptions', count: (s) => s.counts.exceptions },
    { name: 'problems', label: 'Problem stock' },
    { group: 'Manage' },
    { name: 'runs', label: 'Uploads & runs' },
    { name: 'settings', label: 'Settings' },
    { name: 'audit', label: 'Activity log' },
  ];

  function renderShell() {
    const nav = el('nav', { class: 'sidebar', 'aria-label': 'Main' },
      el('div', { class: 'brand' },
        el('div', { class: 'brand-name' }, 'Reorder Planner'),
        el('div', { class: 'brand-sub' }, 'Reorder points & quantities')),
      NAV.map((item) => (item.group
        ? el('div', { class: 'nav-group' }, item.group)
        : el('a', { class: 'nav-link', href: href(item.name), 'data-route': item.name },
          el('span', {}, item.label),
          item.count ? el('span', { class: 'nav-count', hidden: true }) : null))),
      el('div', { class: 'sidebar-foot', id: 'who' }));

    const top = el('header', { class: 'topbar' },
      el('label', { for: 'run-select' }, 'Planning run'),
      el('select', {
        id: 'run-select', class: 'select run-select',
        onchange: (e) => switchRun(e.target.value).catch((err) => toast(err.message, 'error')),
      }),
      el('span', { class: 'muted', id: 'run-meta' }),
      el('span', { class: 'topbar-spacer' }),
      el('a', { class: 'btn', id: 'dl-workbook', download: '' }, 'Workbook (.xlsx)'),
      el('a', { class: 'btn', id: 'dl-erp', download: '' }, 'ERP upload (.csv)'),
      el('a', { class: 'btn btn-primary', href: href('runs') }, 'Upload export'));

    fill($('#app'), 
      el('div', { class: 'shell' }, nav,
        el('div', { class: 'main' }, top, el('main', { class: 'content', id: 'view', tabindex: '-1' }))),
      el('div', { class: 'toasts', id: 'toasts', 'aria-live': 'polite' }));
  }

  function updateShell(routeName) {
    const s = state.summary;
    for (const link of document.querySelectorAll('.nav-link')) {
      const item = NAV.find((n) => n.name === link.dataset.route);
      if (link.dataset.route === routeName) link.setAttribute('aria-current', 'page');
      else link.removeAttribute('aria-current');
      const badge = $('.nav-count', link);
      if (badge) {
        badge.hidden = !s;
        if (s) {
          badge.textContent = fmtInt(item.count(s));
          badge.classList.toggle('alert', Boolean(item.alert && item.alert(s)));
        }
      }
    }
    const select = $('#run-select');
    fill(select, ...(state.runs.length
      ? state.runs.map((r) => el('option', { value: r.id },
        `${fmtDate(r.created_at)} · ${r.filename}${r.label ? ` · ${r.label}` : ''}`))
      : [el('option', { value: '' }, 'No planning runs yet')]));
    select.value = state.runId || '';
    select.disabled = state.runs.length === 0;
    $('#run-meta').textContent = s
      ? `${plural(s.counts.total, 'item', 'items')} · ${PROFILE[s.params.model_profile]} model`
      : '';
    for (const [id, suffix] of [['dl-workbook', '/export/workbook'], ['dl-erp', '/export/erp-upload.csv']]) {
      const link = $(`#${id}`);
      link.hidden = !s;
      if (s) link.href = runUrl(suffix);
    }
    $('#who').textContent = state.me && state.me.auth ? `Signed in as ${state.me.user}` : 'Local mode (no sign-in)';
  }

  function pageHead(title, lead, ...actions) {
    return el('div', { class: 'page-head' },
      el('div', {}, el('h1', {}, title), lead ? el('p', {}, lead) : null),
      el('div', { class: 'filters', style: 'margin:0' }, actions));
  }

  // ------------------------------------------------------------ dashboard
  function kpi(label, value, note, link, icon) {
    return el(link ? 'a' : 'div', { class: 'card kpi', href: link },
      el('div', { class: 'kpi-label' }, icon || null, label),
      el('div', { class: 'kpi-value' }, value),
      note ? el('div', { class: 'kpi-note' }, note) : null);
  }

  function viewDashboard(main) {
    const s = state.summary;
    const c = s.counts;
    const criticalIcon = el('span', { class: 'chip-icon', style: 'color:var(--critical)', 'aria-hidden': 'true' }, '▲');

    const maxCount = Math.max(1, ...s.urgency.map((u) => u.count));
    const urgency = el('div', { class: 'card' },
      el('h2', {}, 'Stock urgency'),
      el('p', { class: 'card-sub' }, 'How long today’s stock lasts against lead time and the target. Select a row to see the items.'),
      el('div', { class: 'meter-row meter-head' }, el('span', {}, 'Status'), el('span', {}),
        el('span', { class: 'num' }, 'Items'), el('span', { class: 'num' }, 'Stock value')),
      s.urgency.map((u) => el('a', { class: 'meter-row', href: href('items', { urgency: u.urgency }) },
        urgencyChip(u.urgency),
        el('div', { class: 'meter-track' }, u.count
          ? el('div', { class: 'meter-fill', style: `width:${(u.count / maxCount) * 100}%` }) : null),
        el('span', { class: 'num' }, fmtInt(u.count)),
        el('span', { class: 'num muted' }, fmtMoney(u.stock_value)))));

    const maxCell = Math.max(1, ...s.matrix.map((m) => m.count));
    const heat = (n) => (n === 0 ? '' : `heat-${Math.min(5, Math.max(1, Math.ceil((n / maxCell) * 5)))}`);
    const matrix = el('div', { class: 'card' },
      el('h2', {}, 'Importance × predictability'),
      el('p', { class: 'card-sub' }, 'A/B/C = share of 16-week revenue. X/Y/Z = how steady demand is. Each cell shows items and stock value.'),
      el('div', { class: 'matrix', role: 'group', 'aria-label': 'ABC by XYZ matrix' },
        el('div', {}), ['X · steady', 'Y · variable', 'Z · irregular'].map((h) => el('div', { class: 'matrix-head' }, h)),
        ['A', 'B', 'C'].map((abc) => [
          el('div', { class: 'matrix-head', style: 'align-self:center' }, abc),
          ['X', 'Y', 'Z'].map((xyz) => {
            const cell = s.matrix.find((m) => m.abc === abc && m.xyz === xyz);
            return el('a', {
              class: `matrix-cell ${heat(cell.count)}`, href: href('items', { abc, xyz }),
              'aria-label': `${abc}${xyz}: ${cell.count} items, stock value ${fmtMoney(cell.stock_value)}`,
            }, el('strong', {}, fmtInt(cell.count)), el('span', {}, fmtMoney(cell.stock_value)));
          }),
        ])),
      el('div', { class: 'scale-legend' }, 'Fewer items',
        [1, 2, 3, 4, 5].map((i) => el('i', { class: `heat-${i}` })), 'more items'));

    const maxVendor = Math.max(1, ...s.top_vendors.map((v) => v.po_value));
    const vendors = el('div', { class: 'card' },
      el('h2', {}, 'Recommended purchase value by vendor'),
      el('p', { class: 'card-sub' }, s.top_vendors.length ? 'Largest first. Select a vendor to see its order lines.'
        : 'Nothing needs ordering in this run.'),
      s.top_vendors.map((v) => el('a', { class: 'bar-row', href: href('orders', { vendor: v.vendor }) },
        el('span', { class: 'name', title: v.vendor }, v.vendor),
        el('div', { class: 'bar-track' }, el('div', { class: 'bar-fill', style: `width:${(v.po_value / maxVendor) * 100}%` })),
        el('span', { class: 'num' }, fmtMoney(v.po_value),
          el('span', { class: 'muted' }, ` · ${plural(v.items, 'line', 'lines')}`)))));

    const p = s.parse;
    const notes = [...p.skipped_rows, ...p.duplicates, ...p.warnings];
    const noteCount = p.warning_count + p.skipped_count + p.duplicate_count;
    const quality = el('div', { class: 'card' },
      el('h2', {}, 'This run'),
      el('p', { class: 'card-sub' }, `${s.run.filename} · uploaded ${fmtDate(s.run.created_at)} by ${s.run.created_by}`),
      el('dl', { class: 'facts' },
        el('dt', {}, 'Sales weeks'), el('dd', {}, `${p.week_labels.length} (${p.week_labels[0]} → ${p.week_labels[p.week_labels.length - 1]})`),
        el('dt', {}, 'Rows read'), el('dd', {}, `${fmtInt(p.row_count)} rows → ${fmtInt(p.items)} items (${p.encoding})`),
        el('dt', {}, 'Skipped / duplicate rows'), el('dd', {}, `${fmtInt(p.skipped_count)} / ${fmtInt(p.duplicate_count)}`),
        el('dt', {}, 'Sales spikes capped'), el('dd', {}, plural(p.capped_items, 'item', 'items')),
        el('dt', {}, 'Lead-time overrides used'), el('dd', {}, plural(p.leadtime_overridden, 'item', 'items')),
        el('dt', {}, 'Model'), el('dd', {}, PROFILE[s.params.model_profile]),
        el('dt', {}, 'Target / order cycle'), el('dd', {}, `${s.params.target_stock_days} days / every ${s.params.order_frequency_days} days`),
        el('dt', {}, 'Lead-time uncertainty'), el('dd', {}, s.params.lead_time_cv ? `± ${nf0.format(s.params.lead_time_cv * 100)} %` : 'Not included')),
      noteCount ? el('details', { class: 'plain' },
        el('summary', {}, `${plural(noteCount, 'note', 'notes')} from reading the file`),
        el('ul', {}, notes.map((n) => el('li', {}, n)),
          noteCount > notes.length ? el('li', {}, `…and ${fmtInt(noteCount - notes.length)} more. Every note is in the run log.`) : null)) : null);

    add(main, 
      pageHead('Overview', 'What to order, what to look at, and how healthy the stock is — from the selected 16-week sales export.'),
      el('div', { class: 'stack' },
        el('div', { class: 'grid grid-kpi6' },
          kpi('Recommended purchase value', fmtMoney(c.po_value), `${plural(c.po_items, 'item', 'items')} to order`, href('orders')),
          kpi('Critical items to order', fmtInt(c.critical), 'Run out before a delivery can arrive', href('orders', { urgency: 'CRITICAL' }), criticalIcon),
          kpi('Inventory value', fmtMoney(s.inventory_value), `${plural(c.total, 'item', 'items')} in the export`, href('items')),
          kpi('Reorder points planned', fmtInt(c.erp_upload), `${fmtInt(c.overridden)} set by a planner`, href('compare')),
          kpi('Need a decision', fmtInt(c.review), 'New, end-of-life or lumpy A/B items', href('items', { gate: 'review' })),
          kpi('Differ >5× from ERP', fmtInt(c.mismatch), 'Check before uploading', href('compare', { flag: 'mismatch' }))),
        el('div', { class: 'grid grid-2' }, urgency, matrix),
        el('div', { class: 'grid grid-2' }, vendors, quality)));
  }

  // --------------------------------------------------------- item tables
  function sparkline(values) {
    const max = Math.max(1, ...values);
    return svg('svg', { class: 'spark', width: 66, height: 18, viewBox: '0 0 66 18', 'aria-hidden': 'true' },
      values.map((v, i) => {
        const h = v > 0 ? Math.max(1.5, (v / max) * 17) : 0;
        return h ? svg('rect', { x: i * 4 + 1, y: 18 - h, width: 3, height: h, rx: 0.5 }) : null;
      }));
  }

  function cell(column, row) {
    const content = column.render
      ? column.render(row)
      : (column.num ? fmtInt(row[column.key]) : row[column.key]);
    return el('td', { class: `${column.num ? 'num' : ''} ${column.cls || ''}` }, content);
  }

  function delta(v) {
    if (v == null) return '—';
    if (v === 0) return '0';
    return el('span', { class: v > 0 ? 'delta-up' : 'delta-down' }, fmtInt(Math.abs(v)));
  }

  const COL = {
    urgency: { key: 'urgency_rank', label: 'Urgency', render: (r) => urgencyChip(r.urgency) },
    item: {
      key: 'item_no', label: 'Item', cls: 'item',
      render: (r) => [r.item_no, r.overridden ? [' ', el('span', { class: 'tag override', title: 'Reorder point set by a planner' }, 'Override')] : null],
    },
    desc: { key: 'description', label: 'Description', cls: 'desc', render: (r) => el('span', { title: r.description }, r.description) },
    vendor: { key: 'vendor', label: 'Vendor', cls: 'desc' },
    brand: { key: 'brand', label: 'Brand' },
    segment: { key: 'segment', label: 'Class' },
    pattern: { key: 'pattern', label: 'Demand', render: (r) => PATTERN[r.pattern] || r.pattern },
    sales: { key: 'weekly', label: '16 weeks', sortable: false, render: (r) => sparkline(r.weekly) },
    sold: { key: 'total_sales_16w', label: 'Sold', num: true },
    stock: { key: 'physical_inventory', label: 'On hand', num: true },
    onPo: { key: 'qty_on_purchase_order', label: 'On PO', num: true },
    onSo: { key: 'qty_on_sales_order', label: 'On SO', num: true },
    days: { key: 'days_of_stock', label: 'Days cover', num: true, render: (r) => fmtDays(r.days_of_stock) },
    lead: { key: 'lead_time_days', label: 'Lead time', num: true, render: (r) => `${r.lead_time_days} d` },
    rop: { key: 'planned_rop', label: 'ROP', num: true },
    roq: { key: 'planned_roq', label: 'ROQ', num: true },
    poQty: { key: 'po_qty', label: 'Order qty', num: true },
    poValue: { key: 'po_value', label: 'Order value', num: true, render: (r) => fmtMoney(r.po_value) },
    stockValue: { key: 'stock_value', label: 'Stock value', num: true, render: (r) => fmtMoney(r.stock_value) },
    gate: { key: 'gate', label: 'Decision', render: (r) => GATE[r.gate] },
    curRop: { key: 'current_rop', label: 'ERP ROP', num: true },
    dRop: { key: 'rop_delta', label: 'Change', num: true, render: (r) => delta(r.rop_delta) },
    curRoq: { key: 'current_roq', label: 'ERP ROQ', num: true },
    dRoq: { key: 'roq_delta', label: 'Change', num: true, render: (r) => delta(r.roq_delta) },
    impact: { key: 'value_impact', label: 'Value impact', num: true, render: (r) => fmtMoney(r.value_impact) },
    mismatch: { key: 'mismatch', label: 'Check', render: (r) => (r.mismatch ? el('span', { class: 'tag' }, '>5× apart') : '') },
  };

  const FILTERS = {
    urgency: { label: 'Urgency', options: () => Object.entries(URGENCY).map(([v, m]) => [v, m.label]) },
    gate: { label: 'Decision', options: () => Object.entries(GATE) },
    abc: { label: 'ABC', options: () => ['A', 'B', 'C'].map((v) => [v, v]) },
    xyz: { label: 'XYZ', options: () => ['X', 'Y', 'Z'].map((v) => [v, v]) },
    pattern: { label: 'Demand', options: () => Object.entries(PATTERN) },
    vendor: { label: 'Vendor', options: () => state.facets.vendor.map((v) => [v, v]) },
    brand: { label: 'Brand', options: () => state.facets.brand.map((v) => [v, v]) },
    item_group: { label: 'Item group', options: () => state.facets.item_group.map((v) => [v, v]) },
    flag: { label: 'Flag', options: () => Object.entries(FLAG) },
  };

  function itemList({ route, title, lead, view, columns, filters, total }) {
    return (main, params) => {
      const f = {};
      for (const key of ['q', 'sort', 'dir', 'page', ...filters]) if (params.get(key)) f[key] = params.get(key);
      let request = 0;
      const wrap = el('div', { class: 'table-wrap' });
      const foot = el('div', { class: 'table-foot' });
      const exportLink = el('a', { class: 'btn', download: '' }, 'Export list (.csv)');

      const query = () => new URLSearchParams({ view, ...f }).toString();
      const changed = (resetPage = true) => {
        if (resetPage) delete f.page;
        for (const k of Object.keys(f)) if (f[k] === '' || f[k] == null) delete f[k];
        history.replaceState(null, '', href(route, f));
        load();
      };

      let timer;
      const bar = el('div', { class: 'filters' },
        el('input', {
          class: 'input', type: 'search', placeholder: 'Search item, description, brand, vendor',
          'aria-label': 'Search items', value: f.q || '',
          oninput: (e) => { clearTimeout(timer); timer = setTimeout(() => { f.q = e.target.value.trim(); changed(); }, 220); },
        }),
        filters.map((key) => el('select', {
          class: 'select', 'aria-label': FILTERS[key].label, value: f[key] || '',
          onchange: (e) => { f[key] = e.target.value; changed(); },
        },
        el('option', { value: '' }, `${FILTERS[key].label}: all`),
        // A value arriving from a link (e.g. "A,B") may not be a single option.
        (f[key] && !FILTERS[key].options().some(([v]) => v === f[key])) ? el('option', { value: f[key] }, f[key]) : null,
        FILTERS[key].options().map(([v, text]) => el('option', { value: v }, text)))),
        el('button', {
          class: 'btn btn-quiet', type: 'button',
          onclick: () => { for (const k of Object.keys(f)) delete f[k]; history.replaceState(null, '', href(route)); render(); },
        }, 'Clear filters'));

      function header() {
        return el('thead', {}, el('tr', {}, columns.map((c) => {
          const active = f.sort === c.key;
          if (c.sortable === false) return el('th', { scope: 'col' }, c.label);
          return el('th', {
            class: c.num ? 'num' : '', scope: 'col',
            'aria-sort': active ? (f.dir === 'desc' ? 'descending' : 'ascending') : null,
          }, el('button', {
            type: 'button', title: `Sort by ${c.label}`,
            onclick: () => {
              if (active) f.dir = f.dir === 'desc' ? 'asc' : 'desc';
              else { f.sort = c.key; f.dir = c.num ? 'desc' : 'asc'; }
              changed();
            },
          }, c.label, active ? el('span', { class: 'sort', 'aria-hidden': 'true' }, f.dir === 'desc' ? '▼' : '▲') : null));
        })));
      }

      async function load() {
        const mine = ++request;
        wrap.classList.add('loading');
        exportLink.href = `${runUrl('/export/items.csv')}?${query()}`;
        let page;
        try {
          page = await api(`${runUrl('/items')}?${query()}&size=50`);
        } catch (error) {
          if (mine === request) { wrap.classList.remove('loading'); toast(error.message, 'error'); }
          return;
        }
        if (mine !== request) return;
        wrap.classList.remove('loading');
        fill(wrap, page.rows.length
          ? el('table', { class: 'data' }, header(),
            el('tbody', {}, page.rows.map((r) => el('tr', {
              class: 'clickable', tabindex: '0',
              onclick: () => openItem(r.item_no),
              onkeydown: (e) => { if (e.key === 'Enter') openItem(r.item_no); },
            }, columns.map((c) => cell(c, r))))))
          : el('div', { class: 'empty' }, el('strong', {}, 'No items match these filters'),
            'Clear a filter or change the search to see more.'));
        const first = (page.page - 1) * page.size + 1;
        fill(foot, 
          el('span', {}, page.total
            ? `${fmtInt(first)}–${fmtInt(first + page.rows.length - 1)} of ${plural(page.total, 'item', 'items')}` : '0 items',
          total ? ` · ${total.label}: ${fmtMoney(page.totals[total.key])}` : ''),
          el('div', { class: 'pager' },
            el('button', { class: 'btn', type: 'button', disabled: page.page <= 1, onclick: () => { f.page = page.page - 1; changed(false); } }, 'Previous'),
            el('span', {}, `Page ${page.page} of ${page.pages}`),
            el('button', { class: 'btn', type: 'button', disabled: page.page >= page.pages, onclick: () => { f.page = page.page + 1; changed(false); } }, 'Next')));
      }

      state.refresh = load;
      add(main, pageHead(title, lead, exportLink), bar, el('div', { class: 'card table-card' }, wrap, foot));
      load();
    };
  }

  // ------------------------------------------------------------ item drawer
  function niceMax(v) {
    if (v <= 4) return 4;
    const pow = 10 ** Math.floor(Math.log10(v));
    return [1, 2, 2.5, 5, 10].map((m) => m * pow).find((c) => c >= v);
  }

  function weeklyChart(d) {
    const W = 560, H = 196, left = 38, right = 6, top = 10, bottom = 28;
    const plotW = W - left - right, plotH = H - top - bottom;
    const n = d.weekly_raw.length;
    const band = plotW / n;
    const barW = Math.max(4, Math.min(20, band - 10));
    const yMax = niceMax(Math.max(1, ...d.weekly_raw));
    const y = (v) => top + plotH - (v / yMax) * plotH;
    const tip = el('div', { class: 'tooltip', hidden: true });
    const anyCut = d.weekly_raw.some((v, i) => v > d.weekly[i]);

    // Column with rounded top corners only, anchored to the baseline.
    const column = (x, yTop, yBottom, cls, round) => {
      const r = round ? Math.min(4, barW / 2, Math.max(0, yBottom - yTop)) : 0;
      return svg('path', {
        class: cls,
        d: `M${x},${yBottom} V${yTop + r} Q${x},${yTop} ${x + r},${yTop} H${x + barW - r} Q${x + barW},${yTop} ${x + barW},${yTop + r} V${yBottom} Z`,
      });
    };

    const chart = svg('svg', { viewBox: `0 0 ${W} ${H}`, role: 'img', 'aria-label': `Weekly sales, ${d.week_labels[0]} to ${d.week_labels[n - 1]}` },
      [0, 0.5, 1].map((t) => [
        svg('line', { class: t === 0 ? 'axis-line' : 'grid-line', x1: left, x2: W - right, y1: y(yMax * t), y2: y(yMax * t) }),
        svg('text', { x: left - 6, y: y(yMax * t) + 4, 'text-anchor': 'end' }, nf1.format(yMax * t)),
      ]),
      d.weekly_raw.map((raw, i) => {
        const used = d.weekly[i];
        const x = left + i * band + (band - barW) / 2;
        const cut = raw > used;
        const label = d.week_labels[i];
        const show = () => {
          fill(tip, el('strong', {}, label), el('br'), `${fmtInt(raw)} sold`,
            cut ? [el('br'), `${fmtInt(used)} used for planning`] : null);
          tip.style.left = `${((x + barW / 2) / W) * 100}%`;
          tip.style.top = `${(y(raw) / H) * 100}%`;
          tip.hidden = false;
        };
        const hide = () => { tip.hidden = true; };
        return [
          used > 0 ? column(x, y(used), y(0), 'bar', !cut) : null,
          // 2px surface gap between the used part and the capped spike.
          cut ? column(x, y(raw), Math.max(y(raw) + 1, y(used) - 2), 'bar-cut', true) : null,
          i % 2 === 0 ? svg('text', { x: x + barW / 2, y: H - 10, 'text-anchor': 'middle' }, label.split(' ')[0]) : null,
          svg('rect', {
            class: 'hit', x: left + i * band, y: top, width: band, height: plotH, tabindex: 0,
            'aria-label': `${label}: ${raw} sold${cut ? `, ${used} used for planning` : ''}`,
            onmouseenter: show, onmouseleave: hide, onfocus: show, onblur: hide,
          }),
        ];
      }));

    return el('div', {},
      el('div', { class: 'chart' }, chart, tip),
      anyCut ? el('div', { class: 'legend' },
        el('span', {}, el('i', { style: 'background:var(--series)' }), 'Used for planning'),
        el('span', {}, el('i', { style: 'background:var(--deemph)' }), 'Spike above the cap (ignored)')) : null,
      el('details', { class: 'plain' }, el('summary', {}, 'Show weekly numbers'),
        el('div', { class: 'table-wrap' }, el('table', { class: 'data' },
          el('thead', {}, el('tr', {}, el('th', {}, 'Week'), el('th', { class: 'num' }, 'Sold'), el('th', { class: 'num' }, 'Used for planning'))),
          el('tbody', {}, d.weekly_raw.map((raw, i) => el('tr', {},
            el('td', {}, d.week_labels[i]), el('td', { class: 'num' }, fmtInt(raw)), el('td', { class: 'num' }, fmtInt(d.weekly[i])))))))));
  }

  let drawerReturn = null;
  function closeDrawer() {
    const scrim = $('.scrim');
    if (!scrim) return;
    scrim.remove();
    $('.drawer').remove();
    document.removeEventListener('keydown', drawerKeys);
    if (drawerReturn && document.contains(drawerReturn)) drawerReturn.focus();
  }
  function drawerKeys(e) { if (e.key === 'Escape' && !document.querySelector('dialog[open]')) closeDrawer(); }

  async function openItem(itemNo) {
    closeDrawer();
    drawerReturn = document.activeElement;
    const body = el('div', { class: 'drawer-body' }, el('p', { class: 'muted' }, 'Loading item…'));
    const heading = el('h2', {}, itemNo);
    const sub = el('div', { class: 'muted' });
    const close = el('button', { class: 'btn', type: 'button', onclick: closeDrawer }, 'Close');
    document.body.append(
      el('div', { class: 'scrim', onclick: closeDrawer }),
      el('aside', { class: 'drawer', role: 'dialog', 'aria-modal': 'true', 'aria-label': `Item ${itemNo}` },
        el('div', { class: 'drawer-head' }, el('div', {}, heading, sub), close), body));
    document.addEventListener('keydown', drawerKeys);
    close.focus();

    const paint = (d) => {
      heading.textContent = d.item_no;
      fill(sub, d.description,
        el('div', { class: 'chips' },
          urgencyChip(d.urgency),
          el('span', { class: 'tag' }, `Class ${d.segment}`),
          el('span', { class: 'tag' }, PATTERN[d.pattern] || d.pattern),
          el('span', { class: 'tag' }, `Trend: ${TREND[d.trend] || d.trend}`),
          el('span', { class: 'tag' }, GATE[d.gate]),
          d.overridden ? el('span', { class: 'tag override' }, 'Planner override') : null));

      const fact = (k, v) => [el('dt', {}, k), el('dd', {}, v)];
      const rop = el('input', { class: 'input', type: 'number', min: 0, step: 1, required: true, value: d.planned_rop ?? d.model_rop ?? '' });
      const roq = el('input', { class: 'input', type: 'number', min: 0, step: 1, required: true, value: d.planned_roq ?? d.model_roq ?? '' });
      const note = el('textarea', { class: 'input', rows: 2, maxLength: 500, placeholder: 'Why? e.g. customer project in Q1, vendor MOQ 50' }, d.override ? d.override.note : '');
      const problem = el('div', { class: 'error-box', role: 'alert', hidden: true });
      const done = (detail, message) => {
        paint(detail);
        toast(message);
        api(runUrl()).then((s) => { state.summary = s; updateShell(parseHash().name); }).catch(() => {});
        if (state.refresh) state.refresh();
      };
      const save = async (e) => {
        e.preventDefault();
        problem.hidden = true;
        try {
          done(await api(runUrl('/override'), {
            method: 'PUT',
            json: { item_no: d.item_no, rop: Number(rop.value), roq: Number(roq.value), note: note.value },
          }), `Override saved for ${d.item_no}.`);
        } catch (error) { problem.textContent = error.message; problem.hidden = false; }
      };
      const clear = async () => {
        try {
          done(await api(`${runUrl('/override')}?item_no=${encodeURIComponent(d.item_no)}`, { method: 'DELETE' }),
            `${d.item_no} is back on the model values.`);
        } catch (error) { toast(error.message, 'error'); }
      };

      fill(body, 
        el('div', { class: 'recommend' }, d.recommendation),
        el('div', { class: 'card' },
          el('h2', {}, 'Sales, last 16 weeks'),
          el('p', { class: 'card-sub' }, `${fmtInt(d.total_sales_16w)} pcs sold in ${d.active_weeks} of ${d.weekly.length} weeks`
            + (d.cv != null ? ` · variation (CV) ${nf2.format(d.cv)}` : '')),
          weeklyChart(d)),
        el('div', { class: 'card' },
          el('h2', {}, 'Reorder point and quantity'),
          el('p', { class: 'card-sub' }, 'Planned is what goes to the ERP: the model value unless a planner overrides it.'),
          el('div', { class: 'compare3' },
            el('div', { class: 'h' }), el('div', { class: 'h v' }, 'ERP today'), el('div', { class: 'h v' }, 'Model'), el('div', { class: 'h v' }, 'Planned'),
            el('div', {}, 'Reorder point'), el('div', { class: 'v' }, fmtInt(d.current_rop)), el('div', { class: 'v' }, fmtInt(d.model_rop)), el('div', { class: 'v planned' }, fmtInt(d.planned_rop)),
            el('div', {}, 'Reorder quantity'), el('div', { class: 'v' }, fmtInt(d.current_roq)), el('div', { class: 'v' }, fmtInt(d.model_roq)), el('div', { class: 'v planned' }, fmtInt(d.planned_roq)))),
        el('div', { class: 'card' },
          el('h2', {}, 'Stock position'),
          el('dl', { class: 'facts', style: 'margin-top:10px' },
            fact('On hand', `${fmtInt(d.physical_inventory)} pcs`),
            fact('On purchase order', `${fmtInt(d.qty_on_purchase_order)} pcs`),
            fact('On sales order', `${fmtInt(d.qty_on_sales_order)} pcs`),
            fact('Inventory position', `${fmtInt(d.inventory_position)} pcs`),
            fact('Days of cover', d.days_of_stock == null ? 'No demand to cover' : `${fmtDays(d.days_of_stock)} days (target ${d.target_stock_days})`),
            fact('Lead time', `${d.lead_time_days} days (${{ override: 'your override', erp: 'from ERP', default: 'default' }[d.lead_time_source]}`
              + (d.lead_time_raw ? `, ERP says ${d.lead_time_raw})` : ')')),
            fact('Vendor / brand', `${d.vendor || '—'} / ${d.brand || '—'}`),
            fact('Cost price / stock value', `${fmtPrice(d.cost_price)} / ${fmtMoney(d.stock_value)}`))),
        el('form', { class: 'card', onsubmit: save },
          el('h2', {}, 'Planner override'),
          el('p', { class: 'card-sub' }, d.override
            ? `Set by ${d.override.updated_by} on ${fmtDate(d.override.updated_at)}. It applies to every planning run until you remove it.`
            : 'Know something the sales history does not? Set your own values. They apply to every planning run until you remove them.'),
          el('div', { class: 'form-grid' },
            el('label', { class: 'field' }, el('span', {}, 'Reorder point'), rop),
            el('label', { class: 'field' }, el('span', {}, 'Reorder quantity'), roq)),
          el('label', { class: 'field', style: 'margin-top:12px' }, el('span', {}, 'Reason (shown in the activity log)'), note),
          problem,
          el('div', { class: 'filters', style: 'margin:14px 0 0' },
            el('button', { class: 'btn btn-primary', type: 'submit' }, d.override ? 'Update override' : 'Save override'),
            d.override ? el('button', { class: 'btn', type: 'button', onclick: clear }, 'Remove override') : null)),
        el('div', { class: 'card' },
          el('h2', {}, 'How this was calculated'),
          el('div', { class: 'steps', style: 'margin-top:6px' }, d.explain.map((s) => el('div', { class: 'step' },
            el('div', {}, s.label), el('div', { class: 'step-value' }, s.value),
            s.formula ? el('div', { class: 'step-formula' }, s.formula) : null)))),
        d.issues.length ? el('div', { class: 'card' },
          el('h2', {}, 'Things to check'),
          d.issues.map((i) => el('div', { class: 'issue' }, el('strong', {}, i.category), i.reason))) : null);
    };

    try {
      paint(await api(`${runUrl('/item')}?item_no=${encodeURIComponent(itemNo)}`));
    } catch (error) {
      fill(body, el('div', { class: 'error-box', role: 'alert' }, error.message));
    }
  }

  // --------------------------------------------------- client-side tables
  function simpleTable(columns, rows, { onRow, empty, pageSize = 100 } = {}) {
    const holder = el('div', { class: 'card table-card' });
    let page = 1;
    const draw = () => {
      const pages = Math.max(1, Math.ceil(rows.length / pageSize));
      page = Math.min(page, pages);
      const slice = rows.slice((page - 1) * pageSize, page * pageSize);
      fill(holder, 
        el('div', { class: 'table-wrap' }, rows.length
          ? el('table', { class: 'data' },
            el('thead', {}, el('tr', {}, columns.map((c) => el('th', { class: c.num ? 'num' : '', scope: 'col' }, c.label)))),
            el('tbody', {}, slice.map((r) => el('tr', onRow ? {
              class: 'clickable', tabindex: '0', onclick: () => onRow(r),
              onkeydown: (e) => { if (e.key === 'Enter') onRow(r); },
            } : {}, columns.map((c) => cell(c, r))))))
          : el('div', { class: 'empty' }, empty || 'Nothing to show.')),
        rows.length > pageSize ? el('div', { class: 'table-foot' },
          el('span', {}, `${plural(rows.length, 'row', 'rows')}`),
          el('div', { class: 'pager' },
            el('button', { class: 'btn', type: 'button', disabled: page <= 1, onclick: () => { page -= 1; draw(); } }, 'Previous'),
            el('span', {}, `Page ${page} of ${pages}`),
            el('button', { class: 'btn', type: 'button', disabled: page >= pages, onclick: () => { page += 1; draw(); } }, 'Next'))) : null);
    };
    draw();
    return holder;
  }

  // ------------------------------------------------------------ exceptions
  async function viewExceptions(main, params, alive) {
    const data = await api(runUrl('/exceptions'));
    if (!alive()) return;
    let selected = params.get('category') || '';
    const tableSlot = el('div', {});
    const bar = el('div', { class: 'catbar', role: 'group', 'aria-label': 'Exception type' });
    const draw = () => {
      fill(bar, 
        el('button', { class: 'catbtn', type: 'button', 'aria-pressed': String(!selected), onclick: () => { selected = ''; draw(); } },
          `All (${fmtInt(data.rows.length)})`),
        data.categories.map((c) => el('button', {
          class: 'catbtn', type: 'button', 'aria-pressed': String(selected === c.category),
          onclick: () => { selected = c.category; draw(); },
        }, `${c.category} (${fmtInt(c.count)})`)));
      fill(tableSlot, simpleTable([
        { key: 'category', label: 'Type', render: (r) => el('span', { class: 'tag' }, r.category) },
        { key: 'item_no', label: 'Item', cls: 'item' },
        { key: 'description', label: 'Description', cls: 'desc', render: (r) => el('span', { title: r.description }, r.description) },
        { key: 'brand', label: 'Brand' },
        { key: 'physical_inventory', label: 'On hand', num: true },
        { key: 'stock_value', label: 'Stock value', num: true, render: (r) => fmtMoney(r.stock_value) },
        { key: 'reason', label: 'What to do', cls: 'wrap' },
      ], data.rows.filter((r) => !selected || r.category === selected),
      { onRow: (r) => openItem(r.item_no), empty: el('span', {}, el('strong', {}, 'No exceptions'), 'Every item planned cleanly.') }));
    };
    draw();
    add(main, pageHead('Exceptions', 'Items the model is unsure about or wants a person to look at. One row per item per reason, with what to do.'),
      bar, tableSlot);
  }

  // --------------------------------------------------------- problem stock
  async function viewProblems(main, params, alive) {
    const pick = { brand: params.get('brand') || '', item_group: params.get('item_group') || '' };
    const slot = el('div', { class: 'stack' });
    let selected = '';
    let request = 0;

    async function load() {
      const mine = ++request;
      const query = new URLSearchParams(Object.entries(pick).filter(([, v]) => v)).toString();
      const data = await api(`${runUrl('/problems')}?${query}`);
      if (mine !== request || !alive()) return;
      const draw = () => {
        const rows = data.rows.filter((r) => !selected || r.category === selected);
        const shown = data.summary.filter((c) => (selected ? c.category === selected : c.count > 0));
        fill(slot, 
          el('div', { class: 'grid grid-kpi' }, data.summary.map((c) => el('button', {
            class: 'card kpi', type: 'button', style: `text-align:left;border:${selected === c.category ? '2px solid var(--accent)' : '2px solid transparent'};cursor:pointer`,
            'aria-pressed': String(selected === c.category),
            onclick: () => { selected = selected === c.category ? '' : c.category; draw(); },
          }, el('div', { class: 'kpi-label' }, c.category),
          el('div', { class: 'kpi-value' }, fmtInt(c.count)),
          el('div', { class: 'kpi-note' }, `Stock value ${fmtMoney(c.stock_value)}`)))),
          shown.length ? el('div', { class: 'card' },
            el('h2', {}, 'What to do'),
            shown.map((c) => el('div', { style: 'margin-top:12px' },
              el('strong', {}, `${c.category} — ${plural(c.count, 'item', 'items')}`),
              el('ol', { class: 'actions-list' }, c.actions.map((a) => el('li', {}, a)))))) : null,
          simpleTable([
            { key: 'severity', label: 'Severity', render: (r) => el('span', { class: `chip sev-${r.severity}` },
              el('span', { class: 'chip-icon', 'aria-hidden': 'true' }, { high: '▲', medium: '◆', low: '●' }[r.severity]),
              r.severity[0].toUpperCase() + r.severity.slice(1)) },
            { key: 'category', label: 'Problem', render: (r) => el('span', { class: 'tag' }, r.category) },
            { key: 'item_no', label: 'Item', cls: 'item' },
            { key: 'description', label: 'Description', cls: 'desc', render: (r) => el('span', { title: r.description }, r.description) },
            { key: 'brand', label: 'Brand' },
            { key: 'physical_inventory', label: 'On hand', num: true },
            { key: 'stock_value', label: 'Stock value', num: true, render: (r) => fmtMoney(r.stock_value) },
            { key: 'total_sales_16w', label: 'Sold 16w', num: true },
            { key: 'detail', label: 'Details', cls: 'wrap' },
          ], rows, { onRow: (r) => openItem(r.item_no), empty: el('span', {}, el('strong', {}, 'No problem stock found'), 'Nothing matches for this selection.') }));
      };
      draw();
    }

    const chooser = (key, label, options) => el('select', {
      class: 'select', 'aria-label': label, value: pick[key],
      onchange: (e) => { pick[key] = e.target.value; history.replaceState(null, '', href('problems', pick)); load().catch((err) => toast(err.message, 'error')); },
    }, el('option', { value: '' }, `${label}: all`), options.map((v) => el('option', { value: v }, v)));

    add(main, 
      pageHead('Problem stock', 'Dead stock, reorder points on items nobody buys, overstock, wrong reorder points and stockouts — with next steps.',
        el('a', { class: 'btn', href: runUrl('/export/problems'), download: '' }, 'Problem workbook (.xlsx)')),
      el('div', { class: 'filters' }, chooser('brand', 'Brand', state.facets.brand), chooser('item_group', 'Item group', state.facets.item_group)),
      slot);
    await load();
  }

  // ----------------------------------------------------------------- dialogs
  function openDialog(title, bodyNodes, actions) {
    const dialog = el('dialog', { class: 'modal', 'aria-label': title });
    const closeWith = (value) => { dialog.close(); dialog.remove(); return value; };
    return new Promise((resolve) => {
      const problem = el('div', { class: 'error-box', role: 'alert', hidden: true });
      dialog.append(
        el('form', {
          method: 'dialog',
          onsubmit: async (e) => {
            e.preventDefault();
            const primary = actions.find((a) => a.primary);
            try { resolve(closeWith(await primary.run())); } catch (error) { problem.textContent = error.message; problem.hidden = false; }
          },
        },
        el('div', { class: 'modal-body' }, el('h2', {}, title), bodyNodes, problem),
        el('div', { class: 'modal-actions' },
          el('button', { class: 'btn', type: 'button', onclick: () => resolve(closeWith(null)) }, 'Cancel'),
          actions.map((a) => el('button', { class: `btn ${a.danger ? 'btn-danger' : 'btn-primary'}`, type: 'submit' }, a.label)))));
      dialog.addEventListener('cancel', () => { dialog.remove(); resolve(null); });
      document.body.append(dialog);
      dialog.showModal();
    });
  }

  const numberField = (label, value, extra = {}, hint) => {
    const input = el('input', { class: 'input', type: 'number', min: 1, step: 1, required: true, value, ...extra });
    return { input, node: el('label', { class: 'field' }, el('span', {}, label), input, hint ? el('small', {}, hint) : null) };
  };
  const profileField = (value) => {
    const input = el('select', { class: 'select', value },
      el('option', { value: 'statistical' }, 'Statistical (forecast + demand distributions)'),
      el('option', { value: 'classic' }, 'Classic (16-week average)'));
    return { input, node: el('label', { class: 'field' }, el('span', {}, 'Model'), input) };
  };

  async function whatIf(run) {
    const p = run.params;
    const target = numberField('Target stock days', p.target_stock_days);
    const freq = numberField('Days between orders', p.order_frequency_days);
    const lead = numberField('Default lead time (days)', p.default_lead_time);
    const cv = numberField('Lead-time uncertainty (%)', Math.round((p.lead_time_cv || 0) * 100), { min: 0, max: 100 });
    const profile = profileField(p.model_profile);
    const label = el('input', { class: 'input', maxLength: 120, placeholder: 'e.g. weekly ordering' });
    const id = await openDialog('Plan again with different settings', [
      el('p', { class: 'muted' }, `Re-plans ${run.filename} as a new run, so you can compare. The original run is kept.`),
      el('div', { class: 'form-grid' }, target.node, freq.node, lead.node, cv.node, profile.node,
        el('label', { class: 'field' }, el('span', {}, 'Name for this run'), label)),
    ], [{
      label: 'Plan again', primary: true,
      run: async () => (await api(`/api/runs/${run.id}/recalculate`, {
        method: 'POST',
        json: {
          target_stock_days: Number(target.input.value), order_frequency_days: Number(freq.input.value),
          default_lead_time: Number(lead.input.value), lead_time_cv: Number(cv.input.value) / 100,
          model_profile: profile.input.value, label: label.value,
        },
      })).id,
    }]);
    if (id) { await loadRuns(); await switchRun(id, 'dashboard'); toast('New planning run created.'); }
  }

  // -------------------------------------------------------------------- runs
  async function viewRuns(main, params, alive) {
    const settings = await api('/api/settings');
    if (!alive()) return;
    const file = el('input', { type: 'file', accept: '.txt,.csv,text/plain', class: 'sr-only', id: 'file-input', onchange: () => picked() });
    const chosen = el('div', { class: 'muted', style: 'margin-top:6px' }, 'No file chosen yet');
    const zone = el('div', {
      class: 'dropzone',
      ondragover: (e) => { e.preventDefault(); zone.classList.add('over'); },
      ondragleave: () => zone.classList.remove('over'),
      ondrop: (e) => { e.preventDefault(); zone.classList.remove('over'); if (e.dataTransfer.files.length) { file.files = e.dataTransfer.files; picked(); } },
    }, el('strong', {}, 'Drop the 16-week sales export here'),
    el('div', { class: 'muted', style: 'margin:4px 0 12px' }, 'The semicolon-separated .txt file from NAV / Business Central'),
    el('label', { class: 'btn', for: 'file-input' }, 'Choose file'), file, chosen);
    function picked() { chosen.textContent = file.files.length ? `${file.files[0].name} · ${nf0.format(Math.ceil(file.files[0].size / 1024))} KB` : 'No file chosen yet'; }

    const target = numberField('Target stock days', settings.target_stock_days, {}, 'How many days of demand to keep');
    const freq = numberField('Days between orders', settings.order_frequency_days, {}, 'Sets the reorder quantity');
    const lead = numberField('Default lead time (days)', settings.default_lead_time, {}, 'Used when the ERP value is missing or unusable');
    const label = el('input', { class: 'input', maxLength: 120, placeholder: 'Optional, e.g. Week 46' });
    const problem = el('div', { class: 'error-box', role: 'alert', hidden: true });
    const submit = el('button', { class: 'btn btn-primary', type: 'submit' }, 'Plan this export');

    const form = el('form', {
      class: 'card',
      onsubmit: async (e) => {
        e.preventDefault();
        problem.hidden = true;
        if (!file.files.length) { problem.textContent = 'Choose the sales export file first.'; problem.hidden = false; return; }
        const data = new FormData();
        data.append('file', file.files[0]);
        data.append('label', label.value);
        data.append('target_stock_days', target.input.value);
        data.append('order_frequency_days', freq.input.value);
        data.append('default_lead_time', lead.input.value);
        submit.disabled = true;
        submit.textContent = 'Planning…';
        try {
          const { id } = await api('/api/runs', { method: 'POST', form: data });
          await loadRuns();
          await switchRun(id, 'dashboard');
          toast('Export planned.');
        } catch (error) {
          problem.textContent = error.message;
          problem.hidden = false;
          submit.disabled = false;
          submit.textContent = 'Plan this export';
        }
      },
    },
    el('h2', {}, 'Plan a new export'),
    el('p', { class: 'card-sub' }, 'The file is checked first. If something is wrong you get a plain explanation and nothing is saved.'),
    zone,
    el('div', { class: 'form-grid' }, target.node, freq.node, lead.node,
      el('label', { class: 'field' }, el('span', {}, 'Name for this run'), label)),
    problem,
    el('div', { style: 'margin-top:14px' }, submit));

    const history = simpleTable([
      { key: 'created_at', label: 'Planned', render: (r) => fmtDate(r.created_at) },
      { key: 'filename', label: 'File', cls: 'desc', render: (r) => [r.filename, r.label ? [' ', el('span', { class: 'tag' }, r.label)] : null] },
      { key: 'created_by', label: 'By' },
      { key: 'items', label: 'Items', num: true, render: (r) => fmtInt(r.summary.total) },
      { key: 'po', label: 'To order', num: true, render: (r) => fmtInt(r.summary.po_items) },
      { key: 'value', label: 'Order value', num: true, render: (r) => fmtMoney(r.summary.po_value) },
      { key: 'params', label: 'Settings', render: (r) => `${r.params.target_stock_days} d target · every ${r.params.order_frequency_days} d · ${PROFILE[r.params.model_profile] || 'Classic'}` },
      {
        key: 'actions', label: '', render: (r) => el('div', { class: 'row-actions' },
          el('button', { class: 'btn btn-quiet', type: 'button', onclick: () => switchRun(r.id, 'dashboard').catch((err) => toast(err.message, 'error')) },
            r.id === state.runId ? 'Open (current)' : 'Open'),
          el('button', { class: 'btn btn-quiet', type: 'button', onclick: () => whatIf(r).catch((err) => toast(err.message, 'error')) }, 'Plan again…'),
          el('button', {
            class: 'btn btn-quiet', type: 'button', style: 'color:var(--critical)',
            onclick: async () => {
              const ok = await openDialog('Delete this planning run?', [
                el('p', {}, `${r.filename}, planned ${fmtDate(r.created_at)}. The uploaded file is removed from the planner. Planner overrides are kept.`),
              ], [{ label: 'Delete run', danger: true, primary: true, run: async () => { await api(`/api/runs/${r.id}`, { method: 'DELETE' }); return true; } }]);
              if (ok) { await loadRuns(); await loadRun(); render(); toast('Planning run deleted.'); }
            },
          }, 'Delete')),
      },
    ], state.runs, { empty: el('span', {}, el('strong', {}, 'No planning runs yet'), 'Upload a 16-week sales export above to create the first one.') });

    add(main, pageHead('Uploads & runs', 'Each upload is planned once and kept, with the settings it was planned with, so numbers never change behind your back.'),
      el('div', { class: 'stack' }, form, el('div', {}, el('h2', { style: 'font-size:15px;margin:6px 0 10px' }, 'Planning runs'), history)));
  }

  // ---------------------------------------------------------------- settings
  async function viewSettings(main, params, alive) {
    const s = await api('/api/settings');
    if (!alive()) return;
    const target = numberField('Target stock days', s.target_stock_days, {}, 'Stock above twice this counts as excess');
    const freq = numberField('Days between orders', s.order_frequency_days, {}, 'Reorder quantity = this many days of demand');
    const lead = numberField('Default lead time (days)', s.default_lead_time, {}, 'When the ERP has no usable value');
    const maxLead = numberField('Longest ERP lead time to trust (days)', s.max_erp_lead_time, {}, 'Longer values (e.g. 900D) are ignored and flagged');
    const cap = numberField('Sales spike cap (× typical week)', s.outlier_cap_multiple, { step: 0.5 }, 'Weeks above this multiple are capped');
    const cv = numberField('Lead-time uncertainty (%)', Math.round(s.lead_time_cv * 100), { min: 0, max: 100 },
      '0 = lead times are exact. 20 = a 60-day lane usually varies ±12 days. Adds safety stock, most on long lanes.');
    const profile = profileField(s.model_profile);
    const rows = el('div', {});
    const addRow = (name = '', days = '') => {
      const row = el('div', { class: 'lt-row' },
        el('input', { class: 'input', placeholder: 'Brand or vendor, e.g. Ubiquiti', 'aria-label': 'Brand or vendor', value: name }),
        el('input', { class: 'input', type: 'number', min: 1, max: 365, step: 1, placeholder: 'Days', 'aria-label': 'Lead time in days', value: days }),
        el('button', { class: 'btn btn-quiet', type: 'button', onclick: () => row.remove() }, 'Remove'));
      rows.append(row);
    };
    Object.entries(s.leadtime_overrides).forEach(([name, days]) => addRow(name, days));
    const problem = el('div', { class: 'error-box', role: 'alert', hidden: true });

    const form = el('form', {
      class: 'stack',
      onsubmit: async (e) => {
        e.preventDefault();
        problem.hidden = true;
        const overrides = {};
        for (const row of rows.children) {
          const [name, days] = row.querySelectorAll('input');
          if (name.value.trim() || days.value) overrides[name.value.trim()] = Number(days.value);
        }
        try {
          await api('/api/settings', {
            method: 'PUT',
            json: {
              target_stock_days: Number(target.input.value), order_frequency_days: Number(freq.input.value),
              default_lead_time: Number(lead.input.value), max_erp_lead_time: Number(maxLead.input.value),
              outlier_cap_multiple: Number(cap.input.value), lead_time_cv: Number(cv.input.value) / 100,
              model_profile: profile.input.value, leadtime_overrides: overrides,
            },
          });
          toast('Settings saved. They apply to new planning runs.');
        } catch (error) { problem.textContent = error.message; problem.hidden = false; problem.scrollIntoView({ block: 'center' }); }
      },
    },
    el('div', { class: 'card' },
      el('h2', {}, 'Planning parameters'),
      el('p', { class: 'card-sub' }, 'Used for new planning runs. Existing runs keep the settings they were planned with.'),
      el('div', { class: 'form-grid' }, target.node, freq.node, lead.node, maxLead.node, cap.node)),
    el('div', { class: 'card' },
      el('h2', {}, 'Statistical model'),
      el('p', { class: 'card-sub' }, 'Statistical picks a demand model per item (level, exponential smoothing or damped trend), sizes safety stock from forecast error, '
        + 'and uses bias-corrected Croston with a negative-binomial reorder point for intermittent demand. For steady items both models give the same numbers.'),
      el('div', { class: 'form-grid' }, profile.node, cv.node)),
    el('div', { class: 'card' },
      el('h2', {}, 'Lead times you trust more than the ERP'),
      el('p', { class: 'card-sub' }, 'Matched against the item’s brand first, then its vendor. Capital letters do not matter.'),
      rows,
      el('button', { class: 'btn', type: 'button', onclick: () => addRow() }, 'Add lead time')),
    el('div', { class: 'card' },
      el('h2', {}, 'Service levels'),
      el('p', { class: 'card-sub' }, 'How often stock should cover demand during the lead time, by class. Edit in config/default.yaml.'),
      el('div', { class: 'table-wrap' }, el('table', { class: 'data' },
        el('thead', {}, el('tr', {}, el('th', {}, 'Class'), el('th', { class: 'num' }, 'Service level'), el('th', { class: 'num' }, 'Safety factor (z)'))),
        el('tbody', {}, Object.entries(s.service_levels).map(([seg, v]) => el('tr', {},
          el('td', {}, seg), el('td', { class: 'num' }, `${nf1.format(v.service_level * 100)} %`), el('td', { class: 'num' }, nf2.format(v.z_score)))))))),
    problem,
    el('div', {}, el('button', { class: 'btn btn-primary', type: 'submit' }, 'Save settings')));

    add(main, pageHead('Settings', 'The numbers behind every plan.'), form);
  }

  // ------------------------------------------------------------------- audit
  const ACTION = {
    'run.created': 'Planned an export', 'run.deleted': 'Deleted a run', 'override.set': 'Set an override',
    'override.cleared': 'Removed an override', 'settings.saved': 'Changed settings', 'export.workbook': 'Downloaded workbook',
    'export.problems': 'Downloaded problem workbook', 'export.erp_upload': 'Downloaded ERP upload',
  };
  async function viewAudit(main, params, alive) {
    const data = await api('/api/audit');
    if (!alive()) return;
    add(main, pageHead('Activity log', 'Who planned, overrode, changed or exported what. Most recent first (last 200).'),
      simpleTable([
        { key: 'at', label: 'When', render: (r) => fmtDate(r.at) },
        { key: 'user', label: 'Who' },
        { key: 'action', label: 'What', render: (r) => ACTION[r.action] || r.action },
        { key: 'detail', label: 'Details', cls: 'wrap' },
      ], data.rows, { empty: 'Nothing has happened yet.' }));
  }

  // ------------------------------------------------------------------ router
  const VIEWS = {
    dashboard: { needsRun: true, render: viewDashboard },
    orders: {
      needsRun: true,
      render: itemList({
        route: 'orders', view: 'po', title: 'Purchase orders',
        lead: 'Everything below its reorder point, most urgent first. Order quantity brings the inventory position back up to the reorder point.',
        columns: [COL.urgency, COL.item, COL.desc, COL.vendor, COL.segment, COL.stock, COL.onPo, COL.onSo, COL.days, COL.lead, COL.rop, COL.roq, COL.poQty, COL.poValue],
        filters: ['urgency', 'vendor', 'brand', 'item_group', 'abc'],
        total: { key: 'po_value', label: 'Order value' },
      }),
    },
    items: {
      needsRun: true,
      render: itemList({
        route: 'items', view: 'all', title: 'All items',
        lead: 'Every item in the export with its classification, stock and planned reorder point. Select a row for the full story.',
        columns: [COL.item, COL.desc, COL.brand, COL.segment, COL.pattern, COL.sales, COL.sold, COL.urgency, COL.stock, COL.days, COL.gate, COL.rop, COL.roq, COL.stockValue],
        filters: ['urgency', 'gate', 'abc', 'xyz', 'pattern', 'brand', 'item_group', 'flag'],
        total: { key: 'stock_value', label: 'Stock value' },
      }),
    },
    compare: {
      needsRun: true,
      render: itemList({
        route: 'compare', view: 'compare', title: 'Plan vs ERP',
        lead: 'Planned reorder points next to what the ERP holds today, biggest money impact first. These are the rows in the ERP upload file.',
        columns: [COL.item, COL.desc, COL.segment, COL.pattern, COL.curRop, COL.rop, COL.dRop, COL.curRoq, COL.roq, COL.dRoq, COL.impact, COL.mismatch],
        filters: ['abc', 'pattern', 'brand', 'item_group', 'flag'],
        total: { key: 'value_impact', label: 'Total value impact' },
      }),
    },
    exceptions: { needsRun: true, render: viewExceptions },
    problems: { needsRun: true, render: viewProblems },
    runs: { render: viewRuns },
    settings: { render: viewSettings },
    audit: { render: viewAudit },
  };

  async function render() {
    const token = ++renderToken;
    const alive = () => token === renderToken;
    const route = parseHash();
    const view = VIEWS[route.name] || VIEWS.dashboard;
    const main = $('#view');
    closeDrawer();
    state.refresh = null;
    updateShell(VIEWS[route.name] ? route.name : 'dashboard');
    fill(main);
    if (view.needsRun && !state.summary) {
      add(main, el('div', { class: 'card empty' },
        el('strong', {}, 'Start by uploading a sales export'),
        el('p', { style: 'margin-bottom:14px' }, 'Export the 16-week sales report from NAV / Business Central and upload the .txt file. The planner checks it and works out reorder points, reorder quantities and what to order now.'),
        el('a', { class: 'btn btn-primary', href: href('runs') }, 'Upload export')));
      return;
    }
    try {
      await view.render(main, route.params, alive);
    } catch (error) {
      if (alive()) fill(main, el('div', { class: 'error-box', role: 'alert' }, error.message));
    }
  }

  async function start() {
    renderShell();
    try {
      state.me = await api('/api/me');
      await loadRuns();
      await loadRun();
    } catch (error) {
      updateShell('');
      add($('#view'), el('div', { class: 'error-box', role: 'alert' }, error.message));
      return;
    }
    window.addEventListener('hashchange', render);
    render();
  }

  start();
})();
