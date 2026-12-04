/* Trace adapter: map layers for a day or a range of days.
   Vendored from Dawarich, unchanged: VisitsLayer (stays + HTML name labels + halo), TracksLayer (the selected
   journey's white border + flowing dashes, and coloured segments per mode), ReplayMarkerLayer, pointsToGeoJSON.
   Written for Trace on Dawarich's BaseLayer, styled like Dawarich's TracksMvtLayer (one 3 px line, track colour
   #6366F1, opacity 1, round joins and caps, optional speed colouring with Dawarich's scale), but from GeoJSON:
   - TraceRouteLayer: the journeys. Straight / filled pieces (Dawarich has no dashes) are a lighter, thinner version
     of the same line. Everything sits under the basemap's first symbol layer, so street names, place labels and POI
     icons stay on top and readable.
   - TracePointsLayer: raw GPS fixes (Dawarich's point style, smaller at low zoom; see README).
   Line style (colour by single / mode / speed, width, raw points) comes from the page's settings. */
import { BaseLayer } from 'maps_maplibre/layers/base_layer';
import { TracksLayer } from 'maps_maplibre/layers/tracks_layer';
import { VisitsLayer } from 'maps_maplibre/layers/visits_layer';
import { ReplayMarkerLayer } from 'maps_maplibre/layers/replay_marker_layer';
import { pointsToGeoJSON } from 'maps_maplibre/utils/geojson_transformers';
import { TO_DW_MODE, DW_EMOJI } from './trace_client.js';
import { routeFeatures, speedColorExpression, DAWARICH_SPEED_SCALE } from './line_prep.js';

const EMPTY = { type: 'FeatureCollection', features: [] };
const reduced = () => matchMedia('(prefers-reduced-motion: reduce)').matches;
export const DAWARICH_TRACK_COLOR = '#6366F1';
export const DEFAULT_LINE_STYLE = { color: 'single', trackColor: DAWARICH_TRACK_COLOR, width: 3, speedScale: DAWARICH_SPEED_SCALE };

/* the basemap's first label/icon layer: everything Trace draws goes under it */
export function firstSymbolId(map) {
  const l = (map.getStyle().layers || []).find(x => x.type === 'symbol');
  return l ? l.id : undefined;
}

/* Raw GPS: the cleaned L1 points as Dawarich draws its points (#3b82f6, white ring) and a hairline through them. */
class TracePointsLayer extends BaseLayer {
  constructor(map, options = {}) { super(map, { id: 'trace-raw', visible: false, ...options }); this.stroke = options.stroke; this.scale = options.scale || 1; }
  radius() { const k = this.scale; return ['interpolate', ['linear'], ['zoom'], 11, 1.5 * k, 15, 3 * k, 18, 6 * k]; }
  setScale(k) { this.scale = k || 1; if (this.map.getLayer('trace-raw-points')) this.map.setPaintProperty('trace-raw-points', 'circle-radius', this.radius()); }
  getSourceConfig() { return { type: 'geojson', data: this.data || EMPTY }; }
  getLayerConfigs() {
    return [
      { id: 'trace-raw-line', type: 'line', source: this.sourceId, filter: ['==', ['geometry-type'], 'MultiLineString'], layout: { 'line-join': 'round', 'line-cap': 'round' },
        paint: { 'line-color': '#3b82f6', 'line-width': 1, 'line-opacity': .5 } },
      { id: 'trace-raw-points', type: 'circle', source: this.sourceId, filter: ['==', ['geometry-type'], 'Point'],
        paint: { 'circle-color': '#3b82f6', 'circle-radius': this.radius(),
          'circle-stroke-width': ['interpolate', ['linear'], ['zoom'], 11, .5, 16, 1.5, 18, 2], 'circle-stroke-color': this.stroke || '#ffffff' } },
    ];
  }
}

