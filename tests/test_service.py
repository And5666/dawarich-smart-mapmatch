"""The HTTP service: the Atlas wire format, the adapter, and the error paths.

The unit tests use the fake Valhalla from `conftest` and never touch the
network. The last test in the file talks to a real Valhalla and skips itself
when one is not running.
"""
from __future__ import annotations

import json
import math
import os
import threading
import urllib.error
import urllib.request

import pytest

from mapmatch.engine import valhalla
from mapmatch.engine.api import ENGINE_VERSION
from mapmatch.service import adapter, app

LIVE_VALHALLA = os.environ.get("MAPMATCH_TEST_VALHALLA", "http://192.168.0.76:8002")
GUILDFORD = (51.236, -0.570)
T0 = 1_780_000_000


# --------------------------------------------------------------------- helpers

def straight_trace(lat: float, lon: float, n: int, step_m: float, dt: int = 25,
                   t0: int = T0, accuracy: float | None = 8.0) -> list[dict]:
    """A line of fixes running due east, evenly spaced in metres."""
    out = []
    for k in range(n):
        out.append({
            "lat": round(lat, 7),
            "lon": round(lon + (step_m * k) / (111_320.0 * math.cos(math.radians(lat))), 7),
            "time": t0 + k * dt,
            "accuracy": accuracy,
        })
    return out


def parts_of(geometry: dict) -> list[list[list[float]]]:
    """The vertex lists of a GeoJSON line, whichever of the two shapes it is."""
    if geometry["type"] == "LineString":
        return [geometry["coordinates"]]
    return geometry["coordinates"]


def call(base: str, path: str = "/api/v1/map-match", body: dict | None = None,
         method: str = "POST", raw: bytes | None = None):
    """One request; returns (status, headers, parsed body or {})."""
    data = raw if raw is not None else (json.dumps(body).encode() if body is not None else None)
    request = urllib.request.Request(
        base + path, data=data, method=method,
        headers={"Content-Type": "application/json", "Accept": "application/json"},
    )
    try:
        with urllib.request.urlopen(request, timeout=60) as response:
            return response.status, dict(response.headers), json.loads(response.read())
    except urllib.error.HTTPError as exc:
        payload = exc.read()
        return exc.code, dict(exc.headers), (json.loads(payload) if payload else {})


@pytest.fixture
def versioned(monkeypatch):
    """Answer the version probe locally: no test here should reach a map server."""
    monkeypatch.setattr(valhalla, "status", lambda timeout=5.0, url=None: {"version": "test-9.9.9"})
    # The version is cached for five minutes in production, which would carry
    # one test's answer into the next.
    adapter._SETTINGS.valhalla_version = None
    adapter._SETTINGS.valhalla_checked_at = 0.0


@pytest.fixture
def make_server():
    """Build servers on free ports and take them down afterwards."""
    built: list = []

    def _make(**kwargs):
        kwargs.setdefault("max_points", 10_000)
        kwargs.setdefault("concurrency", 4)
        server = app.build_server("127.0.0.1", 0, configure_engine=False, **kwargs)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        built.append((server, thread))
        return f"http://127.0.0.1:{server.server_address[1]}"

    try:
        yield _make
    finally:
        for server, thread in built:
            server.shutdown()
            server.server_close()
            thread.join(timeout=5)


@pytest.fixture
def server(make_server):
    return make_server()


@pytest.fixture
def fake_server(make_server, fake_valhalla, versioned):
    """A server whose map server is the fake: matching, no network."""
    return make_server()


# --------------------------------------------------------------- health, version

def test_health_reports_routing_up(versioned, monkeypatch, server):
    monkeypatch.setattr(valhalla, "status", lambda timeout=5.0, url=None: {"version": "3.9.3"})

    status, _headers, body = call(server, "/api/v1/health", method="GET")

    assert status == 200
    assert body["data"]["status"] == "ok"
    assert body["data"]["capabilities"]["routing"] == "up"


def test_health_stays_200_when_the_map_server_is_down(versioned, monkeypatch, server):
    monkeypatch.setattr(valhalla, "status", lambda timeout=5.0, url=None: {"error": "refused"})

    status, _headers, body = call(server, "/api/v1/health", method="GET")

    assert status == 200
    assert body["data"]["status"] == "degraded"
    assert body["data"]["capabilities"]["routing"] == "down"


def test_version_advertises_the_engine_and_its_capabilities(versioned, server):
    status, _headers, body = call(server, "/api/v1/version", method="GET")

    assert status == 200
    assert body["data"]["version"] == ENGINE_VERSION
    assert body["data"]["atlas_compatible"] is True
    assert set(body["data"]["capabilities"]) == {"engine_options", "rail", "trip_level"}


