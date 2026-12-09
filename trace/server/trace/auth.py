"""Sign-in for the web app: accounts (email + password), server-side sessions and the household.

The cookie `trace_session` carries a random session token; only its SHA-256 is stored (accounts.py). On an install
that has `TRACE_PASSWORD` and no account yet the old signed cookie still works and `POST /login {password}` answers
`legacy: true`, so the pages can offer to turn the password into the owner account (`POST /setup`).

Everything under `/api/` needs the session, except what devices use with their own credentials (`/api/app/*` with
the paired token, `/api/v1/*` with an upload key), `/api/auth/*` itself and `/healthz`. The pages themselves are
static code (no data) and send you to `/login/` when the API says 401.

TRACE_AUTH=off turns the check off: only for a server that sits behind your own login (a reverse proxy with auth,
a VPN-only address). Without accounts, without TRACE_PASSWORD and without TRACE_AUTH=off every data call says 503
with a hint to create the owner account.

Household routes live at `/api/family` and `/api/people` (they are account management, not history data), so the
Settings page and the People menu do not nest them under /api/auth.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import os
import secrets
import threading
import time

from fastapi import APIRouter, HTTPException, Request, Response
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse

from . import accounts, db
from .events import event
from .guard import json_body, origin_ok, write_guard

COOKIE = "trace_session"
DAYS = accounts.SESSION_DAYS
OPEN_PREFIXES = ("/api/app/", "/api/v1/", "/api/auth/", "/api/people")
WRITE_METHODS = ("POST", "PUT", "PATCH", "DELETE")
SELF_SERVICE = ("/api/auth/", "/api/family/sharing", "/api/family/leave")
router = APIRouter(prefix="/api/auth")
family_router = APIRouter(prefix="/api")
_secret: bytes | None = None
_lock = threading.Lock()
_fails: dict[str, list[float]] = {}
_limits = {"ip:": 10, "email:": 5}
_count = {"at": 0.0, "n": 0}
COUNT_TTL = 5.0


def mode() -> str:
    """`off` (TRACE_AUTH=off), `accounts` (an account exists), `password` (legacy TRACE_PASSWORD) or `unset`."""
    if os.environ.get("TRACE_AUTH", "").strip().lower() in ("off", "0", "false", "no"):
        return "off"
    if account_count() > 0:
        return "accounts"
    return "password" if os.environ.get("TRACE_PASSWORD") else "unset"


def account_count() -> int:
    """How many accounts exist, cached for a few seconds (run on every /api request). `_invalidate()` after a change."""
    now = time.time()
    with _lock:
        if now - _count["at"] < COUNT_TTL:
            return _count["n"]
    with db.pool().connection() as conn:
        n = accounts.count_accounts(conn)
    with _lock:
        _count.update(at=time.time(), n=n)
    return n


def _invalidate() -> None:
    with _lock:
        _count.update(at=0.0, n=0)


def secret() -> bytes:
    """TRACE_SECRET_KEY, else a random key made once and kept in the database (legacy cookies survive restarts)."""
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


def _ip(request: Request) -> str:
    return ((request.client.host if request.client else "") or "?")[:60]


def _secure(request: Request) -> bool:
    return request.url.scheme == "https" or request.headers.get("x-forwarded-proto") == "https"


def _set_cookie(resp: Response, value: str, request: Request, max_age: int | None = None) -> None:
    resp.set_cookie(COOKIE, value, max_age=max_age if max_age is not None else DAYS * 86400,
                    httponly=True, samesite="lax", secure=_secure(request), path="/")


def _clear_cookie(resp: Response) -> None:
    resp.delete_cookie(COOKIE, path="/")


def _json(o, status: int = 200) -> Response:
    return Response(db.dumps(o), status_code=status, media_type="application/json")


def _delete_guard(request: Request) -> None:
    """Writes without a JSON body (DELETE) still need the header that a cross-site form cannot set, and a good Origin."""
    if request.headers.get("x-trace") != "1":
        raise HTTPException(403, "X-Trace: 1 header required")
    origin = request.headers.get("origin")
    if origin is not None and not origin_ok(origin, request.headers.get("host", "")):
        raise HTTPException(403, "origin not allowed")


# ------------------------------------------------------------- session middleware
def _resolve(token: str | None) -> dict | None:
    if not token:
        return None
    with db.pool().connection() as conn:
        return accounts.resolve_session(conn, token)


async def middleware(request: Request, call_next):
    path = request.url.path
    request.state.account = None
    request.state.session_id = None
    request.state.legacy = False
    if not path.startswith("/api/"):
        return await call_next(request)
    m = mode()
    if m != "off":
        cookie = request.cookies.get(COOKIE)
        found = await run_in_threadpool(_resolve, cookie) if cookie else None
        if found:
            request.state.account = found["account"]
            request.state.session_id = found["id"]
        elif m == "password" and valid_cookie(cookie):
            request.state.legacy = True                    # signed in with the old TRACE_PASSWORD, no account yet
    if not needs_session(path):
        return await call_next(request)
    if m == "off":
        return await call_next(request)
    if m == "unset":
        return JSONResponse({"error": "no account yet: create the owner account at /login/",
                             "detail": "auth not configured"}, status_code=503)
    if request.state.account is None and not request.state.legacy:
        return JSONResponse({"error": "sign in first", "detail": "sign in first"}, status_code=401)
    if (request.method in WRITE_METHODS and request.state.account is not None
            and request.state.account["role"] == "viewer" and not path.startswith(SELF_SERVICE)):
        return JSONResponse({"error": "your account is read-only (viewer)",
                             "detail": "read-only account"}, status_code=403)
    return await call_next(request)


def visibility(request: Request, kind: str = "raw", owner=None) -> dict | None:
    """Which fix owners this request may read for `kind` ('raw' fixes or 'derived' stays and trips).

    None means no filtering: a legacy password install (or TRACE_AUTH=off) has no accounts, so there is nobody to
    separate. With an account, the household's sharing rules decide (accounts.visibility); an owner filter that asks
    for somebody the viewer may not see is refused with 403 (never silently answered with other data)."""
    acct = getattr(request.state, "account", None)
    if acct is None:
        return None
    with db.pool().connection() as conn:
        return accounts.visibility(conn, acct["id"], kind, owner)


def _account(request: Request) -> dict:
    """The signed-in account, or the right refusal: 401 signed out, 403 still on the legacy password."""
    acct = getattr(request.state, "account", None)
    if acct:
        return acct
    if getattr(request.state, "legacy", False):
        raise HTTPException(403, "create the owner account first (POST /api/auth/setup)")
    raise HTTPException(401, "sign in first")


# ------------------------------------------------------------- throttling
def _recent(key: str) -> list[float]:
    now = time.time()
    recent = [t for t in _fails.get(key, []) if now - t < 300]
    _fails[key] = recent
    return recent


def _throttle(*keys: str) -> None:
    for k in keys:
        limit = next((n for p, n in _limits.items() if k.startswith(p)), 10)
        if len(_recent(k)) >= limit:
            raise HTTPException(429, "too many tries, wait a few minutes")


def _fail(*keys: str) -> None:
    for k in keys:
        _recent(k).append(time.time())


def _clear(*keys: str) -> None:
    for k in keys:
        _fails.pop(k, None)


# ------------------------------------------------------------- status + setup
@router.get("/status")
def status(request: Request):
    """What the pages need before they know who you are: mode, whether you are signed in, and whether to offer setup."""
    m = mode()
    acct = getattr(request.state, "account", None)
    legacy = bool(getattr(request.state, "legacy", False))
    out = {"mode": m, "signed_in": m == "off" or acct is not None or legacy,
           "needs_setup": m in ("password", "unset"), "legacy": legacy,
           "account": accounts.public(acct) if acct else None, "family": None}
    if acct:
        with db.pool().connection() as conn:
            out["family"] = accounts.family_brief(conn, acct["id"])
    return out


@router.post("/setup")
async def setup(request: Request):
    """The first owner account. Only while no account exists; with TRACE_PASSWORD set, sign in with it first."""
    write_guard(request)
    body = await json_body(request)
    if account_count() > 0:
        raise HTTPException(409, "this server already has an account: sign in instead")
    if mode() != "off" and os.environ.get("TRACE_PASSWORD") and not valid_cookie(request.cookies.get(COOKIE)):
        raise HTTPException(401, "sign in with the current password first, then create the owner account")
    email = str(body.get("email") or "")
    password = str(body.get("password") or "")
    name = body.get("name")
    household = body.get("household") or body.get("family")
    ua, ip = request.headers.get("user-agent"), _ip(request)

    def go():
        with db.pool().connection() as conn:
            acct = accounts.create_account(conn, email, password, name, role="owner")
            # everything uploaded before this account existed (the old password-only install) is this owner's
            claimed = accounts.claim_unowned(conn, acct["id"])
            fam = accounts.create_family(conn, acct["id"], household)
            token, _ = accounts.create_session(conn, acct["id"], ua, ip)
            return acct, fam, token, claimed

    acct, fam, token, claimed = await run_in_threadpool(go)
    _invalidate()
    event("account", step="owner-created", account=acct["id"], email=acct["email"],
          claimed=claimed["fixes"] + claimed["devices"] + claimed["keys"])
    resp = _json({"ok": True, "legacy": False, "needs_setup": False, "account": acct, "family": fam,
                  "claimed": claimed}, 201)
    _set_cookie(resp, token, request)
    return resp


# ------------------------------------------------------------- sign in / out
@router.post("/login")
async def login(request: Request):
    """`{email, password}` for an account; `{password}` for the old TRACE_PASSWORD while no account exists."""
    write_guard(request)
    body = await json_body(request)
    m = mode()
    if m == "off":
        raise HTTPException(400, "sign-in is off on this server (TRACE_AUTH=off)")
    ip = _ip(request)
    email = str(body.get("email") or "").strip().lower()
    password = str(body.get("password") or "")

    if not email:
        # the old single password, only while this install has no account at all
        if m == "unset":
            raise HTTPException(400, "no password is set on this server: create the owner account first")
        if m != "password":
            raise HTTPException(400, "email and password are needed")
        _throttle("ip:" + ip)
        given = os.environ.get("TRACE_PASSWORD", "")
        if password and hmac.compare_digest(password.encode(), given.encode()):
            _clear("ip:" + ip)
            event("account", step="legacy-signin", ip=ip)
            resp = _json({"ok": True, "legacy": True, "needs_setup": True, "account": None, "family": None})
            _set_cookie(resp, make_cookie(), request)
            return resp
        _fail("ip:" + ip)
        raise HTTPException(401, "wrong password")

    if m == "unset":
        raise HTTPException(400, "no account yet: create the owner account first")
    if m == "password":
        raise HTTPException(400, "this server still uses the old password: sign in with the password only")
    keys = ("ip:" + ip, "email:" + email)
    _throttle(*keys)
    ua = request.headers.get("user-agent")

    def go():
        with db.pool().connection() as conn:
            acct = accounts.account_for_login(conn, email)
            if acct is None:
                accounts.dummy_verify(password)          # spend the same time as a real check
                return None
            if not accounts.verify_password(acct["pw_hash"], password):
                return None
            token, _ = accounts.create_session(conn, acct["id"], ua, ip)
            conn.execute("UPDATE account SET last_login = now() WHERE id = %s", (acct["id"],))
            conn.commit()
            return {"account": accounts.public(acct), "family": accounts.family_brief(conn, acct["id"]),
                    "token": token}

    got = await run_in_threadpool(go)
    if got is None:
        _fail(*keys)
        raise HTTPException(401, "wrong email or password")
    _clear(*keys)
    event("account", step="signin", account=got["account"]["id"], ip=ip)
    resp = _json({"ok": True, "legacy": False, "needs_setup": False, "account": got["account"],
                  "family": got["family"]})
    _set_cookie(resp, got["token"], request)
    return resp


@router.post("/logout")
async def logout(request: Request):
    write_guard(request)
    acct = getattr(request.state, "account", None)
    sid = getattr(request.state, "session_id", None)
    if acct and sid:
        await run_in_threadpool(_revoke_one, acct["id"], sid)
    resp = Response(status_code=204)
    _clear_cookie(resp)
    return resp


@router.post("/logout-all")
async def logout_all(request: Request):
    """Sign out everywhere: revoke every session of this account, including this one."""
    write_guard(request)
    acct = getattr(request.state, "account", None)
    if acct is None:
        if not getattr(request.state, "legacy", False):
            raise HTTPException(401, "sign in first")
    else:
        n = await run_in_threadpool(_revoke_all, acct["id"])
        event("account", step="signout-all", account=acct["id"], revoked=n)
    resp = Response(status_code=204)
    _clear_cookie(resp)
    return resp


def _revoke_one(account_id: int, session_id: int) -> bool:
    with db.pool().connection() as conn:
        return accounts.revoke_session(conn, account_id, session_id)


def _revoke_all(account_id: int, except_id: int | None = None) -> int:
    with db.pool().connection() as conn:
        return accounts.revoke_all_sessions(conn, account_id, except_id)


# ------------------------------------------------------------- me
@router.get("/me")
def me(request: Request):
    """Who this session belongs to, their household, and this session (the Account settings section)."""
    m = mode()
    if m == "off":
        return {"mode": "off", "legacy": False, "needs_setup": False, "account": None, "family": None,
                "session": None}
    acct = getattr(request.state, "account", None)
    if acct is None:
        if getattr(request.state, "legacy", False):
            return {"mode": m, "legacy": True, "needs_setup": True, "account": None, "family": None,
                    "session": None}
        raise HTTPException(401, "sign in first")
    with db.pool().connection() as conn:
        full = accounts.get_account(conn, acct["id"]) or acct
        fam = accounts.family_for(conn, acct["id"])
        sess = accounts.get_session(conn, request.state.session_id, acct["id"]) if request.state.session_id else None
    return {"mode": m, "legacy": False, "needs_setup": False, "account": full, "family": fam, "session": sess}


@router.post("/me")
async def update_me(request: Request):
    """{name}: change the display name."""
    write_guard(request)
    acct = _account(request)
    body = await json_body(request)
    row = await run_in_threadpool(lambda: _update_me(acct["id"], body.get("name")))
    event("account", step="updated", account=acct["id"])
    return {"account": row}


def _update_me(account_id: int, name) -> dict:
    with db.pool().connection() as conn:
        return accounts.update_account(conn, account_id, name)


@router.post("/password")
async def change_password(request: Request):
    """{current, new}: change your password; every other device is signed out."""
    write_guard(request)
    acct = _account(request)
    body = await json_body(request)
    sid = request.state.session_id

    def go():
        with db.pool().connection() as conn:
            ok = accounts.change_password(conn, acct["id"], str(body.get("current") or ""),
                                          str(body.get("new") or ""))
            if not ok:
                return None
            return accounts.revoke_all_sessions(conn, acct["id"], except_id=sid)

    revoked = await run_in_threadpool(go)
    if revoked is None:
        raise HTTPException(403, "the current password is wrong")
    event("account", step="password-changed", account=acct["id"], revoked=revoked)
    return {"ok": True, "changed": True, "revoked": revoked}


@router.delete("/me")
async def delete_me(request: Request):
    """{password}: delete your own account. The owner hands the household to the next member."""
    write_guard(request)
    acct = _account(request)
    body = await json_body(request)
    email = acct["email"].lower()

    def go():
        with db.pool().connection() as conn:
            row = accounts.account_for_login(conn, email)
            if row is None or not accounts.verify_password(row["pw_hash"], str(body.get("password") or "")):
                return None
            return accounts.delete_account(conn, acct["id"])

    result = await run_in_threadpool(go)
    if result is None:
        raise HTTPException(403, "the password is wrong")
    _invalidate()
    event("account", step="deleted", account=acct["id"], handed_to=result.get("owner_handed_to"))
    resp = _json({"ok": True, "deleted": result["deleted"], "owner_handed_to": result["owner_handed_to"]}, 200)
    _clear_cookie(resp)
    return resp


# ------------------------------------------------------------- sessions (devices)
@router.get("/sessions")
def sessions(request: Request):
    """This account's live sessions, newest first; `current` marks the one making the request."""
    acct = _account(request)
    with db.pool().connection() as conn:
        rows = accounts.list_sessions(conn, acct["id"], request.state.session_id)
    return {"sessions": rows, "cookie": COOKIE}


