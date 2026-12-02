/* Trace Trips: Dawarich 1.23.0's trips section on Trace's data.
   Ported from Dawarich (AGPL-3.0): app/views/trips/index (page header + New trip, filters, card grid, empty state),
   _trip (card: route preview 16:10, name, dates, distance, countries, days), _filters (search, sort, year, country),
   show (map 3/5 left, scrolling panel 2/5 right: name + icon actions, dates, _countries line, toolbar with
   "Show all days", the day accordion with day-colour dots, time span and distance per day, trip notes, back link),
   _form (map left, Name / Started at / Ended at / Description, Save + Cancel), the delete confirm.
   Trace's own: "Suggested trips" (multi-night stays more than 50 km from home that Trace found) with one-click Save;
   mode chips; each open day lists its stays and journeys; deleting is a new revision (undo-able), never a DELETE.
   Views: ?           list
          ?id=X       trip page (saved or suggested)
          ?new=1      new trip (optional &t0=&t1=&name= to prefill)   ?id=X&edit=1  edit
   Every time is in the server's time zone; the form's date-times are local wall time, sent as UTC. */
import { mountNav } from '/shell/nav.js';
import { $, h, esc, icon, getJSON, postJSON, int, km, dur, plural, fmtKey, fmtDate, fmtTime, fmtDateTime, dayKeyOf, todayKey,
  countryName, store, toast, MODES, MODE_LABEL, MODE_ICON, normMode, localToUtc, utcToLocalInput, keysBetween, shiftKey } from '/insights/common.js';
import { TripMap, normJourneys, dayPalette, thumbSVG, FALLBACK } from './tripmap.js';

try { mountNav('trips', $('#main')); } catch (e) { console.warn('nav', e); }
const view = $('#view');
const qs = new URLSearchParams(location.search);
const busy = b => view.setAttribute('aria-busy', String(b));
const go = url => { location.href = url; };

/* ---------------------------------------------------------------- shared bits */
const humanDate = ms => fmtDate(ms, { day: 'numeric', month: 'short', year: 'numeric' });
function tripDates(t) {
  const a = Date.parse(t.t0), b = Date.parse(t.t1);
  return humanDate(a) + ' – ' + humanDate(b);
}
function tripDays(t) { if (Array.isArray(t.days)) return t.days.length; return t.days || Math.max(1, keysBetween(dayKeyOf(Date.parse(t.t0)), dayKeyOf(Date.parse(t.t1))).length); }
function modeChips(bm, cls = '') {
  const m = {}; for (const [k, v] of Object.entries(bm || {})) { const n = normMode(k); if (n !== 'unknown') m[n] = (m[n] || 0) + (+v || 0); }
  const list = MODES.filter(k => m[k] >= .05).sort((a, b) => m[b] - m[a]);
  return list.length ? '<div class="dw-chips ' + cls + '">' + list.map(k => '<span class="dw-chip" style="--mc:var(--m-' + k + ')" title="' + MODE_LABEL[k] + '">' + icon(MODE_ICON[k]) + '<b>' + km(m[k]) + '</b> km</span>').join('') + '</div>' : '';
}
function failBox(e, retry) {
  const c = h('section', 'dw-alert', icon('info', 'ic20') + '<div><p><b>Trips could not load.</b></p><p class="muted">' +
    (e.status === 404 ? 'The trips service is not available yet.' : 'The server did not answer (' + esc(e.message) + ').') + '</p></div>');
  const b = h('button', 'btn sm', 'Try again'); b.type = 'button'; b.onclick = retry; c.append(b);
  return c;
}
const detailCache = new Map();
/* the server's trips as the page reads them: suggested names come from L4 stay names, some lower case ("near Station Road
   (Springfield)"), shown with a capital as the map's feed does; countries arrive as {code, name} objects, the page keys
   them by ISO code (they printed "[object Object]") */
const capName = t => {
  if (!t) return t;
  if (t.name && /^[a-z]/.test(t.name)) t.name = t.name[0].toUpperCase() + t.name.slice(1);
  if (Array.isArray(t.countries)) t.countries = t.countries.map(c => c && typeof c === 'object' ? c.code || c.name : c).filter(Boolean);
  return t;
};
function detail(id) { if (!detailCache.has(id)) detailCache.set(id, getJSON('trips/' + encodeURIComponent(id)).then(d => { capName(d && (d.trip || d)); return d; }).catch(e => { detailCache.delete(id); throw e; })); return detailCache.get(id); }
async function saveSuggestion(t) {
  const r = await postJSON('trips', { name: t.name, t0: t.t0, t1: t.t1, note: t.note || '' });
  return r && r.trip;
}

