"""Turn matches into timed pieces, segments and the output point stream."""
from __future__ import annotations

import math
from typing import Any

from . import ground, valhalla
from .fill import END_SNAP_M, PROFILE, RAIL_FILL_MIN_M, TRAIL_DEV_M, TRAIL_MODES, TYPICAL_KMH, VMAX_KMH, _open_step, fill, max_deviation
from .fill import _near_line as _near
from .geo import dist_point_segment, haversine, point_at, project_arc, subline
from .stays import centroid, find_stays
from .valhalla import unreported

SIMPLIFY_M = 2.0
TRAIL_ANCHOR_M = 15.0
# Only absurd steps are dropped: dropping vertices draws a straight line in
# Dawarich, whose own speed filter starts at 1000 km/h. A train or a gap the
# user routed anyway can run at 250+ km/h between real fixes.
SYNTH_MAX_KMH = 900.0


# ---------------------------------------------------------------- helpers
def _xy(lat: float, lon: float, lat0: float) -> tuple[float, float]:
    return (lon * 111320.0 * math.cos(math.radians(lat0)), lat * 110540.0)


def simplify(coords: list[tuple[float, float]], tol: float = SIMPLIFY_M) -> list[tuple[float, float]]:
    """Douglas-Peucker, iterative, endpoints kept."""
    if len(coords) < 3:
        return list(coords)
    lat0 = coords[0][0]
    xy = [_xy(a, b, lat0) for a, b in coords]
    keep = [False] * len(coords)
    keep[0] = keep[-1] = True
    stack = [(0, len(coords) - 1)]
    while stack:
        i, j = stack.pop()
        ax, ay = xy[i]
        bx, by = xy[j]
        dx, dy = bx - ax, by - ay
        s2 = dx * dx + dy * dy
        best, bk = -1.0, -1
        for k in range(i + 1, j):
            px, py = xy[k]
            t = 0.0 if s2 <= 1e-12 else max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / s2))
            d = math.hypot(px - (ax + t * dx), py - (ay + t * dy))
            if d > best:
                best, bk = d, k
        if best > tol:
            keep[bk] = True
            stack.append((i, bk))
            stack.append((bk, j))
    return [c for c, k in zip(coords, keep) if k]


SPUR_MIN_M = 15.0     # shallower out-and-backs are just a wobble
SPUR_MAX_M = 300.0
SPUR_CLOSE_M = 12.0   # out and back legs this close count as the same road
SPUR_KEEP_ACC_M = 15.0
# In a GPX-style track (no accuracies reported) a fix is not known to be poor:
# three of them on the excursion are as good as two accurate ones, since one
# stray fix cannot leave three behind on a side road. A cycle track with a
# turn-round at its end was otherwise cut out of every such ride.
SPUR_KEEP_UNKNOWN = 3


def remove_spurs(coords: list[list[float]], acc_by_ts: dict[int, float | None]) -> list[list[float]]:
    """Cut out-and-back excursions from a timed line.

    A poor fix that lands on a side road makes the matched line run down it
    and straight back. Where the line turns round sharply and retraces itself
    for 15-300 m, the excursion is removed, unless two or more accurate fixes
    (≤15 m), or three with no accuracy reported, lie on it: then it was a real
    detour and is kept.
    """
    while len(coords) >= 3:
        lat0 = coords[0][0]
        xy = [_xy(c[0], c[1], lat0) for c in coords]
        cum = [0.0]
        for a, b in zip(xy, xy[1:]):
            cum.append(cum[-1] + math.hypot(b[0] - a[0], b[1] - a[1]))
        total = cum[-1]

        def pos(arc: float) -> tuple[float, float, int]:
            k = max(0, min(len(cum) - 2, next((i for i in range(1, len(cum)) if cum[i] >= arc), len(cum) - 1) - 1))
            span = cum[k + 1] - cum[k] or 1e-9
            f = max(0.0, min(1.0, (arc - cum[k]) / span))
            return xy[k][0] + (xy[k + 1][0] - xy[k][0]) * f, xy[k][1] + (xy[k + 1][1] - xy[k][1]) * f, k

        cut = None
        for i in range(1, len(xy) - 1):
            ux, uy = xy[i][0] - xy[i - 1][0], xy[i][1] - xy[i - 1][1]
            vx, vy = xy[i + 1][0] - xy[i][0], xy[i + 1][1] - xy[i][1]
            nu, nv = math.hypot(ux, uy), math.hypot(vx, vy)
            if nu < 1e-6 or nv < 1e-6 or (ux * vx + uy * vy) / (nu * nv) > -0.85:
                continue
            apex, depth, r = cum[i], 0.0, 3.0
            while r <= SPUR_MAX_M and apex - r >= 0 and apex + r <= total:
                ax, ay, _ = pos(apex - r)
                bx, by, _ = pos(apex + r)
                if math.hypot(ax - bx, ay - by) > SPUR_CLOSE_M:
                    break
                depth, r = r, r + 3.0
            if depth < SPUR_MIN_M:
                continue
            lo, hi = apex - depth, apex + depth
            inside = [c for c, a in zip(coords, cum) if c[3] and lo < a < hi]
            accs = [acc_by_ts.get(int(c[2]), 99.0) for c in inside]
            good = sum(1 for x in accs if x is not None and x <= SPUR_KEEP_ACC_M)
            unknown = sum(1 for x in accs if x is None)
            if good >= 2 or good + unknown >= SPUR_KEEP_UNKNOWN:
                continue
            cut = (lo, hi)
            break
        if cut is None:
            return coords
        lo, hi = cut
        i0 = max(k for k, a in enumerate(cum) if a <= lo)
        i1 = min(k for k, a in enumerate(cum) if a >= hi)
        f = (lo - cum[i0]) / ((cum[i0 + 1] - cum[i0]) or 1e-9)
        a, b = coords[i0], coords[i0 + 1]
        joint = [a[0] + (b[0] - a[0]) * f, a[1] + (b[1] - a[1]) * f, a[2] + (b[2] - a[2]) * f, 0]
        coords = coords[:i0 + 1] + [joint] + coords[i1:]
    return coords


def length_m(coords: list[Any]) -> float:
    return sum(haversine(a[0], a[1], b[0], b[1]) for a, b in zip(coords, coords[1:]))


