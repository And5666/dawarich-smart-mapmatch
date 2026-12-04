/* Trace adapter: the map's extra layer tiles: Notes, Hexagons, Fog of war, Scratch map.
   Dawarich's own, unchanged: FogLayer + FogHexagonSource (canvas fog with res-9 H3 holes), NotesLayer (dots),
   utils/h3_resolution (zoom -> H3 resolution). h3-js 4.4.0 (Apache-2.0) is Dawarich's vendored copy.
   Trace's code here, styled like Dawarich's:
   - Hexagons: Dawarich bins every point of the range into H3 cells in the browser; Trace bins its heat cells (minutes seen
     per ~50 m cell, /api/heat) the same way, so a cell's number is minutes recorded there, not raw fix counts.
   - Fog of war: fed from /api/heat/explored (cells with fixes + cells along every drawn route line, all time), so
     sparse rides clear a continuous path.
   - Scratch map: Dawarich reads country outlines from its countries pmtiles; Trace's server sends the visited countries'
     Natural Earth outlines with the list (/api/insights/countries), all time. */
import { Popup } from 'maplibre-gl';
import * as h3 from 'h3-js';
import { FogLayer } from 'maps_maplibre/layers/fog_layer';
import { NotesLayer } from 'maps_maplibre/layers/notes_layer';
import { resolutionForZoom } from 'maps_maplibre/utils/h3_resolution';
import { TZ } from './trace_client.js';

const EMPTY = { type: 'FeatureCollection', features: [] };
const FOG_RES = 9;
const esc = s => String(s == null ? '' : s).replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
const when = t => new Date(t).toLocaleString('en-GB', { timeZone: TZ, weekday: 'short', day: 'numeric', month: 'short', year: 'numeric', hour: '2-digit', minute: '2-digit' });
const day = d => new Date(d + 'T12:00:00Z').toLocaleDateString('en-GB', { day: 'numeric', month: 'short', year: 'numeric' });
export function minutesText(m) {
  if (m < 60) return m + ' min';
  const h = Math.floor(m / 60), r = m % 60;
  if (h < 48) return h + ' h' + (r ? ' ' + r + ' min' : '');
  return Math.round(h / 24) + ' days';
}

