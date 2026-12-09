"""Per-member attribution and household sharing (task-5). Needs TRACE_TEST_DSN: the schema is dropped and rebuilt.

The single-owner path is the invariant: with one account every read is the same as before accounts existed, and the
derived layers/matches are untouched (they are not partitioned by owner: filtering happens at the API boundary).
"""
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
DEL = {"X-Trace": "1"}
OWNER = {"email": "owner@example.com", "password": "owner-pass-1234", "name": "Owner"}
MEMBER = {"email": "member@example.com", "password": "member-pass-1234", "name": "Member Person"}


@pytest.fixture()
def server(tmp_path, monkeypatch):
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
def browser():
    """A second browser (its own cookie jar) against the same app and database."""
    from fastapi.testclient import TestClient
    from trace import app as appmod
    with TestClient(appmod.app) as c:
        yield c


def setup(client, body=None):
    r = client.post("/api/auth/setup", content=json.dumps(body or OWNER), headers=H)
    assert r.status_code == 201, r.text
    return r.json()


def invite(client, role="member"):
    r = client.post("/api/family/invites", content=json.dumps({"role": role}), headers=H)
    assert r.status_code == 201, r.text
    return r.json()["invite"]["code"]


def join(client, code, body=None):
    r = client.post("/api/auth/join", content=json.dumps({"code": code, **(body or MEMBER)}), headers=H)
    assert r.status_code == 201, r.text
    return r.json()["account"]


def upload_key(client, device):
    r = client.post("/api/devices/keys", content=json.dumps({"label": device, "device": device}), headers=H)
    assert r.status_code == 201, r.text
    return r.json()["key"]


def upload_overland(client, key, lat, lon, ts):
    body = {"locations": [{"type": "Feature", "geometry": {"type": "Point", "coordinates": [lon, lat]},
                           "properties": {"timestamp": ts, "horizontal_accuracy": 5}}]}
    r = client.post("/api/v1/overland/batches?api_key=" + key, json=body)
    assert r.status_code == 200, r.text


def share(client, sharing, until=None):
    r = client.post("/api/family/sharing", content=json.dumps({"sharing": sharing, "until": until}), headers=H)
    assert r.status_code == 200, r.text
    return r.json()


def db_rows(sql, params=()):
    import psycopg
    with psycopg.connect(DSN) as c:
        cur = c.execute(sql, params)
        return [dict(zip([d.name for d in cur.description], r)) for r in cur.fetchall()]


def db_exec(sql, params=()):
    import psycopg
    with psycopg.connect(DSN) as c:
        c.execute(sql, params)
        c.commit()


@needs_db
def test_two_members_are_separated_by_sharing(server):
    owner = setup(server)["account"]
    oid = owner["id"]
    with browser() as member:
        member_acct = join(member, invite(server))
        mid = member_acct["id"]
        upload_overland(server, upload_key(server, "phone-owner"), 52.1, 4.1, "2026-01-05T09:00:00Z")
        upload_overland(member, upload_key(member, "phone-member"), 48.8, 2.3, "2026-01-05T10:00:00Z")

        # the phone app path: the member approves their own phone, its batch belongs to them
        tok = "t" * 43
        th = hashlib.sha256(tok.encode()).hexdigest()
        rid = member.post("/api/app/hello", json={"token_sha256": th, "profile": 0, "model": "Member Phone"}).json()["request_id"]
        assert member.post("/api/devices/pair/" + rid, content=json.dumps({"decision": "approved", "device": "phone-member-app"}),
                           headers=H).status_code == 200
        batch = member.post("/api/app/batch", headers={"Authorization": "Bearer " + tok},
                            json={"fixes": [{"seq": 1, "ts": "2026-01-05T11:00:00Z", "lat": 51.5, "lon": -0.1}]})
        assert batch.status_code == 200

        # every ingest path recorded whose it is
        owned = {r["owner_id"]: r["n"] for r in db_rows(
            "SELECT owner_id, count(*) AS n FROM fix GROUP BY owner_id ORDER BY owner_id")}
        assert owned == {oid: 1, mid: 2}, owned
        devices = {r["slug"]: r["owner_id"] for r in db_rows("SELECT slug, owner_id FROM device")}
        assert devices == {"phone-owner": oid, "phone-member": mid, "phone-member-app": mid}, devices

        # the member shares nothing by default: the owner sees only himself, the member sees what the owner shares
        assert server.get("/api/points").json()["total"] == 1
        assert member.get("/api/points").json()["total"] == 3
        assert server.get("/api/day?date=2026-01-05").json()["fixes"][0]["slug"] == "phone-owner"

        # asking for a person who does not share raw fixes is refused, never silently answered with other data
        assert server.get("/api/points?owner=%d" % mid).status_code == 403
        assert server.get("/api/day?date=2026-01-05&owner=%d" % mid).status_code == 403
        assert server.get("/api/points?owner=999999").status_code == 404
        assert server.get("/api/points?owner=nonsense").status_code == 400
        assert server.get("/api/points?owner=all").json()["total"] == 1

        # when the member shares everything the owner sees both, and can ask for one of them
        share(member, "everything")
        assert server.get("/api/points").json()["total"] == 3
        assert server.get("/api/points?owner=all").json()["total"] == 3
        one = server.get("/api/points?owner=%d" % mid).json()
        assert one["total"] == 2
        assert server.get("/api/day?date=2026-01-05&owner=%d" % mid).json()["fixes"]
        assert member.get("/api/points?owner=%d" % oid).json()["total"] == 1
        tracks = server.get("/api/track?date=2026-01-05&owner=%d" % mid).json()["points"]
        assert tracks and all(p["device"] in ("phone-member", "phone-member-app") for p in tracks)

        people = server.get("/api/people").json()
        assert people["household"]["id"] and people["me"] == oid and people["everyone"] is True
        by_id = {p["id"]: p for p in people["people"]}
        assert by_id[oid]["role"] == "owner" and by_id[mid]["role"] == "member"
        assert by_id[mid]["shares_raw"] and by_id[mid]["shares_derived"]
        assert by_id[mid]["has_fixes"] and by_id[mid]["last_fix"]["lat"] == 51.5
        assert len(by_id[mid]["initial"]) == 2 and by_id[mid]["colour"].startswith("#")

        # nothing shared again: the owner's views are back to their own history
        share(member, "nothing")
        assert server.get("/api/points").json()["total"] == 1


