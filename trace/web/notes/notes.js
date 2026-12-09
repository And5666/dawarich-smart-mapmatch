/* Trace: Notes. Own code following Dawarich 1.23.0 (AGPL-3.0-or-later) views/notes/_page + _form
   (map on one side, the note on the other; a new note's spot is picked on the map; fields: note text + "When"; Delete / Cancel / Save)
   and the amber note markers of maps_maplibre/layers/notes_layer.js. Trace adds a title, a list by day, and deleting = hidden:
   the note stays in the history (append-only note_rev rows) and can be brought back from the flash message.
   Data: GET /api/notes?start&end; POST notes {noted_at, title, body, lat?, lon?}, notes/{id} {title?, body?, noted_at?, lat?, lon?, deleted?}. */
import { mountNav } from '/shell/nav.js';
import { h, $, icon, get, post, pageHeader, btn, emptyBox, errorBox, skeleton, flash, confirmDialog, qget, qset, debounce,
  fTime, fLong, fDateY, dayKey, todayKey, shiftDay, validKey, localToMs, msToLocalInput } from '/data/kit/kit.js';
import { MiniMap, recipes, pointF } from '/data/kit/minimap.js';

mountNav('notes');
const S = { start: validKey(qget('start')) ? qget('start') : shiftDay(todayKey(), -364), end: validKey(qget('end')) ? qget('end') : todayKey(),
  q: '', notes: null, err: null, edit: null, sel: null };
const side = $('#side');

/* ---------- list ---------- */
async function load() {
  S.notes = null; S.err = null; render();
  try { const d = await get('notes', { start: S.start, end: S.end }); S.notes = (d.notes || []).sort((a, b) => Date.parse(b.noted_at) - Date.parse(a.noted_at)); }
  catch (e) { S.err = e.message; }
  if (!S.edit) render(); drawMap(true);
  const want = qget('note'); if (want && S.notes) { const n = S.notes.find(x => x.id === want); if (n) openEditor(n, false); }
  else if (qget('new') != null) openEditor(null, false);
}
function field(label, ctrl, cls = '') { const id = 'nf-' + label.toLowerCase().replace(/\W+/g, ''); ctrl.id = id; return h('div', 'dw-field ' + cls, h('label', { class: 'dw-label', for: id }, label), ctrl); }
function shown() {
  const q = S.q.toLowerCase();
  return (S.notes || []).filter(n => !q || (n.title || '').toLowerCase().includes(q) || (n.body || '').toLowerCase().includes(q));
}
function renderList() {
  const fs = h('input', { class: 'dw-input', type: 'date', value: S.start, max: todayKey() });
  const fe = h('input', { class: 'dw-input', type: 'date', value: S.end, max: todayKey() });
  const fq = h('input', { class: 'dw-input', type: 'search', value: S.q, placeholder: 'Words in a note', autocomplete: 'off' });
  const apply = () => { if (!validKey(fs.value) || !validKey(fe.value)) return; let a = fs.value, b = fe.value; if (a > b) [a, b] = [b, a]; S.start = a; S.end = b; qset({ start: a, end: b }); load(); };
  fs.onchange = apply; fe.onchange = apply;
  fq.addEventListener('input', debounce(() => { S.q = fq.value.trim(); renderList(); drawMap(); const n = side.querySelector('input[type=search]'); n.focus(); n.setSelectionRange(n.value.length, n.value.length); }, 150));
  const wrap = h('div', 'nt-list', h('section', 'sec nt-find', h('h2', null, 'Find notes'),
    h('form', { class: 'dw-filter', role: 'search', onsubmit: e => e.preventDefault() }, field('Search', fq, 'grow'), field('From', fs), field('To', fe))));
  if (!S.notes && !S.err) { wrap.append(skeleton(5)); side.replaceChildren(wrap); return; }
  if (S.err) { wrap.append(errorBox('Notes could not be loaded. ' + S.err, load)); side.replaceChildren(wrap); return; }
  const l = shown();
  if (!l.length) {
    wrap.append(h('section', 'sec', h('h2', null, 'Notes'), S.notes.length ? emptyBox('No notes match', 'Try other words or dates.') :
      emptyBox('No notes yet', 'Write down what happened on a day or at a place: a ride, a meal, who you met. Notes show on the map too.',
        btn('New note', { cls: 'primary', ic: 'plus', onclick: () => openEditor(null) }))));
    side.replaceChildren(wrap); return;
  }
  wrap.append(h('section', 'sec', h('h2', null, 'Notes', h('span', 'num', `${l.length} note${l.length === 1 ? '' : 's'} · ${fDateY(S.start + 'T12:00:00Z')} – ${fDateY(S.end + 'T12:00:00Z')}`)),
    ...(() => { const out = []; const byDay = new Map();
      for (const n of l) { const k = dayKey(Date.parse(n.noted_at)); if (!byDay.has(k)) byDay.set(k, []); byDay.get(k).push(n); }
      for (const [k, ns] of byDay) {
        const ul = h('ul', 'nt-day__list');
        for (const n of ns) {
          const a = h('a', { href: '?note=' + encodeURIComponent(n.id), class: 'nt-item' + (S.sel === n.id ? ' is-sel' : '') },
            h('time', { class: 'nt-item__time dw-tabular', datetime: n.noted_at }, fTime(n.noted_at)),
            h('span', 'nt-item__main', h('span', 'nt-item__title', n.title || firstLine(n.body) || 'Untitled note'), n.body && n.title ? h('span', 'nt-item__body', n.body) : null),
            n.lat != null ? h('span', { class: 'nt-item__pin', title: 'Has a spot on the map', html: icon('map-pin') }) : h('span'));
          a.onclick = e => { if (e.ctrlKey || e.metaKey) return; e.preventDefault(); openEditor(n); };
          a.onmouseenter = () => { S.sel = n.id; drawMap(); }; a.onmouseleave = () => { S.sel = null; drawMap(); };
          ul.append(h('li', null, a));
        }
        out.push(h('section', 'nt-day', h('h3', 'nt-day__h', fLong(k + 'T12:00:00Z')), ul));
      }
      return out; })()));
  side.replaceChildren(wrap);
}
const firstLine = s => (s || '').split('\n')[0].slice(0, 80);

