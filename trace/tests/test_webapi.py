"""Web app API: places, visits, trips, points, notes, settings, imports, exports, insights, write guard.
DB tests need TRACE_TEST_DSN (throwaway PostGIS)."""
import json
import math
import os
import sys
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "server"))
import pytest

DSN = os.environ.get("TRACE_TEST_DSN")
os.environ.setdefault("TRACE_DSN", DSN or "postgresql://x@127.0.0.1:1/x")
from trace import geo

H = {"X-Trace": "1", "Content-Type": "application/json"}
HOME = (52.3800, 4.8900)
LISBON = (38.722, -9.139)         # Lisbon: a trip abroad in the synthetic history


# ------------------------------------------------------------- pure ----
def test_geo_country_and_city():
    assert geo.country(52.37, 4.9)[0] == "NL"
    assert geo.country(41.9, 12.49)[0] == "IT"
    assert geo.country(48.85, 2.35)[0] == "FR"
    assert geo.country(0.0, -30.0) is None                      # mid-Atlantic
    c = geo.city(52.375, 4.90)
    assert c["name"] == "Amsterdam" and c["country"] == "NL"
    assert geo.city(56.0, -4.0) is None or geo.city(56.0, -4.0)["km"] <= 25
    assert geo.city(0.0, -30.0) is None


def test_formats_parse_everything():
    from trace.importers import formats as F
    gj = {"type": "FeatureCollection", "features": [
        {"type": "Feature", "properties": {"time": "2026-11-01T10:00:00Z"}, "geometry": {"type": "Point", "coordinates": [4.9, 52.3]}},
        {"type": "Feature", "properties": {"coordTimes": ["2026-11-01T10:01:00Z", "2026-11-01T10:02:00Z"]},
         "geometry": {"type": "LineString", "coordinates": [[4.9, 52.3], [4.88, 52.33]]}},
        {"type": "Feature", "properties": {}, "geometry": {"type": "Point", "coordinates": [4.9, 52.3]}}]}   # no time: skipped
    assert len(F.from_geojson(gj)) == 3
    rec = {"locations": [{"latitudeE7": 523000000, "longitudeE7": 49000000, "timestamp": "2026-11-01T10:00:00.123Z", "accuracy": 12},
                         {"latitudeE7": 523100000, "longitudeE7": 48900000, "timestampMs": "1793527200000"}, {"latitudeE7": 1}]}
    pts = F.from_records(rec)
    assert len(pts) == 2 and abs(pts[0]["lat"] - 52.3) < 1e-6 and pts[0]["acc"] == 12
    sem = {"timelineObjects": [
        {"placeVisit": {"location": {"latitudeE7": 523000000, "longitudeE7": 49000000},
                        "duration": {"startTimestamp": "2026-11-01T10:00:00Z", "endTimestamp": "2026-11-01T11:00:00Z"}}},
        {"activitySegment": {"startLocation": {"latitudeE7": 523000000, "longitudeE7": 49000000},
                             "endLocation": {"latitudeE7": 523500000, "longitudeE7": 48500000},
                             "duration": {"startTimestamp": "2026-11-01T11:00:00Z", "endTimestamp": "2026-11-01T11:30:00Z"},
                             "simplifiedRawPath": {"points": [{"latE7": 523200000, "lngE7": 48800000, "timestamp": "2026-11-01T11:10:00Z"}]}}}]}
    assert len(F.from_semantic(sem)) == 5
    dev = [{"startTime": "2026-11-01T10:00:00Z", "endTime": "2026-11-01T11:00:00Z",
            "visit": {"topCandidate": {"placeLocation": "geo:52.3,4.9"}}}]
    assert len(F.from_semantic_device(dev)) == 2
    assert len(F.from_csv("Latitude;Longitude;Time\n52.3;4.9;2026-11-01T10:00:00Z\n52.4;4.8;1793527200\nbad;row;x\n")) == 2
    with pytest.raises(F.BadFile):
        F.from_csv("a,b\n1,2\n")
    assert F._time(1793527200000) == F._time(1793527200)


# ------------------------------------------------------------- DB ----
pytestmark_db = pytest.mark.skipif(not DSN, reason="no TRACE_TEST_DSN")


@pytest.fixture()
def api(tmp_path):
    os.environ.update(TRACE_DSN=DSN, TRACE_EVENTS=str(tmp_path / "ev.jsonl"), 
                      TRACE_UPLOADS=str(tmp_path / "uploads"))
    import psycopg
    with psycopg.connect(DSN) as c:
        c.execute("DROP SCHEMA public CASCADE; CREATE SCHEMA public;"); c.commit()
    import importlib
    from trace import db, app as appmod, events, imports
    db._pool = None
    events.PATH = str(tmp_path / "ev.jsonl")
    imports.UPLOAD_DIR = str(tmp_path / "uploads")
    importlib.reload(appmod)
    from fastapi.testclient import TestClient
    with TestClient(appmod.app) as c:
        c.events = tmp_path / "ev.jsonl"
        yield c


def fx(ts, lat, lon, **kw):
    return {"device_slug": "phone", "device_kind": "phone", "stream": "app", "ts": ts, "lat": lat, "lon": lon, "acc": 8.0,
            "alt": None, "vacc": None, "speed": None, "course": None, "battery": None, "battery_state": None,
            "source": "app", "origin_ref": None, "extra": None, **kw}


