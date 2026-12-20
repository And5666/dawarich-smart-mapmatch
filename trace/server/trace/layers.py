"""Trace layers: L1 track and L2 stays + trips.

L1 track = one person track worked out from raw on demand (never stored, so it can never go stale):
  * fixes worse than ACC_MAX metres are left out ('acc'), and fixes the app flagged provider 'gps-dubious' ('dubious');
  * per minute only one source is kept when several sent (two phone profiles, the app next to another logger,
    a watch next to the phone, an imported GPX next to the live phone): rank first (watch > app > the rest,
    so the watch wins during rides), then the densest, then the best median accuracy ('dup');
  * a fix claiming speed 0 between moving, clearly more accurate fixes of the same source is left out ('still');
  * single-point spikes are left out ('jump'): both legs faster than JUMP_MPS, or an out-and-back of more
    than SPIKE_M within SPIKE_S seconds.
L2 = stays and the trips and gaps between them, stored in layer_seg. A rebuild never deletes: rows a new build
no longer produces get superseded_at.

    python -m trace.layers --dirty              # what the background job runs: rebuild after new fixes
    python -m trace.layers --rebuild            # everything again (after a rule/version change)
    python -m trace.layers --day 2026-01-31     # print that local day's segments (read-only)
"""
from __future__ import annotations

import argparse
import bisect
import math
import statistics
import sys
from collections import defaultdict
from datetime import date, datetime, time as dtime, timedelta, timezone
from .config import TZ

L1_VER = 4          # v3: 'still' fixes (speed 0, worse than moving neighbours) left out; v4: 'still' also on slow walks
                    # (2x the moving neighbours' accuracy)
L2_VER = 14         # v14: a stop inside one Garmin hike with 20+ min of it on both sides is a pause, so a hike is one route;
                    # v3: activities (e.g. a sports watch) set the mode of the legs they cover; v4: flights;
                    # v5: back-to-back stays < 1 min apart within 150 m are one visit;
                    # v6: a stay is cut at 30 h of silence (no fix, no heartbeat);
                    # v7: stays aren't merged over a real excursion (> 250 m away and back);
                    # v8: a short bike-speed leg between two vehicle legs is the vehicle in slow traffic
                    # v9: band speed skips fixes much worse than their neighbours;
                    # v10: leg km + top speed on the leg's good fixes, top held >= 10 s;
                    # v11: inside an activity only a still stop is a stay; a stay's dot is where the time was spent
                    #      (time-weighted), the walk in/out inside the stay radius is part of the trip;
                    # v12: a short stop on the way (left onward, not a spot stopped at before) is part of the trip;
                    # v13: a new spot needs 20 min to be a visit, whichever way it was left
ACC_MAX = 100.0          # m: worse fixes stay in raw but not in the track
JUMP_MPS = 70.0          # faster than any train on both legs = a spike
SPIKE_M, SPIKE_S = 500.0, 120.0
DEAD_NB_S, DEAD_SLOW_MPS, DEAD_WIDE_M = 30.0, 0.5, 12.0   # slow walks (see dead_fixes)
DEAD_S, DEAD_MPS, DEAD_ACC_M = 20.0, 0.8, 3.0     # 'still' fixes (dead_fixes): neighbours within 20 s moving 0.8 m/s+
JIT_PATH_M, JIT_DISP, JIT_MPS, JIT_WIN_S, JIT_MAXN, JIT_ACC = 400.0, 0.3, 6.0, 240.0, 12, 50.0
RANK = {"watch": 3, "app": 2}
# stay rule constants (tuned on real phone days: 150 m / 10 min stays, 80 m trim, 2-min smoothed legs)
C = {"stay_m": 150, "stay_min": 10, "trim_m": 80, "merge_m": 75, "merge_min": 20, "leg_s": 180, "gap_min": 45,
     "silent_min": 90, "walk_km": 0.3}
PAD = timedelta(minutes=10)
EXCURSION_M = 250.0     # stays are only merged when nothing between them went further than this from the first one
SILENCE_SPLIT_H = 30.0   # a stay can't span more than this much silence (no fix, no heartbeat): it is two stays.
                         # Sparse old history otherwise makes one "stay" of months out of a few fixes; the app's
                         # phone can sleep up to ~23 h at home without a fix, so anything under 30 h is one stay


def dist(a: tuple[float, float], b: tuple[float, float]) -> float:
    """Metres between (lat, lon) pairs (haversine)."""
    la1, lo1, la2, lo2 = map(math.radians, (a[0], a[1], b[0], b[1]))
    h = math.sin((la2 - la1) / 2) ** 2 + math.cos(la1) * math.cos(la2) * math.sin((lo2 - lo1) / 2) ** 2
    return 2 * 6371000 * math.asin(min(1.0, math.sqrt(h)))


# ---------------------------------------------------------------- L1 ----

def rank(f: dict) -> int:
    return RANK.get(f["kind"], RANK.get(f["source"], 1))


