"""Trace phone app API (docs/app-protocol.md): pairing approved in the web app, uploads with an ack cursor.

The app's token is never stored, only its sha256. A new install asks to pair (`hello`); the request waits until it is
approved or denied in the web app (Settings > Devices, routes in webapi.py), so no message service is needed.
"""
from __future__ import annotations

import hashlib
import json
import re
import secrets


from fastapi import APIRouter, Header, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from psycopg.types.json import Jsonb

from . import db
from .events import event
from .parse import _f, _ts

router = APIRouter(prefix="/api/app")
_HEX64 = re.compile(r"^[0-9a-f]{64}$")


_SLUG = re.compile(r"^[a-z0-9][a-z0-9_-]{0,39}$")


def slug_for(profile: int, model: str | None = None) -> str:
    """Suggested device name for a request: 'phone' for the phone's main user, 'phone-<n>' for another Android
    user / work profile. The person approving can pick any other name (a second phone, a partner's phone)."""
    return "phone" if not profile else "phone-%d" % profile


def _token_hash(authorization: str | None) -> str:
    if not authorization or not authorization.startswith("Bearer ") or len(authorization) < 20:
        raise HTTPException(401, "token needed")
    return hashlib.sha256(authorization[7:].strip().encode()).hexdigest()


def _hello(body: dict) -> dict:
    th = str(body.get("token_sha256") or "").lower()
    if not _HEX64.match(th):
        raise HTTPException(400, "token_sha256 must be 64 hex chars")
    try:
        profile = int(body.get("profile"))
    except (TypeError, ValueError):
        raise HTTPException(400, "profile must be the Android user id")
    model = str(body.get("model") or "")[:60] or None
    ver = str(body.get("app_version") or "")[:30] or None
    app = re.sub(r"[^a-z0-9_-]", "", str(body.get("app") or "trace").lower())[:20] or "trace"
    with db.pool().connection() as conn:
        row = conn.execute("SELECT id, decision FROM pair_request WHERE token_hash = %s", (th,)).fetchone()
        if row:
            return {"request_id": row[0], "status": row[1] or "pending"}
        rid = secrets.token_hex(8)
        conn.execute("""INSERT INTO pair_request(id, token_hash, profile, model, app_version, asked_at, app)
                        VALUES (%s, %s, %s, %s, %s, now(), %s)""", (rid, th, profile, model, ver, app))
        conn.commit()
    event("pair", step="requested", req=rid, profile=profile, model=model, app_version=ver, app=app)
    return {"request_id": rid, "status": "pending"}


def pending() -> list[dict]:
    """Pair requests nobody has answered yet, newest first (Settings > Devices)."""
    with db.pool().connection() as conn:
        cur = conn.execute("""SELECT id, profile, model, app_version, app, asked_at FROM pair_request
                               WHERE decision IS NULL ORDER BY asked_at DESC LIMIT 50""")
        names = [c.name for c in cur.description]
        rows = [dict(zip(names, r)) for r in cur.fetchall()]
    for r in rows:
        r["suggested_device"] = slug_for(r["profile"], r["model"])
    return rows


def decide(rid: str, decision: str, slug: str | None = None, owner_id: int | None = None) -> dict:
    """Approve or deny a pair request. Approving binds the app's token to device `slug` (made if new) and, when the
    approver has an account, to that person (`owner_id`); a newer install approved onto the same device replaces the
    older token, which then gets 401 (it is told 'replaced'). A device that already belongs to somebody else is
    refused: approving a phone must never move another member's history."""
    if decision not in ("approved", "denied"):
        raise HTTPException(400, "decision must be approved or denied")
    with db.pool().connection() as conn:
        row = conn.execute("SELECT id, profile, model, token_hash, decision FROM pair_request WHERE id = %s",
                           (rid,)).fetchone()
        if not row:
            raise HTTPException(404, "no such request")
        rid, profile, model, th, done = row
        if done:
            return {"id": rid, "status": done}
        dev_id = None
        if decision == "approved":
            slug = (slug or slug_for(profile, model)).strip().lower()
            if not _SLUG.match(slug):
                raise HTTPException(400, "device name: 1-40 of a-z 0-9 _ -")
            dev_id = db.device_ids(conn, {slug: "phone"}, owner_id=owner_id)[slug]
            owner = conn.execute("SELECT owner_id FROM device WHERE id = %s", (dev_id,)).fetchone()[0]
            if owner_id is not None and owner is not None and int(owner) != int(owner_id):
                raise HTTPException(403, "that device belongs to another member of the household")
            conn.execute("UPDATE device SET token_hash = %s WHERE id = %s", (th, dev_id))   # newest install wins
        conn.execute("UPDATE pair_request SET decision = %s, decided_at = now(), device_id = %s WHERE id = %s",
                     (decision, dev_id, rid))
        conn.commit()
    event("pair", step=decision, req=rid, profile=profile, device=slug if dev_id else None)
    return {"id": rid, "status": decision, "device": slug if dev_id else None}


