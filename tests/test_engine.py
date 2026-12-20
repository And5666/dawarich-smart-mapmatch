"""Engine unit tests. No network: Valhalla is faked in conftest.py."""
from __future__ import annotations

import math

from conftest import LAT0, LON0, T0, encode_polyline, offset, track

from mapmatch.engine import valhalla
from mapmatch.engine.api import match_trip
from mapmatch.engine.clean import clean
from mapmatch.engine.fill import fill
from mapmatch.engine.io import read_csv_text
from mapmatch.engine.modes import label, runs, speeds
from mapmatch.engine.stays import find_stays
from mapmatch.engine.trips import split_trips

WALK = [(40, 0)] * 12          # 40 m / 30 s ≈ 4.8 km/h
DRIVE = [(500, 0)] * 12        # 500 m / 30 s = 60 km/h
STILL = [(0, 0)] * 10


# ---------------------------------------------------------------- io / clean
def test_csv_reader_tolerates_empty_fields():
    text = ("tracker_id,timestamp,lat,lon,accuracy,velocity,altitude\n"
            "a,1780000000,54.0,2.5,10,,\n"
            "a,1780000030,54.001,2.5,,3.2,12\n"
            "a,,54.0,2.5,10,0,0\n")
    pts = read_csv_text(text)
    assert len(pts) == 2
    assert pts[0]["velocity"] is None and pts[1]["accuracy"] is None and pts[1]["velocity"] == 3.2


def test_clean_drops_duplicates_bad_clock_accuracy_and_spikes():
    pts = track(WALK)
    dup = dict(pts[3], accuracy=50.0)               # same second, worse accuracy
    bogus = dict(pts[0], timestamp=1_704_067_200)   # 2024, a year before the rest
    noisy = dict(pts[5], timestamp=pts[5]["timestamp"] + 1, accuracy=400.0)
    spike = dict(pts[8], timestamp=pts[8]["timestamp"] + 2, lat=pts[8]["lat"] + 0.05)
    kept, dropped = clean(pts + [dup, bogus, noisy, spike])
    reasons = sorted(p["_drop"] for p in dropped)
    assert reasons == ["bad_time", "duplicate", "low_accuracy", "spike"]
    assert len(kept) == len(pts)
    assert all(a["timestamp"] < b["timestamp"] for a, b in zip(kept, kept[1:]))


def test_clean_drops_short_excursion():
    pts = track(DRIVE)
    far = [dict(pts[6], timestamp=pts[6]["timestamp"] + k, lat=pts[6]["lat"] + 0.08) for k in (5, 10)]
    kept, dropped = clean(pts + far)
    assert sorted(p["_drop"] for p in dropped) == ["teleport", "teleport"]
    assert len(kept) == len(pts)


# ---------------------------------------------------------------- stays / trips
def test_stays_found_and_sparse_stay_counts():
    pts = track(WALK + STILL + WALK)
    runs_ = find_stays(pts)
    assert len(runs_) == 1
    a, b = runs_[0]
    assert pts[b - 1]["timestamp"] - pts[a]["timestamp"] >= 180
    # Two fixes an hour apart at the same place are a stay too.
    sparse = track([(0, 0)], dt=3600)
    assert find_stays(sparse) == [(0, 2)]


def test_split_trips_by_long_stay_and_gap_and_drops_jitter():
    morning = track(DRIVE)
    stay = track([(1, 1)] * 70, start=(morning[-1]["lat"], morning[-1]["lon"]),
                 t0=morning[-1]["timestamp"] + 30)                 # 35 min at the office
    evening = track(DRIVE, start=(stay[-1]["lat"], stay[-1]["lon"]), t0=stay[-1]["timestamp"] + 30)
    jitter = track([(5, -5), (-5, 5)] * 5, start=(evening[-1]["lat"], evening[-1]["lon"]),
                   t0=evening[-1]["timestamp"] + 4000)            # pottering at home
    late = track(WALK, start=(evening[-1]["lat"], evening[-1]["lon"]),
                 t0=jitter[-1]["timestamp"] + 4000)
    trips = split_trips(morning + stay + evening + jitter + late)
    assert len(trips) == 3
    assert [len(t) for t in trips][0] >= len(morning) - 1


def _door_to_door(stay_min=40):
    """A logger writing a fix a minute: drive, a stay that starts 400 m on from the last moving fix, drive on."""
    a = track([(1000, 0)] * 10, dt=60)                                   # 60 km/h
    there = offset(a[-1]["lat"], a[-1]["lon"], 400, 0)
    stay = track([(0, 0)] * stay_min, start=there, t0=a[-1]["timestamp"] + 60, dt=60)
    off = offset(stay[-1]["lat"], stay[-1]["lon"], 300, 0)
    b = track([(1000, 0)] * 10, start=off, t0=stay[-1]["timestamp"] + 60, dt=60)
    return a, stay, b


def test_a_trip_runs_from_the_stay_it_leaves_to_the_stay_it_reaches():
    """The step from the last moving fix to the stay's first fix was in no trip, so it was never matched and
    Dawarich drew it straight (2.12.7: pushed trips, 170 to 640 m)."""
    a, stay, b = _door_to_door()
    trips = split_trips(a + stay + b)
    assert len(trips) == 2
    assert trips[0][-1]["timestamp"] == stay[0]["timestamp"], "the arrival fix ends the trip before the stay"
    assert trips[1][0]["timestamp"] == stay[-1]["timestamp"], "the departure fix starts the trip after it"
    assert len(trips[0]) == len(a) + 1 and len(trips[1]) == len(b) + 1, "no other stay fix joins a trip"


def test_the_stays_edge_fixes_never_make_a_trip_of_their_own():
    a, stay, _ = _door_to_door()
    jig = track([(30, 0), (-30, 0)], start=(stay[-1]["lat"], stay[-1]["lon"]), t0=stay[-1]["timestamp"] + 60, dt=60)
    stay2 = track([(0, 0)] * 40, start=(jig[-1]["lat"], jig[-1]["lon"]), t0=jig[-1]["timestamp"] + 60, dt=60)
    trips = split_trips(a + stay + jig + stay2)
    assert len(trips) == 1 and trips[0][-1]["timestamp"] == stay[0]["timestamp"]


def test_settled_fixes_are_context_for_the_stay_but_never_part_of_a_trip():
    """The portal re-splits only what follows its last settled trip. That trip now ends with the stay's first fix;
    left out of the window, a stay just over the limit fell under it and became the start of the next trip."""
    a, stay, b = _door_to_door(stay_min=30)                          # exactly the 30 min limit
    first_unsettled = stay[0]["timestamp"] + 1
    alone = split_trips([p for p in a + stay + b if p["timestamp"] >= first_unsettled])
    assert alone[0][0]["timestamp"] == stay[1]["timestamp"], "without context the stay is lost (the old window)"
    trips = split_trips(a[-3:] + stay + b, only_from=first_unsettled)
    assert len(trips) == 1
    assert trips[0][0]["timestamp"] == stay[-1]["timestamp"] and len(trips[0]) == len(b) + 1


def test_a_trip_ends_where_the_person_stopped():
    """The fixes recorded where a trip stopped used to belong to no trip at all:
    the line stopped at the last fix while still moving, so the points on the
    corner read as ones the matcher had missed, matched or not."""
    EDGE_M = 500.0   # 2.13.0's bound on the edge fix; ours (2.12.7) joins it under the trip's own gap/teleport limits
    drive = track(DRIVE)
    corner = track([(170, 20)], start=(drive[-1]["lat"], drive[-1]["lon"]),
                   t0=drive[-1]["timestamp"] + 30)          # 171 m on, 30 s later: parking
    stop = track([(1, 1), (-1, -1)] * 22, start=(corner[-1]["lat"], corner[-1]["lon"]),
                 t0=corner[-1]["timestamp"] + 60, dt=60)     # 44 min at the corner
    ride = track(DRIVE, start=(stop[-1]["lat"], stop[-1]["lon"]), t0=stop[-1]["timestamp"] + 30)
    from mapmatch.engine.geo import haversine
    assert haversine(drive[-1]["lat"], drive[-1]["lon"], corner[-1]["lat"], corner[-1]["lon"]) > 60, \
        "a real move to the corner, not scatter"
    assert haversine(drive[-1]["lat"], drive[-1]["lon"], corner[-1]["lat"], corner[-1]["lon"]) <= EDGE_M
    trips = split_trips(drive + corner + stop + ride)
    assert len(trips) == 2
    a, b = trips
    assert (a[-1]["lat"], a[-1]["lon"]) == (corner[-1]["lat"], corner[-1]["lon"]), \
        "the drive ends at the corner, not short of it"
    assert (b[0]["lat"], b[0]["lon"]) == (stop[-1]["lat"], stop[-1]["lon"]), \
        "and the ride leaves from the same corner, so the two lines meet"
    assert not any(p.get("_edge") for t in trips for p in t), "the marker never leaks out"


def test_a_stop_far_away_or_long_after_does_not_move_a_trips_end():
    """The boundary fix is only taken when the stop began just after the trip
    ended; otherwise a trip's end would be dragged across the map."""
    drive = track(DRIVE)
    later = track([(300, 0)], start=(drive[-1]["lat"], drive[-1]["lon"]),
                  t0=drive[-1]["timestamp"] + 4000)          # 400 m on, but over an hour later
    stop = track([(1, 0), (-1, 0)] * 30, start=(later[-1]["lat"], later[-1]["lon"]),
                 t0=later[-1]["timestamp"] + 60)
    trips = split_trips(drive + later + stop)
    assert len(trips) == 1
    assert trips[0][-1]["timestamp"] == drive[-1]["timestamp"], "an hour later is not this trip's end"


def test_a_boundary_fix_never_turns_jitter_into_a_trip():
    """A trip has to qualify on its moving fixes. Two of them plus a stop is
    still not a trip, however long the stop was."""
    two = track([(300, 0)])                                  # two fixes, 300 m apart
    stop = track([(1, 0), (-1, 0)] * 30, start=(two[-1]["lat"], two[-1]["lon"]),
                 t0=two[-1]["timestamp"] + 60)
    assert split_trips(two + stop) == []


# ---------------------------------------------------------------- modes
def test_speeds_prefer_device_velocity():
    pts = track(WALK, velocity=15.0)               # positions say 5 km/h, phone says 54 km/h
    assert all(abs(v - 54.0) < 1e-6 for v in speeds(pts))
    pts = track(WALK, velocity=0.0)                # zero means unknown: use positions
    assert all(3.0 < v < 7.0 for v in speeds(pts)[1:-1])


def test_labels_walk_then_drive_without_flicker():
    pts = track(WALK + DRIVE)
    labels, forced, keys = label(pts)
    rs = [m for m, _, _ in runs(labels)]
    assert rs == ["walk", "drive"]
    assert not any(forced)


def test_short_run_merges_into_neighbour():
    pts = track(DRIVE[:8] + [(40, 0)] * 2 + DRIVE[:8])   # a 60 s crawl in traffic
    labels, _, _ = label(pts)
    assert set(labels) == {"drive"}


def test_override_forces_mode():
    pts = track(DRIVE)
    ov = [{"t0": pts[0]["timestamp"], "t1": pts[-1]["timestamp"], "mode": "cycle"}]
    labels, forced, _ = label(pts, ov)
    assert set(labels) == {"cycle"} and all(forced)


def test_adjacent_stays_keep_separate_keys():
    a = track(STILL)
    b = track(STILL, start=(a[0]["lat"] + 0.05, a[0]["lon"]), t0=a[-1]["timestamp"] + 60)
    labels, _, keys = label(a + b)
    assert set(labels) == {"stay"}
    assert len({k for k in keys}) == 2


# ---------------------------------------------------------------- valhalla parsing
def test_match_splits_pieces_at_discontinuities(monkeypatch):
    shape = [(54.0, 2.5), (54.0, 2.501), (54.0, 2.502), (54.01, 2.6), (54.01, 2.601)]
    resp = {
        "shape": encode_polyline(shape),
        "edges": [{"begin_shape_index": 0, "end_shape_index": 2},
                  {"begin_shape_index": 3, "end_shape_index": 4}],
        "matched_points": [
            {"type": "matched", "edge_index": 0, "distance_along_edge": 0.0, "lat": 54.0, "lon": 2.5},
            {"type": "interpolated", "edge_index": 0, "distance_along_edge": 0.5, "lat": 54.0, "lon": 2.501},
            {"type": "unmatched", "lat": 54.005, "lon": 2.55},
            {"type": "matched", "edge_index": 1, "distance_along_edge": 1.0, "lat": 54.01, "lon": 2.601},
        ],
    }
    monkeypatch.setattr(valhalla, "post", lambda *a, **k: resp)
    m = valhalla.match([{"lat": 0, "lon": 0, "timestamp": T0 + i} for i in range(4)], "auto")
    assert len(m["pieces"]) == 2
    a = m["anchors"]
    assert a[0]["piece"] == 0 and a[1]["piece"] == 0 and a[2] is None and a[3]["piece"] == 1
    assert a[1]["arc"] > a[0]["arc"]   # interpolated points are kept, with a real position


# ---------------------------------------------------------------- fill
def test_fill_accepts_plausible_route_and_rejects_detour(fake_valhalla):
    pts = track([(300, 0)])
    a, b = pts
    assert fill(a, [], b, "drive")["kind"] == "filled"
    fake_valhalla.route_detour = 3.0
    out = fill(a, [], b, "drive")
    assert out["kind"] == "straight" and "too_long" in out["why"]
    mid = track([(150, 40)])[1] | {"timestamp": a["timestamp"] + 15}
    assert fill(a, [mid], b, "drive")["kind"] == "raw"   # keeps the fix, never a straight jump


def test_strict_never_routes_even_with_an_empty_hole(fake_valhalla):
    # The common case in real data: the GPS simply stopped recording, so the
    # hole has no fixes inside it. "Keep the recorded GPS" must still not route.
    a = {"lat": LAT0, "lon": LON0, "timestamp": T0}
    b = {"lat": LAT0 + 0.01, "lon": LON0, "timestamp": T0 + 300}
    assert fill(a, [], b, "drive", strength="fill")["kind"] == "filled"
    assert fill(a, [], b, "drive", strength="strict")["kind"] == "straight"


def test_route_anyway_waves_a_fast_route_through(fake_valhalla):
    # 5.5 km in 30 s is 660 km/h: the gate refuses it, and the editor's explicit
    # "route it anyway" is the only thing that accepts it.
    a = {"lat": LAT0, "lon": LON0, "timestamp": T0}
    b = {"lat": LAT0 + 0.05, "lon": LON0, "timestamp": T0 + 30}
    refused = fill(a, [], b, "drive")
    assert refused["kind"] == "straight" and "too_fast" in refused["why"]
    assert fill(a, [], b, "drive", force=True)["kind"] == "filled"
    # It is an override of the speed judgement, not of a broken route: a hole
    # with no route at all still falls back to the recorded points.
    fake_valhalla.fail_route = True
    assert fill(a, [], b, "drive", force=True)["kind"] == "straight"


def test_one_hole_can_be_kept_while_others_route(fake_valhalla):
    from mapmatch.engine.api import match_trip
    fake_valhalla.unmatched = {10, 25}
    pts = track([(500, 0)] * 40)
    everything = match_trip(pts, options={"strength": "fill"})
    holes = [p for s in everything["segments"] for p in s["pieces"] if p.get("gap")]
    assert len(holes) == 2 and {p["kind"] for p in holes} == {"filled"}, holes
    first = holes[0]["gap"]
    chosen = match_trip(pts, options={"strength": "fill", "keep_gaps": [first]})
    kinds = {tuple(p["gap"]): p["kind"] for s in chosen["segments"] for p in s["pieces"] if p.get("gap")}
    assert kinds[tuple(first)] in ("raw", "straight"), "this one stays as recorded"
    assert any(k == "filled" for g, k in kinds.items() if g != tuple(first)), "the other still routes"


def test_fill_strict_does_not_route_through_unmatched_fixes(fake_valhalla):
    a, mid, b = track([(150, 0), (150, 0)])
    assert fill(a, [mid], b, "drive", strength="strict")["kind"] == "raw"
    assert "/route" not in fake_valhalla.calls