def test_envelopes_carry_the_fields_the_ruby_client_reads(versioned, monkeypatch, fake_server):
    """`MapMatching::Atlas::Client` rejects a response that is not shaped like this."""
    monkeypatch.setattr(valhalla, "status", lambda timeout=5.0, url=None: {"version": "3.9.3"})

    _status, _headers, health = call(fake_server, "/api/v1/health", method="GET")
    assert isinstance(health["data"]["status"], str)
    assert isinstance(health["data"]["capabilities"]["routing"], str)

    _status, _headers, version = call(fake_server, "/api/v1/version", method="GET")
    assert isinstance(version["data"]["version"], str)

    _status, _headers, matched = call(
        fake_server, body={"shape": straight_trace(*GUILDFORD, 8, 40), "mode": "auto"})
    geometry = matched["data"]["geometry"]
    assert isinstance(matched["data"]["stats"], dict)
    assert isinstance(matched["meta"], dict)
    assert geometry["type"] in ("LineString", "MultiLineString")
    assert isinstance(geometry["coordinates"], list) and geometry["coordinates"]


# ---------------------------------------------------------------- the adapter

def test_matches_a_straight_trace(fake_server):
    status, _headers, body = call(fake_server, body={
        "shape": straight_trace(*GUILDFORD, 14, 40),
        "mode": "auto",
        "shape_match": "map_snap",
        "format": "geojson",
        "include_directions": False,
    })

    assert status == 200
    data = body["data"]
    assert data["geometry"]["type"] in ("LineString", "MultiLineString")

    # GeoJSON is longitude first. Guildford is 51.2 N, 0.57 W, so a swapped
    # coordinate would land at 51.2 degrees of longitude, not -0.57.
    first = parts_of(data["geometry"])[0][0]
    assert first[0] == pytest.approx(-0.570, abs=0.05)
    assert first[1] == pytest.approx(51.236, abs=0.05)

    stats = data["stats"]
    assert stats["matched"] > 0
    assert stats["interpolated"] >= 0
    assert stats["unmatched"] >= 0
    assert stats["mean_distance_from_trace_point"] >= 0
    assert stats["p95_distance_from_trace_point"] >= stats["mean_distance_from_trace_point"]
    assert stats["max_distance_from_trace_point"] >= stats["p95_distance_from_trace_point"]
    assert 0.0 <= stats["confidence_score"] <= 1.0
    assert data["summary"]["length"] > 0

    assert body["meta"]["timestamp"].endswith("Z")
    assert body["meta"]["upstream"]["valhalla"] == "test-9.9.9"
    assert data["engine"]["version"] == ENGINE_VERSION


def test_leaves_a_gap_as_two_lines_rather_than_a_straight_hop(fake_valhalla, versioned, make_server):
    """Two clusters 5 km apart in 20 seconds cannot be joined, so they are not."""
    server = make_server()
    head = straight_trace(51.236, -0.570, 6, 40, t0=T0)
    tail = straight_trace(51.281, -0.570, 6, 40, t0=T0 + 140)

    status, _headers, body = call(server, body={"shape": head + tail, "mode": "auto"})

    assert status == 200
    geometry = body["data"]["geometry"]
    assert geometry["type"] == "MultiLineString"
    assert len(geometry["coordinates"]) == 2

    # The two parts stay where they were recorded, five kilometres apart:
    # nothing was drawn across the hole to join them.
    south = [point[1] for point in geometry["coordinates"][0]]
    north = [point[1] for point in geometry["coordinates"][1]]
    assert max(south) < 51.26 < min(north)


def test_points_without_a_clock_still_match(fake_server):
    """`time` is optional in the Atlas shape; the engine still needs a clock."""
    shape = straight_trace(*GUILDFORD, 10, 40)
    for point in shape:
        point.pop("time")

    status, _headers, body = call(fake_server, body={"shape": shape, "mode": "bicycle"})

    assert status == 200
    assert body["data"]["stats"]["matched"] > 0


def test_engine_options_are_read_and_validated(fake_server):
    shape = straight_trace(*GUILDFORD, 10, 40)
    accepted = {
        "shape": shape,
        "mode": "auto",
        "engine": {
            "strength": "strict",
            "snap_recorded": True,
            "match_modes": ["drive"],
            "keep_gaps": [[T0, T0 + 100]],
            "force_route": False,
            "something_new": "ignored",
        },
    }
    status, _headers, _body = call(fake_server, body=accepted)
    assert status == 200

    rejected = dict(accepted, engine={"strength": "smashed"})
    status, _headers, body = call(fake_server, body=rejected)
    assert status == 400
    assert body["error"]["code"] == "invalid_request"


