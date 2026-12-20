"""Valhalla client, standard library only.

`match()` turns a `trace_attributes` response into continuous matched pieces
and an exact arc position for every fix, using edge shape indices rather than
re-projecting points onto the shape. `route()` asks for a road route between
anchors, optionally through intermediate waypoints.

Set VALHALLA_CACHE_DIR to cache responses on disk (benchmarks, tests).
"""
from __future__ import annotations

import hashlib
import json
import os
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

from .geo import cumulative, decode_polyline

# Matching knobs must go in "trace_options": Valhalla silently ignores them at
# the top level (the pre-redesign engine never had its settings applied).
# This server caps search_radius at 100 m and breakage_distance at 5000 m.
PROFILES: dict[str, dict[str, Any]] = {
    "auto": {
        "costing": "auto",
        "trace_options": {"gps_accuracy": 25, "search_radius": 100,
                          "breakage_distance": 3000, "turn_penalty_factor": 200},
        "costing_options": {"auto": {"use_highways": 1.0, "use_tolls": 0.5}},
    },
    "bicycle": {
        "costing": "bicycle",
        "trace_options": {"gps_accuracy": 25, "search_radius": 80, "breakage_distance": 2000},
        # Bikes are not held to car rules: contraflow and one-way streets are
        # common for cyclists, so one-ways and turn restrictions are ignored.
        "costing_options": {"bicycle": {
            "use_trails": 1.0, "avoid_bad_surfaces": 0.0,
            "bicycle_type": "Mountain", "use_roads": 0.4, "use_hills": 1.0,
            "ignore_oneways": True, "ignore_restrictions": True, "use_ferry": 0.0,
        }},
    },
    "pedestrian": {
        "costing": "pedestrian",
        "trace_options": {"gps_accuracy": 25, "search_radius": 80, "breakage_distance": 2000},
        # Valhalla's default only allows easy hiking paths (sac_scale 1), which
        # left mountain paths such as Snowdon's unmatched; allow all grades.
        "costing_options": {"pedestrian": {
            "use_tracks": 1.0, "walkway_factor": 0.8,
            "sidewalk_factor": 1.0, "max_hiking_difficulty": 6,
            "ignore_oneways": True, "use_ferry": 0.0,
        }},
    },
}
MAX_RADIUS = 100
# Fixes that report no accuracy (GPX from a bike computer or a watch) are
# usually the most precise of all, logged every second. Among the candidates in
# its search radius Valhalla prefers a road: a road 9 m away beats the cycle
# track a metre from the fix. The only lever that works is the radius itself,
# and the server never searches less than gps_accuracy, so both are narrowed
# when most of a request is such fixes (a phone track with the odd fix missing
# its accuracy is searched as before). Holes the narrow search leaves are
# routed by fill.py, and match.py retries wide where it loses the trace.
NO_ACCURACY_RADIUS = 10
NARROW_GPS_ACCURACY = 5


def unreported(points: list[dict[str, Any]]) -> bool:
    """Most fixes report no accuracy: a GPX-style track."""
    return sum(1 for p in points if not p.get("accuracy")) * 2 > len(points)


def breakage(profile: str) -> float:
    return float(PROFILES[profile]["trace_options"]["breakage_distance"])


# No edge.source_percent_along / edge.target_percent_along: Valhalla 3.9.3 rejects them ("Invalid filter attribute",
# 19 errors a day each) and never sends them, so the code below always used its 0.0 / 1.0 defaults. Same result without them.
ATTRIBUTES = [
    "shape",
    "matched.point",
    "matched.type",
    "matched.edge_index",
    "matched.distance_along_edge",
    "matched.distance_from_trace_point",
    "matched.begin_route_discontinuity",
    "matched.end_route_discontinuity",
    "edge.begin_shape_index",
    "edge.end_shape_index",
    "edge.road_class",
    "edge.use",
    "edge.length",
]


class ValhallaError(RuntimeError):
    """Valhalla answered and could not do it (no road near, no route): a fact about the trace."""


class ValhallaDown(RuntimeError):
    """Valhalla did not answer (refused, reset, timed out: e.g. restarting after running out of memory).

    Deliberately not a ValhallaError: every "no road fits, keep the GPS" fallback catches that one, and
    an outage must not become a result (29 Nov, 2.12.8: Valhalla was killed mid re-match and 12 trips
    came back as raw GPS, 6 of them pushed). It fails the trip's match; its last result stays."""


