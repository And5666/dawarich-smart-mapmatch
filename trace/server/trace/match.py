"""Trace L3: matched journeys. The mapmatch engine (../mapmatch/engine in this repo) on each move.

A journey is every trip leg and gap between two stays in L2 (layer_seg), from the last fix of one stay to
the first fix of the next, so the engine sees the whole move and labels modes itself. Its input is the L1
track for that span. Ground truth and corrections go in as the engine's own overrides/options:
  * activities (activity table, e.g. from a sports watch): a ride forces "cycle", a hike "walk", over its span;
  * your edits (match_edit, append-only; a 'revoke' row withdraws one).
Each result is stored in layer_match with a hash of everything that went in; a journey is matched again
only when that hash changes (new fixes, an edit, a new engine or L3 version). Old rows get superseded_at,
never deleted. Valhalla down -> status 'failed', retried next run.

Without TRACE_VALHALLA_URL matching is off: each journey is stored as recorded (RecordedEngine), split into legs
by speed (walk / cycle / drive), so the map still draws every move.

    python -m trace.match --dirty            # what the background job runs
    python -m trace.match --all [--limit N]  # every journey (after an engine bump)
    python -m trace.match --day 2026-01-31   # print a local day's matched journeys (read-only)
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import time
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone

from . import layers

L3_VER = 3          # v2: straight joins count toward a mode only at that mode's speed; v3: flights (320 km/h)
SPLIT_GAP = timedelta(hours=3)     # a silence this long isn't one move: the journey ends there (sparse history
                                   # would glue days into one "journey" and the router times out on it)
OPEN_WAIT = timedelta(minutes=30)     # a journey still going is matched once it's been quiet this long
ACT_MODE = {"bike": "cycle", "walk": "walk"}   # layers.ACTIVITY_MODE value -> engine mode
BAND_MODE = {0: "walk", 1: "cycle", 2: "drive"}


class RecordedEngine:
    """Stand-in for the engine when no Valhalla is configured: the journey as recorded, one piece per speed leg."""
    ENGINE_VERSION = "recorded-1"

    @staticmethod
    def match_trip(points: list[dict], overrides=None, options=None) -> dict:
        pts = [{"t": p["timestamp"], "lat": p["lat"], "lon": p["lon"]} for p in points]
        if len(pts) < 2:
            return {"segments": []}
        pieces = []
        for a, b, band in layers.legs(pts):
            seg = pts[a:b + 1]
            mode = BAND_MODE[band]
            mid = (seg[0]["t"] + seg[-1]["t"]) / 2
            for o in overrides or []:
                if o["t0"] <= mid <= o["t1"] and o.get("mode"):
                    mode = o["mode"]
            km = sum(layers.dist((x["lat"], x["lon"]), (y["lat"], y["lon"])) for x, y in zip(seg, seg[1:])) / 1000
            pieces.append({"kind": "recorded", "mode": mode, "km": km,
                           "coords": [[x["lat"], x["lon"], x["t"]] for x in seg]})
        return {"segments": [{"mode": p["mode"], "pieces": [p]} for p in pieces], "quality": {"matched": False}}


def engine():
    """The mapmatch engine when TRACE_VALHALLA_URL is set, else RecordedEngine. Imported lazily."""
    from . import config
    if not config.VALHALLA_URL:
        return RecordedEngine
    from mapmatch.engine import api, valhalla
    valhalla.configure(config.VALHALLA_URL) if hasattr(valhalla, "configure") else None
    os.environ.setdefault("VALHALLA_URL", config.VALHALLA_URL)
    return api


# ------------------------------------------------------------ pure parts ----

def journeys(segs: list[dict], splits=()) -> list[dict]:
    """Live L2 rows (time order) -> [{t0, t1, seg_ids, open}] for every run of trips/gaps between stays.
    splits: epoch seconds where the user cut a journey in two (match_edit 'split'); the first half ends one second
    before the cut so the two share no fix (journey_fixes reads t0 .. t1 + 1 s)."""
    out, cur = [], None
    for s in segs:
        if s["kind"] == "stay" or (s["kind"] == "gap" and s["t1"] - s["t0"] > SPLIT_GAP):
            cur = None
            continue
        if cur is None:
            cur = {"t0": s["t0"], "t1": s["t1"], "seg_ids": [], "open": False}
            out.append(cur)
        cur["t1"] = max(cur["t1"], s["t1"])
        cur["seg_ids"].append(s["id"])
        cur["open"] = bool((s.get("info") or {}).get("open"))
    return _split(out, segs, splits) if splits else out


def _split(js: list[dict], segs: list[dict], splits) -> list[dict]:
    one = timedelta(seconds=1)
    out = []
    for j in js:
        cuts = sorted({datetime.fromtimestamp(c, timezone.utc) for c in splits
                       if j["t0"] < datetime.fromtimestamp(c, timezone.utc) < j["t1"]})
        if not cuts:
            out.append(j)
            continue
        edges = [j["t0"]] + cuts
        for n, a in enumerate(edges):
            b = edges[n + 1] - one if n + 1 < len(edges) else j["t1"]
            if b <= a:
                continue
            ids = [s["id"] for s in segs if s["id"] in j["seg_ids"] and s["t0"] <= b + one and a <= s["t1"]]
            out.append({"t0": a, "t1": b, "seg_ids": ids, "open": j["open"] and n + 1 == len(edges)})
    return out


def to_points(fixes: list[dict]) -> list[dict]:
    """L1 fixes -> the engine's normalised point dicts."""
    # course: the phone's own heading (Doppler), which a reflection off a wall barely moves; the engine
    # drops a walking fix 15 m+ to the side of the way it heads (engine 2.13.3).
    return [{"lat": f["lat"], "lon": f["lon"], "timestamp": int(f["t"]), "accuracy": f["acc"], "velocity": f["speed"],
             "course": f.get("course"), "altitude": None, "battery": None, "tracker_id": f["device"], "id": f["id"]}
            for f in fixes]


