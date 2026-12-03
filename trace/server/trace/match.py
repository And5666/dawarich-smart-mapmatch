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

# What gets snapped to the map. The engine's own defaults are all modes, detailed
# GPS kept as recorded, and gaps routed only when the clock fits; a stored choice
# is only sent when it differs, so an untouched setting keeps every old hash.
MOVING = ("walk", "cycle", "drive", "train")
DETAILED = ("keep", "snap")
STRENGTH = ("fill", "strict")
MATCH_KEYS = ("match_modes", "match_detailed", "match_strength")


def match_settings(conn) -> dict:
    """The account's saved answer to 'what gets snapped': stored setting rows, else the engine defaults."""
    stored = {k: v for k, v in conn.execute(
        "SELECT DISTINCT ON (k) k, v FROM setting WHERE k = ANY(%s) ORDER BY k, id DESC", (list(MATCH_KEYS),)).fetchall()}
    modes = stored.get("match_modes")
    if not isinstance(modes, list):
        modes = list(MOVING)
    else:
        wanted = {str(m) for m in modes}
        modes = [m for m in MOVING if m in wanted]
    detailed = stored.get("match_detailed")
    strength = stored.get("match_strength")
    return {"match_modes": modes,
            "detailed": detailed if detailed in DETAILED else "keep",
            "strength": strength if strength in STRENGTH else "fill"}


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

def journeys(segs: list[dict]) -> list[dict]:
    """Live L2 rows (time order) -> [{t0, t1, seg_ids, open}] for every run of trips/gaps between stays."""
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
    return out


def to_points(fixes: list[dict]) -> list[dict]:
    """L1 fixes -> the engine's normalised point dicts."""
    return [{"lat": f["lat"], "lon": f["lon"], "timestamp": int(f["t"]), "accuracy": f["acc"], "velocity": f["speed"],
             "altitude": None, "battery": None, "tracker_id": f["device"], "id": f["id"]} for f in fixes]


def overrides_and_options(t0: float, t1: float, acts, edits,
                          defaults: dict | None = None) -> tuple[list[dict], dict, list[str]]:
    """Activities [(a0, a1, type, id)], live edits [(e0, e1, kind, value, id)] (epoch s) clipped to
    the journey, and the account's saved match settings -> (engine overrides, engine options, where each
    came from). A journey's own edit beats the saved setting; a saved setting beats the engine default."""
    d = defaults or {"match_modes": list(MOVING), "detailed": "keep", "strength": "fill"}
    ov, opts, why = [], {}, []
    if d.get("strength") != "fill" and d.get("strength") in STRENGTH:
        opts["strength"] = d["strength"]
        why.append("setting:strength")
    if d.get("detailed") == "snap":
        opts["snap_recorded"] = True
        why.append("setting:detailed")
    modes = d.get("match_modes")
    if isinstance(modes, list) and set(modes) != set(MOVING):
        opts["match_modes"] = [m for m in MOVING if m in set(modes)]
        why.append("setting:match_modes")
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
            s = (value or {}).get("strength")
            if s in STRENGTH:
                opts["strength"] = s
        elif kind == "snap":
            opts["snap_recorded"] = bool((value or {}).get("snap", True))
        elif kind == "recorded":
            opts["match_modes"] = []          # this journey stays exactly as recorded
    ov.sort(key=lambda o: o["t0"])
    return ov, opts, why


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


def compact(res: dict) -> dict:
    """Engine result -> what layer_match keeps: drawn pieces (6 dp, whole seconds), mode km, status."""
    pieces, modes = [], defaultdict(float)
    for s in res.get("segments") or []:
        for p in s.get("pieces") or []:
            mode = p.get("mode") or s["mode"]
            km = float(p.get("km") or 0.0)
            if p["kind"] == "straight":
                mode = straight_mode(mode, p.get("coords") or [])
            piece = {"mode": mode, "kind": p["kind"], "km": round(km, 3),
                     "c": [[round(c[0], 6), round(c[1], 6), int(round(c[2]))] for c in p.get("coords") or []]}
            if p.get("unlinked") and mode != "flight":
                piece["u"] = True        # the engine left it unconnected (across water / buildings, no way fits): counted, never drawn
            if p.get("gap"):
                piece["g"] = [int(p["gap"][0]), int(p["gap"][1])]     # the hole this piece bridges, for the editor
            if p.get("kept"):
                piece["kept"] = True
            if p.get("overrode_gate"):
                piece["gate"] = True     # routed past the plausibility check because you asked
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
    q = "SELECT id, kind, t0, t1, info FROM layer_seg WHERE superseded_at IS NULL"
    args: list = []
    if since is not None:
        q += " AND t1 >= %s"; args.append(since)
    cur = conn.execute(q + " ORDER BY t0, id", args)
    return [dict(zip(("id", "kind", "t0", "t1", "info"), r)) for r in cur.fetchall()]


