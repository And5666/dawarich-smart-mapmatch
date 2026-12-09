"""Engine entry point: one trip of raw fixes in, segments and a stream out."""
from __future__ import annotations

from typing import Any

from . import assemble, dry, ground, valhalla
from .clean import clean
from .geo import haversine
from .match import fit_score, match_segment
from .modes import label, runs, summary_speed
from .quality import between, deviations, path_km, percentile

ENGINE_VERSION = "2.13.8"
MODES = ("walk", "cycle", "drive", "train", "stay", "raw")
MOVING = ("walk", "cycle", "drive", "train")
NO_MAP_FRAC = 0.75   # share of sampled fixes with no map under them: the trip is abroad


FIT_EDGE = 0.08            # fit_score: 0.08 is 8% more fixes on the network, or 8 m closer
FIT_EDGE_SLOW = 0.25       # for a segment that never looked faster than a bike
RIDE_FAST_P90_KMH = 30.0
# Where the two profiles fit equally well, the roads each one used break the
# tie: a line through a cycleway or a footpath is not the car's. On ordinary
# streets both land on the same roads, so this says nothing there.
ROAD_CLASS_WEIGHT = 0.02
CYCLE_CLASSES = ("cycleway", "path", "track", "bridleway", "footway", "pedestrian", "steps")
NOT_DRIVE_CLASSES = ("cycleway", "footway", "path", "steps", "pedestrian", "bridleway")


def _class_score(mode: str, res: dict[str, Any]) -> float:
    """-1..1: how plausible the roads this mode landed on are for it."""
    kinds = [a["kind"] for a in (res.get("anchors") or []) if a]
    if not kinds:
        return 0.0
    if mode == "drive":
        return -sum(1 for k in kinds if any(w in k for w in NOT_DRIVE_CLASSES)) / len(kinds)
    if mode == "cycle":
        return sum(1 for k in kinds if any(w in k for w in CYCLE_CLASSES)) / len(kinds)
    return 0.0


def _choose_road(fixes: list[dict[str, Any]], mode: str) -> tuple[str, dict[str, Any]]:
    """Settle cycle-vs-drive by speed, and by fit where speed is ambiguous."""
    sp = summary_speed(fixes)
    # 2.13.0 also took a road speed held for a minute (modes.holds_driving_speed) or one Doppler reading
    # backed by the ground (modes.device_peak_kmh) as proof of a car. Not used here (2.13.1): on
    # a real history the only trip it changed was a mountain-bike ride whose
    # 2.8 km descent became a drive. A bike holds 40 km/h for a minute downhill.
    if mode == "cycle" and sp["p90"] > 45:
        mode = "drive"
    if mode == "drive" and sp["p90"] <= 40 and sp["median"] <= 30:
        alts = ("drive", "cycle")
    elif mode == "cycle":
        alts = ("cycle", "drive")
    else:
        alts = (mode,)
    # How much better the other mode must fit to win. Any ride on ordinary
    # streets fits the car network as well as the cycle network, often a
    # shade better, so a small difference says nothing: a ride that never
    # passed 30 km/h was being called a drive on it. Only a clear difference
    # counts (the track is on roads that mode cannot use), and a ride at
    # cycling speeds needs a clearer one still.
    edge = 0.03
    if mode == "cycle":
        edge = FIT_EDGE_SLOW if sp["p90"] < RIDE_FAST_P90_KMH else FIT_EDGE
    elif len(alts) > 1:
        edge = FIT_EDGE
    best = None
    for k, m in enumerate(alts):
        res = match_segment(fixes, m)
        sc = fit_score(fixes, res)
        if k == 0:
            sc += edge  # the speed-based label wins unless the other fits clearly better
        sc += ROAD_CLASS_WEIGHT * _class_score(m, res)   # only breaks near-ties
        if best is None or sc > best[0]:
            best = (sc, m, res)
    return best[1], best[2]


HOOK_EXTRA_M = 300.0     # the line is this much longer than the straight hop between two fixes
HOOK_RATIO = 1.8         # and this many times as long
HOOK_GAIN = 0.6          # leaving a fix out must take away this share of the extra
HOOK_MAX = 3             # per segment
HOOK_END_HOP_M = 300.0   # an end fix is only given up for a hop this short