META_KINDS = ("split", "fix_flag", "checked")     # recorded for the history; the engine input changes through fixes/bounds
ENGINE_KINDS = ("mode", "keep_gap", "force_gap", "route_gap", "strength", "snap", "revert_gps", "recalc", "lock", "drawn")
DRAWN_ACC = 3.0            # metres: a drawn point is as exact as it was clicked
DRAWN_ID_BASE = 1000       # synthetic fix id = -(edit id * 1000 + n + 1): never collides with a real fix id (positive)


def overrides_and_options(t0: float, t1: float, acts, edits) -> tuple[list[dict], dict, list[str]]:
    """Activities [(a0, a1, type, id)] and live edits [(e0, e1, kind, value, id)] (epoch s) clipped to
    the journey -> (engine overrides, engine options, where each came from).
    Option keys starting with "_" are ours (run() strips them before the engine): they are in the input hash, so the
    journey is matched again, but the engine never sees them: _recalc (id of the latest "recalculate now"), _lock.
    'revert_gps' (Map matcher): nothing on the map is snapped (engine match_modes []), the activity's and the user's
    modes inside its span are dropped; edits made after it still count."""
    ov, opts, why = [], {}, []
    for a0, a1, typ, aid in acts:
        mode = ACT_MODE.get(layers.ACTIVITY_MODE.get(typ, ""))
        lo, hi = max(t0, a0), min(t1, a1)
        if mode and hi - lo >= 60:
            ov.append({"t0": int(lo), "t1": int(hi), "mode": mode})
            why.append("activity:%s" % aid)
    for e0, e1, kind, value, eid in edits:
        lo, hi = max(t0, e0), min(t1, e1)
        if hi < lo:
            continue
        why.append("edit:%s" % eid)
        if kind == "mode":
            ov = [o for o in ov if o["t1"] < lo or o["t0"] > hi]      # your edit beats the activity
            ov.append({"t0": int(lo), "t1": int(hi), "mode": (value or {}).get("mode")})
        elif kind in ("keep_gap", "force_gap", "route_gap"):
            opts.setdefault(kind + "s", []).append([int(lo), int(hi)])
        elif kind == "strength":
            opts["strength"] = (value or {}).get("strength", "fill")
        elif kind == "snap":
            opts["snap_recorded"] = bool((value or {}).get("snap", True))
        elif kind == "revert_gps":
            opts["match_modes"] = []
            ov = [o for o in ov if o["t1"] < lo or o["t0"] > hi]
        elif kind == "drawn":
            ov = [o for o in ov if o["t1"] < lo or o["t0"] > hi]      # what was drawn is drawn as recorded: nothing else covers it
            ov.append({"t0": int(lo), "t1": int(hi), "mode": "raw"})
            opts.setdefault("_drawn", []).append({"id": eid, "t0": lo, "t1": hi, "points": (value or {}).get("points") or []})
        elif kind == "recalc":
            opts["_recalc"] = eid
        elif kind == "fix_move":
            # a moved fix: the coordinates are applied in journey_fixes(); the edit goes into the options so the
            # input hash changes and the journey is matched again (run() strips "_" keys before the engine sees them)
            opts.setdefault("_fix_moves", []).append([eid, int((value or {}).get("fix_id", 0))])
        elif kind == "lock":
            if (value or {}).get("locked", True):
                opts["_lock"] = True
            else:
                opts.pop("_lock", None)
    ov.sort(key=lambda o: o["t0"])
    return ov, opts, why


