/* Trace Settings page: Dawarich's settings (app/views/settings/: page header, a row of boxed tabs that becomes a
   select on phones, cards of sections with boxed form rows), adapted to one user and Trace's data.
   Tabs: General, Map (the same keys as the map's Settings tab, from fields.js), Devices (pairing, upload keys, the list), Data, About.
   Settings persist through settings/store.js (GET/POST /api/settings, this browser until the server has it).
   Every time is shown in local time. Own code. */
import { mountNav } from '../shell/nav.js';
import { settings } from './store.js';
import { renderSections, resetButton, keysOf } from './fields.js';

import { TZ } from '/shell/config.js';
const API = '/api/';
const $ = s => document.querySelector(s);
const h = (tag, cls, text) => { const e = document.createElement(tag); if (cls) e.className = cls; if (text != null) e.textContent = text; return e; };
const getJSON = async (path) => { const r = await fetch(API + path, { headers: { Accept: 'application/json' } }); if (!r.ok) throw new Error(path + ' ' + r.status); return r.json(); };
const dayKey = ms => new Date(ms).toLocaleDateString('en-CA', { timeZone: TZ });
const today = () => dayKey(Date.now());
const shift = (k, n) => { const [y, m, d] = k.split('-').map(Number); return new Date(Date.UTC(y, m - 1, d + n)).toISOString().slice(0, 10); };
const fmtWhen = iso => iso ? new Date(iso).toLocaleString('en-GB', { timeZone: TZ, weekday: 'short', day: 'numeric', month: 'short', year: 'numeric', hour: '2-digit', minute: '2-digit' }) : '–';
const fmtDate = iso => iso ? new Date(iso).toLocaleDateString('en-GB', { timeZone: TZ, day: 'numeric', month: 'long', year: 'numeric' }) : '–';
function ago(iso) {
  if (!iso) return 'never';
  const s = (Date.now() - Date.parse(iso)) / 1000;
  if (s < 90) return 'just now'; if (s < 3600) return Math.round(s / 60) + ' min ago'; if (s < 86400 * 2) return Math.round(s / 3600) + ' h ago';
  return Math.round(s / 86400) + ' days ago';
}
const num = n => n == null ? '–' : Number(n).toLocaleString('en-GB');
const km = k => { if (k == null) return '–'; const mi = settings.get('distance_unit') === 'mi', v = mi ? k / 1.609344 : k; return v.toLocaleString('en-GB', { maximumFractionDigits: v >= 100 ? 0 : 1 }) + (mi ? ' mi' : ' km'); };
/* the latest day with trips in the last 31 days (layer versions and the engine are read from it) */
async function lastTripDay() { const t = today(); try { const st = await getJSON('stats?start=' + shift(t, -30) + '&end=' + t); return (st.days || []).filter(d => d.trips > 0).map(d => d.date).sort().pop() || t; } catch { return t; } }
const DROP = { dup: 'duplicates', acc: 'too inaccurate', jump: 'jumps', speed: 'impossible speed' };
const ICON = {
  general: '<path d="M12 20h9"/><path d="M16.5 3.5a2.12 2.12 0 0 1 3 3L7 19l-4 1 1-4Z"/>',
  map: '<path d="M14.106 5.553a2 2 0 0 0 1.788 0l3.659-1.83A1 1 0 0 1 21 4.619v12.764a1 1 0 0 1-.553.894l-4.553 2.277a2 2 0 0 1-1.788 0l-4.212-2.106a2 2 0 0 0-1.788 0l-3.659 1.83A1 1 0 0 1 3 19.381V6.618a1 1 0 0 1 .553-.894l4.553-2.277a2 2 0 0 1 1.788 0z"/><path d="M15 5.764v15M9 3.236v15"/>',
  devices: '<rect width="14" height="20" x="5" y="2" rx="2"/><path d="M12 18h.01"/>',
  phone: '<path d="M22 12h-2.48a2 2 0 0 0-1.93 1.46l-2.35 8.36a.25.25 0 0 1-.48 0L9.24 2.18a.25.25 0 0 0-.48 0l-2.35 8.36A2 2 0 0 1 4.49 12H2"/>',
  data: '<ellipse cx="12" cy="5" rx="9" ry="3"/><path d="M3 5v14a9 3 0 0 0 18 0V5"/><path d="M3 12a9 3 0 0 0 18 0"/>',
  about: '<circle cx="12" cy="12" r="10"/><path d="M12 16v-4M12 8h.01"/>',
};
const icon = n => `<svg class="tset__icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${ICON[n]}</svg>`;
const TABS = [['general', 'General'], ['map', 'Map'], ['devices', 'Devices'], ['data', 'Data'], ['about', 'About']];

