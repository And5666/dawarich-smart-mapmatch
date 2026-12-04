/* Trace settings, shared by the map page's Settings tab and the Settings page.
   One flat {key: value} map. Read: GET /api/settings ({settings: {...}}, defaults filled in by the server).
   Write: POST /api/settings {key: value} with X-Trace: 1 (each POST is new rows server-side; latest wins).
   Until the server answers, and whenever it cannot, the values live in this browser (localStorage 'trace.settings'),
   so the page always works; `source` says which one is in use. Keys follow Dawarich's user settings where one exists. */
const API = '/api/settings';
const LS = 'trace.settings';
export const SPEED_SCALE = '0:#00ff00|15:#00ffff|30:#ff00ff|50:#ffff00|100:#ff3300';   // Dawarich's default speed_color_scale
export const DEFAULTS = {
  map_style: 'auto',              // auto (follows the app theme) | light | dark | white | grayscale | black (Protomaps flavours)
  globe_projection: false,
  start_view: 'last_active',      // last_active | today | week | month
  live_map_enabled: true,
  distance_unit: 'km',            // km | mi
  route_color_mode: 'single',     // single | mode | speed
  track_color: '#6366F1',         // Dawarich's track colour
  route_width: 3,
  route_opacity: 1,
  mark_guessed_routes: false,     // guessed pieces (no GPS: routed or straight) look like every other line unless this is on
  speed_color_scale: SPEED_SCALE,
  point_size: 'medium',           // small | medium | large
  layer_routes: true, layer_points: false, layer_flights: true, layer_visits: true, layer_places: false, layer_heatmap: false,
  layer_notes: false, layer_hexagons: false, layer_fog: false, layer_scratch: false,
  heatmap_scope: 'all',           // all | view
  base_road_labels: true, base_buildings: true, base_address_labels: true, base_pois: true, base_place_labels: true, base_water_labels: true,
};
const ls = { get() { try { return JSON.parse(localStorage.getItem(LS) || 'null'); } catch { return null; } },
             set(v) { try { localStorage.setItem(LS, JSON.stringify(v)); } catch {} } };

/* settings saved by the older map page (before ) */
function legacy() {
  const o = {};
  try {
    const l = JSON.parse(localStorage.getItem('trace.lines') || 'null');
    if (l) { if (l.color) o.route_color_mode = l.color; if (l.trackColor) o.track_color = l.trackColor; if (+l.width) o.route_width = +l.width; }
    const y = JSON.parse(localStorage.getItem('trace.layers') || 'null');
    if (y) for (const [k, v] of Object.entries({ routes: 'layer_routes', raw: 'layer_points', visits: 'layer_visits', places: 'layer_places', heat: 'layer_heatmap' })) if (k in y) o[v] = !!y[k];
    const h = localStorage.getItem('trace.heatall'); if (h != null) o.heatmap_scope = h === '0' ? 'view' : 'all';
  } catch {}
  return o;
}
function clean(o) {
  const out = {};
  for (const [k, d] of Object.entries(DEFAULTS)) {
    if (!(k in (o || {}))) continue;
    let v = o[k];
    if (typeof d === 'boolean') v = v === true || v === 'true' || v === 1;
    else if (typeof d === 'number') { v = +v; if (!isFinite(v)) continue; }
    else if (typeof v !== 'string') continue;
    out[k] = v;
  }
  return out;
}

class Store {
  constructor() {
    const cached = ls.get();
    this.values = { ...DEFAULTS, ...clean(cached || legacy()) };
    this.source = 'browser';      // 'server' once GET /settings answered
    this.listeners = new Set();
    this.pending = {}; this.timer = null; this.ready = this.fetch();
  }
  get(k) { return k in this.values ? this.values[k] : DEFAULTS[k]; }
  all() { return { ...this.values }; }
  on(fn) { this.listeners.add(fn); return () => this.listeners.delete(fn); }
  emit(changed) { for (const fn of this.listeners) try { fn(changed, this.values); } catch (e) { console.warn('settings listener', e); } }
  async fetch() {
    try {
      const r = await fetch(API, { headers: { Accept: 'application/json' }, cache: 'no-store' });
      if (!r.ok) throw new Error(r.status);
      const j = await r.json();
      const srv = clean(j && j.settings);
      // first contact with a server that has nothing yet: carry this browser's choices over to it
      const local = ls.get();
      const changed = {};
      for (const [k, v] of Object.entries(srv)) if (this.values[k] !== v) changed[k] = v;
      this.source = 'server';
      if (j && j.settings && !Object.keys(j.settings).some(k => k in DEFAULTS && j.settings[k] !== DEFAULTS[k]) && local) {
        const mine = clean(local), up = {};
        for (const [k, v] of Object.entries(mine)) if (v !== DEFAULTS[k]) up[k] = v;
        if (Object.keys(up).length) { this.queue(up); return this.values; }
      }
      Object.assign(this.values, changed); ls.set(this.values);
      if (Object.keys(changed).length) this.emit(changed);
    } catch (e) { this.source = 'browser'; }
    return this.values;
  }
  /* patch: {key: value}; applied at once, sent to the server shortly after (several quick changes = one POST) */
  set(patch) {
    const c = clean(patch), changed = {};
    for (const [k, v] of Object.entries(c)) if (this.values[k] !== v) changed[k] = v;
    if (!Object.keys(changed).length) return;
    Object.assign(this.values, changed); ls.set(this.values);
    this.emit(changed);
    this.queue(changed);
  }
  reset(keys = Object.keys(DEFAULTS)) { const p = {}; for (const k of keys) p[k] = DEFAULTS[k]; this.set(p); }
  queue(changed) {
    Object.assign(this.pending, changed);
    clearTimeout(this.timer);
    this.timer = setTimeout(() => this.flush(), 400);
  }
  async flush() {
    const body = this.pending; this.pending = {};
    if (!Object.keys(body).length) return;
    try {
      const r = await fetch(API, { method: 'POST', headers: { 'Content-Type': 'application/json', 'X-Trace': '1' }, body: JSON.stringify(body) });
      this.source = r.ok ? 'server' : 'browser';
    } catch (e) { this.source = 'browser'; }
    for (const fn of this.listeners) try { fn({}, this.values, this.source); } catch {}
  }
}
export const settings = new Store();
/* two tabs open: a change in one shows in the other */
addEventListener('storage', e => {
  if (e.key !== LS || !e.newValue) return;
  try { const v = clean(JSON.parse(e.newValue)), changed = {}; for (const [k, x] of Object.entries(v)) if (settings.values[k] !== x) changed[k] = x;
    if (Object.keys(changed).length) { Object.assign(settings.values, changed); settings.emit(changed); } } catch {}
});
