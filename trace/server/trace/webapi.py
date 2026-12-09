"""Web app API (docs/api.md): insights, trips, places + visits, points, notes, imports, exports,
settings. Reads are GET; every write is a POST behind guard.write_guard that appends a new row (nothing is updated or
deleted) and logs an event (events.py)."""
from __future__ import annotations

from datetime import date, datetime, timedelta

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse, Response, StreamingResponse

from . import auth, cache, db, edits, explore, exports, geo, imports, insights as ins, kinds, layers, places, trips
from .events import event
from .guard import json_body, upload_guard, write_guard
from .parse import _ts
from .places import Bad, Missing

router = APIRouter(prefix="/api")


def _json(o, status: int = 200) -> Response:
    return Response(db.dumps(o), status_code=status, media_type="application/json")


def _vis_args(vis: dict | None) -> dict:
    """Keyword arguments for a read helper from auth.visibility(); empty when nothing is filtered (legacy install)."""
    return {} if vis is None else {"owners": vis["owners"], "include_unowned": vis["include_unowned"]}


def _when(v: str | None, end: bool) -> datetime | None:
    """A date (local day; an end date is inclusive) or an ISO time -> UTC datetime."""
    if v is None or v == "":
        return None
    if len(v) == 10:
        try:
            d = date.fromisoformat(v)
        except ValueError:
            raise HTTPException(400, "bad date")
        return layers.local_day(d)[1 if end else 0]
    t = _ts(v)
    if t is None:
        raise HTTPException(400, "bad time")
    return t if t.tzinfo else t.replace(tzinfo=layers.TZ)


def _run(fn):
    """Run a db function in the pool, turning Bad/Missing into 400/404."""
    def go():
        try:
            with db.pool().connection() as conn:
                return fn(conn)
        except Bad as e:
            raise HTTPException(400, str(e))
        except Missing as e:
            raise HTTPException(404, str(e))
    return run_in_threadpool(go)


# ------------------------------------------------------------------ reads
@router.get("/insights")
async def api_insights(year: int | None = None):
    now_year = datetime.now(layers.TZ).year
    y = year or now_year
    if not 1990 <= y <= now_year + 1:
        raise HTTPException(400, "bad year")
    return _json(await _run(lambda c: cache.get(c, ("insights", y), lambda c2: ins.insights(c2, y, now_year))))


@router.get("/insights/countries")
async def api_countries(start: str | None = None, end: str | None = None):
    """Scratch map: the countries visited over start..end (open = all time), with their outlines."""
    t0, t1 = _when(start, False), _when(end, True)
    if t0 is None and t1 is None:
        cs = await _run(lambda c: cache.get(c, ("countries",), lambda c2: ins.visited(c2, None, None)))
    else:
        cs = await _run(lambda c: ins.visited(c, t0, t1))
    return _json({"countries": cs, "shapes": await run_in_threadpool(geo.shapes, [c["code"] for c in cs])})


@router.get("/trips")
async def api_trips():
    return _json(await _run(trips.listing))


@router.get("/trips/{tid}")
async def api_trip(tid: str):
    return _json(await _run(lambda c: trips.detail(c, tid)))


@router.get("/places/list")
async def api_places_list():
    return _json({"places": await _run(places.list_places),
                  "kinds": [{"kind": k, "label": label} for k, label, _ in kinds.KINDS]})


@router.get("/visits")
async def api_visits(start: str, end: str, place_id: str | None = None):
    t0, t1 = _when(start, False), _when(end, True)
    if t1 <= t0 or t1 - t0 > timedelta(days=400):
        raise HTTPException(400, "range must be 0-400 days")
    vs = await _run(lambda c: places.visits(c, t0, t1))
    if place_id:
        vs = [v for v in vs if v["place_id"] == place_id]
    return _json({"visits": vs})


@router.get("/points")
async def api_points(request: Request, start: str | None = None, end: str | None = None, device: str | None = None,
                     source: str | None = None, limit: int = Query(default=100, ge=1, le=1000), offset: int = Query(default=0, ge=0),
                     order: str = Query(default="desc", pattern="^(asc|desc)$"), owner: str | None = None):
    t0, t1 = _when(start, False), _when(end, True)
    vis = await run_in_threadpool(auth.visibility, request, "raw", owner)
    return _json(await _run(lambda c: edits.points(c, t0, t1, device, source, limit, offset, order, **_vis_args(vis))))


