"""Turn one Atlas map-match request into geometry and stats, using the engine.

The engine matches a *trip*: it works out what was walked, ridden, driven or
ridden on rails, keeps detailed GPS as recorded where the map would do worse,
and leaves a hole unconnected rather than guessing across it. A Dawarich client
sends one trace per transportation segment and has already decided the mode, so
every request here forces that mode over the whole shape. The engine then skips
its own mode arbitration and does the rest.

Nothing in `mapmatch/engine` is modified. `configure()` and the wrapper in
`_cap_valhalla_timeout` are the only things this module changes at runtime.
"""
from __future__ import annotations

import json
import threading
import time
import urllib.error
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

from mapmatch.engine import ground, railnet, valhalla
from mapmatch.engine.api import ENGINE_VERSION, match_trip
from mapmatch.engine.clean import clean as clean_fixes
from mapmatch.engine.modes import label as label_fixes, runs as mode_runs
from mapmatch.engine.geo import haversine
from mapmatch.engine.quality import deviations

from .contract import UnmatchableTrace, UpstreamError, UpstreamUnavailable

# Piece kinds the engine snapped to the map, straight from quality.SNAPPED.
# Everything else is either the recorded GPS drawn as it came (`recorded`, which
# is a deliberate keep rather than a failure) or fixes that never reached the
# map (`raw`, `straight`).
SNAPPED = frozenset(("matched", "filled", "join"))

SAME_POINT_M = 0.5          # two piece ends this close are the same vertex
VALHALLA_MAX_S = 45.0       # under the 60 s the client allows us
VERSION_TTL_S = 300.0
# Where a fix arrives with no time of its own, the points are spaced as if the
# trip went at this pace. Faster fills make the engine drop them as teleports.
FILL_KMH = 30.0
FILL_BASE_TS = 1_780_000_000
FILL_STEP_S = 30
MAX_FILL_STEP_S = 3600


@dataclass
class MatchResult:
    geometry: dict[str, Any]          # GeoJSON LineString or MultiLineString
    stats: dict[str, Any]
    summary: dict[str, Any]
    segments: list[dict[str, Any]]    # per drawn part, Atlas's `data.segments`
    diagnostics: dict[str, Any]       # our `data.engine`


class _Settings:
    valhalla_timeout = VALHALLA_MAX_S
    valhalla_version: str | None = None
    valhalla_checked_at = 0.0


_SETTINGS = _Settings()
_VERSION_LOCK = threading.Lock()
_cap_installed = False


class _CallLog(threading.local):
    """Whether the map server answered this request's matches."""

    attempts = 0
    successes = 0
    failure: BaseException | None = None

    def reset(self) -> None:
        self.attempts = 0
        self.successes = 0
        self.failure = None


_CALLS = _CallLog()
_tracked = False
_TRACK_LOCK = threading.Lock()
# The engine catches ValhallaError around `match` and carries on with the GPS
# as recorded, which is right for one bad stretch and wrong for a dead server.
# Counting the calls is how the two are told apart from outside.
_TRACKED_CALLS = ("match", "route", "off_paths", "uncovered")


def configure_rail(*dirs: str) -> None:
    """Read railway networks from these directories as well.

    Great Britain ships timetable shapes with the engine; anywhere else a train
    is matched on a network built from an OpenStreetMap extract, and the files
    live wherever the operator put them.
    """
    if dirs:
        railnet.configure(*[d for d in dirs if d])


def configure(valhalla_url: str | None = None, ground_pmtiles: str | None = None,
              timeout: float = VALHALLA_MAX_S) -> None:
    """Point the engine at its map server, and cap how long it may wait.

    The engine calls Valhalla with a 120 s timeout of its own, which is longer
    than the client will hold the connection open. The cap below pulls every
    call under `VALHALLA_MAX_S` without touching the engine's files.
    """
    _SETTINGS.valhalla_timeout = float(timeout)
    if valhalla_url:
        valhalla.configure(valhalla_url)
    if ground_pmtiles:
        ground.configure(ground_pmtiles)
    _cap_valhalla_timeout()
    with _VERSION_LOCK:
        _SETTINGS.valhalla_version = None
        _SETTINGS.valhalla_checked_at = 0.0