VIA_REACH_M = 80.0     # a fix this close to the line says when the line was there
UNSURE_ACC_M = 25.0    # a reported accuracy this poor: the fix is not drawn through when GPS is kept


def timed(coords: list[tuple[float, float]], ta: float, tb: float,
          via: list[dict[str, Any]] | None = None, vmax_kmh: float | None = None) -> list[list[float]]:
    """[[lat, lon, ts, is_fix]]: ends are fixes, the rest interpolated by distance.

    `via` are the fixes recorded along the way. Where the line passes one, its
    time is pinned there, so the speed along the line is the speed that was
    travelled (fast, then slow into a car park) and not one average: without
    this a routed gap ran at a constant speed whatever its fixes said."""
    coords = simplify(coords)
    if len(coords) == 1:
        return [[coords[0][0], coords[0][1], ta, 1]]
    cum = [0.0]
    for a, b in zip(coords, coords[1:]):
        cum.append(cum[-1] + haversine(a[0], a[1], b[0], b[1]))
    total = cum[-1]
    knots = [(0.0, float(ta))]
    if via and total > 0:
        for p in via:
            arc, d = project_arc(coords, cum, p["lat"], p["lon"], knots[-1][0], total)
            if d <= VIA_REACH_M and knots[-1][0] < arc < total and knots[-1][1] < p["timestamp"] < tb:
                knots.append((arc, float(p["timestamp"])))
    knots.append((total, float(tb)))
    if vmax_kmh and total > 0 and len(knots) > 2:
        # Time is spread by distance over the real time gap. A fix that pins a time
        # on the line may not make any stretch between two pins faster than the mode
        # can go: a pin that does is dropped, and the time is spread over a longer stretch.
        lim = vmax_kmh / 3.6
        k = 1
        while k < len(knots):
            (a0, t0), (a1, t1) = knots[k - 1], knots[k]
            if a1 > a0 and (t1 - t0 <= 0 or (a1 - a0) / (t1 - t0) > lim) and len(knots) > 2:
                del knots[k if k < len(knots) - 1 else k - 1]
                k = max(1, k - 1)
            else:
                k += 1

    def when(arc: float) -> float:
        for (a0, t0), (a1, t1) in zip(knots, knots[1:]):
            if arc <= a1:
                return t0 + (t1 - t0) * ((arc - a0) / (a1 - a0) if a1 > a0 else 0.0)
        return float(tb)

    out = []
    for k, (lat, lon) in enumerate(coords):
        if k == 0:
            ts, fix = ta, 1
        elif k == len(coords) - 1:
            ts, fix = tb, 1
        else:
            ts = when(cum[k]) if total > 0 else ta + (tb - ta) * k / (len(coords) - 1)
            fix = 0
        out.append([lat, lon, ts, fix])
    return out


def _piece(kind: str, coords: list[list[float]], n_in: int) -> dict[str, Any]:
    return {"kind": kind, "coords": coords, "n_in": n_in, "km": round(length_m(coords) / 1000.0, 4)}


def _fixpt(p: dict[str, Any], lat: float | None = None, lon: float | None = None) -> dict[str, Any]:
    return {"lat": p["lat"] if lat is None else lat, "lon": p["lon"] if lon is None else lon,
            "timestamp": p["timestamp"], "accuracy": p.get("accuracy")}


CALM_OVER = 1.3        # kept GPS may ask for this many times the usual pace of its stretch
TORTUOUS = 1.3         # kept GPS this many times as long as it is far (plus 30 m) is scatter
AMBLE = 0.6            # ...unless walking it takes this share of the stretch's usual pace or less
TRAIN_SEAM_KMH = 12.0  # a seam next to a train faster than this (and over RAIL_FILL_MIN_M) is still the train
STOP_SEAM_M = 150.0    # the seam between a stop's dot and the trip either side of it
BLOCK_MIN_M = 25.0     # a straight step this long is checked against water and buildings
INDOOR_RUN_S = 20      # kept GPS this long under one roof is drift, or a shop: not part of the line
PROBE_MIN_M = 60.0     # a straight step this long is checked for paths under it
PROBE_EVERY_M = 30.0
CALM_MIN_SAVE_M = 10.0


