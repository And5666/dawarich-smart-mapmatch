"""Activity log: one JSON line per event (imports, edits, pairing, background runs) on the `trace.events` logger.

Set TRACE_EVENTS to a file path to also append the lines there (handy for your own monitoring)."""
from __future__ import annotations

import json
import logging
import os
import threading
from datetime import datetime, timezone

PATH = os.environ.get("TRACE_EVENTS", "")
_lock = threading.Lock()
log = logging.getLogger("trace.events")


def event(kind: str, **kw) -> None:
    line = json.dumps({"t": datetime.now(timezone.utc).isoformat(timespec="seconds"), "kind": kind, **kw},
                      default=str)
    log.info(line)
    if not PATH:
        return
    with _lock:
        try:
            with open(PATH, "a") as fh:
                fh.write(line + "\n")
        except OSError:
            pass
