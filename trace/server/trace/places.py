"""Places + visits. Auto places are L4 stay names (id 'a-<hash of the name>', stable); places made in the app are
'u<n>'. Every edit is a new place_rev / visit_rev row (latest wins, nothing updated or deleted). A visit is a stay;
visit_rev is keyed by the stay's times so it survives L2 rebuilds."""
from __future__ import annotations

import hashlib
import statistics
from datetime import datetime

from . import layers

DEFAULT_RADIUS = 100.0


class Bad(ValueError):
    """A request the caller got wrong (becomes a 400)."""


class Missing(LookupError):
    """Unknown id (becomes a 404)."""


def auto_id(name: str) -> str:
    return "a-" + hashlib.sha1(name.encode("utf-8")).hexdigest()[:10]


def latest_revs(conn) -> dict[str, dict]:
    cur = conn.execute("SELECT DISTINCT ON (place_id) id, place_id, name, type, lat, lon, radius_m, note, merge_into, "
                       "archived, source, created_at, kind FROM place_rev ORDER BY place_id, id DESC")
    names = [c.name for c in cur.description]
    return {r[1]: dict(zip(names, r)) for r in cur.fetchall()}


def _stays(conn, t0: datetime | None, t1: datetime | None) -> list[dict]:
    q = ("SELECT s.id, s.t0, s.t1, s.lat, s.lon, nm.name, nm.type, s.info, "
         "(SELECT p.mode FROM layer_seg p WHERE p.superseded_at IS NULL AND p.kind IN ('trip', 'gap') AND p.t1 <= s.t0 "
         "AND p.t1 > s.t0 - interval '15 minutes' ORDER BY p.t1 DESC LIMIT 1) AS mode_before, "
         "(SELECT p.mode FROM layer_seg p WHERE p.superseded_at IS NULL AND p.kind IN ('trip', 'gap') AND p.t0 >= s.t1 "
         "AND p.t0 < s.t1 + interval '15 minutes' ORDER BY p.t0 LIMIT 1) AS mode_after "
         "FROM layer_seg s LEFT JOIN LATERAL (SELECT name, type "
         "FROM seg_name WHERE seg_id = s.id ORDER BY id DESC LIMIT 1) nm ON true WHERE s.superseded_at IS NULL AND s.kind = 'stay'")
    args: list = []
    if t0 is not None:
        q += " AND s.t0 >= %s"; args.append(t0)
    if t1 is not None:
        q += " AND s.t0 < %s"; args.append(t1)
    cur = conn.execute(q + " ORDER BY s.t0", args)
    names = [c.name for c in cur.description]
    return [dict(zip(names, r)) for r in cur.fetchall()]


def _visit_status(conn) -> dict[tuple, dict]:
    cur = conn.execute("SELECT DISTINCT ON (seg_t0, seg_t1) seg_t0, seg_t1, status, place_id FROM visit_rev "
                       "ORDER BY seg_t0, seg_t1, id DESC")
    return {(a, b): {"status": s, "place_id": p} for a, b, s, p in cur.fetchall()}


def resolve(pid: str | None, revs: dict[str, dict]) -> str | None:
    """Follow merge_into (guarded against loops)."""
    seen = set()
    while pid and pid in revs and revs[pid]["merge_into"] and pid not in seen:
        seen.add(pid)
        pid = revs[pid]["merge_into"]
    return pid


WIDE_RADIUS = 120        # m: a fix cloud this wide is a doubtful stay (indoor drift, wandering in a wood, a slow crowd)


def derived_status(s: dict, visits_at_place: int) -> str:
    """'confirmed' or 'suggested' for a stay you haven't judged (Trace names places itself and never asks).
    Every stay L2 finds already means 10+ min inside 150 m with moves on both sides, so it is a visit unless the fix
    cloud is wide. Checked by hand on real history: short stops on rides and hikes (cafes, shops, rest stops), motorway
    services between two drives, airport waits and evenings with the phone asleep at a friend's (moves at the same spot
    both sides) were all real; only the wide clouds (a stay spread over 130-180 m: walking about in a park or a wood)
    were doubtful. A wide cloud at a place you keep coming back to (or home / your place) is still a visit."""
    if s.get("type") in ("home", "place"):
        return "confirmed"
    rad = (s.get("info") or {}).get("radius_m")
    if rad is not None and rad > WIDE_RADIUS and not (visits_at_place >= 3 and rad <= 2 * WIDE_RADIUS):
        return "suggested"
    return "confirmed"


