/* Trace adapter: the extra map layers (steps 4-places, 5-heatmap, 8).
   Dawarich's own, unchanged: HeatmapLayer, PlacesLayer (dots + HTML name labels), RecentPointLayer (the live dot).
   Trace's code here: the data shapes fed to them, theme colours (MapLibre paint cannot read CSS variables),
   weight = minutes for the heatmap, dot size = visits for places, a pulse for the live dot (no ActionCable). */
import { HeatmapLayer } from 'maps_maplibre/layers/heatmap_layer';
import { PlacesLayer } from 'maps_maplibre/layers/places_layer';
import { RecentPointLayer } from 'maps_maplibre/layers/recent_point_layer';

const EMPTY = { type: 'FeatureCollection', features: [] };
const reduced = () => matchMedia('(prefers-reduced-motion: reduce)').matches;

/* '#rrggbb' / 'rgb(...)' -> 'rgba(r,g,b,a)' (anything else is returned as is) */
export function withAlpha(c, a) {
  c = (c || '').trim();
  let m = /^#([0-9a-f]{6})$/i.exec(c);
  if (m) { const n = parseInt(m[1], 16); return `rgba(${n >> 16},${(n >> 8) & 255},${n & 255},${a})`; }
  m = /^#([0-9a-f]{3})$/i.exec(c);
  if (m) { const [r, g, b] = m[1].split('').map(x => parseInt(x + x, 16)); return `rgba(${r},${g},${b},${a})`; }
  m = /^rgba?\(([^)]+)\)/.exec(c);
  if (m) { const p = m[1].split(/[ ,/]+/).filter(Boolean); return `rgba(${p[0]},${p[1]},${p[2]},${a})`; }
  return c;
}

export class ExtraLayers {
  /* opts.colors(): {seq:[5 colours], accent, home, place, street, casing, now}; opts.onPlaceClick(key) */
  constructor(map, opts) {
    this.map = map; this.opts = opts;
    this.heat = { on: false, fc: EMPTY }; this.places = { on: false, fc: EMPTY, sel: null };
    this.now = null; this.layers = null; this.handlers = []; this.raf = 0;
  }
  /* call on every style.load, after the day layers (the heatmap goes under the route lines, the rest on top) */
  mount() {
    const m = this.map, c = this.opts.colors();
    this.dispose();
    const L = this.layers = {
      heat: new HeatmapLayer(m, { visible: this.heat.on, opacity: .9 }),
      places: new PlacesLayer(m, { visible: this.places.on }),
      now: new RecentPointLayer(m, {}),
    };
    L.heat.add(this.heat.fc, ['trace-tiles-thin', 'trace-route-thin'].find(id => m.getLayer(id)) || null);   // under the route lines (tiles first)
    this.styleHeat(c);
    L.places.add(this.places.fc);
    this.stylePlaces(c);
    L.places.labels.setFilter(f => this.labelShown(f));
    L.now.add(this.now ? this.nowFC() : EMPTY);
    this.styleNow(c);
    const on = (ev, layer, fn) => { m.on(ev, layer, fn); this.handlers.push([ev, layer, fn]); };
    on('click', 'places', e => { const f = e.features && e.features[0]; if (f) { e._placeHit = true; this.opts.onPlaceClick(f.properties.key); } });
    on('mouseenter', 'places', () => { m.getCanvas().style.cursor = 'pointer'; });
    on('mouseleave', 'places', () => { m.getCanvas().style.cursor = ''; });
    const zf = () => L.places.labels.setFilter(f => this.labelShown(f));
    m.on('zoomend', zf); this.handlers.push(['zoomend', undefined, zf]);
    this.pulse();
  }
  dispose() {
    cancelAnimationFrame(this.raf);
    for (const [ev, l, fn] of this.handlers) { try { l === undefined ? this.map.off(ev, fn) : this.map.off(ev, l, fn); } catch {} }
    this.handlers = [];
    if (!this.layers) return;
    for (const l of Object.values(this.layers)) { try { l.remove(); } catch {} }
    this.layers = null;
  }

  /* ---- heatmap: cells [[lat, lon, minutes]] ---- */
  styleHeat(c) {
    const m = this.map; if (!m.getLayer('heatmap')) return;
    const s = c.seq;
    m.setPaintProperty('heatmap', 'heatmap-weight', ['get', 'w']);
    m.setPaintProperty('heatmap', 'heatmap-color', ['interpolate', ['linear'], ['heatmap-density'],
      0, withAlpha(s[0], 0), .1, withAlpha(s[0], .6), .3, withAlpha(s[1], .8), .55, withAlpha(s[2], .85), .8, withAlpha(s[3], .92), 1, withAlpha(s[4], 1)]);
    // /heat cells sit on a ~55 m grid (~37 px apart at z15 at mid latitudes, x2 per zoom step): the radius must be about twice
    // that spacing or z14+ shows a grid of separate dots and z16+ almost nothing; intensity drops as the kernels overlap more
    m.setPaintProperty('heatmap', 'heatmap-radius', ['interpolate', ['exponential', 2], ['zoom'], 8, 5, 11, 9, 12, 11, 13, 17, 14, 32, 15, 62, 16, 120, 17, 230, 20, 320]);
    m.setPaintProperty('heatmap', 'heatmap-intensity', ['interpolate', ['linear'], ['zoom'], 0, 1.5, 10, 2.5, 13, 2, 15, 1.2, 18, 1]);
  }
  static heatFC(heat) {
    const max = Math.max(1, (heat && heat.max) || 1), lm = Math.log1p(max);
    const cells = (heat && heat.cells) || [];
    return { type: 'FeatureCollection', features: cells.map(c => ({ type: 'Feature', geometry: { type: 'Point', coordinates: [c[1], c[0]] },
      properties: { m: c[2], w: Math.min(1, Math.max(.2, Math.log1p(c[2]) / lm)) } })) };
  }
  setHeat(heat) { this.heat.fc = ExtraLayers.heatFC(heat); if (this.layers) this.layers.heat.update(this.heat.fc); }
  showHeat(on) { this.heat.on = on; if (this.layers) this.layers.heat.toggle(on); }

