"""The server as a whole: sign-in, uploads from other loggers (Overland, OwnTracks), pairing through the web app,
the web app and its files. Pure tests run anywhere; the rest need TRACE_TEST_DSN (the schema is dropped)."""
import hashlib
import json
import os

import pytest

DSN = os.environ.get("TRACE_TEST_DSN")
needs_db = pytest.mark.skipif(not DSN, reason="no TRACE_TEST_DSN")
os.environ.setdefault("TRACE_DSN", DSN or "postgresql://x@127.0.0.1:1/x")
H = {"X-Trace": "1", "Content-Type": "application/json"}


# ------------------------------------------------------------- pure ----
def test_session_cookie_signed_and_expires(monkeypatch):
    from trace import auth
    monkeypatch.setattr(auth, "_secret", b"s" * 32)
    c = auth.make_cookie(now=1000.0)
    assert auth.valid_cookie(c, now=1001.0)
    assert not auth.valid_cookie(c, now=1000.0 + auth.DAYS * 86400 + 1)           # expired
    raw = __import__("base64").urlsafe_b64decode(c).decode()
    forged = __import__("base64").urlsafe_b64encode(raw.replace("v1.", "v1.9", 1).encode()).decode()
    assert not auth.valid_cookie(forged, now=1001.0) and not auth.valid_cookie("junk") and not auth.valid_cookie(None)


def test_which_paths_need_a_session():
    from trace import auth
    assert auth.needs_session("/api/day") and auth.needs_session("/api/devices/keys")
    assert not auth.needs_session("/api/app/batch") and not auth.needs_session("/api/v1/overland/batches")
    assert not auth.needs_session("/api/auth/login") and not auth.needs_session("/") and not auth.needs_session("/healthz")


def test_origin_rule():
    from trace import guard
    assert guard.origin_ok("https://trace.example.org", "trace.example.org")
    assert guard.origin_ok("http://127.0.0.1:8095", "127.0.0.1:8095")
    assert not guard.origin_ok("https://evil.example", "trace.example.org")
    assert not guard.origin_ok("null", "trace.example.org")


def test_recorded_engine_without_valhalla():
    """No Valhalla: a journey is kept as recorded, one piece per speed leg (walk, then a ride)."""
    from trace import match
    pts, t = [], 0
    for k in range(60):                     # 10 min walking north at ~5 km/h
        pts.append({"lat": 52.36 + k * 0.0000125 * 10, "lon": 4.88, "timestamp": t}); t += 10
    for k in range(1, 60):                  # 10 min riding east at ~18 km/h
        pts.append({"lat": pts[59]["lat"], "lon": 4.88 + k * 0.00074, "timestamp": t}); t += 10
    res = match.compact(match.RecordedEngine.match_trip(pts))
    assert res["status"] == "raw" and [p["mode"] for p in res["result"]["pieces"]] == ["walk", "cycle"]
    assert all(p["kind"] == "recorded" for p in res["result"]["pieces"]) and res["km"] > 3


# ------------------------------------------------------------- server ----
@pytest.fixture()
def client(tmp_path, monkeypatch):
    import psycopg
    with psycopg.connect(DSN) as c:
        c.execute("DROP SCHEMA public CASCADE; CREATE SCHEMA public;"); c.commit()
    import importlib
    from trace import app as appmod, auth, db, imports
    db._pool, db.DSN, auth._secret = None, DSN, None
    auth._invalidate()                                                        # the account-count cache is per test
    imports.UPLOAD_DIR = str(tmp_path / "uploads")
    monkeypatch.setenv("TRACE_AUTH", "")
    monkeypatch.setenv("TRACE_PASSWORD", "correct horse")
    auth._fails.clear()
    importlib.reload(appmod)
    from fastapi.testclient import TestClient
    with TestClient(appmod.app) as c:
        yield c


def login(c, pw="correct horse"):
    return c.post("/api/auth/login", content=json.dumps({"password": pw}), headers=H)


@needs_db
def test_sign_in_guards_every_data_call(client, monkeypatch):
    assert client.get("/api/day?date=2026-01-05").status_code == 401
    assert client.get("/api/config").status_code == 401
    assert client.get("/healthz").json() == {"ok": True}
    assert client.get("/api/auth/status").json() == {"mode": "password", "signed_in": False, "needs_setup": True,
                                                     "legacy": False, "account": None, "family": None}
    assert login(client, "wrong").status_code == 401
    assert client.post("/api/auth/login", content=json.dumps({"password": "correct horse"}),
                       headers={"Content-Type": "application/json"}).status_code == 403     # no X-Trace header
    assert login(client).status_code == 200
    assert client.get("/api/day?date=2026-01-05").status_code == 200
    assert client.get("/api/config").json()["tz"] == os.environ["TRACE_TZ"]
    assert client.post("/api/auth/logout", content="{}", headers=H).status_code == 204
    client.cookies.clear()
    assert client.get("/api/day?date=2026-01-05").status_code == 401
    monkeypatch.delenv("TRACE_PASSWORD")
    assert client.get("/api/day?date=2026-01-05").status_code == 503          # not configured: says so, shows nothing


@needs_db
def test_password_guessing_is_slowed(client):
    for _ in range(10):
        assert login(client, "nope").status_code == 401
    assert login(client).status_code == 429