def _ensure_tracked() -> None:
    global _tracked
    if _tracked:
        return
    with _TRACK_LOCK:
        if _tracked:
            return
        for name in _TRACKED_CALLS:
            original = getattr(valhalla, name, None)
            if original is not None:
                setattr(valhalla, name, _tracked_call(original, counts=name == "match"))
        _tracked = True


def _tracked_call(original: Any, counts: bool) -> Any:
    def call(*args: Any, **kwargs: Any) -> Any:
        if counts:
            _CALLS.attempts += 1
        try:
            result = original(*args, **kwargs)
        except valhalla.ValhallaError as exc:
            if counts:
                _CALLS.failure = _CALLS.failure or exc
            raise
        if counts:
            _CALLS.successes += 1
        return result

    return call


def _cap_valhalla_timeout() -> None:
    global _cap_installed
    if _cap_installed:
        return

    original = valhalla.post

    def post(path: str, body: dict[str, Any], timeout: float = 120.0) -> dict[str, Any]:
        return original(path, body, min(float(timeout), _SETTINGS.valhalla_timeout))

    valhalla.post = post
    _cap_installed = True


def valhalla_version() -> str | None:
    """The map server's version, asked for once every few minutes."""
    with _VERSION_LOCK:
        fresh = _SETTINGS.valhalla_version and time.monotonic() - _SETTINGS.valhalla_checked_at < VERSION_TTL_S
        if fresh:
            return _SETTINGS.valhalla_version
    status = valhalla.status(timeout=2.0)
    version = status.get("version") if isinstance(status, dict) else None
    with _VERSION_LOCK:
        _SETTINGS.valhalla_checked_at = time.monotonic()
        _SETTINGS.valhalla_version = version if isinstance(version, str) else None
        return _SETTINGS.valhalla_version


def match(request: Any) -> MatchResult:
    """Match one validated request (`contract.MatchRequest`)."""
    points = _with_times(request.points)
    overrides = [{
        "t0": points[0]["timestamp"],
        "t1": points[-1]["timestamp"],
        "mode": request.engine_mode,
    }]
    options = {"strength": "fill", **request.options}

    result = _run(points, overrides, options)

    segments = result.get("segments") or []
    parts = _assemble(segments)
    if not parts:
        raise UnmatchableTrace("the trace could not be placed on the map")

    quality = result.get("quality") or {}
    stats = _stats(segments, result.get("dropped") or [], parts, quality, points)
    summary = _summary(parts)
    if len(parts) == 1:
        geometry = {"type": "LineString", "coordinates": _to_lonlat(parts[0])}
    else:
        geometry = {"type": "MultiLineString", "coordinates": [_to_lonlat(part) for part in parts]}
    diagnostics = {
        "version": ENGINE_VERSION,
        "segments": [_segment_diagnostic(segment) for segment in segments],
        "quality": quality,
    }
    return MatchResult(
        geometry=geometry,
        stats=stats,
        summary=summary,
        segments=_segment_geometries(parts),
        diagnostics=diagnostics,
    )


def detect_modes(request: Any) -> dict[str, Any]:
    """Work out how each stretch of a track was travelled, without matching it.

    This is the engine's own classifier - the same Viterbi over speeds, the same
    rail proximity and the same road-vs-bike arbitration that the review portal
    used - run on the whole track rather than on a segment somebody else already
    labelled. No overrides are passed: the point is to let it decide.
    """
    points = _with_times(request.points)
    options = {"strength": "fill", **request.options}

    try:
        result = _run(points, [], options)
    except Exception:
        # Detection needs no map - only the speeds and the railway networks.
        # Where the map server has no tiles (abroad) the labels still work, and
        # that is exactly where a traveller wants to know what they were on.
        return _label_only(points)

    out: list[dict[str, Any]] = []
    for segment in result.get("segments") or []:
        # Engine vertices are [lat, lon, ts, is_fix]; the encoder wants the
        # first three.
        coords = [[c[0], c[1], c[2]]
                  for piece in segment.get("pieces") or []
                  for c in piece.get("coords") or []]
        geometry = None
        if len(coords) >= 2:
            geometry = {"type": "LineString", "coordinates": _to_lonlat(coords)}
        out.append({
            "mode": segment.get("mode"),
            "start_time": int(segment.get("t0") or 0),
            "end_time": int(segment.get("t1") or 0),
            "km": segment.get("km"),
            "forced": bool(segment.get("forced")),
            "n_fixes": segment.get("n_fixes"),
            "geometry": geometry,
        })

    return {
        "segments": out,
        "quality": result.get("quality") or {},
        "engine_version": ENGINE_VERSION,
    }


