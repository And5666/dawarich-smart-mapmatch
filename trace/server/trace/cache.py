"""Results that take seconds to work out (Insights per year, all-time heat, all-time countries) kept per data version
(the Insights page took seconds to load).

The version is the newest id / supersede time of every table those results read (each an index lookup, ~1 ms).
Same version: the kept result. Changed version with a kept result: the kept one is returned at once and a fresh one is
worked out in the background (while the phone is tracking, the current year changes every few minutes; a result at most
one load old is the trade for never waiting). Nothing kept yet: worked out now. warm() fills everything after start and
the background loop refreshes whatever went stale, so the first load after a quiet night is fast too."""
from __future__ import annotations

import logging
import os
import threading
from datetime import datetime

from . import db

log = logging.getLogger("trace.cache")
# first 7: data that arrives by itself (fixes, rebuilt layers, auto names, map kinds); last 4: the user's own edits, which must show at once
VERSION_SQL = ("SELECT (SELECT max(id) FROM fix), (SELECT max(id) FROM layer_seg), (SELECT max(superseded_at) FROM layer_seg), "
               "(SELECT max(id) FROM layer_match), (SELECT max(superseded_at) FROM layer_match), (SELECT max(id) FROM seg_name), (SELECT max(id) FROM place_kind), "
               "(SELECT max(id) FROM point_flag), (SELECT max(id) FROM place_rev), (SELECT max(id) FROM visit_rev), (SELECT max(id) FROM trip_rev)")
EDITS = 7
STALE_OK = os.environ.get("TRACE_CACHE_STALE", "1") != "0"
_lock = threading.Lock()
_store: dict = {}       # key -> (version, value)
_fns: dict = {}         # key -> fn(conn)
_busy: set = set()


def version(conn) -> tuple:
    return tuple(conn.execute(VERSION_SQL).fetchone())


def _compute(key, fn) -> None:
    try:
        with db.pool().connection() as conn:
            v = version(conn)
            val = fn(conn)
        with _lock:
            _store[key] = (v, val)
    except Exception:
        log.exception("cache refresh failed for %s", key)
    finally:
        with _lock:
            _busy.discard(key)


def get(conn, key, fn):
    v = version(conn)
    with _lock:
        hit = _store.get(key)
        _fns[key] = fn
        if hit and hit[0] == v:
            return hit[1]
        if hit and hit[0][EDITS:] == v[EDITS:] and STALE_OK:      # only new data since: kept result now, fresh one in the background
            if key not in _busy:
                _busy.add(key)
                threading.Thread(target=_compute, args=(key, fn), daemon=True, name="trace-cache").start()
            return hit[1]
    val = fn(conn)
    with _lock:
        _store[key] = (v, val)
    return val


def refresh_stale() -> int:
    """Work out again every kept result whose data changed (background loop). -> how many."""
    with db.pool().connection() as conn:
        v = version(conn)
    with _lock:
        todo = [(k, _fns[k]) for k, (kv, _) in _store.items() if kv != v and k in _fns and k not in _busy]
        _busy.update(k for k, _ in todo)
    for k, fn in todo:
        _compute(k, fn)
    return len(todo)


def clear() -> None:
    with _lock:
        _store.clear(); _fns.clear(); _busy.clear()
