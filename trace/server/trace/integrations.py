"""The services outside Trace that it uses, and whether they answer: Valhalla (routing and map matching),
Photon (place names) and the PMTiles basemap. Settings > Integrations shows this.

Nothing here can change a setting: the addresses come from the environment (config.py: TRACE_VALHALLA_URL,
TRACE_PHOTON_URL, TRACE_PMTILES_URL / TRACE_PMTILES_FILE), are read once at import, and a page can only look.
That is why the page says where each value comes from instead of drawing an editable box that would do nothing.

A check is a small request with a short timeout, run only when asked for (/api/integrations/check), and the last
answer is kept for a minute so opening the page does not hammer a service.
"""
from __future__ import annotations

import os
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

from . import config
from .config import TZ_NAME

TIMEOUT = 3.0                     # seconds, per service
KEEP = 60.0                       # the last answer counts as current for this long
_lock = threading.Lock()
_last: dict | None = None
_last_at = 0.0


def _get(url: str, timeout: float = TIMEOUT) -> tuple[int, dict, bytes, int]:
    """One GET -> (status, headers, first bytes, ms). Only http/https; raises URLError etc. on failure."""
    t0 = time.perf_counter()
    req = urllib.request.Request(url, headers={"User-Agent": "Trace integrations check", "Accept": "application/json, */*"},
                                 method="GET")
    with urllib.request.urlopen(req, timeout=timeout) as r:
        body = r.read(4096)
        return r.status, dict(r.headers), body, round((time.perf_counter() - t0) * 1000)


def _error(e: Exception) -> str:
    if isinstance(e, urllib.error.HTTPError):
        return "answered HTTP %d" % e.code
    if isinstance(e, urllib.error.URLError):
        reason = getattr(e, "reason", None) or e
        return str(reason)[:200]
    if isinstance(e, TimeoutError):
        return "no answer within %d s" % int(TIMEOUT)
    return "%s: %s" % (type(e).__name__, str(e)[:160])


def valhalla(url: str) -> dict:
    """Valhalla's /status: it exists, how long it took, and the version it reported."""
    out = {"url": url, "reachable": False, "ms": None, "version": None, "error": None}
    if not url:
        return out
    try:
        status, _headers, body, ms = _get(url.rstrip("/") + "/status")
        out["ms"] = ms
        if status != 200:
            out["error"] = "answered HTTP %d" % status
            return out
        import json
        try:
            doc = json.loads(body.decode("utf-8", "replace"))
        except ValueError:
            out["error"] = "answered, but not with JSON"
            return out
        out["reachable"] = True
        out["version"] = (doc.get("version") if isinstance(doc, dict) else None)
    except Exception as e:
        out["error"] = _error(e)
    return out


def photon(url: str) -> dict:
    """Photon's search API: a one-result query answering JSON with a features list."""
    out = {"url": url, "reachable": False, "ms": None, "error": None}
    if not url:
        return out
    try:
        q = urllib.parse.urlencode({"q": "London", "limit": 1})
        status, _headers, body, ms = _get(url.rstrip("/") + "/api?" + q)
        out["ms"] = ms
        if status != 200:
            out["error"] = "answered HTTP %d" % status
            return out
        import json
        try:
            doc = json.loads(body.decode("utf-8", "replace"))
        except ValueError:
            out["error"] = "answered, but not with JSON"
            return out
        if not isinstance(doc, dict) or "features" not in doc:
            out["error"] = "answered, but not like Photon"
            return out
        out["reachable"] = True
    except Exception as e:
        out["error"] = _error(e)
    return out


def basemap(check: bool = True) -> dict:
    """Where the basemap comes from and its size. A local file is measured; a URL is asked for its headers."""
    out = {"mode": "none", "url": None, "file": None, "served_at": None, "bytes": None, "reachable": None,
           "ms": None, "modified": None, "error": None}
    if config.PMTILES_FILE:
        out["file"] = config.PMTILES_FILE
        out["mode"] = "file"
        try:
            st = os.stat(config.PMTILES_FILE)
            out["bytes"] = st.st_size
            out["modified"] = int(st.st_mtime)
            out["served_at"] = "/basemap.pmtiles"
            out["reachable"] = True
        except OSError as e:
            out["reachable"] = False
            out["error"] = "cannot read %s (%s)" % (config.PMTILES_FILE, e.strerror or "no such file")
        return out
    if config.PMTILES_URL:
        out["url"] = config.PMTILES_URL
        out["mode"] = "url"
        if not check:
            return out
        try:
            t0 = time.perf_counter()
            req = urllib.request.Request(config.PMTILES_URL, method="HEAD",
                                         headers={"User-Agent": "Trace integrations check"})
            with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
                length = r.headers.get("content-length")
                out["ms"] = round((time.perf_counter() - t0) * 1000)
                out["reachable"] = r.status == 200
                out["bytes"] = int(length) if length and length.isdigit() else None
                if not out["reachable"]:
                    out["error"] = "answered HTTP %d" % r.status
        except Exception as e:
            out["reachable"] = False
            out["error"] = _error(e)
    return out


def _checks() -> dict:
    from concurrent.futures import ThreadPoolExecutor
    with ThreadPoolExecutor(max_workers=3, thread_name_prefix="trace-check") as pool:
        fv = pool.submit(valhalla, config.VALHALLA_URL) if config.VALHALLA_URL else None
        fp = pool.submit(photon, config.PHOTON_URL) if config.PHOTON_URL else None
        fb = pool.submit(basemap)
        out = {"valhalla": fv.result() if fv else valhalla(""),
               "photon": fp.result() if fp else photon(""),
               "basemap": fb.result()}
    out["checked_at"] = time.time()
    return out


def state() -> dict:
    """What the Integrations section shows before (or without) a check: the configured addresses and the
    last check, if it is still current. Values are marked read-only, with the environment variable they came from."""
    with _lock:
        last, at = _last, _last_at
    current = last if last and (time.time() - at) < KEEP else None
    bm = basemap(check=False)
    return {
        "tz": TZ_NAME,
        "public_url": config.PUBLIC_URL or None,
        "valhalla": {"url": config.VALHALLA_URL or None, "source": "TRACE_VALHALLA_URL"},
        "photon": {"url": config.PHOTON_URL or None, "source": "TRACE_PHOTON_URL"},
        "basemap": {**bm, "source": "TRACE_PMTILES_FILE" if config.PMTILES_FILE else ("TRACE_PMTILES_URL" if config.PMTILES_URL else None)},
        "checked": current,
        "checked_at": current["checked_at"] if current else None,
    }


def check(force: bool = True) -> dict:
    """Ask every configured service now (unless a check from the last minute is being reused)."""
    global _last, _last_at
    with _lock:
        if not force and _last and (time.time() - _last_at) < KEEP:
            return _last
        out = _checks()
        _last, _last_at = out, out["checked_at"]
    return out
