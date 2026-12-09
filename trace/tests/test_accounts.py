"""Accounts, sessions and the household (accounts.py, auth.py). Pure tests run anywhere; the rest need TRACE_TEST_DSN
(a throwaway PostGIS: the schema is dropped)."""
import hashlib
import importlib
import json
import os
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone

import pytest

DSN = os.environ.get("TRACE_TEST_DSN")
needs_db = pytest.mark.skipif(not DSN, reason="no TRACE_TEST_DSN")
os.environ.setdefault("TRACE_DSN", DSN or "postgresql://x@127.0.0.1:1/x")
H = {"X-Trace": "1", "Content-Type": "application/json"}
DEL = {"X-Trace": "1"}                      # DELETE writes carry no JSON body
OWNER = {"email": "owner@example.com", "password": "owner-pass-123", "name": "Owner"}


# ------------------------------------------------------------- pure ----
def test_password_hash_round_trip():
    from trace import accounts
    stored = accounts.hash_password("correct horse battery")
    assert accounts.verify_password(stored, "correct horse battery")
    assert not accounts.verify_password(stored, "correct horse batterY")
    assert not accounts.verify_password(stored, "")
    assert not accounts.verify_password(None, "x") and not accounts.verify_password("junk", "x")
    assert "correct horse battery" not in stored and stored.startswith("scrypt$")
    assert stored != accounts.hash_password("correct horse battery")       # a fresh salt every time
    algo, n, r, p, salt, digest = stored.split("$")
    assert (algo, int(n), int(r), int(p)) == ("scrypt", accounts.SCRYPT_N, accounts.SCRYPT_R, accounts.SCRYPT_P)
    assert len(accounts._unb64(salt)) == accounts.SALT_BYTES and len(accounts._unb64(digest)) == accounts.SCRYPT_DKLEN


def test_invite_codes_and_sharing_vocabulary():
    from trace import accounts
    codes = {accounts.make_invite_code() for _ in range(50)}
    assert len(codes) == 50 and all(len(c) >= 12 for c in codes)
    assert set(accounts.SHARING) == {"everything", "stays_trips", "nothing"}
    assert set(accounts.ROLES) == {"owner", "member", "viewer"}


def test_sharing_active_respects_expiry():
    from trace import accounts
    assert accounts.sharing_active("everything", None)
    assert not accounts.sharing_active("nothing", None)
    past = datetime.now(timezone.utc) - timedelta(minutes=1)
    future = datetime.now(timezone.utc) + timedelta(minutes=1)
    assert not accounts.sharing_active("stays_trips", past)
    assert accounts.sharing_active("stays_trips", future)


# ------------------------------------------------------------- server ----
@pytest.fixture()
def server(tmp_path, monkeypatch):
    """The app on a fresh schema, TRACE_AUTH on and no accounts yet (first-run setup is open)."""
    import psycopg
    with psycopg.connect(DSN) as c:
        c.execute("DROP SCHEMA public CASCADE; CREATE SCHEMA public;"); c.commit()
    from trace import app as appmod, auth, db, imports
    db._pool, db.DSN, auth._secret = None, DSN, None
    auth._invalidate()
    auth._fails.clear()
    imports.UPLOAD_DIR = str(tmp_path / "uploads")
    monkeypatch.setenv("TRACE_AUTH", "")
    monkeypatch.delenv("TRACE_PASSWORD", raising=False)
    importlib.reload(appmod)
    from fastapi.testclient import TestClient
    with TestClient(appmod.app) as c:
        yield c
    db._pool = None


@contextmanager
def fresh():
    """A second browser (its own cookie jar) against the same app."""
    from fastapi.testclient import TestClient
    from trace import app as appmod
    with TestClient(appmod.app) as c:
        yield c


def setup(client, **kw):
    body = {**OWNER, **kw}
    r = client.post("/api/auth/setup", content=json.dumps(body), headers=H)
    assert r.status_code == 201, r.text
    return r.json()


def login(client, email, password):
    return client.post("/api/auth/login", content=json.dumps({"email": email, "password": password}), headers=H)


def make_invite(client, role="member", ttl_hours=None):
    body = {"role": role}
    if ttl_hours is not None:
        body["ttl_hours"] = ttl_hours
    r = client.post("/api/family/invites", content=json.dumps(body), headers=H)
    assert r.status_code == 201, r.text
    return r.json()["invite"]


def db_rows(sql, params=()):
    import psycopg
    with psycopg.connect(DSN) as c:
        cur = c.execute(sql, params)
        return [dict(zip([d.name for d in cur.description], r)) for r in cur.fetchall()]


