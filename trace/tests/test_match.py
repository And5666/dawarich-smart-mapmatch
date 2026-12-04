"""L3 matched journeys + activities as ground truth. Pure tests run anywhere; DB tests need TRACE_TEST_DSN."""
import json
import os
import sys
from datetime import datetime, timedelta, timezone

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "server"))
import pytest

DSN = os.environ.get("TRACE_TEST_DSN")
os.environ.setdefault("TRACE_DSN", DSN or "postgresql://x@127.0.0.1:1/x")
os.environ["TRACE_EVENTS"] = "/dev/null"
from trace import layers as L
from trace import match as M

sys.path.insert(0, os.path.dirname(__file__))
from test_layers import HOME, T0, UNI, day, ride, still  # noqa: E402


# ------------------------------------------------------------- activities -> L2 ----

def test_activity_ride_sets_bike_even_when_slow():
    pts = still(0, 1790, HOME) + ride(1800, HOME, UNI, 6.5) + still(1800 + 1700, 1800 + 4000, UNI)
    plain = [s for s in L.segments(pts) if s["kind"] == "trip"]
    assert [s["mode"] for s in plain] == ["walk"]            # 6.5 km/h uphill pushing: speed says walk
    acts = [(T0 + 1790, T0 + 3600, "cycling", "123")]
    seg = [s for s in L.segments(pts, acts=acts) if s["kind"] == "trip"]
    assert seg[0]["mode"] == "bike"
    assert seg[0]["info"]["speed_mode"] == "walk"
    assert seg[0]["info"]["activity"]["id"] == "123"


def test_activity_needs_half_the_leg_and_ignores_climbing():
    pts = day(kmh=6.5)
    acts = [(T0 + 1800, T0 + 1900, "cycling", "1"), (T0 + 1800, T0 + 4000, "bouldering", "2")]
    seg = [s for s in L.segments(pts, acts=acts) if s["kind"] == "trip"][0]
    assert seg["mode"] == "walk" and seg["info"]["activity"]["type"] == "bouldering" and "speed_mode" not in seg["info"]


# ------------------------------------------------------------- L3 pure ----

def _seg(i, kind, a, b, **info):
    t = lambda x: datetime.fromtimestamp(T0 + x, timezone.utc)
    return {"id": i, "kind": kind, "t0": t(a), "t1": t(b), "info": info}


def test_journeys_join_legs_and_gaps_between_stays():
    segs = [_seg(1, "stay", 0, 100), _seg(2, "trip", 100, 200), _seg(3, "gap", 200, 3000), _seg(4, "trip", 3000, 3100),
            _seg(5, "stay", 3100, 5000), _seg(6, "trip", 5000, 5600, open=True)]
    js = M.journeys(segs)
    assert [j["seg_ids"] for j in js] == [[2, 3, 4], [6]]
    assert js[0]["t0"] == segs[1]["t0"] and js[0]["t1"] == segs[3]["t1"] and not js[0]["open"] and js[1]["open"]


def test_journeys_split_at_long_silence():
    segs = [_seg(1, "trip", 0, 600), _seg(2, "gap", 600, 600 + 4 * 3600), _seg(3, "trip", 600 + 4 * 3600, 600 + 4 * 3600 + 900),
            _seg(4, "gap", 15600, 15600 + 3000), _seg(5, "trip", 18600, 19000)]
    assert [j["seg_ids"] for j in M.journeys(segs)] == [[1], [3, 4, 5]]


def test_overrides_activity_then_edit_wins():
    acts = [(100, 900, "cycling", "a1"), (0, 50, "cycling", "a2"), (200, 800, "bouldering", "a3")]
    edits = [(400, 500, "mode", {"mode": "train"}, 7), (300, 350, "keep_gap", None, 8)]
    ov, opts, why = M.overrides_and_options(0, 1000, acts, edits)
    assert ov == [{"t0": 400, "t1": 500, "mode": "train"}]            # your edit replaces the overlapping ride
    assert opts == {"keep_gaps": [[300, 350]]}
    assert why == ["activity:a1", "edit:7", "edit:8"]                    # a2 under 60 s, a3 no GPS mode
    ov2, _, _ = M.overrides_and_options(0, 1000, acts, [])
    assert ov2 == [{"t0": 100, "t1": 900, "mode": "cycle"}]


