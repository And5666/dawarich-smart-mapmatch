"""Exports: GPX 1.1, GeoJSON or CSV, streamed one local day at a time. layer=raw is every fix as recorded
(excluded ones too); layer=track is L1 (the one person track: excluded and poor fixes left out)."""
from __future__ import annotations

import csv
import io
import json
from datetime import date, datetime, timedelta, timezone
from xml.sax.saxutils import escape

from . import db, layers

MAX_DAYS = 400
TYPES = {"gpx": "application/gpx+xml", "geojson": "application/geo+json", "csv": "text/csv"}


def _iso(t: datetime) -> str:
    return t.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def day_rows(conn, d: date, layer: str, device: str | None = None, source: str | None = None,
             owners: list[int] | None = None, include_unowned: bool = False) -> list[dict]:
    t0, t1 = layers.local_day(d)
    if layer == "raw":
        return _only([{"ts": f["ts"], "lat": f["lat"], "lon": f["lon"], "acc": f["acc"], "alt": f["alt"], "speed": f["speed"],
                 "device": f["slug"], "source": f["source"], "stream": f["stream"]}
                for f in db.day_fixes(conn, t0, t1, owners=owners, include_unowned=include_unowned)], device, source)
    kept, _ = layers.track(conn, t0, t1, owners=owners, include_unowned=include_unowned)
    return _only([{"ts": datetime.fromtimestamp(f["t"], timezone.utc), "lat": f["lat"], "lon": f["lon"], "acc": f["acc"],
             "alt": None, "speed": f["speed"], "device": f["device"], "source": f["source"], "stream": f["stream"]} for f in kept], device, source)


def _gpx_day(d: date, rows: list[dict]) -> str:
    out = []
    by: dict[str, list[dict]] = {}
    for r in rows:
        by.setdefault("%s/%s" % (r["device"], r["stream"]), []).append(r)
    for key, rs in by.items():
        out.append("<trkseg>\n")
        for r in rs:
            ele = "<ele>%s</ele>" % r["alt"] if r["alt"] is not None else ""
            out.append('<trkpt lat="%.7f" lon="%.7f">%s<time>%s</time></trkpt>\n' % (r["lat"], r["lon"], ele, _iso(r["ts"])))
        out.append("</trkseg>\n")
    return "".join(out)


def _only(rows: list[dict], device: str | None, source: str | None) -> list[dict]:
    """The Points page exports what it shows: optionally one device and/or one source."""
    return [r for r in rows if (not device or r["device"] == device) and (not source or r["source"] == source)]


def stream(start: date, end: date, fmt: str, layer: str, device: str | None = None, source: str | None = None,
           owners: list[int] | None = None, include_unowned: bool = False):
    """Generator of text chunks. Opens its own connection."""
    days = [start + timedelta(n) for n in range((end - start).days + 1)]
    with db.pool().connection() as conn:
        if fmt == "gpx":
            yield ('<?xml version="1.0" encoding="UTF-8"?>\n<gpx version="1.1" creator="Trace" '
                   'xmlns="http://www.topografix.com/GPX/1/1">\n<metadata><name>%s</name></metadata>\n<trk><name>Trace %s %s..%s</name>\n'
                   % (escape("Trace export"), layer, start, end))
            for d in days:
                rows = day_rows(conn, d, layer, device, source, owners=owners, include_unowned=include_unowned)
                if rows:
                    yield _gpx_day(d, rows)
            yield "</trk>\n</gpx>\n"
        elif fmt == "geojson":
            yield '{"type":"FeatureCollection","features":['
            first = True
            for d in days:
                rows = day_rows(conn, d, layer, device, source, owners=owners, include_unowned=include_unowned)
                if not rows:
                    continue
                feats = []
                if layer == "track" and len(rows) >= 2:
                    feats.append({"type": "Feature", "properties": {"date": d.isoformat(), "coordTimes": [_iso(r["ts"]) for r in rows]},
                                  "geometry": {"type": "LineString", "coordinates": [[r["lon"], r["lat"]] for r in rows]}})
                else:
                    feats = [{"type": "Feature", "properties": {"time": _iso(r["ts"]), "acc": r["acc"], "altitude": r["alt"],
                                                                "speed": r["speed"], "device": r["device"], "source": r["source"]},
                              "geometry": {"type": "Point", "coordinates": [r["lon"], r["lat"]]}} for r in rows]
                for f in feats:
                    yield ("" if first else ",") + json.dumps(f, separators=(",", ":"))
                    first = False
            yield "]}\n"
        else:
            buf = io.StringIO()
            w = csv.writer(buf)
            w.writerow(["time", "lat", "lon", "acc", "alt", "speed", "device", "source", "stream"])
            yield buf.getvalue()
            for d in days:
                buf = io.StringIO()
                w = csv.writer(buf)
                for r in day_rows(conn, d, layer, device, source, owners=owners, include_unowned=include_unowned):
                    w.writerow([_iso(r["ts"]), r["lat"], r["lon"], r["acc"], r["alt"], r["speed"], _csvsafe(r["device"]),
                                _csvsafe(r["source"]), _csvsafe(r["stream"])])
                if buf.tell():
                    yield buf.getvalue()


def _csvsafe(v):
    """Spreadsheet formula guard for text cells that came from outside."""
    return "'" + v if isinstance(v, str) and v[:1] in ("=", "+", "-", "@") else v
