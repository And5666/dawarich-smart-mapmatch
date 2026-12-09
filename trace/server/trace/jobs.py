"""Settings > Jobs and Matching: the long actions the server can run, and the defaults the matcher uses.

Background pass: app.py's own thread processes new fixes every TRACE_BACKGROUND_MINUTES and keeps what happened
in app._bg. That is what the Jobs section reports; this module never starts a second background loop.

On-demand jobs: one pass now, a full L2 rebuild, a full rematch, and a map-line rebuild. Each runs in its own
daemon thread, returns a job id straight away, and the page polls it. Only one run of an action at a time (asking
again returns the running one), so a slow rematch is never doubled.

Matching defaults: stored in the same `setting` table the map's settings use, under match_* keys, with the engine's
own values as fallbacks. install() wraps match.run, match.overrides_and_options and match.journeys once, so the
background pass and these jobs all read the stored values. A default that differs from the engine's own goes into
the journey's input hash, so "match everything again" re-matches exactly the journeys a change affects. With no
stored value nothing changes: the wrappers add nothing to what the engine receives.
"""
from __future__ import annotations

import os
import secrets
import sys
import threading
import time
from datetime import datetime, timedelta, timezone

from . import config, db, edits, layers, match, matcher, tiles
from .events import event

MODES = ("walk", "cycle", "drive", "train")

# The Matching section, and what each one does. Defaults are the engine's own behaviour today.
MATCH_DEFAULTS = {
    "match_gap_min": 180,          # minutes of silence that end a journey (match.SPLIT_GAP)
    "match_strength": "fill",      # fill: route the holes it can; strict: only draw what the map clearly fits
    "match_snap_detailed": False,  # also snap tracks logged in fine detail (a watch); phones are always snapped
    "match_min_km": 0.0,           # journeys shorter than this stay as recorded (0 = no shortest length)
    "match_modes": list(MODES),    # which modes are drawn on the map at all; the others stay as recorded
    "match_train": True,           # draw a train ride on the railway; off: keep it as recorded
}
MATCH_HELP = {
    "match_gap_min": "A silence longer than this ends one journey and starts the next.",
    "match_strength": "Fill routes gaps the map can plausibly cover; strict only draws what the map clearly fits.",
    "match_snap_detailed": "Watch and bike-computer tracks are kept as recorded by default. On: put them on the map too.",
    "match_min_km": "Shorter journeys are drawn exactly as recorded. 0 turns this off.",
    "match_modes": "The modes put onto the map. The rest keep their GPS exactly as recorded.",
    "match_train": "Put a train ride on the railway. Off: it stays as recorded.",
}


# ------------------------------------------------------------------ matching defaults
def _clean_match_value(key: str, value):
    """Validate one matching value, returning it in the stored shape or raising ValueError."""
    if key == "match_gap_min":
        v = int(value)
        if not 5 <= v <= 24 * 60:
            raise ValueError("the journey gap must be 5 to 1440 minutes")
        return v
    if key == "match_strength":
        v = str(value or "").strip().lower()
        if v not in ("fill", "strict"):
            raise ValueError("strength must be fill or strict")
        return v
    if key == "match_snap_detailed":
        return bool(value)
    if key == "match_min_km":
        v = float(value)
        if not 0 <= v <= 50:
            raise ValueError("the shortest journey must be 0 to 50 km")
        return round(v, 2)
    if key == "match_modes":
        if not isinstance(value, (list, tuple)):
            raise ValueError("modes must be a list")
        modes = [m for m in MODES if m in set(str(x) for x in value)]
        if not modes:
            raise ValueError("pick at least one mode")
        return modes
    if key == "match_train":
        return bool(value)
    raise ValueError("unknown matching setting")


def match_settings(conn) -> dict:
    """The stored matching defaults, with the engine's own value for anything unset or unreadable."""
    stored = edits.settings(conn)
    out = {k: (list(v) if isinstance(v, list) else v) for k, v in MATCH_DEFAULTS.items()}
    for k, default in MATCH_DEFAULTS.items():
        if k not in stored:
            continue
        try:
            out[k] = _clean_match_value(k, stored[k])
        except (TypeError, ValueError):
            out[k] = default          # a hand-edited row cannot break the matcher
    return out


