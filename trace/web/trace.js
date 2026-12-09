/* Trace UI: location history on a map, in Dawarich's UI. Map (MapLibre, offline Protomaps basemap) + side panel.
   Every time shown is formatted in the server's time zone (TRACE_TZ), whatever the browser reports.
   Map layers, replay and the stay card are Dawarich's own modules (vendored in ./dw, AGPL-3.0) behind ./dw/adapter;
   the panel is Dawarich's timeline feed (Day) and range diary (Week / Month / Custom), ported in feed.js and styled
   by Dawarich's stylesheet (dw/css). Map controls follow Dawarich's button cluster + layers / settings panels.
   This file owns the page: state, data loading, selection, map wiring, URL, keys, bottom sheet. */
import { TraceClient, TRIP_MODE } from './dw/adapter/trace_client.js';
import { Calendar, periodOf, shiftPeriod, addDays, daysBetween, renderAllTime } from './range.js';
import { PlacesPanel } from './places.js';
import { renderDay, renderRange, updateDiaryDay, entryList, modeChips, factsLine, periodLabel, weekdayMonthDay, stayName, fmtKm, MODES, MODE_LABEL, MODE_ICON, icon, durShort, UNITS } from './feed.js';
import { settings } from './settings/store.js';
import { renderSections, resetButton, keysOf, speedGradient } from './settings/fields.js';
import { mountNav, setShortcuts } from './shell/nav.js';
const API = '/api/';          // one place for the data base URL
import { TZ, BASEMAP } from '/shell/config.js';
import { newMap, libOf } from '/shell/maplib.js';
const client = new TraceClient(API);
const $ = s => document.querySelector(s);
const css = n => getComputedStyle(document.documentElement).getPropertyValue(n).trim();
const store = { get(k) { try { return localStorage.getItem(k); } catch { return null; } },
                set(k, v) { try { localStorage.setItem(k, v); } catch {} } };
const phone = () => matchMedia('(max-width: 760px)').matches;
const reducedMotion = () => matchMedia('(prefers-reduced-motion: reduce)').matches;

/* ---------- map library + Dawarich modules (tolerant of the v4 UMD build used in tests; without WebGL the 2D
   stand-in from /shell/maplib.js, same API, see dw/adapter/maplibre-gl.js) ---------- */
let DW = null, maplibregl = null;
try { DW = await import('./dw/adapter/map_bundle.js'); maplibregl = DW.maplibregl; } catch (e) { console.warn('map modules', e); maplibregl = window.maplibregl || null; }
if (maplibregl && window.pmtiles) { try { maplibregl.addProtocol('pmtiles', new pmtiles.Protocol().tile); } catch (e) {} }

