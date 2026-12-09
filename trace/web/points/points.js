/* Trace: Points. Own code following Dawarich 1.23.0 (AGPL-3.0-or-later) views/points/index + _point:
   page header, filter box (range, device, source, Search), "Showing x–y of n points", Export menu, select-all checkbox,
   bulk action button that appears with a selection, recorded-at sort, pagination, phone card rows (points-responsive-table).
   Trace differences: no delete. Selected points are excluded from the track (POST /api/points/exclude) and can be
   included again; the fixes always stay stored. A small map shows the points on this page (selected ones red, as Dawarich's
   selected_points_layer). Data: GET /api/points?start&end&device&source&limit&offset, /api/devices. */
import { mountNav } from '/shell/nav.js';
import { h, $, icon, get, post, pageHeader, btn, emptyBox, errorBox, skeleton, pager, flash, confirmDialog, qget, qset,
  fDateTimeS, fDateY, fNum, todayKey, shiftDay, validKey, API } from '/data/kit/kit.js';
import { MiniMap, recipes, pointF } from '/data/kit/minimap.js';

mountNav('points');

const S = { start: validKey(qget('start')) ? qget('start') : todayKey(), end: validKey(qget('end')) ? qget('end') : todayKey(),
  device: qget('device') || '', source: qget('source') || '', per: [100, 250, 500].includes(+qget('per')) ? +qget('per') : 100,
  page: Math.max(1, +(qget('page') || 1)), order: qget('order') === 'asc' ? 'asc' : 'desc',   // newest first, as Dawarich's points list
  total: null, points: null, err: null, devices: [], sel: new Set(), last: null, sources: new Set(['app', 'upload', 'google']) };
const list = $('#list');

/* ---------- header + export menu ---------- */
function exportMenu() {
  const d = h('details', 'dw-menu pt-export');
  d.append(h('summary', 'btn sm', { html: icon('arrow-big-down') + '<span>Export</span>' + icon('chevron-down', 'dwi dwi-sm') }));
  const ul = h('ul', 'dw-menu__list');
  for (const [fmt, ic, label] of [['csv', 'table', 'CSV'], ['gpx', 'route', 'GPX'], ['geojson', 'earth', 'GeoJSON']]) {
    const a = h('a', { href: '#', 'data-fmt': fmt, html: icon(ic) + `<span>${label}</span>` });
    a.onclick = e => { e.preventDefault(); d.open = false; doExport(fmt); };
    ul.append(h('li', null, a));
  }
  ul.append(h('li', 'dw-menu__note', 'The filtered points, excluded ones left out. More choices on the Import / export page.'));
  d.append(ul);
  document.addEventListener('click', e => { if (!d.contains(e.target)) d.open = false; });
  return d;
}
async function doExport(fmt) {
  const ok = await confirmDialog({ title: `Export as ${fmt === 'geojson' ? 'GeoJSON' : fmt.toUpperCase()}?`,
    text: `Points from ${fDateY(S.start + 'T12:00:00Z')} to ${fDateY(S.end + 'T12:00:00Z')}${S.device ? ', device ' + S.device : ''}${S.source ? ', source ' + S.source : ''}. Excluded points are left out.`, ok: 'Download' });
  if (!ok) return;
  const q = new URLSearchParams({ start: S.start, end: S.end, format: fmt, layer: 'raw' });
  if (S.device) q.set('device', S.device); if (S.source) q.set('source', S.source);
  const a = h('a', { href: API + 'export?' + q, download: '' }); document.body.append(a); a.click(); a.remove();
  flash('Export started: your browser saves the file.');
}

/* ---------- filter box (points_filter_form) ---------- */
function field(label, ctrl) { const id = 'f-' + label.toLowerCase().replace(/\W+/g, ''); ctrl.id = id; return h('div', 'dw-field', h('label', { class: 'dw-label', for: id }, label), ctrl); }
function renderFilter() {
  const fs = h('input', { class: 'dw-input', type: 'date', value: S.start, max: todayKey(), required: true });
  const fe = h('input', { class: 'dw-input', type: 'date', value: S.end, max: todayKey(), required: true });
  const dev = h('select', 'dw-select'); dev.append(h('option', { value: '' }, 'All devices'));
  for (const d of S.devices) dev.append(h('option', { value: d.slug, selected: d.slug === S.device }, `${d.slug} (${d.kind})`));
  if (S.device && !S.devices.some(d => d.slug === S.device)) dev.append(h('option', { value: S.device, selected: true }, S.device));
  const src = h('select', 'dw-select'); src.append(h('option', { value: '' }, 'All sources'));
  for (const s of [...S.sources].sort()) src.append(h('option', { value: s, selected: s === S.source }, s));
  const form = h('form', { class: 'dw-filter pt-filter', role: 'search' }, field('From', fs), field('To', fe), field('Device', dev), field('Source', src), btn('Search', { cls: 'primary', type: 'submit' }));
  form.onsubmit = e => {
    e.preventDefault(); let a = fs.value, b = fe.value; if (!validKey(a) || !validKey(b)) return; if (a > b) [a, b] = [b, a];
    Object.assign(S, { start: a, end: b, device: dev.value, source: src.value, page: 1 }); S.sel.clear();
    qset({ start: a, end: b, device: S.device || null, source: S.source || null, page: null }); load(true);
  };
  $('#filter').replaceChildren(h('section', 'sec pt-find', h('h2', null, 'Find points'), form));
}