# The portal keeps the Valhalla address in its database (one server for every
# account) and configures it at start-up and whenever an admin changes it. The
# environment variable stays as the fallback for the bench and for development.
_configured: str | None = None


def configure(url: str | None) -> None:
    global _configured
    _configured = (url or "").strip().rstrip("/") or None


def configured() -> str:
    return _configured or ""


def base_url() -> str:
    return _configured or os.environ.get("VALHALLA_URL", "http://127.0.0.1:8002").rstrip("/")


def _cache_path(path: str, body: dict[str, Any]) -> Path | None:
    d = os.environ.get("VALHALLA_CACHE_DIR")
    if not d:
        return None
    key = hashlib.sha256((path + json.dumps(body, sort_keys=True)).encode()).hexdigest()
    p = Path(d) / key[:2] / f"{key}.json"
    return p


def _web(url: str) -> str:
    """Only http(s): urllib would also open file: and other schemes."""
    if not url.lower().startswith(("http://", "https://")):
        raise ValhallaError("the map server address must start with http:// or https://")
    return url


def post(path: str, body: dict[str, Any], timeout: float = 120.0) -> dict[str, Any]:
    cp = _cache_path(path, body)
    if cp is not None and cp.exists():
        cached = json.loads(cp.read_text())
        if "__error__" in cached:
            raise ValhallaError(cached["__error__"])
        return cached
    req = urllib.request.Request(
        _web(f"{base_url()}{path}"), data=json.dumps(body).encode(),
        headers={"Content-Type": "application/json", "Accept": "application/json"},
        method="POST",
    )
    err: str | None = None
    out: dict[str, Any] = {}
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            out = json.loads(resp.read())
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", "replace")[:400]
        # 4xx are deterministic answers (no path, no route) and safe to cache.
        if 400 <= exc.code < 500:
            err = f"HTTP {exc.code}: {detail}"
        else:
            raise ValhallaError(f"HTTP {exc.code}: {detail}") from exc
    except Exception as exc:  # noqa: BLE001 - network errors are not cached
        raise ValhallaDown(f"Valhalla did not answer: {exc}") from exc
    if cp is not None:
        cp.parent.mkdir(parents=True, exist_ok=True)
        tmp = cp.with_suffix(".tmp")
        tmp.write_text(json.dumps({"__error__": err} if err else out))
        tmp.replace(cp)
    if err:
        raise ValhallaError(err)
    return out


NO_MAP_REACH_M = 1000   # an edge further away than this is not a map under the fix


