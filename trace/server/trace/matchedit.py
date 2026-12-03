"""Editing what the matcher did, per journey.

The background job (match.run) already knows how to re-match a journey when one of its inputs changes. This
module is what the Match page talks to: the journey list, one journey in detail (fixes, matched pieces, gaps,
the edits in force, earlier versions), and the append-only writes behind the editing controls.

Every change is a new `match_edit` row and a 'revoke' row withdraws one; nothing is updated or deleted. An
edit is stored against a time span, so re-matching picks up exactly the journeys it touches, and the select
that writes it first revokes the conflicting edits it replaces (a mode set over a stretch replaces the mode
set there before). The engine gets the rest of the story from overrides_and_options in match.py.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from psycopg.types.json import Jsonb

from . import layers, match
from .places import Bad, Missing
from .parse import _ts

MAX_SPAN = timedelta(days=14)       # one edit, one journey: nothing sensible is longer than a fortnight
LIST_MAX = 500
HISTORY_MAX = 12

EDIT_KINDS = ("mode", "keep_gap", "force_gap", "route_gap", "strength", "snap", "recorded")
GAP_KINDS = ("keep_gap", "force_gap", "route_gap")
# The portal let a stretch be called a stop or kept as recorded too, not only the four moving modes.
MODE_CHOICES = ("walk", "cycle", "drive", "train", "stay", "raw")
# what a new edit of this kind replaces (a revoke row is written for each live edit it overlaps)
REPLACES = {"mode": ("mode",), "keep_gap": GAP_KINDS, "force_gap": GAP_KINDS, "route_gap": GAP_KINDS,
            "strength": ("strength",), "snap": ("snap",), "recorded": ("mode", "recorded")}
STATUSES = ("ok", "raw", "failed", "pending")


# ---------------------------------------------------------------- helpers
def _time(v, field: str) -> datetime:
    if isinstance(v, datetime):
        t = v
    else:
        t = _ts(v) if isinstance(v, (str, int, float)) and not isinstance(v, bool) else None
    if t is None:
        raise Bad("%s is not a time" % field)
    return t if t.tzinfo else t.replace(tzinfo=timezone.utc)


def span(a, b) -> tuple[datetime, datetime]:
    """A journey's (start, end) as aware datetimes, checked."""
    t0, t1 = _time(a, "start"), _time(b, "end")
    if t1 <= t0:
        raise Bad("the end must be after the start")
    if t1 - t0 > MAX_SPAN:
        raise Bad("that span is too long for one edit")
    return t0, t1


def _edit_row(r) -> dict:
    return {"id": r[0], "t0": r[1], "t1": r[2], "kind": r[3], "value": r[4] or None,
            "source": r[5], "created_at": r[6]}


def live_edits(conn, t0: datetime | None = None, t1: datetime | None = None) -> list[dict]:
    """Edits still in force (a revoke row withdraws one), newest last; optionally those overlapping a span."""
    rows = conn.execute("SELECT id, t0, t1, kind, value, source, created_at FROM match_edit ORDER BY id").fetchall()
    revoked = {int((v or {}).get("id", -1)) for _, _, _, k, v, _, _ in rows if k == "revoke"}
    out = [_edit_row(r) for r in rows if r[3] != "revoke" and r[0] not in revoked]
    if t0 is not None and t1 is not None:
        out = [e for e in out if e["t0"] < t1 and t0 < e["t1"]]
    return out


def _live_matches(conn) -> list[dict]:
    cur = conn.execute("SELECT id, t0, t1, status, km, modes, quality, engine, error, n_in, built_at "
                       "FROM layer_match WHERE superseded_at IS NULL ORDER BY t0")
    names = [c.name for c in cur.description]
    return [dict(zip(names, r)) for r in cur.fetchall()]


def _journeys(conn) -> list[dict]:
    """Live L2 journeys (match.journeys) with this account's edits counted per journey."""
    edits = live_edits(conn)
    out = []
    for j in match.journeys(match.live_segments(conn)):
        j = dict(j)
        j["edits"] = sum(1 for e in edits if e["t0"] < j["t1"] and j["t0"] < e["t1"])
        out.append(j)
    return out


def _match_for(js, matches) -> dict:
    live = {(m["t0"], m["t1"]): m for m in matches}
    for j in js:
        m = live.get((j["t0"], j["t1"]))
        if m is None:
            j.update(status="pending", km=None, modes=None, quality=None, engine=None, error=None, n_in=None)
        else:
            j.update({k: m[k] for k in ("status", "km", "modes", "quality", "engine", "error", "n_in")})
            j["match_id"] = m["id"]
    return js


