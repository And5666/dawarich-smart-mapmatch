"""Map matcher: the new match_edit kinds reaching the engine, and every /api/matcher endpoint. DB tests need TRACE_TEST_DSN."""
import json
import os
import sys
from datetime import datetime, timedelta, timezone

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "server"))
sys.path.insert(0, os.path.dirname(__file__))
import pytest

DSN = os.environ.get("TRACE_TEST_DSN")
os.environ.setdefault("TRACE_DSN", DSN or "postgresql://x@127.0.0.1:1/x")
os.environ["TRACE_EVENTS"] = "/dev/null"
os.environ.setdefault("TRACE_WARM", "0")
from trace import layers as L
from trace import match as M
from trace import matcher as MM
from test_layers import T0, day  # noqa: E402
from test_match import FakeEngine, _seg, needs_db  # noqa: E402

H = {"X-Trace": "1", "Content-Type": "application/json"}
LATER = datetime.fromtimestamp(T0 + 86400, timezone.utc)
T = lambda x: datetime.fromtimestamp(T0 + x, timezone.utc)


# ------------------------------------------------------------- pure ----
def test_journeys_split_at_cut_shares_no_fix():
    segs = [_seg(1, "trip", 100, 300), _seg(2, "gap", 300, 600), _seg(3, "trip", 600, 900)]
    assert len(M.journeys(segs)) == 1
    js = M.journeys(segs, [T0 + 450])
    assert [(j["t0"].timestamp() - T0, j["t1"].timestamp() - T0) for j in js] == [(100, 449), (450, 900)]
    assert [j["seg_ids"] for j in js] == [[1, 2], [2, 3]]
    assert M.journeys(segs, [T0 + 50, T0 + 900, T0 + 5000]) == M.journeys(segs)       # cuts outside / on an edge: nothing


def test_new_edit_kinds_in_overrides_and_options():
    acts = [(0, 1000, "cycling", "a1")]
    ed = [(100, 200, "revert_gps", None, 1), (0, 1000, "recalc", None, 2), (0, 1000, "lock", {"locked": True}, 3),
          (500, 500, "split", None, 4), (0, 1000, "fix_flag", {"ids": [1], "excluded": True}, 5),
          (0, 1000, "checked", {"checked": True}, 6)]
    ov, opts, why = M.overrides_and_options(0, 1000, acts, ed)
    assert opts == {"match_modes": [], "_recalc": 2, "_lock": True}
    assert ov == [{"t0": 0, "t1": 99, "mode": "cycle"}, {"t0": 200, "t1": 1000, "mode": "cycle"}] or all(o["mode"] == "cycle" for o in ov)
    assert not any(o["t0"] < 150 < o["t1"] and o["t0"] >= 100 for o in ov)
    assert "edit:5" in why and "edit:6" in why
    _, opts, _ = M.overrides_and_options(0, 1000, [], ed + [(0, 1000, "lock", {"locked": False}, 7)])
    assert "_lock" not in opts
    h1 = M.input_hash("1", [{"id": 1}], [], {"_recalc": 2})
    assert h1 != M.input_hash("1", [{"id": 1}], [], {"_recalc": 3}) != M.input_hash("1", [{"id": 1}], [], {})


def test_needs_review_and_piece_kind():
    assert MM.needs_review({"unsure_frac": 0.3}) and MM.needs_review({"p95": 90}) and not MM.needs_review({}) \
        and not MM.needs_review({"unsure_frac": 0.3, "no_map_frac": 0.5})
    assert MM.piece_kind({"kind": "straight", "u": True}) == "unlinked" and MM.piece_kind({"kind": "filled"}) == "filled"


def test_l1_reports_why_a_fix_was_left_out():
    from test_layers import still
    pts = still(0, 600, (52.38, 4.9))
    pts[3] = dict(pts[3], acc=900.0)
    why = {}
    kept, out = L.l1(pts, why)
    assert why == {pts[3]["id"]: "acc"} and out["acc"] == 1 and len(kept) == len(pts) - 1
    assert L.l1(pts)[1] == out                                   # same answer without `why`


