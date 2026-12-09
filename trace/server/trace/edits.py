"""Notes, settings and point exclusion. Append-only: every change is a new row, the latest row wins."""
from __future__ import annotations

import json
import re
from datetime import datetime, timedelta

from psycopg.types.json import Jsonb

from . import db
from .config import TZ_NAME
from .parse import _ts
from .places import Bad, Missing, _clean_text, _num

# The page's own keys and defaults (web/settings/store.js DEFAULTS; Dawarich's user-setting names where one exists). Only the
# page reads settings. A test keeps this equal to store.js (when they differ, the server's value silently overrides the
# page's and the page's "server has nothing yet: carry this browser's choices over" check never fires).
DEFAULTS = {"map_style": "auto", "globe_projection": False, "start_view": "last_active", "live_map_enabled": True,
            "distance_unit": "km", "route_color_mode": "single", "track_color": "#6366F1", "route_width": 3,
            "route_opacity": 1, "mark_guessed_routes": False, "speed_color_scale": "0:#00ff00|15:#00ffff|30:#ff00ff|50:#ffff00|100:#ff3300",
            "point_size": "medium", "layer_routes": True, "layer_points": False, "layer_flights": True,
            "layer_visits": True, "layer_places": False, "layer_heatmap": False, "heatmap_scope": "all",
            "layer_notes": False, "layer_hexagons": False, "layer_fog": False, "layer_scratch": False,
            "base_road_labels": True, "base_buildings": True, "base_address_labels": True, "base_pois": True,
            "base_place_labels": True, "base_water_labels": True, "timezone": TZ_NAME}
_KEY = re.compile(r"^[a-z0-9][a-z0-9_.-]{0,63}$")


# ---------------------------------------------------------------- settings
def settings(conn) -> dict:
    out = dict(DEFAULTS)
    for k, v in conn.execute("SELECT DISTINCT ON (k) k, v FROM setting ORDER BY k, id DESC"):
        out[k] = v
    return out


def set_settings(conn, b: dict) -> dict:
    if not b or len(b) > 100:
        raise Bad("send 1 to 100 settings")
    for k, v in b.items():
        if not _KEY.match(k):
            raise Bad("bad setting key")
        if len(json.dumps(v)) > 10000:
            raise Bad("setting value too large")
    stored = {k: v for k, v in conn.execute("SELECT DISTINCT ON (k) k, v FROM setting ORDER BY k, id DESC")}
    n = 0
    for k, v in b.items():
        if k in stored and stored[k] == v:
            continue                               # unchanged: no new row
        conn.execute("INSERT INTO setting(k, v) VALUES (%s, %s)", (k, Jsonb(v)))
        n += 1
    conn.commit()
    return {"saved": n, "keys": sorted(b)}


# ---------------------------------------------------------------- notes
def _note_row(r) -> dict:
    return dict(zip(("id", "noted_at", "title", "body", "lat", "lon", "created_at"), r))


def notes(conn, t0: datetime | None, t1: datetime | None) -> list[dict]:
    cur = conn.execute("SELECT note_id, noted_at, title, body, lat, lon, created_at, deleted FROM "
                       "(SELECT DISTINCT ON (note_id) * FROM note_rev ORDER BY note_id, id DESC) n")
    out = []
    first = {r[0]: r[1] for r in conn.execute("SELECT note_id, min(created_at) FROM note_rev GROUP BY note_id")}
    for r in cur.fetchall():
        if r[7]:
            continue
        if (t0 and r[1] < t0) or (t1 and r[1] >= t1):
            continue
        d = _note_row(r[:7])
        d["created_at"] = first.get(r[0], r[6])
        d["title"] = d["title"] or ""
        d["body"] = d["body"] or ""
        out.append(d)
    out.sort(key=lambda n: (n["noted_at"], n["id"]), reverse=True)
    return out


def _time(v, field):
    t = _ts(v) if isinstance(v, (str, int, float)) and not isinstance(v, bool) else None
    if t is None:
        raise Bad("%s must be an ISO time" % field)
    return t


def _latlon(b: dict) -> tuple:
    lat, lon = b.get("lat"), b.get("lon")
    if lat is None and lon is None:
        return None, None
    return _num(lat, "lat", -90, 90), _num(lon, "lon", -180, 180)


def create_note(conn, b: dict) -> dict:
    when = _time(b.get("noted_at"), "noted_at")
    title = _clean_text(b.get("title"), "title", 300) or ""
    body = _clean_text(b.get("body"), "body", 20000) or ""
    if not title and not body:
        raise Bad("a note needs a title or text")
    lat, lon = _latlon(b)
    nid = conn.execute("SELECT nextval('note_seq')").fetchone()[0]
    conn.execute("INSERT INTO note_rev(note_id, noted_at, title, body, lat, lon) VALUES (%s,%s,%s,%s,%s,%s)",
                 (nid, when, title, body, lat, lon))
    conn.commit()
    return {"id": nid}


