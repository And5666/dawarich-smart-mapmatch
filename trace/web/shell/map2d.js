/* Trace: the map without WebGL. A small stand-in for the part of the MapLibre GL JS API the pages use, drawn in 2D:
   - the offline PMTiles basemap by protomaps-leaflet (same file, same Protomaps flavours) on a Leaflet map;
   - the page's own sources (GeoJSON, and vector tiles such as /api/tiles) and layers (line, circle, fill, symbol text,
     heatmap) drawn on one canvas over it, from the same MapLibre layer definitions and style expressions;
   - markers, popups and the zoom / scale / attribution controls built with MapLibre's own class names, so the page CSS
     (and /lib/maplibre-gl.css) style them as before; clicks and hovers on layers, queryRenderedFeatures, feature state.
   Not drawn in 2D: 3D, tilt, rotation, the globe, icons from the sprite (text labels are drawn). Lines are drawn under
   the markers but over the basemap's own labels.
   Loaded by /shell/maplib.js only when the browser has no WebGL; needs window.L (Leaflet 1.9) and window.protomapsL.
   The CSS below is the few rules of leaflet.css (BSD-2-Clause) a map without Leaflet's own controls needs. Own code. */
const LF = window.L, PL = window.protomapsL;
const SQ = Math.SQRT2, D2R = Math.PI / 180, MAXLAT = 85.0511287798;
const FLAVORS = ['light', 'dark', 'white', 'grayscale', 'black'];

/* ---------------------------------------------------------------- page CSS (once) */
(function css() {
  if (document.getElementById('gl2d-css')) return;
  const s = document.createElement('style'); s.id = 'gl2d-css';
  s.textContent = `
.gl2d-map .leaflet-pane,.gl2d-map .leaflet-tile,.gl2d-map .leaflet-tile-container,.gl2d-map .leaflet-zoom-box,.gl2d-map .leaflet-layer{position:absolute;left:0;top:0}
.gl2d-map.leaflet-container{overflow:hidden;-webkit-tap-highlight-color:transparent;outline-offset:1px}
.gl2d-map .leaflet-tile{-webkit-user-select:none;user-select:none;-webkit-user-drag:none;filter:inherit;visibility:hidden;max-width:none!important;max-height:none!important;padding:0}
.gl2d-map .leaflet-tile-loaded{visibility:inherit}
.gl2d-map.leaflet-touch-zoom{touch-action:pan-x pan-y}.gl2d-map.leaflet-touch-drag{touch-action:pinch-zoom}.gl2d-map.leaflet-touch-drag.leaflet-touch-zoom{touch-action:none}
.gl2d-map .leaflet-map-pane{z-index:0}.gl2d-map .leaflet-tile-pane{z-index:200}.gl2d-map .leaflet-overlay-pane{z-index:400}
.gl2d-map .leaflet-zoom-box{width:0;height:0;box-sizing:border-box;z-index:800;border:2px dotted #38f;background:rgba(255,255,255,.5)}
.gl2d-map.leaflet-grab{cursor:grab}.gl2d-map.leaflet-dragging,.gl2d-map.leaflet-dragging .leaflet-grab{cursor:grabbing}
.gl2d-map .gl2d-canvas{position:absolute;left:0;top:0;pointer-events:none}`;
  document.head.append(s);
})();

/* ---------------------------------------------------------------- geometry */
const mercX = lng => lng / 360 + .5;
function mercY(lat) { lat = Math.max(-MAXLAT, Math.min(MAXLAT, lat)); const s = Math.sin(lat * D2R); return .5 - Math.log((1 + s) / (1 - s)) / (4 * Math.PI); }
const lngOf = x => (x - .5) * 360;
const latOf = y => 360 / Math.PI * Math.atan(Math.exp((.5 - y) * 2 * Math.PI)) - 90;

export class Point {
  constructor(x, y) { this.x = x; this.y = y; }
  add(p) { return new Point(this.x + p.x, this.y + p.y); } sub(p) { return new Point(this.x - p.x, this.y - p.y); }
  mult(k) { return new Point(this.x * k, this.y * k); } div(k) { return new Point(this.x / k, this.y / k); }
  dist(p) { return Math.hypot(this.x - p.x, this.y - p.y); } equals(p) { return this.x === p.x && this.y === p.y; }
  clone() { return new Point(this.x, this.y); } round() { return new Point(Math.round(this.x), Math.round(this.y)); }
  static convert(a) { return a instanceof Point ? a : Array.isArray(a) ? new Point(a[0], a[1]) : new Point(a.x, a.y); }
}
export class LngLat {
  constructor(lng, lat) { this.lng = +lng; this.lat = +lat; }
  wrap() { let l = ((this.lng + 180) % 360 + 360) % 360 - 180; if (l === -180 && this.lng > 0) l = 180; return new LngLat(l, this.lat); }
  toArray() { return [this.lng, this.lat]; }
  toString() { return `LngLat(${this.lng}, ${this.lat})`; }
  distanceTo(o) {
    const a = this.lat * D2R, b = o.lat * D2R, d = Math.sin(a) * Math.sin(b) + Math.cos(a) * Math.cos(b) * Math.cos((o.lng - this.lng) * D2R);
    return 6371008.8 * Math.acos(Math.min(d, 1));
  }
  static convert(a) {
    if (a instanceof LngLat) return a;
    if (Array.isArray(a)) return new LngLat(a[0], a[1]);
    if (a && typeof a === 'object') return new LngLat('lng' in a ? a.lng : a.lon, a.lat);
    throw new Error('LngLat: give [lng, lat] or {lng, lat}');
  }
}
export class LngLatBounds {
  constructor(sw, ne) {
    if (sw && ne) { this.setSouthWest(sw); this.setNorthEast(ne); }
    else if (Array.isArray(sw)) { if (sw.length === 4) { this.setSouthWest([sw[0], sw[1]]); this.setNorthEast([sw[2], sw[3]]); } else { this.setSouthWest(sw[0]); this.setNorthEast(sw[1]); } }
  }
  setSouthWest(s) { this._sw = LngLat.convert(s); return this; }
  setNorthEast(n) { this._ne = LngLat.convert(n); return this; }
  extend(o) {
    if (!o) return this;
    let sw, ne;
    if (o instanceof LngLat) sw = ne = o;
    else if (o instanceof LngLatBounds) { sw = o._sw; ne = o._ne; if (!sw || !ne) return this; }
    else if (Array.isArray(o)) {
      if (o.length === 4 || o.every(Array.isArray)) return this.extend(LngLatBounds.convert(o));
      sw = ne = LngLat.convert(o);
    } else if (typeof o === 'object' && 'lat' in o) sw = ne = LngLat.convert(o);
    else return this;
    if (!this._sw && !this._ne) { this._sw = new LngLat(sw.lng, sw.lat); this._ne = new LngLat(ne.lng, ne.lat); }
    else {
      this._sw.lng = Math.min(sw.lng, this._sw.lng); this._sw.lat = Math.min(sw.lat, this._sw.lat);
      this._ne.lng = Math.max(ne.lng, this._ne.lng); this._ne.lat = Math.max(ne.lat, this._ne.lat);
    }
    return this;
  }
  getCenter() { return new LngLat((this._sw.lng + this._ne.lng) / 2, (this._sw.lat + this._ne.lat) / 2); }
  getSouthWest() { return this._sw; } getNorthEast() { return this._ne; }
  getNorthWest() { return new LngLat(this._sw.lng, this._ne.lat); } getSouthEast() { return new LngLat(this._ne.lng, this._sw.lat); }
  getWest() { return this._sw.lng; } getSouth() { return this._sw.lat; } getEast() { return this._ne.lng; } getNorth() { return this._ne.lat; }
  toArray() { return [this._sw.toArray(), this._ne.toArray()]; }
  isEmpty() { return !(this._sw && this._ne); }
  contains(ll) { const p = LngLat.convert(ll); return p.lat >= this._sw.lat && p.lat <= this._ne.lat && p.lng >= this._sw.lng && p.lng <= this._ne.lng; }
  static convert(a) { return a instanceof LngLatBounds ? a : a ? new LngLatBounds(a) : a; }
}