def drawn_fixes(fixes: list[dict], drawn: list[dict]) -> list[dict]:
    """Swap the fixes inside each drawn stretch for the clicked points (accuracy 3 m, no speed or course), spread over
    [t0, t1] by distance along the clicks (strictly increasing whole seconds). Fix ids are negative and made from the
    edit id, so the input hash sees them. Later edits are applied after earlier ones (the later drawing wins)."""
    for d in sorted(drawn, key=lambda d: d["id"]):
        pts = d["points"]
        if len(pts) < 2:
            continue
        t0, t1 = d["t0"], d["t1"]
        inside = [f for f in fixes if t0 <= f["t"] <= t1]
        dev = inside[0]["device"] if inside else (fixes[0]["device"] if fixes else None)
        cum = [0.0]
        for a, b in zip(pts, pts[1:]):
            cum.append(cum[-1] + layers.dist((a[0], a[1]), (b[0], b[1])))
        total = cum[-1]
        ts, prev = [], None
        for n, c in enumerate(cum):
            frac = c / total if total > 0 else n / (len(pts) - 1)
            t = int(round(t0 + (t1 - t0) * frac))
            if prev is not None and t <= prev:
                t = prev + 1
            ts.append(prev := t)
        new = [{"id": -(d["id"] * DRAWN_ID_BASE + n + 1), "t": float(t), "lat": round(p[0], 6), "lon": round(p[1], 6),
                "acc": DRAWN_ACC, "speed": None, "course": None, "device": dev, "drawn": d["id"]}
               for n, (p, t) in enumerate(zip(pts, ts))]
        fixes = sorted([f for f in fixes if not t0 <= f["t"] <= t1] + new, key=lambda f: (f["t"], f["id"]))
    return fixes


def input_hash(engine_ver: str, fixes: list[dict], ov: list[dict], opts: dict) -> str:
    h = hashlib.sha1()
    h.update(json.dumps([L3_VER, engine_ver, ov, opts], sort_keys=True).encode())
    for f in fixes:
        h.update(b"%d," % f["id"])
    return h.hexdigest()


MODE_MAX_KMH = {"walk": 8.0, "cycle": 35.0, "drive": 160.0, "train": 250.0}


def straight_mode(mode: str, coords: list) -> str:
    """An unconnected straight join takes the mode of its neighbours in the engine, even when nobody could have
    gone that way at that speed (a 1,400 km jump between two cities came out as 'walk'). Keep the mode only if the
    speed fits it."""
    if len(coords) < 2:
        return mode
    km = layers.dist((coords[0][0], coords[0][1]), (coords[-1][0], coords[-1][1])) / 1000
    hours = max(coords[-1][2] - coords[0][2], 1) / 3600
    kmh = km / hours
    if km >= layers.FLIGHT_KM and kmh >= layers.FLIGHT_KMH:
        return "flight"
    return mode if kmh <= MODE_MAX_KMH.get(mode, 0) * 1.25 or km < 0.2 else "unknown"


