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


# ---- GPS-restart junk on walks (L1 v3/v4) ----

def _walk_with_junk(junk_acc=25.0, junk_off=0.00025, every=5):
    """A 15-min walk at 5 km/h where every 4th fix is a restart artefact: speed 0, worse accuracy, ~25 m to one side."""
    mid = (52.3800, 4.9100)
    w = ride(1800, HOME, mid, 5, every=every)
    for k, x in enumerate(w):
        x["speed"] = 1.4
        if k % 4 == 2:
            x["speed"], x["acc"] = 0.0, junk_acc
            x["lat"] += junk_off if (k // 4) % 2 else -junk_off
    end = w[-1]["t"] - T0
    return still(0, 1790, HOME) + w + still(end + 10, end + 2400, mid)


def test_restart_junk_between_moving_fixes_is_left_out_and_the_walk_stays_a_walk():
    pts = _walk_with_junk()
    kept, out = L.l1(pts)
    assert out["still"] > 30
    trips = [s for s in L.segments(kept) if s["kind"] == "trip"]
    assert [t["mode"] for t in trips] == ["walk"]


def test_a_real_stop_at_lights_is_kept():
    mid = (52.3800, 4.9100)
    w = ride(1800, HOME, mid, 5, every=5)
    for x in w:
        x["speed"] = 1.4
    stop = [f(w[-1]["t"] - T0 + k * 5, mid[0], mid[1], acc=8.0) for k in range(1, 13)]   # 1 min stood still, same accuracy
    for x in stop:
        x["speed"] = 0.0
    kept, out = L.l1(still(0, 1790, HOME) + w + stop)
    assert out.get("still", 0) == 0
    assert {x["id"] for x in stop} <= {x["id"] for x in kept}


def test_band_speed_ignores_zigzag_of_bad_fixes():
    # junk the 'still' rule can't catch (moving speed claimed): wide fixes zig-zag 30 m; the walk must not read as a ride
    pts = _walk_with_junk(junk_acc=30.0, junk_off=0.0003)
    for x in pts:
        if x["acc"] == 30.0:
            x["speed"] = 1.2
    kept, out = L.l1(pts)
    trips = [s for s in L.segments(kept) if s["kind"] == "trip"]
    assert [t["mode"] for t in trips] == ["walk"], [(t["mode"], t["kmh"]) for t in trips]


def test_app_flagged_dubious_fixes_never_reach_the_track():
    pts = day(kmh=18)
    pts[100]["provider"] = "gps-dubious"
    kept, out = L.l1(pts)
    assert out["dubious"] == 1 and pts[100]["id"] not in {x["id"] for x in kept}


def test_top_speed_is_held_over_ten_seconds_not_one_noisy_hop():
    # a 5 km/h walk with fixes every 2 s and one 40 m hop of a 30 m-accuracy fix: no 'max 56 km/h'
    mid = (52.3800, 4.9100)

    def trip(hop):
        w = ride(1800, HOME, mid, 5, every=2)
        if hop:
            w[200]["lat"] += 0.00036
            w[200]["acc"] = 30.0
        kept, _ = L.l1(still(0, 1790, HOME) + w + still(w[-1]["t"] - T0 + 10, w[-1]["t"] - T0 + 2400, mid))
        return [s for s in L.segments(kept) if s["kind"] == "trip"][0]
    clean, t = trip(False), trip(True)
    assert t["mode"] == "walk" and t["max_kmh"] < 8, t["max_kmh"]
    assert abs(t["km"] - clean["km"]) < 0.02                 # the 40 m hop out and back adds nothing


def test_top_speed_of_a_real_ride_is_kept():
    mid = (52.3800, 4.9100)
    r = ride(1800, HOME, mid, 25, every=1)
    assert 23 <= L._top_kmh(r) <= 27
    assert L._top_kmh(r[:5]) is None                        # under 10 s: no top speed


def test_clean_keeps_a_leg_of_uniformly_poor_fixes():
    pts = [f(k * 5, 52.38 + k * 0.0001, 4.89, acc=25.0) for k in range(20)]
    assert len(L._clean(pts)) == 20                          # all equally poor: nothing to compare against, keep


def test_restart_junk_on_a_slow_walk_is_left_out_but_a_stop_indoors_is_not():
    # walking at 0.6 m/s; 33-48 m speed-0 fixes between 6-9 m ones (the v3 rule wanted 0.8 m/s neighbours)
    mid = (52.3800, 4.9100)
    w = ride(1800, HOME, mid, 2.2, every=4)
    for k, x in enumerate(w):
        x["speed"], x["acc"] = 0.6, 7.0
        if k % 5 == 2:
            x["speed"], x["acc"] = 0.0, 40.0
    kept, out = L.l1(still(0, 1790, HOME) + w)
    assert out["still"] >= len(w) // 5 - 2
    # indoors: every fix ~15-20 m wide, speeds noisy; a speed-0 one at 20 m is no outlier
    room = [f(5000 + k * 5, HOME[0], HOME[1], acc=15.0 + (k % 3) * 2) for k in range(60)]
    for k, x in enumerate(room):
        x["speed"] = 0.0 if k % 4 == 0 else 0.6
    _, out2 = L.l1(room)
    assert out2.get("still", 0) == 0


def test_slow_going_inside_a_hike_is_not_a_stop(monkeypatch):
    """A mountain scramble at ~100 m per 10 min stays within the stay radius long enough to be a "stop", and nine
    of them cut the hike into pieces. Inside a hike activity a stop on the watch's dense track must be still (start
    vs end of it under ACT_DRIFT_M); standing still, or the watch paused, is still a stop."""
    kw = dict(dev="watch", kind="watch", stream="hike1", source="upload", acc=5.0)
    a = HOME
    b = (HOME[0], HOME[1] + 0.0060)                   # ~415 m east
    c = (b[0], b[1] + 0.0022)                         # ~150 m further: 15 min of scrambling
    d = (c[0], c[1] + 0.0060)
    walk1 = ride(600, a, b, 5, every=4, **kw)
    t = walk1[-1]["t"] - T0
    crawl = ride(t + 4, b, c, 0.6, every=4, **kw)     # 0.6 km/h for 15 min
    t2 = crawl[-1]["t"] - T0
    walk2 = ride(t2 + 4, c, d, 5, every=4, **kw)
    t3 = walk2[-1]["t"] - T0
    pts = still(0, 590, a) + walk1 + crawl + walk2 + still(t3 + 10, t3 + 1800, d)
    hike = [(T0 + 600, T0 + t3, "hiking", 1)]
    mid = [s for s in L.segments(pts, acts=hike) if s["kind"] == "stay" and T0 + 700 < s["t0"] < T0 + t3 - 100]
    assert mid == [], "the crawl is part of the hike"
    with monkeypatch.context() as m:           # (on the way it is a pause anyway (L2 v12); the activity rule alone)
        m.setattr(L, "NEW_SPOT_MIN_S", 0)
        assert any(s["kind"] == "stay" and T0 + 700 < s["t0"] < T0 + t3 - 100 for s in L.segments(pts)), \
            "without the hike it would be a stop (what made the pieces)"
    # standing still for 15 min in the hike: a stop
    stand = [f(t - T0, b[0] + 0.00003 * math.sin(k), b[1], **kw) for k, t in
             enumerate(range(int(walk1[-1]["t"]) + 4, int(walk1[-1]["t"]) + 904, 4))]
    pts2 = still(0, 590, a) + walk1 + stand
    t4 = pts2[-1]["t"] - T0
    rest = ride(t4 + 4, b, d, 5, every=4, **kw)
    t5 = rest[-1]["t"] - T0
    pts2 += rest + still(t5 + 10, t5 + 1800, d)
    hike2 = [(T0 + 600, T0 + t5, "hiking", 1)]
    with monkeypatch.context() as m:           # the activity rule leaves a still stop alone...
        m.setattr(L, "NEW_SPOT_MIN_S", 0)
        assert any(s["kind"] == "stay" and T0 + 700 < s["t0"] < T0 + t5 - 100 for s in L.segments(pts2, acts=hike2))
    # ...and since L2 v12 (standing still on the way is not a visit) 15 min on the way is part of the hike
    assert not any(s["kind"] == "stay" and T0 + 700 < s["t0"] < T0 + t5 - 100 for s in L.segments(pts2, acts=hike2))


# ---- stops on the way (L2 v12, v13) ----

MIDWAY = (52.3800, 4.9115)       # halfway HOME -> UNI
NORTH = (52.3950, 4.9115)        # 1.7 km north of MIDWAY


def _stays(segs):
    return [(round(s["lat"], 3), round(s["lon"], 3)) for s in segs if s["kind"] == "stay"]


def test_standing_still_on_the_way_is_part_of_the_trip():
    """Standing still on the way must not become a visit to whatever is nearby. 12 min still halfway, then on the
    same way: one trip, no visit there."""
    r1 = ride(1800, HOME, MIDWAY, 15)
    e1 = r1[-1]["t"] - T0
    r2 = ride(e1 + 720, MIDWAY, UNI, 15)
    e2 = r2[-1]["t"] - T0
    pts = still(0, 1790, HOME) + r1 + still(e1 + 30, e1 + 700, MIDWAY, every=20) + r2 + still(e2 + 10, e2 + 2400, UNI)
    segs = L.segments(L.l1(pts)[0])
    assert (round(MIDWAY[0], 3), round(MIDWAY[1], 3)) not in _stays(segs)
    assert len(_stays(segs)) == 2


def test_a_short_stop_at_a_new_spot_is_not_a_visit_even_when_you_turn_back():
    """A visit needs a decent amount of time at a new spot (12 min standing near home and back was a visit). At a
    spot never stopped at before, under 20 min is part of the trip whichever way it was left; 25 min is a visit; at
    a spot you keep going to (the shop and back) 12 min is a visit."""
    def there_and_back(mins):
        r1 = ride(1800, HOME, MIDWAY, 15)
        e1 = r1[-1]["t"] - T0
        r2 = ride(e1 + 60 * mins + 20, MIDWAY, HOME, 15)
        e2 = r2[-1]["t"] - T0
        return still(0, 1790, HOME) + r1 + still(e1 + 30, e1 + 60 * mins, MIDWAY, every=20) + r2 + still(e2 + 10, e2 + 2400, HOME)
    spot = (round(MIDWAY[0], 3), round(MIDWAY[1], 3))
    assert spot not in _stays(L.segments(L.l1(there_and_back(12))[0]))
    assert spot in _stays(L.segments(L.l1(there_and_back(25))[0]))
    known = [(T0 - 86400 * k, MIDWAY[0], MIDWAY[1]) for k in (2, 5)]
    assert spot in _stays(L.segments(L.l1(there_and_back(12))[0], known=known))


def test_a_spot_you_keep_stopping_at_is_a_visit_even_on_the_way():
    """A shop on the way to somewhere else: stopped at before, so it is a place, not a pause."""
    r1 = ride(1800, HOME, MIDWAY, 15)
    e1 = r1[-1]["t"] - T0
    r2 = ride(e1 + 720, MIDWAY, NORTH, 15)
    e2 = r2[-1]["t"] - T0
    pts = still(0, 1790, HOME) + r1 + still(e1 + 30, e1 + 700, MIDWAY, every=20) + r2 + still(e2 + 10, e2 + 2400, NORTH)
    known = [(T0 - 86400 * k, MIDWAY[0], MIDWAY[1]) for k in (2, 5)]
    assert (round(MIDWAY[0], 3), round(MIDWAY[1], 3)) in _stays(L.segments(L.l1(pts)[0], known=known))
    assert (round(MIDWAY[0], 3), round(MIDWAY[1], 3)) not in _stays(L.segments(L.l1(pts)[0], known=known[:1]))


def test_a_long_stop_on_the_way_is_still_a_visit():
    """Half an hour somewhere on the way is a visit wherever it is."""
    r1 = ride(1800, HOME, MIDWAY, 15)
    e1 = r1[-1]["t"] - T0
    r2 = ride(e1 + 1830, MIDWAY, UNI, 15)
    e2 = r2[-1]["t"] - T0
    pts = still(0, 1790, HOME) + r1 + still(e1 + 30, e1 + 1800, MIDWAY, every=20) + r2 + still(e2 + 10, e2 + 2400, UNI)
    assert (round(MIDWAY[0], 3), round(MIDWAY[1], 3)) in _stays(L.segments(L.l1(pts)[0]))


def test_a_spot_you_keep_pausing_at_becomes_a_place():
    """The third stop at one spot on the way is a visit even if the first two were pauses:
    pauses count, and are kept on the trip so an incremental rebuild remembers them."""
    pts, t = still(0, 1790, HOME), 1800
    for k in range(3):
        r1 = ride(t, HOME, MIDWAY, 15)
        e1 = r1[-1]["t"] - T0
        r2 = ride(e1 + 720, MIDWAY, NORTH, 15)
        e2 = r2[-1]["t"] - T0
        r3 = ride(e2 + 1830, NORTH, HOME, 15)
        e3 = r3[-1]["t"] - T0
        pts += r1 + still(e1 + 30, e1 + 700, MIDWAY, every=20) + r2 + still(e2 + 10, e2 + 1800, NORTH) + r3 \
            + still(e3 + 10, e3 + 1800, HOME)
        t = e3 + 1810
    segs = L.segments(L.l1(pts)[0])
    at = [s for s in segs if s["kind"] == "stay" and L.dist((s["lat"], s["lon"]), MIDWAY) < 50]
    paused = [p for s in segs if s["kind"] == "trip" for p in s["info"].get("pauses", [])]
    assert len(at) == 1 and len(paused) == 2 and at[0]["t0"] > max(p["t0"] for p in paused)
    # an incremental rebuild from the third ride, given the two pauses as earlier stops, agrees
    third = [x for x in pts if x["t"] >= at[0]["t0"] - 1500]
    known = [(p["t0"], p["lat"], p["lon"]) for p in paused]
    assert any(s["kind"] == "stay" and L.dist((s["lat"], s["lon"]), MIDWAY) < 50
               for s in L.segments(L.l1(third)[0], known=known))


def _hike_with_stops(stop_min=(30, 73)):
    """Walk, stand still, walk, stand still, walk: all on the watch, far from anywhere stopped at before."""
    kw = dict(dev="watch", kind="watch", stream="garmin", source="garmin", acc=5.0)
    pts, t, at = still(0, 590, HOME), 600, HOME
    marks = []
    for k, m in enumerate(stop_min + (None,)):
        nxt = (at[0], at[1] + 0.0250)
        w = ride(t, at, nxt, 3.5, every=4, **kw)
        pts += w
        t, at = w[-1]["t"] - T0 + 4, nxt
        if m:
            pts += still(t, t + m * 60, at, every=10, **kw)
            marks.append((t, t + m * 60))
            t += m * 60 + 10
    return pts, marks, t


def test_stops_inside_one_hike_are_pauses_not_a_split_route():
    """A stop on a ridge and a long one at the summit used to make three walks. Inside one Garmin hike
    (20+ min of it on both sides) a stop at a new spot is a pause: one trip, both stops kept in info.pauses."""
    pts, marks, end = _hike_with_stops()
    hike = [(T0 + 600, T0 + end, "hiking", 7)]
    segs = L.segments(pts, acts=hike)
    walks = [x for x in segs if x["kind"] == "trip" and x["t0"] > T0 + 590]
    assert len(walks) == 1 and walks[0]["info"]["activity"]["type"] == "hiking"
    ps = walks[0]["info"]["pauses"]          # the stay's edges are the walk in/out trimmed off: times within 3 min
    assert len(ps) == 2 and all(abs(p["t0"] - T0 - a) < 180 and abs(p["t1"] - T0 - b) < 180 for p, (a, b) in zip(ps, marks))
    assert not [x for x in segs if x["kind"] == "stay" and x["t0"] > T0 + 700]
    # the watch paused at the summit (a silence over the 45 min gap limit inside the pause) is not a hole in the route
    pts3, marks3, end3 = _hike_with_stops()
    sil = [x for x in pts3 if not (T0 + marks3[1][0] + 600 < x["t"] < T0 + marks3[1][1] - 600)]
    segs3 = L.segments(sil, acts=[(T0 + 600, T0 + end3, "hiking", 7)])
    assert not [x for x in segs3 if x["kind"] == "gap"], "one route, the silence is inside the stop"
    assert len([x for x in segs3 if x["kind"] == "trip" and x["t0"] > T0 + 590]) == 1
    # the same stops in a ride (a shop, a cafe) or with no activity stay visits
    for acts in ([(T0 + 600, T0 + end, "cycling", 8)], []):
        segs = L.segments(pts, acts=acts)
        assert len([x for x in segs if x["kind"] == "stay" and x["t0"] > T0 + 700]) == 2
    # a long stop at the end of the hike (activity stops within 20 min of it) is a visit, not a pause
    hike_end = [(T0 + 600, T0 + marks[1][0] + 600, "hiking", 9)]
    assert len([x for x in L.segments(pts, acts=hike_end) if x["kind"] == "stay" and x["t0"] > T0 + marks[1][0] - 300]) == 1