# ------------------------------------------------------------- DB + API ----
@pytest.fixture()
def api(tmp_path):
    os.environ.update(TRACE_DSN=DSN, TRACE_EVENTS=str(tmp_path / "ev.jsonl"), TRACE_DAWARICH_URL="")
    import psycopg
    with psycopg.connect(DSN) as c:
        c.execute("DROP SCHEMA public CASCADE; CREATE SCHEMA public;"); c.commit()
    import importlib
    from trace import db, app as appmod, events
    db._pool = None
    db.DSN = DSN
    events.PATH = str(tmp_path / "ev.jsonl")
    importlib.reload(appmod)
    from fastapi.testclient import TestClient
    with TestClient(appmod.app) as c:
        yield c


def seed(api, fixes=None):
    from trace import db
    from test_layers import _insert
    import psycopg
    with psycopg.connect(DSN) as c:
        _insert(c, fixes or day())
        L.rebuild(c)
        c.commit()
        eng = FakeEngine()
        M.run(c, api=eng, now=LATER)
        return eng


def rerun(eng):
    import psycopg
    with psycopg.connect(DSN) as c:
        return M.run(c, api=eng, now=LATER)


def post(api, path, body=None, headers=H):
    return api.post("/api/matcher" + path, content=json.dumps(body if body is not None else {}), headers=headers)


def jid(api):
    js = api.get("/api/matcher/journeys?start=2026-12-01&end=2026-12-01").json()["journeys"]
    assert len(js) == 1
    return js[0]["id"]


@needs_db
def test_list_and_filters(api):
    seed(api)
    r = api.get("/api/matcher/journeys?start=2026-12-01&end=2026-12-01").json()
    j = r["journeys"][0]
    assert r["count"] == 1 and j["status"] == "ok" and j["modes"] == {"cycle": 3.0} and j["pieces"] == 1
    assert j["flags"] == [] and not j["locked"] and not j["checked"] and j["edits"] == 0
    q = lambda s: api.get("/api/matcher/journeys?start=2026-12-01&end=2026-12-01&" + s).json()["count"]
    assert q("mode=cycle") == 1 and q("mode=walk") == 0 and q("status=ok") == 1 and q("status=raw") == 0
    assert q("flag=straight") == 0 and q("flag=edited") == 0
    assert api.get("/api/matcher/journeys?start=2026-11-01&end=2026-11-02").json()["count"] == 0
    for bad in ("start=nope", "end=2026-13-40", "start=2026-12-02&end=2026-12-01", "start=2020-01-01&end=2026-12-01",
                "status=weird", "flag=weird", "mode=teleport", "limit=0", "limit=5000"):
        assert api.get("/api/matcher/journeys?" + bad).status_code in (400, 422), bad


@needs_db
def test_flags_straight_unlinked_dropped_low(api):
    import psycopg
    seed(api)
    with psycopg.connect(DSN) as c:
        pieces = [{"mode": "cycle", "kind": "matched", "km": 1, "c": [[52.38, 4.9, T0 + 1800], [52.38, 4.90, T0 + 1900]]},
                  {"mode": "walk", "kind": "straight", "km": 1, "c": [[52.38, 4.90, T0 + 1900], [52.38, 4.91, T0 + 2000]]},
                  {"mode": "walk", "kind": "straight", "u": True, "km": 1, "c": [[52.38, 4.91, T0 + 2000], [52.38, 4.92, T0 + 2100]]}]
        c.execute("UPDATE layer_match SET result = %s, quality = %s WHERE superseded_at IS NULL",
                  (json.dumps({"pieces": pieces, "dropped": 4}), json.dumps({"p95": 99})))
        c.commit()
    j = api.get("/api/matcher/journeys?start=2026-12-01&end=2026-12-01").json()["journeys"][0]
    assert {"straight", "unlinked", "dropped", "low", "unchecked"} <= set(j["flags"])
    d = api.get("/api/matcher/journeys/%d" % j["id"]).json()
    assert [p["kind"] for p in d["pieces"]] == ["matched", "straight", "unlinked"] and d["dropped"] == 4
    for f in ("straight", "unlinked", "dropped", "low", "unchecked"):
        assert api.get("/api/matcher/journeys?start=2026-12-01&end=2026-12-01&flag=" + f).json()["count"] == 1
    assert j["q"] == {"p95": 99} and "nomap" not in j["flags"]


