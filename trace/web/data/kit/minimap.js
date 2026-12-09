import { BASEMAP } from '/shell/config.js';
import { hasWebGL, load2D, newMap, libOf } from '/shell/maplib.js';
/* Trace kit: a MapLibre map on the offline PMTiles basemap (same style the map page builds in web/trace.js),
   plus Dawarich's point / place / visit / note marker styling (values from Dawarich 1.23.0 layers, AGPL-3.0-or-later:
   places_layer.js radius fill + outline + centre dot, points as raw fixes, visit dots, note pins). The colours are the
   theme's: ink for places, notes and selection; --m-raw only for raw fixes and --m-stay for stays, as the map page does.
   Own code; nothing remote.
   Needs in the page: /lib/maplibre-gl.css, <script src="/lib/pmtiles.js">, <script src="/lib/basemaps.js">.
   Without WebGL the same map is drawn in 2D (/shell/maplib.js, /shell/map2d.js): same API, nothing to change here. */
let lib = null;
async function loadLib() {
  if (lib) return lib;
  if (!hasWebGL()) return (lib = await load2D());
  const m = await import('/lib/maplibre-gl.js').catch(() => null);
  lib = (m && m.Map) ? m : (m && m.default && m.default.Map ? m.default : globalThis.maplibregl);
  if (!lib) throw new Error('maplibre-gl not available');
  if (window.pmtiles) { try { lib.addProtocol('pmtiles', new pmtiles.Protocol().tile); } catch {} }
  return lib;
}
const dark = () => window.Shell ? Shell.dark() : matchMedia('(prefers-color-scheme: dark)').matches;
const tok = (n, f) => (getComputedStyle(document.documentElement).getPropertyValue(n).trim() || f);
/* Marker colours come from the theme: ink for places and notes, the travel palette only for what the palette means
   (raw fixes are --m-raw, stays are --m-stay, selection and unknown are ink/neutral). Getters, so the values are read
   when the map paints them, and every layer below paints late so a theme switch repaints correctly. */
export const COLORS = {
  get place() { return tok('--text-2', '#56534b'); },
  get archived() { return tok('--text-3', '#7e7a71'); },
  get point() { return tok('--m-raw', '#d1435b'); },
  get selected() { return tok('--text', '#1a1916'); },
  get note() { return tok('--text-2', '#56534b'); },
  get halo() { return tok('--sel-line', '#1a1916'); },
  get track() { return tok('--m-raw', '#d1435b'); },
  get ring() { return tok('--surface-1', '#fffefb'); },
  visit: () => tok('--m-stay', '#8a8f99'),
  get excluded() { return tok('--m-unknown', '#a6a39b'); },
};
function baseStyle() {
  const flavor = dark() ? 'dark' : 'light';
  const base = new URL('/lib/', location.href).href;
  if (window.pmtiles && window.basemaps && BASEMAP) {
    return { version: 8, glyphs: base + 'fonts/{fontstack}/{range}.pbf', sprite: base + 'sprites/v4/' + flavor,
      sources: { protomaps: { type: 'vector', url: 'pmtiles://' + BASEMAP, attribution: '© OpenStreetMap contributors · Protomaps' } },
      layers: basemaps.layers('protomaps', basemaps.namedFlavor(flavor), { lang: 'en' }) };
  }
  return { version: 8, sources: {}, layers: [{ id: 'bg', type: 'background', paint: { 'background-color': tok('--surface-2', '#eee') } }] };
}
export const EMPTY = { type: 'FeatureCollection', features: [] };

/* circle polygon (64 steps) for a radius in metres */
export function circle(lon, lat, r, props = {}) {
  const pts = [], k = r / 6371000, la = lat * Math.PI / 180, lo = lon * Math.PI / 180;
  for (let i = 0; i <= 64; i++) {
    const b = i / 64 * 2 * Math.PI;
    const la2 = Math.asin(Math.sin(la) * Math.cos(k) + Math.cos(la) * Math.sin(k) * Math.cos(b));
    const lo2 = lo + Math.atan2(Math.sin(b) * Math.sin(k) * Math.cos(la), Math.cos(k) - Math.sin(la) * Math.sin(la2));
    pts.push([lo2 * 180 / Math.PI, la2 * 180 / Math.PI]);
  }
  return { type: 'Feature', geometry: { type: 'Polygon', coordinates: [pts] }, properties: props };
}
export const pointF = (lon, lat, props = {}) => ({ type: 'Feature', geometry: { type: 'Point', coordinates: [lon, lat] }, properties: props });

