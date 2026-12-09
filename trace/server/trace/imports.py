"""Uploads: keep the bytes in $TRACE_UPLOADS/<sha256>, parse them (GPX, GeoJSON, Google Takeout Records +
Semantic Location History, CSV) into fix as device 'import', stream 'upload-<id>', source 'upload', mark the span dirty.
The same file twice (sha256) is refused. Nothing in an uploaded file is ever executed."""
from __future__ import annotations

import hashlib
import os
import re
from datetime import datetime, timedelta, timezone

from . import db
from .events import event
from .importers import formats

UPLOAD_DIR = os.environ.get("TRACE_UPLOADS", "/data/uploads")
MAX_BYTES = 50 * 1024 * 1024
CHUNK = 20000


class Refused(Exception):
    def __init__(self, status: int, msg: str, **extra):
        super().__init__(msg)
        self.status, self.msg, self.extra = status, msg, extra


def split_multipart(content_type: str, body: bytes) -> tuple[str, bytes]:
    """The `file` part of a multipart/form-data body -> (filename, bytes). Byte-exact, no parsing of the content."""
    m = re.search(r'boundary="?([^";]+)"?', content_type)
    if not m:
        raise Refused(400, "multipart boundary missing")
    delim = b"--" + m.group(1).encode()
    for part in body.split(delim)[1:]:
        if part.startswith(b"--"):
            break
        head, sep, data = part.partition(b"\r\n\r\n")
        if not sep:
            continue
        h = head.decode("utf-8", "replace")
        nm = re.search(r'name="([^"]*)"', h)
        if not nm or nm.group(1) != "file":
            continue
        fn = re.search(r'filename="([^"]*)"', h)
        if data.endswith(b"\r\n"):
            data = data[:-2]
        return (fn.group(1) if fn else "upload"), data
    raise Refused(400, "no file field in the upload")


def clean_name(name: str) -> str:
    name = name.replace("\\", "/").rsplit("/", 1)[-1]
    name = re.sub(r"[\x00-\x1f\x7f]", "", name).strip()
    return (name or "upload")[:200]


def _store(sha: str, data: bytes) -> str:
    os.makedirs(UPLOAD_DIR, exist_ok=True)
    path = os.path.join(UPLOAD_DIR, sha)
    if not os.path.exists(path):
        try:
            with open(path, "xb") as fh:
                fh.write(data)
        except FileExistsError:
            pass
    return path


def handle(filename: str, data: bytes, owner_id: int | None = None) -> dict:
    """Parse and store one uploaded file. `owner_id` is the signed-in account's (None on a legacy password-only
    install, before accounts exist)."""
    filename = clean_name(filename)
    if len(data) > MAX_BYTES:
        raise Refused(413, "file too large (max 50 MB)")
    if not data:
        raise Refused(400, "empty file")
    if not re.search(r"\.(gpx|geojson|json|csv|tsv|txt)$", filename, re.I):
        raise Refused(400, "unsupported file type (use .gpx, .geojson/.json, .csv)")
    sha = hashlib.sha256(data).hexdigest()
    with db.pool().connection() as conn:
        dup = next((r for r in listing(conn) if r["sha256"] == sha and r["status"] == "ok"), None)
        if dup:
            earlier = {k: (v.isoformat() if hasattr(v, "isoformat") else v) for k, v in dup.items()}
            # the page reads {error: "duplicate", import: <the earlier import>}; id/filename/created_at kept for older callers
            raise Refused(409, "duplicate", message="This exact file was already imported", id=dup["id"],
                          filename=dup["filename"], created_at=earlier["created_at"], **{"import": earlier})
        path = _store(sha, data)
        uid = conn.execute("SELECT nextval('upload_seq')").fetchone()[0]
        kind, pts, error = "unknown", [], None
        try:
            kind, pts = formats.parse_file(filename, path)
        except formats.BadFile as e:
            error = str(e)
        except Exception as e:                      # a malformed file must not take the server down
            error = "could not read the file (%s)" % type(e).__name__
        hi = datetime.now(timezone.utc) + timedelta(days=1)
        good = [p for p in pts if formats.MIN_TS <= p["ts"] <= hi]
        if error is None and not good:
            error = "no usable points (each needs a latitude, longitude and a time)"
        if error:
            conn.execute("INSERT INTO upload(id, filename, kind, sha256, bytes, status, error) VALUES (%s,%s,%s,%s,%s,'failed',%s)",
                         (uid, filename, kind, sha, len(data), error))
            conn.commit()
            event("import", id=uid, filename=filename, filetype=kind, status="failed", error=error[:200])
            raise Refused(422, error, id=uid)
        stream = "upload-%d" % uid
        new = 0
        for i in range(0, len(good), CHUNK):
            new += db.insert_fixes(conn, [{
                "device_slug": "import", "device_kind": "import", "stream": stream, "ts": p["ts"], "lat": p["lat"],
                "lon": p["lon"], "acc": p["acc"], "alt": p["alt"], "vacc": None, "speed": p["speed"],
                "course": p["course"], "battery": None, "battery_state": None, "source": "upload", "origin_ref": None,
                "owner_id": owner_id, "extra": {"upload": uid, "file": filename}} for p in good[i:i + CHUNK]])
        first, last = min(p["ts"] for p in good), max(p["ts"] for p in good)
        conn.execute("INSERT INTO upload(id, filename, kind, sha256, bytes, fixes, new, status, first_ts, last_ts) "
                     "VALUES (%s,%s,%s,%s,%s,%s,%s,'ok',%s,%s)", (uid, filename, kind, sha, len(data), len(good), new, first, last))
        conn.commit()
    event("import", id=uid, filename=filename, filetype=kind, status="ok", fixes=len(good), new=new, skipped=len(pts) - len(good),
          first=first.isoformat(), last=last.isoformat(), sha256=sha[:12])
    return {"id": uid, "kind": kind, "fixes": len(good), "new": new, "skipped": len(pts) - len(good), "sha256": sha,
            "first": first, "last": last}


def listing(conn) -> list[dict]:
    cur = conn.execute("SELECT id, filename, kind, sha256, bytes, fixes, new, first_ts, last_ts, created_at, status, error FROM upload "
                       "ORDER BY id DESC")
    keys = ("id", "filename", "kind", "sha256", "bytes", "fixes", "new", "first", "last", "created_at", "status", "error")
    return [dict(zip(keys, r)) for r in cur.fetchall()]