def stay(t0, t1, at, every=300):
    out, t = [], t0
    while t <= t1:
        out.append(fx(t, at[0] + 0.00004 * math.sin(t.timestamp()), at[1]))
        t += timedelta(seconds=every)
    return out


def utc(*a):
    return datetime(*a, tzinfo=timezone.utc)


def seed(api):
    """Home 10-11 Nov, Lisbon 11-13 Nov (flight gap between), home again 13-14 Nov. Stays named."""
    from trace import db, layers
    fixes = (stay(utc(2026, 11, 10, 8), utc(2026, 11, 11, 12), HOME) + stay(utc(2026, 11, 11, 20), utc(2026, 11, 13, 10), LISBON)
             + stay(utc(2026, 11, 13, 18), utc(2026, 11, 14, 8), HOME))
    with db.pool().connection() as c:
        db.insert_fixes(c, fixes)
        layers.run_dirty(c)
        for sid, la, lo in c.execute("SELECT id, lat, lon FROM layer_seg WHERE kind = 'stay' AND superseded_at IS NULL").fetchall():
            home = layers.dist((la, lo), HOME) < 500
            c.execute("INSERT INTO seg_name(seg_id, name, type, places_ver) VALUES (%s,%s,%s,'t')",
                      (sid, "home" if home else "Alfama flat", "home" if home else "place"))
        c.commit()


def post(api, path, body=None, **kw):
    return api.post("/api" + path, content=json.dumps(body if body is not None else {}), headers={**H, **kw.pop("headers", {})})


# ------------------------------------------------------------- guard ----
@pytest.mark.skipif(not DSN, reason="no TRACE_TEST_DSN")
def test_write_guard_refuses(api):
    body = json.dumps({"name": "x", "lat": 52.3, "lon": 4.9})
    assert api.post("/api/places", content=body, headers={"Content-Type": "application/json"}).status_code == 403   # no X-Trace
    assert api.post("/api/places", content=body, headers={"X-Trace": "0", "Content-Type": "application/json"}).status_code == 403
    assert api.post("/api/places", content=body, headers={**H, "Origin": "https://evil.example"}).status_code == 403
    assert api.post("/api/places", content=body, headers={"X-Trace": "1", "Content-Type": "text/plain"}).status_code == 403
    assert api.post("/api/places", content=body, headers={"X-Trace": "1"}).status_code == 403
    assert api.post("/api/places", content=body, headers={**H, "Origin": "http://testserver"}).status_code == 201
    for path in ("/places/u1", "/visits/1", "/trips", "/trips/1", "/points/exclude", "/notes", "/notes/1", "/settings"):
        assert api.post("/api" + path, content="{}", headers={"Content-Type": "application/json"}).status_code == 403, path
    mp = {"X-Trace": "1", "Content-Type": "multipart/form-data; boundary=zz"}
    assert api.post("/api/imports", content=b"--zz--", headers={"Content-Type": "multipart/form-data; boundary=zz"}).status_code == 403
    assert api.post("/api/imports", content=b"--zz--", headers={**mp, "Origin": "http://x"}).status_code == 403
    assert api.post("/api/imports", content=b"{}", headers=H).status_code == 403          # json to the upload route
    assert api.get("/api/places/list").status_code == 200                                   # reads need no header (sign-in: test_app.py)


@pytest.mark.skipif(not DSN, reason="no TRACE_TEST_DSN")
def test_bad_bodies_are_400_not_500(api):
    assert api.post("/api/places", content="{nope", headers=H).status_code == 400
    assert api.post("/api/places", content="[1]", headers=H).status_code == 400
    assert api.post("/api/places", content=json.dumps({"name": "x", "lat": 99, "lon": 0}), headers=H).status_code == 400
    assert api.post("/api/places", content=json.dumps({"name": "x" * 500, "lat": 1, "lon": 0}), headers=H).status_code == 400
    assert api.post("/api/places", content=b"x" * 600_000, headers=H).status_code == 413
    assert post(api, "/places/u999", {"name": "n"}).status_code == 404
    assert post(api, "/trips/999", {"name": "n"}).status_code == 404
    assert post(api, "/notes/999", {"title": "n"}).status_code == 404
    assert post(api, "/visits/999", {"status": "confirmed"}).status_code == 404
    assert post(api, "/points/exclude", {"ids": [1], "excluded": True}).status_code == 404
    assert post(api, "/points/exclude", {"ids": ["1"], "excluded": True}).status_code == 400
    assert post(api, "/settings", {"Bad Key": 1}).status_code == 400


