"""Offline reverse geocoding: country (point in polygon) and nearest city >= 15000 people within 25 km.
Data: server/geo/ (gzipped) (Natural Earth admin-0, public domain; GeoNames cities15000, CC-BY). Pure Python, loaded on first use."""
from __future__ import annotations

import csv
import gzip
import functools
import json
import math
import os
import threading
from pathlib import Path

DIR = Path(os.environ.get("TRACE_GEO_DIR") or Path(__file__).resolve().parent.parent / "geo")
CITY_KM = 25.0
BIG_CITY_KM = 8.0
BIGGER_KM = 15.0       # a much bigger city this close beats the nearest small one (a city airport in a small town next to the city -> the city)
BIGGER_X = 4.0         # "much bigger" = this many times the people
FAR_KM, FAR_POP = 70.0, 1_000_000   # big_city(): an airport 30 km out of a million-city is 'near' it
_lock = threading.Lock()
_countries: list[dict] | None = None
_cities: dict[tuple[int, int], list[tuple]] | None = None
_cache: dict[tuple[float, float], tuple[str, str] | None] = {}


def _load() -> None:
    global _countries, _cities
    with _lock:
        if _countries is not None:
            return
        cs = []
        for c in json.loads(gzip.decompress((DIR / "countries.json.gz").read_bytes()).decode("utf-8")):
            boxes = []
            for poly in c["polys"]:
                xs = [p[0] for p in poly[0]]
                ys = [p[1] for p in poly[0]]
                boxes.append((min(xs), min(ys), max(xs), max(ys), poly))
            cs.append({"code": c["code"], "name": c["name"], "boxes": boxes})
        grid: dict[tuple[int, int], list[tuple]] = {}
        with gzip.open(DIR / "cities.csv.gz", "rt", newline="", encoding="utf-8") as fh:
            for r in csv.DictReader(fh):
                try:
                    lat, lon, pop = float(r["lat"]), float(r["lon"]), int(r["population"] or 0)
                except ValueError:
                    continue
                grid.setdefault((int(math.floor(lat)), int(math.floor(lon))), []).append((lat, lon, r["name"], r["country"], pop))
        _cities = grid
        _countries = cs


def _in_ring(x: float, y: float, ring: list) -> bool:
    inside = False
    j = len(ring) - 1
    for i in range(len(ring)):
        xi, yi = ring[i]
        xj, yj = ring[j]
        if (yi > y) != (yj > y) and x < (xj - xi) * (y - yi) / (yj - yi) + xi:
            inside = not inside
        j = i
    return inside


def _km(a_lat: float, a_lon: float, b_lat: float, b_lon: float) -> float:
    la1, lo1, la2, lo2 = map(math.radians, (a_lat, a_lon, b_lat, b_lon))
    h = math.sin((la2 - la1) / 2) ** 2 + math.cos(la1) * math.cos(la2) * math.sin((lo2 - lo1) / 2) ** 2
    return 2 * 6371.0 * math.asin(min(1.0, math.sqrt(h)))


def city(lat: float, lon: float) -> dict | None:
    """Memoised per ~10 m (Insights asks for the same stay centres thousands of times). Returns a copy."""
    r = _city(round(lat, 4), round(lon, 4))
    return dict(r) if r else None


@functools.lru_cache(maxsize=100000)
def _city(lat: float, lon: float) -> dict | None:
    """The city (population >= 15000) for a point, within 25 km: {name, country, km, population} or None.
    Nearest wins, except that a bigger city within 8 km beats a district-sized one (a city district -> the city)."""
    _load()
    found = []
    dlat = int(math.ceil(CITY_KM / 111.0))
    dlon = int(math.ceil(CITY_KM / max(111.0 * math.cos(math.radians(lat)), 1.0)))
    la0, lo0 = int(math.floor(lat)), int(math.floor(lon))
    for a in range(la0 - dlat, la0 + dlat + 1):
        for b in range(lo0 - dlon, lo0 + dlon + 1):
            for clat, clon, name, cc, pop in _cities.get((a, ((b + 180) % 360) - 180), ()):
                d = _km(lat, lon, clat, clon)
                if d <= CITY_KM:
                    found.append({"name": name, "country": cc, "km": round(d, 1), "population": pop})
    if not found:
        return None
    close = [c for c in found if c["km"] <= BIG_CITY_KM]
    best = max(close, key=lambda c: (c["population"], -c["km"])) if close else min(found, key=lambda c: c["km"])
    bigger = [c for c in found if c["km"] <= BIGGER_KM and c["population"] >= BIGGER_X * best["population"]]
    if bigger:                       # the nearest of the much bigger ones (a suburb between two cities -> the nearer big one)
        return min(bigger, key=lambda c: c["km"])
    return best


def big_city(lat: float, lon: float) -> dict | None:
    """A city of a million or more within 70 km (nearest), for places beyond city()'s 25 km, e.g. an airport far outside its city."""
    _load()
    best = None
    dlat = int(math.ceil(FAR_KM / 111.0))
    dlon = int(math.ceil(FAR_KM / max(111.0 * math.cos(math.radians(lat)), 1.0)))
    la0, lo0 = int(math.floor(lat)), int(math.floor(lon))
    for a in range(la0 - dlat, la0 + dlat + 1):
        for b in range(lo0 - dlon, lo0 + dlon + 1):
            for clat, clon, name, cc, pop in _cities.get((a, ((b + 180) % 360) - 180), ()):
                if pop >= FAR_POP:
                    d = _km(lat, lon, clat, clon)
                    if d <= FAR_KM and (best is None or d < best["km"]):
                        best = {"name": name, "country": cc, "km": round(d, 1), "population": pop}
    return best


def country(lat: float, lon: float) -> tuple[str, str] | None:
    """(ISO code, name) of the country containing the point; coast/border misses fall back to a city's country."""
    key = (round(lat, 2), round(lon, 2))
    if key in _cache:
        return _cache[key]
    _load()
    res = None
    for c in _countries:
        for x0, y0, x1, y1, poly in c["boxes"]:
            if x0 <= lon <= x1 and y0 <= lat <= y1 and _in_ring(lon, lat, poly[0]) \
                    and not any(_in_ring(lon, lat, h) for h in poly[1:]):
                res = (c["code"], c["name"])
                break
        if res:
            break
    if res is None:
        near = city(lat, lon)
        if near:
            res = next(((c["code"], c["name"]) for c in _countries if c["code"] == near["country"]), (near["country"], near["country"]))
    if len(_cache) > 50000:
        _cache.clear()
    _cache[key] = res
    return res


def country_name(code: str) -> str:
    _load()
    return next((c["name"] for c in _countries if c["code"] == code), code)


def shapes(codes) -> dict:
    """GeoJSON FeatureCollection of the given countries' outlines (Natural Earth, as used for country())."""
    _load()
    want = set(codes)
    feats = [{"type": "Feature", "id": i, "properties": {"code": c["code"], "name": c["name"]},
              "geometry": {"type": "MultiPolygon", "coordinates": [b[4] for b in c["boxes"]]}}
             for i, c in enumerate(_countries) if c["code"] in want]
    return {"type": "FeatureCollection", "features": feats}