/* a Dawarich card: h2 with an icon, then the content (boxes) */
function card(title, ic, ...kids) {
  const c = h('section', 'tset__card'); const t = h('h2', 'tset__card-title'); t.innerHTML = icon(ic); t.append(document.createTextNode(title));
  c.append(t, ...kids); return c;
}
function box(...kids) { const b = h('div', 'set-box'); b.append(...kids); return b; }
function kv(rows) {
  const dl = h('dl', 'tset__kv');
  for (const [k, v, sub] of rows) { const d = h('div'); const dt = h('dt', null, k); const dd = h('dd'); dd.append(typeof v === 'string' ? document.createTextNode(v) : v); if (sub) dd.append(h('span', 'tset__sub', sub)); d.append(dt, dd); dl.append(d); }
  return dl;
}
function note(text, cls = '') { return h('p', 'text-sm set-help ' + cls, text); }
function loading() { const p = h('p', 'tset__loading', 'Loading…'); return p; }
function failed(what) { return note(what + ' is not available right now.', 'tset__warn'); }

/* ---------- tabs ---------- */
const panels = {};
function buildTabs() {
  const list = $('#tset-tabs'), sel = $('#tset-select'), host = $('#tset-panels');
  for (const [k, label] of TABS) {
    const b = h('button', 'tset__tab'); b.type = 'button'; b.setAttribute('role', 'tab'); b.id = 'tab-' + k; b.dataset.tab = k; b.setAttribute('aria-controls', 'panel-' + k);
    b.innerHTML = icon(k); b.append(document.createTextNode(label)); list.append(b);
    const o = h('option', null, label); o.value = k; sel.append(o);
    const p = h('section', 'tset__panel'); p.id = 'panel-' + k; p.setAttribute('role', 'tabpanel'); p.setAttribute('aria-labelledby', 'tab-' + k); p.hidden = true; host.append(p);
    panels[k] = { el: p, built: false };
  }
  list.addEventListener('click', e => { const b = e.target.closest('[data-tab]'); if (b) show(b.dataset.tab, true); });
  list.addEventListener('keydown', e => {
    if (e.key !== 'ArrowRight' && e.key !== 'ArrowLeft') return;
    const ks = TABS.map(t => t[0]), i = ks.indexOf(current) + (e.key === 'ArrowRight' ? 1 : -1), k = ks[(i + ks.length) % ks.length];
    show(k, true); $('#tab-' + k).focus(); e.preventDefault();
  });
  sel.addEventListener('change', () => show(sel.value, true));
  addEventListener('hashchange', () => show(fromHash()));
}
let current = null;
const fromHash = () => { const k = location.hash.slice(1); return TABS.some(t => t[0] === k) ? k : 'general'; };
function show(k, push = false) {
  current = k;
  for (const [t] of TABS) { const on = t === k; const b = $('#tab-' + t); b.setAttribute('aria-selected', String(on)); b.tabIndex = on ? 0 : -1; b.classList.toggle('is-active', on); panels[t].el.hidden = !on; }
  $('#tset-select').value = k;
  if (!panels[k].built) { panels[k].built = true; BUILD[k](panels[k].el); }
  if (push && location.hash !== '#' + k) history.replaceState(null, '', '#' + k);
  document.title = TABS.find(t => t[0] === k)[1] + ' · Settings · Trace';
}

