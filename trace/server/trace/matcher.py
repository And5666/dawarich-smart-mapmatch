"""Map matcher: look at matched journeys and correct them. Everything is append-only: an edit is a new
match_edit row (kinds in match.py: mode, keep_gap, force_gap, route_gap, strength, snap, split, fix_flag, fix_move,
checked, lock, recalc, revert_gps, drawn: a clicked-in line for a stretch), undo is a 'revoke' row, excluding a fix
is a point_flag row. A write matches that one journey again in the same request (the engine takes under a second for
one journey) and answers with the new detail, so the page redraws at once. Anything the request cannot finish is
still queued for the background pass: the row is recorded either way, and each write also queues a `dirty` row.

Reads: GET /api/matcher/journeys, /journeys/{id}, /journeys/{id}/edits, /journeys/{id}/export.{gpx|geojson}.
Writes (POST, behind guard.write_guard): /journeys/{id}/mode|split|gap|strict|snap|fixes|move|checked|lock|draw|undo|revert|recalculate.
"""
from __future__ import annotations

import asyncio
import json
import time
from datetime import date, datetime, timedelta, timezone
from xml.sax.saxutils import escape

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import Response
from psycopg.types.json import Jsonb

from . import db, edits, layers, match
from .config import TZ
from .events import event
from .guard import json_body, write_guard
from .places import Bad, Missing

router = APIRouter(prefix="/api/matcher")

MODES = ("walk", "cycle", "drive", "train", "raw")
MAX_RANGE_DAYS = 400
MAX_FIXES = 20000
SOURCE = "matcher"
FLAGS = ("straight", "unlinked", "dropped", "low", "unchecked", "edited", "locked", "queued", "nomap")
QUALITY_KEYS = ("unsure_frac", "raw_frac", "p95", "gap_m", "no_map_frac", "detour_line_m", "detour_hop_m")   # what the list needs to sort and say why
IMMEDIATE_SECS = 8.0        # one journey takes well under a second; past this the background pass finishes the job
NO_REMATCH = ("checked", "lock")     # recorded for the history, but they do not change the drawn line


# ------------------------------------------------------------------ helpers
def _json(o, status: int = 200) -> Response:
    return Response(db.dumps(o), status_code=status, media_type="application/json")


def _run(fn):
    def go():
        try:
            with db.pool().connection() as conn:
                return fn(conn)
        except Bad as e:
            raise HTTPException(400, str(e))
        except Missing as e:
            raise HTTPException(404, str(e))
    return run_in_threadpool(go)


def needs_review(q: dict) -> bool:
    """Port of the mapmatch portal's rule (portal/trips.py): lots of guessing, a far-off fix, or a long loop."""
    if not q or q.get("no_map_frac", 0) >= 0.25:
        return False
    doubt = q["unsure_frac"] if "unsure_frac" in q else q.get("raw_frac", 0)
    way_round = (q.get("detour_line_m", 0) - q.get("detour_hop_m", 0) >= 300
                 and q.get("detour_line_m", 0) >= 2.5 * max(q.get("detour_hop_m", 0), 30))
    return bool(doubt > 0.15 or q.get("p95", 0) > 60 or way_round)


def piece_kind(p: dict) -> str:
    """What the page calls a piece: the engine's kind, except a straight join it left unconnected is 'unlinked'."""
    return "unlinked" if p.get("u") else p["kind"]


COLS = "id, t0, t1, status, engine, ver, n_in, km, modes, quality, error, result, secs, built_at, seg_ids"
KEYS = ("id", "t0", "t1", "status", "engine", "ver", "n_in", "km", "modes", "quality", "error", "result", "secs", "built_at", "seg_ids")


def _get(conn, jid: int) -> dict:
    """The live result for journey id `jid`. Every edit makes the next run store a new layer_match row (the old one is
    superseded, never deleted), so an id the page still holds is followed to the live row that now covers its start; a
    journey that no longer exists (it became a stay) is 404."""
    r = conn.execute("SELECT %s, superseded_at FROM layer_match WHERE id = %%s" % COLS, (jid,)).fetchone()
    if r and r[-1] is None:
        return dict(zip(KEYS, r))
    if r:
        n = conn.execute("SELECT %s FROM layer_match WHERE superseded_at IS NULL AND t0 <= %%s AND t1 >= %%s "
                         "ORDER BY abs(extract(epoch FROM t0 - %%s)), id DESC LIMIT 1" % COLS, (r[2], r[1], r[1])).fetchone()
        if n:
            return dict(zip(KEYS, n))
    raise Missing("no such journey")