@needs_db
def test_list_carries_quality_and_nomap_flag(api):
    import psycopg
    seed(api)
    q = {"p95": 12.5, "gap_m": 4.2, "unsure_frac": 0.1, "no_map_frac": 0.6, "secret_internal": 1}
    with psycopg.connect(DSN) as c:
        c.execute("UPDATE layer_match SET quality = %s WHERE superseded_at IS NULL", (json.dumps(q),))
        c.commit()
    j = api.get("/api/matcher/journeys?start=2026-12-01&end=2026-12-01").json()["journeys"][0]
    assert j["q"] == {"p95": 12.5, "gap_m": 4.2, "unsure_frac": 0.1, "no_map_frac": 0.6}      # only the keys the list uses
    assert "nomap" in j["flags"] and "low" not in j["flags"]                                      # no map here is not "needs a look"
    assert api.get("/api/matcher/journeys?start=2026-12-01&end=2026-12-01&flag=nomap").json()["count"] == 1


@needs_db
def test_detail_fixes_with_drop_reasons_and_excluded(api):
    import psycopg
    pts = day()
    pts[60] = dict(pts[60], acc=900.0)           # a poor fix inside the ride
    seed(api, pts)
    i = jid(api)
    d = api.get("/api/matcher/journeys/%d" % i).json()
    assert d["n_in"] > 100 and d["kept"] > 100 and d["left_out"].get("acc") == 1
    drops = [f for f in d["fixes"] if not f[6]]
    assert drops and drops[0][7] == "acc"
    good = next(f for f in d["fixes"] if f[6] and f[1] > T0 + 2000)
    assert post(api, "/journeys/%d/fixes" % i, {"ids": [good[0]], "excluded": True}).status_code == 201
    d = api.get("/api/matcher/journeys/%d" % i).json()
    assert next(f for f in d["fixes"] if f[0] == good[0])[6:] == [0, "excluded", 0]   # kept, why, moved by hand
    assert d["left_out"]["excluded"] == 1 and d["queued"] is False        # matched in the request


@needs_db
def test_every_edit_kind_reaches_the_engine(api):
    eng = seed(api)
    i = jid(api)
    n0 = len(eng.calls)
    start, end = T0 + 1800, T0 + 2300
    d = api.get("/api/matcher/journeys/%d" % i).json()
    lo, hi = d["pieces"][0]["c"][0][2], d["pieces"][0]["c"][-1][2]

    def last():
        rerun(eng)
        return eng.calls[-1]

    # mode, by range and by piece
    assert post(api, "/journeys/%d/mode" % i, {"mode": "walk", "t0": lo + 100, "t1": lo + 200}).status_code == 201
    c = last()
    assert {"t0": int(lo + 100), "t1": int(lo + 200), "mode": "walk"} in c[1] and len(eng.calls) == n0 + 1
    assert post(api, "/journeys/%d/mode" % i, {"mode": "train", "piece": 0}).status_code == 201
    assert {"t0": int(lo), "t1": int(hi), "mode": "train"} in last()[1]
    # gaps
    for action, key in (("keep", "keep_gaps"), ("force", "force_gaps"), ("route", "route_gaps")):
        assert post(api, "/journeys/%d/gap" % i, {"action": action, "t0": lo + 10, "t1": lo + 50}).status_code == 201
        assert last()[2][key] == [[int(lo + 10), int(lo + 50)]]
    # strict, snap
    assert post(api, "/journeys/%d/strict" % i, {"strict": True}).status_code == 201
    assert last()[2]["strength"] == "strict"
    assert post(api, "/journeys/%d/snap" % i, {"snap": False}).status_code == 201
    assert last()[2]["snap_recorded"] is False
    # revert to plain GPS: nothing snapped, our modes dropped
    assert post(api, "/journeys/%d/revert" % i).status_code == 201
    c = last()
    assert c[2]["match_modes"] == [] and not c[1]
    # the engine never sees our own keys
    assert not any(k.startswith("_") for k in c[2])
    # history lists everything, newest last
    h = api.get("/api/matcher/journeys/%d/edits" % i).json()["history"]
    assert [x["kind"] for x in h] == ["mode", "mode", "keep_gap", "force_gap", "route_gap", "strength", "snap", "revert_gps"]
    assert all(x["source"] == "matcher" and x["revoked_by"] is None for x in h)