@needs_db
def test_first_run_setup_only_once(server):
    assert server.get("/api/config").status_code == 503                     # nothing to show yet, says why
    st = server.get("/api/auth/status").json()
    assert (st["mode"], st["signed_in"], st["needs_setup"], st["legacy"]) == ("unset", False, True, False)
    assert server.get("/api/auth/me").status_code == 401

    out = setup(server)
    assert out["account"]["role"] == "owner" and out["account"]["email"] == OWNER["email"]
    assert out["family"]["name"] == "Household" and out["family"]["member_count"] == 1
    assert out["family"]["members"][0]["role"] == "owner"
    assert server.get("/api/config").status_code == 200
    assert server.get("/api/day?date=2026-01-05").status_code == 200
    st = server.get("/api/auth/status").json()
    assert st["mode"] == "accounts" and st["signed_in"] and not st["needs_setup"]
    assert st["account"]["role"] == "owner"

    again = server.post("/api/auth/setup", content=json.dumps({**OWNER, "email": "second@example.com"}), headers=H)
    assert again.status_code == 409


@needs_db
def test_login_logout_and_wrong_password(server):
    setup(server)
    assert server.post("/api/auth/logout", content="{}", headers=H).status_code == 204
    assert server.get("/api/config").status_code == 401
    assert server.get("/api/auth/status").json()["signed_in"] is False

    assert login(server, OWNER["email"], "nope-nope-nope").status_code == 401
    r = login(server, OWNER["email"].upper(), OWNER["password"])          # email is case-insensitive
    assert r.status_code == 200 and r.json()["account"]["email"] == OWNER["email"]
    assert server.get("/api/config").status_code == 200
    me = server.get("/api/auth/me").json()
    assert me["account"]["role"] == "owner" and me["session"]["current"] is True
    assert me["family"]["member_count"] == 1 and me["family"]["members"][0]["sharing"] == "everything"

    assert server.post("/api/auth/logout", content="{}", headers=H).status_code == 204
    assert server.get("/api/config").status_code == 401


@needs_db
def test_session_token_stored_only_hashed(server):
    setup(server)
    token = server.cookies.get("trace_session")
    assert token and len(token) >= 40
    row = db_rows("SELECT token_hash, user_agent FROM session")
    assert len(row) == 1 and row[0]["token_hash"] == hashlib.sha256(token.encode()).hexdigest()
    assert token not in json.dumps(db_rows("SELECT row_to_json(s) FROM session s"))
    assert all(token != r["token_hash"] for r in row)


@needs_db
def test_session_revoke_kills_access(server):
    setup(server)
    with fresh() as other:
        assert login(other, OWNER["email"], OWNER["password"]).status_code == 200
        sessions = server.get("/api/auth/sessions").json()["sessions"]
        assert len(sessions) == 2 and sum(s["current"] for s in sessions) == 1
        current_id = next(s["id"] for s in sessions if s["current"])
        other_id = next(s["id"] for s in sessions if not s["current"])
        # a DELETE without the header a cross-site form cannot set is refused
        assert server.delete("/api/auth/sessions/%d" % other_id).status_code == 403
        assert other.get("/api/config").status_code == 200
        assert server.delete("/api/auth/sessions/%d" % other_id, headers=DEL).status_code == 204
        assert other.get("/api/config").status_code == 401
        assert server.get("/api/config").status_code == 200               # this device is untouched
        assert server.delete("/api/auth/sessions/%d" % other_id, headers=DEL).status_code == 404
        assert server.delete("/api/auth/sessions/999999", headers=DEL).status_code == 404
        # revoking the current session also clears the cookie
        assert server.delete("/api/auth/sessions/%d" % current_id, headers=DEL).status_code == 204
        assert server.get("/api/config").status_code == 401


@needs_db
def test_logout_all_signs_everywhere_out(server):
    setup(server)
    with fresh() as other:
        assert login(other, OWNER["email"], OWNER["password"]).status_code == 200
        assert server.post("/api/auth/logout-all", content="{}", headers=H).status_code == 204
        assert other.get("/api/config").status_code == 401
        assert server.get("/api/config").status_code == 401