/* heat cells [[lat, lon, minutes]] -> Map(h3 cell -> minutes) at one resolution */
export function binCells(cells, res) {
  const out = new Map();
  for (const c of cells || []) {
    let id; try { id = h3.latLngToCell(c[0], c[1], res); } catch { continue; }
    out.set(id, (out.get(id) || 0) + c[2]);
  }
  return out;
}
export function hexFC(bins) {
  const features = [];
  for (const [id, m] of bins) {
    const ring = h3.cellToBoundary(id, true);
    features.push({ type: 'Feature', geometry: { type: 'Polygon', coordinates: [ring] }, properties: { h: id, minutes: m, log_count: Math.log10(Math.max(1, m)) } });
  }
  return { type: 'FeatureCollection', features };
}
export class MoreLayers {
  /* opts.beforeLines(): id of the first route-line layer (fills go under it) */
  constructor(map, opts = {}) {
    this.map = map; this.opts = opts;
    this.on = { notes: false, hex: false, fog: false, scratch: false };
    this.data = { notes: [], heat: null, fog: null, scratch: null };
    this.res = null; this.handlers = []; this.popup = null; this.fog = null; this.notes = null;
  }
  mount() {
    const m = this.map;
    this.dispose();
    const before = this.opts.beforeLines ? this.opts.beforeLines() : undefined;
    // scratch map (under everything else)
    m.addSource('trace-scratch', { type: 'geojson', data: this.data.scratch ? this.data.scratch.shapes : EMPTY });
    m.addLayer({ id: 'scratch', type: 'fill', source: 'trace-scratch', layout: { visibility: this.on.scratch ? 'visible' : 'none' },
      paint: { 'fill-color': '#fbbf24', 'fill-opacity': 0.3 } }, before);
    m.addLayer({ id: 'scratch-outline', type: 'line', source: 'trace-scratch', layout: { visibility: this.on.scratch ? 'visible' : 'none' },
      paint: { 'line-color': '#f59e0b', 'line-width': 1, 'line-opacity': 0.6 } }, before);
    // hexagons (Dawarich's paint)
    m.addSource('trace-hex', { type: 'geojson', data: EMPTY, promoteId: 'h' });
    m.addLayer({ id: 'hexagons', type: 'fill', source: 'trace-hex', layout: { visibility: this.on.hex ? 'visible' : 'none' },
      paint: { 'fill-color': ['interpolate', ['linear'], ['get', 'log_count'], 0, '#1E3A8A', 1, '#3B82F6', 2, '#06B6D4', 3, '#0D9488', 4, '#F59E0B'], 'fill-opacity': 0.6 } }, before);
    m.addLayer({ id: 'hexagons-outline', type: 'line', source: 'trace-hex', layout: { visibility: this.on.hex ? 'visible' : 'none' },
      paint: { 'line-color': ['case', ['boolean', ['feature-state', 'hover'], false], 'rgba(255,255,255,0.95)', 'rgba(255,255,255,0.35)'],
        'line-width': ['case', ['boolean', ['feature-state', 'hover'], false], 2, 1] } }, before);
    this.res = null; this.drawHex();
    // notes (Dawarich's layer, on top)
    this.notes = new NotesLayer(m, { visible: this.on.notes });
    this.notes.add(this.notesFC());
    // fog (Dawarich's canvas layer, all time)
    this.fog = new FogLayer(m, { visible: false, api: { fetchFogHexagons: () => this.fogData() },
      dateRange: () => ({ startAt: 'all', endAt: 'all' }), statusMessages: { error: 'Fog of war is not available right now.' } });
    this.fog.add();
    if (this.on.fog) this.fog.show();

    const on = (ev, layer, fn) => { layer ? m.on(ev, layer, fn) : m.on(ev, fn); this.handlers.push([ev, layer, fn]); };
    on('zoomend', null, () => this.drawHex());
    let hover = null;
    on('mousemove', 'hexagons', e => {
      const f = e.features && e.features[0]; if (!f) return;
      if (hover !== null && hover !== f.id) m.setFeatureState({ source: 'trace-hex', id: hover }, { hover: false });
      hover = f.id; m.setFeatureState({ source: 'trace-hex', id: hover }, { hover: true }); m.getCanvas().style.cursor = 'pointer';
    });
    on('mouseleave', 'hexagons', () => { if (hover !== null) m.setFeatureState({ source: 'trace-hex', id: hover }, { hover: false }); hover = null; m.getCanvas().style.cursor = ''; });
    on('click', 'hexagons', e => {
      const f = e.features && e.features[0]; if (!f || e._placeHit || e._routeHit || e._visitHit) return; e._placeHit = true;
      this.pop(e.lngLat, `<div class="ml-pop"><strong>${esc(minutesText(f.properties.minutes))}</strong> recorded in this hexagon${esc(this.periodText())}</div>`);
    });
    on('click', 'scratch', e => {
      const f = e.features && e.features[0]; if (!f || e._placeHit || e._routeHit || e._visitHit) return;
      const c = ((this.data.scratch && this.data.scratch.countries) || []).find(x => x.code === f.properties.code); if (!c) return;
      e._placeHit = true;
      this.pop(e.lngLat, `<div class="ml-pop"><strong>${esc(c.name)}</strong><br>${c.days} day${c.days === 1 ? '' : 's'} · ${esc(day(c.first))}${c.last !== c.first ? ' to ' + esc(day(c.last)) : ''}</div>`);
    });
    on('click', 'notes', e => {
      const f = e.features && e.features[0]; if (!f) return; e._placeHit = true;
      const n = this.data.notes.find(x => String(x.id) === String(f.properties.id)); if (!n) return;
      this.notes.select(n.id);
      this.pop([n.lon, n.lat], `<div class="ml-pop"><strong>${esc(n.title || 'Note')}</strong><div class="ml-pop__when">${esc(when(n.noted_at))}</div>` +
        (n.body ? `<p class="ml-pop__body">${esc(n.body)}</p>` : '') + `<a class="ml-pop__link" href="notes/">All notes</a></div>`);
    });
    for (const l of ['notes', 'scratch']) {
      on('mouseenter', l, () => { m.getCanvas().style.cursor = 'pointer'; });
      on('mouseleave', l, () => { m.getCanvas().style.cursor = ''; });
    }
  }
  dispose() {
    const m = this.map;
    for (const [ev, l, fn] of this.handlers) { try { l ? m.off(ev, l, fn) : m.off(ev, fn); } catch {} }
    this.handlers = [];
    if (this.popup) { this.popup.remove(); this.popup = null; }
    if (this.fog) { try { this.fog.remove(); } catch {} this.fog = null; }
    if (this.notes) { try { this.notes.remove(); } catch {} this.notes = null; }
    for (const id of ['hexagons-outline', 'hexagons', 'scratch-outline', 'scratch']) if (m.getLayer(id)) m.removeLayer(id);
    for (const id of ['trace-hex', 'trace-scratch']) if (m.getSource(id)) m.removeSource(id);
  }
  pop(at, html) {
    if (this.popup) this.popup.remove();
    this.popup = new Popup({ closeButton: true, closeOnClick: true, offset: 12, maxWidth: '280px', className: 'trace-popup' }).setLngLat(at).setHTML(html).addTo(this.map);
  }
  periodText() { return this.opts.periodText ? this.opts.periodText() : ''; }
  vis(ids, on) { for (const id of ids) if (this.map.getLayer(id)) this.map.setLayoutProperty(id, 'visibility', on ? 'visible' : 'none'); }