def _drawn_modes(segs: list[dict], drawn: list[dict] | None) -> list[str | None]:
    """The mode each engine segment counts as. A drawn stretch is sent as mode "raw" (so the engine keeps the clicks
    as they are), but it was still walked or ridden: it takes the mode of the journey either side (before, else after)."""
    out: list[str | None] = [None] * len(segs)
    if not drawn:
        return out
    real = [i for i, s in enumerate(segs) if s.get("mode") not in ("raw", "stay", "unknown")]
    for i, s in enumerate(segs):
        if s.get("mode") != "raw":
            continue
        ts = [c[2] for p in s.get("pieces") or [] for c in p.get("coords") or []]
        if not ts or not any(min(ts) <= d["t1"] and d["t0"] <= max(ts) for d in drawn):
            continue
        before = [k for k in real if k < i]
        after = [k for k in real if k > i]
        k = before[-1] if before else after[0] if after else None
        if k is not None:
            out[i] = segs[k]["mode"]
    return out


def compact(res: dict, drawn: list[dict] | None = None) -> dict:
    """Engine result -> what layer_match keeps: drawn pieces (6 dp, whole seconds), mode km, status."""
    pieces, modes = [], defaultdict(float)
    segs = res.get("segments") or []
    as_mode = _drawn_modes(segs, drawn)
    for s, sm in zip(segs, as_mode):
        for p in s.get("pieces") or []:
            mode = sm or p.get("mode") or s["mode"]
            km = float(p.get("km") or 0.0)
            if p["kind"] == "straight":
                mode = straight_mode(mode, p.get("coords") or [])
            piece = {"mode": mode, "kind": p["kind"], "km": round(km, 3),
                     "c": [[round(c[0], 6), round(c[1], 6), int(round(c[2]))] for c in p.get("coords") or []]}
            if p.get("unlinked") and mode != "flight":
                piece["u"] = True        # the engine left it unconnected (across water / buildings, no way fits): counted, never drawn
            pieces.append(piece)
            if mode not in ("stay", "raw", "unknown"):
                modes[mode] += km
    kinds = {p["kind"] for p in pieces}
    status = "raw" if kinds <= {"recorded", "raw", "join", "stay", "straight"} else "ok"
    return {"status": status, "km": round(sum(modes.values()), 3), "modes": {k: round(v, 3) for k, v in modes.items()},
            "result": {"pieces": pieces, "dropped": len(res.get("dropped") or [])}}


# --------------------------------------------------------------- DB ----

def _epoch(x: datetime) -> float:
    return x.timestamp()


def live_segments(conn, since: datetime | None = None) -> list[dict]:
    q = "SELECT id, kind, t0, t1, info, lat, lon FROM layer_seg WHERE superseded_at IS NULL"
    args: list = []
    if since is not None:
        q += " AND t1 >= %s"; args.append(since)
    cur = conn.execute(q + " ORDER BY t0, id", args)
    return [dict(zip(("id", "kind", "t0", "t1", "info", "lat", "lon"), r)) for r in cur.fetchall()]


def stops_for(segs: list[dict], j: dict) -> dict:
    """The dots of the stays a journey leaves and reaches ({"start": [lat, lon], "end": [lat, lon]}, either may be
    missing): the engine joins the line to them (engine 2.13.3: lines that looked cut off)."""
    out = {}
    for s in segs:
        if s["kind"] != "stay" or s.get("lat") is None:
            continue
        if s["t1"] == j["t0"]:
            out["start"] = [round(s["lat"], 6), round(s["lon"], 6)]
        elif s["t0"] == j["t1"]:
            out["end"] = [round(s["lat"], 6), round(s["lon"], 6)]
    return out


def live_edits(conn) -> list[tuple]:
    rows = conn.execute("SELECT id, t0, t1, kind, value FROM match_edit ORDER BY id").fetchall()
    revoked = {int((v or {}).get("id", -1)) for _, _, _, k, v in rows if k == "revoke"}
    return [(_epoch(a), _epoch(b), k, v, i) for i, a, b, k, v in rows if k != "revoke" and i not in revoked]


def live_matches(conn) -> list[dict]:
    cur = conn.execute("SELECT id, t0, t1, input_hash, status, engine FROM layer_match WHERE superseded_at IS NULL")
    return [dict(zip(("id", "t0", "t1", "hash", "status", "engine"), r)) for r in cur.fetchall()]