# ---------------------------------------------------------------- whole trip
def _check_stream(out):
    ts = [p["timestamp"] for p in out["stream"]]
    assert ts == sorted(ts) and len(ts) == len(set(ts)), "stream timestamps must strictly increase"


def test_match_trip_gap_does_not_create_single_fix_segments(fake_valhalla):
    first = track(DRIVE)
    second = track(DRIVE, start=(first[-1]["lat"], first[-1]["lon"] + 0.01),
                   t0=first[-1]["timestamp"] + 1200)     # 20 min dropout
    out = match_trip(first + second)
    _check_stream(out)
    for s in out["segments"]:
        assert s["n_fixes"] > 1
        for p in s["pieces"]:
            assert not (p["kind"] == "raw" and p["n_in"] <= 1)
    assert out["quality"]["raw_frac"] == 0.0


def test_match_trip_walk_stay_drive(fake_valhalla):
    walk = track(WALK)
    stay = track(STILL, start=(walk[-1]["lat"], walk[-1]["lon"]), t0=walk[-1]["timestamp"] + 30)
    drive = track(DRIVE, start=(stay[-1]["lat"], stay[-1]["lon"]), t0=stay[-1]["timestamp"] + 30)
    out = match_trip(walk + stay + drive)
    _check_stream(out)
    assert [s["mode"] for s in out["segments"]] == ["walk", "stay", "drive"]
    assert out["segments"][1]["km"] == 0.0
    assert out["quality"]["matched_frac"] > 0.9


def test_unmatched_fixes_are_routed_then_kept_raw(fake_valhalla):
    pts = track(DRIVE)
    fake_valhalla.unmatched = {4, 5, 6}
    out = match_trip(pts)
    kinds = {p["kind"] for s in out["segments"] for p in s["pieces"]}
    assert "filled" in kinds and "raw" not in kinds
    fake_valhalla.fail_route = True
    out = match_trip(pts)
    kinds = [p["kind"] for s in out["segments"] for p in s["pieces"]]
    assert "raw" in kinds and "straight" not in kinds
    _check_stream(out)


def test_override_raw_keeps_original_fixes(fake_valhalla):
    pts = track(DRIVE)
    ov = [{"t0": pts[0]["timestamp"], "t1": pts[-1]["timestamp"], "mode": "raw"}]
    out = match_trip(pts, overrides=ov)
    assert [s["mode"] for s in out["segments"]] == ["raw"]
    coords = out["segments"][0]["pieces"][0]["coords"]
    assert [(c[0], c[1]) for c in coords] == [(p["lat"], p["lon"]) for p in pts]
    assert "/trace_attributes" not in fake_valhalla.calls


# ---------------------------------------------------------------- v2.1 rules
from mapmatch.engine.assemble import remove_spurs  # noqa: E402
from conftest import offset, LAT0, LON0  # noqa: E402


def _line(steps, t0=T0):
    lat, lon, t = LAT0, LON0, t0
    out = [[lat, lon, t, 1]]
    for e, n in steps:
        lat, lon = offset(lat, lon, e, n)
        t += 10
        out.append([lat, lon, t, 1])
    return out


def test_spur_with_one_poor_fix_is_cut():
    # along a road, 60 m down a side road and straight back, then on
    line = _line([(50, 0), (50, 0), (0, 60), (0, -60), (50, 0), (50, 0)])
    acc = {int(c[2]): 25.0 for c in line}
    out = remove_spurs(line, acc)
    assert max(abs(c[0] - LAT0) for c in out) * 111_320 < 5     # the side road is gone
    assert [c[2] for c in out] == sorted(c[2] for c in out)


def test_spur_with_two_accurate_fixes_is_kept():
    line = _line([(50, 0), (50, 0), (0, 40), (0, 40), (0, -40), (0, -40), (50, 0)])
    acc = {int(c[2]): 6.0 for c in line}
    assert len(remove_spurs(line, acc)) == len(line)


def test_stale_phone_speed_loses_only_at_train_speeds():
    train = track([(3000, 0)] * 6, velocity=5.0, accuracy=5.0)    # 360 km/h by position
    assert min(speeds(train)) > 300
    jump = track([(40, 0), (40, 0), (900, 0), (40, 0), (40, 0)], velocity=4.5, accuracy=10.0)
    assert max(speeds(jump)) < 20                               # one GPS jump is not a drive


def test_fast_burst_is_not_merged_into_a_walk():
    pts = track([(350, 0)] * 2 + WALK)        # two fixes at 42 km/h, then walking
    labels, _, _ = label(pts)
    assert labels[0] != "walk" and labels[-1] == "walk"


def test_train_beats_drive_at_impossible_car_speed():
    from mapmatch.engine.modes import _cost
    assert _cost("drive", 350, False) > 30 and _cost("drive", 120, False) == 0.0


def test_trail_fill_keeps_gps_when_route_strays(fake_valhalla):
    a, m1, m2, b = track([(100, 0), (100, 0), (100, 0)])
    fake_valhalla.route_detour = 1.6          # a plausible length, but 60 m off the fixes
    out = fill(a, [m1, m2], b, "walk")
    assert out["kind"] == "raw" and "off_trail" in out["why"]
    fake_valhalla.route_detour = 1.0
    assert fill(a, [m1, m2], b, "walk")["kind"] == "filled"


def test_slow_scramble_is_walking_not_a_string_of_stays():
    """Crib Goch: a fix every two minutes, 15-25 m apart, with a long pause."""
    from mapmatch.engine.modes import label
    climb = track([(18, 6)] * 40, dt=120)                       # ~0.6 km/h for 80 min
    pause = track([(1, -1), (-1, 1)] * 6, start=(climb[-1]["lat"], climb[-1]["lon"]),
                  t0=climb[-1]["timestamp"] + 120, dt=90)       # 18 min on the ridge
    on = track([(18, 6)] * 20, start=(pause[-1]["lat"], pause[-1]["lon"]),
               t0=pause[-1]["timestamp"] + 120, dt=120)
    labels, _, _ = label(climb + pause + on)
    assert "stay" not in labels and set(labels) == {"walk"}


def test_stop_to_trip_link_follows_the_road_between_their_times(fake_valhalla):
    from mapmatch.portal.push import link
    fake_valhalla.route_detour = 1.2          # a road with a bend in it
    a = {"lat": LAT0, "lon": LON0, "timestamp": T0, "tracker": "phone"}
    b = {"lat": LAT0, "lon": LON0 + 0.015, "timestamp": T0 + 300}
    pts = link(a, b, "drive")
    assert pts, "a routed link"
    assert all(T0 < p["timestamp"] < T0 + 300 for p in pts)
    assert [p["timestamp"] for p in pts] == sorted({p["timestamp"] for p in pts})
    assert all(p["ours"] and p["tracker"] == "phone" for p in pts)
    assert link(a, {**a, "timestamp": T0 + 60}) == [], "nothing to draw for a few metres"


def test_no_link_is_guessed_across_a_journey_nobody_logged(fake_valhalla):
    """Two hours at a place, then nothing for an hour, then a drive starting
    4.6 km away: the hour between is unknown, not a walk to invent."""
    from mapmatch.portal.push import link
    a = {"lat": LAT0, "lon": LON0, "timestamp": T0, "tracker": "phone"}
    assert link(a, {"lat": LAT0, "lon": LON0 + 0.067, "timestamp": T0 + 3600}) == [], "4.6 km, an hour unrecorded"
    assert link(a, {"lat": LAT0, "lon": LON0 + 0.004, "timestamp": T0 + 3600}) == [], "short, but an hour unrecorded"
    assert link(a, {"lat": LAT0, "lon": LON0 + 0.004, "timestamp": T0 + 240}, "walk"), "the step to a trip is still drawn"


def test_stop_points_never_fill_days_with_no_data():
    """The phone off for six weeks at home: one fix before, one after. The stop
    is not stamped every half hour through the weeks in between."""
    from mapmatch.portal.push import tidy_stops
    day = 86400
    run = [{"lat": LAT0, "lon": LON0, "timestamp": T0, "accuracy": 15, "tracker_id": "phone"},
           {"lat": LAT0 + 0.0003, "lon": LON0, "timestamp": T0 + 44 * day, "accuracy": 15, "tracker_id": "phone"}]
    pts = [p for c in tidy_stops(run) for p in c]
    assert sorted(p["timestamp"] for p in pts) == [T0, T0 + 44 * day]
    # Overnight at home with a fix now and then is still one stop, stamped through the night.
    night = [{**run[0], "timestamp": T0 + k * 4 * 3600} for k in range(4)]
    stamps = [p["timestamp"] for c in tidy_stops(night) for p in c]
    assert len(stamps) == 12 * 2 + 1 and stamps[-1] == T0 + 12 * 3600


def test_pushed_lines_have_no_long_straight_steps_but_jumps_stay_jumps():
    from mapmatch.engine.geo import haversine
    from mapmatch.portal.push import densify
    a = {"lat": LAT0, "lon": LON0, "timestamp": T0, "kind": "matched"}
    b = {"lat": LAT0, "lon": LON0 + 0.02, "timestamp": T0 + 60, "kind": "matched"}   # ~1.3 km
    pts = densify([a, b])
    assert all(haversine(p["lat"], p["lon"], q["lat"], q["lon"]) <= 150 for p, q in zip(pts, pts[1:]))
    assert [p["timestamp"] for p in pts] == sorted({p["timestamp"] for p in pts})
    assert len(densify([a, {**b, "kind": "straight"}])) == 2, "an unrouted jump is not drawn in"


def test_one_second_logging_does_not_split_a_ride_at_every_light():
    # A bike computer logs every second: 4 min riding at 18 km/h, 2.5 min
    # waiting in a queue at 3 km/h, 4 min riding again.
    ride = [(5, 0)] * 240
    pts = track(ride + [(0.8, 0)] * 150 + ride, dt=1)
    labels, _, _ = label(pts)
    assert {m for m, _, _ in runs(labels)} == {"cycle"}


def test_slow_ride_beside_a_railway_is_not_a_train(monkeypatch):
    from mapmatch.engine import modes
    monkeypatch.setattr(modes, "near_rail", lambda fixes: [True] * len(fixes))
    pts = track([(5, 0)] * 300, dt=1)                # 18 km/h along the line
    labels, _, _ = label(pts)
    assert set(labels) == {"cycle"}
    fast = track([(1000, 0)] * 12)                     # 120 km/h along the line
    assert set(label(fast)[0]) == {"train"}


def test_closely_logged_ride_at_town_driving_speed_is_cycling():
    # A road bike logged every second: 20 min at 30-36 km/h, never past 40.
    ride = track([(8.5, 0), (9.5, 0), (10, 0), (8.5, 0)] * 300, dt=1)
    assert set(label(ride)[0]) == {"cycle"}
    # A car logged as closely gets past 45 km/h, so it stays a drive.
    car = track([(8.5, 0)] * 300 + [(16, 0)] * 300, dt=1)
    assert set(label(car)[0]) == {"drive"}
    # A phone logging every 30 s can miss every fast moment of a drive
    # through town, so sparse slow driving is left to the speed model.
    town = track([(280, 0)] * 40)                      # 34 km/h, every 30 s
    assert set(label(town)[0]) == {"drive"}


# ---------------------------------------------------------------- GPX tracks (no accuracy)
def _bodies(monkeypatch, fake):
    seen = []

    def post(path, body, timeout=120.0):
        seen.append(body)
        return fake(path, body, timeout)
    monkeypatch.setattr(valhalla, "post", post)
    return seen


def test_gpx_track_is_searched_narrowly_but_phone_track_is_not(monkeypatch):
    # Valhalla prefers a road among its candidates even when a cycle track is
    # a metre from the fix and the road ten: only a narrow search keeps a
    # precise GPX ride on the track.
    from conftest import FakeValhalla
    seen = _bodies(monkeypatch, FakeValhalla())
    valhalla.match(track([(5, 0)] * 20, dt=1, accuracy=None), "bicycle")
    body = seen[-1]
    assert {p.get("radius") for p in body["shape"]} == {valhalla.NO_ACCURACY_RADIUS}
    assert body["trace_options"]["gps_accuracy"] == valhalla.NARROW_GPS_ACCURACY
    valhalla.match(track([(5, 0)] * 20, dt=1, accuracy=None), "bicycle", wide=True)
    assert "radius" not in seen[-1]["shape"][0]
    valhalla.match(track([(50, 0)] * 20, accuracy=8.0), "bicycle")
    body = seen[-1]
    assert {p["radius"] for p in body["shape"]} == {30}
    assert body["trace_options"]["gps_accuracy"] == valhalla.PROFILES["bicycle"]["trace_options"]["gps_accuracy"]


def test_narrow_search_falls_back_to_wide_when_it_loses_the_trace(monkeypatch):
    from conftest import FakeValhalla
    from mapmatch.engine import match as M

    class Picky(FakeValhalla):
        def _trace(self, body):
            # The narrow search finds nothing for most of the ride.
            narrow = body["shape"][0].get("radius") == valhalla.NO_ACCURACY_RADIUS
            self.unmatched = set(range(2, 15)) if narrow else set()
            return super()._trace(body)
    seen = _bodies(monkeypatch, Picky())
    res = M._match_chunk(track([(5, 0)] * 20, dt=1, accuracy=None), "bicycle")
    assert len(seen) == 2 and all(res["anchors"])
    seen = _bodies(monkeypatch, FakeValhalla())
    M._match_chunk(track([(5, 0)] * 20, dt=1, accuracy=None), "bicycle")
    assert len(seen) == 1                                    # nothing lost: no second call


def test_gpx_out_and_back_along_a_cycle_track_is_kept(fake_valhalla):
    # Out 80 m along a spur and back: fixes with no accuracy on it are a real
    # detour, not a stray fix, so the line keeps it.
    steps = [(50, 0)] * 4 + [(0, 20)] * 4 + [(0, -20)] * 4 + [(50, 0)] * 4
    res = match_trip(track(steps, dt=10, accuracy=None))
    north = max(c[0] for s in res["segments"] for p in s["pieces"] for c in p["coords"])
    assert (north - LAT0) * 111_320 > 60


def test_detailed_track_is_kept_as_recorded(fake_valhalla):
    # A watch logging every second, weaving along a cycle track.
    steps = [(5, 0.6 if k % 20 < 10 else -0.6) for k in range(400)]
    pts = track(steps, dt=1, accuracy=None)
    out = match_trip(pts)
    kinds = {p["kind"] for s in out["segments"] for p in s["pieces"]}
    assert kinds == {"recorded"} and out["quality"]["as_recorded"] and out["quality"]["kept_because"] == "detailed"
    line = [c for s in out["segments"] for p in s["pieces"] for c in p["coords"]]
    assert len(line) == len(pts) and all(abs(c[0] - p["lat"]) < 1e-9 for c, p in zip(line, pts))
    assert out["quality"]["recorded_frac"] == 1.0 and out["quality"]["raw_frac"] == 0.0
    # The trip can still ask to be snapped.
    snapped = match_trip(pts, options={"snap_recorded": True})
    assert "recorded" not in {p["kind"] for s in snapped["segments"] for p in s["pieces"]}


def test_phone_track_and_holes_in_a_detailed_one():
    from mapmatch.engine.assemble import precise, recorded_pieces
    assert not precise(track([(150, 0)] * 40))                          # every 30 s
    assert not precise(track([(5, 12 if k % 2 else -12) for k in range(60)], dt=1))   # dense but jittery
    a = track([(5, 0)] * 60, dt=1)
    b = track([(5, 0)] * 60, start=(a[-1]["lat"], a[-1]["lon"] + 0.004), t0=a[-1]["timestamp"] + 40, dt=1)
    pcs = recorded_pieces(a + b, "cycle", "strict")
    assert [p["kind"] for p in pcs][0] == "recorded" and [p["kind"] for p in pcs][-1] == "recorded"
    assert any(p.get("gap") for p in pcs)                               # the tunnel is a gap to choose