def uncovered(points: list[dict[str, Any]], samples: int = 8) -> float | None:
    """Share of a few fixes spread over the trip where the server has no map
    at all (no tiles: locate finds no edge however near). None when the
    server can't say."""
    if not points:
        return None
    step = max(1, len(points) // samples)
    pick = points[::step][:samples]
    try:
        # Without a cutoff the nearest edge can be kilometres away: a ferry
        # line reaching into a port abroad (from a map of one country only)
        # made every street of that city look covered.
        res = post("/locate", {"locations": [{"lat": float(p["lat"]), "lon": float(p["lon"]),
                                              "search_cutoff": NO_MAP_REACH_M} for p in pick],
                               "costing": "pedestrian", "verbose": False})
    except ValhallaError:
        return None
    if not isinstance(res, list) or not res:
        return None
    return sum(1 for r in res if not (r or {}).get("edges")) / len(res)


PATH_REACH_M = 25      # a point with no path this near is on water, a roof, the middle of a field


def off_paths(points: list[tuple[float, float]], reach: float = PATH_REACH_M) -> bool:
    """True when one of the points has nothing a person could walk on within
    `reach` of it (a ferry line does not count). False when the server can't say."""
    if not points:
        return False
    try:
        res = post("/locate", {"locations": [{"lat": float(p[0]), "lon": float(p[1]), "search_cutoff": reach}
                                             for p in points],
                               "costing": "pedestrian", "verbose": True})
    except ValhallaError:
        return False
    if not isinstance(res, list) or len(res) != len(points):
        return False
    for r in res:
        edges = [e for e in ((r or {}).get("edges") or [])
                 if (((e.get("edge") or {}).get("classification") or {}).get("use") or "") not in ("ferry", "rail_ferry")]
        if not edges:
            return True
    return False


# Ways a car may use (Valhalla edge "use"). A walk or bike route that runs only on these is a way a car could have
# taken too: footways, cycleways, paths, steps, bridleways, pedestrian streets and tracks are not.
CAR_WAYS = frozenset({"road", "ramp", "turn_channel", "driveway", "alley", "parking_aisle", "drive_through",
                      "culdesac", "living_street", "service_road", "rest_area", "service_area"})
NOT_CAR_SLACK_M = 15.0     # this much off car ways is the snap at the ends, not a footpath


def car_ways(shape: list[tuple[float, float]]) -> bool:
    """True when every way under `shape` (a route found on foot or by bike) is one a car may use, within
    NOT_CAR_SLACK_M. False when one is not, or the server can't say: then the route is not given to a car."""
    if len(shape) < 2:
        return False
    body = {"shape": [{"lat": float(p[0]), "lon": float(p[1])} for p in shape], "costing": "pedestrian",
            "shape_match": "map_snap", "filters": {"attributes": ["edge.use", "edge.length"], "action": "include"}}
    try:
        res = post("/trace_attributes", body)
    except ValhallaError:
        return False
    edges = (res or {}).get("edges") or []
    if not edges:
        return False
    off_km = sum(float(e.get("length") or 0.0) for e in edges if (e.get("use") or "") not in CAR_WAYS)
    return off_km * 1000.0 <= NOT_CAR_SLACK_M


def _shape_item(p: dict[str, Any], default_radius: float, narrow: bool = False) -> dict[str, Any]:
    item: dict[str, Any] = {"lat": float(p["lat"]), "lon": float(p["lon"])}
    if p.get("timestamp") is not None:
        item["time"] = int(p["timestamp"])
    acc = p.get("accuracy")
    if acc:
        # Per-fix search radius follows the reported accuracy.
        item["radius"] = int(max(30.0, min(MAX_RADIUS, 1.5 * float(acc), default_radius * 1.25)))
    elif narrow:
        item["radius"] = NO_ACCURACY_RADIUS
    return item


def match(points: list[dict[str, Any]], profile: str, timeout: float = 120.0,
          wide: bool = False) -> dict[str, Any]:
    """Map-match points with one profile.

    A GPX-style request (see unreported) is searched narrowly unless
    wide=True, which uses the profile's radius as for any other track.

    Returns {"pieces": [{"poly", "cum"}], "anchors": [anchor | None per point]}.
    An anchor is {"piece", "arc", "lat", "lon", "dist", "kind"} where kind is
    the edge road class/use, used for mode scoring.
    """
    cfg = PROFILES[profile]
    r0 = cfg["trace_options"]["search_radius"]
    trace_options = cfg["trace_options"]
    narrow = not wide and unreported(points)
    if narrow:
        trace_options = {**trace_options, "gps_accuracy": NARROW_GPS_ACCURACY}
    body = {
        "shape": [_shape_item(p, r0, narrow) for p in points],
        "costing": cfg["costing"],
        "costing_options": cfg["costing_options"],
        "shape_match": "map_snap",
        "trace_options": trace_options,
        "filters": {"attributes": ATTRIBUTES, "action": "include"},
    }
    raw = post("/trace_attributes", body, timeout)
    poly = decode_polyline(raw.get("shape") or "", 6)
    edges = raw.get("edges") or []
    if len(poly) < 2 or not edges:
        return {"pieces": [], "anchors": [None] * len(points)}

    # Split the shape into continuous pieces. A break is where the next edge
    # does not start on the vertex the previous one ended on.
    # A ferry line is water. A walk or a ride near a harbour snaps to it readily (it
    # is the only "path" out there); such an edge is left out, and the line breaks at it.
    piece_of_edge: list[int] = []
    bounds: list[list[int]] = []  # [first_vertex, last_vertex] per piece
    joined = False
    for i, e in enumerate(edges):
        if profile != "auto" and e.get("use") == "ferry":
            piece_of_edge.append(-1)
            joined = False
            continue
        b, t = int(e.get("begin_shape_index", 0)), int(e.get("end_shape_index", 0))
        if not joined or b != int(edges[i - 1].get("end_shape_index", -1)):
            bounds.append([b, t])
        else:
            bounds[-1][1] = t
        piece_of_edge.append(len(bounds) - 1)
        joined = True
    if not bounds:
        return {"pieces": [], "anchors": [None] * len(points)}
    pieces = []
    for b, t in bounds:
        sub = poly[b:t + 1]
        pieces.append({"poly": sub, "cum": cumulative(sub), "offset": b})

    anchors: list[dict[str, Any] | None] = []
    last_arc: dict[int, float] = {}
    for j, mp in enumerate(raw.get("matched_points") or []):
        if j >= len(points):
            break
        ei = mp.get("edge_index")
        if mp.get("type") not in ("matched", "interpolated") or not isinstance(ei, int) \
                or not 0 <= ei < len(edges):
            anchors.append(None)
            continue
        e = edges[ei]
        pi = piece_of_edge[ei]
        if pi < 0:
            anchors.append(None)
            continue
        pc = pieces[pi]
        b = int(e.get("begin_shape_index", 0)) - pc["offset"]
        t = int(e.get("end_shape_index", 0)) - pc["offset"]
        s0 = float(e.get("source_percent_along", 0.0) or 0.0)
        s1 = float(e.get("target_percent_along", 1.0) or 1.0)
        f = float(mp.get("distance_along_edge") or 0.0)
        frac = 0.0 if s1 - s0 <= 1e-9 else max(0.0, min(1.0, (f - s0) / (s1 - s0)))
        cum = pc["cum"]
        b = max(0, min(b, len(cum) - 1))
        t = max(0, min(t, len(cum) - 1))
        arc = cum[b] + frac * (cum[t] - cum[b])
        # The path is in travel order; never step backwards inside a piece.
        arc = max(arc, last_arc.get(pi, 0.0))
        last_arc[pi] = arc
        anchors.append({
            "piece": pi, "arc": arc,
            "lat": float(mp.get("lat")), "lon": float(mp.get("lon")),
            "dist": float(mp.get("distance_from_trace_point") or 0.0),
            "kind": f"{e.get('road_class') or ''} {e.get('use') or ''}".strip(),
        })
    while len(anchors) < len(points):
        anchors.append(None)
    for pc in pieces:
        pc.pop("offset", None)
    return {"pieces": pieces, "anchors": anchors}


def route(locations: list[dict[str, Any]], profile: str = "auto",
          timeout: float = 60.0, radius: float | None = None,
          avoid: list[list[tuple[float, float]]] | None = None) -> dict[str, Any] | None:
    """Route through locations (first/last are break points, middle are `through`).

    radius: the two ends may start from any way within this many metres, not
    only the nearest one (which can be a pontoon, or the far carriageway).
    avoid: areas ([(lat, lon), ...] rings) no way of the route may touch."""
    if len(locations) < 2:
        return None
    cfg = PROFILES.get(profile, PROFILES["auto"])
    locs = []
    for k, p in enumerate(locations):
        item: dict[str, Any] = {"lat": float(p["lat"]), "lon": float(p["lon"])}
        if 0 < k < len(locations) - 1:
            item["type"] = "through"
        elif radius:
            item["radius"] = float(radius)
        locs.append(item)
    body = {"locations": locs, "costing": cfg["costing"],
            "costing_options": cfg["costing_options"],
            "directions_options": {"units": "kilometers", "directions_type": "none"}}
    if avoid:
        body["exclude_polygons"] = [[[round(lon, 6), round(lat, 6)] for lat, lon in ring] for ring in avoid]
    try:
        raw = post("/route", body, timeout)
    except ValhallaError:
        return None
    trip = raw.get("trip") or {}
    legs = trip.get("legs") or []
    if not legs:
        return None
    shape: list[tuple[float, float]] = []
    for leg in legs:
        pts = decode_polyline(leg.get("shape") or "", 6)
        if shape and pts and shape[-1] == pts[0]:
            pts = pts[1:]
        shape.extend(pts)
    summary = trip.get("summary") or {}
    return {"shape": shape, "length_m": float(summary.get("length") or 0) * 1000.0,
            "time_s": float(summary.get("time") or 0)}


def status(timeout: float = 5.0, url: str | None = None) -> dict[str, Any]:
    base = (url or base_url()).rstrip("/")
    try:
        with urllib.request.urlopen(_web(f"{base}/status"), timeout=timeout) as resp:  # noqa: S310 - http(s) only
            return json.loads(resp.read())
    except Exception as exc:  # noqa: BLE001
        return {"error": str(exc)}
