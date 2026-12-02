"""Portal tests against a fake Dawarich and a fake Valhalla (no network)."""
from __future__ import annotations

import pytest
from conftest import offset, track
from fake_dawarich import FakeDawarich

fastapi = pytest.importorskip("fastapi")
from fastapi.testclient import TestClient  # noqa: E402

from mapmatch.portal.app import create_app  # noqa: E402
from mapmatch.portal.config import Config  # noqa: E402

H = {"x-portal": "1"}
DRIVE = [(500, 0)] * 20
WALK = [(40, 0)] * 12
HOME = [(2, -2), (-2, 2)] * 40   # 40 min of jitter at home


def day(t0: int) -> list[dict]:
    """home -> walk + drive -> office -> drive home -> home."""
    home = track(HOME, t0=t0)
    out = track(WALK + DRIVE, start=(home[-1]["lat"], home[-1]["lon"]), t0=home[-1]["timestamp"] + 30)
    office = track(HOME, start=(out[-1]["lat"], out[-1]["lon"]), t0=out[-1]["timestamp"] + 30)
    back = track([(-500, 0)] * 20 + [(-40, 0)] * 12, start=(office[-1]["lat"], office[-1]["lon"]),
                 t0=office[-1]["timestamp"] + 30)
    home2 = track(HOME, start=(back[-1]["lat"], back[-1]["lon"]), t0=back[-1]["timestamp"] + 30)
    return home + out + office + back + home2


@pytest.fixture
def env(tmp_path, fake_valhalla):
    dw = FakeDawarich()
    dw.seed(day(1_780_000_000))
    cfg = Config(data_dir=tmp_path, base_path="/", dawarich_url="http://dawarich.test", scheduler=False,
                 admin_user="admin", admin_password="adminpass")
    app = create_app(cfg, transport=dw.transport, start_workers=False)
    client = TestClient(app)
    assert client.post("/api/login", json={"username": "admin", "password": "adminpass"}).status_code == 200
    assert client.post("/api/connect", json={"api_key": "secret"}, headers=H).status_code == 200
    jobs = app.state.portal.jobs
    return client, dw, jobs, app.state.portal.db


def run_job(client, jobs, kind, params=None):
    jid = client.post("/api/jobs", json={"kind": kind, "params": params or {}}, headers=H).json()["job"]
    jobs.run_pending()
    job = client.get(f"/api/jobs/{jid}").json()
    assert job["status"] == "done", job
    return job


def sync(client, jobs):
    """Sync (raw only), then map match everything pending."""
    run_job(client, jobs, "sync")
    return run_job(client, jobs, "rematch", {"scope": "pending"})


def archive_count(db) -> int:
    return db.one("SELECT COUNT(*) n FROM points")["n"]


def test_sync_only_stores_raw_points(env, fake_valhalla):
    client, dw, jobs, db = env
    run_job(client, jobs, "sync")
    assert archive_count(db) == len(dw.originals())
    assert not fake_valhalla.calls, "sync must not map match"
    trips = client.get("/api/trips").json()
    assert len(trips["trips"]) == 2 and trips["counts"] == {"new": 2, "push_original": 2}
    t = trips["trips"][0]
    assert t["modes"] == [] and t["km"] > 1
    assert [p["m"] for p in t["preview"]] == ["none"] and len(t["preview"][0]["c"]) >= 2   # one grey raw line
    d = client.get(f"/api/trips/{t['id']}").json()
    assert d["segments"] == [] and len(d["raw"]) == t["n_points"]
    assert client.post(f"/api/trips/{t['id']}/push", headers=H).status_code == 400   # nothing to push yet
    # Matching one trip on request.
    d = client.post(f"/api/trips/{t['id']}/recalculate", headers=H).json()
    assert d["segments"] and d["history"][0]["reason"] == "map match"


def test_sync_archives_and_finds_trips(env):
    client, dw, jobs, db = env
    before = dw.originals()
    sync(client, jobs)
    assert archive_count(db) == len(before)
    trips = client.get("/api/trips").json()["trips"]
    assert len(trips) == 2                       # the two drives; home/office are stays
    assert all(t["state"] == "matched" and t["closed"] for t in trips)
    assert all(t["push"] == "original" for t in trips)
    # Sync is idempotent.
    sync(client, jobs)
    assert archive_count(db) == len(before)
    assert len(client.get("/api/trips").json()["trips"]) == 2


def test_push_edit_push_revert_round_trip(env):
    client, dw, jobs, db = env
    originals = dw.originals()
    sync(client, jobs)
    n_archive = archive_count(db)
    listing = client.get("/api/trips").json()["trips"]
    trip = listing[-1]   # oldest first after reversing
    tid = trip["id"]
    # A push rewrites the trip and tidies the stops up to the next trip.
    nxt = min((t["start"] for t in listing if t["start"] > trip["end"]), default=trip["end"] + 6 * 3600)
    outside = {k for k in originals if not trip["start"] - 6 * 3600 <= k[0] < nxt}

    r = client.post(f"/api/trips/{tid}/push", headers=H)
    assert r.status_code == 200, r.text
    assert r.json()["trip"]["push"] == "pushed"
    assert dw.ours(), "matched points written"
    assert dw.originals() == outside, "only the trip window's originals are replaced"
    assert archive_count(db) == n_archive

    # Edit a segment's mode, then push again: the earlier matched points go.
    detail = client.get(f"/api/trips/{tid}").json()
    seg = next(s for s in detail["segments"] if s["mode"] == "drive")
    d2 = client.post(f"/api/trips/{tid}/segments/{seg['id']}/mode", json={"mode": "cycle"}, headers=H).json()
    assert d2["trip"]["push"] == "outdated"
    assert any(s["mode"] == "cycle" and s["forced"] for s in d2["segments"])
    first_push_ids = {p["id"] for p in dw.ours()}
    assert client.post(f"/api/trips/{tid}/push", headers=H).status_code == 200
    assert not first_push_ids & {p["id"] for p in dw.ours()}
    assert dw.originals() == outside

    # Revert restores exactly the original set.
    r = client.post(f"/api/trips/{tid}/revert", headers=H)
    assert r.status_code == 200, r.text
    assert not dw.ours()
    assert dw.originals() == originals
    assert archive_count(db) == n_archive
    # A sync after the revert does not double-archive the re-posted originals.
    sync(client, jobs)
    assert archive_count(db) == n_archive


def test_undo_and_recalculate(env):
    client, dw, jobs, db = env
    sync(client, jobs)
    tid = client.get("/api/trips").json()["trips"][0]["id"]
    seg = client.get(f"/api/trips/{tid}").json()["segments"][0]
    d = client.post(f"/api/trips/{tid}/segments/{seg['id']}/mode", json={"mode": "raw"}, headers=H).json()
    assert d["segments"][0]["mode"] == "raw" and d["trip"]["overrides"]
    d = client.post(f"/api/trips/{tid}/undo", headers=H).json()
    assert not d["trip"]["overrides"] and d["trip"]["version"] == 3
    d = client.post(f"/api/trips/{tid}/recalculate", headers=H).json()
    assert d["history"][0]["reason"] == "recalculate"


def test_split_keeps_two_segments(env):
    client, dw, jobs, db = env
    sync(client, jobs)
    tid = client.get("/api/trips").json()["trips"][0]["id"]
    seg = max(client.get(f"/api/trips/{tid}").json()["segments"], key=lambda s: s["t1"] - s["t0"])
    mid = (seg["t0"] + seg["t1"]) // 2
    d = client.post(f"/api/trips/{tid}/split", json={"ts": mid}, headers=H).json()
    halves = [s for s in d["segments"] if s["forced"]]
    assert len(halves) == 2 and halves[0]["mode"] == halves[1]["mode"]


def test_dry_run_changes_nothing(env, tmp_path):
    client, dw, jobs, db = env
    sync(client, jobs)
    jobs.cfg.push_dry_run = True
    before = {k: dict(v) for k, v in dw.points.items()}
    tid = client.get("/api/trips").json()["trips"][0]["id"]
    r = client.post(f"/api/trips/{tid}/push", headers=H).json()
    assert r["result"]["dry_run"] and r["result"]["posted"] > 0
    assert dw.points == before
    assert r["trip"]["push"] == "original"


def test_failed_post_is_repaired_from_the_archive(env, monkeypatch):
    client, dw, jobs, db = env
    monkeypatch.setattr("mapmatch.portal.push.time.sleep", lambda s: None)
    sync(client, jobs)
    originals = dw.originals()
    dw.fail_post = True
    tid = client.get("/api/trips").json()["trips"][0]["id"]
    assert client.post(f"/api/trips/{tid}/push", headers=H).status_code == 400
    assert client.get("/api/me").json()["dawarich_needs_repair"]
    dw.fail_post = False
    run_job(client, jobs, "repair")
    assert dw.originals() == originals and not dw.ours()
    assert not client.get("/api/me").json()["dawarich_needs_repair"]


