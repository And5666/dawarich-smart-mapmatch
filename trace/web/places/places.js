/* Trace: Places + visits. Own code following Dawarich 1.23.0 (AGPL-3.0-or-later):
   views/places/index (tabs, Create place, filters, table, pagination), views/places/_drawer + map/maplibre/_place_panel
   (Back toolbar, header, stats, details editor, location / radius, visits, manage: archive + merge),
   views/places/_duplicates (keep-this-place choice in the merge dialog), shared/_place_creation_modal (create by clicking the map),
   map/timeline_feeds/_visit_entry + components/visit_card.js (suggested / confirmed / declined, change the visit's place).
   Data: GET /api/places/list, /api/visits?start&end; POST places, places/{id}, visits/{seg_id} (X-Trace: 1, JSON).
   Nothing is deleted: every edit is a new revision on the server; merge and archive keep the old place in the history. */
import { mountNav } from '/shell/nav.js';
import { h, $, icon, get, post, pageHeader, btn, emptyBox, errorBox, skeleton, pager, flash, modal, confirmDialog, qget, qset, debounce,
  fDay, fDateY, fTime, fDur, fNum, fDist, distM, dayKey, todayKey, shiftDay, validKey, fLong } from '/data/kit/kit.js';
import { MiniMap, recipes, circle, pointF, EMPTY } from '/data/kit/minimap.js';

mountNav('places');

const TYPE = { home: ['Home', 'home'], place: ['Saved', 'star'], street: ['Street', 'street'], user: ['Mine', 'user'] };
const SOURCE = { home: 'Automatic (home)', place: 'Automatic (saved place)', street: 'Automatic (nearest street)', user: 'Manual' };
const SORTS = { name: 'Name', last_visit: 'Last visit', visit_count: 'Visits', time: 'Time spent' };
const PER = 25;
const S = { tab: qget('tab') === 'visits' ? 'visits' : 'places', places: null, err: null, q: qget('q') || '', sort: qget('sort') || 'visit_count',
  type: qget('type') || '', status: qget('status') || 'active', page: +(qget('page') || 1), sel: null, edit: null, pick: false, draft: null,
  vStart: validKey(qget('start')) ? qget('start') : shiftDay(todayKey(), -6), vEnd: validKey(qget('end')) ? qget('end') : todayKey(),
  vStatus: qget('vstatus') || '', visits: null, vErr: null, vSel: null, placeVisits: {} };
const side = $('#side');
const byId = id => (S.places || []).find(p => p.id === id);
/* auto names come lower-case ("home", "near Station Road"): show them with a capital, keep the stored name as is */
const nm = n => n ? n.charAt(0).toUpperCase() + n.slice(1) : 'Unnamed place';

/* ---------------- header ---------------- */
function renderHead() {
  const create = btn('Create place', { cls: 'primary', ic: 'circle-plus', onclick: () => startPick() });
  const head = pageHeader('Places', [create], 'Places Trace knows and the visits it found there. Rename, merge, archive; nothing is ever deleted.');
  const tabs = h('nav', { class: 'pl-tabs', 'aria-label': 'Places or visits' });
  for (const [k, l] of [['places', 'Places'], ['visits', 'Visits']]) {
    const a = h('a', { href: k === 'visits' ? '?tab=visits' : './', class: S.tab === k ? 'is-on' : '' }, l);
    if (S.tab === k) a.setAttribute('aria-current', 'page');
    a.onclick = e => { if (e.metaKey || e.ctrlKey || e.shiftKey) return; e.preventDefault(); if (S.tab !== k) setTab(k); };
    tabs.append(a);
  }
  $('#head').replaceChildren(head, tabs);
}
function setTab(t) {
  S.tab = t; S.sel = null; S.vSel = null; qset({ tab: t === 'visits' ? 'visits' : null, place: null });
  renderHead(); render(); drawMap();
  if (t === 'visits') loadVisits();
}

/* ---------------- data ---------------- */
async function loadPlaces() {
  try { const d = await get('places/list'); S.places = (d.places || []).filter(p => isFinite(p.lat) && isFinite(p.lon)); S.kinds = d.kinds || []; S.err = null; }
  catch (e) { S.err = e.message; S.places = S.places || null; }
}
async function loadVisits() {
  S.visits = null; S.vErr = null; render();
  try { const d = await get('visits', { start: S.vStart, end: S.vEnd }); S.visits = d.visits || []; }
  catch (e) { S.vErr = e.message; S.visits = []; }
  render(); drawMap(true);
}