def test_hash_changes_with_inputs():
    fx = [{"id": 1}, {"id": 2}]
    h = M.input_hash("2.12.10", fx, [], {})
    assert h == M.input_hash("2.12.10", list(fx), [], {})
    assert h != M.input_hash("2.12.11", fx, [], {})
    assert h != M.input_hash("2.12.10", fx + [{"id": 3}], [], {})
    assert h != M.input_hash("2.12.10", fx, [{"t0": 1, "t1": 2, "mode": "walk"}], {})


def test_compact_keeps_pieces_and_mode_km():
    res = {"segments": [{"mode": "cycle", "pieces": [{"kind": "matched", "km": 2.5, "coords": [[52.3734567, 4.9, 10.4, 1]]},
                                                     {"kind": "filled", "km": 0.5, "coords": [[52.1, 5.3, 20, 0]]}]},
                        {"mode": "stay", "pieces": [{"kind": "stay", "km": 0, "coords": [[52.2, 5.2, 30, 1]]}]}],
           "dropped": [{}]}
    c = M.compact(res)
    assert c["status"] == "ok" and c["km"] == 3.0 and c["modes"] == {"cycle": 3.0}
    assert c["result"]["pieces"][0]["c"] == [[52.373457, 4.9, 10]] and c["result"]["dropped"] == 1
    rec = {"segments": [{"mode": "cycle", "pieces": [{"kind": "recorded", "km": 1, "coords": []}]}]}
    assert M.compact(rec)["status"] == "raw"


# ------------------------------------------------------------- L3 + DB ----

needs_db = pytest.mark.skipif(not DSN, reason="no TRACE_TEST_DSN")


class FakeEngine:
    ENGINE_VERSION = "9.9.9"

    def __init__(self):
        self.calls, self.fail = [], False

    def match_trip(self, points, overrides=None, options=None):
        self.calls.append((len(points), overrides, options))
        if self.fail:
            raise RuntimeError("Valhalla not answering")
        c = [[p["lat"], p["lon"], p["timestamp"], 1] for p in points]
        return {"segments": [{"mode": "cycle", "pieces": [{"kind": "matched", "km": 3.0, "coords": c}]}],
                "dropped": [], "quality": {"p50": 4}}


@pytest.fixture()
def conn():
    import psycopg
    from trace import db
    with psycopg.connect(DSN) as c:
        c.execute("DROP SCHEMA public CASCADE; CREATE SCHEMA public;"); c.commit()   # throwaway test DB only
        db.migrate(c)
        c.commit()
        yield c


def _insert(conn, pts):
    from test_layers import _insert as ins
    return ins(conn, pts)


def _live(conn):
    return conn.execute("SELECT status, n_in, km, quality->'inputs' FROM layer_match WHERE superseded_at IS NULL "
                        "ORDER BY t0").fetchall()


@needs_db
def test_run_matches_once_then_only_on_change(conn):
    _insert(conn, day())
    L.rebuild(conn)
    eng = FakeEngine()
    later = datetime.fromtimestamp(T0 + 86400, timezone.utc)
    r = M.run(conn, api=eng, now=later)
    assert r["matched"] == 1 and len(eng.calls) == 1
    live = _live(conn)
    assert len(live) == 1 and live[0][0] == "ok" and live[0][2] == 3.0
    r = M.run(conn, api=eng, now=later)                     # nothing new: not even looked at
    assert r["checked"] == 0 and len(eng.calls) == 1
    # a late fix inside the ride: same journey bounds, new input -> matched again, old row kept
    mid = ride(1800, HOME, UNI, 18)[10]
    mid = dict(mid, t=mid["t"] + 2, lat=mid["lat"] + 0.00001)
    _insert(conn, [mid])
    L.rebuild(conn)
    r = M.run(conn, api=eng, now=later)
    assert r["matched"] == 1 and r["superseded"] == 1
    assert conn.execute("SELECT count(*) FROM layer_match").fetchone()[0] == 2
    assert len(_live(conn)) == 1