def _unhook(fixes: list[dict[str, Any]], mode: str, res: dict[str, Any]
            ) -> tuple[list[dict[str, Any]], dict[str, Any], list[dict[str, Any]]]:
    """One fix a little off the road can pull the matched line round the
    block: up a side street and back, or to the far carriageway and round a
    roundabout (seen as 350-500 m loops on a straight main road). Where the
    line between two fixes is much longer than the hop, try the match again
    without one of them, the less accurate first, and keep that when the
    loop goes and the rest of the line stays as it was. The fix is reported
    as dropped ("hook"); nothing else is touched.

    Returns (fixes, match, dropped)."""
    dropped: list[dict[str, Any]] = []
    tried: set[int] = set()          # hops (by their first fix's time) that no dropped fix improved
    for _ in range(HOOK_MAX * 4):
        if len(dropped) >= HOOK_MAX:
            break
        anchors = res["anchors"]
        n = len(fixes)
        found = None
        for k in range(0, n - 1):
            if fixes[k]["timestamp"] in tried:
                continue
            a0, a1 = anchors[k], anchors[k + 1]
            if not a0 or not a1 or a0["piece"] != a1["piece"]:
                continue
            line = a1["arc"] - a0["arc"]
            hop = haversine(fixes[k]["lat"], fixes[k]["lon"], fixes[k + 1]["lat"], fixes[k + 1]["lon"])
            if line - hop >= HOOK_EXTRA_M and line >= HOOK_RATIO * max(hop, 30.0):
                found = (k, line - hop, hop)
                break
        if found is None:
            break
        k, extra, hop = found
        tried.add(fixes[k]["timestamp"])
        total = sum(1 for a in anchors if a)

        def attempt(x: int) -> dict[str, Any] | None:
            try:
                new = match_segment(fixes[:x] + fixes[x + 1:], mode)
            except valhalla.ValhallaDown:
                raise
            except Exception:  # noqa: BLE001 - no better match, keep what we have
                return None
            return new if sum(1 for a in new["anchors"] if a) >= total - 1 else None

        def take(x: int, new: dict[str, Any]) -> None:
            nonlocal fixes, res
            fixes[x]["_drop"] = "hook"
            dropped.append(fixes[x])
            fixes, res = fixes[:x] + fixes[x + 1:], {**new, "profile": new.get("profile", res.get("profile"))}

        if k == 0 or k == n - 2:
            # The first or last hop of the segment (setting off, arriving). The end fix has no
            # neighbour beyond it to hold the line, so it is the one on the wrong road. Without it
            # the segment ends one fix earlier, and the short seam to the stop beside it is left
            # to the gap filler, which draws a short hop straight when every route goes round.
            if n < 4 or hop > HOOK_END_HOP_M:
                continue
            x = 0 if k == 0 else n - 1
            new = attempt(x)
            if new is not None:
                take(x, new)
            continue
        before = _span(anchors, k - 1, k + 2)
        if before is None:
            continue
        for x in sorted((k, k + 1), key=lambda i: -(fixes[i].get("accuracy") or 20.0)):
            new = attempt(x)
            # The two neighbours sit one place nearer each other in the trial.
            after = _span(new["anchors"], k - 1, k + 1) if new is not None else None
            if after is not None and after <= before - HOOK_GAIN * extra:
                take(x, new)
                break
    return fixes, res, dropped


DETOUR_MIN_S = 20         # judged between two fixes at least this far apart in time
DETOUR_MAX_S = 120        # and at most this
DETOUR_RATIO = 1.25       # the line between them this many times the hop between them
DETOUR_EXTRA_M = 20.0     # plus this
DETOUR_WALK_KMH = 8.5     # and faster than this to walk in the time
DETOUR_PACE = 1.5         # or this many times the walk's own usual pace, whichever is more
DETOUR_RUN = 3            # fixes left out together at most
DETOUR_DRAWN = 1.3        # a loop is drawn when it is at most this many times the way through the fixes (assemble)
DETOUR_KEEP_M = 15.0      # a kept fix may end up this far from the new line (or 1.5x its accuracy)
DETOUR_MAX = 4            # fixes left out per segment at most
DETOUR_TRIES = 24         # matches tried per segment at most


