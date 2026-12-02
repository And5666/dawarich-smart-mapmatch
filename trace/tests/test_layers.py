"""L1 track + L2 stays/trips. Pure tests run anywhere; DB tests need TRACE_TEST_DSN."""
import math
import os
import sys
from datetime import datetime, timedelta, timezone

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "server"))
import pytest

DSN = os.environ.get("TRACE_TEST_DSN")
os.environ.setdefault("TRACE_DSN", DSN or "postgresql://x@127.0.0.1:1/x")
os.environ["TRACE_EVENTS"] = "/dev/null"
from trace import layers as L

T0 = datetime(2026, 12, 1, 8, 0, tzinfo=timezone.utc).timestamp()
HOME = (52.3800, 4.8900)
UNI = (52.3800, 4.9340)          # ~3 km east


def f(t, lat, lon, dev="phone", kind="phone", stream="app", source="app", acc=8.0, i=[0]):
    i[0] += 1
    return {"id": i[0], "t": T0 + t, "lat": lat, "lon": lon, "acc": acc, "speed": None,
            "device": dev, "kind": kind, "stream": stream, "source": source}


def still(t0, t1, at, every=120, **kw):
    return [f(t, at[0] + 0.00005 * math.sin(t), at[1], **kw) for t in range(int(t0), int(t1) + 1, every)]