def update_note(conn, nid: int, b: dict) -> dict:
    r = conn.execute("SELECT noted_at, title, body, lat, lon, deleted FROM note_rev WHERE note_id = %s ORDER BY id DESC LIMIT 1",
                     (nid,)).fetchone()
    if not r:
        raise Missing("no such note")
    when, title, body, lat, lon, deleted = r
    if "noted_at" in b:
        when = _time(b["noted_at"], "noted_at")
    if "title" in b:
        title = _clean_text(b["title"], "title", 300) or ""
    if "body" in b:
        body = _clean_text(b["body"], "body", 20000) or ""
    if "lat" in b or "lon" in b:
        lat, lon = _latlon({"lat": b.get("lat"), "lon": b.get("lon")})
    if "deleted" in b:
        if not isinstance(b["deleted"], bool):
            raise Bad("deleted must be true or false")
        deleted = b["deleted"]
    conn.execute("INSERT INTO note_rev(note_id, noted_at, title, body, lat, lon, deleted) VALUES (%s,%s,%s,%s,%s,%s,%s)",
                 (nid, when, title, body, lat, lon, deleted))
    conn.commit()
    return {"id": nid}


# ---------------------------------------------------------------- points
COLS = "f.id, f.ts, f.lat, f.lon, f.acc, f.speed, f.alt, f.battery, d.slug, f.source, f.stream, (x.fix_id IS NOT NULL)"


def points(conn, t0, t1, device, source, limit, offset, order="desc",
           owners: list[int] | None = None, include_unowned: bool = False) -> dict:
    where, args = ["true"], []
    if t0 is not None:
        where.append("f.ts >= %s"); args.append(t0)
    if t1 is not None:
        where.append("f.ts < %s"); args.append(t1)
    if device:
        where.append("d.slug = %s"); args.append(device)
    if source:
        where.append("f.source = %s"); args.append(source)
    clause, oargs = db.owner_filter("f", owners, include_unowned)
    if clause:
        where.append(clause.removeprefix(" AND ")); args += oargs
    w = " AND ".join(where)
    base = "FROM fix f JOIN device d ON d.id = f.device_id LEFT JOIN excluded_fix x ON x.fix_id = f.id WHERE " + w
    total = conn.execute("SELECT count(*) FROM fix f JOIN device d ON d.id = f.device_id WHERE " + w, args).fetchone()[0]
    direction = "ASC" if order == "asc" else "DESC"
    cur = conn.execute("SELECT %s %s ORDER BY f.ts %s, f.id %s LIMIT %%s OFFSET %%s" % (COLS, base, direction, direction),
                       args + [limit, offset])
    keys = ("id", "ts", "lat", "lon", "acc", "speed", "alt", "battery", "device", "source", "stream", "excluded")
    return {"total": total, "points": [dict(zip(keys, r)) for r in cur.fetchall()]}


def devices(conn, owners: list[int] | None = None, include_unowned: bool = False) -> list[dict]:
    # per device from the (device_id, ts) index alone (joining every fix row to its device read the whole table)
    clause, oargs = db.owner_filter("fx", owners, include_unowned)
    where, wargs = "", []
    if owners is not None:
        # only devices that are the viewer's or that have fixes the viewer may see: another member's phone name and
        # pairing state are not the household's business
        where = " WHERE (f.device_id IS NOT NULL OR d.owner_id = ANY(%s)" + \
                (" OR d.owner_id IS NULL)" if include_unowned else ")")
        wargs = [list(owners)]
    cur = conn.execute(
        "SELECT d.slug, d.kind, f.first, f.last, coalesce(f.n, 0), d.token_hash IS NOT NULL FROM device d LEFT JOIN "
        "(SELECT fx.device_id, min(fx.ts) AS first, max(fx.ts) AS last, count(*) AS n FROM fix fx "
        "WHERE true" + clause + " GROUP BY fx.device_id) f ON f.device_id = d.id" + where +
        " ORDER BY f.last DESC NULLS LAST", oargs + wargs)
    return [dict(zip(("slug", "kind", "first", "last", "fixes", "paired"), r)) for r in cur.fetchall()]


def exclude(conn, b: dict) -> dict:
    ids, flag = b.get("ids"), b.get("excluded")
    if not isinstance(flag, bool):
        raise Bad("excluded must be true or false")
    if not isinstance(ids, list) or not ids or len(ids) > 5000 or not all(isinstance(i, int) and not isinstance(i, bool) and i > 0 for i in ids):
        raise Bad("ids must be 1 to 5000 point ids")
    ids = sorted(set(ids))
    rows = conn.execute("SELECT f.id, f.ts, (x.fix_id IS NOT NULL) FROM fix f LEFT JOIN excluded_fix x ON x.fix_id = f.id "
                        "WHERE f.id = ANY(%s)", (ids,)).fetchall()
    found = {r[0] for r in rows}
    if len(found) != len(ids):
        raise Missing("unknown point ids: %s" % sorted(set(ids) - found)[:10])
    todo = [r for r in rows if r[2] != flag]
    if todo:
        with conn.cursor() as cur:
            cur.executemany("INSERT INTO point_flag(fix_id, excluded) VALUES (%s, %s)", [(r[0], flag) for r in todo])
            # L1 reads these: rebuild L2/L3 over the span (a minute either side so the stay edges are redone)
            cur.execute("INSERT INTO dirty(t0, t1, reason) VALUES (%s, %s, %s)",
                        (min(r[1] for r in todo) - timedelta(minutes=1), max(r[1] for r in todo) + timedelta(minutes=1),
                         "points %s" % ("excluded" if flag else "included again")))
    conn.commit()
    return {"changed": len(todo), "unchanged": len(rows) - len(todo), "excluded": flag}