def test_a_detailed_trip_is_tidied_where_it_stops_and_where_it_has_a_hole(fake_valhalla):
    """Kept point for point where it moves. The five minutes at a cafe are one dot, not a
    tangle, and the 200 m with no signal are routed or left open, not a straight line."""
    ride = [(5, 0.5 if k % 20 < 10 else -0.5) for k in range(300)]
    a = track(ride, dt=1, accuracy=None)
    stop = track([(0.3, -0.3), (-0.3, 0.3)] * 150, start=(a[-1]["lat"], a[-1]["lon"]),
                 t0=a[-1]["timestamp"] + 1, dt=1, accuracy=None)           # 5 min at a cafe
    b = track(ride, start=(stop[-1]["lat"], stop[-1]["lon"] + 0.003), t0=stop[-1]["timestamp"] + 45,
              dt=1, accuracy=None)                                       # signal lost under a bridge
    pts = a + stop + b
    out = match_trip(pts)
    assert not out["quality"].get("as_recorded"), "something was tidied, so there is something to push"
    stays = [s for s in out["segments"] if s["mode"] == "stay"]
    assert stays and all(len({(c[0], c[1]) for p in s["pieces"] for c in p["coords"]}) == 1 for s in stays), "a stop is one dot"
    rec = [p for s in out["segments"] for p in s["pieces"] if p["kind"] == "recorded"]
    assert sum(len(p["coords"]) for p in rec) >= 580, "both rides are kept point for point"
    from mapmatch.engine.geo import haversine
    assert all(haversine(a[0], a[1], b[0], b[1]) < 100 for p in rec for a, b in zip(p["coords"], p["coords"][1:])), \
        "the hole is not part of the recorded line"
    assert any(p.get("gap") for s in out["segments"] for p in s["pieces"]), "it is a gap, routed or left open"


def test_modes_not_matched_keep_their_gps(fake_valhalla):
    drive = track(DRIVE * 3)
    out = match_trip(drive, options={"match_modes": ["cycle"]})
    assert out["quality"]["as_recorded"] and out["quality"]["kept_because"] == "modes"
    assert not fake_valhalla.calls
    assert [(p["lat"], p["lon"]) for p in out["stream"]] == [(p["lat"], p["lon"]) for p in drive]
    # Set by hand, the same drive is matched after all.
    forced = match_trip(drive, overrides=[{"t0": drive[0]["timestamp"], "t1": drive[-1]["timestamp"], "mode": "drive"}],
                        options={"match_modes": ["cycle"]})
    assert not forced["quality"].get("as_recorded") and "matched" in {p["kind"] for s in forced["segments"] for p in s["pieces"]}
    # Everything matched by default.
    assert not match_trip(drive)["quality"].get("as_recorded")


def test_only_the_unmatched_mode_keeps_its_gps_in_a_mixed_trip(fake_valhalla):
    walk = track(WALK * 2)
    drive = track(DRIVE * 3, start=(walk[-1]["lat"], walk[-1]["lon"]), t0=walk[-1]["timestamp"] + 30)
    out = match_trip(walk + drive, options={"match_modes": ["drive"]})
    by_mode = {s["mode"]: {p["kind"] for p in s["pieces"]} for s in out["segments"]}
    assert "recorded" in by_mode.get("walk", set()) and "matched" in by_mode.get("drive", set()), by_mode


def test_one_gap_can_be_routed_in_a_trip_that_keeps_its_gaps(fake_valhalla):
    fake_valhalla.unmatched = {10, 25}
    pts = track([(500, 0)] * 40)
    kept = match_trip(pts, options={"strength": "strict"})
    holes = [p for s in kept["segments"] for p in s["pieces"] if p.get("gap")]
    assert len(holes) == 2 and {p["kind"] for p in holes} <= {"raw", "straight"}, holes
    first = holes[0]["gap"]
    chosen = match_trip(pts, options={"strength": "strict", "route_gaps": [first]})
    kinds = {tuple(p["gap"]): p["kind"] for s in chosen["segments"] for p in s["pieces"] if p.get("gap")}
    assert kinds[tuple(first)] == "filled" and len(kinds) == 2
    assert all(k in ("raw", "straight") for g, k in kinds.items() if g != tuple(first))


def test_each_gap_stays_its_own_piece(fake_valhalla):
    from mapmatch.engine.assemble import merge_pieces
    a = {"kind": "raw", "coords": [[0, 0, 0, 1], [0, 1, 1, 1]], "n_in": 2, "km": 0.1}
    g = {"kind": "raw", "coords": [[0, 1, 1, 1], [0, 2, 9, 1]], "n_in": 0, "km": 0.1, "gap": [1, 9]}
    out = merge_pieces([a, g, dict(a)])
    assert len(out) == 3 and out[1]["gap"] == [1, 9]


def test_watch_stretch_inside_a_phone_trip_is_kept_and_the_rest_matched(fake_valhalla):
    from mapmatch.engine.assemble import dense_blocks, precise
    phone = track([(250, 0)] * 30, dt=30)                                   # 30 km/h, every 30 s
    watch = track([(5, 0.5 if k % 20 < 10 else -0.5) for k in range(400)], start=(phone[-1]["lat"], phone[-1]["lon"]),
                  t0=phone[-1]["timestamp"] + 1, dt=1, accuracy=None)
    pts = phone + watch
    assert not precise(pts), "mostly logged by the phone, so not a detailed trip"
    out = match_trip(pts)
    assert not out["quality"].get("as_recorded")
    kinds = {p["kind"] for s in out["segments"] for p in s["pieces"]}
    assert "matched" in kinds and "recorded" in kinds
    line = {(c[0], c[1]) for s in out["segments"] for p in s["pieces"] for c in p["coords"]}
    assert all((p["lat"], p["lon"]) in line for p, d in zip(clean(pts)[0], dense_blocks(clean(pts)[0])) if d)


def test_closely_logged_walk_at_riding_speed_is_a_ride():
    # 2.5 m/s (9 km/h) for half the time, stopped for the rest: a slow ride with stops.
    steps = [(2.5, 0)] * 60 + [(0.05, 0)] * 60
    pts = track(steps * 4, dt=1, accuracy=None)
    labels, _, _ = label(pts)
    assert "walk" not in labels and "cycle" in labels
    brisk = track([(1.6, 0)] * 400, dt=1, accuracy=None)                    # 5.8 km/h
    assert set(label(brisk)[0]) == {"walk"}


def test_trip_where_the_server_has_no_map_is_kept_as_recorded(fake_valhalla):
    fake_valhalla.no_map = True
    pts = track(DRIVE * 3)
    out = match_trip(pts)
    assert out["quality"]["as_recorded"] and out["quality"]["kept_because"] == "no_map"
    assert out["quality"]["no_map_frac"] == 1.0
    assert "/trace_attributes" not in fake_valhalla.calls


def test_train_on_an_openstreetmap_railway_outside_gb(fake_valhalla, tmp_path, monkeypatch):
    import gzip
    import json
    from mapmatch.engine import railnet
    # A railway running east with a junction halfway, far from any GB line.
    line = [[LAT0, LON0 + k * 0.005] for k in range(60)]
    branch = [[LAT0 + k * 0.004, LON0 + 0.15] for k in range(1, 20)]
    with gzip.open(tmp_path / "railways-test.json.gz", "wt") as f:
        json.dump({"name": "test", "nodes": line + branch,
                   "ways": [list(range(30)), list(range(29, 60)), [30] + list(range(60, 79))], "stations": []}, f)
    monkeypatch.setattr(railnet, "_dirs", [str(tmp_path)])
    monkeypatch.setattr(railnet, "_nets", None)
    pts = track([(830, 0)] * 24)                    # 100 km/h along the line, a fix every 30 s
    out = match_trip(pts)
    trains = [s for s in out["segments"] if s["mode"] == "train"]
    assert trains and {p["kind"] for s in trains for p in s["pieces"]} >= {"matched"}
    assert out["quality"]["p95"] < 15
    monkeypatch.setattr(railnet, "_nets", None)


def test_detail_is_judged_per_watch_block_not_per_mode():
    from mapmatch.engine.assemble import detailed_fixes, precise
    ride = track([(5, 0.5 if k % 20 < 10 else -0.5) for k in range(400)], dt=1, accuracy=None)
    phone = track([(250, 0)] * 20, start=(ride[-1]["lat"], ride[-1]["lon"]), t0=ride[-1]["timestamp"] + 30, dt=30)
    d = detailed_fixes(ride + phone[1:])
    assert all(d[:400]) and not any(d[401:])
    assert not precise(ride[100:121]), "too short to judge on its own"
    assert all(d[100:121]), "but it sits inside a detailed block"


def test_area_between_gps_and_drawn_line():
    """A drawn line that leaves the straight hop between two fixes encloses
    area; one that runs along the fixes encloses none."""
    from mapmatch.engine.quality import between
    m = 1 / 110540.0                                   # one metre of latitude
    k = 1 / (111320.0 * 0.6225)                        # one metre of longitude at 51.5 N
    a = {"lat": 51.5, "lon": -1.0, "timestamp": T0}
    b = {"lat": 51.5, "lon": -1.0 + 1000 * k, "timestamp": T0 + 100}
    along = [[51.5, -1.0, T0, 1], [51.5, -1.0 + 1000 * k, T0 + 100, 1]]
    box = [[51.5, -1.0, T0, 1], [51.5 + 200 * m, -1.0, T0 + 20, 1],
           [51.5 + 200 * m, -1.0 + 1000 * k, T0 + 80, 1], [51.5, -1.0 + 1000 * k, T0 + 100, 1]]
    seg = lambda coords, kind="matched": [{"mode": "drive", "pieces": [{"kind": kind, "coords": coords}]}]
    assert between([a, b], seg(along)).get("area_m2", 0) < 50
    q = between([a, b], seg(box))
    assert 190_000 < q["area_m2"] < 210_000            # a 1000 m x 200 m rectangle
    assert 130 < q["gap_m"] < 150 and q["bulge_max_m"] in range(195, 206)
    assert (q["bulge_t0"], q["bulge_t1"]) == (T0, T0 + 100)
    assert q["detour_line_m"] > q["detour_hop_m"] + 350
    assert between([a, b], seg(box, "recorded")) == {}, "the GPS itself encloses nothing"


def _walk(n, lat0=51.45, lon0=-2.6, dt=25, step=35.0):
    """n fixes walking east at about 5 km/h."""
    k = 1 / (111320.0 * 0.623)
    return [{"lat": lat0, "lon": lon0 + i * step * k, "timestamp": T0 + i * dt, "accuracy": 15.0} for i in range(n)]


def test_one_fix_that_jumps_off_a_walk_and_back_is_dropped():
    pts = _walk(16)
    pts[8] = {**pts[8], "lat": pts[8]["lat"] + 95 / 110540.0}          # 95 m sideways, back at the next fix
    kept, dropped = clean(pts, jitter=True)
    assert [p["timestamp"] for p in dropped if p["_drop"] == "spike"] == [pts[8]["timestamp"]]
    kept, dropped = clean(_walk(16), jitter=True)
    assert not dropped, "an ordinary walk loses nothing"
    kept, dropped = clean(pts)                                         # trip splitting sees every fix
    assert not dropped


def test_phone_hopping_to_and_fro_while_parked_is_dropped_but_a_turn_round_is_not():
    m = 1 / 110540.0
    arrive = _walk(12)                                                  # arrives on foot, phone then sits still
    home = arrive[-1]
    t = home["timestamp"]
    hops = []
    for i, off in enumerate([350, 0, 420, 0, -380, 0, 300, 0, 450, 0]):  # every 22 s: away, back, away, back
        hops.append({"lat": home["lat"] + off * m, "lon": home["lon"], "timestamp": t + 22 * (i + 1), "accuracy": 20.0})
    leave = [{**p, "lon": home["lon"] + (p["lon"] - arrive[0]["lon"]), "timestamp": hops[-1]["timestamp"] + 25 * (i + 1)}
             for i, p in enumerate(_walk(8))]
    kept, dropped = clean(arrive + hops + leave, jitter=True)
    assert sum(1 for p in dropped if p["_drop"] == "jitter") == 5, "the five hops away go, the fixes at the true spot stay"
    # A drive up a road, a turn, and back down it: three fast reversals at most, and it never comes back to one spot.
    drive = [{"lat": 51.45 + y * m, "lon": -2.6, "timestamp": T0 + 30 * i, "accuracy": 10.0}
             for i, y in enumerate([0, 400, 800, 1200, 1050, 1180, 800, 400, 0, -400, -800])]
    kept, dropped = clean(drive, jitter=True)
    assert not [p for p in dropped if p["_drop"] == "jitter"]


def test_sparse_fixes_cannot_be_slower_than_the_ground_they_cover():
    """A fix a minute, a kilometre apart: the phone's own reading taken at a
    junction (2 m/s) must not make a drive look like a bike ride."""
    drive = track([(1000, 0)] * 8, dt=60, velocity=2.0)
    assert min(speeds(drive)) > 50
    labels, _, _ = label(drive)
    assert set(labels) == {"drive"}
    # Closely logged, the reading is trusted: positions a few metres apart are noise.
    ride = track([(5, 0)] * 30, dt=1, velocity=5.0)
    assert 17 < speeds(ride)[10] < 19


def test_a_ride_does_not_turn_into_a_drive_without_a_stop():
    """The car slowing into town is still the car; a ride after parking is a ride."""
    fast = track([(900, 0)] * 10, dt=40)                                    # 81 km/h
    slow = track([(160, 0)] * 14, start=(fast[-1]["lat"], fast[-1]["lon"]), t0=fast[-1]["timestamp"] + 40, dt=40)   # 14 km/h
    labels, _, _ = label(fast + slow)
    assert set(labels) == {"drive"}, "no stop between them: one vehicle"
    parked = track([(2, 0), (-2, 0)] * 4, start=(fast[-1]["lat"], fast[-1]["lon"]), t0=fast[-1]["timestamp"] + 40, dt=40)
    ride = track([(160, 0)] * 40, start=(parked[-1]["lat"], parked[-1]["lon"]), t0=parked[-1]["timestamp"] + 40, dt=40)   # 27 min at 14 km/h
    labels, _, _ = label(fast + parked + ride)
    assert labels[-1] == "cycle" and "stay" in labels and labels[0] == "drive"
    # A short quick hop on from the car park is the car again.
    hop = track([(300, 0)] * 8, start=(parked[-1]["lat"], parked[-1]["lon"]), t0=parked[-1]["timestamp"] + 40, dt=40)   # 27 km/h, 5 min
    labels, _, _ = label(fast + parked + hop)
    assert labels[-1] == "drive"


def test_a_detour_a_car_must_make_is_kept_but_a_trail_route_is_not(fake_valhalla):
    """Two fixes 120 m apart with nothing between them. A route several times
    that length is a bad anchor for a walk or a ride, so it is drawn straight.
    For a car it is often the only legal way round — a one-way, a dual
    carriageway — and rejecting it bought worse: a straight line through the
    houses, or a pedestrian route across a housing estate that no car can drive.
    """
    a = {"lat": LAT0, "lon": LON0, "timestamp": T0}
    lat, lon = offset(LAT0, LON0, 120, 0)
    b = {"lat": lat, "lon": lon, "timestamp": T0 + 40}
    fake_valhalla.route_detour = 3.0
    drive = fill(a, [], b, "drive")
    assert drive["kind"] == "filled" and len(drive["coords"]) > 2, "a car is sent the legal way"
    # The same detour on foot, at walking pace: the map is wrong, not the walker.
    slow = {"lat": lat, "lon": lon, "timestamp": T0 + 300}
    walk = fill(a, [], slow, "walk")
    assert walk["kind"] != "filled", "on foot a route round the block is a bad anchor"
    fake_valhalla.route_detour = 1.2
    assert fill(a, [], b, "drive")["kind"] == "filled", "an ordinary route is kept"


def test_gps_kept_point_for_point_is_not_a_doubt():
    from mapmatch.engine.api import _unsure_km
    dense = [[LAT0, LON0 + k * 0.0005, T0 + 30 * k, 1] for k in range(20)]          # 33 m steps
    sparse = [[LAT0, LON0 + k * 0.01, T0 + 300 * k, 1] for k in range(3)]           # 650 m steps
    seg = lambda kind, coords, km: [{"mode": "walk", "pieces": [{"kind": kind, "coords": coords, "km": km}]}]
    assert _unsure_km(seg("raw", dense, 0.62)) == 0
    assert _unsure_km(seg("raw", sparse, 1.3)) > 1.2
    assert _unsure_km(seg("straight", sparse[:2], 0.65)) == 0.65


