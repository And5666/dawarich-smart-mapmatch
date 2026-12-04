"""Kinds of place (kinds.py): the map lookup, your own kind, time per kind on Insights and the notes on what changed.
The Photon features below follow the shape of real answers next to real places; names and spots are made up."""
import os
import sys
from datetime import datetime, timezone

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "server"))
import pytest

from test_webapi import DSN, api, post, seed, utc  # noqa: F401  (api is a fixture)
from trace import kinds


def abroad(api):
    """The seed's place away from home (its name differs between copies of these tests)."""
    return next(p["name"] for p in api.get("/api/places/list").json()["places"] if p["name"] != "home")


def feat(key, value, name, lat, lon, osm_id=None):
    return {"properties": {"osm_key": key, "osm_value": value, "name": name, "osm_id": osm_id, "osm_type": "N"},
            "geometry": {"coordinates": [lon, lat]}}


# ------------------------------------------------------------- pure ----
def test_osm_kind():
    assert kinds.osm_kind("amenity", "pub") == "pub" and kinds.osm_kind("amenity", "bar") == "pub"
    assert kinds.osm_kind("shop", "supermarket") == "shopping" and kinds.osm_kind("shop", "vacant") is None
    assert kinds.osm_kind("leisure", "sports_centre") == "sport" and kinds.osm_kind("amenity", "cafe") == "food"
    assert kinds.osm_kind("amenity", "cinema") == "culture" and kinds.osm_kind("amenity", "university") == "study"
    for k, v in (("highway", "footway"), ("place", "postcode"), ("building", "yes"), ("emergency", "defibrillator"),
                 ("amenity", "fuel"), ("amenity", "bench"), (None, None)):
        assert kinds.osm_kind(k, v) is None, (k, v)


def test_same_name():
    assert kinds.same_name("Boulder Hall", "The Boulder Hall")
    assert kinds.same_name("Fresco", "Fresco Westside") and kinds.same_name("Brew#1", "Brew #1")
    assert kinds.same_name("Hyde & Co", "Hyde and Co.")
    assert not kinds.same_name("Grey Fox", "Fox Necessities") and not kinds.same_name("Bar", "Barton")
    assert not kinds.same_name("Fresco", "Frescoes Road") and not kinds.same_name("", "x")
    # a street-named place must not match a town or station inside its own name (it was a house, named as a station)
    assert not kinds.same_name("near Station Road (Northfield)", "Northfield")
    assert not kinds.same_name("Fresco Westside", "Fresco")


def test_pick_by_name_not_by_nearest():
    # next to a supermarket the nearest features are a dry cleaner and a key cutter; its own pharmacy + shop win
    at = (52.37000, 4.89000)
    feats = [feat("shop", "dry_cleaning", "Spotless", 52.37002, 4.89001, 1), feat("craft", "key_cutter", "Keys", 52.37003, 4.89002, 2),
             feat("amenity", "pharmacy", "Fresco", 52.37040, 4.89060, 3), feat("amenity", "fuel", "Fresco", 52.37080, 4.89150, 4),
             feat("shop", "supermarket", "Fresco", 52.37007, 4.89020, 5), feat("amenity", "fuel", "Fresco", 52.40, 4.90, 6)]
    assert kinds.pick("Fresco", *at, feats) == ("shopping", "shop=supermarket")
    # a cinema 16 m away and a cafe of the same name 42 m away: one vote each, the nearest wins
    feats = [feat("amenity", "cinema", "Lantern", 52.37014, 4.89003, 1), feat("amenity", "cafe", "Lantern", 52.37037, 4.89007, 2),
             feat("amenity", "bar", "Undercroft Bar", 52.36999, 4.88999, 3)]
    assert kinds.pick("Lantern", *at, feats) == ("culture", "amenity=cinema")
    # the nearest is a road; the right one 19 m off; another branch 100 km away never counts
    feats = [feat("highway", "unclassified", "Union Street", 52.37000, 4.89000, 1),
             feat("leisure", "sports_centre", "The Boulder Hall", 52.37013, 4.88984, 2),
             feat("amenity", "pub", "The Boulder Hall", 51.50, 4.50, 3)]
    assert kinds.pick("Boulder Hall", *at, feats) == ("sport", "leisure=sports_centre")
    # a street, or a name only a defibrillator carries: the map does not say
    assert kinds.pick("Elm Crescent", *at, [feat("highway", "footway", "Elm Crescent", 52.3701, 4.8900, 1)]) == (None, None)
    assert kinds.pick("Main Building", *at, [feat("emergency", "defibrillator", "Main Building", 52.3701, 4.8900, 1),
                                             feat("amenity", "pub", "The Corner Bar", 52.3701, 4.8900, 2)]) == (None, None)
    # the same feature twice (search + reverse) is one vote
    f1 = feat("amenity", "pub", "Grey Fox", 52.37000, 4.89000, 9)
    assert kinds.pick("Grey Fox", *at, [f1, f1, feat("amenity", "cafe", "Grey Fox", 52.3701, 4.8901, 10)]) == ("pub", "amenity=pub")