def test_push_keeps_devices_so_tracks_do_not_bridge(env):
    """Matched points go on the device of the GPS they replace, and a revert puts
    every original back on its own device, so Dawarich's per-device tracks never
    join the fixes either side of a trip with a straight line."""
    client, dw, jobs, db = env
    devices = dw.devices()
    sync(client, jobs)
    tid = client.get("/api/trips").json()["trips"][-1]["id"]
    assert client.post(f"/api/trips/{tid}/push", headers=H).status_code == 200
    assert dw.ours() and {p["tracker_id"] for p in dw.points.values()} == {"phone"}
    assert client.post(f"/api/trips/{tid}/revert", headers=H).status_code == 200
    assert dw.devices() == devices


def test_hidden_anomalies_are_archived_and_cleared(env):
    """Dawarich hides points its anomaly filter flagged; they must still be
    archived and replaced, or they sit under the matched line as spikes."""
    client, dw, jobs, db = env
    sync(client, jobs)
    trip = client.get("/api/trips").json()["trips"][-1]
    mid = (trip["start"] + trip["end"]) // 2 + 1
    dw.seed([{"lat": 52.0, "lon": 1.0, "timestamp": mid}], anomaly=True)
    assert client.post(f"/api/trips/{trip['id']}/push", headers=H).status_code == 200
    assert not [p for p in dw.points.values() if p["timestamp"] == mid and p.get("ssid") != "mapmatch"]
    assert db.one("SELECT COUNT(*) n FROM points WHERE ts=?", (mid,))["n"] == 1


