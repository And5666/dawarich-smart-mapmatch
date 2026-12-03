"""L4: give every stay a name, so the timeline says "Home" or "Main Street" and not coordinates.

Rule, first match wins:
  1. Home: the spot where you sleep most. Worked out from the data: the cluster of stays (HOME_M) holding the most
     nights (a night = a stay that covers 03:00 local time), at least MIN_HOME_NIGHTS of them. A place you made in
     the web app named "Home" (or with type "home") wins over the guess.
  2. One of your places (Places page): the stay's centre is inside its radius.
  3. Street: reverse geocoding by your own Photon (TRACE_PHOTON_URL), when set.
  4. The nearest town or city (offline GeoNames), else the country, with the spot (rounded lat, lon) so stops in one
     town stay apart: "Utrecht · 52.091, 5.122". Rename it on the Places page.
Street-named stays within ~100 m share one name (names.unify), so one spot is one place.

Appends to seg_name only (never changes or deletes a row): a stay is named once per version of home + your places
(places_ver); when they change, stays get a new row and the latest wins. Runs after every layers run.
"""
from __future__ import annotations

import hashlib
import json
import logging
import math
import statistics
import urllib.parse
import urllib.request
from collections import defaultdict
from datetime import datetime, time as dtime, timedelta

from . import config, geo, names

HOME_M = 150.0
NAMING_VER = 2          # bump when the rule changes: every stay is named again (new rows, latest wins)
MIN_HOME_NIGHTS = 3
log = logging.getLogger("trace.naming")


def _m(a, b) -> float:
    la1, lo1, la2, lo2 = map(math.radians, (a[0], a[1], b[0], b[1]))
    h = math.sin((la2 - la1) / 2) ** 2 + math.cos(la1) * math.cos(la2) * math.sin((lo2 - lo1) / 2) ** 2
    return 2 * 6371000 * math.asin(min(1.0, math.sqrt(h)))


def nights(t0: datetime, t1: datetime) -> int:
    """How many 03:00s (local time) a stay covers."""
    a, b = t0.astimezone(config.TZ), t1.astimezone(config.TZ)
    n, d = 0, a.date()
    while d <= b.date():
        if a <= datetime.combine(d, dtime(3), config.TZ) <= b:
            n += 1
        d += timedelta(days=1)
    return n


def detect_home(stays: list[dict]) -> tuple[float, float] | None:
    """stays: [{lat, lon, t0, t1}]. Centre of the stay cluster with the most nights, or None (too few nights)."""
    cells: dict[tuple[int, int], list[dict]] = defaultdict(list)
    for s in stays:
        if s["lat"] is None:
            continue
        n = nights(s["t0"], s["t1"])
        if n:
            cells[(round(s["lat"] / 0.002), round(s["lon"] / 0.003))].append({**s, "n": n})
    best, best_n = None, 0
    for key, members in cells.items():
        # gather the neighbouring cells too, so a home on a cell border is not split in two
        near = [m for dk in (-1, 0, 1) for dl in (-1, 0, 1) for m in cells.get((key[0] + dk, key[1] + dl), [])]
        c = (statistics.median(m["lat"] for m in near), statistics.median(m["lon"] for m in near))
        n = sum(m["n"] for m in near if _m(c, (m["lat"], m["lon"])) <= HOME_M)
        if n > best_n:
            best, best_n = c, n
    return best if best_n >= MIN_HOME_NIGHTS else None


def photon_name(lat: float, lon: float) -> str | None:
    """Street (or the named thing) at a point from your Photon; None when it has nothing. Raises when Photon is down."""
    q = urllib.parse.urlencode({"lat": "%.6f" % lat, "lon": "%.6f" % lon, "limit": 1})
    with urllib.request.urlopen("%s/reverse?%s" % (config.PHOTON_URL, q), timeout=8) as r:
        feats = json.load(r).get("features") or []
    if not feats:
        return None
    p = feats[0].get("properties") or {}
    if p.get("type") == "street" or p.get("osm_key") == "highway":
        return p.get("name")
    return p.get("street") or p.get("name")


