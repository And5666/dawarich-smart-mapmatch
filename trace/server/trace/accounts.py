"""Accounts, sign-in sessions and the household (family) for Trace.

A password is stored as an scrypt hash with a per-account salt (`scrypt$n$r$p$salt$hash`), never in clear, and is
compared in constant time. A session token is 32 random bytes; only its SHA-256 is in `session.token_hash`, so a
database copy cannot be replayed as a cookie. Roles: `owner` (everything), `member` (own history, may write) and
`viewer` (read only).

The household is one family per install, created by the owner. Other people join with a single-use invite code that
expires (TRACE_INVITE_HOURS, default 7 days). Each member's `sharing` says what the household may see: `everything`,
`stays_trips` (stays and trips only, no raw fixes) or `nothing`, optionally until a time. This module only stores and
validates that preference; the data layer that enforces it is a separate change.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import os
import re
import secrets
from datetime import datetime, timedelta, timezone

import psycopg
from fastapi import HTTPException

SCRYPT_N = 1 << 14                  # 16 MiB of memory per hash
SCRYPT_R = 8
SCRYPT_P = 1
SCRYPT_DKLEN = 64
SALT_BYTES = 16
PASSWORD_MIN = 10
MAX_PASSWORD = 200
SESSION_DAYS = max(1, int(os.environ.get("TRACE_SESSION_DAYS", "30")))
INVITE_HOURS = max(1, int(os.environ.get("TRACE_INVITE_HOURS", "168")))
ROLES = ("owner", "member", "viewer")
INVITE_ROLES = ("member", "viewer")          # an invite can make a member or a viewer, never a second owner
SHARING = ("everything", "stays_trips", "nothing")
SHARING_LABELS = {"everything": "Everything", "stays_trips": "Stays and trips only", "nothing": "Nothing"}
_EMAIL = re.compile(r"^[^@\s]{1,64}@[^@\s]{1,185}\.[^@\s]{1,63}$")
_seen = 300                                  # seconds between two `seen_at` writes for one session
_dummy: str | None = None


# ------------------------------------------------------------------ passwords
def _b64(raw: bytes) -> str:
    return base64.b64encode(raw).decode("ascii")


def _unb64(text: str) -> bytes:
    return base64.b64decode(text.encode("ascii"), validate=True)


def hash_password(password: str) -> str:
    """`scrypt$n$r$p$salt$hash`; a fresh random salt for every call, so two accounts with one password differ."""
    salt = secrets.token_bytes(SALT_BYTES)
    digest = hashlib.scrypt(password.encode("utf-8"), salt=salt, n=SCRYPT_N, r=SCRYPT_R, p=SCRYPT_P,
                            dklen=SCRYPT_DKLEN, maxmem=64 * 1024 * 1024)
    return "scrypt$%d$%d$%d$%s$%s" % (SCRYPT_N, SCRYPT_R, SCRYPT_P, _b64(salt), _b64(digest))


def verify_password(stored: str | None, password: str) -> bool:
    """True when `password` matches the stored hash. Anything malformed is a no, never an exception."""
    if not stored or not isinstance(password, str):
        return False
    try:
        algo, n, r, p, salt_b64, hash_b64 = stored.split("$")
        if algo != "scrypt":
            return False
        salt, want = _unb64(salt_b64), _unb64(hash_b64)
        got = hashlib.scrypt(password.encode("utf-8"), salt=salt, n=int(n), r=int(r), p=int(p),
                             dklen=len(want), maxmem=64 * 1024 * 1024)
    except (ValueError, TypeError):
        return False
    return hmac.compare_digest(got, want)


def dummy_verify(password: str) -> None:
    """Spend the same time as a real check when the email has no account (no timing oracle for who exists)."""
    global _dummy
    if _dummy is None:
        _dummy = hash_password(secrets.token_hex(16))
    verify_password(_dummy, password)


def normalize_email(email: str) -> str:
    e = str(email or "").strip().lower()
    if not _EMAIL.match(e):
        raise HTTPException(400, "enter an email address (like you@example.com)")
    return e


def clean_name(name) -> str | None:
    n = str(name or "").strip()
    return n[:80] or None


def check_password(password: str) -> str:
    p = password if isinstance(password, str) else ""
    if len(p) < PASSWORD_MIN:
        raise HTTPException(400, "the password must be at least %d characters" % PASSWORD_MIN)
    if len(p) > MAX_PASSWORD:
        raise HTTPException(400, "the password must be at most %d characters" % MAX_PASSWORD)
    return p


# ------------------------------------------------------------------ rows
def _one(conn, sql: str, params=()) -> dict | None:
    cur = conn.execute(sql, params)
    row = cur.fetchone()
    if row is None:
        return None
    return dict(zip([c.name for c in cur.description], row))


def _all(conn, sql: str, params=()) -> list[dict]:
    cur = conn.execute(sql, params)
    names = [c.name for c in cur.description]
    return [dict(zip(names, r)) for r in cur.fetchall()]


ACCOUNT_FIELDS = ("id", "email", "name", "role", "created_at", "last_login")


def public(account: dict) -> dict:
    return {k: account.get(k) for k in ACCOUNT_FIELDS}


# ------------------------------------------------------------------ accounts
def count_accounts(conn) -> int:
    return int(conn.execute("SELECT count(*) FROM account").fetchone()[0])


def get_account(conn, account_id: int) -> dict | None:
    return _one(conn, "SELECT %s FROM account WHERE id = %%s" % ", ".join(ACCOUNT_FIELDS), (account_id,))


def account_for_login(conn, email: str) -> dict | None:
    """The row the login check needs: public fields plus the stored hash (never given to the pages)."""
    return _one(conn, "SELECT %s, pw_hash FROM account WHERE email = %%s" % ", ".join(ACCOUNT_FIELDS),
                (str(email or "").strip().lower(),))


def _insert_account(conn, email: str, password: str, name: str | None, role: str) -> dict:
    return _one(conn, "INSERT INTO account(email, name, pw_hash, role) VALUES (%s, %s, %s, %s) "
                      "RETURNING " + ", ".join(ACCOUNT_FIELDS),
                (email, name, hash_password(password), role))


def create_account(conn, email: str, password: str, name=None, role: str = "member") -> dict:
    """Make an account. Only one `owner` can exist (the schema enforces it as well)."""
    email = normalize_email(email)
    password = check_password(password)
    name = clean_name(name)
    role = str(role or "member").strip().lower()
    if role not in ROLES:
        raise HTTPException(400, "the role must be owner, member or viewer")
    try:
        if role == "owner" and conn.execute("SELECT 1 FROM account WHERE role = 'owner'").fetchone():
            raise HTTPException(409, "this server already has an owner account")
        row = _insert_account(conn, email, password, name, role)
        conn.commit()
    except psycopg.errors.UniqueViolation as e:
        conn.rollback()
        if e.diag.constraint_name == "account_single_owner":
            raise HTTPException(409, "this server already has an owner account")
        raise HTTPException(409, "that email already has an account")
    return row


def update_account(conn, account_id: int, name=None) -> dict:
    row = _one(conn, "UPDATE account SET name = %s, updated_at = now() WHERE id = %s RETURNING "
                     + ", ".join(ACCOUNT_FIELDS), (clean_name(name), account_id))
    if row is None:
        conn.rollback()
        raise HTTPException(404, "no such account")
    conn.commit()
    return row


def change_password(conn, account_id: int, current: str, new: str) -> bool:
    """False when `current` is wrong. `new` is validated before anything is written."""
    row = conn.execute("SELECT pw_hash FROM account WHERE id = %s", (account_id,)).fetchone()
    if row is None:
        conn.rollback()
        raise HTTPException(404, "no such account")
    if not verify_password(row[0], current or ""):
        conn.rollback()
        return False
    new = check_password(new)
    conn.execute("UPDATE account SET pw_hash = %s, updated_at = now() WHERE id = %s", (hash_password(new), account_id))
    conn.commit()
    return True


def _handover(conn, family_id: int, old_owner_id: int) -> int | None:
    """Give the household to its earliest-joined other member. The old owner is demoted first (one owner at a time)."""
    row = conn.execute("SELECT account_id FROM family_member WHERE family_id = %s AND account_id <> %s "
                       "ORDER BY joined_at, account_id LIMIT 1", (family_id, old_owner_id)).fetchone()
    if row is None:
        return None
    heir = int(row[0])
    conn.execute("UPDATE account SET role = 'member', updated_at = now() WHERE id = %s", (old_owner_id,))
    conn.execute("UPDATE account SET role = 'owner', updated_at = now() WHERE id = %s", (heir,))
    return heir


def delete_account(conn, account_id: int) -> dict:
    """Delete an account, its sessions and its membership. An owner leaving a household hands it to another member;
    the last member's household goes with them."""
    acct = _one(conn, "SELECT id, role FROM account WHERE id = %s", (account_id,))
    if acct is None:
        conn.rollback()
        raise HTTPException(404, "no such account")
    heir = None
    membership_row = membership(conn, account_id)
    if acct["role"] == "owner" and membership_row is not None:
        other = conn.execute("SELECT 1 FROM family_member WHERE family_id = %s AND account_id <> %s LIMIT 1",
                             (membership_row["family_id"], account_id)).fetchone()
        if other:
            heir = _handover(conn, membership_row["family_id"], account_id)
        else:
            conn.execute("DELETE FROM family WHERE id = %s", (membership_row["family_id"],))
    conn.execute("DELETE FROM account WHERE id = %s", (account_id,))
    conn.commit()
    return {"deleted": account_id, "owner_handed_to": heir}


