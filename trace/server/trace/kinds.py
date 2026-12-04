"""Kinds of place (Home, Shopping, Pubs and bars, ...), the time spent at each kind, and short notes on what changed.

A place's kind, first match wins:
  1. yours: set on the Places page (place_rev.kind);
  2. Home: the place Trace found or you made as home;
  3. what the map says it is: a feature with the place's own name within MATCH_M of it in your Photon
     (TRACE_PHOTON_URL), its OpenStreetMap tag mapped by osm_kind (amenity=pub -> pub). Looked up once per name and
     kept in place_kind (append-only, latest wins), so a rename looks again;
  4. none: counted as 'Not sorted' until you pick one.
Only the name is trusted, never the nearest thing: next to a supermarket the nearest feature can be a dry cleaner,
next to a climbing wall a road. Without Photon only 1 and 2 apply.

When Photon is reachable only from the host, not from the app's container, the host can do the lookups:
    python -m trace.kinds todo            -> JSON [{id, name, lat, lon}] of places waiting for a lookup
    python -m trace.kinds apply < f.json  -> {place id: [Photon features]} from the host, kept like a lookup here
"""
from __future__ import annotations

import json
import logging
import os
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
from collections import Counter
from datetime import date, datetime, timedelta, timezone

from . import layers, places

log = logging.getLogger("trace.kinds")

# (key, label, phrase for "More time ..." sentences); the order is the order of the Places page menu
KINDS = [
    ("home", "Home", "at home"),
    ("shopping", "Shopping", "shopping"),
    ("pub", "Pubs and bars", "at pubs and bars"),
    ("food", "Cafés and food", "at cafés and places to eat"),
    ("sport", "Sport and fitness", "on sport and fitness"),
    ("study", "Study", "studying"),
    ("work", "Work", "at work"),
    ("culture", "Arts and culture", "at arts and culture"),
    ("outdoors", "Parks and outdoors", "in parks and outdoors"),
    ("travel", "Travel", "at stations, airports and hotels"),
    ("health", "Health", "at health places"),
    ("people", "Friends and family", "with friends and family"),
    ("other", "Other", "at other places"),
]
KIND_KEYS = {k for k, _, _ in KINDS}
UNSORTED = "unsorted"
PHOTON_URL = os.environ.get("TRACE_PHOTON_URL", "").strip().rstrip("/")
MATCH_M = 200.0          # a feature with the place's name further than this is another branch, not this place
KIND_VER = 1             # bump when osm_kind or the matching changes: every place is looked up again

_AMENITY = {
    "pub": "pub", "bar": "pub", "biergarten": "pub", "nightclub": "pub",
    "cafe": "food", "restaurant": "food", "fast_food": "food", "food_court": "food", "ice_cream": "food",
    "university": "study", "college": "study", "school": "study", "library": "study",
    "cinema": "culture", "theatre": "culture", "arts_centre": "culture", "music_venue": "culture",
    "events_venue": "culture", "concert_hall": "culture", "community_centre": "culture",
    "pharmacy": "shopping", "marketplace": "shopping",
    "hospital": "health", "clinic": "health", "doctors": "health", "dentist": "health",
    "bus_station": "travel", "ferry_terminal": "travel",
}
_LEISURE = {
    "sports_centre": "sport", "fitness_centre": "sport", "swimming_pool": "sport", "stadium": "sport",
    "sports_hall": "sport", "ice_rink": "sport", "pitch": "sport", "track": "sport", "golf_course": "sport",
    "bowling_alley": "sport", "climbing": "sport", "horse_riding": "sport",
    "park": "outdoors", "garden": "outdoors", "nature_reserve": "outdoors", "playground": "outdoors",
    "common": "outdoors", "dog_park": "outdoors",
}
_TOURISM = {
    "museum": "culture", "gallery": "culture", "theme_park": "culture", "zoo": "culture", "aquarium": "culture",
    "hotel": "travel", "hostel": "travel", "guest_house": "travel", "motel": "travel", "apartment": "travel",
    "camp_site": "outdoors", "viewpoint": "outdoors",
}
_BUILDING = {"university": "study", "college": "study", "school": "study", "supermarket": "shopping",
             "retail": "shopping", "train_station": "travel", "hospital": "health", "stadium": "sport"}