/* ---------------- list (views/places/index + _filters + _table) ---------------- */
function filtered() {
  let l = S.places || [];
  if (S.status === 'active') l = l.filter(p => !p.archived); else if (S.status === 'archived') l = l.filter(p => p.archived);
  if (S.type) l = l.filter(p => p.type === S.type);
  if (S.q) { const q = S.q.toLowerCase(); l = l.filter(p => (p.name || '').toLowerCase().includes(q) || (p.note || '').toLowerCase().includes(q)); }
  const cmp = { name: (a, b) => a.name.localeCompare(b.name, 'en-GB'), last_visit: (a, b) => Date.parse(b.last || 0) - Date.parse(a.last || 0),
    visit_count: (a, b) => b.visits - a.visits || b.minutes - a.minutes, time: (a, b) => b.minutes - a.minutes }[S.sort] || ((a, b) => b.visits - a.visits);
  return [...l].sort(cmp);
}
function field(label, ctrl, cls = '') { const id = 'f-' + Math.random().toString(36).slice(2, 8); ctrl.id = id; return h('div', 'dw-field ' + cls, h('label', { class: 'dw-label', for: id }, label), ctrl); }
function select(opts, val, onchange) { const s = h('select', 'dw-select'); for (const [v, l] of opts) s.append(h('option', { value: v, selected: v === val }, l)); s.onchange = () => onchange(s.value); return s; }
function filters() {
  const q = h('input', { class: 'dw-input', type: 'search', placeholder: 'Name or note', value: S.q, autocomplete: 'off' });
  q.addEventListener('input', debounce(() => { S.q = q.value.trim(); S.page = 1; qset({ q: S.q || null, page: null }); renderList(true); drawMap(); }, 150));
  const upd = (k, qk) => v => { S[k] = v; S.page = 1; qset({ [qk]: v || null, page: null }); renderList(); drawMap(); };
  return h('form', { class: 'dw-filter pl-filter', role: 'search', onsubmit: e => e.preventDefault() },
    field('Search names', q, 'grow'),
    field('Sort by', select(Object.entries(SORTS), S.sort, upd('sort', 'sort'))),
    field('Type', select([['', 'All types'], ['home', 'Home'], ['place', 'Saved'], ['street', 'Street'], ['user', 'Mine']], S.type, upd('type', 'type'))),
    field('Status', select([['active', 'Active'], ['archived', 'Archived'], ['all', 'All places']], S.status, upd('status', 'status'))));
}
function typeIcon(p) { const t = TYPE[p.type] || TYPE.place; return h('span', { class: 'pl-tico pl-tico--' + (p.archived ? 'archived' : p.type), title: t[0], html: icon(t[1]) }); }
function renderList(keepFocus) {
  if (S.tab !== 'places' || S.sel) return;
  const act = document.activeElement, sel = act && act.tagName === 'INPUT' ? [act.selectionStart, act.selectionEnd] : null;
  const wrap = h('div', 'pl-list');
  wrap.append(h('section', 'sec pl-find', h('h2', null, 'Find a place'), filters()));
  if (S.places == null && !S.err) { wrap.append(skeleton(8)); side.replaceChildren(wrap); return; }
  if (S.err && !S.places) { wrap.append(errorBox('Places could not be loaded. ' + S.err, () => boot())); side.replaceChildren(wrap); return; }
  const l = filtered(), pages = Math.max(1, Math.ceil(l.length / PER));
  S.page = Math.min(Math.max(1, S.page), pages);
  if (!l.length) {
    wrap.append(S.places.length ? emptyBox('No places match these filters.', 'Try another name, type or status.', btn('Clear filters', { onclick: () => { Object.assign(S, { q: '', type: '', status: 'active', page: 1 }); qset({ q: null, type: null, status: null, page: null }); renderList(); drawMap(); } }))
      : emptyBox('No places yet', 'Places appear when Trace sees you stay somewhere. You can also create one on the map.', btn('Create place', { cls: 'primary', ic: 'circle-plus', onclick: startPick })));
    side.replaceChildren(wrap); return;
  }
  wrap.append(h('section', 'sec pl-found', h('h2', null, 'Places', h('span', 'num', l.length ? `${(S.page - 1) * PER + 1}–${Math.min(l.length, S.page * PER)} of ${fNum(l.length)}` : '')),
    h('div', 'set-group pl-items', ...l.slice((S.page - 1) * PER, S.page * PER).map(placeRow)),
    h('div', 'dw-pagerrow', pager(S.page, pages, p => { S.page = p; qset({ page: p > 1 ? p : null }); renderList(); side.scrollIntoView({ block: 'start', behavior: 'smooth' }); }))));
  side.replaceChildren(wrap);
  if (keepFocus && act && act.type === 'search') { const n = side.querySelector('input[type=search]'); n.focus(); if (sel) n.setSelectionRange(...sel); }
}
/* one repeated item: a place, as a row in the list. Opens the place panel. */
function placeRow(p) {
  const name = h('a', { href: '?place=' + encodeURIComponent(p.id), class: 'pl-name' }, nm(p.name));
  name.addEventListener('click', e => { if (e.ctrlKey || e.metaKey) return; e.preventDefault(); openPlace(p.id); });
  const meta = [(TYPE[p.type] || TYPE.place)[0] + (p.kind && p.kind !== 'home' ? ' · ' + ((S.kinds || []).find(x => x.kind === p.kind) || {}).label : ''),
    p.archived ? 'Archived' : '', p.note || ''].filter(Boolean).join(' · ');
  const row = h('div', { class: 'pl-item', dataset: { id: p.id } },
    h('span', 'pl-item__lead', typeIcon(p)),
    h('span', 'pl-item__main', name, h('span', 'pl-item__sub', meta)),
    h('span', 'pl-item__stats', h('span', 'pl-item__v num', fNum(p.visits)), h('span', 'pl-item__lab', p.visits === 1 ? 'visit' : 'visits')),
    h('span', 'pl-item__stats pl-item__time', h('span', 'pl-item__v num', fDur(p.minutes)), h('span', 'pl-item__lab', 'total')),
    h('span', 'pl-item__last num', p.last ? fDateY(p.last) : '—'));
  row.addEventListener('mouseenter', () => hover(p.id)); row.addEventListener('mouseleave', () => hover(null));
  row.querySelector('.pl-name').addEventListener('focus', () => hover(p.id));
  return row;
}