/* ---------- time helpers (local) ---------- */
const dayKey = ms => new Date(ms).toLocaleDateString('en-CA', { timeZone: TZ });
const todayKey = () => dayKey(Date.now());
function offsetMs(utc) {
  const p = Object.fromEntries(new Intl.DateTimeFormat('en-GB', { timeZone: TZ, hourCycle: 'h23', year: 'numeric', month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', second: '2-digit' })
    .formatToParts(new Date(utc)).map(x => [x.type, x.value]));
  return Date.UTC(+p.year, +p.month - 1, +p.day, +p.hour, +p.minute, +p.second) - Math.floor(utc / 1000) * 1000;
}
function dayStart(key) { const [y, m, d] = key.split('-').map(Number); const g = Date.UTC(y, m - 1, d); return g - offsetMs(g - offsetMs(g)); }
function shiftDay(key, n) { const [y, m, d] = key.split('-').map(Number); return new Date(Date.UTC(y, m - 1, d + n)).toISOString().slice(0, 10); }
const validKey = k => /^\d{4}-\d{2}-\d{2}$/.test(k || '') && !isNaN(Date.parse(k));
const dayEnd = key => dayStart(shiftDay(key, 1));

/* ---------- settings (Dawarich's settings panel; shared with /settings/ through settings/store.js) ---------- */
const POINT_SCALE = { small: .7, medium: 1, large: 1.6 };
const styleFrom = v => ({ color: v.route_color_mode, trackColor: v.track_color, width: Math.min(8, Math.max(1, +v.route_width || 3)), opacity: v.route_opacity,
  speedScale: v.speed_color_scale, flights: v.layer_flights, pointScale: POINT_SCALE[v.point_size] || 1, markGuessed: !!v.mark_guessed_routes });
const LAYER_KEY = { routes: 'layer_routes', raw: 'layer_points', flights: 'layer_flights', visits: 'layer_visits', places: 'layer_places', heat: 'layer_heatmap',
  notes: 'layer_notes', hex: 'layer_hexagons', fog: 'layer_fog', scratch: 'layer_scratch' };
const MORE = ['notes', 'hex', 'fog', 'scratch'];
const layersFrom = v => Object.fromEntries(Object.entries(LAYER_KEY).map(([n, k]) => [n, !!v[k]]));
UNITS.mi = settings.get('distance_unit') === 'mi';

/* ---------- state ---------- */
const S = { scope: 'day', panel: 'time', range: null, date: null, tl: null, track: null, match: null, items: [], sel: null, token: 0,
            groups: [], visitsFC: null, pts: [], journeys: [], rawFC: null, replayPts: [], mapReady: false, failed: false,
            rangeJourneys: [], openDay: null, rangeStats: null, style: styleFrom(settings.all()), on: layersFrom(settings.all()), tab: 'timeline', panelOpen: true, autoDay: null };
S.heatAll = settings.get('heatmap_scope') !== 'view'; S.heatForced = false;
const el = { panel: $('#panel'), feed: $('#feed'), legend: $('#legend'), replaytog: $('#replaytog') };
function h(tag, cls, text) { const e = document.createElement(tag); if (cls) e.className = cls; if (text != null) e.textContent = text; return e; }
const saveLayers = () => settings.set(Object.fromEntries(Object.entries(LAYER_KEY).filter(([n]) => n !== 'heat' || !S.heatForced).map(([n, k]) => [k, !!S.on[n]])));

/* ---------- map ---------- */
let map = null, dl = null, xl = null, ml = null, replay = null, popup = null, declut = null, scaleCtl = null;
const EMPTY = { type: 'FeatureCollection', features: [] };
const FLAVORS = ['light', 'dark', 'white', 'grayscale', 'black'];
function flavor_() {
  const st = settings.get('map_style');
  if (FLAVORS.includes(st)) return st;
  return (window.Shell ? Shell.dark() : matchMedia('(prefers-color-scheme: dark)').matches) ? 'dark' : 'light';
}
function baseStyle() {
  const flavor = window.trace_flavor = flavor_();
  const base = new URL('/lib/', location.href).href;
  if (window.pmtiles && window.basemaps && BASEMAP) {
    return { version: 8, glyphs: base + 'fonts/{fontstack}/{range}.pbf', sprite: base + 'sprites/v4/' + flavor, ...(settings.get('globe_projection') ? { projection: { type: 'globe' } } : {}),
      sources: { protomaps: { type: 'vector', url: 'pmtiles://' + BASEMAP,
        attribution: '© OpenStreetMap contributors · Protomaps' } },
      layers: basemaps.layers('protomaps', basemaps.namedFlavor(flavor), { lang: 'en' }) };
  }
  return { version: 8, sources: {}, layers: [{ id: 'bg', type: 'background', paint: { 'background-color': css('--surface-2') || '#eee' } }] };
}
const modeColour = m => css('--m-' + (MODES.includes(m) ? m : 'raw')) || '#888';
/* literal colours for MapLibre paint (it cannot read CSS variables) */
function colours() {
  return { walk: modeColour('walk'), cycle: modeColour('cycle'), drive: modeColour('drive'), train: modeColour('train'), flight: modeColour('flight'),
    raw: modeColour('raw'), unknown: modeColour('raw'), casing: css('--surface-1') || '#fff', accent: css('--accent') || '#2563eb', now: css('--now') || css('--accent') || '#e11d48',
    selBorder: ['dark', 'black'].includes(window.trace_flavor) ? { color: '#ffffff', opacity: .3, width: 9 } : null };
}
function extraColours() {
  /* places are ink, not a colour: colour on this map means how you travelled, and nothing else */
  const ink = () => css('--text') || '#1a1916';
  return { seq: [1, 2, 3, 4, 5].map(i => css('--seq' + i) || '#1a1916'), accent: css('--accent') || ink(), home: ink(), place: ink(),
    street: css('--text-3') || '#7e7a71', casing: css('--surface-1') || '#fff', now: css('--now') || '#bf3f12' };
}
async function initMap() {
  if (!maplibregl || !DW) { $('#map').textContent = 'Map library not available.'; return; }
  // no maxBounds: trips abroad (a flight day) must stay reachable; a regional basemap simply has no detail there
  map = await newMap(maplibregl, { container: 'map', style: baseStyle(), center: [0, 20], zoom: 1.5, minZoom: 1,   // 1: all time across continents must fit a phone's width
    attributionControl: { compact: true }, dragRotate: false, pitchWithRotate: false });
  if (libOf(map, maplibregl) !== maplibregl) { maplibregl = libOf(map, maplibregl); DW.useLib(maplibregl); }   // WebGL failed to start: 2D from here on
  map.touchZoomRotate.disableRotation();
  map.addControl(new maplibregl.NavigationControl({ showCompass: false }), 'top-right');
  scaleCtl = new maplibregl.ScaleControl({ unit: settings.get('distance_unit') === 'mi' ? 'imperial' : 'metric' });
  map.addControl(scaleCtl, 'bottom-right');
  // no basemap configured on the server: say so, so a plain map does not look broken
  if (!BASEMAP) {
    const cover = document.createElement('div'); cover.className = 'map-cover'; cover.setAttribute('role', 'status');
    cover.textContent = 'No basemap set up (README, Basemap)'; $('#mapwrap').append(cover);
  }
  popup = new DW.VisitPopup(map, { onClose: () => { if (S.sel && S.sel.type === 'stay') select(null); } });
  dl = new DW.DayLayers(map, {
    colors: colours, style: () => S.style,
    onRouteClick: p => {
      if (S.scope !== 'day') { rangeLineClick(p); return; }
      const it = itemForWindow(p.t0, p.t1, S.items); if (it) select(it, { fit: false, scroll: true });
    },
    onVisitClick: id => { const g = S.groups.find(x => x.id === id); if (g) select(g.items.includes(S.sel) ? null : g.items[0], { fit: true, scroll: true }); },
  });
  replay = new DW.DayReplay({ map, root: $('#replay'), toggleBtn: el.replaytog, unit: () => settings.get('distance_unit'),
    getMarkerLayer: () => dl.layers && dl.layers.replay, getPoints: () => S.replayPts, getDay: () => S.date,
    onPlayhead: playhead, onPlayState: on => { $('#replay').classList.toggle('is-playing', on); },
    onOpenChange: v => { el.replaytog.classList.toggle('map-button-cluster__btn--active', v); $('#mapwrap').classList.toggle('replaying', v);
      if (phone()) { if (v) { sheetBefore = sheet.cur(); sheet.set('s-peek'); } else if (sheetBefore) { sheet.set(sheetBefore); sheetBefore = null; } } } });
  xl = new DW.ExtraLayers(map, { colors: extraColours, onPlaceClick: key => openPlace(key) });
  ml = new DW.MoreLayers(map, { beforeLines: () => ['heatmap', 'trace-tiles-thin', 'trace-route-thin'].find(id => map.getLayer(id)),
    periodText: () => S.scope === 'all' ? ' (all time)' : S.scope === 'day' ? ' this day' : ' this ' + VIEW_NOUN[S.scope],
    openDay: key => go(key) });
  // labels never pile up: visit labels first (longest stay wins), then saved-place labels (most visits)
  declut = DW.autoDeclutter(map, () => [
    { mgr: dl.layers && dl.layers.visits && dl.layers.visits.labels, prio: f => 1e12 + DW.byStay(f) },
    { mgr: xl.layers && xl.layers.places && xl.layers.places.labels, prio: f => ((f.properties || {}).sel ? 2e12 : 0) + DW.byStay(f) }],
    () => [el.panel, document.querySelector('.map-button-cluster'), document.querySelector('.maplibregl-ctrl-top-right'), $('#period')]);
  if (window.ResizeObserver) new ResizeObserver(() => declut.queue()).observe(el.panel);   // sheet dragged: labels under it change
  el.panel.addEventListener('transitionend', () => declut.queue());
  map.on('style.load', () => {
    S.mapReady = true;
    dl.setRaw(S.on.raw); dl.setRoutes(S.on.routes); dl.setVisits(S.on.visits);
    dl.mount(); xl.mount(); xl.showPlaces(S.on.places || S.panel === 'places'); xl.showHeat(S.on.heat);
    ml.mount(); for (const n of MORE) ml.show(n, !!S.on[n]);
    setMapData(); reflectSelection(); if (replay) replay.remount();
    applyBase(); applyProjection();
  });
  // the basemap names a few POI icons its sprite lacks (e.g. "townhall"): give them an empty image instead of a console warning
  const blank = id => { if (!map.hasImage(id)) map.addImage(id, { width: 1, height: 1, data: new Uint8Array(4) }); };
  if (typeof map.setMissingStyleImageResolver === 'function') map.setMissingStyleImageResolver(blank);
  else map.on('styleimagemissing', e => blank(e.id));
  map.on('error', e => { if (e && e.error && !/pmtiles|sprite|glyph|tile|Failed to fetch|404/i.test(String(e.error.message || e.error))) console.warn('map', e.error); });
}
let sheetBefore = null;
function setMapData() {
  if (!dl || !S.mapReady || !dl.layers) return;
  const hide = S.panel === 'places';   // the Places view shows the places, not the lines
  if (S.scope === 'day') { dl.setTiles(null); dl.setData({ journeys: hide ? [] : S.journeys, raw: hide ? EMPTY : S.rawFC || EMPTY, visits: hide ? EMPTY : S.visitsFC || EMPTY }); }
  else {
    // ranges draw from the route vector tiles; S.rangeJourneys holds only an opened day's /match (selection highlight)
    dl.setTiles(S.holdTiles ? null : rangeTileURL(), { hidden: hide });
    dl.setData({ journeys: hide ? [] : S.rangeJourneys, raw: EMPTY, visits: hide ? EMPTY : S.visitsFC || EMPTY });
  }
  legend();
  if (declut) declut.queue();
}
/* "routes drawn": the route source (day: GeoJSON, ranges: tiles) and every tile on screen loaded, camera still.
   Kept in window.traceDrawn {what, ms since navigation} for the speed checks in README (no 'idle' event: the live
   dot's pulse keeps the map repainting). */
let drawSeq = 0;
function markDrawn(what) {
  if (!map) return;
  const seq = ++drawSeq;
  const check = () => {
    if (seq !== drawSeq) { map.off('render', check); return; }
    const src = S.scope === 'day' ? 'trace-route-source' : 'trace-tiles-source';
    let ok = false; try { ok = !!map.getSource(src) && map.isSourceLoaded(src) && map.areTilesLoaded() && !map.isMoving(); } catch (e) {}
    if (!ok) return;
    map.off('render', check);
    window.traceDrawn = { what, ms: Math.round(performance.now()) };
    try { performance.mark('trace-routes-drawn', { detail: what }); } catch (e) {}
  };
  map.on('render', check); map.triggerRepaint();
}
function pad() {
  // clear of the period picker (and the "Today: no trips yet" pill under it) at the top, the button cluster on the left
  const note = !$('#today-note').hidden;
  if (phone()) return { top: note ? 104 : 70, left: 64, right: 24, bottom: Math.min(el.panel.offsetHeight, innerHeight * .6) + 24 };
  return { top: note ? 110 : 80, left: 110, right: 60, bottom: replay && replay.open ? 150 : 90 };
}
function fitCoords(coords, maxZoom = 17, animate = true) {
  if (!map || !coords.length) return;
  const b = new maplibregl.LngLatBounds(coords[0], coords[0]); coords.forEach(c => b.extend(c));
  map.fitBounds(b, { padding: pad(), maxZoom, duration: animate && !reducedMotion() ? 500 : 0 });
}

/* ---------- timeline model (Trace L2 segments -> rows) ---------- */
function buildItems(segs, date) {
  const ds = dayStart(date), de = dayEnd(date);
  const list = segs.map(s => ({ ...s, a: Date.parse(s.t0), b: Date.parse(s.t1) })).filter(s => s.b > ds && s.a < de).sort((x, y) => x.a - y.a);
  const items = []; let cur = null;
  for (const s of list) {
    const ca = Math.max(s.a, ds), cb = Math.min(s.b, de);
    if (s.kind === 'trip') {
      const leg = { seg: s, t0: s.a, t1: s.b, ct0: ca, ct1: cb, mode: TRIP_MODE[s.mode] || 'walk', short: s.mode === 'short' };
      if (cur && s.a - cur.t1 < 5 * 60000) { cur.legs.push(leg); cur.t1 = Math.max(cur.t1, s.b); cur.ct1 = cb; }
      else { cur = { type: 'journey', key: date + 'j' + s.id, date, t0: s.a, t1: s.b, ct0: ca, ct1: cb, legs: [leg] }; items.push(cur); }
    } else {
      cur = null;
      const flight = s.kind === 'gap' && s.mode === 'flight';
      items.push({ type: flight ? 'journey' : s.kind === 'gap' ? 'gap' : 'stay', flight, key: date + (s.kind === 'gap' ? 'g' : 's') + s.id, date, t0: s.a, t1: s.b, ct0: ca, ct1: cb, seg: s, km: s.km || 0, legs: flight ? [] : undefined });
    }
  }
  for (const it of items) if (it.type === 'journey' && !it.flight) {
    it.km = it.legs.reduce((a, l) => a + (l.seg.km || 0), 0);
    it.dur = it.legs.reduce((a, l) => a + (l.ct1 - l.ct0), 0);
    it.watch = it.legs.some(l => l.seg.info && l.seg.info.watch);
    it.activity = it.legs.map(l => l.seg.info && l.seg.info.activity).find(Boolean);
    if (it.legs.length > 1) it._legItems = it.legs.map(l => ({ type: 'journey', key: it.key + 'l' + l.seg.id, date, t0: l.t0, t1: l.t1, ct0: l.ct0, ct1: l.ct1, parent: it, legs: [l], km: l.seg.km || 0, dur: l.ct1 - l.ct0 }));
  }
  return items;
}
/* Mode totals: a journey's /match `modes` count only when its status is "ok" (snapped). Everything else (status raw /
   failed / pending, or no journey) comes from the timeline's L2 legs for that span, flight gaps included. */
function summarise(items, match, date) {
  const byMode = {}; let km = 0;
  const ds = dayStart(date), de = dayEnd(date);
  const okJ = match ? match.journeys.filter(j => j.status === 'ok' && j.modes && Date.parse(j.t1) >= ds && Date.parse(j.t0) < de) : [];
  const add = (m, k) => { byMode[m] = (byMode[m] || 0) + k; km += k; };
  for (const j of okJ) for (const [m, k] of Object.entries(j.modes)) add(m, k);
  const covered = (t0, t1) => okJ.some(j => (t0 + t1) / 2 >= Date.parse(j.t0) && (t0 + t1) / 2 <= Date.parse(j.t1));
  const trips = items.filter(i => i.type === 'journey' && !i.flight);
  for (const t of trips) for (const l of t.legs) if (!covered(l.t0, l.t1)) add(l.mode, l.seg.km || 0);
  for (const g of items) if (g.flight && !covered(g.t0, g.t1)) add('flight', g.km || 0);
  const movingMs = trips.reduce((a, t) => a + t.dur, 0);
  const visits = items.filter(i => i.type === 'stay').length;
  return { km, byMode, movingMs, visits, trips: trips.length, facts: factsLine(items, km) };
}
/* how the line of a journey was drawn (Trace meaning: /match status) */
function routeStatusOf(match) {
  return it => {
    if (!match) return 'Drawn from the recorded GPS';
    const mid = (it.t0 + it.t1) / 2;
    const j = match.journeys.find(x => mid >= Date.parse(x.t0) - 60000 && mid <= Date.parse(x.t1) + 60000);
    if (!j) return 'Drawn from the recorded GPS';
    return j.status === 'ok' ? 'Snapped to roads and paths' : j.status === 'pending' ? 'Matching to roads…' : j.status === 'failed' ? 'Drawn as recorded (matching failed)' : 'Drawn as recorded';
  };
}
function matchNote(match, tl) {
  const js = match ? match.journeys : [];
  if (js.length) {
    const ok = js.filter(j => j.status === 'ok').length, pend = js.filter(j => j.status === 'pending').length;
    return pend ? 'Matching ' + pend + ' of ' + js.length + ' routes; the rest drawn as recorded' : ok === js.length ? 'Routes snapped to roads and paths' : ok + ' of ' + js.length + ' routes snapped; the rest drawn as recorded';
  }
  if (tl && tl.pending_since) return 'Latest movement still processing';
  return '';
}

/* ---------- day view ---------- */
async function load(date, { push = false } = {}) {
  const tok = ++S.token;
  if (S.heatForced) { S.heatForced = false; S.on.heat = !!settings.get('layer_heatmap'); }
  S.date = date; S.scope = 'day'; S.range = null; S.sel = null; S.match = null; S.tl = null; S.track = null; S.failed = false; S.openDay = null; playItem = null;
  S.items = []; S.journeys = []; S.rawFC = null; S.replayPts = []; S.groups = []; S.visitsFC = EMPTY;
  rangeToken++;
  if (dl) dl.setSelection(null);
  if (popup) popup.hide(true);
  writeURL(push); chrome(); cal.hide();
  renderDay(el.feed, { date, loading: true }, dayCtx());
  setMapData();
  let tl, track;
  try { [tl, track] = await Promise.all([client.fetchTimeline(date), client.fetchTrack(date)]); }
  catch (e) { if (tok !== S.token) return; S.failed = true; renderDayFeed(); syncReplay(); return; }
  if (tok !== S.token) return;
  S.tl = tl; S.track = track;
  S.items = buildItems(tl && tl.segments || [], date);
  buildDayMap(); renderDayFeed(); setMapData(); fitDay(false); syncReplay();
  loadMatch(date, tok);
  refreshNow(); refreshHeat(); refreshMore();
}
async function loadMatch(date, tok) {
  const m = await client.fetchMatch(date);
  if (tok !== S.token) return;
  S.match = m && Array.isArray(m.journeys) && m.journeys.length ? m : null;
  const sel = S.sel && S.sel.key;
  buildDayMap(); renderDayFeed(); setMapData();
  if (sel) { const it = findItem(sel); if (it) select(it); }
  syncReplay(); markDrawn('day:' + date);
}
function findItem(key) { for (const it of S.items) { if (it.key === key) return it; for (const l of it._legItems || []) if (l.key === key) return l; } return null; }
function syncReplay() {
  el.replaytog.disabled = !(S.scope === 'day' && S.replayPts && S.replayPts.length);
  if (replay && !replay.playing) replay.refresh();
}
function dayCtx() {
  const d = S.date;
  return { date: d, today: todayKey(), dayStart: dayStart(d), dayEnd: dayEnd(d), atEnd: d >= todayKey(), isToday: d === todayKey(),
    isSelected: it => S.sel === it, onSelect: it => select(it, { fit: true }), onReplay: it => openReplayAt(it.t0),
    routeStatus: routeStatusOf(S.match), onPrev: () => step(-1), onNext: () => step(1), onToday: goToday, onCalendar: toggleCal, onRetry: () => load(S.date) };
}
function renderDayFeed() {
  const ctx = dayCtx();
  if (S.failed) { renderDay(el.feed, { date: S.date, error: true }, ctx); return; }
  const s = summarise(S.items, S.match, S.date);
  const pts = S.track && S.track.points ? S.track.points.length : 0;
  const empty = pts === 0 ? 'none' : s.trips === 0 && !S.items.some(i => i.flight) ? 'points' : null;
  renderDay(el.feed, { date: S.date, items: S.items, visits: s.visits, facts: s.facts, byMode: s.byMode, movingMs: s.movingMs,
    status: matchNote(S.match, S.tl), empty, points: pts }, ctx);
  markSelection();
}
function buildDayMap() {
  S.pts = TraceClient.toPoints(S.track);
  const raw = []; let seg = [], last = null;
  for (const p of S.pts) {   // raw GPS hairline, split at gaps so there are no long false lines
    const t = p.timestamp * 1000, c = [p.longitude, p.latitude];
    if (last && (t - last > 4 * 60000)) { if (seg.length > 1) raw.push(seg); seg = []; }
    seg.push(c); last = t;
  }
  if (seg.length > 1) raw.push(seg);
  const rawLine = { type: 'Feature', geometry: { type: 'MultiLineString', coordinates: raw }, properties: {} };
  const ds = dayStart(S.date), de = dayEnd(S.date);
  S.journeys = journeysFor(S.match, S.items, S.track, ds - 6 * 3600000, de + 6 * 3600000);
  S.replayPts = TraceClient.replayPoints(S.pts, S.journeys, ds, de, S.items.filter(i => i.type === 'stay').map(i => [i.t0, i.t1]));
  S.rawFC = DW ? DW.DayLayers.pointsGeoJSON(S.pts, rawLine) : { type: 'FeatureCollection', features: [rawLine] };
  stayGroups(S.items);
}
/* the matched journeys; without /match, the L1 fixes inside each timeline leg */
function journeysFor(match, items, track, w0, w1) {
  if (match) return TraceClient.journeysFromMatch(match, w0, w1);
  const legs = []; for (const it of items) if (it.type === 'journey' && !it.flight) for (const l of it.legs) legs.push({ id: l.seg.id, t0: l.t0, t1: l.t1, mode: l.mode, km: l.seg.km });
  return TraceClient.journeysFromLegs(legs, track);
}
function lineCoords(js) { const cs = []; for (const j of js) for (const p of j.pieces) for (const c of p.coords) cs.push(c); return cs; }
function fitDay(animate = true) {
  if (S.scope !== 'day') { fitRange(animate); return; }
  const cs = lineCoords(S.journeys);
  (S.pts || []).forEach(p => cs.push([p.longitude, p.latitude]));
  S.items.filter(i => i.type === 'stay' && i.seg.lat != null).forEach(i => cs.push([i.seg.lon, i.seg.lat]));
  if (!cs.length) return;
  // a day that is one stay (abroad: a hotel) is a few metres across: no deeper than z15, so there is some context
  let a = 90, b = -90, w = 180, e = -180; for (const [x, y] of cs) { a = Math.min(a, y); b = Math.max(b, y); w = Math.min(w, x); e = Math.max(e, x); }
  fitCoords(cs, b - a < .002 && e - w < .003 ? 15 : 16, animate);
}

/* ---------- stays on the map: Dawarich VisitsLayer + VisitCard ---------- */
function stayGroups(items) {
  S.groups = [];
  for (const it of items) if (it.type === 'stay' && it.seg.lat != null) {
    let g = S.groups.find(g => g.name === stayName(it.seg) && Math.hypot((g.lat - it.seg.lat) * 111000, (g.lon - it.seg.lon) * 69000) < 120);
    if (!g) { g = { id: S.groups.length + 1, name: stayName(it.seg), lat: it.seg.lat, lon: it.seg.lon, items: [], visits: [] }; S.groups.push(g); }
    g.items.push(it); it.group = g; it.visit = TraceClient.toVisits([it.seg])[0]; g.visits.push(it.visit);
  }
  S.visitsFC = { type: 'FeatureCollection', features: S.groups.map(g => ({ type: 'Feature', geometry: { type: 'Point', coordinates: [g.lon, g.lat] },
    properties: { id: g.id, name: g.name, status: 'confirmed', count: g.items.length, centerLng: g.lon, centerLat: g.lat,
      minutes: Math.round(g.items.reduce((a, i) => a + Math.max(0, (i.ct1 || 0) - (i.ct0 || 0)), 0) / 60000) } })) };
}

/* ---------- selection ---------- */
function itemForWindow(t0, t1, items) {
  let best = null, bo = -Infinity;
  for (const it of items) { if (it.type !== 'journey') continue; const o = Math.min(it.t1, t1) - Math.max(it.t0, t0); if (o > bo) { bo = o; best = it; } }
  if (bo < 0) return null;
  if (best && best._legItems) { let lb = null, lo = -Infinity; for (const l of best._legItems) { const o = Math.min(l.t1, t1) - Math.max(l.t0, t0); if (o > lo) { lo = o; lb = l; } } if (lb) return lb; }
  return best;
}
/* map side of the current selection (also re-run after the style or data is rebuilt) */
function reflectSelection() {
  const it = S.sel;
  if (dl) {
    if (it && it.type === 'journey') dl.setSelection({ t0: it.t0, t1: it.t1 }, { flow: true, dimOthers: S.scope !== 'day' && !!S.openDay });
    else if (S.scope !== 'day' && S.openDay) dl.setSelection({ t0: dayStart(S.openDay), t1: dayEnd(S.openDay) }, { flow: false });
    else dl.setSelection(null);
    dl.setSelectedVisit(it && it.type === 'stay' && it.group ? it.group.id : null);
  }
  if (popup) { if (it && it.type === 'stay' && it.group && S.panel !== 'places') popup.show(it.group, it.visit); else popup.hide(true); }
}
/* row side: Dawarich's visit-row--selected, plus the same tint on a journey and its open track-info card */
function markSelection() {
  document.querySelectorAll('.visit-row--selected, .timeline-entry--selected, .segment-leg--selected').forEach(n => n.classList.remove('visit-row--selected', 'timeline-entry--selected', 'segment-leg--selected'));
  const it = S.sel, top = it && (it.parent || it);
  document.querySelectorAll('.timeline-entry--journey').forEach(n => { const k = n.dataset.key; if (!top || k !== top.key) { const j = allItems().find(x => x.key === k); if (j && j._expand) j._expand(false); } });
  if (!it || !top._el) return;
  if (top.type === 'stay') top._el.classList.add('visit-row--selected');
  else { top._el.classList.add('timeline-entry--selected'); if (top._expand) top._expand(true); }
  if (it.parent && it._el) it._el.classList.add('segment-leg--selected');
}
function allItems() { if (S.scope === 'day') return S.items; return S.openDay ? rangeItems(S.openDay) : []; }
function select(it, { fit = false, scroll = false } = {}) {
  S.sel = it;
  markSelection();
  if (it && scroll) { const node = (it.parent || it)._el; if (node) node.scrollIntoView({ block: 'nearest', behavior: reducedMotion() ? 'auto' : 'smooth' }); }
  reflectSelection();
  if (it && S.scope === 'day' && replay && replay.open && it.t0 >= dayStart(S.date) - 86400000 && it.t0 < dayEnd(S.date)) { replay.setMinuteAt(Math.max(it.t0, dayStart(S.date))); return; }
  if (it && fit && map) {
    if (it.type === 'stay') { if (it.seg.lat != null) map.easeTo({ center: [it.seg.lon, it.seg.lat], zoom: Math.max(map.getZoom(), 16), padding: pad(), duration: reducedMotion() ? 0 : 500 }); }
    else if (it.type === 'journey') {
      const js = S.scope === 'day' ? S.journeys : S.rangeJourneys;
      const cs = []; for (const j of js) for (const p of j.pieces) if (p.t0 <= it.t1 && p.t1 >= it.t0) p.coords.forEach(c => cs.push(c));
      if (!cs.length && S.scope === 'day') (S.pts || []).forEach(p => { const t = p.timestamp * 1000; if (t >= it.t0 && t <= it.t1) cs.push([p.longitude, p.latitude]); });
      fitCoords(cs, 17);
    }
  }
}
/* replay playhead -> highlight the timeline row it is in */
let playItem = null;
function playhead(p) {
  let it = null;
  if (p) { const t = p.timestamp * 1000; it = S.items.find(i => t >= i.t0 && t <= i.t1) || null; }
  if (it === playItem) return;
  if (playItem && playItem._el) playItem._el.classList.remove('is-playing');
  playItem = it;
  if (it && it._el) { it._el.classList.add('is-playing'); it._el.scrollIntoView({ block: 'nearest', behavior: 'auto' }); }
}
function openReplayAt(t) {
  if (!replay || S.scope !== 'day') return;
  if (replay.open) replay.setMinuteAt(Math.max(t, dayStart(S.date))); else replay.show(Math.max(t, dayStart(S.date)));
}

/* ---------- Week / Month / Custom: Dawarich's range diary ---------- */
let rangeToken = 0, heatTok = 0;
const heatCache = new Map();
const dayCache = new Map();   // date -> Promise<{tl, match, items, journeys, summary}>
const effEnd = r => r.end > todayKey() ? todayKey() : r.end;
const VIEW_NOUN = { week: 'week', month: 'month', custom: 'period', all: 'view' };
function toast(text, ms = 3500) {
  const t = $('#maptoast'); clearTimeout(toast.t);
  if (!text) { t.hidden = true; return; }
  t.textContent = text; t.hidden = false; if (ms) toast.t = setTimeout(() => { t.hidden = true; }, ms);
}
/* /timeline per day (small, ~6 KB): the diary rows' places line as they scroll into view, and an opened day */
const tlCache = new Map();
function timelineOf(date) {
  const p = tlCache.get(date);
  if (p && !(date === todayKey() && Date.now() - p.at > 60000)) return p.v;
  const v = client.fetchTimeline(date).catch(() => null);
  tlCache.set(date, { at: Date.now(), v });
  return v;
}
const rowFacts = new Map();   // date -> {visits, facts} for a diary row, from that day's /timeline
let rowObs = null, rowQueue = [], rowBusy = 0;
function watchDiaryRows(tok) {
  if (rowObs) rowObs.disconnect(); rowQueue = [];
  if (!('IntersectionObserver' in window)) return;
  rowObs = new IntersectionObserver(es => {
    for (const e of es) if (e.isIntersecting) { rowObs.unobserve(e.target); const d = e.target.dataset.day; if (!rowFacts.has(d) && !rangeData.has(d)) rowQueue.push(d); }
    pumpRows(tok);
  }, { root: $('#listwrap'), rootMargin: '400px 0px' });
  for (const sec of el.feed.querySelectorAll('.timeline-diary-day')) if (!sec.querySelector('.timeline-day--nodata')) rowObs.observe(sec);
}
function pumpRows(tok) {
  while (rowBusy < 4 && rowQueue.length) {
    const d = rowQueue.shift(); rowBusy++;
    timelineOf(d).then(tl => {
      rowBusy--;
      const items = buildItems(tl && tl.segments || [], d), st = S.rangeStats && S.rangeStats.days.find(x => x.date === d);
      const trips = items.filter(i => i.type === 'journey' && !i.flight).length;
      const f = { visits: items.filter(i => i.type === 'stay').length, facts: factsLine(items, st ? st.km : 0) || (trips ? null : 'GPS points recorded, no trips.') };
      if (tl) rowFacts.set(d, f);
      if (tok === rangeToken) { if (tl && !rangeData.has(d)) updateDiaryDay(el.feed, d, f); pumpRows(tok); }
    });
  }
}
function rangeDay(date) {
  let p = dayCache.get(date);
  if (p && !(date === todayKey() && Date.now() - p.at > 60000)) return p.v;
  const v = (async () => {
    const [tl, m] = await Promise.all([timelineOf(date), client.fetchMatch(date)]);
    const items = buildItems(tl && tl.segments || [], date);
    const match = m && Array.isArray(m.journeys) && m.journeys.length ? m : null;
    let journeys = match ? TraceClient.journeysFromMatch(match, -Infinity, Infinity) : [];
    if (!match && items.some(i => i.type === 'journey' && !i.flight)) { const tr = await client.fetchTrack(date).catch(() => null); journeys = journeysFor(null, items, tr, 0, 0); }
    return { date, tl, match, items, journeys, summary: summarise(items, match, date) };
  })();
  dayCache.set(date, { at: Date.now(), v });
  return v;
}
const rangeData = new Map();   // date -> resolved day (for the open range; only days opened in the diary)
const rangeItems = d => (rangeData.get(d) || {}).items || [];
const rsEl = h('div', 'timeline-range-stats'); rsEl.setAttribute('role', 'status');
let rangeStats = null;
/* the route tiles for the current range (all time: no start/end); an absolute URL, MapLibre fetches it from its worker */
function rangeTileURL() {
  const u = location.origin + API + 'tiles/{z}/{x}/{y}.pbf';
  return S.scope === 'all' || !S.range ? u : u + '?start=' + S.range.start + '&end=' + effEnd(S.range);
}
/* /routes/bounds for a range (null = all time): [[south, west], [north, east]], flights left out; cached 5 min */
const boundsCache = new Map();
function rangeBounds(r) {
  const key = r ? r.start + '|' + r.end : 'all', hit = boundsCache.get(key);
  if (hit && Date.now() - hit.at < 300000) return hit.p;
  const p = client.getJSON('routes/bounds', r ? { start: r.start, end: r.end } : {}).then(j => {
    const b = j && j.bounds; return Array.isArray(b) && b.length === 2 && b.flat().every(Number.isFinite) ? b : null;
  }).catch(() => null);
  boundsCache.set(key, { at: Date.now(), p });
  return p;
}
async function loadRange(view, start, end, { push = false, openDay = null, then = null } = {}) {
  const today = todayKey();
  if (view === 'all') { start = S.firstDay || null; end = today; }
  else {
    if (start > today) { start = today; end = today; }
    if (end < start) end = start;
    if (daysBetween(start, effEnd({ end })) >= 4000) start = addDays(effEnd({ end }), -3999);   // /stats allows 4000 days
  }
  S.token++; const tok = ++rangeToken;
  if (S.heatForced) { S.heatForced = false; S.on.heat = !!settings.get('layer_heatmap'); }
  S.scope = view; S.range = { start, end }; S.sel = null; S.items = []; S.groups = []; S.track = null; S.tl = null; S.match = null; playItem = null;
  S.journeys = []; S.rangeJourneys = []; S.visitsFC = EMPTY; S.pts = []; S.replayPts = []; S.openDay = null; S.rangeStats = null; S.rangeBounds = null; rangeData.clear();
  S.holdTiles = true;   // the tiles wait for the fit (bounds come back in tens of ms), so they load once, at the zoom they are seen at
  if (replay && replay.open) replay.close();
  syncReplay(); if (popup) popup.hide(true);
  if (dl) { dl.setSelection(null); dl.setSelectedVisit(null); }
  toast(null);
  writeURL(push); chrome(); cal.hide(); setMapData();
  if (view === 'all') renderAllFeed({ loading: true }); else renderRangeFeed({ loading: true });
  refreshHeat(); refreshNow(); refreshMore();
  // fit to the server's bounds for the range first (a jump, no flight: an animation would fetch tiles at every zoom on
  // the way), then let the tiles load at that view
  rangeBounds(view === 'all' ? null : { start, end: effEnd({ end }) }).then(b => {
    if (tok !== rangeToken) return;
    S.rangeBounds = b;
    if (b && S.panel !== 'places' && !S.openDay) fitRange(false);
    S.holdTiles = false; setMapData(); reflectSelection();
    markDrawn(view);
  });
  if (view === 'all') { await loadAll(tok); return; }
  // Dawarich's RangeStatistics drives the period totals ("28,716 points · 230.57 km")
  if (rangeStats) rangeStats.destroy();
  let data = null;
  rangeStats = DW && DW.RangeStatistics ? new DW.RangeStatistics(rsEl, { fetchRangeStatistics: a => client.fetchRangeStatistics(a) }, settings.get('distance_unit') === 'mi' ? 'mi' : 'km', d => { data = d; }) : null;
  try { if (rangeStats) await rangeStats.load(start, effEnd({ end })); else data = await client.fetchStats(start, effEnd({ end })); }
  catch (e) { data = null; }
  if (tok !== rangeToken) return;
  if (!data || !Array.isArray(data.days)) { renderRangeFeed({ error: true }); return; }
  S.rangeStats = data;
  renderRangeFeed(); legend(); colourKey();
  if (!data.days.some(x => x.points > 0 || x.km > 0)) toast('Nothing recorded in this period.');
  if (openDay) openDiaryDay(openDay, { then });
}
function rangeCtx() {
  const r = S.range, today = todayKey();
  return { noun: VIEW_NOUN[S.scope], atEnd: r.end >= today, isToday: r.start <= today && r.end >= today,
    onPrev: () => step(-1), onNext: () => step(1), onToday: goToday, onCalendar: toggleCal,
    onDayOpen: d => onDiaryDay(d), renderDayBody: (d, body) => renderDiaryBody(d, body) };
}
function renderRangeFeed(state = {}) {
  const r = S.range, d = S.rangeStats;
  const days = d ? d.days.map(x => { const rd = rangeData.get(x.date), rf = rowFacts.get(x.date); return rd ? { ...x, visits: rd.summary.visits, facts: rd.summary.facts || (x.trips ? null : undefined) } : rf ? { ...x, ...rf } : x; }) : [];
  renderRange(el.feed, { start: r.start, end: r.end, label: periodLabel(r.start, r.end), days, totals: d, statsEl: rsEl, ...state }, rangeCtx());
  if (d && !state.loading && !state.error) watchDiaryRows(rangeToken);
}
/* a line clicked in a range: open its day in the diary (by the line's start time) and select the journey.
   All time has no day diary: it opens that day's month with the day open. */
function rangeLineClick(p) {
  const d = dayKey(p.t0);
  const then = () => { const it = itemForWindow(p.t0, p.t1, rangeItems(d)); if (it) select(it, { scroll: true }); };
  if (S.scope === 'all' || d < S.range.start || d > S.range.end) { const m = periodOf('month', d); loadRange('month', m.start, m.end, { push: true, openDay: d, then }); return; }
  openDiaryDay(d, { then });
}
function fitRange(animate = true) {
  if (S.openDay) { const x = rangeData.get(S.openDay); if (x) { const cs = lineCoords(x.journeys); x.items.forEach(i => { if (i.type === 'stay' && i.seg.lat != null) cs.push([i.seg.lon, i.seg.lat]); }); if (cs.length) { fitCoords(cs, 16, animate); return; } } }
  const b = S.rangeBounds; if (!b || !map) return;
  map.fitBounds([[b[0][1], b[0][0]], [b[1][1], b[1][0]]], { padding: pad(), maxZoom: 15, duration: animate && !reducedMotion() ? 500 : 0 });
}

/* ---------- All time: Dawarich-style summary (totals, then years with their months) ---------- */
const insightsCache = new Map();   // year ('' = current) -> Promise<insights|null>
const insightsOf = y => { const k = String(y || ''); if (!insightsCache.has(k)) insightsCache.set(k, client.getJSON('insights', y ? { year: y } : {}).catch(() => null)); return insightsCache.get(k); };
S.allOpenYears = null;   // years the panel has open (kept while the view is re-rendered)
async function loadAll(tok) {
  // the first day: remembered from the last visit, else from /insights' years (one call, ~0.6 s); /stats then covers it all
  const today = todayKey(), insP = insightsOf(null);
  let first = S.firstDay || store.get('trace.firstDay');
  if (!validKey(first)) { const ins = await insP; const ys = ins && Array.isArray(ins.years) ? ins.years.map(Number).filter(Boolean) : []; first = ys.length ? Math.min(...ys) + '-01-01' : addDays(today, -3999); }
  if (tok !== rangeToken) return;
  if (daysBetween(first, today) >= 4000) first = addDays(today, -3999);
  if (rangeStats) rangeStats.destroy();
  let data = null;
  rangeStats = DW && DW.RangeStatistics ? new DW.RangeStatistics(rsEl, { fetchRangeStatistics: a => client.fetchRangeStatistics(a) }, settings.get('distance_unit') === 'mi' ? 'mi' : 'km', d => { data = d; }) : null;
  try { if (rangeStats) await rangeStats.load(first, today); else data = await client.fetchStats(first, today); }
  catch (e) { data = null; }
  if (tok !== rangeToken) return;
  if (!data || !Array.isArray(data.days)) { renderAllFeed({ error: true }); return; }
  const i = data.days.findIndex(x => x.points > 0 || x.km > 0);
  data = { ...data, days: i > 0 ? data.days.slice(i) : data.days };
  if (i >= 0) { S.firstDay = data.days[0].date; store.set('trace.firstDay', S.firstDay); S.range.start = S.firstDay; }
  S.rangeStats = data; S.allCountries = null;
  renderAllFeed(); legend(); periodChrome();
  // countries, once the totals are on screen
  const ins = await insP; if (tok !== rangeToken) return;
  const years = ins && Array.isArray(ins.years) ? ins.years.map(Number) : [];
  if (years.length && Math.min(...years) < +S.firstDay.slice(0, 4) && first > Math.min(...years) + '-01-01') {   // remembered first day is stale: older data exists
    S.firstDay = null; store.set('trace.firstDay', ''); loadRange('all', null, null); return;
  }
  // all-time countries in one call (was a full /insights per year, 1-5 s each)
  const vc = await moreGet('countries', () => client.getJSON('insights/countries', {}));
  if (tok !== rangeToken) return;
  S.allCountries = vc && Array.isArray(vc.countries) ? vc.countries.map(c => ({ code: c.code, name: c.name, days: c.days })) : [];
  renderAllFeed();
}
function renderAllFeed(state = {}) {
  const d = S.rangeStats;
  renderAllTime(el.feed, { days: d ? d.days : [], totals: d, countries: S.allCountries, statsEl: rsEl, today: todayKey(), openYears: S.allOpenYears, ...state }, {
    onMonth: ym => { const p = periodOf('month', ym + '-01'); loadRange('month', p.start, p.end, { push: true }); },
    onYears: ys => { S.allOpenYears = ys; },
    onCalendar: toggleCal,
  });
}
/* a diary day opened (or closed): select it on the map, show its stays, fit to it */
function onDiaryDay(date) {
  if (date === S.openDay) return;
  S.openDay = date; S.sel = null; if (popup) popup.hide(true);
  if (date) { const x = rangeData.get(date); stayGroups(x ? x.items : []); S.rangeJourneys = x ? x.journeys : []; } else { S.groups = []; S.visitsFC = EMPTY; S.rangeJourneys = []; }
  setMapData(); reflectSelection(); fitRange(true);
  if (date && phone() && sheet.cur() === 's-peek') sheet.set('s-half');
}
async function renderDiaryBody(date, body) {
  let x = rangeData.get(date);
  if (!x) { try { x = await rangeDay(date); rangeData.set(date, x); } catch (e) { body.replaceChildren(h('p', 'text-center text-sm text-base-content-60 py-6', 'Could not load this day.')); return; } }
  updateDiaryDay(el.feed, date, { visits: x.summary.visits, facts: x.summary.facts || (x.summary.trips ? null : 'GPS points recorded, no trips.') });
  const ctx = { date, today: todayKey(), dayStart: dayStart(date), dayEnd: dayEnd(date), isSelected: it => S.sel === it,
    onSelect: it => select(it, { fit: true }), routeStatus: routeStatusOf(x.match), onReplay: it => { go(date); } };
  body.replaceChildren();
  if (x.items.length) body.append(entryList(x.items, ctx));
  else body.append(h('p', 'text-center text-sm text-base-content-60 py-6', 'No visits tracked this day.'));
  const open = h('div', 'timeline-diary-open');
  const b = h('button', 'tl-btn tl-btn--ghost tl-btn--xs', 'Open this day'); b.type = 'button'; b.addEventListener('click', () => go(date));
  open.append(b); body.append(open);
  if (S.openDay === date) { stayGroups(x.items); S.rangeJourneys = x.journeys; setMapData(); reflectSelection(); fitRange(true); }
}
function openDiaryDay(date, { then } = {}) {
  const det = el.feed.querySelector('details.timeline-day[data-day="' + date + '"]'); if (!det) return;
  if (!det.open) det.open = true;
  det.scrollIntoView({ block: 'nearest', behavior: reducedMotion() ? 'auto' : 'smooth' });
  if (then) rangeDay(date).then(x => { rangeData.set(date, x); setTimeout(then, 0); });
}

/* ---------- URL, chrome ---------- */
function writeURL(push) {
  const u = new URL(location.href), dbg = u.searchParams.has('debug'); u.search = '';
  if (S.scope === 'day') { if (!(S.autoDay && S.date === S.autoDay)) u.searchParams.set('date', S.date); }   // the start view's own pick keeps a clean URL
  else if (S.scope === 'all') u.searchParams.set('view', 'all');
  else { u.searchParams.set('start', S.range.start); u.searchParams.set('end', S.range.end); u.searchParams.set('view', S.scope); }
  if (S.panel === 'places') u.searchParams.set('panel', 'places');
  if (dbg) u.searchParams.set('debug', '');
  const st = { scope: S.scope, date: S.date, range: S.range };
  if (push && u.href !== location.href) history.pushState(st, '', u); else history.replaceState(st, '', u);
}
function chrome() {
  const day = S.scope === 'day';
  el.panel.classList.toggle('pl', S.panel === 'places'); el.panel.classList.toggle('rng', !day);
  el.replaytog.hidden = !day;
  const title = S.panel === 'places' ? 'Places' : day ? weekdayMonthDay(S.date) : S.scope === 'all' ? 'All time' : periodLabel(S.range.start, S.range.end);
  document.title = 'Trace · ' + title;
  $('#fit').title = (day && S.panel !== 'places' ? 'Fit the day' : 'Fit the view') + ' (F)';
  periodChrome(); todayNote();
  syncPanes();
}

/* ---- the map's period: Dawarich's map-period (shared/map/_date_navigation_v2): < [calendar  label  v] >, the calendar
   with heat per day behind the label, and its presets (Dawarich: Today, Last 7 days, Last month; Trace adds the rest) ---- */
const NOUN = { day: 'day', week: 'week', month: 'month', custom: 'period', all: 'period' };
let calMode = null;   // 'custom' while the Custom preset waits for two clicks
const NO_RANGE = { start: '9999-12-31', end: '9999-12-31' };   // all time: nothing to highlight in the calendar
const cal = new Calendar({ root: $('#cal'), client, todayKey, getView: () => calMode || (S.scope === 'all' ? 'day' : S.scope),
  getRange: () => S.scope === 'all' ? NO_RANGE : S.range || { start: S.date, end: S.date },
  onPickDay: d => { closeCal(); if (S.scope === 'day' || S.scope === 'all') go(d); else { const p = periodOf(S.scope, d); loadRange(S.scope, p.start, p.end, { push: true }); } },
  onPickRange: (a, b) => { closeCal(); loadRange(a === b ? 'custom' : inferView(a, b), a, b, { push: true }); } });
const periodPanel = $('#period-panel');
function openCal() { calMode = null; periodPanel.hidden = false; cal.show(); setCalBtn(true); markPresets(); if (phone()) sheet.set('s-peek'); }
function closeCal() { periodPanel.hidden = true; cal.hide(); calMode = null; setCalBtn(false); }
function toggleCal() { if (periodPanel.hidden) openCal(); else closeCal(); }
function setCalBtn(v) { document.querySelectorAll('[data-calbtn]').forEach(b => b.setAttribute('aria-expanded', String(v))); }
function presetRange(name) {
  const t = todayKey(), y = t.slice(0, 4);
  switch (name) {
    case 'today': return { view: 'day', start: t, end: t };
    case 'yesterday': { const d = shiftDay(t, -1); return { view: 'day', start: d, end: d }; }
    case 'week': return { view: 'week', ...periodOf('week', t) };
    case 'last7': return { view: 'custom', start: addDays(t, -6), end: t };
    case 'month': return { view: 'month', ...periodOf('month', t) };
    case 'lastmonth': return { view: 'month', ...shiftPeriod('month', periodOf('month', t), -1) };
    case 'year': return { view: 'custom', start: y + '-01-01', end: t };
    case 'all': return { view: 'all' };
  }
  return null;
}
/* the colour key (was the floating legend on the map): one line, in the period panel */
function colourKey(inUse) {
  const box = $('#period-key'); if (!box) return;
  box.replaceChildren();
  const color = S.style && S.style.color;
  if (color === 'speed') {
    const bar = h('span', 'legend-speed'); const g = h('i', 'legend-speed__bar'); g.style.background = speedGradient(S.style.speedScale);
    const stops = S.style.speedScale.split('|').map(x => x.split(':'));
    const ticks = h('span', 'legend-speed__ticks'); for (const [v] of stops) ticks.append(h('span', null, String(UNITS.mi ? Math.round(v * .621371) : v)));
    bar.append(g, ticks); box.append(bar, h('span', 'legend-unit', UNITS.mi ? 'mph' : 'km/h'));
    box.hidden = false; return;
  }
  if (color === 'single') { box.hidden = true; return; }
  const list = inUse && inUse.size ? MODES.filter(m => inUse.has(m)) : MODES;
  for (const m of list) { const s = h('span'); const i = h('i'); i.style.setProperty('--mc', 'var(--m-' + m + ')'); s.append(i, document.createTextNode(MODE_LABEL[m])); box.append(s); }
  box.hidden = !box.children.length;
}
function markPresets() {
  for (const b of document.querySelectorAll('#period-presets [data-preset]')) {
    const r = presetRange(b.dataset.preset);
    const on = b.dataset.preset === 'custom' ? calMode === 'custom' : r && r.view === 'all' ? S.scope === 'all' : !!r && (r.view === 'day' ? S.scope === 'day' && S.date === r.start : S.scope !== 'day' && S.range && S.range.start === r.start && S.range.end === r.end);
    b.setAttribute('aria-pressed', String(on));
  }
}
$('#period-presets').addEventListener('click', e => {
  const b = e.target.closest('[data-preset]'); if (!b) return;
  if (b.dataset.preset === 'custom') { calMode = 'custom'; cal.pend = null; cal.render(); markPresets(); return; }
  const r = presetRange(b.dataset.preset); closeCal();
  if (r.view === 'day') go(r.start); else loadRange(r.view, r.start, r.end, { push: true });
});
$('#period-btn').addEventListener('click', toggleCal);
$('#period-prev').addEventListener('click', () => step(-1));
$('#period-next').addEventListener('click', () => step(1));
/* All time lives in the period panel (it was a separate button on the map bar). It is a mode, so switching it off
   returns to the day or period you were looking at before. */
$('#period-all').addEventListener('change', () => {
  closeCal();
  if ($('#period-all').checked) {
    if (S.scope === 'all') return;
    S.preAll = { scope: S.scope, range: S.range ? { ...S.range } : null, date: S.date };
    if (S.panel === 'places') showTab('timeline', { push: false });
    loadRange('all', null, null, { push: true });
  } else {
    const p = S.preAll;
    if (!p) { go(todayKey()); return; }
    if (p.scope === 'day') go(p.date); else if (p.range) loadRange(p.scope, p.range.start, p.range.end, { push: true }); else go(todayKey());
  }
});
function periodChrome() {
  const day = S.scope === 'day', r = S.range, t = todayKey();
  const yr = k => k.slice(0, 4) !== t.slice(0, 4) ? ' ' + k.slice(0, 4) : '';
  const all = S.scope === 'all';
  $('#period-label').textContent = day ? weekdayMonthDay(S.date) + yr(S.date) : all ? 'All time' : periodLabel(r.start, r.end);
  const n = NOUN[S.scope] || 'day';
  for (const [id, w] of [['#period-prev', 'Previous '], ['#period-next', 'Next ']]) { $(id).setAttribute('aria-label', w + n); $(id).title = w + n + (id === '#period-prev' ? ' (←)' : ' (→)'); }
  $('#period-next').disabled = all || (day ? S.date >= t : r.end >= t);
  $('#period-prev').disabled = all;
  $('#period-all').checked = all;
  markPresets();
}
/* opened on the last day with trips because today has none yet: say so, with the way back */
function todayNote() {
  const n = $('#today-note'), on = S.scope === 'day' && !!S.autoDay && S.date === S.autoDay && S.panel !== 'places';
  n.hidden = !on; if (on) n.href = '?date=' + todayKey();
}
$('#today-note').addEventListener('click', e => { e.preventDefault(); S.autoDay = null; go(todayKey()); });

/* ---- the side panel: Dawarich's map-control-panel; the button cluster is its tab strip (Timeline, Layers, Search, Settings) ---- */
const TAB_TITLE = { timeline: 'Timeline', search: 'Places', layers: 'Layers', settings: 'Settings' };
function showTab(tab, { toggle = false, push = true } = {}) {
  if (toggle && S.panelOpen && S.tab === tab && !(phone() && sheet.cur() === 's-peek')) { closePanel(); return; }
  const wasPlaces = S.panel === 'places';
  S.tab = tab;
  document.querySelectorAll('#panel .tab-content').forEach(c => c.classList.toggle('active', c.dataset.tabContent === tab));
  $('#panel-title').textContent = TAB_TITLE[tab];
  openPanel();
  if (tab === 'search' && !wasPlaces) setPanel('places', { push });
  else if (tab !== 'search' && wasPlaces) setPanel('time', { push });
  syncTabs();
}
function syncTabs() {
  for (const b of document.querySelectorAll('.map-button-cluster [data-tab]')) {
    const on = S.panelOpen && b.dataset.tab === S.tab; b.classList.toggle('map-button-cluster__btn--active', on); b.setAttribute('aria-expanded', String(on));
  }
}
function openPanel() {
  S.panelOpen = true; $('#tbody').classList.remove('panel-closed'); el.panel.removeAttribute('inert');
  if (phone() && sheet.cur() === 's-peek') sheet.set('s-half');
  syncTabs();
}
function closePanel() {
  if (phone()) { sheet.set('s-peek'); return; }   // on a phone the panel is the bottom sheet: it folds down instead
  S.panelOpen = false; $('#tbody').classList.add('panel-closed'); el.panel.setAttribute('inert', '');
  syncTabs();
}
document.querySelectorAll('.map-button-cluster [data-tab]').forEach(b => b.addEventListener('click', () => showTab(b.dataset.tab, { toggle: true })));
$('#panel-close').addEventListener('click', closePanel);

/* ---- places ---- */
const pp = new PlacesPanel({ head: $('#phead'), list: $('#plist'), client,
  onList: l => { if (xl) xl.setPlaces(l); },
  onSelect: (p, { fly }) => {
    if (xl) xl.setSelectedPlace(p ? p.key : null);
    if (p && fly && map) map.flyTo({ center: [p.lon, p.lat], zoom: Math.max(map.getZoom(), 15.5), padding: pad(), duration: reducedMotion() ? 0 : 700, essential: false });
    if (p && phone() && sheet.cur() === 's-peek') sheet.set('s-half');
  } });
function setPlacesOn(on, { save = true } = {}) { S.on.places = on; if (save) settings.set({ layer_places: on }); syncPanes(); if (xl) xl.showPlaces(on || S.panel === 'places'); if (on || S.panel === 'places') pp.load(); }
function setPanel(name, { push = true } = {}) {
  S.panel = name; if (popup) popup.hide(true);
  if (xl) xl.showPlaces(S.on.places || name === 'places');   // the Places tab shows the places without changing the Places layer setting
  if (name === 'places') pp.load();
  closeCal(); writeURL(push); chrome(); setMapData();
  if (name !== 'places') reflectSelection();
  if (name === 'places' && S.tab !== 'search') showTab('search', { push: false });
}
async function openPlace(key) {
  if (S.panel !== 'places') setPanel('places');
  await pp.load(); const p = pp.find(key); if (p) pp.select(p);
}

/* ---- heatmap ---- */
async function refreshHeat() {
  if (!xl) return;
  xl.showHeat(S.on.heat); syncPanes();
  if (!S.on.heat) return;
  let a = null, b = null;
  if ((!S.heatAll || S.heatForced) && S.scope !== 'all') { if (S.scope === 'day') a = b = S.date; else { a = S.range.start; b = effEnd(S.range); } }
  const key = a + '|' + b, tok = ++heatTok; let hit = heatCache.get(key);
  if (!hit || Date.now() - hit.at > 300000) {
    const x = await client.fetchHeat(a, b);
    if (tok !== heatTok) return;
    if (!x || !Array.isArray(x.cells)) { toast('The heatmap is not available right now.'); return; }
    hit = { at: Date.now(), x }; heatCache.set(key, hit);
  }
  if (tok !== heatTok) return;
  xl.setHeat(hit.x);
  if (S.heatForced && hit.x.cells.length && S.panel !== 'places') { let a = 90, b = -90, x0 = 180, x1 = -180; for (const q of hit.x.cells) { a = Math.min(a, q[0]); b = Math.max(b, q[0]); x0 = Math.min(x0, q[1]); x1 = Math.max(x1, q[1]); } fitCoords([[x0, a], [x1, b]], 15); }
  if (!hit.x.cells.length && !S.heatForced) toast('Nothing recorded in this period.');
}
function setHeat(on, { keep = false } = {}) { S.on.heat = on; if (!on) S.heatForced = false; if (!keep) settings.set({ layer_heatmap: on }); refreshHeat(); }

/* ---- notes, hexagons, fog of war, scratch map: only fetched while their layer is on ---- */
const moreCache = new Map();
const viewSpan = () => S.scope === 'all' ? [null, null] : S.scope === 'day' ? [S.date, S.date] : [S.range.start, effEnd(S.range)];
function moreGet(key, fn) {
  const hit = moreCache.get(key);
  if (hit && Date.now() - hit.at < 300000) return hit.p;
  const p = fn().catch(() => null); moreCache.set(key, { at: Date.now(), p }); return p;
}
const spanArgs = ([a, b]) => a ? { start: a, end: b } : {};
let moreTok = 0;
async function refreshMore(only) {
  if (!ml || (S.scope !== 'day' && !S.range)) return;
  const tok = ++moreTok, span = viewSpan(), k = span.join('|'), want = only ? [only] : MORE;
  const jobs = [];
  for (const n of want) {
    if (!S.on[n]) continue;
    if (n === 'notes') jobs.push(moreGet('notes|' + k, () => client.getJSON('notes', spanArgs(span))).then(x => {
      if (tok !== moreTok && !only) return; if (!x) return toast('Notes are not available right now.'); ml.setNotes(x.notes); }));
    if (n === 'hex') jobs.push(moreGet('heat|' + k, () => client.getJSON('heat', spanArgs(span))).then(x => {
      if (tok !== moreTok && !only) return; if (!x) return toast('Hexagons are not available right now.'); ml.setHexCells(x); }));
    if (n === 'fog') jobs.push(moreGet('explored', () => client.getJSON('heat/explored', {})).then(x => { if (x) ml.setFogCells(x); else toast('Fog of war is not available right now.'); }));
    if (n === 'scratch') jobs.push(moreGet('countries', () => client.getJSON('insights/countries', {})).then(x => { if (x) ml.setScratch(x); else toast('The scratch map is not available right now.'); }));
  }
  await Promise.all(jobs);
}

/* ---- live position: /now every 60 s while the page is visible (no ActionCable) ---- */
const todayInView = () => S.scope === 'day' ? S.date === todayKey() : S.scope === 'all' || (!!S.range && S.range.start <= todayKey() && S.range.end >= todayKey());
async function refreshNow() {
  if (!xl) return;
  if (!todayInView() || !settings.get('live_map_enabled')) { xl.setNow(null); return; }   // Settings > Live mode
  const j = await client.fetchNow(); if (!todayInView()) return;
  // shapes: {devices:[{lat, lon, fix_ts}]} (live) or a single {lat, lon, ts} object
  let o = null;
  if (j && Array.isArray(j.devices)) o = j.devices.filter(d => d && d.lat != null && d.lon != null).sort((a, b) => Date.parse(b.fix_ts || 0) - Date.parse(a.fix_ts || 0))[0] || null;
  if (!o && j) o = [j, j.point, j.position, j.location, j.last, j.now].find(x => x && typeof x === 'object' && (x.lat ?? x.latitude) != null) || null;
  if (!o) { xl.setNow(null); return; }
  const lat = +(o.lat ?? o.latitude), lon = +(o.lon ?? o.lng ?? o.longitude); if (!isFinite(lat) || !isFinite(lon)) { xl.setNow(null); return; }
  let t = o.fix_ts ?? o.ts ?? o.t ?? o.time ?? o.timestamp ?? o.at; t = typeof t === 'number' ? (t > 1e11 ? t / 1000 : t) : Date.parse(t) / 1000;
  if (isFinite(t) && Date.now() / 1000 - t > 6 * 3600) { xl.setNow(null); return; }   // too old to call "now"
  xl.setNow({ lat, lon, t: isFinite(t) ? t : 0 });
}
setInterval(() => { if (!document.hidden) refreshNow(); }, 60000);
document.addEventListener('visibilitychange', () => { if (!document.hidden) refreshNow(); });

/* ---------- layers tab + settings tab (Dawarich's layer tiles and settings panel) ---------- */
function syncPanes() {
  for (const inp of document.querySelectorAll('[data-layer]')) { inp.checked = !!S.on[inp.dataset.layer]; inp.disabled = inp.dataset.layer === 'raw' && S.scope !== 'day'; }
  const hs = $('#heatscope'); if (hs) { hs.hidden = !S.on.heat || S.heatForced || S.scope === 'all'; for (const r of hs.querySelectorAll('input')) r.checked = (r.value === 'all') === S.heatAll; }
  const sv = $('#heat-scope-view'); if (sv) sv.textContent = S.scope === 'day' ? 'This day' : 'This ' + VIEW_NOUN[S.scope];
  const po = $('#pointopts'); if (po) po.hidden = !S.on.raw;
}
/* map side of a layer switch (the setting itself is saved by setLayer / arrives from the Settings page) */
function applyLayer(name, on) {
  S.on[name] = on;
  if (name === 'raw') { if (dl) dl.setRaw(on); }
  else if (name === 'routes') { if (dl) dl.setRoutes(on); }
  else if (name === 'visits') { if (dl) dl.setVisits(on); }
  else if (name === 'flights') { S.style = { ...styleFrom(settings.all()), flights: on }; if (dl) dl.restyle(); }
  else if (name === 'places') { setPlacesOn(on, { save: false }); return; }
  else if (name === 'heat') { if (!on) S.heatForced = false; refreshHeat(); }
  else if (MORE.includes(name)) { if (ml) ml.show(name, on); refreshMore(name); }
  syncPanes(); legend(); colourKey();
}
function setLayer(name, on) { applyLayer(name, on); settings.set({ [LAYER_KEY[name]]: on }); }
/* legend: only when the colour means something (by mode or by speed) */
function legend() {
  const L = el.legend; L.replaceChildren();
  if (!S.on.routes || S.panel === 'places') { colourKey(); return; }
  // ranges draw from tiles, which have no fix times: speed colouring falls back to colour by mode there
  const tiles = S.scope !== 'day', color = tiles && S.style.color === 'speed' ? 'mode' : S.style.color;
  const modes = new Set();
  if (tiles) { const bm = (S.rangeStats && S.rangeStats.by_mode) || {}; for (const m of MODES) if (bm[m] > 0) modes.add(m); if (S.style.flights === false) modes.delete('flight'); if (!modes.size) return; }
  else { if (!S.journeys.length) return; for (const j of S.journeys) for (const p of j.pieces) modes.add(p.mode); }
  if (color === 'mode') {
    colourKey(modes);   // the period panel's key says this once; a second copy on the map would be clutter
    return;
  } else if (color === 'speed') {
    const stops = S.style.speedScale.split('|').map(s => s.split(':'));
    const bar = h('span', 'legend-speed'); const g = h('i', 'legend-speed__bar'); g.style.background = speedGradient(S.style.speedScale);
    const ticks = h('span', 'legend-speed__ticks'); for (const [v] of stops) ticks.append(h('span', null, String(UNITS.mi ? Math.round(v * .621371) : v)));
    bar.append(g, ticks); L.append(bar, h('span', 'legend-unit', UNITS.mi ? 'mph' : 'km/h'));
  }
}
document.querySelectorAll('[data-layer]').forEach(inp => inp.addEventListener('change', () => setLayer(inp.dataset.layer, inp.checked)));
document.querySelectorAll('input[name="heatScope"]').forEach(r => r.addEventListener('change', () => { if (r.checked) settings.set({ heatmap_scope: r.value === 'all' ? 'all' : 'view' }); }));

/* base map layers (Dawarich: Base map layers toggles), by Protomaps layer id */
const BASE_GROUPS = [['base_road_labels', /^roads_(labels|shields|oneway)/], ['base_address_labels', /^address/], ['base_buildings', /^buildings/],
  ['base_pois', /^pois/], ['base_place_labels', /^places_/], ['base_water_labels', /^water.*label|^earth_label/]];
function applyBase() {
  if (!map || !map.getStyle || !map.getStyle()) return;
  for (const l of map.getStyle().layers || []) {
    if (l.source !== 'protomaps') continue;
    const g = BASE_GROUPS.find(([, re]) => re.test(l.id)); if (!g) continue;
    const vis = settings.get(g[0]) ? 'visible' : 'none';
    if (map.getLayoutProperty(l.id, 'visibility') !== vis) map.setLayoutProperty(l.id, 'visibility', vis);
  }
}
function applyProjection() {
  if (!map || typeof map.setProjection !== 'function') return;
  try { map.setProjection({ type: settings.get('globe_projection') ? 'globe' : 'mercator' }); } catch (e) { /* older MapLibre: flat only */ }
}
function applyUnits() {
  const mi = settings.get('distance_unit') === 'mi'; UNITS.mi = mi;
  rowFacts.clear();   // their places line carries a distance
  if (scaleCtl) scaleCtl.setUnit(mi ? 'imperial' : 'metric');
  if (rangeStats && rangeStats.setUnit) rangeStats.setUnit(mi ? 'mi' : 'km');
  if (S.scope === 'day') { if (S.tl || S.failed) renderDayFeed(); } else if (S.scope === 'all') { if (S.rangeStats) renderAllFeed(); } else if (S.rangeStats) { renderRangeFeed(); for (const [d, x] of rangeData) updateDiaryDay(el.feed, d, { visits: x.summary.visits, facts: x.summary.facts || (x.summary.trips ? null : 'GPS points recorded, no trips.') }); }
  if (cal.open) cal.render();
  legend();
}
function rebuildBasemap() { if (!map) return; map.setStyle(baseStyle(), { diff: false }); }
/* every settings change, from this page's Settings tab or from /settings/ in another tab */
const STYLE_KEYS = ['route_color_mode', 'track_color', 'route_width', 'route_opacity', 'speed_color_scale', 'point_size', 'mark_guessed_routes'];
settings.on(changed => {
  const v = settings.all(), keys = Object.keys(changed);
  if (!keys.length) { setSource(); return; }
  if (keys.some(k => STYLE_KEYS.includes(k))) { S.style = styleFrom(v); if (dl) dl.restyle(); legend(); }
  for (const [name, k] of Object.entries(LAYER_KEY)) if (k in changed && S.on[name] !== !!v[k]) applyLayer(name, !!v[k]);
  if ('heatmap_scope' in changed) { S.heatAll = v.heatmap_scope !== 'view'; refreshHeat(); }
  if ('map_style' in changed || ('globe_projection' in changed && typeof map?.setProjection !== 'function')) rebuildBasemap();
  else if ('globe_projection' in changed) applyProjection();
  if (keys.some(k => k.startsWith('base_'))) applyBase();
  if ('distance_unit' in changed) applyUnits();
  if ('live_map_enabled' in changed) refreshNow();
  syncPanes(); setSource(); syncSpeedNote();
});
const MAP_SECTIONS = ['appearance', 'routes', 'points', 'units', 'live', 'basemap'];
renderSections($('#mapsettings'), MAP_SECTIONS);
{
  const foot = h('div', 'set-foot');
  foot.append(resetButton(keysOf(MAP_SECTIONS)));
  const all = h('a', 'set-foot__link', 'All settings'); all.href = '/settings/'; foot.append(all);
  const src = h('p', 'text-xs set-help set-foot__src'); src.id = 'set-src';
  $('#mapsettings').append(foot, src);
}
/* ranges draw from the route tiles, which have no fix times: say so under the route colour choice when speed is picked */
const speedNote = h('p', 'text-xs set-help set-speed-note', 'Only the Day view has speeds; other views draw by mode.');
{ const sc = $('#mapsettings .tl-speedscale'); if (sc) sc.after(speedNote); }
const syncSpeedNote = () => { speedNote.hidden = settings.get('route_color_mode') !== 'speed'; };
syncSpeedNote();
function setSource() { const n = $('#set-src'); if (n) n.textContent = settings.source === 'server' ? 'Saved to Trace: the same on every device.' : 'Saved in this browser until the Trace server can store settings.'; }
setSource();

/* ---- stepping ---- */
function step(dir) {
  if (S.scope === 'day') { go(shiftDay(S.date, dir)); return; }
  if (S.scope === 'all') return;
  const r = shiftPeriod(S.scope, S.range, dir); if (r.start > todayKey()) return;
  loadRange(S.scope, r.start, r.end, { push: true });
}
function goToday() {
  const t = todayKey(); if (S.scope === 'day' || S.scope === 'all') { go(t); return; }
  const p = S.scope === 'custom' ? { start: addDays(t, -(daysBetween(S.range.start, S.range.end))), end: t } : periodOf(S.scope, t); loadRange(S.scope, p.start, p.end, { push: true });
}
function inferView(a, b) { const w = periodOf('week', a), m = periodOf('month', a); return w.end === b && w.start === a ? 'week' : m.start === a && m.end === b ? 'month' : 'custom'; }
async function applyURL({ push = false } = {}) {
  const q = new URLSearchParams(location.search); S.panel = q.get('panel') === 'places' ? 'places' : 'time';
  const a = q.get('start'), b = q.get('end');
  if (S.panel === 'places') { showTab('search', { push: false }); if (xl) xl.showPlaces(true); pp.load(); }
  else if (S.tab === 'search') showTab('timeline', { push: false });
  if (q.get('view') === 'all') { S.autoDay = null; await loadRange('all', null, null, { push }); return; }
  if (validKey(a) && validKey(b) && a <= b) { const v = q.get('view'); S.autoDay = null; await loadRange(['week', 'month', 'custom'].includes(v) ? v : inferView(a, b), a, b, { push }); return; }
  const d = q.get('date');
  if (validKey(d) && d <= todayKey()) { if (d !== S.autoDay) S.autoDay = null; await load(d, { push }); return; }
  await startView({ push });
}
/* Settings > Start view. The default opens on the last day with trips when today has none yet (looked up in /stats over
   the last 31 days), with "Today: no trips yet" on the map as the way back. */
async function startView({ push = false } = {}) {
  await Promise.race([settings.ready, new Promise(r => setTimeout(r, 1500))]);
  const sv = settings.get('start_view'), t = todayKey();
  if (sv === 'week' || sv === 'month') { const p = periodOf(sv, t); S.autoDay = null; await loadRange(sv, p.start, p.end, { push }); return; }
  let pick = t;
  if (sv !== 'today') {
    try {
      const st = await client.fetchStats(addDays(t, -30), t);
      const days = (st && st.days || []).filter(x => x.trips > 0).map(x => x.date).sort();
      if (days.length && days[days.length - 1] !== t) pick = days[days.length - 1];
    } catch (e) { /* no stats: today */ }
  }
  S.autoDay = pick !== t ? pick : null;
  await load(pick, { push });
}

/* ---------- wiring ---------- */
const go = (d, push = true) => { if (validKey(d) && d <= todayKey()) { if (S.panel === 'places') showTab('timeline', { push: false }); load(d, { push }); } };
$('#fit').onclick = () => {
  select(null);
  if (S.panel === 'places') { const l = pp.filtered(); if (l.length && map) fitCoords(l.map(p => [p.lon, p.lat]), 15); return; }
  fitDay();
};
el.replaytog.onclick = () => {   // opens at the selected item, else just before the day's first journey
  if (!replay) return;
  const first = S.items.find(i => i.type === 'journey');
  const at = S.sel && S.sel.type !== 'gap' ? S.sel.t0 : first ? first.t0 - 60000 : null;
  replay.toggle(at != null ? Math.max(at, dayStart(S.date)) : null);
};
document.addEventListener('pointerdown', e => {
  if (cal.open && !e.target.closest('#period, [data-calbtn]')) closeCal();
});
addEventListener('popstate', () => applyURL());
document.addEventListener('keydown', e => {
  if (e.ctrlKey || e.metaKey || e.altKey) return;
  if (e.target.closest && e.target.closest('dialog')) return;
  const tag = (e.target.tagName || '').toLowerCase(); const typing = tag === 'input' && !/checkbox|radio|range|color/.test(e.target.type) || tag === 'textarea' || tag === 'select' || e.target.isContentEditable;
  if (e.key === 'Escape') {
    if (cal.open) { closeCal(); $('#period-btn').focus(); return; }
    if (S.panelOpen && (S.tab === 'layers' || S.tab === 'settings')) { showTab('timeline'); return; }
    if (S.panel === 'places') { if (pp.card) pp.select(null); else showTab('timeline'); return; }
    if (replay && replay.open && !S.sel) { replay.close(); return; }
    if (S.sel) { select(null); fitDay(); return; }
    if (S.scope !== 'day' && S.openDay) { const o = el.feed.querySelector('details.timeline-day[open]'); if (o) o.open = false; }
    return;
  }
  if (typing) return;
  if (e.key === 'ArrowLeft' && S.panel !== 'places') { e.preventDefault(); step(-1); }
  else if (e.key === 'ArrowRight' && S.panel !== 'places') { e.preventDefault(); step(1); }
  else if (e.key === 't' || e.key === 'T') goToday();
  else if (e.key === 'a' || e.key === 'A') { const b = $('#period-all'); b.checked = !b.checked; b.dispatchEvent(new Event('change')); }
  else if (e.key === 'r' || e.key === 'R') { if (S.scope === 'day') setLayer('raw', !S.on.raw); }
  else if (e.key === 'f' || e.key === 'F') $('#fit').click();
  else if (e.key === 'h' || e.key === 'H') setHeat(!S.on.heat);
  else if (e.key === 'l' || e.key === 'L') showTab('layers', { toggle: true });
  else if (e.key === 's' || e.key === 'S') showTab('settings', { toggle: true });
  else if (e.key === '/') { e.preventDefault(); showTab('search'); setTimeout(() => { const i = $('#phead input'); if (i) i.focus(); }, 0); }
  else if (e.key === 'p' || e.key === 'P') { if (S.scope === 'day') el.replaytog.click(); }
  else if (e.key === ' ' && replay && replay.open && (e.target === document.body || e.target.tagName === 'CANVAS')) { e.preventDefault(); replay.togglePlay(); }
  else if ((e.key === 'ArrowDown' || e.key === 'ArrowUp') && el.feed.contains(e.target)) {
    const rows = [...el.feed.querySelectorAll('.visit-row, .journey-leg, .timeline-diary-head')].filter(n => n.offsetParent);
    const i = rows.indexOf(e.target.closest('.visit-row, .journey-leg, .timeline-diary-head'));
    if (i >= 0) { e.preventDefault(); (rows[i + (e.key === 'ArrowDown' ? 1 : -1)] || rows[i]).focus(); }
  }
});
document.addEventListener('themechange', () => { if (!map) return; rebuildBasemap(); if (cal.open) cal.render(); legend(); });

/* bottom sheet (phone) */
const sheet = (function () {
  const grab = $('#grab'), order = ['s-peek', 's-half', 's-full'];
  const cur = () => order.find(c => el.panel.classList.contains(c)) || 's-half';
  const set = c => { order.forEach(o => el.panel.classList.toggle(o, o === c)); el.panel.style.height = ''; };
  let sy = 0, sh = 0, moved = false, id = null;
  grab.addEventListener('pointerdown', e => { id = e.pointerId; sy = e.clientY; sh = el.panel.offsetHeight; moved = false; grab.setPointerCapture(id); el.panel.classList.add('drag'); });
  grab.addEventListener('pointermove', e => { if (id == null) return; const dy = sy - e.clientY; if (Math.abs(dy) > 6) moved = true;
    if (moved) el.panel.style.height = Math.max(100, Math.min(el.panel.parentElement.offsetHeight - 12, sh + dy)) + 'px'; });
  const end = () => { if (id == null) return; id = null; el.panel.classList.remove('drag');
    if (!moved) { set(order[(order.indexOf(cur()) + 1) % 3]); return; }
    const H = el.panel.parentElement.offsetHeight, f = el.panel.offsetHeight / H;
    set(f < .3 ? 's-peek' : f < .72 ? 's-half' : 's-full'); };
  grab.addEventListener('pointerup', end); grab.addEventListener('pointercancel', end);
  grab.addEventListener('keydown', e => { if (e.key === 'ArrowUp') set(order[Math.min(2, order.indexOf(cur()) + 1)]); if (e.key === 'ArrowDown') set(order[Math.max(0, order.indexOf(cur()) - 1)]); });
  return { set, cur };
})();

/* ---------- go ---------- */
mountNav('map', $('#trace'));
setShortcuts([['← →', 'Previous / next day or period'], ['T', 'Today'], ['A', 'All time'], ['F', 'Fit the view'], ['L', 'Layers'], ['S', 'Settings'], ['/', 'Search places'],
  ['R', 'Raw GPS points'], ['H', 'Heatmap'], ['P', 'Replay the day'], ['Space', 'Play / pause the replay'], ['↑ ↓', 'Move through the timeline'], ['Esc', 'Close, clear the selection']]);
syncPanes(); syncTabs();
await initMap();
await applyURL();
if (S.on.places) pp.load();
window.trace = { S, map: () => map, select, load, loadRange, dl: () => dl, replay: () => replay, openDiaryDay, settings, setLayer, applyLayer, ml: () => ml, showTab, closePanel, openCal, closeCal, applyBase };
if (new URLSearchParams(location.search).has('debug')) setTimeout(() => { const m = map; document.body.dataset.dbg = JSON.stringify({ layers: m && m.getStyle().layers.map(l => l.id), n: dl && dl.data.route.features.length, loaded: m && m.loaded() }); }, 4000);