/* MiniMap: map + named overlay sets. layers(map) is called on every style load (theme change rebuilds the basemap). */
export class MiniMap {
  constructor(el, { center = [0, 20], zoom = 2, interactive = true, onReady } = {}) {
    this.el = el; this.sources = {}; this.layerDefs = []; this.handlers = []; this.ready = false; this.onReady = onReady; this.viewed = false;
    this.promise = this.init(center, zoom, interactive).catch(e => { console.warn('map', e); el.classList.add('dw-map--off'); el.textContent = 'Map not available.'; });
  }
  async init(center, zoom, interactive) {
    let L = await loadLib();
    const map = this.map = await newMap(L, { container: this.el, style: baseStyle(), center, zoom, minZoom: 2, attributionControl: { compact: true },
      dragRotate: false, pitchWithRotate: false, interactive });
    L = this.L = libOf(map, L);
    if (interactive) { map.touchZoomRotate.disableRotation(); map.addControl(new L.NavigationControl({ showCompass: false }), 'top-right'); }
    const blank = id => { if (!map.hasImage(id)) map.addImage(id, { width: 1, height: 1, data: new Uint8Array(4) }); };
    if (typeof map.setMissingStyleImageResolver === 'function') map.setMissingStyleImageResolver(blank); else map.on('styleimagemissing', e => blank(e.id));
    map.on('error', e => { if (e && e.error && !/pmtiles|sprite|glyph|tile|Failed to fetch|404|AbortError/i.test(String(e.error.message || e.error))) console.warn('map', String(e.error.message || e.error)); });
    map.on('style.load', () => { this.mountAll(); this.ready = true; if (!this.viewed) this.home(); if (this.onReady) { const f = this.onReady; this.onReady = null; f(this); } });
    document.addEventListener('themechange', () => map.setStyle(baseStyle(), { diff: false }));
    new ResizeObserver(() => map.resize()).observe(this.el);
    return map;
  }
  whenReady() { return new Promise(r => { if (this.ready) r(this); else { const prev = this.onReady; this.onReady = m => { prev && prev(m); r(m); }; } }); }
  /* define a source + its layers once; they are re-added after every style load */
  define(id, layers) { this.sources[id] = this.sources[id] || EMPTY; this.layerDefs.push(...layers.map(l => ({ ...l, source: id }))); if (this.ready) this.mountAll(); }
  mountAll() {
    const m = this.map;
    for (const [id, data] of Object.entries(this.sources)) { if (!m.getSource(id)) m.addSource(id, { type: 'geojson', data }); }
    for (const l of this.layerDefs) { if (!m.getLayer(l.id)) { const def = { ...l }; delete def.paintFn; if (l.paintFn) def.paint = l.paintFn(); m.addLayer(def); } }
  }
  set(id, fc) { this.sources[id] = fc; const s = this.map && this.map.getSource(id); if (s) s.setData(fc); }
  on(ev, layer, fn) { this.whenReady().then(() => this.map.on(ev, layer, fn)); }
  /* nothing to fit (no notes, no points on the page): show the busiest place the server knows, so the map is the
     place you live rather than a blank rectangle. The coordinate comes from /api/places/list; nothing is invented. */
  async home() {
    if (!this.map || this.viewed) return;
    this.viewed = true;
    try {
      const r = await fetch('/api/places/list', { headers: { Accept: 'application/json' } });
      if (!r.ok) return;
      const d = await r.json(), list = (d.places || []).filter(p => isFinite(p.lat) && isFinite(p.lon) && !p.archived);
      const p = list.find(x => x.type === 'home') || list.sort((a, b) => (b.visits || 0) - (a.visits || 0))[0];
      if (p) this.map.jumpTo({ center: [p.lon, p.lat], zoom: 12 });
    } catch (e) { /* leave the map where it is */ }
  }
  fit(coords, { maxZoom = 16, padding = 48, animate = false } = {}) {
    if (!this.map || !coords.length) return;
    this.viewed = true;
    let w = 180, s = 90, e = -180, n = -90;
    for (const [x, y] of coords) { w = Math.min(w, x); e = Math.max(e, x); s = Math.min(s, y); n = Math.max(n, y); }
    if (w === e && s === n) { this.map.jumpTo({ center: [w, s], zoom: Math.min(maxZoom, 15) }); return; }
    try { this.map.fitBounds([[w, s], [e, n]], { padding, maxZoom, animate }); } catch {}
  }
  cursor(c) { if (this.map) this.map.getCanvas().style.cursor = c; }
}

/* Layer recipes for the maps on Places, Points and Notes. Paints are functions so a theme switch (which rebuilds the
   style) resolves the token again. Shape and behaviour are unchanged: fills for a place boundary, circles for a centre,
   a raw-fix track, visit dots and note pins. */