def _epoch(t) -> float:
    return t.timestamp()


def history(conn, t0: datetime, t1: datetime) -> list[dict]:
    """Every match_edit row touching [t0, t1], oldest first, with `revoked` (by which row) on withdrawn ones."""
    rows = conn.execute("SELECT id, t0, t1, kind, value, source, created_at FROM match_edit "
                        "WHERE t0 <= %s AND t1 >= %s ORDER BY id", (t1 + timedelta(seconds=1), t0)).fetchall()
    # (+1 s: the first half of a split ends one second before the cut, which is still its edit)
    # a revoke row carries the span of the edit it withdraws, so it overlaps whenever its target does
    by = {}
    for i, a, b, k, v, s, c in rows:
        if k == "revoke":
            by[int((v or {}).get("id", -1))] = i
    return [{"id": i, "t0": a, "t1": b, "kind": k, "value": v, "source": s, "created_at": c, "revoked_by": by.get(i)}
            for i, a, b, k, v, s, c in rows]


def state_of(hist: list[dict], built_at) -> dict:
    live = [h for h in hist if h["kind"] != "revoke" and h["revoked_by"] is None]

    def last(kind):
        x = [h for h in live if h["kind"] == kind]
        return x[-1] if x else None
    ck, lk, st, sn = last("checked"), last("lock"), last("strength"), last("snap")
    changing = [h for h in hist if h["kind"] != "checked"]        # rows (and revokes) that make the engine run again
    return {"checked": bool(ck and (ck["value"] or {}).get("checked", True)),
            "locked": bool(lk and (lk["value"] or {}).get("locked", True)),
            "strict": bool(st and (st["value"] or {}).get("strength") == "strict"),
            "snap": bool(sn and (sn["value"] or {}).get("snap", True)),
            "reverted": any(h["kind"] == "revert_gps" for h in live),
            "edits": len([h for h in live if h["kind"] not in ("checked", "lock", "recalc")]),
            "queued": any(h["created_at"] > built_at for h in changing if h["kind"] != "lock") if built_at else False}


def _time(v, field):
    t = edits._time(v, field)
    return t if t.tzinfo else t.replace(tzinfo=timezone.utc)


def _span(j: dict, b: dict, whole_ok: bool = False) -> tuple[datetime, datetime]:
    """The time range of an edit: t0/t1 inside the journey. Without them (and whole_ok) the whole journey."""
    if "t0" not in b and "t1" not in b and whole_ok:
        return j["t0"], j["t1"]
    a, z = _time(b.get("t0"), "t0"), _time(b.get("t1"), "t1")
    if z <= a:
        raise Bad("t1 must be after t0")
    slack = timedelta(seconds=2)
    if a < j["t0"] - slack or z > j["t1"] + slack:
        raise Bad("that range is outside the journey")
    return max(a, j["t0"]), min(z, j["t1"])


def _piece_span(j: dict, b: dict) -> tuple[datetime, datetime]:
    """Either t0/t1, or piece: the index of a drawn piece (its first and last time)."""
    if "piece" in b:
        ps = (j["result"] or {}).get("pieces") or []
        n = b["piece"]
        if not isinstance(n, int) or isinstance(n, bool) or not 0 <= n < len(ps):
            raise Bad("no such piece")
        c = ps[n].get("c") or []
        if len(c) < 2 or c[-1][2] <= c[0][2]:
            raise Bad("that piece has no time span")
        return _span(j, {"t0": c[0][2], "t1": c[-1][2]})
    return _span(j, b)


def add_edit(conn, j: dict, kind: str, t0, t1, value, why: str) -> int:
    """Append one match_edit row and queue the layers job (which starts trace-match). Commits."""
    eid = conn.execute("INSERT INTO match_edit(t0, t1, kind, value, source) VALUES (%s,%s,%s,%s,%s) RETURNING id",
                       (t0, t1, kind, Jsonb(value) if value is not None else None, SOURCE)).fetchone()[0]
    conn.execute("INSERT INTO dirty(t0, t1, reason) VALUES (%s,%s,%s)", (t0, t1, "matcher " + why))
    conn.commit()
    event("edit", what="matcher", edit_kind=kind, journey=j["id"], edit=eid)
    return eid