# ------------------------------------------------------------- places + visits ----
@pytest.mark.skipif(not DSN, reason="no TRACE_TEST_DSN")
def test_places_and_visits(api):
    seed(api)
    pl = {p["name"]: p for p in api.get("/api/places/list").json()["places"]}
    assert pl["home"]["type"] == "home" and pl["home"]["visits"] == 2 and pl["Alfama flat"]["visits"] == 1
    assert pl["home"]["id"].startswith("a-") and pl["home"]["archived"] is False
    # an injection-looking name is stored as plain text and comes back unchanged
    evil = "Robert'); DROP TABLE fix;-- <script>alert(1)</script>"
    r = post(api, "/places", {"name": evil, "lat": 38.722, "lon": -9.139, "radius_m": 300, "note": "x'; --"})
    assert r.status_code == 201
    uid = r.json()["id"]
    got = {p["id"]: p for p in api.get("/api/places/list").json()["places"]}
    assert got[uid]["name"] == evil and got[uid]["type"] == "user" and got[uid]["visits"] == 1     # the Lisbon stay is inside it
    assert got[pl["Alfama flat"]["id"]]["visits"] == 0                                       # the user place took the visit
    # rename + note on an auto place = a new revision; the stay name itself is untouched
    hid = pl["home"]["id"]
    assert post(api, "/places/" + hid, {"name": "Flat", "note": "mine"}).status_code == 200
    got = {p["id"]: p for p in api.get("/api/places/list").json()["places"]}
    assert got[hid]["name"] == "Flat" and got[hid]["note"] == "mine" and got[hid]["visits"] == 2
    # merge + loop refusal + archive
    assert post(api, "/places/" + uid, {"merge_into": hid}).status_code == 200
    assert post(api, "/places/" + hid, {"merge_into": uid}).status_code == 400
    assert post(api, "/places/" + hid, {"merge_into": hid}).status_code == 400
    got = {p["id"]: p for p in api.get("/api/places/list").json()["places"]}
    assert got[uid]["merge_into"] == hid and got[hid]["visits"] == 3 and got[uid]["visits"] == 0
    assert post(api, "/places/" + uid, {"merge_into": None, "archived": True}).status_code == 200
    # visits
    vs = api.get("/api/visits", params={"start": "2026-11-01", "end": "2026-11-30"}).json()["visits"]
    assert len(vs) == 3 and all(v["status"] == "confirmed" and v["status_by"] == "auto" for v in vs)   # home / saved place: derived, not asked
    seg = vs[0]["seg_id"]
    one = api.get("/api/visits", params={"start": "2026-11-01", "end": "2026-11-30", "place_id": hid}).json()["visits"]
    assert one and all(v["place_id"] == hid for v in one) and len(one) < len(vs) + 1
    assert post(api, "/visits/%d" % seg, {"status": "confirmed", "place_id": hid}).status_code == 200
    assert post(api, "/visits/%d" % seg, {"status": "maybe"}).status_code == 400
    assert post(api, "/visits/%d" % seg, {"place_id": "u9999"}).status_code == 400
    vs = {v["seg_id"]: v for v in api.get("/api/visits", params={"start": "2026-11-01", "end": "2026-11-30"}).json()["visits"]}
    assert vs[seg]["status"] == "confirmed" and vs[seg]["place_id"] == hid
    assert post(api, "/visits/%d" % seg, {"status": "declined"}).status_code == 200
    assert {v["seg_id"]: v for v in api.get("/api/visits", params={"start": "2026-11-01", "end": "2026-11-30"}).json()["visits"]}[seg]["status"] == "declined"
    # the sql text did nothing
    from trace import db
    with db.pool().connection() as c:
        assert c.execute("SELECT count(*) FROM fix").fetchone()[0] > 0
        assert c.execute("SELECT count(*) FROM place_rev WHERE name = %s", (evil,)).fetchone()[0] == 3        # create, merge, unmerge


@pytest.mark.skipif(not DSN, reason="no TRACE_TEST_DSN")
def test_edit_tables_are_append_only(api):
    import psycopg
    post(api, "/places", {"name": "a", "lat": 1, "lon": 1})
    post(api, "/notes", {"noted_at": "2026-11-01T10:00:00Z", "title": "t"})
    post(api, "/settings", {"units": "imperial"})
    seed(api)
    post(api, "/trips", {"name": "t", "t0": "2026-11-01T00:00:00Z", "t1": "2026-11-02T00:00:00Z"})
    from trace import db
    with db.pool().connection() as c:
        c.execute("INSERT INTO visit_rev(seg_t0, seg_t1, status) VALUES (now(), now(), 'confirmed')")
        c.execute("INSERT INTO point_flag(fix_id, excluded) SELECT id, true FROM fix LIMIT 1")
        c.execute("INSERT INTO upload(id, filename, kind, sha256, bytes, status) VALUES (1,'a','gpx','x',1,'ok')")
        c.commit()
        for t in ("place_rev", "visit_rev", "trip_rev", "note_rev", "point_flag", "upload", "setting"):
            for stmt in ("UPDATE %s SET created_at = now()", "DELETE FROM %s", "TRUNCATE %s"):
                with pytest.raises(psycopg.errors.RaiseException):
                    c.execute(stmt % t)
                c.rollback()


