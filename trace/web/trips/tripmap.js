/* Trace Trips: the trip map. Follows Dawarich 1.23.0's trip page map (AGPL-3.0):
   app/javascript/maps_maplibre/layers/trip_routes_tile_layer.js (one line layer coloured per day with
   generateDayPalette from utils/day_route_collections.js, 3 px, opacity .9, round joins; an open day is emphasised:
   4 px and opaque, the other days 2 px at .25) and controllers/trip_maplibre_controller.js (fitBounds padding 50,
   maxZoom 15; clicking a line opens that day in the accordion).
   Trace's way of drawing kept from the map page (web/trace.js + dw/adapter/layers.js): the PMTiles
   basemap, lines inserted under the basemap's first symbol layer so labels stay on top, as-recorded pieces cleaned
   for drawing (vendor/line_prep.js), straight / filled pieces half width at 50 %, flights as great-circle arcs. */
import { BASEMAP } from '/shell/config.js';
import { routeFeatures } from './vendor/line_prep.js';
import { css, isDark, dayKeyOf } from '/insights/common.js';
import { hasWebGL, load2D, newMap, libOf } from '/shell/maplib.js';

/* The travel palette is the only colour on the map: a route line is coloured by how that piece was travelled, the
   same as the map page, the matcher and the ribbons in the page. Day grouping is still how the page selects. */
const MODE_FALLBACK = '#a6a39b';
const modeColour = m => css('--m-' + (m && m !== 'raw' ? m : 'unknown')) || MODE_FALLBACK;
/* kept exported for callers that still ask for a day palette (no longer used to colour routes) */
const PALETTE = ['#6366F1', '#F43F5E', '#10B981', '#F59E0B', '#0EA5E9', '#A855F7', '#F97316', '#14B8A6', '#EC4899', '#84CC16', '#06B6D4', '#D946EF'];
export function dayPalette(n) {
  if (n === 1) return [PALETTE[0]];
  if (n <= PALETTE.length) return PALETTE.slice(0, n);
  return Array.from({ length: n }, (_, i) => `hsl(${(i * (360 / n)) % 360}, 70%, 55%)`);
}
export const FALLBACK = '#6366F1';

/* /match journeys (pieces c = [[lat, lon, epoch s]]) -> Trace's neutral journeys (as dw/adapter/trace_client.js) */
export function normJourneys(list) {
  const out = [];
  for (const j of list || []) {
    const t0 = Date.parse(j.t0), t1 = Date.parse(j.t1), pieces = [];
    for (const p of j.pieces || []) {
      if (p.mode === 'stay' || p.kind === 'stay' || !p.c || p.c.length < 2) continue;
      const c = p.c;
      pieces.push({ mode: p.kind === 'raw' || p.mode === 'raw' ? 'raw' : p.mode, kind: p.kind, km: p.km, coords: c.map(x => [x[1], x[0]]),
        times: c.map(x => x[2] == null ? null : x[2] * 1000), t0: (c[0][2] ?? t0 / 1000) * 1000, t1: (c[c.length - 1][2] ?? t1 / 1000) * 1000, unlinked: !!p.u });   // u: the engine left it unconnected (never drawn)
    }
    out.push({ id: j.id, t0, t1, status: j.status || null, km: j.km, modes: j.modes || {}, pieces, day: dayKeyOf(t0) });
  }
  return out;
}

let libP = null;
export function loadMapLib() {
  if (!libP) libP = (async () => {
    if (!hasWebGL()) return load2D();   // no WebGL: the same map in 2D (/shell/map2d.js)
    const m = await import('/lib/maplibre-gl.js').catch(() => null);
    const L = (m && m.Map) ? m : (m && m.default && m.default.Map ? m.default : globalThis.maplibregl);
    if (!L) throw new Error('maplibre-gl not available');
    if (window.pmtiles) { try { L.addProtocol('pmtiles', new pmtiles.Protocol().tile); } catch {} }
    return L;
  })();
  return libP;
}
/* the map page's offline basemap (web/trace.js baseStyle) */
function baseStyle() {
  const flavor = isDark() ? 'dark' : 'light', base = new URL('/lib/', location.href).href;
  if (window.pmtiles && window.basemaps && BASEMAP) {
    return { version: 8, glyphs: base + 'fonts/{fontstack}/{range}.pbf', sprite: base + 'sprites/v4/' + flavor,
      sources: { protomaps: { type: 'vector', url: 'pmtiles://' + BASEMAP, attribution: '© OpenStreetMap contributors · Protomaps' } },
      layers: basemaps.layers('protomaps', basemaps.namedFlavor(flavor), { lang: 'en' }) };
  }
  return { version: 8, sources: {}, layers: [{ id: 'bg', type: 'background', paint: { 'background-color': css('--surface-2') || '#eee' } }] };
}
const firstSymbolId = map => { const l = (map.getStyle().layers || []).find(x => x.type === 'symbol'); return l ? l.id : undefined; };
const EMPTY = { type: 'FeatureCollection', features: [] };

