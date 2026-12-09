/* Trace Map matcher: the journey map. Same MapLibre set-up as the trips page (web/trips/tripmap.js: offline PMTiles
   basemap, light/dark, lines under the basemap's labels). Own drawing: every piece of the matched result is drawn as the
   engine returned it (no cleaning; this page is for checking the engine), styled by kind:
     matched  solid, mode colour          filled   dashed (routed guess across a hole)
     straight dotted, thin                recorded solid thin, faded (GPS kept as recorded)
     raw      thin neutral                join     thin neutral dash-dot
     unlinked red dashed (counted, the engine found no way)
   and the GPS fixes: kept (accent dots), left out (red, with the reason in the panel), excluded by hand (hollow grey). */
import { css, isDark } from '/insights/common.js';
import { loadMapLib } from '/trips/tripmap.js';
import { newMap, libOf } from '/shell/maplib.js';
import { BASEMAP } from '/shell/config.js';

const EMPTY = { type: 'FeatureCollection', features: [] };
const OV_LAYERS = ['mo-halo', 'mo-hot', 'mo-solid', 'mo-dash', 'mo-dot', 'mo-hit'];
export const KINDS = ['matched', 'filled', 'straight', 'recorded', 'raw', 'join', 'unlinked'];
const MODE_VARS = { walk: '--m-walk', cycle: '--m-cycle', drive: '--m-drive', train: '--m-train', flight: '--m-flight', raw: '--m-raw', unknown: '--m-unknown' };
export const modeColor = m => css(MODE_VARS[m] || '--m-unknown') || '#6366F1';
export const kindColor = (kind, mode) => kind === 'unlinked' ? (css('--bad') || '#d33') : (kind === 'raw' || kind === 'join') ? (css('--text-3') || '#888') : modeColor(mode);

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