@router.delete("/sessions")
async def revoke_all_sessions(request: Request):
    """Sign out everywhere from the device list (same effect as /logout-all)."""
    _delete_guard(request)
    acct = _account(request)
    n = await run_in_threadpool(_revoke_all, acct["id"])
    event("account", step="signout-all", account=acct["id"], revoked=n)
    resp = Response(status_code=204)
    _clear_cookie(resp)
    return resp


@router.delete("/sessions/{sid}")
async def revoke_session(sid: int, request: Request):
    """Revoke one device's session. Revoking the current one also clears the cookie."""
    _delete_guard(request)
    acct = _account(request)
    ok = await run_in_threadpool(_revoke_one, acct["id"], sid)
    if not ok:
        raise HTTPException(404, "no such session")
    event("account", step="session-revoked", account=acct["id"], session=sid)
    if sid == request.state.session_id:
        resp = Response(status_code=204)
        _clear_cookie(resp)
        return resp
    return Response(status_code=204)


# ------------------------------------------------------------- registration with an invite
@router.post("/join")
async def join(request: Request):
    """{code, email, password, name?}: a new person joins the household with an invite code and is signed in."""
    write_guard(request)
    body = await json_body(request)
    ua, ip = request.headers.get("user-agent"), _ip(request)

    def go():
        with db.pool().connection() as conn:
            acct, fam = accounts.register_with_invite(conn, str(body.get("code") or ""), str(body.get("email") or ""),
                                                      str(body.get("password") or ""), body.get("name"))
            token, _ = accounts.create_session(conn, acct["id"], ua, ip)
            return acct, fam, token

    acct, fam, token = await run_in_threadpool(go)
    _invalidate()
    event("account", step="joined", account=acct["id"], role=acct["role"])
    resp = _json({"ok": True, "legacy": False, "needs_setup": False, "account": acct, "family": fam}, 201)
    _set_cookie(resp, token, request)
    return resp