/* ---------- editor (notes/_page + _form) ---------- */
let draftSpot = null;
function openEditor(n, push = true) {
  S.edit = n ? { ...n } : { id: null, noted_at: new Date(qget('date') && validKey(qget('date')) ? localToMs(qget('date') + 'T12:00') : Date.now()).toISOString(), title: '', body: '', lat: null, lon: null };
  draftSpot = S.edit.lat != null ? [S.edit.lon, S.edit.lat] : null;
  S.sel = n ? n.id : null;
  if (push) qset({ note: n ? n.id : null, new: n ? null : '' }, false);
  renderEditor(); drawMap();
  if (draftSpot && mm.map) mm.map.easeTo({ center: draftSpot, zoom: Math.max(mm.map.getZoom(), 14), duration: 400 });
  if (matchMedia('(max-width: 1000px)').matches) side.scrollIntoView({ block: 'start' });
}
function closeEditor() { S.edit = null; draftSpot = null; S.sel = null; qset({ note: null, new: null, date: null }); render(); drawMap(); }
function renderEditor() {
  const e = S.edit, isNew = !e.id;
  const title = h('input', { class: 'dw-input', type: 'text', maxlength: 200, value: e.title || '', placeholder: 'e.g. Ride to Clevedon', autocomplete: 'off' });
  const body = h('textarea', { class: 'dw-textarea', rows: 6, maxlength: 10000, placeholder: 'What happened here?' }, e.body || '');
  const when = h('input', { class: 'dw-input', type: 'datetime-local', required: true, value: msToLocalInput(Date.parse(e.noted_at)), max: '9999-12-31T23:59' });
  const spot = h('p', 'nt-spot dw-tabular');
  const drawSpot = () => {
    spot.replaceChildren(h('span', { html: icon('map-pin') }), h('span', null, draftSpot ? `${draftSpot[1].toFixed(5)}, ${draftSpot[0].toFixed(5)}` : 'No spot. Click the map to pin this note to a place.'));
    if (draftSpot) spot.append(btn('Remove spot', { cls: 'ghost xs', onclick: () => { draftSpot = null; drawSpot(); drawMap(); } }));
  };
  drawSpot(); renderEditor.drawSpot = drawSpot;
  const save = btn('Save', { cls: 'primary', type: 'submit' });
  const del = !isNew ? btn('Delete', { cls: 'ghost text-error nt-del', onclick: () => remove(e) }) : null;
  const form = h('form', { class: 'nt-form', 'data-testid': 'note-form' },
    h('div', 'dw-field', h('label', { class: 'dw-label', for: 'nt-title' }, 'Title'), Object.assign(title, { id: 'nt-title' })),
    h('div', 'dw-field', h('label', { class: 'dw-label', for: 'nt-body' }, 'Note'), Object.assign(body, { id: 'nt-body' })),
    h('div', 'dw-field', h('label', { class: 'dw-label', for: 'nt-when' }, 'When (local time)'), Object.assign(when, { id: 'nt-when' })),
    h('div', 'dw-field', h('span', 'dw-label', 'Place (optional)'), spot),
    h('div', 'nt-actions', del, h('span', 'dw-spacer'), btn('Cancel', { cls: 'ghost', onclick: closeEditor }), save));
  form.onsubmit = async ev => {
    ev.preventDefault();
    const ms = localToMs(when.value);
    if (!title.value.trim() && !body.value.trim()) { flash('Write a title or some text first.', 'error'); title.focus(); return; }
    if (isNaN(ms)) { when.focus(); return; }
    const data = { noted_at: new Date(ms).toISOString(), title: title.value.trim(), body: body.value.trim(), lat: draftSpot ? draftSpot[1] : null, lon: draftSpot ? draftSpot[0] : null };
    save.disabled = true;
    try {
      const r = isNew ? await post('notes', data) : await post('notes/' + encodeURIComponent(e.id), data);
      const saved = (r && r.note) || { ...e, ...data };
      S.notes = [saved, ...(S.notes || []).filter(x => x.id !== saved.id)].sort((a, b) => Date.parse(b.noted_at) - Date.parse(a.noted_at));
      if (dayKey(ms) < S.start) { S.start = dayKey(ms); qset({ start: S.start }); }
      flash(isNew ? 'Note saved.' : 'Note updated.');
      closeEditor(); S.sel = saved.id; render(); drawMap();
      const n = side.querySelector(`a[href="?note=${CSS.escape(saved.id)}"]`); if (n) { n.scrollIntoView({ block: 'nearest' }); n.focus(); }
    } catch (err) { save.disabled = false; flash(err.message, 'error'); }
  };
  const tb = h('div', 'place-panel__toolbar nt-tb', btn('Back', { cls: 'ghost sm', ic: 'arrow-left', onclick: closeEditor }), h('span', 'dw-muted nt-tbhint', isNew ? 'New note' : 'Written ' + fDateY(e.created_at || e.noted_at)));
  side.replaceChildren(h('aside', { class: 'nt-editor', 'aria-label': isNew ? 'New note' : 'Edit note' }, tb, h('section', 'sec nt-formsec', h('h2', 'nt-h', isNew ? 'New note' : 'Edit note'), form)));
  setTimeout(() => (isNew ? title : body).focus(), 0);
}
async function remove(n) {
  if (!(await confirmDialog({ title: 'Delete this note?', text: 'It disappears from Trace. Nothing is erased: the note stays in the history and you can bring it back.', ok: 'Delete note', danger: true }))) return;
  try {
    await post('notes/' + encodeURIComponent(n.id), { deleted: true });
    S.notes = (S.notes || []).filter(x => x.id !== n.id); closeEditor();
    flash('Note deleted.', 'notice', 7000, { label: 'Undo', fn: async () => {
      try { await post('notes/' + encodeURIComponent(n.id), { deleted: false }); S.notes = [n, ...S.notes].sort((a, b) => Date.parse(b.noted_at) - Date.parse(a.noted_at)); render(); drawMap(); flash('Note restored.'); }
      catch (e) { flash(e.message, 'error'); } } });
  } catch (e) { flash(e.message, 'error'); }
}

