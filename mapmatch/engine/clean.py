"""Remove fixes that must not steer matching.

Nothing is deleted from the record: dropped fixes are returned with a reason
so callers can show them. Matching only sees the kept fixes.
"""
from __future__ import annotations

import math
from typing import Any

from . import ground
from .geo import haversine

MAX_ACCURACY_M = 150.0
TELEPORT_KMH = 400.0
ISOLATED_S = 30 * 86400  # a fix a month away from both neighbours is a bad clock
MIN_TS = 946684800       # 2000-01-01


def _kmh(a: dict[str, Any], b: dict[str, Any]) -> float:
    dt = abs(b["timestamp"] - a["timestamp"])
    d = haversine(a["lat"], a["lon"], b["lat"], b["lon"])
    if dt <= 0:
        return 0.0 if d < 1 else 1e9
    return d / dt * 3.6


def clean(points: list[dict[str, Any]], jitter: bool = False
          ) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Return (kept, dropped). Kept fixes are sorted copies; dropped carry `_drop`.

    jitter=True also drops to-and-fro hops (see dejitter). Matching asks for
    it; trip splitting does not, so trips stay cut exactly where they were."""
    pts = sorted((dict(p) for p in points), key=lambda p: (int(p["timestamp"]), p["lat"], p["lon"]))
    dropped: list[dict[str, Any]] = []

    def drop(p: dict[str, Any], why: str) -> None:
        p["_drop"] = why
        dropped.append(p)

    # Exact duplicates and same-second duplicates: keep the most accurate.
    out: list[dict[str, Any]] = []
    for p in pts:
        p["timestamp"] = int(p["timestamp"])
        if p["timestamp"] < MIN_TS:
            drop(p, "bad_time")
            continue
        acc = p.get("accuracy")
        if acc is not None and acc > MAX_ACCURACY_M:
            drop(p, "low_accuracy")
            continue
        if out and out[-1]["timestamp"] == p["timestamp"]:
            q = out[-1]
            if (p.get("accuracy") or 99.0) < (q.get("accuracy") or 99.0):
                out[-1] = p
                drop(q, "duplicate")
            else:
                drop(p, "duplicate")
            continue
        out.append(p)

    # A fix far in time from both neighbours is a bad clock, not a trip.
    kept: list[dict[str, Any]] = []
    for i, p in enumerate(out):
        before = p["timestamp"] - out[i - 1]["timestamp"] if i else None
        after = out[i + 1]["timestamp"] - p["timestamp"] if i + 1 < len(out) else None
        if len(out) > 1 and (before is None or before > ISOLATED_S) and (after is None or after > ISOLATED_S):
            drop(p, "bad_time")
            continue
        kept.append(p)
    out = kept

    # To-and-fro hops go first: between two false positions the true one looks
    # like the spike, and the spike test below would throw away the wrong fix.
    if jitter:
        out, hops = dejitter(out)
        dropped.extend(hops)
        out, hops = _side_steps(out)
        dropped.extend(hops)
        out, hops = _unsure_fixes(out)
        dropped.extend(hops)
        out, hops = _sideways(out)
        dropped.extend(hops)
        out, hops = _afloat(out)
        dropped.extend(hops)
        out, hops = _settle(out)
        dropped.extend(hops)

    # Spikes: one fix that sticks out from an otherwise straight-ish path.
    changed = True
    while changed:
        changed = False
        kept = []
        for i, b in enumerate(out):
            if 0 < i < len(out) - 1:
                a, c = kept[-1] if kept else out[i - 1], out[i + 1]
                d1 = haversine(a["lat"], a["lon"], b["lat"], b["lon"])
                d2 = haversine(b["lat"], b["lon"], c["lat"], c["lon"])
                d3 = haversine(a["lat"], a["lon"], c["lat"], c["lon"])
                spike = d1 > 150 and d2 > 150 and d1 + d2 > 2.0 * d3 + 500
                tele = _kmh(a, b) > TELEPORT_KMH and _kmh(b, c) > TELEPORT_KMH and _kmh(a, c) < TELEPORT_KMH
                if spike or tele:
                    drop(b, "spike")
                    changed = True
                    continue
            kept.append(b)
        out = kept

    # Teleports: a pair with an impossible speed. Drop whichever fix, once
    # removed, leaves its neighbours consistent. A short excursion (up to
    # three fixes away and back) is dropped whole. If it is still ambiguous,
    # keep both; trip and leg splitting break the line there instead.
    kept = []
    i = 0
    while i < len(out):
        p = out[i]
        if kept and _kmh(kept[-1], p) > TELEPORT_KMH and \
                haversine(kept[-1]["lat"], kept[-1]["lon"], p["lat"], p["lon"]) > 1000:
            a = kept[-1]
            prev = kept[-2] if len(kept) > 1 else None
            nxt = out[i + 1] if i + 1 < len(out) else None
            a_bad = prev is not None and _kmh(prev, p) < TELEPORT_KMH
            p_bad = nxt is not None and _kmh(a, nxt) < TELEPORT_KMH
            if a_bad and not p_bad:
                drop(kept.pop(), "teleport")
                continue
            if p_bad and not a_bad:
                drop(p, "teleport")
                i += 1
                continue
            back = next((k for k in range(i + 1, min(len(out), i + 4))
                         if _kmh(a, out[k]) < TELEPORT_KMH and
                         haversine(a["lat"], a["lon"], out[k]["lat"], out[k]["lon"]) <
                         haversine(a["lat"], a["lon"], p["lat"], p["lon"]) / 2), None)
            if back is not None:
                for k in range(i, back):
                    drop(out[k], "teleport")
                i = back
                continue
        kept.append(p)
        i += 1
    for k, p in enumerate(kept):
        p["_i"] = k
    dropped.sort(key=lambda p: p["timestamp"])
    return kept, dropped


# A phone left indoors can report positions that hop hundreds of metres to and
# fro every few seconds (seen in a supermarket: 15 minutes of 150-650 m jumps
# at 20-115 km/h, reversing at nearly every fix, while a watch showed the stop).
# Nothing travels like that, but the test is deliberately narrow, because a
# drive that turns round, or a moving phone that keeps flashing one stale
# position, also reverses a lot: fixes are only dropped when the track comes
# to a place at an ordinary speed, keeps returning to it between at least
# JITTER_MIN_HOPS separate hops away, and leaves it at an ordinary speed.
JITTER_LEG_M = 100.0        # both legs of a reversal are at least this long
JITTER_LEG_KMH = 10.0       # and at least this fast (not a person turning round)
JITTER_TURN_COS = -0.7      # a reversal: the heading turns by more than ~135 degrees
JITTER_CHAIN_S = 240        # reversals this close together belong to one episode
JITTER_MIN_TURNS = 3        # an episode needs this many reversals
JITTER_FAST_KMH = 40.0      # and this many legs at a speed no shuttle run reaches
JITTER_FAST_LEGS = 2
JITTER_RETURN_S = 600       # home fixes this close in time are one sitting
JITTER_HOME_M = 75.0        # fixes this close to where the phone really was are kept
JITTER_MIN_HOPS = 3


def dejitter(fixes: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Return (kept, dropped): the fixes of to-and-fro hops away from the place
    the phone sat at, marked "jitter"."""
    out = list(fixes)
    dropped: list[dict[str, Any]] = []
    for _ in range(6):
        gone = _hops(out)
        if not gone:
            break
        for i in sorted(gone):
            out[i]["_drop"] = "jitter"
            dropped.append(out[i])
        out = [p for i, p in enumerate(out) if i not in gone]
    return out, dropped