/* ---------------- place drawer (views/places/_drawer, map/maplibre/_place_panel) ---------------- */
function openPlace(id, { fly = true, push = true } = {}) {
  const p = byId(id); if (!p) return;
  S.sel = id; S.edit = null; if (push) qset({ place: id }, false);
  renderDrawer(); drawMap();
  if (fly && mm.map) mm.map.easeTo({ center: [p.lon, p.lat], zoom: Math.max(mm.map.getZoom(), 15.5), duration: matchMedia('(prefers-reduced-motion: reduce)').matches ? 0 : 500 });
  if (matchMedia('(max-width: 760px)').matches) side.scrollIntoView({ block: 'start' });
  loadPlaceVisits(p);
}
function closePlace() { const id = S.sel; S.sel = null; S.edit = null; qset({ place: null }); render(); drawMap(); const r = side.querySelector(`tr[data-id="${CSS.escape(id || '')}"] a`); if (r) r.focus(); }
async function loadPlaceVisits(p) {
  if (S.placeVisits[p.id] || !p.last) return;
  const end = dayKey(Date.parse(p.last)), start = shiftDay(end, -30);
  S.placeVisits[p.id] = 'loading';
  try { const d = await get('visits', { start, end }); S.placeVisits[p.id] = (d.visits || []).filter(v => v.place_id === p.id).sort((a, b) => Date.parse(b.t0) - Date.parse(a.t0)); }
  catch (e) { S.placeVisits[p.id] = { err: e.message }; }
  if (S.sel === p.id) renderDrawer();
}
function sec(title, ...kids) { return h('section', 'sec place-sec', h('h2', null, title), ...kids); }
function renderDrawer() {
  const p = byId(S.sel); if (!p) return closePlace();
  const back = btn('Back', { cls: 'ghost sm', ic: 'arrow-left', onclick: closePlace });
  const tb = h('div', 'place-panel__toolbar', back, h('span', 'aside pl-tb-hint', 'Esc'));
  const t = TYPE[p.type] || TYPE.place;
  const autoName = /^near /i.test(p.name);
  const nameH = h('h2', { class: 'place-hd__name', id: 'pd-name', tabindex: '-1' }, nm(p.name));
  const header = h('header', 'place-hd', h('div', 'place-hd__icon pl-tico--' + (p.archived ? 'archived' : p.type), { html: icon(t[1]) }),
    h('div', 'place-hd__titles', nameH,
      h('p', 'aside place-hd__loc dw-tabular', `${p.lat.toFixed(5)}, ${p.lon.toFixed(5)}`),
      h('p', 'aside place-hd__src', 'Source: ' + (SOURCE[p.type] || 'Automatic') + (p.type === 'street' && !autoName ? ', renamed by you' : '') + (p.archived ? ' · Archived' : ''))),
    btn('Rename', { cls: 'sm', ic: 'square-pen', onclick: () => editDetails(true) }));
  const hint = autoName ? h('div', 'dw-alert dw-alert--info pl-autoname', h('span', { html: icon('info') }),
    h('span', null, 'Trace named this after the nearest street. Give it a name you would use, like "Old flat".'), btn('Rename', { cls: 'sm', onclick: () => editDetails(true) })) : null;
  const avg = p.visits ? p.minutes / p.visits : 0;
  const stats = h('div', { class: 'kpis place-kpis', 'aria-label': 'Statistics' },
    ...[['Visits', fNum(p.visits)], ['Total time', fDur(p.minutes)], ['Avg dwell', p.visits ? fDur(avg) : '—']].map(([l, v]) =>
      h('div', 'kpi', h('span', 'lab', l), h('b', 'num', v))));
  const range = h('p', 'aside pl-range', p.first ? `First visit ${fDateY(p.first)} · last visit ${fDateY(p.last)}` : 'No visits yet');

  /* details: note + folded editor (Edit details) */
  const det = sec('Note', p.note ? h('p', 'pl-note', p.note) : h('p', 'aside pl-note', 'No note'));
  const ed = h('details', { class: 'place-drawer__edit', open: S.edit === 'details' });
  const sum = h('summary', 'btn sm', { html: icon('square-pen') + '<span>Edit details</span>' });
  ed.append(sum);
  const fName = h('input', { class: 'dw-input', type: 'text', id: 'pd-f-name', value: p.name, required: true, maxlength: 255, autocomplete: 'off' });
  const fNote = h('textarea', { class: 'dw-textarea', id: 'pd-f-note', rows: 3, placeholder: 'Anything to remember about this place' }, p.note || '');
  const save = btn('Save', { cls: 'primary sm', type: 'submit' });
  const form = h('form', 'place-drawer__editor',
    h('label', { class: 'dw-label', for: 'pd-f-name' }, 'Name'), fName,
    h('label', { class: 'dw-label', for: 'pd-f-note' }, 'Note'), fNote,
    h('div', 'dw-row', save, btn('Cancel', { cls: 'ghost sm', onclick: () => { S.edit = null; renderDrawer(); } })));
  form.onsubmit = async e => {
    e.preventDefault(); const name = fName.value.trim(); if (!name) { fName.focus(); return; }
    save.disabled = true;
    try { await savePlace(p, { name, note: fNote.value.trim() }); S.edit = null; flash(`Saved "${nm(name)}".`); renderDrawer(); $('#pd-name').focus(); }
    catch (err) { save.disabled = false; flash(err.message, 'error'); }
  };
  ed.append(h('div', 'pl-editbody', form));
  ed.addEventListener('toggle', () => { S.edit = ed.open ? 'details' : null; if (ed.open) setTimeout(() => fName.focus(), 0); });
  det.append(ed);

  /* kind (Trace: kinds.py): what sort of place this is; Insights adds up the time per kind ('Where your time goes').
     'Automatic' = Home, or what the map says the place is; picking one overrides it, nothing else changes. */
  const kindLabel = k => ((S.kinds || []).find(x => x.kind === k) || {}).label || k;
  const kindSel = select([['', 'Automatic: ' + (p.kind_auto ? kindLabel(p.kind_auto) : 'not known')], ...(S.kinds || []).map(k => [k.kind, k.label])],
    p.kind_by === 'you' ? p.kind : '', async v => {
      kindSel.disabled = true;
      try {
        await savePlace(p, { kind: v });
        if (v) { p.kind = v; p.kind_by = 'you'; } else { p.kind = p.kind_auto || null; p.kind_by = p.kind_auto ? (p.kind_auto === 'home' ? 'home' : 'map') : null; }
        flash(v ? `"${nm(p.name)}" counts as ${kindLabel(v)}.` : `"${nm(p.name)}" is back to automatic.`); renderDrawer();
      } catch (e) { kindSel.disabled = false; flash(e.message, 'error'); }
    });
  kindSel.id = 'pd-kind'; kindSel.setAttribute('aria-label', 'Kind of place');
  const kindSec = sec('Kind', h('p', 'aside', 'Insights adds up your time per kind of place.'), kindSel);

  /* location: radius (place_editor: drag-to-edit replaced by a slider with a live circle) */
  const loc = sec('Location');
  const rr = h('p', 'pl-kv', h('span', null, 'Visit radius'), h('b', 'dw-tabular', p.radius_m + ' m'));
  loc.append(rr);
  if (S.edit === 'radius') {
    const slider = h('input', { type: 'range', class: 'dw-range', min: 10, max: 500, step: 5, value: p.radius_m, id: 'pd-radius', 'aria-label': 'Visit radius in metres' });
    const num = h('input', { type: 'number', class: 'dw-input sm pl-radnum', min: 10, max: 500, step: 5, value: p.radius_m, 'aria-label': 'Visit radius in metres' });
    const sync = v => { v = Math.max(10, Math.min(500, +v || p.radius_m)); slider.value = v; num.value = v; S.draftRadius = v; rr.lastChild.textContent = v + ' m'; drawMap(); };
    slider.oninput = () => sync(slider.value); num.onchange = () => sync(num.value);
    const sv = btn('Save', { cls: 'primary sm', onclick: async () => { sv.disabled = true; try { await savePlace(p, { radius_m: +slider.value }); S.edit = null; S.draftRadius = null; flash('Radius saved.'); renderDrawer(); drawMap(); } catch (e) { sv.disabled = false; flash(e.message, 'error'); } } });
    loc.append(h('p', 'aside', 'Stays inside this circle count as visits here. The circle on the map follows the slider.'),
      h('div', 'pl-radius', slider, num, h('span', 'aside', 'm')),
      h('div', 'dw-row', sv, btn('Cancel', { cls: 'ghost sm', onclick: () => { S.edit = null; S.draftRadius = null; renderDrawer(); drawMap(); } })));
    S.draftRadius = S.draftRadius || p.radius_m;
    setTimeout(() => slider.focus(), 0);
  } else loc.append(btn('Edit radius on the map', { cls: 'ghost sm', ic: 'map', onclick: () => { S.edit = 'radius'; S.draftRadius = p.radius_m; renderDrawer(); drawMap(); } }));

  /* visits (recent, place_visit_time_range) */
  const vs = sec('Recent visits'); const pv = S.placeVisits[p.id];
  if (!p.last) vs.append(h('p', 'aside', 'No visits yet'));
  else if (pv === 'loading' || !pv) vs.append(skeleton(3));
  else if (pv.err) vs.append(h('p', 'aside', 'Visits could not be loaded. ' + pv.err));
  else if (!pv.length) vs.append(h('p', 'aside', `No visits in the 30 days up to ${fDateY(p.last)}.`));
  else {
    const ul = h('ul', 'place-visits');
    for (const v of pv.slice(0, 8)) {
      const mins = (Date.parse(v.t1) - Date.parse(v.t0)) / 6e4;
      ul.append(h('li', 'place-visit', h('time', { class: 'place-visit__date dw-tabular', datetime: v.t0 }, fDay(v.t0)),
        h('span', 'place-visit__time dw-tabular', `${fTime(v.t0)} → ${dayKey(Date.parse(v.t1)) !== dayKey(Date.parse(v.t0)) ? fDay(v.t1) + ' ' : ''}${fTime(v.t1)} · ${fDur(mins)}`),
        v.status !== 'confirmed' ? h('span', 'st ' + (v.status === 'declined' ? 'crit' : 'warn'), h('span', 'dot'),
          v.status === 'declined' ? 'Declined' : 'Suggested') : null));
    }
    vs.append(ul);
    const a = h('a', { href: `?tab=visits&start=${shiftDay(dayKey(Date.parse(p.last)), -30)}&end=${dayKey(Date.parse(p.last))}`, class: 'pl-link' }, 'All visits in that month →');
    a.onclick = e => { e.preventDefault(); S.vStart = shiftDay(dayKey(Date.parse(p.last)), -30); S.vEnd = dayKey(Date.parse(p.last)); qset({ start: S.vStart, end: S.vEnd }); setTab('visits'); };
    vs.append(a);
  }

  /* manage: archive + merge */
  const man = sec('Manage');
  const arch = btn(p.archived ? 'Restore from archive' : 'Archive', { cls: 'sm', ic: 'archive', onclick: async () => {
    if (!p.archived && !(await confirmDialog({ title: `Archive "${nm(p.name)}"?`, text: 'Archived places are hidden from the list and the map. Their visits and history stay; you can restore the place at any time.', ok: 'Archive' }))) return;
    arch.disabled = true;
    try { await savePlace(p, { archived: !p.archived }); flash(p.archived ? `Archived "${nm(p.name)}".` : `Restored "${nm(p.name)}".`); renderDrawer(); drawMap(); }
    catch (e) { arch.disabled = false; flash(e.message, 'error'); }
  } });
  man.append(h('div', 'place-act', h('div', 'place-act__t', h('b', null, 'Archive'), h('p', 'aside', p.archived ? 'This place is archived: hidden from lists and the map, history kept.' : 'Hide a place you no longer go to. Nothing is deleted.')), arch));
  man.append(h('div', 'place-act', h('div', 'place-act__t', h('b', null, 'Merge duplicate'), h('p', 'aside', 'Two places for the same spot? Merge them: the visits move to the place you keep.')),
    btn('Merge with another place…', { cls: 'sm', ic: 'merge', onclick: () => mergeDialog(p) })));

  side.replaceChildren(h('aside', { class: 'place-panel', 'aria-label': 'Place details' }, tb, header, hint, stats, range, det, kindSec, loc, vs, man));
}
async function savePlace(p, patch) {
  const r = await post('places/' + encodeURIComponent(p.id), patch);
  Object.assign(p, patch, r && r.place && r.place.id === p.id ? r.place : {});
  return r;
}
function editDetails(focusName) { S.edit = 'details'; renderDrawer(); const d = side.querySelector('details.place-drawer__edit'); if (d) { d.open = true; d.scrollIntoView({ block: 'nearest' }); const n = $('#pd-f-name'); if (n && focusName) { n.focus(); n.select(); } } }