@needs_db
def test_upload_keys_overland_owntracks(client):
    login(client)
    r = client.post("/api/devices/keys", content=json.dumps({"label": "Overland", "device": "phone-2"}), headers=H)
    assert r.status_code == 201
    key = r.json()["key"]
    listed = client.get("/api/devices/keys").json()["keys"]
    assert len(listed) == 1 and key not in json.dumps(listed) and listed[0]["device"] == "phone-2"
    client.cookies.clear()                                                    # loggers have no session, only the key
    ov = {"locations": [{"type": "Feature", "geometry": {"type": "Point", "coordinates": [4.89, 52.37]},
                         "properties": {"timestamp": "2026-01-05T10:00:00Z", "horizontal_accuracy": 6}}]}
    assert client.post("/api/v1/overland/batches?api_key=" + key, json=ov).json() == {"result": "ok"}
    assert client.post("/api/v1/points", json=ov, headers={"Authorization": "Bearer " + key}).status_code == 200
    ot = {"_type": "location", "lat": 52.371, "lon": 4.891, "tst": 1767607260, "acc": 5}
    r = client.post("/api/v1/owntracks/points?api_key=" + key, json=ot)
    assert r.status_code == 200 and r.json() == []
    assert client.post("/api/v1/overland/batches?api_key=wrong", json=ov).status_code == 401
    assert client.post("/api/v1/overland/batches", json=ov).status_code == 401
    assert client.post("/api/v1/overland/batches?api_key=" + key, content=b"{}").status_code == 400
    login(client)
    devs = {d["slug"]: d for d in client.get("/api/devices").json()["devices"]}
    assert devs["phone-2"]["fixes"] == 2                                       # the re-sent Overland point is not doubled
    kid = listed[0]["id"]
    assert client.post("/api/devices/keys/%s/revoke" % kid, content="{}", headers=H).status_code == 200
    assert client.post("/api/v1/overland/batches?api_key=" + key, json=ov).status_code == 401


@needs_db
def test_pairing_through_the_web_app(client):
    tok = "t" * 43
    th = hashlib.sha256(tok.encode()).hexdigest()
    r = client.post("/api/app/hello", json={"token_sha256": th, "profile": 0, "model": "Example Phone", "app_version": "1.0"})
    assert r.json()["status"] == "pending"
    assert client.get("/api/devices/pending").status_code == 401               # approving needs the owner's session
    login(client)
    pend = client.get("/api/devices/pending").json()["requests"]
    assert len(pend) == 1 and pend[0]["suggested_device"] == "phone"
    bad = client.post("/api/devices/pair/" + pend[0]["id"], content=json.dumps({"decision": "approved"}),
                      headers={**H, "Origin": "https://evil.example"})
    assert bad.status_code == 403
    ok = client.post("/api/devices/pair/" + pend[0]["id"], content=json.dumps({"decision": "approved", "device": "phone"}),
                     headers={**H, "Origin": "http://testserver"})
    assert ok.status_code == 200 and ok.json()["device"] == "phone"
    auth = {"Authorization": "Bearer " + tok}
    assert client.get("/api/app/status", headers=auth).json() == {"status": "approved", "device": "phone"}
    b = client.post("/api/app/batch", headers=auth, json={"fixes": [{"seq": 1, "ts": "2026-01-05T09:00:00Z", "lat": 52.37, "lon": 4.89}]})
    assert b.json() == {"acked_seq": 1}
    assert [d for d in client.get("/api/devices").json()["devices"] if d["slug"] == "phone"][0]["paired"] is True
    assert client.post("/api/devices/phone/unpair", content="{}", headers=H).status_code == 200
    assert client.post("/api/app/batch", headers=auth, json={"fixes": []}).status_code == 401


@needs_db
def test_web_app_and_its_files_are_served(client):
    assert "<title>Trace</title>" in client.get("/").text
    assert "Sign in" in client.get("/login/").text
    assert client.get("/settings/").status_code == 200
    assert client.get("/theme.css").status_code == 200 and client.get("/shell/config.js").status_code == 200
    g = client.get("/lib/fonts/Noto Sans Regular/0-255.pbf")
    assert g.status_code == 200 and len(g.content) > 1000
    e = client.get("/lib/fonts/Noto Sans Regular/44032-44287.pbf")            # a range not shipped: empty, not 404
    assert e.status_code == 200 and e.content == b""
    r = client.get("/lib/fonts/..%2F..%2Fsecret/0-255.pbf")                     # no way out of the fonts folder
    assert r.status_code == 404 or r.content == b""
    assert client.get("/lib/maplibre-gl.js").status_code == 200              # from web/lib or the portal's vendor copy
    assert client.get("/basemap.pmtiles").status_code == 404                  # none configured


@needs_db
def test_background_pass_names_home_from_the_data(client):
    """A few synthetic days through the whole pipeline: layers, names (home found from nights), recorded lines, tiles."""
    import subprocess
    import sys
    from trace import app as appmod, db
    here = os.path.dirname(__file__)
    gpx = os.path.join(here, "..", "tools", "sample_gpx.py")
    out = os.path.join(os.environ.get("PYTEST_TMP", "/var/tmp"), "trace-test-sample-%d.gpx" % os.getpid())
    subprocess.run([sys.executable, gpx, out, "--days", "4"], check=True, capture_output=True)
    login(client)
    with open(out, "rb") as fh:
        r = client.post("/api/imports", files={"file": ("sample.gpx", fh, "application/gpx+xml")}, headers={"X-Trace": "1"})
    assert r.status_code == 201 and r.json()["fixes"] > 1000
    with db.pool().connection() as conn:
        res = appmod.process(conn)
    assert res["names"]["home_found"] and res["match"]["failed"] == 0 and res["lines_added"] > 0
    tl = client.get("/api/timeline?date=2026-01-06").json()["segments"]
    names = [s.get("name") for s in tl if s["kind"] == "stay"]
    assert names[0] == "Home" and names[-1] == "Home" and any(n and "Amsterdam ·" in n for n in names)
    m = client.get("/api/match?date=2026-01-06").json()
    assert m["engine"] == "recorded-1" and all(j["status"] == "raw" for j in m["journeys"])