def test_polyline6_is_available_for_other_clients(fake_server):
    status, _headers, body = call(fake_server, body={
        "shape": straight_trace(*GUILDFORD, 10, 40), "mode": "auto", "format": "polyline6"})

    assert status == 200
    assert "geometry" not in body["data"]
    assert body["data"]["shape_format"] == "valhalla_encoded_polyline6"
    assert body["data"]["segments"][0]["shape"]


# ------------------------------------------------------------------- bad input

@pytest.mark.parametrize("body, code", [
    ({}, "invalid_request"),
    ({"shape": []}, "invalid_request"),
    ({"shape": [{"lat": 51.2, "lon": -0.5}]}, "invalid_request"),
    ({"shape": [{"lat": "north", "lon": -0.5}, {"lat": 51.2, "lon": -0.5}]}, "invalid_request"),
    ({"shape": [{"lat": 91.0, "lon": 0.0}, {"lat": 51.2, "lon": -0.5}]}, "invalid_request"),
    ({"shape": [{"lat": 51.2, "lon": -0.5}, {"lat": 51.3, "lon": -0.6}], "mode": "hovercraft"},
     "unknown_mode"),
    ({"shape": [{"lat": 51.2, "lon": -0.5}, {"lat": 51.3, "lon": -0.6}], "format": "kml"},
     "invalid_request"),
])
def test_bad_requests_are_400(fake_server, body, code):
    status, _headers, payload = call(fake_server, body=body)

    assert status == 400
    assert payload["error"]["code"] == code


def test_a_body_that_is_not_json_is_400(server):
    status, _headers, body = call(server, raw=b"{not json")

    assert status == 400
    assert body["error"]["code"] == "invalid_request"


def test_an_oversized_shape_is_422_not_a_crash(fake_valhalla, versioned, make_server):
    server = make_server(max_points=5)

    status, _headers, body = call(server, body={
        "shape": straight_trace(*GUILDFORD, 6, 40), "mode": "auto"})

    assert status == 422
    assert body["error"]["code"] == "too_many_points"


def test_unknown_endpoints_are_404(server):
    status, _headers, body = call(server, "/api/v1/nope", method="GET")

    assert status == 404
    assert body["error"]["code"] == "not_found"


# --------------------------------------------------------------- map server down

def _broken(cause: BaseException):
    def post(path: str, body: dict, timeout: float = 120.0):
        raise valhalla.ValhallaError("the map server did not answer") from cause

    return post


def test_a_map_server_timeout_is_503(fake_server, monkeypatch):
    monkeypatch.setattr(valhalla, "post", _broken(TimeoutError("timed out")))

    status, _headers, body = call(fake_server, body={
        "shape": straight_trace(*GUILDFORD, 8, 40), "mode": "auto"})

    assert status == 503
    assert body["error"]["code"] == "upstream_unavailable"


def test_garbage_from_the_map_server_is_502(fake_server, monkeypatch):
    monkeypatch.setattr(valhalla, "post",
                        _broken(json.JSONDecodeError("Expecting value", "", 0)))

    status, _headers, body = call(fake_server, body={
        "shape": straight_trace(*GUILDFORD, 8, 40), "mode": "auto"})

    assert status == 502
    assert body["error"]["code"] == "upstream_error"


def test_a_map_server_5xx_is_502(fake_server, monkeypatch):
    monkeypatch.setattr(valhalla, "post",
                        _broken(urllib.error.HTTPError("http://v", 500, "boom", {}, None)))

    status, _headers, body = call(fake_server, body={
        "shape": straight_trace(*GUILDFORD, 8, 40), "mode": "auto"})

    assert status == 502
    assert body["error"]["code"] == "upstream_error"


def test_a_map_server_4xx_is_an_unmatchable_trace(fake_server, monkeypatch):
    monkeypatch.setattr(valhalla, "post",
                        _broken(urllib.error.HTTPError("http://v", 400, "no path", {}, None)))

    status, _headers, body = call(fake_server, body={
        "shape": straight_trace(*GUILDFORD, 8, 40), "mode": "auto"})

    assert status == 422
    assert body["error"]["code"] == "unmatchable_trace"