def phone_snap(opts: dict, fixes: list[dict]) -> dict:
    """A journey logged only by phones is put on the map, even when the phone logs every few seconds.
    The engine keeps a dense, steady track exactly as recorded ('detailed'): right for the watch, wrong for a
    phone, whose fixes drift 5-15 m smoothly, so the line wanders through buildings (a phone app logging every few
    seconds made every walk look like that). The user's own Snap edit wins."""
    if "snap_recorded" not in opts and fixes and all(f.get("kind") == "phone" for f in fixes):
        return dict(opts, snap_recorded=True)
    return opts


def fix_moves(edits) -> dict[int, tuple[float, float]]:
    """Live fix_move edits -> {fix id: (lat, lon)}, the later edit winning. The raw fix row is never changed."""
    out: dict[int, tuple[float, float]] = {}
    for _e0, _e1, kind, value, _eid in edits or ():
        if kind != "fix_move" or not value:
            continue
        try:
            out[int(value["fix_id"])] = (float(value["lat"]), float(value["lon"]))
        except (KeyError, TypeError, ValueError):
            continue
    return out


def apply_fix_moves(fixes: list[dict], edits=None) -> list[dict]:
    """Override the coordinates of fixes the user moved (match_edit 'fix_move'). Only the fix dicts the journey is
    matched from change; fix.lat / fix.lon in the database stay append-only, and undo is a revoke row."""
    moves = fix_moves(edits)
    if not moves:
        return fixes
    return [dict(f, lat=moves[f["id"]][0], lon=moves[f["id"]][1]) if f["id"] in moves else f for f in fixes]


def journey_fixes(conn, j: dict, edits=None) -> list[dict]:
    kept, _ = layers.track(conn, j["t0"], j["t1"] + timedelta(seconds=1))
    return apply_fix_moves(kept, live_edits(conn) if edits is None else edits)


def state(conn) -> dict:
    r = conn.execute("SELECT v FROM job_state WHERE k = 'match'").fetchone()
    return r[0] if r else {}


def save_state(conn, v: dict) -> None:
    from psycopg.types.json import Jsonb
    conn.execute("INSERT INTO job_state(k, v) VALUES ('match', %s) ON CONFLICT (k) DO UPDATE SET v = EXCLUDED.v, "
                 "updated_at = now()", (Jsonb(v),))


