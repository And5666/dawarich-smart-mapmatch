/* Trace adapter: TraceClient replaces Dawarich's services/api_client.js (+ services/api/*).
   It talks only to Trace's own same-origin GET endpoints and returns the shapes the vendored Dawarich
   layers/replay/visit-card modules expect (slim points, track features with segments, visits).
   Times in the API are ISO UTC; "dates" are local days. Raw points are never written or changed. */
import { TZ } from '/shell/config.js';
export { TZ };

/* Trace mode names -> Dawarich mode names (Dawarich: walking/cycling/driving/train/flying/unknown). */
export const TO_DW_MODE = { walk: 'walking', cycle: 'cycling', drive: 'driving', train: 'train', flight: 'flying', raw: 'unknown' };
export const FROM_DW_MODE = Object.fromEntries(Object.entries(TO_DW_MODE).map(([a, b]) => [b, a]));
/* Dawarich's own emoji per mode (Tracks::GeojsonSerializer::MODE_EMOJIS). */
export const DW_EMOJI = { walking: '🚶', cycling: '🚴', driving: '🚗', train: '🚆', flying: '✈️', unknown: '❓' };
/* Trace's timeline-segment mode names -> Trace route modes. */
export const TRIP_MODE = { walk: 'walk', bike: 'cycle', vehicle: 'drive', short: 'walk', cycle: 'cycle', drive: 'drive', train: 'train', flight: 'flight' };

const R = 6371000, rad = d => d * Math.PI / 180;
export function distM(lat1, lon1, lat2, lon2) {
  const a = Math.sin(rad(lat2 - lat1) / 2) ** 2 + Math.cos(rad(lat1)) * Math.cos(rad(lat2)) * Math.sin(rad(lon2 - lon1) / 2) ** 2;
  return 2 * R * Math.asin(Math.min(1, Math.sqrt(a)));
}

export class TraceClient {
  constructor(base = '/api/') { this.base = base; }

  async getJSON(path, params) {
    const r = await fetch(this.base + path + '?' + new URLSearchParams(params), { headers: { Accept: 'application/json' } });
    if (!r.ok) { const e = new Error('HTTP ' + r.status); e.status = r.status; throw e; }
    return r.json();
  }
  /* 404 (no data for that day) is "nothing", other failures throw. */
  async orNull(path, params) {
    try { return await this.getJSON(path, params); } catch (e) { if (e.status === 404) return null; throw e; }
  }
  fetchTimeline(date) { return this.orNull('timeline', { date }); }
  fetchTrack(date) { return this.orNull('track', { date }); }
  async fetchMatch(date) { try { return await this.getJSON('match', { date }); } catch { return null; } }
  /* range statistics / places / heat (read-only; same-origin) */
  fetchStats(start, end, signal) {
    return fetch(this.base + 'stats?' + new URLSearchParams({ start, end }), { signal, headers: { Accept: 'application/json' } })
      .then(r => { if (!r.ok) throw new Error('HTTP ' + r.status); return r.json(); });
  }
  /* the shape Dawarich's RangeStatistics asks of its api object */
  async fetchRangeStatistics({ start_at, end_at, signal }) {
    const d = await this.fetchStats(start_at, end_at, signal);
    this.lastStats = d;
    return d;
  }
  async fetchPlaces() { try { return await this.getJSON('places', {}); } catch { return null; } }
  async fetchHeat(start, end) { try { return await this.getJSON('heat', start && end ? { start, end } : {}); } catch { return null; } }
  async fetchNow() { try { return await this.getJSON('now', {}); } catch { return null; } }

  /* ---- Dawarich shapes ---- */

