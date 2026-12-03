"""Trips: saved trips (trip_rev, latest wins, deleted = a row with deleted true) and suggested ones
(runs of stays more than 50 km from home lasting one night or more, not overlapping a saved trip)."""
from __future__ import annotations

import re
import statistics
from datetime import date, datetime, timedelta

from . import geo, layers, match, names, places, stats
from .places import Bad, Missing

AWAY_KM = 50.0
MAX_DAYS = 400


def saved(conn, include_deleted=False) -> list[dict]:
    cur = conn.execute("SELECT DISTINCT ON (trip_id) trip_id, name, t0, t1, note, deleted, created_at FROM trip_rev "
                       "ORDER BY trip_id, id DESC")
    rows = [dict(zip(("id", "name", "t0", "t1", "note", "deleted", "created_at"), r)) for r in cur.fetchall()]
    rows = [r for r in rows if include_deleted or not r["deleted"]]
    rows.sort(key=lambda r: r["t0"], reverse=True)
    return rows


def _days(t0: datetime, t1: datetime) -> tuple[date, date]:
    d0 = t0.astimezone(layers.TZ).date()
    d1 = (t1 - timedelta(seconds=1)).astimezone(layers.TZ).date() if t1 > t0 else d0
    return d0, max(d0, min(d1, d0 + timedelta(days=MAX_DAYS)))


def _stays_in(conn, t0, t1) -> list[dict]:
    return [s for s in layers.day_segments(conn, t0, t1) if s["kind"] == "stay" and s["t0"] >= t0 and s["t0"] < t1]


def _countries(stays: list[dict]) -> list[dict]:
    seen: dict[str, str] = {}
    for s in stays:
        if s["lat"] is None:
            continue
        c = geo.country(s["lat"], s["lon"])
        if c and c[0] not in seen:
            seen[c[0]] = c[1]
    return [{"code": k, "name": v} for k, v in seen.items()]


def summarise(conn, t: dict) -> dict:
    d0, d1 = _days(t["t0"], t["t1"])
    st = stats.stats(conn, d0, d1)
    stays = _stays_in(conn, t["t0"], t["t1"])
    return {"id": t.get("id"), "name": t["name"], "t0": t["t0"], "t1": t["t1"], "note": t.get("note") or "",
            "km": st["km"], "by_mode": st["by_mode"], "countries": _countries(stays),
            "places": len({s["name"] for s in stays if s.get("name")}), "days": (d1 - d0).days + 1,
            "source": t.get("source", "user"), "preview": preview(conn, t["t0"], t["t1"])}


PREVIEW_MAX = 160


def preview(conn, t0: datetime, t1: datetime) -> list[list[float]]:
    """A light line for list cards: every journey piece in the trip, flights included, thinned to <= PREVIEW_MAX points."""
    pts: list[list[float]] = []
    for m in match.day_matches(conn, t0, t1):
        if m["t0"] < t0 or m["t0"] >= t1:
            continue
        for p in (m.get("result") or {}).get("pieces") or []:
            if p.get("kind") != "stay":
                pts.extend([c[0], c[1]] for c in p.get("c") or [])
    if len(pts) <= PREVIEW_MAX:
        return pts
    step = len(pts) / PREVIEW_MAX
    return [pts[int(i * step)] for i in range(PREVIEW_MAX)] + [pts[-1]]


def find(conn, tid) -> dict:
    """A saved trip by its number, or a suggestion by its id ('s-YYYY-MM-DD-YYYY-MM-DD'), so it can be opened before saving."""
    if isinstance(tid, str) and tid.startswith("s-"):
        sv = saved(conn)
        t = next((r for r in suggest(conn, sv) if r["id"] == tid), None)
    else:
        try:
            n = int(tid)
        except (TypeError, ValueError):
            raise Missing("no such trip")
        t = next((r for r in saved(conn) if r["id"] == n), None)
    if t is None:
        raise Missing("no such trip")
    return t


