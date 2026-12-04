"""Insights for one local year: distance, modes, days out, months, countries and cities (offline reverse
geocoding, trace/geo.py), top places and records. Numbers only, no goals or targets."""
from __future__ import annotations

from collections import defaultdict
from datetime import date, datetime, timedelta, timezone

from . import geo, kinds, layers, places, stats

MIN_HOUR_SAMPLES = 2        # a country counts for a day from fixes alone when seen in at least 2 different hours


def years(conn, now_year: int) -> list[int]:
    ys = {int(y) for (y,) in conn.execute(
        "SELECT DISTINCT extract(year FROM t0 AT TIME ZONE current_setting('TimeZone')) FROM layer_seg WHERE superseded_at IS NULL")}
    ys.add(now_year)
    return sorted(ys, reverse=True)


def _dates(a, b) -> list[date]:
    d0, d1 = a.astimezone(layers.TZ).date(), b.astimezone(layers.TZ).date()
    return [d0 + timedelta(n) for n in range(min((d1 - d0).days, 400) + 1)]


def _place_days(stays: list[dict], samples: list[tuple]) -> tuple[dict, dict]:
    """-> (country code -> {name, days set}, city key -> {name, country, days set})"""
    cdays: dict[str, dict] = {}
    ydays: dict[tuple, dict] = {}
    for s in stays:
        if s["lat"] is None:
            continue
        ds = _dates(s["t0"], s["t1"])
        c = geo.country(s["lat"], s["lon"])
        if c:
            cdays.setdefault(c[0], {"name": c[1], "days": set()})["days"].update(ds)
        ci = geo.city(s["lat"], s["lon"])
        if ci:
            ydays.setdefault((ci["name"], ci["country"]), {"name": ci["name"], "country": ci["country"], "days": set()})["days"].update(ds)
    hours: dict[tuple, set] = defaultdict(set)
    for day, hr, lat, lon in samples:
        c = geo.country(lat, lon)
        if c:
            hours[(c[0], c[1], day)].add(hr)
    for (code, name, day), hs in hours.items():
        if len(hs) >= MIN_HOUR_SAMPLES:
            cdays.setdefault(code, {"name": name, "days": set()})["days"].add(day)
    return cdays, ydays


def _stays_samples(conn, t0, t1) -> tuple[list[dict], list[tuple]]:
    """Live stays starting in [t0, t1) and one fix per local (day, hour) in it (None = open)."""
    t0 = t0 or datetime(1990, 1, 1, tzinfo=timezone.utc)
    t1 = t1 or datetime(2200, 1, 1, tzinfo=timezone.utc)
    stays = [dict(zip(("t0", "t1", "lat", "lon", "name"), r)) for r in conn.execute(
        "SELECT s.t0, s.t1, s.lat, s.lon, nm.name FROM layer_seg s LEFT JOIN LATERAL (SELECT name FROM seg_name WHERE seg_id = s.id "
        "ORDER BY id DESC LIMIT 1) nm ON true WHERE s.superseded_at IS NULL AND s.kind = 'stay' AND s.t0 >= %s AND s.t0 < %s "
        "ORDER BY s.t0", (t0, t1))]
    samples = [(day, int(hr), lat, lon) for day, hr, lat, lon in conn.execute(
        "SELECT DISTINCT ON (day, hr) day, hr, lat, lon FROM (SELECT (ts AT TIME ZONE current_setting('TimeZone'))::date AS day, "
        "extract(hour FROM ts AT TIME ZONE current_setting('TimeZone')) AS hr, lat, lon, ts FROM fix WHERE ts >= %s AND ts < %s "
        "AND (acc IS NULL OR acc <= %s) AND id NOT IN (SELECT fix_id FROM excluded_fix)) q ORDER BY day, hr, ts",
        (t0, t1, layers.ACC_MAX))]
    return stays, samples


def visited(conn, t0, t1) -> list[dict]:
    """Countries seen in [t0, t1) by the same rule as insights (a stay there, or fixes in 2+ hours of one day):
    [{code, name, days, first, last}], most days first."""
    stays, samples = _stays_samples(conn, t0, t1)
    cdays, _ = _place_days(stays, samples)
    out = []
    for code, v in cdays.items():
        ds = sorted(v["days"])
        out.append({"code": code, "name": v["name"], "days": len(ds), "first": ds[0].isoformat(), "last": ds[-1].isoformat()})
    return sorted(out, key=lambda c: (-c["days"], c["name"]))


