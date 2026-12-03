"""Settings from the environment (see .env.example). Read once at import."""
from __future__ import annotations

import os
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError


def _tz_name() -> str:
    name = (os.environ.get("TRACE_TZ") or os.environ.get("TZ") or "UTC").strip()
    try:
        ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError):
        name = "UTC"
    return name


TZ_NAME = _tz_name()                 # days, nights and "today" are counted in this zone
TZ = ZoneInfo(TZ_NAME)

VALHALLA_URL = os.environ.get("TRACE_VALHALLA_URL", "").strip().rstrip("/")   # empty = matching off (lines as recorded)
PHOTON_URL = os.environ.get("TRACE_PHOTON_URL", "").strip().rstrip("/")       # empty = stays named after the nearest town
PMTILES_URL = os.environ.get("TRACE_PMTILES_URL", "").strip()                 # basemap; empty = no basemap, a hint instead
PMTILES_FILE = os.environ.get("TRACE_PMTILES_FILE", "").strip()               # or a local .pmtiles served at /basemap.pmtiles
PUBLIC_URL = os.environ.get("TRACE_PUBLIC_URL", "").strip().rstrip("/")       # how phones reach the server (shown in Settings)
BACKGROUND_MIN = max(1, int(os.environ.get("TRACE_BACKGROUND_MINUTES", "5")))  # how often new fixes are processed
