"""The Atlas wire format: what a Dawarich client sends and what it will accept.

The Rails client is `MapMatching::Atlas::Client` in the Dawarich fork. It reads
`data.status` and `data.capabilities.routing` from `/api/v1/health`, `data.version`
from `/api/v1/version`, and needs `data.geometry` (a GeoJSON LineString or
MultiLineString), `data.stats` (a Hash) and a top-level `meta` Hash from
`/api/v1/map-match`. Anything else in the envelope is ours to add.

Nothing here touches the engine or the network: this module is validation and
shape only.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

# The Atlas modes, plus the engine's own names and `rail`, which Atlas has no
# mode for. Atlas's `format` and `shape_match` are accepted for compatibility.
MODE_TO_ENGINE = {
    "auto": "drive",
    "bicycle": "cycle",
    "pedestrian": "walk",
    "rail": "train",
    "walk": "walk",
    "cycle": "cycle",
    "drive": "drive",
    "train": "train",
}
ENGINE_MODES = ("walk", "cycle", "drive", "train")
SHAPE_MATCHES = ("map_snap", "walk_or_snap", "edge_walk")
FORMATS = ("geojson", "polyline6")
STRENGTHS = ("fill", "strict")
ENGINE_OPTION_KEYS = ("strength", "snap_recorded", "match_modes", "keep_gaps", "force_route")

MIN_POINTS = 2          # two fixes are the least a line can be drawn through
MAX_BODY_BYTES = 8 * 1024 * 1024


class ServiceError(Exception):
    """An error the client is told about, in Atlas's `{"error": {...}}` shape."""

    status = 500
    code = "internal_error"

    def __init__(self, message: str):
        super().__init__(message)
        self.message = message

    def body(self) -> dict[str, Any]:
        return error_body(self.code, self.message)


class InvalidRequest(ServiceError):
    """400: the request is not a valid Atlas map-match request."""

    status = 400
    code = "invalid_request"


class UnknownMode(InvalidRequest):
    status = 400
    code = "unknown_mode"


class TooManyPoints(ServiceError):
    """422: the trace is longer than this service will match in one request."""

    status = 422
    code = "too_many_points"


class PayloadTooLarge(ServiceError):
    status = 413
    code = "payload_too_large"


class UnmatchableTrace(ServiceError):
    """422: the trace was valid but nothing could be drawn for it."""

    status = 422
    code = "unmatchable_trace"


class Busy(ServiceError):
    """429: every worker is matching. The client retries after `Retry-After`."""

    status = 429
    code = "MAP_MATCH_BUSY"


class UpstreamUnavailable(ServiceError):
    """503: the map server (Valhalla) did not answer."""

    status = 503
    code = "upstream_unavailable"


class UpstreamError(ServiceError):
    """502: the map server answered with something unusable."""

    status = 502
    code = "upstream_error"


@dataclass
class MatchRequest:
    """One validated map-matching request, in the engine's terms."""

    points: list[dict[str, Any]]        # lat, lon, timestamp (maybe 0), accuracy (maybe None)
    mode: str                           # as the caller sent it
    engine_mode: str                    # walk | cycle | drive | train
    shape_match: str = "map_snap"
    format: str = "geojson"
    include_directions: bool = False
    options: dict[str, Any] = field(default_factory=dict)

    @property
    def timed(self) -> bool:
        """Whether the caller supplied a time for every point."""
        return all(p.get("timestamp") for p in self.points)


def error_body(code: str, message: str) -> dict[str, Any]:
    return {"error": {"code": code, "message": message}}


def envelope(data: dict[str, Any], meta: dict[str, Any] | None = None) -> dict[str, Any]:
    return {"data": data, "meta": meta or {}}


def _number(value: Any) -> float | None:
    """A JSON number, or a numeric string. Booleans are not numbers here."""
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str):
        try:
            return float(value)
        except ValueError:
            return None
    return None


def _boolean(value: Any, default: bool, name: str) -> bool:
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    if value in ("true", "false"):
        return value == "true"
    raise InvalidRequest(f"{name} must be true or false")