def _undetour(fixes: list[dict[str, Any]], mode: str, res: dict[str, Any]
              ) -> tuple[list[dict[str, Any]], dict[str, Any], list[dict[str, Any]]]:
    """A walk matched round a block it never went round: the line between two fixes is
    longer than the way between them and longer than anyone could have walked in the time
    (a walk up one street matched down the next one and back, 168 m in 80 s). Some
    fixes in between were reflected off the buildings, so the match is tried again
    without them: the fewest, in a run of up to three, that make the line one that could
    have been walked. They are reported as dropped ("detour"). _unhook does this for 300 m
    loops at any speed; this is the walking-pace one, judged by time."""
    if mode != "walk":
        return fixes, res, []
    pace = assemble.usual_kmh(fixes) or 5.0
    cap = max(DETOUR_WALK_KMH, DETOUR_PACE * pace)
    dropped: list[dict[str, Any]] = []
    tries = 0
    done: set[tuple[int, int]] = set()

    def worst(anchors: list[dict[str, Any] | None], fx: list[dict[str, Any]]) -> tuple[int, int, float, float] | None:
        """(i, j, line, allowed) of the window most over, or None."""
        best = None
        for i in range(len(fx)):
            for j in range(i + 2, len(fx)):
                dt = fx[j]["timestamp"] - fx[i]["timestamp"]
                if dt < DETOUR_MIN_S:
                    continue
                if dt > DETOUR_MAX_S:
                    break
                line = _span(anchors, i, j)
                if line is None:
                    continue
                hop = haversine(fx[i]["lat"], fx[i]["lon"], fx[j]["lat"], fx[j]["lon"])
                allowed = max(DETOUR_RATIO * hop + DETOUR_EXTRA_M, cap / 3.6 * dt)
                if line <= allowed:
                    continue
                # Only a loop that would be drawn: one that follows the fixes round it. A line much
                # longer than the way through the fixes is refused when the pieces are made (and the
                # fixes drawn instead), so it is no reason to leave a fix out.
                path = sum(haversine(p["lat"], p["lon"], q["lat"], q["lon"]) for p, q in zip(fx[i:j], fx[i + 1:j + 1]))
                if line > DETOUR_DRAWN * path + DETOUR_EXTRA_M:
                    continue
                if best is None or line - allowed > best[2] - best[3]:
                    best = (i, j, line, allowed)
        return best

    def near(anchors: list[dict[str, Any] | None], fx: list[dict[str, Any]], k: int) -> float:
        a = anchors[k]
        return a["dist"] if a else 1e9

    while len(dropped) < DETOUR_MAX and tries < DETOUR_TRIES:
        w = worst(res["anchors"], fixes)
        if w is None:
            break
        i, j, line, allowed = w
        key = (fixes[i]["timestamp"], fixes[j]["timestamp"])
        if key in done:
            break
        done.add(key)
        total = sum(1 for a in res["anchors"] if a)
        found = None
        for size in range(1, DETOUR_RUN + 1):
            for x in range(i + 1, j - size + 1):
                if tries >= DETOUR_TRIES:
                    break
                tries += 1
                trial = fixes[:x] + fixes[x + size:]
                try:
                    new = match_segment(trial, mode)
                except valhalla.ValhallaDown:
                    raise
                except Exception:  # noqa: BLE001 - no better match: keep what we have
                    continue
                if sum(1 for a in new["anchors"] if a) < total - size:
                    continue
                # The fixes kept in the window stay on the line: as close as they were, or close
                # enough to be believed. Leaving one out must not throw the line off the rest.
                if any(near(new["anchors"], trial, y if y < x else y - size) >
                       max(DETOUR_KEEP_M, 1.5 * (fixes[y].get("accuracy") or 20.0), near(res["anchors"], fixes, y) + 5.0)
                       for y in range(i, j + 1) if not x <= y < x + size):
                    continue
                got = _span(new["anchors"], i, j - size)
                if got is not None and got <= allowed and (found is None or got < found[0]):
                    found = (got, x, size, new)
            if found:
                break            # the fewest fixes that do it
        if not found:
            continue
        _, x, size, new = found
        for p in fixes[x:x + size]:
            p["_drop"] = "detour"
            dropped.append(p)
        fixes = fixes[:x] + fixes[x + size:]
        res = {**new, "profile": new.get("profile", res.get("profile"))}
    return fixes, res, dropped


def _span(anchors: list[dict[str, Any] | None], i: int, j: int) -> float | None:
    """Length of matched line from fix i to fix j, when it is one unbroken piece."""
    if i < 0 or j >= len(anchors):
        return None
    a, b = anchors[i], anchors[j]
    if not a or not b or a["piece"] != b["piece"]:
        return None
    return b["arc"] - a["arc"]