@needs_db
def test_password_change_and_account_delete(server):
    setup(server)
    bad = server.post("/api/auth/password", content=json.dumps({"current": "wrong", "new": "new-pass-123"}),
                      headers=H)
    assert bad.status_code == 403
    ok = server.post("/api/auth/password", content=json.dumps({"current": OWNER["password"], "new": "new-pass-123"}),
                     headers=H)
    assert ok.status_code == 200 and ok.json()["changed"] is True
    server.post("/api/auth/logout", content="{}", headers=H)
    assert login(server, OWNER["email"], OWNER["password"]).status_code == 401
    assert login(server, OWNER["email"], "new-pass-123").status_code == 200

    assert server.request("DELETE", "/api/auth/me", content=json.dumps({"password": "wrong"}),
                          headers=H).status_code == 403
    gone = server.request("DELETE", "/api/auth/me", content=json.dumps({"password": "new-pass-123"}), headers=H)
    assert gone.status_code == 200
    assert db_rows("SELECT count(*) AS n FROM account")[0]["n"] == 0
    assert db_rows("SELECT count(*) AS n FROM session WHERE revoked_at IS NULL")[0]["n"] == 0
    assert server.get("/api/auth/status").json()["mode"] == "unset"
    assert server.get("/api/config").status_code == 503


@needs_db
def test_legacy_password_login_and_the_offer_to_create_the_owner(server, monkeypatch):
    monkeypatch.setenv("TRACE_PASSWORD", "correct horse")
    st = server.get("/api/auth/status").json()
    assert (st["mode"], st["needs_setup"]) == ("password", True)

    assert server.post("/api/auth/login", content=json.dumps({"password": "wrong"}), headers=H).status_code == 401
    r = server.post("/api/auth/login", content=json.dumps({"password": "correct horse"}), headers=H)
    assert r.status_code == 200 and r.json()["legacy"] is True and r.json()["needs_setup"] is True
    assert server.get("/api/config").status_code == 200                    # the old cookie still signs you in
    st = server.get("/api/auth/status").json()
    assert st["signed_in"] and st["legacy"] and st["needs_setup"]

    with fresh() as stranger:                                              # nobody can become owner without the password
        assert stranger.post("/api/auth/setup", content=json.dumps(OWNER), headers=H).status_code == 401
    out = setup(server)                                                    # the legacy sign-in turns into the owner
    assert out["account"]["role"] == "owner"
    st = server.get("/api/auth/status").json()
    assert st["mode"] == "accounts" and st["signed_in"] and not st["legacy"]

    # once an account exists the old password is gone, email + password is the way in
    assert server.post("/api/auth/login", content=json.dumps({"password": "correct horse"}), headers=H).status_code == 400
    assert login(server, OWNER["email"], OWNER["password"]).status_code == 200


@needs_db
def test_invites_are_single_use_and_expire(server):
    setup(server)
    code = make_invite(server)["code"]
    with fresh() as other:
        assert other.get("/api/family").status_code == 401                 # signed out: no household to read
        r = other.post("/api/auth/join", content=json.dumps({"code": code, "email": "one@example.com",
                                                             "password": "one-pass-123"}), headers=H)
        assert r.status_code == 201 and r.json()["account"]["role"] == "member"
        assert other.get("/api/family").json()["family"]["member_count"] == 2
    with fresh() as third:
        r = third.post("/api/auth/join", content=json.dumps({"code": code, "email": "two@example.com",
                                                             "password": "two-pass-123"}), headers=H)
        assert r.status_code == 410                                        # the code is spent

    expired = make_invite(server)["code"]
    import psycopg
    with psycopg.connect(DSN) as c:
        c.execute("UPDATE invite SET expires_at = now() - interval '1 hour' WHERE code = %s", (expired,))
        c.commit()
    with fresh() as fourth:
        r = fourth.post("/api/auth/join", content=json.dumps({"code": expired, "email": "three@example.com",
                                                              "password": "three-pass-123"}), headers=H)
        assert r.status_code == 410

    known = make_invite(server)["code"]
    assert server.delete("/api/family/invites/" + known, headers=DEL).status_code == 204
    with fresh() as fifth:
        r = fifth.post("/api/auth/join", content=json.dumps({"code": known, "email": "four@example.com",
                                                             "password": "four-pass-123"}), headers=H)
        assert r.status_code == 404
    with fresh() as sixth:
        r = sixth.post("/api/auth/join", content=json.dumps({"code": "nope", "email": "five@example.com",
                                                             "password": "five-pass-123"}), headers=H)
        assert r.status_code == 404


