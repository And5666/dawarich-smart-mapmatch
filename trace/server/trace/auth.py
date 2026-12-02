"""Sign-in for the web app: one password (TRACE_PASSWORD), a signed session cookie.

Everything under /api/ needs the session, except what devices use with their own credentials (/api/app/* with the
paired token, /api/v1/* with an upload key), /api/auth/* itself and /healthz. The pages themselves are static code
(no data) and send you to /login/ when the API says 401.

TRACE_AUTH=off turns the check off: only for a server that sits behind your own login (a reverse proxy with auth,
a VPN-only address). Without TRACE_PASSWORD and without TRACE_AUTH=off every data call says 503 with a hint.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import os
import secrets
import threading
import time

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse, Response

from . import db
from .guard import json_body, write_guard

COOKIE = "trace_session"
DAYS = int(os.environ.get("TRACE_SESSION_DAYS", "30"))
OPEN_PREFIXES = ("/api/app/", "/api/v1/", "/api/auth/")
router = APIRouter(prefix="/api/auth")
_secret: bytes | None = None
_lock = threading.Lock()
_fails: dict[str, list[float]] = {}


def mode() -> str:
    if os.environ.get("TRACE_AUTH", "").strip().lower() in ("off", "0", "false", "no"):
        return "off"
    return "password" if os.environ.get("TRACE_PASSWORD") else "unset"


def secret() -> bytes:
    """TRACE_SECRET_KEY, else a random key made once and kept in the database (sessions survive restarts)."""
    global _secret
    with _lock:
        if _secret is None:
            env = os.environ.get("TRACE_SECRET_KEY", "")
            if env:
                _secret = hashlib.sha256(env.encode()).digest()
            else:
                with db.pool().connection() as conn:
                    conn.execute("INSERT INTO job_state(k, v) VALUES ('auth_secret', to_jsonb(%s::text)) "
                                 "ON CONFLICT (k) DO NOTHING", (secrets.token_hex(32),))
                    v = conn.execute("SELECT v #>> '{}' FROM job_state WHERE k = 'auth_secret'").fetchone()[0]
                    conn.commit()
                _secret = bytes.fromhex(v)
        return _secret


def _sign(payload: str) -> str:
    return hmac.new(secret(), payload.encode(), hashlib.sha256).hexdigest()


def make_cookie(now: float | None = None) -> str:
    exp = int((now or time.time()) + DAYS * 86400)
    payload = "v1.%d" % exp
    return base64.urlsafe_b64encode(("%s.%s" % (payload, _sign(payload))).encode()).decode()


def valid_cookie(v: str | None, now: float | None = None) -> bool:
    if not v:
        return False
    try:
        raw = base64.urlsafe_b64decode(v.encode()).decode()
        ver, exp, sig = raw.split(".")
    except (ValueError, UnicodeDecodeError):
        return False
    payload = "%s.%s" % (ver, exp)
    return ver == "v1" and hmac.compare_digest(sig, _sign(payload)) and int(exp) > (now or time.time())


def needs_session(path: str) -> bool:
    return path.startswith("/api/") and not path.startswith(OPEN_PREFIXES)


async def middleware(request: Request, call_next):
    if needs_session(request.url.path):
        m = mode()
        if m == "unset":
            return JSONResponse({"error": "set TRACE_PASSWORD (or TRACE_AUTH=off behind your own login)",
                                 "detail": "auth not configured"}, status_code=503)
        if m == "password" and not valid_cookie(request.cookies.get(COOKIE)):
            return JSONResponse({"error": "sign in first", "detail": "sign in first"}, status_code=401)
    return await call_next(request)


@router.get("/status")
def status(request: Request):
    m = mode()
    return {"mode": m, "signed_in": m == "off" or (m == "password" and valid_cookie(request.cookies.get(COOKIE)))}


def _throttle(ip: str) -> None:
    now = time.time()
    recent = [t for t in _fails.get(ip, []) if now - t < 300]
    _fails[ip] = recent
    if len(recent) >= 10:
        raise HTTPException(429, "too many tries, wait a few minutes")


@router.post("/login")
async def login(request: Request):
    write_guard(request)
    body = await json_body(request)
    if mode() != "password":
        raise HTTPException(400, "password sign-in is not set up on this server")
    ip = request.client.host if request.client else "?"
    _throttle(ip)
    given = str(body.get("password") or "")
    if not hmac.compare_digest(given.encode(), os.environ.get("TRACE_PASSWORD", "").encode()):
        _fails.setdefault(ip, []).append(time.time())
        raise HTTPException(401, "wrong password")
    resp = JSONResponse({"ok": True})
    secure = request.url.scheme == "https" or request.headers.get("x-forwarded-proto") == "https"
    resp.set_cookie(COOKIE, make_cookie(), max_age=DAYS * 86400, httponly=True, samesite="lax", secure=secure, path="/")
    return resp


@router.post("/logout")
async def logout(request: Request):
    write_guard(request)
    resp = Response(status_code=204)
    resp.delete_cookie(COOKIE, path="/")
    return resp