/* ---------------- merge dialog (_drawer merge + _duplicates "Keep this place") ---------------- */
function mergeDialog(p) {
  const cands = (S.places || []).filter(x => x.id !== p.id).map(x => ({ x, d: distM(p, x) })).sort((a, b) => a.d - b.d);
  let other = null, keep = null;
  const q = h('input', { class: 'dw-input', type: 'search', placeholder: 'Search places', 'aria-label': 'Search places to merge with', autocomplete: 'off' });
  const list = h('div', { class: 'pl-mlist', role: 'radiogroup', 'aria-label': 'Place to merge with' });
  const keepBox = h('fieldset', 'pl-keep');
  const go = btn('Merge places', { cls: 'primary', attrs: { disabled: true } });
  const draw = () => {
    const s = q.value.trim().toLowerCase();
    const l = (s ? cands.filter(c => c.x.name.toLowerCase().includes(s)) : cands).slice(0, s ? 30 : 8);
    list.replaceChildren(...(l.length ? l.map(c => {
      const r = h('label', 'pl-mrow' + (other === c.x ? ' is-on' : ''), h('input', { type: 'radio', name: 'mo', class: 'dw-check', checked: other === c.x }),
        h('span', 'pl-mrow__n', nm(c.x.name), c.x.archived ? h('span', 'dw-badge', 'Archived') : null), h('span', 'pl-mrow__m dw-tabular dw-muted', `${fDist(c.d)} · ${fNum(c.x.visits)} visit${c.x.visits === 1 ? '' : 's'}`));
      r.querySelector('input').onchange = () => { other = c.x; keep = (other.visits > p.visits ? other : p); draw(); drawKeep(); };
      return r;
    }) : [h('p', 'dw-muted', 'No matching places found')]));
  };
  const drawKeep = () => {
    keepBox.replaceChildren(h('legend', 'dw-label', 'Keep this place'));
    if (!other) { keepBox.append(h('p', 'dw-hint', 'Pick the duplicate above first. Nearest places are listed first.')); go.disabled = true; return; }
    for (const x of [p, other]) {
      const r = h('label', 'pl-keeprow' + (keep === x ? ' is-on' : ''), h('input', { type: 'radio', name: 'mk', class: 'dw-check', checked: keep === x }),
        h('span', null, h('b', null, nm(x.name)), h('span', 'dw-muted dw-tabular', ` · ${fNum(x.visits)} visit${x.visits === 1 ? '' : 's'} · ${fDur(x.minutes)}`)));
      r.querySelector('input').onchange = () => { keep = x; drawKeep(); };
      keepBox.append(r);
    }
    const gone = keep === p ? other : p;
    keepBox.append(h('p', 'dw-hint', `"${nm(gone.name)}" is merged into "${nm(keep.name)}": its visits move there. It stays in Trace's history, nothing is deleted.`));
    go.disabled = false;
  };
  q.addEventListener('input', draw);
  draw(); drawKeep();
  const cancel = btn('Cancel', { cls: 'ghost' });
  const m = modal({ title: `Merge "${nm(p.name)}"`, wide: true, body: h('div', 'dw-modal__body pl-merge', h('p', null, 'Choose the duplicate place.'), q, list, keepBox), actions: [cancel, go] });
  cancel.onclick = () => m.close();
  go.onclick = async () => {
    const gone = keep === p ? other : p; go.disabled = true;
    try {
      await post('places/' + encodeURIComponent(gone.id), { merge_into: keep.id });
      keep.visits += gone.visits; keep.minutes += gone.minutes;
      S.places = S.places.filter(x => x !== gone); delete S.placeVisits[keep.id];
      m.close(); flash(`Merged "${nm(gone.name)}" into "${nm(keep.name)}".`);
      openPlace(keep.id, { fly: true });
      loadPlaces().then(() => { if (S.sel) renderDrawer(); drawMap(); });
    } catch (e) { go.disabled = false; flash(e.message, 'error'); }
  };
  setTimeout(() => q.focus(), 0);
}