# ------------------------------------------------------------------ sessions
def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def create_session(conn, account_id: int, user_agent: str | None = None, ip: str | None = None,
                   days: int | None = None) -> tuple[str, dict]:
    """Returns (token, row). The token is only in the returned value and the browser cookie; the row has no token."""
    token = secrets.token_urlsafe(32)
    expires = datetime.now(timezone.utc) + timedelta(days=int(days or SESSION_DAYS))
    row = _one(conn, "INSERT INTO session(account_id, token_hash, expires_at, user_agent, ip) "
                     "VALUES (%s, %s, %s, %s, %s) RETURNING id, created_at, seen_at, expires_at",
               (account_id, token_hash(token), expires, str(user_agent or "")[:300] or None,
                str(ip or "")[:60] or None))
    conn.commit()
    return token, row


def resolve_session(conn, token: str | None) -> dict | None:
    """`{id, expires_at, account}` for a live token, else None. Touch `seen_at` at most every five minutes."""
    if not token:
        return None
    row = _one(conn, """SELECT s.id, s.expires_at, s.revoked_at, s.seen_at,
                               a.id AS account_id, a.email, a.name, a.role, a.created_at
                          FROM session s JOIN account a ON a.id = s.account_id
                         WHERE s.token_hash = %s""", (token_hash(token),))
    now = datetime.now(timezone.utc)
    if row is None or row["revoked_at"] is not None or row["expires_at"] <= now:
        return None
    if row["seen_at"] is None or (now - row["seen_at"]).total_seconds() > _seen:
        conn.execute("UPDATE session SET seen_at = now() WHERE id = %s", (row["id"],))
        conn.commit()
    return {"id": int(row["id"]), "expires_at": row["expires_at"],
            "account": {"id": int(row["account_id"]), "email": row["email"], "name": row["name"],
                        "role": row["role"], "created_at": row["created_at"]}}