def run(conn, mode: str = "dirty", limit: int | None = None, dry: bool = False, now: datetime | None = None,
        api=None, verbose: bool = False, start: datetime | None = None) -> dict:
    """Match the journeys that need it. mode 'dirty' (new fixes / new journeys / failed / old engine) or 'all'."""
    from psycopg.types.json import Jsonb
    api = api or engine()
    ev = api.ENGINE_VERSION
    now = now or datetime.now(timezone.utc)
    st = state(conn)
    top = conn.execute("SELECT coalesce(max(id), 0) FROM fix").fetchone()[0]
    since_fix = None
    if mode == "dirty" and st.get("fix_id") is not None:
        r = conn.execute("SELECT min(ts) FROM fix WHERE id > %s", (st["fix_id"],)).fetchone()
        since_fix = r[0]
    edits = live_edits(conn)
    segs = live_segments(conn)
    js = journeys(segs, [e[0] for e in edits if e[2] == "split"])
    live = live_matches(conn)
    by_bounds = {(m["t0"], m["t1"]): m for m in live}
    acts = layers.activities(conn, None)
    edit_top = conn.execute("SELECT coalesce(max(id), 0) FROM match_edit").fetchone()[0]
    # spans of edits made since the last run (a 'revoke' row carries the span of the edit it withdraws)
    edit_spans = [(_epoch(a), _epoch(b)) for a, b in conn.execute(
        "SELECT t0, t1 FROM match_edit WHERE id > %s", (st.get("edit_id", 0),)).fetchall()]

    def wanted(j) -> bool:
        if mode == "all" or st.get("engine") != ev or st.get("ver") != L3_VER:
            return True
        m = by_bounds.get((j["t0"], j["t1"]))
        if m is None or m["status"] == "failed" or m["engine"] != ev:
            return True
        if since_fix is not None and j["t1"] >= since_fix - layers.PAD:
            return True
        a, b = _epoch(j["t0"]), _epoch(j["t1"])
        return any(e0 <= b and a <= e1 for e0, e1 in edit_spans)

    res = {"journeys": len(js), "checked": 0, "matched": 0, "same": 0, "failed": 0, "open": 0, "locked": 0, "superseded": 0,
           "engine": ev, "errors": []}
    t_start = time.time()
    current = set()
    hit_limit = False
    for j in js:
        current.add((j["t0"], j["t1"]))
        if j["open"] and now - j["t1"] < OPEN_WAIT:
            res["open"] += 1
            continue
        if (start is not None and j["t0"] < start) or not wanted(j):
            continue
        if limit is not None and res["matched"] + res["failed"] >= limit:
            hit_limit = True
            continue
        res["checked"] += 1
        a, b = _epoch(j["t0"]), _epoch(j["t1"])
        ov, opts, why = overrides_and_options(a, b, [x for x in acts if x[0] <= b and a <= x[1]],
                                              [e for e in edits if e[0] <= b and a <= e[1]])
        m = by_bounds.get((j["t0"], j["t1"]))
        if opts.get("_lock") and m is not None and m["status"] != "failed":
            res["locked"] += 1                       # locked by hand: never matched again (until unlocked)
            continue
        stops = stops_for(segs, j)
        if stops:
            opts["stops"] = stops          # in the hash: a stay's dot moving re-matches the journey
        fixes = journey_fixes(conn, j)
        drawn = opts.get("_drawn")
        if drawn:
            fixes = drawn_fixes(fixes, drawn)
        opts = phone_snap(opts, fixes)
        h = input_hash(ev, fixes, ov, opts)
        if m is not None and m["hash"] == h and m["status"] != "failed":
            res["same"] += 1
            continue
        t0 = time.time()
        row = {"n_in": len(fixes), "error": None, "quality": None}
        try:
            out = api.match_trip(to_points(fixes), ov or None, {k: v for k, v in opts.items() if k[0] != "_"} or None)
            row.update(compact(out, drawn))
            q = dict(out.get("quality") or {})
            q["inputs"] = why
            if drawn:
                q["drawn"] = [{"id": d["id"], "t0": d["t0"], "t1": d["t1"]} for d in drawn]
            row["quality"] = q
        except Exception as e:                       # Valhalla down / engine bug: keep trying, never a raw seam
            row.update(status="failed", km=None, modes=None, result=None, error="%s: %s" % (type(e).__name__, str(e)[:300]))
            res["failed"] += 1
            if len(res["errors"]) < 5:
                res["errors"].append(row["error"])
        else:
            res["matched"] += 1
        row["secs"] = round(time.time() - t0, 2)
        if verbose:
            print("%s %5.0f min %5d fixes %6.1fs %s %s" % (j["t0"].astimezone(layers.TZ).strftime("%Y-%m-%d %H:%M"),
                  (b - a) / 60, len(fixes), row["secs"], row["status"], row.get("modes") or row["error"]), file=sys.stderr)
        if dry:
            continue
        with conn.cursor() as cur:
            if row["status"] == "failed" and m is not None:
                pass        # keep the good older result (or the first failure row: no row per retry)
            elif row["status"] == "failed":
                cur.execute("INSERT INTO layer_match(t0, t1, seg_ids, input_hash, engine, ver, status, n_in, error, secs) "
                            "VALUES (%s,%s,%s,%s,%s,%s,'failed',%s,%s,%s) RETURNING id",
                            (j["t0"], j["t1"], j["seg_ids"], h, ev, L3_VER, row["n_in"], row["error"], row["secs"]))
                live.append({"id": cur.fetchone()[0], "t0": j["t0"], "t1": j["t1"], "hash": h, "status": "failed",
                             "engine": ev})
            else:
                old = [x["id"] for x in live if x["t0"] <= j["t1"] and j["t0"] <= x["t1"]]
                if old:
                    cur.execute("UPDATE layer_match SET superseded_at = now() WHERE id = ANY(%s) AND superseded_at IS NULL", (old,))
                    res["superseded"] += cur.rowcount
                    live = [x for x in live if x["id"] not in old]
                cur.execute("INSERT INTO layer_match(t0, t1, seg_ids, input_hash, engine, ver, status, n_in, km, modes, quality, "
                            "error, result, secs) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id",
                            (j["t0"], j["t1"], j["seg_ids"], h, ev, L3_VER, row["status"], row["n_in"], row.get("km"),
                             Jsonb(row.get("modes")), Jsonb(row.get("quality")), row["error"], Jsonb(row.get("result")),
                             row["secs"]))
                live.append({"id": cur.fetchone()[0], "t0": j["t0"], "t1": j["t1"], "hash": h, "status": row["status"],
                             "engine": ev})
        conn.commit()
    # results for journeys L2 no longer has (merged, split, became a stay) go too: kept, superseded
    gone = [x["id"] for x in live if (x["t0"], x["t1"]) not in current]
    if gone and not dry:
        conn.execute("UPDATE layer_match SET superseded_at = now() WHERE id = ANY(%s) AND superseded_at IS NULL", (gone,))
        res["superseded"] += len(gone)
    if not dry and not hit_limit and res["failed"] == 0:
        save_state(conn, {"fix_id": top, "edit_id": edit_top, "engine": ev, "ver": L3_VER})
    if not dry:
        conn.commit()
    else:
        conn.rollback()
    res["limited"] = hit_limit
    res["secs"] = round(time.time() - t_start, 1)
    return res