def ride(t0, a, b, kmh, every=5, **kw):
    d = L.dist(a, b)
    secs = d / (kmh / 3.6)
    n = int(secs // every)
    return [f(t0 + k * every, a[0] + (b[0] - a[0]) * k / n, a[1] + (b[1] - a[1]) * k / n, **kw) for k in range(n + 1)]


def day(kmh=18, every=5):
    r = ride(1800, HOME, UNI, kmh, every)
    end = r[-1]["t"] - T0
    return still(0, 1790, HOME) + r + still(end + 10, end + 2400, UNI)


# ---- L1 ----

def test_l1_one_source_per_minute_rank_then_density():
    app = [f(s, 52.38, 4.9, source="app") for s in (0, 10, 20)]
    old = [f(s, 52.38001, 4.9, stream="main", source="upload") for s in range(0, 60, 5)]
    kept, out = L.l1(sorted(app + old, key=lambda x: x["t"]))
    assert {x["source"] for x in kept} == {"app"} and out["dup"] == 12
    watch = [f(s, 52.38, 4.9, dev="watch", kind="watch", stream="ride1", source="upload") for s in (2, 30)]
    kept, _ = L.l1(sorted(app + watch, key=lambda x: x["t"]))
    assert {x["device"] for x in kept} == {"watch"}          # the watch wins during rides
    a = [f(s, 52.38, 4.9, dev="phone") for s in (0, 20)]
    b = [f(s, 52.38, 4.9, dev="phone-10") for s in (1, 11, 21)]
    kept, _ = L.l1(sorted(a + b, key=lambda x: x["t"]))
    assert {x["device"] for x in kept} == {"phone-10"}   # same rank: the denser profile


def test_l1_bad_accuracy_and_spikes_left_out():
    pts = [f(0, 52.38, 4.9), f(60, 52.38, 4.9, acc=900), f(120, 52.38, 4.9),
           f(125, 52.42, 4.9), f(130, 52.3801, 4.9), f(190, 52.3801, 4.9)]
    kept, out = L.l1(pts)
    assert out == {"acc": 1, "jump": 1}
    assert all(abs(x["lat"] - 52.38) < 0.001 for x in kept)


def test_l1_keeps_a_real_fast_train():
    pts = [f(k * 30, 52.38 + k * 0.012, 4.9) for k in range(10)]     # ~1.3 km / 30 s = 160 km/h
    kept, out = L.l1(pts)
    assert len(kept) == 10 and not out


# ---- L2 ----

def test_stay_ride_stay():
    kept, _ = L.l1(day())
    segs = L.segments(kept)
    assert [s["kind"] for s in segs] == ["stay", "trip", "stay"]
    assert L.dist((segs[0]["lat"], segs[0]["lon"]), HOME) < 30 and L.dist((segs[2]["lat"], segs[2]["lon"]), UNI) < 30
    t = segs[1]
    assert t["mode"] == "bike" and 2.8 < t["km"] < 3.3 and 15 < t["kmh"] < 21
    assert segs[-1]["info"]["open"] and "open" not in segs[0]["info"]


def test_walk_and_vehicle_modes():
    assert L.segments(L.l1(day(kmh=5, every=10))[0])[1]["mode"] == "walk"
    assert L.segments(L.l1(day(kmh=70, every=5))[0])[1]["mode"] == "vehicle"


def test_old_sparse_logger_uses_average_speed():
    kept, _ = L.l1(day(kmh=16, every=180))                  # one fix every 3 min, like a sparse logger
    trip = [s for s in L.segments(kept) if s["kind"] == "trip"][0]
    assert trip["mode"] == "bike"


def test_long_silence_mid_move_is_a_gap():
    a = still(0, 1800, HOME)
    b = ride(1810, HOME, UNI, 18)
    third = len(b) // 3
    b2 = [dict(x, t=x["t"] + 3 * 3600) for x in b[2 * third:]]   # phone off for 3 h, back on 1 km further on
    end = b2[-1]["t"] - T0
    kept, _ = L.l1(a + b[:third] + b2 + still(end + 10, end + 2400, UNI))
    assert [s["kind"] for s in L.segments(kept)] == ["stay", "trip", "gap", "trip", "stay"]


def test_silence_inside_a_stay_counts_heartbeats():
    pts = still(0, 600, HOME) + still(600 + 4 * 3600, 600 + 4 * 3600 + 600, HOME)
    kept, _ = L.l1(pts)
    s = L.segments(kept)
    assert len(s) == 1 and s[0]["info"]["silent_min"] >= 230
    beats = [T0 + 600 + k * 900 for k in range(1, 16)]       # the app's 15-minute "still alive" rows
    assert L.segments(kept, beats)[0]["info"]["silent_min"] == 0


def test_short_hop_out_and_back_is_one_stay():
    pts = still(0, 1800, HOME) + [f(1900, HOME[0] + 0.0025, HOME[1])] + still(2000, 3600, HOME)
    s = L.segments(L.l1(pts)[0])
    assert [x["kind"] for x in s] == ["stay"]


# ---- DB ----

needs_db = pytest.mark.skipif(not DSN, reason="no TRACE_TEST_DSN")


@pytest.fixture()
def conn():
    import psycopg
    from trace import db
    with psycopg.connect(DSN) as c:
        c.execute("DROP SCHEMA public CASCADE; CREATE SCHEMA public;"); c.commit()   # throwaway test DB only
        db.migrate(c)
        yield c


def _insert(conn, pts):
    from trace import db
    rows = [{"device_slug": p["device"], "device_kind": p["kind"], "stream": p["stream"],
             "ts": datetime.fromtimestamp(p["t"], timezone.utc), "lat": p["lat"], "lon": p["lon"], "acc": p["acc"],
             "alt": None, "vacc": None, "speed": None, "course": None, "battery": None, "battery_state": None,
             "source": p["source"], "origin_ref": None, "extra": None} for p in pts]
    return db.insert_fixes(conn, rows)


def _live(conn):
    return conn.execute("SELECT kind FROM layer_seg WHERE superseded_at IS NULL ORDER BY t0").fetchall()


@needs_db
def test_dirty_rebuild_keeps_history(conn):
    pts = day()
    cut = len(pts) - 5
    _insert(conn, pts[:cut])
    r = L.run_dirty(conn)
    assert r["new"] == 3 and [k for k, in _live(conn)] == ["stay", "trip", "stay"]
    assert L.run_dirty(conn) is None                           # nothing dirty: nothing done
    _insert(conn, pts[cut:])                                   # more of the last stay arrives
    r = L.run_dirty(conn)
    assert r["superseded"] == 1 and r["new"] == 1 and r["kept"] == 2   # only the open stay is redone
    total, live = conn.execute("SELECT count(*), count(*) FILTER (WHERE superseded_at IS NULL) FROM layer_seg").fetchone()
    assert (total, live) == (4, 3)                             # the old version is kept, not deleted
    r = L.rebuild(conn, None)
    assert r["new"] == 0 and r["superseded"] == 0              # same rules, same answer


@needs_db
def test_day_segments_and_track(conn):
    _insert(conn, day())
    L.run_dirty(conn)
    t0 = datetime.fromtimestamp(T0, timezone.utc).replace(hour=0)
    segs = L.day_segments(conn, t0, t0 + timedelta(days=1))
    assert [s["kind"] for s in segs] == ["stay", "trip", "stay"] and segs[1]["mode"] == "bike"
    tr, out = L.track(conn, t0, t0 + timedelta(days=1))
    assert len(tr) > 100 and not out


def test_walk_then_ride_is_two_legs():
    mid = (52.3800, 4.9100)
    w = ride(1800, HOME, mid, 5, every=10)                  # ~1.4 km walk, ~17 min
    r = ride(w[-1]["t"] - T0 + 5, mid, UNI, 18, every=5)    # then ~1.6 km ride
    end = r[-1]["t"] - T0
    kept, _ = L.l1(still(0, 1790, HOME) + w + r + still(end + 10, end + 2400, UNI))
    trips = [s for s in L.segments(kept) if s["kind"] == "trip"]
    assert [t["mode"] for t in trips] == ["walk", "bike"] and trips[0]["info"]["legs"] == 2
    assert trips[0]["t1"] == trips[1]["t0"]                  # legs share the change-over fix


def test_short_slow_bit_in_a_ride_stays_one_leg():
    mid = (52.3800, 4.9100)
    a = ride(1800, HOME, mid, 18)
    lights = [f(a[-1]["t"] - T0 + k * 10, mid[0], mid[1] + k * 0.00001) for k in range(1, 7)]   # 1 min at the lights
    b = ride(lights[-1]["t"] - T0 + 5, mid, UNI, 18)
    end = b[-1]["t"] - T0
    kept, _ = L.l1(still(0, 1790, HOME) + a + lights + b + still(end + 10, end + 2400, UNI))
    trips = [s for s in L.segments(kept) if s["kind"] == "trip"]
    assert len(trips) == 1 and trips[0]["mode"] == "bike"


@needs_db
def test_api_track_and_timeline(conn):
    from fastapi.testclient import TestClient
    from trace import app as A, db
    _insert(conn, day())
    L.run_dirty(conn)
    db._pool = None
    os.environ["TRACE_DSN"] = DSN
    db.DSN = DSN
    with TestClient(A.app) as c:
        tl = c.get("/api/timeline?date=2026-12-01").json()
        assert [s["kind"] for s in tl["segments"]] == ["stay", "trip", "stay"] and tl["pending_since"] is None
        tr = c.get("/api/track?date=2026-12-01").json()
        assert len(tr["points"]) > 100 and tr["dropped"] == {}



def test_indoor_jump_between_two_stays_is_one_visit():
    """Inside a building the fix can jump ~100 m in a few seconds (33 km/h if it were a move) and back: two stays 11 s
    apart that close together are one visit; the real moves either side stay as they are."""
    jump = (HOME[0] + 0.0009, HOME[1])                               # ~100 m north
    pts = (still(0, 1790, UNI) + ride(1800, UNI, HOME, 15)
           + still(2700, 2700 + 60 * 60, HOME, every=30))
    t_jump = pts[-1]["t"] - T0 + 11
    pts += still(t_jump, t_jump + 60 * 60, jump, every=30) + ride(t_jump + 60 * 60 + 10, jump, UNI, 15)
    segs = L.segments(L.l1(pts)[0])
    home_stays = [s for s in segs if s["kind"] == "stay" and L.dist((s["lat"], s["lon"]), HOME) < 200]
    assert len(home_stays) == 1 and home_stays[0]["t1"] - home_stays[0]["t0"] >= 110 * 60
    assert [s["kind"] for s in segs].count("trip") == 2