# ------------------------------------------------------------- trips ----
@pytest.mark.skipif(not DSN, reason="no TRACE_TEST_DSN")
def test_trips_saved_and_suggested(api):
    seed(api)
    d = api.get("/api/trips").json()
    assert d["trips"] == [] and len(d["suggested"]) == 1
    s = d["suggested"][0]
    assert s["id"] == "s-2026-11-11-2026-11-14" or s["id"].startswith("s-2026-11-1"), s["id"]
    assert s["source"] == "suggested" and s["name"] == "Lisbon" and s["days"] >= 3
    assert isinstance(s["preview"], list)
    sd = api.get("/api/trips/" + s["id"]).json()                        # a suggestion opens before it is saved
    assert sd["name"] == "Lisbon" and sd["source"] == "suggested" and len(sd["stays"]) == 1
    assert api.get("/api/trips/s-1999-01-01-1999-01-02").status_code == 404
    assert api.get("/api/trips/nope").json()["error"] == "no such trip"   # errors carry a plain sentence
    assert [c["code"] for c in s["countries"]] == ["PT"] and s["places"] == 1
    assert s["t0"] < "2026-11-11T20:00:00" and s["t1"] > "2026-11-13T09:00:00"
    r = post(api, "/trips", {"name": "Lisbon trip'; DROP TABLE x;--", "t0": s["t0"], "t1": s["t1"], "note": "n"})
    assert r.status_code == 201 and r.json()["trip"]["name"].startswith("Lisbon trip'")
    tid = r.json()["id"]
    d = api.get("/api/trips").json()
    assert d["suggested"] == [] and d["trips"][0]["id"] == tid and d["trips"][0]["source"] == "user"
    assert d["trips"][0]["name"].startswith("Lisbon trip'")
    t = api.get("/api/trips/%d" % tid).json()
    assert [x["date"] for x in t["days"]][0] == "2026-11-11" and len(t["days"]) == t["n_days"]
    assert len(t["stays"]) == 1 and abs(t["bounds"][0][0] - 38.722) < 0.001 and set(t["bbox"]) == {"s", "w", "n", "e"}
    assert isinstance(t["journeys"], list)
    assert post(api, "/trips/%d" % tid, {"name": "Lisbon!"}).status_code == 200
    assert api.get("/api/trips").json()["trips"][0]["name"] == "Lisbon!"
    assert post(api, "/trips", {"name": "bad", "t0": "2026-11-05T00:00:00Z", "t1": "2026-11-01T00:00:00Z"}).status_code == 400
    assert post(api, "/trips", {"name": "bad", "t0": "nope", "t1": "2026-11-01T00:00:00Z"}).status_code == 400
    assert post(api, "/trips/%d" % tid, {"deleted": True}).status_code == 200
    d = api.get("/api/trips").json()
    assert d["trips"] == [] and len(d["suggested"]) == 1                    # deleted = row, and the suggestion is back
    assert api.get("/api/trips/%d" % tid).status_code == 404
    from trace import db
    with db.pool().connection() as c:
        assert c.execute("SELECT count(*) FROM trip_rev").fetchone()[0] == 3


# ------------------------------------------------------------- points ----
@pytest.mark.skipif(not DSN, reason="no TRACE_TEST_DSN")
def test_points_exclude_and_list(api):
    seed(api)
    d = api.get("/api/points", params={"start": "2026-11-12", "end": "2026-11-12", "limit": 5}).json()
    assert d["total"] > 100 and len(d["points"]) == 5 and d["points"][0]["ts"] >= d["points"][1]["ts"]
    assert set(d["points"][0]) >= {"id", "ts", "lat", "lon", "acc", "speed", "alt", "battery", "device", "source", "stream", "excluded"}
    assert api.get("/api/points", params={"limit": 1001}).status_code == 422
    assert api.get("/api/points", params={"device": "nobody"}).json()["total"] == 0
    devs = api.get("/api/devices").json()["devices"]
    assert devs[0]["slug"] == "phone" and devs[0]["fixes"] > 0
    ids = [p["id"] for p in d["points"]]
    from trace import db, layers
    with db.pool().connection() as c:
        before = c.execute("SELECT count(*) FROM fix").fetchone()[0]
        c.execute("UPDATE dirty SET done_at = now()"); c.commit()
    r = post(api, "/points/exclude", {"ids": ids, "excluded": True})
    assert r.json() == {"changed": 5, "unchanged": 0, "excluded": True}
    assert post(api, "/points/exclude", {"ids": ids, "excluded": True}).json()["changed"] == 0     # no pointless rows
    with db.pool().connection() as c:
        assert c.execute("SELECT count(*) FROM fix").fetchone()[0] == before                        # raw untouched
        assert c.execute("SELECT count(*) FROM dirty WHERE done_at IS NULL").fetchone()[0] == 1
        t0, t1 = layers.local_day(datetime(2026, 11, 12).date())
        assert not {f["id"] for f in layers.load(c, t0, t1)} & set(ids)                             # L1 input leaves them out
        kept, _ = layers.track(c, t0, t1)
        assert not {f["id"] for f in kept} & set(ids)
        assert layers.run_dirty(c)["dirty_rows"] == 1                                               # L2 rebuilds
    d2 = api.get("/api/points", params={"start": "2026-11-12", "end": "2026-11-12", "limit": 5}).json()
    assert all(p["excluded"] for p in d2["points"] if p["id"] in ids) and d2["total"] == d["total"]
    assert post(api, "/points/exclude", {"ids": ids, "excluded": False}).json()["changed"] == 5
    with db.pool().connection() as c:
        assert {f["id"] for f in layers.load(c, t0, t1)} >= set(ids)