@needs_db
def test_undo_revokes_latest_and_journey_matches_again(api):
    eng = seed(api)
    i = jid(api)
    assert post(api, "/journeys/%d/undo" % i).status_code == 404          # nothing yet
    post(api, "/journeys/%d/strict" % i, {"strict": True})
    post(api, "/journeys/%d/checked" % i, {"checked": True})
    rerun(eng)
    assert eng.calls[-1][2]["strength"] == "strict"
    n = len(eng.calls)
    r = post(api, "/journeys/%d/undo" % i).json()
    assert r["kind"] == "checked"                                         # latest first
    assert not api.get("/api/matcher/journeys/%d" % i).json()["checked"]
    r = post(api, "/journeys/%d/undo" % i).json()
    assert r["kind"] == "strength"
    rerun(eng)
    assert len(eng.calls) == n + 1 and "strength" not in (eng.calls[-1][2] or {}) or eng.calls[-1][2]["strength"] != "strict"
    h = api.get("/api/matcher/journeys/%d/edits" % i).json()["history"]
    assert [x["kind"] for x in h] == ["strength", "checked", "revoke", "revoke"]
    assert h[0]["revoked_by"] and h[1]["revoked_by"]
    assert post(api, "/journeys/%d/undo" % i).status_code == 404          # all withdrawn


@needs_db
def test_fix_exclusion_reaches_engine_and_undo_puts_it_back(api):
    eng = seed(api)
    i = jid(api)
    d = api.get("/api/matcher/journeys/%d" % i).json()
    n_in = d["n_in"]
    ids = [f[0] for f in d["fixes"] if f[6]][100:103]
    assert post(api, "/journeys/%d/fixes" % i, {"ids": ids, "excluded": True}).json()["changed"] == 3
    rerun(eng)
    assert eng.calls[-1][0] == n_in - 3
    post(api, "/journeys/%d/undo" % i)
    rerun(eng)
    assert eng.calls[-1][0] == n_in
    import psycopg
    with psycopg.connect(DSN) as c:
        assert c.execute("SELECT count(*) FROM point_flag").fetchone()[0] == 6        # appended, never changed


@needs_db
def test_split_makes_two_journeys(api):
    eng = seed(api)
    i = jid(api)
    d = api.get("/api/matcher/journeys/%d" % i).json()
    mid = (d["pieces"][0]["c"][0][2] + d["pieces"][0]["c"][-1][2]) / 2
    res = post(api, "/journeys/%d/split" % i, {"at": mid}).json()
    assert res["matched"]["ok"] and res["matched"]["matched"] == 2      # both halves matched in the request
    js = api.get("/api/matcher/journeys?start=2026-12-01&end=2026-12-01").json()["journeys"]
    assert len(js) == 2 and sum(j["n_in"] for j in js) == d["n_in"]
    assert js[1]["t1"] <= js[0]["t0"] and all(j["edits"] == 1 for j in js)             # newest first, both show the cut
    # undo from either half joins them again (also matched there and then)
    u = post(api, "/journeys/%d/undo" % js[0]["id"]).json()
    assert u["matched"]["ok"] and u["matched"]["matched"] == 1
    assert len(api.get("/api/matcher/journeys?start=2026-12-01&end=2026-12-01").json()["journeys"]) == 1


@needs_db
def test_lock_stops_matching_until_unlocked_and_recalc_forces_it(api):
    eng = seed(api)
    i = jid(api)
    n = len(eng.calls)
    post(api, "/journeys/%d/checked" % i, {"checked": True})
    r = rerun(eng)
    assert r["same"] == 1 and len(eng.calls) == n                        # checked changes nothing in the input
    post(api, "/journeys/%d/recalculate" % i)
    r = rerun(eng)
    assert r["matched"] == 1 and len(eng.calls) == n + 1 and not any(k[0] == "_" for k in (eng.calls[-1][2] or {}))
    r = rerun(eng)
    assert r["checked"] == 0
    assert post(api, "/journeys/%d/lock" % i, {"locked": True}).status_code == 201
    post(api, "/journeys/%d/strict" % i, {"strict": True})                # an edit AND a lock: the lock wins
    r = rerun(eng)
    assert r["locked"] == 1 and len(eng.calls) == n + 1
    assert api.get("/api/matcher/journeys/%d" % i).json()["locked"]
    post(api, "/journeys/%d/lock" % i, {"locked": False})
    r = rerun(eng)
    assert r["matched"] == 1 and eng.calls[-1][2]["strength"] == "strict"