# ------------------------------------------------------------- household
@family_router.get("/people")
def people(request: Request):
    """The People menu: each household member with initials, colour, sharing state, whether they have fixes and (only
    when the viewer may see their raw fixes) their last point. `me` is the viewer, `everyone` the default filter."""
    if getattr(request.state, "account", None) is None:
        # nobody signed in (the login page, or a server behind its own proxy login): an empty household, not an error.
        # The nav calls this on every page, so a 401 here would be a red error in the console everywhere.
        return {"household": None, "me": None, "everyone": True, "people": []}
    acct = _account(request)
    with db.pool().connection() as conn:
        rows = accounts.people(conn, acct["id"])
        fam = accounts.family_brief(conn, acct["id"])
    household = {"id": fam["id"], "name": fam["name"], "role": fam["role"]} if fam else None
    return {"household": household, "me": acct["id"], "everyone": True, "people": rows}


@family_router.get("/family")
def get_family(request: Request):
    """The household and its members; `{"family": null}` when there is none (still 200)."""
    acct = _account(request)
    with db.pool().connection() as conn:
        return {"family": accounts.family_for(conn, acct["id"])}


@family_router.post("/family")
async def make_family(request: Request):
    """{name?}: the owner creates the household. 403 unless owner, 409 if already in one."""
    write_guard(request)
    acct = _account(request)
    body = await json_body(request)

    def go():
        with db.pool().connection() as conn:
            return accounts.create_family(conn, acct["id"], body.get("name"))

    fam = await run_in_threadpool(go)
    event("account", step="family-created", account=acct["id"], family=fam["id"])
    return _json({"family": fam}, 201)