def test_a_4xx_without_a_cause_chain_is_still_unmatchable(fake_server, monkeypatch):
    """The engine re-raises a 4xx after caching it, with no cause attached."""

    def post(path: str, body: dict, timeout: float = 120.0):
        raise valhalla.ValhallaError(
            'HTTP 400: {"error_code":444,"error":"map_snap algorithm failed to snap"}')

    monkeypatch.setattr(valhalla, "post", post)

    status, _headers, body = call(fake_server, body={
        "shape": straight_trace(*GUILDFORD, 8, 40), "mode": "auto"})

    assert status == 422
    assert body["error"]["code"] == "unmatchable_trace"


def test_errors_never_echo_the_trace(fake_server, monkeypatch):
    monkeypatch.setattr(valhalla, "post",
                        _broken(urllib.error.HTTPError("http://v", 422, "no match", {}, None)))
    shape = straight_trace(*GUILDFORD, 8, 40)

    _status, _headers, body = call(fake_server, body={"shape": shape, "mode": "auto"})

    text = json.dumps(body)
    assert "51.236" not in text
    assert "-0.57" not in text
    assert str(shape[0]["time"]) not in text


# ------------------------------------------------------------------- capacity

def test_saturated_workers_answer_429_with_retry_after(fake_valhalla, versioned, make_server):
    """One worker, one request held inside the match, and a second trying to run."""
    server = make_server(concurrency=1)
    fake = valhalla.post
    inside = threading.Event()
    release = threading.Event()

    def slow(path: str, body: dict, timeout: float = 120.0):
        inside.set()
        assert release.wait(timeout=10)
        return fake(path, body, timeout)

    valhalla.post = slow
    results: list[int] = []
    try:
        shape = straight_trace(*GUILDFORD, 32, 40)
        first = threading.Thread(
            target=lambda: results.append(call(server, body={"shape": shape, "mode": "auto"})[0]))
        first.start()
        assert inside.wait(timeout=10), "the first request never reached the engine"

        status, headers, body = call(server, body={"shape": shape, "mode": "auto"})

        assert status == 429
        assert body["error"]["code"] == "MAP_MATCH_BUSY"
        assert headers.get("Retry-After") == "1"

        release.set()
        first.join(timeout=15)
        assert results == [200], "the worker did not come free again"
    finally:
        release.set()
        valhalla.post = fake


# -------------------------------------------------------------------- timeouts

def test_the_engine_is_not_allowed_to_wait_a_minute(monkeypatch):
    """The client holds the connection for 70 s, so the engine gives up sooner."""
    original = valhalla.post
    captured: dict[str, float] = {}

    def recording_post(path: str, body: dict, timeout: float = 120.0):
        captured["timeout"] = timeout
        return {}

    monkeypatch.setattr(adapter, "_cap_installed", False)
    monkeypatch.setattr(valhalla, "post", recording_post)
    try:
        adapter.configure(timeout=12.5)
        valhalla.post("/trace_attributes", {}, 120.0)
    finally:
        adapter._cap_installed = False
        valhalla.post = original

    assert captured["timeout"] == 12.5


# ------------------------------------------------------- a real map server, last

def test_a_real_drive_trace_against_a_running_valhalla(make_server):
    """A ~600 m drive in Guildford, matched by a real Valhalla."""
    try:
        with urllib.request.urlopen(f"{LIVE_VALHALLA}/status", timeout=3) as response:
            if response.status != 200:
                pytest.skip(f"no Valhalla at {LIVE_VALHALLA}")
    except Exception:
        pytest.skip(f"no Valhalla at {LIVE_VALHALLA}")

    adapter.configure(valhalla_url=LIVE_VALHALLA)
    server = make_server()
    shape = straight_trace(*GUILDFORD, 16, 40)
    try:
        status, _headers, body = call(server, body={"shape": shape, "mode": "auto"})
    finally:
        valhalla.configure(None)

    assert status == 200
    data = body["data"]
    assert data["geometry"]["type"] in ("LineString", "MultiLineString")
    assert data["stats"]["matched"] > 0
    assert body["meta"]["upstream"].get("valhalla")

    # Every vertex is near the trace: a match that wandered off the town would
    # not be a match. The allowance is 200 m on top of the trace's own extent.
    lats = [p["lat"] for p in shape]
    lons = [p["lon"] for p in shape]
    slack = 200.0 / 111_320.0
    for part in parts_of(data["geometry"]):
        for lon, lat in part:
            assert min(lats) - slack <= lat <= max(lats) + slack
            assert min(lons) - slack <= lon <= max(lons) + slack