/* ---------------- create a place (_place_creation_modal + click on the map) ---------------- */
let hintEl = null;
function startPick() {
  if (S.tab !== 'places') setTab('places');
  S.pick = true; mm.cursor('crosshair');
  hintEl && hintEl.remove();
  const centre = btn('Use map centre', { cls: 'ghost xs', onclick: () => { const c = mm.map.getCenter(); createDialog(c.lng, c.lat); } });   // keyboard path: pan with arrows, then this
  hintEl = h('div', { class: 'dw-maphint', role: 'status' }, h('span', null, 'Click the map where the place is'), centre, btn('Cancel', { cls: 'ghost xs', onclick: stopPick }));
  $('#map').append(hintEl); centre.focus();
  if (matchMedia('(max-width: 760px)').matches) $('#map').scrollIntoView({ block: 'start' });
}
function stopPick() { S.pick = false; mm.cursor(''); hintEl && hintEl.remove(); hintEl = null; }
function createDialog(lon, lat, { name = '', after } = {}) {
  stopPick();
  S.draft = { lon, lat, r: 40 }; drawMap();
  const fName = h('input', { class: 'dw-input', id: 'np-name', required: true, maxlength: 255, value: name, placeholder: 'e.g. Old flat', autocomplete: 'off' });
  const fRad = h('input', { class: 'dw-input', id: 'np-rad', type: 'number', min: 10, max: 500, step: 5, value: 40, required: true });
  const fNote = h('textarea', { class: 'dw-textarea', id: 'np-note', rows: 2 });
  fRad.oninput = () => { S.draft.r = Math.max(10, Math.min(500, +fRad.value || 40)); drawMap(); };
  const near = (S.places || []).filter(p => !p.archived).map(p => ({ p, d: distM({ lat, lon }, p) })).sort((a, b) => a.d - b.d)[0];
  const save = btn('Create place', { cls: 'primary', type: 'submit', attrs: { form: 'np-form' } });
  const form = h('form', { id: 'np-form' },
    h('p', 'pl-coords dw-tabular', { html: icon('map-pin') + `<span>${lat.toFixed(5)}, ${lon.toFixed(5)}</span>` }),
    h('div', 'dw-field', h('label', { class: 'dw-label', for: 'np-name' }, 'Place name'), fName),
    h('div', 'dw-field', h('label', { class: 'dw-label', for: 'np-rad' }, 'Visit radius (m)'), fRad),
    h('div', 'dw-field', h('label', { class: 'dw-label', for: 'np-note' }, 'Note'), fNote),
    near && near.d < 150 ? h('div', 'dw-alert dw-alert--warn', h('span', { html: icon('alert') }), h('span', null, `"${nm(near.p.name)}" is ${fDist(near.d)} away. If it is the same place, rename that one instead.`)) : null);
  const cancel = btn('Cancel', { cls: 'ghost' });
  const m = modal({ title: 'Create place', body: form, actions: [cancel, save], onclose: () => { S.draft = null; drawMap(); } });
  cancel.onclick = () => m.close();
  form.onsubmit = async e => {
    e.preventDefault(); const nm = fName.value.trim(); if (!nm) { fName.focus(); return; }
    save.disabled = true;
    try {
      const r = await post('places', { name: nm, lat, lon, radius_m: +fRad.value || 40, note: fNote.value.trim() });
      const p = (r && r.place) || { id: 'new', name: nm, type: 'user', lat, lon, radius_m: +fRad.value, note: fNote.value.trim(), visits: 0, minutes: 0, archived: false };
      S.places = [p, ...(S.places || []).filter(x => x.id !== p.id)];
      m.close(); flash(`Created "${nm}".`);
      if (after) after(p); else openPlace(p.id);
    } catch (err) { save.disabled = false; flash(err.message, 'error'); }
  };
  setTimeout(() => fName.focus(), 0);
}