def day_matches(conn, t0: datetime, t1: datetime, pieces: bool = True) -> list[dict]:
    cols = "id, t0, t1, status, engine, ver, n_in, km, modes, quality, error, secs, built_at" + (", result" if pieces else "")
    cur = conn.execute("SELECT %s FROM layer_match WHERE superseded_at IS NULL AND t1 >= %%s AND t0 < %%s ORDER BY t0" % cols,
                       (t0, t1))
    names = [c.name for c in cur.description]
    return [dict(zip(names, r)) for r in cur.fetchall()]


def describe(m: dict) -> str:
    hm = lambda t: t.astimezone(layers.TZ).strftime("%d %b %H:%M")
    modes = ", ".join("%s %.1f" % (k, v) for k, v in sorted((m.get("modes") or {}).items(), key=lambda kv: -kv[1]))
    q = m.get("quality") or {}
    flag = " NEEDS A LOOK" if q.get("needs_review") else ""
    return "%s-%s %s %s km (%s) %s fixes%s%s" % (hm(m["t0"]), hm(m["t1"])[-5:], m["status"], m.get("km"), modes or "-",
                                               m.get("n_in"), flag, (" error: " + m["error"]) if m.get("error") else "")


def main(argv=None) -> int:
    from . import db
    from .events import event
    ap = argparse.ArgumentParser()
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--dirty", action="store_true")
    g.add_argument("--all", action="store_true")
    g.add_argument("--day")
    ap.add_argument("--limit", type=int)
    ap.add_argument("--dry", action="store_true")
    ap.add_argument("--verbose", action="store_true")
    ap.add_argument("--from", dest="start", help="only journeys from this date (YYYY-MM-DD)")
    a = ap.parse_args(argv)
    with db.connect() as conn:
        db.migrate(conn)
        conn.commit()
        if a.day:
            t0, t1 = layers.local_day(date.fromisoformat(a.day))
            for m in day_matches(conn, t0, t1, pieces=False):
                print(describe(m))
            return 0
        try:
            res = run(conn, "all" if a.all else "dirty", limit=a.limit, dry=a.dry, verbose=a.verbose,
                      start=datetime.fromisoformat(a.start).replace(tzinfo=timezone.utc) if a.start else None)
        except Exception as e:
            event("match", ok=False, error="%s: %s" % (type(e).__name__, str(e)[:300]))
            raise
        if not a.dry:
            from . import tiles
            res["lines_added"] = tiles.sync(conn)        # vector tiles for the map (month / year / all time)
        print(db.dumps(res))
        if not a.dry and (res["matched"] or res["failed"] or res["superseded"]):
            event("match", ok=res["failed"] == 0, ver=L3_VER, all=bool(a.all), **res)
    return 0


if __name__ == "__main__":
    sys.exit(main())
