"""Split a whole point stream into trips.

Trips are the movement between long stays and long gaps. Short stops (a shop,
a red light, a platform) stay inside the trip. Clusters of jitter at home are
not trips.
"""
from __future__ import annotations

from typing import Any

from .clean import TELEPORT_KMH, clean
from .geo import haversine
from .stays import find_stays

TRIP_GAP_S = 1800         # no fix for this long ends a trip (Dawarich default: 30 min)
TRIP_STAY_S = 1800        # a stay at least this long ends a trip
MIN_TRIP_EXTENT_M = 250.0  # trips that never leave this radius are jitter
MIN_TRIP_FIXES = 3

# A stop just after a trip ended is where that trip arrived, and the next trip
# leaves from it. Taken only when close in place and time, so a stop the other
# side of a gap or an hour later does not move a trip's ends.
EDGE_M = 500.0     # metres from the trip's last fix
EDGE_S = 300       # ...and seconds after it


def _extent(fixes: list[dict[str, Any]]) -> float:
    a = fixes[0]
    return max(haversine(a["lat"], a["lon"], p["lat"], p["lon"]) for p in fixes)


def _edge_ok(prev: dict[str, Any], nxt: dict[str, Any], gap_s: int) -> bool:
    dt = nxt["timestamp"] - prev["timestamp"]
    if dt <= 0 or dt > min(EDGE_S, gap_s):
        return False
    return haversine(prev["lat"], prev["lon"], nxt["lat"], nxt["lon"]) <= EDGE_M


def split_trips(points: list[dict[str, Any]], gap_s: int = TRIP_GAP_S,
                stay_s: int = TRIP_STAY_S) -> list[list[dict[str, Any]]]:
    """Return trips as lists of the original (cleaned) fixes, in time order.

    A trip ends where the person stopped. The first fix of the stop that closes
    a trip is kept as its last position, and the next trip leaves from the last
    fix of that same stop, so both lines reach the place the fixes were recorded
    at instead of stopping short of it and leaving them looking unmatched.

    That boundary fix is only taken when the stop began within EDGE_S seconds
    and EDGE_M metres of the trip's end: a stop an hour later or the far side of
    a gap does not drag a trip's end across the map. A trip still has to qualify
    on its moving fixes (MIN_TRIP_FIXES, MIN_TRIP_EXTENT_M), so a boundary fix
    can never turn jitter into a trip.
    """
    fixes, _dropped = clean(points)
    if not fixes:
        return []
    in_stay = [False] * len(fixes)
    for a, b in find_stays(fixes):
        if fixes[b - 1]["timestamp"] - fixes[a]["timestamp"] >= stay_s:
            for k in range(a, b):
                in_stay[k] = True

    trips: list[list[dict[str, Any]]] = []
    cur: list[dict[str, Any]] = []
    pending: dict[str, Any] | None = None   # the stop the next trip would leave from

    def moving(x: list[dict[str, Any]]) -> list[dict[str, Any]]:
        return [p for p in x if not p.get("_edge")]

    def close() -> None:
        mv = moving(cur)
        if len(mv) >= MIN_TRIP_FIXES and _extent(mv) >= MIN_TRIP_EXTENT_M:
            trips.append([{k: v for k, v in p.items() if k != "_edge"} for p in cur])
        cur.clear()

    n = len(fixes)
    k = 0
    while k < n:
        if in_stay[k]:
            end = k
            while end + 1 < n and in_stay[end + 1]:
                end += 1
            if cur:
                last = cur[-1]
                if not last.get("_edge") and _edge_ok(last, fixes[k], gap_s):
                    cur.append({**fixes[k], "_edge": 1})    # the trip ends where you stopped
                close()
            pending = fixes[end] if end > k else None
            k = end + 1
            continue
        p = fixes[k]
        if cur:
            q = cur[-1]
            dt = p["timestamp"] - q["timestamp"]
            d = haversine(q["lat"], q["lon"], p["lat"], p["lon"])
            if dt > gap_s or (dt > 0 and d / dt * 3.6 > TELEPORT_KMH and d > 1000):
                close()
                pending = None
        if not cur and pending is not None:
            if _edge_ok(pending, p, gap_s):
                cur.append({**pending, "_edge": 1})          # ...and the next one leaves from it
            pending = None
        cur.append(p)
        k += 1
    close()
    for t in trips:
        for p in t:
            p.pop("_i", None)
    return trips