def get_session(conn, session_id: int, account_id: int) -> dict | None:
    row = _one(conn, "SELECT id, created_at, seen_at, expires_at, user_agent, ip FROM session "
                     "WHERE id = %s AND account_id = %s", (session_id, account_id))
    if row is None:
        return None
    row["id"] = int(row["id"])
    row["current"] = True
    return row


def list_sessions(conn, account_id: int, current_id: int | None = None) -> list[dict]:
    """Live sessions of one account, newest first (the device list)."""
    rows = _all(conn, "SELECT id, created_at, seen_at, expires_at, user_agent, ip FROM session "
                      "WHERE account_id = %s AND revoked_at IS NULL ORDER BY created_at DESC", (account_id,))
    now = datetime.now(timezone.utc)
    return [{"id": int(r["id"]), "created_at": r["created_at"], "seen_at": r["seen_at"], "expires_at": r["expires_at"],
             "user_agent": r["user_agent"], "ip": r["ip"], "current": int(r["id"]) == current_id,
             "expired": r["expires_at"] <= now} for r in rows]


def revoke_session(conn, account_id: int, session_id: int) -> bool:
    n = conn.execute("UPDATE session SET revoked_at = now() WHERE id = %s AND account_id = %s AND revoked_at IS NULL",
                     (session_id, account_id)).rowcount
    conn.commit()
    return bool(n)