/* ---------------------------------------------------------------- list (trips/index + _filters + _trip) */
const F = { q: '', sort: 'newest', year: '', country: '' };
async function listView() {
  document.title = 'Trips · Trace';
  busy(true);
  let data;
  try { data = await getJSON('trips'); } catch (e) { busy(false); view.innerHTML = ''; view.append(head('Trips', [newBtn()]), failBox(e, listView)); return; }
  busy(false);
  const trips = (data.trips || []).map(capName), sugg = (data.suggested || []).map(capName);
  view.innerHTML = '';
  view.append(head('Trips', [newBtn()]));
  if (!trips.length) {
    view.append(h('div', 'dw-empty', '<h3>No trips yet</h3><p>' + (sugg.length ? 'Save one of the suggested trips below, or create' : 'Create') +
      ' a trip to see its journeys on one map, day by day.</p><div class="acts"><a class="btn primary" href="?new=1">' + icon('circle-plus') + ' Create your first trip</a></div>'));
  } else {
    const filters = filterBar(trips), grid = h('div', 'trips-grid'); grid.id = 'trip-grid';
    const none = h('div', 'dw-empty trips-nomatch', '<h3>No matching trips</h3><p>Try other filters.</p><div class="acts"><button type="button" class="btn sm" id="f-reset">Show all trips</button></div>');
    none.hidden = true;
    if (trips.length < 4) filters.hidden = true;
    view.append(h('h2', 'trips-h2', 'Your trips <span class="dw-badge">' + trips.length + '</span>'), filters, grid, none);
    const draw = () => {
      const q = F.q.trim().toLowerCase();
      let list = trips.filter(t => (!q || (t.name + ' ' + (t.note || '') + ' ' + (t.countries || []).map(countryName).join(' ')).toLowerCase().includes(q)) &&
        (!F.year || dayKeyOf(Date.parse(t.t0)).startsWith(F.year) || dayKeyOf(Date.parse(t.t1)).startsWith(F.year)) &&
        (!F.country || (t.countries || []).includes(F.country)));
      const by = { newest: (a, b) => b.t0.localeCompare(a.t0), oldest: (a, b) => a.t0.localeCompare(b.t0), longest: (a, b) => (b.km || 0) - (a.km || 0), name: (a, b) => a.name.localeCompare(b.name) }[F.sort];
      list = list.slice().sort(by);
      grid.innerHTML = ''; for (const t of list) grid.append(card(t));
      none.hidden = list.length > 0; grid.hidden = !list.length;
      lazyThumbs(grid);
    };
    filters.addEventListener('input', e => { const k = e.target.name; if (k in F) { F[k] = e.target.value; draw(); } });
    none.querySelector('#f-reset').onclick = () => { Object.assign(F, { q: '', sort: 'newest', year: '', country: '' }); for (const el of filters.querySelectorAll('[name]')) el.value = F[el.name]; draw(); };
    draw();
  }
  if (sugg.length) view.append(suggestedSection(sugg));
  lazyThumbs(view);
  const flash = sessionStorage.getItem('trace.trips.flash');
  if (flash) { sessionStorage.removeItem('trace.trips.flash'); try { const f = JSON.parse(flash); toast(f.text, f.undo ? { label: 'Undo', run: () => undoDelete(f.undo) } : null); } catch {} }
}
async function undoDelete(id) {
  try { await postJSON('trips/' + encodeURIComponent(id), { deleted: false }); go('?id=' + encodeURIComponent(id)); }
  catch (e) { toast('Could not undo: ' + e.message); }
}
function head(title, actions, sub) {
  const hd = h('header', 'dwp-head');
  hd.innerHTML = '<div class="dwp-head__t"><h1>' + esc(title) + '</h1>' + (sub ? '<p class="sub">' + sub + '</p>' : '') + '</div>';
  const a = h('div', 'dwp-head__a'); for (const x of actions || []) a.append(x); hd.append(a);
  return hd;
}
function newBtn() { const a = h('a', 'btn sm primary', icon('circle-plus') + ' New trip'); a.href = '?new=1'; return a; }
function filterBar(trips) {
  const years = [...new Set(trips.flatMap(t => [dayKeyOf(Date.parse(t.t0)).slice(0, 4), dayKeyOf(Date.parse(t.t1)).slice(0, 4)]))].sort().reverse();
  const cs = [...new Set(trips.flatMap(t => t.countries || []))].sort((a, b) => countryName(a).localeCompare(countryName(b)));
  const f = h('form', 'trips-filters'); f.setAttribute('role', 'search'); f.onsubmit = e => e.preventDefault();
  f.innerHTML = '<label class="f-q"><span>Search</span><input type="search" name="q" placeholder="Name, note or country" autocomplete="off"></label>' +
    '<label><span>Sort</span><select name="sort"><option value="newest">Newest first</option><option value="oldest">Oldest first</option><option value="longest">Longest distance</option><option value="name">Name</option></select></label>' +
    '<label><span>Year</span><select name="year"><option value="">All years</option>' + years.map(y => '<option>' + y + '</option>').join('') + '</select></label>' +
    (cs.length > 1 ? '<label><span>Country</span><select name="country"><option value="">All countries</option>' + cs.map(c => '<option value="' + esc(c) + '">' + esc(countryName(c)) + '</option>').join('') + '</select></label>' : '');
  for (const el of f.querySelectorAll('[name]')) el.value = F[el.name] || el.value;
  return f;
}
function card(t, suggested) {
  const a = h(suggested ? 'article' : 'a', 'trip-card' + (suggested ? ' trip-card--sugg' : ''));
  if (!suggested) a.href = '?id=' + encodeURIComponent(t.id);
  const days = tripDays(t), cc = t.countries || [];
  const link = suggested ? '<a class="trip-card__name" href="?id=' + encodeURIComponent(t.id) + '">' + esc(t.name || 'Trip') + '</a>' : '<span class="trip-card__name">' + esc(t.name || 'Trip') + '</span>';
  a.innerHTML = '<div class="trip-card__map" data-thumb="' + esc(t.id) + '"><span class="trip-card__ph">' + icon('route', 'ic24') + '</span></div>' +
    '<div class="trip-card__b"><h3 class="trip-card__t">' + link + '</h3><p class="trip-card__d">' + esc(tripDates(t)) + '</p>' +
    '<div class="trip-card__row"><span class="trip-card__km">' + km(t.km) + ' km</span><span class="trip-card__meta">' +
    (cc.length ? '<span title="' + esc(cc.map(countryName).join(', ')) + '">' + plural(cc.length, 'country', 'countries') + '</span>' : '') + '<span>' + plural(days, 'day') + '</span></span></div>' +
    modeChips(t.by_mode, 'trip-card__chips') + '</div>';
  if (suggested) {
    const acts = h('div', 'trip-card__acts');
    const save = h('button', 'btn sm primary', icon('bookmark') + ' Save trip'); save.type = 'button';
    save.setAttribute('aria-label', 'Save ' + (t.name || 'trip') + ', ' + tripDates(t));
    save.onclick = async () => {
      save.disabled = true; save.innerHTML = 'Saving…';
      try { const s = await saveSuggestion(t); sessionStorage.setItem('trace.trips.flash', JSON.stringify({ text: 'Saved “' + (t.name || 'Trip') + '”.' })); go('?id=' + encodeURIComponent(s.id)); }
      catch (e) { save.disabled = false; save.innerHTML = icon('bookmark') + ' Save trip'; toast(e.message); }
    };
    const v = h('a', 'btn sm', 'View'); v.href = '?id=' + encodeURIComponent(t.id);
    acts.append(save, v); a.querySelector('.trip-card__b').append(acts);
  }
  return a;
}
function suggestedSection(list) {
  const sec = h('section', 'trips-sugg'); sec.setAttribute('aria-labelledby', 'sugg-t');
  sec.innerHTML = '<div class="trips-sugg__hd"><h2 class="trips-h2" id="sugg-t">' + icon('sparkles', 'ic20') + 'Suggested trips <span class="dw-badge">' + list.length + '</span></h2>' +
    '<p class="muted">Trace found these: two or more nights in a row more than 50 km from home. Save the ones that were trips.</p></div>';
  const g = h('div', 'trips-grid'); for (const t of list) g.append(card(t, true));
  sec.append(g);
  return sec;
}
/* thumbnails: fetch the trip's journeys when the card scrolls into view */
const thumbIO = 'IntersectionObserver' in window ? new IntersectionObserver(es => { for (const e of es) if (e.isIntersecting) { thumbIO.unobserve(e.target); drawThumb(e.target); } }, { rootMargin: '200px' }) : null;
function lazyThumbs(root) { for (const el of root.querySelectorAll('[data-thumb]:not([data-done])')) { el.dataset.done = '1'; if (thumbIO) thumbIO.observe(el); else drawThumb(el); } }
async function drawThumb(el) {
  try {
    const t = await detail(el.dataset.thumb);
    const js = normJourneys(t.journeys);
    const keys = (t.days || []).map(d => d.date).sort();
    const pal = dayPalette(keys.length), colors = new Map(keys.map((k, i) => [k, pal[i]]));
    const st = (t.stays || []).slice().sort((p, q) => (Date.parse(q.t1) - Date.parse(q.t0)) - (Date.parse(p.t1) - Date.parse(p.t0)))[0];
    const svg = thumbSVG(js, colors, st ? [st.lon, st.lat] : null);
    el.innerHTML = svg || '<span class="trip-card__ph"><span>No journeys recorded</span></span>';
  } catch { el.innerHTML = '<span class="trip-card__ph"><span>Preview unavailable</span></span>'; }
}