export class TripMap {
  constructor(el, { onDayClick } = {}) { this.el = el; this.onDayClick = onDayClick; this.fc = EMPTY; this.colors = new Map(); this.sel = null; this.bounds = null; this.dayBounds = {}; }
  async init() {
    let L = await loadMapLib();
    const map = this.map = await newMap(L, { container: this.el, style: baseStyle(), center: [0, 20], zoom: 1.5, minZoom: 1.5,
      attributionControl: { compact: true }, dragRotate: false, pitchWithRotate: false, cooperativeGestures: false });
    L = this.L = libOf(map, L);
    map.touchZoomRotate.disableRotation();
    map.addControl(new L.NavigationControl({ showCompass: false }), 'top-right');
    map.addControl(new L.ScaleControl({ unit: 'metric' }), 'bottom-right');
    const blank = id => { if (!map.hasImage(id)) map.addImage(id, { width: 1, height: 1, data: new Uint8Array(4) }); };
    if (typeof map.setMissingStyleImageResolver === 'function') map.setMissingStyleImageResolver(blank); else map.on('styleimagemissing', e => blank(e.id));
    map.on('error', e => { if (e && e.error && !/pmtiles|sprite|glyph|tile|Failed to fetch|404|AbortError/i.test(String(e.error.message || e.error))) console.warn('map', e.error); });
    map.on('style.load', () => { this.ready = true; this.mount(); });
    map.on('click', 'trip-routes-hit', e => { const f = e.features && e.features[0]; if (f && this.onDayClick) this.onDayClick(f.properties.day); });
    map.on('mouseenter', 'trip-routes-hit', () => { map.getCanvas().style.cursor = 'pointer'; });
    map.on('mouseleave', 'trip-routes-hit', () => { map.getCanvas().style.cursor = ''; });
    // theme changes rebuild the basemap (the page's colours follow the theme; MapLibre cannot read CSS variables)
    const restyle = () => { const d = isDark(); if (d !== this.dark) { this.dark = d; this.ready = false; map.setStyle(baseStyle()); } };
    this.dark = isDark();
    new MutationObserver(restyle).observe(document.documentElement, { attributes: true, attributeFilter: ['data-theme'] });
    try { matchMedia('(prefers-color-scheme: dark)').addEventListener('change', restyle); } catch {}
    if (window.ResizeObserver) new ResizeObserver(() => map.resize()).observe(this.el);
    // no basemap configured on the server: say so, so a plain map does not look broken
    if (!BASEMAP) {
      const chip = document.createElement('div'); chip.className = 'trip-map__cover'; chip.setAttribute('role', 'status');
      chip.textContent = 'No basemap set up (README, Basemap)'; this.el.parentElement.append(chip);
    }
    return this;
  }
  /* journeys: normJourneys(); colors: Map(day -> colour) */
  setData(journeys, colors) {
    this.colors = colors;
    const byJ = new Map(journeys.map(j => [j.id, j.day]));
    const fc = routeFeatures(journeys);
    for (const f of fc.features) f.properties.day = byJ.get(f.properties.jid) || '';
    this.fc = fc;
    const all = [], per = {};
    for (const f of fc.features) for (const c of f.geometry.coordinates) { all.push(c); (per[f.properties.day] ||= []).push(c); }
    this.bounds = bbox(all); this.dayBounds = Object.fromEntries(Object.entries(per).map(([k, v]) => [k, bbox(v)]));
    if (this.ready) this.mount();
  }
  colorExpr() {
    const pairs = [];
    for (const m of ['walk', 'cycle', 'drive', 'train', 'flight', 'raw']) pairs.push(m, modeColour(m));
    return ['match', ['get', 'mode'], ...pairs, MODE_FALLBACK];
  }
  mount() {
    const m = this.map; if (!m || !this.ready) return;
    const src = m.getSource('trip-routes');
    if (src) src.setData(this.fc); else m.addSource('trip-routes', { type: 'geojson', data: this.fc });
    const before = firstSymbolId(m);
    if (!m.getLayer('trip-routes-layer')) {
      m.addLayer({ id: 'trip-routes-layer', type: 'line', source: 'trip-routes', layout: { 'line-join': 'round', 'line-cap': 'round' }, paint: {} }, before);
      m.addLayer({ id: 'trip-routes-hit', type: 'line', source: 'trip-routes', layout: { 'line-join': 'round', 'line-cap': 'round' }, paint: { 'line-color': '#000', 'line-width': 14, 'line-opacity': 0 } }, before);
    }
    this.paint();
    if (!this.didFit && this.bounds) { this.didFit = true; this.fitTo(this.bounds, false); }
  }
  paint() {
    const m = this.map; if (!m || !m.getLayer('trip-routes-layer')) return;
    const thin = ['boolean', ['get', 'thin'], false], s = this.sel;
    const isDay = ['==', ['get', 'day'], s || ''];
    m.setPaintProperty('trip-routes-layer', 'line-color', this.colorExpr());
    m.setPaintProperty('trip-routes-layer', 'line-width', s ? ['case', isDay, ['case', thin, 2, 4], ['case', thin, 1, 2]] : ['case', thin, 1.5, 3]);
    m.setPaintProperty('trip-routes-layer', 'line-opacity', s ? ['case', isDay, ['case', thin, .6, 1], .25] : ['case', thin, .5, .9]);
  }
  selectDay(day, { fit = true } = {}) {
    this.sel = day; this.paint();
    if (!fit) return;
    if (day && this.dayBounds[day]) this.fitTo(this.dayBounds[day]); else this.fit();
  }
  fit() { if (this.bounds) this.fitTo(this.bounds); }
  fitTo(b, animate = true) {
    if (!this.map || !b) return;
    const w = this.el.clientWidth, h = this.el.clientHeight, p = Math.max(16, Math.min(50, Math.floor(Math.min(w, h) / 6)));
    const pad = { top: p, left: p, right: p + 12, bottom: p + 24 };   // clear of the scale bar and attribution
    this.map.fitBounds(b, { padding: pad, maxZoom: 15, duration: animate && !matchMedia('(prefers-reduced-motion: reduce)').matches ? 600 : 0 });
  }
}
export function bbox(coords) {
  if (!coords.length) return null;
  let a = Infinity, b = Infinity, c = -Infinity, d = -Infinity;
  for (const [x, y] of coords) { if (x < a) a = x; if (y < b) b = y; if (x > c) c = x; if (y > d) d = y; }
  return [[a, b], [c, d]];
}

