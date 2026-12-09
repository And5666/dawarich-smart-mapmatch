/* Trace: Import / export. Own code following the layout of Dawarich 1.23.0 (AGPL-3.0-or-later)
   views/imports/index + _table_row (name with source icon, size, points with "already imported", status badge, created, actions),
   views/imports/_form (drop zone on the left, "where do I get my data" on the right) and views/exports/index + _table_row.
   Trace differences: uploads go one file at a time to POST /api/imports (multipart `file`, header X-Trace: 1, <= 50 MB) with a
   progress bar; the same file twice is caught before upload (sha256 against the imports list) and refused by the server (duplicate);
   exports are direct downloads from GET /api/export (no stored export jobs), the recent ones are remembered in this browser. */
import { mountNav } from '/shell/nav.js';
import { TZ } from '/shell/config.js';
import { h, $, icon, get, pageHeader, btn, emptyBox, errorBox, skeleton, flash, confirmDialog, qget, qset,
  fDateTime, fDateY, fNum, fBytes, todayKey, shiftDay, validKey, API } from '/data/kit/kit.js';

mountNav('data');
const MAX = 50 * 1024 * 1024;
const EXT = /\.(gpx|geojson|json|csv)$/i;
const KIND = { gpx: ['GPX', 'route', 'k-gpx'], geojson: ['GeoJSON', 'earth', 'k-geo'], 'google-records': ['Google Takeout · Records', 'google', 'k-goo'],
  'google-semantic': ['Google Takeout · Semantic Location History', 'google', 'k-goo'], csv: ['CSV', 'table', 'k-csv'] };
const S = { tab: qget('tab') === 'export' ? 'export' : 'imports', imports: null, err: null, uploads: [] };
const store = { get(k) { try { return JSON.parse(localStorage.getItem(k) || 'null'); } catch { return null; } }, set(k, v) { try { localStorage.setItem(k, JSON.stringify(v)); } catch {} } };

function renderHead() {
  $('#head').replaceChildren(pageHeader('Import and export', [], 'Bring in history from other apps and files, or take your data out.'));
}
/* One page, three jobs in order: what can come in, what has come in, what can go out.
   The old ?tab=export link still works: it opens the page at the export section. */
function render() {
  const body = $('#body');
  body.replaceChildren(uploadCard(), importedSection(), exportSection());
  drawQueue(); drawRecent();
  if (qget('tab') === 'export') { const sec = $('#export'); if (sec) requestAnimationFrame(() => sec.scrollIntoView({ block: 'start' })); }
}