@needs_db
def test_stays_only_hides_raw_fixes(server):
    setup(server)
    with browser() as member:
        mid = join(member, invite(server))["id"]
        upload_overland(server, upload_key(server, "phone-owner"), 52.1, 4.1, "2026-01-05T09:00:00Z")
        upload_overland(member, upload_key(member, "phone-member"), 48.8, 2.3, "2026-01-05T10:00:00Z")
        share(member, "stays_trips")

        # derived sharing is not raw sharing: the owner's fix endpoints exclude the member's fixes
        points = server.get("/api/points").json()
        assert points["total"] == 1 and points["points"][0]["device"] == "phone-owner"
        assert server.get("/api/day?date=2026-01-05").json()["fixes"][0]["slug"] == "phone-owner"
        assert server.get("/api/counts?start=2026-01-05T00:00:00Z&end=2026-01-06T00:00:00Z").json()[0]["device"] == "phone-owner"
        assert server.get("/api/points?owner=%d" % mid).status_code == 403
        raw = server.get("/api/export?start=2026-01-05&end=2026-01-05&format=csv&layer=raw").text
        assert "phone-owner" in raw and "phone-member" not in raw

        # the member still sees their own fixes (and the owner's, which the owner shares)
        assert member.get("/api/points").json()["total"] == 2

        people = {p["id"]: p for p in server.get("/api/people").json()["people"]}
        assert people[mid]["shares_raw"] is False and people[mid]["shares_derived"] is True
        assert people[mid]["has_fixes"] is True and people[mid]["last_fix"] is None
        assert people[mid]["sharing"] == "stays_trips" and people[mid]["sharing_active"] is True


@needs_db
def test_sharing_expiry_hides_everything(server):
    setup(server)
    with browser() as member:
        mid = join(member, invite(server))["id"]
        upload_overland(server, upload_key(server, "phone-owner"), 52.1, 4.1, "2026-01-05T09:00:00Z")
        upload_overland(member, upload_key(member, "phone-member"), 48.8, 2.3, "2026-01-05T10:00:00Z")
        until = (datetime.now(timezone.utc) + timedelta(days=1)).isoformat()
        out = share(member, "everything", until)
        assert out["sharing_active"] is True and out["share_until"] is not None
        assert server.get("/api/points").json()["total"] == 2

        # the window is the server's clock: a past expiry hides the member's history from the household at once
        db_exec("UPDATE family_member SET share_until = now() - interval '1 minute' WHERE account_id = %s", (mid,))
        assert server.get("/api/points").json()["total"] == 1
        assert server.get("/api/points?owner=%d" % mid).status_code == 403
        people = {p["id"]: p for p in server.get("/api/people").json()["people"]}
        assert people[mid]["sharing_active"] is False and people[mid]["shares_raw"] is False

        # their own history never disappears for them (they still see the owner's shared history too)
        assert member.get("/api/points").json()["total"] == 2

        past = (datetime.now(timezone.utc) - timedelta(hours=1)).isoformat()
        assert member.post("/api/family/sharing", content=json.dumps({"sharing": "everything", "until": past}),
                           headers=H).status_code == 400