def osm_kind(key: str | None, value: str | None) -> str | None:
    """The kind an OpenStreetMap tag means, or None (roads, postcodes, buildings without a use, benches...)."""
    key, value = (key or "").lower(), (value or "").lower()
    if key == "shop":
        return None if value in ("vacant", "no") else "shopping"
    if key == "amenity":
        return _AMENITY.get(value)
    if key == "leisure":
        return _LEISURE.get(value)
    if key == "tourism":
        return _TOURISM.get(value)
    if key == "building":
        return _BUILDING.get(value)
    if key == "sport" or (key == "club" and value == "sport"):
        return "sport"
    if key == "office":
        return "work"
    if key == "railway" and value in ("station", "halt"):
        return "travel"
    if key == "public_transport" and value == "station":
        return "travel"
    if key == "aeroway" and value in ("aerodrome", "terminal"):
        return "travel"
    if key == "natural" and value in ("peak", "beach", "wood", "heath", "cliff"):
        return "outdoors"
    return None


def _norm(s: str) -> str:
    s = (s or "").lower().replace("&", " and ")
    s = re.sub(r"[^\w\s]", " ", s)
    return " ".join(w for w in s.split() if w != "the")


def same_name(place: str, feature: str) -> bool:
    """Is `feature` (a map name) this place? 'Boulder Hall' ~ 'The Boulder Hall', 'Fresco' ~ 'Fresco Westside':
    the feature's name holds the place's whole, in whole words ('Bar' !~ 'Barton'). Never the other way round: a place
    called 'near Station Road (Northfield)' is not Northfield station."""
    a, b = _norm(place), _norm(feature)
    if not a or not b:
        return False
    return a == b or (len(a) >= 4 and (" " + a + " ") in (" " + b + " "))


def pick(name: str, lat: float, lon: float, feats: list[dict]) -> tuple[str | None, str | None]:
    """(kind, 'key=value') from Photon features: only features named like the place and within MATCH_M count; the kind
    most of them agree on wins, then the nearest. (None, None) when none do."""
    seen, cands = set(), []
    for f in feats:
        p = f.get("properties") or {}
        c = (f.get("geometry") or {}).get("coordinates")
        if not c or len(c) < 2 or not p.get("name") or not same_name(name, p["name"]):
            continue
        kind = osm_kind(p.get("osm_key"), p.get("osm_value"))
        if kind is None:
            continue
        ident = (p.get("osm_type"), p.get("osm_id")) if p.get("osm_id") is not None else (round(c[0], 6), round(c[1], 6), p["name"])
        if ident in seen:
            continue
        seen.add(ident)
        d = layers.dist((lat, lon), (c[1], c[0]))
        if d <= MATCH_M:
            cands.append((d, kind, "%s=%s" % (p.get("osm_key"), p.get("osm_value"))))
    if not cands:
        return None, None
    votes = Counter(k for _, k, _ in cands)
    best = min(cands, key=lambda c: (-votes[c[1]], c[0]))
    return best[1], best[2]


def _photon(path: str, params: dict) -> list[dict]:
    url = "%s/%s?%s" % (PHOTON_URL, path, urllib.parse.urlencode(params))
    try:
        with urllib.request.urlopen(url, timeout=8) as r:
            return json.load(r).get("features") or []
    except urllib.error.HTTPError as e:        # Photon answered but not this question (an older one without radius)
        log.info("photon %s: HTTP %s", path, e.code)
        return []


def photon_kind(name: str, lat: float, lon: float) -> tuple[str | None, str | None]:
    """Look the place up by name near it, plus what is around it. Raises OSError when Photon is down."""
    feats = _photon("api", {"q": name, "lat": "%.6f" % lat, "lon": "%.6f" % lon, "limit": 10})
    feats += _photon("reverse", {"lat": "%.6f" % lat, "lon": "%.6f" % lon, "limit": 20, "radius": MATCH_M / 1000})
    return pick(name, lat, lon, feats)


def lookup_key(name: str) -> str:
    return "%d|%s" % (KIND_VER, name)


def street_named(p: dict, rev: dict | None) -> bool:
    """Trace named it after the street it is on ('near Station Road'): the name says nothing about what the place is.
    Once you rename it, the new name is looked up."""
    return p.get("type") == "street" and not (rev and rev.get("name"))


def is_home(p: dict, rev: dict | None) -> bool:
    return p.get("type") == "home" or bool(rev and rev.get("type") == "home") or (p.get("name") or "").strip().lower() == "home"


def _auto(conn) -> dict[str, tuple]:
    """place_id -> (lookup key, kind, osm) from the latest lookup."""
    return {pid: (k, kind, osm) for pid, k, kind, osm in conn.execute(
        "SELECT DISTINCT ON (place_id) place_id, key, kind, osm FROM place_kind ORDER BY place_id, id DESC").fetchall()}