@needs_db
def test_viewer_cannot_write_but_can_manage_their_sharing(server):
    setup(server)
    viewer_code = make_invite(server, role="viewer")["code"]
    with fresh() as viewer:
        r = viewer.post("/api/auth/join", content=json.dumps({"code": viewer_code, "email": "viewer@example.com",
                                                              "password": "viewer-pass-123"}), headers=H)
        assert r.status_code == 201 and r.json()["account"]["role"] == "viewer"
        assert viewer.get("/api/config").status_code == 200
        assert viewer.get("/api/notes").status_code == 200
        assert viewer.get("/api/timeline?date=2026-01-05").status_code == 200
        assert viewer.post("/api/notes", content=json.dumps({"noted_at": "2026-01-05T10:00:00Z", "title": "x"}),
                           headers=H).status_code == 403
        assert viewer.post("/api/settings", content="{}", headers=H).status_code == 403
        assert viewer.post("/api/points/exclude", content="{}", headers=H).status_code == 403
        # a viewer is read-only for history, not for their own account and sharing
        assert viewer.post("/api/family/sharing", content=json.dumps({"sharing": "nothing"}), headers=H).status_code == 200
        assert viewer.post("/api/auth/logout", content="{}", headers=H).status_code == 204


@needs_db
def test_household_role_checks_on_management(server):
    owner = setup(server)["account"]
    member_code = make_invite(server)["code"]
    with fresh() as member:
        r = member.post("/api/auth/join", content=json.dumps({"code": member_code, "email": "member@example.com",
                                                              "password": "member-pass-123"}), headers=H)
        assert r.status_code == 201
        member_id = r.json()["account"]["id"]
        people = server.get("/api/people").json()
        assert people["household"]["name"] == "Household" and people["me"] == owner["id"]
        assert len(people["people"]) == 2
        assert {p["role"] for p in people["people"]} == {"owner", "member"}
        # the plain member may not manage the household
        assert member.post("/api/family/invites", content=json.dumps({"role": "member"}), headers=H).status_code == 403
        assert member.delete("/api/family/members/%d" % owner["id"], headers=DEL).status_code == 403
        assert member.post("/api/family/members/%d/role" % owner["id"], content=json.dumps({"role": "viewer"}),
                           headers=H).status_code == 403
        assert member.post("/api/family", content=json.dumps({"name": "Mine"}), headers=H).status_code == 403
        assert member.post("/api/family/leave", content="{}", headers=H).status_code == 200
        assert member.get("/api/family").json()["family"] is None

    fam = server.get("/api/family").json()["family"]
    assert fam["member_count"] == 1 and fam["members"][0]["role"] == "owner"
    assert server.get("/api/people").json()["people"][0]["id"] == owner["id"]

    # the owner can promote/demote a member and remove them again
    invite = make_invite(server)["code"]
    with fresh() as second:
        r = second.post("/api/auth/join", content=json.dumps({"code": invite, "email": "second@example.com",
                                                              "password": "second-pass-123"}), headers=H)
        second_id = r.json()["account"]["id"]
        assert server.post("/api/family/members/%d/role" % second_id, content=json.dumps({"role": "viewer"}),
                           headers=H).status_code == 200
        assert db_rows("SELECT role FROM account WHERE id = %s", (second_id,))[0]["role"] == "viewer"
        assert second.post("/api/notes", content=json.dumps({"noted_at": "2026-01-05T10:00:00Z"}),
                           headers=H).status_code == 403
        assert server.delete("/api/family/members/%d" % second_id, headers=DEL).status_code == 200
        assert second.get("/api/family").json()["family"] is None
        assert server.delete("/api/family/members/%d" % second_id, headers=DEL).status_code == 404
        assert server.delete("/api/family/members/%d" % owner["id"], headers=DEL).status_code == 400