@needs_db
def test_pre_account_history_is_claimed_once(server):
    from trace import db

    def fx(lat):
        return {"device_slug": "phone", "device_kind": "phone", "stream": "app", "ts": datetime(2026, 1, 5, 9, tzinfo=timezone.utc),
                "lat": lat, "lon": 4.89, "acc": 5, "alt": None, "vacc": None, "speed": None, "course": None,
                "battery": None, "battery_state": None, "source": "app", "origin_ref": None, "extra": None}
    with db.pool().connection() as conn:
        assert db.insert_fixes(conn, [fx(52.37), fx(52.38)]) == 2
    assert db_rows("SELECT count(*) AS n FROM fix WHERE owner_id IS NULL")[0]["n"] == 2

    out = setup(server)
    assert out["claimed"] == {"fixes": 2, "devices": 1, "keys": 0}
    assert db_rows("SELECT count(*) AS n FROM fix WHERE owner_id IS NULL")[0]["n"] == 0
    assert db_rows("SELECT count(*) AS n FROM device WHERE owner_id IS NULL")[0]["n"] == 0
    owner_id = out["account"]["id"]
    assert server.get("/api/day?date=2026-01-05").json()["fixes"][0]["slug"] == "phone"
    assert server.get("/api/day?date=2026-01-05&owner=%d" % owner_id).json()["fixes"]

    # a claim is one-way and idempotent: a second owner or startup can never move the history
    assert db_rows("SELECT count(*) AS n FROM fix WHERE owner_id <> %s", (owner_id,))[0]["n"] == 0
    with db.pool().connection() as conn:
        from trace import accounts
        assert accounts.claim_unowned(conn, owner_id) == {"fixes": 0, "devices": 0, "keys": 0}
    with browser():                       # a fresh startup (schema already applied) must not fail or write
        pass


@needs_db
def test_app_token_and_import_are_attributed(server):
    owner = setup(server)["account"]
    with browser() as member:
        mid = join(member, invite(server))["id"]
        # the app token approved by the member
        tok = "u" * 43
        th = hashlib.sha256(tok.encode()).hexdigest()
        rid = member.post("/api/app/hello", json={"token_sha256": th, "profile": 2}).json()["request_id"]
        assert member.post("/api/devices/pair/" + rid, content=json.dumps({"decision": "approved"}), headers=H).status_code == 200
        assert member.post("/api/app/batch", headers={"Authorization": "Bearer " + tok},
                           json={"fixes": [{"seq": 1, "ts": "2026-01-05T08:00:00Z", "lat": 51.0, "lon": 4.0}]}).status_code == 200
        # an import uploaded by the owner
        import subprocess
        import sys
        here = os.path.dirname(os.path.abspath(__file__))
        out = os.path.join(os.environ.get("PYTEST_TMP", "/var/tmp"), "trace-household-%d.gpx" % os.getpid())
        subprocess.run([sys.executable, os.path.join(here, "..", "tools", "sample_gpx.py"), out, "--days", "2"],
                       check=True, capture_output=True)
        with open(out, "rb") as fh:
            r = server.post("/api/imports", files={"file": ("sample.gpx", fh, "application/gpx+xml")}, headers={"X-Trace": "1"})
        assert r.status_code == 201 and r.json()["new"] > 100
        owners = {r["owner_id"]: r["n"] for r in db_rows("SELECT owner_id, count(*) AS n FROM fix GROUP BY owner_id")}
        assert owners[owner["id"]] == r.json()["new"]
        assert owners[mid] == 1
        assert db_rows("SELECT owner_id FROM device WHERE slug = 'import'")[0]["owner_id"] == owner["id"]
        assert db_rows("SELECT count(*) AS n FROM fix WHERE owner_id IS NULL")[0]["n"] == 0
        # a key made by the member is the member's, and uploads through it are too
        key = upload_key(member, "phone-member")
        assert db_rows("SELECT owner_id FROM upload_key WHERE device = 'phone-member'")[0]["owner_id"] == mid
        upload_overland(member, key, 48.9, 2.4, "2026-01-05T12:00:00Z")
        assert db_rows("SELECT count(*) AS n FROM fix WHERE owner_id = %s", (mid,))[0]["n"] == 2
        # another member cannot take over an existing device
        assert server.post("/api/devices/keys", content=json.dumps({"label": "x", "device": "phone-member"}),
                           headers=H).status_code == 403