def revoke_all_sessions(conn, account_id: int, except_id: int | None = None) -> int:
    if except_id is None:
        n = conn.execute("UPDATE session SET revoked_at = now() WHERE account_id = %s AND revoked_at IS NULL",
                         (account_id,)).rowcount
    else:
        n = conn.execute("UPDATE session SET revoked_at = now() WHERE account_id = %s AND id <> %s "
                         "AND revoked_at IS NULL", (account_id, except_id)).rowcount
    conn.commit()
    return int(n)


# ------------------------------------------------------------------ household
def membership(conn, account_id: int) -> dict | None:
    return _one(conn, """SELECT m.family_id, m.sharing, m.share_until, m.joined_at, f.name AS family_name
                           FROM family_member m JOIN family f ON f.id = m.family_id
                          WHERE m.account_id = %s""", (account_id,))


def sharing_active(sharing: str, until) -> bool:
    if sharing not in ("everything", "stays_trips"):
        return False
    return until is None or until > datetime.now(timezone.utc)


def family_brief(conn, account_id: int) -> dict | None:
    """The household as one account sees it: its own role/sharing and the member count."""
    row = _one(conn, """SELECT f.id, f.name, f.created_at, a.role, m.sharing, m.share_until, m.joined_at,
                               (SELECT count(*) FROM family_member x WHERE x.family_id = f.id) AS members
                          FROM family_member m
                          JOIN family f ON f.id = m.family_id
                          JOIN account a ON a.id = m.account_id
                         WHERE m.account_id = %s""", (account_id,))
    if row is None:
        return None
    return {"id": int(row["id"]), "name": row["name"], "created_at": row["created_at"], "role": row["role"],
            "sharing": row["sharing"], "share_until": row["share_until"],
            "sharing_active": sharing_active(row["sharing"], row["share_until"]),
            "joined_at": row["joined_at"], "member_count": int(row["members"])}


def family_for(conn, account_id: int) -> dict | None:
    """The household with every member (what the Household settings section and the People menu need)."""
    fam = family_brief(conn, account_id)
    if fam is None:
        return None
    members = _all(conn, """SELECT a.id, a.email, a.name, a.role, m.sharing, m.share_until, m.joined_at
                              FROM family_member m JOIN account a ON a.id = m.account_id
                             WHERE m.family_id = %s ORDER BY m.joined_at, a.id""", (fam["id"],))
    for m in members:
        m["id"] = int(m["id"])
        m["sharing_active"] = sharing_active(m["sharing"], m["share_until"])
        m["sharing_label"] = SHARING_LABELS.get(m["sharing"], m["sharing"])
    fam["members"] = members
    fam["member_count"] = len(members)
    return fam


def require_owner(conn, account_id: int) -> dict:
    """The membership of an owner, else 404 (no household) / 403 (not the owner)."""
    me = membership(conn, account_id)
    if me is None:
        raise HTTPException(404, "you are not in a household yet")
    acct = conn.execute("SELECT role FROM account WHERE id = %s", (account_id,)).fetchone()
    if acct is None or acct[0] != "owner":
        raise HTTPException(403, "only the household owner can do that")
    return me


