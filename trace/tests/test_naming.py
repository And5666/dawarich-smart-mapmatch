"""Stay names (naming.py): home from the data, your places, street (Photon) or town + spot. Pure, no database."""
from datetime import datetime, timezone

from trace import naming, names

HOME = (52.3702, 4.8952)            # sample places in the synthetic history (tools/sample_gpx.py)
WORK = (52.3840, 4.8730)


def utc(d, h):
    return datetime(2026, 1, d, h, tzinfo=timezone.utc)


def test_nights_count_three_am():
    assert naming.nights(utc(5, 20), utc(6, 8)) == 1
    assert naming.nights(utc(5, 8), utc(5, 18)) == 0
    assert naming.nights(utc(5, 20), utc(8, 8)) == 3


def test_home_is_where_most_nights_are():
    stays = []
    for d in range(5, 10):
        stays.append({"lat": HOME[0] + 0.0003, "lon": HOME[1], "t0": utc(d, 19), "t1": utc(d + 1, 7)})
        stays.append({"lat": WORK[0], "lon": WORK[1], "t0": utc(d + 1, 8), "t1": utc(d + 1, 17)})
    stays.append({"lat": 52.09, "lon": 5.12, "t0": utc(20, 19), "t1": utc(21, 9)})          # one night away
    h = naming.detect_home(stays)
    assert h is not None and naming._m(h, HOME) < 100


def test_no_home_from_too_few_nights():
    assert naming.detect_home([{"lat": HOME[0], "lon": HOME[1], "t0": utc(5, 19), "t1": utc(6, 7)}]) is None


def test_name_order_home_place_street_town():
    places = [{"name": "Office", "lat": WORK[0], "lon": WORK[1], "radius_m": 120}]
    assert naming.name_of(HOME, HOME, places) == ("Home", "home")
    assert naming.name_of((WORK[0] + 0.0005, WORK[1]), HOME, places) == ("Office", "place")
    assert naming.name_of((52.360, 4.880), HOME, places, photon=lambda la, lo: "Example Street") == ("Example Street", "street")
    nm, ty = naming.name_of((52.360, 4.880), HOME, places)
    assert ty == "street" and nm == "Amsterdam · 52.360, 4.880" and names.is_fallback(nm)


def test_town_spots_stay_apart_but_neighbours_unify():
    a = naming.name_of((52.3601, 4.8801), None, [])[0]
    b = naming.name_of((52.3604, 4.8806), None, [])[0]          # ~50 m away, other grid cell
    c = naming.name_of((52.3801, 4.9201), None, [])[0]          # 3 km away
    assert a != c
    stays = [{"id": 1, "t0": 1, "lat": 52.3601, "lon": 4.8801, "name": a, "type": "street"},
             {"id": 2, "t0": 2, "lat": 52.3601, "lon": 4.8801, "name": a, "type": "street"},
             {"id": 3, "t0": 3, "lat": 52.3604, "lon": 4.8806, "name": b, "type": "street"},
             {"id": 4, "t0": 4, "lat": 52.3801, "lon": 4.9201, "name": c, "type": "street"}]
    out = names.unify(stays)
    assert (b == a and out == {}) or out == {3: (a, "street")}


def test_places_ver_changes_with_home_and_places():
    v1 = naming.places_ver(HOME, [])
    assert v1 == naming.places_ver(HOME, []) and v1 != naming.places_ver(WORK, [])
    assert v1 != naming.places_ver(HOME, [{"id": "u1", "name": "Office"}])
