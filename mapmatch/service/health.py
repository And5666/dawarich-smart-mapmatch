"""Liveness and capability answers for the Dawarich client.

`MapMatching::Atlas::Client#health` reads `data.status` and
`data.capabilities.routing`, both strings, and treats anything else as a
malformed response. So the routing state is always reported as a word, and a
map server that is down still answers 200: the admin page wants to show
"configured but unreachable", not a connection error.
"""
from __future__ import annotations

from typing import Any

from mapmatch.engine.api import ENGINE_VERSION
from mapmatch.engine import valhalla

# What this service can do that Atlas cannot say about itself. `engine_options`
# means the `engine` request key is read rather than ignored; `rail` means train
# segments are matched on the railway network; `trip_level` means a whole track
# can be sent in one request instead of one transportation segment at a time.
CAPABILITIES = ["engine_options", "rail", "trip_level"]

PROBE_TIMEOUT_S = 2.0


def health() -> dict[str, Any]:
    status = valhalla.status(timeout=PROBE_TIMEOUT_S)
    up = isinstance(status, dict) and "error" not in status
    data: dict[str, Any] = {
        "status": "ok" if up else "degraded",
        "capabilities": {"routing": "up" if up else "down"},
        "engine": ENGINE_VERSION,
    }
    if up:
        version = status.get("version")
        if isinstance(version, str):
            data["capabilities"]["valhalla"] = version
    return data


def version() -> dict[str, Any]:
    return {
        "version": ENGINE_VERSION,
        "capabilities": list(CAPABILITIES),
        "atlas_compatible": True,
    }