@router.get("/devices")
async def api_devices(request: Request, owner: str | None = None):
    vis = await run_in_threadpool(auth.visibility, request, "raw", owner)
    return _json({"devices": await _run(lambda c: edits.devices(c, **_vis_args(vis)))})


@router.get("/notes")
async def api_notes(start: str | None = None, end: str | None = None):
    t0, t1 = _when(start, False), _when(end, True)
    return _json({"notes": await _run(lambda c: edits.notes(c, t0, t1))})


@router.get("/imports")
async def api_imports():
    return _json({"imports": await _run(imports.listing)})


@router.get("/settings")
async def api_settings():
    return _json({"settings": await _run(edits.settings)})


@router.get("/export")
async def api_export(request: Request, start: date, end: date, format: str = Query(pattern="^(gpx|geojson|csv)$"),
                     layer: str = Query(default="track", pattern="^(raw|track)$"), device: str | None = None,
                     source: str | None = None, owner: str | None = None):
    if end < start or (end - start).days > exports.MAX_DAYS:
        raise HTTPException(400, "start..end must be 0-%d days" % exports.MAX_DAYS)
    vis = await run_in_threadpool(auth.visibility, request, "raw", owner)
    name = "trace-%s-%s-%s.%s" % (start, end, layer, format)
    event("export", format=format, layer=layer, start=str(start), end=str(end))
    return StreamingResponse(exports.stream(start, end, format, layer, device, source, **_vis_args(vis)),
                             media_type=exports.TYPES[format],
                             headers={"Content-Disposition": 'attachment; filename="%s"' % name, "Cache-Control": "no-store"})


# ------------------------------------------------------------------ writes
@router.post("/places", dependencies=[Depends(write_guard)])
async def post_place(request: Request):
    b = await json_body(request)
    r = await _run(lambda c: places.create_place(c, b))
    event("edit", what="place", id=r["id"], name=r["name"][:80], op="create")
    return _json(r, 201)


@router.post("/places/{pid}", dependencies=[Depends(write_guard)])
async def post_place_edit(pid: str, request: Request):
    b = await json_body(request)
    r = await _run(lambda c: places.update_place(c, pid, b))
    event("edit", what="place", id=pid, op="revise", changed=",".join(r["changed"]))
    return _json(r)


@router.post("/visits/{seg_id}", dependencies=[Depends(write_guard)])
async def post_visit(seg_id: int, request: Request):
    b = await json_body(request)
    r = await _run(lambda c: places.set_visit(c, seg_id, b))
    event("edit", what="visit", seg=seg_id, status=r["status"], place=r["place_id"])
    return _json(r)


@router.post("/trips", dependencies=[Depends(write_guard)])
async def post_trip(request: Request):
    b = await json_body(request)
    r = await _run(lambda c: trips.create(c, b))
    event("edit", what="trip", id=r["id"], op="create", name=r["name"][:80])
    full = await _run(lambda c: trips.detail(c, r["id"]))
    return _json({**r, "trip": full}, 201)


@router.post("/trips/{tid}", dependencies=[Depends(write_guard)])
async def post_trip_edit(tid: int, request: Request):
    b = await json_body(request)
    r = await _run(lambda c: trips.update(c, tid, b))
    event("edit", what="trip", id=tid, op="revise", changed=",".join(sorted(b))[:100])
    if b.get("deleted"):
        return _json({**r, "trip": None})
    full = await _run(lambda c: trips.detail(c, tid))
    return _json({**r, "trip": full})


@router.post("/points/exclude", dependencies=[Depends(write_guard)])
async def post_exclude(request: Request):
    b = await json_body(request)
    r = await _run(lambda c: edits.exclude(c, b))
    event("edit", what="points", excluded=r["excluded"], changed=r["changed"], unchanged=r["unchanged"])
    return _json(r)


@router.post("/notes", dependencies=[Depends(write_guard)])
async def post_note(request: Request):
    b = await json_body(request)
    r = await _run(lambda c: edits.create_note(c, b))
    event("edit", what="note", id=r["id"], op="create")
    return _json(r, 201)


