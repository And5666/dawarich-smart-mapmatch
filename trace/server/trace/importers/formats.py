"""Parsers for uploaded files: GPX (reuses importers/gpx.py), GeoJSON, Google Takeout Records.json,
Semantic Location History, CSV. Each returns (kind, [point dicts]); points are {ts, lat, lon, acc, alt, speed,
course, extra}. Pure functions over a file path; the uploaded bytes are untrusted data and only ever parsed
with json / csv / ElementTree, never executed."""
from __future__ import annotations

import csv
import io
import json
import re
import xml.etree.ElementTree as ET
from datetime import datetime, timezone

from ..parse import _f, _ts
from . import gpx as gpxmod

MIN_TS = datetime(1990, 1, 1, tzinfo=timezone.utc)


class BadFile(ValueError):
    pass


def _time(v):
    """ISO string, epoch seconds or epoch milliseconds -> aware UTC datetime (or None)."""
    if isinstance(v, bool):
        return None
    if isinstance(v, (int, float)) or (isinstance(v, str) and re.fullmatch(r"-?\d+(\.\d+)?", v.strip())):
        x = float(v)
        if x > 1e11:
            x /= 1000.0
        try:
            return datetime.fromtimestamp(x, tz=timezone.utc)
        except (OverflowError, OSError, ValueError):
            return None
    return _ts(v)


def _pt(ts, lat, lon, **kw) -> dict | None:
    lat, lon = _f(lat), _f(lon)
    if ts is None or lat is None or lon is None or not (-90 <= lat <= 90 and -180 <= lon <= 180):
        return None
    out = {"ts": ts, "lat": lat, "lon": lon, "acc": None, "alt": None, "speed": None, "course": None, "extra": None}
    out.update({k: v for k, v in kw.items() if v is not None})
    return out


def _e7(v):
    f = _f(v)
    return None if f is None else f / 1e7


# ------------------------------------------------------------ GPX ----
def from_gpx(path: str) -> list[dict]:
    try:
        raw = gpxmod.parse_gpx(path)
    except ET.ParseError as e:
        raise BadFile("not valid GPX: %s" % e)
    return [{"ts": p["ts"], "lat": p["lat"], "lon": p["lon"], "acc": None, "alt": p["alt"], "speed": p["speed"],
             "course": p["course"], "extra": None} for p in raw]


# ------------------------------------------------------------ GeoJSON ----
_TIME_KEYS = ("time", "timestamp", "datetime", "recorded_at", "ts", "date", "t", "timestamp_ms")


def _props_time(props: dict):
    for k in _TIME_KEYS:
        if k in props:
            t = _time(props[k])
            if t:
                return t
    return None


def _times_list(props: dict, n: int):
    cp = props.get("coordinateProperties") if isinstance(props.get("coordinateProperties"), dict) else {}
    for src in (cp, props):
        for k in ("times", "coordTimes", "timestamps", "time"):
            v = src.get(k)
            if isinstance(v, list) and len(v) == n:
                return [_time(x) for x in v]
    return None