def assign(stays: list[dict], revs: dict[str, dict], vis: dict) -> None:
    """Set s['place_id'] (after merges), s['status'] and s['status_by'] ('user' | 'auto') on each stay: visit edit > user
    place around it > L4 name. A visit you judged keeps your status; the rest get derived_status. Pass every stay (all
    time): the repeat-visit rule counts visits per place."""
    users = [r for r in revs.values() if r["place_id"].startswith("u") and not r["archived"] and r["lat"] is not None]
    for s in stays:
        v = vis.get((s["t0"], s["t1"]))
        pid = v["place_id"] if v and v["place_id"] else None
        if pid is None and s["lat"] is not None:
            best = None
            for u in users:
                d = layers.dist((s["lat"], s["lon"]), (u["lat"], u["lon"]))
                if d <= (u["radius_m"] or DEFAULT_RADIUS) and (best is None or d < best[0]):
                    best = (d, u["place_id"])
            pid = best[1] if best else None
        if pid is None and s["name"]:
            pid = auto_id(s["name"])
        s["place_id"] = resolve(pid, revs)
        if v:
            s["status"], s["status_by"] = v["status"], "user"
    count: dict = {}
    for s in stays:
        if "status" not in s and s["place_id"]:
            count[s["place_id"]] = count.get(s["place_id"], 0) + 1
    for s in stays:
        if "status" not in s:
            s["status"], s["status_by"] = derived_status(s, count.get(s["place_id"], 0)), "auto"


def _in_range(stays: list[dict], t0: datetime | None, t1: datetime | None) -> list[dict]:
    return [s for s in stays if (t0 is None or s["t0"] >= t0) and (t1 is None or s["t0"] < t1)]


def list_places(conn, t0: datetime | None = None, t1: datetime | None = None) -> list[dict]:
    revs = latest_revs(conn)
    everything = _stays(conn, None, None)
    assign(everything, revs, _visit_status(conn))
    stays = _in_range(everything, t0, t1)
    agg: dict[str, dict] = {}
    autos: dict[str, tuple] = {}
    for s in everything:                                   # auto place names exist regardless of the range
        if s["name"]:
            autos.setdefault(auto_id(s["name"]), (s["name"], s["type"]))
    for s in stays:
        pid = s["place_id"]
        if pid is None or s["status"] == "declined":
            continue
        a = agg.setdefault(pid, {"visits": 0, "minutes": 0.0, "first": s["t0"], "last": s["t1"], "lat": [], "lon": []})
        a["visits"] += 1
        a["minutes"] += (s["t1"] - s["t0"]).total_seconds() / 60
        a["first"], a["last"] = min(a["first"], s["t0"]), max(a["last"], s["t1"])
        if s["lat"] is not None:
            a["lat"].append(s["lat"]); a["lon"].append(s["lon"])
    ids = set(autos) | {k for k, r in revs.items() if k.startswith("u")}
    if t0 is None and t1 is None:
        ids |= set(revs)
    out = []
    for pid in ids:
        r = revs.get(pid)
        a = agg.get(pid)
        auto_name, auto_type = autos.get(pid, (None, None))
        if pid.startswith("a-") and a is None and r is None:
            if t0 is not None or t1 is not None:
                continue                                    # not seen in this range
        user = pid.startswith("u")
        name = (r["name"] if r and r["name"] else None) or auto_name or pid
        lat = r["lat"] if r and r["lat"] is not None else (round(statistics.median(a["lat"]), 6) if a and a["lat"] else None)
        lon = r["lon"] if r and r["lon"] is not None else (round(statistics.median(a["lon"]), 6) if a and a["lon"] else None)
        out.append({"id": pid, "name": name, "type": "user" if user else (auto_type or "place"), "lat": lat, "lon": lon,
                    "radius_m": (r["radius_m"] if r and r["radius_m"] else DEFAULT_RADIUS), "note": (r["note"] if r else None) or "",
                    "visits": a["visits"] if a else 0, "minutes": round(a["minutes"]) if a else 0,
                    "first": a["first"] if a else None, "last": a["last"] if a else None,
                    "archived": bool(r and r["archived"]), "merge_into": r["merge_into"] if r else None})
    out.sort(key=lambda p: (-p["visits"], -p["minutes"], p["name"]))
    from . import kinds
    kinds.annotate(conn, out, revs)
    return out


def visits(conn, t0: datetime, t1: datetime) -> list[dict]:
    revs = latest_revs(conn)
    everything = _stays(conn, None, None)
    assign(everything, revs, _visit_status(conn))
    stays = _in_range(everything, t0, t1)
    pl = {p["id"]: p["name"] for p in list_places(conn)}
    return [{"seg_id": s["id"], "t0": s["t0"], "t1": s["t1"], "place_id": s["place_id"],
             "name": pl.get(s["place_id"]) or s["name"], "status": s["status"], "status_by": s["status_by"],
             "lat": s["lat"], "lon": s["lon"]}
            for s in stays]


def _exists(conn, pid: str) -> bool:
    if pid.startswith("u"):
        return conn.execute("SELECT 1 FROM place_rev WHERE place_id = %s LIMIT 1", (pid,)).fetchone() is not None
    if conn.execute("SELECT 1 FROM place_rev WHERE place_id = %s LIMIT 1", (pid,)).fetchone():
        return True
    return any(auto_id(n) == pid for (n,) in conn.execute("SELECT DISTINCT name FROM seg_name"))