def live_edits(conn) -> list[tuple]:
    rows = conn.execute("SELECT id, t0, t1, kind, value FROM match_edit ORDER BY id").fetchall()
    revoked = {int((v or {}).get("id", -1)) for _, _, _, k, v in rows if k == "revoke"}
    return [(_epoch(a), _epoch(b), k, v, i) for i, a, b, k, v in rows if k != "revoke" and i not in revoked]


def live_matches(conn) -> list[dict]:
    cur = conn.execute("SELECT id, t0, t1, input_hash, status, engine FROM layer_match WHERE superseded_at IS NULL")
    return [dict(zip(("id", "t0", "t1", "hash", "status", "engine"), r)) for r in cur.fetchall()]


def journey_fixes(conn, j: dict) -> list[dict]:
    kept, _ = layers.track(conn, j["t0"], j["t1"] + timedelta(seconds=1))
    return kept


def state(conn) -> dict:
    r = conn.execute("SELECT v FROM job_state WHERE k = 'match'").fetchone()
    return r[0] if r else {}


def save_state(conn, v: dict) -> None:
    from psycopg.types.json import Jsonb
    conn.execute("INSERT INTO job_state(k, v) VALUES ('match', %s) ON CONFLICT (k) DO UPDATE SET v = EXCLUDED.v, "
                 "updated_at = now()", (Jsonb(v),))


def run(conn, mode: str = "dirty", limit: int | None = None, dry: bool = False, now: datetime | None = None,
        api=None, verbose: bool = False, start: datetime | None = None, spans: list | None = None,
        progress=None) -> dict:
    """Match the journeys that need it. mode 'dirty' (new fixes / new journeys / failed / old engine) or 'all'.
    spans: only journeys overlapping these (t0, t1) datetimes; everything else is left alone.
    progress: called with the running result dict (for a job's progress bar)."""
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
    js = journeys(live_segments(conn))
    if spans:
        js = [j for j in js if any(j["t0"] < b and a < j["t1"] for a, b in spans)]
    live = live_matches(conn)
    if spans:      # only the journeys in play: the cleanup after the loop must not supersede dates it never looked at
        live = [x for x in live if any(x["t0"] < b and a < x["t1"] for a, b in spans)]
    by_bounds = {(m["t0"], m["t1"]): m for m in live}
    edits = live_edits(conn)
    acts = layers.activities(conn, None)
    defaults = match_settings(conn)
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

    res = {"journeys": len(js), "checked": 0, "matched": 0, "same": 0, "failed": 0, "open": 0, "superseded": 0,
           "engine": ev, "errors": []}

    def report():
        if progress:
            progress({k: v for k, v in res.items() if k != "errors"})

    report()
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
        fixes = journey_fixes(conn, j)
        ov, opts, why = overrides_and_options(a, b, [x for x in acts if x[0] <= b and a <= x[1]],
                                              [e for e in edits if e[0] <= b and a <= e[1]], defaults)
        h = input_hash(ev, fixes, ov, opts)
        m = by_bounds.get((j["t0"], j["t1"]))
        if m is not None and m["hash"] == h and m["status"] != "failed":
            res["same"] += 1
            report()
            continue
        t0 = time.time()
        row = {"n_in": len(fixes), "error": None, "quality": None}
        try:
            out = api.match_trip(to_points(fixes), ov or None, opts or None)
            row.update(compact(out))
            q = dict(out.get("quality") or {})
            q["inputs"] = why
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
            report()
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
        report()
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
