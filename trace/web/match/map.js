/* Trace Match: the map in the journey editor. The matched line solid, coloured by mode; the fixes the
   phone recorded dashed underneath it, so what changed is visible at a glance. Basemap and MapLibre load
   the same way as the Trips page (web/trips/tripmap.js), so an offline basemap keeps working. */
import { loadMapLib, baseStyle } from '/trips/tripmap.js';

const EMPTY = { type: 'FeatureCollection', features: [] };
const THIN = new Set(['straight', 'filled']);

const css = name => getComputedStyle(document.documentElement).getPropertyValue(name).trim();
function modeColors() {
  return { walk: css('--m-walk') || '#008a17', cycle: css('--m-cycle') || '#257de0',
    drive: css('--m-drive') || '#f47230', train: css('--m-train') || '#6a4ce2',
    stay: css('--m-unknown') || '#8892a4', raw: css('--m-raw') || '#8892a4' };
}
function colorExpr() {
  const c = modeColors();
  return ['match', ['get', 'mode'], 'walk', c.walk, 'cycle', c.cycle, 'drive', c.drive, 'train', c.train,
    'stay', c.stay, 'raw', c.raw, c.raw];
}

export class EditorMap {
  constructor(el) { this.el = el; this.detail = null; this.dark = null; }

  async init() {
    const L = this.L = await loadMapLib();
    const map = this.map = new L.Map({ container: this.el, style: baseStyle(), center: [0, 20], zoom: 1.5, minZoom: 1.5,
      attributionControl: { compact: true }, dragRotate: false, pitchWithRotate: false });
    map.touchZoomRotate.disableRotation();
    map.addControl(new L.NavigationControl({ showCompass: false }), 'top-right');
    const blank = id => { if (!map.hasImage(id)) map.addImage(id, { width: 1, height: 1, data: new Uint8Array(4) }); };
    if (typeof map.setMissingStyleImageResolver === 'function') map.setMissingStyleImageResolver(blank);
    else map.on('styleimagemissing', e => blank(e.id));
    map.on('error', e => { if (e && e.error && !/pmtiles|sprite|glyph|tile|Failed to fetch|404|AbortError/i.test(String(e.error.message || e.error))) console.warn('map', e.error); });
    map.on('style.load', () => this.mount());
    this.dark = document.documentElement.dataset.theme === 'dark' || matchMedia('(prefers-color-scheme: dark)').matches;
    this.observer = new MutationObserver(() => {
      const d = document.documentElement.dataset.theme === 'dark' || matchMedia('(prefers-color-scheme: dark)').matches;
      if (d !== this.dark) { this.dark = d; map.setStyle(baseStyle()); }
    });
    this.observer.observe(document.documentElement, { attributes: true, attributeFilter: ['data-theme'] });
    if (window.ResizeObserver) new ResizeObserver(() => map.resize()).observe(this.el);
    this.ready = true;
    return this;
  }

  firstSymbol() { const l = (this.map.getStyle().layers || []).find(x => x.type === 'symbol'); return l ? l.id : undefined; }

  mount() {
    const m = this.map; if (!m) return;
    if (!m.getSource('mm-recorded')) m.addSource('mm-recorded', { type: 'geojson', data: this.fcFix || EMPTY });
    if (!m.getSource('mm-matched')) m.addSource('mm-matched', { type: 'geojson', data: this.fcMatch || EMPTY });
    const before = this.firstSymbol();
    if (!m.getLayer('mm-matched-line')) {
      m.addLayer({ id: 'mm-matched-line', type: 'line', source: 'mm-matched', layout: { 'line-join': 'round', 'line-cap': 'round' },
        filter: ['!=', ['get', 'thin'], true], paint: { 'line-color': colorExpr(), 'line-width': 3.5, 'line-opacity': 1 } }, before);
      m.addLayer({ id: 'mm-matched-thin', type: 'line', source: 'mm-matched', layout: { 'line-join': 'round', 'line-cap': 'round' },
        filter: ['==', ['get', 'thin'], true], paint: { 'line-color': colorExpr(), 'line-width': 1.6, 'line-opacity': .65,
          'line-dasharray': [2, 1.5] } }, before);
      m.addLayer({ id: 'mm-recorded-line', type: 'line', source: 'mm-recorded', layout: { 'line-join': 'round', 'line-cap': 'round' },
        paint: { 'line-color': css('--text-3') || '#8892a4', 'line-width': 1.5, 'line-opacity': .75, 'line-dasharray': [1, 2] } }, before);
    }
    this.paint();
  }

  paint() {
    const m = this.map; if (!m || !m.getLayer('mm-recorded-line')) return;
    m.setPaintProperty('mm-matched-line', 'line-color', colorExpr());
    m.setPaintProperty('mm-matched-thin', 'line-color', colorExpr());
    m.setPaintProperty('mm-recorded-line', 'line-color', css('--text-3') || '#8892a4');
  }

  setData(detail) {
    this.detail = detail;
    const fixes = detail.fixes || [];
    const fcFix = fixes.length > 1 ? { type: 'FeatureCollection', features: [{ type: 'Feature', properties: {},
      geometry: { type: 'LineString', coordinates: fixes.map(f => [f[1], f[0]]) } }] } : EMPTY;
    const fcMatch = { type: 'FeatureCollection', features: [] };
    for (const p of detail.pieces || []) {
      if (p.mode === 'stay' || p.kind === 'stay' || !p.c || p.c.length < 2) continue;
      const coords = p.c.map(c => [c[1], c[0]]);
      if (p.kind === 'straight' && coords.length > 2) continue;
      fcMatch.features.push({ type: 'Feature', properties: { mode: p.mode === 'raw' ? 'raw' : p.mode, kind: p.kind, thin: THIN.has(p.kind) },
        geometry: { type: 'LineString', coordinates: coords } });
    }
    this.fcFix = fcFix; this.fcMatch = fcMatch;
    if (!this.map) return;
    const fixSrc = this.map.getSource('mm-recorded'), matchSrc = this.map.getSource('mm-matched');
    if (fixSrc) fixSrc.setData(fcFix);
    if (matchSrc) matchSrc.setData(fcMatch);
    this.fit();
  }

  fit() {
    const m = this.map, d = this.detail; if (!m || !d) return;
    const coords = [];
    for (const f of d.fixes || []) coords.push([f[1], f[0]]);
    for (const p of d.pieces || []) for (const c of p.c || []) coords.push([c[1], c[0]]);
    if (!coords.length) return;
    let a = Infinity, b = Infinity, c = -Infinity, e = -Infinity;
    for (const [x, y] of coords) { a = Math.min(a, x); b = Math.min(b, y); c = Math.max(c, x); e = Math.max(e, y); }
    const w = this.el.clientWidth, h = this.el.clientHeight, pad = Math.max(20, Math.min(48, Math.floor(Math.min(w, h) / 6)));
    m.fitBounds([[a, b], [c, e]], { padding: { top: pad, left: pad, right: pad, bottom: pad + 20 }, maxZoom: 16,
      duration: matchMedia('(prefers-reduced-motion: reduce)').matches ? 0 : 350 });
  }

  resize() { if (this.map) this.map.resize(); }
  destroy() { try { this.observer && this.observer.disconnect(); this.map && this.map.remove(); } catch {} this.map = null; }
}