  /* L1 track -> Dawarich "slim points": {id, latitude, longitude, timestamp (unix s), velocity (m/s), tracker_id}.
     Trace's own `speed` is often null, so velocity falls back to distance/time over the neighbouring fixes. */
  static toPoints(track) {
    const src = (track && track.points) || [];
    const out = src.map((p, i) => ({ id: i, latitude: p.lat, longitude: p.lon, timestamp: Date.parse(p.ts) / 1000,
      velocity: p.speed == null ? null : +p.speed, accuracy: p.acc, tracker_id: p.device }));
    return TraceClient.fillVelocity(out);
  }
  static fillVelocity(pts) {
    for (let i = 0; i < pts.length; i++) {
      if (pts[i].velocity != null) continue;
      const a = pts[Math.max(0, i - 1)], b = pts[Math.min(pts.length - 1, i + 1)];
      const dt = b.timestamp - a.timestamp;
      pts[i].velocity = dt > 0 && dt < 180 ? Math.round(distM(a.latitude, a.longitude, b.latitude, b.longitude) / dt * 10) / 10 : 0;
    }
    return pts;
  }

  /* L3 match (or, without it, L1 points per timeline trip) -> one Dawarich track Feature per journey:
     LineString of all pieces, properties {id, start_at, end_at, distance, avg_speed, duration, dominant_mode,
     dominant_mode_emoji, segments:[{mode, color, coordinates, start_time, end_time, distance}]}.
     `colorOf(traceMode)` gives a literal colour (MapLibre paint values cannot be CSS variables). */
  static toTracks(journeys, colorOf) {
    return { type: 'FeatureCollection', features: journeys.map(j => TraceClient.journeyFeature(j, colorOf)).filter(Boolean) };
  }
  static journeyFeature(j, colorOf) {
    const pieces = j.pieces.filter(p => p.coords.length > 1);
    if (!pieces.length) return null;
    const coordinates = pieces.flatMap(p => p.coords);
    const km = pieces.reduce((a, p) => a + (p.km || 0), 0);
    const dur = Math.max(1, (j.t1 - j.t0) / 1000);
    const byMode = {}; pieces.forEach(p => { byMode[p.mode] = (byMode[p.mode] || 0) + (p.km || 0); });
    const dom = Object.entries(byMode).sort((a, b) => b[1] - a[1])[0][0];
    return { type: 'Feature', geometry: { type: 'LineString', coordinates }, properties: {
      id: j.id, start_at: new Date(j.t0).toISOString(), end_at: new Date(j.t1).toISOString(),
      distance: Math.round(km * 1000), avg_speed: km / (dur / 3600), duration: dur,
      dominant_mode: TO_DW_MODE[dom] || 'unknown', dominant_mode_emoji: DW_EMOJI[TO_DW_MODE[dom]] || DW_EMOJI.unknown,
      color: colorOf(dom),
      segments: pieces.map(p => ({ mode: TO_DW_MODE[p.mode] || 'unknown', color: colorOf(p.mode), emoji: DW_EMOJI[TO_DW_MODE[p.mode]] || DW_EMOJI.unknown,
        coordinates: p.coords, start_time: p.t0, end_time: p.t1, distance: Math.round((p.km || 0) * 1000) })) } };
  }

  /* Journeys in Trace's neutral form: [{id, t0, t1 (ms), pieces:[{mode, kind, coords [[lon,lat]], t0, t1 (ms), km}]}] */
  static journeysFromMatch(match, windowStart, windowEnd) {
    const out = [];
    for (const j of (match && match.journeys) || []) {
      const t0 = Date.parse(j.t0), t1 = Date.parse(j.t1);
      if (t1 < windowStart || t0 > windowEnd) continue;
      const pieces = [];
      for (const p of j.pieces || []) {
        if (p.mode === 'stay' || p.kind === 'stay' || !p.c || p.c.length < 2) continue;
        const c = p.c;
        pieces.push({ mode: p.kind === 'raw' || p.mode === 'raw' ? 'raw' : p.mode, kind: p.kind, km: p.km, coords: c.map(x => [x[1], x[0]]), times: c.map(x => x[2] == null ? null : x[2] * 1000),
          t0: (c[0][2] ?? t0 / 1000) * 1000, t1: (c[c.length - 1][2] ?? t1 / 1000) * 1000, unlinked: !!p.u });   // u: engine left it unconnected (never drawn)
      }
      out.push({ id: j.id, t0, t1, status: j.status || null, pieces });
    }
    return out;
  }
  /* No match for this day: one journey per timeline leg, drawn from the L1 fixes inside it. */
  static journeysFromLegs(legs, track) {
    const pt = (track && track.points) || [];
    const times = pt.map(p => Date.parse(p.ts));
    const out = [];
    for (const l of legs) {
      const coords = [], ts = [];
      for (let i = 0; i < pt.length; i++) if (times[i] >= l.t0 - 1000 && times[i] <= l.t1 + 1000) { coords.push([pt[i].lon, pt[i].lat]); ts.push(times[i]); }
      if (coords.length > 1) out.push({ id: l.id, t0: l.t0, t1: l.t1, status: 'raw', pieces: [{ mode: l.mode, kind: 'recorded', km: l.km, coords, times: ts, t0: l.t0, t1: l.t1 }] });
    }
    return out;
  }

