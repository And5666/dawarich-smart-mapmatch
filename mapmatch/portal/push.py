"""Write matched trips into Dawarich, in place, and put originals back.

Dawarich draws its tracks from the points it holds, per device, and only drops
a track once fewer than two of its points remain. So a trip cannot be swapped
on its own: the stray fixes either side of it share a track with it, and
removing the trip leaves that track as a straight line between them. Every
change therefore works on a *span*: the trip windows involved, widened to
cover each Dawarich track that touches them (and any trip those tracks reach).
Inside a span everything is deleted and written again as it should be:

- a trip that is pushed gets its matched stream, on the device its GPS came
  from, each point marked as ours (Wi-Fi name "mapmatch");
- everything else gets its original fixes back from the archive, on their own
  device.

Safety rules:
- Before anything is deleted, every Dawarich point in the span (anomalies
  included) is archived; if any original cannot be confirmed in the archive
  the span is left untouched.
- The archive is never modified beyond adding points.
- A trip kept as recorded is never pushed (nothing in it changed; rewriting it would swap Dawarich's own
  points for copies). A trip whose line implies a speed nobody could travel is not pushed either.
- Every point the portal writes carries the Wi-Fi name (ssid) "mapmatch". That is the contract other tools
  rely on to tell the portal's points from recorded ones (e.g. a job that removes phone points inside a
  watch ride must not touch them, and one that looks for the portal's points finds them by it). Do not change it.
  Points also carry altitude, speed and battery: from the recorded fix for a kept point, interpolated or
  derived for a matched one.
- PUSH_DRY_RUN computes and records the plan without changing Dawarich.
- PUSH_TRIPS_ONLY rewrites the pushed trips and nothing else: stops are not
  tidied, no links are drawn, and every point outside a trip being pushed or
  undone is left as it is.
- A recorded fix is replaced only where the matched line says where you were at
  that moment (`uncovered`): inside a pushed trip, the fixes of a stop (one dot
  in the line), of a hole left unconnected and after the line ends are written
  back as recorded. The guard refuses a span that would leave recorded time
  with nothing written near it.
"""
from __future__ import annotations

import json
import time
from collections import Counter
from typing import Any, Callable

from ..engine.io import normalize
from . import archive, guard, trips
from .dawarich import Client
from .db import Database, now


def client_for(db: Database, cfg: Any, uid: int, transport: Any = None) -> Client:
    s = trips.settings(db, uid)
    return Client(s.get("dawarich_url") or cfg.dawarich_url, s.get("api_key") or "",
                  cfg.dawarich_host_header, transport=transport)


def _record(db: Database, uid: int, trip_id: int, kind: str, version: int | None, deleted: int,
            posted: int, dry: bool, detail: dict[str, Any]) -> None:
    with db.tx() as c:
        c.execute("INSERT INTO pushes(user_id, trip_id, kind, version, deleted, posted, dry_run, detail, created_at)"
                  " VALUES (?,?,?,?,?,?,?,?,?)",
                  (uid, trip_id, kind, version, deleted, posted, 1 if dry else 0, json.dumps(detail), now()))


def _merge(ivs: list[tuple[int, int]]) -> list[tuple[int, int]]:
    out: list[list[int]] = []
    for a, b in sorted(ivs):
        if out and a <= out[-1][1]:
            out[-1][1] = max(out[-1][1], b)
        else:
            out.append([a, b])
    return [(a, b) for a, b in out]


def spans(seeds: list[tuple[int, int]], reach: list[tuple[int, int]]) -> list[tuple[int, int]]:
    """Grow each seed window over every `reach` interval that overlaps it, until
    nothing more overlaps; return the merged result."""
    cur = _merge(seeds)
    reach = sorted(reach)
    while True:
        grown = []
        for a, b in cur:
            for c, d in reach:
                if c > b:
                    break
                if d >= a:
                    a, b = min(a, c), max(b, d)
            grown.append((a, b))
        grown = _merge(grown)
        if grown == cur:
            return cur
        cur = grown


def _tracker(fixes: list[dict[str, Any]]) -> str:
    """The device most of these fixes came from ('' for none)."""
    c = Counter(str(p.get("tracker_id") or "") for p in fixes)
    return c.most_common(1)[0][0] if c else ""


DEVICE_BLOCK_FIXES = 3      # a device needs this many fixes of its own under a stretch to have its own line there


def own_device(pts: list[dict[str, Any]], fixes: list[dict[str, Any]], stay: Any = ()) -> None:
    """Each written point takes the device of the recorded fixes it stands for.

    Dawarich draws one line per device. A trip can hold fixes from several (every imported GPX file is
    its own), and the kept fixes stay on theirs: matched points all put on the trip's commonest device
    made a second line of their own, joining the few matched points of the other stretches straight
    across the trip (engine 2.12.5: most pushed trips; the "random lines" on the map).

    Point by point (the fix nearest in time) was not enough (2.12.9): a fix with no device fell back to
    the commonest device, so a phone walk between two bike-computer rides went on the GPX line and was
    drawn straight across beside the phone's own; and where two loggers wrote a fix a
    minute side by side, the points alternated between them and each line jumped 1-3 km.
    So each stretch of written points between two fixes that stay as recorded (`stay`: their times) is
    one line: it is split only where another device has DEVICE_BLOCK_FIXES or more fixes of its own,
    and every thinner block goes with its neighbour. No device is a device like any other."""
    from bisect import bisect_left, bisect_right
    own = sorted((int(f["timestamp"]), str(f.get("tracker_id") or "")) for f in fixes)
    if not own or not pts:
        return
    ts = [t for t, _ in own]

    def nearest(t: int) -> str:
        k = bisect_left(ts, t)
        j = min((x for x in (k - 1, k) if 0 <= x < len(own)), key=lambda x: abs(ts[x] - t))
        return own[j][1]

    def backed(dev: str, t0: int, t1: int) -> int:
        return sum(1 for t, d in own[bisect_left(ts, t0):bisect_right(ts, t1)] if d == dev)

    brk = sorted(int(t) for t in stay)
    order = sorted(pts, key=lambda p: int(p["timestamp"]))
    runs: list[list[dict[str, Any]]] = []
    for p in order:
        t = int(p["timestamp"])
        if runs and bisect_left(brk, t) == bisect_right(brk, int(runs[-1][-1]["timestamp"])):
            runs[-1].append(p)
        else:
            runs.append([p])
    for run in runs:
        blocks: list[list[Any]] = []          # [device, points]
        for p in run:
            d = nearest(int(p["timestamp"]))
            if blocks and blocks[-1][0] == d:
                blocks[-1][1].append(p)
            else:
                blocks.append([d, [p]])
        while len(blocks) > 1:
            weak = [k for k, (d, b) in enumerate(blocks)
                    if backed(d, int(b[0]["timestamp"]), int(b[-1]["timestamp"])) < DEVICE_BLOCK_FIXES]
            if not weak:
                break
            k = min(weak, key=lambda k: len(blocks[k][1]))
            n = [x for x in (k - 1, k + 1) if 0 <= x < len(blocks)]
            m = max(n, key=lambda x: len(blocks[x][1]))
            lo, hi = sorted((k, m))
            blocks[lo:hi + 1] = [[blocks[m][0], blocks[lo][1] + blocks[hi][1]]]
            # neighbours of one device join up
            q = 0
            while q + 1 < len(blocks):
                if blocks[q][0] == blocks[q + 1][0]:
                    blocks[q:q + 2] = [[blocks[q][0], blocks[q][1] + blocks[q + 1][1]]]
                else:
                    q += 1
        for d, b in blocks:
            for p in b:
                p["tracker"] = d

