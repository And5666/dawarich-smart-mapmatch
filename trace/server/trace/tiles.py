"""Route vector tiles (Dawarich's tracks_mvt_layer approach): fast month / year / all-time maps.

Years of history are thousands of route pieces and hundreds of thousands of points (tens of MB as JSON), too much to
fetch every day's full-detail /match. So every live L3 piece is
also a PostGIS line in `route_line` (web mercator), and /api/tiles/{z}/{x}/{y}.pbf cuts + simplifies them per tile and
zoom with ST_AsMVT, optionally limited to a time range. `route_line` is a derived cache: rows of superseded matches stay
(never deleted) and are filtered out by joining layer_match.
"""
from __future__ import annotations

import math
from datetime import datetime

EXTENT = 4096
WORLD_M = 40075016.68557849
TILE_VER = 3            # 2: lines are drawn de-spiked like the Day view (web line_prep.js cleanForDrawing); 3: pieces the engine left unlinked (water, buildings) are not drawn
FLIGHT_STEP_M = 50000   # flights are drawn as great circles: a vertex every 50 km (PostGIS ST_Segmentize on geography)
_R = 6371000.0


def _metres(a, b) -> float:
    """[lat, lon, ...] pairs, equirectangular (the web's metres())."""
    la = math.radians((a[0] + b[0]) / 2)
    x = math.radians(b[1] - a[1]) * math.cos(la)
    y = math.radians(b[0] - a[0])
    return math.hypot(x, y) * _R


def _turn(a, b, c) -> float:
    """Angle at b in degrees between b->a and b->c: 180 straight on, 0 a full reversal."""
    k = math.cos(math.radians(b[0]))
    ux, uy, vx, vy = (a[1] - b[1]) * k, a[0] - b[0], (c[1] - b[1]) * k, c[0] - b[0]
    nu, nv = math.hypot(ux, uy), math.hypot(vx, vy)
    if not nu or not nv:
        return 180.0
    return math.degrees(math.acos(max(-1.0, min(1.0, (ux * vx + uy * vy) / (nu * nv)))))


def clean_for_drawing(c: list) -> list:
    """Port of the Day view's cleanForDrawing (web/dw/adapter/line_prep.js): drops jitter (< 2 m from the last kept fix),
    single-fix spikes (turn < 30 deg, both legs > 8 m, a-c under a third of the shorter leg) and tiny hooks (turn < 55 deg,
    both legs under 20 m). Two passes at most; first and last fix always stay. c: [[lat, lon, t], ...]."""
    n = len(c)
    if n < 3:
        return c
    idx = [0]
    for i in range(1, n - 1):
        if _metres(c[idx[-1]], c[i]) >= 2:
            idx.append(i)
    idx.append(n - 1)
    for _ in range(2):
        keep, changed = [idx[0]], False
        for k in range(1, len(idx) - 1):
            a, b, nx = c[keep[-1]], c[idx[k]], c[idx[k + 1]]
            ab, bc, ac, ang = _metres(a, b), _metres(b, nx), _metres(a, nx), _turn(a, b, nx)
            if (ang < 30 and ab > 8 and bc > 8 and ac < min(ab, bc) / 3) or (ang < 55 and ab < 20 and bc < 20):
                changed = True
                continue
            keep.append(idx[k])
        keep.append(idx[-1])
        idx = keep
        if not changed:
            break
    return [c[i] for i in idx]


# a flight is a great circle (geography segmentize), already-straight joins and L2 gaps alike
_FLIGHT = ("CASE WHEN l.mode = 'flight' THEN ST_Transform(ST_Segmentize(ST_Transform(l.geom, 4326)::geography, " + str(FLIGHT_STEP_M)
           + ")::geometry, 3857) ELSE l.geom END")


def sync(conn) -> int:
    """Add lines for live matches that have none of this generation yet (de-spiked), and a line for every live L2 flight
    gap no L3 flight piece covers. Returns pieces added."""
    rows = conn.execute(
        "SELECT m.id, m.result FROM layer_match m WHERE m.superseded_at IS NULL AND m.result IS NOT NULL "
        "AND NOT EXISTS (SELECT 1 FROM route_line l WHERE l.match_id = m.id AND l.ver = %s)", (TILE_VER,)).fetchall()
    n = 0
    with conn.cursor() as cur:
        for mid, res in rows:
            for i, p in enumerate((res or {}).get("pieces") or []):
                c = p.get("c") or []
                if p.get("kind") == "stay" or len(c) < 2 or p.get("u"):    # u: unlinked by the engine, never drawn
                    continue
                if p.get("kind") != "straight":
                    c = clean_for_drawing(c)
                wkt = "LINESTRING(%s)" % ",".join("%r %r" % (x[1], x[0]) for x in c)
                cur.execute("INSERT INTO route_line(match_id, idx, mode, kind, t0, t1, km, geom, ver) VALUES "
                            "(%s, %s, %s, %s, to_timestamp(%s), to_timestamp(%s), %s, "
                            "ST_Transform(ST_SetSRID(ST_GeomFromText(%s), 4326), 3857), %s)",
                            (mid, i, p.get("mode"), p.get("kind"), c[0][2], c[-1][2], p.get("km"), wkt, TILE_VER))
                n += 1
    conn.commit()
    return n + sync_flights(conn)