def test_changes_rules():
    now = {"pub": {"minutes": 600}, "home": {"minutes": 9000}, "shopping": {"minutes": 100}, "food": {"minutes": 300}}
    before = {"pub": {"minutes": 120}, "home": {"minutes": 9200}, "shopping": {"minutes": 0}, "food": {"minutes": 0}}
    ch = kinds._changes(now, before, "weeks")
    assert [c["kind"] for c in ch] == ["pub", "food"]          # home: 200 min but under 30 %; shopping: under 2 h
    assert ch[0]["now_min"] == 600 and ch[0]["before_min"] == 120 and ch[0]["phrase"] == "at pubs and bars"
    assert kinds._changes(now, before, "year") == []          # a year needs 10 h
    pc = kinds._place_changes({"pub": {"minutes": 1, "places": {"a": [60, 3], "b": [30, 2]}}},
                              {"pub": {"minutes": 1, "places": {"c": [90, 4], "b": [10, 1]}}}, {"a": "Grey Fox", "c": "Fresco"}, {"b", "c"})
    assert {(c["type"], c["place_id"], c["visits"]) for c in pc} == {("new_place", "a", 3), ("stopped", "c", 4)}


# ------------------------------------------------------------- DB ----
@pytest.mark.skipif(not DSN, reason="no TRACE_TEST_DSN")
def test_kinds_end_to_end(api, monkeypatch):
    seed(api)
    from trace import db
    FLAT = abroad(api)
    pl = {p["name"]: p for p in api.get("/api/places/list").json()["places"]}
    assert pl["home"]["kind"] == "home" and pl["home"]["kind_by"] == "home"
    assert pl[FLAT]["kind"] is None and pl[FLAT]["kind_by"] is None
    assert {k["kind"] for k in api.get("/api/places/list").json()["kinds"]} == kinds.KIND_KEYS

    asked = []
    def lookup(name, lat, lon):
        asked.append(name)
        return ("pub", "amenity=pub") if name == FLAT else (None, None)
    with db.pool().connection() as c:
        assert kinds.fill(c) == {"looked_up": 0}                # no Photon set: nothing looked up
        r = kinds.fill(c, lookup)
        assert r["looked_up"] == 1 and r["found"] == 1 and asked == [FLAT]   # home is never looked up
        assert kinds.fill(c, lookup)["looked_up"] == 0           # kept: not asked again
    aid = pl[FLAT]["id"]
    got = {p["id"]: p for p in api.get("/api/places/list").json()["places"]}
    assert got[aid]["kind"] == "pub" and got[aid]["kind_by"] == "map"

    # yours wins; a bad kind is refused; "" goes back to the map's
    assert post(api, "/places/" + aid, {"kind": "food"}).status_code == 200
    got = {p["id"]: p for p in api.get("/api/places/list").json()["places"]}
    assert got[aid]["kind"] == "food" and got[aid]["kind_by"] == "you" and got[aid]["kind_auto"] == "pub"
    assert post(api, "/places/" + aid, {"kind": "casino"}).status_code == 400
    assert post(api, "/places/" + aid, {"name": "Rented room"}).status_code == 200     # a rename keeps your kind
    got = {p["id"]: p for p in api.get("/api/places/list").json()["places"]}
    assert got[aid]["kind"] == "food"
    assert post(api, "/places/" + aid, {"kind": ""}).status_code == 200
    got = {p["id"]: p for p in api.get("/api/places/list").json()["places"]}
    assert got[aid]["kind"] is None and got[aid]["kind_by"] is None   # renamed: the old lookup no longer counts...
    with db.pool().connection() as c:
        assert kinds.fill(c, lookup)["looked_up"] == 1          # ... until the new name is looked up
    assert post(api, "/places", {"name": "Gym", "lat": 1, "lon": 1, "kind": "sport"}).status_code == 201
    assert post(api, "/places", {"name": "Gym", "lat": 1, "lon": 1, "kind": 5}).status_code == 400

    # Insights: time per kind, the whole stay inside the year
    assert post(api, "/places/" + aid, {"kind": "pub"}).status_code == 200
    d = api.get("/api/insights", params={"year": 2026}).json()["place_kinds"]
    k = {r["kind"]: r for r in d["kinds"]}
    assert set(k) == {"home", "pub"}
    assert 30 * 60 <= k["home"]["minutes"] <= 42 * 60 and k["home"]["visits"] == 2      # 28 h + 14 h of fixes, less the edges
    assert 36 * 60 <= k["pub"]["minutes"] <= 39 * 60 and k["pub"]["places"][0]["name"] == "Rented room"
    assert d["kinds"][0]["kind"] == "pub" or d["kinds"][0]["minutes"] >= d["kinds"][1]["minutes"]
    assert {x["kind"] for x in d["kind_list"]} == kinds.KIND_KEYS

    # what changed: two days against the two before (14 Nov 08:00 back to 12 Nov 08:00, and 10-12 Nov)
    monkeypatch.setattr(kinds, "WINDOW_DAYS", 2)
    with db.pool().connection() as c:
        s = kinds.summary(c, 2026, 2026, now=utc(2026, 11, 14, 8))
    ch = {x["kind"]: x for x in s["changes"] if x["type"] == "kind"}
    assert ch["home"]["now_min"] < ch["home"]["before_min"] and ch["pub"]["now_min"] > ch["pub"]["before_min"]
    with db.pool().connection() as c:                            # nothing before the window: no notes
        assert kinds.summary(c, 2026, 2026, now=utc(2026, 11, 12, 8))["changes"] == []
    e = api.get("/api/insights", params={"year": 2025}).json()["place_kinds"]
    assert e["kinds"] == [] and e["changes"] == []