def create_family(conn, account_id: int, name=None) -> dict:
    """The owner's one household. The owner shares everything with the household by default; invitees share nothing."""
    acct = _one(conn, "SELECT id, role FROM account WHERE id = %s", (account_id,))
    if acct is None:
        conn.rollback()
        raise HTTPException(404, "no such account")
    if acct["role"] != "owner":
        raise HTTPException(403, "only the owner can create the household")
    if membership(conn, account_id) is not None:
        raise HTTPException(409, "you are already in a household")
    fname = (str(name or "").strip() or "Household")[:60]
    fam = _one(conn, "INSERT INTO family(name) VALUES (%s) RETURNING id, name, created_at", (fname,))
    conn.execute("INSERT INTO family_member(family_id, account_id, sharing) VALUES (%s, %s, 'everything')",
                 (fam["id"], account_id))
    conn.commit()
    return family_for(conn, account_id)


def make_invite_code() -> str:
    return secrets.token_urlsafe(12)         # 72 random bits, short enough to type


def create_invite(conn, account_id: int, role: str = "member", hours: int | None = None) -> dict:
    """A single-use code, valid for `hours` (1-720, default TRACE_INVITE_HOURS). Owner only."""
    me = require_owner(conn, account_id)
    role = str(role or "member").strip().lower()
    if role not in INVITE_ROLES:
        raise HTTPException(400, "an invite can make a member or a viewer")
    try:
        hours = int(hours or INVITE_HOURS)
    except (TypeError, ValueError):
        raise HTTPException(400, "the invite lifetime must be a number of hours")
    if not 1 <= hours <= 720:
        raise HTTPException(400, "the invite lifetime must be 1-720 hours")
    row = _one(conn, "INSERT INTO invite(code, family_id, created_by, role, expires_at) "
                     "VALUES (%s, %s, %s, %s, now() + make_interval(hours => %s)) "
                     "RETURNING code, role, created_at, expires_at",
               (make_invite_code(), me["family_id"], account_id, role, hours))
    conn.commit()
    return row


def list_invites(conn, account_id: int) -> list[dict]:
    me = require_owner(conn, account_id)
    return _all(conn, "SELECT code, role, created_at, expires_at FROM invite "
                      "WHERE family_id = %s AND used_at IS NULL AND expires_at > now() "
                      "ORDER BY created_at DESC", (me["family_id"],))


def revoke_invite(conn, account_id: int, code: str) -> bool:
    me = require_owner(conn, account_id)
    n = conn.execute("DELETE FROM invite WHERE code = %s AND family_id = %s AND used_at IS NULL",
                     (str(code or "").strip(), me["family_id"])).rowcount
    conn.commit()
    if not n:
        raise HTTPException(404, "no such invite")
    return True


def _claim_invite(conn, code: str) -> dict:
    """Lock and check a code (single use, TTL). Raises 404 (unknown) or 410 (used / expired)."""
    inv = _one(conn, "SELECT code, family_id, role, used_at, expires_at FROM invite WHERE code = %s FOR UPDATE",
               (str(code or "").strip(),))
    if inv is None:
        conn.rollback()
        raise HTTPException(404, "no such invite code")
    if inv["used_at"] is not None:
        conn.rollback()
        raise HTTPException(410, "that invite has already been used")
    if inv["expires_at"] <= datetime.now(timezone.utc):
        conn.rollback()
        raise HTTPException(410, "that invite has expired")
    return inv


def join_family(conn, account_id: int, code: str) -> dict:
    """An existing account joins a household with an invite code. Only the first use works."""
    inv = _claim_invite(conn, code)
    if membership(conn, account_id) is not None:
        conn.rollback()
        raise HTTPException(409, "you are already in a household")
    acct = _one(conn, "SELECT role FROM account WHERE id = %s", (account_id,))
    if acct is None:
        conn.rollback()
        raise HTTPException(401, "sign in first")
    if acct["role"] == "owner":
        conn.rollback()
        raise HTTPException(409, "the owner account already has its own household")
    conn.execute("UPDATE invite SET used_at = now(), used_by = %s WHERE code = %s", (account_id, inv["code"]))
    conn.execute("INSERT INTO family_member(family_id, account_id, sharing) VALUES (%s, %s, 'nothing')",
                 (inv["family_id"], account_id))
    conn.execute("UPDATE account SET role = %s, updated_at = now() WHERE id = %s", (inv["role"], account_id))
    conn.commit()
    return family_for(conn, account_id)