/* ================= Imports ================= */
function uploadCard() {
  const input = h('input', { type: 'file', multiple: true, accept: '.gpx,.geojson,.json,.csv', class: 'dt-file', 'aria-label': 'Choose files to import', 'data-testid': 'import-file-input' });
  const zone = h('label', 'dt-drop', h('span', { class: 'dt-drop__ic', html: icon('file-up') }), h('span', 'dt-drop__t', 'Drop files here or click to choose'),
    h('span', 'dt-drop__s', 'GPX, GeoJSON, Google Takeout JSON or CSV, up to 50 MB each. Each file becomes its own import.'), input);
  ['dragenter', 'dragover'].forEach(ev => zone.addEventListener(ev, e => { e.preventDefault(); zone.classList.add('is-over'); }));
  ['dragleave', 'drop'].forEach(ev => zone.addEventListener(ev, () => zone.classList.remove('is-over')));
  zone.addEventListener('drop', e => { e.preventDefault(); queue([...e.dataTransfer.files]); });
  input.onchange = () => { queue([...input.files]); input.value = ''; };
  const formats = h('aside', 'dt-formats', h('h3', 'dt-formats__h', 'Where do I get my data?'),
    h('ul', 'dt-formats__list', ...[
      ['Google Takeout', 'Records.json (all raw locations) or the monthly Semantic Location History files. takeout.google.com → Location History.'],
      ['Google Maps on a phone', 'Timeline export from the Maps app (Settings → Location → Export Timeline data), a .json file.'],
      ['GPX', 'Track files from Garmin Connect, Strava, Komoot or any GPS app.'],
      ['GeoJSON', 'A FeatureCollection of points or lines, e.g. from Dawarich or OwnTracks exports.'],
      ['CSV', 'One fix per row with time, latitude and longitude columns (accuracy, speed, altitude optional).'],
    ].map(([t, d]) => h('li', null, h('span', { class: 'dt-ok', html: icon('circle-check') }), h('span', null, h('b', null, t), h('span', 'dt-formats__d', d))))),
    h('p', 'dt-formats__foot', 'Imported fixes are added as device "import". Nothing already stored is changed; fixes Trace already has are counted, not added twice.'));
  return h('section', 'sec', h('h2', null, 'What you can import'),
    h('div', 'dt-upload', h('div', 'dt-upload__main', zone, h('div', { class: 'dt-queue', id: 'queue', 'aria-live': 'polite' })), formats));
}
async function sha256(file) {
  if (!crypto.subtle || file.size > MAX) return null;
  try { const b = await crypto.subtle.digest('SHA-256', await file.arrayBuffer()); return [...new Uint8Array(b)].map(x => x.toString(16).padStart(2, '0')).join(''); } catch { return null; }
}
function queue(files) {
  for (const f of files) {
    const u = { file: f, name: f.name, size: f.size, state: 'waiting', pct: 0, msg: '', rec: null, dup: null };
    if (!EXT.test(f.name)) { u.state = 'error'; u.msg = 'Not a file Trace can read. Use .gpx, .geojson, .json (Google Takeout) or .csv.'; }
    else if (f.size > MAX) { u.state = 'error'; u.msg = `Too big: ${fBytes(f.size)}. The limit is 50 MB; split the file or zip-free export a shorter range.`; }
    else if (!f.size) { u.state = 'error'; u.msg = 'The file is empty.'; }
    S.uploads.unshift(u);
  }
  drawQueue(); pump();
}
let busy = false;
async function pump() {
  if (busy) return; const u = S.uploads.slice().reverse().find(x => x.state === 'waiting'); if (!u) return;
  busy = true;
  u.state = 'hashing'; drawQueue();
  const sum = await sha256(u.file);
  const prev = sum && (S.imports || []).find(i => i.sha256 === sum);
  if (prev) { u.state = 'duplicate'; u.dup = prev; drawQueue(); busy = false; return pump(); }
  await send(u);
  busy = false; pump();
}
function send(u, force) {
  return new Promise(res => {
    u.state = 'uploading'; u.pct = 0; drawQueue();
    const fd = new FormData(); fd.append('file', u.file, u.name);
    const x = new XMLHttpRequest();
    x.open('POST', API + 'imports'); x.setRequestHeader('X-Trace', '1'); x.setRequestHeader('Accept', 'application/json');
    x.upload.onprogress = e => { if (e.lengthComputable) { u.pct = e.loaded / e.total; drawQueue(); } };
    x.upload.onload = () => { u.state = 'reading'; drawQueue(); };
    x.onload = () => {
      let b = null; try { b = JSON.parse(x.responseText); } catch {}
      if (x.status === 409 || (b && b.error === 'duplicate')) { u.state = 'duplicate'; u.dup = (b && b.import) || null; }
      else if (x.status >= 200 && x.status < 300) { u.rec = (b && b.import) || null; u.state = u.rec && u.rec.status === 'failed' ? 'error' : 'done'; u.msg = u.rec && u.rec.error || ''; loadImports(); }
      else { u.state = 'error'; u.msg = (b && (b.message || b.error)) || (x.status === 404 ? 'Uploads are not on the server yet.' : x.status === 413 ? 'Too big for the server (50 MB).' : 'The server answered ' + x.status + '.'); }
      drawQueue(); res();
    };
    x.onerror = () => { u.state = 'error'; u.msg = 'Upload failed: Trace could not be reached.'; drawQueue(); res(); };
    x.send(fd);
  });
}
function drawQueue() {
  const q = $('#queue'); if (!q) return;
  q.replaceChildren(...S.uploads.map(u => {
    const head = h('div', 'dt-q__head', h('span', { class: 'dt-q__ic', html: icon('file') }), h('span', 'dt-q__name', u.name), h('span', 'dt-q__size dw-muted', fBytes(u.size)));
    const row = h('div', 'dt-q dt-q--' + u.state, head);
    if (u.state === 'waiting') row.append(h('p', 'dt-q__msg dw-muted', 'Waiting…'));
    if (u.state === 'hashing') row.append(h('p', 'dt-q__msg dw-muted', 'Checking whether this file was imported before…'));
    if (u.state === 'uploading') {
      row.append(h('div', { class: 'dw-progress', role: 'progressbar', 'aria-valuemin': 0, 'aria-valuemax': 100, 'aria-valuenow': Math.round(u.pct * 100), 'aria-label': 'Upload of ' + u.name }, h('i', { style: `width:${(u.pct * 100).toFixed(1)}%` })),
        h('p', 'dt-q__msg dw-muted dw-tabular', `Uploading… ${Math.round(u.pct * 100)}% of ${fBytes(u.size)}`));
    }
    if (u.state === 'reading') row.append(h('div', { class: 'dw-progress indet', role: 'progressbar', 'aria-label': 'Reading ' + u.name }, h('i')), h('p', 'dt-q__msg dw-muted', 'Uploaded. Reading the fixes…'));
    if (u.state === 'done') {
      const r = u.rec || {}; const old = Math.max(0, (r.fixes || 0) - (r.new || 0));
      row.append(h('p', 'dt-q__msg', h('span', { class: 'dt-ok', html: icon('circle-check') }),
        r.status === 'processing' ? `Uploaded. ${fNum(r.fixes)} fixes found; Trace is adding them now.` : `Imported: ${fNum(r.new)} new fixes${old ? `, ${fNum(old)} already stored` : ''}.`,
        r.first ? h('span', 'dw-muted', ` ${fDateY(r.first)} → ${fDateY(r.last)}`) : null));
    }
    if (u.state === 'duplicate') {
      const d = u.dup;
      row.append(h('div', 'dw-alert dw-alert--warn dt-q__alert', h('span', { html: icon('alert') }),
        h('span', null, h('b', null, 'Already imported. '), d ? `This exact file was imported on ${fDateTime(d.created_at)} as "${d.filename}" (${fNum(d.fixes)} fixes). Nothing was added.` : 'The server already has this exact file. Nothing was added.')));
    }
    if (u.state === 'error') row.append(h('div', 'dw-alert dw-alert--error dt-q__alert', h('span', { html: icon('alert') }), h('span', null, u.msg || 'Import failed.')));
    if (['done', 'duplicate', 'error'].includes(u.state)) {
      const x = h('button', { type: 'button', class: 'dt-q__x', 'aria-label': 'Hide this message', html: icon('x') });
      x.onclick = () => { S.uploads = S.uploads.filter(y => y !== u); drawQueue(); };
      head.append(x);
    }
    return row;
  }));
}
function statusBadge(i) {
  if (i.status === 'done' || i.status === 'completed') return h('span', 'dw-badge ok', 'Completed');
  if (i.status === 'processing' || i.status === 'pending') return h('span', 'dw-badge info', h('span', { html: icon('loader', 'dwi spin') }), 'Processing');
  if (i.status === 'failed') return h('span', 'dw-badge bad', 'Failed');
  if (i.status === 'duplicate') return h('span', 'dw-badge warn', 'Duplicate');
  return h('span', 'dw-badge', i.status || '–');
}
function importsTable() {
  if (S.imports == null && !S.err) return skeleton(4);
  if (S.err) return errorBox('Imports could not be loaded. ' + S.err, loadImports);
  if (!S.imports.length) return emptyBox('No imports yet', 'Import your location history from Google Takeout, GPX files, GeoJSON or CSV. Use the box above.');
  const tb = h('tbody');
  for (const i of S.imports) {
    const k = KIND[i.kind] || [i.kind || 'File', 'file', 'k-csv'];
    const old = Math.max(0, (i.fixes || 0) - (i.new || 0));
    const range = i.first ? `${fDateY(i.first)} → ${fDateY(i.last)}` : '—';
    const d0 = i.first ? new Date(i.first).toLocaleDateString('en-CA', { timeZone: TZ }) : null, d1 = i.last ? new Date(i.last).toLocaleDateString('en-CA', { timeZone: TZ }) : null;
    const acts = h('div', 'dt-acts');
    if (i.status !== 'failed' && d0) {
      acts.append(h('a', { class: 'icon-btn', href: `/?start=${d0}&end=${d1}&view=custom`, title: 'View on map', 'aria-label': 'View on map', html: icon('map') }),
        h('a', { class: 'icon-btn', href: `/points/?start=${d0}&end=${d0 === d1 ? d1 : shiftDay(d0, 6) < d1 ? shiftDay(d0, 6) : d1}&device=import`, title: 'View points', 'aria-label': 'View points', html: icon('grid-3x3') }));
    }
    tb.append(h('tr', { dataset: { id: i.id } },
      h('td', null, h('div', 'dt-name', h('span', { class: 'dt-kind ' + k[2], html: icon(k[1]) }), h('div', 'dt-name__t', h('div', 'dt-name__f', i.filename), h('div', 'dt-name__k', k[0])))),
      h('td', 'nowrap dt-size', i.bytes != null ? fBytes(i.bytes) : '—'),
      h('td', { class: 'num', 'data-l': 'New fixes' }, h('div', 'dt-fix', fNum(i.status === 'failed' ? 0 : i.new)), old && i.status !== 'failed' ? h('div', { class: 'dt-dupl', title: 'Fixes at times and places Trace already had' }, `${fNum(old)} already stored`) : null),
      h('td', { class: 'nowrap dt-range', 'data-l': 'Covers' }, range),
      h('td', null, h('div', 'dt-status', statusBadge(i), i.error ? h('div', 'dt-err', i.error) : null)),
      h('td', 'nowrap muted dt-created', fDateTime(i.created_at)),
      h('td', 'dt-actcell', acts)));
  }
  return h('table', 'dw-table dt-table',
    h('thead', null, h('tr', null, h('th', null, 'Name'), h('th', 'dt-size', 'File size'), h('th', 'num', 'New fixes'), h('th', 'dt-range', 'Covers'), h('th', null, 'Status'), h('th', 'dt-created', 'Created'), h('th', 'dt-actcell', h('span', 'sr', 'Actions')))), tb);
}
function importedSection() {
  return h('section', 'sec', h('h2', null, 'What you have imported'), h('div', { id: 'imptable' }, importsTable()));
}
let poll = 0;
async function loadImports() {
  try { const d = await get('imports'); S.imports = d.imports || []; S.err = null; }
  catch (e) { S.err = e.message; }
  const t = $('#imptable'); if (t) t.replaceChildren(importsTable());
  // keep the upload messages in step with the server (processing -> done / failed)
  let changed = false;
  for (const u of S.uploads) { if (!u.rec) continue; const r = (S.imports || []).find(i => i.id === u.rec.id); if (r && r.status !== u.rec.status) { u.rec = r; if (r.status === 'failed') { u.state = 'error'; u.msg = r.error || 'Import failed.'; } changed = true; } }
  if (changed) drawQueue();
  clearTimeout(poll);
  if ((S.imports || []).some(i => i.status === 'processing' || i.status === 'pending')) poll = setTimeout(loadImports, 2000);
}