def from_geojson(doc) -> list[dict]:
    out: list[dict] = []
    feats = []
    if isinstance(doc, dict) and doc.get("type") == "FeatureCollection":
        feats = doc.get("features") or []
    elif isinstance(doc, dict) and doc.get("type") == "Feature":
        feats = [doc]
    elif isinstance(doc, list):
        feats = doc
    else:
        raise BadFile("not GeoJSON")
    for f in feats:
        if not isinstance(f, dict):
            continue
        g, props = f.get("geometry") or {}, f.get("properties") or {}
        if not isinstance(props, dict) or not isinstance(g, dict):
            continue
        typ, co = g.get("type"), g.get("coordinates")
        extra = {"alt": _f(props.get("altitude") or props.get("ele") or props.get("alt")),
                 "acc": _f(props.get("accuracy") or props.get("acc")),
                 "speed": _f(props.get("speed") or props.get("velocity"))}
        if typ == "Point" and isinstance(co, list) and len(co) >= 2:
            p = _pt(_props_time(props), co[1], co[0], alt=extra["alt"] or (_f(co[2]) if len(co) > 2 else None),
                    acc=extra["acc"], speed=extra["speed"])
            if p:
                out.append(p)
        elif typ in ("LineString", "MultiPoint") and isinstance(co, list):
            ts = _times_list(props, len(co))
            for i, c in enumerate(co):
                if ts and isinstance(c, list) and len(c) >= 2:
                    p = _pt(ts[i], c[1], c[0], alt=_f(c[2]) if len(c) > 2 else None)
                    if p:
                        out.append(p)
        elif typ == "MultiLineString" and isinstance(co, list):
            flat = [c for line in co if isinstance(line, list) for c in line]
            ts = _times_list(props, len(flat))
            for i, c in enumerate(flat):
                if ts and isinstance(c, list) and len(c) >= 2:
                    p = _pt(ts[i], c[1], c[0])
                    if p:
                        out.append(p)
    return out


# ------------------------------------------------------------ Google Takeout ----
def from_records(doc) -> list[dict]:
    out = []
    for r in doc.get("locations") or []:
        if not isinstance(r, dict):
            continue
        ts = _time(r.get("timestamp") or r.get("timestampMs"))
        lat = _e7(r.get("latitudeE7")) if r.get("latitudeE7") is not None else r.get("latitude")
        lon = _e7(r.get("longitudeE7")) if r.get("longitudeE7") is not None else r.get("longitude")
        p = _pt(ts, lat, lon, acc=_f(r.get("accuracy")), alt=_f(r.get("altitude")), speed=_f(r.get("velocity")),
                course=_f(r.get("heading")))
        if p:
            out.append(p)
    return out


def _sem_loc(loc):
    if not isinstance(loc, dict):
        return None, None
    return _e7(loc.get("latitudeE7")), _e7(loc.get("longitudeE7"))


def from_semantic(doc) -> list[dict]:
    out = []

    def add(t, lat, lon, **kw):
        p = _pt(_time(t), lat, lon, **kw)
        if p:
            out.append(p)
    for o in doc.get("timelineObjects") or []:
        if not isinstance(o, dict):
            continue
        v = o.get("placeVisit")
        if isinstance(v, dict):
            d = v.get("duration") or {}
            lat, lon = _sem_loc(v.get("location"))
            add(d.get("startTimestamp") or d.get("startTimestampMs"), lat, lon)
            add(d.get("endTimestamp") or d.get("endTimestampMs"), lat, lon)
        a = o.get("activitySegment")
        if isinstance(a, dict):
            d = a.get("duration") or {}
            lat, lon = _sem_loc(a.get("startLocation"))
            add(d.get("startTimestamp") or d.get("startTimestampMs"), lat, lon)
            for w in (a.get("simplifiedRawPath") or {}).get("points") or []:
                if isinstance(w, dict):
                    add(w.get("timestamp") or w.get("timestampMs"), _e7(w.get("latE7")), _e7(w.get("lngE7")),
                        acc=_f(w.get("accuracyMeters")))
            lat, lon = _sem_loc(a.get("endLocation"))
            add(d.get("endTimestamp") or d.get("endTimestampMs"), lat, lon)
    return out


_GEO = re.compile(r"geo:\s*(-?[\d.]+)\s*,\s*(-?[\d.]+)")