def _clean_text(v, field: str, limit: int, required=False) -> str | None:
    if v is None:
        if required:
            raise Bad("%s is required" % field)
        return None
    if not isinstance(v, str):
        raise Bad("%s must be text" % field)
    v = v.strip()
    if required and not v:
        raise Bad("%s is required" % field)
    if len(v) > limit:
        raise Bad("%s too long (max %d)" % (field, limit))
    return v


def _num(v, field: str, lo: float, hi: float) -> float:
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not (lo <= v <= hi):
        raise Bad("%s must be a number between %s and %s" % (field, lo, hi))
    return float(v)


def _kind(v) -> str | None:
    """A kind you picked (kinds.KINDS); None or "" = back to automatic."""
    from .kinds import KIND_KEYS
    if v in (None, ""):
        return None
    if not isinstance(v, str) or v not in KIND_KEYS:
        raise Bad("kind must be one of: " + ", ".join(sorted(KIND_KEYS)))
    return v


def create_place(conn, b: dict) -> dict:
    name = _clean_text(b.get("name"), "name", 200, required=True)
    lat, lon = _num(b.get("lat"), "lat", -90, 90), _num(b.get("lon"), "lon", -180, 180)
    rad = _num(b["radius_m"], "radius_m", 5, 5000) if b.get("radius_m") is not None else 50.0
    note = _clean_text(b.get("note"), "note", 4000) or ""
    pid = "u%d" % conn.execute("SELECT nextval('place_seq')").fetchone()[0]
    typ = "home" if b.get("type") == "home" else "user"          # a home of your own overrides the one found in the data
    kind = _kind(b.get("kind"))
    conn.execute("INSERT INTO place_rev(place_id, name, type, lat, lon, radius_m, note, kind) VALUES (%s,%s,%s,%s,%s,%s,%s,%s)",
                 (pid, name, typ, lat, lon, rad, note, kind))
    conn.commit()
    return {"id": pid, "name": name}


def update_place(conn, pid: str, b: dict) -> dict:
    if not _exists(conn, pid):
        raise Missing("no such place")
    cur = latest_revs(conn).get(pid) or {"name": None, "type": None, "lat": None, "lon": None, "radius_m": None,
                                         "note": None, "merge_into": None, "archived": False, "kind": None}
    new = {k: cur[k] for k in ("name", "type", "lat", "lon", "radius_m", "note", "merge_into", "archived", "kind")}
    if "kind" in b:
        new["kind"] = _kind(b["kind"])
    if "name" in b:
        new["name"] = _clean_text(b["name"], "name", 200, required=True)
    if "note" in b:
        new["note"] = _clean_text(b["note"], "note", 4000) or ""
    if "radius_m" in b:
        new["radius_m"] = _num(b["radius_m"], "radius_m", 5, 5000)
    if "archived" in b:
        if not isinstance(b["archived"], bool):
            raise Bad("archived must be true or false")
        new["archived"] = b["archived"]
    if pid.startswith("u"):
        if "lat" in b:
            new["lat"] = _num(b["lat"], "lat", -90, 90)
        if "lon" in b:
            new["lon"] = _num(b["lon"], "lon", -180, 180)
    if "merge_into" in b:
        tgt = b["merge_into"]
        if tgt in (None, ""):
            new["merge_into"] = None
        else:
            if not isinstance(tgt, str) or not _exists(conn, tgt):
                raise Bad("merge_into: no such place")
            revs, node, seen = latest_revs(conn), tgt, set()
            while node and node not in seen:             # walk the target's own chain: reaching this place = a loop
                if node == pid:
                    raise Bad("merge_into would make a loop")
                seen.add(node)
                node = (revs.get(node) or {}).get("merge_into")
            new["merge_into"] = tgt
    conn.execute("INSERT INTO place_rev(place_id, name, type, lat, lon, radius_m, note, merge_into, archived, kind) "
                 "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
                 (pid, new["name"], new["type"] or ("user" if pid.startswith("u") else None), new["lat"], new["lon"],
                  new["radius_m"], new["note"], new["merge_into"], new["archived"], new["kind"]))
    conn.commit()
    return {"id": pid, "changed": sorted(k for k in b if k in new)}


def set_visit(conn, seg_id: int, b: dict) -> dict:
    row = conn.execute("SELECT t0, t1, kind FROM layer_seg WHERE id = %s", (seg_id,)).fetchone()
    if not row or row[2] != "stay":
        raise Missing("no such stay")
    t0, t1 = row[0], row[1]
    prev = _visit_status(conn).get((t0, t1)) or {"status": "suggested", "place_id": None}
    status = b.get("status", prev["status"])
    if status not in ("suggested", "confirmed", "declined"):
        raise Bad("status must be confirmed, declined or suggested")
    pid = b.get("place_id", prev["place_id"])
    if pid in ("",):
        pid = None
    if pid is not None and (not isinstance(pid, str) or not _exists(conn, pid)):
        raise Bad("place_id: no such place")
    conn.execute("INSERT INTO visit_rev(seg_t0, seg_t1, status, place_id) VALUES (%s,%s,%s,%s)", (t0, t1, status, pid))
    conn.commit()
    return {"seg_id": seg_id, "status": status, "place_id": pid}
