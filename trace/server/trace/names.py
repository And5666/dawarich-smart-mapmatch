"""Stay naming rules that don't need Photon (stdlib only, no imports from this package; naming.py uses them).

1. one spot, one name (`unify`): a house is not one fix; its stays land 20-150 m apart and the nearest street changes with
   the wobble (one house came out as four different 'near ... Road' names). Street-named stays within LINK_M of each
   other get one name.
2. a stay Photon can't name (or with no Photon set up) gets the nearest town/city from the offline GeoNames list
   (`town_name`), not 'N km from home' (a different name for every distance, so one place per wobble).
"""
from __future__ import annotations

import hashlib
import math
import re

LINK_M = 100.0       # a stay joins a cluster when it is this close to one of its stays ...
SPAN_M = 250.0       # ... and no further than this from the stay that started the cluster
TYPES = ("street",)  # home and saved places are already one name per spot

FALLBACK = re.compile(r"^(\d+(\.\d+)? km from home|somewhere unnamed|.+ · -?\d+\.\d+, -?\d+\.\d+)$")


def auto_id(name: str) -> str:
    """Same as places.auto_id (a test keeps them equal): auto place ids are hashes of the stay name."""
    return "a-" + hashlib.sha1(name.encode("utf-8")).hexdigest()[:10]


def is_fallback(name: str | None) -> bool:
    """A last-resort name (no street, no town)."""
    return bool(FALLBACK.match(name or ""))


def town_name(geo, lat: float, lon: float) -> str | None:
    """The town ('Utrecht'), the big city next to it ('Amsterdam' for its airport 10 km out), 'near <city>' (30 km
    from a million-city), else the country, else None. `geo` is the trace.geo module (or anything with city/big_city/country)."""
    c = geo.city(lat, lon)
    if c:
        return c["name"]
    far = geo.big_city(lat, lon)
    if far:
        return "near " + far["name"]
    co = geo.country(lat, lon)
    return co[1] if co else None


def _m(a, b) -> float:
    la1, lo1, la2, lo2 = map(math.radians, (a[0], a[1], b[0], b[1]))
    h = math.sin((la2 - la1) / 2) ** 2 + math.cos(la1) * math.cos(la2) * math.sin((lo2 - lo1) / 2) ** 2
    return 2 * 6371000 * math.asin(min(1.0, math.sqrt(h)))


def unify(stays: list[dict], locked_ids=()) -> dict:
    """stays: [{id, t0, lat, lon, name, type}] (name = the stay's current name). Street-named stays are clustered in time
    order (LINK_M / SPAN_M); every cluster gets one name: one you have edited first (its place id is in locked_ids), else
    the most used, ties to the earliest. Once a cluster has a name its members carry it, so later arrivals join it and
    nothing flips. Returns {id: (name, type)} for the stays whose name changes."""
    clusters: list[dict] = []
    for s in sorted((x for x in stays if x["type"] in TYPES and x["lat"] is not None), key=lambda x: (x["t0"], x["id"])):
        p = (s["lat"], s["lon"])
        best = None
        for c in clusters:
            if abs(c["a"][0] - p[0]) > 0.01 or abs(c["a"][1] - p[1]) > 0.02:
                continue
            d = min(_m(p, (m["lat"], m["lon"])) for m in c["m"])
            if d <= LINK_M and _m(p, c["a"]) <= SPAN_M and (best is None or d < best[0]):
                best = (d, c)
        if best:
            best[1]["m"].append(s)
        else:
            clusters.append({"a": p, "m": [s]})
    out = {}
    for c in clusters:
        count: dict[str, int] = {}
        first: dict[str, int] = {}
        for i, m in enumerate(c["m"]):
            count[m["name"]] = count.get(m["name"], 0) + 1
            first.setdefault(m["name"], i)
        name = min(count, key=lambda n: (auto_id(n) not in locked_ids, -count[n], first[n]))
        typ = next(m["type"] for m in c["m"] if m["name"] == name)
        for m in c["m"]:
            if m["name"] != name:
                out[m["id"]] = (name, typ)
    return out