def from_semantic_device(doc: list) -> list[dict]:
    """The newer on-device Takeout export: [{startTime, endTime, visit|activity|timelinePath}]."""
    out = []
    for o in doc:
        if not isinstance(o, dict):
            continue
        t0, t1 = _time(o.get("startTime")), _time(o.get("endTime"))

        def geo(s):
            m = _GEO.search(s) if isinstance(s, str) else None
            return (float(m.group(1)), float(m.group(2))) if m else (None, None)
        v, a = o.get("visit"), o.get("activity")
        if isinstance(v, dict):
            lat, lon = geo((v.get("topCandidate") or {}).get("placeLocation"))
            for t in (t0, t1):
                p = _pt(t, lat, lon)
                if p:
                    out.append(p)
        if isinstance(a, dict):
            for t, k in ((t0, "start"), (t1, "end")):
                lat, lon = geo(a.get(k))
                p = _pt(t, lat, lon)
                if p:
                    out.append(p)
        for w in o.get("timelinePath") or []:
            if isinstance(w, dict) and t0:
                lat, lon = geo(w.get("point"))
                try:
                    off = float(w.get("durationMinutesOffsetFromStartTime") or 0)
                except (TypeError, ValueError):
                    off = 0.0
                from datetime import timedelta
                p = _pt(t0 + timedelta(minutes=off), lat, lon)
                if p:
                    out.append(p)
    return out


# ------------------------------------------------------------ CSV ----
_COLS = {"lat": ("lat", "latitude", "y"), "lon": ("lon", "lng", "long", "longitude", "x"),
         "ts": ("time", "timestamp", "datetime", "date", "ts", "recorded_at", "timestamp_ms", "utc", "time_utc"),
         "acc": ("acc", "accuracy", "hdop"), "alt": ("alt", "altitude", "ele", "elevation"),
         "speed": ("speed", "velocity")}


def from_csv(text: str) -> list[dict]:
    head = text[:4096]
    try:
        dialect = csv.Sniffer().sniff(head, delimiters=",;\t|")
    except csv.Error:
        dialect = csv.excel
    rd = csv.reader(io.StringIO(text), dialect)
    try:
        header = [h.strip().lower().lstrip("﻿") for h in next(rd)]
    except StopIteration:
        raise BadFile("empty CSV")
    idx = {}
    for k, names in _COLS.items():
        for n in names:
            if n in header:
                idx[k] = header.index(n)
                break
    if not {"lat", "lon", "ts"} <= set(idx):
        raise BadFile("CSV needs lat, lon and time columns (found: %s)" % ", ".join(header[:12]))
    out = []
    for row in rd:
        try:
            g = lambda k: row[idx[k]] if k in idx and idx[k] < len(row) else None
            p = _pt(_time(g("ts")), g("lat"), g("lon"), acc=_f(g("acc")), alt=_f(g("alt")), speed=_f(g("speed")))
        except (IndexError, ValueError):
            continue
        if p:
            out.append(p)
    return out


# ------------------------------------------------------------ dispatch ----
def parse_file(filename: str, path: str) -> tuple[str, list[dict]]:
    name = filename.lower()
    if name.endswith(".gpx"):
        return "gpx", from_gpx(path)
    if name.endswith(".csv") or name.endswith(".tsv") or name.endswith(".txt"):
        with open(path, "rb") as fh:
            return "csv", from_csv(fh.read().decode("utf-8-sig", errors="replace"))
    if name.endswith(".json") or name.endswith(".geojson"):
        try:
            with open(path, "rb") as fh:
                doc = json.loads(fh.read().decode("utf-8-sig"))
        except (ValueError, UnicodeDecodeError) as e:
            raise BadFile("not valid JSON: %s" % str(e)[:100])
        if isinstance(doc, dict) and "locations" in doc and isinstance(doc["locations"], list):
            return "takeout-records", from_records(doc)
        if isinstance(doc, dict) and "timelineObjects" in doc:
            return "takeout-semantic", from_semantic(doc)
        if isinstance(doc, list) and doc and isinstance(doc[0], dict) and ("startTime" in doc[0] or "visit" in doc[0]):
            return "takeout-semantic", from_semantic_device(doc)
        return "geojson", from_geojson(doc)
    raise BadFile("unsupported file type (use .gpx, .geojson/.json, .csv)")