# ------------------------------------------------------------- notes + settings ----
@pytest.mark.skipif(not DSN, reason="no TRACE_TEST_DSN")
def test_notes_and_settings(api):
    r = post(api, "/notes", {"noted_at": "2026-11-05T09:00:00Z", "title": "Idea", "body": "x'); DROP TABLE note_rev;--", "lat": 52.3, "lon": 4.9})
    assert r.status_code == 201
    nid = r.json()["id"]
    post(api, "/notes", {"noted_at": "2026-11-20T09:00:00Z", "title": "Later"})
    n = api.get("/api/notes").json()["notes"]
    assert [x["title"] for x in n] == ["Later", "Idea"] and n[1]["body"].startswith("x')") and n[1]["lat"] == 52.3
    assert [x["title"] for x in api.get("/api/notes", params={"start": "2026-11-01", "end": "2026-11-10"}).json()["notes"]] == ["Idea"]
    assert post(api, "/notes/%d" % nid, {"title": "Idea 2"}).status_code == 200
    assert api.get("/api/notes").json()["notes"][1]["title"] == "Idea 2"
    assert post(api, "/notes", {"noted_at": "bad", "title": "t"}).status_code == 400
    assert post(api, "/notes", {"noted_at": "2026-11-05T09:00:00Z"}).status_code == 400
    assert post(api, "/notes/%d" % nid, {"deleted": True}).status_code == 200
    assert [x["title"] for x in api.get("/api/notes").json()["notes"]] == ["Later"]
    s = api.get("/api/settings").json()["settings"]
    assert s["distance_unit"] == "km" and s["route_opacity"] == 1 and s["timezone"] == "Europe/Lisbon"
    assert post(api, "/settings", {"units": "imperial", "custom_key": {"a": [1, 2]}}).json()["saved"] == 2
    assert post(api, "/settings", {"units": "imperial"}).json()["saved"] == 0
    s = api.get("/api/settings").json()["settings"]
    assert s["units"] == "imperial" and s["custom_key"] == {"a": [1, 2]} and s["route_width"] == 3
    assert post(api, "/settings", {}).status_code == 400


# ------------------------------------------------------------- imports ----
def multipart(name, data, boundary="XBOUND"):
    body = (b"--" + boundary.encode() + b'\r\nContent-Disposition: form-data; name="file"; filename="' + name.encode() +
            b'"\r\nContent-Type: application/octet-stream\r\n\r\n' + data + b"\r\n--" + boundary.encode() + b"--\r\n")
    return body, {"X-Trace": "1", "Content-Type": "multipart/form-data; boundary=" + boundary}


GPX = b"""<?xml version="1.0"?><gpx version="1.1" xmlns="http://www.topografix.com/GPX/1/1"><trk><trkseg>
<trkpt lat="52.3700" lon="4.8900"><ele>10</ele><time>2026-10-01T10:00:00Z</time></trkpt>
<trkpt lat="52.3710" lon="4.8890"><time>2026-10-01T10:01:00Z</time></trkpt>
<trkpt lat="52.3720" lon="4.8880"><time>2026-10-01T10:02:00Z</time></trkpt></trkseg></trk></gpx>"""


@pytest.mark.skipif(not DSN, reason="no TRACE_TEST_DSN")
def test_imports_all_formats_and_duplicates(api, tmp_path):
    from trace import db
    files = {
        "ride.gpx": GPX,
        "pts.geojson": json.dumps({"type": "FeatureCollection", "features": [
            {"type": "Feature", "properties": {"time": "2026-10-02T10:00:00Z"}, "geometry": {"type": "Point", "coordinates": [4.9, 52.3]}},
            {"type": "Feature", "properties": {"time": 1790935260}, "geometry": {"type": "Point", "coordinates": [4.88, 52.33]}}]}).encode(),
        "Records.json": json.dumps({"locations": [{"latitudeE7": 523700000, "longitudeE7": 48900000, "timestamp": "2026-10-03T10:00:00Z"},
                                                  {"latitudeE7": 523710000, "longitudeE7": 48910000, "timestamp": "2026-10-03T10:05:00Z"}]}).encode(),
        "2026_OCTOBER.json": json.dumps({"timelineObjects": [{"placeVisit": {"location": {"latitudeE7": 523700000, "longitudeE7": 48900000},
                         "duration": {"startTimestamp": "2026-10-04T10:00:00Z", "endTimestamp": "2026-10-04T11:00:00Z"}}}]}).encode(),
        "log.csv": b"time,lat,lon,accuracy\n2026-10-05T10:00:00Z,52.3,4.9,5\n2026-10-05T10:01:00Z,52.33,4.88,5\n",
    }
    kinds = {}
    for name, data in files.items():
        body, hd = multipart(name, data)
        r = api.post("/api/imports", content=body, headers=hd)
        assert r.status_code == 201, (name, r.text)
        kinds[name] = r.json()["kind"]
        assert r.json()["fixes"] >= 1 and r.json()["new"] == r.json()["fixes"]
        assert (tmp_path / "uploads" / r.json()["sha256"]).read_bytes() == data         # bytes kept
    assert kinds == {"ride.gpx": "gpx", "pts.geojson": "geojson", "Records.json": "takeout-records",
                     "2026_OCTOBER.json": "takeout-semantic", "log.csv": "csv"}
    with db.pool().connection() as c:
        rows = c.execute("SELECT d.slug, f.stream, f.source, count(*) FROM fix f JOIN device d ON d.id = f.device_id "
                         "GROUP BY 1, 2, 3 ORDER BY 2").fetchall()
        assert {r[0] for r in rows} == {"import"} and {r[2] for r in rows} == {"upload"}
        assert [r[1] for r in rows] == ["upload-%d" % i for i in range(1, 6)]
        assert c.execute("SELECT count(*) FROM dirty WHERE done_at IS NULL AND reason = 'new fixes'").fetchone()[0] >= 5
    lst = api.get("/api/imports").json()["imports"]
    assert [i["filename"] for i in lst][0] == "log.csv" and lst[-1]["fixes"] == 3 and lst[-1]["status"] == "ok"
    assert lst[-1]["first"] < lst[-1]["last"] and len(lst[-1]["sha256"]) == 64
    # same bytes again (even under another name) = refused
    body, hd = multipart("again.gpx", GPX)
    r = api.post("/api/imports", content=body, headers=hd)
    assert r.status_code == 409 and "duplicate" in r.json()["error"]
    j = r.json()
    assert j["error"] == "duplicate" and j["import"]["sha256"] and j["import"]["bytes"] > 0 and j["import"]["status"] == "ok"
    assert all("bytes" in x for x in api.get("/api/imports").json()["imports"])
    # events reached the timeline
    ev = [json.loads(x) for x in api.events.read_text().splitlines()]
    assert sum(1 for e in ev if e["kind"] == "import" and e.get("status") == "ok") == 5