export class MatchMap {
  constructor(el, { onPiece, onPieceHover, onFix, onRoute, onHover, onDraw } = {}) {
    this.el = el; this.onPiece = onPiece; this.onPieceHover = onPieceHover; this.onFix = onFix; this.onDraw = onDraw;
    this.draw = null; this.drawn = EMPTY;      // draw: {pts: [[lat, lon]], cur: [lon, lat] | null} while a stretch is being clicked in; drawn: the saved drawings ("drawn by you")
    this.pieces = EMPTY; this.fixes = EMPTY; this.sel = null; this.hover = null; this.range = null; this.fix = null; this.showFixes = true; this.only = false; this.hide = new Set();
    this.view = 'all'; this.ov = { url: null, ids: [], flagged: [], hot: null, halo: true, width: 1 }; this.onRoute = onRoute; this.onHover = onHover;
  }
  async init() {
    let L = await loadMapLib();
    const map = this.map = await newMap(L, { container: this.el, style: baseStyle(), center: [0, 20], zoom: 1.5, minZoom: 1.5,
      attributionControl: { compact: true }, dragRotate: false, pitchWithRotate: false });
    L = this.L = libOf(map, L);
    map.touchZoomRotate.disableRotation();
    map.addControl(new L.NavigationControl({ showCompass: false }), 'top-right');
    map.addControl(new L.ScaleControl({ unit: 'metric' }), 'bottom-right');
    const blank = id => { if (!map.hasImage(id)) map.addImage(id, { width: 1, height: 1, data: new Uint8Array(4) }); };
    if (typeof map.setMissingStyleImageResolver === 'function') map.setMissingStyleImageResolver(blank); else map.on('styleimagemissing', e => blank(e.id));
    map.on('error', e => { if (e && e.error && !/pmtiles|sprite|glyph|tile|Failed to fetch|404|AbortError/i.test(String(e.error.message || e.error))) console.warn('map', e.error); });
    map.on('style.load', () => { this.ready = true; this.mount(); });
    map.on('click', e => {
      if (this.draw) { this.draw.pts.push([+e.lngLat.lat.toFixed(6), +e.lngLat.lng.toFixed(6)]); this.draw.cur = null; this.apply(); if (this.onDraw) this.onDraw(this.draw.pts.length); return; }
      if (this.view === 'all') {
        const r = map.queryRenderedFeatures([[e.point.x - 7, e.point.y - 7], [e.point.x + 7, e.point.y + 7]], { layers: ['mo-hit'] });
        if (r.length && this.onRoute) this.onRoute(+r[0].properties.match_id);
        return;
      }
      const fx = map.queryRenderedFeatures([[e.point.x - 6, e.point.y - 6], [e.point.x + 6, e.point.y + 6]], { layers: ['mm-fixes'] });
      if (fx.length && this.onFix) return this.onFix(+fx[0].properties.id);
      const ln = map.queryRenderedFeatures([[e.point.x - 7, e.point.y - 7], [e.point.x + 7, e.point.y + 7]], { layers: ['mm-hit'] });
      if (this.onPiece) this.onPiece(ln.length ? +ln[0].properties.idx : null);
    });
    for (const l of ['mm-fixes', 'mm-hit', 'mo-hit']) {
      map.on('mouseenter', l, () => { if (!this.draw) map.getCanvas().style.cursor = 'pointer'; });
      map.on('mouseleave', l, () => { if (!this.draw) map.getCanvas().style.cursor = ''; if (l === 'mo-hit' && this.onHover) this.onHover(null); });
    }
    map.on('mousemove', e => { if (this.draw && this.draw.pts.length) { this.draw.cur = [e.lngLat.lng, e.lngLat.lat]; this.drawPaint(); } });
    map.on('mousemove', 'mo-hit', e => { const f = e.features && e.features[0]; if (f && this.onHover) this.onHover(+f.properties.match_id, e.lngLat); });
    /* the piece under the pointer, on one journey: the ribbon and the inspector hint it too */
    map.on('mousemove', 'mm-hit', e => {
      if (this.draw || this.view !== 'one') return;
      const f = e.features && e.features[0], i = f ? +f.properties.idx : null;
      if (i !== this.hover) { this.hover = i; this.apply(); if (this.onPieceHover) this.onPieceHover(i, e.lngLat); }
    });
    map.on('mouseleave', 'mm-hit', () => { if (this.hover != null) { this.hover = null; this.apply(); if (this.onPieceHover) this.onPieceHover(null); } });
    const restyle = () => { const d = isDark(); if (d !== this.dark) { this.dark = d; this.ready = false; map.setStyle(baseStyle(), { diff: false }); } };
    this.dark = isDark();
    new MutationObserver(restyle).observe(document.documentElement, { attributes: true, attributeFilter: ['data-theme'] });
    try { matchMedia('(prefers-color-scheme: dark)').addEventListener('change', restyle); } catch {}
    if (window.ResizeObserver) new ResizeObserver(() => map.resize()).observe(this.el);
    return this;
  }
  /* d: the /matcher/journeys/{id} answer */
  setData(d, { fit = true } = {}) {
    const lines = [];
    (d.pieces || []).forEach((p, idx) => {
      if (!p.c || p.c.length < 2 || p.kind === 'stay') return;
      lines.push({ type: 'Feature', properties: { idx, kind: p.kind, mode: p.mode, color: kindColor(p.kind, p.mode), t0: p.c[0][2], t1: p.c[p.c.length - 1][2] },
        geometry: { type: 'LineString', coordinates: p.c.map(c => [c[1], c[0]]) } });
    });
    this.pieces = { type: 'FeatureCollection', features: lines };
    if (this.hover != null && !lines.some(l => l.properties.idx === this.hover)) this.hover = null;
    this.drawn = { type: 'FeatureCollection', features: (d.history || []).filter(e => e.kind === 'drawn' && !e.revoked_by && e.value && (e.value.points || []).length > 1).map(e => ({ type: 'Feature', properties: { id: e.id },
      geometry: { type: 'LineString', coordinates: e.value.points.map(q => [q[1], q[0]]) } })) };
    this.fixes = { type: 'FeatureCollection', features: (d.fixes || []).map(f => ({ type: 'Feature',
      properties: { id: f[0], t: f[1], acc: f[4], kept: f[6], why: f[7] || '', st: f[6] ? 'kept' : f[7] === 'excluded' ? 'excluded' : 'dropped' },
      geometry: { type: 'Point', coordinates: [f[3], f[2]] } })) };
    const all = [...lines.flatMap(l => l.geometry.coordinates), ...this.fixes.features.map(f => f.geometry.coordinates)];
    this.bounds = all.length ? all.reduce((b, [x, y]) => [[Math.min(b[0][0], x), Math.min(b[0][1], y)], [Math.max(b[1][0], x), Math.max(b[1][1], y)]], [[180, 90], [-180, -90]]) : null;
    if (this.ready) { this.mount(); if (fit) this.fit(); } else this.pendingFit = fit;
  }
  mount() {
    const m = this.map; if (!m || !this.ready) return;
    for (const [id, data] of [['mm-pieces', this.pieces], ['mm-fixes', this.fixes], ['mm-drawn', this.drawn], ['mm-draw', this.drawGeo()]]) {
      const s = m.getSource(id); if (s) s.setData(data); else m.addSource(id, { type: 'geojson', data });
    }
    const before = firstSymbolId(m), bad = css('--bad') || '#d33', acc = css('--accent') || '#6366F1', dim = css('--text-3') || '#888', card = css('--surface-1') || '#fff';
    const line = (id, extra, paint) => m.getLayer(id) || m.addLayer({ id, type: 'line', source: 'mm-pieces', layout: { 'line-join': 'round', 'line-cap': 'round' }, paint, ...extra }, before);
    const k = (...names) => ['in', ['get', 'kind'], ['literal', names]];
    line('mm-solid', { filter: k('matched', 'recorded', 'raw') }, { 'line-color': ['get', 'color'], 'line-width': ['match', ['get', 'kind'], 'matched', 4, 3], 'line-opacity': ['match', ['get', 'kind'], 'matched', .95, 'recorded', .7, .55] });
    line('mm-filled', { filter: k('filled') }, { 'line-color': ['get', 'color'], 'line-width': 3.5, 'line-dasharray': [2, 1.5], 'line-opacity': .9 });
    line('mm-straight', { filter: k('straight') }, { 'line-color': ['get', 'color'], 'line-width': 2.5, 'line-dasharray': [.4, 1.8], 'line-opacity': .95 });
    line('mm-join', { filter: k('join') }, { 'line-color': ['get', 'color'], 'line-width': 2, 'line-dasharray': [3, 1, .5, 1], 'line-opacity': .8 });
    line('mm-unlinked', { filter: k('unlinked') }, { 'line-color': ['get', 'color'], 'line-width': 3, 'line-dasharray': [1.5, 1.5], 'line-opacity': .95 });
    line('mm-hover', { filter: ['==', ['get', 'idx'], -1] }, { 'line-color': acc, 'line-width': 13, 'line-opacity': .13, 'line-blur': 2 });
    line('mm-sel', { filter: ['==', ['get', 'idx'], -1] }, { 'line-color': acc, 'line-width': 9, 'line-opacity': .28, 'line-blur': 1 });
    line('mm-hit', { }, { 'line-color': '#000', 'line-width': 14, 'line-opacity': 0 });
    if (!m.getLayer('mm-fixes')) {
      m.addLayer({ id: 'mm-fixes', type: 'circle', source: 'mm-fixes', paint: {
        'circle-radius': ['interpolate', ['linear'], ['zoom'], 10, 1.5, 15, 3.5, 18, 6],
        'circle-color': ['match', ['get', 'st'], 'kept', acc, 'dropped', bad, card],
        'circle-stroke-color': ['match', ['get', 'st'], 'kept', card, 'dropped', card, dim], 'circle-stroke-width': ['match', ['get', 'st'], 'excluded', 1.5, .8],
        'circle-opacity': ['match', ['get', 'st'], 'kept', .85, 1] } });
      m.addLayer({ id: 'mm-range', type: 'circle', source: 'mm-fixes', filter: ['==', ['get', 't'], -1],
        paint: { 'circle-radius': ['interpolate', ['linear'], ['zoom'], 10, 3, 15, 6, 18, 9], 'circle-color': 'rgba(0,0,0,0)', 'circle-stroke-color': css('--warn') || '#e90', 'circle-stroke-width': 2 } });
      m.addLayer({ id: 'mm-fix-sel', type: 'circle', source: 'mm-fixes', filter: ['==', ['get', 'id'], -1],
        paint: { 'circle-radius': ['interpolate', ['linear'], ['zoom'], 10, 5, 15, 9, 18, 12], 'circle-color': 'rgba(0,0,0,0)', 'circle-stroke-color': css('--text') || '#000', 'circle-stroke-width': 2.5 } });
    }
    if (!m.getLayer('mm-drawn-halo')) {
      m.addLayer({ id: 'mm-drawn-halo', type: 'line', source: 'mm-drawn', layout: { 'line-join': 'round', 'line-cap': 'round' }, paint: { 'line-color': acc, 'line-width': 11, 'line-opacity': .22, 'line-blur': .5 } }, before);
      m.addLayer({ id: 'mm-draw-line', type: 'line', source: 'mm-draw', filter: ['==', ['geometry-type'], 'LineString'], layout: { 'line-join': 'round', 'line-cap': 'butt' },
        paint: { 'line-color': css('--text') || '#111', 'line-width': 3, 'line-dasharray': [2, 1.5] } });
      m.addLayer({ id: 'mm-draw-pts', type: 'circle', source: 'mm-draw', filter: ['==', ['geometry-type'], 'Point'],
        paint: { 'circle-radius': ['case', ['==', ['get', 'last'], 1], 7, 5], 'circle-color': ['case', ['==', ['get', 'last'], 1], acc, card], 'circle-stroke-color': css('--text') || '#111', 'circle-stroke-width': 2 } });
    }
    this.mountOverview(before);
    this.apply();
    if (this.pendingFit) { this.pendingFit = false; this.fit(); }
  }
  /* ---- every journey of the period, from the route tiles (/api/tiles, the same ones the Map page draws ranges from; each
     line carries match_id = the journey id), kept to the journeys the list shows ---- */
  mountOverview(before) {
    const m = this.map, o = this.ov; if (!m || !this.ready) return;
    if (m.getSource('mo-routes') && this.ovUrl !== o.url) { for (const l of OV_LAYERS) if (m.getLayer(l)) m.removeLayer(l); m.removeSource('mo-routes'); }
    if (!o.url) return;
    if (!m.getSource('mo-routes')) m.addSource('mo-routes', { type: 'vector', tiles: [o.url], minzoom: 0, maxzoom: 14 });
    this.ovUrl = o.url;
    const add = (id, paint, extra = {}) => m.getLayer(id) || m.addLayer({ id, type: 'line', source: 'mo-routes', 'source-layer': 'routes', layout: { 'line-join': 'round', 'line-cap': 'round' }, paint, ...extra }, before);
    const mc = ['match', ['get', 'mode']]; for (const k of Object.keys(MODE_VARS)) if (k !== 'unknown') mc.push(k, modeColor(k)); mc.push(modeColor('unknown'));
    const none = ['==', ['get', 'match_id'], -1];
    add('mo-halo', { 'line-color': css('--warn') || '#e90', 'line-width': 8, 'line-opacity': .45, 'line-blur': 1.5 }, { filter: none });
    add('mo-hot', { 'line-color': css('--text') || '#000', 'line-width': 11, 'line-opacity': .28, 'line-blur': 1 }, { filter: none });
    add('mo-solid', { 'line-color': mc, 'line-width': 3, 'line-opacity': .9 }, { filter: none });
    add('mo-dash', { 'line-color': mc, 'line-width': 3, 'line-dasharray': [2, 1.5], 'line-opacity': .9 }, { filter: none });
    add('mo-dot', { 'line-color': mc, 'line-width': 2.5, 'line-dasharray': [.4, 1.8], 'line-opacity': .95 }, { filter: none });
    add('mo-hit', { 'line-color': '#000', 'line-width': 14, 'line-opacity': 0 }, { filter: none });
  }
  setOverview(patch) { Object.assign(this.ov, patch); if (this.ready) { this.mountOverview(firstSymbolId(this.map)); this.apply(); } }
  setView(v) {
    if (v === this.view) return;
    if (v === 'one' && this.map) this.cam = { center: this.map.getCenter(), zoom: this.map.getZoom() };
    this.view = v;
    if (v === 'all') { this.hover = null; this.sel = null; this.range = null; this.fix = null; }
    this.apply();
    if (v === 'all' && this.cam && this.map) { this.map.jumpTo(this.cam); }
  }
  fitTo(b, opts = {}) {
    if (!this.map || !b) return;
    const w = this.el.clientWidth, hh = this.el.clientHeight, p = Math.max(16, Math.min(60, Math.floor(Math.min(w, hh) / 6)));
    const ph = matchMedia('(max-width:760px)').matches;
    this.map.fitBounds(b, { padding: { top: p + (ph ? 70 : 40), left: ph ? 12 : p + 56, right: ph ? 12 : p + 12, bottom: ph ? Math.round(hh * .5) + 10 : p + 12 }, maxZoom: 16, duration: 0, ...opts });
  }
  /* what is visible / emphasised */
  applyOverview() {
    const m = this.map, o = this.ov; if (!m || !this.ready || !m.getLayer('mo-hit')) return;
    const on = this.view === 'all', ids = ['in', ['get', 'match_id'], ['literal', o.ids]], kind = (...k) => ['in', ['get', 'kind'], ['literal', k]];
    const W = o.width;
    m.setFilter('mo-solid', ['all', ids, ['!', kind('filled', 'straight')]]); m.setFilter('mo-dash', ['all', ids, kind('filled')]); m.setFilter('mo-dot', ['all', ids, kind('straight')]);
    m.setFilter('mo-hit', ids);
    m.setFilter('mo-halo', o.halo && o.flagged.length ? ['all', ids, ['in', ['get', 'match_id'], ['literal', o.flagged]]] : ['==', ['get', 'match_id'], -1]);
    m.setFilter('mo-hot', ['==', ['get', 'match_id'], o.hot == null ? -1 : o.hot]);
    m.setPaintProperty('mo-solid', 'line-width', 3 * W); m.setPaintProperty('mo-dash', 'line-width', 3 * W); m.setPaintProperty('mo-dot', 'line-width', 2.5 * W);
    m.setPaintProperty('mo-halo', 'line-width', 6 * W + 3); m.setPaintProperty('mo-hot', 'line-width', 9 * W + 3);
    for (const l of OV_LAYERS) m.setLayoutProperty(l, 'visibility', on ? 'visible' : 'none');
  }
  apply() {
    const m = this.map; if (!m || !this.ready) return;
    this.applyOverview();
    if (!m.getLayer('mm-fixes')) return;
    const one = this.view === 'one';
    for (const l of ['mm-solid', 'mm-filled', 'mm-straight', 'mm-join', 'mm-unlinked', 'mm-hover', 'mm-sel', 'mm-hit', 'mm-range', 'mm-fix-sel', 'mm-drawn-halo']) m.setLayoutProperty(l, 'visibility', one ? 'visible' : 'none');
    for (const l of ['mm-draw-line', 'mm-draw-pts']) m.setLayoutProperty(l, 'visibility', one && this.draw ? 'visible' : 'none');
    this.drawPaint();
    m.getCanvas().style.cursor = this.draw ? 'crosshair' : '';
    const kinds = {
      'mm-solid': ['matched', 'recorded', 'raw'], 'mm-filled': ['filled'], 'mm-straight': ['straight'], 'mm-join': ['join'], 'mm-unlinked': ['unlinked'] };
    for (const [id, ks] of Object.entries(kinds)) m.setFilter(id, ['all', ['in', ['get', 'kind'], ['literal', ks.filter(x => !this.hide.has(x))]]]);
    m.setFilter('mm-sel', ['==', ['get', 'idx'], this.sel == null ? -1 : this.sel]);
    m.setFilter('mm-hover', ['==', ['get', 'idx'], this.hover == null ? -1 : this.hover]);
    m.setLayoutProperty('mm-fixes', 'visibility', one && this.showFixes ? 'visible' : 'none');
    // A 'dup' is a second copy of a kept fix (another phone profile, the same second): drawn red on top of the
    // kept one it made every fix look left out. Shown only with 'Only the ones left out'.
    m.setFilter('mm-fixes', this.only ? ['!=', ['get', 'st'], 'kept'] : ['!=', ['get', 'why'], 'dup']);
    const r = this.range;
    m.setFilter('mm-range', r ? ['all', ['>=', ['get', 't'], r[0]], ['<=', ['get', 't'], r[1]]] : ['==', ['get', 't'], -1]);
    m.setFilter('mm-fix-sel', ['==', ['get', 'id'], this.fix == null ? -1 : this.fix]);
  }
  /* ---- "Draw this stretch": clicks add points, a dashed line follows the pointer; the page saves the points ---- */
  drawGeo() {
    const d = this.draw, pts = d ? d.pts.map(q => [q[1], q[0]]) : [], f = [];
    const line = d && d.cur && pts.length ? pts.concat([d.cur]) : pts;
    if (line.length > 1) f.push({ type: 'Feature', properties: {}, geometry: { type: 'LineString', coordinates: line } });
    pts.forEach((c, i) => f.push({ type: 'Feature', properties: { last: i === pts.length - 1 ? 1 : 0 }, geometry: { type: 'Point', coordinates: c } }));
    return { type: 'FeatureCollection', features: f };
  }
  drawPaint() { const s = this.map && this.ready && this.map.getSource('mm-draw'); if (s) s.setData(this.drawGeo()); }
  startDraw() { this.draw = { pts: [], cur: null }; if (this.map) this.map.doubleClickZoom.disable(); this.apply(); }
  undoPoint() { if (this.draw && this.draw.pts.length) { this.draw.pts.pop(); this.draw.cur = null; this.apply(); } return this.draw ? this.draw.pts.length : 0; }
  endDraw() { this.draw = null; if (this.map) this.map.doubleClickZoom.enable(); this.apply(); }
  fit() {
    if (!this.map || !this.bounds) return;
    const w = this.el.clientWidth, h = this.el.clientHeight, p = Math.max(16, Math.min(50, Math.floor(Math.min(w, h) / 6)));
    const ph = matchMedia('(max-width:760px)').matches;
    this.map.fitBounds(this.bounds, ph ? { padding: { top: 220, left: 70, right: 20, bottom: Math.round(h * .5) + 10 }, maxZoom: 17, duration: 0 } : { padding: { top: p + 48, left: p + 56, right: p + 12, bottom: p + 130 }, maxZoom: 17, duration: 0 });
  }
  focusPiece(idx) { const f = this.pieces.features.find(x => x.properties.idx === idx); if (!f || !this.map) return; const cs = f.geometry.coordinates;
    const b = cs.reduce((a, [x, y]) => [[Math.min(a[0][0], x), Math.min(a[0][1], y)], [Math.max(a[1][0], x), Math.max(a[1][1], y)]], [[180, 90], [-180, -90]]);
    this.map.fitBounds(b, { padding: 70, maxZoom: 17, duration: 400 }); }
  focusSpan(t0, t1, padding = 90) { const pts = this.pieces.features.flatMap(f => f.geometry.coordinates.filter((_, i) => { const t = f.properties.t0 + (f.properties.t1 - f.properties.t0) * i / Math.max(1, f.geometry.coordinates.length - 1); return t >= t0 - 1 && t <= t1 + 1; }));
    const f = this.fixes.features.filter(x => x.properties.t >= t0 && x.properties.t <= t1).map(x => x.geometry.coordinates); const all = pts.concat(f); if (!all.length || !this.map) return;
    const b = all.reduce((a, [x, y]) => [[Math.min(a[0][0], x), Math.min(a[0][1], y)], [Math.max(a[1][0], x), Math.max(a[1][1], y)]], [[180, 90], [-180, -90]]);
    this.map.fitBounds(b, { padding, maxZoom: 17, duration: 400 }); }
  flyTo(lon, lat) { if (this.map) this.map.easeTo({ center: [lon, lat], zoom: Math.max(this.map.getZoom(), 16), duration: 300 }); }
}