@needs_db
def test_writes_queue_a_dirty_row_and_never_update(api):
    import psycopg
    seed(api)
    i = jid(api)
    with psycopg.connect(DSN) as c:
        before = c.execute("SELECT count(*) FROM dirty").fetchone()[0]
    post(api, "/journeys/%d/recalculate" % i)
    with psycopg.connect(DSN) as c:
        assert c.execute("SELECT count(*) FROM dirty").fetchone()[0] == before + 1
        assert c.execute("SELECT reason FROM dirty ORDER BY id DESC LIMIT 1").fetchone()[0] == "matcher recalculate"
        with pytest.raises(Exception):
            c.execute("UPDATE match_edit SET kind = 'mode'"); c.commit()


@needs_db
def test_export(api):
    seed(api)
    i = jid(api)
    r = api.get("/api/matcher/journeys/%d/export.gpx" % i)
    assert r.status_code == 200 and "<trkpt" in r.text and "attachment" in r.headers["content-disposition"]
    import xml.etree.ElementTree as ET
    ET.fromstring(r.text)
    g = api.get("/api/matcher/journeys/%d/export.geojson" % i).json()
    assert g["features"][0]["geometry"]["type"] == "LineString" and g["features"][0]["properties"]["kind"] == "matched"
    assert api.get("/api/matcher/journeys/%d/export.csv" % i).status_code == 400
    assert api.get("/api/matcher/journeys/99999/export.gpx").status_code == 404


@needs_db
def test_refusals(api):
    seed(api)
    i = jid(api)
    d = api.get("/api/matcher/journeys/%d" % i).json()
    lo = d["pieces"][0]["c"][0][2]
    p = "/journeys/%d/" % i
    # no auth header / wrong type / foreign origin: 403 for every write
    for name in MM.WRITES:
        assert api.post("/api/matcher" + p + name, content="{}", headers={"Content-Type": "application/json"}).status_code == 403, name
        assert api.post("/api/matcher" + p + name, content="{}", headers={**H, "Origin": "https://evil.example"}).status_code == 403
        assert api.post("/api/matcher" + p + name, content="{}", headers={"X-Trace": "1", "Content-Type": "text/plain"}).status_code == 403
    # unknown journey
    for name in MM.WRITES:
        assert post(api, "/journeys/999999/" + name, {}).status_code == 404, name
    assert api.get("/api/matcher/journeys/999999").status_code == 404
    assert api.get("/api/matcher/journeys/999999/edits").status_code == 404
    assert api.get("/api/matcher/journeys/abc").status_code == 422
    # bad bodies
    assert api.post("/api/matcher" + p + "mode", content="{nope", headers=H).status_code == 400
    assert api.post("/api/matcher" + p + "mode", content="[1]", headers=H).status_code == 400
    bad = [("mode", {"mode": "teleport", "t0": lo, "t1": lo + 60}), ("mode", {"mode": "walk"}),
           ("mode", {"mode": "walk", "t0": lo + 60, "t1": lo}), ("mode", {"mode": "walk", "t0": lo + 60, "t1": lo + 60}),
           ("mode", {"mode": "walk", "t0": lo - 7200, "t1": lo + 60}), ("mode", {"mode": "walk", "t0": "x", "t1": "y"}),
           ("mode", {"mode": "walk", "piece": 9}), ("mode", {"mode": "walk", "piece": "0"}), ("mode", {"mode": "walk", "piece": True}),
           ("split", {}), ("split", {"at": lo - 7200}), ("split", {"at": lo + 5}), ("split", {"at": "never"}),
           ("gap", {"action": "burn", "t0": lo, "t1": lo + 60}), ("gap", {"action": "keep"}),
           ("gap", {"action": "keep", "t0": lo + 90, "t1": lo + 30}),
           ("strict", {"strict": "yes"}), ("snap", {"snap": 1}), ("checked", {"checked": None}), ("lock", {"locked": "no"}),
           ("fixes", {}), ("fixes", {"ids": [], "excluded": True}), ("fixes", {"ids": ["1"], "excluded": True}),
           ("fixes", {"ids": [True], "excluded": True}), ("fixes", {"ids": [d["fixes"][0][0]], "excluded": "yes"}),
           ("fixes", {"ids": [999999999], "excluded": True})]
    for name, body in bad:
        r = post(api, p + name, body)
        assert r.status_code in (400, 404), (name, body, r.status_code)
    # a fix that exists but is not in this journey
    import psycopg
    from test_layers import _insert, f
    with psycopg.connect(DSN) as c:
        _insert(c, [f(-90000, 52.4, 5.0)])
        other = c.execute("SELECT max(id) FROM fix").fetchone()[0]
    assert post(api, p + "fixes", {"ids": [other], "excluded": True}).status_code == 400
    assert post(api, p + "fixes", {"ids": [1] * 5001, "excluded": True}).status_code in (400, 404)
    # nothing above wrote an edit
    assert api.get("/api/matcher/journeys/%d/edits" % i).json()["history"] == []
    with psycopg.connect(DSN) as c:
        assert c.execute("SELECT count(*) FROM point_flag").fetchone()[0] == 0
    # an id that was superseded by a newer run is followed to the live journey (and a split one lands on its first half)
    post(api, p + "split", {"at": lo + 300})
    rerun(FakeEngine())
    r = post(api, p + "strict", {"strict": True})
    assert r.status_code == 201
    now = api.get("/api/matcher/journeys/%d" % i).json()
    assert now["id"] != i and now["t0"] == d["t0"] and now["strict"]


