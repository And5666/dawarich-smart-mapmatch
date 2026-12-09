"""Trace server: uploads from phones (Trace app, Overland, OwnTracks), raw history, the derived layers, the read API
and the web app (served from TRACE_WEB_DIR at /).

Raw fixes are append-only. A background thread processes new fixes every TRACE_BACKGROUND_MINUTES: L2 stays and
trips (layers), L4 stay names (naming), L3 matched lines (match; drawn as recorded when no Valhalla is set) and the
route tiles for the map.
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import threading
import time
from collections import Counter
from datetime import date, datetime, time as dtime, timedelta, timezone
from pathlib import Path

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles

from . import appapi, auth, cache, config, db, explore, insights as ins, kinds, layers, match, matcher, naming, parse, stats, tiles, webapi
from .config import TZ, TZ_NAME
from .events import event

log = logging.getLogger("trace")
logging.basicConfig(level=os.environ.get("TRACE_LOG_LEVEL", "INFO"), format="%(asctime)s %(name)s %(message)s")

app = FastAPI(title="Trace", docs_url=None, redoc_url=None, openapi_url=None)
app.middleware("http")(auth.middleware)


@app.middleware("http")
async def _fresh_pages(request: Request, call_next):
    """A page is never cached: the HTML and the modules beside it change together, and a browser that keeps one and
    not the other draws a page that no longer exists (a review server is reloaded many times a day)."""
    response = await call_next(request)
    path = request.url.path
    if response.headers.get("content-type", "").startswith("text/html"):
        response.headers["cache-control"] = "no-store, must-revalidate"
        for header in ("etag", "last-modified"):
            if header in response.headers:
                del response.headers[header]
    elif path.endswith((".js", ".css", ".mjs")):
        response.headers["cache-control"] = "no-cache"     # revalidate: a 304 is cheap, a stale module is not
    return response


@app.exception_handler(HTTPException)
async def _http_error(request: Request, exc: HTTPException):
    """Errors carry the plain sentence as `error` (the pages show it) and as FastAPI's usual `detail`."""
    d = exc.detail if isinstance(exc.detail, str) else str(exc.detail)
    return JSONResponse({"error": d, "detail": d}, status_code=exc.status_code, headers=getattr(exc, "headers", None))


app.include_router(auth.router)
app.include_router(auth.family_router)
app.include_router(appapi.router)
app.include_router(webapi.router)
app.include_router(matcher.router)
_stats = Counter()
_stats_lock = threading.Lock()
_bg = {"last_run": None, "last_ok": None, "last_error": None, "last": None}


def _bump(**kw: int) -> None:
    with _stats_lock:
        _stats.update(kw)


@app.on_event("startup")
def _startup() -> None:
    with db.pool().connection() as conn:
        db.migrate(conn)
    cache.clear()
    if os.environ.get("TRACE_WARM", "1") == "1":
        threading.Thread(target=_warm, daemon=True, name="trace-warm").start()
    if os.environ.get("TRACE_BACKGROUND", "on").lower() not in ("off", "0", "false", "no"):
        threading.Thread(target=_background, daemon=True, name="trace-bg").start()
    event("start", tz=TZ_NAME, matching=bool(config.VALHALLA_URL), photon=bool(config.PHOTON_URL))


def process(conn) -> dict:
    """One pass over new fixes: L2 layers, stay names, L3 lines, route tiles."""
    out = {"layers": layers.run_dirty(conn)}
    out["names"] = naming.run(conn)
    out["kinds"] = kinds.fill(conn)
    out["match"] = match.run(conn, "dirty", limit=int(os.environ.get("TRACE_MATCH_LIMIT", "200")))
    out["lines_added"] = tiles.sync(conn)
    return out


def _warm() -> None:
    """Work out the slow results once after start (Insights for every year, all-time heat and countries)."""
    try:
        now_year = datetime.now(TZ).year
        with db.pool().connection() as conn:
            for y in ins.years(conn, now_year):
                cache.get(conn, ("insights", y), lambda c, y=y: ins.insights(c, y, now_year))
            cache.get(conn, ("heat",), lambda c: explore.heat(c, None, None))
            cache.get(conn, ("countries",), lambda c: ins.visited(c, None, None))
            cache.get(conn, ("explored",), explore.explored)
    except Exception:
        log.exception("warm-up failed")