/* The journeys, in Dawarich's track style. */
class TraceRouteLayer extends BaseLayer {
  constructor(map, options = {}) { super(map, { id: 'trace-route', ...options }); this.style = options.style; this.modeColors = options.modeColors; this.dim = null; }
  getSourceConfig() { return { type: 'geojson', data: this.data || EMPTY }; }
  color() {
    const s = this.style, c = this.modeColors;
    if (s.color === 'speed') return speedColorExpression(s.speedScale);
    if (s.color === 'mode') return ['match', ['get', 'mode'], 'walk', c.walk, 'cycle', c.cycle, 'drive', c.drive, 'train', c.train, 'flight', c.flight, c.raw];
    return s.trackColor || DAWARICH_TRACK_COLOR;
  }
  /* a day opened inside a range dims the other days (Dawarich: "the map dims the rest") */
  opacity(on, off) {
    const k = Math.min(1, Math.max(.1, +this.style.opacity || 1)); on *= k; off *= k;   // route opacity setting (Dawarich routeOpacity)
    const s = this.dim; if (!s) return on;
    return ['case', ['all', ['<=', ['get', 't0'], s.t1], ['>=', ['get', 't1'], s.t0]], on, off];
  }
  /* Layers > Flights off: the flight arcs are left out of the route layers */
  filters() {
    const noFlight = ['!=', ['get', 'mode'], 'flight'], f = this.style.flights === false;
    return { thin: f ? ['all', ['==', ['get', 'thin'], true], noFlight] : ['==', ['get', 'thin'], true],
             main: f ? ['all', ['!=', ['get', 'thin'], true], noFlight] : ['!=', ['get', 'thin'], true], hit: f ? noFlight : null };
  }
  /* guessed pieces (filled / straight): like every other line unless Settings > Routes > "Mark guessed routes" is on */
  thinWidth(w) { return this.style.markGuessed ? Math.max(1, w * .5) : w; }
  thinOpacity() { return this.style.markGuessed ? this.opacity(.5, .08) : this.opacity(1, .16); }
  getLayerConfigs() {
    const w = this.style.width || 3, src = this.sourceId, round = { 'line-join': 'round', 'line-cap': 'round' }, F = this.filters();
    return [
      { id: 'trace-route-thin', type: 'line', source: src, filter: F.thin, layout: round,
        paint: { 'line-color': this.color(), 'line-width': this.thinWidth(w), 'line-opacity': this.thinOpacity() } },
      { id: 'trace-route', type: 'line', source: src, filter: F.main, layout: round,
        paint: { 'line-color': this.color(), 'line-width': w, 'line-opacity': this.opacity(1, .16) } },
      // click target: invisible, wider than the line so a 3 px track is easy to hit (opacity 0 adds no ink where lines overlap)
      { id: 'trace-route-hit', type: 'line', source: src, ...(F.hit ? { filter: F.hit } : {}), layout: round, paint: { 'line-color': '#000000', 'line-width': 16, 'line-opacity': 0 } },
    ];
  }
  restyle() {
    const m = this.map; if (!m.getLayer('trace-route')) return;
    const w = this.style.width || 3;
    for (const id of ['trace-route', 'trace-route-thin']) m.setPaintProperty(id, 'line-color', this.color());
    m.setPaintProperty('trace-route', 'line-width', w);
    m.setPaintProperty('trace-route-thin', 'line-width', this.thinWidth(w));
    m.setPaintProperty('trace-route', 'line-opacity', this.opacity(1, .16));
    m.setPaintProperty('trace-route-thin', 'line-opacity', this.thinOpacity());
    const F = this.filters(); m.setFilter('trace-route-thin', F.thin); m.setFilter('trace-route', F.main); m.setFilter('trace-route-hit', F.hit);
  }
}

/* Week / Month / Custom / All time: the same track style drawn from Trace's route vector tiles
   (/api/tiles/{z}/{x}/{y}.pbf, layer `routes`, simplified per zoom on the server). Feature properties:
   match_id, mode, kind (matched|recorded|filled|straight|raw|join), t0, t1 (epoch seconds), km.
   Tiles carry no per-fix times, so speed colouring falls back to colour by mode here. */