/* ---------- General ---------- */
function general(p) {
  const grid = h('div', 'tset__grid');
  const a = card('Preferences', 'general'); renderSections(a, ['units', 'start'], { heading: 'h3', box: true });
  const right = h('div', 'tset__col');
  const lv = card('Live and appearance', 'phone'); renderSections(lv, ['live'], { heading: 'h3', box: true });
  const theme = box();
  const row = h('div', 'set-toggle'); const t = h('span', 'set-toggle__text'); t.append(h('span', 'label-text font-medium', 'Theme'), note('Light, dark or following the system: one switch for the whole app.'));
  const b = h('button', 'tl-btn tl-btn--sm tset__btn'); b.type = 'button';
  const lab = () => { const m = window.Shell && Shell.mode ? Shell.mode() : 'auto'; b.textContent = m.charAt(0).toUpperCase() + m.slice(1); };
  lab(); b.addEventListener('click', () => { if (window.Shell && Shell.cycle) Shell.cycle(); }); document.addEventListener('themechange', lab);
  row.append(t, b); theme.append(row);
  const ap = h('section', 'set-section'); ap.append(h('h3', 'set-section__title', 'Appearance'), theme); lv.append(ap);
  const store = card('Where settings are kept', 'data');
  const st = box(); st.id = 'tset-store'; store.append(st);
  const r = h('div', 'tset__actions'); r.append(resetButton(keysOf(['units', 'start', 'live']), 'Reset these to defaults')); a.append(r);
  right.append(lv, store);
  grid.append(a, right); p.append(grid);
  paintStore();
}
function paintStore() {
  const st = $('#tset-store'); if (!st) return;
  const srv = settings.source === 'server';
  st.replaceChildren(kv([['Saved', srv ? 'On the Trace server' : 'In this browser', srv ? 'The same on every device and browser.' : 'The Trace server cannot store settings yet; they move to it by themselves once it can.'],
    ['Shared with', 'The map’s Settings tab', 'Changing a setting here changes it there, and the other way round.']]));
  $('#tset-src').textContent = srv ? 'Saved to Trace' : 'Saved in this browser';
  $('#tset-src').classList.toggle('is-local', !srv);
}

/* ---------- Map (the same keys as the map's Settings tab) ---------- */
function mapTab(p) {
  const grid = h('div', 'tset__grid');
  const a = card('Map defaults', 'map'); renderSections(a, ['appearance', 'routes', 'points'], { heading: 'h3', box: true });
  const b = card('Layers and base map', 'map'); renderSections(b, ['layers', 'basemap'], { heading: 'h3', box: true });
  const r = h('div', 'tset__actions');
  const open = h('a', 'tl-btn tl-btn--sm tset__btn', 'Open the map'); open.href = '/';
  r.append(resetButton(keysOf(['appearance', 'routes', 'points', 'layers', 'basemap']), 'Reset map settings'), open);
  b.append(r);
  grid.append(a, b); p.append(grid);
}

/* ---------- Devices: /devices (slug, kind, first, last, fixes) + what /now knows (battery, state, check-in) ---------- */
async function devices(p) {
  const c = card('Devices', 'devices'); const body = box(loading()); c.append(body); p.append(c);
  // /devices counts every fix and can take many seconds (tens of seconds on a long history): show the phones from /now at once, counts when they come
  const dvP = getJSON('devices').catch(() => null);
  const now = await getJSON('now').catch(() => null);
  const live = new Map(((now && now.devices) || []).map(d => [d.slug, d]));
  dvP.then(dv => draw(dv));
  if (live.size) draw(null, true);
  function draw(dv, pending = false) {
  let list = dv && Array.isArray(dv.devices) ? dv.devices : null;
  if (!list && live.size) list = [...live.values()].map(d => ({ slug: d.slug, kind: d.kind, last: d.fix_ts }));
  if (!list) { body.replaceChildren(failed('The device list')); return; }
  list = [...list].sort((a, b) => Date.parse(b.last || 0) - Date.parse(a.last || 0));
  const tbl = h('table', 'tset__table');
  tbl.innerHTML = '<thead><tr><th scope="col">Device</th><th scope="col">Last fix</th><th scope="col" class="num">Fixes</th><th scope="col">First fix</th><th scope="col">Battery</th></tr></thead>';
  const tb = h('tbody');
  for (const d of list) {
    const n = live.get(d.slug) || {}; const tr = h('tr');
    const name = h('td'); name.append(h('span', 'tset__dev', d.slug || 'unknown'), h('span', 'tset__sub', (d.kind || 'device') + (n.state ? ' · ' + n.state.toLowerCase() : '')));
    const last = h('td'); last.append(h('span', null, ago(d.last || n.fix_ts)), h('span', 'tset__sub', fmtWhen(d.last || n.fix_ts)));
    const fixes = h('td', 'num', d.fixes == null ? (pending ? '…' : '–') : num(d.fixes));
    const first = h('td', null, fmtDate(d.first));
    const bat = h('td', null, n.battery != null ? Math.round(n.battery * 100) + '%' : '–');
    tr.append(name, last, fixes, first, bat); tb.append(tr);
  }
  tbl.append(tb);
  const wrap = h('div', 'tset__tablewrap'); wrap.append(tbl);
  body.replaceChildren(wrap);
  if (pending) body.append(note('Counting the fixes…'));
  else if (!dv) body.append(note('Fix counts and first fixes appear once the server lists devices; these come from the live position.', 'tset__warn'));
  body.append(note('A device is whatever sent fixes: each phone app install, and imports. Fixes are never changed or deleted.'));
  }
}