# ---------------------------------------------------------------- gaps
def _choice(edits: list[dict], a: float, b: float) -> str | None:
    """What the user already said about this hole: keep, route past the checks (force), or route."""
    said = None
    for e in edits:                  # newest last: later edits win
        if e["kind"] not in GAP_KINDS or not (e["t0"].timestamp() <= b and a <= e["t1"].timestamp()):
            continue
        said = {"keep_gap": "keep", "force_gap": "force", "route_gap": "route"}[e["kind"]]
    return said


def _outcome(p: dict) -> str:
    kind = p.get("kind")
    if kind == "filled":
        return "routed"
    if kind == "straight":
        return "straight"
    if kind == "raw":
        return "kept"
    if kind in ("recorded", "join"):
        return "recorded"
    return kind or "unknown"


def gaps(pieces: list | None, fixes: list[dict], edits: list[dict]) -> list[dict]:
    """The holes in a journey: the engine's own gap pieces when it has run, otherwise the raw fixes' holes.
    Each carries what happened to it and what (if anything) the user chose."""
    out, seen = [], set()
    engine_gaps = any(p.get("g") for p in pieces or [])
    if engine_gaps:
        for p in pieces or []:
            g = p.get("g")
            if not g or (g[0], g[1]) in seen:
                continue
            seen.add((g[0], g[1]))
            out.append({"t0": datetime.fromtimestamp(g[0], timezone.utc),
                        "t1": datetime.fromtimestamp(g[1], timezone.utc),
                        "km": p.get("km"), "outcome": _outcome(p), "kept": bool(p.get("kept")),
                        "forced": bool(p.get("gate")), "choice": _choice(edits, g[0], g[1])})
    else:               # not matched yet (or matched before gap pieces were stored): the holes the engine will see
        prev = None
        default = "unknown" if pieces else "pending"
        for f in fixes:
            if prev is not None:
                dt = f["t"] - prev["t"]
                d = layers.dist((prev["lat"], prev["lon"]), (f["lat"], f["lon"]))
                if d >= 100 or (dt >= 60 and d >= 15):
                    out.append({"t0": datetime.fromtimestamp(prev["t"], timezone.utc),
                                "t1": datetime.fromtimestamp(f["t"], timezone.utc),
                                "km": round(d / 1000, 3), "outcome": default, "kept": False, "forced": False,
                                "choice": _choice(edits, prev["t"], f["t"])})
            prev = f
    return sorted(out, key=lambda g: g["t0"])


# ---------------------------------------------------------------- reads
def listing(conn, start: datetime | None = None, end: datetime | None = None, status: str | None = None,
            limit: int = 100, offset: int = 0) -> dict:
    """Journeys newest first, with paging. status: ok / raw / failed / pending ('pending' = not matched yet)."""
    if status not in (None, "", "all") and status not in STATUSES:
        raise Bad("unknown status")
    js = _match_for(_journeys(conn), _live_matches(conn))
    if start is not None:
        js = [j for j in js if j["t1"] > start]
    if end is not None:
        js = [j for j in js if j["t0"] < end]
    if status and status != "all":
        js = [j for j in js if j["status"] == status]
    js.sort(key=lambda j: j["t0"], reverse=True)
    total = len(js)
    limit = max(1, min(int(limit), LIST_MAX))
    offset = max(0, int(offset))
    page = js[offset:offset + limit]
    return {"journeys": [{k: j.get(k) for k in ("t0", "t1", "status", "km", "modes", "quality", "engine", "n_in", "edits")}
                         for j in page],
            "total": total, "limit": limit, "offset": offset}


def detail(conn, a, b) -> dict:
    """One journey, everything the editor draws: the matched pieces, the recorded fixes, its holes, the edits
    in force, the saved defaults and the earlier versions."""
    t0, t1 = span(a, b)
    j = next((x for x in match.journeys(match.live_segments(conn)) if x["t0"] == t0 and x["t1"] == t1), None)
    if j is None:
        raise Missing("no journey with those times")
    m = next((x for x in _live_matches(conn) if x["t0"] == t0 and x["t1"] == t1), None)
    pieces, fixes = [], []
    if m is not None:
        r = conn.execute("SELECT result FROM layer_match WHERE id = %s", (m["id"],)).fetchone()
        pieces = (r[0] or {}).get("pieces") if r else []
    fixes = match.journey_fixes(conn, j)
    drawn = [[f["lat"], f["lon"], f["t"]] for f in fixes]
    if len(drawn) > 1500:            # the map needs the shape, not every fix of a six-hour drive
        step = len(drawn) // 1500 + 1
        drawn = drawn[::step] + [drawn[-1]]
    edits = live_edits(conn, t0, t1)
    cur = conn.execute("SELECT id, built_at, superseded_at, status, km, modes, engine, ver, n_in, error "
                       "FROM layer_match WHERE t0 = %s AND t1 = %s ORDER BY id DESC LIMIT %s", (t0, t1, HISTORY_MAX))
    names = [c.name for c in cur.description]
    history = [dict(zip(names, r)) for r in cur.fetchall()]
    return {"t0": t0, "t1": t1,
            "status": (m or {}).get("status") or "pending", "match_id": (m or {}).get("id"),
            "km": (m or {}).get("km"), "modes": (m or {}).get("modes") or {}, "quality": (m or {}).get("quality"),
            "engine": (m or {}).get("engine"), "error": (m or {}).get("error"),
            "pieces": pieces or [], "fixes": drawn,
            "gaps": gaps(pieces, fixes, edits), "edits": edits,
            "defaults": match.match_settings(conn), "history": history}


