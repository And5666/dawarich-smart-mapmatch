"""Upload formats: Overland batches and OwnTracks messages -> fixes. Pure, no database."""
from datetime import timezone

import pytest
from trace import parse


def feat(**p):
    base = {"timestamp": "2026-01-05T10:00:00Z", "device_id": "ov1", "horizontal_accuracy": 5, "battery_level": 0.8}
    base.update(p)
    return {"type": "Feature", "geometry": {"type": "Point", "coordinates": [4.89, 52.37]}, "properties": base}


def test_overland_basic():
    f = parse.overland({"locations": [feat(speed=4.2)]})[0]
    assert f["device_slug"] is None and f["stream"] == "ov1"          # the device comes from the upload key
    assert (f["lat"], f["lon"]) == (52.37, 4.89)
    assert f["ts"].tzinfo == timezone.utc and f["speed"] == 4.2 and f["battery"] == 0.8
    assert f["extra"]["overland"]["properties"]["device_id"] == "ov1"


def test_overland_negative_speed_and_percent_battery():
    f = parse.overland({"locations": [feat(speed=-1, battery_level=75)]})[0]
    assert f["speed"] is None and f["battery"] == 0.75


def test_overland_skips_bad_features_not_whole_batch():
    bad = {"type": "Feature", "geometry": {"coordinates": [999, 0]}, "properties": {"timestamp": "2026-01-05T10:00:00Z"}}
    assert len(parse.overland({"locations": [bad, feat(), "junk", {"geometry": None}]})) == 1


def test_overland_not_a_batch():
    with pytest.raises(parse.BadBatch):
        parse.overland({"points": []})


def test_owntracks_location():
    m = {"_type": "location", "lat": 52.37, "lon": 4.89, "tst": 1767607200, "acc": 9, "vel": 36, "batt": 64, "bs": 2,
         "cog": 90, "tid": "ab"}
    f = parse.owntracks(m)[0]
    assert (f["lat"], f["lon"], f["acc"]) == (52.37, 4.89, 9.0) and f["speed"] == 10.0          # 36 km/h -> 10 m/s
    assert f["battery"] == 0.64 and f["battery_state"] == "charging" and f["stream"] == "ab" and f["source"] == "owntracks"


def test_owntracks_other_messages_ignored_lists_accepted():
    msgs = [{"_type": "transition", "event": "enter"}, {"_type": "location", "lat": 52.37, "lon": 4.89, "tst": 1767607200},
            {"_type": "location", "lat": 95, "lon": 4.89, "tst": 1767607200}]
    assert len(parse.owntracks(msgs)) == 1
    with pytest.raises(parse.BadBatch):
        parse.owntracks(["nope"])


def test_times():
    assert parse._ts("2026-01-05T10:00:00Z").tzinfo == timezone.utc
    assert parse._ts(1767607200).year == 2026 and parse._ts("1767607200").year == 2026
    assert parse._ts("garbage") is None and parse._ts(None) is None