@needs_db
def test_failure_retries_and_never_replaces_a_good_result(conn):
    _insert(conn, day())
    L.rebuild(conn)
    later = datetime.fromtimestamp(T0 + 86400, timezone.utc)
    eng = FakeEngine()
    eng.fail = True
    r = M.run(conn, api=eng, now=later)
    assert r["failed"] == 1 and _live(conn)[0][0] == "failed"
    r = M.run(conn, api=eng, now=later)                     # retried, but no new row per retry
    assert r["failed"] == 1 and conn.execute("SELECT count(*) FROM layer_match").fetchone()[0] == 1
    eng.fail = False
    r = M.run(conn, api=eng, now=later)
    assert r["matched"] == 1 and [x[0] for x in _live(conn)] == ["ok"]
    eng.fail = True                                          # engine bump while Valhalla is down: good row stays
    eng.ENGINE_VERSION = "9.9.10"
    r = M.run(conn, api=eng, now=later)
    assert r["failed"] == 1 and [x[0] for x in _live(conn)] == ["ok"]


@needs_db
def test_activities_and_edits_reach_the_engine(conn):
    _insert(conn, day())
    acts = [{"ext_id": "55", "t0": datetime.fromtimestamp(T0 + 1700, timezone.utc),
             "t1": datetime.fromtimestamp(T0 + 3000, timezone.utc), "type": "cycling", "km": 3.0, "has_gps": True}]
    for a in acts:                                   # any importer adds rows like this (source + ext_id unique)
        conn.execute("INSERT INTO activity(source, ext_id, t0, t1, type, km, has_gps) VALUES ('test', %s, %s, %s, %s, %s, %s)",
                     (a["ext_id"], a["t0"], a["t1"], a["type"], a["km"], a["has_gps"]))
    conn.commit()
    L.rebuild(conn)
    later = datetime.fromtimestamp(T0 + 86400, timezone.utc)
    eng = FakeEngine()
    M.run(conn, api=eng, now=later)
    assert eng.calls[-1][1][0]["mode"] == "cycle"
    t = lambda x: datetime.fromtimestamp(T0 + x, timezone.utc)
    conn.execute("INSERT INTO match_edit(t0, t1, kind, value, source) VALUES (%s,%s,'mode','{\"mode\":\"walk\"}','test')",
                 (t(2000), t(2100)))
    conn.commit()
    M.run(conn, api=eng, now=later)
    assert {"t0": int(T0 + 2000), "t1": int(T0 + 2100), "mode": "walk"} in eng.calls[-1][1]
    eid = conn.execute("SELECT id FROM match_edit").fetchone()[0]
    conn.execute("INSERT INTO match_edit(t0, t1, kind, value, source) VALUES (%s,%s,'revoke',%s,'test')",
                 (t(2000), t(2100), json.dumps({"id": eid})))
    conn.commit()
    M.run(conn, api=eng, now=later)
    assert eng.calls[-1][1] and all(o["mode"] == "cycle" for o in eng.calls[-1][1])
    with pytest.raises(Exception):
        conn.execute("DELETE FROM match_edit"); conn.commit()
    conn.rollback()


@needs_db
def test_phone_heading_reaches_the_engine(conn):
    """The engine's heading check (engine 2.13.3) needs each fix's course; without it the check does nothing."""
    from trace import db
    db.insert_fixes(conn, [{"device_slug": p["device"], "device_kind": p["kind"], "stream": p["stream"],
                            "ts": datetime.fromtimestamp(p["t"], timezone.utc), "lat": p["lat"], "lon": p["lon"],
                            "acc": p["acc"], "alt": None, "vacc": None, "speed": 1.3, "course": 90.5, "battery": None,
                            "battery_state": None, "source": p["source"], "origin_ref": None, "extra": None}
                           for p in day()])
    conn.commit()
    L.rebuild(conn)
    eng, pts = FakeEngine(), []
    real = eng.match_trip
    eng.match_trip = lambda points, *a, **k: (pts.extend(points), real(points, *a, **k))[1]
    M.run(conn, api=eng, now=datetime.fromtimestamp(T0 + 86400, timezone.utc))
    assert pts and all(p["course"] == 90.5 and p["velocity"] == 1.3 for p in pts)


@needs_db
def test_the_stays_either_side_reach_the_engine(conn):
    """Engine 2.13.3 joins the line to the stops' dots: each journey gets the dots of the stays it
    leaves and reaches, and they are part of what decides whether it is matched again."""
    _insert(conn, day())
    L.rebuild(conn)
    eng, got = FakeEngine(), []
    real = eng.match_trip
    eng.match_trip = lambda points, ov=None, opts=None: (got.append(opts), real(points, ov, opts))[1]
    M.run(conn, api=eng, now=datetime.fromtimestamp(T0 + 86400, timezone.utc))
    stays = conn.execute("SELECT lat, lon FROM layer_seg WHERE kind = 'stay' AND superseded_at IS NULL ORDER BY t0").fetchall()
    assert got and "stops" in got[0]
    s = got[0]["stops"]
    assert s["start"] == [round(stays[0][0], 6), round(stays[0][1], 6)]
    assert s["end"] == [round(stays[1][0], 6), round(stays[1][1], 6)]
    h1 = M.input_hash("e", [], [], {"stops": s})
    h2 = M.input_hash("e", [], [], {"stops": {**s, "start": [s["start"][0] + 0.001, s["start"][1]]}})
    assert h1 != h2