# ---------------------------------------------------------------- writes
def _check_value(kind: str, value) -> dict | None:
    if kind == "mode":
        mode = (value or {}).get("mode")
        if mode not in MODE_CHOICES:
            raise Bad("mode must be walk, cycle, drive, train, stay or raw")
        return {"mode": mode}
    if kind == "strength":
        s = (value or {}).get("strength")
        if s not in match.STRENGTH:
            raise Bad("strength must be fill or strict")
        return {"strength": s}
    if kind == "snap":
        return {"snap": bool((value or {}).get("snap", True))}
    if kind in GAP_KINDS or kind == "recorded":
        return None
    raise Bad("unknown edit kind")


def _revoke(conn, edits: list[dict]) -> list[int]:
    for e in edits:
        conn.execute("INSERT INTO match_edit(t0, t1, kind, value, source) VALUES (%s,%s,'revoke',%s,'ui')",
                     (e["t0"], e["t1"], Jsonb({"id": e["id"]})))
    return [e["id"] for e in edits]


def _re_add(conn, e: dict, t0, t1) -> None:
    """Keep the part of a replaced edit that lies outside the new one (setting a mode on the middle of a
    journey must not throw away the mode set over the whole of it)."""
    if e["t1"] <= t0 or t1 <= e["t0"]:
        return
    pieces = []
    if e["t0"] < t0:
        pieces.append((e["t0"], min(e["t1"], t0)))
    if t1 < e["t1"]:
        pieces.append((max(e["t0"], t1), e["t1"]))
    for a, b in pieces:
        if b > a:
            conn.execute("INSERT INTO match_edit(t0, t1, kind, value, source) VALUES (%s,%s,%s,%s,'ui')",
                         (a, b, e["kind"], Jsonb(e["value"]) if e["value"] is not None else None))


def add(conn, body: dict) -> dict:
    """Record one edit for a span. Conflicting live edits over that span are withdrawn first, keeping any part
    of them outside the new span, so the newest choice wins without the old one lurking underneath it."""
    t0, t1 = span(body.get("t0"), body.get("t1"))
    kind = body.get("kind")
    if kind not in EDIT_KINDS:
        raise Bad("unknown edit kind")
    value = _check_value(kind, body.get("value"))
    replaced = [e for e in live_edits(conn, t0, t1) if e["kind"] in REPLACES[kind]]
    revoked = _revoke(conn, replaced)
    for e in replaced:
        _re_add(conn, e, t0, t1)
    row = conn.execute("INSERT INTO match_edit(t0, t1, kind, value, source) VALUES (%s,%s,%s,%s,'ui') "
                       "RETURNING id, created_at", (t0, t1, kind, Jsonb(value) if value is not None else None)).fetchone()
    conn.commit()
    return {"id": row[0], "created_at": row[1], "t0": t0, "t1": t1, "kind": kind,
            "value": value, "revoked": revoked}


def revoke(conn, edit_id: int) -> dict:
    r = conn.execute("SELECT id, t0, t1 FROM match_edit WHERE id = %s", (edit_id,)).fetchone()
    if r is None:
        raise Missing("no such edit")
    if not any(e["id"] == r[0] for e in live_edits(conn)):
        raise Bad("that edit is already revoked")
    _revoke(conn, [{"id": r[0], "t0": r[1], "t1": r[2]}])
    conn.commit()
    return {"revoked": r[0], "t0": r[1], "t1": r[2]}


def clear(conn, a, b, kinds: list | None = None) -> dict:
    """Withdraw every edit still in force over a span, or only those of the given kinds (the editor's
    'Default' button for a stretch, a gap or the whole journey)."""
    t0, t1 = span(a, b)
    if kinds is not None:
        if not isinstance(kinds, list) or set(kinds) - set(EDIT_KINDS):
            raise Bad("unknown edit kind")
        edits = [e for e in live_edits(conn, t0, t1) if e["kind"] in kinds]
    else:
        edits = live_edits(conn, t0, t1)
    ids = _revoke(conn, edits)
    conn.commit()
    return {"revoked": ids, "t0": t0, "t1": t1}