/* ---------------------------------------------------------------- trip page (trips/show) */
async function showView(id) {
  busy(true);
  let t;
  try { t = await detail(id); }
  catch (e) {
    busy(false); view.innerHTML = '';
    if (e.status === 404) { view.append(head('Trip not found', [backBtn()]), h('div', 'dw-empty', '<h3>This trip does not exist</h3><p>It may have been deleted.</p><div class="acts"><a class="btn" href="./">Back to trips</a></div>')); return; }
    view.append(head('Trip', [backBtn()]), failBox(e, () => showView(id))); return;
  }
  busy(false);
  const suggested = t.source === 'suggested' || String(t.id).startsWith('s-');
  document.title = (t.name || 'Trip') + ' · Trips · Trace';
  const journeys = normJourneys(t.journeys);
  const keys = (t.days || []).map(d => d.date).sort();
  const pal = dayPalette(keys.length), colors = new Map(keys.map((k, i) => [k, pal[i]]));
  const a = Date.parse(t.t0), b = Date.parse(t.t1), d0 = dayKeyOf(a), d1 = dayKeyOf(b);
  view.innerHTML = '';
  const lay = h('div', 'trip-layout');
  const mapBox = h('div', 'trip-map'); mapBox.innerHTML = '<div class="trip-map__c" id="tmap" role="region" aria-label="Map of the trip"></div>' +
    '<button type="button" class="trip-map__fit" id="tfit" title="Fit the whole trip (F)" aria-label="Fit the whole trip" aria-keyshortcuts="F">' + icon('maximize') + '</button>' +
    (journeys.length ? '' : '<div class="trip-map__none" role="status">' + icon('route', 'ic24') + '<p><b>No journeys recorded</b></p><p class="muted">Nothing moved between these dates.</p></div>');
  const panel = h('div', 'trip-panel');
  // header: name + actions
  const acts = [];
  const mapA = h('a', 'btn sm icon', icon('map')); mapA.href = `/?start=${d0}&end=${d1}&view=custom`; mapA.title = 'Open in map'; mapA.setAttribute('aria-label', 'Open these days on the map'); acts.push(mapA);
  acts.push(downloadMenu(d0, d1));
  if (suggested) {
    const s = h('button', 'btn sm primary', icon('bookmark') + ' Save trip'); s.type = 'button';
    s.onclick = async () => { s.disabled = true; try { const n = await saveSuggestion(t); sessionStorage.setItem('trace.trips.flash', JSON.stringify({ text: 'Saved “' + (t.name || 'Trip') + '”.' })); go('?id=' + encodeURIComponent(n.id)); } catch (e) { s.disabled = false; toast(e.message); } };
    acts.push(s);
  } else {
    const e = h('a', 'btn sm icon', icon('square-pen')); e.href = '?id=' + encodeURIComponent(t.id) + '&edit=1'; e.title = 'Edit trip'; e.setAttribute('aria-label', 'Edit trip'); acts.push(e);
    const del = h('button', 'btn sm icon danger', icon('trash-2')); del.type = 'button'; del.title = 'Delete trip'; del.setAttribute('aria-label', 'Delete trip');
    del.onclick = () => confirmDelete(t); acts.push(del);
  }
  const hd = h('div', 'trip-hd');
  hd.innerHTML = (suggested ? '<p class="trip-kicker">' + icon('sparkles') + 'Suggested trip, not saved yet</p>' : '') +
    '<div class="trip-hd__top"><h1>' + esc(t.name || 'Trip') + '</h1><div class="trip-hd__a"></div></div>' +
    '<p class="trip-hd__dates">' + esc(tripDates(t)) + ' <span class="faint">· ' + esc(fmtTime(a)) + ' to ' + esc(fmtTime(b)) + '</span></p>' +
    '<p class="trip-hd__line">' + km(t.km) + ' km <span aria-hidden="true">·</span> ' + plural(tripDays(t), 'day') + ' <span aria-hidden="true">·</span> ' +
      (t.places != null ? plural(t.places, 'place') + ' <span aria-hidden="true">·</span> ' : '') +
      ((t.countries || []).length ? plural(t.countries.length, 'country', 'countries') : '<span class="faint">—</span>') + '</p>' +
    ((t.countries || []).length ? '<div class="trip-hd__cc">' + t.countries.map(c => '<span class="dw-badge"><span class="dw-cc">' + esc(c) + '</span>' + esc(countryName(c)) + '</span>').join('') + '</div>' : '') +
    modeChips(t.by_mode, 'trip-hd__modes');
  for (const x of acts) hd.querySelector('.trip-hd__a').append(x);
  panel.append(hd);
  // toolbar
  const tb = h('div', 'trip-tools');
  const all = h('button', 'btn sm', icon('chevron-down') + ' <span>Show all days</span>'); all.type = 'button'; all.setAttribute('aria-pressed', 'false');
  tb.append(all); panel.append(tb);
  // days accordion
  const acc = h('div', 'trip-days'); acc.setAttribute('aria-label', 'Days');
  const byDay = groupByDay(t, journeys, keys);
  for (const k of keys) acc.append(dayRow(k, t.days.find(d => d.date === k), byDay[k], colors.get(k)));
  panel.append(acc);
  if (t.note) { const n = h('section', 'trip-notes'); n.innerHTML = '<h2>Trip notes</h2><p></p>'; n.querySelector('p').textContent = t.note; panel.append(n); }
  const back = h('div', 'trip-back'); back.append(backBtn()); panel.append(back);
  lay.append(mapBox, panel); view.append(lay);

  // map
  let tm = null;
  try { tm = await new TripMap($('#tmap'), { onDayClick: k => openDay(k, true) }).init(); tm.setData(journeys, colors); }
  catch (e) { console.warn('map', e); $('#tmap').innerHTML = '<p class="trip-map__err">The map could not start.</p>'; }
  $('#tfit').onclick = () => { if (tm) { closeAll(); tm.selectDay(null); } };
  function closeAll() { for (const d of acc.querySelectorAll('details')) d.open = false; }
  function openDay(k, fromMap) {
    const d = acc.querySelector('details[data-day="' + k + '"]'); if (!d) return;
    for (const x of acc.querySelectorAll('details')) if (x !== d) x.open = false;
    d.open = true; if (fromMap) d.scrollIntoView({ block: 'nearest', behavior: matchMedia('(prefers-reduced-motion: reduce)').matches ? 'auto' : 'smooth' });
  }
  acc.addEventListener('toggle', e => {
    const d = e.target; if (!(d instanceof HTMLDetailsElement) || all.getAttribute('aria-pressed') === 'true') return;
    if (d.open) { for (const x of acc.querySelectorAll('details')) if (x !== d && x.open) x.open = false; if (tm) tm.selectDay(d.dataset.day); }
    else if (!acc.querySelector('details[open]') && tm) tm.selectDay(null);
  }, true);
  all.onclick = () => {
    const on = all.getAttribute('aria-pressed') !== 'true';
    all.setAttribute('aria-pressed', String(on)); all.querySelector('span').textContent = on ? 'Collapse all days' : 'Show all days';
    for (const d of acc.querySelectorAll('details')) d.open = on;
    if (tm) tm.selectDay(null);
    if (!on) closeAll();
  };
  document.addEventListener('keydown', e => {
    if (e.target.closest('input,textarea,select,[contenteditable]') || e.metaKey || e.ctrlKey || e.altKey) return;
    if ((e.key === 'f' || e.key === 'F') && tm) { closeAll(); tm.selectDay(null); }
    if (e.key === 'Escape' && acc.querySelector('details[open]')) { closeAll(); if (tm) tm.selectDay(null); }
  });
}
function backBtn() { const a = h('a', 'btn sm ghost', icon('arrow-left') + ' Back to trips'); a.href = './'; return a; }
function downloadMenu(d0, d1) {
  const w = h('details', 'dw-dd');
  w.innerHTML = '<summary class="btn sm icon" title="Download the trip" aria-label="Download the trip">' + icon('download') + '</summary>' +
    '<div class="dw-dd__menu" role="menu">' +
    ['gpx', 'geojson', 'csv'].map(f => '<a role="menuitem" href="/api/export?start=' + d0 + '&end=' + d1 + '&format=' + f + '&layer=track" download>' + f.toUpperCase() + '</a>').join('') + '</div>';
  w.addEventListener('keydown', e => { if (e.key === 'Escape') { w.open = false; w.querySelector('summary').focus(); } });
  document.addEventListener('click', e => { if (!w.contains(e.target)) w.open = false; });
  return w;
}
/* stays and journeys of each local day, inside the trip */
function groupByDay(t, journeys, keys) {
  const a = Date.parse(t.t0), b = Date.parse(t.t1), out = Object.fromEntries(keys.map(k => [k, []]));
  for (const j of journeys) { const k = j.day; if (out[k]) out[k].push({ type: 'journey', t0: j.t0, t1: j.t1, j }); }
  for (const s of t.stays || []) {
    const s0 = Math.max(a, Date.parse(s.t0)), s1 = Math.min(b, Date.parse(s.t1));
    for (const k of keys) {
      const ds = londonMidnight(k), de = londonMidnight(shiftKey(k, 1));
      if (s1 > ds && s0 < de) out[k].push({ type: 'stay', t0: Date.parse(s.t0), t1: Date.parse(s.t1), s });
    }
  }
  for (const k of keys) out[k].sort((x, y) => x.t0 - y.t0);
  return out;
}
const londonMidnight = k => localToUtc(k + 'T00:00');
function stayName(n) { return !n ? 'Unnamed place' : n === 'home' ? 'Home' : n; }
function dayRow(k, d, items, color) {
  const det = h('details', 'trip-day'); det.dataset.day = k;
  const js = items.filter(x => x.type === 'journey');
  // Dawarich shows the first and last point of the day: here the first journey's start and the last journey's end
  const first = js.length ? Math.max(js[0].t0, londonMidnight(k)) : null;
  const last = js.length ? Math.min(Math.max(...js.map(x => x.t1)), londonMidnight(shiftKey(k, 1)) - 60000) : null;
  const dkm = d ? d.km : 0;
  det.innerHTML = '<summary><span class="trip-day__dot" style="background:' + (dkm > 0 || js.length ? color : 'color-mix(in srgb,var(--text) 30%,transparent)') + '"></span>' +
    '<span class="trip-day__date">' + esc(fmtKey(k, { weekday: 'short', day: 'numeric', month: 'short' })) + '</span>' +
    (js.length ? '<span class="trip-day__span">' + fmtTime(first) + ' – ' + fmtTime(last) + '</span>' : '') +
    '<span class="trip-day__km">' + (dkm > 0 ? (dkm < 1 ? '< 1 km' : km(dkm) + ' km') : (items.length ? 'No journeys' : 'No data')) + '</span>' + icon('chevron-down', 'ic16 trip-day__chev') + '</summary>';
  const body = h('div', 'trip-day__b');
  if (!items.length) body.innerHTML = '<p class="faint">Nothing recorded this day.</p>';
  else {
    const ul = h('ol', 'trip-ev');
    for (const x of items) {
      const li = h('li', 'trip-ev__i trip-ev__i--' + x.type);
      if (x.type === 'stay') {
        const crosses = dayKeyOf(x.t0) !== k || dayKeyOf(x.t1) !== k;
        li.innerHTML = '<span class="trip-ev__ic">' + icon('map-pin') + '</span><span class="trip-ev__t"><b>' + esc(stayName(x.s.name)) + '</b><span>' +
          (crosses ? esc(fmtDateTime(x.t0)) + ' to ' + esc(fmtDateTime(x.t1)) : fmtTime(x.t0) + ' – ' + fmtTime(x.t1)) + ' · ' + dur((x.t1 - x.t0) / 60000) + '</span></span>';
      } else {
        const ms = Object.entries(x.j.modes || {}).map(([m, v]) => [normMode(m), v]).filter(([m]) => m !== 'unknown').sort((p, q) => q[1] - p[1]);
        const m0 = (ms[0] || ['unknown'])[0];
        li.style.setProperty('--mc', 'var(--m-' + m0 + ')');
        li.innerHTML = '<span class="trip-ev__ic">' + icon(MODE_ICON[m0] || 'route') + '</span><span class="trip-ev__t"><b>' + (ms.length ? ms.map(([m, v]) => MODE_LABEL[m] + ' ' + km(v) + ' km').join(', ') : km(x.j.km) + ' km') + '</b><span>' +
          fmtTime(x.t0) + ' – ' + (dayKeyOf(x.t1) !== k ? esc(fmtDateTime(x.t1)) : fmtTime(x.t1)) + ' · ' + dur((x.t1 - x.t0) / 60000) + '</span></span>';
      }
      ul.append(li);
    }
    body.append(ul);
  }
  const open = h('a', 'btn sm ghost', icon('map') + ' Open this day on the map'); open.href = '/?date=' + k; body.append(open);
  det.append(body);
  return det;
}
function confirmDelete(t) {
  const dlg = $('#confirm');
  $('#confirm-t').textContent = 'Delete “' + (t.name || 'this trip') + '”?';
  if (typeof dlg.showModal !== 'function') { if (confirm('Delete this trip?')) doDelete(t); return; }
  dlg.returnValue = ''; dlg.showModal();
  dlg.onclose = () => { if (dlg.returnValue === 'ok') doDelete(t); };
}
async function doDelete(t) {
  try { await postJSON('trips/' + encodeURIComponent(t.id), { deleted: true });
    sessionStorage.setItem('trace.trips.flash', JSON.stringify({ text: 'Deleted “' + (t.name || 'Trip') + '”.', undo: t.id })); go('./'); }
  catch (e) { toast(e.message); }
}