  /* Timeline stays -> Dawarich visits: {id, started_at, ended_at, duration (minutes), name, status, center, place}.
     Trace has no suggested/declined states, so every stay is "confirmed". */
  static toVisits(segments) {
    return (segments || []).filter(s => s.kind === 'stay' && s.lat != null).map(s => {
      const a = Date.parse(s.t0), b = Date.parse(s.t1), nm = s.name ? s.name.charAt(0).toUpperCase() + s.name.slice(1) : '';
      return { id: s.id, place_id: null, started_at: s.t0, ended_at: s.t1, duration: Math.max(0, Math.round((b - a) / 60000)),
        name: nm, status: 'confirmed', name_type: s.name_type || null,
        center: { latitude: s.lat, longitude: s.lon }, place: { name: nm, latitude: s.lat, longitude: s.lon, visit_radius: (s.info && s.info.radius_m) || null } };
    });
  }

  /* Replay points: matched-line fixes inside journeys (so the marker rides the drawn line) plus L1 fixes everywhere else. */
  static replayPoints(l1points, journeys, windowStart, windowEnd, stays = []) {
    const wins = journeys.filter(j => j.pieces.some(p => p.kind !== 'straight')).map(j => [j.t0, j.t1]);
    const inWin = t => wins.some(w => t >= w[0] && t <= w[1]);
    const pts = [];
    // inside a stay only its first and last fix are kept: hours of near-identical fixes would make the replay sit still
    const stayIdx = t => stays.findIndex(w => t >= w[0] && t <= w[1]);
    const lastOfStay = new Map();
    const src = l1points.filter(p => { const t = p.timestamp * 1000; return t >= windowStart && t < windowEnd && !inWin(t); });
    src.forEach(p => { const k = stayIdx(p.timestamp * 1000); if (k >= 0) lastOfStay.set(k, p); });
    const seenStay = new Set();
    for (const p of src) {
      const k = stayIdx(p.timestamp * 1000);
      if (k >= 0) { const first = !seenStay.has(k); seenStay.add(k); if (!first && lastOfStay.get(k) !== p) continue; }
      pts.push({ ...p, velocity: null });
    }
    for (const j of journeys) for (const pc of j.pieces) {
      if (pc.kind === 'straight') continue;
      const n = pc.coords.length;
      pc.coords.forEach((c, i) => {
        // per-fix time from the matcher (c[2]); spread by index when it gave none
        const t = (pc.times && pc.times[i] != null) ? pc.times[i] : pc.t0 + (pc.t1 - pc.t0) * (n > 1 ? i / (n - 1) : 0);
        if (t >= windowStart && t < windowEnd) pts.push({ id: 'm' + j.id + '-' + i, latitude: c[1], longitude: c[0], timestamp: t / 1000, velocity: null, tracker_id: 'matched' });
      });
    }
    pts.sort((a, b) => a.timestamp - b.timestamp);
    return TraceClient.fillVelocity(pts);
  }
}