def annotate(conn, plist: list[dict], revs: dict[str, dict]) -> None:
    """Set kind ('home', 'pub', ... or None), kind_by ('you' | 'home' | 'map' | None) and kind_auto (what it would be
    without yours) on each place of places.list_places."""
    auto = _auto(conn)
    for p in plist:
        r = revs.get(p["id"])
        a = auto.get(p["id"])
        if is_home(p, r):
            ka, by = "home", "home"
        elif a and a[0] == lookup_key(p["name"]) and a[1] in KIND_KEYS and not street_named(p, r):
            ka, by = a[1], "map"
        else:
            ka, by = None, None
        mine = r.get("kind") if r else None
        p["kind_auto"] = ka
        p["kind"], p["kind_by"] = (mine, "you") if mine in KIND_KEYS else (ka, by)


def pending(conn) -> list[dict]:
    """Places whose name has no lookup yet: not home, not named after their street, not merged away."""
    revs = places.latest_revs(conn)
    auto = _auto(conn)
    return [p for p in places.list_places(conn)
            if p["lat"] is not None and p["name"] and not p.get("merge_into") and not is_home(p, revs.get(p["id"]))
            and not street_named(p, revs.get(p["id"]))
            and (auto.get(p["id"]) or (None,))[0] != lookup_key(p["name"])]


def fill(conn, lookup=None, limit: int = 300, features: dict | None = None) -> dict:
    """Look up the places whose name has no lookup yet (at most `limit` a run). lookup(name, lat, lon) ->
    (kind, osm); default Photon (nothing to do without TRACE_PHOTON_URL). features: {place id: [Photon features]}
    fetched elsewhere (the host); only those places are done."""
    if features is not None:
        todo = [p for p in pending(conn) if p["id"] in features]
        lookup = None
    else:
        if lookup is None:
            if not PHOTON_URL:
                return {"looked_up": 0}
            lookup = photon_kind
        todo = pending(conn)
    rows = []
    for p in todo[:limit]:
        try:
            kind, osm = (pick(p["name"], p["lat"], p["lon"], features[p["id"]]) if features is not None
                         else lookup(p["name"], p["lat"], p["lon"]))
        except OSError as e:                     # Photon down: the rest wait for the next run
            log.warning("photon: %s; %d place(s) left for the next run", e, len(todo) - len(rows))
            break
        rows.append((p["id"], lookup_key(p["name"]), kind if kind in KIND_KEYS else None, osm))
    if rows:
        with conn.cursor() as cur:
            cur.executemany("INSERT INTO place_kind(place_id, key, kind, osm) VALUES (%s, %s, %s, %s)", rows)
        conn.commit()
    return {"looked_up": len(rows), "found": sum(1 for r in rows if r[2]), "left": max(0, len(todo) - len(rows))}


# ------------------------------------------------------------------ time per kind + what changed
CHANGE_MIN = {"weeks": 120, "year": 600}     # a change smaller than 2 h in 4 weeks (10 h in a year) is not a note
CHANGE_RATIO = 0.3                            # ... nor one under 30 %
WINDOW_DAYS = 28


def _overlap(s: dict, t0: datetime, t1: datetime) -> float:
    a, b = max(s["t0"], t0), min(s["t1"], t1)
    return max(0.0, (b - a).total_seconds() / 60)


def _stays(conn):
    """Every live stay with its place (after your visit edits and merges); declined visits left out."""
    revs = places.latest_revs(conn)
    everything = places._stays(conn, None, None)
    places.assign(everything, revs, places._visit_status(conn))
    return [s for s in everything if s["status"] != "declined"], revs


def _tally(stays, kind_of, t0, t1):
    """kind -> {minutes, visits, places: {pid: [minutes, visits]}} for the time inside [t0, t1)."""
    out: dict[str, dict] = {}
    for s in stays:
        m = _overlap(s, t0, t1)
        if m <= 0:
            continue
        k = kind_of(s["place_id"])
        a = out.setdefault(k, {"minutes": 0.0, "visits": 0, "places": {}})
        a["minutes"] += m
        a["visits"] += 1
        pp = a["places"].setdefault(s["place_id"], [0.0, 0])
        pp[0] += m
        pp[1] += 1
    return out


def _changes(now: dict, before: dict, scale: str) -> list[dict]:
    out = []
    for k, label, phrase in KINDS:
        a = (now.get(k) or {}).get("minutes", 0.0)
        b = (before.get(k) or {}).get("minutes", 0.0)
        if abs(a - b) < CHANGE_MIN[scale] or abs(a - b) < CHANGE_RATIO * max(a, b):
            continue
        out.append({"type": "kind", "kind": k, "label": label, "phrase": phrase, "now_min": round(a), "before_min": round(b)})
    out.sort(key=lambda c: -abs(c["now_min"] - c["before_min"]))
    return out[:4]