@needs_db
def test_open_journey_waits(conn):
    pts = still(0, 1790, HOME) + ride(1800, HOME, UNI, 18)
    _insert(conn, pts)
    L.rebuild(conn)
    eng = FakeEngine()
    soon = datetime.fromtimestamp(pts[-1]["t"] + 300, timezone.utc)
    r = M.run(conn, api=eng, now=soon)
    assert r["open"] == 1 and not eng.calls
    r = M.run(conn, api=eng, now=soon + timedelta(hours=1))
    assert r["matched"] == 1


@needs_db
def test_api_match(conn):
    from fastapi.testclient import TestClient
    from trace import app as A, db
    _insert(conn, day())
    L.rebuild(conn)
    M.run(conn, api=FakeEngine(), now=datetime.fromtimestamp(T0 + 86400, timezone.utc))
    os.environ["TRACE_DSN"] = DSN
    db.DSN = DSN
    c = TestClient(A.app)
    d = datetime.fromtimestamp(T0, timezone.utc).date().isoformat()
    j = c.get("/api/match?date=" + d).json()
    assert j["journeys"][0]["status"] == "ok" and j["journeys"][0]["pieces"][0]["kind"] == "matched"
    assert j["journeys"][0]["modes"] == {"cycle": 3.0}


def test_straight_join_mode_must_fit_its_speed():
    lisbon, schiphol = [38.774, -9.134, 0], [52.310, 4.768, 11160]          # ~1,850 km in 3 h 06
    assert M.straight_mode("walk", [lisbon, schiphol]) == "flight"
    a, b = [52.37, 4.89, 0], [52.37, 4.94, 600]                        # 3.5 km in 10 min = 21 km/h
    assert M.straight_mode("walk", [a, b]) == "unknown"
    assert M.straight_mode("cycle", [a, b]) == "cycle"
    res = {"segments": [{"mode": "walk", "pieces": [{"kind": "straight", "km": 1850.0, "coords": [lisbon + [1], schiphol + [1]]},
                                                    {"kind": "matched", "km": 1.0, "coords": []}]}]}
    c = M.compact(res)
    assert c["modes"] == {"flight": 1850.0, "walk": 1.0} and c["result"]["pieces"][0]["mode"] == "flight"


def test_flight_leg_in_l2():
    lisbon = (38.774, -9.134)
    pts = still(0, 1790, lisbon) + still(1800 + 11160, 1800 + 14000, (52.310, 4.768))
    segs = L.segments(pts)
    assert [(s["kind"], s["mode"]) for s in segs] == [("stay", None), ("gap", "flight"), ("stay", None)]


# ------------------------------------------------------------- stats ----