@pytest.mark.skipif(not DSN, reason="no TRACE_TEST_DSN")
def test_street_named_places_are_never_looked_up(api):
    """Real case: a house Trace had named after its street came out as Travel, from the station of the town in its name."""
    seed(api)
    from trace import db
    with db.pool().connection() as c:
        sid = c.execute("SELECT s.id FROM layer_seg s JOIN seg_name n ON n.seg_id = s.id WHERE n.name = %s LIMIT 1", (abroad(api),)).fetchone()[0]
        c.execute("INSERT INTO seg_name(seg_id, name, type, places_ver) VALUES (%s, 'near Station Road (Northfield)', 'street', 't2')", (sid,))
        c.commit()
        asked = []
        kinds.fill(c, lambda n, la, lo: asked.append(n) or ("travel", "railway=station"))
        assert "near Station Road (Northfield)" not in asked
    pid = next(p["id"] for p in api.get("/api/places/list").json()["places"] if p["name"] == "near Station Road (Northfield)")
    assert post(api, "/places/" + pid, {"name": "Old flat"}).status_code == 200          # renamed by you: looked up
    with db.pool().connection() as c:
        asked.clear()
        kinds.fill(c, lambda n, la, lo: asked.append(n) or (None, None))
        assert asked == ["Old flat"]


@pytest.mark.skipif(not DSN, reason="no TRACE_TEST_DSN")
def test_host_does_the_lookups(api, monkeypatch, capsys):
    """Photon reachable only from the host: `python -m trace.kinds todo`, then `apply` with what the host fetched."""
    import io
    import json
    seed(api)
    from trace import db
    with db.pool().connection() as c:
        todo = kinds.pending(c)
    assert [p["name"] for p in todo] == [abroad(api)]                    # home is not looked up
    p = todo[0]
    feats = {p["id"]: [feat("amenity", "pub", "The " + p["name"], p["lat"] + 0.0001, p["lon"], 1),
                       feat("highway", "residential", "Rua Nova", p["lat"], p["lon"], 2)],
             "a-nosuchplace": [feat("amenity", "pub", "x", 0, 0, 3)]}
    assert kinds.main(["todo"]) == 0
    assert json.loads(capsys.readouterr().out)[0]["id"] == p["id"]
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps(feats)))
    assert kinds.main(["apply"]) == 0
    assert json.loads(capsys.readouterr().out) == {"looked_up": 1, "found": 1, "left": 0}
    got = {x["id"]: x for x in api.get("/api/places/list").json()["places"]}
    assert got[p["id"]]["kind"] == "pub" and got[p["id"]]["kind_by"] == "map"
    with db.pool().connection() as c:
        assert kinds.pending(c) == []                                        # done: not asked again
    monkeypatch.setattr("sys.stdin", io.StringIO("[1, 2]"))
    assert kinds.main(["apply"]) == 2 and kinds.main(["nope"]) == 2