# ------------------------------------------------------------------ reads
def list_journeys(conn, start: date, end: date, mode: str | None, status: str | None, flag: str | None, limit: int) -> dict:
    if end < start:
        raise Bad("end before start")
    if (end - start).days > MAX_RANGE_DAYS:
        raise Bad("at most %d days" % MAX_RANGE_DAYS)
    if status and status not in ("ok", "raw", "failed"):
        raise Bad("status must be ok, raw or failed")
    if flag and flag not in FLAGS:
        raise Bad("flag must be one of %s" % ", ".join(FLAGS))
    if mode and mode not in MODES + ("flight", "unknown"):
        raise Bad("unknown mode")
    t0, t1 = layers.local_day(start)[0], layers.local_day(end)[1]
    cur = conn.execute("""
        SELECT m.id, m.t0, m.t1, m.status, m.n_in, m.km, m.modes, m.quality, m.error, m.built_at,
               coalesce((m.result->>'dropped')::int, 0),
               (SELECT count(*) FROM jsonb_array_elements(coalesce(m.result->'pieces', '[]')) p
                 WHERE p->>'kind' = 'straight' AND p->>'u' IS NULL),
               (SELECT count(*) FROM jsonb_array_elements(coalesce(m.result->'pieces', '[]')) p WHERE p->>'u' IS NOT NULL),
               (SELECT count(*) FROM jsonb_array_elements(coalesce(m.result->'pieces', '[]')) p)
          FROM layer_match m WHERE m.superseded_at IS NULL AND m.t1 >= %s AND m.t0 < %s
           AND (%s::text IS NULL OR m.status = %s) AND (%s::text IS NULL OR m.modes ? %s::text)
         ORDER BY m.t0 DESC LIMIT %s""", (t0, t1, status, status, mode, mode, limit + 1))
    rows = cur.fetchall()
    more = len(rows) > limit
    rows = rows[:limit]
    edit_rows = conn.execute("SELECT id, t0, t1, kind, value, source, created_at FROM match_edit WHERE t0 <= %s AND t1 >= %s ORDER BY id",
                             (max([r[2] for r in rows] or [t1]), min([r[1] for r in rows] or [t0]))).fetchall() if rows else []
    revoked = {int((v or {}).get("id", -1)) for _, _, _, k, v, _, _ in edit_rows if k == "revoke"}
    out = []
    for r in rows:
        (jid, a, b, st, n_in, km, modes, q, err, built, dropped, n_str, n_unl, n_pc) = r
        hist = [{"id": i, "kind": k, "value": v, "created_at": c, "revoked_by": 1 if i in revoked else None}
                for i, ea, eb, k, v, _s, c in edit_rows if ea <= b + timedelta(seconds=1) and eb >= a]
        s = state_of(hist, built)
        # Kept as recorded ("raw") is not by itself a doubt: a dense watch/phone track is kept as recorded on purpose,
        # and a place with no map has its own flag. Its guessing, far fixes and loops are judged like any other
        # (on real data 37 of 45 'need a look' were good watch rides).
        low = needs_review(q or {}) or st == "failed"
        item = {"id": jid, "t0": a, "t1": b, "status": st, "km": km, "modes": modes or {}, "n_in": n_in, "error": err,
                "pieces": n_pc, "straight": n_str, "unlinked": n_unl, "dropped": dropped, "low_quality": low,
                "built_at": built, "q": {k: (q or {})[k] for k in QUALITY_KEYS if k in (q or {})}, **s}
        item["flags"] = [f for f, on in (("straight", n_str > 0), ("unlinked", n_unl > 0), ("dropped", dropped > 0), ("low", low),
                                         ("unchecked", not s["checked"] and (low or n_str > 0 or n_unl > 0)),
                                         ("edited", s["edits"] > 0), ("locked", s["locked"]), ("queued", s["queued"]),
                                         ("nomap", (q or {}).get("no_map_frac", 0) >= 0.25)) if on]
        if flag and flag not in item["flags"]:
            continue
        out.append(item)
    return {"start": start.isoformat(), "end": end.isoformat(), "count": len(out), "truncated": more, "journeys": out}


