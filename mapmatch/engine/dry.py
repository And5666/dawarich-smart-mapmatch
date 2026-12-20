"""No line the engine draws runs over water, except on a bridge or through a tunnel.

The map-matcher and the router follow ways, and OpenStreetMap has ways on the water:
floating pontoons are footways and steps, a ferry is a line across a harbour. A walk round
the head of a dock came out drawn across it, on a pontoon nobody can cross (engine 2.13.0:
five trips at a harbour inlet). The basemap knows where the water
is (ground.py), so every piece the engine made up (matched, routed, or a plain line between
two fixes) is measured against it once the trip is assembled. Where a stretch of it is on
the water for more than WET_ALLOW_M (GPS wobble at a quay edge, a line clipping a corner of
a dock), that stretch is routed again from the dry line either side, with the ways under the
wet stretch ruled out, and taken only if the new route is dry and fits the fixes and the
time like any other route (fill._plausible). Failing that, a short hop with dry ground straight
across is drawn as a plain line; otherwise the stretch is left unconnected: not drawn, still
counted as distance, offered in the editor as a gap. Water within ground.EDGE_M of the bank
does not count: paths along a river are drawn a metre or two inside it.

GPS kept as recorded is not touched here: a run of fixes out on the water is a boat (clean
drops lone fixes on the water), and its steps across water are cut in assemble.unlink. Train
lines follow the rails, which cross water on bridges the basemap may draw a few metres off.
"""
from __future__ import annotations

import math
from typing import Any

from . import ground, valhalla
from .assemble import _piece, timed
from .fill import OPEN_M, PROFILE, SHORT_GAP_M, TRAIL_MODES, TYPICAL_KMH, VMAX_KMH, _plausible, _through, _way_round
from .geo import haversine

# How much water a drawn line may cross, from 598 real trips: past the water's edge (ground.EDGE_M, 3 m) the
# paths along banks (a river, a cut) reach 4 m at most; every line over a pontoon at a harbour inlet 11.6 m
# or more.
WET_ALLOW_M = 8.0        # a drawn line may run this far over water (beyond the edge) in one crossing
JOIN_GAP_M = 40.0        # wet stretches closer than this along the line are one crossing
ANCHOR_M = 15.0          # the new route starts and ends this far back on the dry line
SNAP_M = 3.0             # ...at the vertex there, if one is this close
TRIM_M = 2.0             # the ways ruled out are those under the wet stretch, not the quay at either end of it
HALF_W_M = 3.0           # half-width of the strip of ruled-out ground along the wet stretch
TRIES = 3                # routes per crossing: each new wet stretch is ruled out too
KINDS = ("matched", "filled", "join", "straight")


def _eligible(p: dict[str, Any], seg_mode: str) -> bool:
    mode = p.get("mode") or seg_mode
    return (p["kind"] in KINDS and mode in PROFILE and not p.get("unlinked") and not p.get("kept")
            and len(p["coords"]) >= 2)


def _cum(coords: list[Any]) -> list[float]:
    out = [0.0]
    for a, b in zip(coords, coords[1:]):
        out.append(out[-1] + haversine(a[0], a[1], b[0], b[1]))
    return out


def _at(coords: list[Any], cum: list[float], arc: float) -> tuple[float, float]:
    k = 0
    while k < len(cum) - 2 and cum[k + 1] < arc:
        k += 1
    span = cum[k + 1] - cum[k]
    f = 0.0 if span <= 0 else max(0.0, min(1.0, (arc - cum[k]) / span))
    return (coords[k][0] + (coords[k + 1][0] - coords[k][0]) * f, coords[k][1] + (coords[k + 1][1] - coords[k][1]) * f)