def _out(d: dict, year: int, **kw) -> dict:
    days = sorted(x for x in d["days"] if x.year == year)
    return {**kw, "days": len(days), "first": days[0].isoformat() if days else None,
            "last": days[-1].isoformat() if days else None}


def insights(conn, year: int, now_year: int) -> dict:
    d0, d1 = date(year, 1, 1), date(year, 12, 31)
    t0, _ = layers.local_day(d0)
    _, t1 = layers.local_day(d1)
    st = stats.stats(conn, d0, d1)
    months: dict[str, dict] = {}
    for d in st["days"]:
        m = months.setdefault(d["date"][:7], {"month": d["date"][:7], "km": 0.0, "by_mode": defaultdict(float),
                                              "days_out": 0, "moving_min": 0, "trips": 0})
        m["km"] += d["km"]; m["moving_min"] += d["moving_min"]; m["trips"] += d["trips"]
        m["days_out"] += 1 if d["km"] >= 0.3 else 0
        for k, v in d["by_mode"].items():
            m["by_mode"][k] += v
    mlist = []
    for k in sorted(months):
        m = months[k]
        m["km"] = round(m["km"], 2)
        m["by_mode"] = {a: round(b, 2) for a, b in sorted(m["by_mode"].items(), key=lambda kv: -kv[1])}
        mlist.append(m)
    stays, samples = _stays_samples(conn, t0, t1)
    cdays, ydays = _place_days(stays, samples)
    # each day's countries (most-visited country first), so the calendar can colour by country
    rank = {k: -len(v["days"]) for k, v in cdays.items()}
    day_countries: dict[str, list] = defaultdict(list)
    for code in sorted(cdays, key=lambda k: (rank[k], k)):
        for dd in cdays[code]["days"]:
            if dd.year == year:
                day_countries[dd.isoformat()].append(code)
    countries = sorted((_out(v, year, code=k, name=v["name"]) for k, v in cdays.items()), key=lambda c: (-c["days"], c["name"]))
    cities = sorted((_out(v, year, name=v["name"], country=v["country"]) for v in ydays.values()),
                    key=lambda c: (-c["days"], c["name"]))
    countries = [c for c in countries if c["days"]]
    cities = [c for c in cities if c["days"]]
    top = [{"place_id": p["id"], "name": p["name"], "visits": p["visits"], "minutes": p["minutes"]}
           for p in places.list_places(conn, t0, t1) if p["type"] != "street" and not p["archived"] and p["visits"]][:10]
    longest_day = max(st["days"], key=lambda d: d["km"] - d["by_mode"].get("flight", 0.0), default=None)
    lj = conn.execute("SELECT t0, km, mode FROM layer_seg WHERE superseded_at IS NULL AND kind = 'trip' AND t0 >= %s AND t0 < %s "
                      "AND coalesce(mode, '') <> 'flight' AND km IS NOT NULL ORDER BY km DESC LIMIT 1", (t0, t1)).fetchone()
    per_day: dict[str, set] = defaultdict(set)
    for s in stays:
        if s["name"]:
            per_day[s["t0"].astimezone(layers.TZ).date().isoformat()].add(s["name"])
    mp = max(per_day.items(), key=lambda kv: len(kv[1]), default=None)
    km_ld = (longest_day["km"] - longest_day["by_mode"].get("flight", 0.0)) if longest_day else 0
    return {"years": years(conn, now_year), "year": year, "km": st["km"], "by_mode": st["by_mode"],
            "moving_min": st["moving_min"], "days_out": st["days_out"], "trips": st["trips"],
            "countries": countries, "cities": cities, "months": mlist, "place_kinds": kinds.summary(conn, year, now_year),
            "days": [{"date": d["date"], "km": d["km"], "heat": d["heat"],
                      "countries": day_countries.get(d["date"], []),
                      "country": (day_countries.get(d["date"]) or [None])[0]} for d in st["days"]], "top_places": top,
            "records": {"longest_day": {"date": longest_day["date"], "km": round(km_ld, 2)} if longest_day and km_ld > 0 else None,
                        "longest_journey": {"t0": lj[0], "km": round(lj[1], 2), "mode": lj[2]} if lj else None,
                        "most_places_day": {"date": mp[0], "n": len(mp[1])} if mp else None}}