def _hops(out: list[dict[str, Any]]) -> set[int]:
    """Indexes of the hop fixes of the first sitting found, or an empty set."""
    n = len(out)
    if n < JITTER_MIN_TURNS + 2:
        return set()
    k0 = math.cos(math.radians(out[0]["lat"])) * 111320.0
    xy = [(p["lon"] * k0, p["lat"] * 110540.0) for p in out]

    def dist(i: int, j: int) -> float:
        return math.hypot(xy[i][0] - xy[j][0], xy[i][1] - xy[j][1])

    leg = [dist(i, i + 1) for i in range(n - 1)]
    kmh = [leg[i] / max(1, out[i + 1]["timestamp"] - out[i]["timestamp"]) * 3.6 for i in range(n - 1)]
    turns = []
    for i in range(1, n - 1):
        d1, d2 = leg[i - 1], leg[i]
        if d1 < JITTER_LEG_M or d2 < JITTER_LEG_M or kmh[i - 1] < JITTER_LEG_KMH or kmh[i] < JITTER_LEG_KMH:
            continue
        ux, uy = xy[i][0] - xy[i - 1][0], xy[i][1] - xy[i - 1][1]
        vx, vy = xy[i + 1][0] - xy[i][0], xy[i + 1][1] - xy[i][1]
        if (ux * vx + uy * vy) / (d1 * d2) < JITTER_TURN_COS:
            turns.append(i)
    k = 0
    while k < len(turns):
        m = k
        while m + 1 < len(turns) and out[turns[m + 1]]["timestamp"] - out[turns[m]]["timestamp"] <= JITTER_CHAIN_S:
            m += 1
        lo, hi = turns[k] - 1, turns[m] + 1          # fixes lo..hi inclusive
        nturns = m - k + 1
        k = m + 1
        if nturns < JITTER_MIN_TURNS or sum(1 for i in range(lo, hi) if kmh[i] >= JITTER_FAST_KMH) < JITTER_FAST_LEGS:
            continue
        # Home: the spot the episode keeps returning to. A false position can
        # recur as often as the true one, so the track around the episode has
        # a say: the fixes of the five minutes before and after it count too,
        # and so does the place the first fast hop set off from.
        t_lo, t_hi = out[lo]["timestamp"] - 300, out[hi]["timestamp"] + 300
        ctx = [j for j in range(max(0, lo - 30), lo) if out[j]["timestamp"] >= t_lo] + list(range(lo, hi + 1)) + \
              [j for j in range(hi + 1, min(n, hi + 31)) if out[j]["timestamp"] <= t_hi]
        origin = next((i for i in range(max(0, lo - 1), hi) if kmh[i] >= JITTER_FAST_KMH), lo)

        def weight(i: int) -> int:
            return sum(1 for j in ctx if dist(i, j) <= 50.0) + (5 if dist(i, origin) <= 50.0 else 0)

        home = max(range(lo, hi + 1), key=lambda i: (weight(i), -i))
        # The sitting: from the first to the last fix at home, for as long as
        # fixes keep turning up there.
        first = last = home
        j = home - 1
        while j >= 0 and out[first]["timestamp"] - out[j]["timestamp"] <= JITTER_RETURN_S:
            if dist(j, home) <= JITTER_HOME_M:
                first = j
            j -= 1
        j = home + 1
        while j < n and out[j]["timestamp"] - out[last]["timestamp"] <= JITTER_RETURN_S:
            if dist(j, home) <= JITTER_HOME_M:
                last = j
            j += 1
        # Arrived and left like a person, not in a hop. Measured over ten
        # seconds or more: one-second fixes are too noisy to give a speed.
        def pace(i: int, step: int) -> float:
            j = i + step
            while 0 < j < n - 1 and abs(out[j]["timestamp"] - out[i]["timestamp"]) < 10:
                j += step
            if not 0 <= j < n:
                return 0.0
            return dist(i, j) / max(1, abs(out[j]["timestamp"] - out[i]["timestamp"])) * 3.6

        if pace(first, -1) >= JITTER_FAST_KMH or pace(last, 1) >= JITTER_FAST_KMH:
            continue
        away = [i for i in range(first + 1, last) if dist(i, home) > JITTER_HOME_M]
        hops = sum(1 for a, i in enumerate(away) if a == 0 or away[a - 1] != i - 1)
        if hops >= JITTER_MIN_HOPS:
            return set(away)
    return set()