def _strip(line: list[Any], lo: float, hi: float) -> list[list[tuple[float, float]]]:
    """Small boxes along line[lo..hi] (metres along it): the ground whose ways are ruled out."""
    cum = _cum(line)
    lo, hi = lo + TRIM_M, hi - TRIM_M
    if hi <= lo:
        return []
    n = max(1, int(math.ceil((hi - lo) / 5.0)))
    pts = [_at(line, cum, lo + (hi - lo) * i / n) for i in range(n + 1)]
    boxes = []
    for a, b in zip(pts, pts[1:]):
        kx = 111320.0 * math.cos(math.radians(a[0]))
        dx, dy = (b[1] - a[1]) * kx, (b[0] - a[0]) * 110540.0
        d = math.hypot(dx, dy) or 1.0
        nx, ny = -dy / d * HALF_W_M, dx / d * HALF_W_M       # across the line
        ex, ey = dx / d * 0.5, dy / d * 0.5                   # a little along it, so the boxes overlap
        corners = [(-ex + nx, -ey + ny), (dx + ex + nx, dy + ey + ny), (dx + ex - nx, dy + ey - ny), (-ex - nx, -ey - ny)]
        ring = [(a[0] + cy / 110540.0, a[1] + cx / kx) for cx, cy in corners]
        boxes.append(ring + [ring[0]])
    return boxes


def crossings(coords: list[Any]) -> list[tuple[float, float]]:
    """The stretches of a line over water longer than WET_ALLOW_M, in metres along it (near ones joined)."""
    runs = ground.wet_runs(coords)
    out: list[list[float]] = []
    for a, b in runs:
        if out and a - out[-1][1] <= JOIN_GAP_M:
            out[-1][1] = b
        else:
            out.append([a, b])
    # Judged by the metres actually over water: two wet corners 30 m apart are not a 40 m crossing.
    return [(a, b) for a, b in out if sum(min(y, b) - max(x, a) for x, y in runs if x < b and y > a) > WET_ALLOW_M]


def wet_m(coords: list[Any]) -> float:
    """The longest stretch of the line over water, after nearby ones are joined (0 when none is over the allowance)."""
    return max((sum(min(y, b) - max(x, a) for x, y in ground.wet_runs(coords) if x < b and y > a)
                for a, b in crossings(coords)), default=0.0)


def _route(a: dict[str, Any], mids: list[dict[str, Any]], b: dict[str, Any], mode: str,
           avoid: list[list[tuple[float, float]]]) -> list[tuple[float, float]] | None:
    """A dry way from a to b that fits the fixes and the time, or None."""
    chord = haversine(a["lat"], a["lon"], b["lat"], b["lon"])
    raw_path = sum(haversine(p["lat"], p["lon"], q["lat"], q["lon"]) for p, q in zip([a, *mids], [*mids, b]))
    prof = PROFILE[mode]
    profiles = [prof] + (["pedestrian"] if prof != "pedestrian" and chord <= SHORT_GAP_M else [])
    trail = mode in TRAIL_MODES
    for pr in profiles:
        for locs, check in (([a, b], True), ([a, *_through(mids), b], False)) if mids else (([a, b], True),):
            ruled = list(avoid)
            for _ in range(TRIES):
                r = valhalla.route(locs, pr, avoid=ruled)
                if not r or len(r["shape"]) < 2:
                    break
                shape = [(a["lat"], a["lon"]), *r["shape"], (b["lat"], b["lon"])]
                wet = crossings(shape)
                if wet:
                    more = [box for lo, hi in wet for box in _strip(shape, lo, hi)]
                    if not more:
                        break
                    ruled += more
                    continue
                if _plausible(shape, a, b, mids, VMAX_KMH[mode], TYPICAL_KMH[mode], raw_path, chord, check, trail, mode):
                    break
                if trail and not mids and _way_round(sum(haversine(p[0], p[1], q[0], q[1]) for p, q in zip(shape, shape[1:])), chord):
                    break
                return shape
    return None