def set_match_settings(conn, patch: dict) -> dict:
    """Save a {setting: value} patch; returns the whole settings map. Raises ValueError for a bad value."""
    if not patch:
        raise ValueError("no setting given")
    cleaned = {}
    for k, v in patch.items():
        if k not in MATCH_DEFAULTS:
            raise ValueError("unknown matching setting")
        cleaned[k] = _clean_match_value(k, v)
    edits.set_settings(conn, cleaned)
    event("settings", what="matching", keys=",".join(sorted(cleaned)))
    return match_settings(conn)


# ------------------------------------------------------------------ engine defaults, applied to every L3 run
_installed = False
_install_lock = threading.Lock()
_gap_lock = threading.Lock()          # match.journeys reads match.SPLIT_GAP; swap it only while it is called
_context = threading.local()


def _settings_for_run():
    return getattr(_context, "settings", None) or {}


class _EngineDefaults:
    """The engine, with the stored defaults filled in only where a journey has no value of its own.
    `_min_km` is ours (match.run strips keys starting with _): short journeys are kept as recorded."""

    def __init__(self, inner, settings: dict):
        self._inner = inner
        self._settings = settings
        self.ENGINE_VERSION = getattr(inner, "ENGINE_VERSION", "unknown")

    def match_trip(self, points, overrides=None, options=None):
        opts = dict(options or {})
        s = self._settings
        try:
            short = float(s.get("match_min_km") or 0)
        except (TypeError, ValueError):
            short = 0.0
        if short > 0 and len(points) >= 2:
            km = sum(layers.dist((a["lat"], a["lon"]), (b["lat"], b["lon"]))
                     for a, b in zip(points, points[1:])) / 1000.0
            if km < short:
                opts["match_modes"] = []          # the engine keeps the whole journey as recorded
        return self._inner.match_trip(points, overrides, opts or None)

    def __getattr__(self, name):
        return getattr(self._inner, name)