def test_stats_prefers_matched_journeys_and_keeps_flights_out_of_heat():
    from trace import stats as ST
    from datetime import date
    t = lambda h, m=0: datetime(2026, 11, 30, h, m, tzinfo=timezone.utc)
    trips = [{"kind": "trip", "t0": t(9), "t1": t(9, 20), "km": 4.0, "mode": "bike"},        # inside the match
             {"kind": "trip", "t0": t(12), "t1": t(12, 30), "km": 2.0, "mode": "walk"},       # not matched yet
             {"kind": "gap", "t0": t(15), "t1": t(18), "km": 1400.0, "mode": "flight"},
             {"kind": "gap", "t0": t(20), "t1": t(21), "km": 3.0, "mode": None}]             # silence: not counted
    matches = [{"t0": t(9), "t1": t(9, 25), "modes": {"cycle": 4.4, "walk": 0.2}, "status": "ok"},
               {"t0": t(10), "t1": t(10, 5), "modes": None, "status": "failed"}]
    stays = [{"t0": t(0), "t1": t(9), "name": "home"}, {"t0": t(9, 25), "t1": t(12), "name": "Uni"},
             {"t0": t(13), "t1": t(14), "name": "Uni"}]
    r = ST.summarise(trips, matches, stays, {"2026-11-30": 500}, date(2026, 11, 30), date(2026, 12, 1))
    abroad = [{"kind": "trip", "t0": t(14), "t1": t(14, 20), "km": 3.0, "mode": "bike"}]
    raw = [{"t0": t(14), "t1": t(14, 25), "modes": {"drive": 3.2}, "status": "raw"}]
    r2 = ST.summarise(abroad, raw, [], {"2026-11-30": 50}, date(2026, 11, 30), date(2026, 11, 30))
    assert r2["by_mode"] == {"cycle": 3.0}             # no map: L2's legs, not the engine's speed guess
    d = r["days"][0]
    assert d["by_mode"] == {"flight": 1400.0, "cycle": 4.4, "walk": 2.2}
    assert d["trips"] == 3 and d["moving_min"] == 25 + 30 + 180 and d["stays"] == 3
    assert d["heat"] == 3                      # 6.6 km on the ground
    assert r["places"] == 2 and r["days"][1]["heat"] == 0 and r["distance_meters"] == 1406600


@needs_db
def test_api_stats(conn):
    from fastapi.testclient import TestClient
    from trace import app as A, db
    _insert(conn, day())
    L.rebuild(conn)
    os.environ["TRACE_DSN"] = DSN
    db.DSN = DSN
    c = TestClient(A.app)
    d = datetime.fromtimestamp(T0, timezone.utc).date().isoformat()
    j = c.get("/api/stats?start=%s&end=%s" % (d, d)).json()
    assert j["days"][0]["by_mode"].get("cycle", 0) > 2.5 and j["points"] > 100
    assert c.get("/api/stats?start=2026-12-02&end=2026-12-01").status_code == 400


# ------------------------------------------------------------- places + heat ----

def test_group_places():
    from trace import explore as E
    t = lambda h: datetime(2026, 11, 30, h, tzinfo=timezone.utc)
    rows = [("home", "home", t(0), t(8), 52.37, 4.89), ("Uni", "place", t(9), t(12), 52.4, 4.9),
            ("home", "home", t(13), t(20), 52.3702, 4.8898), ("Uni", "place", t(21), t(22), 52.4, 4.9),
            ("home", "home", t(22), t(23), 52.3701, 4.8899)]
    p = E.group_places(rows)
    assert [x["name"] for x in p] == ["home", "Uni"]
    assert p[0]["visits"] == 3 and p[0]["minutes"] == 16 * 60 and p[0]["lat"] == 52.3701 and p[0]["last"] == t(23)


@needs_db
def test_api_places_and_heat(conn):
    from fastapi.testclient import TestClient
    from trace import app as A, db
    _insert(conn, day())
    L.rebuild(conn)
    conn.execute("INSERT INTO seg_name(seg_id, name, type, places_ver) SELECT id, 'home', 'home', 't' FROM layer_seg "
                 "WHERE kind = 'stay' ORDER BY t0 LIMIT 1")
    conn.commit()
    os.environ["TRACE_DSN"] = DSN
    db.DSN = DSN
    c = TestClient(A.app)
    pl = c.get("/api/places").json()["places"]
    assert pl[0]["name"] == "home" and pl[0]["visits"] == 1
    d = datetime.fromtimestamp(T0, timezone.utc).date().isoformat()
    h = c.get("/api/heat?start=%s&end=%s" % (d, d)).json()
    assert h["cells"] and h["max"] >= 20                 # ~40 min still at uni = 20+ minutes in one cell
    lat, lon, n = max(h["cells"], key=lambda x: x[2])
    assert abs(lat - UNI[0]) < 0.001 and abs(lon - UNI[1]) < 0.001      # longest stay of the test day
    assert c.get("/api/heat").json()["cells"]           # all time


# ------------------------------------------------------------- vector tiles ----