def fixes_of(conn, j: dict) -> dict:
    """The GPS fixes of a journey as L1 sees them: kept, or left out with the reason (acc, dubious, dup, still, jump,
    jitter, or excluded = turned off by hand), with the position the user moved them to and a moved flag:
    [[id, epoch s, lat, lon, acc, speed, kept 1/0, reason, moved 1/0]]"""
    a, b = j["t0"], j["t1"] + timedelta(seconds=1)
    raw = layers.load(conn, a - layers.PAD, b + layers.PAD)
    why: dict = {}
    kept, _out = layers.l1(raw, why)
    lo, hi = _epoch(a), _epoch(b)
    rows = [[f["id"], f["t"], f["lat"], f["lon"], f["acc"], f["speed"], 1, None] for f in kept if lo <= f["t"] < hi]
    rows += [[f["id"], f["t"], f["lat"], f["lon"], f["acc"], f["speed"], 0, why.get(f["id"], "dropped")]
             for f in raw if f["id"] in why and lo <= f["t"] < hi]
    cur = conn.execute("""SELECT f.id, extract(epoch FROM f.ts)::float8, f.lat, f.lon, f.acc, f.speed
                            FROM fix f JOIN excluded_fix x ON x.fix_id = f.id WHERE f.ts >= %s AND f.ts < %s""", (a, b))
    rows += [[i, t, la, lo_, ac, sp, 0, "excluded"] for i, t, la, lo_, ac, sp in cur.fetchall()]
    moves = match.fix_moves(match.live_edits(conn))
    for r in rows:
        m = moves.get(r[0])
        if m:
            r[2], r[3] = m
        r.append(1 if m else 0)
    rows.sort(key=lambda r: (r[1], r[0]))
    reasons: dict = {}
    for r in rows:
        if not r[6]:
            reasons[r[7]] = reasons.get(r[7], 0) + 1
    return {"fixes": rows[:MAX_FIXES], "truncated": len(rows) > MAX_FIXES, "kept": sum(r[6] for r in rows), "left_out": reasons}


def detail(conn, jid: int) -> dict:
    j = _get(conn, jid)
    hist = history(conn, j["t0"], j["t1"])
    pieces = (j["result"] or {}).get("pieces") or []
    for p in pieces:
        p["kind"] = piece_kind(p)
        p.pop("u", None)
    st = state_of(hist, j["built_at"])
    fx = fixes_of(conn, j)
    return {"id": j["id"], "t0": j["t0"], "t1": j["t1"], "status": j["status"], "engine": j["engine"], "km": j["km"],
            "modes": j["modes"] or {}, "n_in": j["n_in"], "error": j["error"], "built_at": j["built_at"], "secs": j["secs"],
            "quality": j["quality"] or {}, "low_quality": needs_review(j["quality"] or {}) or j["status"] in ("raw", "failed"),
            "dropped": (j["result"] or {}).get("dropped", 0), "pieces": pieces, **st, "history": hist, **fx}