def register_with_invite(conn, code: str, email: str, password: str, name=None) -> tuple[dict, dict]:
    """A new person joins with an invite: the account is made with the invite's role and the code is spent."""
    email = normalize_email(email)
    password = check_password(password)
    name = clean_name(name)
    inv = _claim_invite(conn, code)
    try:
        acct = _insert_account(conn, email, password, name, inv["role"])
    except psycopg.errors.UniqueViolation:
        conn.rollback()
        raise HTTPException(409, "that email already has an account")
    conn.execute("INSERT INTO family_member(family_id, account_id, sharing) VALUES (%s, %s, 'nothing')",
                 (inv["family_id"], acct["id"]))
    conn.execute("UPDATE invite SET used_at = now(), used_by = %s WHERE code = %s", (acct["id"], inv["code"]))
    conn.commit()
    return acct, family_for(conn, acct["id"])


def leave_family(conn, account_id: int) -> dict:
    """Leave the household. The owner's role goes to the earliest-joined other member; the last member's household
    is deleted."""
    me = membership(conn, account_id)
    if me is None:
        conn.rollback()
        raise HTTPException(404, "you are not in a household yet")
    n = conn.execute("SELECT count(*) FROM family_member WHERE family_id = %s", (me["family_id"],)).fetchone()[0]
    if n <= 1:
        conn.execute("DELETE FROM family WHERE id = %s", (me["family_id"],))
        conn.commit()
        return {"left": True, "family_deleted": True, "owner_handed_to": None}
    role = conn.execute("SELECT role FROM account WHERE id = %s", (account_id,)).fetchone()[0]
    heir = _handover(conn, me["family_id"], account_id) if role == "owner" else None
    conn.execute("DELETE FROM family_member WHERE family_id = %s AND account_id = %s",
                 (me["family_id"], account_id))
    conn.commit()
    return {"left": True, "family_deleted": False, "owner_handed_to": heir}


def _when(value) -> datetime | None:
    if value in (None, ""):
        return None
    try:
        t = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        raise HTTPException(400, "the expiry must be a date and time (ISO 8601)")
    return t if t.tzinfo else t.replace(tzinfo=timezone.utc)


def set_sharing(conn, account_id: int, sharing: str, until=None) -> dict:
    """What the household may see of this member, and optionally until when."""
    sharing = str(sharing or "").strip().lower()
    if sharing not in SHARING:
        raise HTTPException(400, "sharing must be everything, stays_trips or nothing")
    until = _when(until)
    if sharing == "nothing":
        until = None                              # "nothing" has no window
    if until is not None and until <= datetime.now(timezone.utc):
        raise HTTPException(400, "the sharing expiry must be in the future")
    row = _one(conn, "UPDATE family_member SET sharing = %s, share_until = %s WHERE account_id = %s "
                     "RETURNING sharing, share_until", (sharing, until, account_id))
    if row is None:
        conn.rollback()
        raise HTTPException(404, "you are not in a household yet")
    conn.commit()
    return {"sharing": row["sharing"], "share_until": row["share_until"],
            "sharing_active": sharing_active(row["sharing"], row["share_until"])}


def remove_member(conn, owner_id: int, target_id: int) -> dict:
    me = require_owner(conn, owner_id)
    target_id = int(target_id)
    if target_id == int(owner_id):
        raise HTTPException(400, "the owner cannot be removed: leave the household instead")
    n = conn.execute("DELETE FROM family_member WHERE family_id = %s AND account_id = %s",
                     (me["family_id"], target_id)).rowcount
    conn.commit()
    if not n:
        raise HTTPException(404, "that account is not in your household")
    return {"removed": target_id}