@needs_db
def test_single_owner_history_is_unchanged(server):
    """One account: every fix is theirs, the filtered reads equal the unfiltered ones, and the pipeline (layers,
    names, matches) still produces what the legacy tests expect. Nothing is partitioned by owner."""
    import subprocess
    import sys
    from trace import app as appmod, db
    owner = setup(server)["account"]
    here = os.path.dirname(os.path.abspath(__file__))
    out = os.path.join(os.environ.get("PYTEST_TMP", "/var/tmp"), "trace-single-%d.gpx" % os.getpid())
    subprocess.run([sys.executable, os.path.join(here, "..", "tools", "sample_gpx.py"), out, "--days", "4"],
                   check=True, capture_output=True)
    with open(out, "rb") as fh:
        r = server.post("/api/imports", files={"file": ("sample.gpx", fh, "application/gpx+xml")}, headers={"X-Trace": "1"})
    assert r.status_code == 201 and r.json()["new"] > 1000
    with db.pool().connection() as conn:
        res = appmod.process(conn)
    assert res["names"]["home_found"] and res["match"]["failed"] == 0 and res["lines_added"] > 0
    assert db_rows("SELECT count(*) AS n FROM fix WHERE owner_id IS DISTINCT FROM %s", (owner["id"],))[0]["n"] == 0

    day = server.get("/api/day?date=2026-01-06").json()
    assert day["fixes"]
    assert server.get("/api/day?date=2026-01-06&owner=%d" % owner["id"]).json() == day
    assert server.get("/api/day?date=2026-01-06&owner=all").json() == day
    points = server.get("/api/points?limit=1000").json()
    assert points["total"] > 1000 and server.get("/api/points?limit=1000&owner=%d" % owner["id"]).json() == points
    track = server.get("/api/track?date=2026-01-06").json()
    assert server.get("/api/track?date=2026-01-06&owner=all").json() == track

    # the derived history is exactly the legacy shape: Home at both ends, Amsterdam stays named, recorded matches
    tl = server.get("/api/timeline?date=2026-01-06").json()["segments"]
    names = [s.get("name") for s in tl if s["kind"] == "stay"]
    assert names[0] == "Home" and names[-1] == "Home" and any(n and "Amsterdam ·" in n for n in names)
    m = server.get("/api/match?date=2026-01-06").json()
    assert m["engine"] == "recorded-1" and all(j["status"] == "raw" for j in m["journeys"])
    assert db_rows("SELECT count(*) AS n FROM layer_seg WHERE superseded_at IS NULL")[0]["n"] > 0
    assert db_rows("SELECT count(*) AS n FROM layer_match WHERE superseded_at IS NULL")[0]["n"] > 0


@needs_db
def test_people_is_empty_signed_out(server):
    r = server.get("/api/people")
    assert r.status_code == 200 and r.json() == {"household": None, "me": None, "everyone": True, "people": []}
    setup(server)
    one = server.get("/api/people").json()
    assert len(one["people"]) == 1 and one["people"][0]["shares_raw"] is True
    assert one["people"][0]["has_fixes"] is False and one["people"][0]["last_fix"] is None


@needs_db
def test_deleting_the_owner_leaves_history_claimable(server):
    """The reset path for a review/setup install: deleting the account must not be blocked by the append-only guard,
    and the history becomes claimable by the next owner (its fixes/devices lose their owner, nothing is lost)."""
    first = setup(server)["account"]
    upload_overland(server, upload_key(server, "phone-owner"), 52.1, 4.1, "2026-01-05T09:00:00Z")
    assert db_rows("SELECT count(*) AS n FROM fix WHERE owner_id = %s", (first["id"],))[0]["n"] == 1
    r = server.request("DELETE", "/api/auth/me", content=json.dumps({"password": OWNER["password"]}), headers=H)
    assert r.status_code == 200, r.text
    assert db_rows("SELECT count(*) AS n FROM account")[0]["n"] == 0
    assert db_rows("SELECT count(*) AS n FROM fix WHERE owner_id IS NULL")[0]["n"] == 1
    assert db_rows("SELECT count(*) AS n FROM device WHERE owner_id IS NULL")[0]["n"] == 1
    assert db_rows("SELECT count(*) AS n FROM family")[0]["n"] == 0
    assert server.get("/api/auth/status").json()["mode"] == "unset"

    # a new owner claims the history exactly as on a fresh install
    second = setup(server, {"email": "second@example.com", "password": "second-owner-pass", "name": "Second"})
    assert second["claimed"]["fixes"] == 1 and second["claimed"]["devices"] == 1
    assert db_rows("SELECT count(*) AS n FROM fix WHERE owner_id = %s", (second["account"]["id"],))[0]["n"] == 1
