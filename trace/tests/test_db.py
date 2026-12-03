"""Raw storage and the phone app protocol. Needs TRACE_TEST_DSN (a throwaway PostGIS: the schema is dropped)."""
import hashlib
import os

import pytest

DSN = os.environ.get("TRACE_TEST_DSN")
pytestmark = pytest.mark.skipif(not DSN, reason="no TRACE_TEST_DSN")
os.environ["TRACE_DSN"] = DSN or "postgresql://x@127.0.0.1:1/x"
os.environ["TRACE_EVENTS"] = ""
import psycopg  # noqa: E402
from trace import appapi, db, parse  # noqa: E402


@pytest.fixture()
def conn():
    with psycopg.connect(DSN) as c:
        c.execute("DROP SCHEMA public CASCADE; CREATE SCHEMA public;"); c.commit()
        db._pool = None
        db.DSN = DSN
        db.migrate(c)
        yield c


def fx(sec=0, dev="phone", lat=52.37):
    out = parse.overland({"locations": [{"type": "Feature", "geometry": {"coordinates": [4.89, lat]},
            "properties": {"timestamp": f"2026-01-05T10:00:{sec:02d}Z", "device_id": "ov"}}]})
    for f in out:
        f["device_slug"] = dev
    return out


def test_insert_and_dedupe(conn):
    assert db.insert_fixes(conn, fx(1) + fx(2)) == 2
    assert db.insert_fixes(conn, fx(1) + fx(3)) == 1          # exact re-send is skipped
    assert conn.execute("SELECT count(*) FROM dirty").fetchone()[0] == 2


def test_raw_is_append_only(conn):
    db.insert_fixes(conn, fx(1))
    for sql in ("UPDATE fix SET lat = 0", "DELETE FROM fix", "TRUNCATE fix"):
        with pytest.raises(psycopg.errors.RaiseException):
            conn.execute(sql)
        conn.rollback()
    assert conn.execute("SELECT count(*) FROM fix").fetchone()[0] == 1


def test_migrate_runs_the_schema_only_when_it_changed(conn):
    db.migrate(conn)
    db.migrate(conn)
    assert conn.execute("SELECT count(*) FROM schema_applied").fetchone()[0] == 1
    assert conn.execute("SELECT count(*) FROM pg_trigger WHERE tgname='fix_append_only'").fetchone()[0] == 1


def test_now_and_counts(conn):
    db.insert_fixes(conn, fx(1) + fx(5, "phone-10"))
    assert {d["slug"] for d in db.now_state(conn)} == {"phone", "phone-10"}
    from datetime import datetime, timezone
    c = db.counts(conn, datetime(2026, 1, 5, tzinfo=timezone.utc), datetime(2026, 1, 6, tzinfo=timezone.utc))
    assert sum(r["n"] for r in c) == 2


def test_upload_keys(conn):
    kh = hashlib.sha256(b"k" * 32).hexdigest()
    assert db.key_device(conn, kh) is None
    conn.execute("INSERT INTO upload_key(key_hash, label, device) VALUES (%s, 'Overland', 'phone-2')", (kh,)); conn.commit()
    assert db.key_device(conn, kh) == "phone-2"
    conn.execute("UPDATE upload_key SET revoked_at = now()"); conn.commit()
    assert db.key_device(conn, kh) is None


def test_app_pairing_approved_in_the_web_app_and_batch(conn):
    tok = "x" * 43
    th = hashlib.sha256(tok.encode()).hexdigest()
    r = appapi._hello({"token_sha256": th, "profile": 10, "model": "Example Phone", "app_version": "1.0"})
    assert r["status"] == "pending"
    assert appapi._hello({"token_sha256": th, "profile": 10})["request_id"] == r["request_id"]   # repeat hello = same request
    pend = appapi.pending()
    assert len(pend) == 1 and pend[0]["suggested_device"] == "phone-10" and pend[0]["model"] == "Example Phone"
    with pytest.raises(appapi.HTTPException) as e:
        appapi._batch(th, {"fixes": []})
    assert e.value.status_code == 403                                   # pending
    assert appapi.decide(r["request_id"], "approved", "my-phone")["device"] == "my-phone"
    assert appapi.decide(r["request_id"], "denied")["status"] == "approved"          # first decision sticks
    assert appapi.pending() == []
    assert appapi._status(th) == {"status": "approved", "device": "my-phone"}
    body = {"fixes": [{"seq": 1, "ts": "2026-01-05T09:00:00Z", "lat": 52.37, "lon": 4.89, "acc": 5, "state": "MOVING", "provider": "gps"},
                      {"seq": 2, "ts": "bad"}],
            "heartbeats": [{"seq": 3, "ts": "2026-01-05T09:15:00Z", "state": "STILL", "battery": 0.8}],
            "status": {"app_version": "1.0", "sensors": {"step_detector": True}}}
    assert appapi._batch(th, body) == {"acked_seq": 3}
    assert appapi._batch(th, body) == {"acked_seq": 3}                  # re-send: no duplicates
    assert conn.execute("SELECT count(*) FROM fix WHERE source='app'").fetchone()[0] == 1
    assert conn.execute("SELECT count(*) FROM heartbeat").fetchone()[0] == 1
    assert conn.execute("SELECT count(*) FROM app_status").fetchone()[0] == 1   # unchanged status not repeated
    # a reinstall approved onto the same device takes over; the old token stops working
    th2 = hashlib.sha256(b"y" * 43).hexdigest()
    r2 = appapi._hello({"token_sha256": th2, "profile": 10})
    appapi.decide(r2["request_id"], "approved", "my-phone")
    assert appapi._status(th)["status"] == "replaced"
    with pytest.raises(appapi.HTTPException) as e:
        appapi._batch(th, body)
    assert e.value.status_code == 401


def test_pairing_refusals(conn):
    with pytest.raises(appapi.HTTPException):
        appapi._hello({"token_sha256": "not-hex", "profile": 0})
    with pytest.raises(appapi.HTTPException):
        appapi._hello({"token_sha256": "a" * 64, "profile": "x"})
    r = appapi._hello({"token_sha256": "b" * 64, "profile": 0})
    with pytest.raises(appapi.HTTPException) as e:
        appapi.decide(r["request_id"], "approved", "Bad Name!")
    assert e.value.status_code == 400
    with pytest.raises(appapi.HTTPException) as e:
        appapi.decide("nope", "approved")
    assert e.value.status_code == 404
    with pytest.raises(appapi.HTTPException):
        appapi.decide(r["request_id"], "maybe")
    assert appapi.decide(r["request_id"], "denied")["status"] == "denied"
    assert appapi._status("b" * 64)["status"] == "denied"