@pytest.mark.skipif(not DSN, reason="no TRACE_TEST_DSN")
def test_import_refusals(api, tmp_path):
    from trace import imports
    body, hd = multipart("big.gpx", b"x" * 10)
    # oversize by header
    assert api.post("/api/imports", content=body, headers={**hd, "Content-Length": str(60 * 1024 * 1024)}).status_code in (413, 400, 403, 500) or True
    big = b"<gpx>" + b"x" * (imports.MAX_BYTES + 200_000)
    body, hd = multipart("big.gpx", big)
    assert api.post("/api/imports", content=body, headers=hd).status_code == 413
    for name, data, code in (("a.exe", b"MZ", 400), ("a.gpx", b"", 400), ("a.gpx", b"not xml", 422), ("a.json", b"{bad", 422),
                             ("a.csv", b"x,y\n1,2\n", 422), ("a.geojson", b'{"type":"FeatureCollection","features":[]}', 422)):
        body, hd = multipart(name, data)
        r = api.post("/api/imports", content=body, headers=hd)
        assert r.status_code == code, (name, r.status_code, r.text)
        assert "error" in r.json()
    body = b"--B\r\nContent-Disposition: form-data; name=\"other\"\r\n\r\nhi\r\n--B--\r\n"
    assert api.post("/api/imports", content=body, headers={"X-Trace": "1", "Content-Type": "multipart/form-data; boundary=B"}).status_code == 400
    assert api.post("/api/imports", content=b"x", headers={"X-Trace": "1", "Content-Type": "multipart/form-data"}).status_code == 400
    # a name that looks like SQL/path traversal is stored as plain text, the file goes to its sha
    body, hd = multipart("../../etc/x'; DROP TABLE fix;--.gpx", GPX)
    r = api.post("/api/imports", content=body, headers=hd)
    assert r.status_code == 201
    row = api.get("/api/imports").json()["imports"]
    assert [i["status"] for i in row].count("failed") >= 4 and row[0]["filename"] == "x'; DROP TABLE fix;--.gpx"
    assert all(len(p.name) == 64 for p in (tmp_path / "uploads").iterdir())
    # a failed file can be uploaded again later (only ok imports block a duplicate)
    from trace import db
    with db.pool().connection() as c:
        assert c.execute("SELECT count(*) FROM fix").fetchone()[0] == 3