/* ---------- Phone app: pairing (approve new installs here), paired phones, upload keys for other loggers ---------- */
const postJSON = async (path, body) => {
  const r = await fetch(API + path, { method: 'POST', headers: { 'X-Trace': '1', 'Content-Type': 'application/json', Accept: 'application/json' }, body: JSON.stringify(body || {}) });
  const j = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(j.error || path + ' ' + r.status);
  return j;
};
function btn(label, cls = '') { const b = h('button', 'tl-btn tl-btn--sm tset__btn ' + cls, label); b.type = 'button'; return b; }
async function phone(p) {
  const server = (window.TRACE_CONFIG && window.TRACE_CONFIG.public_url) || location.origin;
  const grid = h('div', 'tset__grid');
  const a = card('Pair a phone', 'phone'); const ab = box(loading()); a.append(ab);
  const k = card('Upload keys (Overland, OwnTracks, Dawarich clients)', 'devices'); const kb = box(loading()); k.append(kb);
  grid.append(a, k); p.append(grid);

  async function drawPairing() {
    const [pend, dv, now] = await Promise.all([getJSON('devices/pending').catch(() => null), getJSON('devices').catch(() => null),
      getJSON('now').catch(() => null)]);
    const kids = [note('Install the Trace app, enter ' + server + ' as the server, and the request shows up here. Nothing is uploaded until you approve it.')];
    const reqs = (pend && pend.requests) || [];
    if (!reqs.length) kids.push(h('p', 'text-sm', 'No phone is waiting.'));
    for (const r of reqs) {
      const row = h('div', 'tset__pair');
      const who = h('div'); who.append(h('span', 'tset__dev', r.model || 'A phone'), h('span', 'tset__sub', 'Asked ' + ago(r.asked_at) + ' · app ' + (r.app_version || '?') + (r.profile ? ' · Android user ' + r.profile : '')));
      const name = h('input', 'tl-input tset__name'); name.value = r.suggested_device; name.setAttribute('aria-label', 'Device name'); name.maxLength = 40;
      const ok = btn('Approve', 'tset__btn--primary'), no = btn('Deny');
      ok.addEventListener('click', async () => { try { await postJSON('devices/pair/' + r.id, { decision: 'approved', device: name.value }); drawPairing(); } catch (e) { alert(e.message); } });
      no.addEventListener('click', async () => { try { await postJSON('devices/pair/' + r.id, { decision: 'denied' }); drawPairing(); } catch (e) { alert(e.message); } });
      row.append(who, name, ok, no); kids.push(row);
    }
    const paired = ((dv && dv.devices) || []).filter(d => d.paired);
    if (paired.length) {
      kids.push(h('h3', 'set-section__title', 'Paired phones'));
      const live = new Map(((now && now.devices) || []).map(d => [d.slug, d]));
      for (const d of paired) {
        const n = live.get(d.slug) || {};
        const beat = n.heartbeat_ts || n.fix_ts;
        const row = h('div', 'tset__pair');
        const who = h('div'); who.append(h('span', 'tset__dev', d.slug), h('span', 'tset__sub', beat ? 'Last heard from ' + ago(beat) + (n.battery != null ? ' · battery ' + Math.round(n.battery * 100) + '%' : '') : 'Not heard from yet'));
        const un = btn('Unpair');
        un.addEventListener('click', async () => { if (!confirm('Stop uploads from ' + d.slug + '? Its history stays.')) return; try { await postJSON('devices/' + encodeURIComponent(d.slug) + '/unpair'); drawPairing(); } catch (e) { alert(e.message); } });
        row.append(who, un); kids.push(row);
      }
    }
    ab.replaceChildren(...kids);
  }

  async function drawKeys(fresh) {
    const ks = await getJSON('devices/keys').catch(() => null);
    const kids = [note('For loggers that post to Dawarich-style URLs. Point them at:'),
      kv([['Overland', server + '/api/v1/overland/batches?api_key=KEY'], ['OwnTracks (HTTP)', server + '/api/v1/owntracks/points?api_key=KEY'],
          ['Dawarich points API', server + '/api/v1/points?api_key=KEY']])];
    if (fresh) {
      const f = h('p', 'tset__key'); f.append(h('b', null, 'New key for ' + fresh.device + ': '), h('code', null, fresh.key), document.createTextNode(' (shown once: copy it now)'));
      kids.push(f);
    }
    const list = (ks && ks.keys) || [];
    for (const x of list) {
      const row = h('div', 'tset__pair');
      const who = h('div'); who.append(h('span', 'tset__dev', x.label + ' → ' + x.device), h('span', 'tset__sub', x.revoked_at ? 'Revoked ' + fmtDate(x.revoked_at) : 'Made ' + fmtDate(x.created_at) + (x.last_used ? ' · used ' + ago(x.last_used) : ' · not used yet')));
      row.append(who);
      if (!x.revoked_at) {
        const rv = btn('Revoke');
        rv.addEventListener('click', async () => { if (!confirm('Revoke this key? Uploads with it stop.')) return; try { await postJSON('devices/keys/' + x.id + '/revoke'); drawKeys(); } catch (e) { alert(e.message); } });
        row.append(rv);
      }
      kids.push(row);
    }
    const form = h('div', 'tset__pair');
    const lab = h('input', 'tl-input tset__name'); lab.placeholder = 'Label, e.g. Overland'; lab.setAttribute('aria-label', 'Key label');
    const dev = h('input', 'tl-input tset__name'); dev.placeholder = 'Device, e.g. phone'; dev.value = 'phone'; dev.setAttribute('aria-label', 'Device name');
    const mk = btn('New key', 'tset__btn--primary');
    mk.addEventListener('click', async () => { try { drawKeys(await postJSON('devices/keys', { label: lab.value, device: dev.value })); } catch (e) { alert(e.message); } });
    form.append(lab, dev, mk); kids.push(form);
    kb.replaceChildren(...kids);
  }
  drawPairing(); drawKeys();
}