def _label_only(points: list[dict[str, Any]]) -> dict[str, Any]:
    """Labels from speeds and railway proximity alone, without matching."""
    kept, _dropped = clean_fixes(points, jitter=True)
    if len(kept) < 2:
        raise UnmatchableTrace("the trace has too few usable fixes")

    labels, _forced, keys = label_fixes(kept)
    out: list[dict[str, Any]] = []
    for key, i, j in mode_runs(keys):
        span = kept[i:j]
        if len(span) < 2:
            continue
        km = sum(haversine(a["lat"], a["lon"], b["lat"], b["lon"])
                 for a, b in zip(span, span[1:])) / 1000.0
        out.append({
            "mode": labels[i],
            "start_time": int(span[0]["timestamp"]),
            "end_time": int(span[-1]["timestamp"]),
            "km": round(km, 3),
            "forced": False,
            "n_fixes": len(span),
            "geometry": {"type": "LineString",
                         "coordinates": [[round(p["lon"], 7), round(p["lat"], 7)] for p in span]},
        })

    return {"segments": out, "quality": {}, "engine_version": ENGINE_VERSION, "labelled_without_map": True}


def _run(points: list[dict[str, Any]], overrides: list[dict[str, Any]],
         options: dict[str, Any]) -> dict[str, Any]:
    _ensure_tracked()
    _CALLS.reset()
    try:
        result = match_trip(points, overrides=overrides, options=options)
    except valhalla.ValhallaError as exc:
        raise _engine_failure(exc) from None
    except (ValueError, ArithmeticError):
        # A degenerate trace: every fix in one spot, a zero-length span of time,
        # and the engine has nothing to work with. Not the map server's fault.
        raise UnmatchableTrace("the trace has no shape to match") from None

    # Some matches failing is ordinary: a tunnel, a trace the server cannot
    # snap, a hole with no route. Every one of them failing is a map server
    # that did not answer, and the client is told so rather than being handed
    # the recorded line and calling it a match.
    if _CALLS.attempts and not _CALLS.successes and _CALLS.failure is not None:
        raise _engine_failure(_CALLS.failure) from None
    return result


def _engine_failure(exc: Exception) -> Exception:
    """Read the map server's failure off the engine's exception.

    `valhalla.post` wraps network errors, 5xx answers and unreadable answers in
    `ValhallaError` with the original as their cause, so the cause says which
    kind of failure this was. A 4xx carries no cause: `post` stores the answer
    first and raises afterwards, outside the `except`. Its status is read off
    the message instead, which for that path is always `HTTP <code>: <body>`.
    """
    cause = exc.__cause__ or exc.__context__
    if isinstance(cause, urllib.error.HTTPError):
        if 400 <= int(cause.code) < 500:
            # Valhalla's 4xx are deterministic answers: no path, no route here.
            return UnmatchableTrace("the map server could not match this trace")
        return UpstreamError("the map server returned an error")
    if isinstance(cause, json.JSONDecodeError):
        return UpstreamError("the map server returned an unreadable answer")
    if isinstance(cause, (urllib.error.URLError, TimeoutError, OSError)):
        return UpstreamUnavailable("the map server did not answer")
    message = str(exc)
    if message.startswith("HTTP 4"):
        # A deterministic answer: Valhalla could not snap these points to a
        # road. The caller keeps its recorded geometry for this stretch.
        return UnmatchableTrace("the map server could not match this trace")
    return UpstreamError("the map server returned an error")