/* ---------- table ---------- */
const fSpeed = ms => ms == null ? '–' : (ms * 3.6).toFixed(1);
const fAcc = a => a == null ? '–' : '±' + Math.round(a) + ' m';
const fAlt = a => a == null ? '–' : Math.round(a) + ' m';
const fBat = b => b == null ? '–' : Math.round(b * (b <= 1 ? 100 : 1)) + '%';
function selBar() {
  const n = S.sel.size; const pts = (S.points || []).filter(p => S.sel.has(p.id));
  const nEx = pts.filter(p => p.excluded).length, nIn = n - nEx;
  const bar = h('div', { class: 'pt-selbar', hidden: !n, role: 'region', 'aria-label': 'Selected points' },
    h('span', 'pt-selbar__n', `${fNum(n)} selected`),
    nIn ? btn(`Exclude from track${nEx ? ` (${nIn})` : ''}`, { cls: 'error sm', ic: 'eye-off', onclick: () => setExcluded(pts.filter(p => !p.excluded), true) }) : null,
    nEx ? btn(`Include again${nIn ? ` (${nEx})` : ''}`, { cls: 'sm', ic: 'eye', onclick: () => setExcluded(pts.filter(p => p.excluded), false) }) : null,
    btn('Clear', { cls: 'ghost sm', onclick: () => { S.sel.clear(); renderTable(); } }));
  return bar;
}
function renderTable() {
  const wrap = h('div');
  wrap.append(h('h2', 'pt-h', 'Points', S.points && S.total ? h('span', 'num', fNum(S.total) + ' in this range') : null));
  if (S.points == null && !S.err) { wrap.append(skeleton(10)); list.replaceChildren(wrap); return; }
  if (S.err) { wrap.append(errorBox('Points could not be loaded. ' + S.err, () => load())); list.replaceChildren(wrap); return; }
  const pages = Math.max(1, Math.ceil(S.total / S.per));
  const from = S.total ? (S.page - 1) * S.per + 1 : 0, to = Math.min(S.total, S.page * S.per);
  const perSel = h('select', { class: 'dw-select sm pt-per', 'aria-label': 'Points per page' });
  for (const n of [100, 250, 500]) perSel.append(h('option', { value: n, selected: n === S.per }, n + ' per page'));
  perSel.onchange = () => { S.per = +perSel.value; S.page = 1; qset({ per: S.per === 100 ? null : S.per, page: null }); load(); };
  const nEx = S.points.filter(p => p.excluded).length;
  wrap.append(h('p', 'aside pt-note', 'Trace never deletes points. Excluding one leaves it out of tracks, distances and places; it stays stored and you can include it again.'));
  wrap.append(h('div', 'pt-toolbar', h('span', 'dw-muted pt-info', S.total ? `Showing ${fNum(from)}–${fNum(to)} of ${fNum(S.total)} point${S.total === 1 ? '' : 's'}` : '',
    nEx ? h('span', 'dw-badge', `${nEx} excluded on this page`) : null),
    h('div', 'dw-row', perSel, exportMenu())));
  if (!S.total) {
    wrap.append(emptyBox('No points in this range', `Nothing recorded between ${fDateY(S.start + 'T12:00:00Z')} and ${fDateY(S.end + 'T12:00:00Z')}${S.device || S.source ? ' for this device and source' : ''}.`,
      btn('Show today', { onclick: () => { Object.assign(S, { start: todayKey(), end: todayKey(), device: '', source: '', page: 1 }); qset({ start: null, end: null, device: null, source: null, page: null }); renderFilter(); load(); } })));
    list.replaceChildren(wrap); drawMap(); return;
  }
  const pg = () => pager(S.page, pages, p => { S.page = p; qset({ page: p > 1 ? p : null }); load(); list.scrollIntoView({ block: 'start' }); });
  wrap.append(h('div', 'dw-pagerrow', pg()), selBar());
  const all = h('input', { type: 'checkbox', class: 'dw-check', 'aria-label': 'Select all points on this page' });
  const onPage = S.points.filter(p => S.sel.has(p.id)).length;
  all.checked = onPage && onPage === S.points.length; all.indeterminate = onPage > 0 && onPage < S.points.length;
  all.onchange = () => { for (const p of S.points) all.checked ? S.sel.add(p.id) : S.sel.delete(p.id); renderTable(); };
  const sortB = h('button', { type: 'button', class: 'sortbtn', 'aria-label': `Recorded at, ${S.order === 'asc' ? 'oldest' : 'newest'} first. Change order` }, 'Recorded at');
  sortB.insertAdjacentHTML('beforeend', icon(S.order === 'asc' ? 'chevron-up' : 'chevron-down', 'dwi dwi-sm'));
  sortB.onclick = () => { S.order = S.order === 'asc' ? 'desc' : 'asc'; S.page = 1; qset({ order: S.order === 'asc' ? 'asc' : null, page: null }); load(); };
  const thead = h('thead', null, h('tr', null, h('th', 'ck', all), h('th', { 'aria-sort': S.order === 'asc' ? 'ascending' : 'descending' }, sortB),
    h('th', null, 'Coordinates'), h('th', 'num', 'Accuracy'), h('th', 'num', 'Speed'), h('th', 'num', 'Altitude'), h('th', 'num', 'Battery'), h('th', null, 'Device'), h('th', null, 'Source')));
  const tb = h('tbody');
  S.points.forEach((p, i) => {
    const ck = h('input', { type: 'checkbox', class: 'dw-check', checked: S.sel.has(p.id), 'aria-label': 'Select point at ' + fDateTimeS(p.ts) });
    ck.addEventListener('click', e => {
      if (e.shiftKey && S.last != null) { const [a, b] = [Math.min(S.last, i), Math.max(S.last, i)]; for (let k = a; k <= b; k++) ck.checked ? S.sel.add(S.points[k].id) : S.sel.delete(S.points[k].id); }
      else ck.checked ? S.sel.add(p.id) : S.sel.delete(p.id);
      S.last = i; renderTable(); const n = list.querySelector(`tr[data-id="${p.id}"] input`); if (n) n.focus();
    });
    tb.append(h('tr', { class: (S.sel.has(p.id) ? 'is-sel ' : '') + (p.excluded ? 'is-excluded' : ''), dataset: { id: p.id } },
      h('td', { class: 'ck', 'data-col': 'select' }, ck),
      h('td', { class: 'nowrap', 'data-col': 'recorded' }, h('span', 'pt-ts', fDateTimeS(p.ts)), p.excluded ? h('span', { class: 'dw-badge pt-exb', title: 'Left out of tracks; still stored' }, h('span', { html: icon('eye-off') }), 'Excluded') : null),
      h('td', { class: 'nowrap muted dw-tabular', 'data-col': 'coordinates' }, `${p.lat.toFixed(6)}, ${p.lon.toFixed(6)}`),
      h('td', { class: 'num', 'data-col': 'acc', 'data-l': 'Accuracy' }, fAcc(p.acc)),
      h('td', { class: 'num' + (p.speed != null && p.speed < 0 ? ' pt-neg' : ''), 'data-col': 'speed', 'data-l': 'Speed' }, p.speed == null ? '–' : fSpeed(p.speed) + ' km/h'),
      h('td', { class: 'num', 'data-col': 'alt', 'data-l': 'Altitude' }, fAlt(p.alt)),
      h('td', { class: 'num', 'data-col': 'bat', 'data-l': 'Battery' }, fBat(p.battery)),
      h('td', { class: 'nowrap', 'data-col': 'device' }, p.device || '–'),
      h('td', { 'data-col': 'source' }, h('span', 'dw-badge outline', p.source || '–'))));
  });
  wrap.append(h('div', 'dw-tablewrap', h('table', 'dw-table pt-table', thead, tb)), h('div', 'dw-pagerrow', pg()));
  list.replaceChildren(wrap);
  drawMap();
}
async function setExcluded(pts, excluded) {
  if (!pts.length) return;
  const n = pts.length, s = n === 1 ? 'point' : 'points';
  const ok = await confirmDialog(excluded
    ? { title: `Exclude ${fNum(n)} ${s} from the track?`, text: `${n === 1 ? 'It stays' : 'They stay'} stored: Trace never deletes points. Tracks, distances and places for ${n === 1 ? 'its day' : 'those days'} are rebuilt without ${n === 1 ? 'it' : 'them'}, which can take a minute. You can include ${n === 1 ? 'it' : 'them'} again at any time.`, ok: `Exclude ${fNum(n)} ${s}`, danger: true }
    : { title: `Include ${fNum(n)} ${s} again?`, text: `${n === 1 ? 'It goes' : 'They go'} back into tracks, distances and places; the day is rebuilt.`, ok: `Include ${fNum(n)} ${s}` });
  if (!ok) return;
  try {
    await post('points/exclude', { ids: pts.map(p => p.id), excluded });
    for (const p of pts) p.excluded = excluded;
    S.sel.clear(); renderTable();
    flash(excluded ? `${fNum(n)} ${s} excluded. ${n === 1 ? 'It is' : 'They are'} still stored.` : `${fNum(n)} ${s} included again.`);
  } catch (e) { flash(e.message, 'error'); }
}