/* ---------------- visits (timeline_feeds/_visit_entry + visit_card statuses) ---------------- */
const VST = { suggested: ['Suggested', 'warn'], confirmed: ['Confirmed', 'ok'], declined: ['Declined', 'bad'] };
function renderVisits() {
  const wrap = h('div', 'pl-visits');
  const fs = h('input', { class: 'dw-input', type: 'date', value: S.vStart, max: todayKey() });
  const fe = h('input', { class: 'dw-input', type: 'date', value: S.vEnd, max: todayKey() });
  const apply = () => { if (!validKey(fs.value) || !validKey(fe.value)) return; let a = fs.value, b = fe.value; if (a > b) [a, b] = [b, a];
    if ((Date.parse(b) - Date.parse(a)) / 864e5 > 61) { a = shiftDay(b, -61); flash('Visits show at most 62 days at once.', 'error'); }
    S.vStart = a; S.vEnd = b; qset({ start: a, end: b }); loadVisits(); };
  fs.onchange = apply; fe.onchange = apply;
  const st = select([['', 'All visits'], ['suggested', 'Suggested'], ['confirmed', 'Confirmed'], ['declined', 'Declined']], S.vStatus, v => { S.vStatus = v; qset({ vstatus: v || null }); renderVisits(); drawMap(true); });
  wrap.append(h('section', 'sec pl-find', h('h2', null, 'Find visits'),
    h('form', { class: 'dw-filter pl-filter', onsubmit: e => e.preventDefault() }, field('From', fs), field('To', fe), field('Status', st))));
  if (!S.visits && !S.vErr) { wrap.append(skeleton(6)); side.replaceChildren(wrap); return; }
  if (S.vErr) { wrap.append(errorBox('Visits could not be loaded. ' + S.vErr, loadVisits)); side.replaceChildren(wrap); return; }
  const all = S.visits, l = S.vStatus ? all.filter(v => v.status === S.vStatus) : all;
  const n = k => all.filter(v => v.status === k).length;
  wrap.append(h('section', 'sec pl-found', h('h2', null, 'Visits', h('span', 'num', `${fNum(l.length)} visit${l.length === 1 ? '' : 's'} · ${n('suggested')} suggested · ${n('confirmed')} confirmed`)),
    (!l.length ? emptyBox(all.length ? 'No visits with this status' : 'No visits in these days', all.length ? 'Pick another status.' : 'Trace found no stays between these dates. Try a wider range.') : null)));
  if (!l.length) { side.replaceChildren(wrap); return; }
  const byDay = new Map();
  for (const v of [...l].sort((a, b) => Date.parse(b.t0) - Date.parse(a.t0))) { const k = dayKey(Date.parse(v.t0)); if (!byDay.has(k)) byDay.set(k, []); byDay.get(k).push(v); }
  for (const [k, vs] of byDay) {
    const ul = h('ul', 'pl-vlist');
    for (const v of vs) ul.append(visitRow(v));
    wrap.append(h('section', 'pl-vday', h('h3', 'pl-vday__h', fLong(k + 'T12:00:00Z'), h('span', 'num', ` · ${vs.length}`)), ul));
  }
  side.replaceChildren(wrap);
}
function visitRow(v) {
  const mins = (Date.parse(v.t1) - Date.parse(v.t0)) / 6e4, cross = dayKey(Date.parse(v.t1)) !== dayKey(Date.parse(v.t0));
  const [sl, sc] = VST[v.status] || VST.suggested;
  const li = h('li', { class: 'pl-vrow' + (S.vSel === v.seg_id ? ' is-sel' : '') + ' is-' + v.status, tabindex: '0', role: 'button', 'aria-label': `${v.name}, ${fTime(v.t0)}, ${sl}`, dataset: { seg: v.seg_id } });
  const nameEl = v.place_id && byId(v.place_id) ? h('a', { href: '?place=' + encodeURIComponent(v.place_id), class: 'pl-vname' }, nm(v.name)) : h('span', 'pl-vname', nm(v.name));
  if (nameEl.tagName === 'A') nameEl.onclick = e => { e.preventDefault(); e.stopPropagation(); setTab('places'); openPlace(v.place_id); };
  const acts = h('div', 'pl-vact');
  const setStatus = async (status, label) => {
    const before = v.status; v.status = status; renderVisits(); drawMap();
    try { await post('visits/' + v.seg_id, { status }); flash(label, 'notice', 2600); }
    catch (e) { v.status = before; renderVisits(); drawMap(); flash(e.message, 'error'); }
  };
  if (v.status === 'suggested') acts.append(btn('Decline', { cls: 'ghost xs text-error', ic: 'x', onclick: e => { e.stopPropagation(); setStatus('declined', 'Visit declined.'); } }),
    btn('Confirm', { cls: 'primary xs', ic: 'check', onclick: e => { e.stopPropagation(); setStatus('confirmed', 'Visit confirmed.'); } }));
  else if (v.status === 'confirmed') acts.append(btn('Decline', { cls: 'ghost xs text-error', ic: 'x', onclick: e => { e.stopPropagation(); setStatus('declined', 'Visit declined.'); } }));
  else acts.append(btn('Confirm', { cls: 'ghost xs', ic: 'check', onclick: e => { e.stopPropagation(); setStatus('confirmed', 'Visit confirmed.'); } }));
  acts.append(btn('', { cls: 'ghost xs icon', ic: 'square-pen', title: 'Change place', onclick: e => { e.stopPropagation(); changePlaceDialog(v); } }));
  li.append(h('div', 'visit-row__time dw-tabular', fTime(v.t0)),
    h('div', 'visit-row__rail', h('span', 'visit-status-dot')),
    h('div', 'visit-row__content', h('div', 'visit-row__title', nameEl),
      h('div', 'visit-row__meta dw-tabular', `${fTime(v.t0)} → ${cross ? fDay(v.t1) + ' ' : ''}${fTime(v.t1)} · ${fDur(mins)}`, h('span', 'st ' + (v.status === 'confirmed' ? 'good' : v.status === 'declined' ? 'crit' : 'warn'), h('span', 'dot'), sl))),
    acts);
  const pick = () => { S.vSel = S.vSel === v.seg_id ? null : v.seg_id; side.querySelectorAll('.pl-vrow').forEach(n => n.classList.toggle('is-sel', +n.dataset.seg === S.vSel)); drawMap(); if (S.vSel && mm.map) mm.map.easeTo({ center: [v.lon, v.lat], zoom: Math.max(mm.map.getZoom(), 15), duration: 400 }); };
  li.addEventListener('click', pick);
  li.addEventListener('keydown', e => { if ((e.key === 'Enter' || e.key === ' ') && e.target === li) { e.preventDefault(); pick(); } });
  return li;
}
function changePlaceDialog(v) {
  const cands = (S.places || []).filter(p => !p.archived).map(p => ({ p, d: distM(v, p) })).sort((a, b) => a.d - b.d);
  let chosen = v.place_id ? byId(v.place_id) : null;
  const q = h('input', { class: 'dw-input', type: 'search', placeholder: 'Search places', 'aria-label': 'Search places', autocomplete: 'off' });
  const list = h('div', { class: 'pl-mlist', role: 'radiogroup', 'aria-label': 'Place for this visit' });
  const ok = btn('Save', { cls: 'primary' });
  const draw = () => {
    const s = q.value.trim().toLowerCase(), l = (s ? cands.filter(c => c.p.name.toLowerCase().includes(s)) : cands).slice(0, s ? 30 : 8);
    list.replaceChildren(...(l.length ? l.map(c => {
      const r = h('label', 'pl-mrow' + (chosen === c.p ? ' is-on' : ''), h('input', { type: 'radio', name: 'vp', class: 'dw-check', checked: chosen === c.p }),
        h('span', 'pl-mrow__n', nm(c.p.name), c.p.id === v.place_id ? h('span', 'dw-badge info', 'Now') : null), h('span', 'pl-mrow__m dw-tabular dw-muted', fDist(c.d)));
      r.querySelector('input').onchange = () => { chosen = c.p; draw(); };
      return r;
    }) : [h('p', 'dw-muted', 'No matching places found')]));
  };
  q.addEventListener('input', draw); draw();
  const newBtn = btn('New place here…', { cls: 'ghost', ic: 'circle-plus' });
  const cancel = btn('Cancel', { cls: 'ghost' });
  const m = modal({ title: 'Change place', wide: true, body: h('div', 'dw-modal__body pl-merge',
    h('p', null, `Visit on ${fDay(v.t0)}, ${fTime(v.t0)} → ${fTime(v.t1)}. Nearest places first.`), q, list), actions: [newBtn, h('span', 'dw-spacer'), cancel, ok] });
  cancel.onclick = () => m.close();
  newBtn.onclick = () => { m.close(); createDialog(v.lon, v.lat, { after: p => assign(v, p) }); };
  ok.onclick = async () => { if (!chosen) return m.close(); ok.disabled = true; if (await assign(v, chosen)) m.close(); else ok.disabled = false; };
  setTimeout(() => q.focus(), 0);
}
async function assign(v, p) {
  const before = [v.place_id, v.name, v.status];
  v.place_id = p.id; v.name = p.name; if (v.status === 'suggested') v.status = 'confirmed';
  try { await post('visits/' + v.seg_id, { place_id: p.id, status: v.status }); flash(`Visit moved to "${nm(p.name)}".`); renderVisits(); drawMap(); return true; }
  catch (e) { [v.place_id, v.name, v.status] = before; flash(e.message, 'error'); renderVisits(); return false; }
}