def _status(th: str) -> dict:
    with db.pool().connection() as conn:
        row = conn.execute("""SELECT p.decision, d.slug, COALESCE(d.token_hash = p.token_hash, false)
                              FROM pair_request p LEFT JOIN device d ON d.id = p.device_id
                              WHERE p.token_hash = %s""", (th,)).fetchone()
    if not row:
        raise HTTPException(401, "unknown token")
    decision, slug, current = row
    if decision == "approved" and not current:
        return {"status": "replaced", "device": slug}      # a newer install of this profile took over
    return {"status": decision or "pending", "device": slug}


def _device_for(conn, th: str) -> tuple[int, str, int | None]:
    row = conn.execute("SELECT id, slug, owner_id FROM device WHERE token_hash = %s", (th,)).fetchone()
    if row:
        return row
    pend = conn.execute("SELECT decision FROM pair_request WHERE token_hash = %s", (th,)).fetchone()
    if pend and pend[0] is None:                       # still waiting for approval in the web app
        raise HTTPException(403, "not approved yet")
    raise HTTPException(401, "unknown or revoked token")


def app_fixes(slug: str, rows: list, owner_id: int | None = None) -> tuple[list[dict], int]:
    """App fix rows -> Trace fixes; returns (fixes, max seq seen). Bad rows are skipped but still acked. `owner_id`
    is the person the device belongs to (None before accounts exist)."""
    out, top = [], -1
    for r in rows if isinstance(rows, list) else []:
        if not isinstance(r, dict):
            continue
        try:
            top = max(top, int(r.get("seq")))
        except (TypeError, ValueError):
            continue
        lat, lon, ts = _f(r.get("lat")), _f(r.get("lon")), _ts(r.get("ts"))
        if lat is None or lon is None or ts is None or not (-90 <= lat <= 90 and -180 <= lon <= 180):
            continue
        speed = _f(r.get("speed"))
        b = _f(r.get("battery"))
        out.append({"device_slug": slug, "device_kind": "phone", "owner_id": owner_id, "stream": "app",
                    "ts": ts, "lat": lat, "lon": lon,
                    "acc": _f(r.get("acc")), "alt": _f(r.get("alt")), "vacc": _f(r.get("vacc")),
                    "speed": speed if speed is None or speed >= 0 else None, "course": _f(r.get("course")),
                    "battery": b if b is None or 0 <= b <= 1 else None,
                    "battery_state": "charging" if r.get("charging") else ("unplugged" if r.get("charging") is False else None),
                    "source": "app", "origin_ref": None,
                    "extra": {"app": {k: r.get(k) for k in ("seq", "provider", "state", "charging") if k in r}}})
    return out, top


def _store_status(conn, dev_id: int, slug: str, st, keys: tuple) -> None:
    """Append the app's self-report when it changed (merged over the last row)."""
    if not isinstance(st, dict):
        return
    st = {k: st[k] for k in keys if k in st}
    last = conn.execute("SELECT status FROM app_status WHERE device_id = %s ORDER BY id DESC LIMIT 1", (dev_id,)).fetchone()
    merged = {**(last[0] if last else {}), **st}
    if st and (last is None or last[0] != merged):
        conn.execute("INSERT INTO app_status(device_id, status) VALUES (%s, %s)", (dev_id, Jsonb(merged)))
        event("app", device=slug, status=merged)


def _batch(th: str, body: dict) -> dict:
    with db.pool().connection() as conn:
        dev_id, slug, owner_id = _device_for(conn, th)
        fixes, top = app_fixes(slug, body.get("fixes"), owner_id)
        hbs = []
        for h in body.get("heartbeats") or []:
            if not isinstance(h, dict):
                continue
            try:
                top = max(top, int(h.get("seq")))
            except (TypeError, ValueError):
                continue
            ts = _ts(h.get("ts"))
            if ts is not None:
                hbs.append((dev_id, ts, _f(h.get("battery")), str(h.get("state") or "")[:20] or None,
                            Jsonb({k: h.get(k) for k in ("seq", "charging") if k in h})))
        new = db.insert_fixes(conn, fixes)
        if hbs:
            conn.cursor().executemany("INSERT INTO heartbeat(device_id, ts, battery, state, extra) VALUES (%s, %s, %s, %s, %s) "
                             "ON CONFLICT DO NOTHING", hbs)
        _store_status(conn, dev_id, slug, body.get("status"), ("app", "app_version", "started", "sensors", "permissions"))
        conn.commit()
    from .app import _bump      # shared 10-min ingest counters
    _bump(app_batches=1, app_fixes=len(fixes), app_new=new, app_heartbeats=len(hbs))
    return {"acked_seq": top}


@router.post("/hello")
async def hello(request: Request):
    try:
        body = json.loads(await request.body())
    except ValueError:
        raise HTTPException(400, "json body needed")
    return await run_in_threadpool(_hello, body if isinstance(body, dict) else {})


@router.get("/status")
def status(authorization: str | None = Header(default=None)):
    return _status(_token_hash(authorization))


@router.post("/batch")
async def batch(request: Request, authorization: str | None = Header(default=None)):
    th = _token_hash(authorization)
    try:
        body = json.loads(await request.body())
    except ValueError:
        raise HTTPException(400, "json body needed")
    return await run_in_threadpool(_batch, th, body if isinstance(body, dict) else {})