STOP_REACH_S = 6 * 3600     # how far a stop at either end of the history reaches
STOP_JOIN_M = 150.0         # fixes this close to a stop's centre belong to it
STOP_EVERY_S = 1800         # one point per half hour while stopped
STOP_QUIET_S = guard.QUIET_S   # nothing recorded for longer than this: no stop points across it
BAD_FIX_M = 100.0           # a lone fix worse than this is noise, not a place


def _runs(loose: list[dict[str, Any]], rows: list[dict[str, Any]]) -> list[list[dict[str, Any]]]:
    """Fixes outside every trip, split wherever a trip lies between them."""
    wins = sorted((t["start_ts"], t["end_ts"]) for t in rows)
    out: list[list[dict[str, Any]]] = []
    for p in loose:
        ts = p["timestamp"]
        if any(a <= ts <= b for a, b in wins):
            continue
        if out and not any(out[-1][-1]["timestamp"] < a and b < ts for a, b in wins):
            out[-1].append(p)
        else:
            out.append([p])
    return out


def tidy_stops(run: list[dict[str, Any]]) -> list[list[dict[str, Any]]]:
    """The fixes recorded while stopped, as clean points, one list per place:
    each place you were becomes its centre, at arrival and departure and every
    half hour between. A lone fix too inaccurate to be a place is dropped (the
    archive keeps it).

    Points are only made while fixes say you were there: across more than
    STOP_QUIET_S with nothing recorded (the phone off for weeks) the place is
    left at the last fix and picked up again at the next, so a day with no
    data never gets points."""
    from ..engine.geo import haversine
    from ..engine.stays import centroid
    clusters: list[list[dict[str, Any]]] = []
    for p in run:
        if clusters and p["timestamp"] - clusters[-1][-1]["timestamp"] <= STOP_QUIET_S:
            good = [q for q in clusters[-1] if (q.get("accuracy") or 20.0) <= BAD_FIX_M] or clusters[-1]
            lat, lon = centroid(good)
            if haversine(lat, lon, p["lat"], p["lon"]) <= max(STOP_JOIN_M, 1.5 * (p.get("accuracy") or 20.0)):
                clusters[-1].append(p)
                continue
        clusters.append([p])
    out: list[list[dict[str, Any]]] = []
    last = -1
    for c in clusters:
        good = [q for q in c if (q.get("accuracy") or 20.0) <= BAD_FIX_M]
        if not good:
            continue
        lat, lon = centroid(good)
        dev = _tracker(c)
        t0, t1 = c[0]["timestamp"], c[-1]["timestamp"]
        stamps = [t for t in sorted({t0, t1, *range(t0 + STOP_EVERY_S, t1, STOP_EVERY_S)}) if t > last]
        if not stamps:
            continue
        last = stamps[-1]
        out.append([{"lat": lat, "lon": lon, "timestamp": ts, "accuracy": 10.0, "tracker": dev, "ours": True,
                     "mode": "stay", "src": "stop"} for ts in stamps])
    return out


LINK_MIN_M = 25.0
# A link is the short step from where you stopped to where a trip begins. A hop
# longer than this, or with nothing recorded for longer, is a journey nobody
# logged: guessing a route for it would put a made-up line in Dawarich that the
# portal never shows, so it is left as a gap.
LINK_MAX_M = guard.LINK_M
LINK_MAX_S = guard.LINK_S
DENSE_M = 150.0   # longest step between pushed points along a matched line