def l1(fixes: list[dict], why: dict | None = None) -> tuple[list[dict], dict[str, int]]:
    """fixes: dicts with id, t (epoch s), lat, lon, acc, speed, device, kind, stream, source; sorted by t.
    Returns (kept fixes in time order, {reason: count left out}). `why`, when given, is filled with {fix id: reason}
    for every fix left out (the Map matcher page shows it; nothing else changes)."""
    out: dict[str, int] = defaultdict(int)
    note = (lambda f, r: why.__setitem__(f["id"], r)) if why is not None else (lambda f, r: None)
    good = []
    for f in fixes:
        if f.get("provider") == "gps-dubious":       # the app flagged it a GPS restart artefact
            out["dubious"] += 1
            note(f, "dubious")
        elif f["acc"] is not None and f["acc"] > ACC_MAX:
            out["acc"] += 1
            note(f, "acc")
        else:
            good.append(f)
    buckets: dict[int, list[dict]] = defaultdict(list)
    for f in good:
        buckets[int(f["t"] // 60)].append(f)
    chosen = []
    for b in sorted(buckets):
        fs = buckets[b]
        srcs: dict[tuple, list[dict]] = defaultdict(list)
        for f in fs:
            srcs[(f["device"], f["stream"])].append(f)
        if len(srcs) > 1:
            def score(k):
                g = srcs[k]
                accs = [f["acc"] for f in g if f["acc"] is not None]
                return (rank(g[0]), len(g), -(statistics.median(accs) if accs else 999.0), str(k))
            best = max(srcs, key=score)
            out["dup"] += len(fs) - len(srcs[best])
            for k in srcs:
                if k != best:
                    for f in srcs[k]:
                        note(f, "dup")
            fs = srcs[best]
        last_t = None
        for f in fs:                      # same source, same second twice: keep the first
            if f["t"] == last_t:
                out["dup"] += 1
                note(f, "dup")
                continue
            chosen.append(f)
            last_t = f["t"]
    chosen.sort(key=lambda f: f["t"])
    drop0 = dead_fixes(chosen)
    if drop0:
        out["still"] += len(drop0)
        for i in drop0:
            note(chosen[i], "still")
        chosen = [f for i, f in enumerate(chosen) if i not in drop0]
    kept: list[dict] = []
    for i, f in enumerate(chosen):
        if kept and i + 1 < len(chosen):
            a, n = kept[-1], chosen[i + 1]
            d1, d2 = dist((a["lat"], a["lon"]), (f["lat"], f["lon"])), dist((f["lat"], f["lon"]), (n["lat"], n["lon"]))
            t1, t2 = max(f["t"] - a["t"], 1.0), max(n["t"] - f["t"], 1.0)
            fast = d1 / t1 > JUMP_MPS and d2 / t2 > JUMP_MPS
            back = (d1 > SPIKE_M and d2 > SPIKE_M and n["t"] - a["t"] <= SPIKE_S
                    and dist((a["lat"], a["lon"]), (n["lat"], n["lon"])) < 0.3 * min(d1, d2))
            if fast or back:
                out["jump"] += 1
                note(f, "jump")
                continue
        kept.append(f)
    drop = jitter(kept)
    if drop:
        out["jitter"] += len(drop)
        for i in drop:
            note(kept[i], "jitter")
        kept = [f for i, f in enumerate(kept) if i not in drop]
    return kept, dict(out)


def dead_fixes(chosen: list[dict]) -> set[int]:
    """Indexes of 'still' fixes: a fix that claims speed 0 while the same source's nearest fixes with a speed, both within
    DEAD_S before and after, are moving (>= DEAD_MPS) and both more accurate (by DEAD_ACC_M or more). Real case: the main
    phone profile's GNSS gives, between its good fixes, extra ones with speed 0, no bearing and ~18 m accuracy (good ones
    ~5 m) that sit ~9 m off the line and jump up to 92 m in 4-5 s. On one evening the zig-zag made a walk a
    56 km/h "walk" plus a "bike" leg, and the walk back 6.2 km/h with 42 km/h tops.
    A real stop (lights, a crossing) keeps its fixes: there the neighbours aren't moving, or aren't clearly better."""
    drop: set[int] = set()
    n = len(chosen)
    for i, f in enumerate(chosen):
        if f.get("speed") is None or f["speed"] > 0 or f["acc"] is None:
            continue
        src = (f["device"], f["stream"])

        def mover(rng):
            for k in rng:
                g = chosen[k]
                if abs(g["t"] - f["t"]) > DEAD_S:
                    return None
                if (g["device"], g["stream"]) == src and g.get("speed") is not None and g["speed"] > 0:
                    return g
            return None
        p, q = mover(range(i - 1, -1, -1)), mover(range(i + 1, n))
        if (p and q and p["speed"] >= DEAD_MPS and q["speed"] >= DEAD_MPS and p["acc"] is not None and q["acc"] is not None
                and f["acc"] >= max(p["acc"], q["acc"]) + DEAD_ACC_M):
            drop.add(i)
            continue
        # a slow walk (0.5-0.8 m/s) hid the junk from the rule above. Same test as the app's own fix gate: speed 0 and
        # at least twice as wide as the same source's fixes with a speed within 30 s (median), one of them >= 0.5 m/s.
        if f["acc"] < DEAD_WIDE_M:
            continue
        nb = []
        for k in list(range(i - 1, -1, -1)) + list(range(i + 1, n)):
            g = chosen[k]
            if abs(g["t"] - f["t"]) > DEAD_NB_S:
                continue
            if (g["device"], g["stream"]) == src and g.get("speed") and g.get("acc") is not None:
                nb.append(g)
        if nb and max(g["speed"] for g in nb) >= DEAD_SLOW_MPS:
            med = sorted(g["acc"] for g in nb)[len(nb) // 2]
            if f["acc"] >= max(med + DEAD_ACC_M, 2 * med):
                drop.add(i)
    return drop


def jitter(kept: list[dict]) -> set[int]:
    """Indexes of fixes that are drift, not travel: a window of 3-12 fixes within JIT_WIN_S where the path is long
    (>= JIT_PATH_M, >= JIT_MPS m/s on average) but ends within JIT_DISP of its length from where it started, with
    fixes 15+ s apart (so a real loop on a 5 s watch track survives) and only fixes that claim no accuracy or a poor one
    (>= JIT_ACC). Typical case: network fixes with no accuracy wandering hundreds of metres around a building while the
    watch says you stood still: dozens of fixes, 60 km/h of "travel" while standing still."""
    n = len(kept)
    seg = [dist((a["lat"], a["lon"]), (b["lat"], b["lon"])) for a, b in zip(kept, kept[1:])]
    drop: set[int] = set()
    for i in range(n - 2):
        path = 0.0
        for j in range(i + 1, min(n, i + 1 + JIT_MAXN)):
            path += seg[j - 1]
            dt = kept[j]["t"] - kept[i]["t"]
            if dt > JIT_WIN_S:
                break
            if (j - i >= 2 and dt / (j - i) >= 15 and path >= JIT_PATH_M and path / max(dt, 1) >= JIT_MPS
                    and dist((kept[i]["lat"], kept[i]["lon"]), (kept[j]["lat"], kept[j]["lon"])) <= JIT_DISP * path):
                drop.update(k for k in range(i + 1, j) if kept[k]["acc"] is None or kept[k]["acc"] >= JIT_ACC)
    return drop


# ---------------------------------------------------------------- L2 ----

STAY_W_CAP_S = 1800.0   # a fix stands for the time to its neighbours, up to this (centre of a stay)
CORE_M = 30.0           # a fix this close to a stay's centre (or within its own accuracy, up to CORE_ACC_M) is at the place
CORE_ACC_M = 50.0
LEAVE_MAX_S = 600       # walking in or out inside the stay radius: at most this long, at least LEAVE_MIN_FIXES fixes
LEAVE_MIN_FIXES = 3
LEAVE_STEP_S = 120      # fixes of one walk in or out are at most this far apart


def _mid(pts: list[dict], a: int, b: int) -> tuple[float, float]:
    """Where the time in pts[a..b] was spent: the median of lat and of lon, each fix weighted by the time it stands for
    (half the time to each neighbour, capped). A plain median counted fixes, so 4 min of 5 s fixes walking away outweighed
    3 h of sparse fixes indoors: a stay in a building on a harbour was drawn on the quay across the water from it."""
    if b <= a:
        return (pts[a]["lat"], pts[a]["lon"])
    w = []
    for k in range(a, b + 1):
        prv = pts[k]["t"] - pts[k - 1]["t"] if k > a else 0.0
        nxt = pts[k + 1]["t"] - pts[k]["t"] if k < b else 0.0
        w.append(max(1.0, (min(prv, STAY_W_CAP_S) + min(nxt, STAY_W_CAP_S)) / 2))

    def wmed(key: str) -> float:
        vals = sorted(zip((pts[k][key] for k in range(a, b + 1)), w))
        half, run = sum(w) / 2, 0.0
        for v, x in vals:
            run += x
            if run >= half:
                return v
        return vals[-1][0]
    return (wmed("lat"), wmed("lon"))


def _at(f: dict, mid: tuple[float, float]) -> bool:
    return dist((f["lat"], f["lon"]), mid) <= max(CORE_M, min(f["acc"] or 0.0, CORE_ACC_M))


def _walked_off(pts: list[dict], a: int, b: int, mid: tuple[float, float], step: int) -> int:
    """The walk in (step 1, from a) or out (step -1, from b) that the stay radius swallowed: a run of fixes away from
    the place, close together in time, that ends (starts) the stay. Returns the index the stay should start (end) at."""
    k = a if step > 0 else b
    end = b if step > 0 else a
    n = 0
    while k != end and not _at(pts[k], mid) and abs(pts[k + step]["t"] - pts[k]["t"]) <= LEAVE_STEP_S:
        k += step
        n += 1
    if n < LEAVE_MIN_FIXES or abs(pts[k]["t"] - pts[a if step > 0 else b]["t"]) > LEAVE_MAX_S or not _at(pts[k], mid):
        return a if step > 0 else b
    return k


def _stays(pts: list[dict], c=C) -> list[list]:
    """[first index, last index, (lat, lon) where the time was spent] for every stay."""
    res, i = [], 0
    p = [(f["lat"], f["lon"]) for f in pts]
    while i < len(pts):
        j = i
        while True:                       # one stray fix doesn't end a stay
            if j + 1 < len(pts) and dist(p[i], p[j + 1]) <= c["stay_m"]:
                j += 1
            elif j + 2 < len(pts) and dist(p[i], p[j + 2]) <= c["stay_m"]:
                j += 2
            else:
                break
        a, b = i, j                       # trim the approach/leave fixes, measured from the stay's middle
        mid = (sorted(x[0] for x in p[a:b + 1])[(b - a) // 2], sorted(x[1] for x in p[a:b + 1])[(b - a) // 2])
        # never trimmed across a silence: the first fix after a night without any is the leaving, and the
        # phone was there until then (trimming it turned 13 h at home into a 'gap')
        while a < b and dist(p[a], mid) > c["trim_m"] and pts[a + 1]["t"] - pts[a]["t"] <= c["gap_min"] * 60:
            a += 1
        while b > a and dist(p[b], mid) > c["trim_m"] and pts[b]["t"] - pts[b - 1]["t"] <= c["gap_min"] * 60:
            b -= 1
        # and the walk in or out that stayed inside trim_m (the 4 min walking off down a quay were
        # part of the stay, so the walk home was drawn from halfway down the quay)
        mid = _mid(pts, a, b)
        if b > a:
            a2 = _walked_off(pts, a, b, mid, 1)
            b2 = _walked_off(pts, a2, b, mid, -1)
            mid = _mid(pts, a2, b2)
            # a short visit stays a visit: if the walk in and out was most of it, keep its ends (the dot still
            # goes where the time was spent)
            if pts[b2]["t"] - pts[a2]["t"] >= c["stay_min"] * 60:
                a, b = a2, b2
        if pts[b]["t"] - pts[a]["t"] >= c["stay_min"] * 60:
            res.append([a, b, mid])
        # a trimmed-off end long enough to be a stay itself is scanned again (otherwise a second stay ~100 m from
        # the first is trimmed off and skipped, and becomes a hours-long "walk"); short approach/leave trims are not
        i = b + 1 if b < j and pts[j]["t"] - pts[b + 1]["t"] >= c["stay_min"] * 60 else j + 1
    return res


def _speeds(pts: list[dict]) -> list[float]:
    """km/h between consecutive fixes 1-120 s apart."""
    v = []
    for x, y in zip(pts, pts[1:]):
        dt = y["t"] - x["t"]
        if 1 <= dt <= 120:
            v.append(dist((x["lat"], x["lon"]), (y["lat"], y["lon"])) / dt * 3.6)
    return v


TOP_SPAN_S = 10.0                          # top speed = fastest held over >= 10 s


def _clean(seg: list[dict]) -> list[dict]:
    """A leg's fixes minus those much worse than the leg's own (acc > 15 m and > 1.5x its median): what distance
    and top speed are measured on. 20-45 m fixes zig-zagging between 5 m ones made a 5 km/h walk 'max 56 km/h'."""
    accs = sorted(x["acc"] for x in seg if x.get("acc") is not None)
    if not accs:
        return seg
    lim = max(BAND_ACC_M, 1.5 * accs[len(accs) // 2])
    out = [x for x in seg if x.get("acc") is None or x["acc"] <= lim]
    return out if len(out) >= 2 else seg


def _top_kmh(pts: list[dict], span: float = TOP_SPAN_S) -> float | None:
    """Fastest speed held over at least `span` seconds (path length / time), so GPS noise between fixes 1-2 s apart
    can't fake a sprint. None if no such span."""
    best, j, d = None, 0, 0.0
    steps = [dist((x["lat"], x["lon"]), (y["lat"], y["lon"])) for x, y in zip(pts, pts[1:])]
    for i in range(len(pts)):
        if j < i:
            j, d = i, 0.0
        while j < len(pts) - 1 and pts[j]["t"] - pts[i]["t"] < span:
            d += steps[j]; j += 1
        dt = pts[j]["t"] - pts[i]["t"]
        if span <= dt <= 4 * span:          # a long silence is not a speed
            v = d / dt * 3.6
            best = v if best is None or v > best else best
        if j > i:
            d -= steps[i]
    return best


def _band(kmh: float) -> int:
    return 0 if kmh < c_band[0] else 1 if kmh < c_band[1] else 2


c_band = (7.5, 35.0)                      # km/h: walk | bike | vehicle
BAND_ACC_M = 15.0                          # fixes worse than this and 1.5x their neighbours' median skip the band speed


def legs(seg: list[dict], c=C) -> list[tuple[int, int]]:
    """Split one trip where the speed stays in another band (walk / bike / vehicle) for LEG_S or more, e.g. a
    walk then a ride. Returns [(first, last, band)] indexes into seg; shared edge fixes.
    The band (smoothed over 2 min) gives the leg's mode: single noisy fixes can't flip it."""
    n = len(seg)
    if n < 2:
        return [(0, n - 1, 0)]
    band = []
    for k in range(n):                    # speed over the fixes within 60 s either side (at least the neighbours)
        a = b = k
        while a > 0 and (seg[k]["t"] - seg[a - 1]["t"] <= 60 or a == k):
            a -= 1
        while b < n - 1 and (seg[b + 1]["t"] - seg[k]["t"] <= 60 or b == k):
            b += 1
        # path length only over fixes not much worse than their neighbours: 20-45 m fixes zig-zagging between
        # 5 m ones (GPS restarts, walking indoors) made a 5 km/h walk read as a ride
        accs = sorted(x["acc"] for x in seg[a:b + 1] if x.get("acc") is not None)
        lim = max(BAND_ACC_M, 1.5 * accs[len(accs) // 2]) if accs else None
        use = [x for x in seg[a:b + 1] if lim is None or x.get("acc") is None or x["acc"] <= lim] or seg[a:b + 1]
        if len(use) < 2:
            use = [seg[a], seg[b]]
        d = sum(dist((x["lat"], x["lon"]), (y["lat"], y["lon"])) for x, y in zip(use, use[1:]))
        band.append(_band(d / max(use[-1]["t"] - use[0]["t"], 1) * 3.6))
    runs = []                             # [band, first, last]
    for k, bd in enumerate(band):
        if runs and runs[-1][0] == bd:
            runs[-1][2] = k
        else:
            runs.append([bd, k, k])
    long = lambda r: seg[r[2]]["t"] - seg[r[1]]["t"] >= c["leg_s"] and r[2] - r[1] >= 2
    while len(runs) > 1 and not all(long(r) for r in runs):   # fold the shortest short run into a neighbour
        k = min((r for r in range(len(runs)) if not long(runs[r])), key=lambda r: seg[runs[r][2]]["t"] - seg[runs[r][1]]["t"])
        if k == 0:
            nb = 1
        elif k == len(runs) - 1:
            nb = k - 1
        else:                             # into the longer neighbour
            nb = k - 1 if seg[runs[k - 1][2]]["t"] - seg[runs[k - 1][1]]["t"] >= seg[runs[k + 1][2]]["t"] - seg[runs[k + 1][1]]["t"] else k + 1
        lo, hi = min(k, nb), max(k, nb)
        runs[lo:hi + 1] = [[runs[nb][0], runs[lo][1], runs[hi][2]]]
        merged = [runs[0]]                # neighbours in the same band join up
        for r in runs[1:]:
            if r[0] == merged[-1][0]:
                merged[-1][2] = r[2]
            else:
                merged.append(r)
        runs = merged
    return [(r[1] if x == 0 else runs[x - 1][2], r[2], r[0]) for x, r in enumerate(runs)]


FLIGHT_KMH = 320.0       # faster than this on average over FLIGHT_KM+ is a plane (Eurostar/TGV average up to ~300;
                         # the flights in the history average ~470 incl. taxiing)
FLIGHT_KM = 50.0
ACTIVITY_MODE = {"cycling": "bike", "road_biking": "bike", "mountain_biking": "bike", "gravel_cycling": "bike",
               "e_bike_fitness": "bike", "cyclocross": "bike", "commuting": "bike",
               "hiking": "walk", "walking": "walk", "running": "walk", "trail_running": "walk"}


ACT_DRIFT_M = 35.0        # inside an activity (hike/walk/ride): where the first third of a stop was vs the last
ACT_DENSE_S = 60          # ... judged only on the activity's own track (no gap longer than this: not paused, not phone)


def _still_in_activity(pts: list[dict], stays: list[list], acts) -> list[list]:
    """Inside an activity you are out moving, and slow going stays within the stay radius for 10 min and more: on a
    mountain scramble at 100-200 m per 10 min that made nine stops and the hike was drawn in pieces. So there a stop
    must be still: on a dense track the median of its first third and of its last third are within ACT_DRIFT_M (real
    stops on a watch: 0-28 m; a scramble, a steep hill, a bike climb: 40-106 m). A stop with a pause in it (the
    summit, a cafe) or on sparse phone fixes is left as it was."""
    if not acts:
        return stays
    out = []
    for a, b, mid in stays:
        seg = pts[a:b + 1]
        g = activity_for(seg[0]["t"], seg[-1]["t"], acts)
        if g and ACTIVITY_MODE.get(g["type"]) and len(seg) >= 30 and \
                all(y["t"] - x["t"] <= ACT_DENSE_S for x, y in zip(seg, seg[1:])):
            k = len(seg) // 3
            if dist(_mid(seg, 0, k - 1), _mid(seg, len(seg) - k, len(seg) - 1)) >= ACT_DRIFT_M:
                continue
        out.append([a, b, mid])
    return out


NEW_SPOT_MIN_S = 20 * 60  # a stop counts as a visit at a spot not stopped at before only after this long;
PLACE_M = 75.0            # ... a spot with PLACE_VISITS earlier stops (home, the shop, a cafe you keep going to)
PLACE_VISITS = 2          # keeps the 10-minute rule. Shorter at a new spot: part of the trip, not a visit.


HIKE_PAUSE_S = 20 * 60    # a stop inside one Garmin hike with this much of the hike before and after it is a pause


def _in_one_hike(t0: float, t1: float, acts) -> bool:
    """The stop lies wholly inside one Garmin 'hiking' activity that began HIKE_PAUSE_S or more before it and carried on
    that long after it. Only hiking: a stop inside a ride or a walk is a shop, a cafe, a visit. Without this, a stop on
    the ridge and one at the summit split one hike into three walks."""
    return any(typ == "hiking" and a0 + HIKE_PAUSE_S <= t0 and t1 + HIKE_PAUSE_S <= a1 for a0, a1, typ, _ in acts)


def _pauses_on_the_way(pts: list[dict], stays: list[list], known: list[tuple[float, float, float]], acts=()
                       ) -> tuple[list[list], list[dict]]:
    """Which stops are visits. Standing still on the way (a crossing, a wait, outside a shop) must not become a visit
    to whatever is nearby. At a spot never stopped at before (fewer than PLACE_VISITS earlier stops within PLACE_M,
    pauses count) a stop needs NEW_SPOT_MIN_S to be a visit, whichever way it was left (a there-and-back stop of
    12 min standing near home was a visit). Places you keep going to keep the 10-minute rule. The first and last stop
    of the data are always kept. known: earlier stops (t0, lat, lon), stays and pauses, from the rows before a
    rebuild's anchor, so a full and an incremental rebuild agree. Returns (stays kept, pauses); a pause's fixes stay
    in the trip."""
    seen = sorted(known)
    kept, pauses = [], []
    for a, b, mid in stays:
        t0, t1 = pts[a]["t"], pts[b]["t"]
        inner = 0 < a and b < len(pts) - 1
        repeat = sum(1 for x in seen if x[0] < t0 and dist((x[1], x[2]), mid) <= PLACE_M)
        seen.append((t0, mid[0], mid[1]))
        if inner and repeat < PLACE_VISITS and (t1 - t0 < NEW_SPOT_MIN_S or _in_one_hike(t0, t1, acts)):
            pauses.append({"t0": t0, "t1": t1, "lat": round(mid[0], 6), "lon": round(mid[1], 6)})
            continue
        kept.append([a, b, mid])
    return kept, pauses


def activity_for(t0: float, t1: float, acts) -> dict | None:
    """The activity covering at least half of [t0, t1] (acts: [(t0, t1, type, id)] epoch s), or None."""
    span = max(t1 - t0, 1.0)
    best, cover = None, 0.0
    for a0, a1, typ, aid in acts:
        ov = min(t1, a1) - max(t0, a0)
        if ov > cover:
            best, cover = (typ, aid), ov
    if best is None or cover < 0.5 * span:
        return None
    return {"type": best[0], "id": best[1], "cover": round(cover / span, 2)}


def split_silent(pts: list[dict], stays: list[list], alive: list[float], c=C, limit_h: float = SILENCE_SPLIT_H) -> list[list]:
    """Cut every stay at a silence longer than limit_h (alive = sorted times of every fix and heartbeat). A stay is
    only a stay while there is evidence of the phone being there: fixes or heartbeats. Pieces shorter than stay_min
    are no stay (their fixes fall back into the moves between stays)."""
    out: list[list] = []
    lim = limit_h * 3600
    for a, b, mid in stays:
        t0, t1 = pts[a]["t"], pts[b]["t"]
        i0, i1 = bisect.bisect_left(alive, t0), bisect.bisect_right(alive, t1)
        cuts = [y for x, y in zip(alive[i0:i1], alive[i0 + 1:i1]) if y - x > lim]
        if not cuts:
            out.append([a, b, mid])
            continue
        starts = [a] + [next(k for k in range(a, b + 1) if pts[k]["t"] >= y) for y in cuts]
        ends = [k - 1 for k in starts[1:]] + [b]
        for x, y in zip(starts, ends):
            if y < x or pts[y]["t"] - pts[x]["t"] < c["stay_min"] * 60:
                continue
            out.append([x, y, _mid(pts, x, y)])
    return out


TRAFFIC_MAX_S = 15 * 60   # a bike-speed leg this short between two vehicle legs is the car in slow traffic


def slow_in_traffic(legs_: list[dict]) -> None:
    """A 'bike' leg (speed alone) between two vehicle legs of the same trip, with no stop, no activity ride over it and at
    most TRAFFIC_MAX_S long, is the vehicle crawling (roadworks, a town on the way), not a ride: nobody gets on a bike
    in the middle of a drive without stopping (e.g. 4 km at 28 km/h between two long stretches of driving, read as
    'Cycled'). info.speed_mode keeps what speed said."""
    for k in range(1, len(legs_) - 1):
        x = legs_[k]
        if (x["mode"] == "bike" and "activity" not in x["info"] and x["t1"] - x["t0"] <= TRAFFIC_MAX_S
                and legs_[k - 1]["mode"] == "vehicle" and legs_[k + 1]["mode"] == "vehicle"):
            x["info"]["speed_mode"] = "bike"
            x["mode"] = "vehicle"


def segments(pts: list[dict], beats: list[float] = (), c=C, acts=(), known=()) -> list[dict]:
    """L1 fixes -> [{kind stay|trip|gap, t0, t1, ...}] in time order. beats: heartbeat times (epoch s).
    acts: activities [(t0, t1, type, id)]: a leg mostly inside one takes its mode (ground truth).
    known: stays decided before these fixes [(t0, lat, lon)] (see _pauses_on_the_way)."""
    if not pts:
        return []
    alive = sorted([f["t"] for f in pts] + list(beats))
    stays: list[list] = []
    for a, b, mid in _still_in_activity(pts, split_silent(pts, _stays(pts, c), alive, c), acts):
        if stays:
            d, gap = dist(stays[-1][2], mid), pts[a]["t"] - pts[stays[-1][1]]["t"]
            # a real excursion between the two (15 min out to 700 m and back would otherwise be swallowed by the
            # stay, with a 600 m radius) keeps them apart; wobbles and indoor jumps stay within EXCURSION_M of the stay
            away = max((dist(stays[-1][2], (f["lat"], f["lon"])) for f in pts[stays[-1][1] + 1:a]), default=0.0)
            if away <= EXCURSION_M and ((d <= c["merge_m"] and gap <= c["merge_min"] * 60) or (d <= c["stay_m"] and gap < 60)):
                stays[-1][1] = b          # a short hop out and back, a wobble, or an indoor GPS jump (100 m in 11 s
                stays[-1][2] = _mid(pts, stays[-1][0], b)   # inside a building) isn't two visits
                continue
        stays.append([a, b, mid])
    stays, pauses = _pauses_on_the_way(pts, stays, list(known), acts)
    out: list[dict] = []

    def leg(seg: list[dict], k: int, n: int, band: int) -> None:
        cl = _clean(seg)                           # distance + top speed on the leg's good fixes
        km = sum(dist((x["lat"], x["lon"]), (y["lat"], y["lon"])) for x, y in zip(cl, cl[1:])) / 1000
        hours = (seg[-1]["t"] - seg[0]["t"]) / 3600
        sp = _speeds(cl)
        top = _top_kmh(cl)
        watch = any(f["kind"] == "watch" for f in seg)
        info = {"devices": sorted({f["device"] for f in seg}), "watch": watch}
        if n > 1:
            info.update(leg=k + 1, legs=n)
        mode = "short" if km < c["walk_km"] else ("walk", "bike", "vehicle")[band]
        if km >= FLIGHT_KM and hours and km / hours >= FLIGHT_KMH:
            mode = "flight"                       # a long flight was otherwise 1,400+ km of "vehicle"
        g = activity_for(seg[0]["t"], seg[-1]["t"], acts)
        if g:
            info["activity"] = g
            if mode != "short" and ACTIVITY_MODE.get(g["type"]):
                info["speed_mode"] = mode          # what speed alone said
                mode = ACTIVITY_MODE[g["type"]]
        out.append({"kind": "trip", "t0": seg[0]["t"], "t1": seg[-1]["t"], "km": round(km, 2),
                    "mode": mode, "kmh": round(km / hours, 1) if hours else None,
                    "max_kmh": round(top if top is not None else max(sp), 1) if (top is not None or sp) else None, "n": len(seg),
                    "lat": None, "lon": None, "info": info})

    def trip(i: int, j: int) -> None:
        if j <= i or pts[j]["t"] - pts[i]["t"] < 60:
            return
        cuts = legs(pts[i:j + 1], c)
        first = len(out)
        for k, (a, b, band) in enumerate(cuts):
            leg(pts[i + a:i + b + 1], k, len(cuts), band)
        slow_in_traffic(out[first:])

    def moves(i: int, j: int) -> None:   # fixes i..j between two stays (or an edge); split at long silences
        k = i
        for n in range(i + 1, j + 1):
            if pts[n]["t"] - pts[n - 1]["t"] > c["gap_min"] * 60 and \
                    not any(p["t0"] <= pts[n - 1]["t"] and pts[n]["t"] <= p["t1"] for p in pauses):
                # (a silence inside a pause is the watch paused at a stop, not a hole in the route)
                trip(k, n - 1)
                a, b = pts[n - 1], pts[n]
                gkm = dist((a["lat"], a["lon"]), (b["lat"], b["lon"])) / 1000
                fly = gkm >= FLIGHT_KM and gkm / max((b["t"] - a["t"]) / 3600, 1e-6) >= FLIGHT_KMH
                out.append({"kind": "gap", "t0": a["t"], "t1": b["t"], "lat": None, "lon": None, "mode": "flight" if fly else None,
                            "km": round(gkm, 2),
                            "kmh": None, "max_kmh": None, "n": 2, "info": {}})
                k = n
        trip(k, j)

    last = 0
    for a, b, mid in stays:
        moves(last, a)
        t0, t1 = pts[a]["t"], pts[b]["t"]
        inside = [t for t in alive if t0 <= t <= t1]
        silent = [(x, y) for x, y in zip(inside, inside[1:]) if y - x > c["silent_min"] * 60]
        r = sorted(dist((f["lat"], f["lon"]), mid) for f in pts[a:b + 1])
        out.append({"kind": "stay", "t0": t0, "t1": t1, "lat": round(mid[0], 6), "lon": round(mid[1], 6),
                    "n": b - a + 1, "km": None, "mode": None, "kmh": None, "max_kmh": None,
                    "info": {"radius_m": round(r[int(0.8 * (len(r) - 1))]),
                             "silent_min": round(sum(y - x for x, y in silent) / 60), "silences": len(silent)}})
        last = b
    moves(last, len(pts) - 1)
    for p in pauses:      # kept on the trip it is part of: the repeat rule's memory, and the timeline can show it
        on = [s for s in out if s["kind"] == "trip" and s["t0"] <= p["t1"] and s["t1"] >= p["t0"]]
        if on:
            on[0]["info"].setdefault("pauses", []).append(p)
    if out:
        out[-1]["info"]["open"] = True   # still going when the data ends
    return out


# ---------------------------------------------------------------- DB ----

def load(conn, t0: datetime | None, t1: datetime | None = None,
         owners: list[int] | None = None, include_unowned: bool = False) -> list[dict]:
    q = ["SELECT f.id, extract(epoch FROM f.ts)::float8, f.lat, f.lon, f.acc, f.speed, d.slug, d.kind, f.stream, f.source, "
         "f.extra->'app'->>'provider', f.course "
         "FROM fix f JOIN device d ON d.id = f.device_id WHERE true "
         # fixes you excluded in the app (point_flag, latest row wins) stay in raw but never reach L1
         "AND NOT EXISTS (SELECT 1 FROM excluded_fix x WHERE x.fix_id = f.id)"]
    args: list = []
    if owners is not None:
        if include_unowned:
            q.append("AND (f.owner_id = ANY(%s) OR f.owner_id IS NULL)")
        else:
            q.append("AND f.owner_id = ANY(%s)")
        args.append(list(owners))
    if t0 is not None:
        q.append("AND f.ts >= %s"); args.append(t0)
    if t1 is not None:
        q.append("AND f.ts < %s"); args.append(t1)
    q.append("ORDER BY f.ts, f.id")
    keys = ("id", "t", "lat", "lon", "acc", "speed", "device", "kind", "stream", "source", "provider", "course")
    with conn.cursor() as cur:
        cur.execute(" ".join(q), args)
        return [dict(zip(keys, r)) for r in cur]


def beats(conn, t0: datetime | None) -> list[float]:
    q, args = "SELECT extract(epoch FROM ts)::float8 FROM heartbeat", []
    if t0 is not None:
        q += " WHERE ts >= %s"; args.append(t0)
    return [r[0] for r in conn.execute(q, args)]


def activities(conn, t0: datetime | None) -> list[tuple]:
    """Activities with GPS-relevant types, [(t0, t1, type, ext_id)] epoch s."""
    q, args = "SELECT extract(epoch FROM t0)::float8, extract(epoch FROM t1)::float8, type, ext_id FROM activity", []
    if t0 is not None:
        q += " WHERE t1 >= %s"; args.append(t0)
    try:
        return [tuple(r) for r in conn.execute(q + " ORDER BY t0", args)]
    except Exception:                      # table not there yet (old DB in a test)
        conn.rollback()
        return []


def track(conn, t0: datetime, t1: datetime, owners: list[int] | None = None,
          include_unowned: bool = False) -> tuple[list[dict], dict[str, int]]:
    """L1 for [t0, t1), worked out with PAD of context on both sides. `owners` filters the input fixes (whose history
    the L1 track is); None keeps the whole history (a legacy install with no accounts)."""
    kept, out = l1(load(conn, t0 - PAD, t1 + PAD, owners=owners, include_unowned=include_unowned))
    a, b = t0.timestamp(), t1.timestamp()
    return [f for f in kept if a <= f["t"] < b], out


def _ts(x: float) -> datetime:
    return datetime.fromtimestamp(x, timezone.utc)


def _key(kind, t0, t1, mode, lat, lon, ver):
    return (kind, round(t0), round(t1), mode, None if lat is None else round(lat, 5),
            None if lon is None else round(lon, 5), ver)


def rebuild(conn, since: datetime | None = None, dry: bool = False) -> dict:
    """Recompute L2 from the start of the last stay that began an hour or more before `since` (None = all) to
    the end of the data. Unchanged rows stay as they are; new ones are added; rows no longer produced
    get superseded_at (kept). Returns counts."""
    anchor = None
    if since is not None:
        r = conn.execute("SELECT t0 FROM layer_seg WHERE kind = 'stay' AND superseded_at IS NULL AND ver = %s "
                         "AND t0 <= %s ORDER BY t0 DESC LIMIT 1", (L2_VER, since - timedelta(hours=1))).fetchone()
        anchor = r[0] if r else None
    fixes = load(conn, anchor - PAD if anchor else None)
    kept, dropped = l1(fixes)
    if anchor:
        a = anchor.timestamp()
        kept = [f for f in kept if f["t"] >= a]
    known = []
    if anchor:            # earlier stops for the repeat rule (_pauses_on_the_way): stays and the pauses kept on trips
        for kind, t, la, lo, info in conn.execute(
                "SELECT kind, t0, lat, lon, info FROM layer_seg WHERE superseded_at IS NULL AND t0 < %s "
                "AND (kind = 'stay' OR info ? 'pauses')", (anchor,)).fetchall():
            if kind == "stay":
                known.append((t.timestamp(), la, lo))
            else:
                known += [(p["t0"], p["lat"], p["lon"]) for p in (info or {}).get("pauses", [])]
    segs = segments(kept, beats(conn, anchor), acts=activities(conn, anchor), known=known)
    active = conn.execute(
        "SELECT id, kind, t0, t1, mode, lat, lon, ver FROM layer_seg WHERE superseded_at IS NULL"
        + (" AND t0 >= %s" if anchor else ""), (anchor,) if anchor else ()).fetchall()
    have = {_key(k, t0.timestamp(), t1.timestamp(), m, la, lo, v): i for i, k, t0, t1, m, la, lo, v in active}
    want = {}
    for s in segs:
        want[_key(s["kind"], s["t0"], s["t1"], s["mode"], s["lat"], s["lon"], L2_VER)] = s
    gone = [i for k, i in have.items() if k not in want]
    new = [s for k, s in want.items() if k not in have]
    res = {"anchor": anchor, "fixes": len(fixes), "track": len(kept), "dropped": dropped, "segments": len(segs),
           "new": len(new), "superseded": len(gone), "kept": len(want) - len(new)}
    if dry:
        conn.rollback()
        return res
    from psycopg.types.json import Jsonb
    with conn.cursor() as cur:
        if gone:
            cur.execute("UPDATE layer_seg SET superseded_at = now() WHERE id = ANY(%s)", (gone,))
        for s in new:
            cur.execute("INSERT INTO layer_seg(kind, t0, t1, lat, lon, km, mode, kmh, max_kmh, n, info, ver) "
                        "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
                        (s["kind"], _ts(s["t0"]), _ts(s["t1"]), s["lat"], s["lon"], s["km"], s["mode"], s["kmh"],
                         s["max_kmh"], s["n"], Jsonb(s["info"]), L2_VER))
    conn.commit()
    return res


def run_dirty(conn, dry: bool = False) -> dict | None:
    rows = conn.execute("SELECT id, t0 FROM dirty WHERE done_at IS NULL").fetchall()
    if not rows:
        return None
    res = rebuild(conn, min(t for _, t in rows), dry=dry)
    if not dry:
        conn.execute("UPDATE dirty SET done_at = now() WHERE id = ANY(%s)", ([i for i, _ in rows],))
        conn.commit()
    res["dirty_rows"] = len(rows)
    return res


def day_segments(conn, t0: datetime, t1: datetime) -> list[dict]:
    cur = conn.execute("SELECT s.id, s.kind, s.t0, s.t1, s.lat, s.lon, s.km, s.mode, s.kmh, s.max_kmh, s.n, s.info, s.ver, "
                       "nm.name, nm.type AS name_type FROM layer_seg s LEFT JOIN LATERAL (SELECT name, type FROM seg_name "
                       "WHERE seg_id = s.id ORDER BY id DESC LIMIT 1) nm ON true "
                       "WHERE s.superseded_at IS NULL AND s.t1 >= %s AND s.t0 < %s ORDER BY s.t0", (t0, t1))
    names = [c.name for c in cur.description]
    return [dict(zip(names, r)) for r in cur.fetchall()]


def local_day(d: date) -> tuple[datetime, datetime]:
    a = datetime.combine(d, dtime(0), TZ)
    b = datetime.combine(d + timedelta(days=1), dtime(0), TZ)
    return a.astimezone(timezone.utc), b.astimezone(timezone.utc)


def describe(s: dict) -> str:
    hm = lambda t: t.astimezone(TZ).strftime("%d %b %H:%M")
    mins = round((s["t1"] - s["t0"]).total_seconds() / 60)
    if s["kind"] == "stay":
        i = s["info"] or {}
        return "%s-%s stay %d min at %s (r %s m%s)" % (hm(s["t0"]), hm(s["t1"])[-5:], mins,
                                                      s.get("name") or "%.5f,%.5f" % (s["lat"], s["lon"]),
                                                             i.get("radius_m"), ", silent %d min" % i["silent_min"] if i.get("silent_min") else "")
    if s["kind"] == "trip":
        return "%s-%s trip %d min %.1f km %s (avg %s, max %s km/h, %d fixes)" % (
            hm(s["t0"]), hm(s["t1"])[-5:], mins, s["km"], s["mode"], s["kmh"], s["max_kmh"], s["n"])
    return "%s-%s gap %d min (%.1f km apart)" % (hm(s["t0"]), hm(s["t1"])[-5:], mins, s["km"])


def main(argv=None) -> int:
    from . import db
    from .events import event
    ap = argparse.ArgumentParser()
    ap.add_argument("--dirty", action="store_true")
    ap.add_argument("--rebuild", action="store_true")
    ap.add_argument("--day")
    ap.add_argument("--dry", action="store_true")
    a = ap.parse_args(argv)
    with db.connect() as conn:
        db.migrate(conn)
        if a.day:
            t0, t1 = local_day(date.fromisoformat(a.day))
            for s in day_segments(conn, t0, t1):
                print(describe(s))
            return 0
        try:
            res = rebuild(conn, None, dry=a.dry) if a.rebuild else run_dirty(conn, dry=a.dry)
        except Exception as e:
            event("layers", ok=False, error="%s: %s" % (type(e).__name__, str(e)[:300]))
            raise
        if res is not None:
            print(db.dumps(res))
            if not a.dry:
                event("layers", ok=True, ver=L2_VER, rebuild=a.rebuild, **{k: v for k, v in res.items() if k != "anchor"},
                      anchor=res["anchor"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
