"""Split a whole point stream into trips.

Trips are the movement between long stays and long gaps. Short stops (a shop,
a red light, a platform) stay inside the trip. Clusters of jitter at home are
not trips.

A trip runs from the stay it leaves to the stay it reaches: it takes the last
fix of the stay before it and the first fix of the stay after it, so the step
from the door to the road is matched like the rest. Left out, that step was in
no trip and Dawarich drew it as a straight line (engine 2.12.7: 10 pushed trips
of a logger that wrote a fix a minute, 170 to 640 m each).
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


def _extent(fixes: list[dict[str, Any]]) -> float:
    a = fixes[0]
    return max(haversine(a["lat"], a["lon"], p["lat"], p["lon"]) for p in fixes)


def joins(q: dict[str, Any], p: dict[str, Any], gap_s: int) -> bool:
    """p can follow q in one trip: no long gap and no jump nobody could travel."""
    dt = p["timestamp"] - q["timestamp"]
    d = haversine(q["lat"], q["lon"], p["lat"], p["lon"])
    return dt <= gap_s and not (dt > 0 and d / dt * 3.6 > TELEPORT_KMH and d > 1000)


def split_trips(points: list[dict[str, Any]], gap_s: int = TRIP_GAP_S,
                stay_s: int = TRIP_STAY_S, only_from: int | None = None,
                only_to: int | None = None) -> list[list[dict[str, Any]]]:
    """Return trips as lists of the original (cleaned) fixes, in time order.

    Fixes before only_from or after only_to are context: they show where a stay
    begins or ends, but are never part of a trip (they belong to trips that are
    already settled)."""
    fixes, _dropped = clean(points)
    if not fixes:
        return []
    in_stay = [False] * len(fixes)
    arrival: set[int] = set()
    departure: set[int] = set()
    for a, b in find_stays(fixes):
        if fixes[b - 1]["timestamp"] - fixes[a]["timestamp"] >= stay_s:
            for k in range(a, b):
                in_stay[k] = True
            arrival.add(a)
            departure.add(b - 1)

    def usable(p: dict[str, Any]) -> bool:
        return (only_from is None or p["timestamp"] >= only_from) and \
            (only_to is None or p["timestamp"] <= only_to)

    trips: list[list[dict[str, Any]]] = []
    cur: list[dict[str, Any]] = []
    lead: list[dict[str, Any]] = []     # the departure fix of the stay before cur, if it joins

    def moving_trip() -> bool:
        return len(cur) >= MIN_TRIP_FIXES and _extent(cur) >= MIN_TRIP_EXTENT_M

    def close(tail: dict[str, Any] | None = None) -> None:
        # Only a trip that is one by its own moving fixes gets the stays' edge fixes.
        if moving_trip():
            trips.append(lead + list(cur) + ([tail] if tail is not None else []))
        cur.clear()
        lead.clear()

    pending: dict[str, Any] | None = None     # last fix of the stay just left
    for k, p in enumerate(fixes):
        if not usable(p):
            if cur:
                close()
            pending = None
            continue
        if in_stay[k]:
            tail = p if k in arrival and cur and joins(cur[-1], p, gap_s) else None
            close(tail)
            pending = p if k in departure else None
            continue
        if cur:
            if not joins(cur[-1], p, gap_s):
                close()
        elif pending is not None and joins(pending, p, gap_s):
            lead.append(pending)
        pending = None
        cur.append(p)
    close()
    for t in trips:
        for p in t:
            p.pop("_i", None)
    return trips