def name_of(pt: tuple[float, float], home, places: list[dict], photon=None) -> tuple[str, str]:
    """(name, type) for a stay centre. type: home | place | street (street also covers town fallbacks)."""
    if home is not None and _m(pt, home) <= HOME_M:
        return "Home", "home"
    inside = [p for p in places if _m(pt, (p["lat"], p["lon"])) <= (p["radius_m"] or 100)]
    if inside:
        p = min(inside, key=lambda p: _m(pt, (p["lat"], p["lon"])))
        return p["name"], "place"
    if photon is not None:
        nm = photon(*pt)
        if nm:
            return nm, "street"
    # No street name: the town alone would make every stop in it one place, so the spot (~100 m grid) goes with it.
    # Neighbouring cells of one spot are joined by names.unify; rename the place in the web app to give it a real name.
    town = names.town_name(geo, *pt) or "Somewhere"
    return "%s · %.3f, %.3f" % (town, pt[0], pt[1]), "street"


def user_places(conn) -> list[dict]:
    """Your places from the web app (latest revision, not archived or merged away)."""
    from .places import latest_revs
    out = []
    for pid, r in latest_revs(conn).items():
        if pid.startswith("u") and not r["archived"] and not r["merge_into"] and r["lat"] is not None and r["name"]:
            out.append({"id": pid, "name": r["name"], "type": r["type"], "lat": r["lat"], "lon": r["lon"],
                        "radius_m": r["radius_m"]})
    return sorted(out, key=lambda p: p["id"])


def places_ver(home, places) -> str:
    h = [round(home[0], 4), round(home[1], 4)] if home else None
    return hashlib.sha1(json.dumps([NAMING_VER, h, places, bool(config.PHOTON_URL)], sort_keys=True, default=str)
                        .encode()).hexdigest()[:12]


def run(conn, photon=None) -> dict:
    """Name the live stays that have no name for the current places_ver. Returns counts."""
    rows = conn.execute("SELECT id, t0, t1, lat, lon FROM layer_seg WHERE kind = 'stay' AND superseded_at IS NULL "
                        "AND lat IS NOT NULL ORDER BY t0").fetchall()
    stays = [dict(zip(("id", "t0", "t1", "lat", "lon"), r)) for r in rows]
    places = user_places(conn)
    homes = [p for p in places if (p["type"] or "").lower() == "home" or p["name"].strip().lower() == "home"]
    home = (homes[0]["lat"], homes[0]["lon"]) if homes else detect_home(stays)
    places = [p for p in places if p not in homes] + [dict(p, name="Home") for p in homes]
    ver = places_ver(home, places)
    done = {r[0] for r in conn.execute("SELECT DISTINCT seg_id FROM seg_name WHERE places_ver = %s", (ver,)).fetchall()}
    if photon is None and config.PHOTON_URL:
        photon = photon_name
    todo = [s for s in stays if s["id"] not in done]
    named, kinds, cache = [], defaultdict(int), {}
    for s in todo:
        key = (round(s["lat"], 4), round(s["lon"], 4))
        if key not in cache:
            try:
                cache[key] = name_of((s["lat"], s["lon"]), home, places, photon)
            except OSError as e:          # Photon down: leave the rest for the next run rather than name them by town
                log.warning("photon: %s; %d stay(s) left for the next run", e, len(todo) - len(named))
                break
        nm, ty = cache[key]
        named.append((s["id"], nm, ty, ver))
        kinds[ty] += 1
    with conn.cursor() as cur:
        if named:
            cur.executemany("INSERT INTO seg_name(seg_id, name, type, places_ver) VALUES (%s, %s, %s, %s)", named)
        # one spot, one name: street-named stays close together share the most used name
        cur.execute("SELECT s.id, extract(epoch FROM s.t0), s.lat, s.lon, n.name, n.type FROM layer_seg s JOIN LATERAL "
                    "(SELECT name, type FROM seg_name WHERE seg_id = s.id ORDER BY id DESC LIMIT 1) n ON true "
                    "WHERE s.kind = 'stay' AND s.superseded_at IS NULL AND s.lat IS NOT NULL")
        cur_stays = [dict(zip(("id", "t0", "lat", "lon", "name", "type"), r)) for r in cur.fetchall()]
        locked = {r[0] for r in conn.execute("SELECT place_id FROM place_rev WHERE place_id LIKE 'a-%%' UNION "
                                             "SELECT place_id FROM visit_rev WHERE place_id LIKE 'a-%%'").fetchall()}
        again = [(sid, nm, ty, ver) for sid, (nm, ty) in sorted(names.unify(cur_stays, locked).items())]
        if again:
            cur.executemany("INSERT INTO seg_name(seg_id, name, type, places_ver) VALUES (%s, %s, %s, %s)", again)
    conn.commit()
    return {"named": len(named), "unified": len(again), "home_found": bool(home), "places_ver": ver, **kinds}