def keep_off_water(segments: list[dict[str, Any]], fixes: list[dict[str, Any]]) -> int:
    """Route again, or leave unconnected, every stretch of a drawn piece that runs over water.
    Changes the segments in place; returns how many stretches were dealt with."""
    if not ground.available():
        return 0
    dry_fixes = None
    done = 0
    for s in segments:
        pieces = s["pieces"]
        out: list[dict[str, Any]] = []
        k = 0
        while k < len(pieces):
            if not _eligible(pieces[k], s["mode"]):
                out.append(pieces[k])
                k += 1
                continue
            # A chain of drawn pieces, each starting where the last one ended: one line on the map.
            j = k + 1
            while j < len(pieces) and _eligible(pieces[j], s["mode"]) and \
                    (pieces[j].get("mode") or s["mode"]) == (pieces[k].get("mode") or s["mode"]) and \
                    abs(pieces[j]["coords"][0][0] - pieces[j - 1]["coords"][-1][0]) < 1e-7 and \
                    abs(pieces[j]["coords"][0][1] - pieces[j - 1]["coords"][-1][1]) < 1e-7:
                j += 1
            chain = pieces[k:j]
            k = j
            line: list[Any] = []
            spans: list[list[int]] = []             # per piece of the chain: its first and last vertex in the line
            for p in chain:
                first = max(0, len(line) - 1)
                line += [list(c) for c in (p["coords"][1:] if line else p["coords"])]
                spans.append([first, len(line) - 1])
            wet = crossings(line)
            if not wet:
                out += chain
                continue
            if dry_fixes is None:
                dry_fixes = [f for f in fixes if not ground.wet(f["lat"], f["lon"])]
            mode = chain[0].get("mode") or s["mode"]
            # The dry line either side of each crossing: ANCHOR_M before and after it, a vertex put in there if need be.
            cuts: list[list[int]] = []
            for lo, hi in wet:
                i0 = i1 = 0
                for end in (0, 1):
                    n = len(line)
                    i = _vertex_at(line, spans, [p["kind"] for p in chain], lo - ANCHOR_M if end == 0 else hi + ANCHOR_M,
                                   end, lo if end == 0 else hi)
                    if len(line) > n:                # a vertex put in moves the later ones up
                        cuts = [[x + (x >= i), y + (y >= i)] for x, y in cuts]
                    i0, i1 = (i, i1) if end == 0 else (i0, i)
                if cuts and i0 <= cuts[-1][1]:
                    cuts[-1][1] = max(cuts[-1][1], i1)
                else:
                    cuts.append([i0, i1])
            new_line_parts: list[dict[str, Any]] = []
            start = 0
            for i0, i1 in cuts:
                if i0 > start:
                    new_line_parts += _parts(chain, spans, line, start, i0)
                a = {"lat": line[i0][0], "lon": line[i0][1], "timestamp": line[i0][2]}
                b = {"lat": line[i1][0], "lon": line[i1][1], "timestamp": line[i1][2]}
                mids = [f for f in dry_fixes if a["timestamp"] < f["timestamp"] < b["timestamp"]]
                avoid = [box for lo, hi in crossings(line[i0:i1 + 1]) for box in _strip(line[i0:i1 + 1], lo, hi)]
                shape = _route(a, mids, b, mode, avoid) if b["timestamp"] > a["timestamp"] else None
                chord = haversine(a["lat"], a["lon"], b["lat"], b["lon"])
                if shape:
                    pc = _piece("filled", timed(shape, a["timestamp"], b["timestamp"], mids, VMAX_KMH.get(mode)), len(mids))
                    pc["water"] = "rerouted"
                elif mode in TRAIL_MODES and mids and _walkable(a, mids, b):
                    # No mapped way fits, but his own fixes go round the water on dry open ground (a plaza with a
                    # fountain pool at the head of a harbour inlet): the line is what he recorded.
                    pc = _piece("recorded", [[f["lat"], f["lon"], f["timestamp"], 1] for f in (a, *mids, b)], len(mids))
                    pc["water"] = "recorded"
                    pc["why"] = ["water"]
                elif mode in TRAIL_MODES and chord <= OPEN_M and not ground.blocked(a["lat"], a["lon"], b["lat"], b["lon"]):
                    # A short hop with dry ground straight across (a route that strayed onto a landing
                    # stage and back): on foot or a bike that is the way, as on any open ground.
                    pc = _piece("join", [list(line[i0]), list(line[i1])], len(mids))
                    pc["water"] = "joined"
                    pc["why"] = ["water"]
                else:
                    pc = _piece("straight", [list(line[i0]), list(line[i1])], len(mids))
                    pc["unlinked"] = True        # across the water, and no dry way fits: not drawn
                    pc["water"] = "unlinked"
                    pc["why"] = ["water"]
                pc["gap"] = [int(a["timestamp"]), int(b["timestamp"])]
                if chain[0].get("mode"):
                    pc["mode"] = chain[0]["mode"]
                new_line_parts.append(pc)
                done += 1
                start = i1
            if start < len(line) - 1:
                new_line_parts += _parts(chain, spans, line, start, len(line) - 1)
            out += new_line_parts
        s["pieces"] = out
    return done