/* ---------------------------------------------------------------- form (trips/_form, new + edit) */
async function formView(id) {
  let t = null;
  busy(true);
  if (id) { try { t = await detail(id); } catch (e) { busy(false); view.innerHTML = ''; view.append(head('Edit trip', [backBtn()]), failBox(e, () => formView(id))); return; } }
  busy(false);
  const pre = { name: qs.get('name') || '', t0: qs.get('t0'), t1: qs.get('t1') };
  const now = Date.now();
  const v0 = t ? Date.parse(t.t0) : pre.t0 ? Date.parse(pre.t0) : localToUtc(shiftKey(todayKey(), -2) + 'T09:00');
  const v1 = t ? Date.parse(t.t1) : pre.t1 ? Date.parse(pre.t1) : Math.min(now, localToUtc(todayKey() + 'T18:00'));
  const title = t ? 'Edit trip' : 'New trip';
  document.title = title + ' · Trips · Trace';
  view.innerHTML = '';
  const lay = h('div', 'trip-layout trip-layout--form');
  lay.innerHTML = '<div class="trip-map"><div class="trip-map__c" id="tmap" role="region" aria-label="Map preview of the chosen dates"></div><p class="trip-map__cap" id="fcap" role="status"></p></div>' +
    '<div class="trip-panel"><form class="trip-form" id="tform" novalidate>' +
      '<h1>' + title + '</h1>' +
      '<div class="dw-alert dw-alert--err" id="ferr" role="alert" hidden></div>' +
      '<div class="f"><label for="f-name">Name</label><input id="f-name" name="name" required maxlength="120" autocomplete="off" placeholder="Lisbon, Summer by the sea, Alps by bike…"></div>' +
      '<div class="f"><label for="f-t0">Started at</label><input id="f-t0" name="t0" type="datetime-local" required aria-describedby="f-tz"></div>' +
      '<div class="f"><label for="f-t1">Ended at</label><input id="f-t1" name="t1" type="datetime-local" required aria-describedby="f-tz"><p class="faint f-hint" id="f-tz">local time.</p></div>' +
      '<div class="f"><label for="f-note">Description</label><textarea id="f-note" name="note" rows="6" placeholder="What the trip was, who you went with…"></textarea></div>' +
      '<div class="f-acts"><button class="btn primary" type="submit">' + (t ? 'Update trip' : 'Create trip') + '</button><a class="btn ghost" href="' + (t ? '?id=' + encodeURIComponent(t.id) : './') + '">Cancel</a></div>' +
    '</form></div>';
  view.append(lay);
  const f = $('#tform');
  f.name.value = t ? t.name : pre.name; f.t0.value = utcToLocalInput(v0); f.t1.value = utcToLocalInput(v1); f.note.value = t ? (t.note || '') : '';
  f.name.focus();
  // map preview: the journeys between the chosen dates, from /match per day (31 days at most)
  let tm = null, tok = 0;
  try { tm = await new TripMap($('#tmap')).init(); } catch (e) { console.warn('map', e); }
  const preview = async () => {
    const a = localToUtc(f.t0.value), b = localToUtc(f.t1.value), cap = $('#fcap'), my = ++tok;
    if (!(a < b)) { cap.textContent = 'Pick an end after the start to see the journeys.'; if (tm) tm.setData([], new Map()); return; }
    const keys = keysBetween(dayKeyOf(a), dayKeyOf(b));
    if (keys.length > 31) { cap.textContent = 'Preview shows up to 31 days; the trip itself can be longer.'; keys.length = 31; } else cap.textContent = 'Loading journeys…';
    const res = await Promise.all(keys.map(k => getJSON('match?date=' + k).catch(() => null)));
    if (my !== tok) return;
    const seen = new Set(), list = [];
    for (const r of res) for (const j of (r && r.journeys) || []) if (!seen.has(j.id) && Date.parse(j.t1) > a && Date.parse(j.t0) < b) { seen.add(j.id); list.push(j); }
    const js = normJourneys(list), dk = [...new Set(js.map(j => j.day))].sort(), pal = dayPalette(dk.length);
    if (tm) { tm.setData(js, new Map(dk.map((k, i) => [k, pal[i]]))); if (js.length) tm.fit(); }
    const sum = list.reduce((s, j) => s + (j.km || 0), 0);
    if (!(keys.length > 31)) cap.textContent = js.length ? plural(js.length, 'journey') + ', ' + km(sum) + ' km between these times' : 'No journeys recorded between these times.';
  };
  let pt; for (const el of [f.t0, f.t1]) el.addEventListener('change', () => { clearTimeout(pt); pt = setTimeout(preview, 250); });
  if (tm) { if (tm.map.loaded()) preview(); else tm.map.once('load', preview); } else preview();
  f.addEventListener('submit', async e => {
    e.preventDefault();
    const err = $('#ferr'), msgs = [];
    const name = f.name.value.trim(), a = localToUtc(f.t0.value), b = localToUtc(f.t1.value);
    for (const el of [f.name, f.t0, f.t1]) el.removeAttribute('aria-invalid');
    if (!name) { msgs.push('Give the trip a name.'); f.name.setAttribute('aria-invalid', 'true'); }
    if (!(a > 0)) { msgs.push('Started at needs a date and time.'); f.t0.setAttribute('aria-invalid', 'true'); }
    if (!(b > 0)) { msgs.push('Ended at needs a date and time.'); f.t1.setAttribute('aria-invalid', 'true'); }
    if (a > 0 && b > 0 && b <= a) { msgs.push('The end must be after the start.'); f.t1.setAttribute('aria-invalid', 'true'); }
    if (msgs.length) { showErr(msgs); return; }
    err.hidden = true;
    const body = { name, t0: new Date(a).toISOString().replace('.000Z', 'Z'), t1: new Date(b).toISOString().replace('.000Z', 'Z'), note: f.note.value.trim() };
    const btn = f.querySelector('[type=submit]'); btn.disabled = true;
    try {
      const r = await postJSON(t ? 'trips/' + encodeURIComponent(t.id) : 'trips', body);
      sessionStorage.setItem('trace.trips.flash', JSON.stringify({ text: t ? 'Trip updated.' : 'Trip created.' }));
      go('?id=' + encodeURIComponent((r && r.trip && r.trip.id) || (t && t.id)));
    } catch (x) { btn.disabled = false; showErr([x.message]); }
    function showErr(list) {
      err.innerHTML = icon('info', 'ic20') + '<div><p><b>' + (list.length === 1 ? 'One thing to fix' : list.length + ' things to fix') + '</b></p><ul>' + list.map(m => '<li>' + esc(m) + '</li>').join('') + '</ul></div>';
      err.hidden = false; (f.querySelector('[aria-invalid=true]') || err).focus();
    }
  });
}

/* ---------------------------------------------------------------- route */
if (qs.get('new')) formView(null);
else if (qs.get('id') && qs.get('edit')) formView(qs.get('id'));
else if (qs.get('id')) showView(qs.get('id')).then(() => {
  const flash = sessionStorage.getItem('trace.trips.flash');
  if (flash) { sessionStorage.removeItem('trace.trips.flash'); try { toast(JSON.parse(flash).text); } catch {} }
});
else listView();