/* ---------------- map ---------------- */
const mm = new MiniMap($('#map'), { zoom: 11.5 });
mm.define('pl', recipes.places('pl'));
mm.define('vs', recipes.visits('vs'));
let hoverId = null;
function hover(id) { hoverId = id; drawMap(); }
function drawMap(fit) {
  if (S.tab === 'places') {
    const sel = S.sel ? byId(S.sel) : null;
    let shown = S.sel ? (S.places || []).filter(p => !p.archived || p.id === S.sel) : filtered();
    const fs = [];
    for (const p of shown) {
      const on = p.id === S.sel || p.id === hoverId;
      const r = p.id === S.sel && S.draftRadius ? S.draftRadius : p.radius_m;
      fs.push(circle(p.lon, p.lat, r, { kind: 'boundary', archived: !!p.archived, sel: on }));
      fs.push(pointF(p.lon, p.lat, { kind: 'center', id: p.id, name: nm(p.name), archived: !!p.archived, sel: on }));
    }
    if (S.draft) { fs.push(circle(S.draft.lon, S.draft.lat, S.draft.r, { kind: 'boundary', sel: true, draft: true })); fs.push(pointF(S.draft.lon, S.draft.lat, { kind: 'center', name: 'New place', sel: true })); }
    mm.set('pl', { type: 'FeatureCollection', features: fs });
    mm.set('vs', EMPTY);
    if (fit && !sel && shown.length) fitPlaces(shown);
  } else {
    const l = (S.visits || []).filter(v => !S.vStatus || v.status === S.vStatus);
    mm.set('vs', { type: 'FeatureCollection', features: l.map(v => pointF(v.lon, v.lat, { id: v.seg_id, status: v.status, sel: v.seg_id === S.vSel })) });
    mm.set('pl', { type: 'FeatureCollection', features: l.filter(v => v.place_id && byId(v.place_id)).map(v => byId(v.place_id)).filter((p, i, a) => a.indexOf(p) === i)
      .flatMap(p => [circle(p.lon, p.lat, p.radius_m, { kind: 'boundary', archived: !!p.archived, sel: false })]) });
    if (fit && l.length) mm.fit(l.map(v => [v.lon, v.lat]), { maxZoom: 15, padding: 50 });
  }
}
function fitPlaces(list) {
  // fit to the busiest places around the most visited one, not to a holiday 1,500 km away
  const top = [...list].sort((a, b) => b.visits - a.visits).slice(0, 40);
  const home = top[0]; const near = top.filter(p => distM(p, home) < 30000);
  mm.fit((near.length ? near : top).map(p => [p.lon, p.lat]), { maxZoom: 15, padding: 40 });
}
mm.on('click', 'pl', e => { const f = e.features && e.features[0]; if (!f || !f.properties.id) return; e.originalEvent._hit = true; if (S.pick) return; openPlace(f.properties.id, { fly: false }); });
mm.on('mouseenter', 'pl', () => { if (!S.pick) mm.cursor('pointer'); });
mm.on('mouseleave', 'pl', () => { if (!S.pick) mm.cursor(''); });
mm.on('click', 'vs', e => { const f = e.features && e.features[0]; if (!f) return; e.originalEvent._hit = true; S.vSel = f.properties.id; renderVisits(); drawMap();
  const n = side.querySelector(`.pl-vrow[data-seg="${f.properties.id}"]`); if (n) { n.scrollIntoView({ block: 'nearest', behavior: 'smooth' }); n.focus({ preventScroll: true }); } });