def parse_match_request(body: Any, max_points: int) -> MatchRequest:
    """Validate the body of `POST /api/v1/map-match`.

    Unknown keys are ignored so an Atlas client can talk to us unchanged, and
    so future Atlas fields do not have to be chased here.
    """
    if not isinstance(body, dict):
        raise InvalidRequest("the request body must be a JSON object")

    shape = body.get("shape")
    if not isinstance(shape, list):
        raise InvalidRequest("shape must be an array of {lat, lon} points")
    if len(shape) < MIN_POINTS:
        raise InvalidRequest(f"shape must have at least {MIN_POINTS} points")
    if len(shape) > max_points:
        raise TooManyPoints(f"shape has more than {max_points} points")

    points: list[dict[str, Any]] = []
    for index, raw in enumerate(shape):
        if not isinstance(raw, dict):
            raise InvalidRequest(f"shape[{index}] must be an object with lat and lon")
        lat, lon = _number(raw.get("lat")), _number(raw.get("lon"))
        if lat is None or lon is None:
            raise InvalidRequest(f"shape[{index}] must have a numeric lat and lon")
        if not -90.0 <= lat <= 90.0 or not -180.0 <= lon <= 180.0:
            raise InvalidRequest(f"shape[{index}] is outside the world")
        time = _number(raw.get("time"))
        accuracy = _number(raw.get("accuracy"))
        points.append(
            {
                "lat": lat,
                "lon": lon,
                "timestamp": int(time) if time is not None else 0,
                "accuracy": accuracy,
            }
        )

    mode = str(body.get("mode") or "auto").strip().lower()
    engine_mode = MODE_TO_ENGINE.get(mode)
    if engine_mode is None:
        raise UnknownMode(f"mode must be one of {', '.join(sorted(MODE_TO_ENGINE))}")

    shape_match = str(body.get("shape_match") or "map_snap").strip().lower()
    if shape_match not in SHAPE_MATCHES:
        raise InvalidRequest(f"shape_match must be one of {', '.join(SHAPE_MATCHES)}")

    fmt = str(body.get("format") or "geojson").strip().lower()
    if fmt not in FORMATS:
        raise InvalidRequest(f"format must be one of {', '.join(FORMATS)}")

    include_directions = _boolean(body.get("include_directions"), False, "include_directions")

    return MatchRequest(
        points=points,
        mode=mode,
        engine_mode=engine_mode,
        shape_match=shape_match,
        format=fmt,
        include_directions=include_directions,
        options=parse_engine_options(body.get("engine")),
    )


def parse_engine_options(raw: Any) -> dict[str, Any]:
    """Our extension: the engine's own switches, under a namespaced key.

    Atlas ignores this key and we ignore every key we do not know, so a client
    can send its whole settings object without either service minding.
    """
    if not isinstance(raw, dict):
        return {}

    options: dict[str, Any] = {}

    strength = raw.get("strength")
    if strength is not None:
        if str(strength).lower() not in STRENGTHS:
            raise InvalidRequest(f"engine.strength must be one of {', '.join(STRENGTHS)}")
        options["strength"] = str(strength).lower()

    for key in ("snap_recorded", "force_route"):
        if key in raw:
            options[key] = _boolean(raw.get(key), False, f"engine.{key}")

    if "match_modes" in raw:
        modes = raw.get("match_modes")
        if not isinstance(modes, list) or not all(str(m).lower() in ENGINE_MODES for m in modes):
            raise InvalidRequest(f"engine.match_modes must be a list of {', '.join(ENGINE_MODES)}")
        options["match_modes"] = [str(m).lower() for m in modes]

    if "keep_gaps" in raw:
        options["keep_gaps"] = _ranges(raw.get("keep_gaps"), "engine.keep_gaps")

    return options


def _ranges(raw: Any, name: str) -> list[list[int]]:
    if raw is None:
        return []
    if not isinstance(raw, list):
        raise InvalidRequest(f"{name} must be an array of [from, to] pairs")
    out: list[list[int]] = []
    for pair in raw:
        if not isinstance(pair, (list, tuple)) or len(pair) != 2:
            raise InvalidRequest(f"{name} must be an array of [from, to] pairs")
        start, end = _number(pair[0]), _number(pair[1])
        if start is None or end is None:
            raise InvalidRequest(f"{name} must be an array of [from, to] pairs")
        out.append([int(start), int(end)])
    return out


def encode_polyline6(coordinates: list[list[float]]) -> str:
    """Valhalla's encoded polyline: six decimal places, latitude first."""
    factor = 10 ** 6
    out: list[str] = []
    previous_lat = previous_lon = 0
    for lat, lon in coordinates:
        ilat, ilon = round(lat * factor), round(lon * factor)
        for delta in (ilat - previous_lat, ilon - previous_lon):
            value = ~(delta << 1) if delta < 0 else delta << 1
            while value >= 0x20:
                out.append(chr((0x20 | (value & 0x1F)) + 63))
                value >>= 5
            out.append(chr(value + 63))
        previous_lat, previous_lon = ilat, ilon
    return "".join(out)