def detail(conn, tid) -> dict:
    t = find(conn, tid)
    out = summarise(conn, t)
    d0, d1 = _days(t["t0"], t["t1"])
    st = stats.stats(conn, d0, d1)
    ms = [m for m in match.day_matches(conn, t["t0"], t["t1"]) if m["t0"] >= t["t0"] and m["t0"] < t["t1"]]
    journeys = [{"id": r["id"], "t0": r["t0"], "t1": r["t1"], "status": r["status"], "km": r["km"], "modes": r["modes"] or {},
                 "quality": r["quality"] or {}, "error": r["error"], "n_in": r["n_in"],
                 "pieces": (r.get("result") or {}).get("pieces") or []} for r in ms]
    stays = _stays_in(conn, t["t0"], t["t1"])
    lats, lons = [s["lat"] for s in stays if s["lat"] is not None], [s["lon"] for s in stays if s["lon"] is not None]
    for j in journeys:
        for p in j["pieces"]:
            for c in p.get("c") or []:
                lats.append(c[0]); lons.append(c[1])
    bounds = [[min(lats), min(lons)], [max(lats), max(lons)]] if lats else None
    out.update({"days": [{"date": d["date"], "km": d["km"]} for d in st["days"]], "n_days": out["days"],
                "journeys": journeys, "stays": stays, "bounds": bounds,
                "bbox": {"s": bounds[0][0], "w": bounds[0][1], "n": bounds[1][0], "e": bounds[1][1]} if bounds else None})
    return out


def _check_span(b: dict, need=True):
    from .parse import _ts
    out = {}
    for k in ("t0", "t1"):
        if k in b or need:
            t = _ts(b.get(k)) if isinstance(b.get(k), (str, int, float)) and not isinstance(b.get(k), bool) else None
            if t is None:
                raise Bad("%s must be an ISO time" % k)
            out[k] = t
    return out


def create(conn, b: dict) -> dict:
    name = places._clean_text(b.get("name"), "name", 200, required=True)
    span = _check_span(b)
    if span["t1"] <= span["t0"] or span["t1"] - span["t0"] > timedelta(days=MAX_DAYS):
        raise Bad("t1 must be after t0, within %d days" % MAX_DAYS)
    note = places._clean_text(b.get("note"), "note", 4000) or ""
    tid = conn.execute("SELECT nextval('trip_seq')").fetchone()[0]
    conn.execute("INSERT INTO trip_rev(trip_id, name, t0, t1, note) VALUES (%s,%s,%s,%s,%s)",
                 (tid, name, span["t0"], span["t1"], note))
    conn.commit()
    return {"id": tid, "name": name}


def update(conn, tid: int, b: dict) -> dict:
    cur = next((r for r in saved(conn, include_deleted=True) if r["id"] == tid), None)
    if cur is None:
        raise Missing("no such trip")
    new = {k: cur[k] for k in ("name", "t0", "t1", "note", "deleted")}
    if "name" in b:
        new["name"] = places._clean_text(b["name"], "name", 200, required=True)
    if "note" in b:
        new["note"] = places._clean_text(b["note"], "note", 4000) or ""
    new.update(_check_span(b, need=False))
    if new["t1"] <= new["t0"] or new["t1"] - new["t0"] > timedelta(days=MAX_DAYS):
        raise Bad("t1 must be after t0, within %d days" % MAX_DAYS)
    if "deleted" in b:
        if not isinstance(b["deleted"], bool):
            raise Bad("deleted must be true or false")
        new["deleted"] = b["deleted"]
    conn.execute("INSERT INTO trip_rev(trip_id, name, t0, t1, note, deleted) VALUES (%s,%s,%s,%s,%s,%s)",
                 (tid, new["name"], new["t0"], new["t1"], new["note"], new["deleted"]))
    conn.commit()
    return {"id": tid}


BASE_NIGHTS = 14       # a place slept at this many nights is a base (a second home, a long stay with family), not a trip


def _nights(s: dict) -> int:
    """Local nights a stay covers (it holds 03:00 local time)."""
    a, b = s["t0"].astimezone(layers.TZ), s["t1"].astimezone(layers.TZ)
    first = a.date() if a.hour < 3 else a.date() + timedelta(days=1)
    n = (b.date() - first).days + (1 if b.hour >= 3 else 0)
    return max(n, 0)