@router.post("/notes/{nid}", dependencies=[Depends(write_guard)])
async def post_note_edit(nid: int, request: Request):
    b = await json_body(request)
    r = await _run(lambda c: edits.update_note(c, nid, b))
    event("edit", what="note", id=nid, op="delete" if b.get("deleted") else "revise")
    return _json(r)


@router.post("/settings", dependencies=[Depends(write_guard)])
async def post_settings(request: Request):
    b = await json_body(request)
    r = await _run(lambda c: edits.set_settings(c, b))
    event("edit", what="settings", keys=",".join(r["keys"])[:200], saved=r["saved"])
    return _json(r)


@router.post("/imports", dependencies=[Depends(upload_guard)])
async def post_import(request: Request):
    limit = imports.MAX_BYTES + 64 * 1024
    try:
        if int(request.headers.get("content-length") or 0) > limit:
            raise HTTPException(413, "file too large (max 50 MB)")
    except ValueError:
        raise HTTPException(400, "bad content-length")
    buf = bytearray()
    async for chunk in request.stream():
        buf += chunk
        if len(buf) > limit:
            raise HTTPException(413, "file too large (max 50 MB)")
    acct = getattr(request.state, "account", None)
    try:
        name, data = imports.split_multipart(request.headers.get("content-type", ""), bytes(buf))
        r = await run_in_threadpool(imports.handle, name, data, acct["id"] if acct else None)
    except imports.Refused as e:
        return JSONResponse({"error": e.msg, **{k: (v.isoformat() if hasattr(v, "isoformat") else v) for k, v in e.extra.items()}},
                            status_code=e.status)
    return _json(r, 201)


# ------------------------------------------------------- devices: pairing + upload keys
@router.get("/devices/pending")
async def api_pair_pending():
    """Phones waiting to be approved (Settings > Devices)."""
    from . import appapi
    return _json({"requests": await run_in_threadpool(appapi.pending)})


@router.post("/devices/pair/{rid}", dependencies=[Depends(write_guard)])
async def post_pair(rid: str, request: Request):
    """{decision: approved|denied, device?: name}: approve or deny a phone's pair request."""
    from . import appapi
    b = await json_body(request)
    acct = getattr(request.state, "account", None)
    return _json(await run_in_threadpool(appapi.decide, rid, str(b.get("decision") or ""), b.get("device"),
                                         acct["id"] if acct else None))


@router.get("/devices/keys")
async def api_keys(request: Request):
    """Your upload keys for Overland / OwnTracks / Dawarich-style clients (never the keys themselves). A legacy
    password-only install has no account, so it keeps listing every key as before."""
    acct = getattr(request.state, "account", None)

    def go(c):
        where, args = "", ()
        if acct:
            where, args = " WHERE owner_id = %s", (acct["id"],)
        cur = c.execute("SELECT left(key_hash, 8) AS id, label, device, created_at, last_used, revoked_at FROM upload_key"
                        + where + " ORDER BY created_at DESC", args)
        names = [x.name for x in cur.description]
        return [dict(zip(names, r)) for r in cur.fetchall()]
    return _json({"keys": await _run(go)})


@router.post("/devices/keys", dependencies=[Depends(write_guard)])
async def post_key(request: Request):
    """{label, device}: a new upload key, owned by the signed-in account. The key is in this answer only; the server
    keeps its sha256. A device that already belongs to another member is refused (history never moves by uploading)."""
    import hashlib
    import re
    import secrets
    b = await json_body(request)
    acct = getattr(request.state, "account", None)
    owner_id = acct["id"] if acct else None
    label = str(b.get("label") or "").strip()[:60] or "logger"
    device = str(b.get("device") or "").strip().lower()
    if not re.match(r"^[a-z0-9][a-z0-9_-]{0,39}$", device):
        raise HTTPException(400, "device name: 1-40 of a-z 0-9 _ -")
    key = secrets.token_urlsafe(24)

    def go(c):
        existing = db.device_owner(c, device)
        if owner_id is not None and existing is not None and int(existing) != int(owner_id):
            raise HTTPException(403, "that device belongs to another member of the household")
        db.device_ids(c, {device: "phone"}, owner_id=owner_id)
        c.execute("INSERT INTO upload_key(key_hash, label, device, owner_id) VALUES (%s, %s, %s, %s)",
                  (hashlib.sha256(key.encode()).hexdigest(), label, device, owner_id))
        c.commit()
    await _run(go)
    event("key", step="created", label=label, device=device)
    return _json({"key": key, "label": label, "device": device}, 201)