/* ---------------------------------------------------------------- colours */
const colorCache = new Map();
let colorCtx = null;
function parseColor(c) {
  if (Array.isArray(c)) return c.length === 4 ? [c[0], c[1], c[2], c[3]] : null;
  if (typeof c !== 'string') return null;
  let v = colorCache.get(c);
  if (v !== undefined) return v;
  v = null;
  const s = c.trim().toLowerCase();
  let m;
  if (s === 'transparent') v = [0, 0, 0, 0];
  else if ((m = /^#([0-9a-f]{3,8})$/.exec(s))) {
    const h = m[1];
    if (h.length === 3 || h.length === 4) v = [...h].map(x => parseInt(x + x, 16));
    else if (h.length === 6 || h.length === 8) v = h.match(/../g).map(x => parseInt(x, 16));
    if (v) v = [v[0], v[1], v[2], v.length > 3 ? v[3] / 255 : 1];
  } else if ((m = /^rgba?\(([^)]*)\)$/.exec(s))) {
    const p = m[1].split(/[\s,/]+/).filter(Boolean).map(x => x.endsWith('%') ? parseFloat(x) * 2.55 : parseFloat(x));
    v = [p[0], p[1], p[2], p[3] == null ? 1 : (m[1].includes('%') && /\/\s*[\d.]+%/.test(m[1]) ? p[3] / 2.55 / 100 : p[3])];
  } else {
    if (!colorCtx) colorCtx = document.createElement('canvas').getContext('2d');
    colorCtx.fillStyle = '#000'; colorCtx.fillStyle = s;
    const out = colorCtx.fillStyle;
    if (out !== '#000000' || /^(black|#000|#000000)$/.test(s)) v = out.startsWith('#') ? parseColor(out) : parseColor(out);
  }
  colorCache.set(c, v);
  return v;
}
const colorStr = a => `rgba(${Math.round(a[0])},${Math.round(a[1])},${Math.round(a[2])},${+a[3].toFixed(4)})`;
const alphaOf = c => { const p = parseColor(c); return p ? p[3] : 1; };

/* ---------------------------------------------------------------- style expressions (the subset the pages use, and more) */
const geomName = { 1: 'Point', 2: 'LineString', 3: 'Polygon' };
function legacyGet(k, c) {
  c.touched = true;
  if (k === '$type') return c.gt ? c.gt.replace('Multi', '') : null;
  if (k === '$id') return c.f && c.f.id != null ? c.f.id : null;
  const p = c.f && c.f.properties; const v = p ? p[k] : undefined; return v === undefined ? null : v;
}
const isLegacyCmp = e => e.length === 3 && !Array.isArray(e[1]) && !Array.isArray(e[2]) && typeof e[1] === 'string';
const num = (e, i, c) => +ev(e[i], c);
function eq(a, b) { return a === b || (a == null && b == null); }
function cmp(op) {
  return (e, c) => {
    let a, b;
    if (isLegacyCmp(e)) { a = legacyGet(e[1], c); b = e[2]; } else { a = ev(e[1], c); b = ev(e[2], c); }
    switch (op) {
      case '==': return eq(a, b); case '!=': return !eq(a, b);
      case '<': return a < b; case '<=': return a <= b; case '>': return a > b; default: return a >= b;
    }
  };
}
function lerp(a, b, t) {
  if (typeof a === 'number' && typeof b === 'number') return a + (b - a) * t;
  if (Array.isArray(a) && Array.isArray(b) && a.every(x => typeof x === 'number')) return a.map((x, i) => x + (b[i] - x) * t);
  const ca = parseColor(a), cb = parseColor(b);
  if (ca && cb) return colorStr([0, 1, 2, 3].map(i => ca[i] + (cb[i] - ca[i]) * t));
  return t < .5 ? a : b;
}
function interp(e, c) {
  const kind = e[1], x = +ev(e[2], c), n = e.length;
  if (n < 5) return null;
  if (!(x > e[3])) return ev(e[4], c);
  if (x >= e[n - 2]) return ev(e[n - 1], c);
  let i = 3; while (i + 2 < n && x >= e[i + 2]) i += 2;
  const a = e[i], b = e[i + 2];
  let t = (x - a) / (b - a);
  if (kind[0] === 'exponential' && kind[1] !== 1) { const base = kind[1]; t = (Math.pow(base, x - a) - 1) / (Math.pow(base, b - a) - 1); }
  return lerp(ev(e[i + 1], c), ev(e[i + 3], c), t);
}
function toBool(v) { return !(v === false || v === 0 || v === '' || v == null || Number.isNaN(v)); }
function toStr(v) {
  if (v == null) return ''; if (typeof v === 'string') return v; if (typeof v === 'number' || typeof v === 'boolean') return String(v);
  return JSON.stringify(v);
}
function assertType(t) {
  return (e, c) => {
    let v = null;
    for (let i = 1; i < e.length; i++) { v = ev(e[i], c); if (t === 'array' ? Array.isArray(v) : t === 'object' ? (v && typeof v === 'object' && !Array.isArray(v)) : typeof v === t) return v; }
    return v;
  };
}
const OPS = {
  literal: e => e[1],
  get: (e, c) => {
    c.touched = true;
    const k = ev(e[1], c);
    if (e.length > 2) { const o = ev(e[2], c); const v = o == null ? undefined : o[k]; return v === undefined ? null : v; }
    const p = c.f && c.f.properties; const v = p ? p[k] : undefined; return v === undefined ? null : v;
  },
  has: (e, c) => { c.touched = true; const k = ev(e[1], c); if (e.length > 2) { const o = ev(e[2], c); return !!o && k in o; } const p = c.f && c.f.properties; return !!p && k in p && p[k] !== undefined; },
  '!has': (e, c) => !OPS.has(e, c),
  properties: (e, c) => { c.touched = true; return (c.f && c.f.properties) || {}; },
  id: (e, c) => { c.touched = true; return c.f && c.f.id != null ? c.f.id : null; },
  'geometry-type': (e, c) => { c.touched = true; return c.gt || null; },
  'feature-state': (e, c) => { c.touched = true; const s = c.st; const v = s ? s[ev(e[1], c)] : undefined; return v === undefined ? null : v; },
  zoom: (e, c) => c.z,
  'line-progress': (e, c) => c.progress || 0,
  'heatmap-density': (e, c) => c.density || 0,
  accumulated: () => null, 'global-state': () => null,
  case: (e, c) => { for (let i = 1; i < e.length - 1; i += 2) if (toBool(ev(e[i], c))) return ev(e[i + 1], c); return ev(e[e.length - 1], c); },
  match: (e, c) => {
    const x = ev(e[1], c);
    for (let i = 2; i < e.length - 1; i += 2) { const l = e[i]; if (Array.isArray(l) ? l.includes(x) : l === x) return ev(e[i + 1], c); }
    return ev(e[e.length - 1], c);
  },
  coalesce: (e, c) => { for (let i = 1; i < e.length; i++) { const v = ev(e[i], c); if (v != null) return v; } return null; },
  step: (e, c) => { const x = +ev(e[1], c); let out = e[2]; for (let i = 3; i < e.length; i += 2) { if (x >= e[i]) out = e[i + 1]; else break; } return ev(out, c); },
  interpolate: interp, 'interpolate-hcl': interp, 'interpolate-lab': interp,
  '==': cmp('=='), '!=': cmp('!='), '<': cmp('<'), '<=': cmp('<='), '>': cmp('>'), '>=': cmp('>='),
  '!': (e, c) => !toBool(ev(e[1], c)),
  all: (e, c) => { for (let i = 1; i < e.length; i++) if (!toBool(ev(e[i], c))) return false; return true; },
  any: (e, c) => { for (let i = 1; i < e.length; i++) if (toBool(ev(e[i], c))) return true; return false; },
  none: (e, c) => { for (let i = 1; i < e.length; i++) if (toBool(ev(e[i], c))) return false; return true; },
  in: (e, c) => {
    if (typeof e[1] === 'string' && !Array.isArray(e[2])) { const v = legacyGet(e[1], c); return e.slice(2).includes(v); }   // legacy filter
    const x = ev(e[1], c), h = ev(e[2], c);
    if (Array.isArray(h)) return h.includes(x); if (typeof h === 'string') return x != null && h.includes(String(x)); return false;
  },
  '!in': (e, c) => !OPS.in(e, c),
  'index-of': (e, c) => { const x = ev(e[1], c), h = ev(e[2], c); return h == null ? -1 : h.indexOf(x, e.length > 3 ? num(e, 3, c) : undefined); },
  slice: (e, c) => { const h = ev(e[1], c); return h == null ? null : h.slice(num(e, 2, c), e.length > 3 ? num(e, 3, c) : undefined); },
  length: (e, c) => { const h = ev(e[1], c); return h == null ? 0 : h.length; },
  at: (e, c) => { const h = ev(e[2], c); return h == null ? null : h[num(e, 1, c)]; },
  '+': (e, c) => { let s = 0; for (let i = 1; i < e.length; i++) s += num(e, i, c); return s; },
  '*': (e, c) => { let s = 1; for (let i = 1; i < e.length; i++) s *= num(e, i, c); return s; },
  '-': (e, c) => e.length === 2 ? -num(e, 1, c) : num(e, 1, c) - num(e, 2, c),
  '/': (e, c) => num(e, 1, c) / num(e, 2, c), '%': (e, c) => num(e, 1, c) % num(e, 2, c), '^': (e, c) => Math.pow(num(e, 1, c), num(e, 2, c)),
  min: (e, c) => Math.min(...e.slice(1).map(x => +ev(x, c))), max: (e, c) => Math.max(...e.slice(1).map(x => +ev(x, c))),
  abs: (e, c) => Math.abs(num(e, 1, c)), ceil: (e, c) => Math.ceil(num(e, 1, c)), floor: (e, c) => Math.floor(num(e, 1, c)),
  round: (e, c) => Math.round(num(e, 1, c)), sqrt: (e, c) => Math.sqrt(num(e, 1, c)), ln: (e, c) => Math.log(num(e, 1, c)),
  log10: (e, c) => Math.log10(num(e, 1, c)), log2: (e, c) => Math.log2(num(e, 1, c)), sin: (e, c) => Math.sin(num(e, 1, c)),
  cos: (e, c) => Math.cos(num(e, 1, c)), tan: (e, c) => Math.tan(num(e, 1, c)), asin: (e, c) => Math.asin(num(e, 1, c)),
  acos: (e, c) => Math.acos(num(e, 1, c)), atan: (e, c) => Math.atan(num(e, 1, c)), e: () => Math.E, pi: () => Math.PI, ln2: () => Math.LN2,
  'to-boolean': (e, c) => toBool(ev(e[1], c)),
  'to-number': (e, c) => {
    for (let i = 1; i < e.length; i++) { const v = ev(e[i], c); if (v == null) return 0; if (typeof v === 'boolean') return +v; const n = +v; if (!Number.isNaN(n)) return n; }
    return 0;
  },
  'to-string': (e, c) => toStr(ev(e[1], c)),
  'to-color': (e, c) => { for (let i = 1; i < e.length; i++) { const v = ev(e[i], c); if (parseColor(v)) return v; } return 'rgba(0,0,0,0)'; },
  'to-rgba': (e, c) => parseColor(ev(e[1], c)) || [0, 0, 0, 0],
  rgb: (e, c) => colorStr([num(e, 1, c), num(e, 2, c), num(e, 3, c), 1]),
  rgba: (e, c) => colorStr([num(e, 1, c), num(e, 2, c), num(e, 3, c), num(e, 4, c)]),
  number: assertType('number'), string: assertType('string'), boolean: assertType('boolean'), object: assertType('object'), array: (e, c) => ev(e[e.length - 1], c),
  typeof: (e, c) => { const v = ev(e[1], c); return v == null ? 'null' : Array.isArray(v) ? 'array' : typeof v; },
  concat: (e, c) => e.slice(1).map(x => toStr(ev(x, c))).join(''),
  upcase: (e, c) => toStr(ev(e[1], c)).toUpperCase(), downcase: (e, c) => toStr(ev(e[1], c)).toLowerCase(),
  format: (e, c) => { let s = ''; for (let i = 1; i < e.length; i++) { const x = e[i]; if (x && typeof x === 'object' && !Array.isArray(x)) continue; s += toStr(ev(x, c)); } return s; },
  'number-format': (e, c) => {
    const v = num(e, 1, c), o = e[2] || {};
    try { return v.toLocaleString(o.locale ? ev(o.locale, c) : undefined, { style: o.currency ? 'currency' : 'decimal', currency: o.currency ? ev(o.currency, c) : undefined,
      minimumFractionDigits: o['min-fraction-digits'] != null ? ev(o['min-fraction-digits'], c) : undefined, maximumFractionDigits: o['max-fraction-digits'] != null ? ev(o['max-fraction-digits'], c) : undefined }); }
    catch (err) { return String(v); }
  },
  image: (e, c) => ev(e[1], c),
  let: (e, c) => { const saved = c.vars; c.vars = { ...(saved || {}) }; for (let i = 1; i < e.length - 1; i += 2) c.vars[e[i]] = ev(e[i + 1], c); const v = ev(e[e.length - 1], c); c.vars = saved; return v; },
  var: (e, c) => (c.vars ? c.vars[e[1]] : null),
  collator: () => null, 'resolved-locale': () => 'en', within: () => false, distance: () => 0, 'is-supported-script': () => true,
};
const isExpr = v => Array.isArray(v) && typeof v[0] === 'string' && Object.prototype.hasOwnProperty.call(OPS, v[0]);
function ev(e, c) { if (!Array.isArray(e)) return e; const f = typeof e[0] === 'string' && OPS[e[0]]; return f && Object.prototype.hasOwnProperty.call(OPS, e[0]) ? f(e, c) : e; }
/* legacy function values ({stops, base, property, type}) -> expressions */
function fromFunction(v) {
  if (!v || typeof v !== 'object' || Array.isArray(v) || !Array.isArray(v.stops)) return v;
  const input = v.property ? ['get', v.property] : ['zoom'];
  const type = v.type || (v.property && typeof v.stops[0][1] === 'string' && !parseColor(v.stops[0][1]) ? 'categorical' : 'exponential');
  if (type === 'categorical') return ['match', input, ...v.stops.flatMap(([k, o]) => [k, ['literal', o]]), v.default != null ? v.default : null];
  if (type === 'interval') return ['step', input, ['literal', v.stops[0][1]], ...v.stops.slice(1).flatMap(([k, o]) => [k, ['literal', o]])];
  if (type === 'identity') return input;
  return ['interpolate', ['exponential', v.base || 1], input, ...v.stops.flatMap(([k, o]) => [k, Array.isArray(o) ? ['literal', o] : o])];
}

/* evaluate a paint / layout property for one feature; values that do not read the feature are worked out once a frame */
class Props {
  constructor(layer, c) { this.l = layer; this.c = c; this.cache = Object.create(null); }
  get(group, name, dflt) {
    const def = this.l[group]; let v = def ? def[name] : undefined;
    if (v === undefined) return dflt;
    if (!Array.isArray(v) || !isExpr(v)) return v;
    const k = group + name, hit = this.cache[k];
    if (hit !== undefined) return hit == null ? dflt : hit;
    const c = this.c; c.touched = false;
    const out = ev(v, c);
    if (!c.touched) this.cache[k] = out;
    return out == null ? dflt : out;
  }
  paint(n, d) { return this.get('paint', n, d); }
  layout(n, d) { return this.get('layout', n, d); }
}

/* ---------------------------------------------------------------- features */
/* a feature ready to draw: geometry in Web Mercator units (0..1), kept once per setData */
function prepGeometry(g, out, f, idx, promoteId, generateId) {
  if (!g) return;
  if (g.type === 'GeometryCollection') { for (const x of g.geometries || []) prepGeometry(x, out, f, idx, promoteId, generateId); return; }
  const P = a => { const r = new Float64Array(a.length * 2); for (let i = 0; i < a.length; i++) { r[2 * i] = mercX(a[i][0]); r[2 * i + 1] = mercY(a[i][1]); } return r; };
  let kind, parts, gt = g.type;
  const cs = g.coordinates; if (!cs) return;
  switch (g.type) {
    case 'Point': kind = 1; parts = [P([cs])]; break;
    case 'MultiPoint': kind = 1; parts = [P(cs)]; if (cs.length === 1) gt = 'Point'; break;
    case 'LineString': kind = 2; parts = [P(cs)]; break;
    case 'MultiLineString': kind = 2; parts = cs.map(P); if (cs.length === 1) gt = 'LineString'; break;
    case 'Polygon': kind = 3; parts = [cs.map(P)]; break;
    case 'MultiPolygon': kind = 3; parts = cs.map(p => p.map(P)); if (cs.length === 1) gt = 'Polygon'; break;
    default: return;
  }
  let id = f.id;
  if (promoteId) id = (f.properties || {})[typeof promoteId === 'string' ? promoteId : Object.values(promoteId)[0]];
  else if (generateId) id = idx;
  else if (typeof id === 'string' && id !== '' && !Number.isNaN(+id)) id = +id;
  else if (typeof id !== 'number') id = undefined;
  let x0 = Infinity, y0 = Infinity, x1 = -Infinity, y1 = -Infinity;
  const each = arr => { for (let i = 0; i < arr.length; i += 2) { const x = arr[i], y = arr[i + 1]; if (x < x0) x0 = x; if (x > x1) x1 = x; if (y < y0) y0 = y; if (y > y1) y1 = y; } };
  for (const p of parts) { if (kind === 3) p.forEach(each); else each(p); }
  out.push({ f: { type: 'Feature', id, properties: f.properties || {}, geometry: g }, id, kind, gt, parts, bb: [x0, y0, x1, y1] });
}
function prepGeoJSON(data, o = {}) {
  const out = [];
  if (!data) return out;
  const list = data.type === 'FeatureCollection' ? data.features || [] : data.type === 'Feature' ? [data] : [{ type: 'Feature', properties: {}, geometry: data }];
  list.forEach((f, i) => { if (f) prepGeometry(f.geometry, out, f, i, o.promoteId, o.generateId); });
  return out;
}
/* properties as MapLibre hands them to event handlers: nested values serialised */
function outProps(p) {
  const o = {};
  for (const k in p) { const v = p[k]; if (v === undefined) continue; o[k] = v !== null && typeof v === 'object' ? JSON.stringify(v) : v; }
  return o;
}

/* ---------------------------------------------------------------- sources */
class GeoJSONSource {
  constructor(map, id, spec) {
    this.map = map; this.id = id; this.type = 'geojson'; this.spec = spec; this.promoteId = spec.promoteId; this.generateId = spec.generateId;
    this.feats = []; this._data = null; this.loading = 0;
    this.setData(spec.data);
  }
  setData(data) {
    if (typeof data === 'string') {
      this.loading++;
      fetch(data).then(r => r.json()).then(j => this._set(j)).catch(error => this.map.fire('error', { error, sourceId: this.id })).finally(() => { this.loading--; this.map._dirty(); });
      return this;
    }
    this._set(data);
    return this;
  }
  _set(data) {
    this._data = data;
    this.feats = prepGeoJSON(data, { promoteId: this.promoteId, generateId: this.generateId });
    this.map.fire('data', { dataType: 'source', sourceId: this.id }); this.map.fire('sourcedata', { dataType: 'source', sourceId: this.id, isSourceLoaded: true });
    this.map._dirty();
  }
  getData() { return Promise.resolve(this._data); }
  updateData() { return this; }
  setClusterOptions() { return this; }
  loaded() { return this.loading === 0; }
  serialize() { return { ...this.spec, data: this._data }; }
}
/* vector tiles from a {z}/{x}/{y} URL (decoded by protomaps-leaflet's tile reader) */
class VectorSource {
  constructor(map, id, spec) {
    this.map = map; this.id = id; this.type = 'vector'; this.spec = spec;
    this.minzoom = spec.minzoom || 0; this.maxzoom = spec.maxzoom == null ? 22 : spec.maxzoom;
    this.setTiles(spec.tiles || []);
  }
  setTiles(tiles) {
    this.tiles = tiles; this.cache = new Map(); this.pending = 0; this.gen = (this.gen || 0) + 1;
    this.reader = tiles && tiles[0] && PL ? new PL.ZxySource(new URL(tiles[0], location.href).href.replace(/%7B/g, '{').replace(/%7D/g, '}'), false) : null;
    this.map && this.map._dirty();
    return this;
  }
  setUrl() { return this; }
  reload() { this.setTiles(this.tiles); }
  loaded() { return this.pending === 0; }
  serialize() { return { ...this.spec, tiles: this.tiles }; }
  /* the tiles to draw for the view: the right zoom where loaded, else a loaded parent */
  visible(T) {
    if (!this.reader) return [];
    const dz = Math.max(this.minzoom, Math.min(this.maxzoom, Math.floor(T.z))), n = 1 << dz;
    const x0 = Math.max(0, Math.floor(T.ox / T.ws * n)), x1 = Math.min(n - 1, Math.floor((T.ox + T.W) / T.ws * n));
    const y0 = Math.max(0, Math.floor(T.oy / T.ws * n)), y1 = Math.min(n - 1, Math.floor((T.oy + T.H) / T.ws * n));
    const out = [], seen = new Set();
    if ((x1 - x0 + 1) * (y1 - y0 + 1) > 64) return out;
    for (let x = x0; x <= x1; x++) for (let y = y0; y <= y1; y++) {
      const t = this.tile(dz, x, y, true);
      if (t && t.feats) { out.push(t); continue; }
      for (let pz = dz - 1, px = x >> 1, py = y >> 1; pz >= Math.max(this.minzoom, dz - 4); pz--, px >>= 1, py >>= 1) {
        const p = this.tile(pz, px, py, false);
        if (p && p.feats) { const k = pz + '/' + px + '/' + py; if (!seen.has(k)) { seen.add(k); out.push(p); } break; }
      }
    }
    return out;
  }
  tile(z, x, y, load) {
    const k = z + '/' + x + '/' + y;
    let t = this.cache.get(k);
    if (t) { t.used = performance.now(); return t; }
    if (!load) return null;
    t = { z, x, y, feats: null, used: performance.now() };
    this.cache.set(k, t);
    if (this.cache.size > 300) {   // forget the least recently used
      const old = [...this.cache.entries()].filter(([, v]) => v.feats).sort((a, b) => a[1].used - b[1].used).slice(0, 60);
      for (const [kk] of old) this.cache.delete(kk);
    }
    const gen = this.gen;
    this.pending++;
    this.reader.get({ z, x, y }, 1).then(layers => {
      if (gen !== this.gen) return;
      const n = 1 << z, feats = {};
      for (const [name, list] of layers) {
        feats[name] = list.map(ft => {
          const parts = ft.geom.map(ring => { const a = new Float64Array(ring.length * 2); for (let i = 0; i < ring.length; i++) { a[2 * i] = (x + ring[i].x) / n; a[2 * i + 1] = (y + ring[i].y) / n; } return a; });
          const kind = ft.geomType;
          const gt = kind === 1 ? (ft.geom.reduce((s, r) => s + r.length, 0) > 1 ? 'MultiPoint' : 'Point') : kind === 2 ? (parts.length > 1 ? 'MultiLineString' : 'LineString') : 'Polygon';
          const f = { type: 'Feature', id: ft.id, properties: ft.props || {} };
          Object.defineProperty(f, 'geometry', { enumerable: true, configurable: true, get() { return tileGeometry(kind, parts); } });
          return { f, id: ft.id, kind, gt, parts: kind === 3 ? [parts] : kind === 1 ? [parts.reduce((all, p) => { const r = new Float64Array(all.length + p.length); r.set(all); r.set(p, all.length); return r; }, new Float64Array(0))] : parts,
            bb: [ (x + ft.bbox.minX) / n, (y + ft.bbox.minY) / n, (x + ft.bbox.maxX) / n, (y + ft.bbox.maxY) / n ] };
        });
      }
      t.feats = feats;
    }).catch(error => {
      if (gen !== this.gen) return;
      t.feats = {};
      if (error && error.name !== 'AbortError') this.map.fire('error', { error: new Error('tile ' + k + ': ' + (error.message || error)), sourceId: this.id, tile: t });
    }).finally(() => { if (gen === this.gen) { this.pending--; this.map._dirty(); this.map.fire('sourcedata', { dataType: 'source', sourceId: this.id, isSourceLoaded: this.pending === 0 }); } });
    return t;
  }
}
function tileGeometry(kind, parts) {
  const ll = a => { const r = []; for (let i = 0; i < a.length; i += 2) r.push([lngOf(a[i]), latOf(a[i + 1])]); return r; };
  if (kind === 1) { const pts = parts.flatMap(ll); return pts.length === 1 ? { type: 'Point', coordinates: pts[0] } : { type: 'MultiPoint', coordinates: pts }; }
  if (kind === 2) return parts.length === 1 ? { type: 'LineString', coordinates: ll(parts[0]) } : { type: 'MultiLineString', coordinates: parts.map(ll) };
  return { type: 'Polygon', coordinates: parts.map(ll) };
}
class OtherSource { constructor(map, id, spec) { this.map = map; this.id = id; this.type = spec.type; this.spec = spec; } loaded() { return true; } setTiles() { return this; } setUrl() { return this; } serialize() { return this.spec; } }

/* ---------------------------------------------------------------- hit tests (screen px) */
function segDist2(px, py, ax, ay, bx, by) {
  const dx = bx - ax, dy = by - ay, l = dx * dx + dy * dy;
  let t = l ? ((px - ax) * dx + (py - ay) * dy) / l : 0; t = t < 0 ? 0 : t > 1 ? 1 : t;
  const x = ax + t * dx - px, y = ay + t * dy - py; return x * x + y * y;
}
function segHitsBox(ax, ay, bx, by, b) {   // b: [x0, y0, x1, y1]
  if (Math.max(ax, bx) < b[0] || Math.min(ax, bx) > b[2] || Math.max(ay, by) < b[1] || Math.min(ay, by) > b[3]) return false;
  if ((ax >= b[0] && ax <= b[2] && ay >= b[1] && ay <= b[3]) || (bx >= b[0] && bx <= b[2] && by >= b[1] && by <= b[3])) return true;
  const side = (x, y) => Math.sign((bx - ax) * (y - ay) - (by - ay) * (x - ax));
  const s = [side(b[0], b[1]), side(b[2], b[1]), side(b[2], b[3]), side(b[0], b[3])];
  return !(s.every(v => v > 0) || s.every(v => v < 0));
}
function inRing(px, py, r) {   // r: screen coords [x, y, ...]
  let inside = false;
  for (let i = 0, j = r.length - 2; i < r.length; j = i, i += 2) {
    const xi = r[i], yi = r[i + 1], xj = r[j], yj = r[j + 1];
    if ((yi > py) !== (yj > py) && px < (xj - xi) * (py - yi) / (yj - yi) + xi) inside = !inside;
  }
  return inside;
}

/* ---------------------------------------------------------------- the map */
const HANDLER = (lm, name) => ({
  enable() { if (lm && lm[name]) lm[name].enable(); }, disable() { if (lm && lm[name]) lm[name].disable(); },
  isEnabled() { return !!(lm && lm[name] && lm[name].enabled()); }, isActive() { return false; },
  disableRotation() {}, enableRotation() {},
});
const STUB_HANDLER = { enable() {}, disable() {}, isEnabled() { return false; }, isActive() { return false; }, disableRotation() {}, enableRotation() {} };

class Evented {
  on(type, a, b) {
    const L = (this._ls = this._ls || {});
    if (typeof a === 'function') (L[type] = L[type] || []).push({ fn: a });
    else if (typeof b === 'function') (L[type] = L[type] || []).push({ fn: b, layers: Array.isArray(a) ? a : [a] });
    return this;
  }
  off(type, a, b) {
    const list = this._ls && this._ls[type]; if (!list) return this;
    const fn = typeof a === 'function' ? a : b, layers = typeof a === 'function' ? null : (Array.isArray(a) ? a : [a]);
    const i = list.findIndex(l => (l.fn === fn || l.orig === fn) && (!layers ? !l.layers : l.layers && l.layers.join('\u0000') === layers.join('\u0000')));
    if (i >= 0) list.splice(i, 1);
    return this;
  }
  once(type, a, b) {
    const fn = typeof a === 'function' ? a : b;
    if (!fn) return new Promise(r => this.once(type, a, r));
    const wrap = e => { this.off(type, typeof a === 'function' ? wrap : a, wrap); fn.call(this, e); };
    wrap.orig = fn;
    return typeof a === 'function' ? this.on(type, wrap) : this.on(type, a, wrap);
  }
  listens(type) { return !!(this._ls && this._ls[type] && this._ls[type].length); }
  fire(type, data) {
    const list = this._ls && this._ls[type];
    const e = data && typeof data === 'object' && !(data instanceof Event) ? Object.assign(data, { type, target: this }) : { type, target: this };
    if (!list || !list.length) {
      if (type === 'error' && !(this._ls && this._ls.error && this._ls.error.length)) console.error(e.error || e);
      return this;
    }
    for (const l of list.slice()) if (!l.layers) { try { l.fn.call(this, e); } catch (err) { console.error(err); } }
    return this;
  }
}

const SPARSE_ZOOM = 8, SPARSE_DATA_Z = 5;   // see _setBase
class Map2D extends Evented {
  constructor(o = {}) {
    super();
    this.is2D = true; this.lib = lib;
    const el = this._container = typeof o.container === 'string' ? document.getElementById(o.container) : o.container;
    if (!el) throw new Error('map container not found');
    // a WebGL map that failed to start may have left its own nodes
    for (const n of [...el.children]) if (/\bmaplibregl-(canvas-container|control-container|canvas)\b/.test(n.className || '')) n.remove();
    el.classList.remove('maplibregl-map');
    if (el._leaflet_id) { try { delete el._leaflet_id; } catch (e) { el._leaflet_id = undefined; } }
    const interactive = o.interactive !== false;
    this._minZ = o.minZoom != null ? o.minZoom : -2; this._maxZ = o.maxZoom != null ? o.maxZoom : 22;
    const lm = this._lm = LF.map(el, {
      zoomControl: false, attributionControl: false, zoomSnap: 0, zoomDelta: 1, wheelPxPerZoomLevel: 90, wheelDebounceTime: 20,
      zoomAnimation: false, fadeAnimation: false, markerZoomAnimation: false, inertia: true, worldCopyJump: false,
      minZoom: this._minZ + 1, maxZoom: this._maxZ + 1, dragging: interactive, scrollWheelZoom: interactive, touchZoom: interactive,
      doubleClickZoom: interactive, boxZoom: interactive, keyboard: interactive, tapHold: interactive, bounceAtZoomLimits: false,
    });
    el.classList.add('gl2d-map', 'maplibregl-map');
    const c = LngLat.convert(o.center || [0, 0]);
    lm.setView([c.lat, c.lng], (o.zoom || 0) + 1, { animate: false });
    // the overlay canvas; its style object is the container's, so `getCanvas().style.cursor = 'pointer'` works as in GL
    const cv = this._canvas = document.createElement('canvas');
    cv.className = 'gl2d-canvas maplibregl-canvas';
    cv.setAttribute('aria-hidden', 'true');
    el.append(cv);
    Object.defineProperty(cv, 'style', { configurable: true, get: () => el.style });
    this._ctx = cv.getContext('2d');
    this._controls = document.createElement('div'); this._controls.className = 'maplibregl-control-container';
    this._corners = {};
    for (const p of ['top-left', 'top-right', 'bottom-left', 'bottom-right']) { const d = document.createElement('div'); d.className = 'maplibregl-ctrl-' + p; this._corners[p] = d; this._controls.append(d); }
    el.append(this._controls);
    this._sources = {}; this._layers = {}; this._order = []; this._state = {}; this._images = new Set(); this._ctrls = [];
    this._style = null; this._styleLoaded = false; this._loaded = false; this._moving = false; this._dirtyN = 0;
    this.dragRotate = STUB_HANDLER; this.touchPitch = STUB_HANDLER; this.cooperativeGestures = STUB_HANDLER;
    this.dragPan = HANDLER(lm, 'dragging'); this.scrollZoom = HANDLER(lm, 'scrollWheelZoom'); this.boxZoom = HANDLER(lm, 'boxZoom');
    this.doubleClickZoom = HANDLER(lm, 'doubleClickZoom'); this.keyboard = HANDLER(lm, 'keyboard');
    this.touchZoomRotate = HANDLER(lm, 'touchZoom');
    // camera and pointer events, in MapLibre's names
    const relay = t => lm.on(t, le => { if (t === 'movestart') this._moving = true;
      if (t === 'moveend') { this._moving = false; if (this._cvStyle && this._canvas.getAttribute('style') !== this._cvStyle) this._drawSoon(); }
      if (t === 'move' || t === 'zoom' || t === 'viewreset' || t === 'resize') this._drawSoon(); this.fire(t === 'viewreset' ? 'move' : t, { originalEvent: le && le.originalEvent }); });
    ['movestart', 'move', 'moveend', 'zoomstart', 'zoom', 'zoomend', 'dragstart', 'drag', 'dragend', 'viewreset', 'resize'].forEach(relay);
    for (const t of ['click', 'dblclick', 'contextmenu', 'mousedown', 'mouseup']) lm.on(t, le => this._pointer(t, le));
    let pend = null;
    lm.on('mousemove', le => { if (!pend) requestAnimationFrame(() => { const x = pend; pend = null; this._pointer('mousemove', x); }); pend = le; });
    lm.on('mouseout', le => { pend = null; this._leave(le); });
    if (o.attributionControl !== false) this.addControl(new AttributionControl(typeof o.attributionControl === 'object' ? o.attributionControl : {}), 'bottom-right');
    if (o.bounds) this.fitBounds(o.bounds, { ...(o.fitBoundsOptions || {}), duration: 0 });
    this.setStyle(o.style);
  }

  /* ---- style ---- */
  setStyle(style, opts) {
    if (typeof style === 'string') { fetch(style).then(r => r.json()).then(j => this.setStyle(j, opts)).catch(error => this.fire('error', { error })); return this; }
    style = style || { version: 8, sources: {}, layers: [] };
    this._style = style;
    this._sources = {}; this._layers = {}; this._order = []; this._state = {};
    this._styleLoaded = false;
    for (const [id, s] of Object.entries(style.sources || {})) this._sources[id] = this._makeSource(id, s, true);
    for (const l of style.layers || []) { const d = this._norm(l); d._base = true; this._layers[d.id] = d; this._order.push(d); }
    this._setBase();
    this._updateAttribution();
    clearTimeout(this._styleT);
    this._styleT = setTimeout(() => {
      this._styleLoaded = true;
      this.fire('style.load');
      this.fire('styledata', { dataType: 'style' });
      if (!this._loaded) { this._loaded = true; this.fire('load'); }
      this._dirty();
    }, 0);
    return this;
  }
  getStyle() {
    if (!this._style) return undefined;
    const sources = {};
    for (const [id, s] of Object.entries(this._sources)) sources[id] = s.serialize ? s.serialize() : s.spec;
    return { version: 8, name: this._style.name, sprite: this._style.sprite, glyphs: this._style.glyphs, sources, layers: this._order.map(d => d.def) };
  }
  isStyleLoaded() { return this._styleLoaded; }
  loaded() { return this._styleLoaded && this.areTilesLoaded(); }
  _flavor() {
    const sp = String(this._style && this._style.sprite || '');
    const f = sp.split('/').pop();
    return FLAVORS.includes(f) ? f : (window.Shell && Shell.dark && Shell.dark() ? 'dark' : 'light');
  }
  /* the basemap: the style's pmtiles vector source, drawn by protomaps-leaflet in the matching flavour */
  _setBase() {
    if (this._pm) { this._lm.removeLayer(this._pm); this._pm = null; }
    for (const { layer } of this._pmLo || []) this._lm.removeLayer(layer);
    this._pmLo = [];
    const seq = this._baseSeq = (this._baseSeq || 0) + 1;
    const src = Object.entries((this._style && this._style.sources) || {}).find(([, s]) => s.type === 'vector' && /^pmtiles:\/\//.test(s.url || ''));
    const flavor = this._flavor();
    const fl = window.basemaps && basemaps.namedFlavor ? basemaps.namedFlavor(flavor) : null;
    const bg = (this._order.find(d => d.type === 'background') || {}).def;
    const bgc = fl ? fl.background : (bg && bg.paint && bg.paint['background-color']) || '';
    this._container.style.background = typeof bgc === 'string' ? bgc : '';
    if (!src || !PL) return;
    this._baseId = src[0];
    const url = src[1].url.replace(/^pmtiles:\/\//, '');
    const make = (maxz, sparse) => {
      if (seq !== this._baseSeq) return;
      const hide = this._hiddenBase();
      const o = { url, maxDataZoom: maxz, maxZoom: this._maxZ + 1, lang: 'en', attribution: '', tileDelay: 1 };
      if (fl && PL.paintRules && PL.labelRules) {
        o.paintRules = PL.paintRules(fl).filter(r => !hide.paint.has(r.dataLayer));
        o.labelRules = PL.labelRules(fl, 'en').filter(r => !hide.label.has(r.dataLayer));
        o.backgroundColor = fl.background;
      } else o.flavor = flavor;
      this._baseHidden = hide.key;
      this._pmLo = [];
      if (sparse) {   // a regional file has tiles only inside its bounds (z1-z4 are partial too) and MapLibre keeps the parent tile where one is missing. Same here: layers that stop at
                      // an earlier data zoom (z0 on the map's background) under the file's own tiles (no background of their own), only while zoomed out far enough for that to matter
        for (let c = 0; c < Math.min(maxz, SPARSE_DATA_Z); c++)
          this._pmLo.push({ c, layer: PL.leafletLayer(Object.assign({}, o, { maxDataZoom: c, zIndex: 1 + c, backgroundColor: c ? undefined : o.backgroundColor })) });
        delete o.backgroundColor; o.zIndex = 10;
        this._lm.off('zoomend', this._pmSync = this._pmSync || (() => this._syncLo()));
        this._lm.on('zoomend', this._pmSync);
      }
      this._pm = PL.leafletLayer(o);
      this._pm.addTo(this._lm);
      this._syncLo();
    };
    if (window.pmtiles && pmtiles.PMTiles) {
      const cache = (Map2D._hdr = Map2D._hdr || new Map());
      if (!cache.has(url)) cache.set(url, new pmtiles.PMTiles(url).getHeader().catch(() => null));
      cache.get(url).then(h => make(Math.max(0, Math.min(15, h && h.maxZoom || 15)),
        !!h && (h.maxLon - h.minLon < 300 || h.maxLat - h.minLat < 150) ));
    } else make(15);
  }
  _syncLo() {
    const z = this._lm.getZoom();
    for (const { c, layer } of this._pmLo || []) {
      const want = z < SPARSE_ZOOM && z - 1 > c, has = this._lm.hasLayer(layer);   // the file's own layer draws data zoom z - 1
      if (want && !has) layer.addTo(this._lm); else if (!want && has) this._lm.removeLayer(layer);
    }
  }
  /* basemap groups switched off in the page (setLayoutProperty visibility none on every GL layer of that kind) */
  _hiddenBase() {
    const groups = {};
    for (const d of this._order) {
      if (!d._base || d.source !== this._baseId || !d.def['source-layer']) continue;
      const k = (d.type === 'symbol' ? 'label|' : 'paint|') + d.def['source-layer'];
      const g = groups[k] || (groups[k] = { all: 0, off: 0 });
      g.all++; if (d.def.layout && d.def.layout.visibility === 'none') g.off++;
    }
    const paint = new Set(), label = new Set();
    for (const [k, g] of Object.entries(groups)) if (g.all && g.off === g.all) { const [t, n] = k.split('|'); (t === 'label' ? label : paint).add(n); }
    return { paint, label, key: [...paint].sort().join() + '|' + [...label].sort().join() };
  }
  _baseChanged() {
    clearTimeout(this._baseT);
    this._baseT = setTimeout(() => { if (this._hiddenBase().key !== this._baseHidden) this._setBase(); }, 0);
  }
  setProjection(p) { this._projection = p; return this; }
  getProjection() { return this._projection || { type: 'mercator' }; }
  setTerrain() { return this; } getTerrain() { return null; } setSky() { return this; } setLight() { return this; } setFog() { return this; }
  setGlyphs() { return this; } setSprite() { return this; }

  /* ---- sources ---- */
  _makeSource(id, s, fromStyle) {
    if (s.type === 'geojson') return new GeoJSONSource(this, id, s);
    if (s.type === 'vector' && Array.isArray(s.tiles) && s.tiles.length) return new VectorSource(this, id, s);
    return new OtherSource(this, id, s, fromStyle);
  }
  addSource(id, spec) {
    if (this._sources[id]) { this.fire('error', { error: new Error(`There is already a source with ID "${id}".`) }); return this; }
    this._sources[id] = this._makeSource(id, spec);
    this._dirty();
    return this;
  }
  getSource(id) { return this._sources[id]; }
  removeSource(id) { delete this._sources[id]; for (const k of Object.keys(this._state)) if (k === id) delete this._state[k]; this._dirty(); return this; }
  isSourceLoaded(id) { const s = this._sources[id]; return !!s && (!s.loaded || s.loaded()); }
  areTilesLoaded() { return Object.values(this._sources).every(s => !s.loaded || s.loaded()); }
  refreshTiles(id) { const s = this._sources[id]; if (s && s.reload) s.reload(); return this; }
  querySourceFeatures(id, o = {}) {
    const s = this._sources[id]; if (!s) return [];
    let list = [];
    if (s.feats) list = s.feats;
    else if (s.cache) for (const t of s.cache.values()) if (t.feats) list = list.concat(o.sourceLayer ? t.feats[o.sourceLayer] || [] : Object.values(t.feats).flat());
    const c = this._ctx0();
    return list.filter(p => !o.filter || (c.f = p.f, c.gt = p.gt, toBool(ev(o.filter, c)))).map(p => ({ type: 'Feature', id: p.id, properties: outProps(p.f.properties), geometry: p.f.geometry, source: id }));
  }

  /* ---- layers ---- */
  _norm(l) {
    const def = { ...l, paint: { ...(l.paint || {}) }, layout: { ...(l.layout || {}) } };
    for (const g of ['paint', 'layout']) for (const k of Object.keys(def[g])) def[g][k] = fromFunction(def[g][k]);
    return { id: def.id, type: def.type, source: def.source, def, get paint() { return def.paint; }, get layout() { return def.layout; } };
  }
  addLayer(l, before) {
    if (this._layers[l.id]) { this.fire('error', { error: new Error(`Layer "${l.id}" already exists on this map.`) }); return this; }
    if (l.source && typeof l.source === 'object') { this.addSource(l.id, l.source); l = { ...l, source: l.id }; }
    const d = this._norm(l);
    this._layers[d.id] = d;
    const i = before && this._layers[before] ? this._order.indexOf(this._layers[before]) : -1;
    if (i >= 0) this._order.splice(i, 0, d); else this._order.push(d);
    this._dirty();
    return this;
  }
  getLayer(id) { return this._layers[id]; }
  getLayersOrder() { return this._order.map(d => d.id); }
  removeLayer(id) {
    const d = this._layers[id]; if (!d) return this;
    delete this._layers[id]; this._order.splice(this._order.indexOf(d), 1);
    for (const list of Object.values(this._ls || {})) for (const l of list) if (l.layers && l.layers.includes(id)) l.hover = false;
    this._dirty();
    return this;
  }
  moveLayer(id, before) {
    const d = this._layers[id]; if (!d) return this;
    this._order.splice(this._order.indexOf(d), 1);
    const i = before && this._layers[before] ? this._order.indexOf(this._layers[before]) : -1;
    if (i >= 0) this._order.splice(i, 0, d); else this._order.push(d);
    this._dirty();
    return this;
  }
  setPaintProperty(id, k, v) {
    const d = this._layers[id]; if (!d) return this;
    if (k === 'line-gradient') {   // drawn in its first colour (the selection's flowing dashes stand still in 2D): no repaint per animation frame
      const first = gradientBase(v), was = gradientBase(d.def.paint[k]);
      d.def.paint[k] = v; if (first !== was) this._dirty(); return this;
    }
    d.def.paint[k] = fromFunction(v);
    if (!d._base) this._dirty();
    return this;
  }
  getPaintProperty(id, k) { const d = this._layers[id]; return d ? d.def.paint[k] : undefined; }
  setLayoutProperty(id, k, v) {
    const d = this._layers[id]; if (!d) return this;
    if (v === undefined) delete d.def.layout[k]; else d.def.layout[k] = fromFunction(v);
    if (d._base) { if (k === 'visibility') this._baseChanged(); } else this._dirty();
    return this;
  }
  getLayoutProperty(id, k) { const d = this._layers[id]; return d ? d.def.layout[k] : undefined; }
  setFilter(id, f) { const d = this._layers[id]; if (!d) return this; if (f == null) delete d.def.filter; else d.def.filter = f; if (!d._base) this._dirty(); return this; }
  getFilter(id) { const d = this._layers[id]; return d ? d.def.filter : undefined; }
  setLayerZoomRange(id, a, b) { const d = this._layers[id]; if (d) { d.def.minzoom = a; d.def.maxzoom = b; this._dirty(); } return this; }

  /* ---- images (icons are not drawn in 2D; kept so pages can test for them) ---- */
  addImage(id) { this._images.add(id); return this; } hasImage(id) { return this._images.has(id); } removeImage(id) { this._images.delete(id); return this; }
  updateImage() { return this; } listImages() { return [...this._images]; } setMissingStyleImageResolver() { return this; }
  loadImage(url) { return new Promise((ok, fail) => { const i = new Image(); i.onload = () => ok({ data: i }); i.onerror = fail; i.src = url; }); }

  /* ---- feature state ---- */
  setFeatureState(t, s) { const m = (this._state[t.source] = this._state[t.source] || {}); m[t.id] = { ...(m[t.id] || {}), ...s }; this._dirty(); return this; }
  getFeatureState(t) { return ((this._state[t.source] || {})[t.id]) || {}; }
  removeFeatureState(t, key) {
    const m = this._state[t.source]; if (!m) return this;
    if (t.id == null) delete this._state[t.source]; else if (key) { if (m[t.id]) delete m[t.id][key]; } else delete m[t.id];
    this._dirty(); return this;
  }

  /* ---- camera ---- */
  getContainer() { return this._container; } getCanvasContainer() { return this._container; } getCanvas() { return this._canvas; }
  getZoom() { return this._lm.getZoom() - 1; }
  getCenter() { const c = this._lm.getCenter(); return new LngLat(c.lng, c.lat); }
  getBearing() { return 0; } getPitch() { return 0; } getRoll() { return 0; } getPadding() { return { top: 0, bottom: 0, left: 0, right: 0 }; }
  setBearing() { return this; } setPitch() { return this; } resetNorth() { return this; } resetNorthPitch() { return this; } setPadding() { return this; }
  getMinZoom() { return this._minZ; } getMaxZoom() { return this._maxZ; }
  setMinZoom(z) { this._minZ = z == null ? -2 : z; this._lm.setMinZoom(this._minZ + 1); return this; }
  setMaxZoom(z) { this._maxZ = z == null ? 22 : z; this._lm.setMaxZoom(this._maxZ + 1); return this; }
  getMinPitch() { return 0; } getMaxPitch() { return 0; } setMinPitch() { return this; } setMaxPitch() { return this; }
  setMaxBounds(b) { this._lm.setMaxBounds(b ? this._llb(LngLatBounds.convert(b)) : null); return this; }
  getMaxBounds() { return null; }
  getRenderWorldCopies() { return false; } setRenderWorldCopies() { return this; }
  _llb(b) { return LF.latLngBounds([b.getSouth(), b.getWest()], [b.getNorth(), b.getEast()]); }
  getBounds() { const b = this._lm.getBounds(); return new LngLatBounds([b.getWest(), b.getSouth()], [b.getEast(), b.getNorth()]); }
  project(ll) { const p = LngLat.convert(ll), q = this._lm.latLngToContainerPoint([p.lat, p.lng]); return new Point(q.x, q.y); }
  unproject(pt) { const p = Point.convert(pt), q = this._lm.containerPointToLatLng([p.x, p.y]); return new LngLat(q.lng, q.lat); }
  isMoving() { return this._moving; } isZooming() { return false; } isRotating() { return false; } isEasing() { return false; }
  stop() { this._lm.stop(); return this; }
  _pad(p) { if (p == null) return { top: 0, bottom: 0, left: 0, right: 0 }; if (typeof p === 'number') return { top: p, bottom: p, left: p, right: p }; return { top: p.top || 0, bottom: p.bottom || 0, left: p.left || 0, right: p.right || 0 }; }
  /* centre the given point inside the padded part of the view */
  _centerFor(center, lz, pad) {
    const p = this._pad(pad), off = LF.point((p.left - p.right) / 2, (p.top - p.bottom) / 2);
    if (!off.x && !off.y) return LF.latLng(center.lat, center.lng);
    return this._lm.unproject(this._lm.project([center.lat, center.lng], lz).subtract(off), lz);
  }
  jumpTo(o = {}) {
    const lz = o.zoom != null ? Math.max(this._minZ, Math.min(this._maxZ, o.zoom)) + 1 : this._lm.getZoom();
    const c = o.center ? LngLat.convert(o.center) : (o.padding ? this.getCenter() : null);
    if (c) this._lm.setView(this._centerFor(c, lz, o.padding), lz, { animate: false });
    else if (o.zoom != null) this._lm.setZoom(lz, { animate: false });
    return this;
  }
  easeTo(o = {}) {
    const lz = o.zoom != null ? Math.max(this._minZ, Math.min(this._maxZ, o.zoom)) + 1 : this._lm.getZoom();
    const c = o.center ? LngLat.convert(o.center) : this.getCenter();
    const target = this._centerFor(c, lz, o.padding);
    const animate = o.animate !== false && (o.duration == null || o.duration > 0) && Math.abs(lz - this._lm.getZoom()) < 1e-6 && !matchMedia('(prefers-reduced-motion: reduce)').matches;
    if (animate) this._lm.panTo(target, { animate: true, duration: Math.min(1, (o.duration || 500) / 1000) });
    else this._lm.setView(target, lz, { animate: false });
    return this;
  }
  flyTo(o) { return this.easeTo(o); }
  panTo(ll, o = {}) { return this.easeTo({ ...o, center: ll }); }
  panBy(off, o = {}) { const p = Point.convert(off); this._lm.panBy([p.x, p.y], { animate: o.animate !== false && o.duration !== 0 }); return this; }
  setCenter(ll) { return this.jumpTo({ center: ll }); }
  setZoom(z) { return this.jumpTo({ zoom: z }); }
  zoomTo(z, o) { return this.easeTo({ ...(o || {}), zoom: z }); }
  zoomIn() { this._lm.setZoom(Math.min(this._maxZ + 1, this._lm.getZoom() + 1), { animate: false }); return this; }
  zoomOut() { this._lm.setZoom(Math.max(this._minZ + 1, this._lm.getZoom() - 1), { animate: false }); return this; }
  cameraForBounds(bounds, o = {}) {
    const b = LngLatBounds.convert(bounds); if (!b || b.isEmpty()) return undefined;
    const p = this._pad(o.padding), lb = this._llb(b);
    let lz = this._lm.getBoundsZoom(lb, false, LF.point(p.left + p.right, p.top + p.bottom));
    if (o.maxZoom != null) lz = Math.min(lz, o.maxZoom + 1);
    lz = Math.max(this._minZ + 1, Math.min(this._maxZ + 1, lz));
    const lm = this._lm, sw = lm.project(lb.getSouthWest(), lz), ne = lm.project(lb.getNorthEast(), lz);
    const mid = sw.add(ne).divideBy(2).add(LF.point((p.right - p.left) / 2, (p.bottom - p.top) / 2));
    const c = lm.unproject(mid, lz);
    return { center: new LngLat(c.lng, c.lat), zoom: lz - 1, bearing: 0, pitch: 0 };
  }
  fitBounds(bounds, o = {}) {
    const cam = this.cameraForBounds(bounds, o); if (!cam) return this;
    this._lm.setView([cam.center.lat, cam.center.lng], cam.zoom + 1, { animate: false });
    return this;
  }
  fitScreenCoordinates(a, b, bearing, o) { return this.fitBounds([this.unproject(a).toArray(), this.unproject(b).toArray()], o); }
  resize() { this._lm.invalidateSize({ animate: false }); this._dirty(); return this; }
  triggerRepaint() { this._dirty(); return this; }
  redraw() { this._draw(); return this; }
  remove() { this._cancel(); this._lm.remove(); this._canvas.remove(); this._controls.remove(); this._removed = true; this.fire('remove'); }

  /* ---- controls ---- */
  addControl(ctrl, pos) {
    const p = pos || (ctrl.getDefaultPosition && ctrl.getDefaultPosition()) || 'top-right';
    const el = ctrl.onAdd(this), corner = this._corners[p] || this._corners['top-right'];
    if (p.indexOf('bottom') !== -1) corner.insertBefore(el, corner.firstChild); else corner.append(el);
    this._ctrls.push(ctrl);
    return this;
  }
  removeControl(ctrl) { const i = this._ctrls.indexOf(ctrl); if (i >= 0) { this._ctrls.splice(i, 1); ctrl.onRemove(this); } return this; }
  hasControl(ctrl) { return this._ctrls.includes(ctrl); }
  _updateAttribution() {
    const a = [...new Set(Object.values((this._style && this._style.sources) || {}).map(s => s.attribution).filter(Boolean))];
    this._attribution = a.join(' | ');
    for (const c of this._ctrls) if (c._update) c._update();
  }

  /* ---- pointer events on layers ---- */
  _evt(type, le) {
    const p = le && le.containerPoint ? le.containerPoint : LF.point(0, 0), ll = le && le.latlng;
    const e = { type, target: this, originalEvent: le && le.originalEvent, point: new Point(p.x, p.y), lngLat: ll ? new LngLat(ll.lng, ll.lat) : this.unproject([p.x, p.y]),
      _defaultPrevented: false, preventDefault() { this._defaultPrevented = true; }, get defaultPrevented() { return this._defaultPrevented; } };
    return e;
  }
  _pointer(type, le) {
    if (!le || this._removed) return;
    const e = this._evt(type, le);
    const list = (this._ls && this._ls[type]) || [];
    const cache = new Map(), q = layers => { const k = layers.join('\u0000'); if (!cache.has(k)) cache.set(k, this.queryRenderedFeatures(e.point, { layers: layers.filter(id => this._layers[id]) })); return cache.get(k); };
    for (const l of list.slice()) {
      try {
        if (!l.layers) l.fn.call(this, e);
        else { const fs = q(l.layers); if (fs.length) { e.features = fs; l.fn.call(this, e); delete e.features; } }
      } catch (err) { console.error(err); }
    }
    if (type === 'mousemove') {
      for (const t of ['mouseenter', 'mouseover', 'mouseleave', 'mouseout']) for (const l of ((this._ls && this._ls[t]) || []).slice()) {
        if (!l.layers) { continue; }
        const fs = q(l.layers), on = fs.length > 0;
        const enter = t === 'mouseenter' || t === 'mouseover';
        if (enter && on && !l.hover) { l.hover = true; try { l.fn.call(this, { ...e, type: t, features: fs }); } catch (err) { console.error(err); } }
        else if (!enter && !on && l.hover) { l.hover = false; try { l.fn.call(this, { ...e, type: t }); } catch (err) { console.error(err); } }
        else if (!enter && on) l.hover = true;
        else if (enter && !on) l.hover = false;
      }
    }
  }
  _leave(le) {
    const e = this._evt('mouseout', le);
    for (const t of ['mouseleave', 'mouseout']) for (const l of ((this._ls && this._ls[t]) || []).slice()) {
      if (!l.layers) { if (t === 'mouseout') try { l.fn.call(this, e); } catch (err) { console.error(err); } continue; }
      if (l.hover) { l.hover = false; try { l.fn.call(this, { ...e, type: t }); } catch (err) { console.error(err); } }
    }
    for (const t of ['mouseenter', 'mouseover']) for (const l of ((this._ls && this._ls[t]) || [])) l.hover = false;
  }

  /* ---- drawing ---- */
  /* a heavy map (a long last draw) is redrawn at most every few draw-lengths, so animations do not freeze the page */
  _dirty() {
    if (this._raf || this._removed) return;
    const wait = this._ms > 40 ? Math.max(0, this._at + 3 * this._ms - performance.now()) : 0;
    if (wait > 0) { this._raf = -1; this._waitT = setTimeout(() => { this._raf = 0; this._draw(); }, wait); }
    else this._raf = requestAnimationFrame(() => this._draw());
  }
  _cancel() { if (this._raf > 0) cancelAnimationFrame(this._raf); clearTimeout(this._waitT); clearTimeout(this._fullT); this._raf = 0; }
  /* camera moved: draw before the browser paints, so the lines move with the basemap (one draw per task) */
  _drawSoon() {
    if (this._soon || this._removed) return;
    this._soon = true;
    queueMicrotask(() => {
      this._soon = false;
      const T = this._T, lm = this._lm;
      // a heavy map being dragged: slide the last picture along and draw it anew once the map rests
      if (T && this._ms > 25 && this._moving && Math.abs(lm.getZoom() - T.lz) < 1e-9) {
        const o = lm.containerPointToLayerPoint([0, 0]).add(lm.getPixelOrigin());
        this._canvas.setAttribute('style', this._cvStyle + `;transform:translate(${T.ox - o.x}px,${T.oy - o.y}px)`);
        clearTimeout(this._fullT); this._fullT = setTimeout(() => this._draw(), 150);
        return;
      }
      this._cancel(); this._draw();
    });
  }
  _ctx0() { return { z: this.getZoom(), f: null, gt: null, st: null, touched: false, vars: null }; }
  _view() {
    const lm = this._lm, s = lm.getSize(), lz = lm.getZoom();
    const o = lm.containerPointToLayerPoint([0, 0]).add(lm.getPixelOrigin());
    return { W: s.x, H: s.y, lz, z: lz - 1, ws: 256 * Math.pow(2, lz), ox: o.x, oy: o.y };
  }
  /* the features a layer draws now: [{p (prepared), clip ([x0, y0, x1, y1] for tiles) }] */
  _layerFeatures(d, T) {
    const s = this._sources[d.source]; if (!s) return [];
    if (s.feats) return [{ list: s.feats, clip: null, state: this._state[d.source] }];
    if (s.visible) {
      const sl = d.def['source-layer'];
      return s.visible(T).map(t => { const n = 1 << t.z; return { list: (t.feats && t.feats[sl]) || [], clip: [t.x / n * T.ws - T.ox, t.y / n * T.ws - T.oy, (t.x + 1) / n * T.ws - T.ox, (t.y + 1) / n * T.ws - T.oy], state: null }; });
    }
    return [];
  }
  _shown(d, z) {
    if (d._base) return false;
    if (d.def.layout && d.def.layout.visibility === 'none') return false;
    if (d.def.minzoom != null && z < d.def.minzoom) return false;
    if (d.def.maxzoom != null && z >= d.def.maxzoom) return false;
    return true;
  }
  _draw() {
    this._cancel();
    const t0 = performance.now();
    if (this._removed) return;
    const T = this._T = this._view(), cv = this._canvas, ctx = this._ctx, dpr = window.devicePixelRatio || 1;
    const w = Math.max(1, Math.round(T.W * dpr)), h = Math.max(1, Math.round(T.H * dpr));
    if (cv.width !== w || cv.height !== h) { cv.width = w; cv.height = h; }
    const st = `position:absolute;left:0;top:0;width:${T.W}px;height:${T.H}px;pointer-events:none`;
    if (this._cvStyle !== st || cv.getAttribute('style') !== st) { this._cvStyle = st; cv.setAttribute('style', st); }
    ctx.setTransform(1, 0, 0, 1, 0, 0); ctx.clearRect(0, 0, w, h); ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    if (this._styleLoaded) {
      const labels = this._placeLabels(T);
      for (const d of this._order) {
        if (!this._shown(d, T.z)) continue;
        try {
          if (d.type === 'line') this._drawLines(d, T);
          else if (d.type === 'circle') this._drawCircles(d, T);
          else if (d.type === 'fill') this._drawFills(d, T);
          else if (d.type === 'symbol') this._drawLabels(labels.get(d) || []);
          else if (d.type === 'heatmap') this._drawHeat(d, T);
          else if (d.type === 'background') { const pr = new Props(d.def, this._ctx0()); ctx.globalAlpha = pr.paint('background-opacity', 1); ctx.fillStyle = pr.paint('background-color', '#000'); ctx.fillRect(0, 0, T.W, T.H); ctx.globalAlpha = 1; }
        } catch (err) { console.warn('map2d layer ' + d.id, err); }
      }
    }
    this._at = performance.now(); this._ms = this._at - t0;
    this.fire('render');
    clearTimeout(this._idleT);
    this._idleT = setTimeout(() => { if (!this._raf && !this._moving && this.areTilesLoaded()) this.fire('idle'); }, 60);
  }
  /* screen coordinates of a part (mercator units -> px); skips points closer than .4 px to the last kept one */
  _px(a, T, thin = true) {
    const out = new Float32Array(a.length); let n = 0, lx = NaN, ly = NaN;
    for (let i = 0; i < a.length; i += 2) {
      const x = a[i] * T.ws - T.ox, y = a[i + 1] * T.ws - T.oy;
      if (thin && n > 0 && i < a.length - 2 && Math.abs(x - lx) < .4 && Math.abs(y - ly) < .4) continue;
      out[n++] = x; out[n++] = y; lx = x; ly = y;
    }
    return n === out.length ? out : out.subarray(0, n);
  }
  _onScreen(bb, T, m) { return !(bb[2] * T.ws - T.ox < -m || bb[0] * T.ws - T.ox > T.W + m || bb[3] * T.ws - T.oy < -m || bb[1] * T.ws - T.oy > T.H + m); }
  _each(d, T, margin, fn, groupEnd) {
    const c = this._ctx0(), filter = d.def.filter, pr = new Props(d.def, c);
    for (const grp of this._layerFeatures(d, T)) {
      if (grp.clip) { this._ctx.save(); this._ctx.beginPath(); this._ctx.rect(grp.clip[0], grp.clip[1], grp.clip[2] - grp.clip[0], grp.clip[3] - grp.clip[1]); this._ctx.clip(); }
      for (const p of grp.list) {
        if (!this._onScreen(p.bb, T, margin)) continue;
        c.f = p.f; c.gt = p.gt; c.st = grp.state && p.id != null ? grp.state[p.id] : null;
        if (filter && !toBool(ev(filter, c))) continue;
        fn(p, pr, c);
      }
      if (groupEnd) groupEnd();
      if (grp.clip) this._ctx.restore();
    }
  }
  _drawLines(d, T) {
    const ctx = this._ctx;
    ctx.lineCap = d.def.layout['line-cap'] || 'butt'; ctx.lineJoin = d.def.layout['line-join'] || 'miter'; ctx.miterLimit = 2;
    let key = null, open = false;
    const flush = () => { if (open) { ctx.stroke(); open = false; } key = null; };
    this._each(d, T, 64, (p, pr) => {
      if (p.kind === 1) return;
      const grad = d.def.paint['line-gradient'];
      const color = grad ? gradientBase(grad) : pr.paint('line-color', '#000000');
      const width = +pr.paint('line-width', 1), op = +pr.paint('line-opacity', 1), dash = pr.paint('line-dasharray', null);
      if (!(op > 0) || !(width > 0) || alphaOf(color) === 0) return;
      const k = color + '|' + width + '|' + op + '|' + (dash ? dash.join(',') : '');
      if (k !== key) {
        flush(); key = k;
        ctx.strokeStyle = color; ctx.lineWidth = width; ctx.globalAlpha = Math.min(1, op);
        ctx.setLineDash(dash && dash.length ? dash.map(v => Math.max(0, v) * width) : []);
        ctx.beginPath(); open = true;
      }
      const rings = p.kind === 3 ? p.parts.flat() : p.parts;
      for (const part of rings) {
        const s = this._px(part, T); if (s.length < 4) continue;
        ctx.moveTo(s[0], s[1]); for (let i = 2; i < s.length; i += 2) ctx.lineTo(s[i], s[i + 1]);
      }
    }, flush);
    ctx.globalAlpha = 1; ctx.setLineDash([]);
  }
  _drawCircles(d, T) {
    const ctx = this._ctx;
    this._each(d, T, 40, (p, pr) => {
      if (p.kind !== 1) return;
      const r = +pr.paint('circle-radius', 5), color = pr.paint('circle-color', '#000000'), op = +pr.paint('circle-opacity', 1);
      const sw = +pr.paint('circle-stroke-width', 0), sc = pr.paint('circle-stroke-color', '#000000'), so = +pr.paint('circle-stroke-opacity', 1);
      const pts = p.parts[0];
      for (let i = 0; i < pts.length; i += 2) {
        const x = pts[i] * T.ws - T.ox, y = pts[i + 1] * T.ws - T.oy;
        if (x < -r - sw || y < -r - sw || x > T.W + r + sw || y > T.H + r + sw) continue;
        if (op > 0 && r > 0 && alphaOf(color) > 0) { ctx.globalAlpha = Math.min(1, op); ctx.fillStyle = color; ctx.beginPath(); ctx.arc(x, y, r, 0, 2 * Math.PI); ctx.fill(); }
        if (sw > 0 && so > 0 && alphaOf(sc) > 0) { ctx.globalAlpha = Math.min(1, so * (op > 0 ? 1 : 1)); ctx.strokeStyle = sc; ctx.lineWidth = sw; ctx.beginPath(); ctx.arc(x, y, r + sw / 2, 0, 2 * Math.PI); ctx.stroke(); }
      }
    });
    ctx.globalAlpha = 1;
  }
  _drawFills(d, T) {
    const ctx = this._ctx;
    this._each(d, T, 8, (p, pr) => {
      if (p.kind !== 3) return;
      const color = pr.paint('fill-color', '#000000'), op = +pr.paint('fill-opacity', 1), oc = d.def.paint['fill-outline-color'] != null ? pr.paint('fill-outline-color', null) : null;
      if (!(op > 0)) return;
      ctx.globalAlpha = Math.min(1, op); ctx.fillStyle = color; ctx.beginPath();
      for (const poly of p.parts) for (const ring of poly) { const s = this._px(ring, T); if (s.length < 6) continue; ctx.moveTo(s[0], s[1]); for (let i = 2; i < s.length; i += 2) ctx.lineTo(s[i], s[i + 1]); ctx.closePath(); }
      ctx.fill('evenodd');
      if (oc) { ctx.strokeStyle = oc; ctx.lineWidth = 1; ctx.stroke(); }
    });
    ctx.globalAlpha = 1;
  }
  /* text labels of every symbol layer, placed top layer first, no two overlapping (unless allowed) */
  _placeLabels(T) {
    const out = new Map(), boxes = [];
    const ctx = this._ctx;
    for (let li = this._order.length - 1; li >= 0; li--) {
      const d = this._order[li];
      if (d.type !== 'symbol' || !this._shown(d, T.z) || d.def.layout['text-field'] == null) continue;
      const cand = [];
      this._each(d, T, 100, (p, pr, c) => {
        const text = toStr(pr.layout('text-field', '')); if (!text) return;
        let x, y;
        const a = p.kind === 3 ? p.parts[0][0] : p.parts[0];
        if (p.kind === 2) { const m = (a.length >> 2) << 1; x = a[m]; y = a[m + 1]; } else { x = a[0]; y = a[1]; }
        x = x * T.ws - T.ox; y = y * T.ws - T.oy;
        cand.push({ p, text, x, y, size: +pr.layout('text-size', 16), font: pr.layout('text-font', ['Noto Sans Regular']), anchor: pr.layout('text-anchor', 'center'),
          offset: pr.layout('text-offset', [0, 0]), maxw: +pr.layout('text-max-width', 10), sort: +pr.layout('symbol-sort-key', 0) || 0,
          overlap: !!(pr.layout('text-allow-overlap', false) || pr.layout('text-overlap', null) === 'always'), ignore: !!pr.layout('text-ignore-placement', false),
          color: pr.paint('text-color', '#000000'), halo: pr.paint('text-halo-color', 'rgba(0,0,0,0)'), hw: +pr.paint('text-halo-width', 0), op: +pr.paint('text-opacity', 1) });
      });
      cand.sort((a, b) => a.sort - b.sort);
      const placed = [];
      for (const L of cand) {
        const fam = Array.isArray(L.font) ? L.font[0] : String(L.font);
        const weight = /bold/i.test(fam) ? 700 : /medium|semibold/i.test(fam) ? 500 : 400, italic = /italic/i.test(fam) ? 'italic ' : '';
        L.css = `${italic}${weight} ${L.size}px "Noto Sans", system-ui, sans-serif`;
        ctx.font = L.css;
        const lines = wrap(ctx, L.text, L.maxw * L.size), lh = L.size * 1.2;
        const tw = Math.max(...lines.map(s => ctx.measureText(s).width)), th = lines.length * lh;
        let bx = L.x + L.offset[0] * L.size - tw / 2, by = L.y + L.offset[1] * L.size - th / 2;
        const an = L.anchor || 'center';
        if (an.includes('top')) by = L.y + L.offset[1] * L.size; if (an.includes('bottom')) by = L.y + L.offset[1] * L.size - th;
        if (an.includes('left')) bx = L.x + L.offset[0] * L.size; if (an.includes('right')) bx = L.x + L.offset[0] * L.size - tw;
        const box = [bx - 2, by - 1, bx + tw + 2, by + th + 1];
        if (box[2] < 0 || box[0] > T.W || box[3] < 0 || box[1] > T.H) continue;
        if (!L.overlap && boxes.some(b => !(b[2] < box[0] || b[0] > box[2] || b[3] < box[1] || b[1] > box[3]))) continue;
        if (!L.ignore) boxes.push(box);
        placed.push({ ...L, lines, lh, bx, by, tw, box });
      }
      out.set(d, placed);
    }
    this._labelBoxes = out;
    return out;
  }
  _drawLabels(list) {
    const ctx = this._ctx;
    ctx.textBaseline = 'top'; ctx.lineJoin = 'round';
    for (const L of list) {
      ctx.font = L.css; ctx.globalAlpha = Math.min(1, L.op);
      L.lines.forEach((s, i) => {
        const w = ctx.measureText(s).width, x = L.bx + (L.tw - w) / 2, y = L.by + i * L.lh + (L.lh - L.size) / 2;
        if (L.hw > 0 && alphaOf(L.halo) > 0) { ctx.strokeStyle = L.halo; ctx.lineWidth = L.hw * 2; ctx.strokeText(s, x, y); }
        ctx.fillStyle = L.color; ctx.fillText(s, x, y);
      });
    }
    ctx.globalAlpha = 1;
  }
  /* heatmap: kernels summed in an alpha buffer at half size, then coloured with heatmap-color */
  _drawHeat(d, T) {
    const k = 2, W = Math.ceil(T.W / k), H = Math.ceil(T.H / k);
    const buf = this._heatBuf || (this._heatBuf = document.createElement('canvas'));
    if (buf.width !== W || buf.height !== H) { buf.width = W; buf.height = H; }
    const b = buf.getContext('2d', { willReadFrequently: true });
    b.globalCompositeOperation = 'source-over'; b.clearRect(0, 0, W, H); b.globalCompositeOperation = 'lighter';
    const spr = heatSprite();
    let any = false;
    this._each(d, T, 300, (p, pr) => {
      if (p.kind !== 1) return;
      const r = +pr.paint('heatmap-radius', 30) / k, wgt = +pr.paint('heatmap-weight', 1), it = +pr.paint('heatmap-intensity', 1);
      const a = Math.min(1, wgt * it * .4); if (!(a > 0) || !(r > 0)) return;
      const pts = p.parts[0];
      b.globalAlpha = a;
      for (let i = 0; i < pts.length; i += 2) {
        const x = (pts[i] * T.ws - T.ox) / k, y = (pts[i + 1] * T.ws - T.oy) / k;
        if (x < -r || y < -r || x > W + r || y > H + r) continue;
        b.drawImage(spr, x - r, y - r, 2 * r, 2 * r); any = true;
      }
    });
    if (!any) return;
    const lut = this._heatLut(d), img = b.getImageData(0, 0, W, H), px = img.data;
    for (let i = 0; i < px.length; i += 4) { const a = px[i + 3]; if (!a) continue; const j = a * 4; px[i] = lut[j]; px[i + 1] = lut[j + 1]; px[i + 2] = lut[j + 2]; px[i + 3] = lut[j + 3]; }
    b.globalCompositeOperation = 'source-over'; b.globalAlpha = 1; b.putImageData(img, 0, 0);
    const ctx = this._ctx, op = +new Props(d.def, this._ctx0()).paint('heatmap-opacity', 1);
    ctx.globalAlpha = Math.min(1, op); ctx.imageSmoothingEnabled = true; ctx.drawImage(buf, 0, 0, W * k, H * k); ctx.globalAlpha = 1;
  }
  _heatLut(d) {
    const ramp = d.def.paint['heatmap-color'] || ['interpolate', ['linear'], ['heatmap-density'], 0, 'rgba(0,0,255,0)', .1, 'royalblue', .3, 'cyan', .5, 'lime', .7, 'yellow', 1, 'red'];
    const key = JSON.stringify(ramp);
    if (d._lutKey === key) return d._lut;
    const lut = new Uint8ClampedArray(256 * 4), c = this._ctx0();
    for (let i = 0; i < 256; i++) { c.density = i / 255; const col = parseColor(ev(ramp, c)) || [0, 0, 0, 0]; lut.set([col[0], col[1], col[2], Math.round(col[3] * 255)], i * 4); }
    d._lutKey = key; d._lut = lut;
    return lut;
  }

  /* ---- queries ---- */
  queryRenderedFeatures(a, b) {
    let geom = a, o = b || {};
    if (a && !Array.isArray(a) && !(a instanceof Point) && !('x' in a)) { o = a; geom = null; }
    const T = this._view();
    let box;
    if (!geom) box = [0, 0, T.W, T.H];
    else if (Array.isArray(geom) && Array.isArray(geom[0])) { const p = Point.convert(geom[0]), q = Point.convert(geom[1]); box = [Math.min(p.x, q.x), Math.min(p.y, q.y), Math.max(p.x, q.x), Math.max(p.y, q.y)]; }
    else { const p = Point.convert(geom); box = [p.x, p.y, p.x, p.y]; }
    const want = o.layers ? new Set(o.layers) : null, out = [];
    for (let li = this._order.length - 1; li >= 0; li--) {
      const d = this._order[li];
      if ((want && !want.has(d.id)) || !this._shown(d, T.z)) continue;
      const hits = [];
      if (d.type === 'symbol') { for (const L of (this._labelBoxes && this._labelBoxes.get(d)) || []) if (!(L.box[2] < box[0] || L.box[0] > box[2] || L.box[3] < box[1] || L.box[1] > box[3])) hits.push(L.p); }
      else this._hitLayer(d, T, box, hits);
      for (let i = hits.length - 1; i >= 0; i--) {
        const p = hits[i];
        if (o.filter) { const c = this._ctx0(); c.f = p.f; c.gt = p.gt; if (!toBool(ev(o.filter, c))) continue; }
        const f = { type: 'Feature', id: p.id, properties: outProps(p.f.properties), layer: d.def, source: d.source, sourceLayer: d.def['source-layer'],
          state: p.id != null ? { ...(((this._state[d.source] || {})[p.id]) || {}) } : {} };
        Object.defineProperty(f, 'geometry', { enumerable: true, get: () => p.f.geometry });
        out.push(f);
      }
    }
    return out;
  }
  _hitLayer(d, T, box, hits) {
    const filter = d.def.filter, c = this._ctx0(), pr = new Props(d.def, c), cx = (box[0] + box[2]) / 2, cy = (box[1] + box[3]) / 2;
    for (const grp of this._layerFeatures(d, T)) {
      if (grp.clip && (cx < grp.clip[0] || cx > grp.clip[2] || cy < grp.clip[1] || cy > grp.clip[3])) continue;
      for (const p of grp.list) {
        if (!this._onScreen(p.bb, T, 64)) continue;
        c.f = p.f; c.gt = p.gt; c.st = grp.state && p.id != null ? grp.state[p.id] : null;
        if (filter && !toBool(ev(filter, c))) continue;
        if (d.type === 'circle' && p.kind === 1) {
          const r = +pr.paint('circle-radius', 5) + +pr.paint('circle-stroke-width', 0), pts = p.parts[0];
          for (let i = 0; i < pts.length; i += 2) {
            const x = pts[i] * T.ws - T.ox, y = pts[i + 1] * T.ws - T.oy;
            const dx = Math.max(box[0] - x, 0, x - box[2]), dy = Math.max(box[1] - y, 0, y - box[3]);
            if (dx * dx + dy * dy <= r * r) { hits.push(p); break; }
          }
        } else if (d.type === 'line' && p.kind !== 1) {
          const hw = Math.max(+pr.paint('line-width', 1) / 2, .5), eb = [box[0] - hw, box[1] - hw, box[2] + hw, box[3] + hw];
          const pt = box[0] === box[2] && box[1] === box[3];
          let hit = false;
          for (const part of (p.kind === 3 ? p.parts.flat() : p.parts)) {
            const s = this._px(part, T, false);
            for (let i = 0; i + 3 < s.length && !hit; i += 2) hit = pt ? segDist2(cx, cy, s[i], s[i + 1], s[i + 2], s[i + 3]) <= hw * hw : segHitsBox(s[i], s[i + 1], s[i + 2], s[i + 3], eb);
            if (hit) break;
          }
          if (hit) hits.push(p);
        } else if (d.type === 'fill' && p.kind === 3) {
          let inside = false;
          for (const poly of p.parts) { let n = 0; for (const ring of poly) if (inRing(cx, cy, this._px(ring, T, false))) n++; if (n % 2) { inside = true; break; } }
          if (inside) hits.push(p);
        }
      }
    }
  }
}
function gradientBase(g) {
  if (!Array.isArray(g)) return g || '#000000';
  if (g[0] === 'interpolate' || g[0] === 'step') return ev(g[0] === 'interpolate' ? g[4] : g[2], { z: 0 });
  return '#000000';
}
function wrap(ctx, text, maxw) {
  const out = [];
  for (const para of String(text).split('\n')) {
    let line = '';
    for (const w of para.split(/\s+/)) { const t = line ? line + ' ' + w : w; if (line && ctx.measureText(t).width > maxw) { out.push(line); line = w; } else line = t; }
    out.push(line);
  }
  return out;
}
let sprite = null;
function heatSprite() {
  if (sprite) return sprite;
  const n = 64, c = document.createElement('canvas'); c.width = c.height = n;
  const g = c.getContext('2d'), gr = g.createRadialGradient(n / 2, n / 2, 0, n / 2, n / 2, n / 2);
  for (let i = 0; i <= 10; i++) { const t = i / 10; gr.addColorStop(t, `rgba(0,0,0,${Math.exp(-4.5 * t * t).toFixed(4)})`); }
  g.fillStyle = gr; g.fillRect(0, 0, n, n);
  return (sprite = c);
}

/* ---------------------------------------------------------------- markers and popups */
const ANCHOR = { center: 'translate(-50%,-50%)', top: 'translate(-50%,0)', 'top-left': 'translate(0,0)', 'top-right': 'translate(-100%,0)',
  bottom: 'translate(-50%,-100%)', 'bottom-left': 'translate(0,-100%)', 'bottom-right': 'translate(-100%,-100%)', left: 'translate(0,-50%)', right: 'translate(-100%,-50%)' };
export class Marker extends Evented {
  constructor(o, legacy) {
    super();
    if (o instanceof HTMLElement || !o) o = { ...(legacy || {}), element: o || undefined };
    this._anchor = o.anchor || 'center'; this._offset = Point.convert(o.offset || [0, 0]); this._color = o.color || '#3FB1CE';
    this._draggable = !!o.draggable; this._opacity = '1';
    let el = o.element;
    if (!el) {
      el = document.createElement('div'); this._anchor = o.anchor || 'bottom';
      el.innerHTML = `<svg display="block" height="41px" width="27px" viewBox="0 0 27 41"><path fill="${this._color}" d="M27 13.5C27 19.07 20.25 27 14.75 34.5C14.02 35.5 12.98 35.5 12.25 34.5C6.75 27 0 19.22 0 13.5C0 6.04 6.04 0 13.5 0C20.96 0 27 6.04 27 13.5Z"/><circle fill="#fff" cx="13.5" cy="13.5" r="5.5"/></svg>`;
    }
    this._el = el;
    el.classList.add('maplibregl-marker', 'maplibregl-marker-anchor-' + this._anchor);
    if (o.className) el.classList.add(...o.className.split(/\s+/).filter(Boolean));
    this._update = () => this._place();
    el.addEventListener('click', ev => { if (this._popup) { ev.stopPropagation(); this.togglePopup(); } });
    if (this._draggable) this._drag();
  }
  addTo(map) { this.remove(); this._map = map; map.getContainer().append(this._el); map.on('move', this._update); map.on('render', this._update); map.on('resize', this._update); this._place(); if (this._popup && this._popupWasOpen) this._popup.addTo(map); return this; }
  remove() {
    if (this._map) { this._map.off('move', this._update); this._map.off('render', this._update); this._map.off('resize', this._update); this._map = null; }
    this._el.remove(); if (this._popup) this._popup.remove();
    return this;
  }
  getElement() { return this._el; }
  setLngLat(ll) { this._ll = LngLat.convert(ll); this._place(); if (this._popup) this._popup.setLngLat(this._ll); return this; }
  getLngLat() { return this._ll; }
  setOffset(o) { this._offset = Point.convert(o); this._place(); return this; } getOffset() { return this._offset; }
  setOpacity(op) { this._opacity = op == null ? '1' : String(op); this._el.style.opacity = this._opacity; return this; }
  setRotation() { return this; } getRotation() { return 0; } setRotationAlignment() { return this; } setPitchAlignment() { return this; }
  setDraggable(v) { this._draggable = !!v; if (v) this._drag(); return this; } isDraggable() { return this._draggable; }
  addClassName(c) { this._el.classList.add(c); return this; } removeClassName(c) { this._el.classList.remove(c); return this; }
  toggleClassName(c) { return this._el.classList.toggle(c); }
  setPopup(p) { if (this._popup) this._popup.remove(); this._popup = p; if (p && this._ll) p.setLngLat(this._ll); return this; }
  getPopup() { return this._popup; }
  togglePopup() { const p = this._popup; if (!p || !this._map) return this; if (p.isOpen()) p.remove(); else p.setLngLat(this._ll).addTo(this._map); return this; }
  _place() {
    if (!this._map || !this._ll) return;
    const p = this._map.project(this._ll);
    this._el.style.transform = `${ANCHOR[this._anchor] || ANCHOR.center} translate(${Math.round(p.x + this._offset.x)}px,${Math.round(p.y + this._offset.y)}px)`;
  }
  _drag() {
    if (this._dragOn) return; this._dragOn = true;
    const el = this._el;
    el.addEventListener('pointerdown', ev => {
      if (!this._draggable || !this._map) return;
      ev.stopPropagation(); ev.preventDefault();
      const map = this._map; map.dragPan.disable(); let moved = false;
      const mv = e2 => { const r = map.getContainer().getBoundingClientRect(); this.setLngLat(map.unproject([e2.clientX - r.left, e2.clientY - r.top])); if (!moved) { moved = true; this.fire('dragstart'); } this.fire('drag'); };
      const up = () => { removeEventListener('pointermove', mv); removeEventListener('pointerup', up); map.dragPan.enable(); if (moved) this.fire('dragend'); };
      addEventListener('pointermove', mv); addEventListener('pointerup', up);
    });
  }
}
function offsets(o) {
  if (o == null) o = 0;
  if (typeof o === 'number') {
    const c = Math.round(Math.abs(o) / SQ);
    return { center: [0, 0], top: [0, o], 'top-left': [c, c], 'top-right': [-c, c], bottom: [0, -o], 'bottom-left': [c, -c], 'bottom-right': [-c, -c], left: [o, 0], right: [-o, 0] };
  }
  if (Array.isArray(o) || o instanceof Point) { const p = Point.convert(o); return Object.fromEntries(Object.keys(ANCHOR).map(k => [k, [p.x, p.y]])); }
  return Object.fromEntries(Object.keys(ANCHOR).map(k => [k, o[k] ? [Point.convert(o[k]).x, Point.convert(o[k]).y] : [0, 0]]));
}
export class Popup extends Evented {
  constructor(o = {}) {
    super();
    this.options = { closeButton: true, closeOnClick: true, closeOnMove: false, maxWidth: '240px', ...o };
    this._onMove = () => this._place();
    this._onClick = () => this.remove();
    this._onMoveClose = () => this.remove();
  }
  addTo(map) {
    if (this._map) this.remove();
    this._map = map;
    if (!this._container) this._build();
    map.getContainer().append(this._container);
    map.on('move', this._onMove); map.on('resize', this._onMove); map.on('render', this._onMove);
    if (this.options.closeOnClick) map.on('click', this._onClick);
    if (this.options.closeOnMove) map.on('movestart', this._onMoveClose);
    this._place();
    this.fire('open');
    return this;
  }
  isOpen() { return !!this._map; }
  remove() {
    if (this._container) this._container.remove();
    const m = this._map;
    if (m) {
      m.off('move', this._onMove); m.off('resize', this._onMove); m.off('render', this._onMove); m.off('click', this._onClick); m.off('movestart', this._onMoveClose);
      this._map = null; this.fire('close');
    }
    return this;
  }
  _build() {
    const c = this._container = document.createElement('div');
    c.className = 'maplibregl-popup' + (this.options.className ? ' ' + this.options.className : '');
    c.style.maxWidth = this.options.maxWidth;
    const tip = document.createElement('div'); tip.className = 'maplibregl-popup-tip';
    const content = this._content = document.createElement('div'); content.className = 'maplibregl-popup-content';
    c.append(tip, content);
    // like GL, a click in a popup is the popup's, not the map's
    if (LF && LF.DomEvent) { LF.DomEvent.disableClickPropagation(c); LF.DomEvent.disableScrollPropagation(c); }
    this._fill();
  }
  _fill() {
    if (!this._content) return;
    this._content.replaceChildren();
    if (this.options.closeButton) {
      const b = document.createElement('button'); b.type = 'button'; b.className = 'maplibregl-popup-close-button'; b.setAttribute('aria-label', 'Close popup'); b.innerHTML = '&#215;';
      b.addEventListener('click', () => this.remove());
      this._content.append(b);
    }
    if (this._nodes) this._content.append(...this._nodes);
  }
  setLngLat(ll) { this._ll = LngLat.convert(ll); this._place(); return this; }
  getLngLat() { return this._ll; }
  setHTML(html) { const t = document.createElement('template'); t.innerHTML = html; const f = document.createDocumentFragment(); f.append(...t.content.childNodes); return this.setDOMContent(f); }
  setText(s) { return this.setDOMContent(document.createTextNode(s)); }
  setDOMContent(n) {
    this._nodes = n instanceof DocumentFragment ? [...n.childNodes] : [n]; this._fill(); this._place(); return this;
  }
  getElement() { return this._container; }
  setMaxWidth(w) { this.options.maxWidth = w; if (this._container) this._container.style.maxWidth = w; return this; }
  getMaxWidth() { return this.options.maxWidth; }
  setOffset(o) { this.options.offset = o; this._place(); return this; }
  addClassName(c) { if (this._container) this._container.classList.add(c); return this; }
  removeClassName(c) { if (this._container) this._container.classList.remove(c); return this; }
  toggleClassName(c) { return this._container ? this._container.classList.toggle(c) : false; }
  trackPointer() { return this; }
  _place() {
    if (!this._map || !this._ll || !this._container) return;
    const m = this._map, p = m.project(this._ll), c = this._container, W = m.getContainer().clientWidth, H = m.getContainer().clientHeight;
    const off = offsets(this.options.offset);
    let anchor = this.options.anchor;
    if (!anchor) {
      const w = c.offsetWidth, h = c.offsetHeight, a = [];
      if (p.y + off.bottom[1] < h) a.push('top'); else if (p.y > H - h) a.push('bottom');
      if (p.x < w / 2) a.push('left'); else if (p.x > W - w / 2) a.push('right');
      anchor = a.length ? a.join('-') : 'bottom';
    }
    for (const k of Object.keys(ANCHOR)) c.classList.toggle('maplibregl-popup-anchor-' + k, k === anchor);
    const o = off[anchor] || [0, 0];
    c.style.transform = `${ANCHOR[anchor]} translate(${Math.round(p.x + o[0])}px,${Math.round(p.y + o[1])}px)`;
  }
}

/* ---------------------------------------------------------------- controls (MapLibre markup) */
function ctrlButton(cls, label, fn) {
  const b = document.createElement('button'); b.type = 'button'; b.className = cls; b.title = label; b.setAttribute('aria-label', label);
  const i = document.createElement('span'); i.className = 'maplibregl-ctrl-icon'; i.setAttribute('aria-hidden', 'true'); b.append(i);
  b.addEventListener('click', fn);
  return b;
}
export class NavigationControl {
  constructor(o = {}) { this.o = { showZoom: true, ...o }; }
  onAdd(map) {
    this._map = map;
    const c = this._c = document.createElement('div'); c.className = 'maplibregl-ctrl maplibregl-ctrl-group';
    if (this.o.showZoom !== false) {
      this._in = ctrlButton('maplibregl-ctrl-zoom-in', 'Zoom in', () => map.zoomIn());
      this._out = ctrlButton('maplibregl-ctrl-zoom-out', 'Zoom out', () => map.zoomOut());
      c.append(this._in, this._out);
      this._upd = () => { const z = map.getZoom(); this._in.disabled = z >= map.getMaxZoom() - 1e-6; this._out.disabled = z <= map.getMinZoom() + 1e-6; };
      map.on('zoom', this._upd); map.on('zoomend', this._upd); this._upd();
    }
    if (LF && LF.DomEvent) LF.DomEvent.disableClickPropagation(c);
    return c;
  }
  onRemove() { if (this._upd) { this._map.off('zoom', this._upd); this._map.off('zoomend', this._upd); } this._c.remove(); }
  getDefaultPosition() { return 'top-right'; }
}
function roundNum(n) {
  const p = Math.pow(10, `${Math.floor(n)}`.length - 1); let d = n / p;
  d = d >= 10 ? 10 : d >= 5 ? 5 : d >= 3 ? 3 : d >= 2 ? 2 : d >= 1 ? 1 : (() => { const m = Math.pow(10, Math.ceil(-Math.log(d) / Math.LN10)); return Math.round(d * m) / m; })();
  return p * d;
}
export class ScaleControl {
  constructor(o = {}) { this.o = { maxWidth: 100, unit: 'metric', ...o }; }
  onAdd(map) {
    this._map = map;
    const c = this._c = document.createElement('div'); c.className = 'maplibregl-ctrl maplibregl-ctrl-scale';
    this._upd = () => this._update();
    map.on('move', this._upd); map.on('resize', this._upd); this._update();
    return c;
  }
  onRemove() { this._map.off('move', this._upd); this._map.off('resize', this._upd); this._c.remove(); }
  setUnit(u) { this.o.unit = u; this._update(); }
  getDefaultPosition() { return 'bottom-left'; }
  _update() {
    const m = this._map, c = this._c; if (!m || !c) return;
    const mw = this.o.maxWidth, y = m.getContainer().clientHeight / 2, a = m.unproject([0, y]), b = m.unproject([mw, y]);
    const meters = a.distanceTo(b);
    const set = (max, unit) => { const d = roundNum(max); c.style.width = `${mw * d / max}px`; c.innerHTML = `${d}&nbsp;${unit}`; };
    if (this.o.unit === 'imperial') { const ft = 3.2808 * meters; if (ft > 5280) set(ft / 5280, 'mi'); else set(ft, 'ft'); }
    else if (this.o.unit === 'nautical') set(meters / 1852, 'nm');
    else if (meters >= 1000) set(meters / 1000, 'km'); else set(meters, 'm');
  }
}
export class AttributionControl {
  constructor(o = {}) { this.o = o; }
  onAdd(map) {
    this._map = map;
    const c = this._c = document.createElement('details');
    c.className = 'maplibregl-ctrl maplibregl-ctrl-attrib';
    const compact = this.o.compact;
    if (compact !== false) c.classList.add('maplibregl-compact');
    const sum = document.createElement('summary'); sum.className = 'maplibregl-ctrl-attrib-button'; sum.title = 'Toggle attribution'; sum.setAttribute('aria-label', 'Toggle attribution');
    this._inner = document.createElement('div'); this._inner.className = 'maplibregl-ctrl-attrib-inner';
    c.append(sum, this._inner);
    if (compact !== false) { c.open = true; c.classList.add('maplibregl-compact-show'); this._mini = () => { c.open = false; c.classList.remove('maplibregl-compact-show'); }; map.on('drag', this._mini); }
    sum.addEventListener('click', ev => { ev.preventDefault(); c.open = !c.open; c.classList.toggle('maplibregl-compact-show', c.open); });
    if (LF && LF.DomEvent) LF.DomEvent.disableClickPropagation(c);
    this._update();
    return c;
  }
  _update() {
    if (!this._inner) return;
    const extra = this.o.customAttribution ? [].concat(this.o.customAttribution) : [];
    this._inner.innerHTML = [...extra, this._map._attribution].filter(Boolean).join(' | ');
    this._c.classList.toggle('maplibregl-attrib-empty', !this._inner.innerHTML);
  }
  onRemove() { if (this._mini) this._map.off('drag', this._mini); this._c.remove(); }
  getDefaultPosition() { return 'bottom-right'; }
}
class NoControl { onAdd() { const d = document.createElement('div'); d.hidden = true; return d; } onRemove() {} }

const lib = {
  is2D: true, version: '2d', Map: Map2D, Marker, Popup, LngLat, LngLatBounds, Point,
  NavigationControl, ScaleControl, AttributionControl, GeolocateControl: NoControl, FullscreenControl: NoControl, TerrainControl: NoControl, GlobeControl: NoControl,
  addProtocol() {}, removeProtocol() {}, setRTLTextPlugin() {}, getRTLTextPluginStatus: () => 'unavailable', prewarm() {}, clearPrewarmedResources() {},
  setWorkerCount() {}, getWorkerCount: () => 0, setMaxParallelImageRequests() {}, supported: () => true,
};
export { Map2D as Map };
export default lib;