# One fix that jumps sideways off a walk and straight back (seen 90 m out over
# a harbour, both legs at 14 km/h in a 5 km/h walk). Too small for the spike
# test above, which is sized for drives.
SIDE_LEG_M = 60.0          # both legs at least this long
SIDE_EXTRA_M = 100.0       # out and back adds at least this much to the path
SIDE_RATIO = 2.5           # and makes it this many times the direct step
SIDE_KMH = 10.0            # both legs at least this fast
SIDE_FASTER = 2.2          # and this many times the pace of the fixes around


def _side_steps(out: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    n = len(out)
    if n < 8:
        return out, []
    gone: set[int] = set()
    for i in range(1, n - 1):
        if i - 1 in gone:
            continue
        a, b, c = out[i - 1], out[i], out[i + 1]
        d1 = haversine(a["lat"], a["lon"], b["lat"], b["lon"])
        d2 = haversine(b["lat"], b["lon"], c["lat"], c["lon"])
        if d1 < SIDE_LEG_M or d2 < SIDE_LEG_M:
            continue
        d3 = haversine(a["lat"], a["lon"], c["lat"], c["lon"])
        if d1 + d2 - d3 < SIDE_EXTRA_M or d1 + d2 < SIDE_RATIO * d3:
            continue
        v1, v2 = _kmh(a, b), _kmh(b, c)
        if min(v1, v2) < SIDE_KMH:
            continue
        around = sorted(_kmh(out[k], out[k + 1]) for k in (*range(max(0, i - 4), i - 1), *range(i + 1, min(n - 1, i + 4))))
        if len(around) < 4:
            continue
        if min(v1, v2) >= SIDE_FASTER * max(around[len(around) // 2], 2.0):
            gone.add(i)
    if not gone:
        return out, []
    hops = []
    for i in sorted(gone):
        out[i]["_drop"] = "spike"
        hops.append(out[i])
    return [p for i, p in enumerate(out) if i not in gone], hops


# Between tall buildings a phone reports positions 50-150 m off, and says so:
# accuracy 25 m or worse. On a walk such a fix is "reached" at 11-15 km/h and
# the next one is back on the path; kept, it draws the walk out over a
# harbour. A fix the phone itself is unsure of is dropped when getting to it
# or away from it needs a pace the walk around it never has.
UNSURE_ACC_M = 25.0
UNSURE_KMH = 10.0          # to or from the fix
CALM_KMH = 7.5             # the track without it, and the fixes around it


def _unsure_fixes(out: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    hops: list[dict[str, Any]] = []
    out = list(out)
    i = 1
    while i < len(out) - 1:
        a, b, c = out[i - 1], out[i], out[i + 1]
        if (b.get("accuracy") or 0.0) >= UNSURE_ACC_M and c["timestamp"] - a["timestamp"] >= 20 \
                and max(_kmh(a, b), _kmh(b, c)) >= UNSURE_KMH and _kmh(a, c) <= CALM_KMH:
            around = sorted(_kmh(out[k], out[k + 1]) for k in (i - 3, i - 2, i + 1, i + 2) if 0 <= k < len(out) - 1)
            if around and around[len(around) // 2] <= CALM_KMH:
                b["_drop"] = "spike"
                hops.append(b)
                del out[i]
                i = max(1, i - 1)          # its neighbours are judged again without it
                continue
        i += 1
    return out, hops


# Between buildings a phone's position can sit 20-40 m to one side of the street for a
# few fixes while its heading stays true: the heading comes from the Doppler shift of
# the satellites' signals, which a reflection off a wall barely moves, the position
# from their delay, which it does. Seen once in a city street: two fixes at
# 8-9 m accuracy 28 m off the street, in the next street, both heading along the first street
# (349 and 338 degrees); the walk was matched round the block. Nobody gets 20 m to the
# side of the way they are going while heading along it: such a fix is dropped
# ("course"). Only phones that report a heading are judged, only while moving.
SIDEWAYS_MIN_M = 15.0      # off the way the headings lead by at least this
SIDEWAYS_ACC = 2.0         # and by this many times its own accuracy
SIDEWAYS_MIN_S = 12        # the fixes it is reckoned from are at least this far in time
SIDEWAYS_MAX_S = 75        # and at most this
SIDEWAYS_MOVING = 0.6      # m/s of the phone's own speed: below it the heading means nothing
SIDEWAYS_GOOD_ACC = 20.0   # the fixes it is reckoned from are at least this good
SIDEWAYS_MIN_LINE_M = 25.0 # and the headings take it at least this far between them
SIDEWAYS_CLOSE_M = 15.0    # and join them, sideways, within this
# On a bike the reckoning runs 60-500 m between the fixes it starts from and a 15-20 m
# miss is its own error, not the fix's: checked against Garmin's track of every ride since
# On one ride, every fix it took out on a ride was within 3-7 m of the watch. Walking pace only.
SIDEWAYS_MAX_MPS = 2.5
# A heading is where the phone pointed at that second. Every 30 s (GPSLogger) three of them
# miss the zigzag over a crossing (seen at a city crossing): only reckoned over fixes this close.
SIDEWAYS_MAX_STEP_S = 22


def _heading(p: dict[str, Any]) -> float | None:
    c, v = p.get("course"), p.get("velocity")
    if c is None or v is None or v < SIDEWAYS_MOVING:
        return None
    return float(c) % 360.0


def _angle(a: float, b: float) -> float:
    d = abs(a - b) % 360.0
    return min(d, 360.0 - d)


def _en(a: dict[str, Any], b: dict[str, Any]) -> tuple[float, float]:
    """b - a in metres east, north."""
    k = 111320.0 * math.cos(math.radians(a["lat"]))
    return (b["lon"] - a["lon"]) * k, (b["lat"] - a["lat"]) * 110540.0


def _reckon(seq: list[dict[str, Any]]) -> tuple[float, float] | None:
    """Where the phone's own speeds and headings take it from seq[0] to seq[-1] (metres east,
    north), or None when one of them gives no heading. Each step goes at the mean of its two
    speeds, along the mean of its two headings."""
    e = n = 0.0
    for p, q in zip(seq, seq[1:]):
        hp, hq = _heading(p), _heading(q)
        if hp is None or hq is None:
            return None
        x = math.sin(math.radians(hp)) + math.sin(math.radians(hq))
        y = math.cos(math.radians(hp)) + math.cos(math.radians(hq))
        if math.hypot(x, y) < 1e-6:
            return None                     # turned right round between two fixes
        d = (p["velocity"] + q["velocity"]) / 2.0 * (q["timestamp"] - p["timestamp"])
        e += d * x / math.hypot(x, y)
        n += d * y / math.hypot(x, y)
    return e, n


def _sideways(out: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Each fix is judged against the way the phone's own headings and speeds lead from a
    good fix 12-75 s before it to one 12-75 s after it (dead reckoning, round every bend
    the phone itself went round), with what the reckoning misses at the far end spread
    over the time between (speeds are the shakier half). When that path joins the two
    good fixes without a sideways jump of its own, and the fix sits 18 m and twice its
    accuracy off it sideways, the position was reflected: the walk was not there."""
    n = len(out)
    if n < 3 or not any(p.get("course") is not None for p in out):
        return out, []

    def good(p: dict[str, Any]) -> bool:
        return (p.get("accuracy") or 99.0) <= SIDEWAYS_GOOD_ACC and _heading(p) is not None

    gone: set[int] = set()
    for i in range(1, n - 1):
        b = out[i]
        hb = _heading(b)
        if hb is None:
            continue
        t = b["timestamp"]
        k0 = next((k for k in range(i - 1, -1, -1) if t - out[k]["timestamp"] >= SIDEWAYS_MIN_S
                   and k not in gone and good(out[k])), None)
        k1 = next((k for k in range(i + 1, n) if out[k]["timestamp"] - t >= SIDEWAYS_MIN_S
                   and good(out[k])), None)
        if k0 is None or k1 is None:
            continue
        a, c = out[k0], out[k1]
        if t - a["timestamp"] > SIDEWAYS_MAX_S or c["timestamp"] - t > SIDEWAYS_MAX_S:
            continue
        if any((p.get("velocity") or 0.0) > SIDEWAYS_MAX_MPS for p in out[k0:k1 + 1]) or \
                any(q["timestamp"] - p["timestamp"] > SIDEWAYS_MAX_STEP_S for p, q in zip(out[k0:k1], out[k0 + 1:k1 + 1])):
            continue
        whole = _reckon(out[k0:k1 + 1])          # headings of every fix count, positions only a's and c's
        upto = _reckon(out[k0:i + 1])
        if whole is None or upto is None or math.hypot(*whole) < SIDEWAYS_MIN_LINE_M:
            continue
        oe, on = _en(a, c)
        miss_e, miss_n = oe - whole[0], on - whole[1]
        # The two good fixes must agree with the headings between them: a sideways miss at
        # the far end means one of them is off, and nothing can be said about the middle.
        ue, un = whole[0] / math.hypot(*whole), whole[1] / math.hypot(*whole)
        if abs(miss_e * un - miss_n * ue) > SIDEWAYS_CLOSE_M:
            continue
        f = (t - a["timestamp"]) / (c["timestamp"] - a["timestamp"])
        be, bn = _en(a, b)
        re, rn = be - (upto[0] + f * miss_e), bn - (upto[1] + f * miss_n)
        side = (math.cos(math.radians(hb)), -math.sin(math.radians(hb)))    # unit east, north to its right
        if abs(re * side[0] + rn * side[1]) >= max(SIDEWAYS_MIN_M, SIDEWAYS_ACC * (b.get("accuracy") or 99.0)):
            gone.add(i)
    if not gone:
        return out, []
    hops = []
    for i in sorted(gone):
        out[i]["_drop"] = "course"
        hops.append(out[i])
    return [p for i, p in enumerate(out) if i not in gone], hops


# A trip ends where you stop: in a shop, at a desk. Indoors the last fixes (and the
# first ones of the trip out again) scatter over a hundred metres and draw a star
# over the building. Where a trip's end is such a tangle, it is the way in and one
# position: the fix it entered by and the one nearest the middle of the rest.
SETTLE_RADIUS_M = 90.0
SETTLE_MIN_FIXES = 4
SETTLE_DOOR_M = 60.0
SETTLE_PATH_M = 120.0      # the tangle is at least this long
SETTLE_RATIO = 3.0         # and this many times as long as it gets anywhere


def _settle(out: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    dropped: list[dict[str, Any]] = []
    for rev in (False, True):
        seq = out[::-1] if rev else out          # seq runs towards the end being looked at
        n = len(seq)
        if n < SETTLE_MIN_FIXES + 2:
            continue
        lat, lon, k = seq[-1]["lat"], seq[-1]["lon"], 1
        j = n - 1
        while j > 0 and _m(seq[j - 1], {"lat": lat, "lon": lon}) <= SETTLE_RADIUS_M:
            j -= 1
            lat, lon, k = (lat * k + seq[j]["lat"]) / (k + 1), (lon * k + seq[j]["lon"]) / (k + 1), k + 1
        run = seq[j:]
        if len(run) < SETTLE_MIN_FIXES or j == 0:
            continue
        path = sum(_m(a, b) for a, b in zip(run, run[1:]))
        door = next((k for k, p in enumerate(run) if ground.indoors(p["lat"], p["lon"])), None) \
            if len(run) >= 3 and ground.available() else None
        # Still on the move: fixes the phone is sure of, going at a walk or more, a step at
        # a time in the way it heads. Nothing up to the last of them is a tangle or "inside"
        # (a walk to a quay lost its last 90 s, 25 fixes at 2-5 m, 1.2 m/s,
        # because one fix at the start of them was under a roof).
        last = _last_moving(run, rev)
        if door is not None and len(run) - door >= 3 and max(_m(run[door], p) for p in run[door + 1:]) <= SETTLE_DOOR_M:
            # The basemap says this end is inside a building, and from the first fix under
            # its roof nothing gets further than a room or two away: the trip has arrived
            # (or not yet left). A walk past shop fronts drifts under roofs too, but goes on.
            gone = run[max(door, last) + 1:]
        elif path < SETTLE_PATH_M or path < SETTLE_RATIO * _m(run[0], run[-1]):
            continue
        else:
            centre = min(run[1:], key=lambda p: _m(p, {"lat": lat, "lon": lon}))
            gone = [p for p in run[max(1, last + 1):] if p is not centre]
        if not gone:
            continue
        for p in gone:
            p["_drop"] = "jitter"
        dropped.extend(gone)
        ids = {id(p) for p in gone}
        out = [p for p in out if id(p) not in ids]
    return out, dropped


MOVING_MPS = 0.8           # the phone's own speed
MOVING_ACC_M = 15.0        # from a fix at least this good
MOVING_RUN = 3             # this many such fixes in a row,
MOVING_STEP_M = 3.0        # each this far on from the one before,
MOVING_HEAD_DEG = 60.0     # in the way the phone heads (when it says)
MOVING_STEP_MPS = 0.5      # or, with no speed to go by, a step at this pace in the way it heads


def _last_moving(run: list[dict[str, Any]], rev: bool = False) -> int:
    """Index of the last fix in `run` that ends a steady walk (MOVING_RUN fixes in a row
    the phone is sure of, moving and making way), or -1. The rest of the run is what
    a stop may set aside. rev: the run goes back in time (the start of a trip)."""
    from .geo import bearing

    def ok(k: int) -> bool:
        p = run[k]
        v = p.get("velocity")
        if (p.get("accuracy") or 99.0) > MOVING_ACC_M:
            return False
        fast = v is not None and v >= MOVING_MPS
        if k == 0:
            return fast
        q = run[k - 1]
        step = _m(q, p)
        if step < MOVING_STEP_M:
            return False
        h = _heading(p)
        way = bearing(p["lat"], p["lon"], q["lat"], q["lon"]) if rev else bearing(q["lat"], q["lon"], p["lat"], p["lon"])
        if fast:
            return h is None or _angle(h, way) <= MOVING_HEAD_DEG
        # The phone's speed can sit low or at 0 on a real walk (0.2-0.9 m/s at a walk) while its heading
        # is steady: a fix whose own heading agrees with the step it made, at walking pace, is walking too. Indoor
        # scatter jumps about but has no heading (or one that disagrees with its jumps).
        dt = abs(p["timestamp"] - q["timestamp"]) or 1.0
        c = p.get("course")                  # raw: _heading ignores it below SIDEWAYS_MOVING, which is this case
        return c is not None and step / dt >= MOVING_STEP_MPS and _angle(float(c) % 360.0, way) <= MOVING_HEAD_DEG

    streak, last = 0, -1
    for k in range(len(run)):
        streak = streak + 1 if ok(k) else 0
        if streak >= MOVING_RUN:
            last = k
    return last


AFLOAT_M = 250.0       # fixes on water that get this far are a boat, not an error


SHORE_M = 30.0         # a fix on water this close to dry ground was on the bank: it is moved there, not dropped
SHORE_STEP_M = 3.0
SHORE_BEARINGS = 16


def _shore(p: dict[str, Any], before: dict[str, Any] | None, after: dict[str, Any] | None) -> tuple[float, float] | None:
    """The nearest dry ground within SHORE_M of a fix on water, on the side the walk is on: of the dry points on the
    first two rings that have any, the one that keeps the way from the fix before to the fix after shortest."""
    found: list[tuple[float, float, float]] = []
    r, rings = SHORE_STEP_M, 0
    cos = math.cos(math.radians(p["lat"]))
    while r <= SHORE_M and rings < 2:
        ring = []
        for k in range(SHORE_BEARINGS):
            a = 2 * math.pi * k / SHORE_BEARINGS
            lat = p["lat"] + r * math.cos(a) / 111320.0
            lon = p["lon"] + r * math.sin(a) / (111320.0 * cos)
            if not ground.wet(lat, lon):
                ring.append((lat, lon, r))
        if ring or found:
            found += ring
            rings += 1
        r += SHORE_STEP_M
    if not found:
        return None

    def cost(c: tuple[float, float, float]) -> float:
        x = c[2]
        for q in (before, after):
            if q is not None:
                x += haversine(c[0], c[1], q["lat"], q["lon"])
        return x
    best = min(found, key=cost)
    return best[0], best[1]


def _afloat(out: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Fixes the basemap puts on water (and not on a bridge), unless a run of them travels (a ferry crossing is a
    journey): one within SHORE_M of dry ground is moved onto it, on the walk's side (a quayside walk drawn a few metres
    out in the harbour); one further out is an error and is dropped. Dropping them all cut the start off walks from a
    quay: the first 5 fixes along it went and the line began 300 m on."""
    if not ground.available():
        return out, []
    wet = [ground.wet(p["lat"], p["lon"]) for p in out]
    gone: list[dict[str, Any]] = []
    i, n = 0, len(out)
    while i < n:
        if not wet[i]:
            i += 1
            continue
        j = i
        while j + 1 < n and wet[j + 1]:
            j += 1
        if _m(out[i], out[j]) < AFLOAT_M:
            before = out[i - 1] if i > 0 else None
            after = out[j + 1] if j + 1 < n else None
            for p in out[i:j + 1]:
                at = _shore(p, before, after)
                if at is None:
                    gone.append(p)
                else:
                    p["_shore"] = (p["lat"], p["lon"])
                    p["lat"], p["lon"] = at
        i = j + 1
    for p in gone:
        p["_drop"] = "water"
    ids = {id(p) for p in gone}
    return [p for p in out if id(p) not in ids], gone


def _m(a: dict[str, Any], b: dict[str, Any]) -> float:
    return haversine(a["lat"], a["lon"], b["lat"], b["lon"])
