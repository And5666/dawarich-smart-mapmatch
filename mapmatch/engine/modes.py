"""Travel-mode labelling.

Labels are walk, cycle, drive, train and stay. Stays come from stay detection.
Each movement leg gets a Viterbi pass over robust per-fix speed and railway
proximity with a high switch cost, then runs that are too short to be an
activity merge into a neighbour. Valhalla is not consulted here; the matcher
settles walk/cycle/drive ambiguity later by comparing fits.
"""
from __future__ import annotations

import math
from typing import Any

from . import rail, railnet
from .fill import at_station, rail_path
from .geo import haversine
from .stays import find_dwells, find_milling, find_stays

MODES = ("walk", "cycle", "drive", "train")
SWITCH_COST = 6.0
MIN_RUN_S = 90
MIN_RUN_FIXES = 4
RAIL_NEAR_M = 40.0
# A walk run slower than this next to a train is the way to or from the platform; it is never folded into the train.
SLOW_WALK_KMH = 10.0
VMAX_KMH = {"walk": 16.0, "cycle": 50.0, "drive": 200.0, "train": 260.0}
# Evidence is counted per half-minute, not per fix: a phone logging every 30 s
# and a bike computer logging every second must need the same stretch of
# riding to change mode. Fixes further apart than this count once.
REF_DT_S = 30.0
# A train that never gets going is a ride or a drive beside the railway.
TRAIN_MIN_P90_KMH = 40.0
# A car gets above 45 km/h somewhere; a road bike holds 25-35 km/h for an
# hour without doing so. Only a closely logged drive shows its top speed:
# a fix every 30 s can miss every fast moment of a drive through town.
CYCLE_TOP_KMH = 45.0
DENSE_DT_S = 10
DENSE_MIN_FIXES = 20
# Walking, however brisk, moves at 4-6 km/h; a closely logged "walk" that
# moves at 7 km/h and more for most of its moving time is a slow ride
# (climbing, a towpath, riding with someone) with stops in it.
FAST_WALK_P50_KMH = 7.0
FAST_WALK_P75_KMH = 8.5
MOVING_KMH = 3.0
SPARSE_S = 20             # neighbours this far apart in time: sparse logging
# One vehicle between stops: a bike does not turn into a car, or a car into a
# bike, without stopping. Where a ride and a drive touch with no stop between
# them, and the drive really reached car speed, the "ride" is the car slowing
# down (the last streets into town, a car park, a queue).
CAR_PROOF_KMH = 45.0
# A short, quick hop next to a car journey with only stops in between (to the
# shop, to the next car park) is the car too. A real ride after driving
# somewhere is longer and slower than this.
HOP_MAX_S = 900
HOP_P50_KMH = 20.0
HOP_P90_KMH = 27.0