// Guessed pieces (filled / straight) are drawn exactly like recorded ones (the thin faded links piled up into a web on
// long views). The '-thin' layers stay (same paint) so their filters, the heat layer's anchor and restyle() keep working.
const TILE_THIN = ['in', ['get', 'kind'], ['literal', ['filled', 'straight']]];
class TraceTileRouteLayer extends BaseLayer {
  constructor(map, options = {}) { super(map, { id: 'trace-tiles', ...options }); this.style = options.style; this.modeColors = options.modeColors; this.url = options.url; this.dim = null; }
  getSourceConfig() { return { type: 'vector', tiles: [this.url], minzoom: 0, maxzoom: 16 }; }
  color() {
    const s = this.style, c = this.modeColors;
    if (s.color === 'mode' || s.color === 'speed') return ['match', ['get', 'mode'], 'walk', c.walk, 'cycle', c.cycle, 'drive', c.drive, 'train', c.train, 'flight', c.flight, c.raw];
    return s.trackColor || DAWARICH_TRACK_COLOR;
  }
  opacity(on, off) {
    const k = Math.min(1, Math.max(.1, +this.style.opacity || 1)); on *= k; off *= k;
    const s = this.dim; if (!s) return on;
    return ['case', ['all', ['<=', ['get', 't0'], s.t1 / 1000], ['>=', ['get', 't1'], s.t0 / 1000]], on, off];
  }
  filters() {
    const noFlight = ['!=', ['get', 'mode'], 'flight'], f = this.style.flights === false;
    return { thin: f ? ['all', TILE_THIN, noFlight] : TILE_THIN, main: f ? ['all', ['!', TILE_THIN], noFlight] : ['!', TILE_THIN], hit: f ? noFlight : null };
  }
  /* guessed pieces (filled / straight): like every other line unless Settings > Routes > "Mark guessed routes" is on */
  thinWidth(w) { return this.style.markGuessed ? Math.max(1, w * .5) : w; }
  thinOpacity() { return this.style.markGuessed ? this.opacity(.5, .08) : this.opacity(1, .16); }
  getLayerConfigs() {
    const w = this.style.width || 3, src = this.sourceId, round = { 'line-join': 'round', 'line-cap': 'round' }, F = this.filters(), sl = { 'source-layer': 'routes' };
    return [
      { id: 'trace-tiles-thin', type: 'line', source: src, ...sl, filter: F.thin, layout: round,
        paint: { 'line-color': this.color(), 'line-width': this.thinWidth(w), 'line-opacity': this.thinOpacity() } },
      { id: 'trace-tiles', type: 'line', source: src, ...sl, filter: F.main, layout: round,
        paint: { 'line-color': this.color(), 'line-width': w, 'line-opacity': this.opacity(1, .16) } },
      { id: 'trace-tiles-hit', type: 'line', source: src, ...sl, ...(F.hit ? { filter: F.hit } : {}), layout: round, paint: { 'line-color': '#000000', 'line-width': 16, 'line-opacity': 0 } },
    ];
  }
  /* a new range: swap the tile URL in place (keeps the layers and their place under the labels) */
  setUrl(url) {
    if (url === this.url) return;
    this.url = url;
    const src = this.map.getSource(this.sourceId);
    if (src && typeof src.setTiles === 'function') src.setTiles([url]);
    else if (src) { const above = (this.map.getStyle().layers || []).map(l => l.id), i = above.indexOf('trace-tiles-hit'); const before = i >= 0 ? above[i + 1] : undefined; this.remove(); this.add(null, before); }
  }
  restyle() {
    const m = this.map; if (!m.getLayer('trace-tiles')) return;
    const w = this.style.width || 3;
    for (const id of ['trace-tiles', 'trace-tiles-thin']) m.setPaintProperty(id, 'line-color', this.color());
    m.setPaintProperty('trace-tiles', 'line-width', w);
    m.setPaintProperty('trace-tiles-thin', 'line-width', this.thinWidth(w));
    m.setPaintProperty('trace-tiles', 'line-opacity', this.opacity(1, .16));
    m.setPaintProperty('trace-tiles-thin', 'line-opacity', this.thinOpacity());
    const F = this.filters(); m.setFilter('trace-tiles-thin', F.thin); m.setFilter('trace-tiles', F.main); m.setFilter('trace-tiles-hit', F.hit);
  }
}