def export(conn, jid: int, fmt: str) -> tuple[str, str, str]:
    """(body, media type, file name) of the drawn line: every piece except the ones the engine left unlinked."""
    if fmt not in ("gpx", "geojson"):
        raise Bad("format must be gpx or geojson")
    j = _get(conn, jid)
    pieces = [p for p in (j["result"] or {}).get("pieces") or [] if not p.get("u") and p["kind"] != "stay" and len(p.get("c") or []) > 1]
    if not pieces:
        raise Missing("this journey has no drawn line")
    name = "trace-journey-%d" % jid
    iso = lambda t: datetime.fromtimestamp(t, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    if fmt == "geojson":
        feats = [{"type": "Feature", "properties": {"kind": p["kind"], "mode": p["mode"], "km": p["km"], "t0": iso(p["c"][0][2]),
                                                    "t1": iso(p["c"][-1][2])},
                  "geometry": {"type": "LineString", "coordinates": [[c[1], c[0]] for c in p["c"]]}} for p in pieces]
        return json.dumps({"type": "FeatureCollection", "features": feats}), "application/geo+json", name + ".geojson"
    out = ['<?xml version="1.0" encoding="UTF-8"?>\n<gpx version="1.1" creator="Trace" xmlns="http://www.topografix.com/GPX/1/1">\n'
           '<metadata><name>%s</name></metadata>\n<trk><name>%s</name>\n' % (escape(name), escape(name))]
    for p in pieces:
        out.append("<trkseg><!-- %s %s -->\n" % (escape(p["kind"]), escape(p["mode"])))
        out += ['<trkpt lat="%.6f" lon="%.6f"><time>%s</time></trkpt>\n' % (c[0], c[1], iso(c[2])) for c in p["c"]]
        out.append("</trkseg>\n")
    out.append("</trk>\n</gpx>\n")
    return "".join(out), "application/gpx+xml", name + ".gpx"


# ------------------------------------------------------------------ writes
def _bool(b: dict, key: str) -> bool:
    v = b.get(key, True)
    if not isinstance(v, bool):
        raise Bad("%s must be true or false" % key)
    return v


def set_mode(conn, jid: int, b: dict) -> dict:
    j = _get(conn, jid)
    mode = b.get("mode")
    if mode not in MODES:
        raise Bad("mode must be one of %s" % ", ".join(MODES))
    a, z = _piece_span(j, b)
    return {"edit": add_edit(conn, j, "mode", a, z, {"mode": mode}, "mode")}


def split(conn, jid: int, b: dict) -> dict:
    j = _get(conn, jid)
    at = _time(b.get("at"), "at")
    if not j["t0"] + timedelta(seconds=30) < at < j["t1"] - timedelta(seconds=30):
        raise Bad("split somewhere inside the journey (not within 30 s of an end)")
    at = at.replace(microsecond=0)
    return {"edit": add_edit(conn, j, "split", at, at, None, "split")}


def gap(conn, jid: int, b: dict) -> dict:
    j = _get(conn, jid)
    action = b.get("action")
    kind = {"keep": "keep_gap", "force": "force_gap", "route": "route_gap"}.get(action)
    if not kind:
        raise Bad("action must be keep, force or route")
    a, z = _piece_span(j, b)
    return {"edit": add_edit(conn, j, kind, a, z, None, kind)}


def strict(conn, jid: int, b: dict) -> dict:
    j = _get(conn, jid)
    on = _bool(b, "strict")
    return {"edit": add_edit(conn, j, "strength", j["t0"], j["t1"], {"strength": "strict" if on else "fill"}, "strength")}


def snap(conn, jid: int, b: dict) -> dict:
    """snap true: match detailed (watch) tracks to the map too; false: keep them as recorded (the engine's default)."""
    j = _get(conn, jid)
    return {"edit": add_edit(conn, j, "snap", j["t0"], j["t1"], {"snap": _bool(b, "snap")}, "snap")}


def flag_fixes(conn, jid: int, b: dict) -> dict:
    """Exclude / bring back fixes (edits.exclude: point_flag rows, one dirty row). A fix_flag row in the history makes the
    next match run look at this journey and lets undo put the fixes back."""
    j = _get(conn, jid)
    ids, flag = b.get("ids"), b.get("excluded")
    if isinstance(ids, list) and ids and all(isinstance(i, int) and not isinstance(i, bool) for i in ids):
        found = conn.execute("SELECT count(*) FROM fix WHERE id = ANY(%s) AND ts >= %s AND ts < %s",
                             (ids, j["t0"], j["t1"] + timedelta(seconds=1))).fetchone()[0]
        if found != len(set(ids)):
            raise Bad("some of those fixes are not in this journey")
    r = edits.exclude(conn, b)                                    # validates ids/flag, commits
    eid = add_edit(conn, j, "fix_flag", j["t0"], j["t1"], {"ids": sorted(set(ids)), "excluded": flag}, "fixes")
    return {"edit": eid, **r}


def checked(conn, jid: int, b: dict) -> dict:
    j = _get(conn, jid)
    return {"edit": add_edit(conn, j, "checked", j["t0"], j["t1"], {"checked": _bool(b, "checked")}, "checked")}


def lock(conn, jid: int, b: dict) -> dict:
    j = _get(conn, jid)
    return {"edit": add_edit(conn, j, "lock", j["t0"], j["t1"], {"locked": _bool(b, "locked")}, "lock")}


def revert(conn, jid: int, b: dict) -> dict:
    """Plain GPS: nothing snapped to the map, the watch's and the hand-set modes dropped over the journey."""
    j = _get(conn, jid)
    return {"edit": add_edit(conn, j, "revert_gps", j["t0"], j["t1"], None, "revert")}


def recalculate(conn, jid: int, b: dict) -> dict:
    """Queue it: a recalc row changes the input hash (so the journey is matched again) and a dirty row starts the chain."""
    j = _get(conn, jid)
    return {"edit": add_edit(conn, j, "recalc", j["t0"], j["t1"], None, "recalculate")}


DRAW_NEAR_M = 300          # a drawn point must be this close to a recorded fix of the stretch
DRAW_POINTS = (2, 200)


def draw(conn, jid: int, b: dict) -> dict:
    """Draw this stretch: the fixes between t0 and t1 are replaced by the clicked points (match.drawn_fixes) and drawn
    as recorded, joined to the matched line either side. Survives every re-match until undone (revoke row)."""
    j = _get(conn, jid)
    a, z = _span(j, b)
    pts = b.get("points")
    if not isinstance(pts, list) or not DRAW_POINTS[0] <= len(pts) <= DRAW_POINTS[1]:
        raise Bad("points must be a list of %d to %d [lat, lon] pairs" % DRAW_POINTS)
    clean = []
    for p in pts:
        if (not isinstance(p, (list, tuple)) or len(p) != 2 or any(isinstance(x, bool) or not isinstance(x, (int, float)) for x in p)
                or not (-90 <= p[0] <= 90 and -180 <= p[1] <= 180) or p[0] != p[0] or p[1] != p[1]):
            raise Bad("each point must be [lat, lon]")
        clean.append([round(float(p[0]), 6), round(float(p[1]), 6)])
    secs = (z - a).total_seconds()
    if secs < len(clean) - 1:
        raise Bad("that stretch is too short for %d points" % len(clean))
    lo, hi = _epoch(a), _epoch(z)
    near = [f for f in match.journey_fixes(conn, j) if lo <= f["t"] <= hi]
    if not near:
        raise Bad("there are no recorded fixes in that stretch to draw from")
    for p in clean:
        if min(layers.dist((p[0], p[1]), (f["lat"], f["lon"])) for f in near) > DRAW_NEAR_M:
            raise Bad("a point is more than %d m from where you were recorded in that stretch" % DRAW_NEAR_M)
    live = [h for h in history(conn, j["t0"], j["t1"]) if h["kind"] == "drawn" and h["revoked_by"] is None]
    if any(h["t0"] < z and a < h["t1"] for h in live):
        raise Bad("that stretch overlaps one you already drew: undo that drawing first")
    return {"edit": add_edit(conn, j, "drawn", a, z, {"t0": lo, "t1": hi, "points": clean}, "drawn")}


def move(conn, jid: int, b: dict) -> dict:
    """Move one fix to where it really was (append-only match_edit 'fix_move'; the raw fix row is never changed).
    The journey's fixes are overridden when it is matched, so the raw trace and the line follow the correction,
    and undo is the usual revoke row."""
    j = _get(conn, jid)
    fid, lat, lon = b.get("fix_id"), b.get("lat"), b.get("lon")
    if not isinstance(fid, int) or isinstance(fid, bool):
        raise Bad("fix_id must be an integer")
    if any(isinstance(v, bool) or not isinstance(v, (int, float)) or v != v for v in (lat, lon)):
        raise Bad("lat and lon must be numbers")
    lat, lon = float(lat), float(lon)
    if not (-90 <= lat <= 90 and -180 <= lon <= 180):
        raise Bad("lat and lon must be a real position")
    row = conn.execute("SELECT ts FROM fix WHERE id = %s AND ts >= %s AND ts < %s",
                       (fid, j["t0"], j["t1"] + timedelta(seconds=1))).fetchone()
    if not row:
        raise Bad("that fix is not in this journey")
    t = row[0]
    if t.tzinfo is None:
        t = t.replace(tzinfo=timezone.utc)
    return {"edit": add_edit(conn, j, "fix_move", t, t, {"fix_id": fid, "lat": round(lat, 6), "lon": round(lon, 6)}, "fix moved")}


def undo(conn, jid: int, b: dict) -> dict:
    """Withdraw the latest edit on this journey that is still live (a revoke row; for excluded fixes also bring them back)."""
    j = _get(conn, jid)
    live = [h for h in history(conn, j["t0"], j["t1"]) if h["kind"] != "revoke" and h["revoked_by"] is None]
    if not live:
        raise Missing("nothing to undo")
    h = live[-1]
    if h["kind"] == "fix_flag" and h["value"]:
        edits.exclude(conn, {"ids": h["value"]["ids"], "excluded": not h["value"]["excluded"]})
    eid = add_edit(conn, j, "revoke", h["t0"], h["t1"], {"id": h["id"]}, "undo")
    return {"edit": eid, "undone": h["id"], "kind": h["kind"]}


WRITES = {"mode": set_mode, "split": split, "gap": gap, "strict": strict, "snap": snap, "fixes": flag_fixes, "move": move,
          "checked": checked, "lock": lock, "draw": draw, "undo": undo, "revert": revert, "recalculate": recalculate}


# ------------------------------------------------------------------ match this journey now
def _match_one(conn, jid: int) -> dict:
    """Match the journey again in this request, with the same steps match.run() takes for one journey: the stored
    matching defaults, the live edits (mode, gaps, strength, snap, revert, drawn lines, fix moves), the activities,
    the stops and the input hash. Every journey now overlapping the old row is matched (a split edit makes two), the
    old live rows are superseded only when the engine answered. A failure leaves the old line alone, so the background
    pass can finish the job. Runs in a threadpool; returns {"ok", "matched", "error", "secs"}."""
    from . import jobs
    jobs.install()                               # idempotent; makes the stored defaults apply to this match too
    settings = jobs.match_settings(conn)
    previous = getattr(jobs._context, "settings", None)
    jobs._context.settings = settings
    try:
        j = _get(conn, jid)
        edits = match.live_edits(conn)
        segs = match.live_segments(conn)
        js = match.journeys(segs, [e[0] for e in edits if e[2] == "split"])
        targets = [x for x in js if x["t0"] <= j["t1"] and j["t0"] <= x["t1"]]
        if not targets:
            return {"ok": False, "matched": 0, "error": "that journey is no longer one move", "secs": None}
        acts = layers.activities(conn, None)
        api = jobs._EngineDefaults(match.engine(), settings)
        ev = api.ENGINE_VERSION
        done, skipped, errors, secs = 0, 0, [], []
        for target in targets:
            a, b = _epoch(target["t0"]), _epoch(target["t1"])
            ov, opts, why = match.overrides_and_options(
                a, b, [x for x in acts if x[0] <= b and a <= x[1]], [e for e in edits if e[0] <= b and a <= e[1]])
            if opts.get("_lock"):
                skipped += 1                      # locked by hand: matched again only when unlocked
                continue
            stops = match.stops_for(segs, target)
            if stops:
                opts["stops"] = stops
            fixes = match.journey_fixes(conn, target, edits)
            drawn = opts.get("_drawn")
            if drawn:
                fixes = match.drawn_fixes(fixes, drawn)
            opts = match.phone_snap(opts, fixes)
            h = match.input_hash(ev, fixes, ov, opts)
            t0 = time.time()
            try:
                out = api.match_trip(match.to_points(fixes), ov or None,
                                     {k: v for k, v in opts.items() if k[0] != "_"} or None)
                row = {"n_in": len(fixes), "error": None, "quality": None}
                row.update(match.compact(out, drawn))
                q = dict(out.get("quality") or {})
                q["inputs"] = why
                if drawn:
                    q["drawn"] = [{"id": d["id"], "t0": d["t0"], "t1": d["t1"]} for d in drawn]
                row["quality"] = q
                row["secs"] = round(time.time() - t0, 2)
                with conn.cursor() as cur:
                    old = [m["id"] for m in match.live_matches(conn)
                           if m["t0"] <= target["t1"] and target["t0"] <= m["t1"]]
                    if old:
                        cur.execute("UPDATE layer_match SET superseded_at = now() WHERE id = ANY(%s) AND superseded_at IS NULL", (old,))
                    cur.execute("INSERT INTO layer_match(t0, t1, seg_ids, input_hash, engine, ver, status, n_in, km, modes, quality, "
                                "error, result, secs) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id",
                                (target["t0"], target["t1"], target["seg_ids"], h, ev, match.L3_VER, row["status"], row["n_in"],
                                 row.get("km"), Jsonb(row.get("modes")), Jsonb(row.get("quality")), row["error"],
                                 Jsonb(row.get("result")), row["secs"]))
                conn.commit()
                done += 1
                secs.append(row["secs"])
            except Exception as e:               # Valhalla down / engine bug: leave the old line, the next run retries
                conn.rollback()
                errors.append("%s: %s" % (type(e).__name__, str(e)[:300]))
                if len(errors) >= 3:
                    break
        if not done and skipped == len(targets):
            return {"ok": False, "matched": 0, "error": "this journey is locked, so it was not matched again", "secs": None}
        return {"ok": done > 0, "matched": done, "error": "; ".join(errors)[:300] or None,
                "secs": round(sum(secs), 2) if secs else None}
    except Exception as e:
        conn.rollback()
        return {"ok": False, "matched": 0, "error": "%s: %s" % (type(e).__name__, str(e)[:300]), "secs": None}
    finally:
        jobs._context.settings = previous


def _attempt_match(jid: int) -> dict:
    """Run _match_one on its own pooled connection; never raises, so a saved edit always gets an answer."""
    try:
        with db.pool().connection() as conn:
            return _match_one(conn, jid)
    except Exception as e:
        return {"ok": False, "matched": 0, "error": "%s: %s" % (type(e).__name__, str(e)[:300]), "secs": None}


# ------------------------------------------------------------------ routes
def _day(v: str | None, name: str, default: date) -> date:
    if not v:
        return default
    try:
        return date.fromisoformat(v)
    except ValueError:
        raise HTTPException(400, "bad %s" % name)


@router.get("/journeys")
async def get_journeys(start: str | None = None, end: str | None = None, mode: str | None = None, status: str | None = None,
                       flag: str | None = None, limit: int = Query(default=300, ge=1, le=1000)):
    today = datetime.now(TZ).date()
    e = _day(end, "end", today)
    s = _day(start, "start", e - timedelta(days=30))
    return _json(await _run(lambda c: list_journeys(c, s, e, mode or None, status or None, flag or None, limit)))


@router.get("/journeys/{jid}")
async def get_journey(jid: int):
    return _json(await _run(lambda c: detail(c, jid)))


@router.get("/journeys/{jid}/edits")
async def get_edits(jid: int):
    def go(c):
        j = _get(c, jid)
        return {"history": history(c, j["t0"], j["t1"])}
    return _json(await _run(go))


@router.get("/journeys/{jid}/export.{fmt}")
async def get_export(jid: int, fmt: str):
    body, media, name = await _run(lambda c: export(c, jid, fmt))
    return Response(body, media_type=media, headers={"Content-Disposition": 'attachment; filename="%s"' % name})


def _write_route(name: str, fn):
    async def post(jid: int, request: Request):
        b = await json_body(request)
        out = await _run(lambda c: fn(c, jid, b))
        # Match the journey again in this request, so the page can redraw at once. Checked/locked do not change the
        # line; a batch "match these again" passes queue=true and leaves each one to the background pass.
        want = name not in NO_REMATCH
        if name == "undo":
            want = out.get("kind") not in NO_REMATCH
        if b.get("queue") is True:
            want = False
        matched = {"attempted": want, "ok": False, "matched": 0, "error": None, "secs": None}
        if want:
            try:
                matched.update(await asyncio.wait_for(run_in_threadpool(_attempt_match, jid), timeout=IMMEDIATE_SECS))
            except asyncio.TimeoutError:
                matched["error"] = "the match is taking too long; the next match run will finish it"
            except Exception as e:
                matched["error"] = "%s: %s" % (type(e).__name__, str(e)[:200])
        try:
            d = await _run(lambda c: detail(c, jid))
        except HTTPException:
            d = None                    # a split/journey that changed shape: the page reloads and follows it
        return _json({**out, "detail": d, "matched": matched}, 201)
    router.post("/journeys/{jid}/" + name, dependencies=[Depends(write_guard)])(post)


for _n, _f in WRITES.items():
    _write_route(_n, _f)