def _walkable(a: dict[str, Any], mids: list[dict[str, Any]], b: dict[str, Any]) -> bool:
    """The recorded path a -> mids -> b is dry and goes through no building, step by step."""
    path = [a, *mids, b]
    if crossings([(p["lat"], p["lon"]) for p in path]):
        return False
    return all(not ground.blocked(p["lat"], p["lon"], q["lat"], q["lon"]) for p, q in zip(path, path[1:]))


def _vertex_at(line: list[Any], spans: list[list[int]], kinds: list[str], arc: float, outward: int,
               edge: float) -> int:
    """Index of the line's vertex at `arc` metres along it: the nearest one within SNAP_M, else a new one put in
    there (time interpolated, not a fix). The line's ends bound it. A plain line between two fixes is not cut:
    its end nearer the crossing (at `edge`) is used when the whole of it is dry, else its far end."""
    cum = _cum(line)
    if arc <= 0:
        return 0
    if arc >= cum[-1]:
        return len(line) - 1
    k = max(i for i in range(len(cum) - 1) if cum[i] <= arc)
    for kind, (f, l) in zip(kinds, spans):
        if f <= k < l and kind in ("straight", "join"):
            if outward == 0:
                return l if cum[l] <= edge else f
            return f if cum[f] >= edge else l
    if arc - cum[k] <= SNAP_M:
        return k
    if cum[k + 1] - arc <= SNAP_M:
        return k + 1
    f = (arc - cum[k]) / (cum[k + 1] - cum[k])
    a, b = line[k], line[k + 1]
    line.insert(k + 1, [a[0] + (b[0] - a[0]) * f, a[1] + (b[1] - a[1]) * f, a[2] + (b[2] - a[2]) * f, 0])
    for sp in spans:
        sp[0] += sp[0] > k
        sp[1] += sp[1] > k
    return k + 1


def _parts(chain: list[dict[str, Any]], spans: list[list[int]], line: list[Any],
           i0: int, i1: int) -> list[dict[str, Any]]:
    """The chain's own pieces between line vertices i0 and i1, cut at those two vertices."""
    out = []
    for p, (f, l) in zip(chain, spans):
        a, b = max(i0, f), min(i1, l)
        if b - a < 1:
            continue
        coords = [list(c) for c in line[a:b + 1]]
        q = {**p, "coords": coords, "km": round(sum(haversine(x[0], x[1], y[0], y[1]) for x, y in zip(coords, coords[1:])) / 1000.0, 4)}
        if (a, b) != (f, l):
            q.pop("gap", None)            # a part of a hole is not the hole: the stretch cut out carries it
        out.append(q)
    return out