def _rail_wins(fixes: list[dict[str, Any]], rail_res: dict[str, Any]) -> bool:
    """A train must fit the railway better than a road beside it."""
    got = [a for a in rail_res["anchors"] if a]
    cov = len(got) / max(1, len(fixes))
    if cov < 0.5:
        return False
    rail_med = sorted(a["dist"] for a in got)[len(got) // 2]
    road = match_segment(fixes, "drive")
    rgot = [a for a in road["anchors"] if a]
    if not rgot:
        # No road to compare with (no map here): only a journey that keeps to
        # the railway almost all the way is a train.
        return cov >= 0.8
    road_cov = len(rgot) / len(fixes)
    road_med = sorted(a["dist"] for a in rgot)[len(rgot) // 2]
    return not (road_cov > cov + 0.2 or road_med + 8.0 < rail_med)


def match_trip(points: list[dict[str, Any]], overrides: list[dict[str, Any]] | None = None,
               options: dict[str, Any] | None = None) -> dict[str, Any]:
    """Match one trip.

    overrides: [{"t0", "t1", "mode"}] with mode in MODES; fixes in the range
    are forced to that mode. options: {"strength": "fill" | "strict"},
    {"keep_gaps": [[t0, t1], ...]} for holes that must stay as recorded, and
    {"force_route": bool, "force_gaps": [...]} for holes the user insists on
    routing even though the plausibility gate would refuse them,
    {"route_gaps": [...]} for holes to route (with the usual checks) in a trip
    that otherwise keeps its gaps, and
    {"snap_recorded": bool} to match detailed tracks instead of keeping them,
    and {"match_modes": [...]} for the modes snapped to the map at all: parts
    in any other mode keep their GPS exactly as recorded, unless the user set
    that part's mode by hand.
    """
    opts = {"strength": "fill", **(options or {})}
    strength = opts["strength"]
    keep_ranges = [tuple(sorted((int(a), int(b)))) for a, b in (opts.get("keep_gaps") or [])]
    force_ranges = [tuple(sorted((int(a), int(b)))) for a, b in (opts.get("force_gaps") or [])]
    route_ranges = [tuple(sorted((int(a), int(b)))) for a, b in (opts.get("route_gaps") or [])]
    force_all = bool(opts.get("force_route"))
    # Detailed tracks (a watch, a bike computer) are kept as recorded unless
    # the trip asks for them to be snapped to the map anyway.
    snap = bool(opts.get("snap_recorded"))
    match_modes = set(MOVING if opts.get("match_modes") is None else opts["match_modes"])

    def left_alone(mode: str, by_hand: bool) -> bool:
        return mode in MOVING and mode not in match_modes and not by_hand

    def keep_gap(t0: int, t1: int) -> bool:
        lo, hi = (t0, t1) if t0 <= t1 else (t1, t0)
        return any(lo <= r1 and r0 <= hi for r0, r1 in keep_ranges)

    def force_gap(t0: int, t1: int) -> bool | str:
        """True: route it past the plausibility gate. "route": route it, with
        the usual checks, even where the trip keeps its gaps. False: no say."""
        if force_all:
            return True
        lo, hi = (t0, t1) if t0 <= t1 else (t1, t0)
        if any(lo <= r1 and r0 <= hi for r0, r1 in force_ranges):
            return True
        return "route" if any(lo <= r1 and r0 <= hi for r0, r1 in route_ranges) else False
    fixes, dropped = clean(points, jitter=True)
    if fixes and opts.get("stops"):
        fixes, across = _reachable(fixes, opts["stops"], points[0]["timestamp"], points[-1]["timestamp"])
        dropped = sorted(dropped + across, key=lambda p: p["timestamp"])
    if not fixes:
        return {"segments": [], "stream": [], "dropped": dropped, "quality": {},
                "engine_version": ENGINE_VERSION}
    labels, forced, keys = label(fixes, overrides)
    # A trip logged in fine detail is left as recorded, unless it has a train
    # ride with nothing recorded on the way (a watch paused at one station
    # and started again at another): that hole is a 17 km straight line as
    # recorded, and belongs on the railway. The detailed parts either side
    # are still kept point for point, each judged on its own below.
    train_hole = any(k.startswith("auto:train") for k in keys)
    # Kept point for point does not mean kept blindly: the holes in it are routed or
    # left unconnected, and a stop is one dot, like in any other trip. Only when
    # nothing of that kind was found is the trip reported as "kept as recorded".
    whole = not snap and not train_hole and assemble.precise(fixes)
    moving = [(labels[i], any(forced[i:j])) for _, i, j in runs(keys) if labels[i] in MOVING]
    if moving and all(left_alone(m, f) for m, f in moving):
        # Nothing in this trip is a mode that gets matched.
        return _as_recorded(fixes, dropped, labels, forced, keys, "modes")
    # Somewhere the map server has no map for (another country): nothing can
    # be matched, so the GPS stays as recorded rather than "needing a look".
    no_map = valhalla.uncovered(fixes)
    trains = any(labels[i] == "train" for _, i, j in runs(keys))
    if no_map is not None and no_map >= NO_MAP_FRAC and not trains:
        return _as_recorded(fixes, dropped, labels, forced, keys, "no_map", no_map)
    # A trip logged partly on a watch and partly on a phone: each part is
    # judged on its own, so the watch part is kept and the phone part matched.
    dense = assemble.dense_blocks(fixes)
    detailed = assemble.detailed_fixes(fixes)
    # (A train ride found across a hole is one run whatever was logged either side of it.)
    keys = [k if forced[i] or k.startswith("auto:") else f"{k}|{'d' if dense[i] else 's'}" for i, k in enumerate(keys)]

    segments: list[dict[str, Any]] = []
    hooked: list[dict[str, Any]] = []
    for key, i, j in runs(keys):
        mode = labels[i]
        seg_fixes = fixes[i:j]
        is_forced = any(forced[i:j])
        profile = None
        if mode not in ("stay", "raw") and len(seg_fixes) == 1 and not is_forced:
            # A lone fix between stays: a waypoint of the seam, not a segment.
            segments.append({"mode": mode, "forced": False, "profile": None, "n_fixes": 1,
                             "pieces": [], "via": seg_fixes, "key": key})
            continue
        if mode == "stay":
            # One dot, however it was logged. A watch left running in a shop draws a
            # tangle a hundred metres wide: where the stop was is its middle.
            pieces = assemble.stay_pieces(seg_fixes)
        elif mode == "raw":
            pieces = assemble.raw_pieces(seg_fixes)
        elif left_alone(mode, is_forced):
            # A mode the user doesn't want matched: its GPS stays as recorded.
            profile = "kept"
            pieces = [assemble._piece("recorded", [[p["lat"], p["lon"], p["timestamp"], 1] for p in seg_fixes],
                                      len(seg_fixes))]
        elif mode != "train" and not snap and (whole or all(detailed[i:j]) or assemble.precise(seg_fixes)):
            # Already a better line than the map would give: keep it.
            profile = "recorded"
            pieces = assemble.recorded_pieces(seg_fixes, mode, strength, keep_gap, force_gap)
        else:
            if mode == "train":
                res = match_segment(seg_fixes, "train")
                if not is_forced and not key.startswith("auto:") and not _rail_wins(seg_fixes, res):
                    mode = "drive" if summary_speed(seg_fixes)["median"] > 25 else "walk"
                    mode, res = _choose_road(seg_fixes, mode)
            elif is_forced:
                res = match_segment(seg_fixes, mode)
            else:
                mode, res = _choose_road(seg_fixes, mode)
            if mode != "train":
                seg_fixes, res, off = _unhook(seg_fixes, mode, res)
                hooked.extend(off)
                seg_fixes, res, off = _undetour(seg_fixes, mode, res)
                hooked.extend(off)
            profile = res.get("profile")
            pieces = assemble.road_pieces(seg_fixes, mode, res, strength, keep_gap, force_gap)
        segments.append({"mode": mode, "forced": is_forced, "profile": profile,
                         "n_fixes": j - i, "pieces": pieces, "key": key if is_forced else None})

    segments = assemble.connect(segments, strength, keep_gap, force_gap)
    segments = assemble.merge_same_mode(segments)
    assemble.unlink(segments)
    _to_stops(segments, opts.get("stops"))
    # Nothing drawn runs over water but on a bridge or in a tunnel: routed round it, or not drawn.
    dry.keep_off_water(segments, fixes)
    assemble.finish(segments)
    out = assemble.stream(segments)
    if hooked:
        gone = {id(p) for p in hooked}
        fixes = [p for p in fixes if id(p) not in gone]
        dropped = sorted(dropped + hooked, key=lambda p: p["timestamp"])
    q = {**quality(fixes, segments, out), **({"no_map_frac": round(no_map, 3)} if no_map else {})}
    if whole and all(p["kind"] in ("recorded", "join") for s in segments for p in s["pieces"]):
        q["as_recorded"] = True          # nothing in it needed cleaning: Dawarich already has it right
        q["kept_because"] = "detailed"
    return {
        "segments": segments,
        "stream": out,
        "dropped": [{k: p.get(k) for k in ("lat", "lon", "timestamp", "accuracy", "_drop")} for p in dropped],
        "quality": q,
        "engine_version": ENGINE_VERSION,
    }


STOP_LINK_MIN_M = 15.0     # the line already starts at the stop
STOP_LINK_MAX_M = 400.0    # further than this, how the stop was left for the line to the line is not guessed
STOP_LINK_RATIO = 2.0      # a way to the stop this many times the straight distance (+ STOP_LINK_SLACK_M) is no way:
STOP_LINK_SLACK_M = 50.0   # (3x + 100 m drew a 16 m step as a 143 m loop round the block, seen on real data)
STOP_LINK_VEH_RATIO = 3.0  # on the road a way this many times the straight distance (+ STOP_LINK_VEH_SLACK_M) is no way:
STOP_LINK_VEH_SLACK_M = 100.0  # a one-way system or a roundabout is normal; a footpath between two roads is not


REACH_WINDOW_S = 300       # only the first (last) 5 min of a trip are checked against its stop
REACH_MPS = 3.0            # nobody leaving a stop on foot gets further along a dry way than this, + REACH_SLACK_M
REACH_SLACK_M = 80.0
REACH_TRIES = 15
REACH_MIN_LEFT = 10        # set fixes aside only when this many are left to draw: a 3-fix trip keeps what it has
REACH_RATIO = 4.0          # and the dry way is this many times the straight line + REACH_RATIO_SLACK_M, and the straight
REACH_RATIO_SLACK_M = 100.0  # line crosses water: not round a block (a front door off the mapped paths is round a block)


def _dry_way(a: tuple[float, float], b: tuple[float, float],
             profile: str = "pedestrian") -> list[tuple[float, float]] | None:
    """The way from a to b by `profile` on the map, round water (as dry does), or None."""
    avoid: list = []
    for _ in range(dry.TRIES):
        r = valhalla.route([{"lat": a[0], "lon": a[1]}, {"lat": b[0], "lon": b[1]}], profile, avoid=avoid or None)
        if not r or len(r["shape"]) < 2:
            return None
        cand = [a, *r["shape"], b]
        wet = dry.crossings(cand) if ground.available() else []
        if not wet:
            return cand
        more = [box for lo, hi in wet for box in dry._strip(cand, lo, hi)]
        if not more:
            return None
        avoid += more
    return None


def _dry_walk(a: tuple[float, float], b: tuple[float, float]) -> list[tuple[float, float]] | None:
    """The walking way from a to b (the join's first steps, and the reachability check)."""
    return _dry_way(a, b, "pedestrian")


def _link_profile(mode: str) -> tuple[str, float, float]:
    """How the line is joined to the stop. A car is never given a pedestrian route, however short the link: the
    route to the stop follows the roads, or the straight step does when no road fits (engine 2.13.0's rule, which
    the stop links had gone around; engine 2.13.4). A bike follows its own ways; only a walk uses the footpaths."""
    if mode == "drive":
        return "auto", STOP_LINK_VEH_RATIO, STOP_LINK_VEH_SLACK_M
    if mode == "cycle":
        return "bicycle", STOP_LINK_VEH_RATIO, STOP_LINK_VEH_SLACK_M
    return "pedestrian", STOP_LINK_RATIO, STOP_LINK_SLACK_M


def _length(line: list[Any]) -> float:
    return sum(haversine(p[0], p[1], q[0], q[1]) for p, q in zip(line, line[1:]))


def _reachable(fixes: list[dict[str, Any]], stops: dict[str, Any], t_left: float,
               t_arrived: float) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Set aside the first (last) fixes of a trip that could not have been reached from the stop it leaves (reaches)
    in the time: the dry way to them is much longer than the straight line (across water, a railway) and longer than
    a walk could cover since leaving. Seen leaving a building on a harbour: the first fixes sat 40-55 m across the
    water (the phone said 9-13 m); the dry way to them was 717 m, 60-90 s after leaving. They go only when a later
    fix in the window can be reached; the line is then joined to that one (_to_stops)."""
    gone: list[dict[str, Any]] = []
    for end in ("start", "end"):
        at = stops.get(end)
        if not at or not fixes:
            continue
        seq = fixes if end == "start" else fixes[::-1]
        t_stop = t_left if end == "start" else t_arrived
        bad = 0
        for k, p in enumerate(seq[:REACH_TRIES]):
            dt = abs(p["timestamp"] - t_stop)
            if dt > REACH_WINDOW_S:
                break
            chord = haversine(at[0], at[1], p["lat"], p["lon"])
            if chord < 15.0:
                break
            way = _dry_walk((at[0], at[1]), (p["lat"], p["lon"])) if end == "start" else \
                _dry_walk((p["lat"], p["lon"]), (at[0], at[1]))
            if way is None:
                break                               # no way known: nothing to judge by
            length = _length(way)
            across = ground.available() and bool(dry.crossings([(at[0], at[1]), (p["lat"], p["lon"])]))
            if across and length > REACH_MPS * dt + REACH_SLACK_M and length > REACH_RATIO * chord + REACH_RATIO_SLACK_M:
                bad = k + 1
                continue
            if bad and len(seq) - bad >= REACH_MIN_LEFT:
                out = seq[bad:]
                for q in seq[:bad]:
                    q["_drop"] = "across"
                    gone.append(q)
                fixes = out if end == "start" else out[::-1]
            break
    return fixes, gone


def _out_of(at: tuple[float, float], towards: tuple[float, float], step: float = 2.0) -> tuple[float, float] | None:
    """Where the straight line from `at` towards `towards` leaves the building `at` is in (`at` itself when it is
    outdoors); None when it never gets out before `towards`."""
    if not ground.available() or not ground.indoors(at[0], at[1]):
        return at
    d = haversine(at[0], at[1], towards[0], towards[1])
    n = max(1, int(d // step))
    for i in range(1, n + 1):
        q = (at[0] + (towards[0] - at[0]) * i / n, at[1] + (towards[1] - at[1]) * i / n)
        if not ground.indoors(q[0], q[1]):
            return q
    return None


def _to_stops(segments: list[dict[str, Any]], stops: dict[str, Any] | None) -> None:
    """Join the line to the places the trip starts and ends at (options["stops"] = {"start": [lat, lon],
    "end": [lat, lon]}, the dots of the stays either side). The line starts where the fixes start moving, often
    out of the door and down the street, so on the map it began 30-300 m from the dot and looked cut off (a walk
    from a building began halfway down the next street). The join is a way on the map: on the trip's own roads for
    a car or a bike (engine 2.13.0: a car is never given a pedestrian route), on foot for a walk; or a straight
    step when nothing is in the way, drawn like any line; nothing when neither fits."""
    if not stops:
        return
    drawn = [(s, p) for s in segments for p in s["pieces"]
             if p["kind"] != "stay" and not p.get("unlinked") and len(p["coords"]) >= 2]
    if not drawn:
        return
    for end in ("start", "end"):
        at = stops.get(end)
        if not at:
            continue
        seg, piece = drawn[0] if end == "start" else drawn[-1]
        if seg["mode"] in ("train", "flight"):
            continue
        c = piece["coords"][0] if end == "start" else piece["coords"][-1]
        chord = haversine(at[0], at[1], c[0], c[1])
        if not STOP_LINK_MIN_M <= chord <= STOP_LINK_MAX_M:
            continue
        # The dot is usually inside the building the stop was in: it is left the shortest way, so the join may cross
        # that building; only what lies beyond its door (other buildings, water) is in the way. (Before 2.13.3 the
        # dot's own roof blocked every straight step, and the router's way out of it went round the block: on
        # real data 13 lines stopped 40-170 m short of their stop.)
        dot, to = (at[0], at[1]), (c[0], c[1])
        profile, ratio, slack = _link_profile(seg["mode"])
        shape = None
        way = _dry_way(dot, to, profile)              # 1. a way from the dot itself, on the trip's own profile
        if way is not None and _length(way) <= ratio * chord + slack:
            shape = way
        door = _out_of(dot, to) if shape is None else None
        if door is not None and door != dot:          # 2. out of its building, then a way on the same profile
            leg = _dry_way(door, to, profile)
            if leg is not None and _length(leg) <= ratio * haversine(door[0], door[1], to[0], to[1]) + slack:
                shape = [dot, *leg]
        start = door if door is not None else dot     # no way out before the fix: the fix is still under its roof
        if shape is None and not ground.blocked(start[0], start[1], to[0], to[1]) and \
                not (ground.available() and dry.crossings([start, to])):
            shape = [dot, to]                         # 3. a straight step (through its own building only)
        if shape is not None and end == "end":
            shape = shape[::-1]
        if shape is None:
            continue
        km = sum(haversine(p[0], p[1], q[0], q[1]) for p, q in zip(shape, shape[1:])) / 1000.0
        link = {"kind": "join", "link": "stop", "coords": [[la, lo, c[2], 0] for la, lo in shape], "n_in": 0,
                "km": round(km, 4)}
        if end == "start":
            seg["pieces"].insert(seg["pieces"].index(piece), link)
        else:
            seg["pieces"].insert(seg["pieces"].index(piece) + 1, link)


def _as_recorded(fixes: list[dict[str, Any]], dropped: list[dict[str, Any]], labels: list[str],
                 forced: list[bool], keys: list[str], why: str, no_map: float | None = None) -> dict[str, Any]:
    """A whole trip logged in fine detail (why="detailed"), made only of
    modes the user doesn't match (why="modes"), or where the map server has
    no map (why="no_map") is left exactly as recorded:
    every fix stays, stops and holes included. Only the modes are worked out,
    for the record; the portal does not change such a trip in Dawarich."""
    rs = runs(keys)
    segments = []
    dot = False
    for k, (key, i, j) in enumerate(rs):
        if labels[i] == "stay" and j - i > 1:
            # A stop is one dot here too: it needs no map, and its scatter is not a route.
            segments.append({"mode": "stay", "forced": any(forced[i:j]), "profile": None, "n_fixes": j - i,
                             "key": key if any(forced[i:j]) else None, "pieces": assemble.stay_pieces(fixes[i:j])})
            dot = True
            continue
        # Each part runs on to the first fix of the next, so the line is unbroken.
        part = fixes[i:j + 1] if k + 1 < len(rs) else fixes[i:j]
        coords = [[p["lat"], p["lon"], p["timestamp"], 1] for p in part]
        segments.append({"mode": labels[i], "forced": any(forced[i:j]),
                         "profile": "recorded" if why == "detailed" else "kept",
                         "n_fixes": j - i, "key": key if any(forced[i:j]) else None,
                         "pieces": [assemble._piece("recorded", coords, j - i)]})
    segments = assemble.merge_same_mode(segments)
    assemble.unlink(segments)
    dry.keep_off_water(segments, fixes)       # (a hole unlink routed is the engine's line, kept GPS or not)
    assemble.finish(segments)
    out = assemble.stream(segments)
    q = quality(fixes, segments, out)
    # Reported as kept only when nothing in it was tidied: a stop drawn as a dot or a
    # hole left unconnected is a change the portal shows and can push.
    q["as_recorded"] = not dot and not any(p.get("unlinked") or p["kind"] != "recorded" for s in segments for p in s["pieces"])
    q["kept_because"] = why
    if no_map is not None:
        q["no_map_frac"] = round(no_map, 3)
    return {
        "segments": segments,
        "stream": out,
        "dropped": [{k: p.get(k) for k in ("lat", "lon", "timestamp", "accuracy", "_drop")} for p in dropped],
        "quality": q,
        "engine_version": ENGINE_VERSION,
    }


SPARSE_HOP_M = 200.0


def _unsure_km(segments: list[dict[str, Any]]) -> float:
    total = 0.0
    for s in segments:
        for p in s["pieces"]:
            c = p["coords"]
            if p["kind"] == "straight":
                total += p["km"]
            elif p["kind"] == "raw":
                total += sum(d for d in (haversine(x[0], x[1], y[0], y[1]) for x, y in zip(c, c[1:])) if d > SPARSE_HOP_M) / 1000.0
    return total


def quality(fixes: list[dict[str, Any]], segments: list[dict[str, Any]],
            out: list[dict[str, Any]]) -> dict[str, Any]:
    km: dict[str, float] = {}
    holes = 0.0
    for s in segments:
        for p in s["pieces"]:
            km[p["kind"]] = km.get(p["kind"], 0.0) + p["km"]
            if p.get("unlinked"):
                holes += p["km"]            # not drawn: nothing is known about the way
    moving = sum(v for k, v in km.items() if k != "stay")
    # How far the fixes lie from the line, where there is a line: a stop is one dot, and
    # the fixes scattered round it are not points the route missed.
    stops = [(s["pieces"][0]["coords"][0][2], s["pieces"][-1]["coords"][-1][2]) for s in segments
             if s["mode"] == "stay" and s["pieces"] and s["pieces"][0]["coords"]]
    # Nor are fixes the line does not claim to follow: set aside as scatter, or inside a
    # stretch left unconnected or drawn as a plain line (that doubt is unsure_frac's to count).
    stops += [(p["coords"][0][2], p["coords"][-1][2]) for s in segments for p in s["pieces"]
              if len(p["coords"]) >= 2 and (p.get("scatter") or p.get("unlinked") or p["kind"] == "straight")]
    errs = deviations([p for p in fixes if not any(a < p["timestamp"] < b for a, b in stops)], out)
    raw_km = path_km(fixes)
    return {
        "raw_km": round(raw_km, 3),
        "km": round(path_km(out), 3),
        "unlinked_km": round(holes, 3),
        "matched_frac": round(km.get("matched", 0.0) / moving, 3) if moving else 0.0,
        "recorded_frac": round(km.get("recorded", 0.0) / moving, 3) if moving else 0.0,
        "filled_frac": round(km.get("filled", 0.0) / moving, 3) if moving else 0.0,
        "raw_frac": round((km.get("raw", 0.0) + km.get("straight", 0.0)) / moving, 3) if moving else 0.0,
        # The part of that which is a guess: a straight line across a hole, or kept GPS whose fixes are
        # so far apart that it is straight lines too. GPS kept point for point along a path the map
        # does not have is where you were, not a doubt about the match.
        "unsure_frac": round(min(1.0, _unsure_km(segments) / moving), 3) if moving else 0.0,
        "p50": round(percentile(errs, 0.5), 1),
        "p95": round(percentile(errs, 0.95), 1),
        "segments": len(segments),
        **between(fixes, segments),
    }