def _place_changes(now: dict, before: dict, names: dict, ever_before: set) -> list[dict]:
    """New regulars (2+ visits now, never before the window) and places you stopped going to (3+ visits in the window
    before, none now)."""
    def per_place(t):
        o: dict = {}
        for k, a in t.items():
            if k == "home":
                continue
            for pid, (m, v) in a["places"].items():
                if pid:
                    o[pid] = (o.get(pid, (0, 0))[0] + m, o.get(pid, (0, 0))[1] + v)
        return o
    pn, pb = per_place(now), per_place(before)
    new = sorted(((v, pid) for pid, (m, v) in pn.items() if v >= 2 and pid not in ever_before), reverse=True)[:2]
    gone = sorted(((v, pid) for pid, (m, v) in pb.items() if v >= 3 and pid not in pn), reverse=True)[:2]
    return ([{"type": "new_place", "place_id": pid, "name": names.get(pid, pid), "visits": v} for v, pid in new]
            + [{"type": "stopped", "place_id": pid, "name": names.get(pid, pid), "visits": v} for v, pid in gone])


def _day(d: date):
    """(start, end) of a local day: layers.local_day, called london_day in older copies."""
    return (getattr(layers, "local_day", None) or getattr(layers, "london_day"))(d)


def summary(conn, year: int, now_year: int, now: datetime | None = None) -> dict:
    """Insights' 'Where your time goes' for one local year, and what changed: the last 4 weeks against the 4 before
    (this year), or the year against the one before (past years)."""
    plist = places.list_places(conn)
    stays, revs = _stays(conn)
    annotate(conn, plist, revs)
    kind = {p["id"]: p["kind"] for p in plist}
    names = {p["id"]: p["name"] for p in plist}
    kind_of = lambda pid: kind.get(pid) or UNSORTED                     # noqa: E731
    y0, _ = _day(date(year, 1, 1))
    _, y1 = _day(date(year, 12, 31))
    year_t = _tally(stays, kind_of, y0, y1)
    labels = {k: label for k, label, _ in KINDS}
    rows = []
    for k, a in year_t.items():
        top = sorted(a["places"].items(), key=lambda kv: -kv[1][0])[:3]
        rows.append({"kind": k, "label": labels.get(k, "Not sorted"), "minutes": round(a["minutes"]), "visits": a["visits"],
                     "places": [{"place_id": pid, "name": names.get(pid) or "Unnamed", "minutes": round(m), "visits": v}
                                for pid, (m, v) in top]})
    rows.sort(key=lambda r: (r["kind"] == UNSORTED, -r["minutes"]))
    if year == now_year:
        end = min(now or datetime.now(timezone.utc), y1)
        w1 = end - timedelta(days=WINDOW_DAYS)
        w0 = w1 - timedelta(days=WINDOW_DAYS)
        cur, prev, scale, period = _tally(stays, kind_of, w1, end), _tally(stays, kind_of, w0, w1), "weeks", "weeks"
        ever_before = {s["place_id"] for s in stays if s["t0"] < w1}
    else:
        p0, _ = _day(date(year - 1, 1, 1))
        cur, prev, scale, period = year_t, _tally(stays, kind_of, p0, y0), "year", "year"
        ever_before = {s["place_id"] for s in stays if s["t0"] < y0}
    has_before = any(a["minutes"] > 0 for a in prev.values())
    changes = (_changes(cur, prev, scale) + _place_changes(cur, prev, names, ever_before)) if has_before else []
    return {"kinds": rows, "changes": changes, "period": period, "window_days": WINDOW_DAYS,
            "kind_list": [{"kind": k, "label": label} for k, label, _ in KINDS]}


def main(argv=None) -> int:
    """python -m trace.kinds todo | apply (see the module notes)."""
    import psycopg
    from . import db
    argv = sys.argv[1:] if argv is None else argv
    if argv[:1] not in (["todo"], ["apply"]):
        print("usage: python -m trace.kinds todo | apply < features.json", file=sys.stderr)
        return 2
    with psycopg.connect(db.DSN) as conn:
        db.migrate(conn)
        conn.commit()
        if argv[0] == "todo":
            print(json.dumps([{"id": p["id"], "name": p["name"], "lat": p["lat"], "lon": p["lon"]} for p in pending(conn)]))
        else:
            feats = json.load(sys.stdin)
            if not isinstance(feats, dict) or not all(isinstance(v, list) for v in feats.values()):
                print("apply: expected {place id: [features]}", file=sys.stderr)
                return 2
            print(json.dumps(fill(conn, features=feats)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