@needs_db
def test_web_reads_stay_open_and_old_edit_kinds_still_load(api):
    """Old rows (imported from the portal) keep working next to the new kinds; the CHECK accepts all of them."""
    import psycopg
    with psycopg.connect(DSN) as c:
        for k in ("mode", "keep_gap", "force_gap", "route_gap", "strength", "snap", "revoke", "split", "fix_flag", "checked",
                  "lock", "recalc", "revert_gps"):
            c.execute("INSERT INTO match_edit(t0, t1, kind, value, source) VALUES (now(), now(), %s, NULL, 'test')", (k,))
        c.commit()
        with pytest.raises(Exception):
            c.execute("INSERT INTO match_edit(t0, t1, kind, source) VALUES (now(), now(), 'bogus', 'test')"); c.commit()
        c.rollback()
        db_sql = (open(os.path.join(os.path.dirname(__file__), "..", "server", "trace", "schema.sql")).read())
        c.execute(db_sql); c.commit()                                          # migrating again is harmless


# ------------------------------------------------------------- Draw this stretch ----
def _fx(i, t, lat=52.38, lon=4.9):
    return {"id": i, "t": float(t), "lat": lat, "lon": lon, "acc": 10.0, "speed": 1.4, "course": 90.0, "device": 1}


def test_drawn_edit_is_a_raw_override_and_carries_its_points():
    pts = [[52.3801, 4.90], [52.3801, 4.91]]
    ed = [(100, 200, "mode", {"mode": "walk"}, 3), (120, 180, "drawn", {"t0": 120, "t1": 180, "points": pts}, 4)]
    ov, opts, why = M.overrides_and_options(0, 1000, [(0, 1000, "cycling", "a1")], ed)
    assert {"t0": 120, "t1": 180, "mode": "raw"} in ov and not any(o["mode"] == "walk" and o["t0"] <= 150 <= o["t1"] for o in ov)
    assert opts["_drawn"] == [{"id": 4, "t0": 120, "t1": 180, "points": pts}] and "edit:4" in why
    h = lambda o: M.input_hash("1", [{"id": 1}], [], o)
    assert h(opts) != h({}) and h(opts) != h({"_drawn": [dict(opts["_drawn"][0], points=[[52.3802, 4.90], pts[1]])]})