def _background() -> None:
    time.sleep(5)
    while True:
        _bg["last_run"] = datetime.now(timezone.utc)
        try:
            with db.pool().connection() as conn:
                res = process(conn)
            _bg["last_ok"], _bg["last_error"], _bg["last"] = _bg["last_run"], None, res
            m = res.get("match") or {}
            if (res.get("layers") or {}).get("added") or m.get("matched") or m.get("failed"):
                event("process", **{k: v for k, v in res.items() if k != "layers"})
            cache.refresh_stale()       # slow results whose data changed: worked out again before anyone asks
        except Exception as e:  # keep the loop alive, but say so
            log.exception("background")
            _bg["last_error"] = "%s: %s" % (type(e).__name__, str(e)[:300])
            event("error", where="background", error=_bg["last_error"])
        time.sleep(config.BACKGROUND_MIN * 60)


@app.get("/healthz")
def healthz():
    with db.pool().connection() as conn:
        conn.execute("SELECT 1")
    return {"ok": True}


@app.get("/api/config")
def api_config():
    """What the pages need to know about this server (no secrets)."""
    basemap = config.PMTILES_URL or ("/basemap.pmtiles" if config.PMTILES_FILE and os.path.isfile(config.PMTILES_FILE) else "")
    return {"tz": TZ_NAME, "basemap": basemap, "matching": bool(config.VALHALLA_URL), "photon": bool(config.PHOTON_URL),
            "public_url": config.PUBLIC_URL, "background": _bg}


@app.get("/basemap.pmtiles")
def basemap(request: Request):
    """A local PMTiles file (TRACE_PMTILES_FILE), served with Range support by FileResponse."""
    if not config.PMTILES_FILE or not os.path.isfile(config.PMTILES_FILE):
        raise HTTPException(404, "no basemap file configured")
    return FileResponse(config.PMTILES_FILE, media_type="application/octet-stream")


# ------------------------------------------------- uploads from other loggers
def _key_hash(request: Request, api_key: str) -> str:
    key = api_key or request.headers.get("authorization", "").removeprefix("Bearer ").strip()
    if not key:
        raise HTTPException(401, "api_key needed (Settings > Devices > Upload keys)")
    return hashlib.sha256(key.encode()).hexdigest()


def _store(kh: str, fixes: list[dict], kind: str) -> int:
    with db.pool().connection() as conn:
        slug, owner = db.key_target(conn, kh)
        if slug is None:
            _bump(refused=1)
            raise HTTPException(401, "unknown or revoked key")
        if owner is None:                    # a key from before accounts: its device still says whose phone it is
            owner = db.device_owner(conn, slug)
        for f in fixes:
            f["device_slug"] = slug
            f["owner_id"] = owner
        new = db.insert_fixes(conn, fixes)
    _bump(batches=1, fixes=len(fixes), new=new, **{kind: 1})
    return new


@app.post("/api/v1/overland/batches")
@app.post("/api/v1/points")
async def overland(request: Request, api_key: str = Query(default="")):
    """Overland (and Dawarich's /api/v1/points, same body): {"locations": [GeoJSON Point features]}."""
    kh = _key_hash(request, api_key)
    body = await request.body()
    try:
        fixes = parse.overland(json.loads(body))
    except (ValueError, parse.BadBatch):
        _bump(bad_batch=1)
        raise HTTPException(400, "not an Overland batch")
    await run_in_threadpool(_store, kh, fixes, "overland")
    return {"result": "ok"}


@app.post("/api/v1/owntracks/points")
async def owntracks(request: Request, api_key: str = Query(default="")):
    """OwnTracks HTTP mode: one location message (or a list). Answers [] as OwnTracks expects."""
    kh = _key_hash(request, api_key)
    body = await request.body()
    try:
        fixes = parse.owntracks(json.loads(body))
    except (ValueError, parse.BadBatch):
        _bump(bad_batch=1)
        raise HTTPException(400, "not an OwnTracks message")
    await run_in_threadpool(_store, kh, fixes, "owntracks")
    return JSONResponse([])


def _local_day(d: date) -> tuple[datetime, datetime]:
    t0 = datetime.combine(d, dtime(0), TZ)
    t1 = datetime.combine(d + timedelta(days=1), dtime(0), TZ)
    return t0.astimezone(timezone.utc), t1.astimezone(timezone.utc)


def _json(o) -> Response:
    return Response(db.dumps(o), media_type="application/json")


def _vis_args(vis: dict | None) -> dict:
    """Keyword arguments for a read helper from auth.visibility(); empty when nothing is filtered (legacy install)."""
    return {} if vis is None else {"owners": vis["owners"], "include_unowned": vis["include_unowned"]}