  /* ---- visibility ---- */
  show(name, on) {
    this.on[name] = on;
    if (name === 'scratch') this.vis(['scratch', 'scratch-outline'], on);
    else if (name === 'hex') { this.vis(['hexagons', 'hexagons-outline'], on); if (on) this.drawHex(); }
    else if (name === 'notes') { if (this.notes) this.notes.toggle(on); }
    else if (name === 'fog') { if (this.fog) { if (on) { this.fog._hexFetchKey = null; this.fog.show(); } else this.fog.hide(); } }
    if (!on && this.popup) { this.popup.remove(); this.popup = null; }
  }

  /* ---- data ---- */
  setScratch(x) { this.data.scratch = x; const s = this.map.getSource('trace-scratch'); if (s) s.setData(x ? x.shapes : EMPTY); }
  setHexCells(heat) { this.data.heat = heat; this.res = null; this.drawHex(); }
  drawHex() {
    const s = this.map.getSource('trace-hex'); if (!s || !this.on.hex) return;
    const res = resolutionForZoom(this.map.getZoom());
    if (res === this.res) return;
    this.res = res;
    s.setData(this.data.heat ? hexFC(binCells(this.data.heat.cells, res)) : EMPTY);
  }
  setFogCells(heat) {
    this.data.fog = heat;
    if (this.fog && this.on.fog) { this.fog._hexFetchKey = null; this.fog.reloadHexagons(); }
  }
  async fogData() {
    const ids = this.data.fog ? [...binCells(this.data.fog.cells, FOG_RES).keys()] : [];
    return { h3_indexes: ids, metadata: { snapshot_id: this.data.fog ? 'trace' : null, status: 'ready' } };
  }
  notesFC() {
    return { type: 'FeatureCollection', features: this.data.notes.filter(n => n.lat != null && n.lon != null).map(n => ({ type: 'Feature', id: n.id,
      geometry: { type: 'Point', coordinates: [n.lon, n.lat] }, properties: { id: n.id, noted_at: n.noted_at } })) };
  }
  setNotes(list) { this.data.notes = list || []; if (this.notes) this.notes.update(this.notesFC()); }
}