/* ---------- map ---------- */
const mm = new MiniMap($('#map'), { zoom: 11.5 });
mm.define('nt', recipes.notes('nt'));
function drawMap(fit) {
  let fs;
  if (S.edit) fs = draftSpot ? [pointF(draftSpot[0], draftSpot[1], { id: S.edit.id || 'new', sel: true })] : [];
  else fs = shown().filter(n => n.lat != null && n.lon != null).map(n => pointF(n.lon, n.lat, { id: n.id, sel: n.id === S.sel }));
  mm.set('nt', { type: 'FeatureCollection', features: fs });
  if (fit && !S.edit && fs.length) {
    // where most notes are (around their median), not one far away from a holiday
    const med = k => { const v = fs.map(f => f.geometry.coordinates[k]).sort((a, b) => a - b); return v[Math.floor(v.length / 2)]; };
    const mx = med(0), my = med(1);
    const near = fs.filter(f => Math.abs(f.geometry.coordinates[0] - mx) < 1.5 && Math.abs(f.geometry.coordinates[1] - my) < 1);
    mm.fit((near.length ? near : fs).map(f => f.geometry.coordinates), { maxZoom: 14, padding: 60 });
  }
  hint();
}
let hintEl = null;
function hint() {
  hintEl && hintEl.remove(); hintEl = null;
  if (S.edit && !draftSpot) { hintEl = h('div', { class: 'dw-maphint', role: 'status' }, h('span', null, 'Click the map to pin this note')); $('#map').append(hintEl); }
}
mm.whenReady().then(() => {
  mm.map.on('click', e => {
    if (S.edit) { draftSpot = [e.lngLat.lng, e.lngLat.lat]; renderEditor.drawSpot && renderEditor.drawSpot(); drawMap(); return; }
    const f = mm.map.queryRenderedFeatures(e.point, { layers: ['nt'] })[0];
    if (f) { const n = (S.notes || []).find(x => x.id === f.properties.id); if (n) openEditor(n); }
  });
  mm.map.on('mousemove', e => { if (S.edit) { mm.cursor('crosshair'); return; } mm.cursor(mm.map.queryRenderedFeatures(e.point, { layers: ['nt'] }).length ? 'pointer' : ''); });
  drawMap(true);
});

function render() { if (S.edit) renderEditor(); else renderList(); }
document.addEventListener('keydown', e => { if (e.key === 'Escape' && S.edit && !document.querySelector('dialog[open]')) closeEditor(); });
addEventListener('popstate', () => { const id = qget('note'); if (!id && qget('new') == null && S.edit) { S.edit = null; draftSpot = null; render(); drawMap(); } });
$('#head').replaceChildren(pageHeader('Notes', [btn('New note', { cls: 'primary', ic: 'plus', onclick: () => openEditor(null) })], 'Notes for a day or a moment, pinned to a place if you like.'));
load();
window.__notes = S;
