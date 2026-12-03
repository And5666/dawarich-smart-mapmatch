"""Pure parsing: Overland batches and OwnTracks messages -> fix dicts. No I/O (tests: tests/test_parse.py)."""
from __future__ import annotations

import re
from datetime import datetime, timezone
from typing import Any



def _f(v: Any) -> float | None:
    if v is None or v == "":
        return None
    try:
        x = float(v)
    except (TypeError, ValueError):
        return None
    return x if x == x else None        # drop NaN


def _ts(v: Any) -> datetime | None:
    """ISO string or epoch seconds -> aware UTC datetime."""
    if v is None:
        return None
    if isinstance(v, (int, float)) or (isinstance(v, str) and re.fullmatch(r"\d{9,11}(\.\d+)?", v)):
        return datetime.fromtimestamp(float(v), tz=timezone.utc)
    if isinstance(v, str):
        s = v.strip().replace("Z", "+00:00")
        try:
            d = datetime.fromisoformat(s)
        except ValueError:
            return None
        return d if d.tzinfo else d.replace(tzinfo=timezone.utc)
    return None


def _battery(v: Any) -> float | None:
    b = _f(v)
    if b is None or b < 0:
        return None
    return b / 100.0 if b > 1.0 else b


class BadBatch(ValueError):
    pass


def overland(body: dict) -> list[dict]:
    """Overland batch -> fixes. Each feature keeps its full JSON in extra. Bad features are skipped,
    a batch that is not Overland at all raises BadBatch."""
    locs = body.get("locations") if isinstance(body, dict) else None
    if not isinstance(locs, list):
        raise BadBatch("no locations list")
    out = []
    for feat in locs:
        if not isinstance(feat, dict):
            continue
        geom = feat.get("geometry") or {}
        props = feat.get("properties") or {}
        coords = geom.get("coordinates") if isinstance(geom, dict) else None
        if not (isinstance(coords, list) and len(coords) >= 2):
            continue
        lon, lat = _f(coords[0]), _f(coords[1])
        ts = _ts(props.get("timestamp"))
        if lon is None or lat is None or ts is None or not (-90 <= lat <= 90 and -180 <= lon <= 180):
            continue
        dev = str(props.get("device_id") or "unknown").strip() or "unknown"
        speed = _f(props.get("speed"))
        out.append({
            "device_slug": None, "device_kind": "phone", "stream": dev,          # slug: from the upload key
            "ts": ts, "lat": lat, "lon": lon,
            "acc": _f(props.get("horizontal_accuracy")), "alt": _f(props.get("altitude")),
            "vacc": _f(props.get("vertical_accuracy")),
            "speed": speed if speed is None or speed >= 0 else None,
            "course": _f(props.get("course")),
            "battery": _battery(props.get("battery_level")),
            "battery_state": props.get("battery_state"),
            "source": "overland", "origin_ref": None, "extra": {"overland": feat},
        })
    return out


def owntracks(body) -> list[dict]:
    """OwnTracks HTTP message(s) -> fixes. Only `_type: location` counts; other messages (waypoints, transitions,
    status) are accepted and ignored, as OwnTracks expects. `vel` is km/h in OwnTracks; stored as m/s."""
    msgs = body if isinstance(body, list) else [body]
    if not all(isinstance(m, dict) for m in msgs):
        raise BadBatch("not an OwnTracks message")
    out = []
    for m in msgs:
        if m.get("_type") != "location":
            continue
        lat, lon, ts = _f(m.get("lat")), _f(m.get("lon")), _ts(m.get("tst"))
        if lat is None or lon is None or ts is None or not (-90 <= lat <= 90 and -180 <= lon <= 180):
            continue
        vel = _f(m.get("vel"))
        bs = {0: "unknown", 1: "unplugged", 2: "charging", 3: "full"}.get(m.get("bs"))
        out.append({
            "device_slug": None, "device_kind": "phone", "stream": str(m.get("tid") or "owntracks")[:40],
            "ts": ts, "lat": lat, "lon": lon,
            "acc": _f(m.get("acc")), "alt": _f(m.get("alt")), "vacc": _f(m.get("vac")),
            "speed": vel / 3.6 if vel is not None and vel >= 0 else None,
            "course": _f(m.get("cog")),
            "battery": _battery(m.get("batt")), "battery_state": bs,
            "source": "owntracks", "origin_ref": None, "extra": {"owntracks": m},
        })
    return out
