"""Trace places + heat (the Places panel and the heatmap). Read-only views over L2 stays + names and raw fixes.

places: every named stay grouped by its name (L4 seg_name, latest per stay): visits, total time, first/last visit,
        where (median of its stays). "home" included; street names are kept apart from saved places by `type`.
heat:   fixes binned on a ~50 m grid (0.0005 deg lat, scaled lon) over a range of local days, poor fixes (> 100 m)
        left out, each cell = how many minutes you were seen there (one count per cell per minute, so a phone logging
        every second and one logging every minute weigh the same).
"""
from __future__ import annotations

import math
import statistics
from datetime import date

from . import db, layers

CELL = 0.0005


def group_places(rows: list[tuple]) -> list[dict]:
    """rows: (name, type, t0, t1, lat, lon) for live named stays -> one dict per name, most visited first."""
    by: dict[str, dict] = {}
    for name, typ, t0, t1, lat, lon in rows:
        p = by.setdefault(name, {"name": name, "type": typ, "visits": 0, "minutes": 0.0, "first": t0, "last": t1,
                                 "_lat": [], "_lon": []})
        p["visits"] += 1
        p["minutes"] += (t1 - t0).total_seconds() / 60
        p["first"] = min(p["first"], t0)
        p["last"] = max(p["last"], t1)
        if lat is not None:
            p["_lat"].append(lat)
            p["_lon"].append(lon)
    out = []
    for p in by.values():
        lat, lon = p.pop("_lat"), p.pop("_lon")
        p["lat"] = round(statistics.median(lat), 6) if lat else None
        p["lon"] = round(statistics.median(lon), 6) if lon else None
        p["minutes"] = round(p["minutes"])
        out.append(p)
    out.sort(key=lambda p: (-p["visits"], -p["minutes"], p["name"]))
    return out


def places(conn) -> list[dict]:
    rows = conn.execute(
        "SELECT nm.name, nm.type, s.t0, s.t1, s.lat, s.lon FROM layer_seg s JOIN LATERAL (SELECT name, type FROM seg_name "
        "WHERE seg_id = s.id ORDER BY id DESC LIMIT 1) nm ON true WHERE s.superseded_at IS NULL AND s.kind = 'stay'").fetchall()
    return group_places(rows)


def heat(conn, d0: date | None, d1: date | None, owners: list[int] | None = None,
         include_unowned: bool = False) -> dict:
    """{cells: [[lat, lon, minutes]], cell_deg, max} for local days d0..d1 (None = all time). `owners` limits the
    fixes to the people whose history the viewer may see; None = no filter (legacy install with no accounts)."""
    q = ["SELECT lat_c, lon_c, count(*) FROM (SELECT DISTINCT round(lat / %s)::int AS lat_c, "
         "round(lon * cos(radians(lat)) / %s)::int AS lon_c, date_trunc('minute', ts) FROM fix WHERE (acc IS NULL OR acc <= %s) AND id NOT IN (SELECT fix_id FROM excluded_fix)"]
    args: list = [CELL, CELL, layers.ACC_MAX]
    if d0 is not None:
        q.append("AND ts >= %s"); args.append(layers.local_day(d0)[0])
    if d1 is not None:
        q.append("AND ts < %s"); args.append(layers.local_day(d1)[1])
    clause, oargs = db.owner_filter("fix", owners, include_unowned)
    if clause:
        q.append(clause)
        args += oargs
    q.append(") m GROUP BY 1, 2")
    cells = []
    for la, lo, n in conn.execute(" ".join(q), args):
        lat = la * CELL
        lon = lo * CELL / max(math.cos(math.radians(lat)), 0.01)
        cells.append([round(lat, 5), round(lon, 5), n])
    return {"cell_deg": CELL, "max": max((c[2] for c in cells), default=0), "cells": cells}


def explored(conn, owners: list[int] | None = None, include_unowned: bool = False) -> dict:
    """Fog of war: every ~50 m cell ever visited, all time: where fixes were, plus along every drawn route line
    (matched or filled; not flights, not stretches the engine left undrawn), so a ride with sparse fixes clears a
    continuous path. {cells: [[lat, lon, 1]], cell_deg}"""
    seen = set()
    for la, lo, _ in heat(conn, None, None, owners=owners, include_unowned=include_unowned)["cells"]:
        seen.add((round(la / CELL), round(lo * math.cos(math.radians(la)) / CELL)))
    q = ("SELECT DISTINCT round(ST_Y(p) / %s)::int, round(ST_X(p) * cos(radians(ST_Y(p))) / %s)::int FROM ("
         "SELECT (ST_DumpPoints(ST_Transform(ST_Segmentize(r.geom, 60), 4326))).geom AS p FROM route_line r "
         "JOIN layer_match m ON m.id = r.match_id WHERE m.superseded_at IS NULL AND coalesce(r.mode, '') <> 'flight') q")
    for a, b in conn.execute(q, (CELL, CELL)):
        seen.add((a, b))
    cells = []
    for a, b in seen:
        lat = a * CELL
        cells.append([round(lat, 5), round(b * CELL / max(math.cos(math.radians(lat)), 0.01), 5), 1])
    return {"cell_deg": CELL, "cells": cells}