@needs_db
def test_route_tiles_and_bounds(conn):
    """Month / all-time maps come as vector tiles cut from route_line (loading every point of a long history is too slow)."""
    from fastapi.testclient import TestClient
    from trace import app as A, db, tiles
    _insert(conn, day())
    L.rebuild(conn)
    M.run(conn, api=FakeEngine(), now=datetime.fromtimestamp(T0 + 86400, timezone.utc))
    assert tiles.sync(conn) >= 1 and tiles.sync(conn) == 0                   # once per live match
    os.environ["TRACE_DSN"] = DSN
    db.DSN = DSN
    c = TestClient(A.app)
    b = c.get("/api/routes/bounds").json()["bounds"]
    assert abs(b[0][0] - 52.38) < 0.01 and b[0][1] < b[1][1]
    import math
    z = 14
    x = int((HOME[1] + 180) / 360 * 2 ** z)
    y = int((1 - math.asinh(math.tan(math.radians(HOME[0]))) / math.pi) / 2 * 2 ** z)
    r = c.get("/api/tiles/%d/%d/%d.pbf" % (z, x, y))
    assert r.status_code == 200 and r.headers["content-type"] == "application/x-protobuf" and len(r.content) > 20
    assert b"routes" in r.content and b"cycle" in r.content
    d = datetime.fromtimestamp(T0, timezone.utc).date()
    assert len(c.get("/api/tiles/%d/%d/%d.pbf?start=2020-01-01&end=2020-01-02" % (z, x, y)).content) == 0
    assert len(c.get("/api/tiles/%d/%d/%d.pbf?start=%s&end=%s" % (z, x, y, d, d)).content) > 20
    assert c.get("/api/tiles/3/99/0.pbf").status_code == 400
    assert c.get("/api/tiles/0/0/0.pbf").status_code == 200


def test_compact_keeps_the_engines_unlinked_mark_but_not_on_flights():
    """A short straight the engine left unlinked (across water) must not be drawn; a flight's straight still is."""
    from trace import match as M
    walk = {"kind": "straight", "km": 0.19, "unlinked": True, "coords": [[52.37, 4.89, 0], [52.3715, 4.8915, 200]]}
    fly = {"kind": "straight", "km": 1450.0, "unlinked": True, "coords": [[41.8, 12.25, 0], [52.31, 4.76, 9000]]}
    res = {"segments": [{"mode": "walk", "pieces": [walk]}, {"mode": "walk", "pieces": [fly]}]}
    out = M.compact(res)["result"]["pieces"]
    assert out[0].get("u") is True and out[1]["mode"] == "flight" and not out[1].get("u")


def test_a_drawn_stretch_counts_as_the_mode_around_it():
    """A drawn stretch goes to the engine as mode "raw" so the clicks are kept as they are; it must still count as
    walking, not drop out of the walking distance."""
    def seg(mode, kind, t0, t1, km):
        return {"mode": mode, "pieces": [{"kind": kind, "km": km, "coords": [[52.37, 4.893, t0], [52.371, 4.8934, t1]]}]}
    res = {"segments": [seg("walk", "matched", 0, 575, 0.8), seg("raw", "join", 575, 594, 0.025),
                        seg("raw", "raw", 594, 702, 0.158), seg("walk", "matched", 702, 869, 0.3)], "dropped": []}
    drawn = [{"id": 7, "t0": 594, "t1": 702}]
    c = M.compact(res, drawn)
    assert c["modes"] == {"walk": round(0.8 + 0.025 + 0.158 + 0.3, 3)}
    assert [p["mode"] for p in c["result"]["pieces"]] == ["walk"] * 4
    plain = M.compact(res)                                # a raw stretch nobody drew stays as recorded
    assert plain["modes"] == {"walk": 1.1}


@needs_db
def test_a_journey_logged_only_by_phones_is_put_on_the_map(conn):
    """A phone logging every few seconds made the engine keep walks exactly as recorded (meant for the watch): a line
    wandering through buildings. A phone-only journey is matched (snap_recorded); a watch journey is left to the
    engine; the user's own Snap edit wins."""
    from test_layers import f as fx
    _insert(conn, day())                                       # phone fixes
    L.rebuild(conn)
    eng = FakeEngine()
    later = datetime.fromtimestamp(T0 + 86400, timezone.utc)
    M.run(conn, api=eng, now=later)
    assert len(eng.calls) == 1 and (eng.calls[0][2] or {}).get("snap_recorded") is True
    watch = [dict(p, kind="watch") for p in day()]
    assert M.phone_snap({}, watch) == {}
    assert M.phone_snap({}, watch[:3] + day()[3:]) == {}       # partly watch: the engine judges per stretch
    assert M.phone_snap({"snap_recorded": False}, day()) == {"snap_recorded": False}
    assert fx(0, 1, 1)["kind"] == "phone"