def densify(pts: list[dict[str, Any]], max_m: float = DENSE_M) -> list[dict[str, Any]]:
    """Extra points on the long straight stretches of a matched line, so no
    two consecutive points are more than max_m apart. Dawarich can then be
    told to break its lines at gaps longer than a few hundred metres without
    breaking a matched road. Straight jumps the matcher couldn't route, and
    recorded GPS kept as is, are left alone."""
    from ..engine.geo import haversine
    out: list[dict[str, Any]] = []
    for a, b in zip(pts, pts[1:]):
        out.append(a)
        if a.get("kind") in ("straight", "raw") or b.get("kind") in ("straight", "raw"):
            continue
        d = haversine(a["lat"], a["lon"], b["lat"], b["lon"])
        dt = int(b["timestamp"]) - int(a["timestamp"])
        n = min(int(d // max_m), dt - 1)
        # A point on the way to or from a link is part of the link, not of the matched line.
        between = {"src": "link"} if "link" in (a.get("src"), b.get("src")) else {}
        for k in range(1, n + 1):
            f = k / (n + 1)
            out.append({**a, "lat": a["lat"] + (b["lat"] - a["lat"]) * f, "lon": a["lon"] + (b["lon"] - a["lon"]) * f,
                        "timestamp": int(a["timestamp"]) + int(round(dt * f)), **between})
    if pts:
        out.append(pts[-1])
    # whole seconds, strictly increasing
    clean: list[dict[str, Any]] = []
    for p in out:
        if not clean or int(p["timestamp"]) > int(clean[-1]["timestamp"]):
            clean.append(p)
    return clean


def link(a: dict[str, Any], b: dict[str, Any], mode: str | None = None) -> list[dict[str, Any]]:
    """Points along the road from a to b, strictly between their times, so
    Dawarich doesn't draw a straight line from a stop to where a trip begins.
    Empty when no believable route exists (the straight line then stays)."""
    from ..engine.assemble import timed
    from ..engine.geo import haversine
    dt = int(b["timestamp"]) - int(a["timestamp"])
    d = haversine(a["lat"], a["lon"], b["lat"], b["lon"])
    if dt < 2 or d < LINK_MIN_M or d > LINK_MAX_M or dt > LINK_MAX_S:
        return []
    if mode not in ("walk", "cycle", "drive"):
        v = d / dt * 3.6
        mode = "drive" if v > 25 else "cycle" if v > 9 else "walk"
    from ..engine import valhalla
    from ..engine.fill import PROFILE, VMAX_KMH
    try:
        r = valhalla.route([a, b], PROFILE[mode])
    except Exception:  # noqa: BLE001 - a missing link is only cosmetic
        return []
    shape = (r or {}).get("shape") or []
    if len(shape) < 2:
        return []
    length = sum(haversine(*p, *q) for p, q in zip(shape, shape[1:]))
    # The ends are a stop and a trip, not GPS to follow, so the only checks
    # are that the route reaches them, isn't a long detour, and fits the time.
    if haversine(a["lat"], a["lon"], *shape[0]) > 150 or haversine(b["lat"], b["lon"], *shape[-1]) > 150 \
            or length > 2.5 * d + 300 or length / dt * 3.6 > VMAX_KMH[mode] * 1.3 + 10:
        return []
    coords = [(a["lat"], a["lon"]), *shape, (b["lat"], b["lon"])]
    out, last = [], int(a["timestamp"])
    for lat, lon, ts, _ in timed(coords, a["timestamp"], b["timestamp"])[1:-1]:
        t = int(round(ts))
        if last < t < int(b["timestamp"]):
            out.append({"lat": lat, "lon": lon, "timestamp": t, "accuracy": 10.0, "tracker": a.get("tracker"),
                        "ours": True, "mode": mode, "src": "link"})
            last = t
    ends = [{"lat": x["lat"], "lon": x["lon"], "timestamp": int(x["timestamp"]), "kind": "filled", "accuracy": 10.0,
             "tracker": a.get("tracker"), "ours": True, "mode": mode, "src": "link"} for x in (a, b)]
    return [p for p in densify([ends[0], *out, ends[1]]) if p is not ends[0] and p is not ends[1]]


def _bridge_stops(pts: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Route the step into and out of each stop inside a trip. A stop is one
    point at its centre; the portal draws it as a dot, but Dawarich would join
    it to the next part of the trip with a straight line."""
    from ..engine.geo import haversine
    out: list[dict[str, Any]] = []
    for a, b in zip(pts, pts[1:]):
        out.append(a)
        if "stay" in (a.get("mode"), b.get("mode")) and a.get("mode") != b.get("mode") \
                and haversine(a["lat"], a["lon"], b["lat"], b["lon"]) > 4 * LINK_MIN_M:
            moving = b if a.get("mode") == "stay" else a
            m = moving.get("mode")
            out += link(a, b, "walk" if m == "train" else m)
    if pts:
        out.append(pts[-1])
    return out


# The speed a pushed line may imply between two consecutive points, by the mode of the part (km/h). Above this
# the line is impossible for how it was travelled: the trip is not pushed, it is flagged (sweep rule `fast`).
IMPOSSIBLE_KMH = {"walk": 25.0, "cycle": 80.0, "drive": 250.0, "train": 312.0}
IMPOSSIBLE_MIN_M = 50.0     # shorter stretches are not judged
IMPOSSIBLE_WINDOW_S = 10
CARRY_S = 5                 # a kept point takes altitude, speed and battery from a recorded fix this close in time
ALT_SPAN_S = 1800           # altitude is interpolated between recorded fixes at most this far apart
BATTERY_S = 600


def speed_problems(pts: list[dict[str, Any]]) -> list[str]:
    """Stretches of a point stream that no one could have travelled in their mode.

    Speed is measured over at least IMPOSSIBLE_WINDOW_S (whole-second stamps on points a second apart
    say 300 km/h for a car at 100), and over a step of any length when the points are further apart in time."""
    from ..engine.geo import haversine
    out = []
    i = 0
    while i < len(pts) - 1:
        j = i + 1
        while j < len(pts) - 1 and int(pts[j]["timestamp"]) - int(pts[i]["timestamp"]) < IMPOSSIBLE_WINDOW_S:
            j += 1
        a, b = pts[i], pts[j]
        mid = pts[i + 1:j + 1]
        if any(p.get("mode") == "stay" for p in (a, *mid)):
            i = j
            continue
        m = b.get("mode") or a.get("mode")
        lim = IMPOSSIBLE_KMH.get(m or "")
        d = haversine(a["lat"], a["lon"], b["lat"], b["lon"])
        # Recorded GPS is what the clock really said (a walk-labelled stretch at 38 km/h is a wrong mode, a sweep
        # finding): only what the matcher made up (routes, fills, joins) is judged here. A straight piece is two
        # of the recorded fixes left unjoined (a GPS jump, a hole): its ends are recorded, already in Dawarich as they
        # are, and the push adds nothing between them (engine 2.12.4: trips refused over such jumps).
        if all(p.get("kind") in ("recorded", "raw") or (p.get("kind") == "straight" and not p.get("inserted"))
               for p in (a, *mid)):
            i = j
            continue
        if lim and d >= IMPOSSIBLE_MIN_M:
            v = d / max(1, int(b["timestamp"]) - int(a["timestamp"])) * 3.6
            if v > lim:
                out.append(f"{v:.0f} km/h as {m} at {a['lat']:.4f},{a['lon']:.4f}")
        i = j
    return out


def carry(pts: list[dict[str, Any]], fixes: list[dict[str, Any]]) -> None:
    """Give the matched points what a recorded fix would have had: altitude, speed (m/s), battery.

    A point that is a kept fix takes them from the recorded fix of that moment. Any other point gets
    altitude interpolated in time between the recorded fixes either side (a route has no height of its
    own), the speed of the step that reaches it, and the battery of the nearest fix. Nothing is invented
    where nothing was recorded within reach."""
    from bisect import bisect_left
    from ..engine.geo import haversine
    if not pts:
        return
    ts = [int(f["timestamp"]) for f in fixes]
    alt = [(t, f["altitude"]) for t, f in zip(ts, fixes) if f.get("altitude") is not None]
    alt_t = [t for t, _ in alt]
    bat = [(t, f["battery"]) for t, f in zip(ts, fixes) if f.get("battery") is not None]
    bat_t = [t for t, _ in bat]
    prev = None
    for p in pts:
        t = int(p["timestamp"])
        k = bisect_left(ts, t)
        near = [fixes[j] for j in (k - 1, k) if 0 <= j < len(fixes) and abs(ts[j] - t) <= CARRY_S]
        near.sort(key=lambda f: abs(int(f["timestamp"]) - t))
        kept = p.get("kind") in ("recorded", "raw") and not p.get("inserted")
        src = near[0] if kept and near else None
        if p.get("altitude") is None:
            if src is not None and src.get("altitude") is not None:
                p["altitude"] = src["altitude"]
            elif alt:
                j = bisect_left(alt_t, t)
                lo, hi = alt[j - 1] if j > 0 else None, alt[j] if j < len(alt) else None
                if lo and hi and hi[0] - lo[0] <= ALT_SPAN_S:
                    f = 0.0 if hi[0] == lo[0] else (t - lo[0]) / (hi[0] - lo[0])
                    p["altitude"] = round(lo[1] + (hi[1] - lo[1]) * f, 1)
                else:
                    c = min((x for x in (lo, hi) if x), key=lambda x: abs(x[0] - t), default=None)
                    if c and abs(c[0] - t) <= 120:
                        p["altitude"] = c[1]
        if p.get("velocity") is None:
            if src is not None and src.get("velocity") is not None:
                p["velocity"] = src["velocity"]
            elif prev is not None and t > int(prev["timestamp"]):
                p["velocity"] = round(haversine(prev["lat"], prev["lon"], p["lat"], p["lon"]) / (t - int(prev["timestamp"])), 2)
        if p.get("battery") is None and bat:
            j = bisect_left(bat_t, t)
            c = min((bat[x] for x in (j - 1, j) if 0 <= x < len(bat)), key=lambda x: abs(x[0] - t), default=None)
            if c and abs(c[0] - t) <= BATTERY_S:
                p["battery"] = c[1]
        prev = p
    if len(pts) > 1 and pts[0].get("velocity") is None and pts[1].get("velocity") is not None:
        pts[0]["velocity"] = pts[1]["velocity"]


def _moving_runs(pts: list[dict[str, Any]]) -> list[list[dict[str, Any]]]:
    """The stream without its stops, cut where each stop was."""
    out: list[list[dict[str, Any]]] = [[]]
    for p in pts:
        if p.get("mode") == "stay":
            if out[-1]:
                out.append([])
            continue
        out[-1].append(p)
    return [r for r in out if r]


# A recorded fix is replaced only where the matched line says where you were at that moment.
COVER_NEAR_S = 30           # a fix this close in time to a moving point of the line may be replaced by it
COVER_STEP_S = 120          # a step of the line covers the time between its ends if it is this short,
COVER_MOVING_MS = 0.5       # or moving at least this fast (m/s): a stop between them is not covered
COVER_STEP_M = 300.0        # and no longer than this unless its ends are this close in time:
COVER_LONG_S = 180          # a longer jump is a hole the line does not cross
COVER_OFF_M = 60.0          # and only if the line passes this close to it (plus its accuracy)
COARSE_FIXES = 3            # a step of the line with this many recorded fixes inside it
COARSE_S = 20               # over this long is coarser than the recording: those fixes stay
COARSE_EDGE_S = 5           # (a fix this close in time to the step's ends is at its end)


def uncovered(stream: list[dict[str, Any]], fixes: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The recorded fixes the matched stream does not stand in for.

    A fix is covered when the line says where you were at that moment and passes near it: a moving point
    of the line within COVER_NEAR_S, or a step between two moving points that spans it and is a journey
    (short in time, or moving, and not a long jump), within COVER_OFF_M of it. A stop (one dot in the
    stream), a hole the matcher left unconnected and the fixes after the line ends are not covered:
    deleting those fixes would leave Dawarich with nothing, or a straight line, where you were. Fixes the
    line passes far from at their moment are covered (2.12.5): the portal draws the line there."""
    from bisect import bisect_left, bisect_right
    from ..engine.geo import dist_point_segment, haversine
    moving = sorted((p for p in stream if p.get("mode") != "stay"), key=lambda p: int(p["timestamp"]))
    ts = [int(p["timestamp"]) for p in moving]
    steps: list[tuple[int, int, int]] = []          # (t0, t1, index of the step's first point)
    for i, (a, b) in enumerate(zip(moving, moving[1:])):
        dt = int(b["timestamp"]) - int(a["timestamp"])
        if dt <= 0:
            continue
        d = haversine(a["lat"], a["lon"], b["lat"], b["lon"])
        if (dt <= COVER_STEP_S or d / dt >= COVER_MOVING_MS) and (d <= COVER_STEP_M or dt <= COVER_LONG_S):
            steps.append((int(a["timestamp"]), int(b["timestamp"]), i))
    starts = [s for s, _, _ in steps]

    def near_line(f: dict[str, Any], t: int) -> bool | None:
        """True/False: covered in time, and whether the line passes near; None: not covered in time."""
        lim = COVER_OFF_M + float(f.get("accuracy") or 0.0)
        best, timed = float("inf"), False
        k = bisect_left(ts, t)
        for j in (k - 1, k):
            if 0 <= j < len(ts) and abs(ts[j] - t) <= COVER_NEAR_S:
                timed = True
                best = min(best, haversine(f["lat"], f["lon"], moving[j]["lat"], moving[j]["lon"]))
        j = bisect_right(starts, t) - 1
        for jj in (j - 1, j, j + 1):
            if 0 <= jj < len(steps) and steps[jj][0] - COVER_NEAR_S <= t <= steps[jj][1] + COVER_NEAR_S:
                if steps[jj][0] <= t <= steps[jj][1]:
                    timed = True
                a, b = moving[steps[jj][2]], moving[steps[jj][2] + 1]
                best = min(best, dist_point_segment(f["lat"], f["lon"], a["lat"], a["lon"], b["lat"], b["lon"]))
        if not timed:
            return None
        return best <= lim

    fixes = sorted(fixes, key=lambda f: int(f["timestamp"]))
    state = [near_line(f, int(f["timestamp"])) for f in fixes]
    # The line replaces fixes only at its own resolution: a step of it that would swallow a run of
    # recorded fixes (a detailed recording joined by one straight step) leaves them as recorded.
    fts = [int(f["timestamp"]) for f in fixes]
    coarse: set[int] = set()
    for a, b in zip(moving, moving[1:]):
        t0, t1 = int(a["timestamp"]), int(b["timestamp"])
        lo, hi = bisect_right(fts, t0 + COARSE_EDGE_S), bisect_left(fts, t1 - COARSE_EDGE_S)
        if hi - lo >= COARSE_FIXES and t1 - t0 >= COARSE_S:
            for k in range(lo, hi):
                coarse.add(k)
    # Where the line says where you were, it stands in for the fixes of that moment even when it runs far from
    # them: kept beside it, Dawarich zigzags between the two (engine 2.12.5). The portal shows the line.
    out = [f for k, (f, s) in enumerate(zip(fixes, state)) if s is None or k in coarse]
    return sorted(out, key=lambda f: int(f["timestamp"]))


STOP_HOP_M = 150.0          # a recorded fix this far from its stop's centre (plus its accuracy) is a jump


def stop_jumps(kept: list[dict[str, Any]], segments: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """(fixes that stay as recorded, points written in place of the rest) for the fixes of a trip's stops.

    A phone left still can report positions hundreds of metres out and back every few seconds. The portal
    shows the stop as one dot; kept as recorded, Dawarich drew every hop (a fan of straight lines from one
    flat: engine 2.12.5). A fix of a stop further than STOP_HOP_M from its centre is written at the centre
    at the same second instead, so no moment is left empty."""
    from ..engine.geo import haversine
    # (From the segments: the point stream drops a stop's dot where the steps into it already end there.)
    stays = [(int(c[0][2]), int(c[-1][2]), c[0][0], c[0][1]) for sg in segments if sg.get("mode") == "stay"
             for pc in sg["pieces"] if pc.get("kind") == "stay" and (c := pc["coords"])]
    def slack(*fs: dict[str, Any]) -> float:
        return STOP_HOP_M + min(max(float(f.get("accuracy") or 0.0) for f in fs), 100.0)

    moved: set[int] = set()
    at: dict[int, Any] = {}
    for i, f in enumerate(kept):
        t = int(f["timestamp"])
        st = next((x for x in stays if x[0] <= t <= x[1]), None)
        if st:
            at[i] = st
            if haversine(f["lat"], f["lon"], st[2], st[3]) > slack(f):
                moved.add(i)
    # Each fix can be near the centre and still hop: 76 m out one way, 119 m the other is a 192 m line
    # (engine 2.12.10). No step between two drawn fixes of one stop is longer than a jump:
    # of the two, the one further from the centre is written at the centre too.
    # (Each stop's fixes in time order; a fix moved to the centre is drawn there.)
    by_stop: dict[Any, list[int]] = {}
    for i in sorted(at, key=lambda i: int(kept[i]["timestamp"])):
        by_stop.setdefault(at[i], []).append(i)
    for st, idx in by_stop.items():
        changed = True
        while changed:
            changed = False
            pos = {i: (st[2], st[3]) if i in moved else (kept[i]["lat"], kept[i]["lon"]) for i in idx}
            for i, j in zip(idx, idx[1:]):
                if i in moved and j in moved:
                    continue
                if haversine(*pos[i], *pos[j]) > slack(kept[i], kept[j]):
                    far = max((k for k in (i, j) if k not in moved),
                              key=lambda k: haversine(kept[k]["lat"], kept[k]["lon"], st[2], st[3]))
                    moved.add(far)
                    changed = True
                    break
    keep, put = [], []
    for i, f in enumerate(kept):
        if i in moved:
            st = at[i]
            put.append({"lat": st[2], "lon": st[3], "timestamp": int(f["timestamp"]), "accuracy": 10.0, "mode": "stay",
                        "kind": "stay", "inserted": True, "tracker": f.get("tracker_id"), "ours": True, "src": "match"})
        else:
            keep.append(f)
    return keep, put


def same_as_recorded(stream: list[dict[str, Any]], fixes: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The points of the stream that are a recorded fix kept as it is (same second and place)."""
    have = {(int(f["timestamp"]), *archive.key(f["lat"], f["lon"])) for f in fixes}
    return [p for p in stream if p.get("kind") in ("recorded", "raw")
            and (int(p["timestamp"]), *archive.key(p["lat"], p["lon"])) in have]


def _first_mode(res: dict[str, Any], last: bool = False) -> str:
    segs = [sg["mode"] for sg in res.get("segments", []) if sg["mode"] not in ("stay", "raw")]
    if not segs:
        return "walk"
    m = segs[-1] if last else segs[0]
    return "walk" if m == "train" else m


def apply(db: Database, cfg: Any, uid: int, changes: dict[int, bool], transport: Any = None,
          also: list[int] | None = None, progress: Callable[[int, str], None] | None = None,
          keep_going: bool = False, extra_spans: list[tuple[int, int]] | None = None) -> dict[str, Any]:
    """Make Dawarich show `changes` ({trip id: True to push its current match,
    False to restore its originals}). Trips in `also` are rewritten as they
    already are (used to repair what earlier pushes left behind).

    keep_going: a span that fails is noted on its trips and the rest go on."""
    rows = [dict(r) for r in db.all("SELECT * FROM trips WHERE user_id=? ORDER BY start_ts", (uid,))]
    byid = {r["id"]: r for r in rows}
    # A trip kept as recorded is never pushed: nothing in it changed, and rewriting it would replace Dawarich's
    # own points (with their import, raw data and battery) by copies. Only undoing an earlier push is allowed.
    changes = {tid: on for tid, on in changes.items()
               if not (on and tid in byid and byid[tid]["pushed_version"] is None and trips.as_recorded(byid[tid]))}
    for tid, on in changes.items():
        t = byid.get(tid)
        if not t:
            raise KeyError(tid)
        if on:
            if t["locked"]:
                raise ValueError("trip is locked; unlock it to push")
            if not t["closed"]:
                raise ValueError("trip is still in progress")
            if not t["result_version"]:
                raise ValueError("trip has no match yet")
    # What Dawarich should show for each trip: a result version, or None for the originals.
    shown: dict[int, int | None] = {}
    for t in rows:
        if t["id"] in changes:
            # A trip kept as recorded is never written: Dawarich keeps its originals.
            shown[t["id"]] = t["result_version"] if changes[t["id"]] and not trips.as_recorded(t) else None
        else:
            shown[t["id"]] = t["pushed_version"]
    # Each trip's window reaches back to the trip before and on to the one
    # after, so the stops either side of it are rewritten with it.
    order = [t["id"] for t in rows]
    pos = {tid: i for i, tid in enumerate(order)}

    def reach_of(tid: int) -> tuple[int, int]:
        i = pos[tid]
        a = rows[i - 1]["end_ts"] if i > 0 else rows[i]["start_ts"] - STOP_REACH_S
        b = rows[i + 1]["start_ts"] if i + 1 < len(rows) else rows[i]["end_ts"] + STOP_REACH_S
        return min(a, rows[i]["start_ts"]), max(b, rows[i]["end_ts"])

    only = bool(getattr(cfg, "push_trips_only", False))
    named = {t for t in [*changes, *(also or [])] if t in byid}
    if only:
        # PUSH_TRIPS_ONLY: each trip is rewritten inside its own window. The stops and the trips
        # around it are not read into the rewrite at all, so they stay exactly as Dawarich has them.
        seeds = [(byid[t]["start_ts"], byid[t]["end_ts"]) for t in named]
    else:
        seeds = [reach_of(t) for t in named]
    repairs = [(int(a), int(b)) for a, b in (extra_spans or [])]
    seeds += repairs
    dry = cfg.push_dry_run
    summary = {"dry_run": dry, "spans": 0, "deleted": 0, "posted": 0, "matched_points": 0,
               "original_points": 0, "failed_spans": 0}
    if not seeds:
        return summary
    say = progress or (lambda *_: None)
    with client_for(db, cfg, uid, transport) as dw:
        lo, hi = min(a for a, _ in seeds), max(b for _, b in seeds)
        if only:
            groups = _merge(seeds)
        else:
            tracks = dw.tracks(lo - 86400, hi + 86400)
            groups = spans(seeds, tracks + [(t["start_ts"], t["end_ts"]) for t in rows])
        summary["spans"] = len(groups)
        def _span(a: int, b: int) -> None:
            remote = dw.points(a, b)
            # Never trust the server's range filter with a delete: every
            # fetched point is about to be removed, so all of them must lie in the window.
            stray = sum(1 for p in remote if p.get("timestamp") is not None
                        and not (a - 1 <= int(p["timestamp"]) <= b + 1))
            if stray:
                raise RuntimeError(f"Dawarich returned {stray} points outside the window asked for; nothing changed")
            originals, ours = archive.split_remote(db, uid, remote)
            archive.add_api(db, uid, originals)
            missing = sum(1 for raw in originals
                          if not ((p := normalize(raw)) and archive.contains(db, uid, p)))
            if missing:
                # Something we could not archive: refuse rather than lose it.
                raise RuntimeError(f"{missing} Dawarich points could not be archived; nothing changed")
            fixes = archive.window(db, uid, a, b)
            inside = [t for t in rows if t["start_ts"] <= b and a <= t["end_ts"]]
            posts: list[dict[str, Any]] = []
            covered: list[tuple[int, int]] = []
            streams: dict[int, tuple[list[dict[str, Any]], dict[str, Any]]] = {}
            lines: dict[int, tuple[int, int, list[list[float]]]] = {}
            n_matched = 0
            for t in inside:
                ver = shown.get(t["id"])
                if not ver:
                    continue
                res = trips.result(db, t, ver)
                if not res:
                    raise RuntimeError(f"the pushed match of trip {t['id']} is gone; push it again")
                own = [p for p in fixes if t["start_ts"] <= p["timestamp"] <= t["end_ts"]]
                dev = _tracker(own)
                # Built afresh from the matched shapes, so a fix to how shapes
                # become points reaches Dawarich without matching again.
                from ..engine.assemble import stream as to_stream
                try:
                    pts = to_stream(res["segments"])
                except (KeyError, TypeError, ValueError):
                    pts = res["stream"]
                pts = [{**p, "tracker": dev, "ours": True, "src": "match"} for p in pts if t["start_ts"] <= p["timestamp"] <= t["end_ts"]]
                # A stop keeps its recorded fixes (see `uncovered`), so its one dot and the routes into and
                # out of it are not written: between the real fixes they would draw a spike. Nothing is filled
                # in across a stop either.
                stream = []
                for run in _moving_runs(pts):
                    stream += densify(run)
                if len(stream) < 2:
                    raise ValueError(f"the match of trip {t['id']} is empty")
                if t["id"] in changes:
                    fast = speed_problems(stream)
                    if fast:
                        raise RuntimeError(f"trip {t['id']} not pushed: its line implies speeds nobody could travel ({len(fast)} steps, "
                                           f"worst {max(fast, key=lambda s: float(s.split()[0]))}); look at it first")
                carry(stream, own)
                # Where the line says nothing about where you were (a stop drawn as one dot, a hole left
                # unconnected, the end of a trip set aside), the recorded fixes stay exactly as they are.
                kept, jumps = stop_jumps(uncovered(stream, own), res["segments"])
                # Where the line is the recorded GPS kept as it is, the recorded row itself stays: no copy.
                same_pts = same_as_recorded(stream, own)
                same = {id(p) for p in same_pts}
                own_device(stream, own, [p["timestamp"] for p in kept + jumps + same_pts])
                posts += stream
                posts += [{**p, "tracker": p["tracker_id"], "ours": False, "stay_put": True} for p in kept]
                posts += jumps
                if same:
                    byk = {(int(f["timestamp"]), *archive.key(f["lat"], f["lon"])): f for f in own}
                    posts = [p if id(p) not in same else
                             {**byk[(int(p["timestamp"]), *archive.key(p["lat"], p["lon"]))], "ours": False, "stay_put": True,
                              "tracker": byk[(int(p["timestamp"]), *archive.key(p["lat"], p["lon"]))]["tracker_id"]}
                             for p in posts]
                streams[t["id"]] = (stream, res)
                lines[t["id"]] = (t["start_ts"], t["end_ts"],
                                  [c for sg in res["segments"] for pc in sg["pieces"] for c in pc["coords"]])
                n_matched += len(stream)
                covered.append((t["start_ts"], t["end_ts"]))
            loose = [p for p in fixes if not any(c <= p["timestamp"] <= d for c, d in covered)]
            # GPS inside a trip that isn't pushed goes back exactly as recorded.
            posts += [{**p, "tracker": p["tracker_id"], "ours": False} for p in loose
                      if any(t["start_ts"] <= p["timestamp"] <= t["end_ts"] for t in rows)]
            for run in _runs(loose, rows):
                # A stop next to a pushed trip is tidied: one clean point where
                # you were, at arrival, departure and every half hour. A stop
                # between trips that both show their original GPS stays as is.
                before = max((t for t in rows if t["end_ts"] < run[0]["timestamp"]), key=lambda t: t["end_ts"], default=None)
                after = min((t for t in rows if t["start_ts"] > run[-1]["timestamp"]), key=lambda t: t["start_ts"], default=None)
                if not only and any(t is not None and shown.get(t["id"]) for t in (before, after)):
                    places = tidy_stops(run)
                    tidy = [q for c in places for q in c]
                    # Join the places to each other and to the pushed trips
                    # either side along the road, not with straight lines.
                    for c0, c1 in zip(places, places[1:]):
                        tidy += link(c0[-1], c1[0])
                    if places and before is not None and before["id"] in streams:
                        st, res = streams[before["id"]]
                        tidy += link(st[-1], places[0][0], _first_mode(res, last=True))
                    if places and after is not None and after["id"] in streams:
                        st, res = streams[after["id"]]
                        tidy += link(places[-1][-1], st[0], _first_mode(res))
                    posts += tidy
                    n_matched += len(tidy)
                else:
                    posts += [{**p, "tracker": p["tracker_id"], "ours": False} for p in run]
            if only:
                # Two trips whose windows touch share a span. Only what lies in a trip that is being
                # pushed or undone (or in a span under repair) is deleted and written; the rest is not touched.
                mine = [(t["start_ts"], t["end_ts"]) for t in inside if t["id"] in named] + repairs
                remote = [p for p in remote if p.get("timestamp") is not None
                          and any(c <= int(p["timestamp"]) <= d for c, d in mine)]
                kept = [p for p in posts if any(c <= int(p["timestamp"]) <= d for c, d in mine)]
                n_matched -= sum(1 for p in posts if p.get("ours")) - sum(1 for p in kept if p.get("ours"))
                posts = kept
            # The last word: nothing the portal doesn't show or the GPS doesn't back.
            problems = guard.check(posts, fixes, lines, (a, b))
            if problems:
                raise RuntimeError("refused to write to Dawarich, nothing changed: " + "; ".join(problems[:3]))
            # A recorded fix the line does not stand in for is left where it is when Dawarich still holds
            # it as recorded (same row, nothing lost); only one that is missing or held as ours is written.
            seen_stay: set[tuple[int, int, int]] = set()
            deduped = []
            for p in posts:
                if p.get("stay_put"):
                    k = (int(p["timestamp"]), *archive.key(p["lat"], p["lon"]))
                    if k in seen_stay:
                        continue
                    seen_stay.add(k)
                deduped.append(p)
            posts = deduped
            stay = {(int(p["timestamp"]), *archive.key(p["lat"], p["lon"])) for p in posts if p.get("stay_put")}
            if stay:
                orig_ids = {id(p) for p in originals}
                held = set()
                left = []
                for p in remote:
                    k = (int(p["timestamp"]), *archive.key(p.get("latitude", p.get("lat")), p.get("longitude", p.get("lon")))) \
                        if p.get("timestamp") is not None else None
                    if k in stay and id(p) in orig_ids and k not in held:
                        held.add(k)
                        continue
                    left.append(p)
                remote = left
                posts = [p for p in posts if not (p.get("stay_put")
                                                  and (int(p["timestamp"]), *archive.key(p["lat"], p["lon"])) in held)]
            ids = [int(p["id"]) for p in remote if p.get("id") is not None]
            summary["deleted"] += len(ids)
            summary["posted"] += len(posts)
            n_alt = sum(1 for p in posts if p.get("ours") and p.get("altitude") is not None)
            n_ours = sum(1 for p in posts if p.get("ours"))
            summary["matched_points"] += n_matched
            summary["original_points"] += len(posts) - n_matched
            if not dry:
                # Delete first: Dawarich merges a posted point into an existing
                # one at the same place and second, so posting first and then
                # deleting would delete what was just written.
                # Note the span BEFORE deleting: a crash, a kill or a
                # half-finished delete then still shows as needing "Put them back".
                # Every point is in the archive already. The note is cleared only
                # once the write has gone through.
                _record(db, uid, 0, "incomplete", None, len(ids), 0, False, {"span": [a, b]})
                # What we are about to write is remembered first too, so a write that
                # half-lands is never archived later as if it were recorded GPS.
                archive.remember_written(db, uid, [p for p in posts if p["ours"]])
                dw.delete(ids)
                for attempt in range(3):
                    try:
                        dw.post(posts)
                        break
                    except Exception:
                        if attempt == 2:
                            raise
                        time.sleep(1.5 * (attempt + 1))
                with db.tx() as c:
                    c.execute("UPDATE pushes SET kind='incomplete-done' WHERE user_id=? AND kind='incomplete'"
                              " AND detail=?", (uid, json.dumps({"span": [a, b]})))
            for t in inside:
                if t["id"] not in changes:
                    continue
                on = shown[t["id"]] is not None
                _record(db, uid, t["id"], "push" if on else "revert", shown[t["id"]], len(ids), len(posts), dry,
                        {"span": [a, b], "matched_points": n_matched, "original_points": len(posts) - n_matched,
                         "ours": n_ours, "ours_with_altitude": n_alt, "contract": "ssid=mapmatch"})
                if not dry:
                    with db.tx() as c:
                        if on:
                            c.execute("UPDATE trips SET pushed_version=?, pushed_at=?, updated_at=? WHERE id=?",
                                      (t["result_version"], now(), now(), t["id"]))
                        else:
                            c.execute("UPDATE trips SET pushed_version=NULL, pushed_at='', updated_at=? WHERE id=?",
                                      (now(), t["id"]))

        for gi, (a, b) in enumerate(groups):
            say(int(100 * gi / len(groups)), f"rewriting span {gi + 1} of {len(groups)}")
            try:
                _span(a, b)
            except Exception as exc:  # noqa: BLE001
                if not keep_going:
                    raise
                summary["failed_spans"] += 1
                with db.tx() as c:
                    for t in rows:
                        if t["id"] in changes and t["start_ts"] <= b and a <= t["end_ts"]:
                            c.execute("UPDATE trips SET error=? WHERE id=?", (f"push: {exc}"[:500], t["id"]))
    say(100, "done")
    return summary


def push_trip(db: Database, cfg: Any, uid: int, trip_id: int, transport: Any = None) -> dict[str, Any]:
    t = trips.get(db, uid, trip_id)
    if t and trips.as_recorded(t) and t["pushed_version"] is None:
        raise ValueError("this trip is kept as recorded, so Dawarich already has it as it should be")
    return apply(db, cfg, uid, {trip_id: True}, transport)


def revert_trip(db: Database, cfg: Any, uid: int, trip_id: int, transport: Any = None) -> dict[str, Any]:
    if not trips.get(db, uid, trip_id):
        raise KeyError(trip_id)
    return apply(db, cfg, uid, {trip_id: False}, transport)


def repair(db: Database, cfg: Any, uid: int, transport: Any = None,
           progress: Callable[[int, str], None] | None = None) -> dict[str, Any]:
    """Rewrite every trip Dawarich has ever been changed for, as it should be.

    Fixes what pushes from before 2.4 left behind: matched points and restored
    originals on their own devices, and old tracks bridging the gap."""
    say = progress or (lambda *_: None)
    say(1, "reading every point in Dawarich")
    with client_for(db, cfg, uid, transport) as dw:
        everything = dw.points()
    originals, _ = archive.split_remote(db, uid, everything)
    added = archive.add_api(db, uid, originals)
    touched = [r["trip_id"] for r in db.all("SELECT DISTINCT trip_id FROM pushes WHERE user_id=? AND trip_id>0", (uid,))]
    touched += [r["id"] for r in db.all("SELECT id FROM trips WHERE user_id=? AND pushed_version IS NOT NULL", (uid,))]
    holes = [json.loads(r["detail"] or "{}").get("span") for r in db.all(
        "SELECT detail FROM pushes WHERE user_id=? AND kind='incomplete'", (uid,))]
    out = apply(db, cfg, uid, {}, transport, also=sorted(set(touched)),
                extra_spans=[tuple(h) for h in holes if h],
                progress=lambda p, m: say(5 + int(p * 0.94), m))
    if not cfg.push_dry_run:
        with db.tx() as c:
            c.execute("UPDATE pushes SET kind='incomplete-repaired' WHERE user_id=? AND kind='incomplete'", (uid,))
    out["archived_new"] = added
    return out


def needs_repair(db: Database, uid: int) -> bool:
    """A rewrite stopped between deleting and posting: Dawarich is missing points."""
    return db.one("SELECT 1 FROM pushes WHERE user_id=? AND kind='incomplete' LIMIT 1", (uid,)) is not None


def pending_push(db: Database, uid: int) -> list[int]:
    rows = db.all("SELECT id, quality, pushed_version FROM trips WHERE user_id=? AND closed=1 AND locked=0 AND status='matched'"
                  " AND result_version > 0 AND (pushed_version IS NULL OR pushed_version != result_version)"
                  " ORDER BY start_ts", (uid,))
    # A trip kept as recorded only needs pushing to take an older match back out. One that is 95%+ its own
    # recorded GPS is not pushed on its own either (auto push, Push all): only a Push pressed on that trip.
    return [r["id"] for r in rows if not ((trips.as_recorded(r) or trips.mostly_recorded(r)) and r["pushed_version"] is None)]