def set_member_role(conn, owner_id: int, target_id: int, role: str) -> dict:
    """Owner-only: make a member a viewer or back. The owner's own role is changed by leaving, never here."""
    me = require_owner(conn, owner_id)
    role = str(role or "").strip().lower()
    if role not in INVITE_ROLES:
        raise HTTPException(400, "the role must be member or viewer")
    target_id = int(target_id)
    if target_id == int(owner_id):
        raise HTTPException(400, "the owner's role cannot be changed here")
    n = conn.execute("UPDATE account SET role = %s, updated_at = now() WHERE id = %s AND id IN "
                     "(SELECT account_id FROM family_member WHERE family_id = %s)",
                     (role, target_id, me["family_id"])).rowcount
    conn.commit()
    if not n:
        raise HTTPException(404, "that account is not in your household")
    return {"account_id": target_id, "role": role}


# ------------------------------------------------------------------ whose history
def claim_unowned(conn, owner_id: int) -> dict:
    """Give the install's pre-account history to its first owner: every fix, device and upload key that has no owner
    yet. Never moves a row that already has one, so it is safe to call again. One-way (see the trigger in schema.sql)."""
    n = conn.execute("UPDATE fix SET owner_id = %s WHERE owner_id IS NULL", (owner_id,)).rowcount
    d = conn.execute("UPDATE device SET owner_id = %s WHERE owner_id IS NULL", (owner_id,)).rowcount
    k = conn.execute("UPDATE upload_key SET owner_id = %s WHERE owner_id IS NULL", (owner_id,)).rowcount
    conn.execute("INSERT INTO job_state(k, v) VALUES ('owner_claim_done', to_jsonb(true)) ON CONFLICT (k) DO NOTHING")
    conn.commit()
    return {"fixes": int(n), "devices": int(d), "keys": int(k)}


VISIBILITY_KINDS = ("raw", "derived")


def _visible_others(conn, account_id: int, family_id: int, kind: str) -> dict[int, dict]:
    """The other members whose history this account may see for `kind`: raw needs `everything`, derived also accepts
    `stays_trips`; both need the sharing window to be running now."""
    rows = _all(conn, """SELECT a.id, a.role, m.sharing, m.share_until
                           FROM family_member m JOIN account a ON a.id = m.account_id
                          WHERE m.family_id = %s""", (family_id,))
    out = {}
    for r in rows:
        aid = int(r["id"])
        if aid == int(account_id):
            continue
        if not sharing_active(r["sharing"], r["share_until"]):
            continue
        if kind == "raw" and r["sharing"] != "everything":
            continue
        if kind == "derived" and r["sharing"] not in ("everything", "stays_trips"):
            continue
        out[aid] = r
    return out


def visibility(conn, account_id: int, kind: str = "raw", requested=None) -> dict:
    """Which owners this account may see, for `kind` = 'raw' (fixes) or 'derived' (stays and trips). The owner does
    NOT bypass a member's sharing: every rule is the member's own preference, checked against the clock here.

    `requested` is None (the default: me plus everyone who shares this kind), 'all' (the same set, named explicitly) or
    one person id. One person outside what the viewer may see is refused here, so an endpoint cannot be asked to
    return someone else's history by guessing an id. Unattributed rows (from before accounts) count only for the
    install owner."""
    kind = (kind or "raw").strip().lower()
    if kind not in VISIBILITY_KINDS:
        raise ValueError("visibility kind must be raw or derived")
    me = _one(conn, "SELECT id, role FROM account WHERE id = %s", (account_id,))
    if me is None:
        raise HTTPException(401, "sign in first")
    fam = family_brief(conn, account_id)
    owners = {int(account_id)}
    if fam is not None:
        owners.update(_visible_others(conn, account_id, fam["id"], kind).keys())
    default_request = requested is None or (isinstance(requested, str) and requested.strip() in ("", "all"))
    if isinstance(requested, str) and requested.strip() not in ("", "all"):
        text = requested.strip()
        try:
            want = int(text)
        except ValueError:
            raise HTTPException(400, "owner must be a person id or all")
    elif isinstance(requested, int) and not isinstance(requested, bool):
        want = int(requested)
    else:
        want = None
    if want is not None and not default_request:
        if want in owners:
            return {"owners": [want], "all": False, "requested": want,
                    "include_unowned": False}
        known = fam is not None and conn.execute(
            "SELECT 1 FROM family_member WHERE family_id = %s AND account_id = %s", (fam["id"], want)).fetchone()
        if known:
            raise HTTPException(403, "that person does not share %s with you" %
                                ("their raw fixes" if kind == "raw" else "their stays and trips"))
        raise HTTPException(404, "no such person in your household")
    return {"owners": sorted(owners), "all": True, "requested": None,
            "include_unowned": me["role"] == "owner"}