def test_drawn_fixes_replace_the_stretch_spread_by_distance():
    fixes = [_fx(i, 10 * i) for i in range(1, 21)]                       # t = 10 .. 200
    pts = [[52.3800, 4.8900], [52.3800, 4.8910], [52.3800, 4.8950]]    # 1 part, then 3 parts
    out = M.drawn_fixes(fixes, [{"id": 7, "t0": 50.0, "t1": 130.0, "points": pts}])
    assert [f["id"] for f in out if f["id"] > 0] == [1, 2, 3, 4, 14, 15, 16, 17, 18, 19, 20]      # 50..130 gone
    new = [f for f in out if f["id"] < 0]
    assert [f["id"] for f in new] == [-7001, -7002, -7003] and all(f["drawn"] == 7 and f["acc"] == 3.0 and f["speed"] is None
                                                                  and f["course"] is None for f in new)
    assert [f["t"] for f in new] == [50.0, 66.0, 130.0]                  # 0.0010 of 0.0050 deg lon along the clicks (~0.2) -> 50+16, then the end
    assert [f["t"] for f in out] == sorted(f["t"] for f in out)
    pts_ = M.to_points(out)
    assert any(p["accuracy"] == 3.0 and p["id"] == -7002 for p in pts_)
    one_second = M.drawn_fixes([], [{"id": 8, "t0": 0.0, "t1": 2.0, "points": [[52.38, 4.9]] * 4}])
    assert [f["t"] for f in one_second] == [0.0, 1.0, 2.0, 3.0]          # same place four times: still strictly increasing


@needs_db
def test_draw_endpoint_validates(api):
    seed(api)
    i = jid(api)
    d = api.get("/api/matcher/journeys/%d" % i).json()
    lo = d["pieces"][0]["c"][0][2]
    ok = [[52.3801, 4.90], [52.3801, 4.905]]
    base = {"t0": lo + 100, "t1": lo + 200, "points": ok}
    bad = [dict(base, points=[ok[0]]), dict(base, points=ok * 101), dict(base, points="x"), dict(base, points=[[1, 2, 3], ok[0]]),
           dict(base, points=[["a", 1], ok[0]]), dict(base, points=[[99, 0], ok[0]]), dict(base, points=[[True, 1], ok[0]]),
           dict(base, points=[[52.3801, 4.90], [52.4, 4.905]]),                   # > 300 m from where the phone was recorded
           dict(base, t1=base["t0"]), dict(base, t0=lo - 99999), {"points": ok}, dict(base, t0="nope"),
           dict(base, t1=base["t0"] + 1, points=ok + ok)]                           # 4 points in 1 s
    for b in bad:
        assert post(api, "/journeys/%d/draw" % i, b).status_code == 400, b
    assert api.get("/api/matcher/journeys/%d/edits" % i).json()["history"] == []
    assert post(api, "/journeys/%d/draw" % i, base, headers={}).status_code in (400, 401, 403)
    r = post(api, "/journeys/%d/draw" % i, base)
    assert r.status_code == 201
    h = api.get("/api/matcher/journeys/%d/edits" % i).json()["history"]
    assert [x["kind"] for x in h] == ["drawn"] and h[0]["value"]["points"] == ok
    assert post(api, "/journeys/%d/draw" % i, dict(base, t0=base["t0"] + 50, t1=base["t1"] + 50)).status_code == 400   # overlaps
    later = dict(base, t0=base["t1"] + 10, t1=base["t1"] + 100, points=[[52.3801, 4.907], [52.3801, 4.91]])
    assert post(api, "/journeys/%d/draw" % i, later).status_code == 201
    assert post(api, "/journeys/%d/undo" % i).status_code == 201
    assert post(api, "/journeys/%d/draw" % i, later).status_code == 201