@app.get("/api/day")
def api_day(request: Request, d: date = Query(alias="date"), owner: str | None = None):
    """Raw fixes of a local day. `owner=<id>` (or all) limits them to people whose raw fixes you may see; without an
    account (legacy password install) nothing is filtered, as before."""
    t0, t1 = _local_day(d)
    vis = auth.visibility(request, "raw", owner)
    with db.pool().connection() as conn:
        return _json({"date": d.isoformat(), "tz": TZ_NAME, "fixes": db.day_fixes(conn, t0, t1, **_vis_args(vis))})


@app.get("/api/range")
def api_range(request: Request, start: datetime, end: datetime, owner: str | None = None):
    if end <= start or end - start > timedelta(days=31):
        raise HTTPException(400, "range must be 0-31 days")
    s = start if start.tzinfo else start.replace(tzinfo=TZ)
    e = end if end.tzinfo else end.replace(tzinfo=TZ)
    vis = auth.visibility(request, "raw", owner)
    with db.pool().connection() as conn:
        return _json({"fixes": db.day_fixes(conn, s, e, **_vis_args(vis))})


@app.get("/api/now")
def api_now(request: Request, owner: str | None = None):
    vis = auth.visibility(request, "raw", owner)
    with db.pool().connection() as conn:
        return _json({"at": datetime.now(timezone.utc), "devices": db.now_state(conn, **_vis_args(vis))})


@app.get("/api/counts")
def api_counts(request: Request, start: datetime, end: datetime, owner: str | None = None):
    vis = auth.visibility(request, "raw", owner)
    with db.pool().connection() as conn:
        return _json(db.counts(conn, start, end, **_vis_args(vis)))


@app.get("/api/track")
def api_track(request: Request, d: date = Query(alias="date"), owner: str | None = None):
    """L1: one person track for a local day (sources merged, spikes and poor fixes left out; raw is in /api/day).
    `owner` filters whose fixes the track is worked out from; without an account nothing is filtered."""
    t0, t1 = _local_day(d)
    vis = auth.visibility(request, "raw", owner)
    with db.pool().connection() as conn:
        kept, dropped = layers.track(conn, t0, t1, **_vis_args(vis))
    pts = [{"ts": datetime.fromtimestamp(f["t"], timezone.utc), "lat": f["lat"], "lon": f["lon"], "acc": f["acc"],
            "speed": f["speed"], "device": f["device"], "source": f["source"]} for f in kept]
    return _json({"date": d.isoformat(), "ver": layers.L1_VER, "dropped": dropped, "points": pts})


@app.get("/api/timeline")
def api_timeline(d: date = Query(alias="date")):
    """L2: stays, trips (legs) and gaps that touch a local day, oldest first."""
    t0, t1 = _local_day(d)
    with db.pool().connection() as conn:
        segs = layers.day_segments(conn, t0, t1)
        behind = conn.execute("SELECT min(created_at) FROM dirty WHERE done_at IS NULL").fetchone()[0]
    return _json({"date": d.isoformat(), "ver": layers.L2_VER, "pending_since": behind, "segments": segs})


@app.get("/api/match")
def api_match(d: date = Query(alias="date")):
    """L3: matched journeys touching a local day: the drawn line in pieces (mode, kind, [[lat, lon, t]])."""
    t0, t1 = _local_day(d)
    with db.pool().connection() as conn:
        rows = match.day_matches(conn, t0, t1)
    js = [{"id": r["id"], "t0": r["t0"], "t1": r["t1"], "status": r["status"], "km": r["km"], "modes": r["modes"] or {},
           "quality": r["quality"] or {}, "error": r["error"], "n_in": r["n_in"],
           "pieces": (r.get("result") or {}).get("pieces") or []} for r in rows]
    return _json({"date": d.isoformat(), "engine": rows[0]["engine"] if rows else None, "journeys": js})


@app.get("/api/stats")
def api_stats(start: date, end: date):
    """Distance by mode, time moving, trips, stays, places and a 0-5 heat per local day, start..end inclusive
    (<= 4000 days): range statistics + calendar heat."""
    if end < start or (end - start).days > 4000:
        raise HTTPException(400, "start..end must be 0-4000 days")
    with db.pool().connection() as conn:
        return _json(stats.stats(conn, start, end))


@app.get("/api/places")
def api_places():
    """Every named place you stayed at: visits, minutes, first/last visit, where."""
    with db.pool().connection() as conn:
        return _json({"places": explore.places(conn)})