/* ---------- map ---------- */
const mm = new MiniMap($('#map'), { zoom: 12 });
mm.define('pts', recipes.points('pts'));
let fitNext = true;
function drawMap() {
  const ps = S.points || [];
  const inc = [...ps].filter(p => !p.excluded).sort((a, b) => Date.parse(a.ts) - Date.parse(b.ts));
  const fs = [];
  if (inc.length > 1) fs.push({ type: 'Feature', geometry: { type: 'LineString', coordinates: inc.map(p => [p.lon, p.lat]) }, properties: {} });
  for (const p of ps) fs.push(pointF(p.lon, p.lat, { id: p.id, excluded: !!p.excluded, sel: S.sel.has(p.id) }));
  mm.set('pts', { type: 'FeatureCollection', features: fs });
  const nSel = ps.filter(p => S.sel.has(p.id)).length;
  $('#legend').textContent = ps.length ? `${fNum(ps.length)} points on this page${nSel ? ` · ${nSel} selected (red)` : ''}${ps.some(p => p.excluded) ? ' · excluded in grey' : ''}. Click a point to select it.` : '';
  if (fitNext && ps.length && mm.ready) {
    fitNext = false;
    const c = ps.map(p => [p.lon, p.lat]).sort((a, b) => a[0] - b[0]); const k = Math.floor(c.length * .02);   // ignore the 2 % outliers each side
    mm.fit(c.slice(k, c.length - k || undefined).length ? c.slice(k, c.length - k || undefined) : c, { maxZoom: 16, padding: 30 });
  }
}
mm.on('click', 'pts', e => {
  const f = e.features && e.features[0]; if (!f) return; const id = f.properties.id;
  S.sel.has(id) ? S.sel.delete(id) : S.sel.add(id); renderTable();
  const r = list.querySelector(`tr[data-id="${id}"]`); if (r) r.scrollIntoView({ block: 'center', behavior: 'smooth' });
});
mm.on('mouseenter', 'pts', () => mm.cursor('pointer'));
mm.on('mouseleave', 'pts', () => mm.cursor(''));
mm.whenReady().then(() => { fitNext = true; drawMap(); });

/* ---------- load ---------- */
let token = 0;
async function load(refit = false) {
  const t = ++token; S.points = null; S.err = null; renderTable();
  try {
    const d = await get('points', { start: S.start, end: S.end, device: S.device, source: S.source, limit: S.per, offset: (S.page - 1) * S.per, order: S.order });
    if (t !== token) return;
    S.total = d.total || 0; S.points = d.points || [];
    const before = S.sources.size; for (const p of S.points) if (p.source) S.sources.add(p.source);
    if (S.sources.size !== before) renderFilter();
    if (S.total && S.page > Math.ceil(S.total / S.per)) { S.page = 1; return load(); }
  } catch (e) { if (t !== token) return; S.err = e.message; S.points = null; }
  if (refit || S.page === 1) fitNext = true;
  renderTable();
}
document.addEventListener('keydown', e => {
  if (e.key === 'Escape' && S.sel.size && !document.querySelector('dialog[open]')) { S.sel.clear(); renderTable(); }
});
$('#head').replaceChildren(pageHeader('Points', [], 'Every location fix Trace has stored, in local time.'));
renderFilter();
get('devices').then(d => { S.devices = d.devices || []; renderFilter(); }).catch(() => {});
load(true);
window.__points = S;