def sync_flights(conn) -> int:
    """A flight that is only an L2 gap (the phone was off in the air) has no L3 piece, so no
    line. Draw one from the last fix before to the first fix after (great circle in the tiles)."""
    gaps = conn.execute(
        "SELECT s.id, s.t0, s.t1, s.km FROM layer_seg s WHERE s.superseded_at IS NULL AND s.kind = 'gap' AND s.mode = 'flight' "
        "AND NOT EXISTS (SELECT 1 FROM route_flight f WHERE f.seg_id = s.id) "
        "AND NOT EXISTS (SELECT 1 FROM route_line l JOIN layer_match m ON m.id = l.match_id AND m.superseded_at IS NULL "
        "WHERE l.ver = %s AND l.mode = 'flight' AND l.t0 < s.t1 AND l.t1 > s.t0)", (TILE_VER,)).fetchall()
    n = 0
    for sid, t0, t1, km in gaps:
        a = conn.execute("SELECT lat, lon FROM fix f WHERE ts <= %s AND (acc IS NULL OR acc <= 100) AND NOT EXISTS "
                         "(SELECT 1 FROM excluded_fix x WHERE x.fix_id = f.id) ORDER BY ts DESC LIMIT 1", (t0,)).fetchone()
        b = conn.execute("SELECT lat, lon FROM fix f WHERE ts >= %s AND (acc IS NULL OR acc <= 100) AND NOT EXISTS "
                         "(SELECT 1 FROM excluded_fix x WHERE x.fix_id = f.id) ORDER BY ts LIMIT 1", (t1,)).fetchone()
        if not a or not b:
            continue
        conn.execute("INSERT INTO route_flight(seg_id, t0, t1, km, geom) VALUES (%s, %s, %s, %s, ST_Transform(ST_SetSRID("
                     "ST_MakeLine(ST_MakePoint(%s, %s), ST_MakePoint(%s, %s)), 4326), 3857))",
                     (sid, t0, t1, km, a[1], a[0], b[1], b[0]))
        n += 1
    conn.commit()
    return n


def tile(conn, z: int, x: int, y: int, t0: datetime | None = None, t1: datetime | None = None) -> bytes:
    """One MVT tile, layer 'routes': features {match_id, mode, kind, t0, t1 (epoch s), km}."""
    tol = WORLD_M / (2 ** z) / EXTENT          # one tile pixel at this zoom: simplify to it, nothing visible is lost
    where, wargs = "", []
    if t0 is not None:
        where += " AND l.t1 >= %s"; wargs.append(t0)
    if t1 is not None:
        where += " AND l.t0 < %s"; wargs.append(t1)
    args = [z, x, y, tol, EXTENT, TILE_VER] + wargs + [tol] + wargs
    fwhere = where
    q = ("WITH b AS (SELECT ST_TileEnvelope(%s, %s, %s) AS env), "
         "f AS (SELECT l.match_id, l.mode, l.kind, extract(epoch FROM l.t0)::bigint AS t0, extract(epoch FROM l.t1)::bigint AS t1, "
         "l.km, ST_AsMVTGeom(ST_Simplify(" + _FLIGHT + ", %s), b.env, %s, 64, true) AS g "
         "FROM route_line l JOIN layer_match m ON m.id = l.match_id AND m.superseded_at IS NULL, b "
         "WHERE l.ver = %s AND l.geom && ST_Expand(b.env, 0)" + where + " "
         "UNION ALL SELECT NULL::bigint, 'flight', 'straight', extract(epoch FROM l.t0)::bigint, extract(epoch FROM l.t1)::bigint, "
         "l.km, ST_AsMVTGeom(ST_Simplify(ST_Transform(ST_Segmentize(ST_Transform(l.geom, 4326)::geography, " + str(FLIGHT_STEP_M)
         + ")::geometry, 3857), " + "%s), b.env, " + str(EXTENT) + ", 64, true) "
         "FROM route_flight l JOIN layer_seg sg ON sg.id = l.seg_id AND sg.superseded_at IS NULL, b "
         "WHERE true" + fwhere + ") "
         "SELECT ST_AsMVT(f, 'routes', " + str(EXTENT) + ", 'g') FROM f WHERE g IS NOT NULL")
    r = conn.execute(q, args).fetchone()
    return bytes(r[0]) if r and r[0] else b""


def bounds(conn, t0: datetime | None = None, t1: datetime | None = None) -> list | None:
    """[[south, west], [north, east]] of the live routes in a time range (for 'fit')."""
    where, args = "", []
    if t0 is not None:
        where += " AND l.t1 >= %s"; args.append(t0)
    if t1 is not None:
        where += " AND l.t0 < %s"; args.append(t1)
    r = conn.execute("SELECT ST_YMin(e), ST_XMin(e), ST_YMax(e), ST_XMax(e) FROM (SELECT ST_Extent(ST_Transform(l.geom, 4326)) e "
                     "FROM route_line l JOIN layer_match m ON m.id = l.match_id AND m.superseded_at IS NULL "
                     "WHERE l.ver = %s AND (l.kind <> 'straight' OR l.mode <> 'flight')" + where + ") s", [TILE_VER] + args).fetchone()
    return [[r[0], r[1]], [r[2], r[3]]] if r and r[0] is not None else None