/* Card thumbnail: the trip's lines as an SVG in Web Mercator, coloured per day (Dawarich previews the routes on a
   small map; a regional basemap may have no tiles there, so the lines alone carry the shape). */
export function thumbSVG(journeys, colors = null, focus = null, w = 320, hgt = 200) {
  const fc = routeFeatures(journeys);
  // a trip with a flight: frame the destination (ground lines near its longest stay), not the whole flight
  // (or lines far apart without a flight line: flights that are only timeline gaps would show the drive to the
  // airport at home and the destination as two specks)
  let x0 = 180, x1 = -180, y0 = 90, y1 = -90;
  for (const f of fc.features) for (const [x, y] of f.geometry.coordinates) { x0 = Math.min(x0, x); x1 = Math.max(x1, x); y0 = Math.min(y0, y); y1 = Math.max(y1, y); }
  const flew = fc.features.some(f => f.properties.mode === 'flight') || x1 - x0 > 4 || y1 - y0 > 3;
  const near = focus && flew ? c => Math.abs(c[0] - focus[0]) * Math.cos(focus[1] * Math.PI / 180) < 1.4 && Math.abs(c[1] - focus[1]) < 1.4 : null;
  const day = new Map(journeys.map(j => [j.id, j.day]));
  const merc = ([x, y]) => [x / 360 + .5, .5 - Math.log(Math.tan(Math.PI / 4 + Math.max(-85, Math.min(85, y)) * Math.PI / 360)) / (2 * Math.PI)];
  const lines = fc.features.map(f => ({ day: day.get(f.properties.jid), mode: f.properties.mode, thin: f.properties.thin, pts: f.geometry.coordinates.map(merc) }));
  let all = near ? fc.features.filter(f => !f.properties.thin).flatMap(f => f.geometry.coordinates.filter(near)).map(merc) : [];
  if (all.length < 2) all = lines.flatMap(l => l.pts);
  if (!all.length) return '';
  let [a, b, c, d] = [Infinity, Infinity, -Infinity, -Infinity];
  for (const [x, y] of all) { a = Math.min(a, x); b = Math.min(b, y); c = Math.max(c, x); d = Math.max(d, y); }
  const pad = 16, sx = (w - 2 * pad) / Math.max(c - a, 1e-7), sy = (hgt - 2 * pad) / Math.max(d - b, 1e-7), s = Math.min(sx, sy);
  const ox = (w - (c - a) * s) / 2, oy = (hgt - (d - b) * s) / 2;
  const path = pts => { let p = '', lx = null, ly = null;
    for (const [x, y] of pts) { const X = ox + (x - a) * s, Y = oy + (y - b) * s; if (lx != null && Math.abs(X - lx) < .6 && Math.abs(Y - ly) < .6) continue; p += (p ? 'L' : 'M') + X.toFixed(1) + ' ' + Y.toFixed(1); lx = X; ly = Y; }
    return p; };
  return '<svg viewBox="0 0 ' + w + ' ' + hgt + '" preserveAspectRatio="xMidYMid slice" aria-hidden="true">' +
    lines.map(l => '<path d="' + path(l.pts) + '" fill="none" stroke="' + modeColour(l.mode) + '" stroke-width="' + (l.thin ? 1.25 : 2.25) + '" stroke-opacity="' + (l.thin ? .55 : 1) + '" stroke-linecap="round" stroke-linejoin="round"/>').join('') + '</svg>';
}
