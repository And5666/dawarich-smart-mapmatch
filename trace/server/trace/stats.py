"""Trace stats over a range of local days (range statistics + calendar heat, after Dawarich's).

Distance by mode comes from L3 where the engine snapped a journey to the map (status ok), else from the L2 legs
(bike -> cycle, vehicle -> drive, walk/short -> walk, flight gaps -> flight), so a day's numbers match what its
page shows. No goals or targets: numbers only.
"""
from __future__ import annotations

from collections import defaultdict
from datetime import date, datetime, timedelta

from . import layers

L2_TO_MODE = {"bike": "cycle", "vehicle": "drive", "walk": "walk", "short": "walk", "flight": "flight"}
HEAT_KM = (0.0, 2.0, 6.0, 15.0, 30.0)      # heat 1..5: moved at least this far (any fix at all = 1)


def _day(t: datetime) -> str:
    return t.astimezone(layers.TZ).date().isoformat()


def heat(km: float, points: int) -> int:
    if not points:
        return 0
    return max(i + 1 for i, lim in enumerate(HEAT_KM) if km >= lim)


def summarise(trips: list[dict], matches: list[dict], stays: list[dict], points: dict[str, int],
              d0: date, d1: date) -> dict:
    """trips: live L2 trips/gaps {t0, t1, km, mode, kind}; matches: live L3 {t0, t1, modes, status};
    stays: live L2 stays {t0, t1, name}; points: {day: raw fix count}. Days d0..d1 inclusive."""
    days = {(d0 + timedelta(n)).isoformat(): {"km": 0.0, "by_mode": defaultdict(float), "moving_min": 0.0, "trips": 0,
                                               "stays": 0, "points": points.get((d0 + timedelta(n)).isoformat(), 0)}
            for n in range((d1 - d0).days + 1)}
    # The engine's modes only count where it used the map (status ok: road/rail fit informs the mode, e.g. trains).
    # 'raw' = kept as recorded (abroad: no map; detailed watch tracks): its modes are a speed guess, coarser than L2's
    # legs (a ride + walk + ride + drive can come back as one long "drive"), so L2 counts there.
    ok = [m for m in matches if m["status"] == "ok" and m.get("modes") is not None]
    for m in ok:
        d = days.get(_day(m["t0"]))
        if d is None:
            continue
        for mode, km in (m["modes"] or {}).items():
            d["by_mode"][mode] += km
        d["moving_min"] += (m["t1"] - m["t0"]).total_seconds() / 60
        d["trips"] += 1
    for t in trips:
        if any(m["t0"] <= t["t0"] and t["t1"] <= m["t1"] for m in ok):
            continue                                  # counted through its matched journey
        d = days.get(_day(t["t0"]))
        mode = L2_TO_MODE.get(t["mode"] or "")
        if d is None or mode is None or not t["km"]:
            continue
        d["by_mode"][mode] += t["km"]
        if t["kind"] == "trip" or mode == "flight":
            d["moving_min"] += (t["t1"] - t["t0"]).total_seconds() / 60
            d["trips"] += 1
    places = set()
    for s in stays:
        d = days.get(_day(s["t0"]))
        if d is not None:
            d["stays"] += 1
            if s.get("name"):
                places.add(s["name"])
    tot = defaultdict(float)
    out_days = []
    for k, d in days.items():
        d["by_mode"] = {m: round(v, 2) for m, v in sorted(d["by_mode"].items(), key=lambda kv: -kv[1]) if v >= 0.005}
        d["km"] = round(sum(d["by_mode"].values()), 2)
        for m, v in d["by_mode"].items():
            tot[m] += v
        d["moving_min"] = round(d["moving_min"])
        d["heat"] = heat(d["km"] - d["by_mode"].get("flight", 0.0), d["points"])
        out_days.append({"date": k, **d})
    km = sum(tot.values())
    return {"start": d0.isoformat(), "end": d1.isoformat(), "distance_meters": round(km * 1000),
            "km": round(km, 2), "by_mode": {m: round(v, 2) for m, v in sorted(tot.items(), key=lambda kv: -kv[1])},
            "points": sum(d["points"] for d in out_days), "moving_min": sum(d["moving_min"] for d in out_days),
            "trips": sum(d["trips"] for d in out_days), "stays": sum(d["stays"] for d in out_days),
            "places": len(places), "days_out": sum(1 for d in out_days if d["km"] >= 0.3), "days": out_days}


def stats(conn, d0: date, d1: date) -> dict:
    t0, _ = layers.local_day(d0)
    _, t1 = layers.local_day(d1)
    segs = conn.execute(
        "SELECT s.kind, s.t0, s.t1, s.km, s.mode, nm.name FROM layer_seg s LEFT JOIN LATERAL (SELECT name FROM seg_name "
        "WHERE seg_id = s.id ORDER BY id DESC LIMIT 1) nm ON true WHERE s.superseded_at IS NULL AND s.t0 >= %s AND s.t0 < %s",
        (t0, t1)).fetchall()
    trips = [{"kind": k, "t0": a, "t1": b, "km": km, "mode": m} for k, a, b, km, m, _ in segs if k in ("trip", "gap")]
    stays = [{"t0": a, "t1": b, "name": n} for k, a, b, _, _, n in segs if k == "stay"]
    matches = [{"t0": a, "t1": b, "modes": m, "status": s} for a, b, m, s in conn.execute(
        "SELECT t0, t1, modes, status FROM layer_match WHERE superseded_at IS NULL AND t0 >= %s AND t0 < %s", (t0, t1))]
    points = {d.isoformat(): n for d, n in conn.execute(
        "SELECT (ts AT TIME ZONE current_setting('TimeZone'))::date, count(*) FROM fix WHERE ts >= %s AND ts < %s GROUP BY 1", (t0, t1))}
    return summarise(trips, matches, stays, points, d0, d1)