def speeds(fixes: list[dict[str, Any]]) -> list[float]:
    """Per-fix speed in km/h, then a 5-fix median.

    The phone's own velocity (m/s, Doppler) is preferred when it is positive:
    on this data it agrees with position-derived speed (median ratio 1.06)
    and is not fooled by sparse or batched timestamps. Zero means "unknown"
    as often as "still", so it falls back to the central difference.
    """
    n = len(fixes)
    if n < 2:
        v = fixes[0].get("velocity") if fixes else None
        return [float(v) * 3.6 if v and v > 0 else 0.0] * n
    raw = []
    for i in range(n):
        a = fixes[max(0, i - 1)]
        b = fixes[min(n - 1, i + 1)]
        dt = b["timestamp"] - a["timestamp"]
        d = haversine(a["lat"], a["lon"], b["lat"], b["lon"])
        pos = d / dt * 3.6 if dt > 0 else 0.0
        dv = fixes[i].get("velocity")
        if dv is not None and dv > 0:
            dev = float(dv) * 3.6
            # The reading is the speed at one instant. With a fix every half
            # minute or more that instant can be a junction or a bend while
            # the minute around it was driven at 50 (a drive then reads like a
            # bike ride), and some phones repeat a stale reading. The ground
            # covered cannot lie that way: it is a floor on the average speed,
            # less what the position error could add. The floor is the slower
            # of the hop before and the hop after, so that one GPS jump, which
            # shows in only one of them, does not turn a ride into a drive.
            if dt >= SPARSE_S and 0 < i < n - 1:
                raw.append(max(dev, min(_hop_floor(a, fixes[i]), _hop_floor(fixes[i], b))))
            else:
                raw.append(dev)
            continue
        raw.append(pos)
    out = []
    for i in range(n):
        w = sorted(raw[max(0, i - 2): i + 3])
        out.append(w[len(w) // 2])
    return out


def _hop_floor(p: dict[str, Any], q: dict[str, Any]) -> float:
    """The least average speed (km/h) between two fixes that their positions allow."""
    dt = q["timestamp"] - p["timestamp"]
    if dt <= 0:
        return 0.0
    d = haversine(p["lat"], p["lon"], q["lat"], q["lon"])
    slack = min(p.get("accuracy") or 25.0, 60.0) + min(q.get("accuracy") or 25.0, 60.0)
    return max(0.0, d - slack) / dt * 3.6


def near_rail(fixes: list[dict[str, Any]]) -> list[bool]:
    """Per fix: on a railway? Smoothed over 5 fixes so one fix in a gap of the
    GTFS shapes (or one poor fix) does not break a train run."""
    hits = []
    for p in fixes:
        try:
            nr = rail.nearest(p["lat"], p["lon"])
        except FileNotFoundError:
            nr = None
        # The GB timetable shapes, or a railway network built from OpenStreetMap.
        hits.append(bool(nr and nr["dist"] <= RAIL_NEAR_M) or railnet.distance(p["lat"], p["lon"]) <= RAIL_NEAR_M)
    out = []
    for i in range(len(hits)):
        w = hits[max(0, i - 2): i + 3]
        # A window cut short by the end of the fixes is not enough to pull a fix onto the rail: the first fix
        # of a trip (the stay's last fix, 2.12.7) is a walk to the platform, not a train.
        out.append(hits[i] or (len(w) == 5 and sum(w) * 2 > len(w)))
    return out


def _cost(mode: str, v: float, on_rail: bool) -> float:
    if mode == "walk":
        return 0.0 if v <= 7 else min(40.0, ((v - 7) / 3.0) ** 2)
    if mode == "cycle":
        if v < 5:
            return 1.6
        if v < 8:
            return 0.7
        if v <= 30:
            return 0.15
        return min(40.0, 0.15 + ((v - 30) / 6.0) ** 2)
    if mode == "drive":
        if v < 5:
            return 2.2
        if v < 15:
            return 1.2
        if v < 25:
            return 0.5
        if v > 180:
            return min(40.0, ((v - 180) / 15.0) ** 2)   # no car does 300 km/h; a train can
        return 0.0
    # train: being on a railway at speed is strong evidence. Roads that run
    # beside a railway are settled later by comparing rail and road fits.
    if not on_rail:
        return 6.0
    if v < 10:
        return 1.2
    if v < 30:
        return -0.5
    return -1.5


def weights(fixes: list[dict[str, Any]]) -> list[float]:
    """How much of the half-minute evidence unit each fix stands for."""
    n = len(fixes)
    if n < 2:
        return [1.0] * n
    out = []
    for i in range(n):
        a = fixes[max(0, i - 1)]["timestamp"]
        b = fixes[min(n - 1, i + 1)]["timestamp"]
        span = (b - a) / (2.0 if 0 < i < n - 1 else 1.0)
        out.append(max(0.02, min(1.0, span / REF_DT_S)))
    return out


def _viterbi(v: list[float], rails: list[bool], w: list[float] | None = None,
             modes: tuple[str, ...] = MODES) -> list[str]:
    n = len(v)
    w = w or [1.0] * n
    cost = {m: w[0] * _cost(m, v[0], rails[0]) for m in modes}
    back: list[dict[str, str]] = []
    for i in range(1, n):
        new: dict[str, float] = {}
        bp: dict[str, str] = {}
        for m in modes:
            best_prev = min(modes, key=lambda p: cost[p] + (0.0 if p == m else SWITCH_COST))
            new[m] = cost[best_prev] + (0.0 if best_prev == m else SWITCH_COST) + w[i] * _cost(m, v[i], rails[i])
            bp[m] = best_prev
        back.append(bp)
        cost = new
    m = min(modes, key=lambda k: cost[k])
    out = [m]
    for bp in reversed(back):
        m = bp[m]
        out.append(m)
    return out[::-1]


def _fast_trains(leg: list[dict[str, Any]], out: list[str]) -> bool:
    """Every train run in the leg reaches train speed."""
    for m, a, b in runs(out):
        if m == "train" and summary_speed(leg[a:b])["p90"] < TRAIN_MIN_P90_KMH:
            return False
    return True


def _slow_drives_are_rides(leg: list[dict[str, Any]], v: list[float], out: list[str]) -> None:
    """Closely logged "driving" that never passes cycling speed is a ride."""
    idx = [k for k, m in enumerate(out) if m == "drive"]
    if len(idx) < DENSE_MIN_FIXES:
        return
    dts = sorted(leg[k]["timestamp"] - leg[k - 1]["timestamp"] for k in idx if k > 0)
    if not dts or dts[len(dts) // 2] > DENSE_DT_S:
        return
    top = sorted(v[k] for k in idx)
    if top[min(len(top) - 1, int(len(top) * 0.98))] <= CYCLE_TOP_KMH:
        for k in idx:
            out[k] = "cycle"


def _fast_walks_are_rides(leg: list[dict[str, Any]], v: list[float], out: list[str],
                          forced: list[bool]) -> None:
    """Closely logged "walking" that moves at riding speed is a ride."""
    for m, a, b in runs(out):
        if m != "walk" or b - a < DENSE_MIN_FIXES or any(forced[a:b]):
            continue
        dts = sorted(leg[k]["timestamp"] - leg[k - 1]["timestamp"] for k in range(a + 1, b))
        if dts[len(dts) // 2] > DENSE_DT_S:
            continue
        moving = sorted(v[k] for k in range(a, b) if v[k] > MOVING_KMH)
        if len(moving) < DENSE_MIN_FIXES:
            continue
        if moving[len(moving) // 2] >= FAST_WALK_P50_KMH and moving[int(len(moving) * 0.75)] >= FAST_WALK_P75_KMH:
            out[a:b] = ["cycle"] * (b - a)


def runs(labels: list[str]) -> list[tuple[str, int, int]]:
    out = []
    i = 0
    while i < len(labels):
        j = i + 1
        while j < len(labels) and labels[j] == labels[i]:
            j += 1
        out.append((labels[i], i, j))
        i = j
    return out


TRAIN_HOLE_MIN_M = 800.0      # a hole at least this long between two fixes (one Underground stop)
TRAIN_HOLE_MIN_KMH = 9.0      # crossed faster than anyone walks that far (fill.LONG_WALK_KMH)
TRAIN_HOLE_MAX_KMH = 220.0
TRAIN_HOLE_STATION_M = 300.0


def _near_station(p: dict[str, Any]) -> bool:
    return at_station(p, TRAIN_HOLE_STATION_M)


def _train_holes(fixes: list[dict[str, Any]], labels: list[str], forced: list[bool], pinned: list[bool]) -> None:
    """A ride with nothing recorded on the way (the Underground, a phone in a
    pocket on a train) shows as two fixes kilometres apart. With no speeds in
    between it was labelled a walk and got a walking route. It is a train
    when a railway joins the two ends, the timing fits one, and the ends are
    at stations (or the train carries on from there): the two fixes are then
    labelled train, and the gap between them is filled along the rails."""
    steps = sorted(b["timestamp"] - a["timestamp"] for a, b in zip(fixes, fixes[1:]))
    usual = steps[len(steps) // 2] if steps else 0.0
    for k in range(len(fixes) - 1):
        a, b = fixes[k], fixes[k + 1]
        if forced[k] or forced[k + 1] or (labels[k] == "train" and labels[k + 1] == "train"):
            continue
        dt = b["timestamp"] - a["timestamp"]
        # Only where the speeds said nothing, or where the logging really
        # stopped: a drive or a ride logged once a minute also has fixes a
        # kilometre apart, and passes stations.
        quiet = labels[k] in ("walk", "stay", "train") and labels[k + 1] in ("walk", "stay", "train")
        if not quiet and dt < max(180.0, 4.0 * usual):
            continue
        chord = haversine(a["lat"], a["lon"], b["lat"], b["lon"])
        if dt < 60 or chord < TRAIN_HOLE_MIN_M or chord / dt * 3.6 < TRAIN_HOLE_MIN_KMH:
            continue
        if not ((_near_station(a) or labels[k] == "train") and (_near_station(b) or labels[k + 1] == "train")):
            continue
        path = rail_path(a, b)
        if not path:
            continue
        length = sum(haversine(p[0], p[1], q[0], q[1]) for p, q in zip(path, path[1:]))
        if length > 1.6 * chord + 500.0 or length / dt * 3.6 > TRAIN_HOLE_MAX_KMH:
            continue
        for x in (k, k + 1):
            labels[x] = "train"
            pinned[x] = True


def _detailed(fixes: list[dict[str, Any]], i: int, j: int) -> bool:
    """Logged every few seconds (a watch, a bike computer)."""
    if j - i < DENSE_MIN_FIXES:
        return False
    dts = sorted(fixes[k]["timestamp"] - fixes[k - 1]["timestamp"] for k in range(i + 1, j))
    return dts[len(dts) // 2] <= DENSE_DT_S


def _one_vehicle(fixes: list[dict[str, Any]], labels: list[str], held: list[bool]) -> None:
    """Rides that are really the car: see CAR_PROOF_KMH and HOP_MAX_S."""
    n = len(labels)
    if n < 2:
        return
    v = speeds(fixes)

    def pct(i: int, j: int, f: float) -> float:
        s = sorted(v[i:j])
        return s[min(len(s) - 1, int(len(s) * f))] if s else 0.0

    changed = True
    while changed:
        changed = False
        rs = runs(labels)
        for k, (m, i, j) in enumerate(rs):
            if m != "cycle" or any(held[i:j]) or _detailed(fixes, i, j):
                continue
            # Touching a drive that reached car speed, no stop between.
            for kk in (k - 1, k + 1):
                if 0 <= kk < len(rs) and rs[kk][0] == "drive" and max(v[rs[kk][1]:rs[kk][2]], default=0.0) >= CAR_PROOF_KMH:
                    labels[i:j] = ["drive"] * (j - i)
                    changed = True
                    break
            if changed:
                break
            # A short quick hop, with a drive on the other side of a stop.
            dur = fixes[j - 1]["timestamp"] - fixes[i]["timestamp"]
            if dur > HOP_MAX_S or not (pct(i, j, 0.5) >= HOP_P50_KMH or pct(i, j, 0.9) >= HOP_P90_KMH):
                continue
            for step in (-1, 1):
                kk = k + step
                while 0 <= kk < len(rs) and rs[kk][0] == "stay":
                    kk += step
                if 0 <= kk < len(rs) and kk != k + step and rs[kk][0] == "drive":
                    labels[i:j] = ["drive"] * (j - i)
                    changed = True
                    break
            if changed:
                break


ROAD_HOP_M = 10000.0       # one hop between two fixes at least this far,
ROAD_HOP_KMH = 60.0        # at least this fast on average (a straight line: the road was longer still)
ROAD_HOP_SHARE = 0.5       # and at least this much of the whole run


def _road_hops(fixes: list[dict[str, Any]], labels: list[str], held: list[bool]) -> None:
    """A ride or walk that is mostly one long hop at road speed is a car.

    The speeds of a run are measured between its own fixes, so the hop into the
    stop it ends at (or out of the one it starts from) counted for nothing: a
    motorway drive with the phone silent, 90 km in 71 minutes between a few
    slow fixes in town and a service area, came out as cycling."""
    n = len(fixes)
    for m, a, b in runs(labels):
        if m not in ("walk", "cycle") or any(held[a:b]):
            continue
        lo = a - 1 if a > 0 and labels[a - 1] == "stay" else a
        hi = b if b < n and labels[b] == "stay" else b - 1
        hops = [(haversine(fixes[k]["lat"], fixes[k]["lon"], fixes[k + 1]["lat"], fixes[k + 1]["lon"]),
                 _hop_floor(fixes[k], fixes[k + 1])) for k in range(lo, hi)]
        total = sum(d for d, _ in hops)
        if any(d >= ROAD_HOP_M and v >= ROAD_HOP_KMH and d >= ROAD_HOP_SHARE * total for d, v in hops):
            labels[a:b] = ["drive"] * (b - a)


def _merge_short(fixes: list[dict[str, Any]], labels: list[str], forced: list[bool]) -> None:
    """Merge movement runs too short to be an activity into a neighbour."""
    changed = True
    while changed:
        changed = False
        rs = runs(labels)
        for k, (m, i, j) in enumerate(rs):
            if m == "stay" or any(forced[i:j]):
                continue
            dur = fixes[j - 1]["timestamp"] - fixes[i]["timestamp"]
            if j - i >= MIN_RUN_FIXES and dur >= MIN_RUN_S:
                continue
            # Only merge into a mode that could physically cover this stretch:
            # a short fast burst before a walk is a ride, not a fast walk.
            v = sorted(speeds(fixes[max(0, i - 1):min(len(fixes), j + 1)]))
            fast = v[len(v) // 2] if v else 0.0
            cands = []
            for kk in (k - 1, k + 1):
                if 0 <= kk < len(rs) and rs[kk][0] != "stay":
                    nm, ni, nj = rs[kk]
                    if fast > VMAX_KMH.get(nm, 200.0):
                        continue
                    if nm == "train" and m == "walk" and fast < SLOW_WALK_KMH:
                        continue          # a slow walk is the way to the platform, not part of the ride
                    cands.append((fixes[nj - 1]["timestamp"] - fixes[ni]["timestamp"], nm))
            if not cands:
                continue
            pick = max(cands)[1]
            if pick != m:
                for x in range(i, j):
                    labels[x] = pick
                changed = True
                break


def label(fixes: list[dict[str, Any]], overrides: list[dict[str, Any]] | None = None
          ) -> tuple[list[str], list[bool], list[str]]:
    """Return (labels, forced, keys) per fix.

    keys separate runs: two different stays next to each other (a data gap
    between two places) share the label "stay" but not the key.
    """
    n = len(fixes)
    labels = ["walk"] * n
    forced = [False] * n
    stay_id = [-1] * n
    stays = find_stays(fixes, trim=True)
    for sid, (a, b) in enumerate(stays):
        for k in range(a, b):
            labels[k] = "stay"
            stay_id[k] = sid
    dwell = [False] * n
    ov_id = [-1] * n
    for oi, ov in enumerate(overrides or []):
        for k, p in enumerate(fixes):
            if int(ov["t0"]) <= p["timestamp"] <= int(ov["t1"]):
                labels[k] = ov["mode"]
                forced[k] = True
                ov_id[k] = oi

    rails = near_rail(fixes)
    # Viterbi per leg: maximal runs that are neither stay nor forced. Speeds
    # are computed per leg so the smoothing never averages in a stay.
    i = 0
    while i < n:
        if labels[i] == "stay" or forced[i]:
            i += 1
            continue
        j = i
        while j < n and labels[j] != "stay" and not forced[j]:
            j += 1
        leg = fixes[i:j]
        v, w = speeds(leg), weights(leg)
        out = _viterbi(v, rails[i:j], w)
        if any(m == "train" for m, _, _ in runs(out)) and not _fast_trains(leg, out):
            out = _viterbi(v, rails[i:j], w, tuple(m for m in MODES if m != "train"))
        _slow_drives_are_rides(leg, v, out)
        labels[i:j] = out
        i = j
    pinned = [False] * n
    _train_holes(fixes, labels, forced, pinned)
    # A pinned fix is kept like one set by hand, without being reported as such.
    held = [f or p for f, p in zip(forced, pinned)]
    _merge_short(fixes, labels, held)
    _walk_through_pauses(fixes, labels, forced, stay_id, dwell)
    # Wider, slower stops the stay radius misses (see stays.find_dwells),
    # looked for in what is still movement at this point: ordinary stays keep
    # their own fixes and stay single dots, and a short pause that was just
    # folded into its walk can be part of a long one. Only where the trip
    # starts or ends (nothing but stays beyond it): that is arriving somewhere
    # and lingering. In the middle of a trip a slow stretch is left to the
    # rules above (a scramble at 0.6 km/h with a rest on the ridge is a walk).
    sid = len(stays)
    i = 0
    found = False
    while i < n:
        if labels[i] == "stay" or forced[i]:
            i += 1
            continue
        j = i
        while j < n and labels[j] != "stay" and not forced[j]:
            j += 1
        part = fixes[i:j]
        slow = find_dwells(part)
        # ...and anywhere in a walk or a ride, five minutes of milling about on one spot.
        mill = [(a, b) for a, b in find_milling(part)
                if all(labels[i + k] in ("walk", "cycle", "drive") for k in range(a, b))
                and not any(a < d and c < b for c, d in slow)]
        for a, b in sorted(slow + mill):
            if (a, b) in slow and not (all(m == "stay" for m in labels[:i + a]) or all(m == "stay" for m in labels[i + b:])):
                continue
            for k in range(i + a, i + b):
                labels[k] = "stay"
                stay_id[k] = sid
                dwell[k] = True
            sid += 1
            found = True
        i = j
    if found:
        # One or two fixes left between a drive and the stop it ends at.
        _merge_short(fixes, labels, held)
    _road_hops(fixes, labels, held)
    _one_vehicle(fixes, labels, held)
    # Judged over the whole walk, pauses included, not leg by leg.
    _fast_walks_are_rides(fixes, speeds(fixes) if n else [], labels, forced)
    # (2.13.0 relabelled every interval faster than the label's limit to the next mode up here,
    # `_impossible_steps`. Not called since 2.13.0: on 1 Hz phone and bike-computer tracks single
    # GPS intervals pass 16 / 50 km/h all the time, and 82 trips were cut into dozens of 2-fix drive and
    # cycle bits, 19 Garmin rides and hikes gained drive, 4 trips newly failed the sweep.)
    # Each override is its own run, so a split segment keeps both halves even
    # while they share a mode.
    # A train run that contains such a hole is one ride: keep it one segment.
    for m, a, b in runs(labels):
        if m == "train" and any(pinned[a:b]):
            for x in range(a, b):
                pinned[x] = not forced[x]
    keys = [f"ov{ov_id[k]}:{labels[k]}" if forced[k] else
            f"auto:{labels[k]}" if pinned[k] and labels[k] == "train" else
            f"{'dwell' if dwell[k] else 'stay'}{stay_id[k]}" if labels[k] == "stay" else labels[k] for k in range(n)]
    return labels, forced, keys


WALK_PAUSE_S = 1500
TURN_BACK_DEG = 120.0      # out one way, back the other: a pause where the walk turns round
TURN_BACK_M = 30.0         # judged from fixes at least this far from the pause
TURN_BACK_S = 300          # and within this long of it


def _turns_back(fixes: list[dict[str, Any]], i: int, j: int) -> bool:
    """The walk leaves the pause [i, j) back the way it came. Kept as a stop, the way out
    and the way back are matched on their own; folded into the walk, the map has no U-turn
    in the middle of a street and the line goes round the block (seen once:
    7 min stood in a shop doorway, 115 m round a garden he never walked round)."""
    from .geo import bearing
    from .stays import centroid
    c = centroid(fixes[i:j])
    t0, t1 = fixes[i]["timestamp"], fixes[j - 1]["timestamp"]
    a = next((p for p in reversed(fixes[:i]) if t0 - p["timestamp"] <= TURN_BACK_S
              and haversine(p["lat"], p["lon"], c[0], c[1]) >= TURN_BACK_M), None)
    b = next((p for p in fixes[j:] if p["timestamp"] - t1 <= TURN_BACK_S
              and haversine(p["lat"], p["lon"], c[0], c[1]) >= TURN_BACK_M), None)
    if a is None or b is None:
        return False
    d = abs(bearing(a["lat"], a["lon"], c[0], c[1]) - bearing(c[0], c[1], b["lat"], b["lon"])) % 360.0
    return min(d, 360.0 - d) >= TURN_BACK_DEG


def _walk_through_pauses(fixes: list[dict[str, Any]], labels: list[str], forced: list[bool],
                         stay_id: list[int], dwell: list[bool]) -> None:
    """A short stop with walking on both sides is part of the walk.

    A hike is a string of pauses (a view, a scramble, lunch on a ridge); as
    stays they cut the line into pieces and the day reads as mostly stationary.
    Stops at the ends of a trip, or next to anything but walking, stay stays.
    """
    n = len(labels)
    i = 0
    while i < n:
        if labels[i] != "stay" or forced[i]:
            i += 1
            continue
        j = i
        while j < n and labels[j] == "stay" and stay_id[j] == stay_id[i] and not forced[j]:
            j += 1
        before = labels[i - 1] if i > 0 else ""
        after = labels[j] if j < n else ""
        if before == "walk" and after == "walk" and \
                fixes[j - 1]["timestamp"] - fixes[i]["timestamp"] < WALK_PAUSE_S and \
                not _turns_back(fixes, i, j):
            for k in range(i, j):
                labels[k] = "walk"
                stay_id[k] = -1
                dwell[k] = False
        i = j


def summary_speed(fixes: list[dict[str, Any]]) -> dict[str, float]:
    v = sorted(speeds(fixes))
    if not v:
        return {"median": 0.0, "p90": 0.0}
    return {"median": v[len(v) // 2], "p90": v[min(len(v) - 1, int(math.ceil(len(v) * 0.9)) - 1)]}


# The three helpers below and _impossible_steps come from 2.13.0 and keep its unit tests, but since
# 2.13.0 nothing decides a mode with them (see api._choose_road and the end of label()).
# A car holds a road speed for minutes; a bike only passes it on a descent, for
# seconds. That is a length of time above a speed, not a share of samples, so it
# holds at any sampling rate: a fix every half minute is enough to see a car
# travel a kilometre at 45 km/h, and a bike cannot fake it.
DRIVE_HOLD_KMH = 40.0
DRIVE_HOLD_S = 60.0


def interval_speeds(fixes: list[dict[str, Any]]) -> list[float]:
    """Speed in km/h between consecutive fixes, one per interval.

    Deliberately not the smoothed `speeds()`: this asks how long a speed was
    held, and a 5-fix median erases the fast intervals of a sparsely logged
    track, which is exactly the evidence wanted here."""
    out = []
    for a, b in zip(fixes, fixes[1:]):
        dt = b["timestamp"] - a["timestamp"]
        d = haversine(a["lat"], a["lon"], b["lat"], b["lon"])
        out.append(d / dt * 3.6 if dt > 0 else 0.0)
    return out


def sustained_above(fixes: list[dict[str, Any]], kmh: float) -> float:
    """Seconds in the longest unbroken run of intervals above `kmh`.

    Always measured on interval speeds, so the result is a duration; the
    smoothed `speeds()` is one value per fix and would not line up."""
    v = interval_speeds(fixes)
    best = 0.0
    cur = 0.0
    for k, sp in enumerate(v):
        dt = fixes[k + 1]["timestamp"] - fixes[k]["timestamp"]
        if dt <= 0:
            continue
        if sp > kmh:
            cur += dt
            best = max(best, cur)
        else:
            cur = 0.0
    return best


def holds_driving_speed(fixes: list[dict[str, Any]]) -> bool:
    """True when the track stayed above cycling speed long enough that it cannot
    have been a bike. Speed is measured per fix, but the evidence is duration."""
    return sustained_above(fixes, DRIVE_HOLD_KMH) >= DRIVE_HOLD_S


# The phone's Doppler speed is instantaneous, so it is not limited by how often
# the track was logged: one reading of 55 km/h is a car whatever the fix
# interval. A bike cannot hold that and rarely reaches it at all. The first and
# last fixes are left out: the first often carries the speed of the movement
# before the trip began (a car pulling up, the phone starting to log).
DEVICE_PEAK_KMH = 50.0


def device_peak_kmh(fixes: list[dict[str, Any]]) -> float:
    """Highest Doppler speed that the positions back up.

    Doppler is instantaneous, so it is not limited by how often the track was
    logged — but a single reading can be a glitch, and the first fixes of a trip
    often carry the speed of whatever happened before it. A reading is only
    believed when the ground covered either side of it agrees within a fifth:
    a car at 55 km/h moves 45 m in three seconds, and no glitch does that.
    """
    v = interval_speeds(fixes)
    best = 0.0
    for i in range(1, len(fixes) - 1):
        dv = fixes[i].get("velocity")
        if not dv or dv <= 0:
            continue
        sp = float(dv) * 3.6
        if sp < DEVICE_PEAK_KMH:
            continue
        either = max(v[i - 1] if i - 1 < len(v) else 0.0, v[i] if i < len(v) else 0.0)
        if either >= DEVICE_PEAK_KMH * 0.8:      # 40 km/h of real ground covered
            best = max(best, sp)
    return best


def _impossible_steps(fixes: list[dict[str, Any]], labels: list[str],
                      held: list[bool]) -> None:
    """A walk cannot cover ground faster than walking speed, nor a ride faster
    than a bike: an interval that beats the label's own limit means the label is
    wrong there, however the speeds either side averaged out.

    This matters past the colour. A gap filled in a mode that could not have
    covered it is refused, and then left undrawn — a trip with a hole in it and
    a note that it could not be routed, when a car had simply driven it. The
    stretch is relabelled to the next mode up so the gap is filled by something
    that could have done it. It runs last, so a short stretch is not merged into
    its neighbours and swallowed.
    """
    for m, a, b in runs(labels):
        if m not in ("walk", "cycle"):
            continue
        top = VMAX_KMH[m]
        for k in range(a + 1, b):
            if held[k] or held[k - 1]:
                continue
            dt = fixes[k]["timestamp"] - fixes[k - 1]["timestamp"]
            if dt <= 0:
                continue
            d = haversine(fixes[k - 1]["lat"], fixes[k - 1]["lon"], fixes[k]["lat"], fixes[k]["lon"])
            kmh = d / dt * 3.6
            if kmh <= top:
                continue
            up = "cycle" if kmh <= VMAX_KMH["cycle"] else "drive"
            labels[k - 1] = up
            labels[k] = up