  /* ---- places: [{name, type, visits, minutes, first, last, lat, lon}] ---- */
  static key(p) { return p.name + '|' + p.lat.toFixed(4) + '|' + p.lon.toFixed(4); }
  placesFC(list) {
    const c = this.opts.colors();
    return { type: 'FeatureCollection', features: list.filter(p => isFinite(p.lat) && isFinite(p.lon)).map(p => ({ type: 'Feature',
      geometry: { type: 'Point', coordinates: [p.lon, p.lat] },
      properties: { id: ExtraLayers.key(p), key: ExtraLayers.key(p), featureKind: 'center', name: p.name ? p.name.charAt(0).toUpperCase() + p.name.slice(1) : '',
        color: c[p.type] || c.place, visits: p.visits || 1, minutes: p.minutes || 0, type: p.type, sel: ExtraLayers.key(p) === this.places.sel } })) };
  }
  stylePlaces(c) {
    const m = this.map; if (!m.getLayer('places')) return;
    m.setPaintProperty('places', 'circle-radius', ['min', 18, ['+', 4.5, ['*', 1.7, ['^', ['get', 'visits'], .5]]]]);
    m.setPaintProperty('places', 'circle-stroke-color', ['case', ['==', ['get', 'sel'], true], c.accent, c.casing]);
    m.setPaintProperty('places', 'circle-stroke-width', ['case', ['==', ['get', 'sel'], true], 4, 2]);
    m.setPaintProperty('places', 'circle-opacity', .9);
  }
  /* names: every place has one. Which are shown is the declutter's job (trace.js: the selected place first, then the
     most time spent there): it shows a name wherever there is room and hides only one that would cover another or run
     off the map. (A visit-count
     threshold per zoom, 10+ visits below z14.5, left 37 of 38 dots in town unnamed with room to spare.) */
  labelShown(f) {
    return true;
  }
  setPlaces(list, sel = this.places.sel) {
    this.places.sel = sel; this.places.list = list; this.places.fc = this.placesFC(list);
    if (this.layers) this.layers.places.update(this.places.fc);
  }
  setSelectedPlace(key) { this.setPlaces(this.places.list || [], key); }
  showPlaces(on) { this.places.on = on; if (this.layers) { this.layers.places.toggle(on); } }

  /* ---- live dot ---- */
  nowFC() { return { type: 'FeatureCollection', features: [{ type: 'Feature', geometry: { type: 'Point', coordinates: [this.now.lon, this.now.lat] }, properties: { timestamp: this.now.t || 0 } }] }; }
  styleNow(c) {
    const m = this.map;
    for (const id of ['recent-point-pulse', 'recent-point']) if (m.getLayer(id)) m.setPaintProperty(id, 'circle-color', c.now);
    if (m.getLayer('recent-point')) { m.setPaintProperty('recent-point', 'circle-stroke-color', c.casing); m.setPaintProperty('recent-point', 'circle-stroke-width', 3);
      m.setPaintProperty('recent-point', 'circle-radius', 7); }
    if (m.getLayer('recent-point-pulse')) m.setPaintProperty('recent-point-pulse', 'circle-radius', 14);
  }
  /* now: {lon, lat, t (unix s)} or null */
  setNow(now) {
    this.now = now;
    if (!this.layers) return;
    if (now) this.layers.now.updateRecentPoint(now.lon, now.lat, { timestamp: now.t || 0 }); else this.layers.now.clear();
    this.pulse();
  }
  pulse() {
    cancelAnimationFrame(this.raf);
    const m = this.map;
    if (!this.now || reduced() || !m.getLayer('recent-point-pulse')) return;
    const t0 = performance.now();
    const step = t => {
      if (!this.now || !m.getLayer('recent-point-pulse')) return;
      if (!document.hidden) {
        const k = ((t - t0) % 2000) / 2000;
        m.setPaintProperty('recent-point-pulse', 'circle-radius', 8 + k * 20);
        m.setPaintProperty('recent-point-pulse', 'circle-opacity', .45 * (1 - k));
      }
      this.raf = requestAnimationFrame(step);
    };
    this.raf = requestAnimationFrame(step);
  }
}