def _bases(stays: list[dict], homes: list[dict]) -> list[tuple[float, float]]:
    """Home plus every place (named stays within 1 km of each other) with BASE_NIGHTS+ nights: otherwise a summer
    spent at a second home is suggested as a months-long 'trip' and swallows the real trips inside it."""
    bases = [(statistics.median(s["lat"] for s in homes), statistics.median(s["lon"] for s in homes))]
    groups: list[list] = []                       # [centre, nights]
    for s in stays:
        n = _nights(s)
        if not n:
            continue
        for g in groups:
            if layers.dist(g[0], (s["lat"], s["lon"])) <= 1000:
                g[1] += n
                break
        else:
            groups.append([(s["lat"], s["lon"]), n])
    bases += [g[0] for g in groups if g[1] >= BASE_NIGHTS]
    return bases


def trip_name(main: dict) -> str:
    """A suggested trip's name from its longest stay: the city (GeoNames, >= 15000 people), else the area Photon put in the
    stay's name in brackets ('near Station Road (Springfield)' -> 'Springfield'), else the stay's own name, else the country."""
    c = geo.city(main["lat"], main["lon"])
    if c:
        return c["name"]
    nm = (main.get("name") or "").strip()
    m = re.search(r"\(([^()]+)\)\s*$", nm)
    if m:
        return m.group(1).strip()
    if nm and not names.is_fallback(nm) and nm.lower() != "home":
        return nm[5:].strip() if nm.startswith("near ") else nm
    co = geo.country(main["lat"], main["lon"])
    return (co[1] if co else None) or "Trip"


def suggest(conn, saved_trips: list[dict]) -> list[dict]:
    """Runs of consecutive stays > 50 km from home that span at least one local midnight, not overlapping a saved trip."""
    rows = conn.execute(
        "SELECT s.id, s.t0, s.t1, s.lat, s.lon, nm.name FROM layer_seg s LEFT JOIN LATERAL (SELECT name FROM seg_name "
        "WHERE seg_id = s.id ORDER BY id DESC LIMIT 1) nm ON true WHERE s.superseded_at IS NULL AND s.kind = 'stay' "
        "AND s.lat IS NOT NULL ORDER BY s.t0").fetchall()
    stays = [dict(zip(("id", "t0", "t1", "lat", "lon", "name"), r)) for r in rows]
    homes = [s for s in stays if (s["name"] or "").lower() == "home"]
    if not homes:
        return []
    bases = _bases(stays, homes)

    def away(s) -> bool:
        return all(layers.dist(b, (s["lat"], s["lon"])) / 1000 > AWAY_KM for b in bases)

    runs, cur = [], []
    for s in stays:
        if away(s):
            cur.append(s)
        elif cur:
            runs.append((cur, s)); cur = []
    if cur:
        runs.append((cur, None))
    prev_end = {}
    for a, b in zip(stays, stays[1:]):
        prev_end[b["id"]] = a["t1"]
    out = []
    for run, after in runs:
        t0 = prev_end.get(run[0]["id"], run[0]["t0"])        # leaving home .. arriving home, so the journeys count
        t1 = after["t0"] if after else run[-1]["t1"]
        if t0.astimezone(layers.TZ).date() == run[-1]["t1"].astimezone(layers.TZ).date():
            continue                                         # no night away
        if run[0]["t0"].astimezone(layers.TZ).date() == run[-1]["t1"].astimezone(layers.TZ).date():
            continue
        if any(t["t0"] < t1 and t["t1"] > t0 for t in saved_trips):
            continue
        main = max(run, key=lambda s: s["t1"] - s["t0"])
        name = trip_name(main)
        sid = "s-%s-%s" % (t0.astimezone(layers.TZ).date().isoformat(), t1.astimezone(layers.TZ).date().isoformat())
        out.append({"id": sid, "name": name, "t0": t0, "t1": t1, "note": "", "source": "suggested"})
    out.sort(key=lambda r: r["t0"], reverse=True)
    return out


def listing(conn) -> dict:
    sv = saved(conn)
    trips = [summarise(conn, {**t, "source": "user"}) for t in sv]
    sug = [summarise(conn, t) for t in suggest(conn, sv)]
    return {"trips": trips, "suggested": sug}