/* ================= Export ================= */
function choiceRow(name, v, checked, title, desc, ic) {
  const r = h('label', 'dt-choice', h('input', { type: 'radio', name, value: v, checked, class: 'dw-check' }),
    ic ? h('span', { class: 'dt-choice__ic', html: icon(ic) }) : null,
    h('span', 'dt-choice__t', h('b', null, title), h('span', 'dt-choice__d', desc)));
  return r;
}
function exportSection() {
  const last = store.get('trace.export.form') || {};
  const fs = h('input', { class: 'dw-input', type: 'date', id: 'ex-start', value: validKey(last.start) ? last.start : shiftDay(todayKey(), -29), max: todayKey(), required: true });
  const fe = h('input', { class: 'dw-input', type: 'date', id: 'ex-end', value: validKey(last.end) ? last.end : todayKey(), max: todayKey(), required: true });
  const fmt = h('div', 'dt-choices', { role: 'radiogroup', 'aria-label': 'Format' },
    choiceRow('fmt', 'gpx', (last.format || 'gpx') === 'gpx', 'GPX', 'For Strava, Komoot, Garmin and most map apps.', 'route'),
    choiceRow('fmt', 'geojson', last.format === 'geojson', 'GeoJSON', 'For QGIS, Dawarich, geojson.io and code.', 'earth'),
    choiceRow('fmt', 'csv', last.format === 'csv', 'CSV', 'For spreadsheets: one fix per row.', 'table'));
  const layer = h('div', 'dt-choices', { role: 'radiogroup', 'aria-label': 'What to export' },
    choiceRow('layer', 'raw', (last.layer || 'raw') === 'raw', 'Raw fixes', 'Every point as recorded, excluded points left out.'),
    choiceRow('layer', 'track', last.layer === 'track', 'Cleaned track', 'The lines Trace draws: snapped to roads and paths where it could.'));
  const msg = h('p', { class: 'aside dt-exmsg', 'aria-live': 'polite' });
  const presets = h('div', 'dt-presets', ...[['Last 7 days', 6], ['Last 30 days', 29], ['This year', null], ['Last 400 days', 399]].map(([l, n]) =>
    btn(l, { cls: 'sm', onclick: () => { fe.value = todayKey(); fs.value = n == null ? todayKey().slice(0, 4) + '-01-01' : shiftDay(todayKey(), -n); check(); } })));
  const go = btn('Download export', { cls: 'primary', ic: 'download', type: 'submit' });
  const check = () => {
    const a = fs.value, b = fe.value; if (!validKey(a) || !validKey(b)) { go.disabled = true; return false; }
    const days = Math.round((Date.parse(b) - Date.parse(a)) / 864e5) + 1;
    if (days < 1) { msg.textContent = 'The first day must be before the last day.'; msg.className = 'aside dt-exmsg is-bad'; go.disabled = true; return false; }
    if (days > 400) { msg.textContent = `${days} days: one export can hold at most 400 days. Split it into two.`; msg.className = 'aside dt-exmsg is-bad'; go.disabled = true; return false; }
    msg.textContent = `${days} day${days === 1 ? '' : 's'}, ${fDateY(a + 'T12:00:00Z')} to ${fDateY(b + 'T12:00:00Z')} (local days).`; msg.className = 'aside dt-exmsg'; go.disabled = false; return true;
  };
  fs.oninput = check; fe.oninput = check;
  const form = h('form', 'dt-export',
    h('div', 'dt-exrow', h('div', 'dw-field', h('label', { class: 'dw-label', for: 'ex-start' }, 'From'), fs), h('div', 'dw-field', h('label', { class: 'dw-label', for: 'ex-end' }, 'To'), fe)),
    presets, msg,
    h('fieldset', 'dt-fs', h('legend', 'dw-label', 'Format'), fmt),
    h('fieldset', 'dt-fs', h('legend', 'dw-label', 'What to export'), layer),
    h('div', 'dt-exgo', go));
  form.onsubmit = e => {
    e.preventDefault(); if (!check()) return;
    const f = form.querySelector('input[name=fmt]:checked').value, l = form.querySelector('input[name=layer]:checked').value;
    const q = new URLSearchParams({ start: fs.value, end: fe.value, format: f, layer: l });
    const url = API + 'export?' + q;
    const a = h('a', { href: url, download: '' }); document.body.append(a); a.click(); a.remove();
    const rec = { name: `trace-${fs.value}-to-${fe.value}-${l}.${f}`, format: f, layer: l, start: fs.value, end: fe.value, url, at: new Date().toISOString() };
    store.set('trace.export.form', { start: fs.value, end: fe.value, format: f, layer: l });
    store.set('trace.export.recent', [rec, ...(store.get('trace.export.recent') || [])].slice(0, 10));
    flash('Export started: your browser saves the file.');
    drawRecent();
  };
  check();
  return h('section', 'sec', { id: 'export' }, h('h2', null, 'What you can export'), form,
    h('div', 'dt-recent', h('h3', 'dt-sub', 'Recent exports'), h('div', { id: 'recent' })));
}
function drawRecent() {
  const r = store.get('trace.export.recent') || [], box = $('#recent'); if (!box) return;
  if (!r.length) { box.replaceChildren(h('p', 'empty', 'Exports made in this browser are listed here so you can fetch one again.')); return; }
  const tb = h('tbody');
  for (const x of r) {
    const ic = { gpx: 'route', geojson: 'earth', csv: 'table' }[x.format] || 'file';
    const a = h('a', { class: 'icon-btn', href: x.url, download: '', title: 'Download again', 'aria-label': 'Download ' + x.name + ' again', html: icon('arrow-big-down') });
    tb.append(h('tr', null, h('td', null, h('div', 'dt-name', h('span', { class: 'dt-kind', html: icon(ic) }), h('div', 'dt-name__t', h('div', 'dt-name__f', x.name),
      h('div', 'dt-name__k', `${x.format.toUpperCase()} · ${x.layer === 'track' ? 'Cleaned track' : 'Raw fixes'}`)))), h('td', 'nowrap muted dt-created', fDateTime(x.at)), h('td', 'dt-actcell', a)));
  }
  box.replaceChildren(h('table', 'dw-table dt-table', h('thead', null, h('tr', null, h('th', null, 'Name'), h('th', 'dt-created', 'Created'), h('th', 'dt-actcell', h('span', 'sr', 'Actions')))), tb),
    h('p', 'aside', 'Kept in this browser only. Each download is made fresh from your data.'));
}

renderHead(); render(); loadImports();
window.__data = S;