/* ---------- Data: totals and the layer versions, from the existing APIs ---------- */
async function data(p) {
  const grid = h('div', 'tset__grid');
  const a = card('Your data', 'data'); const ab = box(loading()); a.append(ab);
  const b = card('Processing layers', 'data'); const bb = box(loading()); b.append(bb);
  grid.append(a, b); p.append(grid);
  const t = today(), m0 = t.slice(0, 8) + '01';
  const [dv, month, year] = await Promise.all([getJSON('devices').catch(() => null), getJSON('stats?start=' + shift(t, -30) + '&end=' + t).catch(() => null), getJSON('stats?start=' + shift(t, -364) + '&end=' + t).catch(() => null)]);
  const devs = dv && dv.devices || [];
  const total = devs.length && devs.every(d => d.fixes != null) ? devs.reduce((s, d) => s + d.fixes, 0) : null;
  const first = devs.map(d => d.first).filter(Boolean).sort()[0], last = devs.map(d => d.last).filter(Boolean).sort().pop();
  const rows = [];
  rows.push(['Fixes recorded', total != null ? num(total) : '–', total != null ? 'All devices, raw (never changed)' : 'Shown once the server lists devices']);
  rows.push(['First fix', first ? fmtDate(first) : '–']);
  rows.push(['Latest fix', last ? fmtWhen(last) : '–', last ? ago(last) : null]);
  if (month) rows.push(['Last 31 days', km(month.km), num(month.points) + ' points · ' + num(month.trips) + ' trips · ' + num(month.days_out) + ' days out']);
  if (year) rows.push(['Last 365 days', km(year.km), num(year.points) + ' points · ' + num(year.trips) + ' trips · ' + num(year.places) + ' places']);
  ab.replaceChildren(kv(rows));
  const links = h('div', 'tset__actions'); const l1 = h('a', 'tl-btn tl-btn--sm tset__btn', 'Import / export'); l1.href = '/data/'; const l2 = h('a', 'tl-btn tl-btn--sm tset__btn', 'Points'); l2.href = '/points/';
  links.append(l1, l2); ab.append(links);
  // versions: the latest day with points tells which version of each layer built it
  const lastDay = await lastTripDay();
  const [tr, tl, mt] = await Promise.all([getJSON('track?date=' + lastDay).catch(() => null), getJSON('timeline?date=' + lastDay).catch(() => null), getJSON('match?date=' + lastDay).catch(() => null)]);
  const segv = tl && tl.segments && tl.segments.length ? Math.max(...tl.segments.map(s => s.ver || 0)) : null;
  bb.replaceChildren(kv([
    ['L1 cleaned fixes', tr && tr.ver != null ? 'v' + tr.ver : '–', tr && tr.dropped ? 'Left out on ' + fmtDate(lastDay + 'T12:00:00Z') + ': ' + Object.entries(tr.dropped).map(([k, v]) => num(v) + ' ' + (DROP[k] || k)).join(', ') : null],
    ['L2 stays and trips', tl && tl.ver != null ? 'v' + tl.ver : '–', segv ? 'Segments built by rules v' + segv : null],
    ['L3 matched routes', mt && mt.engine ? 'Engine ' + mt.engine : '–', mt && mt.journeys ? mt.journeys.length + ' journeys on ' + fmtDate(lastDay + 'T12:00:00Z') : null],
  ]), note('Layers are rebuilt from the raw fixes when their rules change; older versions are kept, never deleted.'));
}