def install() -> None:
    """Make the stored matching defaults apply to match.run wherever it is called (background pass and jobs).
    Called once, when webapi is imported. Idempotent."""
    global _installed
    with _install_lock:
        if _installed:
            return
        _orig_run = match.run
        _orig_oao = match.overrides_and_options
        _orig_journeys = match.journeys
        base_gap_min = int(match.SPLIT_GAP.total_seconds() // 60)

        def run(conn, mode="dirty", limit=None, dry=False, now=None, api=None, verbose=False, start=None):
            settings = match_settings(conn)
            previous = getattr(_context, "settings", None)
            _context.settings = settings
            try:
                inner = api if api is not None else match.engine()
                return _orig_run(conn, mode, limit=limit, dry=dry, now=now, api=_EngineDefaults(inner, settings),
                                 verbose=verbose, start=start)
            finally:
                _context.settings = previous

        def overrides_and_options(t0, t1, acts, eds):
            ov, opts, why = _orig_oao(t0, t1, acts, eds)
            s = _settings_for_run()
            if s:
                if s.get("match_strength") != "fill" and "strength" not in opts:
                    opts["strength"] = s["match_strength"]
                if s.get("match_snap_detailed") and "snap_recorded" not in opts:
                    opts["snap_recorded"] = True
                modes = [m for m in s.get("match_modes") or list(MODES)
                         if s.get("match_train", True) or m != "train"]
                if "match_modes" not in opts and modes != list(MODES):
                    opts["match_modes"] = modes
                if float(s.get("match_min_km") or 0) > 0:
                    opts["_min_km"] = float(s["match_min_km"])       # in the hash, so a change re-matches
            return ov, opts, why

        def journeys(segs, splits=()):
            s = _settings_for_run()
            gap = int(s.get("match_gap_min") or base_gap_min)
            if gap == base_gap_min:
                return _orig_journeys(segs, splits)
            with _gap_lock:
                old = match.SPLIT_GAP
                match.SPLIT_GAP = timedelta(minutes=gap)
                try:
                    return _orig_journeys(segs, splits)
                finally:
                    match.SPLIT_GAP = old

        match.run = run
        match.overrides_and_options = overrides_and_options
        match.journeys = journeys
        _installed = True


# ------------------------------------------------------------------ what the Matching section shows
def _engine_info() -> dict:
    try:
        eng = match.engine()
        return {"version": getattr(eng, "ENGINE_VERSION", None), "matching_on": bool(config.VALHALLA_URL),
                "error": None}
    except Exception as e:                     # the engine is optional: matching keeps working as recorded
        return {"version": None, "matching_on": bool(config.VALHALLA_URL),
                "error": "%s: %s" % (type(e).__name__, str(e)[:200])}


def _journey_total(conn) -> int:
    splits = [e[0] for e in match.live_edits(conn) if e[2] == "split"]
    return len(match.journeys(match.live_segments(conn), splits))


def _match_counts(conn) -> dict:
    by_status = {s: n for s, n in conn.execute(
        "SELECT status, count(*) FROM layer_match WHERE superseded_at IS NULL GROUP BY status")}
    look = 0
    for status, quality in conn.execute("SELECT status, quality FROM layer_match WHERE superseded_at IS NULL"):
        if status == "failed" or matcher.needs_review(quality or {}):
            look += 1
    last = conn.execute("SELECT max(built_at) FROM layer_match WHERE superseded_at IS NULL").fetchone()[0]
    return {"journeys": _journey_total(conn), "matched": int(by_status.get("ok", 0) + by_status.get("raw", 0)),
            "needs_look": look, "failed": int(by_status.get("failed", 0)),
            "last_built": last}


def _stored_state(conn) -> dict:
    st = match.state(conn) or {}
    return {"engine": st.get("engine"), "ver": st.get("ver"), "fix_id": st.get("fix_id"), "edit_id": st.get("edit_id")}


def matching_state(conn) -> dict:
    """Everything Settings > Matching renders: engine, stored defaults, what is in the database, what the
    background pass last did."""
    return {"engine": _engine_info(), "settings": match_settings(conn), "counts": _match_counts(conn),
            "stored": _stored_state(conn), "background": background_state(), "help": MATCH_HELP,
            "defaults": {k: (list(v) if isinstance(v, list) else v) for k, v in MATCH_DEFAULTS.items()}}


# ------------------------------------------------------------------ the background pass, as app.py keeps it
def _background_enabled() -> bool:
    return os.environ.get("TRACE_BACKGROUND", "on").strip().lower() not in ("off", "0", "false", "no")


def background_state() -> dict:
    from . import app as appmod            # imported here: app.py is still starting when this module loads
    bg = getattr(appmod, "_bg", None) or {}
    enabled = _background_enabled()
    last_run = bg.get("last_run")
    if not isinstance(last_run, datetime):
        last_run = None
    nxt = last_run + timedelta(minutes=config.BACKGROUND_MIN) if last_run and enabled else None
    return {"enabled": enabled, "interval_min": config.BACKGROUND_MIN,
            "last_run": last_run, "last_ok": bg.get("last_ok"), "last_error": bg.get("last_error"),
            "last": bg.get("last"), "next_run": nxt}


# ------------------------------------------------------------------ job registry
ACTIONS = {
    "process": {"label": "Run a pass now",
                "what": "One pass over new fixes: stays and trips, place names, matched journeys and the map lines."},
    "layers": {"label": "Rebuild stays and trips",
               "what": "Recompute L2 from every raw fix, match the journeys that changed, then redraw the map lines."},
    "rematch": {"label": "Match everything again",
                "what": "Check every journey against the engine and the matching defaults, then redraw the map lines."},
    "tiles": {"label": "Rebuild map lines",
              "what": "Add the map lines of every matched journey and flight that has none yet."},
}
MAX_KEPT = 20
_jobs: dict[str, dict] = {}
_jobs_lock = threading.Lock()


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _summary(res) -> dict | None:
    """A job result cut down to what the page can say in a sentence (the raw result stays behind the job endpoint)."""
    if not isinstance(res, dict):
        return None
    keep = {}
    for k in ("journeys", "checked", "matched", "same", "failed", "open", "locked", "superseded", "limited", "secs",
              "new", "kept", "segments", "lines_added", "fixes", "track", "anchor"):
        if k in res:
            keep[k] = res[k]
    for k in ("layers", "names", "kinds", "match"):
        v = res.get(k)
        if isinstance(v, dict):
            keep[k] = {kk: vv for kk, vv in v.items() if kk in
                       ("added", "kept", "superseded", "segments", "named", "unified", "home_found", "looked_up",
                        "found", "left", "matched", "same", "failed", "checked", "journeys", "open", "limited")}
        elif v is not None:
            keep[k] = v
    return keep or None


def _run_action(conn, action: str) -> dict:
    if action == "process":
        from . import app as appmod
        res = appmod.process(conn)
        from . import cache
        cache.refresh_stale()
        return res
    if action == "layers":
        res = layers.rebuild(conn)
        res["match"] = match.run(conn, "dirty")
        res["lines_added"] = tiles.sync(conn)
        from . import cache
        cache.refresh_stale()
        return res
    if action == "rematch":
        res = match.run(conn, "all")
        res["lines_added"] = tiles.sync(conn)
        from . import cache
        cache.refresh_stale()
        return res
    if action == "tiles":
        return {"lines_added": tiles.sync(conn)}
    raise KeyError(action)


def _work(job_id: str, action: str) -> None:
    job = _jobs[job_id]
    try:
        with db.pool().connection() as conn:
            if action == "rematch":
                job["total"] = _journey_total(conn)
            res = _run_action(conn, action)
        job["result"] = res
        job["summary"] = _summary(res)
        job["state"] = "ok"
        event("job", action=action, ok=True, **{k: v for k, v in (job["summary"] or {}).items()
                                                if k in ("matched", "failed", "lines_added", "new", "segments")})
    except Exception as e:                        # say what happened; the thread must not die silently
        job["state"] = "failed"
        job["error"] = "%s: %s" % (type(e).__name__, str(e)[:300])
        event("job", action=action, ok=False, error=job["error"])
    finally:
        job["finished_at"] = _now()
        job["secs"] = round((job["finished_at"] - job["started_at"]).total_seconds(), 1)
        with _jobs_lock:
            _trim()


def _trim() -> None:
    done = [j for j in _jobs.values() if j["state"] != "running"]
    if len(done) <= MAX_KEPT:
        return
    for job in sorted(done, key=lambda j: j["started_at"])[:len(done) - MAX_KEPT]:
        _jobs.pop(job["id"], None)


def _public(job: dict, done: int | None = None) -> dict:
    out = {k: job.get(k) for k in ("id", "action", "label", "state", "started_at", "finished_at", "secs", "total",
                                   "summary", "error")}
    if done is not None:
        out["done"] = done
    return out


def _rematch_done(conn, job: dict) -> int | None:
    """How many journeys this rematch has written so far (the rest were already up to date)."""
    if job.get("action") != "rematch" or job.get("state") != "running":
        return None
    return int(conn.execute("SELECT count(*) FROM layer_match WHERE built_at >= %s", (job["started_at"],)).fetchone()[0])


def start(action: str) -> dict:
    """Start an action in a thread (or return the one already running). Raises KeyError for an unknown action."""
    if action not in ACTIONS:
        raise KeyError(action)
    with _jobs_lock:
        for job in _jobs.values():
            if job["action"] == action and job["state"] == "running":
                return _public(job)
        job = {"id": secrets.token_hex(6), "action": action, "label": ACTIONS[action]["label"],
               "state": "running", "started_at": _now(), "finished_at": None, "secs": None, "total": None,
               "summary": None, "result": None, "error": None}
        _jobs[job["id"]] = job
    threading.Thread(target=_work, args=(job["id"], action), daemon=True, name="trace-job-" + action).start()
    return _public(job)


def get(job_id: str, conn=None) -> dict | None:
    job = _jobs.get(job_id)
    if job is None:
        return None
    done = _rematch_done(conn, job) if conn is not None else None
    return _public(job, done)


def state(conn=None) -> dict:
    """The registry as the Jobs section reads it: the background pass, running jobs, and the last few finished."""
    with _jobs_lock:
        jobs = list(_jobs.values())
    running = [_public(j, _rematch_done(conn, j) if conn is not None else None)
               for j in jobs if j["state"] == "running"]
    recent = [_public(j, None) for j in jobs if j["state"] != "running"]
    recent.sort(key=lambda j: j["started_at"], reverse=True)
    return {"background": background_state(), "running": running, "recent": recent[:MAX_KEPT],
            "actions": [{"action": a, "label": v["label"], "what": v["what"]} for a, v in ACTIONS.items()]}


# ------------------------------------------------------------------ Data and About
def data_summary(conn) -> dict:
    """What is in this install, for Settings > Data. Counts are read live; nothing is estimated."""
    size = conn.execute("SELECT pg_database_size(current_database())").fetchone()[0]
    fixes, first, last = conn.execute("SELECT count(*), min(ts), max(ts) FROM fix").fetchone()
    devices = conn.execute("SELECT count(*) FROM device").fetchone()[0]
    kinds = dict(conn.execute("SELECT kind, count(*) FROM layer_seg WHERE superseded_at IS NULL GROUP BY kind").fetchall())
    matches = dict(conn.execute("SELECT status, count(*) FROM layer_match WHERE superseded_at IS NULL GROUP BY status").fetchall())
    notes = conn.execute("SELECT count(*) FROM (SELECT DISTINCT ON (note_id) deleted FROM note_rev "
                         "ORDER BY note_id, id DESC) n WHERE NOT deleted").fetchone()[0]
    imports = conn.execute("SELECT count(*), coalesce(sum(bytes), 0), coalesce(sum(new), 0), coalesce(sum(fixes), 0) "
                           "FROM upload").fetchone()
    last_import = conn.execute("SELECT id, filename, new, created_at FROM upload ORDER BY id DESC LIMIT 1").fetchone()
    pending = conn.execute("SELECT count(*) FROM dirty WHERE done_at IS NULL").fetchone()[0]
    return {
        "database": {"bytes": int(size)},
        "fixes": {"count": int(fixes), "first": first, "last": last},
        "devices": int(devices),
        "layers": {"l1_ver": layers.L1_VER, "l2_ver": layers.L2_VER, "l3_ver": match.L3_VER,
                   "engine": _engine_info()["version"], "stays": int(kinds.get("stay", 0)),
                   "trips": int(kinds.get("trip", 0)), "gaps": int(kinds.get("gap", 0)),
                   "matched": int(matches.get("ok", 0) + matches.get("raw", 0)),
                   "failed": int(matches.get("failed", 0)), "pending_dirty": int(pending)},
        "notes": int(notes),
        "imports": {"count": int(imports[0]), "bytes": int(imports[1]), "new_fixes": int(imports[2]),
                    "fixes": int(imports[3]),
                    "last": ({"id": int(last_import[0]), "filename": last_import[1], "new": int(last_import[2] or 0),
                              "created_at": last_import[3]} if last_import else None)},
        "jobs": state(conn),
    }


def password_min() -> int | None:
    """The smallest password the accounts module accepts, asked of its own validator (no test account made).
    None when the module cannot be inspected: the page then shows the server's refusal message instead."""
    try:
        from . import accounts
        check = getattr(accounts, "check_password", None)
        if check is None:
            return None
        for n in range(1, 65):
            try:
                check("x" * n)
            except Exception:
                continue
            return n
    except Exception:
        return None
    return None


def about() -> dict:
    """Version facts the About section can stand behind. The Trace version is only known when the
    deployment sets TRACE_VERSION; otherwise it says so rather than inventing one."""
    version = os.environ.get("TRACE_VERSION", "").strip() or None
    engine = _engine_info()
    return {
        "version": version,
        "version_source": "TRACE_VERSION" if version else None,
        "engine": engine,
        "layers": {"l1_ver": layers.L1_VER, "l2_ver": layers.L2_VER, "l3_ver": match.L3_VER},
        "tz": config.TZ_NAME,
        "python": "%d.%d" % (sys.version_info[0], sys.version_info[1]),
        "password_min": password_min(),
    }