def usual_kmh(fixes: list[dict[str, Any]]) -> float | None:
    """The pace this stretch usually goes at: the median over steps of ten seconds or more."""
    v = []
    i = 0
    for j in range(1, len(fixes)):
        dt = fixes[j]["timestamp"] - fixes[i]["timestamp"]
        if dt >= 10:
            v.append(haversine(fixes[i]["lat"], fixes[i]["lon"], fixes[j]["lat"], fixes[j]["lon"]) / dt * 3.6)
            i = j
    return sorted(v)[len(v) // 2] if len(v) >= 5 else None


def calm(a: dict[str, Any], mids: list[dict[str, Any]], b: dict[str, Any], pace: float) -> list[dict[str, Any]]:
    """Kept GPS without the fixes that could not have been walked to.

    Scatter makes the line longer than the time allows: a walker at 5 km/h does
    not zigzag across a harbour at 11. While the line asks for more than the
    stretch's usual pace (with CALM_OVER to spare), the fix that lengthens it
    most goes. A real walk off the paths is the right length and keeps every fix."""
    dt = b["timestamp"] - a["timestamp"]
    if dt <= 0 or not mids:
        return mids
    pts = [a, *mids, b]
    d = lambda p, q: haversine(p["lat"], p["lon"], q["lat"], q["lon"])  # noqa: E731
    allowed = max(d(a, b), CALM_OVER * pace / 3.6 * dt)
    path = sum(d(p, q) for p, q in zip(pts, pts[1:]))
    while len(pts) > 2 and path > allowed:
        save, k = max((d(pts[k - 1], pts[k]) + d(pts[k], pts[k + 1]) - d(pts[k - 1], pts[k + 1]), k)
                      for k in range(1, len(pts) - 1))
        if save < CALM_MIN_SAVE_M:
            break
        del pts[k]
        path -= save
    return pts[1:-1]


def paused(line: list[dict[str, Any]]) -> list[tuple[float, float]]:
    """The line's positions with each pause (a find_stays run) as one point, its centre.

    A walk with rests in it is long beside the way it went only by the wander of
    the phone while you sat still: an hour on the grass is metres of jitter every
    minute. Judged as a zigzag, a real hour of walking about was thrown away and
    replaced by a route between its two ends."""
    out: list[tuple[float, float]] = []
    i = 0
    for c, d in find_stays(line):
        out += [(p["lat"], p["lon"]) for p in line[i:c]]
        out.append(centroid(line[c:d]))
        i = d
    out += [(p["lat"], p["lon"]) for p in line[i:]]
    return out


def _unblocked(a: dict[str, Any], mids: list[dict[str, Any]], b: dict[str, Any]) -> list[dict[str, Any]]:
    """The fixes between a and b without the ones whose steps go through water or a
    building: at each such step, the end of it whose going clears more steps (the less
    accurate on a tie). a and b stay. May leave nothing."""
    def bad(p: dict[str, Any], q: dict[str, Any]) -> bool:
        return haversine(p["lat"], p["lon"], q["lat"], q["lon"]) >= BLOCK_MIN_M and \
            bool(ground.blocked(p["lat"], p["lon"], q["lat"], q["lon"]))

    pts = [a, *mids, b]
    while len(pts) > 2:
        k = next((k for k in range(len(pts) - 1) if bad(pts[k], pts[k + 1])), None)
        if k is None:
            break
        best = None
        for x in (k, k + 1):
            if 0 < x < len(pts) - 1:
                trial = pts[:x] + pts[x + 1:]
                nb = sum(1 for p, q in zip(trial, trial[1:]) if bad(p, q))
                key = (nb, -(pts[x].get("accuracy") or 99.0))
                if best is None or key < best[0]:
                    best = (key, x)
        if best is None:
            break
        del pts[best[1]]
    return pts[1:-1]


def _filled(a: dict[str, Any], mids: list[dict[str, Any]], b: dict[str, Any], mode: str,
            strength: str, n_in: int, vmax: float | None = None,
            keep: Any = None, force: Any = None, pace: float | None = None, direct: bool = False,
            rails: bool = False) -> dict[str, Any]:
    # keep(t0, t1) says whether this particular hole must stay as recorded, even
    # when the trip is otherwise happy to route across gaps. force(t0, t1) is the
    # explicit "route it anyway": the plausibility gate lets it through. It may
    # instead say "route": route this hole even in a trip that keeps its gaps,
    # with the usual checks.
    forced = bool(keep and keep(a["timestamp"], b["timestamp"]))
    choice = force(a["timestamp"], b["timestamp"]) if force else False
    gate = choice is True or choice == "gate"
    # direct: across a car park, where every route follows the aisles: no route is tried.
    direct = direct and not forced and not choice and strength != "strict"
    f = fill(a, mids, b, mode, "strict" if forced or direct else "fill" if choice else strength, vmax, gate, rails)
    if f["kind"] == "raw":
        # GPS kept because no path fits it. Kept means the fixes the phone was sure of:
        # one it rated 25 m or worse, between two positions that are on the map, is
        # scatter (between tall buildings, over water), and the line through it a zigzag.
        sure = [p for p in mids if (p.get("accuracy") or 0.0) < UNSURE_ACC_M]
        shape = None
        scatter = False
        if not forced and (strength != "strict" or direct):
            slow = mode in ("walk", "cycle") and ground.available()
            if slow:
                # A fix the basemap puts on water is scatter. (One under a roof may be a
                # pavement fix ten metres out: the steps between fixes are judged below.)
                sure = [p for p in sure if not ground.wet(p["lat"], p["lon"])]
            if pace:
                sure = calm(a, sure, b, pace)
            line = [a, *sure, b]
            chord = haversine(a["lat"], a["lon"], b["lat"], b["lon"])
            path = length_m(paused(line) if mode in ("walk", "cycle") else [(p["lat"], p["lon"]) for p in line])
            through = slow and any(haversine(p["lat"], p["lon"], q["lat"], q["lon"]) >= BLOCK_MIN_M
                                   and ground.blocked(p["lat"], p["lon"], q["lat"], q["lon"]) for p, q in zip(line, line[1:]))
            pace = pace or TYPICAL_KMH.get(mode, 5.0)
            dt = b["timestamp"] - a["timestamp"]
            # Long beside the way it went, yet slow even at that length: an hour on the
            # grass with a few steps now and then. Ambling is the record, not scatter.
            ambling = dt > 0 and path / dt * 3.6 < AMBLE * pace
            zigzag = sure and path > TORTUOUS * chord + 30.0 and not ambling
            if through or zigzag or len(sure) < len(mids):
                scatter = True
            if through or zigzag:
                # Still a zigzag: scatter round a walk the map could not follow, not a walk
                # off the paths (that is as long as it is far). The way there is the path a
                # walker had time for, when it passes where the fixes were. Failing that,
                # the fixes that are no zigzag and cross no wall: one step through a corner
                # of a building is one fix too many, not seven (seen on a walk: seven
                # fixes at 5-12 m heading steadily along the quay were thrown away for a
                # straight line through the buildings). Only with nothing left is the line
                # straight.
                kept = _unblocked(a, sure, b) if slow and through else sure
                if zigzag and kept:
                    kept = calm(a, kept, b, pace)
                    kline = [a, *kept, b]
                    if length_m([(p["lat"], p["lon"]) for p in kline]) > TORTUOUS * chord + 30.0 and \
                            not ambling:
                        kept = []
                sure = []
                dt = b["timestamp"] - a["timestamp"]
                r = valhalla.route([a, b], PROFILE[mode]) if mode in PROFILE and not direct else None
                if r and dt > 0 and len(r["shape"]) >= 2:
                    rl = length_m(r["shape"])
                    near = haversine(a["lat"], a["lon"], *r["shape"][0]) <= END_SNAP_M and \
                        haversine(b["lat"], b["lon"], *r["shape"][-1]) <= END_SNAP_M
                    rshape = [(a["lat"], a["lon"]), *r["shape"], (b["lat"], b["lon"])]
                    # The route must go the way the trusted fixes went, not round another block.
                    past = not kept or max(_near(p, rshape) for p in kept) <= \
                        TRAIL_DEV_M + max(min(p.get("accuracy") or 15.0, 30.0) for p in kept)
                    if near and past and rl <= max(1.3 * chord + 30.0, CALM_OVER * pace / 3.6 * dt) \
                            and rl <= 3.0 * chord + 100.0:
                        shape = rshape
                if not shape:
                    sure = kept
        if not shape and not sure and not forced and mode in TRAIL_MODES and mode in PROFILE and ground.available():
            # Nothing left of the fixes between: before a straight line, open ground (a square, a quay yard,
            # round a fountain pool) the router has no way across, as fill does when there are no fixes between.
            r = valhalla.route([a, b], PROFILE[mode])
            hop = haversine(a["lat"], a["lon"], b["lat"], b["lon"])
            step = _open_step((a["lat"], a["lon"]), (b["lat"], b["lon"]),
                              [r["shape"]] if r and len(r["shape"]) >= 2 else [], hop)
            if step is not None:
                shape = step
        if shape:
            pc = _piece("filled", timed(shape, a["timestamp"], b["timestamp"]), n_in)
        else:
            coords = [[p["lat"], p["lon"], p["timestamp"], 1] for p in (a, *sure, b)]
            pc = _piece("raw" if sure else "straight", coords, n_in)
        if scatter:
            pc["scatter"] = True      # fixes in here were set aside as scatter: the line is not judged by them
    else:
        pc = _piece(f["kind"], timed(f["coords"], a["timestamp"], b["timestamp"], mids, VMAX_KMH.get(mode)), n_in)
        if f.get("via"):
            pc["via"] = f["via"]          # routed as another mode than the stretch it is in
        if mode == "drive" and f["kind"] == "straight":
            pc["unlinked"] = True         # no car way across: a straight line through houses is not drawn (2.13.7)
    if f.get("why"):
        pc["why"] = f["why"]
    # The hole this piece bridges, so the editor can offer it as a gap to choose.
    pc["gap"] = [int(a["timestamp"]), int(b["timestamp"])]
    if forced:
        pc["kept"] = True
    if gate and f["kind"] == "filled":
        pc["overrode_gate"] = True
    return pc


# ---------------------------------------------------------------- segments
def road_pieces(fixes: list[dict[str, Any]], mode: str, m: dict[str, Any],
                strength: str, keep: Any = None, force: Any = None) -> list[dict[str, Any]]:
    """Pieces for one matched movement segment, gaps already filled."""
    n = len(fixes)
    if n == 1:
        return [_piece("raw", [[fixes[0]["lat"], fixes[0]["lon"], fixes[0]["timestamp"], 1]], 1)]
    anchors = m["anchors"]
    geo = m["pieces"]
    # Walks always get the off-trail rule; rides only when they are mostly
    # on paths and tracks rather than roads (MTB), so road cycling matches fully.
    OFFROAD = ("path", "track", "footway", "bridleway", "cycleway", "steps", "pedestrian")
    kinds = [a["kind"] for a in anchors if a]
    offroad = sum(1 for k in kinds if any(w in k for w in OFFROAD)) > 0.5 * max(1, len(kinds))
    trail = mode == "walk" or (mode == "cycle" and offroad)

    def trusted(k: int) -> bool:
        # On foot or by bike, a fix snapped much further away than its own
        # accuracy usually landed on the wrong path.
        if mode in ("walk", "cycle") and "parking_aisle" in anchors[k]["kind"]:
            return False          # nobody on foot or a bike follows the aisles of a car park
        if mode in ("walk", "cycle") and ground.wet(anchors[k]["lat"], anchors[k]["lon"]):
            return False          # a "footway" on the water is a pontoon: boats moor there
        if not trail:
            return True
        acc = fixes[k].get("accuracy") or 20.0
        return anchors[k]["dist"] <= max(TRAIL_ANCHOR_M, min(1.5 * acc, 40.0))

    A = [k for k, a in enumerate(anchors) if a and trusted(k)]
    pace = usual_kmh(fixes) if mode in ("walk", "cycle") else None
    if not A:
        return [_filled(_fixpt(fixes[0]), fixes[1:-1], _fixpt(fixes[-1]), mode, strength, n, None, keep, force, pace)]

    def snapped(k: int) -> dict[str, Any]:
        a = anchors[k]
        pc = geo[a["piece"]]
        lat, lon, _ = point_at(pc["poly"], pc["cum"], a["arc"])
        return _fixpt(fixes[k], lat, lon)

    out: list[dict[str, Any]] = []
    vmax = VMAX_KMH.get(mode, 200.0)
    # There is no rail router: the ends of a train segment are the walk to
    # and from the platform, and gaps inside it are filled on foot or not at all.
    edge_mode = "walk" if mode == "train" else mode
    if A[0] > 0:
        out.append(_filled(_fixpt(fixes[0]), fixes[1:A[0]], snapped(A[0]), edge_mode, strength, A[0], vmax, keep, force, pace,
                           rails=mode == "train"))
    for k1, k2 in zip(A, A[1:]):
        a1, a2 = anchors[k1], anchors[k2]
        ok = False
        if a1["piece"] == a2["piece"]:
            pc = geo[a1["piece"]]
            along = a2["arc"] - a1["arc"]
            span = fixes[k1:k2 + 1]
            raw_path = length_m([(p["lat"], p["lon"]) for p in span])
            chord = haversine(fixes[k1]["lat"], fixes[k1]["lon"], fixes[k2]["lat"], fixes[k2]["lon"])
            dt = fixes[k2]["timestamp"] - fixes[k1]["timestamp"]
            # Train fixes often arrive with batched timestamps; the rail shape
            # itself is the evidence there, so no speed check.
            ok = along <= max(2.0 * raw_path + 100.0, 1.5 * chord + 200.0) and \
                (mode == "train" or dt <= 0 or along / dt * 3.6 <= vmax * 1.3 + 10.0)
            if ok and mode == "cycle" and along > 1.3 * raw_path + 30.0:
                ok = False        # round the aisles of a car park the GPS went straight through
            if ok:
                seg = subline(pc["poly"], pc["cum"], a1["arc"], a2["arc"]) if along > 0.5 else \
                    [point_at(pc["poly"], pc["cum"], a1["arc"])[:2], point_at(pc["poly"], pc["cum"], a2["arc"])[:2]]
                if trail:
                    ref = [(p["lat"], p["lon"]) for p in span]
                    slack = min(max(p.get("accuracy") or 15.0 for p in span), 30.0)
                    ok = along <= 1.3 * raw_path + 20.0 and max_deviation(seg, ref) <= TRAIL_DEV_M + slack
            if ok:
                out.append(_piece("matched", timed(seg, fixes[k1]["timestamp"], fixes[k2]["timestamp"]), k2 - k1))
        if not ok:
            aisle = any(anchors[k] and "parking_aisle" in anchors[k]["kind"] for k in range(k1 + 1, k2))
            out.append(_filled(snapped(k1), fixes[k1 + 1:k2], snapped(k2), mode, strength, k2 - k1, None, keep, force, pace,
                               direct=aisle and mode in ("walk", "cycle")))
    if A[-1] < n - 1:
        out.append(_filled(snapped(A[-1]), fixes[A[-1] + 1:-1], _fixpt(fixes[-1]), edge_mode, strength,
                           n - 1 - A[-1], vmax, keep, force, pace, rails=mode == "train"))
    out = merge_pieces(out)
    # In a phone track a fix without an accuracy is suspect; in a GPX-style
    # track (no accuracies at all) it is simply not reported.
    missing = None if unreported(fixes) else 99.0
    acc = {int(p["timestamp"]): (p.get("accuracy") or missing) for p in fixes}
    for pc in out:
        if pc["kind"] in ("matched", "filled") and len(pc["coords"]) >= 3:
            pc["coords"] = remove_spurs(pc["coords"], acc)
            pc["km"] = round(length_m(pc["coords"]) / 1000.0, 4)
    return out


# ---------------------------------------------------------------- recorded
# A watch or bike computer logging every second or two draws a cleaner line
# than any map: the cycle track it was on, the side of the road, the corner
# it cut. Such stretches are kept exactly as recorded; only the holes in them
# go through the gap filler.
PRECISE_MAX_DT_S = 5          # median time between fixes
PRECISE_MIN_FIXES = 30
PRECISE_WOBBLE_M = 4.0        # p90 distance of a fix from the line through its neighbours
PRECISE_MAX_ACC_M = 15.0      # median reported accuracy, when there is one
# A phone logs every 30-60 s; a watch on smart recording up to every 10 s or
# so. Distance covered in steps longer than this was logged by something
# other than a watch, and a stretch with much of it is not detailed.
SPARSE_DT_S = 15
PRECISE_MAX_SPARSE = 0.2      # share of the distance that may be logged sparsely
HOLE_M = 100.0                # consecutive fixes this far apart leave a hole
HOLE_S = 60                   # ...or this long apart, once they have moved


def precise(fixes: list[dict[str, Any]]) -> bool:
    """Is this stretch already more detailed than a matched line would be?"""
    n = len(fixes)
    if n < PRECISE_MIN_FIXES:
        return False
    dts = sorted(b["timestamp"] - a["timestamp"] for a, b in zip(fixes, fixes[1:]))
    if dts[len(dts) // 2] > PRECISE_MAX_DT_S:
        return False
    total = sparse = 0.0
    for a, b in zip(fixes, fixes[1:]):
        d = haversine(a["lat"], a["lon"], b["lat"], b["lon"])
        total += d
        if SPARSE_DT_S < b["timestamp"] - a["timestamp"] <= 600 and d > 30.0:
            sparse += d
    if total > 0 and sparse / total > PRECISE_MAX_SPARSE:
        return False      # a phone logged much of it: a watch stretch inside a phone trip
    accs = sorted(float(p["accuracy"]) for p in fixes if p.get("accuracy"))
    if len(accs) * 2 > n and accs[len(accs) // 2] > PRECISE_MAX_ACC_M:
        return False
    wobble = sorted(dist_point_segment(fixes[k]["lat"], fixes[k]["lon"], fixes[k - 1]["lat"], fixes[k - 1]["lon"],
                                       fixes[k + 1]["lat"], fixes[k + 1]["lon"]) for k in range(1, n - 1))
    return wobble[int(len(wobble) * 0.9)] <= PRECISE_WOBBLE_M


def dense_blocks(fixes: list[dict[str, Any]]) -> list[bool]:
    """Per fix: inside a stretch logged at watch rate (every few seconds, at
    least PRECISE_MIN_FIXES long). A trip logged partly on a watch and partly
    on a phone is cut here, so each part is judged on its own."""
    out = [False] * len(fixes)
    s = 0
    for k in range(1, len(fixes) + 1):
        if k == len(fixes) or fixes[k]["timestamp"] - fixes[k - 1]["timestamp"] > SPARSE_DT_S:
            if k - s >= PRECISE_MIN_FIXES:
                out[s:k] = [True] * (k - s)
            s = k
    return out


def detailed_fixes(fixes: list[dict[str, Any]]) -> list[bool]:
    """Per fix: inside a watch-rate block that is detailed as a whole. Judged
    per block, not per mode, so a short walk inside a detailed ride (pushing
    the bike up a hill) is kept like the ride around it."""
    dense = dense_blocks(fixes)
    out = [False] * len(fixes)
    k = 0
    while k < len(fixes):
        if not dense[k]:
            k += 1
            continue
        e = k
        while e < len(fixes) and dense[e] and (e == k or fixes[e]["timestamp"] - fixes[e - 1]["timestamp"] <= SPARSE_DT_S):
            e += 1
        if precise(fixes[k:e]):
            out[k:e] = [True] * (e - k)
        k = e
    return out


def recorded_pieces(fixes: list[dict[str, Any]], mode: str, strength: str,
                    keep: Any = None, force: Any = None) -> list[dict[str, Any]]:
    """The fixes themselves as the line, with the holes in them filled."""
    runs: list[list[dict[str, Any]]] = [[fixes[0]]]
    for a, b in zip(fixes, fixes[1:]):
        d = haversine(a["lat"], a["lon"], b["lat"], b["lon"])
        if d > HOLE_M or (b["timestamp"] - a["timestamp"] > HOLE_S and d > 30.0):
            runs.append([b])
        else:
            runs[-1].append(b)
    out: list[dict[str, Any]] = []
    for k, run in enumerate(runs):
        if k:
            out.append(_filled(_fixpt(runs[k - 1][-1]), [], _fixpt(run[0]), mode, strength, 1,
                               VMAX_KMH.get(mode, 200.0), keep, force))
        if len(run) >= 2:
            out.append(_piece("recorded", [[p["lat"], p["lon"], p["timestamp"], 1] for p in run], len(run)))
    return merge_pieces(out)


def raw_pieces(fixes: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [_piece("raw", [[p["lat"], p["lon"], p["timestamp"], 1] for p in fixes], len(fixes))]


def stay_pieces(fixes: list[dict[str, Any]]) -> list[dict[str, Any]]:
    lat, lon = centroid(fixes)
    t0, t1 = fixes[0]["timestamp"], fixes[-1]["timestamp"]
    coords = [[lat, lon, t0, 1]] + ([[lat, lon, t1, 1]] if t1 > t0 else [])
    return [{"kind": "stay", "coords": coords, "n_in": len(fixes), "km": 0.0}]


def merge_pieces(pieces: list[dict[str, Any]]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for p in pieces:
        if not p["coords"]:
            continue
        # A gap stays a piece of its own, so the editor can offer it as a gap.
        if out and out[-1]["kind"] == p["kind"] and not p.get("gap") and not out[-1].get("gap"):
            q = out[-1]
            c = p["coords"]
            if q["coords"] and abs(q["coords"][-1][0] - c[0][0]) < 1e-9 and abs(q["coords"][-1][1] - c[0][1]) < 1e-9:
                c = c[1:]
            q["coords"].extend(c)
            q["n_in"] += p["n_in"]
            q["km"] = round(q["km"] + p["km"], 4)
            if p.get("why"):
                q["why"] = q.get("why", []) + p["why"]
        else:
            out.append({**p, "coords": list(p["coords"])})
    return out


def seam_mode(modes: set[str]) -> str:
    modes = set(modes) - {"stay", "raw"}
    if not modes:
        return "walk"
    if "walk" in modes or "train" in modes:
        return "walk"
    if "cycle" in modes:
        return "cycle"
    return "drive"


def _end(seg: dict[str, Any], first: bool) -> dict[str, Any]:
    c = seg["pieces"][0]["coords"][0] if first else seg["pieces"][-1]["coords"][-1]
    return {"lat": c[0], "lon": c[1], "timestamp": c[2]}


STOP_SHARE = 0.5       # a stop gives at most this share of its time to the steps into or out of it


def stop_seam_times(s: dict[str, Any], t: dict[str, Any], length: float, mode: str,
                    ta: float, tb: float) -> tuple[float, float]:
    """When the seam between a stop's dot and the trip runs, and the stop shortened to match.

    The stop's dot is the middle of where you stood about; the first fix away from it is often
    a hundred metres out, a second or two after the stop's last fix (the phone records little
    while you stand still). Timed on those two clocks alone, the few steps from the dot came
    out at 30 to 80 km/h on foot (engine 2.12.4: trips refused at push). The steps took the
    time they take at the mode's usual pace, and that time came out of the stop: its end (or
    start) moves by as much, never by more than STOP_SHARE of the stop."""
    need = length / (TYPICAL_KMH.get(mode, 5.0) / 3.6)
    short = need - (tb - ta)
    if short <= 0:
        return ta, tb
    if s["mode"] == "stay" and t["mode"] != "stay" and s["pieces"] and s["pieces"][-1]["kind"] == "stay":
        c = s["pieces"][-1]["coords"]
        borrow = min(short, (c[-1][2] - c[0][2]) * STOP_SHARE)
        if borrow > 0 and len(c) > 1:
            c[-1][2] = c[-1][2] - borrow
            return c[-1][2], tb
    elif t["mode"] == "stay" and s["mode"] != "stay" and t["pieces"] and t["pieces"][0]["kind"] == "stay":
        c = t["pieces"][0]["coords"]
        borrow = min(short, (c[-1][2] - c[0][2]) * STOP_SHARE)
        if borrow > 0 and len(c) > 1:
            c[0][2] = c[0][2] + borrow
            return ta, c[0][2]
    return ta, tb


def _own_mode(pc: dict[str, Any], seg: dict[str, Any], mode: str) -> None:
    """A seam kept in a stop's segment (between two stops, or from a lone fix to one) is a move, not the stop.

    It carries its own mode, so the point stream and the push treat it as moving (engine 2.12.10: a
    280 m walk between two stops went out as part of the stop; the recorded fixes along it stayed and
    Dawarich drew them straight)."""
    if seg["mode"] == "stay" and pc.get("kind") != "stay":
        pc["mode"] = mode


def connect(segments: list[dict[str, Any]], strength: str, keep: Any = None,
            force: Any = None) -> list[dict[str, Any]]:
    """Fill the seam between consecutive segments, attached to the moving side.

    Segments carrying only "via" fixes (a lone fix between two stays) are not
    kept as segments; their fixes become waypoints of the seam they sit in.
    """
    real: list[dict[str, Any]] = []
    vias: list[dict[str, Any]] = []
    via_modes: set[str] = set()
    for t in segments:
        if t.get("via"):
            vias.extend(t["via"])
            via_modes.add(t["mode"])
            continue
        if not t["pieces"]:
            continue
        if not real:
            if vias:
                mode = seam_mode({t["mode"], *via_modes})
                pc = _filled(_fixpt(vias[0]), vias[1:], _end(t, True), mode, strength, len(vias), None, keep, force)
                _own_mode(pc, t, mode)
                t["pieces"] = merge_pieces([pc] + t["pieces"])
        else:
            s = real[-1]
            a, b = _end(s, False), _end(t, True)
            if vias or abs(a["lat"] - b["lat"]) > 1e-9 or abs(a["lon"] - b["lon"]) > 1e-9:
                modes = {s["mode"], t["mode"], *via_modes}
                moving = modes - {"stay", "raw"}
                if moving:
                    mode = seam_mode(modes)
                    vmax = max(VMAX_KMH.get(m, 16.0) for m in moving)
                    # The seam next to a train is normally the walk to the
                    # platform. Longer than platform noise and faster than anyone
                    # walks, it is more of the train ride, with nothing recorded
                    # (engine 2.12.4: 400 m at 30 km/h into a station was a "walk").
                    seam_m = haversine(a["lat"], a["lon"], b["lat"], b["lon"])
                    seam_s = b["timestamp"] - a["timestamp"]
                    if "train" in moving and not vias and seam_m > RAIL_FILL_MIN_M and seam_s > 0 \
                            and seam_m / seam_s * 3.6 > TRAIN_SEAM_KMH:
                        mode = "train"
                else:
                    # Between two stays with nothing recorded: the mode is
                    # unknown, so judge it by distance and allow any speed.
                    chord = haversine(a["lat"], a["lon"], b["lat"], b["lon"])
                    mode = "walk" if chord < 1500 else "drive"
                    vmax = VMAX_KMH["drive"]
                seam = haversine(a["lat"], a["lon"], b["lat"], b["lon"])
                if not vias and "stay" in (s["mode"], t["mode"]) and seam <= STOP_SEAM_M and strength != "strict" \
                        and not (keep and keep(a["timestamp"], b["timestamp"])):
                    # The last steps to a stop, or the first away from it. The stop is a dot in
                    # the middle of where you stood about, so the clock either side of the
                    # seam says nothing about pace: the path there, else the plain line.
                    f = fill(a, [], b, mode, "fill", vmax, True)
                    # (With the clock waved the filler takes any route: only one about as
                    # long as the seam is the way to a place a few steps off.)
                    path = f["kind"] == "filled" and length_m(f["coords"]) <= 1.6 * seam + 60.0
                    line = f["coords"] if path else [(a["lat"], a["lon"]), (b["lat"], b["lon"])]
                    ta, tb = stop_seam_times(s, t, length_m(line), mode, a["timestamp"], b["timestamp"])
                    pc = _piece("filled" if path else "join", timed(line, ta, tb), 0)
                    pc["gap"] = [int(a["timestamp"]), int(b["timestamp"])]
                else:
                    # Next to a train the seam is the way to the platform or more of the ride: never
                    # a road (engine 2.12.2: a train leaving its station was drawn along a drive route).
                    pc = _filled(a, vias, b, mode, strength, len(vias), vmax, keep, force, rails="train" in modes)
                # A seam that is more of the train ride belongs to the train, so it is judged
                # and labelled as one (engine 2.12.4: it ran on as the walk after the station).
                if (t["mode"] == "stay" and s["mode"] != "stay") or (mode == "train" and s["mode"] == "train" != t["mode"]):
                    s["pieces"] = merge_pieces(s["pieces"] + [pc])
                else:
                    _own_mode(pc, t, mode)
                    t["pieces"] = merge_pieces([pc] + t["pieces"])
        vias, via_modes = [], set()
        real.append(t)
    if vias:
        if real:
            s = real[-1]
            mode = seam_mode({s["mode"], *via_modes})
            pc = _filled(_end(s, False), vias[:-1], _fixpt(vias[-1]), mode, strength, len(vias), None, keep, force)
            _own_mode(pc, s, mode)
            s["pieces"] = merge_pieces(s["pieces"] + [pc])
        else:
            real.append({"mode": "raw", "forced": False, "profile": None, "n_fixes": len(vias),
                         "pieces": raw_pieces(vias)})
    return real


def merge_same_mode(segments: list[dict[str, Any]]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for s in segments:
        if out and out[-1]["mode"] == s["mode"] and s["mode"] != "stay" and \
                out[-1].get("key") == s.get("key"):
            q = out[-1]
            q["pieces"] = merge_pieces(q["pieces"] + s["pieces"])
            q["n_fixes"] += s["n_fixes"]
        else:
            out.append(s)
    return out


UNLINK_M = 200.0      # a straight line this long that no route explains is not drawn
CUT_M = 1000.0        # kept GPS is cut where two fixes are this far apart
CUT_S = 180           # and this long apart in time,
CUT_HOP_M = 150.0     # or this far apart and
CUT_HOPS = 8.0        # this many times the usual step of the track they are in
IMPOSSIBLE_M = 1000.0   # a hop this long at over IMPOSSIBLE_X times the mode's top speed is a jump, not a move
IMPOSSIBLE_X = 2.0
SPIKE_MIN_M = 20.0      # one fix this far out and back, faster than SPIKE_X times the top speed, is a spike
SPIKE_X = 1.5


def unlink(segments: list[dict[str, Any]]) -> None:
    """Two fixes far apart with nothing known between them are not joined.

    A straight line a kilometre or more long says "went this way", which is
    the one thing known to be false: it crosses fields, rivers and buildings.
    Every hole has been offered to the gap filler by now (its own mode, then
    any other way of covering the ground in the time). What is left is marked
    `unlinked`: it is not drawn, and it shows as a gap the user can still
    route by hand. Its length still counts as distance: the ground between
    its two ends was covered somehow, and the straight line is the least it
    can have been. Kept GPS (raw, or recorded by a watch) is cut at such a
    hole too, after the gap filler has had its try: a watch paused in one
    town and started again in the next."""
    for s in segments:
        out: list[dict[str, Any]] = []
        for p in s["pieces"]:
            c = p["coords"]
            if p["kind"] in ("straight", "join"):
                d = length_m(c)
                if p["kind"] == "straight" and d >= UNLINK_M:
                    p["unlinked"] = True
                elif d >= BLOCK_MIN_M and len(c) == 2 and s["mode"] in ("walk", "cycle", "drive") and not p.get("kept") \
                        and ground.blocked(c[0][0], c[0][1], c[1][0], c[1][1]):
                    p["unlinked"] = True          # across water or through buildings: not drawn
                elif d >= PROBE_MIN_M and len(c) == 2 and s["mode"] in ("walk", "cycle") and not p.get("kept"):
                    # A shorter straight line is fine across a car park or a square. Across
                    # water or through a block of buildings it is not: no path runs under it.
                    k = int(d // PROBE_EVERY_M)
                    mids = [(c[0][0] + (c[1][0] - c[0][0]) * i / (k + 1), c[0][1] + (c[1][1] - c[0][1]) * i / (k + 1))
                            for i in range(1, k + 1)]
                    if not ground.available() and valhalla.off_paths(mids):
                        p["unlinked"] = True          # (with a basemap, water and buildings were asked above)
                out.append(p)
                continue
            if p["kind"] not in ("raw", "recorded") or len(c) < 2:
                out.append(p)
                continue
            slow = s["mode"] in ("walk", "cycle") and ground.available()
            if slow and len(c) > 2:
                # Kept GPS that stays under one roof for twenty seconds is a watch drifting
                # indoors (or you, in a shop): those fixes go, and the step across is judged below.
                inside = [ground.indoors(x[0], x[1]) for x in c]
                keep = [True] * len(c)
                i = 1
                while i < len(c) - 1:
                    if not inside[i]:
                        i += 1
                        continue
                    j = i
                    while j + 1 < len(c) - 1 and inside[j + 1]:
                        j += 1
                    if c[j][2] - c[i][2] >= INDOOR_RUN_S:
                        keep[i:j + 1] = [False] * (j + 1 - i)
                    i = j + 1
                if not all(keep):
                    c = [x for x, k in zip(c, keep) if k]
                    p = {**p, "coords": c, "n_in": len(c), "km": round(length_m(c) / 1000.0, 4)}
            top = VMAX_KMH.get(s["mode"])
            if top and len(c) > 2:
                # R2: a single fix that goes out and back faster than anyone can move
                keep = [True] * len(c)
                for k in range(1, len(c) - 1):
                    l1 = haversine(c[k - 1][0], c[k - 1][1], c[k][0], c[k][1])
                    l2 = haversine(c[k][0], c[k][1], c[k + 1][0], c[k + 1][1])
                    if min(l1, l2) >= SPIKE_MIN_M and keep[k - 1] and \
                            haversine(c[k - 1][0], c[k - 1][1], c[k + 1][0], c[k + 1][1]) < 0.3 * min(l1, l2) and \
                            (l1 + l2) / max(1.0, c[k + 1][2] - c[k - 1][2]) * 3.6 > SPIKE_X * top:
                        keep[k] = False
                if not all(keep):
                    c = [x for x, kp in zip(c, keep) if kp]
                    p = {**p, "coords": c, "n_in": len(c), "km": round(length_m(c) / 1000.0, 4)}
            hop = [haversine(c[k][0], c[k][1], c[k + 1][0], c[k + 1][1]) for k in range(len(c) - 1)]
            usual = sorted(hop)[len(hop) // 2]
            cuts = [k for k in range(len(c) - 1)
                    if (hop[k] >= CUT_M and c[k + 1][2] - c[k][2] >= CUT_S)
                    or (len(hop) >= 10 and hop[k] >= max(CUT_HOP_M, CUT_HOPS * usual))
                    or (ground.available() and hop[k] >= BLOCK_MIN_M and ground.blocked(c[k][0], c[k][1], c[k + 1][0], c[k + 1][1]))
                    or (top and hop[k] >= IMPOSSIBLE_M
                        and hop[k] / max(1.0, c[k + 1][2] - c[k][2]) * 3.6 > IMPOSSIBLE_X * top)]
            if not cuts:
                out.append(p)
                continue
            start = 0
            for k in [*cuts, None]:
                part = c[start:] if k is None else c[start:k + 1]
                if part:
                    out.append({**p, "coords": part, "n_in": len(part), "km": round(length_m(part) / 1000.0, 4)})
                if k is not None:
                    hop = [c[k], c[k + 1]]
                    ends = [{"lat": x[0], "lon": x[1], "timestamp": x[2]} for x in hop]
                    f = fill(ends[0], [], ends[1], s["mode"]) if s["mode"] in VMAX_KMH else {"kind": "straight"}
                    if f["kind"] == "filled":
                        pc = _piece("filled", timed(f["coords"], hop[0][2], hop[1][2]), 0)
                        if f.get("via"):
                            pc["via"] = f["via"]
                    else:
                        pc = {"kind": "straight", "coords": hop, "n_in": 0, "km": round(length_m(hop) / 1000.0, 4), "unlinked": True}
                    pc["gap"] = [int(hop[0][2]), int(hop[1][2])]
                    pc["scatter"] = True
                    out.append(pc)
                    start = k + 1
        s["pieces"] = out


def finish(segments: list[dict[str, Any]]) -> None:
    for k, s in enumerate(segments):
        s["id"] = k
        coords = [c for p in s["pieces"] for c in p["coords"]]
        s["t0"] = int(round(coords[0][2])) if coords else 0
        s["t1"] = int(round(coords[-1][2])) if coords else 0
        km = {}
        for p in s["pieces"]:
            km[p["kind"]] = km.get(p["kind"], 0.0) + p["km"]
        total = sum(km.values())
        s["km"] = round(total, 3)
        s["provenance"] = {k: round(v / total, 3) for k, v in km.items()} if total > 0 else {}


# ---------------------------------------------------------------- stream
def stream(segments: list[dict[str, Any]], accuracy: float = 5.0) -> list[dict[str, Any]]:
    """One point list for Dawarich: strictly increasing whole seconds."""
    out: list[dict[str, Any]] = []
    for s in segments:
        for p in s["pieces"]:
            for lat, lon, ts, fix in p["coords"]:
                t = int(round(ts))
                if out:
                    q = out[-1]
                    if abs(q["lat"] - lat) < 1e-9 and abs(q["lon"] - lon) < 1e-9:
                        continue
                    if t <= q["timestamp"]:
                        if not fix:
                            continue
                        # A real fix wins over interpolated vertices before it.
                        while out and not out[-1]["_fix"] and out[-1]["timestamp"] >= t:
                            out.pop()
                        if out and out[-1]["timestamp"] >= t:
                            t = out[-1]["timestamp"] + 1
                    elif not fix:
                        dt = t - q["timestamp"]
                        if haversine(q["lat"], q["lon"], lat, lon) / dt * 3.6 > SYNTH_MAX_KMH:
                            continue
                out.append({"lat": lat, "lon": lon, "timestamp": t, "_fix": bool(fix),
                            "mode": p.get("mode") or s["mode"], "kind": p["kind"]})
    for p in out:
        p["inserted"] = not p.pop("_fix")
        p["accuracy"] = accuracy
    return out