PEOPLE_COLOURS = ("#2f6ae0", "#e06d10", "#11926b", "#8a4bd6", "#d1435b", "#0f8ca8", "#8a6d3b", "#6a7f9a")


def initials(name, email) -> str:
    words = [w for w in str(name or "").replace(".", " ").split() if w]
    if len(words) >= 2:
        return (words[0][0] + words[1][0]).upper()
    if words:
        return words[0][0].upper()
    return str(email or "?")[:1].upper() or "?"


def colour_for(account_id: int) -> str:
    return PEOPLE_COLOURS[int(account_id) % len(PEOPLE_COLOURS)]


def people(conn, account_id: int) -> list[dict]:
    """The People menu: each household member with what the map needs to offer 'Everyone' and each person.

    `shares_raw` / `shares_derived` say what this viewer may see of that person; `last_fix` is only filled while the
    viewer may see their raw fixes (a member who shares stays-and-trips only does not hand out their last position).
    Presence (`has_fixes`) is always stated: it is what makes the person worth showing in the menu."""
    me = _one(conn, "SELECT id, email, name, role FROM account WHERE id = %s", (account_id,))
    if me is None:
        raise HTTPException(401, "sign in first")
    fam = family_brief(conn, account_id)
    if fam is None:
        rows = [{"id": me["id"], "email": me["email"], "name": me["name"], "role": me["role"],
                 "sharing": "everything", "share_until": None, "joined_at": None}]
    else:
        rows = _all(conn, """SELECT a.id, a.email, a.name, a.role, m.sharing, m.share_until, m.joined_at
                               FROM family_member m JOIN account a ON a.id = m.account_id
                              WHERE m.family_id = %s ORDER BY m.joined_at, a.id""", (fam["id"],))
        for r in rows:
            r["id"] = int(r["id"])
    out = []
    for r in rows:
        aid = int(r["id"])
        mine = aid == int(account_id)
        active = sharing_active(r["sharing"], r["share_until"])
        shares_raw = mine or (active and r["sharing"] == "everything")
        shares_derived = mine or (active and r["sharing"] in ("everything", "stays_trips"))
        stats = _one(conn, """SELECT (SELECT count(*) FROM fix f WHERE f.owner_id = %s) AS n,
                                     lf.ts AS last_ts, lf.lat AS last_lat, lf.lon AS last_lon, ld.slug AS last_device
                                FROM (SELECT 1) one
                                LEFT JOIN LATERAL (SELECT ts, lat, lon, device_id FROM fix x
                                                    WHERE x.owner_id = %s ORDER BY x.ts DESC LIMIT 1) lf ON true
                                LEFT JOIN device ld ON ld.id = lf.device_id""", (aid, aid))
        n = int(stats["n"]) if stats else 0
        out.append({"id": aid, "name": r["name"], "email": r["email"], "role": r["role"],
                    "initial": initials(r["name"], r["email"]), "colour": colour_for(aid),
                    "sharing": r["sharing"], "share_until": r["share_until"],
                    "sharing_active": active, "shares_raw": shares_raw, "shares_derived": shares_derived,
                    "has_fixes": n > 0, "fix_count": n,
                    "last_fix": ({"ts": stats["last_ts"], "lat": stats["last_lat"], "lon": stats["last_lon"],
                                  "device": stats["last_device"]} if (shares_raw and stats and stats["last_ts"])
                                 else None)})
    return out