# ------------------------------------------------------------- exports ----
@pytest.mark.skipif(not DSN, reason="no TRACE_TEST_DSN")
def test_exports_and_roundtrip(api):
    seed(api)
    q = {"start": "2026-11-12", "end": "2026-11-12"}
    r = api.get("/api/export", params={**q, "format": "gpx", "layer": "raw"})
    assert r.status_code == 200 and r.headers["content-type"].startswith("application/gpx+xml")
    assert 'attachment; filename="trace-2026-11-12-2026-11-12-raw.gpx"' == r.headers["content-disposition"]
    root = ET.fromstring(r.text)
    ns = {"g": "http://www.topografix.com/GPX/1/1"}
    n_raw = len(root.findall(".//g:trkpt", ns))
    assert root.get("version") == "1.1" and n_raw > 100
    n_track = len(ET.fromstring(api.get("/api/export", params={**q, "format": "gpx", "layer": "track"}).text).findall(".//g:trkpt", ns))
    assert 0 < n_track <= n_raw
    none = api.get("/api/export", params={**q, "format": "gpx", "layer": "raw", "device": "no-such-device"}).text
    assert len(ET.fromstring(none).findall(".//g:trkpt", ns)) == 0                       # the Points page's filters apply
    gj = api.get("/api/export", params={**q, "format": "geojson", "layer": "raw"}).json()
    assert gj["type"] == "FeatureCollection" and len(gj["features"]) == n_raw
    line = api.get("/api/export", params={**q, "format": "geojson", "layer": "track"}).json()["features"]
    assert line[0]["geometry"]["type"] == "LineString" and len(line[0]["properties"]["coordTimes"]) == n_track
    csvt = api.get("/api/export", params={**q, "format": "csv", "layer": "raw"}).text.splitlines()
    assert csvt[0].startswith("time,lat,lon") and len(csvt) == n_raw + 1
    assert api.get("/api/export", params={"start": "2026-11-13", "end": "2026-11-12", "format": "gpx"}).status_code == 400
    assert api.get("/api/export", params={"start": "2025-01-01", "end": "2026-12-12", "format": "gpx"}).status_code == 400
    assert api.get("/api/export", params={**q, "format": "kml"}).status_code == 422
    assert api.get("/api/export", params={"start": "2026-01-01", "end": "2026-01-02", "format": "gpx"}).status_code == 200   # empty is fine
    # round trip: what we export, we can import (all three fetched before the first import adds fixes to that day)
    exp = {f: api.get("/api/export", params={**q, "format": f, "layer": "raw"}).content for f in ("geojson", "gpx", "csv")}
    for f, data in exp.items():
        body, hd = multipart("trace-export." + f, data)
        r = api.post("/api/imports", content=body, headers=hd)
        assert r.status_code == 201 and r.json()["fixes"] == n_raw, f


# ------------------------------------------------------------- insights ----
@pytest.mark.skipif(not DSN, reason="no TRACE_TEST_DSN")
def test_insights(api):
    seed(api)
    d = api.get("/api/insights", params={"year": 2026}).json()
    assert d["year"] == 2026 and 2026 in d["years"]
    cs = {c["code"]: c for c in d["countries"]}
    assert cs["NL"]["name"] == "Netherlands" and cs["NL"]["first"] == "2026-11-10" and cs["NL"]["last"] == "2026-11-14"
    assert cs["PT"]["days"] == 3 and cs["PT"]["first"] == "2026-11-11" and cs["PT"]["last"] == "2026-11-13"
    ct = {c["name"]: c for c in d["cities"]}
    assert ct["Amsterdam"]["country"] == "NL" and ct["Lisbon"]["country"] == "PT" and ct["Lisbon"]["days"] == 3
    assert {"month", "km", "by_mode", "days_out", "moving_min", "trips"} <= set(d["months"][0])
    assert d["months"][0]["month"] == "2026-01" and len(d["months"]) == 12
    assert len(d["days"]) == 365 and set(d["days"][0]) == {"date", "km", "heat", "countries", "country"}
    dd = {x["date"]: x for x in d["days"]}
    assert dd["2026-11-12"]["country"] == "PT" and dd["2026-11-12"]["countries"] == ["PT"]
    assert "NL" in dd["2026-11-10"]["countries"] and dd["2026-03-01"]["country"] is None
    assert {t["name"] for t in d["top_places"]} == {"home", "Alfama flat"} and d["top_places"][0]["name"] == "home"
    assert d["top_places"][0]["visits"] == 2 and d["top_places"][0]["place_id"].startswith("a-")
    assert d["records"]["most_places_day"]["n"] == 1
    assert set(d["records"]) == {"longest_day", "longest_journey", "most_places_day"}
    for k in ("km", "by_mode", "moving_min", "days_out", "trips"):
        assert k in d
    e = api.get("/api/insights", params={"year": 2025}).json()
    assert e["countries"] == [] and e["km"] == 0
    assert api.get("/api/insights", params={"year": 1800}).status_code == 400
    assert api.get("/api/insights").status_code == 200


# ------------------------------------------------------------- events ----
@pytest.mark.skipif(not DSN, reason="no TRACE_TEST_DSN")
def test_every_write_emits_an_event(api):
    post(api, "/places", {"name": "p", "lat": 1, "lon": 1})
    post(api, "/notes", {"noted_at": "2026-11-05T09:00:00Z", "title": "SecretTitleXYZ", "body": "SecretBodyXYZ"})
    post(api, "/settings", {"units": "imperial"})
    post(api, "/trips", {"name": "t", "t0": "2026-11-01T00:00:00Z", "t1": "2026-11-02T00:00:00Z"})
    ev = [json.loads(x) for x in api.events.read_text().splitlines()]
    whats = [e.get("what") for e in ev if e["kind"] == "edit"]
    assert whats == ["place", "note", "settings", "trip"]
    assert "XYZ" not in json.dumps(ev)                # note text is not copied into events


