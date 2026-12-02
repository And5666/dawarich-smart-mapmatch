/* Copy of /dw/adapter/line_prep.js (Trace code,; only change: imports ./flight_arcs.js instead of the bare
   import-map name. Keep in step with the original if its cleaning rules change. */
/* Trace adapter: turns journeys into the GeoJSON lines the map draws, in Dawarich's track style.
   Drawing only: nothing here changes data (the API, the totals, the replay and the timeline all keep every fix).
   - cleanForDrawing(): drops GPS jitter, single-fix spikes and tiny back-and-forth hooks from as-recorded lines,
     so a kept-as-recorded journey reads like a Dawarich track instead of a mess of spikes.
   - speedChunks(): splits a line into runs of similar speed (km/h from fix times and distances) for Dawarich's
     speed colouring, which reads `segment_speed` per feature (tracks_mvt_layer.js _lineColor).
   - routeFeatures(): one feature per journey piece (or per speed run), with what the layers filter and colour on. */
import { greatCircleLines } from './flight_arcs.js';

const R = 6371000, RAD = Math.PI / 180;
/* metres between [lon, lat] pairs (equirectangular: exact enough below a few km) */
export function metres(a, b) {
  const x = (b[0] - a[0]) * RAD * Math.cos((a[1] + b[1]) / 2 * RAD), y = (b[1] - a[1]) * RAD;
  return Math.sqrt(x * x + y * y) * R;
}
/* angle at b (degrees) between the legs b->a and b->c: 180 = straight on, 0 = a full reversal */
function turnAngle(a, b, c) {
  const k = Math.cos(b[1] * RAD);
  const ux = (a[0] - b[0]) * k, uy = a[1] - b[1], vx = (c[0] - b[0]) * k, vy = c[1] - b[1];
  const nu = Math.hypot(ux, uy), nv = Math.hypot(vx, vy);
  if (!nu || !nv) return 180;
  return Math.acos(Math.max(-1, Math.min(1, (ux * vx + uy * vy) / (nu * nv)))) / RAD;
}

/* coords [[lon, lat]], times [ms|null] (same length). Returns {coords, times, dropped}.
   Rules (each fix is judged with its kept neighbours a and c):
   1. jitter: a fix under 2 m from the last kept fix;
   2. spike: the line goes out to one fix and straight back (turn < 30 deg, both legs > 8 m, and a-c shorter than
      a third of the shorter leg): the fix is a GPS jump, not a place you went;
   3. hook: a tiny back-and-forth (turn < 55 deg and both legs under 20 m), the scribble a phone draws at a standstill.
   Two passes at most, the first and last fix always stay, so a real dead-end ride keeps its shape. */
export function cleanForDrawing(coords, times = []) {
  const n = coords.length;
  if (n < 3) return { coords, times, dropped: 0 };
  let idx = [0];
  for (let i = 1; i < n - 1; i++) if (metres(coords[idx[idx.length - 1]], coords[i]) >= 2) idx.push(i);
  idx.push(n - 1);
  for (let pass = 0; pass < 2; pass++) {
    const keep = [idx[0]];
    let changed = false;
    for (let k = 1; k < idx.length - 1; k++) {
      const a = coords[keep[keep.length - 1]], b = coords[idx[k]], c = coords[idx[k + 1]];
      const ab = metres(a, b), bc = metres(b, c), ac = metres(a, c), ang = turnAngle(a, b, c);
      const spike = ang < 30 && ab > 8 && bc > 8 && ac < Math.min(ab, bc) / 3;
      const hook = ang < 55 && ab < 20 && bc < 20;
      if (spike || hook) { changed = true; continue; }
      keep.push(idx[k]);
    }
    keep.push(idx[idx.length - 1]);
    idx = keep;
    if (!changed) break;
  }
  return { coords: idx.map(i => coords[i]), times: idx.map(i => times[i] ?? null), dropped: n - idx.length };
}

/* Runs of similar speed. Speed of each step = distance / time over a 5-step window (so one noisy fix does not
   paint a stripe); a run closes when its speed drifts more than 3 km/h or reaches 40 steps.
   Steps without usable times take the fallback (the piece's average). Returns [{coords, kmh}]. */