const paint = o => () => o;
export const recipes = {
  places: id => [
    { id: id + '-fill', type: 'fill', filter: ['==', ['get', 'kind'], 'boundary'], paintFn: paint({
      'fill-color': ['case', ['get', 'archived'], COLORS.archived, ['coalesce', ['get', 'color'], COLORS.place]],
      'fill-opacity': ['case', ['get', 'archived'], .04, ['get', 'sel'], .14, .07] }) },
    { id: id + '-outline', type: 'line', filter: ['all', ['==', ['get', 'kind'], 'boundary'], ['!', ['to-boolean', ['get', 'draft']]]], paintFn: paint({
      'line-color': ['case', ['get', 'archived'], COLORS.archived, ['coalesce', ['get', 'color'], COLORS.place]],
      'line-width': ['case', ['get', 'sel'], 2.5, 1.5], 'line-opacity': ['case', ['get', 'archived'], .3, ['get', 'sel'], 1, .55] }) },
    { id: id + '-draft', type: 'line', filter: ['all', ['==', ['get', 'kind'], 'boundary'], ['to-boolean', ['get', 'draft']]], paintFn: paint({
      'line-color': COLORS.place, 'line-width': 2.5, 'line-dasharray': [2, 1.5] }) },
    { id: id + '-halo', type: 'circle', filter: ['all', ['==', ['get', 'kind'], 'center'], ['to-boolean', ['get', 'sel']]], paintFn: paint({
      'circle-radius': 18, 'circle-color': 'transparent', 'circle-stroke-color': COLORS.halo, 'circle-stroke-width': 3, 'circle-stroke-opacity': .35 }) },
    { id, type: 'circle', filter: ['==', ['get', 'kind'], 'center'], paintFn: paint({
      'circle-radius': ['interpolate', ['linear'], ['zoom'], 8, 4, 12, 7, 15, 10],
      'circle-color': ['case', ['get', 'archived'], COLORS.archived, ['coalesce', ['get', 'color'], COLORS.place]],
      'circle-stroke-width': 1.5, 'circle-stroke-color': COLORS.ring, 'circle-stroke-opacity': ['case', ['get', 'archived'], .4, 1],
      'circle-opacity': ['case', ['get', 'archived'], .4, .9] }) },
    { id: id + '-label', type: 'symbol', filter: ['all', ['==', ['get', 'kind'], 'center'], ['any', ['get', 'sel'], ['>=', ['zoom'], 13.5]]],
      layout: { 'symbol-sort-key': ['case', ['to-boolean', ['get', 'sel']], 0, 1], 'text-field': ['get', 'name'], 'text-font': ['Noto Sans Medium'], 'text-size': 12, 'text-offset': [0, 1.3], 'text-anchor': 'top', 'text-max-width': 12, 'text-optional': true },
      paintFn: () => ({ 'text-color': tok('--text', '#1a1916'), 'text-halo-color': tok('--surface-1', '#fffefb'), 'text-halo-width': 1.5 }) },
  ],
  points: id => [
    { id: id + '-line', type: 'line', filter: ['==', ['geometry-type'], 'LineString'], layout: { 'line-join': 'round', 'line-cap': 'round' },
      paintFn: paint({ 'line-color': COLORS.track, 'line-width': 1.5, 'line-opacity': .45 }) },
    { id, type: 'circle', filter: ['==', ['geometry-type'], 'Point'], paintFn: paint({
      'circle-radius': ['interpolate', ['linear'], ['zoom'], 10, 2.5, 15, 4, 18, 6],
      'circle-color': ['case', ['get', 'excluded'], COLORS.excluded, COLORS.point],
      'circle-opacity': ['case', ['get', 'excluded'], .55, 1],
      'circle-stroke-width': 1.5, 'circle-stroke-color': COLORS.ring }) },
    { id: id + '-sel-halo', type: 'circle', filter: ['all', ['==', ['geometry-type'], 'Point'], ['get', 'sel']], paintFn: paint({ 'circle-radius': 9, 'circle-color': COLORS.selected, 'circle-opacity': .18 }) },
    { id: id + '-sel', type: 'circle', filter: ['all', ['==', ['geometry-type'], 'Point'], ['get', 'sel']], paintFn: paint({ 'circle-radius': 5, 'circle-color': COLORS.selected, 'circle-stroke-width': 1.5, 'circle-stroke-color': COLORS.ring }) },
  ],
  visits: id => [
    { id: id + '-halo', type: 'circle', filter: ['get', 'sel'], paintFn: paint({ 'circle-radius': 16, 'circle-color': 'transparent', 'circle-stroke-color': COLORS.halo, 'circle-stroke-width': 2, 'circle-stroke-opacity': .5 }) },
    { id, type: 'circle', paintFn: () => ({ 'circle-radius': ['interpolate', ['linear'], ['zoom'], 9, 6, 14, 12],
      'circle-color': ['match', ['get', 'status'], 'declined', COLORS.archived, 'suggested', COLORS.visit(), COLORS.visit()],
      'circle-opacity': ['match', ['get', 'status'], 'suggested', .5, 'declined', .45, .9],
      'circle-stroke-width': 1.5, 'circle-stroke-color': COLORS.ring }) },
  ],
  notes: id => [
    { id: id + '-halo', type: 'circle', filter: ['get', 'sel'], paintFn: paint({ 'circle-radius': 16, 'circle-color': 'transparent', 'circle-stroke-color': COLORS.halo, 'circle-stroke-width': 2, 'circle-stroke-opacity': .5 }) },
    { id, type: 'circle', paintFn: paint({ 'circle-radius': ['case', ['get', 'sel'], 9, 6], 'circle-color': COLORS.note, 'circle-stroke-width': ['case', ['get', 'sel'], 3, 2], 'circle-stroke-color': COLORS.ring }) },
  ],
};
