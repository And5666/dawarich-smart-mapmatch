"""The background job's wake-up and the 'match every journey again' state.

The app runs one background loop (app.py). This module is the shared little board it reads: a wake event so an
edit or an import is acted on at once instead of at the next interval, and the state of a full re-match so the
Match page can show progress. One process, one worker: in-memory is enough and avoids a table for a status line.
"""
from __future__ import annotations

import threading
from datetime import datetime, timezone

_lock = threading.Lock()
_wake = threading.Event()
_rematch: dict | None = None
_bg_seen: dict | None = None


def wake() -> None:
    """Ask the background loop to run now (an edit was saved, a job requested)."""
    _wake.set()


def wait(timeout: float) -> bool:
    return _wake.wait(timeout)


def clear() -> None:
    _wake.clear()


def awake() -> bool:
    return _wake.is_set()


def start_rematch(scope: str, span: tuple | None = None) -> dict:
    """Mark a re-match as running. only one at a time: the caller checks status() first.
    scope 'all' re-matches every journey; 'journey' only those overlapping span (t0, t1)."""
    global _rematch
    with _lock:
        if _rematch and _rematch.get("running"):
            return {"error": "a re-match is already running"}
        _rematch = {"scope": scope, "span": span, "running": True, "started": datetime.now(timezone.utc),
                    "done": 0, "total": 0, "result": None, "error": None}
        state = dict(_rematch)
    wake()
    return {"started": True, **state}


def progress(res: dict) -> None:
    global _rematch
    with _lock:
        if not _rematch or not _rematch.get("running"):
            return
        _rematch["done"] = int(res.get("checked") or 0)
        _rematch["total"] = int(res.get("journeys") or 0)


def finish(result: dict | None, error: str | None = None) -> None:
    global _rematch
    with _lock:
        if not _rematch or not _rematch.get("running"):
            return
        _rematch.update({"running": False, "finished": datetime.now(timezone.utc),
                         "result": result, "error": error,
                         "done": int((result or {}).get("checked") or _rematch["done"])})


def status() -> dict:
    with _lock:
        return dict(_rematch) if _rematch else {"running": False}


def take_background() -> dict | None:
    """Called by the loop: the result snapshot most recently reported by a normal pass (for /api/config)."""
    global _bg_seen
    with _lock:
        return dict(_bg_seen) if _bg_seen else None


def seen(res: dict) -> None:
    global _bg_seen
    with _lock:
        _bg_seen = res