/* Dawarich's focused-track overlay. Same layer; the dashes stand still for people who ask for reduced motion. */
class TraceSelectionLayer extends TracksLayer {
  _startFlowAnimation() {
    if (!reduced()) return super._startFlowAnimation();
    if (this.map.getLayer(this.flowLayerId)) this.map.setPaintProperty(this.flowLayerId, 'line-gradient', this._buildFlowGradient(0, { baseColor: this.segmentsActive ? 'rgba(255,255,255,0)' : undefined }));
  }
}

export class DayLayers {
  /* opts.colors(): literal colours resolved from the page theme {walk, cycle, drive, train, flight, raw, casing, accent, now}
     opts.style(): {color: single|mode|speed, trackColor, width, speedScale}
     opts.onRouteClick({t0,t1}), opts.onVisitClick(groupId) */
  constructor(map, opts) {
    this.map = map; this.opts = opts;
    this.journeys = []; this.data = { route: EMPTY, raw: EMPTY, visits: EMPTY };
    this.rawOn = false; this.routesOn = true; this.visitsOn = true; this.dim = null; this.selTrack = null; this.selVisit = null;
    this.layers = null; this.handlers = []; this.tileUrl = null; this.tilesHidden = false;
  }
  style() { return { ...DEFAULT_LINE_STYLE, ...(this.opts.style ? this.opts.style() : {}) }; }
  /* move the given layers (in order) under the basemap's labels */
  sink(ids) {
    const m = this.map, before = firstSymbolId(m);
    if (!before) return;
    for (const id of ids) if (m.getLayer(id)) m.moveLayer(id, before);
  }
  /* call on every style.load (first load and after a theme change rebuilt the style) */
  mount() {
    const m = this.map, col = this.opts.colors(), before = firstSymbolId(m);
    this.dispose();
    const L = this.layers = {
      route: new TraceRouteLayer(m, { style: this.style(), modeColors: col, visible: this.routesOn }),
      raw: new TracePointsLayer(m, { stroke: col.casing, visible: this.rawOn, scale: this.style().pointScale }),
      visits: new VisitsLayer(m, { visible: this.visitsOn }),
      selection: new TraceSelectionLayer(m),
      replay: new ReplayMarkerLayer(m),
    };
    this.data.route = this.routeData(L.route.style);
    L.route.dim = this.dim; L.route.add(this.data.route, before);
    if (this.tileUrl) this.addTiles();
    L.raw.add(this.data.raw, before);
    L.selection.add();
    // Dawarich's selection border is solid white at .9: right on a light map, a glaring band on a dark one (softened there)
    if (col.selBorder && m.getLayer(L.selection.selectionBorderLayerId)) {
      m.setPaintProperty(L.selection.selectionBorderLayerId, 'line-color', col.selBorder.color);
      m.setPaintProperty(L.selection.selectionBorderLayerId, 'line-opacity', col.selBorder.opacity);
      m.setPaintProperty(L.selection.selectionBorderLayerId, 'line-width', col.selBorder.width);
    }
    this.sink([L.selection.selectionBorderLayerId, L.selection.flowLayerId]);
    L.visits.add(this.data.visits);
    if (m.getLayer('visits')) m.setPaintProperty('visits', 'circle-radius', 8);
    L.replay.add();
    for (const id of ['replay-marker-pulse', 'replay-marker']) if (m.getLayer(id)) m.setPaintProperty(id, 'circle-color', col.now || col.accent);
    if (m.getLayer('replay-marker')) m.setPaintProperty('replay-marker', 'circle-radius', ['interpolate', ['linear'], ['zoom'], 0, 5, 20, 11]);
    if (m.getLayer('replay-marker-pulse')) m.setPaintProperty('replay-marker-pulse', 'circle-radius', ['interpolate', ['linear'], ['zoom'], 0, 9, 20, 24]);
    this.selVisit != null && L.visits.setSelectedVisit(this.selVisit);
    if (m.getLayer('visits-halo')) m.setPaintProperty('visits-halo', 'circle-stroke-color', col.now || col.accent);
    this.bind();
    if (this.selTrack) this.setSelection(this.selTrack, { flow: this.selFlow !== false });
    this.opts.onMount && this.opts.onMount(L);
  }
  /* the range's lines come from the vector tiles; the GeoJSON layer then only holds an opened day's journeys for the
     selection highlight (not drawn, so nothing is doubled) */
  routeData(st) { return this.tileUrl ? { type: 'FeatureCollection', features: [] } : routeFeatures(this.journeys, { speed: st.color === 'speed' }); }
  addTiles() {
    const m = this.map, L = this.layers;
    L.tiles = new TraceTileRouteLayer(m, { style: this.style(), modeColors: this.opts.colors(), url: this.tileUrl, visible: this.routesOn && !this.tilesHidden });
    L.tiles.dim = this.dim;
    L.tiles.add(null, m.getLayer('trace-route-thin') ? 'trace-route-thin' : firstSymbolId(m));   // under the GeoJSON lines and the labels
    if (m.getLayer('heatmap')) m.moveLayer('heatmap', 'trace-tiles-thin');   // the heatmap stays under every route line
  }
  /* url: tile URL template for a range (null = day view, no tiles); hidden: the Places view hides the lines */
  setTiles(url, { hidden = false } = {}) {
    const was = this.tileUrl; this.tileUrl = url; this.tilesHidden = hidden;
    const L = this.layers; if (!L) return;
    if (!url) { if (L.tiles) { L.tiles.remove(); delete L.tiles; } }
    else if (L.tiles) { L.tiles.setUrl(url); L.tiles.toggle(this.routesOn && !hidden); }
    else this.addTiles();
    if (!!was !== !!url) { this.data.route = this.routeData(L.route.style); L.route.update(this.data.route); }
  }
  bind() {
    const m = this.map;
    const on = (ev, layer, fn) => { m.on(ev, layer, fn); this.handlers.push([ev, layer, fn]); };
    // a tap on something drawn over the lines (a marker, a popup, a note) is that thing's tap, never a route's (tapping a
    // marker opened the route underneath and moved the day)
    const over = e => { const t = e.originalEvent && e.originalEvent.target;
      return !!(t && t.closest && t.closest('.maplibregl-marker, .maplibregl-popup')) || (!!m.getLayer('notes') && m.queryRenderedFeatures(e.point, { layers: ['notes'] }).length > 0); };
    on('click', 'trace-route-hit', e => { if (e._visitHit || e._placeHit || over(e)) return; const f = e.features && e.features[0]; if (f) { e._routeHit = true; this.opts.onRouteClick({ t0: +f.properties.t0, t1: +f.properties.t1 }); } });
    on('click', 'trace-tiles-hit', e => { if (e._visitHit || e._placeHit || e._routeHit || over(e)) return; const f = e.features && e.features[0]; if (f) { e._routeHit = true; this.opts.onRouteClick({ t0: +f.properties.t0 * 1000, t1: +f.properties.t1 * 1000, tile: true }); } });
    on('click', 'visits', e => { const f = e.features && e.features[0]; if (f) { e._visitHit = true; this.opts.onVisitClick(f.properties.id); } });
    for (const l of ['trace-route-hit', 'trace-tiles-hit', 'visits']) {
      on('mouseenter', l, () => { m.getCanvas().style.cursor = 'pointer'; });
      on('mouseleave', l, () => { m.getCanvas().style.cursor = ''; });
    }
  }
  dispose() {
    for (const [ev, l, fn] of this.handlers) { try { this.map.off(ev, l, fn); } catch {} }
    this.handlers = [];
    if (!this.layers) return;
    for (const l of Object.values(this.layers)) { try { l.remove(); } catch {} }
    this.layers = null;
  }
  /* journeys: TraceClient's neutral form; raw: points FeatureCollection; visits: Dawarich visit features */
  setData({ journeys, raw, visits }) {
    if (journeys) this.journeys = journeys;
    this.data.raw = raw || EMPTY; this.data.visits = visits || EMPTY;
    const L = this.layers; if (!L) return;
    this.data.route = this.routeData(L.route.style);
    L.route.update(this.data.route); L.raw.update(this.data.raw); L.visits.update(this.data.visits);
    if (this.selTrack) this.setSelection(this.selTrack, { flow: this.selFlow !== false });
  }
  /* line settings changed: rebuild the features only when speed colouring flips (it splits lines into speed runs) */
  restyle() {
    const L = this.layers; if (!L) return;
    const st = this.style(), wasSpeed = L.route.style.color === 'speed';
    L.route.style = st; L.route.modeColors = this.opts.colors();
    if (wasSpeed !== (st.color === 'speed')) { this.data.route = this.routeData(st); L.route.update(this.data.route); }
    L.route.restyle();
    if (L.tiles) { L.tiles.style = st; L.tiles.modeColors = L.route.modeColors; L.tiles.restyle(); } L.raw.setScale(st.pointScale);
    if (this.selTrack) this.setSelection(this.selTrack, { flow: this.selFlow !== false });
  }
  setRaw(on) { this.rawOn = on; if (this.layers) this.layers.raw.toggle(on); }
  setRoutes(on) { this.routesOn = on; if (this.layers) { this.layers.route.toggle(on); if (this.layers.tiles) this.layers.tiles.toggle(on && !this.tilesHidden); } if (!on && this.layers) this.layers.selection.setSelectedTrack(null); else if (on && this.selTrack) this.setSelection(this.selTrack, { flow: this.selFlow !== false }); }
  setVisits(on) { this.visitsOn = on; if (this.layers) this.layers.visits.toggle(on); }
  setSelectedVisit(id) { this.selVisit = id; if (this.layers) this.layers.visits.setSelectedVisit(id); }
  /* sel: null | {t0, t1} (ms). flow: Dawarich's selection highlight along the journey (border + flowing dashes);
     without flow (a day opened in a range) the other lines are dimmed instead. */
  setSelection(sel, { flow = true, dimOthers = !flow } = {}) {
    this.selTrack = sel; this.selFlow = flow; this.dim = sel && dimOthers ? sel : null;
    const L = this.layers; if (!L) return;
    L.route.dim = this.dim; L.route.restyle();
    if (L.tiles) { L.tiles.dim = this.dim; L.tiles.restyle(); }
    if (!sel || !flow || !this.routesOn) { L.selection.setSelectedTrack(null); return; }
    const st = this.style(), colors = this.opts.colors();
    const pieces = [];
    for (const j of this.journeys) for (const p of j.pieces) if (p.t0 <= sel.t1 && p.t1 >= sel.t0 && p.kind !== 'straight' && p.coords.length > 1) pieces.push(p);
    pieces.sort((a, b) => a.t0 - b.t0);
    if (!pieces.length) { L.selection.setSelectedTrack(null); return; }
    const coordinates = pieces.flatMap(p => p.coords);
    const colorOf = mode => st.color === 'mode' ? (colors[mode] || colors.raw) : (st.trackColor || DAWARICH_TRACK_COLOR);
    const track = { type: 'Feature', geometry: { type: 'LineString', coordinates }, properties: { color: colorOf(pieces[0].mode) } };
    L.selection.setSelectedTrack(track);
    if (st.color === 'mode' && new Set(pieces.map(p => p.mode)).size > 1) {
      L.selection.showSegments(track, pieces.map(p => ({ mode: TO_DW_MODE[p.mode] || 'unknown', color: colorOf(p.mode),
        emoji: DW_EMOJI[TO_DW_MODE[p.mode]] || DW_EMOJI.unknown, coordinates: p.coords })));
    }
    // TracksLayer raises its layers to the top; put them back under the labels, border first
    this.sink([L.selection.selectionBorderLayerId, L.selection.segmentLayerId, L.selection.flowLayerId]);
  }
  static pointsGeoJSON(points, rawLine) {
    const fc = pointsToGeoJSON(points);
    return { type: 'FeatureCollection', features: [rawLine, ...fc.features] };
  }
}