@needs_db
def test_drawn_stretch_reaches_the_engine_survives_a_rematch_and_undo_restores(api):
    """A drawn stretch replaces the fixes under it, is matched in the request that saves it, survives a second
    input build, and undo puts the original input back byte for byte. The result is asserted through the API: the
    immediate match uses the server's own engine (it is not the fake the background run is given), so the engine's
    call list is not the evidence here any more."""
    import psycopg
    seed(api)
    i = jid(api)
    first_hash = lambda: psycopg.connect(DSN).execute("SELECT input_hash FROM layer_match WHERE superseded_at IS NULL").fetchone()[0]
    # the reference hash comes from the server's own engine (the immediate matches use it, the seed used the fake)
    assert post(api, "/journeys/%d/recalculate" % i).status_code == 201
    assert post(api, "/journeys/%d/undo" % i).status_code == 201
    d = api.get("/api/matcher/journeys/%d" % i).json()
    lo = d["pieces"][0]["c"][0][2]
    t0, t1 = lo + 100, lo + 300
    pts = [[52.3801, 4.90], [52.3801, 4.902], [52.3801, 4.905]]
    h0 = first_hash()
    r = post(api, "/journeys/%d/draw" % i, {"t0": t0, "t1": t1, "points": pts})
    assert r.status_code == 201
    assert r.json()["matched"]["ok"] and r.json()["matched"]["matched"] == 1      # matched in the request
    assert api.get("/api/matcher/journeys/%d" % i).json()["queued"] is False
    d = r.json()["detail"]
    assert d["quality"]["drawn"][0]["t0"] == pytest.approx(t0, abs=1) and len(d["quality"]["drawn"]) == 1
    drawn_c = [c for p in d["pieces"] for c in p["c"] if abs(c[0] - 52.3801) < 1e-9]
    assert len(drawn_c) == 3 and [c[2] for c in drawn_c][0] == int(round(t0)) and [c[2] for c in drawn_c][-1] == int(round(t1))
    h1 = first_hash()
    assert h1 != h0
    # a second input build (the journey is matched again for another reason): the drawing is still in it, same hash
    assert post(api, "/journeys/%d/recalculate" % i).status_code == 201
    d2 = api.get("/api/matcher/journeys/%d" % i).json()
    assert len([c for p in d2["pieces"] for c in p["c"] if abs(c[0] - 52.3801) < 1e-9]) == 3 and d2["quality"]["drawn"]
    assert first_hash() != h1                                                    # (recalc changed the hash, the drawing stayed)
    # undo the recalc, then the drawing: the original input is back, byte for byte
    assert post(api, "/journeys/%d/undo" % i).status_code == 201
    assert first_hash() == h1
    assert post(api, "/journeys/%d/undo" % i).json()["kind"] == "drawn"
    assert "drawn" not in (api.get("/api/matcher/journeys/%d" % i).json()["quality"])
    assert first_hash() == h0


@needs_db
def test_a_track_kept_as_recorded_on_purpose_does_not_need_a_look(api):
    """On real data 37 of the 45 'need a look' were watch rides kept exactly as the watch recorded them (status
    raw, kept_because detailed, nothing unsure). Kept as recorded is not a doubt; guessing in it still is."""
    import psycopg
    seed(api)
    pieces = [{"mode": "cycle", "kind": "recorded", "km": 2, "c": [[52.38, 4.9, T0 + 1800], [52.38, 4.90, T0 + 1900]]}]
    with psycopg.connect(DSN) as c:
        c.execute("UPDATE layer_match SET status = 'raw', result = %s, quality = %s WHERE superseded_at IS NULL",
                  (json.dumps({"pieces": pieces, "dropped": 0}),
                   json.dumps({"p95": 0, "unsure_frac": 0.0, "as_recorded": True, "kept_because": "detailed"})))
        c.commit()
    j = api.get("/api/matcher/journeys?start=2026-12-01&end=2026-12-01").json()["journeys"][0]
    assert j["status"] == "raw" and "low" not in j["flags"] and "unchecked" not in j["flags"]
    with psycopg.connect(DSN) as c:                       # the same track with a fifth of it unsure: that is a doubt
        c.execute("UPDATE layer_match SET quality = %s WHERE superseded_at IS NULL",
                  (json.dumps({"p95": 0, "unsure_frac": 0.2, "as_recorded": True, "kept_because": "detailed"}),))
        c.commit()
    j = api.get("/api/matcher/journeys?start=2026-12-01&end=2026-12-01").json()["journeys"][0]
    assert "low" in j["flags"] and "unchecked" in j["flags"]
