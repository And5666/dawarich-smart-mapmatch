"""Write guard: POSTs need header `X-Trace: 1` and the right content type, and an Origin (when sent) must be this
server itself (same host as the request) or one listed in TRACE_ALLOWED_ORIGINS / TRACE_PUBLIC_URL. Anything else is
refused with 403 before the body is read (a cross-site form can't set the header or the JSON type)."""
from __future__ import annotations

import json
import os

from fastapi import HTTPException, Request

ALLOWED = {o.strip().rstrip("/") for o in (os.environ.get("TRACE_ALLOWED_ORIGINS", "") + "," +
                                           os.environ.get("TRACE_PUBLIC_URL", "")).split(",") if o.strip()}
MAX_JSON = 512 * 1024


def origin_ok(origin: str, host: str) -> bool:
    """Same host as the request (any scheme: TLS may end at a proxy), or explicitly allowed."""
    o = origin.rstrip("/")
    if o in ALLOWED:
        return True
    return "://" in o and bool(host) and o.split("://", 1)[1].lower() == host.lower()


def _check(request: Request, ctype: str) -> None:
    if request.headers.get("x-trace") != "1":
        raise HTTPException(403, "X-Trace: 1 header required")
    origin = request.headers.get("origin")
    if origin is not None and not origin_ok(origin, request.headers.get("host", "")):
        raise HTTPException(403, "origin not allowed")
    got = request.headers.get("content-type", "").split(";")[0].strip().lower()
    if got != ctype:
        raise HTTPException(403, "content type must be %s" % ctype)


def write_guard(request: Request) -> None:
    _check(request, "application/json")


def upload_guard(request: Request) -> None:
    _check(request, "multipart/form-data")


async def json_body(request: Request) -> dict:
    try:
        if int(request.headers.get("content-length") or 0) > MAX_JSON:
            raise HTTPException(413, "body too large")
    except ValueError:
        raise HTTPException(400, "bad content-length")
    raw = await request.body()
    if len(raw) > MAX_JSON:
        raise HTTPException(413, "body too large")
    try:
        b = json.loads(raw or b"{}")
    except ValueError:
        raise HTTPException(400, "body is not valid JSON")
    if not isinstance(b, dict):
        raise HTTPException(400, "body must be a JSON object")
    return b