export function speedChunks(coords, times, fallbackKmh = 0) {
  const n = coords.length;
  if (n < 2) return [];
  const d = [], dt = [];
  for (let i = 0; i < n - 1; i++) {
    d.push(metres(coords[i], coords[i + 1]));
    const a = times[i], b = times[i + 1];
    dt.push(a != null && b != null && b > a ? (b - a) / 1000 : null);
  }
  const v = d.map((_, i) => {
    let dd = 0, tt = 0;
    for (let j = Math.max(0, i - 2); j <= Math.min(d.length - 1, i + 2); j++) if (dt[j] != null) { dd += d[j]; tt += dt[j]; }
    return tt > 0 ? Math.min(250, dd / tt * 3.6) : fallbackKmh;
  });
  const out = [];
  let start = 0, sum = v[0], cnt = 1;
  for (let i = 1; i <= v.length; i++) {
    const close = i === v.length || Math.abs(v[i] - sum / cnt) > 3 || i - start >= 40;
    if (close) {
      out.push({ coords: coords.slice(start, i + 1), kmh: Math.round(sum / cnt * 10) / 10 });
      if (i < v.length) { start = i; sum = v[i]; cnt = 1; }
    } else { sum += v[i]; cnt++; }
  }
  return out;
}

/* journeys: [{id, t0, t1, status, pieces:[{mode, kind, coords, times, t0, t1, km}]}] (TraceClient's neutral form)
   opts: {speed: bool} -> FeatureCollection. Properties: mode, kind, thin (straight/filled: drawn lighter and thinner),
   t0, t1 (ms, for selection, dimming and clicks), jid, segment_speed + avg_speed (km/h, Dawarich's names). */
export function routeFeatures(journeys, { speed = false } = {}) {
  const feats = [];
  for (const j of journeys) {
    const raw = j.status && j.status !== 'ok';
    for (const p of j.pieces) {
      if (!p.coords || p.coords.length < 2 || p.unlinked) continue;   // unlinked by the engine (water, buildings): counted, not drawn
      const thin = p.kind === 'straight' || p.kind === 'filled';
      let coords = p.coords, times = p.times || [];
      // as-recorded lines (the whole journey kept raw, or recorded stretches inside a matched one) get the clean-up
      if (!thin && (raw || p.kind === 'recorded' || p.kind === 'raw')) ({ coords, times } = cleanForDrawing(coords, times));
      const hours = Math.max(1 / 3600, (p.t1 - p.t0) / 3600000);
      const avg = p.km ? Math.min(250, p.km / hours) : 0;
      const props = { mode: p.mode, kind: p.kind, thin, t0: p.t0, t1: p.t1, jid: j.id, avg_speed: Math.round(avg * 10) / 10 };
      if (p.mode === 'flight' || (p.kind === 'straight' && metres(coords[0], coords[coords.length - 1]) > 100000)) {
        // a flight (or any long straight join): Dawarich's great-circle arc instead of a straight line across the map
        for (const line of greatCircleLines(coords)) feats.push({ type: 'Feature', geometry: { type: 'LineString', coordinates: line }, properties: { ...props, segment_speed: props.avg_speed } });
        continue;
      }
      if (speed && !thin) {
        for (const c of speedChunks(coords, times, avg)) feats.push({ type: 'Feature', geometry: { type: 'LineString', coordinates: c.coords }, properties: { ...props, segment_speed: c.kmh } });
      } else feats.push({ type: 'Feature', geometry: { type: 'LineString', coordinates: coords }, properties: { ...props, segment_speed: props.avg_speed } });
    }
  }
  return { type: 'FeatureCollection', features: feats };
}

/* Dawarich's default speed scale and parser (tracks_mvt_layer.js _lineColor), as stops [[kmh, colour]] */
export const DAWARICH_SPEED_SCALE = '0:#00ff00|15:#00ffff|30:#ff00ff|50:#ffff00|100:#ff3300';
export function parseSpeedScale(scale) {
  const stops = new Map();
  for (const segment of String(scale).split('|')) {
    const [s, color, extra] = segment.split(':');
    const value = Number(s);
    if (!s?.trim() || !Number.isFinite(value) || value < 0 || !/^#[0-9a-f]{6}$/i.test(color) || extra !== undefined) return [];
    stops.set(value, color);
  }
  return [...stops].sort(([a], [b]) => a - b);
}
export function speedColorExpression(scale) {
  let stops = parseSpeedScale(scale);
  if (stops.length < 2) stops = parseSpeedScale(DAWARICH_SPEED_SCALE);
  return ['interpolate', ['linear'], ['to-number', ['coalesce', ['get', 'segment_speed'], ['get', 'avg_speed']], 0],
    ...stops.flatMap(([s, c]) => [s, ['to-color', c]])];
}