@router.post("/devices/keys/{kid}/revoke", dependencies=[Depends(write_guard)])
async def post_key_revoke(kid: str, request: Request):
    acct = getattr(request.state, "account", None)

    def go(c):
        sql = "UPDATE upload_key SET revoked_at = now() WHERE left(key_hash, 8) = %s AND revoked_at IS NULL"
        args = [kid]
        if acct:
            sql += " AND owner_id = %s"; args.append(acct["id"])
        n = c.execute(sql, args).rowcount
        c.commit()
        if not n:
            raise Missing("no such key")
    await _run(go)
    event("key", step="revoked", id=kid)
    return _json({"id": kid, "revoked": True})


@router.post("/devices/{slug}/unpair", dependencies=[Depends(write_guard)])
async def post_unpair(slug: str):
    """Stop a paired phone's uploads (its token gets 401; its history stays). Pair again from the app."""
    def go(c):
        n = c.execute("UPDATE device SET token_hash = NULL WHERE slug = %s AND token_hash IS NOT NULL", (slug,)).rowcount
        c.commit()
        if not n:
            raise Missing("no paired phone called %s" % slug)
    await _run(go)
    event("pair", step="unpaired", device=slug)
    return _json({"device": slug, "paired": False})


# ------------------------------------------------------- Settings page (jobs, matching, integrations, data, about)
# Appended for the Settings rebuild. Nothing above this line changed: these are new reads and actions only.
from . import integrations as integrations_mod  # noqa: E402  (appended, kept next to its routes)
from . import jobs as jobs_mod  # noqa: E402

jobs_mod.install()      # the stored matching defaults apply to every L3 run, including the background pass


@router.get("/jobs")
async def api_jobs():
    """Background pass state, running jobs and the last few finished ones (Settings > Jobs)."""
    return _json(await _run(lambda c: jobs_mod.state(c)))


@router.post("/jobs/{action}", dependencies=[Depends(write_guard)])
async def api_job_start(action: str):
    """Start a long action in a thread: process | layers | rematch | tiles. Answers the job to poll."""
    try:
        job = await run_in_threadpool(jobs_mod.start, action)
    except KeyError:
        raise HTTPException(404, "no such job")
    return _json({"job": job}, 202)


@router.get("/jobs/{jid}")
async def api_job(jid: str):
    """One job: state, what it has written so far, and its summary when it finishes."""
    job = await _run(lambda c: jobs_mod.get(jid, c))
    if job is None:
        raise HTTPException(404, "no such job")
    return _json({"job": job})


@router.get("/matching")
async def api_matching():
    """The engine, the stored matching defaults, journey counts and what the background pass last did."""
    return _json(await _run(jobs_mod.matching_state))


@router.post("/matching", dependencies=[Depends(write_guard)])
async def api_matching_set(request: Request):
    """{setting: value}: change the matching defaults (match_* keys). Applies to the next run."""
    b = await json_body(request)
    try:
        return _json(await _run(lambda c: jobs_mod.set_match_settings(c, b)))
    except ValueError as e:
        raise HTTPException(400, str(e))


@router.get("/integrations")
async def api_integrations():
    """Where Valhalla, Photon and the basemap are configured (from the environment: read-only) and the last check."""
    return _json(integrations_mod.state())


@router.post("/integrations/check", dependencies=[Depends(write_guard)])
async def api_integrations_check():
    """Ask every configured service now: reachable, how long it took, what it answered."""
    return _json(await run_in_threadpool(integrations_mod.check, True))


@router.get("/data/summary")
async def api_data_summary():
    """What is in this install: fixes, devices, layers, imports, notes and the database size (Settings > Data)."""
    return _json(await _run(jobs_mod.data_summary))


@router.get("/about")
async def api_about():
    """Version facts: the deployment's TRACE_VERSION (or none), the engine and the layer versions."""
    return _json(await run_in_threadpool(jobs_mod.about))