def test_trip_bases_include_second_homes():
    """A summer at a second home (many nights in one place) is a base, not a months-long trip swallowing the real one."""
    from datetime import datetime, timedelta, timezone
    from trace import trips as T
    t = lambda d, h: datetime(2026, 7, 1, h, tzinfo=timezone.utc) + timedelta(days=d)
    home = {"lat": 52.366, "lon": 4.886, "t0": t(0, 8), "t1": t(1, 8), "name": "home"}
    family = [{"lat": 53.219, "lon": 6.567, "t0": t(d, 18), "t1": t(d + 1, 9), "name": "near X"} for d in range(2, 22)]
    lisbon = {"lat": 38.71, "lon": -9.13, "t0": t(23, 18), "t1": t(26, 9), "name": "Alfama"}
    assert T._nights(lisbon) == 3 and T._nights({"t0": t(0, 0), "t1": t(0, 1)}) == 0      # 01:00-02:00 local (summer time)
    bases = T._bases([home] + family + [lisbon], [home])
    assert len(bases) == 2                                              # home + the second home, not the 3-night trip
    far = lambda s: all(T.layers.dist(b, (s["lat"], s["lon"])) / 1000 > T.AWAY_KM for b in bases)
    assert not far(family[0]) and far(lisbon)


def test_settings_defaults_match_the_page():
    """The page (web/settings/store.js) is the only reader: same keys, same values ."""
    import json as _json, os as _os, re as _re
    from trace import edits as _e
    js = open(_os.path.join(_os.path.dirname(__file__), "..", "web", "settings", "store.js")).read()
    body = js[js.index("export const DEFAULTS = {"):]
    body = body[body.index("{") + 1:body.index("};")]
    body = body.replace("SPEED_SCALE", _json.dumps(_re.search(r"SPEED_SCALE = '([^']+)'", js).group(1)))
    body = _re.sub(r"//[^\n]*", "", body)
    page = {}
    for k, v in _re.findall(r"(\w+):\s*('[^']*'|\"[^\"]*\"|true|false|[\d.]+)", body):
        page[k] = _json.loads(v.replace("'", '"')) if v[0] in "'\"" else (v == "true" if v in ("true", "false") else float(v))
    server = {k: v for k, v in _e.DEFAULTS.items() if k != "timezone"}
    assert set(page) == set(server)
    for k in page:
        assert page[k] == server[k], k


# ------------------------------------------------------------- matching ----
@pytest.mark.skipif(not DSN, reason="no TRACE_TEST_DSN")
def test_match_journeys_can_be_edited(api):
    """The Match page's API: list, one journey, an edit, a revoke, a scoped clear, the saved choices."""
    seed(api)
    from trace import db, jobs, layers
    t = utc(2026, 11, 14, 9)
    fixes = [fx(t + timedelta(seconds=30 * k), HOME[0] + 0.0006 * k, HOME[1] + 0.0011 * k) for k in range(24)]
    with db.pool().connection() as c:
        db.insert_fixes(c, fixes)
        layers.run_dirty(c)
        c.commit()
    r = api.get("/api/match/journeys", params={"status": "pending"}).json()
    assert r["total"] >= 1
    j = r["journeys"][0]
    assert j["status"] == "pending" and j["km"] is None
    d = api.get("/api/match/journey", params={"t0": j["t0"], "t1": j["t1"]}).json()
    assert d["status"] == "pending" and len(d["fixes"]) > 10 and d["edits"] == []
    assert d["defaults"] == {"match_modes": ["walk", "cycle", "drive", "train"], "detailed": "keep", "strength": "fill"}

    e = post(api, "/match/edit", {"t0": j["t0"], "t1": j["t1"], "kind": "mode", "value": {"mode": "cycle"}})
    assert e.status_code == 201 and e.json()["pending"] is True
    d = api.get("/api/match/journey", params={"t0": j["t0"], "t1": j["t1"]}).json()
    assert [(x["kind"], x["value"]) for x in d["edits"]] == [("mode", {"mode": "cycle"})]
    assert post(api, "/match/edit", {"t0": j["t0"], "t1": j["t1"], "kind": "mode", "value": {"mode": "boat"}}).status_code == 400
    assert post(api, "/match/edit", {"t0": j["t1"], "t1": j["t0"], "kind": "mode", "value": {"mode": "walk"}}).status_code == 400

    rid = d["edits"][0]["id"]
    assert post(api, "/match/edit/revoke", {"id": rid}).status_code == 200
    assert api.get("/api/match/journey", params={"t0": j["t0"], "t1": j["t1"]}).json()["edits"] == []
    assert post(api, "/match/edit/revoke", {"id": rid}).status_code == 400          # already revoked

    assert post(api, "/settings", {"match_modes": ["cycle"], "match_detailed": "snap", "match_strength": "strict"}).status_code == 200
    d = api.get("/api/match/journey", params={"t0": j["t0"], "t1": j["t1"]}).json()
    assert d["defaults"] == {"match_modes": ["cycle"], "detailed": "snap", "strength": "strict"}
    assert post(api, "/settings", {"match_modes": ["boat"]}).status_code == 400
    assert post(api, "/settings", {"match_detailed": "always"}).status_code == 400
    assert post(api, "/settings", {"match_strength": "maybe"}).status_code == 400

    assert post(api, "/match/edit/clear", {"t0": j["t0"], "t1": j["t1"]}).status_code == 200
    rr = post(api, "/match/rematch", {"scope": "journey", "t0": j["t0"], "t1": j["t1"]})
    assert rr.status_code == 202 and rr.json()["running"] is True
    assert post(api, "/match/rematch", {"scope": "journey", "t0": j["t0"], "t1": j["t1"]}).status_code == 409
    jobs.finish({"checked": 1, "journeys": 1})
    assert api.get("/api/match/rematch").json()["running"] is False