@family_router.get("/family/invites")
def invites(request: Request):
    """Unused invite codes of the household (owner only)."""
    acct = _account(request)
    with db.pool().connection() as conn:
        return {"invites": accounts.list_invites(conn, acct["id"])}


@family_router.post("/family/invites")
async def make_invite(request: Request):
    """{role?: member|viewer, ttl_hours?: 1-720} -> {invite: {code, role, created_at, expires_at}}. Owner only."""
    write_guard(request)
    acct = _account(request)
    body = await json_body(request)

    def go():
        with db.pool().connection() as conn:
            return accounts.create_invite(conn, acct["id"], body.get("role") or "member", body.get("ttl_hours"))

    inv = await run_in_threadpool(go)
    event("account", step="invite-made", account=acct["id"], role=inv["role"])
    return _json({"invite": inv}, 201)


@family_router.delete("/family/invites/{code}")
async def cancel_invite(code: str, request: Request):
    _delete_guard(request)
    acct = _account(request)

    def go():
        with db.pool().connection() as conn:
            return accounts.revoke_invite(conn, acct["id"], code)

    await run_in_threadpool(go)
    event("account", step="invite-revoked", account=acct["id"])
    return Response(status_code=204)


@family_router.post("/family/join")
async def join_family(request: Request):
    """{code}: an existing signed-in account joins the household."""
    write_guard(request)
    acct = _account(request)
    body = await json_body(request)

    def go():
        with db.pool().connection() as conn:
            return accounts.join_family(conn, acct["id"], str(body.get("code") or ""))

    fam = await run_in_threadpool(go)
    event("account", step="family-joined", account=acct["id"], family=fam["id"])
    return {"family": fam}