@needs_db
def test_sharing_preference_and_leave_handover(server):
    owner = setup(server)["account"]
    code = make_invite(server)["code"]
    with fresh() as member:
        r = member.post("/api/auth/join", content=json.dumps({"code": code, "email": "member@example.com",
                                                              "password": "member-pass-123"}), headers=H)
        member_id = r.json()["account"]["id"]
        assert r.json()["family"]["members"][1]["sharing"] == "nothing"    # nothing is shared until turned on

        r = member.post("/api/family/sharing", content=json.dumps({"sharing": "stays_trips"}), headers=H)
        assert r.status_code == 200 and r.json()["sharing"] == "stays_trips" and r.json()["sharing_active"] is True
        fam = member.get("/api/family").json()["family"]
        assert fam["sharing"] == "stays_trips"
        mine = next(m for m in fam["members"] if m["id"] == member_id)
        assert mine["sharing"] == "stays_trips" and mine["sharing_active"] is True

        until = (datetime.now(timezone.utc) + timedelta(days=2)).isoformat()
        r = member.post("/api/family/sharing", content=json.dumps({"sharing": "everything", "until": until}),
                        headers=H)
        assert r.status_code == 200 and r.json()["share_until"] is not None
        r = member.post("/api/family/sharing", content=json.dumps({"sharing": "nothing", "until": until}), headers=H)
        assert r.status_code == 200 and r.json()["share_until"] is None   # "nothing" has no window
        assert member.post("/api/family/sharing", content=json.dumps({"sharing": "sometimes"}),
                           headers=H).status_code == 400
        assert member.post("/api/family/sharing", content=json.dumps({"sharing": "everything", "until": "soon"}),
                           headers=H).status_code == 400
        past = (datetime.now(timezone.utc) - timedelta(hours=1)).isoformat()
        assert member.post("/api/family/sharing", content=json.dumps({"sharing": "everything", "until": past}),
                           headers=H).status_code == 400

        # the owner leaves: the household and its role go to the next member
        left = server.post("/api/family/leave", content="{}", headers=H)
        assert left.status_code == 200 and left.json()["owner_handed_to"] == member_id
        assert left.json()["family_deleted"] is False
        assert server.get("/api/family").json()["family"] is None
        st = server.get("/api/auth/status").json()
        assert st["account"]["role"] == "member"
        assert db_rows("SELECT role FROM account WHERE id = %s", (owner["id"],))[0]["role"] == "member"
        fam = member.get("/api/family").json()["family"]
        assert fam["role"] == "owner" and fam["member_count"] == 1
        gone = member.post("/api/family/leave", content="{}", headers=H)
        assert gone.status_code == 200 and gone.json()["family_deleted"] is True
        assert db_rows("SELECT count(*) AS n FROM family")[0]["n"] == 0


@needs_db
def test_login_is_throttled_per_email(server):
    setup(server)
    for _ in range(5):
        assert login(server, OWNER["email"], "wrong-pass-123").status_code == 401
    assert login(server, OWNER["email"], OWNER["password"]).status_code == 429
    # another email still gets a normal answer from the same address
    assert login(server, "other@example.com", "wrong-pass-123").status_code == 401


@needs_db
def test_member_can_be_removed_and_rejoin_the_household(server):
    setup(server)
    code = make_invite(server)["code"]
    with fresh() as member:
        assert member.post("/api/auth/join", content=json.dumps({"code": code, "email": "member@example.com",
                                                                 "password": "member-pass-123"}), headers=H).status_code == 201
    member_id = db_rows("SELECT id FROM account WHERE email = 'member@example.com'")[0]["id"]
    assert server.delete("/api/family/members/%d" % member_id, headers=DEL).status_code == 200
    # the account still exists and can be invited back
    assert db_rows("SELECT count(*) AS n FROM account WHERE id = %s", (member_id,))[0]["n"] == 1
    second = make_invite(server)["code"]
    with fresh() as again:
        assert login(again, "member@example.com", "member-pass-123").status_code == 200
        r = again.post("/api/family/join", content=json.dumps({"code": second}), headers=H)
        assert r.status_code == 200 and r.json()["family"]["member_count"] == 2


@needs_db
def test_duplicate_email_is_refused_and_the_invite_survives(server):
    setup(server)
    code = make_invite(server)["code"]
    with fresh() as other:
        r = other.post("/api/auth/join", content=json.dumps({"code": code, "email": OWNER["email"].upper(),
                                                             "password": "other-pass-123"}), headers=H)
        assert r.status_code == 409                                        # one email, one account
    with fresh() as ok:
        r = ok.post("/api/auth/join", content=json.dumps({"code": code, "email": "new@example.com",
                                                          "password": "new-pass-123"}), headers=H)
        assert r.status_code == 201                                        # the failed try did not spend the code


@needs_db
def test_device_list_sign_out_all(server):
    setup(server)
    with fresh() as other:
        assert login(other, OWNER["email"], OWNER["password"]).status_code == 200
        assert len(server.get("/api/auth/sessions").json()["sessions"]) == 2
        assert server.delete("/api/auth/sessions", headers=DEL).status_code == 204
        assert other.get("/api/config").status_code == 401
        assert server.get("/api/config").status_code == 401


def test_password_minimum_is_ten():
    from trace import accounts
    assert accounts.PASSWORD_MIN == 10
    for n in range(1, 10):
        with pytest.raises(Exception):
            accounts.check_password("x" * n)
    assert accounts.check_password("x" * 10) == "x" * 10
    from trace import jobs
    assert jobs.password_min() == 10          # /api/about answers the same number the validator enforces