def _with_times(points: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Give every fix a clock, because the engine judges holes by elapsed time.

    A fix with no time of its own is spaced from its neighbour at a pace a car
    could have kept. Filling it faster would look like a teleport and the
    engine would drop the fix.
    """
    out = [dict(p) for p in points]
    if all(p["timestamp"] for p in out):
        return out

    for index, point in enumerate(out):
        if point["timestamp"]:
            continue
        before = next((out[j] for j in range(index - 1, -1, -1) if out[j]["timestamp"]), None)
        after = next((out[j] for j in range(index + 1, len(out)) if out[j]["timestamp"]), None)
        if before is not None:
            point["timestamp"] = before["timestamp"] + _fill_step(before, point)
        elif after is not None:
            point["timestamp"] = after["timestamp"] - _fill_step(point, after)
        else:
            point["timestamp"] = FILL_BASE_TS + index * FILL_STEP_S

    for index in range(1, len(out)):
        if out[index]["timestamp"] <= out[index - 1]["timestamp"]:
            out[index]["timestamp"] = out[index - 1]["timestamp"] + 1
    return out


def _fill_step(a: dict[str, Any], b: dict[str, Any]) -> int:
    metres = haversine(a["lat"], a["lon"], b["lat"], b["lon"])
    step = round(metres / (FILL_KMH / 3.6)) if metres else FILL_STEP_S
    return max(1, min(MAX_FILL_STEP_S, int(step)))


def _assemble(segments: list[dict[str, Any]]) -> list[list[tuple[float, float, float]]]:
    """The drawn line, broken where the engine says nothing is known.

    A piece marked `unlinked` is ground the engine refused to guess across: a
    fix every kilometre, a tunnel with no signal. The line stops before it and
    starts again after it, and the gap stays a gap. Adjacent pieces share their
    end vertex, so they join into one part unless told otherwise.
    """
    parts: list[list[tuple[float, float, float]]] = []
    current: list[tuple[float, float, float]] = []

    for segment in segments:
        for piece in segment.get("pieces") or []:
            coords = piece.get("coords") or []
            if not coords:
                continue
            if piece.get("unlinked"):
                if current:
                    parts.append(current)
                    current = []
                continue

            start = _point(coords[0])
            if current and haversine(current[-1][0], current[-1][1], start[0], start[1]) > SAME_POINT_M:
                parts.append(current)
                current = []

            for coord in coords:
                point = _point(coord)
                if current and _same(current[-1], point):
                    continue
                current.append(point)

    if current:
        parts.append(current)
    return [part for part in parts if len(part) >= 2]


def _point(coord: list[Any]) -> tuple[float, float, float]:
    return (float(coord[0]), float(coord[1]), float(coord[2]) if len(coord) > 2 else 0.0)


def _same(a: tuple[float, float, float], b: tuple[float, float, float]) -> bool:
    return haversine(a[0], a[1], b[0], b[1]) <= SAME_POINT_M


def _to_lonlat(part: list[tuple[float, float, float]]) -> list[list[float]]:
    return [[round(lon, 7), round(lat, 7)] for lat, lon, _ts in part]


def _stats(segments: list[dict[str, Any]], dropped: list[dict[str, Any]],
           parts: list[list[tuple[float, float, float]]], quality: dict[str, Any],
           points: list[dict[str, Any]]) -> dict[str, Any]:
    """Fill Atlas's stats from what the engine actually did.

    A fix on the boundary between two pieces is one fix, not two, so fixes are
    counted once by position and time. A fix the engine put on the map counts
    as matched even if the piece on its other side is raw: the map has it.
    """
    seen: dict[tuple[float, float, int], dict[str, bool]] = {}
    inserted = 0

    for segment in segments:
        for piece in segment.get("pieces") or []:
            kind = str(piece.get("kind") or "")
            unlinked = bool(piece.get("unlinked"))
            snapped = kind in SNAPPED and not unlinked
            for coord in piece.get("coords") or []:
                if not _is_fix(coord):
                    if snapped:
                        inserted += 1
                    continue
                key = (round(float(coord[0]), 7), round(float(coord[1]), 7), int(round(float(coord[2]))))
                flags = seen.setdefault(key, {"snapped": False, "recorded": False})
                flags["snapped"] = flags["snapped"] or snapped
                flags["recorded"] = flags["recorded"] or kind == "recorded"

    matched = sum(1 for flags in seen.values() if flags["snapped"])
    unmatched = len(dropped) + sum(
        1 for flags in seen.values() if not flags["snapped"] and not flags["recorded"]
    )

    stats: dict[str, Any] = {
        "matched": matched,
        "interpolated": inserted,
        "unmatched": unmatched,
        "segments": len(parts),
    }

    if "p50" in quality:
        stats["mean_distance_from_trace_point"] = quality["p50"]
    if "p95" in quality:
        stats["p95_distance_from_trace_point"] = quality["p95"]

    worst = _worst_distance(points, dropped, segments, parts)
    if worst is not None:
        stats["max_distance_from_trace_point"] = round(worst, 1)

    unsure = quality.get("unsure_frac")
    if isinstance(unsure, (int, float)):
        stats["confidence_score"] = round(max(0.0, min(1.0, 1.0 - float(unsure))), 3)
    gap = quality.get("gap_m")
    if isinstance(gap, (int, float)):
        stats["raw_score"] = gap

    return stats


def _is_fix(coord: list[Any]) -> bool:
    return bool(coord[3]) if len(coord) > 3 else True


def _worst_distance(points: list[dict[str, Any]], dropped: list[dict[str, Any]],
                    segments: list[dict[str, Any]],
                    parts: list[list[tuple[float, float, float]]]) -> float | None:
    """How far the recorded GPS lies from the line drawn for it, at worst.

    The line claims to follow some fixes and not others: a stop is one dot, a
    hole drawn as a plain line says nothing, and scatter is set aside. Those
    are left out, exactly as the engine leaves them out of its own p50 and p95,
    so this is the worst of the same list.
    """
    line = [
        {"lat": lat, "lon": lon, "timestamp": int(ts)}
        for part in parts for lat, lon, ts in part
    ]
    if not line:
        return None

    dropped_times = {int(p["timestamp"]) for p in dropped}
    skipped = _unclaimed_ranges(segments)
    fixes = []
    for point in points:
        timestamp = int(point["timestamp"])
        if timestamp in dropped_times:
            continue
        if any(start < timestamp < end for start, end in skipped):
            continue
        fixes.append({"lat": point["lat"], "lon": point["lon"], "timestamp": timestamp})
    if not fixes:
        return None

    errors = [error for error in deviations(fixes, line) if error < 1e8]
    return max(errors) if errors else None


def _unclaimed_ranges(segments: list[dict[str, Any]]) -> list[tuple[float, float]]:
    """Times the drawn line does not claim to follow."""
    ranges: list[tuple[float, float]] = []
    for segment in segments:
        stay = segment.get("mode") == "stay"
        for piece in segment.get("pieces") or []:
            coords = piece.get("coords") or []
            if len(coords) < 2:
                continue
            if stay or piece.get("scatter") or piece.get("unlinked") or piece.get("kind") == "straight":
                ranges.append((float(coords[0][2]), float(coords[-1][2])))
    return ranges


def _summary(parts: list[list[tuple[float, float, float]]]) -> dict[str, Any]:
    length = 0.0
    elapsed = 0.0
    for part in parts:
        length += sum(
            haversine(a[0], a[1], b[0], b[1]) for a, b in zip(part, part[1:])
        )
        elapsed += max(0.0, part[-1][2] - part[0][2])
    return {"length": round(length, 1), "time": int(round(elapsed)), "elapsed": int(round(elapsed))}


def _segment_geometries(parts: list[list[tuple[float, float, float]]]) -> list[dict[str, Any]]:
    out = []
    for part in parts:
        out.append({
            "summary": {
                "length": round(sum(haversine(a[0], a[1], b[0], b[1]) for a, b in zip(part, part[1:])), 1),
                "time": int(round(max(0.0, part[-1][2] - part[0][2]))),
            },
            "geometry": {"type": "LineString", "coordinates": _to_lonlat(part)},
        })
    return out


def _segment_diagnostic(segment: dict[str, Any]) -> dict[str, Any]:
    return {
        "mode": segment.get("mode"),
        "profile": segment.get("profile"),
        "forced": bool(segment.get("forced")),
        "km": segment.get("km"),
        "fixes": segment.get("n_fixes"),
        "start": segment.get("t0"),
        "end": segment.get("t1"),
        "provenance": segment.get("provenance") or {},
    }


def meta(request: Any, max_points: int) -> dict[str, Any]:
    now = datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")
    version = valhalla_version()
    meta: dict[str, Any] = {
        "timestamp": now,
        "mode": request.mode,
        "shape_match": request.shape_match,
        "format": request.format,
        "include_directions": request.include_directions,
        "points": len(request.points),
        "max_points": max_points,
    }
    if version:
        meta["upstream"] = {"valhalla": version}
    else:
        meta["upstream"] = {}
    return meta