@family_router.post("/family/leave")
async def leave_family(request: Request):
    """Leave the household. The owner hands it to the next member; the last member's household is deleted."""
    write_guard(request)
    acct = _account(request)

    def go():
        with db.pool().connection() as conn:
            return accounts.leave_family(conn, acct["id"])

    out = await run_in_threadpool(go)
    event("account", step="family-left", account=acct["id"], deleted=out["family_deleted"],
          handed_to=out["owner_handed_to"])
    return out


@family_router.post("/family/sharing")
async def sharing(request: Request):
    """{sharing: everything|stays_trips|nothing, until?: ISO time} for yourself (a viewer may change their own)."""
    write_guard(request)
    acct = _account(request)
    body = await json_body(request)

    def go():
        with db.pool().connection() as conn:
            return accounts.set_sharing(conn, acct["id"], body.get("sharing"), body.get("until"))

    out = await run_in_threadpool(go)
    event("account", step="sharing", account=acct["id"], sharing=out["sharing"])
    return out


@family_router.delete("/family/members/{aid}")
async def remove_member(aid: int, request: Request):
    """Owner only: remove somebody from the household (their account and history stay)."""
    _delete_guard(request)
    acct = _account(request)

    def go():
        with db.pool().connection() as conn:
            return accounts.remove_member(conn, acct["id"], aid)

    out = await run_in_threadpool(go)
    event("account", step="member-removed", account=acct["id"], removed=aid)
    return out


@family_router.post("/family/members/{aid}/role")
async def set_member_role(aid: int, request: Request):
    """Owner only: make a household member a viewer, or a viewer a member."""
    write_guard(request)
    acct = _account(request)
    body = await json_body(request)

    def go():
        with db.pool().connection() as conn:
            return accounts.set_member_role(conn, acct["id"], aid, body.get("role"))

    out = await run_in_threadpool(go)
    event("account", step="member-role", account=acct["id"], target=aid, role=out["role"])
    return out