/* ---------- About ---------- */
function about(p) {
  const grid = h('div', 'tset__grid');
  const a = card('About Trace', 'about');
  const ver = h('span', null, '…');
  a.append(box(kv([['Trace', 'Location history for one person, self-hosted', 'Raw fixes, cleaned fixes (L1), stays and trips (L2), matched routes (L3)'],
    ['Map', 'MapLibre, Protomaps basemap (your PMTiles file)', '© OpenStreetMap contributors'], ['Places', 'GeoNames (CC-BY 4.0), Natural Earth (public domain)'], ['Route matching engine', ver]])));
  lastTripDay().then(d => getJSON('match?date=' + d)).then(m => { ver.textContent = m && m.engine ? m.engine : '–'; }).catch(() => { ver.textContent = '–'; });
  const b = card('Dawarich', 'about');
  const p1 = h('p', 'text-sm'); p1.append('Trace’s map page, side panel, timeline and replay use code and styles from ');
  p1.append(h('b', null, 'Dawarich 1.23.0'), ' (github.com/Freika/dawarich), under the GNU Affero General Public License v3.0 or later.');
  const p2 = h('p', 'text-sm set-help'); p2.textContent = 'What was copied, what was changed and what was left out is listed in the notice file; the full licence text is next to it. Trace is distributed under the same licence.';
  const r = h('div', 'tset__actions');
  const n = h('a', 'tl-btn tl-btn--sm tset__btn', 'Notice (what was used)'); n.href = '/dw/NOTICE';
  const l = h('a', 'tl-btn tl-btn--sm tset__btn', 'Licence (AGPL-3.0)'); l.href = '/dw/LICENSE';
  r.append(n, l);
  b.append(box(p1, p2, r));
  grid.append(a, b); p.append(grid);
}
const BUILD = { general, map: mapTab, devices: p => { phone(p); devices(p); }, data, about };

/* ---------- go ---------- */
mountNav('settings', $('#tset'));
buildTabs();
show(fromHash());
settings.on(() => paintStore());
settings.ready.then(paintStore);
paintStore();