@app.get("/api/heat")
def api_heat(request: Request, start: date | None = None, end: date | None = None, owner: str | None = None):
    """Minutes seen per ~50 m cell over local days start..end (both optional = all time). `owner` limits the fixes
    to people whose raw fixes you may see."""
    if start and end and end < start:
        raise HTTPException(400, "end before start")
    vis = auth.visibility(request, "raw", owner)
    with db.pool().connection() as conn:
        if start is None and end is None:
            if vis is None:
                return _json(cache.get(conn, ("heat",), lambda c: explore.heat(c, None, None)))
            key = ("heat", tuple(vis["owners"]), bool(vis["include_unowned"]))
            return _json(cache.get(conn, key, lambda c: explore.heat(c, None, None, **_vis_args(vis))))
        return _json(explore.heat(conn, start, end, **_vis_args(vis)))


@app.get("/api/heat/explored")
def api_explored(request: Request, owner: str | None = None):
    """Fog of war: every ~50 m cell ever visited (fixes + drawn route lines), all time. `owner` limits the fix part;
    the drawn route lines are derived data and still cover the whole install (see the household note in docs/api.md)."""
    vis = auth.visibility(request, "raw", owner)
    with db.pool().connection() as conn:
        if vis is None:
            return _json(cache.get(conn, ("explored",), explore.explored))
        key = ("explored", tuple(vis["owners"]), bool(vis["include_unowned"]))
        return _json(cache.get(conn, key, lambda c: explore.explored(c, **_vis_args(vis))))


@app.get("/api/tiles/{z}/{x}/{y}.pbf")
def api_tile(z: int, x: int, y: int, start: date | None = None, end: date | None = None):
    """Route vector tile (MVT, layer 'routes'): month / year / all-time maps without downloading every point."""
    if not (0 <= z <= 22 and 0 <= x < 2 ** z and 0 <= y < 2 ** z):
        raise HTTPException(400, "bad tile")
    t0 = _local_day(start)[0] if start else None
    t1 = _local_day(end)[1] if end else None
    with db.pool().connection() as conn:
        data = tiles.tile(conn, z, x, y, t0, t1)
    return Response(data, media_type="application/x-protobuf", headers={"Cache-Control": "public, max-age=300"})


@app.get("/api/routes/bounds")
def api_route_bounds(start: date | None = None, end: date | None = None):
    """Where the routes of a range (or all time) are: [[south, west], [north, east]], flights left out."""
    t0 = _local_day(start)[0] if start else None
    t1 = _local_day(end)[1] if end else None
    with db.pool().connection() as conn:
        return _json({"bounds": tiles.bounds(conn, t0, t1)})


# ------------------------------------------------------------- the web app
WEB_DIR = Path(os.environ.get("TRACE_WEB_DIR") or Path(__file__).resolve().parent.parent.parent / "web")
_VENDOR = Path(__file__).resolve().parent.parent.parent.parent / "mapmatch" / "portal" / "static" / "vendor"


@app.get("/lib/fonts/{stack}/{rng}.pbf")
def glyphs(stack: str, rng: str):
    """Glyph ranges for the basemap labels. Ranges not shipped answer an empty set (no label, no 404 per tile)."""
    base = (WEB_DIR / "lib" / "fonts").resolve()
    f = (base / stack / ("%s.pbf" % rng)).resolve()
    if f.parent.parent == base and f.is_file():
        return FileResponse(f, media_type="application/x-protobuf", headers={"Cache-Control": "public, max-age=86400"})
    return Response(b"", media_type="application/x-protobuf", headers={"Cache-Control": "public, max-age=86400"})


@app.get("/lib/{name}")
def vendored(name: str):
    """MapLibre: web/lib (the image copies it there) or, running from a checkout, the mapmatch portal's copy."""
    for d in (WEB_DIR / "lib", _VENDOR):
        f = d / name
        if name in ("maplibre-gl.js", "maplibre-gl.css") and f.is_file():
            return FileResponse(f, headers={"Cache-Control": "public, max-age=86400"})
    f = (WEB_DIR / "lib" / name).resolve()
    if f.parent == (WEB_DIR / "lib").resolve() and f.is_file():
        return FileResponse(f, headers={"Cache-Control": "public, max-age=86400"})
    raise HTTPException(404, "not found")
if WEB_DIR.is_dir():
    app.mount("/", StaticFiles(directory=str(WEB_DIR), html=True), name="web")