mm.on('mouseenter', 'vs', () => mm.cursor('pointer'));
mm.on('mouseleave', 'vs', () => mm.cursor(S.pick ? 'crosshair' : ''));
let popup = null;
mm.whenReady().then(() => {
  mm.map.on('click', e => {
    if (e.originalEvent._hit || S.tab !== 'places') return;
    const { lng, lat } = e.lngLat;
    if (S.pick) { createDialog(lng, lat); return; }
    popup && popup.remove();
    const b = btn('Create a place here', { cls: 'primary sm', ic: 'circle-plus', onclick: () => { popup.remove(); createDialog(lng, lat); } });
    popup = new mm.L.Popup({ closeButton: true, offset: 8, className: 'pl-popup' }).setLngLat(e.lngLat).setDOMContent(h('div', 'pl-pop', b)).addTo(mm.map);
  });
  drawMap(true);
});

/* ---------------- boot ---------------- */
function render() { if (S.tab === 'visits') renderVisits(); else if (S.sel) renderDrawer(); else renderList(); }
document.addEventListener('keydown', e => {
  if (e.key !== 'Escape' || document.querySelector('dialog[open]')) return;
  if (S.pick) { stopPick(); return; }
  if (popup && popup.isOpen && popup.isOpen()) { popup.remove(); return; }
  if (S.tab === 'places' && S.sel && !/INPUT|TEXTAREA|SELECT/.test(document.activeElement.tagName)) closePlace();
});
addEventListener('popstate', () => { const id = qget('place'); if (id && byId(id)) openPlace(id, { push: false }); else if (S.sel) { S.sel = null; render(); drawMap(); } });
async function boot() {
  renderHead(); render();
  await loadPlaces();
  const want = qget('place');
  if (S.tab === 'visits') { render(); loadVisits(); }
  else if (want && byId(want)) openPlace(want, { push: false });
  else render();
  if (mm.ready) drawMap(!want);
}
boot();
window.__places = S;   // test hook (read-only use in the screenshot scripts)