def test_a_routed_gap_keeps_the_times_of_the_fixes_along_it():
    """About 900 m in the first minute, 100 m in the second: the line passes
    the middle fix at its own time, not where an even speed would put it."""
    from mapmatch.engine.assemble import timed
    from mapmatch.engine.geo import haversine
    # a road with bends in it, so that no vertex is simplified away
    line = [offset(LAT0, LON0, m, 40 if (m // 100) % 2 else 0) for m in range(0, 1001, 100)]
    mid = {"lat": line[9][0], "lon": line[9][1], "timestamp": T0 + 60}
    even = timed(line, T0, T0 + 120)
    pinned = timed(line, T0, T0 + 120, [mid])
    at = lambda out: min(out, key=lambda c: haversine(c[0], c[1], mid["lat"], mid["lon"]))[2]
    assert T0 + 100 < at(even) < T0 + 115, "an even speed reaches it late"
    assert abs(at(pinned) - (T0 + 60)) < 1.5
    assert pinned[0][2] == T0 and pinned[-1][2] == T0 + 120
    assert [c[2] for c in pinned] == sorted(c[2] for c in pinned)
    far = {"lat": LAT0 + 0.01, "lon": line[5][1], "timestamp": T0 + 10}                # over a kilometre off the line
    assert [c[2] for c in timed(line, T0, T0 + 120, [far])] == [c[2] for c in even]


def _two_track_network(tmp_path):
    """A double-track main line running east for 6 km, the tracks 4 m apart and joined only by a
    crossover at each end: the shape of a real railway in OpenStreetMap."""
    import gzip
    import json
    nodes, ways = [], []
    for row, north in enumerate((0.0, 4.0)):
        ids = []
        for k in range(61):                                   # a node every 100 m
            lat, lon = offset(LAT0, LON0, 100.0 * k, north)
            ids.append(len(nodes))
            nodes.append([lat, lon])
        ways.append(ids)
    ways.append([0, 61])                                      # crossovers at the two ends
    ways.append([60, 121])
    d = tmp_path / "rail"
    d.mkdir()
    with gzip.open(d / "railways-test.json.gz", "wt") as f:
        json.dump({"name": "test", "nodes": nodes, "ways": ways, "stations": [nodes[5], nodes[55]]}, f)
    return d


def test_a_train_keeps_to_one_track(tmp_path, monkeypatch):
    """Fixes fall on either track at random. Snapped one by one the line runs to a crossover and
    back each time they change; followed as a journey it is one track, as long as the ground covered."""
    from mapmatch.engine import railnet
    monkeypatch.setattr(railnet, "_dirs", [str(_two_track_network(tmp_path))])
    monkeypatch.setattr(railnet, "_nets", None)
    fixes = []
    for k in range(11):                                       # every 500 m, alternately nearer each track
        lat, lon = offset(LAT0, LON0, 500.0 * k + 250.0, 3.5 if k % 2 else 0.5)
        fixes.append({"lat": lat, "lon": lon, "timestamp": T0 + 30 * k, "accuracy": 10.0})
    res = railnet.match(fixes)
    assert all(res["anchors"]) and len(res["pieces"]) == 1
    assert 4900 < res["pieces"][0]["cum"][-1] < 5200, "5 km of ground, 5 km of rails: no trips to the crossovers"
    assert max(a["dist"] for a in res["anchors"]) < 5
    path = railnet.between(fixes[0]["lat"], fixes[0]["lon"], fixes[-1]["lat"], fixes[-1]["lon"])
    assert path and len(path) > 40


def test_a_poor_fix_a_walker_would_have_to_run_to_is_dropped():
    pts = [{**p, "accuracy": 12.0} for p in _walk(16)]
    pts[8] = {**pts[8], "lat": pts[8]["lat"] + 110 / 110540.0, "accuracy": 38.0}     # 110 m out, and the phone says it is unsure
    kept, dropped = clean(pts, jitter=True)
    assert [p["timestamp"] for p in dropped] == [pts[8]["timestamp"]]
    sure = [{**p, "accuracy": 8.0} for p in pts]                                     # the same shape from a fix it trusts
    sure[8]["lat"] = pts[8]["lat"] - 110 / 110540.0 + 45 / 110540.0                  # 45 m: too small for the side-step rule
    kept, dropped = clean(sure, jitter=True)
    assert not dropped, "a good fix off the line is where the walker was"


def test_a_hole_nothing_explains_is_left_unconnected(fake_valhalla):
    from mapmatch.engine import assemble
    lat, lon = offset(LAT0, LON0, 3000, 0)
    hop = [[LAT0, LON0, T0, 1], [lat, lon, T0 + 600, 1]]                             # 3 km, ten minutes, nothing between
    near = [[LAT0, LON0, T0, 1], [offset(LAT0, LON0, 150, 0)[0], offset(LAT0, LON0, 150, 0)[1], T0 + 60, 1]]
    segs = [{"mode": "walk", "pieces": [{"kind": "straight", "coords": hop, "n_in": 0, "km": 3.0},
                                        {"kind": "straight", "coords": near, "n_in": 0, "km": 0.15}]}]
    assemble.unlink(segs)
    assert segs[0]["pieces"][0].get("unlinked") is True and not segs[0]["pieces"][1].get("unlinked")
    # Kept GPS is cut at such a hole; with no route to be had the two halves are not joined.
    fake_valhalla.fail_route = True
    track_ = [[LAT0, LON0 + k * 0.0003, T0 + 20 * k, 1] for k in range(5)]
    far = [[LAT0 + 0.03, LON0 + k * 0.0003, T0 + 1000 + 20 * k, 1] for k in range(5)]
    segs = [{"mode": "walk", "pieces": [{"kind": "recorded", "coords": track_ + far, "n_in": 10, "km": 3.5}]}]
    assemble.unlink(segs)
    kinds = [(p["kind"], bool(p.get("unlinked"))) for p in segs[0]["pieces"]]
    assert kinds == [("recorded", False), ("straight", True), ("recorded", False)]
    # With a route, the hole is the route: here a ride, since nobody walks 3.3 km in 15 minutes.
    fake_valhalla.fail_route = False
    segs = [{"mode": "walk", "pieces": [{"kind": "recorded", "coords": track_ + far, "n_in": 10, "km": 3.5}]}]
    assemble.unlink(segs)
    mid = segs[0]["pieces"][1]
    assert mid["kind"] == "filled" and mid.get("via") == "cycle" and not mid.get("unlinked")


def test_kept_gps_is_not_drawn_through_fixes_the_phone_was_unsure_of(fake_valhalla):
    from mapmatch.engine.assemble import _filled
    a, m1, m2, b = track([(40, 0), (40, 0), (40, 0)])
    m1 = {**m1, "lat": m1["lat"] + 90 / 111_320.0, "accuracy": 39.0}                 # scatter: 90 m off, rated poor
    fake_valhalla.fail_route = True
    pc = _filled(a, [m1, m2], b, "walk", "fill", 2)
    assert pc["kind"] == "raw" and len(pc["coords"]) == 3, "the poor fix is left out, the good one kept"


def test_an_hour_ambling_about_is_kept_not_replaced_by_a_route(fake_valhalla):
    """A walk onto open ground, then forty minutes wandering up and down at a
    stroll. Far longer than the way it went, but slow even at that length: the record,
    not scatter. A zigzag at walking pace still gives way to the route."""
    from mapmatch.engine.assemble import _filled
    fake_valhalla.route_detour = 1.6                      # no path fits the fixes: GPS is kept
    walk = track([(0, 40)] * 10, dt=33)                   # 400 m north
    amble = track(([(24.5, 0)] * 5 + [(-24.5, 0)] * 5) * 6, start=(walk[-1]["lat"], walk[-1]["lon"]),
                  t0=walk[-1]["timestamp"] + 40, dt=40)   # 40 min up and down 120 m, ~2.2 km/h
    fixes = walk + amble
    pc = _filled(fixes[0], fixes[1:-1], fixes[-1], "walk", "fill", len(fixes) - 2, pace=5.0)
    assert pc["kind"] == "raw" and len(pc["coords"]) == len(fixes), "every fix kept"

    def at(east, north, dt):
        lat, lon = offset(LAT0, LON0, east, north)
        return {"lat": lat, "lon": lon, "timestamp": T0 + dt, "accuracy": 12.0}
    zz = [at(40, 60, 60), at(80, -60, 120), at(120, 60, 180), at(160, -60, 240)]      # 360 m of line in 5 min
    zig = _filled(at(0, 0, 0), zz, at(200, 0, 300), "walk", "fill", 4, pace=5.0)
    assert zig["kind"] == "filled" and zig.get("scatter"), "a zigzag at walking pace is still scatter"


def test_kept_gps_loses_the_fixes_nobody_could_have_walked_to():
    from mapmatch.engine.assemble import calm
    def at(east, north, dt):
        lat, lon = offset(LAT0, LON0, east, north)
        return {"lat": lat, "lon": lon, "timestamp": T0 + dt, "accuracy": 12.0}
    a, b = at(0, 0, 0), at(200, 0, 150)                       # 200 m in 150 s: a walk
    zig = [at(66, 80, 50), at(133, -80, 100)]                 # ...that the fixes make 380 m of
    assert len(calm(a, zig, b, 5.0)) < 2
    straight = [at(66, 3, 50), at(133, -3, 100)]
    assert calm(a, straight, b, 5.0) == straight, "a walk the right length keeps every fix"


def test_the_tangle_where_a_trip_ends_indoors_is_one_position():
    def at(east, north, k):
        lat, lon = offset(LAT0, LON0, east, north)
        return {"lat": lat, "lon": lon, "timestamp": T0 + 30 * k, "accuracy": 14.0}
    walk = [at(40 * k, 0, k) for k in range(20)]              # 800 m to the shop
    star = [at(760 + e, n, 20 + k) for k, (e, n) in enumerate([(45, 40), (-30, -35), (50, -20), (-40, 30), (20, 55), (-15, -50), (35, 10), (0, 0)])]
    kept, dropped = clean(walk + star, jitter=True)
    assert len(dropped) >= 6 and all(p["timestamp"] >= walk[17]["timestamp"] for p in dropped), "only the last 90 m"
    assert len([p for p in kept if p["timestamp"] <= walk[16]["timestamp"]]) == 17, "the walk there is untouched"
    assert len(kept) <= 20


def test_a_ferry_line_is_not_a_path_for_a_walk():
    """The map-matcher's answer runs road, ferry, road. The ferry edge is left out: the
    fix on it has no anchor and the line is two pieces, one each side of the water."""
    from mapmatch.engine import valhalla
    pts = [offset(LAT0, LON0, 100.0 * k, 0) for k in range(4)]
    raw = {"shape": "x",
           "edges": [{"begin_shape_index": 0, "end_shape_index": 1, "use": "footway"},
                     {"begin_shape_index": 1, "end_shape_index": 2, "use": "ferry"},
                     {"begin_shape_index": 2, "end_shape_index": 3, "use": "footway"}],
           "matched_points": [{"type": "matched", "edge_index": k, "lat": pts[k][0], "lon": pts[k][1],
                               "distance_along_edge": 0.5, "distance_from_trace_point": 3.0} for k in range(3)]}
    real, real_decode = valhalla.post, valhalla.decode_polyline
    valhalla.post = lambda path, body, timeout=120.0: raw
    valhalla.decode_polyline = lambda s, precision=6: list(pts)
    try:
        fixes = [{"lat": p[0], "lon": p[1], "timestamp": T0 + 30 * k, "accuracy": 10.0} for k, p in enumerate(pts[:3])]
        m = valhalla.match(fixes, "pedestrian")
        assert len(m["pieces"]) == 2 and m["anchors"][1] is None and m["anchors"][0] and m["anchors"][2]
        assert len(valhalla.match(fixes, "auto")["pieces"]) == 1, "a car ferry is a road for a car"
    finally:
        valhalla.post, valhalla.decode_polyline = real, real_decode


def _vt_tile():
    """A vector tile by hand: a square of water with a bridge across it, and a building."""
    def vi(n):
        out = b""
        while True:
            b = n & 0x7F
            n >>= 7
            out += bytes([b | (0x80 if n else 0)])
            if not n:
                return out
    def fld(k, w, payload):
        return vi(k << 3 | w) + (payload if w == 0 else vi(len(payload)) + payload)
    zz = lambda v: vi((v << 1) ^ (v >> 31))                                     # noqa: E731
    def geom(pts, close):
        out = vi(1 << 3 | 1) + zz(pts[0][0]) + zz(pts[0][1]) + vi((len(pts) - 1) << 3 | 2)
        for (x0, y0), (x1, y1) in zip(pts, pts[1:]):
            out += zz(x1 - x0) + zz(y1 - y0)
        return out + (vi(1 << 3 | 7) if close else b"")
    def layer(name, feats, keys=(), vals=()):
        body = fld(1, 2, name.encode()) + b"".join(fld(2, 2, f) for f in feats)
        body += b"".join(fld(3, 2, k.encode()) for k in keys) + b"".join(fld(4, 2, v) for v in vals)
        return fld(3, 2, body + fld(5, 0, vi(4096)) + fld(15, 0, vi(2)))
    def feat(typ, pts, tags=()):
        return fld(2, 2, b"".join(vi(t) for t in tags)) + fld(3, 0, vi(typ)) + fld(4, 2, geom(pts, typ == 3))
    sq = lambda a, b: [(a, a), (b, a), (b, b), (a, b)]                           # noqa: E731
    return layer("water", [feat(3, sq(1000, 2000))]) + layer("buildings", [feat(3, sq(2500, 3000))]) + \
        layer("roads", [feat(2, [(900, 1500), (2100, 1500)], (0, 0))], ["is_bridge"], [fld(7, 0, vi(1))])


def test_the_basemap_says_what_is_water_a_roof_or_a_bridge():
    from mapmatch.engine import ground
    t = ground._Tile(_vt_tile())
    assert t._inside(t.water, 1500, 1200) and not t._inside(t.water, 500, 500)
    assert t._inside(t.roofs, 2700, 2700) and not t._inside(t.roofs, 1500, 1200)
    assert t.near_bridge(1500, 1520, 60) and not t.near_bridge(1500, 1200, 60), "on the bridge the water is not water"
    assert ground._tile_id(0, 0, 0) == 0 and ground._tile_id(1, 0, 0) == 1 and ground._tile_id(2, 0, 0) == 5
    ground.configure("")                                                         # no basemap: every answer is no
    assert not ground.available() and not ground.wet(LAT0, LON0) and not ground.blocked(LAT0, LON0, LAT0 + 0.01, LON0)
    ground.configure(None)


def test_fixes_on_water_go_unless_they_travel(monkeypatch):
    from mapmatch.engine import clean as cl, ground
    def at(east, north, k):
        lat, lon = offset(LAT0, LON0, east, north)
        return {"lat": lat, "lon": lon, "timestamp": T0 + 30 * k, "accuracy": 12.0}
    water = lambda lat, lon: lat > LAT0 + 30 / 110540.0                          # noqa: E731  (water north of the quay)
    monkeypatch.setattr(ground, "available", lambda: True)
    monkeypatch.setattr(ground, "wet", water)
    monkeypatch.setattr(ground, "indoors", lambda lat, lon: False)
    walk = [at(40 * k, 90 if k in (6, 7) else 0, k) for k in range(14)]          # two fixes 60 m out in the harbour
    kept, dropped = cl._afloat(walk)
    assert [p["_drop"] for p in dropped] == ["water", "water"] and len(kept) == 12
    quay = [at(40 * k, 36 if k in (6, 7) else 25, k) for k in range(14)]         # a quayside walk, two fixes 6 m out
    kept, dropped = cl._afloat(quay)
    assert not dropped and len(kept) == 14                                       # 2.13.3: moved onto the quay, kept
    assert all(not water(p["lat"], p["lon"]) for p in kept) and all("_shore" in kept[k] for k in (6, 7))
    assert all(abs(p["lat"] - LAT0) * 110540.0 <= 31 for p in kept)
    ferry = [at(40 * k, 60, k) for k in range(14)]                               # 520 m across open water: a boat
    kept, dropped = cl._afloat(ferry)
    assert not dropped


def test_a_straight_line_through_buildings_is_not_drawn(monkeypatch):
    from mapmatch.engine import assemble, ground
    lat, lon = offset(LAT0, LON0, 80, 0)
    hop = [[LAT0, LON0, T0, 1], [lat, lon, T0 + 60, 1]]
    monkeypatch.setattr(ground, "available", lambda: True)
    monkeypatch.setattr(ground, "blocked", lambda *a: "buildings")
    segs = [{"mode": "walk", "pieces": [{"kind": "straight", "coords": hop, "n_in": 0, "km": 0.08}]}]
    assemble.unlink(segs)
    assert segs[0]["pieces"][0].get("unlinked") is True
    monkeypatch.setattr(ground, "blocked", lambda *a: "")
    segs = [{"mode": "walk", "pieces": [{"kind": "straight", "coords": hop, "n_in": 0, "km": 0.08}]}]
    assemble.unlink(segs)
    assert not segs[0]["pieces"][0].get("unlinked"), "across a square it is"


# ---------------------------------------------------------------- 2.12.2
def _kept(mode, coords):
    return [{"mode": mode, "pieces": [{"kind": "recorded", "coords": coords, "n_in": len(coords), "km": 1.0}]}]


def test_a_gps_jump_over_twice_the_top_speed_is_not_drawn(fake_valhalla):
    """28 km in 80 s abroad (no map to catch it) was drawn as a straight line; the hop is cut and, nothing routing it, left unlinked."""
    from mapmatch.engine import assemble
    fake_valhalla.fail_route = True
    a = [[LAT0, LON0 + k * 0.0003, T0 + 5 * k, 1] for k in range(4)]            # few fixes: the old rules (10 hops, 3 min) never fire
    far_lat = LAT0 + 0.25                                    # 28 km north
    b = [[far_lat, LON0 + k * 0.0003, T0 + 80 + 5 * k, 1] for k in range(4)]
    segs = _kept("drive", a + b)
    assemble.unlink(segs)
    kinds = [(p["kind"], bool(p.get("unlinked"))) for p in segs[0]["pieces"]]
    assert kinds == [("recorded", False), ("straight", True), ("recorded", False)]


def test_a_fast_but_possible_hop_stays_in_the_line(fake_valhalla):
    from mapmatch.engine import assemble
    fake_valhalla.fail_route = True
    # a motorway drive logged every 30 s, 1 km apart (120 km/h): fast, but a car does it
    fast = [[LAT0 + k * 0.009, LON0, T0 + 30 * k, 1] for k in range(12)]
    segs = _kept("drive", fast)
    assemble.unlink(segs)
    assert [p["kind"] for p in segs[0]["pieces"]] == ["recorded"]
    # the same kilometre in 5 s (720 km/h) is a jump
    jump = fast[:6] + [[c[0], c[1], c[2] - 25 * (k > 5), 1] for k, c in enumerate(fast[6:], start=6)]
    jump[6] = [fast[6][0], fast[6][1], fast[5][2] + 5, 1]
    jump = jump[:7] + [[c[0], c[1], jump[6][2] + 30 * (k + 1), 1] for k, c in enumerate(fast[7:])]
    segs = _kept("drive", jump)
    assemble.unlink(segs)
    assert any(p.get("unlinked") for p in segs[0]["pieces"])


def test_one_fix_out_and_back_faster_than_anyone_can_move_is_dropped(fake_valhalla):
    from mapmatch.engine import assemble
    pts = [[LAT0, LON0 + k * 0.0001, T0 + 2 * k, 1] for k in range(8)]
    spike = list(pts)
    spike[4] = [LAT0 + 0.0009, pts[4][1], pts[4][2], 1]       # 100 m out and back in 4 s: 180 km/h on foot
    segs = _kept("walk", spike)
    assemble.unlink(segs)
    got = [c for p in segs[0]["pieces"] for c in p["coords"]]
    assert len(got) == 7 and all(abs(c[0] - LAT0) < 1e-6 for c in got)
    # a real turn (the neighbours are far apart) is not a spike
    turn = [[LAT0, LON0 + k * 0.0004, T0 + 2 * k, 1] for k in range(4)] + [[LAT0 + 0.0009, LON0 + 4 * 0.0004, T0 + 8, 1]] + \
           [[LAT0 + 0.0018, LON0 + (5 + k) * 0.0004, T0 + 10 + 2 * k, 1] for k in range(3)]
    segs = _kept("walk", turn)
    assemble.unlink(segs)
    assert sum(len(p["coords"]) for p in segs[0]["pieces"]) == len(turn)


def test_a_train_hole_is_never_drawn_along_a_road(fake_valhalla, monkeypatch):
    """The first km out of a station: no rail line fitted, so a drive route was drawn inside the train."""
    from mapmatch.engine import fill as F
    a = {"lat": LAT0, "lon": LON0, "timestamp": T0}
    lat, lon = offset(LAT0, LON0, 1000, 0)
    b = {"lat": lat, "lon": lon, "timestamp": T0 + 40}       # 1 km in 40 s: a train pace
    monkeypatch.setattr(F, "rail_path", lambda *_: None)
    monkeypatch.setattr(F, "at_station", lambda *_a, **_k: True)
    r = F.fill(a, [], b, "train")
    assert r["kind"] == "straight" and not r.get("via")
    # the walk out of a station inside a train part (its edges are filled as walks) may not become a drive either
    r = F.fill(a, [], b, "walk", rails=True)
    assert r["kind"] == "straight" and not r.get("via")
    # the same hole in a drive is still routed by road
    assert F.fill(a, [], b, "drive")["kind"] == "filled"


def test_a_pinned_time_cannot_make_a_stretch_faster_than_the_mode(fake_valhalla):
    from mapmatch.engine.assemble import timed
    from mapmatch.engine.geo import haversine
    coords = [offset(LAT0, LON0, 100 * k, 40 * (k % 2)) for k in range(21)]    # 2 km in 200 s: 36 km/h by bike (a zigzag, so none is simplified away)
    mid = offset(LAT0, LON0, 1000, 0)
    via = [{"lat": mid[0], "lon": mid[1], "timestamp": T0 + 10}]           # a fix says the line was at 1 km after 10 s: 360 km/h
    pts = timed(coords, T0, T0 + 200, via, 50.0)
    top = max(haversine(a[0], a[1], b[0], b[1]) / max(b[2] - a[2], 1e-6) * 3.6 for a, b in zip(pts, pts[1:]))
    assert top <= 50.0 + 1e-6
    free = timed(coords, T0, T0 + 200, via)
    assert max(haversine(a[0], a[1], b[0], b[1]) / max(b[2] - a[2], 1e-6) * 3.6 for a, b in zip(free, free[1:])) > 100


def _seg(mode, coords, kind="recorded"):
    return {"mode": mode, "forced": False, "profile": None, "n_fixes": len(coords),
            "pieces": [{"kind": kind, "coords": [list(c) for c in coords], "n_in": len(coords), "km": 0.0}]}


def test_the_steps_out_of_a_stop_take_their_time_from_the_stop(fake_valhalla):
    """Engine 2.12.4: the phone records little while you stand still, so the first fix away from a stop is often
    100 m from its dot a second or two after the stop's last fix. The seam ran at 30-80 km/h on foot (trips
    refused at push). The steps now take the time they need at the usual pace, out of the stop."""
    from mapmatch.engine.assemble import connect, stay_pieces
    from mapmatch.engine.geo import haversine
    stop = [{"lat": LAT0, "lon": LON0, "timestamp": T0 + 60 * k} for k in range(11)]        # 10 min stood still
    out = [offset(LAT0, LON0, 0, 100 + 5 * k) for k in range(10)]
    walk = _seg("walk", [(la, lo, T0 + 602 + 4 * k, 1) for k, (la, lo) in enumerate(out)])   # 100 m off, 2 s later
    segs = connect([{"mode": "stay", "forced": False, "profile": None, "n_fixes": 11, "pieces": stay_pieces(stop)}, walk], "fill")
    stay, moving = segs
    seam = moving["pieces"][0]["coords"]
    v = max(haversine(a[0], a[1], b[0], b[1]) / max(b[2] - a[2], 1e-6) * 3.6 for a, b in zip(seam, seam[1:]))
    assert v <= 6.0, f"{v:.0f} km/h out of the stop"
    left = stay["pieces"][-1]["coords"][-1][2]
    assert T0 + 500 <= left < T0 + 540 and abs(seam[0][2] - left) < 1e-6, "the stop ends when the steps begin"
    # and the steps into a stop the same way: the stop starts when you get there
    into = _seg("walk", [(la, lo, T0 - 40 + 4 * k, 1) for k, (la, lo) in enumerate(reversed(out))])
    stop2 = [{"lat": LAT0, "lon": LON0, "timestamp": T0 + 60 * k} for k in range(11)]
    segs = connect([into, {"mode": "stay", "forced": False, "profile": None, "n_fixes": 11, "pieces": stay_pieces(stop2)}], "fill")
    seam = segs[0]["pieces"][-1]["coords"]
    v = max(haversine(a[0], a[1], b[0], b[1]) / max(b[2] - a[2], 1e-6) * 3.6 for a, b in zip(seam, seam[1:]))
    assert v <= 6.0 and abs(segs[1]["pieces"][0]["coords"][0][2] - seam[-1][2]) < 1e-6
    # a stop never gives more than half its time
    short = [{"lat": LAT0, "lon": LON0, "timestamp": T0 + 30 * k} for k in range(3)]          # a 60 s stop
    walk = _seg("walk", [(la, lo, T0 + 62 + 4 * k, 1) for k, (la, lo) in enumerate(out)])
    stay, _ = connect([{"mode": "stay", "forced": False, "profile": None, "n_fixes": 3, "pieces": stay_pieces(short)}, walk], "fill")
    assert stay["pieces"][-1]["coords"][-1][2] >= T0 + 30


def test_a_move_between_two_stops_is_not_part_of_the_stop(fake_valhalla):
    """Engine 2.12.10: 280 m walked between two stops was kept in the second stop's segment and went out
    in the point stream as 'stay', so the push kept the recorded fixes along it and Dawarich drew them straight."""
    from mapmatch.engine.assemble import connect, stay_pieces, stream
    one = [{"lat": LAT0, "lon": LON0, "timestamp": T0 + 60 * k} for k in range(6)]
    there = offset(LAT0, LON0, 280, 0)
    two = [{"lat": there[0], "lon": there[1], "timestamp": T0 + 600 + 60 * k} for k in range(6)]
    segs = connect([{"mode": "stay", "forced": False, "profile": None, "n_fixes": 6, "pieces": stay_pieces(one)},
                    {"mode": "stay", "forced": False, "profile": None, "n_fixes": 6, "pieces": stay_pieces(two)}], "fill")
    assert [s["mode"] for s in segs] == ["stay", "stay"]
    seam = [pc for pc in segs[1]["pieces"] if pc["kind"] != "stay"]
    assert seam and all(pc["mode"] == "walk" for pc in seam)
    pts = stream(segs)
    between = [p for p in pts if T0 + 300 < p["timestamp"] <= T0 + 600]
    assert between and all(p["mode"] == "walk" for p in between), "the move is moving in the stream"
    assert all(p["mode"] == "stay" for p in pts if p["timestamp"] <= T0 + 300)


def test_a_fast_seam_beside_a_train_is_more_of_the_train(fake_valhalla, monkeypatch):
    """Engine 2.12.4: the train's last 400 m into a station, 30 km/h, was drawn as a straight 'walk'."""
    from mapmatch.engine import fill as F
    from mapmatch.engine.assemble import connect
    monkeypatch.setattr(F, "rail_path", lambda a, b: [(a["lat"], a["lon"]), (b["lat"], b["lon"])])
    ride = _seg("train", [(*offset(LAT0, LON0, -2000 + 200 * k, 0), T0 + 10 * k, 1) for k in range(11)], "matched")
    end = offset(LAT0, LON0, 400, 0)
    walk = _seg("walk", [(end[0], end[1] + 0.00001 * k, T0 + 147 + 30 * k, 1) for k in range(5)])
    train, foot = connect([ride, walk], "fill")
    assert train["pieces"][-1]["coords"][-1][2] == T0 + 147, "the seam belongs to the train"
    assert foot["pieces"][0]["kind"] == "recorded"


def test_his_own_fixes_left_unjoined_do_not_stop_a_push():
    """Engine 2.12.4: a GPS jump abroad (27 km in 3 min) is two recorded fixes, already in Dawarich as they are."""
    from mapmatch.portal.push import speed_problems
    far = offset(LAT0, LON0, 27000, 0)
    pts = [{"lat": LAT0, "lon": LON0 + 0.0001 * k, "timestamp": T0 + 10 * k, "mode": "drive", "kind": "recorded", "inserted": False}
           for k in range(3)]
    pts.append({"lat": far[0], "lon": far[1], "timestamp": T0 + 200, "mode": "drive", "kind": "straight", "inserted": False})
    assert speed_problems(pts) == []
    # what the matcher makes up across the same jump is still refused
    made = pts[:3] + [{**pts[3], "kind": "filled", "inserted": True}]
    assert len(speed_problems(made)) == 1


def test_valhalla_not_answering_is_an_outage_not_a_trace_without_roads(monkeypatch):
    """Engine 2.12.8: Valhalla was killed mid re-match; every 'no road fits' fallback took the refused
    connections for an answer and trips came back as raw GPS. Not answering must fail the match."""
    import pytest
    monkeypatch.setattr(valhalla, "_cache_path", lambda path, body: None)
    valhalla.configure("http://127.0.0.1:9")                 # nothing listens there
    try:
        with pytest.raises(valhalla.ValhallaDown):
            valhalla.post("/trace_attributes", {"shape": []}, timeout=2)
        assert not issubclass(valhalla.ValhallaDown, valhalla.ValhallaError)
        pts = track(WALK + DRIVE)
        with pytest.raises(valhalla.ValhallaDown):
            match_trip(pts)
    finally:
        valhalla.configure(None)


def test_a_wide_stop_starts_where_you_stood_not_on_the_way_in():
    """Engine 2.12.9: riding into a shop, the wide-stop finders (dwell, milling) grew
    the stop from a fix still 160-200 m out on the road, so the last half-minute of the ride became part
    of the stop and the line jumped straight to the stop's dot and back."""
    from mapmatch.engine.stays import centroid, find_dwells, find_milling
    from mapmatch.engine.geo import haversine
    # 20 s riding north at 18 km/h (10 m every 2 s), slowing over the last 100 m, then 16 min inside a
    # shop: positions every 10 s scattered 20-75 m round the spot (indoors), then riding away north.
    ride_in = [(0, 10)] * 20 + [(0, 6)] * 10 + [(0, 3)] * 10
    pts = track(ride_in, dt=2)
    shop = offset(pts[-1]["lat"], pts[-1]["lon"], 0, 30)
    ring = [(0, 0), (20, 20), (-30, 10), (10, -25), (40, 40), (-50, -20), (25, 0), (-15, 35), (60, -30), (-20, -45)]
    t = pts[-1]["timestamp"]
    for k in range(96):
        e, n = ring[k % len(ring)]
        t += 10
        lat, lon = offset(shop[0], shop[1], e * 1.2, n * 1.2)
        pts.append({"lat": lat, "lon": lon, "timestamp": t, "accuracy": 8.0, "velocity": None, "altitude": None, "tracker_id": "t"})
    pts += track([(0, 10)] * 20, start=(pts[-1]["lat"], pts[-1]["lon"]), t0=t + 2, dt=2)[1:]
    found = find_dwells(pts) + find_milling(pts)
    assert found, "the shop is a stop"
    for a, b in found:
        c = centroid(pts[a:b])
        for p in (pts[a], pts[b - 1]):
            assert haversine(c[0], c[1], p["lat"], p["lon"]) <= 80.0
    labels, _, _ = label(pts)
    # the ride in is a ride up to the last 60 m before the shop
    first_stop = labels.index("stay")
    assert haversine(shop[0], shop[1], pts[first_stop]["lat"], pts[first_stop]["lon"]) <= 80.0


def test_near_rail_edge_windows_cannot_pull_a_fix_onto_the_rail(monkeypatch):
    """Engine 2.12.11: at the start of a trip the 5-fix smoothing window is only 3 fixes, so one fix
    off the rail followed by two on it was counted as on the rail."""
    from mapmatch.engine import modes, railnet
    on = {0: False, 1: True, 2: True, 3: True, 4: True, 5: True}
    fixes = [{"lat": LAT0, "lon": LON0 + 0.001 * i, "timestamp": T0 + 30 * i} for i in range(6)]
    monkeypatch.setattr(modes.rail, "nearest", lambda la, lo: {"dist": 0.0 if on[round((lo - LON0) / 0.001)] else 500.0})
    monkeypatch.setattr(railnet, "distance", lambda la, lo: 1e9)
    assert modes.near_rail(fixes) == [False, True, True, True, True, True]
    assert modes.near_rail(fixes[::-1]) == [True, True, True, True, True, False]
    # inside the array the smoothing still bridges one fix missing from the rail shapes
    on.update({0: True, 1: True, 2: False, 3: True, 4: True, 5: True})
    assert modes.near_rail(fixes) == [True] * 6


def test_a_slow_walk_beside_a_train_is_not_folded_into_it(monkeypatch):
    """Engine 2.12.11: a 3-fix walk to the platform is shorter than a run may be and was merged into the train."""
    from mapmatch.engine import modes
    fixes = [{"lat": LAT0, "lon": LON0 + 0.00005 * i, "timestamp": T0 + 30 * i, "velocity": 1.2} for i in range(3)]
    fixes += [{"lat": LAT0, "lon": LON0 + 0.00015 + 0.004 * k, "timestamp": T0 + 90 + 30 * k, "velocity": 25.0} for k in range(1, 12)]
    labels = ["walk"] * 3 + ["train"] * 11
    modes._merge_short(fixes, labels, [False] * len(fixes))
    assert labels == ["walk"] * 3 + ["train"] * 11


def _walk_then_train_start(n_walk=6, n_train=40):
    """Synthetic trip start: a slow walk of `n_walk` fixes towards a rail line, then fast fixes along the line."""
    fixes = [{"lat": LAT0, "lon": LON0 + 0.0009 * i, "timestamp": T0 + 30 * i, "accuracy": 10.0, "velocity": None,
              "altitude": None, "tracker_id": "t"} for i in range(n_walk)]
    for k in range(n_train):
        fixes.append({"lat": LAT0, "lon": LON0 + 0.0009 * n_walk + 0.01 * k, "timestamp": T0 + 30 * (n_walk + k),
                      "accuracy": 10.0, "velocity": None, "altitude": None, "tracker_id": "t"})
    return fixes


def _rail_from(monkeypatch, lon_start):
    """A made-up rail line along the latitude of LAT0 that starts at `lon_start` and runs east."""
    from mapmatch.engine import rail, railnet
    from mapmatch.engine.geo import cumulative, haversine
    line = [(LAT0, lon_start), (LAT0, lon_start + 1.0)]

    def nearest(la, lo):
        return {"shape": 0, "seg": 0, "t": 0.0, "dist": haversine(la, lo, LAT0, min(max(lo, lon_start), lon_start + 1.0))}
    monkeypatch.setattr(rail, "nearest", nearest)
    monkeypatch.setattr(rail, "shape_line", lambda si: line)
    monkeypatch.setattr(rail, "shape_cum", lambda si: cumulative(line))
    monkeypatch.setattr(railnet, "distance", lambda la, lo: 1e9)


def test_a_trip_starting_with_a_short_walk_to_the_line_is_not_labelled_train(monkeypatch):
    """Rule: when a trip starts a few fixes away from the rail line and the first fixes are a slow walk, those
    fixes stay a walk; the train begins where the track reaches the line."""
    _rail_from(monkeypatch, LON0 + 0.0009 * 6)
    fixes = _walk_then_train_start()
    labels, _, _ = label(fixes)
    rs = runs(labels)
    assert rs[0][0] == "walk" and rs[0][1] == 0, rs
    assert rs[1][0] == "train" and rs[1][1] <= 6, rs


def test_a_trip_starting_with_a_walk_has_no_train_piece_off_the_rail(fake_valhalla, monkeypatch):
    """Rule: after matching, every piece of a train segment lies within 60 m of the rail line, and the walk at
    the start is its own walk segment."""
    from mapmatch.engine import rail
    _rail_from(monkeypatch, LON0 + 0.0009 * 6)
    out = match_trip(_walk_then_train_start())
    segs = out["segments"]
    assert segs[0]["mode"] == "walk"
    for s in segs:
        if s["mode"] != "train":
            continue
        for pc in s["pieces"]:
            for c in pc["coords"]:
                nr = rail.nearest(c[0], c[1])
                assert nr and nr["dist"] <= 60, (c, nr)


# ---------------------------------------------------------------- drive vs cycle
def test_a_bike_descending_is_not_a_drive():
    """Above cycling speed for a few seconds is a descent, not a car."""
    from mapmatch.engine.modes import holds_driving_speed, sustained_above
    descent = [(20, 0)] * 5 + [(60, 0)] * 2 + [(20, 0)] * 5      # 60 km/h for one interval
    pts = track(descent, dt=30)
    assert not holds_driving_speed(pts)
    assert sustained_above(pts, 40.0) < 60.0


def test_a_car_holding_road_speed_is_a_drive_even_logged_sparsely():
    """The point of measuring time above a speed: a 34 s log still shows a car
    covering a kilometre at 50 km/h, which no bike holds."""
    from mapmatch.engine.modes import holds_driving_speed
    # 460 m per 34 s ≈ 49 km/h, held for six intervals ≈ 3.4 minutes
    pts = track([(460, 0)] * 6, dt=34)
    assert holds_driving_speed(pts)


def test_the_roads_a_line_lands_on_break_a_tie():
    """On ordinary streets both profiles land on the same roads, so this must
    say nothing there — and speak up on a cycleway."""
    from mapmatch.engine.api import _class_score
    def res(*kinds):
        return {"anchors": [{"kind": k, "dist": 3.0} for k in kinds]}
    assert _class_score("cycle", res("residential road", "tertiary road")) == 0.0
    assert _class_score("drive", res("residential road", "tertiary road")) == 0.0
    assert _class_score("cycle", res("cycleway path", "cycleway path")) == 1.0
    assert _class_score("drive", res("cycleway path", "cycleway path")) == -1.0
    assert _class_score("drive", res()) == 0.0


def test_a_held_road_speed_turns_a_ride_into_a_drive(fake_valhalla):
    from mapmatch.engine.api import _choose_road
    pts = track([(460, 0)] * 6, dt=34)          # ~49 km/h held: a car, logged sparsely
    mode, res = _choose_road(pts, "cycle")
    assert mode == "drive" and res["anchors"]


def test_a_doppler_reading_is_only_believed_when_the_ground_agrees():
    """A single reading can be a glitch: a ride showed 53 km/h while covering
    19 km/h of ground. A car at 55 leaves 45 m behind it in three seconds."""
    from mapmatch.engine.modes import device_peak_kmh
    walk = track(WALK)                              # 4.8 km/h on the ground
    walk[3]["velocity"] = 15.3                      # 55 km/h on the clock, a glitch
    assert device_peak_kmh(walk) == 0.0
    car = track([(460, 0)] * 5, dt=34)              # ~49 km/h on the ground
    car[2]["velocity"] = 15.3                       # ...and 55 km/h on the clock
    assert device_peak_kmh(car) >= 50.0
    first = track([(460, 0)] * 5, dt=34)
    first[0]["velocity"] = 15.3                     # the first fix is not the trip
    assert device_peak_kmh(first) == 0.0


def test_a_fast_gps_interval_does_not_cut_a_walk_into_drive_bits():
    """2.13.1: 2.13.0's `_impossible_steps` relabelled any interval faster than the label's limit to
    the next mode up. On a phone logging every second one interval in ten jumps 6 m (22 km/h): that cut
    real trips into dozens of 2-fix cycle and drive bits (rides with a device record gained drive).
    A walk stays a walk."""
    steps = ([(0, 1.2)] * 9 + [(0, 6.0)]) * 12          # 1 Hz, about 6 km/h, every tenth interval 22 km/h
    labels, _, _ = label(track(steps, dt=1))
    assert set(labels) == {"walk"}, sorted(set(labels))


def test_an_ordinary_walk_is_all_walk():
    from mapmatch.engine.modes import label
    labels, _, _ = label(track([(40, 0)] * 12))
    assert set(labels) == {"walk"}




def test_a_lone_fix_far_off_a_creeping_track_is_still_a_spike():
    """2.13.0 kept an out-and-back that added more than 300 m of path as a journey. 2.13.1 does not:
    on a real history the only trip it changed was one where a stray fix ~110 m off a stop (and back) was kept
    and the stop became a 0.7 km walk out to it. The fixture here (270 m out, back 100 m on, in 77 s) is
    still dropped as a spike."""
    from mapmatch.engine.clean import clean
    step = 1 / 111_320.0
    def at(north, k):
        return {"lat": LAT0 + north * step, "lon": LON0, "timestamp": T0 + 40 * k, "accuracy": 12}
    run = [at(0, k) for k in range(4)] + [at(270, 4)] + [at(100, k) for k in range(5, 9)]
    _, dropped = clean(run, jitter=True)
    assert [p["timestamp"] for p in dropped] == [T0 + 160]


def test_a_mountain_bike_descent_held_above_40_is_still_a_ride(fake_valhalla):
    """2.13.1 does not take 'a road speed held for a minute' as proof of a car (2.13.0 did): a
    mountain-bike ride had its 2.8 km descent drawn as a drive. Two minutes at 42 km/h amid
    ordinary riding is a bike downhill."""
    from mapmatch.engine.api import _choose_road
    pts = track([(0, 50)] * 20 + [(0, 117)] * 12 + [(0, 50)] * 20, dt=10)     # 18 km/h, 2 min at 42, 18
    mode, _ = _choose_road(pts, "cycle")
    assert mode == "cycle"


def test_a_short_car_gap_with_no_car_route_keeps_the_recorded_fix(fake_valhalla, monkeypatch):
    """2.13.1 kept the walking-profile fallback so a drive gap was not a straight line through houses.
    2.13.7 leaves the recorded fix instead: a car is never drawn down a footway."""
    def post(path, body, timeout=120.0):
        if path == "/route" and body.get("costing") == "auto":
            raise valhalla.ValhallaError("HTTP 400: no route")
        return fake_valhalla(path, body, timeout)
    monkeypatch.setattr(valhalla, "post", post)
    monkeypatch.setattr(valhalla, "car_ways", lambda shape: False)     # the walking route is a footway
    a = {"lat": LAT0, "lon": LON0, "timestamp": T0}
    lat, lon = offset(LAT0, LON0, 150, 0)                   # a hop (under HOLE_M), with a fix between
    mid = {"lat": offset(LAT0, LON0, 75, 5)[0], "lon": offset(LAT0, LON0, 75, 5)[1], "timestamp": T0 + 15}
    b = {"lat": lat, "lon": lon, "timestamp": T0 + 30}
    out = fill(a, [mid], b, "drive")
    assert out["kind"] == "raw" and len(out["coords"]) == 3, out.get("why")


# ---------------------------------------------------------------- water (2.13.2)
def _dock(monkeypatch, west_m=40.0, east_m=100.0, south_m=-1e9, bridge_n=None):
    """Water between west_m and east_m metres east of LON0 (a dock running north-south), optionally a bridge
    across it at bridge_n metres north of LAT0. The real ground module answers, from this map."""
    from mapmatch.engine import ground
    kx = 111320.0 * math.cos(math.radians(LAT0))

    def wet(lat, lon):
        e, n = (lon - LON0) * kx, (lat - LAT0) * 110540.0
        on_bridge = bridge_n is not None and abs(n - bridge_n) <= ground.BRIDGE_M
        return west_m <= e <= east_m and n >= south_m and not on_bridge
    monkeypatch.setattr(ground, "available", lambda: True)
    monkeypatch.setattr(ground, "wet", wet)
    return wet


def _wline(points_m, t0=T0, dt=10):
    """[[lat, lon, ts, is_fix]] through (east, north) metres from (LAT0, LON0)."""
    out = []
    for k, (e, n) in enumerate(points_m):
        lat, lon = offset(LAT0, LON0, e, n)
        out.append([lat, lon, t0 + dt * k, 1])
    return out


def test_a_matched_line_across_a_dock_is_not_drawn_when_no_dry_way_fits(monkeypatch):
    """A walk went round the head of a dock; the map has a floating pontoon across it as a footway, and the matched
    line ran over it. With no dry way that fits the time,
    the stretch over the water is left unconnected; the dry line either side stays."""
    from mapmatch.engine import assemble, dry
    _dock(monkeypatch)
    monkeypatch.setattr(valhalla, "route", lambda *a, **k: None)
    coords = _wline([(0, 0), (20, 0), (40, 0), (70, 0), (100, 0), (120, 0), (140, 0)])
    seg = {"mode": "walk", "pieces": [assemble._piece("matched", coords, 7)]}
    assert dry.keep_off_water([seg], []) == 1
    kinds = [(p["kind"], bool(p.get("unlinked"))) for p in seg["pieces"]]
    assert kinds == [("matched", False), ("straight", True), ("matched", False)], kinds
    hole = seg["pieces"][1]
    assert hole["why"] == ["water"] and hole["gap"] == [int(hole["coords"][0][2]), int(hole["coords"][-1][2])]
    for p in seg["pieces"]:
        if not p.get("unlinked"):
            assert dry.wet_m(p["coords"]) == 0.0
    # the time and the ends are those of the original line
    assert seg["pieces"][0]["coords"][0] == coords[0] and seg["pieces"][-1]["coords"][-1] == coords[-1]


def test_a_line_across_a_dock_takes_the_dry_way_round_when_it_fits(monkeypatch):
    """The same crossing with time to walk round the head of the dock (it ends 60 m north): the route that
    goes round replaces the stretch over the water, and the ways under the old line are ruled out."""
    from mapmatch.engine import assemble, dry
    _dock(monkeypatch, south_m=-60.0)
    asked = []

    def route(locs, profile="auto", timeout=60.0, radius=None, avoid=None):
        asked.append(avoid)
        a, b = locs[0], locs[-1]
        if not avoid:                                    # the pontoon again
            return {"shape": [(a["lat"], a["lon"]), (b["lat"], b["lon"])], "length_m": 0, "time_s": 0}
        round_ = [offset(LAT0, LON0, 30, -1), offset(LAT0, LON0, 30, -70), offset(LAT0, LON0, 110, -70), offset(LAT0, LON0, 110, -1)]
        return {"shape": [(a["lat"], a["lon"]), *round_, (b["lat"], b["lon"])], "length_m": 0, "time_s": 0}
    monkeypatch.setattr(valhalla, "route", route)
    coords = _wline([(0, 0), (20, 0), (40, 0), (70, 0), (100, 0), (120, 0), (140, 0)], dt=45)
    seg = {"mode": "walk", "pieces": [assemble._piece("matched", coords, 7)]}
    assert dry.keep_off_water([seg], []) == 1
    assert [p["kind"] for p in seg["pieces"]] == ["matched", "filled", "matched"]
    assert seg["pieces"][1]["water"] == "rerouted" and not any(p.get("unlinked") for p in seg["pieces"])
    assert all(dry.wet_m(p["coords"]) == 0.0 for p in seg["pieces"])
    assert asked[0] and all(len(ring) == 5 for ring in asked[0]), "the wet stretch is ruled out from the first try"
    ts = [c[2] for p in seg["pieces"] for c in p["coords"]]
    assert ts == sorted(ts) and ts[0] == coords[0][2] and ts[-1] == coords[-1][2]


def test_a_bridge_a_bank_and_a_train_are_left_alone(monkeypatch):
    """Over a bridge the water is not water; a path drawn a metre or two inside the bank is the bank; a train's
    line follows the rails; GPS kept as recorded is not the engine's line; a gap the user keeps is his."""
    from mapmatch.engine import assemble, dry
    _dock(monkeypatch, bridge_n=0.0)
    monkeypatch.setattr(valhalla, "route", lambda *a, **k: (_ for _ in ()).throw(AssertionError("no route needed")))
    over = assemble._piece("matched", _wline([(0, 0), (70, 0), (140, 0)]), 3)
    bank = assemble._piece("filled", _wline([(30, 50), (41.5, 60), (41.5, 120), (30, 130)]), 2)
    seg = {"mode": "cycle", "pieces": [over, bank]}
    across = _wline([(0, 30), (140, 30)])
    train = {"mode": "train", "pieces": [assemble._piece("matched", across, 2)]}
    kept = {"mode": "walk", "pieces": [{**assemble._piece("straight", across, 0), "kept": True}]}
    gps = {"mode": "walk", "pieces": [assemble._piece("recorded", across, 2)]}
    before = [[dict(p) for p in s["pieces"]] for s in (seg, train, kept, gps)]
    assert dry.keep_off_water([seg, train, kept, gps], []) == 0
    assert [[dict(p) for p in s["pieces"]] for s in (seg, train, kept, gps)] == before


def test_a_straight_join_over_water_is_never_drawn(monkeypatch):
    """A plain line between two fixes across the water (a seam to a stop, a hole) is routed round or not drawn,
    whatever the segment it sits in (a seam kept in a stop's segment carries its own mode)."""
    from mapmatch.engine import assemble, dry
    _dock(monkeypatch)
    monkeypatch.setattr(valhalla, "route", lambda *a, **k: None)
    join = {**assemble._piece("join", _wline([(10, 0), (130, 0)], dt=60), 0), "mode": "walk"}
    seg = {"mode": "stay", "pieces": [assemble._piece("stay", _wline([(10, 0)]), 5), join]}
    assert dry.keep_off_water([seg], []) == 1
    assert seg["pieces"][1]["unlinked"] and seg["pieces"][1]["mode"] == "walk"


def test_only_the_stretch_over_water_goes(monkeypatch):
    """A line over a pontoon that runs on into a dry plain line along the quay (open ground): the cut ends at that
    line's start, so the dry join stays drawn. And a hop with dry ground straight across (a route that strayed onto a
    landing stage and back) is drawn as the plain line, like any short hop over open ground."""
    from mapmatch.engine import assemble, dry
    _dock(monkeypatch, west_m=40.0, east_m=60.0)
    monkeypatch.setattr(valhalla, "route", lambda *a, **k: None)
    over = assemble._piece("matched", _wline([(0, 0), (20, 0), (50, 0), (68, 0)], dt=20), 4)
    quay = assemble._piece("join", _wline([(68, 0), (150, 0)], t0=T0 + 60, dt=60), 0)
    seg = {"mode": "walk", "pieces": [over, quay]}
    assert dry.keep_off_water([seg], []) == 1
    assert [(p["kind"], bool(p.get("unlinked"))) for p in seg["pieces"]] == [("matched", False), ("straight", True), ("join", False)]
    assert seg["pieces"][2]["coords"] == quay["coords"]
    # out to a landing stage and back, between two points on the bank
    stray = assemble._piece("filled", _wline([(30, 10), (52, 10), (52, 40), (30, 40)], dt=5), 0)
    seg = {"mode": "cycle", "pieces": [stray]}
    monkeypatch.setattr(dry.ground, "blocked", lambda *a: "")
    assert dry.keep_off_water([seg], []) == 1
    assert [p["kind"] for p in seg["pieces"]] == ["join"] and seg["pieces"][0]["water"] == "joined"


# ---------------------------------------------------------------- walks (2.13.3)
def _heading_walk(legs, dt=10, v=1.3, acc=8.0, t0=T0, start=(LAT0, LON0)):
    """Fixes along `legs` = [(bearing_deg, seconds), ...] at v m/s, every dt s, each with the phone's heading."""
    lat, lon = start
    out, t = [], t0
    for brg, secs in legs:
        for _ in range(int(secs // dt)):
            out.append({"lat": lat, "lon": lon, "timestamp": t, "accuracy": acc, "velocity": v, "course": brg,
                        "altitude": None, "tracker_id": "t"})
            lat, lon = offset(lat, lon, v * dt * math.sin(math.radians(brg)), v * dt * math.cos(math.radians(brg)))
            t += dt
    out.append({"lat": lat, "lon": lon, "timestamp": t, "accuracy": acc, "velocity": v, "course": legs[-1][0],
                "altitude": None, "tracker_id": "t"})
    return out


def test_fixes_reflected_off_buildings_are_dropped_by_their_own_heading():
    """Two fixes at 8-9 m accuracy sat 28 m off the street (on the next street over) while the phone headed up
    the street; the walk was matched round the block. The heading says where the walk went."""
    from mapmatch.engine.clean import _sideways
    pts = _heading_walk([(350, 120)])
    for k in (6, 7):                                   # two in a row pushed 28 m to the east
        pts[k]["lat"], pts[k]["lon"] = offset(pts[k]["lat"], pts[k]["lon"], 28.0, 0.0)
    kept, gone = _sideways([dict(p) for p in pts])
    assert sorted(p["timestamp"] for p in gone) == [pts[6]["timestamp"], pts[7]["timestamp"]]
    assert all(p["_drop"] == "course" for p in gone)
    # the same through clean(): matching sees the street, not the next one over
    kept, dropped = clean(pts, jitter=True)
    assert {p["timestamp"] for p in dropped if p["_drop"] == "course"} == {pts[6]["timestamp"], pts[7]["timestamp"]}


def test_a_real_corner_and_a_curve_keep_every_fix():
    from mapmatch.engine.clean import _sideways
    corner = _heading_walk([(0, 60), (90, 60)])                       # north, then east round a corner
    curve = _heading_walk([(b, 10) for b in range(0, 180, 15)])      # a half circle of about 40 m radius
    zigzag = _heading_walk([(45, 30), (315, 30), (45, 30), (315, 30)])
    for pts in (corner, curve, zigzag):
        kept, gone = _sideways([dict(p) for p in pts])
        assert not gone


def test_heading_check_leaves_rides_sparse_logs_and_phones_without_a_heading_alone():
    """On a bike the reckoning's own error is 15-20 m (checked against a watch's track: every fix it took out was
    within 3-7 m of the watch). A logger's 30 s steps miss the zigzag over a crossing."""
    from mapmatch.engine.clean import _sideways
    ride = _heading_walk([(350, 120)], v=5.0)
    sparse = _heading_walk([(350, 300)], dt=30)
    blind = _heading_walk([(350, 120)])
    for p in blind:
        p["course"] = None
    for pts in (ride, sparse, blind):
        k = len(pts) // 2
        pts[k]["lat"], pts[k]["lon"] = offset(pts[k]["lat"], pts[k]["lon"], 30.0, 0.0)
        kept, gone = _sideways([dict(p) for p in pts])
        assert not gone


def test_a_steady_walk_in_is_not_taken_for_arriving(monkeypatch):
    """The last 90 s of a walk to a building (25 fixes at 2-5 m, 1.2 m/s, up the street, across and back down the
    quay) were dropped as 'inside', because the first of them was under a roof. Only what comes after the walking
    stops is the stop."""
    from mapmatch.engine import clean as C, ground
    walk = _heading_walk([(0, 200), (270, 40), (180, 40)], dt=5, v=1.2, acc=4.0)   # up, across, back down: a hook
    end = walk[-1]
    inside = [dict(end, timestamp=end["timestamp"] + 20 * (k + 1), velocity=0.1, course=None, accuracy=25.0,
                   lat=offset(end["lat"], end["lon"], (-1) ** k * 12.0, 6.0)[0],
                   lon=offset(end["lat"], end["lon"], (-1) ** k * 12.0, 6.0)[1]) for k in range(6)]
    pts = walk + inside
    first_hook = walk[-17]                                   # the turn across: everything after is within 60 m
    monkeypatch.setattr(ground, "available", lambda: True)
    monkeypatch.setattr(ground, "indoors", lambda lat, lon: lat >= first_hook["lat"] - 1e-6)
    kept, gone = C._settle([dict(p) for p in pts])
    kept_ts = {p["timestamp"] for p in kept}
    assert all(p["timestamp"] in kept_ts for p in walk), "every walking fix stays"
    assert {p["timestamp"] for p in gone} <= {p["timestamp"] for p in inside}
    # and with no speed (an old log) the rule is as it was: the stop starts at the door
    old = [dict(p, velocity=None, course=None) for p in pts]
    kept, gone = C._settle(old)
    assert any(p["timestamp"] in {q["timestamp"] for q in walk} for p in gone)


def test_one_step_through_a_building_does_not_throw_the_walk_away(monkeypatch):
    """Seven fixes at 5-12 m heading along a quay; the map had no path there, one step between two of them clipped
    a building, and all seven were set aside for a straight line through the buildings. Now only the fix that
    makes the step goes, and the rest are the line."""
    from mapmatch.engine import assemble, ground
    pts = _heading_walk([(60, 120)], dt=10, v=1.4)
    a, b, mids = pts[0], pts[-1], pts[1:-1]
    bad = mids[4]
    bad["lat"], bad["lon"] = offset(bad["lat"], bad["lon"], 0.0, -35.0)      # one fix 35 m off, into a building
    monkeypatch.setattr(ground, "available", lambda: True)
    monkeypatch.setattr(ground, "wet", lambda lat, lon: False)
    monkeypatch.setattr(ground, "blocked", lambda la0, lo0, la1, lo1: "buildings"
                        if (la0, lo0) == (bad["lat"], bad["lon"]) or (la1, lo1) == (bad["lat"], bad["lon"]) else "")
    monkeypatch.setattr(valhalla, "route", lambda *a, **k: None)
    monkeypatch.setattr(assemble, "fill", lambda *a, **k: {"kind": "raw", "why": ["off_trail"]})
    pc = assemble._filled(a, mids, b, "walk", "fill", len(mids) + 1, pace=5.0)
    assert pc["kind"] == "raw"
    ts = [c[2] for c in pc["coords"]]
    assert bad["timestamp"] not in ts and len(ts) == len(pts) - 1
    # with every step blocked there is nothing to keep: then, and only then, the line is straight
    monkeypatch.setattr(ground, "blocked", lambda *a: "buildings")
    assert assemble._filled(a, mids, b, "walk", "fill", len(mids) + 1, pace=5.0)["kind"] == "straight"


# ---------------------------------------------------------------- lines reach their stops (2.13.3)

def _line_from(east0):
    pts = [offset(LAT0, LON0, east0 + 12 * k, 0) for k in range(12)]
    return [{"mode": "walk", "pieces": [{"kind": "matched", "coords": [[la, lo, T0 + 10 * k, 1] for k, (la, lo) in enumerate(pts)],
                                         "n_in": 12, "km": 0.132}]}]


def test_the_line_is_joined_to_the_stop_it_leaves(monkeypatch):
    """The fixes start moving 60 m from the stop's dot: the line is joined to the dot by a walking route (or a straight
    step when nothing is in the way), drawn like any other line; never further than STOP_LINK_MAX_M."""
    from mapmatch.engine import api, ground
    monkeypatch.setattr(ground, "available", lambda: False)
    monkeypatch.setattr(ground, "blocked", lambda *a: "")
    asked = []

    def route(locs, profile="auto", **k):
        asked.append(profile)
        return {"shape": [(locs[0]["lat"], locs[0]["lon"]), (locs[1]["lat"], locs[1]["lon"])], "length_m": 60.0, "time_s": 50.0}
    monkeypatch.setattr(valhalla, "route", route)
    segs = _line_from(60)
    first = segs[0]["pieces"][0]["coords"][0]
    api._to_stops(segs, {"start": [LAT0, LON0]})
    piece = segs[0]["pieces"][0]
    assert piece.get("link") == "stop" and piece["kind"] == "join" and asked == ["pedestrian"]
    assert abs(piece["coords"][0][0] - LAT0) < 1e-9 and abs(piece["coords"][0][1] - LON0) < 1e-9
    assert piece["coords"][-1][:2] == first[:2] and 0.055 < piece["km"] < 0.065
    end = _line_from(60)
    last = end[0]["pieces"][0]["coords"][-1]
    stop = offset(LAT0, LON0, 60 + 12 * 11 + 40, 0)
    api._to_stops(end, {"end": list(stop)})
    assert end[0]["pieces"][-1].get("link") == "stop" and end[0]["pieces"][-1]["coords"][0][:2] == last[:2]
    near = _line_from(8)
    api._to_stops(near, {"start": [LAT0, LON0]})
    assert len(near[0]["pieces"]) == 1, "already at the stop"
    far = _line_from(600)
    api._to_stops(far, {"start": [LAT0, LON0]})
    assert len(far[0]["pieces"]) == 1, "a 600 m gap is not guessed"
    monkeypatch.setattr(valhalla, "route", lambda *a, **k: None)
    monkeypatch.setattr(ground, "blocked", lambda *a: "buildings")
    walled = _line_from(60)
    api._to_stops(walled, {"start": [LAT0, LON0]})
    assert len(walled[0]["pieces"]) == 1, "no way and a wall: nothing drawn"
    train = _line_from(60)
    train[0]["mode"] = "train"
    api._to_stops(train, {"start": [LAT0, LON0]})
    assert len(train[0]["pieces"]) == 1


def test_a_walk_with_a_steady_heading_is_walking_even_when_the_phone_says_it_is_slow():
    """The phone's speed can sit at 0.2-0.9 m/s on a real walk; its heading agreeing with each step at walking pace
    is enough. Fixes that jump about with no heading are not a walk."""
    from mapmatch.engine import clean as C
    walk = [{"lat": offset(LAT0, LON0, 0, 8 * k)[0], "lon": offset(LAT0, LON0, 0, 8 * k)[1], "timestamp": T0 + 10 * k,
             "accuracy": 10.0, "velocity": 0.3, "course": 2.0} for k in range(5)]
    assert C._last_moving(walk) >= 2
    scatter = [dict(p, course=None, velocity=0.0) for p in walk]
    assert C._last_moving(scatter) == -1
    wrong_way = [dict(p, course=180.0) for p in walk]
    assert C._last_moving(wrong_way) == -1


def _from_stop(line, stop):
    return abs(line[0][0] - stop[0]) < 1e-9 and abs(line[0][1] - stop[1]) < 1e-9


def test_fixes_across_water_from_the_stop_are_set_aside_only_when_a_later_one_can_be_reached(monkeypatch):
    from mapmatch.engine import api, dry, ground
    stop = (LAT0, LON0)
    far_side = [{"lat": offset(LAT0, LON0, 50, 10 * k)[0], "lon": offset(LAT0, LON0, 50, 10 * k)[1],
                 "timestamp": T0 + 30 + 10 * k} for k in range(3)]
    reachable = [{"lat": offset(LAT0, LON0, 0, 60 + 10 * k)[0], "lon": offset(LAT0, LON0, 0, 60 + 10 * k)[1],
                  "timestamp": T0 + 90 + 10 * k} for k in range(12)]
    monkeypatch.setattr(ground, "available", lambda: True)
    monkeypatch.setattr(dry, "crossings", lambda line: [(10.0, 40.0)] if len(line) == 2 and
                        _from_stop(line, stop) and line[1][1] > LON0 + 0.0005 else [])
    monkeypatch.setattr(api, "_dry_walk", lambda a, b: [a, (a[0] + 0.006, a[1]), b] if b[1] > LON0 + 0.0005 or a[1] > LON0 + 0.0005
                        else [a, b])
    kept, gone = api._reachable([dict(p) for p in far_side + reachable], {"start": list(stop)}, T0, T0 + 200)
    assert [p["timestamp"] for p in gone] == [p["timestamp"] for p in far_side]
    assert all(p["_drop"] == "across" for p in gone)
    only_far = api._reachable([dict(p) for p in far_side], {"start": list(stop)}, T0, T0 + 60)
    assert only_far[1] == [], "nothing set aside when no later fix can be reached"
    # a front door round the block (no water between): kept
    monkeypatch.setattr(dry, "crossings", lambda line: [])
    kept2, gone2 = api._reachable([dict(p) for p in far_side + reachable], {"start": list(stop)}, T0, T0 + 200)
    assert gone2 == []


def test_a_stop_inside_a_building_is_joined_out_of_its_door(monkeypatch):
    """The stop's dot is inside the building. Its own roof must not block the join: before 2.13.3 it did, and the
    router's way out went round the block (too long), so lines stopped 40-170 m short of their stop."""
    from mapmatch.engine import api, ground
    from mapmatch.engine.geo import haversine
    monkeypatch.setattr(ground, "available", lambda: True)
    monkeypatch.setattr(ground, "indoors", lambda lat, lon: haversine(lat, lon, LAT0, LON0) < 10.0)   # a 10 m building
    monkeypatch.setattr(ground, "wet", lambda lat, lon: False)
    monkeypatch.setattr(api.dry, "crossings", lambda line: [])
    # anything starting inside the building is 'blocked' by it; from its door the way is clear
    monkeypatch.setattr(ground, "blocked", lambda la0, lo0, la1, lo1: "buildings" if ground.indoors(la0, lo0) else "")
    # the router only knows the street behind: round the block
    monkeypatch.setattr(api, "_dry_way", lambda a, b, profile="pedestrian": [a, (a[0] + 0.002, a[1]), (b[0] + 0.002, b[1]), b])
    segs = _line_from(50)
    first = segs[0]["pieces"][0]["coords"][0]
    api._to_stops(segs, {"start": [LAT0, LON0]})
    link = segs[0]["pieces"][0]
    assert link.get("link") == "stop", "joined"
    assert link["coords"][0][:2] == [LAT0, LON0] and link["coords"][-1][:2] == first[:2]
    assert link["km"] < 0.06, "straight out of the door, not round the block"


def test_a_short_trip_keeps_its_few_fixes_even_across_water(monkeypatch):
    """A 3-fix trip: setting one aside left nothing worth drawing. Only set fixes aside when 10 are left."""
    from mapmatch.engine import api, dry, ground
    fx = [{"lat": offset(LAT0, LON0, 50, 10 * k)[0], "lon": offset(LAT0, LON0, 50, 10 * k)[1], "timestamp": T0 + 30 + 10 * k}
          for k in range(1)] + [{"lat": offset(LAT0, LON0, 0, 60 + 10 * k)[0], "lon": offset(LAT0, LON0, 0, 60 + 10 * k)[1],
                                 "timestamp": T0 + 90 + 10 * k} for k in range(2)]
    monkeypatch.setattr(ground, "available", lambda: True)
    monkeypatch.setattr(dry, "crossings", lambda line: [(10.0, 40.0)] if len(line) == 2 and line[1][1] > LON0 + 0.0005 else [])
    monkeypatch.setattr(api, "_dry_walk", lambda a, b: [a, (a[0] + 0.006, a[1]), b] if b[1] > LON0 + 0.0005 else [a, b])
    kept, gone = api._reachable([dict(p) for p in fx], {"start": [LAT0, LON0]}, T0, T0 + 120)
    assert gone == [] and len(kept) == 3


def test_open_ground_is_crossed_not_gone_round(monkeypatch):
    """Quay yards and plazas are open ground the router has no way across, so every route it gave went round and
    the gap was left a flagged straight line. Now: the straight hop when nothing is in its way, else the route
    with one straight step across open ground cutting out its loop. Never through a building or over water."""
    from mapmatch.engine import dry, fill, ground
    monkeypatch.setattr(ground, "available", lambda: True)
    monkeypatch.setattr(dry, "crossings", lambda line: [])
    a, b = (LAT0, LON0), offset(LAT0, LON0, 0, 100)                       # 100 m north (offset: east, north)
    # the route: up a lane 40 m, west 150 m, north 60 m, back east 150 m along the quay to b (a 400 m loop)
    w = offset(LAT0, LON0, 0, 40)
    loop = [a, w, offset(LAT0, LON0, -150, 40), offset(LAT0, LON0, -150, 100), b]
    monkeypatch.setattr(ground, "blocked", lambda la0, lo0, la1, lo1: "")             # all open: up the lane it can
    assert fill._open_step(a, b, [loop], fill._length([a, b])) == [a, w, b]           # follow, then across
    away = [a, offset(LAT0, LON0, -150, 0), offset(LAT0, LON0, -150, 100), b]         # a route that turns away at once:
    assert fill._open_step(a, b, [away], fill._length([a, b])) == [a, b]              # the straight hop
    # a building between a and b, but the 60 m from the lane's top to the quay is open: up the lane, then across
    blocked_ab = lambda la0, lo0, la1, lo1: "buildings" if abs(la0 - a[0]) < 1e-9 and abs(la1 - b[0]) < 1e-9 else ""  # noqa: E731
    monkeypatch.setattr(ground, "blocked", blocked_ab)
    step = fill._open_step(a, b, [loop], fill._length([a, b]))
    assert step is not None and step[:2] == [a, w] and step[-1] == b and fill._length(step) < 110
    # everything blocked: nothing (the caller keeps its straight piece, flagged)
    monkeypatch.setattr(ground, "blocked", lambda *x: "buildings")
    assert fill._open_step(a, b, [loop], fill._length([a, b])) is None
    # water in the way of every shortcut: nothing either
    monkeypatch.setattr(ground, "blocked", lambda *x: "")
    monkeypatch.setattr(dry, "crossings", lambda line: [(0.0, 10.0)] if len(line) <= 3 else [])
    assert fill._open_step(a, b, [loop], fill._length([a, b])) is None


def test_open_ground_is_only_for_short_hops(monkeypatch):
    """A long gap (an 18 km ride) has better ways than the router's loop with a shortcut in it."""
    from mapmatch.engine import dry, fill, ground
    monkeypatch.setattr(ground, "available", lambda: True)
    monkeypatch.setattr(dry, "crossings", lambda line: [])
    monkeypatch.setattr(ground, "blocked", lambda *x: "")
    a, b = (LAT0, LON0), offset(LAT0, LON0, 0, 2000)
    loop = [a, offset(LAT0, LON0, -500, 0), offset(LAT0, LON0, -500, 2000), b]
    assert fill._open_step(a, b, [loop], fill._length([a, b])) is None


def _route_profiles(monkeypatch, fake):
    """Record the costing of every /route the engine asks for; the fake itself is profile-blind."""
    profiles = []

    def post(path, body, timeout=120.0):
        if path == "/route":
            profiles.append(body.get("costing"))
        return fake(path, body, timeout)

    monkeypatch.setattr(valhalla, "post", post)
    return profiles


def test_a_long_drive_stop_link_follows_the_road_not_a_footpath(fake_valhalla, monkeypatch):
    """A car first seen 200 m from the stop is joined by a road route. The walking way there may be a footpath
    between two roads that a car cannot use (seen from Beckingham Road to Southway, Guildford, 2026-12-07)."""
    profiles = _route_profiles(monkeypatch, fake_valhalla)
    pts = track(DRIVE, start=offset(LAT0, LON0, 200, 0))
    out = match_trip(pts, None, {"stops": {"start": (LAT0, LON0)}})
    joins = [p for s in out["segments"] for p in s["pieces"] if p["kind"] == "join"]
    assert joins, "the line is still joined to the stop"
    assert profiles[-1] == "auto", "a drive stop link beyond the first steps is routed on the road: %s" % profiles


def test_a_short_drive_stop_link_is_not_on_foot_either(fake_valhalla, monkeypatch):
    """Engine 2.13.0's rule holds for the first steps too: a car is never given a pedestrian route."""
    profiles = _route_profiles(monkeypatch, fake_valhalla)
    pts = track(DRIVE, start=offset(LAT0, LON0, 40, 0))
    match_trip(pts, None, {"stops": {"start": (LAT0, LON0)}})
    assert profiles[-1] == "auto", profiles


def test_a_walk_stop_link_is_on_foot(fake_valhalla, monkeypatch):
    """A walk still leaves the stop on the paths, so a short link is routed as one."""
    profiles = _route_profiles(monkeypatch, fake_valhalla)
    pts = track(WALK, start=offset(LAT0, LON0, 40, 0))
    match_trip(pts, None, {"stops": {"start": (LAT0, LON0)}})
    assert profiles[-1] == "pedestrian", profiles


def test_a_drive_gap_is_routed_as_a_car_only(fake_valhalla, monkeypatch):
    """A slow drive gap must not borrow the cycle or walking way: it asks for auto or is left unconnected (2.13.6)."""
    profiles = []

    def post(path, body, timeout=120.0):
        if path == "/route":
            profiles.append(body.get("costing"))
        return fake_valhalla(path, body, timeout)

    monkeypatch.setattr(valhalla, "post", post)
    from mapmatch.engine import fill
    a = {"lat": LAT0, "lon": LON0, "timestamp": T0}
    b = {"lat": LAT0, "lon": LON0 + 0.001, "timestamp": T0 + 50}   # 70 m in 50 s: walking pace
    got = fill._any_route(a, b, "drive", 70.0, set())
    assert got and got[0] == "drive"
    assert set(profiles) == {"auto"}, profiles


def test_a_drive_gap_with_no_car_way_is_not_drawn(fake_valhalla):
    """A drive gap the car profile cannot route is left a gap, not a straight line through houses (2.13.7)."""
    from mapmatch.engine.assemble import _filled
    fake_valhalla.fail_route = True
    a = {"lat": LAT0, "lon": LON0, "timestamp": T0}
    b = {"lat": LAT0 + 0.001, "lon": LON0, "timestamp": T0 + 120}
    pc = _filled(a, [], b, "drive", "fill", 0)
    assert pc["kind"] == "straight" and pc.get("unlinked") is True


def test_a_drive_straight_through_buildings_is_not_drawn(monkeypatch):
    """With a basemap, a two-point drive straight through a building is unlinked, not drawn (engine 2.13.8)."""
    from mapmatch.engine import assemble, ground
    monkeypatch.setattr(ground, "available", lambda: True)
    monkeypatch.setattr(ground, "blocked", lambda *a: "buildings")
    coords = [[LAT0, LON0, T0], [LAT0 + 0.0008, LON0, T0 + 60]]
    seg = {"mode": "drive", "pieces": [{"kind": "straight", "coords": coords, "km": 0.09, "n_in": 0}]}
    assemble.unlink([seg])
    assert seg["pieces"][0].get("unlinked") is True


# ---------------------------------------------------------------- 2.13.9: motorway hops, stop links, car ways
def _fx(rows):
    return [{"timestamp": T0 + t, "lat": la, "lon": lo, "accuracy": 20.0} for t, la, lo in rows]


def test_motorway_hop_into_a_stop_is_a_car_not_a_ride():
    """A few fixes in slow traffic, then 90 km in 71 min with the
    phone silent, ending at a stop. Was cycle."""
    town = [(0, 10.882, 10.383), (1133, 10.881, 10.381), (1183, 10.878, 10.375), (1708, 10.843, 10.309),
            (5482, 10.8, 10.178), (5514, 10.8001, 10.1781)]
    stop = [(9776 + k * 180, 10.001, 10.017) for k in range(7)]
    labels, _, _ = label(_fx(town + stop))
    assert set(labels[:6]) == {"drive"} and set(labels[6:]) == {"stay"}


def test_long_ride_with_a_silent_hour_stays_a_ride():
    """25 km in an hour with the phone silent is a bike; so is a ride followed by a short fast hop."""
    ride = [(k * 20, 51.40 + k * 0.0009, -2.60) for k in range(60)]
    quiet = [(1180 + 3600, 51.40 + 59 * 0.0009 + 0.21, -2.60)]
    more = [(4780 + k * 20, quiet[0][1] + k * 0.0009, -2.60) for k in range(1, 40)]
    labels, _, _ = label(_fx(ride + quiet + more))
    assert "drive" not in labels


def test_road_hop_leaves_a_mode_set_by_hand():
    pts = _fx([(0, 10.8, 10.178), (32, 10.8001, 10.178), (4294, 10.001, 10.017)])
    labels, _, _ = label(pts, [{"t0": T0, "t1": T0 + 9999, "mode": "cycle"}])
    assert set(labels) == {"cycle"}


def test_a_ride_stop_link_is_wheeled_out_on_foot_not_round_the_block(fake_valhalla, monkeypatch):
    """A bike route at 3x + 100 m for a ride's stop link took ride joins round the block again (a 16 m step
    drawn as 143 m). A ride keeps the walking join at 2x + 50 m."""
    from mapmatch.engine import api
    assert api._link_profile("cycle") == ("pedestrian", api.STOP_LINK_RATIO, api.STOP_LINK_SLACK_M)
    assert api._link_profile("drive") == ("auto", api.STOP_LINK_RATIO, api.STOP_LINK_SLACK_M), "no loop round the block for a car either"
    profiles = _route_profiles(monkeypatch, fake_valhalla)
    pts = track([(150, 0)] * 12, start=offset(LAT0, LON0, 40, 0))       # 150 m / 30 s = 18 km/h
    out = match_trip(pts, None, {"stops": {"start": (LAT0, LON0)}})
    assert {s["mode"] for s in out["segments"]} == {"cycle"}
    assert profiles[-1] == "pedestrian", profiles


def _no_car_route(fake_valhalla, monkeypatch):
    def post(path, body, timeout=120.0):
        if path == "/route" and body.get("costing") == "auto":
            raise valhalla.ValhallaError("HTTP 400: no route")
        return fake_valhalla(path, body, timeout)
    monkeypatch.setattr(valhalla, "post", post)


def test_a_short_car_gap_on_car_ways_takes_the_walking_route(fake_valhalla, monkeypatch):
    """A 0.4 km drive gap with no car route; the walking route ran on a service road all the way.
    2.13.7 left it a gap; a way a car may use is drawn."""
    _no_car_route(fake_valhalla, monkeypatch)
    monkeypatch.setattr(valhalla, "car_ways", lambda shape: True)
    a = {"lat": LAT0, "lon": LON0, "timestamp": T0}
    lat, lon = offset(LAT0, LON0, 150, 0)
    mid = {"lat": offset(LAT0, LON0, 75, 5)[0], "lon": offset(LAT0, LON0, 75, 5)[1], "timestamp": T0 + 15}
    b = {"lat": lat, "lon": lon, "timestamp": T0 + 30}
    out = fill(a, [mid], b, "drive")
    assert out["kind"] == "filled", out.get("why")


def test_a_long_drive_gap_takes_a_bike_route_only_on_roads(fake_valhalla, monkeypatch):
    """3.1 km in 286 s, the car route judged too long, the bike route 4.1 km all on unclassified and
    residential roads. It fills the gap (via cycle) when every way is one a car may use, and never when one is not."""
    from mapmatch.engine import fill as F
    _no_car_route(fake_valhalla, monkeypatch)
    a = {"lat": LAT0, "lon": LON0, "timestamp": T0}
    lat, lon = offset(LAT0, LON0, 0, 3100)
    b = {"lat": lat, "lon": lon, "timestamp": T0 + 286}
    monkeypatch.setattr(valhalla, "car_ways", lambda shape: True)
    got = F._any_route(a, b, "drive", 3100.0, set())
    assert got and got[0] == "cycle"
    monkeypatch.setattr(valhalla, "car_ways", lambda shape: False)
    assert F._any_route(a, b, "drive", 3100.0, set()) is None


def test_car_ways_reads_the_way_types(monkeypatch):
    """Only roads, service roads, car parks and the like count; 15 m off them is the snap at the ends."""
    def answer(edges):
        monkeypatch.setattr(valhalla, "post", lambda path, body, timeout=120.0: {"edges": edges})
    shape = [(LAT0, LON0), (LAT0 + 0.001, LON0)]
    answer([{"use": "road", "length": 0.5}, {"use": "service_road", "length": 0.1}, {"use": "parking_aisle", "length": 0.05}])
    assert valhalla.car_ways(shape)
    answer([{"use": "road", "length": 0.5}, {"use": "footway", "length": 0.01}])
    assert valhalla.car_ways(shape), "10 m of footway at an end is the snap"
    answer([{"use": "road", "length": 0.5}, {"use": "footway", "length": 0.03}])
    assert not valhalla.car_ways(shape)
    answer([{"use": "road", "length": 0.3}, {"use": "cycleway", "length": 0.2}])
    assert not valhalla.car_ways(shape)
    answer([])
    assert not valhalla.car_ways(shape), "no answer is no"

    def down(path, body, timeout=120.0):
        raise valhalla.ValhallaError("HTTP 500")
    monkeypatch.setattr(valhalla, "post", down)
    assert not valhalla.car_ways(shape)
