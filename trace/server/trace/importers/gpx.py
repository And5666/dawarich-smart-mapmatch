"""GPX track points -> point dicts (used by the upload parsers in formats.py). Streamed with ElementTree's
iterparse, so a large file is never held as a tree; the bytes are only ever parsed, never executed."""
from __future__ import annotations

import os
import xml.etree.ElementTree as ET

from ..parse import _f, _ts


def parse_gpx(path: str) -> list[dict]:
    out = []
    for _, el in ET.iterparse(path, events=("end",)):
        if el.tag.rsplit("}", 1)[-1] != "trkpt":
            continue
        kid = {c.tag.rsplit("}", 1)[-1]: (c.text or "").strip() for c in el}
        lat, lon, ts = _f(el.get("lat")), _f(el.get("lon")), _ts(kid.get("time"))
        el.clear()
        if lat is None or lon is None or ts is None or not (-90 <= lat <= 90 and -180 <= lon <= 180):
            continue
        hdop = _f(kid.get("hdop"))
        out.append({"ts": ts, "lat": lat, "lon": lon, "alt": _f(kid.get("ele")), "speed": _f(kid.get("speed")),
                    "course": _f(kid.get("course")), "acc": None, "vacc": None, "battery": None, "battery_state": None,
                    "extra": {"gpx": {k: kid[k] for k in ("src", "sat", "hdop", "vdop", "pdop", "geoidheight") if k in kid},
                              "file": os.path.basename(path)},
                    "hdop": hdop})
    return out