def test_late_point_marks_trip_dirty_and_rematches(env):
    client, dw, jobs, db = env
    sync(client, jobs)
    t = client.get("/api/trips").json()["trips"][-1]
    pts = client.get(f"/api/trips/{t['id']}").json()["raw"]
    a, b = pts[5], pts[6]
    dw.seed([{"lat": (a["lat"] + b["lat"]) / 2, "lon": (a["lon"] + b["lon"]) / 2,
              "timestamp": (a["timestamp"] + b["timestamp"]) // 2}])
    sync(client, jobs)
    t2 = next(x for x in client.get("/api/trips").json()["trips"] if x["id"] == t["id"])
    assert t2["version"] == t["version"] + 1 and not t2["dirty"]


def test_csv_import(tmp_path, fake_valhalla):
    dw = FakeDawarich()
    cfg = Config(data_dir=tmp_path, base_path="/mm", dawarich_url="http://x", scheduler=False,
                 admin_user="admin", admin_password="adminpass")
    app = create_app(cfg, transport=dw.transport, start_workers=False)
    c = TestClient(app)
    assert c.post("/mm/api/login", json={"username": "admin", "password": "adminpass"}).status_code == 200
    assert c.post("/mm/api/connect", json={"api_key": "secret"}, headers=H).status_code == 200
    rows = ["tracker_id,timestamp,lat,lon,accuracy,velocity,altitude"]
    rows += [f"phone,{p['timestamp']},{p['lat']},{p['lon']},8,," for p in day(1_780_000_000)]
    r = c.post("/mm/api/import/csv", files={"file": ("pts.csv", "\n".join(rows), "text/csv")}, headers=H)
    assert r.status_code == 200, r.text
    app.state.portal.jobs.run_pending()
    assert c.get(f"/mm/api/jobs/{r.json()['job']}").json()["status"] == "done"
    assert len(c.get("/mm/api/trips").json()["trips"]) == 2
    assert c.get("/mm/").status_code == 200


def test_auth_rules(env):
    client, dw, jobs, db = env
    assert client.put("/api/settings", json={"auto_push": True}).status_code == 403   # no X-Portal header
    assert client.get("/api/me").json()["name"] == "rider@example.com"   # named after the Dawarich user
    stranger = TestClient(client.app)
    assert stranger.get("/api/me").status_code == 401
    # A key alone is not a login any more.
    assert stranger.post("/api/connect", json={"api_key": "secret"}, headers=H).status_code == 401
    assert stranger.post("/api/login", json={"username": "admin", "password": "wrong"}).status_code == 401
    sync(client, jobs)
    tid = client.get("/api/trips").json()["trips"][0]["id"]
    again = TestClient(client.app)
    assert again.post("/api/login", json={"username": "admin", "password": "adminpass"}).status_code == 200
    assert again.get(f"/api/trips/{tid}").status_code == 200   # the same account, same trips


def test_gap_choice_is_per_trip(env, fake_valhalla):
    client, dw, jobs, db = env
    sync(client, jobs)
    trips = client.get("/api/trips").json()["trips"]
    a, b = trips[0], trips[1]
    assert a["gap_mode"] == "" and b["gap_mode"] == ""
    assert client.post(f"/api/trips/{a['id']}/push", headers=H).status_code == 200
    a = next(x for x in client.get("/api/trips").json()["trips"] if x["id"] == a["id"])
    assert a["push"] == "pushed"
    r = client.post(f"/api/trips/{a['id']}/gaps", json={"route": False}, headers=H)
    assert r.status_code == 200, r.text
    t = r.json()["trip"]
    assert t["gap_mode"] == "strict" and t["version"] == a["version"] + 1
    assert t["push"] == "outdated", "the route changed, so Dawarich is behind"
    other = next(x for x in client.get("/api/trips").json()["trips"] if x["id"] == b["id"])
    assert other["gap_mode"] == "" and other["version"] == b["version"], "only this trip changed"
    # Choosing again is one more change; null hands it back to the account setting.
    t = client.post(f"/api/trips/{a['id']}/gaps", json={"route": None}, headers=H).json()["trip"]
    assert t["gap_mode"] == "" and t["version"] == a["version"] + 2
    assert client.post(f"/api/trips/{a['id']}/gaps", json={"route": "yes"}, headers=H).status_code == 422


def test_keeping_gaps_changes_the_route(env, fake_valhalla):
    client, dw, jobs, db = env
    sync(client, jobs)
    tid = client.get("/api/trips").json()["trips"][0]["id"]
    # A fix in the middle of the trace that Valhalla cannot match breaks the
    # match into two pieces with recorded fixes between them: a real gap.
    fake_valhalla.unmatched = {5}
    filled = client.post(f"/api/trips/{tid}/gaps", json={"route": True}, headers=H).json()["trip"]["quality"]
    kept = client.post(f"/api/trips/{tid}/gaps", json={"route": False}, headers=H).json()["trip"]["quality"]
    assert kept["raw_frac"] > filled["raw_frac"], (filled, kept)
    assert filled["filled_frac"] > kept["filled_frac"], (filled, kept)


def test_each_gap_can_be_chosen_separately(env, fake_valhalla):
    client, dw, jobs, db = env
    sync(client, jobs)
    tid = client.get("/api/trips").json()["trips"][0]["id"]
    fake_valhalla.unmatched = {5, 12}          # two holes in the trace
    d = client.post(f"/api/trips/{tid}/recalculate", headers=H).json()
    holes = [p for s in d["segments"] for p in s["pieces"] if p.get("gap")]
    assert len(holes) >= 2, holes
    first = holes[0]["gap"]
    d = client.post(f"/api/trips/{tid}/gaps", json={"t0": first[0], "t1": first[1], "route": False},
                    headers=H).json()
    assert d["trip"]["keep_gaps"] == [first]
    kinds = {tuple(p["gap"]): p["kind"] for s in d["segments"] for p in s["pieces"] if p.get("gap")}
    assert kinds[tuple(first)] in ("raw", "straight"), "that hole keeps the recorded GPS"
    others = [k for g, k in kinds.items() if g != tuple(first)]
    assert "filled" in others, "the other holes still route"
    # Switching it back forgets the exception.
    d = client.post(f"/api/trips/{tid}/gaps", json={"t0": first[0], "t1": first[1], "route": True},
                    headers=H).json()
    assert d["trip"]["keep_gaps"] == []
    # "Route them all" clears any per-gap choices too.
    client.post(f"/api/trips/{tid}/gaps", json={"t0": first[0], "t1": first[1], "route": False}, headers=H)
    d = client.post(f"/api/trips/{tid}/gaps", json={"route": True}, headers=H).json()
    assert d["trip"]["keep_gaps"] == [] and d["trip"]["gap_mode"] == "fill"


def test_route_anyway_reaches_the_engine(env, fake_valhalla, monkeypatch):
    from mapmatch.portal import trips as T
    seen: dict = {}
    real = T.match_trip
    def spy(points, overrides=None, options=None):
        seen.clear()
        seen.update(options or {})
        return real(points, overrides=overrides, options=options)
    monkeypatch.setattr(T, "match_trip", spy)
    client, dw, jobs, db = env
    sync(client, jobs)
    tid = client.get("/api/trips").json()["trips"][0]["id"]
    d = client.get(f"/api/trips/{tid}").json()
    hole = next(p for s in d["segments"] for p in s["pieces"] if p.get("gap"))["gap"]
    # A gap on its own, past the gate.
    d = client.post(f"/api/trips/{tid}/gaps", json={"t0": hole[0], "t1": hole[1], "route": True, "force": True},
                    headers=H).json()
    assert d["trip"]["force_gaps"] == [hole]
    assert seen["force_gaps"] == [hole] and seen["force_route"] is False
    # The whole trip, past the gate.
    d = client.post(f"/api/trips/{tid}/gaps", json={"route": True, "force": True}, headers=H).json()
    assert d["trip"]["force_route"] is True
    assert seen["force_route"] is True and seen["force_gaps"] == []
    # Keeping them clears both overrides.
    d = client.post(f"/api/trips/{tid}/gaps", json={"route": False}, headers=H).json()
    assert d["trip"]["force_route"] is False and seen["force_route"] is False
    # And an automatic rematch without an override passes nothing on.
    client.post(f"/api/trips/{tid}/gaps", json={"route": True}, headers=H)
    assert seen["force_route"] is False


def test_accounts_are_made_by_admins(env):
    client, dw, jobs, db = env
    # Sign-up is off, so a stranger cannot register.
    assert client.get("/api/public").json()["signup"] is False
    stranger = TestClient(client.app)
    r = stranger.post("/api/register", json={"username": "someone", "password": "longenough"})
    assert r.status_code == 403
    # An admin makes the account, then it signs in and links its own key.
    r = client.post("/api/admin/users", json={"username": "sam", "password": "sams long password"}, headers=H)
    assert r.status_code == 200, r.text
    sam = TestClient(client.app)
    assert sam.post("/api/login", json={"username": "sam", "password": "sams long password"}).status_code == 200
    me = sam.get("/api/me").json()
    assert me["is_admin"] is False and me["dawarich_linked"] is False
    assert len(sam.get("/api/trips").json()["trips"]) == 0
    assert sam.post("/api/connect", json={"api_key": "secret"}, headers=H).status_code == 200
    assert sam.get("/api/me").json()["dawarich_linked"] is True
    # Admin keeps control: disable stops the sign-in dead.
    uid = next(u["id"] for u in client.get("/api/admin/site").json()["users"] if u["username"] == "sam")
    assert client.patch(f"/api/admin/users/{uid}", json={"disabled": True}, headers=H).status_code == 200
    assert TestClient(client.app).post("/api/login", json={"username": "sam", "password": "sams long password"}).status_code == 401


def test_admin_sets_one_valhalla_and_region_catalogue(env, fake_valhalla):
    client, dw, jobs, db = env
    assert client.get("/api/system").json()["valhalla_url"] == ""
    # Saved by an admin; applies to the whole instance, so a member sees it too.
    r = client.put("/api/admin/site", json={"valhalla_url": "http://valhalla.test:8002"}, headers=H)
    assert r.status_code == 200, r.text
    assert client.get("/api/system").json()["valhalla_url"] == "http://valhalla.test:8002"
    assert client.put("/api/admin/site", json={"valhalla_url": "ftp://nope"}, headers=H).status_code == 400
    # Region catalogue.
    r = client.post("/api/admin/regions", json={"name": "England and Wales", "bounds": "50,-5.8,55.8,1.8"}, headers=H)
    assert r.status_code == 200 and r.json()["regions"][0]["name"] == "England and Wales"
    rid = r.json()["id"]
    r = client.patch(f"/api/admin/regions/{rid}", json={"built_at": "2026-11-01"}, headers=H)
    assert r.json()["regions"][0]["built_at"] == "2026-11-01"
    assert [x["name"] for x in client.get("/api/system").json()["regions"]] == ["England and Wales"]
    assert client.delete(f"/api/admin/regions/{rid}", headers=H).json()["regions"] == []
    # Only admins may touch any of it.
    stranger = TestClient(client.app)
    assert stranger.post("/api/admin/users", json={"username": "x", "password": "12345678"}).status_code == 401
    r = client.post("/api/admin/users", json={"username": "mem", "password": "mem password"}, headers=H)
    mem = TestClient(client.app)
    assert mem.post("/api/login", json={"username": "mem", "password": "mem password"}).status_code == 200
    assert mem.put("/api/admin/site", json={"signup": True}, headers=H).status_code == 403


def test_signup_opens_with_admin_permission(env):
    client, dw, jobs, db = env
    assert client.put("/api/admin/site", json={"signup": True}, headers=H).json()["signup"] is True
    fresh = TestClient(client.app)
    r = fresh.post("/api/register", json={"username": "newbie", "password": "newbie password"})
    assert r.status_code == 200 and r.json()["is_admin"] is False
    assert fresh.get("/api/me").json()["username"] == "newbie"


def test_admin_cli_resets_a_password(tmp_path):
    from mapmatch.portal import admin as cli
    from mapmatch.portal.db import Database

    db = Database(tmp_path / "portal.db")
    uid = __import__("mapmatch.portal.auth", fromlist=["x"]).create_user(db, "someone", "old password")
    monkeypatch_env = {"PORTAL_DATA": str(tmp_path)}
    import os
    old = {k: os.environ.get(k) for k in monkeypatch_env}
    os.environ.update(monkeypatch_env)
    try:
        assert cli.main(["reset", "someone", "--password", "new password"]) == 0
        assert cli.main(["reset", "nobody", "--password", "new password"]) == 1
        assert cli.main(["list"]) == 0
        from mapmatch.portal import auth
        assert auth.authenticate(db, "someone", "new password") is not None
        assert uid == 1
    finally:
        for k, v in old.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v


def test_upgrade_rescues_the_old_key_only_admin(tmp_path, fake_valhalla):
    """An install made by the key-only sign-in has an admin with no password."""
    from mapmatch.portal import auth
    from mapmatch.portal.config import Config
    from mapmatch.portal.db import Database

    db = Database(tmp_path / "old.db")
    with db.tx() as c:
        c.execute("INSERT INTO users(username, password, is_admin, created_at)"
                  " VALUES ('dawarich:dawarich.example:5','!',1,'2026-01-01T00:00:00+00:00')")
        c.execute("INSERT INTO settings(user_id) VALUES (1)")
    auth.bootstrap_admin(db, "andre", "a long password")
    row = db.one("SELECT username, password, is_admin FROM users")
    assert row["username"] == "andre" and row["is_admin"] == 1
    assert auth.authenticate(db, "andre", "a long password") is not None
    assert auth.authenticate(db, "andre", "wrong password") is None


def test_first_account_on_a_fresh_install_is_the_admin(tmp_path, fake_valhalla):
    dw = FakeDawarich()
    cfg = Config(data_dir=tmp_path, base_path="/", dawarich_url="http://x", scheduler=False)
    app = create_app(cfg, transport=dw.transport, start_workers=False)
    c = TestClient(app)
    assert c.get("/api/public").json()["first_run"] is True
    r = c.post("/api/register", json={"username": "founder", "password": "founder password"})
    assert r.status_code == 200 and r.json()["is_admin"] is True
    assert c.get("/api/me").json()["is_admin"] is True


def test_scheduler_runs_auto_with_push(env):
    client, dw, jobs, db = env
    client.put("/api/settings", json={"auto_enabled": True, "auto_push": True, "interval_min": 60}, headers=H)
    assert jobs.tick()
    jobs.run_pending()
    trips = client.get("/api/trips").json()["trips"]
    assert trips and all(t["push"] == "pushed" for t in trips)
    assert not jobs.tick(), "not due again until the interval passes"


def test_trip_changes_feed_for_live_drawing(env):
    client, dw, jobs, db = env
    run_job(client, jobs, "sync")
    # Times are whole seconds and the feed repeats the boundary second, so an
    # unmatched trip may show up here; the page only draws newer versions.
    first = client.get("/api/trips/changes").json()
    assert all(t["version"] == 0 for t in first["trips"])
    job = run_job(client, jobs, "rematch", {"scope": "pending"})
    got = client.get(f"/api/trips/changes?since={job['created_at']}").json()
    assert len(got["trips"]) == 2
    assert all(t["version"] == 1 and t["modes"] and len(t["preview"]) > 1 for t in got["trips"])
    assert client.get(f"/api/trips/changes?since={got['now']}").status_code == 200


def test_preview_has_one_coloured_part_per_segment(env):
    client, dw, jobs, db = env
    sync(client, jobs)
    for t in client.get("/api/trips").json()["trips"]:
        assert [p["m"] for p in t["preview"]] == [m["mode"] for m in t["modes"]]


def test_range_mode_pins_part_of_a_segment(env):
    client, dw, jobs, db = env
    sync(client, jobs)
    tid = client.get("/api/trips").json()["trips"][0]["id"]
    d = client.get(f"/api/trips/{tid}").json()
    seg = max(d["segments"], key=lambda s: s["t1"] - s["t0"])
    a = seg["t0"] + (seg["t1"] - seg["t0"]) // 3
    b = seg["t0"] + 2 * (seg["t1"] - seg["t0"]) // 3
    d = client.post(f"/api/trips/{tid}/range", json={"t0": a, "t1": b, "mode": "train"}, headers=H).json()
    assert d["trip"]["overrides"] == [{"t0": a, "t1": b, "mode": "train"}]
    assert any(s["mode"] == "train" and s["forced"] for s in d["segments"])
    # a second range inside the first keeps the outer parts of the first
    d = client.post(f"/api/trips/{tid}/range", json={"t0": a + 60, "t1": a + 120, "mode": "walk"}, headers=H).json()
    assert [o["mode"] for o in d["trip"]["overrides"]] == ["train", "walk", "train"]


def test_point_edits_change_the_match_not_the_archive(env):
    client, dw, jobs, db = env
    sync(client, jobs)
    n = archive_count(db)
    tid = client.get("/api/trips").json()["trips"][0]["id"]
    d = client.get(f"/api/trips/{tid}").json()
    p, q = d["raw"][5], d["raw"][6]
    edits = {str(p["id"]): [p["lat"] + 0.0003, p["lon"]], str(q["id"]): "x"}
    d2 = client.put(f"/api/trips/{tid}/points", json={"edits": edits}, headers=H).json()
    assert d2["trip"]["point_edits"] == 2 and d2["raw"][5]["edit"] == [round(p["lat"] + 0.0003, 7), round(p["lon"], 7)]
    assert d2["raw"][5]["lat"] == p["lat"], "the archived original is unchanged"
    assert archive_count(db) == n
    assert client.put(f"/api/trips/{tid}/points", json={"edits": {"999999": "x"}}, headers=H).status_code == 400
    d3 = client.put(f"/api/trips/{tid}/points", json={"edits": {}}, headers=H).json()
    assert d3["trip"]["point_edits"] == 0


def test_match_selected_and_range(env):
    client, dw, jobs, db = env
    run_job(client, jobs, "sync")
    ts = sorted(client.get("/api/trips").json()["trips"], key=lambda t: t["start"])
    run_job(client, jobs, "rematch", {"scope": "ids", "ids": [ts[0]["id"]]})
    got = {t["id"]: t["version"] for t in client.get("/api/trips").json()["trips"]}
    assert got[ts[0]["id"]] == 1 and got[ts[1]["id"]] == 0
    run_job(client, jobs, "rematch", {"scope": "range", "start": ts[1]["start"], "end": ts[1]["end"]})
    got = {t["id"]: t["version"] for t in client.get("/api/trips").json()["trips"]}
    assert got[ts[0]["id"]] == 1 and got[ts[1]["id"]] == 1


def test_history_opens_an_old_version_and_goes_back_to_it(env):
    client, dw, jobs, db = env
    sync(client, jobs)
    tid = client.get("/api/trips").json()["trips"][0]["id"]
    v1 = client.get(f"/api/trips/{tid}").json()["trip"]["version"]
    t = client.post(f"/api/trips/{tid}/gaps", json={"route": False}, headers=H).json()["trip"]
    assert t["gap_mode"] == "strict"
    old = client.get(f"/api/trips/{tid}/versions/{v1}").json()
    assert old["version"] == v1 and old["segments"] and old["choices"]["gap_mode"] == ""
    d = client.post(f"/api/trips/{tid}/restore", json={"version": v1}, headers=H).json()
    assert d["trip"]["gap_mode"] == "", "the trip's choices come back with the version"
    assert d["trip"]["version"] == t["version"] + 1 and d["history"][0]["reason"] == f"back to v{v1}"
    assert client.get(f"/api/trips/{tid}/versions/999").status_code == 404


def test_push_tidies_the_stops_beside_a_trip_and_revert_restores_them(env):
    """Jitter while stopped becomes one clean point per stop (every half hour);
    a revert of the trip puts every recorded fix back."""
    client, dw, jobs, db = env
    originals = dw.originals()
    sync(client, jobs)
    listing = client.get("/api/trips").json()["trips"]
    trip = listing[-1]
    nxt = min(t["start"] for t in listing if t["start"] > trip["end"])
    stop = [k for k in originals if trip["end"] < k[0] < nxt]
    assert len(stop) > 20, "the fake day has 40 minutes of jitter at the office"
    assert client.post(f"/api/trips/{trip['id']}/push", headers=H).status_code == 200
    tidied = [p for p in dw.ours() if trip["end"] < p["timestamp"] < nxt]
    where = __import__("collections").Counter((p["latitude"], p["longitude"]) for p in tidied)
    (_, n), = [x for x in where.items() if x[1] > 1]
    assert 2 <= n <= 4, "one place: arrival, departure and every half hour"
    assert not [k for k in dw.originals() if trip["end"] < k[0] < nxt]
    assert client.post(f"/api/trips/{trip['id']}/revert", headers=H).status_code == 200
    assert dw.originals() == originals and not dw.ours()


def test_a_long_old_ride_is_one_trip_across_download_pages(env, monkeypatch):
    from mapmatch.portal import dawarich, trips
    client, dw, jobs, db = env
    monkeypatch.setattr(dawarich, "PAGE", 100)
    t0 = 1_700_000_000                                   # years old: the clock says every trip is over
    dw.points.clear()
    dw.seed(track([(5, 0)] * 450, t0=t0, dt=1))         # a 7.5 min ride, logged every second
    run_job(client, jobs, "sync")
    rows = db.all("SELECT * FROM trips ORDER BY start_ts")
    assert len(rows) == 1 and rows[0]["n_points"] == 451 and rows[0]["closed"]

    # Trips already cut by the old sync are joined again on the next one.
    with db.tx() as c:
        mid = t0 + 200
        c.execute("UPDATE trips SET end_ts=?, n_points=201 WHERE id=?", (mid, rows[0]["id"]))
        c.execute("INSERT INTO trips(user_id, start_ts, end_ts, n_points, closed, created_at, updated_at)"
                  " VALUES (?,?,?,?,1,'x','x')", (rows[0]["user_id"], mid + 1, t0 + 450, 250))
    trips.segment(db, rows[0]["user_id"], 30)
    again = db.all("SELECT * FROM trips ORDER BY start_ts")
    assert [(r["id"], r["n_points"]) for r in again] == [(rows[0]["id"], 451)]


def test_detailed_trip_can_be_snapped_and_kept_again(env):
    client, dw, jobs, db = env
    sync(client, jobs)
    tid = client.get("/api/trips").json()["trips"][0]["id"]
    d = client.put(f"/api/trips/{tid}/recorded", json={"snap": True}, headers=H).json()
    assert d["trip"]["snap_recorded"] is True and d["history"][0]["reason"] == "snapped to the map"
    d = client.put(f"/api/trips/{tid}/recorded", json={"snap": False}, headers=H).json()
    assert d["trip"]["snap_recorded"] is False
    # Going back to the snapped version brings the choice back too.
    v = d["history"][1]["version"]
    d = client.post(f"/api/trips/{tid}/restore", json={"version": v}, headers=H).json()
    assert d["trip"]["snap_recorded"] is True


def test_trip_kept_as_recorded_is_never_written_to_dawarich(env):
    from mapmatch.portal import push
    client, dw, jobs, db = env
    dw.points.clear()
    dw.seed(track([(5, 0.5 if k % 20 < 10 else -0.5) for k in range(400)], t0=1_700_000_000, dt=1,
                  accuracy=None))
    sync(client, jobs)
    t = client.get("/api/trips").json()["trips"][0]
    assert t["push"] == "recorded" and t["quality"]["as_recorded"]
    before = sorted(dw.points)
    assert client.post(f"/api/trips/{t['id']}/push", headers=H).status_code == 400
    run_job(client, jobs, "push_all")
    assert sorted(dw.points) == before and not dw.ours()
    # An older match of it in Dawarich: pushing now puts the originals back.
    d = client.put(f"/api/trips/{t['id']}/recorded", json={"snap": True}, headers=H).json()
    assert d["trip"]["push"] == "original"
    assert client.post(f"/api/trips/{t['id']}/push", headers=H).status_code == 200 and dw.ours()
    d = client.put(f"/api/trips/{t['id']}/recorded", json={"snap": False}, headers=H).json()
    assert d["trip"]["push"] == "outdated" and push.pending_push(db, 1) == [t["id"]]
    assert client.post(f"/api/trips/{t['id']}/push", headers=H).status_code == 200
    assert not dw.ours() and client.get(f"/api/trips/{t['id']}").json()["trip"]["push"] == "recorded"


def test_a_detailed_trip_is_drawn_through_its_stops(fake_valhalla):
    from mapmatch.engine.api import match_trip
    from mapmatch.portal.trips import matched_preview
    ride = [(5, 0.5 if k % 20 < 10 else -0.5) for k in range(300)]
    a = track(ride, dt=1, accuracy=None)
    stop = track([(0.3, -0.3), (-0.3, 0.3)] * 150, start=(a[-1]["lat"], a[-1]["lon"]),
                 t0=a[-1]["timestamp"] + 1, dt=1, accuracy=None)
    b = track(ride, start=(stop[-1]["lat"], stop[-1]["lon"]), t0=stop[-1]["timestamp"] + 1, dt=1, accuracy=None)
    out = match_trip(a + stop + b)
    assert "stay" in [s["mode"] for s in out["segments"]]
    parts = matched_preview(out)
    assert [p["m"] for p in parts] == ["cycle", "cycle"]      # the stop itself is a dot, not a tangle
    from mapmatch.engine.geo import haversine
    a, b = parts[0]["c"][-1], parts[1]["c"][0]
    assert haversine(a[0], a[1], b[0], b[1]) < 60          # and the line runs up to it and on from it


def test_match_settings_are_saved_and_used(env):
    client, dw, jobs, db = env
    s = client.put("/api/settings", json={"match_modes": ["cycle"], "detailed": "snap"}, headers=H).json()
    assert s["match_modes"] == ["cycle"] and s["detailed"] == "snap"
    assert client.put("/api/settings", json={"match_modes": ["boat"]}, headers=H).status_code == 400
    assert client.put("/api/settings", json={"detailed": "maybe"}, headers=H).status_code == 400
    sync(client, jobs)
    trips = client.get("/api/trips").json()["trips"]
    # Only bikes are matched, so the two drives keep their GPS and are never pushed.
    assert trips and all(t["push"] == "recorded" and t["quality"]["kept_because"] == "modes" for t in trips)
    before = sorted(dw.points)
    run_job(client, jobs, "push_all")
    assert sorted(dw.points) == before and not dw.ours()


def test_match_once_leaves_saved_settings_alone(env):
    client, dw, jobs, db = env
    client.put("/api/settings", json={"match_modes": ["cycle"]}, headers=H)
    run_job(client, jobs, "sync")
    run_job(client, jobs, "rematch", {"scope": "new", "once": {"match_modes": ["drive", "walk"]}})
    trips = client.get("/api/trips").json()["trips"]
    assert trips and all(t["push"] == "original" and not t["quality"].get("as_recorded") for t in trips)
    d = client.get(f"/api/trips/{trips[0]['id']}").json()
    assert d["history"][0]["reason"] == "matched once with chosen settings"
    assert client.get("/api/me").json()["settings"]["match_modes"] == ["cycle"]
    r = client.post("/api/jobs", json={"kind": "rematch", "params": {"once": {"match_modes": ["boat"]}}}, headers=H)
    assert r.status_code == 400


def test_match_once_can_push_afterwards(env):
    client, dw, jobs, db = env
    run_job(client, jobs, "sync")
    run_job(client, jobs, "rematch", {"scope": "all", "once": {"match_modes": ["drive", "walk"]}, "push": True})
    assert dw.ours()
    assert all(t["push"] == "pushed" for t in client.get("/api/trips").json()["trips"])


def test_detailed_gps_choice_can_follow_the_account_again(env):
    client, dw, jobs, db = env
    sync(client, jobs)
    tid = client.get("/api/trips").json()["trips"][0]["id"]
    d = client.put(f"/api/trips/{tid}/recorded", json={"snap": False}, headers=H).json()
    assert d["trip"]["recorded_choice"] == "keep"
    d = client.put(f"/api/trips/{tid}/recorded", json={"snap": None}, headers=H).json()
    assert d["trip"]["recorded_choice"] == "" and d["history"][0]["reason"] == "detailed GPS follows settings"


def test_a_gap_can_be_routed_in_a_trip_that_keeps_its_gaps(env, fake_valhalla):
    client, dw, jobs, db = env
    sync(client, jobs)
    tid = client.get("/api/trips").json()["trips"][0]["id"]
    client.post(f"/api/trips/{tid}/gaps", json={"route": False}, headers=H)
    d = client.post(f"/api/trips/{tid}/gaps", json={"route": True, "t0": 1, "t1": 2}, headers=H).json()
    assert d["trip"]["route_gaps"] == [[1, 2]] and d["trip"]["gap_mode"] == "strict"
    # A choice for the whole trip replaces the gap-by-gap ones.
    d = client.post(f"/api/trips/{tid}/gaps", json={"route": None}, headers=H).json()
    assert d["trip"]["route_gaps"] == [] and d["trip"]["keep_gaps"] == [] and d["trip"]["gap_mode"] == ""


def test_trip_can_go_back_to_its_original_gps_and_undo_that(env):
    client, dw, jobs, db = env
    sync(client, jobs)
    tid = client.get("/api/trips").json()["trips"][0]["id"]
    client.post(f"/api/trips/{tid}/gaps", json={"route": False}, headers=H)
    d = client.post(f"/api/trips/{tid}/clear", headers=H).json()
    t = d["trip"]
    assert t["version"] == 0 and t["state"] == "new" and t["modes"] == [] and t["gap_mode"] == ""
    assert d["segments"] == [] and len(d["history"]) == 2           # the versions stay
    d = client.post(f"/api/trips/{tid}/undo", headers=H).json()
    assert d["trip"]["version"] == 3 and d["trip"]["gap_mode"] == "strict"
    # Matching again after clearing numbers on, never over an old version.
    client.post(f"/api/trips/{tid}/clear", headers=H)
    d = client.post(f"/api/trips/{tid}/recalculate", headers=H).json()
    assert d["trip"]["version"] == 4


def test_reset_everything_here_or_in_dawarich_too(env):
    client, dw, jobs, db = env
    originals = sorted(dw.originals())
    sync(client, jobs)
    run_job(client, jobs, "push_all")
    assert dw.ours()
    run_job(client, jobs, "reset")
    ts = client.get("/api/trips").json()["trips"]
    assert all(t["version"] == 0 for t in ts) and all(t["push"] == "outdated" for t in ts)
    assert dw.ours(), "mapmatch only: Dawarich keeps the pushed match"
    run_job(client, jobs, "reset", {"dawarich": True})
    ts = client.get("/api/trips").json()["trips"]
    assert all(t["push"] == "original" and t["version"] == 0 for t in ts)
    assert not dw.ours() and sorted(dw.originals()) == originals


def test_no_map_trips_do_not_need_a_look(env, fake_valhalla):
    from mapmatch.portal import trips as T
    assert not T.needs_review({"raw_frac": 0.9, "no_map_frac": 0.5})
    assert T.needs_review({"raw_frac": 0.9})
    client, dw, jobs, db = env
    fake_valhalla.no_map = True
    sync(client, jobs)
    ts = client.get("/api/trips").json()["trips"]
    assert ts and all(t["no_map"] and t["push"] == "recorded" and t["state"] == "matched" for t in ts)


def test_railway_network_built_from_an_openstreetmap_extract(env, tmp_path):
    pytest.importorskip("osmium")
    import gzip
    import json
    from mapmatch.tools import railways as tool
    osm = tmp_path / "tiny.osm"
    osm.write_text("""<?xml version='1.0' encoding='UTF-8'?>
<osm version="0.6">
  <node id="1" lat="45.0" lon="9.0" version="1"/><node id="2" lat="45.0" lon="9.01" version="1"/>
  <node id="3" lat="45.0" lon="9.02" version="1"><tag k="railway" v="station"/></node>
  <node id="4" lat="45.01" lon="9.0" version="1"/><node id="5" lat="45.02" lon="9.0" version="1"/>
  <way id="10" version="1"><nd ref="1"/><nd ref="2"/><nd ref="3"/><tag k="railway" v="rail"/></way>
  <way id="11" version="1"><nd ref="1"/><nd ref="4"/><tag k="railway" v="rail"/><tag k="service" v="siding"/></way>
  <way id="12" version="1"><nd ref="4"/><nd ref="5"/><tag k="railway" v="abandoned"/></way>
</osm>""")
    res = tool.build(str(osm), str(tmp_path / "rail"), name="tiny")
    assert res["lines"] == 1 and res["stations"] == 1
    with gzip.open(res["file"], "rt") as f:
        raw = json.load(f)
    assert raw["ways"] == [[0, 1, 2]] and len(raw["nodes"]) == 3

    client, dw, jobs, db = env
    d = client.get("/api/admin/railways").json()
    assert d["can_build"] and not d["mounted"] and d["status"]["running"] is False
    assert client.post("/api/admin/railways/build", json={"source": "nope.osm.pbf"}, headers=H).status_code == 400
    assert client.delete("/api/admin/railways/..%2Fportal.db", headers=H).status_code in (400, 404)


def test_a_flagged_trip_can_be_passed_and_is_flagged_again_by_a_new_match(env):
    """'Looks right' takes a trip off the needs-a-look list for the match that
    was checked; any later match is a new version and is judged afresh."""
    client, dw, jobs, db = env
    sync(client, jobs)
    tid = client.get("/api/trips").json()["trips"][0]["id"]
    # Make the stored match one that needs a look, whatever the fake map gave.
    with db.tx() as c:
        c.execute("UPDATE trips SET quality=? WHERE id=?", ('{"raw_frac": 0.5, "km": 1.0}', tid))
    t = client.get(f"/api/trips/{tid}").json()["trip"]
    assert t["state"] == "review" and t["flagged"] and not t["checked"]
    assert client.post(f"/api/trips/{tid}/checked", json={"ok": True}).status_code == 403, "writes need the page's header"
    t = client.post(f"/api/trips/{tid}/checked", json={"ok": True}, headers=H).json()["trip"]
    assert t["state"] == "matched" and t["checked"] and t["flagged"]
    t = client.post(f"/api/trips/{tid}/checked", json={"ok": False}, headers=H).json()["trip"]
    assert t["state"] == "review" and not t["checked"]
    client.post(f"/api/trips/{tid}/checked", json={"ok": True}, headers=H)
    client.post(f"/api/trips/{tid}/recalculate", headers=H)
    with db.tx() as c:
        c.execute("UPDATE trips SET quality=? WHERE id=?", ('{"raw_frac": 0.5, "km": 1.0}', tid))
    t = client.get(f"/api/trips/{tid}").json()["trip"]
    assert t["state"] == "review" and not t["checked"], "a new match is checked again"
    me = client.get("/api/me").json()
    assert "home_url" in me and me["home_label"] == "Dashboard"


def test_site_settings_reach_the_page_and_the_api(tmp_path, fake_valhalla):
    """A portal that is one page of a larger site: the link home, an extra
    stylesheet, a shared light/dark key and an offline basemap. All optional."""
    dw = FakeDawarich()
    plain = TestClient(create_app(Config(data_dir=tmp_path / "a", base_path="/", dawarich_url="http://dawarich.test", scheduler=False,
                                         admin_user="admin", admin_password="adminpass"), transport=dw.transport, start_workers=False))
    page = plain.get("/").text
    assert "MM_CONFIG = " not in page and "<!--portal-config-->" not in page and page.count("stylesheet") == 2
    assert plain.post("/api/login", json={"username": "admin", "password": "adminpass"}).status_code == 200
    me = plain.get("/api/me").json()
    assert me["basemap"] is None and me["home_url"] == ""

    cfg = Config(data_dir=tmp_path / "b", base_path="/", dawarich_url="http://dawarich.test", scheduler=False,
                 admin_user="admin", admin_password="adminpass", home_url="/", home_label="Home",
                 extra_css='/site.css"><script>', theme_key="theme",
                 pmtiles_url="/maps/world.pmtiles", pmtiles_assets="/maps/lib/")
    site = TestClient(create_app(cfg, transport=dw.transport, start_workers=False))
    page = site.get("/").text
    assert 'window.MM_CONFIG = {"themeKey": "theme"};' in page
    assert 'href="/site.css&quot;&gt;&lt;script&gt;"' in page, "the stylesheet address is escaped"
    assert site.post("/api/login", json={"username": "admin", "password": "adminpass"}).status_code == 200
    me = site.get("/api/me").json()
    assert me["basemap"] == {"pmtiles": "/maps/world.pmtiles", "assets": "/maps/lib/"}
    assert (me["home_url"], me["home_label"]) == ("/", "Home")


def test_a_push_that_would_invent_points_changes_nothing(env, monkeypatch):
    """Whatever goes wrong in building the points, the guard has the last word:
    a stop point where no fix was refuses the span, by hand or automatically,
    and Dawarich keeps exactly what it had."""
    from mapmatch.portal import push
    client, dw, jobs, db = env
    sync(client, jobs)
    before = sorted(dw.points.items())
    real = push.tidy_stops

    def broken(run):
        places = real(run)
        return places + [[{**places[-1][-1], "lat": places[-1][-1]["lat"] + 0.03,
                           "timestamp": places[-1][-1]["timestamp"] - 60}]] if places else places
    monkeypatch.setattr(push, "tidy_stops", broken)
    trip = client.get("/api/trips").json()["trips"][-1]
    r = client.post(f"/api/trips/{trip['id']}/push", headers=H)
    assert r.status_code == 400 and "refused to write to Dawarich" in r.text
    assert sorted(dw.points.items()) == before
    run_job(client, jobs, "push_all")             # the path automatic runs take
    assert sorted(dw.points.items()) == before and not dw.ours()
    assert any("refused to write" in (t["error"] or "") for t in client.get("/api/trips").json()["trips"])
    assert not client.get("/api/me").json()["dawarich_needs_repair"]


def test_trips_only_push_touches_nothing_outside_the_trip(env, monkeypatch):
    """PUSH_TRIPS_ONLY: the trip's own fixes are swapped for its matched line. Every other
    point in Dawarich (the stops either side, the other trips) is neither deleted nor
    rewritten, no stop point or link is added, and a revert puts the trip's fixes back."""
    from mapmatch.portal import push
    client, dw, jobs, db = env
    originals = dw.originals()
    sync(client, jobs)
    real = push.apply

    def trips_only(db_, cfg, *a, **k):
        object.__setattr__(cfg, "push_trips_only", True)
        return real(db_, cfg, *a, **k)
    monkeypatch.setattr(push, "apply", trips_only)
    trip = client.get("/api/trips").json()["trips"][-1]
    outside = {k for k in originals if not trip["start"] <= k[0] <= trip["end"]}
    ids_before = {i for i, p in dw.points.items() if not trip["start"] <= p["timestamp"] <= trip["end"]}
    assert client.post(f"/api/trips/{trip['id']}/push", headers=H).status_code == 200
    ours = dw.ours()
    assert ours and all(trip["start"] <= p["timestamp"] <= trip["end"] for p in ours), "only the trip's own line is written"
    assert {k for k in dw.originals() if not trip["start"] <= k[0] <= trip["end"]} == outside
    assert ids_before <= set(dw.points), "no point outside the trip was deleted and re-created"
    assert not [k for k in dw.originals() if trip["start"] <= k[0] <= trip["end"]], "the trip's fixes made way for the line"
    assert client.post(f"/api/trips/{trip['id']}/revert", headers=H).status_code == 200
    assert dw.originals() == originals and not dw.ours()
    assert ids_before <= set(dw.points)


# ---------------------------------------------------------------- 2.12.2: what a push writes
def test_a_trip_kept_as_recorded_is_skipped_by_push_apply_itself(env):
    """Even when asked directly (not through the pending list), nothing of an as_recorded trip is deleted or written."""
    from mapmatch.portal import push
    client, dw, jobs, db = env
    dw.points.clear()
    dw.seed(track([(5, 0.5 if k % 20 < 10 else -0.5) for k in range(400)], t0=1_700_000_000, dt=1, accuracy=None))
    sync(client, jobs)
    t = client.get("/api/trips").json()["trips"][0]
    assert t["push"] == "recorded"
    before = sorted(dw.points)
    out = push.apply(db, jobs.cfg, 1, {t["id"]: True}, dw.transport)
    assert out["spans"] == 0 and out["deleted"] == 0 and sorted(dw.points) == before


def test_pushed_points_carry_altitude_speed_and_battery():
    from mapmatch.portal.push import carry
    fixes = [{"lat": 54.0, "lon": 2.5, "timestamp": 100 + 10 * k, "altitude": 10.0 + k, "velocity": 1.5, "battery": 80 - k}
             for k in range(6)]
    pts = [{"lat": 54.0, "lon": 2.5, "timestamp": 100, "kind": "recorded", "inserted": False},      # a kept fix
           {"lat": 54.0001, "lon": 2.5, "timestamp": 115, "kind": "matched", "inserted": True},     # on the route
           {"lat": 54.0002, "lon": 2.5, "timestamp": 400, "kind": "matched", "inserted": True}]     # past the last fix
    carry(pts, fixes)
    assert pts[0]["altitude"] == 10.0 and pts[0]["velocity"] == 1.5 and pts[0]["battery"] == 80
    assert abs(pts[1]["altitude"] - 11.5) < 0.01, "interpolated by time between the fixes either side"
    assert pts[1]["velocity"] and pts[1]["velocity"] > 0 and pts[1]["battery"] in (79, 78)
    assert "altitude" not in pts[2] or pts[2]["altitude"] is None, "nothing invented beyond reach of a fix"


def test_a_line_nobody_could_travel_is_not_pushed():
    from mapmatch.portal.push import speed_problems
    ok = [{"lat": 54.0, "lon": 2.5 + k * 0.0004, "timestamp": 100 + 10 * k, "mode": "drive"} for k in range(5)]
    assert speed_problems(ok) == []
    bad = ok + [{"lat": 54.0, "lon": 2.5 + 4 * 0.0004 + 0.002, "timestamp": ok[-1]["timestamp"] + 12, "mode": "walk"}]   # 130 m in 12 s on foot: 39 km/h
    assert len(speed_problems(bad)) == 1
    # recorded GPS is what the clock said: not the matcher's doing, so not refused here
    rec = [{"lat": 54.0, "lon": 2.5 + k * 0.002, "timestamp": 100 + 10 * k, "mode": "walk", "kind": "recorded"} for k in range(5)]
    assert speed_problems(rec) == []
    assert len(speed_problems([{**p, "kind": "filled"} for p in rec])) >= 1
    # whole-second rounding of points a second apart is not speed
    close = [{"lat": 54.0, "lon": 2.5 + k * 0.0009, "timestamp": 100 + k + (k % 2) * 0, "mode": "drive"} for k in range(30)]
    close[7]["timestamp"] -= 1       # 60 m in 1 s on one pair (216 km/h), 30 m/s over the stretch
    assert speed_problems(close) == [] or all(float(x.split()[0]) < 250 for x in speed_problems(close))


def test_battery_is_archived_and_given_back(env):
    from mapmatch.portal import archive
    client, dw, jobs, db = env
    n = archive.add(db, 1, [{"lat": 54.0, "lon": 2.5, "timestamp": 1_700_000_000, "battery": 55.0, "altitude": 12.0,
                             "velocity": 2.0, "accuracy": 5.0, "tracker_id": "x", "id": None}], "api")
    assert n == 1
    row = archive.window(db, 1, 1_700_000_000, 1_700_000_000)[0]
    assert row["battery"] == 55.0 and row["altitude"] == 12.0


def test_a_trip_that_is_nearly_all_its_own_gps_is_only_pushed_by_hand(env):
    import json
    from mapmatch.portal import push
    client, dw, jobs, db = env
    sync(client, jobs)
    t = client.get("/api/trips").json()["trips"][0]
    assert t["id"] in push.pending_push(db, 1)
    q = {**t["quality"], "recorded_frac": 0.97, "as_recorded": False}
    with db.tx() as c:
        c.execute("UPDATE trips SET quality=? WHERE id=?", (json.dumps(q), t["id"]))
    assert t["id"] not in push.pending_push(db, 1), "auto push and Push all leave it alone"
    run_job(client, jobs, "push_all")
    assert client.get(f"/api/trips/{t['id']}").json()["trip"]["pushed_version"] is None
    assert client.post(f"/api/trips/{t['id']}/push", headers=H).status_code == 200, "the Push on that trip itself still works"


# ---------------------------------------------------------------- 2.12.3: a push never empties recorded time
def test_uncovered_fixes_are_the_ones_the_line_does_not_stand_in_for():
    from mapmatch.portal.push import uncovered
    walk = [{"lat": 54.0 + k * 0.0002, "lon": 2.5, "timestamp": 100 + 20 * k, "mode": "walk"} for k in range(10)]
    stop = [{"lat": walk[-1]["lat"], "lon": 2.5, "timestamp": walk[-1]["timestamp"] + 60, "mode": "stay"}]
    on = [{"lat": walk[-1]["lat"] + k * 0.0002, "lon": 2.5, "timestamp": walk[-1]["timestamp"] + 900 + 20 * k, "mode": "walk"}
          for k in range(1, 6)]
    stream = walk + stop + on
    fixes = ([{"lat": p["lat"], "lon": p["lon"] + 0.00001, "timestamp": p["timestamp"] + 3} for p in walk]      # on the way
             + [{"lat": walk[-1]["lat"], "lon": 2.5001, "timestamp": walk[-1]["timestamp"] + s} for s in (120, 400, 700)]  # in the stop
             + [{"lat": on[-1]["lat"], "lon": 2.5, "timestamp": on[-1]["timestamp"] + 600}])                  # after the line ends
    left = uncovered(stream, fixes)
    assert [f["timestamp"] - walk[-1]["timestamp"] for f in left[:3]] == [120, 400, 700], "the stop's fixes stay"
    assert left[-1]["timestamp"] == on[-1]["timestamp"] + 600, "so does a fix after the line ends"
    assert len(left) == 4, "fixes along the walk are replaced by the line"
    hole = [walk[0], {**walk[1], "lat": 54.05, "timestamp": walk[0]["timestamp"] + 900}]   # 5.5 km in 15 min, nothing drawn between
    assert len(uncovered(hole, [{"lat": 54.02, "lon": 2.5, "timestamp": walk[0]["timestamp"] + 400}])) == 1
    # a lone spike off the line is replaced, and so (2.12.5) is a run of fixes the line passes far from at their
    # moment: kept beside the line, Dawarich zigzagged between the two. Only those inside one step of the line
    # (coarser than the recording, nothing of the line between them) stay.
    spike = [{"lat": walk[4]["lat"], "lon": 2.503, "timestamp": walk[4]["timestamp"] + 5}]
    assert uncovered(walk, spike) == []
    loop = [{"lat": walk[3]["lat"], "lon": 2.5 + 0.0015 * (1 + k % 3), "timestamp": walk[3]["timestamp"] + 2 + 3 * k} for k in range(6)]
    assert [f["timestamp"] - walk[3]["timestamp"] for f in uncovered(walk, loop)] == [8, 11, 14]
    # one straight step of the line standing in for a detailed recording leaves the recording
    coarse = [walk[0], walk[-1]]
    dense = [{"lat": walk[0]["lat"] + k * 0.00005, "lon": 2.5, "timestamp": walk[0]["timestamp"] + 5 * k} for k in range(1, 30)]
    assert len(uncovered(coarse, dense)) == len(dense) - 1, "all but the fix 5 s from the step's start (at its end)"


def test_kept_gps_in_the_line_is_the_recorded_fix_itself():
    from mapmatch.portal.push import same_as_recorded
    fixes = [{"lat": 54.0 + k * 0.0002, "lon": 2.5, "timestamp": 100 + 5 * k} for k in range(4)]
    stream = [{**fixes[0], "kind": "recorded"}, {**fixes[1], "kind": "raw"}, {**fixes[2], "kind": "matched"},
              {**fixes[3], "lat": fixes[3]["lat"] + 0.0001, "kind": "recorded"}]
    assert [p["timestamp"] for p in same_as_recorded(stream, fixes)] == [100, 105]


def test_a_push_leaves_the_fixes_its_line_does_not_cover_untouched(env, monkeypatch):
    """When the matched line says nothing for part of a trip (a stop drawn as one dot, a hole left
    unconnected), the recorded fixes there keep their own Dawarich rows; the rest make way for the line.
    The guard refuses a write that would leave recorded time with nothing near it."""
    from mapmatch.portal import push
    client, dw, jobs, db = env
    sync(client, jobs)
    real_apply, real_dense = push.apply, push.densify

    def trips_only(db_, cfg, *a, **k):
        object.__setattr__(cfg, "push_trips_only", True)
        return real_apply(db_, cfg, *a, **k)

    def holed(pts, *a, **k):
        out = real_dense(pts, *a, **k)
        n = len(out)
        return out[: n // 3] + out[2 * n // 3:]          # the middle third of the line is missing
    monkeypatch.setattr(push, "apply", trips_only)
    monkeypatch.setattr(push, "densify", holed)
    trip = client.get("/api/trips").json()["trips"][-1]
    rows = {i: p for i, p in dw.points.items() if trip["start"] <= p["timestamp"] <= trip["end"]}
    assert client.post(f"/api/trips/{trip['id']}/push", headers=H).status_code == 200
    kept = [i for i in rows if i in dw.points]
    assert kept, "fixes in the hole keep their own rows"
    assert len(kept) < len(rows), "fixes under the line make way for it"
    times = sorted(p["timestamp"] for p in dw.points.values())
    import bisect
    for p in rows.values():
        k = bisect.bisect_left(times, p["timestamp"] - 120)
        assert k < len(times) and times[k] <= p["timestamp"] + 120, "no recorded moment is left empty"
    # and the guard has the last word: a line with a hole and nothing put back is refused
    monkeypatch.setattr(push, "uncovered", lambda stream, fixes: [])
    monkeypatch.setattr(push, "densify", lambda pts, *a, **k: real_dense(pts, *a, **k)[:8])   # the line stops early
    assert client.post(f"/api/trips/{trip['id']}/revert", headers=H).status_code == 200
    before = sorted(dw.points.items())
    r = client.post(f"/api/trips/{trip['id']}/push", headers=H)
    assert r.status_code == 400 and "nothing written within" in r.text
    assert sorted(dw.points.items()) == before


def test_a_trip_the_engine_kept_for_a_reason_is_never_pushed():
    import json
    from mapmatch.portal import trips
    for why in ("no_map", "modes", "detailed"):
        assert trips.as_recorded({"quality": json.dumps({"as_recorded": False, "kept_because": why})}), why
    assert not trips.as_recorded({"quality": json.dumps({"recorded_frac": 0.4})})


# ---------------------------------------------------------------- 2.12.5: Dawarich draws what the portal shows
def test_written_points_take_the_device_of_the_fixes_around_them():
    """Dawarich draws one line per device; matched points all on the trip's commonest device drew a second line."""
    from mapmatch.portal.push import own_device
    fixes = [{"timestamp": 100 + 10 * k, "tracker_id": "gpx-a" if k < 5 else "gpx-b"} for k in range(10)]
    pts = [{"timestamp": t, "tracker": "gpx-a"} for t in (101, 139, 151, 190, 400)]
    own_device(pts, fixes)
    assert [p["tracker"] for p in pts] == ["gpx-a", "gpx-a", "gpx-b", "gpx-b", "gpx-b"]


def test_a_stretch_of_written_points_is_one_line_on_the_device_that_recorded_it():
    """2.12.9: a phone walk (no device) between two GPX rides went on the GPX device and that line was
    drawn straight across the walk. Two loggers a fix a minute side by side; point by point the line
    alternated between them and each device's line jumped 1-3 km."""
    from mapmatch.portal.push import own_device
    # GPX ride, phone walk with no device, GPX ride; the GPX fixes either side stay as recorded
    fixes = [{"timestamp": 100 + 10 * k, "tracker_id": "gpx-a" if k < 3 or k > 8 else None} for k in range(12)]
    pts = [{"timestamp": t, "tracker": "gpx-a"} for t in range(131, 180, 4)]
    own_device(pts, fixes, stay=[120, 190])
    assert {p["tracker"] for p in pts} == {""}
    # phone (no device) a fix a minute, with an import writing one now and then in between: one line
    fixes = [{"timestamp": 60 * k, "tracker_id": "import" if k in (4, 9) else ""} for k in range(15)]
    pts = [{"timestamp": t, "tracker": "x"} for t in range(5, 840, 10)]
    own_device(pts, fixes)
    assert {p["tracker"] for p in pts} == {""}


def test_a_stops_jumps_are_written_at_the_stop():
    """A phone left still reported positions 600 m out and back every 22 s; Dawarich drew a fan of lines."""
    from mapmatch.portal.push import stop_jumps
    pts = [{"mode": "cycle", "pieces": [{"kind": "recorded", "coords": [[54.01, 2.5, 900, 1], [54.0, 2.5, 1000, 0]]}]},
           {"mode": "stay", "pieces": [{"kind": "stay", "coords": [[54.0, 2.5, 1000, 1], [54.0, 2.5, 2000, 1]]}]}]
    kept = [{"lat": 54.0 + (0.0054 if k % 2 else 0.0002), "lon": 2.5, "timestamp": 1000 + 22 * k, "tracker_id": "p", "accuracy": 20.0}
            for k in range(10)] + [{"lat": 54.02, "lon": 2.5, "timestamp": 2500, "tracker_id": "p"}]
    keep, put = stop_jumps(kept, pts)
    assert len(put) == 5 and all(p["lat"] == 54.0 and p["src"] == "match" and p["tracker"] == "p" for p in put)
    assert sorted(p["timestamp"] for p in put) == [1022, 1066, 1110, 1154, 1198], "every moment still has a point"
    assert len(keep) == 6 and keep[-1]["timestamp"] == 2500, "fixes near the stop, and outside it, stay as recorded"



def test_no_step_inside_a_stop_is_longer_than_a_jump():
    """Engine 2.12.10: fixes of one stop 76 m north and 119 m south of its centre each passed the
    150 m test, and Dawarich drew the 192 m between them. Of two fixes a jump apart, the one further out
    is written at the centre."""
    from mapmatch.portal.push import stop_jumps
    from mapmatch.engine.geo import haversine
    segs = [{"mode": "stay", "pieces": [{"kind": "stay", "coords": [[54.0, 2.5, 1000, 1], [54.0, 2.5, 2000, 1]]}]}]
    lats = [54.0 + m / 111_195 for m in (0, 76, -119, 0, -119, 76, 0)]   # metres north of the centre
    kept = [{"lat": la, "lon": 2.5, "timestamp": 1000 + 22 * k, "tracker_id": "p"} for k, la in enumerate(lats)]
    keep, put = stop_jumps(kept, segs)
    drawn = sorted([(f["timestamp"], f["lat"]) for f in keep] + [(p["timestamp"], p["lat"]) for p in put])
    assert len(drawn) == len(kept), "every moment still has a point"
    steps = [haversine(a[1], 2.5, b[1], 2.5) for a, b in zip(drawn, drawn[1:])]
    assert max(steps) <= 150.0, steps
    assert [p["timestamp"] for p in put] == [1044, 1088], "of each pair the fix further out moves, before or after"
    # a stop that wanders within reach is left as recorded
    calm = [{"lat": 54.0 + 0.0004 * (k % 3 - 1), "lon": 2.5, "timestamp": 1000 + 22 * k, "tracker_id": "p"} for k in range(9)]
    assert stop_jumps(calm, segs)[1] == []


def test_a_trip_after_a_settled_one_starts_at_the_stays_last_fix(env):
    """segment() re-splits what follows the last settled trip with that trip's end as context (2.12.7)."""
    from mapmatch.portal import trips
    client, dw, jobs, db = env
    t0 = 1_700_000_000
    a = track([(1000, 0)] * 10, t0=t0, dt=60)
    there = offset(a[-1]["lat"], a[-1]["lon"], 400, 0)
    stay = track([(0, 0)] * 30, start=there, t0=a[-1]["timestamp"] + 60, dt=60)
    b = track([(1000, 0)] * 10, start=offset(there[0], there[1], 300, 0), t0=stay[-1]["timestamp"] + 60, dt=60)
    dw.points.clear()
    dw.seed(a + stay + b)
    run_job(client, jobs, "sync")
    rows = db.all("SELECT * FROM trips ORDER BY start_ts")
    assert [(r["start_ts"], r["end_ts"]) for r in rows] == [(a[0]["timestamp"], stay[0]["timestamp"]),
                                                          (stay[-1]["timestamp"], b[-1]["timestamp"])]
    with db.tx() as c:                                   # the second trip is found again from the tail alone
        c.execute("DELETE FROM trips WHERE id=?", (rows[1]["id"],))
    trips.segment(db, rows[0]["user_id"], 30)
    again = db.all("SELECT * FROM trips ORDER BY start_ts")
    assert [(r["start_ts"], r["end_ts"]) for r in again] == [(r["start_ts"], r["end_ts"]) for r in rows]


def test_settled_trips_get_the_stays_edge_fixes_once(env):
    """extend_edges brings trips settled before 2.12.7 to what split_trips makes now; a second run changes nothing."""
    from mapmatch.portal import trips
    client, dw, jobs, db = env
    t0 = 1_700_000_000
    a = track([(1000, 0)] * 10, t0=t0, dt=60)
    there = offset(a[-1]["lat"], a[-1]["lon"], 400, 0)
    stay = track([(0, 0)] * 40, start=there, t0=a[-1]["timestamp"] + 60, dt=60)
    b = track([(1000, 0)] * 10, start=offset(there[0], there[1], 300, 0), t0=stay[-1]["timestamp"] + 60, dt=60)
    dw.points.clear()
    dw.seed(a + stay + b)
    run_job(client, jobs, "sync")
    rows = db.all("SELECT * FROM trips ORDER BY start_ts")
    want = [(r["start_ts"], r["end_ts"], r["n_points"]) for r in rows]
    with db.tx() as c:                                   # as the old splitter left them
        c.execute("UPDATE trips SET end_ts=?, n_points=n_points-1, dirty=0 WHERE id=?", (a[-1]["timestamp"], rows[0]["id"]))
        c.execute("UPDATE trips SET start_ts=?, n_points=n_points-1, dirty=0, locked=1 WHERE id=?", (b[0]["timestamp"], rows[1]["id"]))
    uid = rows[0]["user_id"]
    out = trips.extend_edges(db, uid, 30)
    assert out["end"] == 1 and out["start"] == 0 and out["locked"] == 1, "a locked trip is never touched"
    assert trips.extend_edges(db, uid, 30)["end"] == 0, "a second run takes no further fix"
    with db.tx() as c:
        c.execute("UPDATE trips SET locked=0 WHERE id=?", (rows[1]["id"],))
    out = trips.extend_edges(db, uid, 30)
    assert out["start"] == 1 and out["end"] == 0
    got = db.all("SELECT * FROM trips ORDER BY start_ts")
    assert [(r["start_ts"], r["end_ts"], r["n_points"]) for r in got] == want and all(r["dirty"] for r in got)
    assert trips.extend_edges(db, uid, 30)["changed"] == []


def test_a_match_while_valhalla_is_down_keeps_the_last_result_and_stays_due(env, monkeypatch):
    from mapmatch.engine import valhalla
    from mapmatch.portal import trips
    client, dw, jobs, db = env
    sync(client, jobs)
    row = db.one("SELECT * FROM trips ORDER BY id LIMIT 1")
    tid, uid, before = row["id"], row["user_id"], row["result_version"]
    assert before

    def down(path, body, timeout=120.0):
        raise valhalla.ValhallaDown("Valhalla did not answer: connection refused")
    monkeypatch.setattr(valhalla, "post", down)
    with pytest.raises(valhalla.ValhallaDown):
        trips.match(db, uid, tid, "test")
    after = db.one("SELECT * FROM trips WHERE id=?", (tid,))
    assert after["result_version"] == before, "no result is made from an outage"
    assert after["dirty"] == 1 and "did not answer" in after["error"], "it is matched again next time"
    r = client.post(f"/api/trips/{tid}/recalculate", headers=H)
    assert r.status_code == 503
