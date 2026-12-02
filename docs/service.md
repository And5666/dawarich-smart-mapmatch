# mapmatch service

The HTTP front end for the engine, so a Dawarich fork can use it where it would
otherwise use Atlas. Three endpoints, standard library only.

The Rails side is the client from `Freika/dawarich` PR #3680,
`app/services/map_matching/atlas/client.rb`, unchanged: point `ATLAS_URL` at
this service instead of Atlas.

```
POST /api/v1/map-match      match a recorded trace
GET  /api/v1/health         liveness, and whether the map server answers
GET  /api/v1/version        engine version and capabilities
```

Nothing here is for humans: there is no UI, no database, no user, no job queue.
The service is stateless apart from a cached map-server version.

## Running it

```sh
python -m mapmatch.service.app
# or
docker build -f Dockerfile.engine -t mapmatch-engine .
docker run --rm -p 8480:8480 -e VALHALLA_URL=http://valhalla:8002 mapmatch-engine
```

It needs a Valhalla with tiles for the area being matched. Nothing else.

### Environment

| Variable | Default | Meaning |
| --- | --- | --- |
| `MAPMATCH_HOST` | `0.0.0.0` | Address to listen on |
| `MAPMATCH_PORT` | `8480` | Port to listen on |
| `VALHALLA_URL` | `http://127.0.0.1:8002` | The map server |
| `MAP_MATCH_MAX_POINTS` | `10000` | Longest trace accepted, in points |
| `MAP_MATCH_CONCURRENCY` | `4` | Matches run at once; more waits with 429 |
| `MAPMATCH_GROUND_PMTILES` | unset | Optional Protomaps PMTiles basemap; lets the engine keep fixes off water, out of buildings and off bridges it cannot be on |
| `MAPMATCH_LOG_LEVEL` | `INFO` | Log level |
| `RAIL_DATA_DIR` | `/app/data` | Railway alignments for train matching |

Nothing logs, returns or reports coordinates, timestamps or trace bodies. Log
lines carry the endpoint, status, duration, point count, mode, engine version
and error code.

## `POST /api/v1/map-match`

The body is Atlas's request. Unknown keys are ignored, so a client can send its
whole settings object.

```json
{
  "shape": [{"lat": 51.236, "lon": -0.570, "time": 1780000000, "accuracy": 8}],
  "mode": "auto",
  "shape_match": "map_snap",
  "format": "geojson",
  "include_directions": false,
  "search_radius": 100,
  "gps_accuracy": 25,
  "breakage_distance": 2000,
  "engine": {
    "strength": "fill",
    "snap_recorded": false,
    "match_modes": ["walk", "cycle", "drive", "train"],
    "keep_gaps": [[1780000000, 1780000300]],
    "force_route": false
  }
}
```

`shape` needs at least two points. `time` and `accuracy` are optional per point.

`mode` is Atlas's, plus the engine's own names and `rail`:

| sent | matched as |
| --- | --- |
| `auto`, `drive` | `drive` |
| `bicycle`, `cycle` | `cycle` |
| `pedestrian`, `walk` | `walk` |
| `rail`, `train` | `train`, on the railway network |
| absent | `auto` |

`engine` is our extension. Atlas ignores it; we ignore any key we do not know.

| key | meaning |
| --- | --- |
| `strength` | `fill` (default) routes holes the clock allows; `strict` leaves more of them as recorded |
| `snap_recorded` | match detailed GPS (a watch, a bike computer) instead of keeping it point for point |
| `match_modes` | which modes get snapped at all; the others keep their GPS |
| `keep_gaps` | `[[from, to]]` epoch ranges whose holes must stay as recorded |
| `force_route` | route holes even where the plausibility gate would refuse |

**Accepted and ignored, for compatibility:**

- `shape_match` — the engine always matches with `map_snap`. `edge_walk` and
  `walk_or_snap` are accepted because an Atlas client may send them, but they
  do not change the result. `meta.shape_match` echoes what was sent.
- `search_radius`, `gps_accuracy`, `breakage_distance` — the engine picks these
  per mode from its own profiles (`mapmatch/engine/valhalla.py: PROFILES`).
- `include_directions` — directions are not produced. The engine returns a
  matched line, not a narrative route.

If you need those three tuning knobs to do something, that is a change to the
engine's profiles, not to this service.

### Response

```json
{
  "data": {
    "geometry": {"type": "MultiLineString", "coordinates": [[[-0.5695, 51.236], ...]]},
    "summary": {"length": 1629.9, "time": 375, "elapsed": 375},
    "segments": [
      {"summary": {"length": 1629.9, "time": 375},
       "geometry": {"type": "LineString", "coordinates": [[-0.5695, 51.236], ...]}}
    ],
    "stats": {
      "matched": 14,
      "interpolated": 20,
      "unmatched": 0,
      "segments": 1,
      "mean_distance_from_trace_point": 16.9,
      "p95_distance_from_trace_point": 46.3,
      "max_distance_from_trace_point": 46.3,
      "confidence_score": 1.0,
      "raw_score": 26.3
    },
    "engine": {
      "version": "2.13.0",
      "segments": [{"mode": "drive", "profile": "auto", "forced": true, "km": 1.63,
                    "fixes": 16, "start": 1780000000, "end": 1780000375,
                    "provenance": {"matched": 0.251, "filled": 0.749}}],
      "quality": {"km": 1.63, "matched_frac": 0.251, "filled_frac": 0.749,
                  "raw_frac": 0.0, "unsure_frac": 0.0, "p50": 16.9, "p95": 46.3,
                  "gap_m": 26.3, "unlinked_km": 0.0}
    }
  },
  "meta": {
    "timestamp": "2026-12-01T23:00:00Z",
    "mode": "auto",
    "shape_match": "map_snap",
    "format": "geojson",
    "include_directions": false,
    "points": 16,
    "max_points": 10000,
    "upstream": {"valhalla": "3.9.3-abbd278e7"}
  }
}
```

Geometry is GeoJSON, longitude first. A `LineString` when the whole trace is one
continuous line, a `MultiLineString` when it is not. **A break in the line is a
real break**: the engine marks a piece `unlinked` where nothing is known about
the way across (a hole no route explains, water, a block of buildings), and the
line stops there rather than drawing a straight line through it. No vertices are
invented to join one part to the next.

`summary.length` is metres, `summary.time` and `summary.elapsed` are the same
seconds. `segments` is one entry per drawn part, with its own geometry, which is
what a map wants when it needs to draw parts separately.

### The stats, and what they mean

| field | where it comes from |
| --- | --- |
| `matched` | fixes the engine carried onto the map |
| `interpolated` | vertices the engine inserted along the map |
| `unmatched` | fixes the engine dropped, plus fixes it left on the recorded GPS in a hole or a refused match |
| `segments` | number of drawn parts |
| `mean_distance_from_trace_point` | the engine's `quality.p50`: how far the recorded fixes lie from the line |
| `p95_distance_from_trace_point` | the engine's `quality.p95` |
| `max_distance_from_trace_point` | the worst of the same list, measured over the recorded fixes the line claims to follow |
| `confidence_score` | `1 - quality.unsure_frac`: the share of the route that is a guess (a plain line across a hole) |
| `raw_score` | `quality.gap_m`: average distance between the recorded line and the drawn one |

`matched`, `interpolated` and `unmatched` do **not** have to add up to the input
point count. A fix inside a hole the engine routed is neither matched nor
unmatched: the line follows the road between the fixes either side of it and the
fix itself contributes no vertex. That is the engine's judgement, not a
bookkeeping error. Atlas reports a type for every input point; these counts do
not claim to.

`max_distance_from_trace_point` is measured against the recorded positions, not
the snapped ones: a snapped position is on the line by construction, so it would
always read zero.

### `format=polyline6`

The Atlas alternative shape. `data` then has no `geometry` key:

```json
{"data": {"summary": {...}, "segments": [{"summary": {...}, "shape": "..."}],
          "shape_format": "valhalla_encoded_polyline6", "stats": {...}, "engine": {...}}}
```

Six decimal places, latitude first, as Valhalla encodes it. The Dawarich client
always asks for `geojson`; this is here so other callers can.

## `POST /api/v1/detect-modes`

How each stretch of a track was travelled, without matching it to the map.

The body is the same shape as `/api/v1/map-match` (`shape`, optional `engine`),
but `mode` is ignored: no overrides are passed to the engine, so its own
classifier decides. That is the same code the review portal used - a Viterbi
over the speeds with a switch cost, railway proximity, and the road classes each
stretch lands on when the map covers it.

```json
{"data": {"segments": [{"mode": "train", "start_time": 1764547200,
                        "end_time": 1764547800, "km": 20.6, "n_fixes": 70,
                        "geometry": {"type": "LineString", "coordinates": []}}],
          "quality": {}, "engine_version": "2.13.0"}}
```

`mode` is one of `walk`, `cycle`, `drive`, `train`, `stay`.

**Where the map has no tiles** - another country - the endpoint still answers.
Labelling needs the speeds and the railway networks, not the map, so it falls
back to that and adds `"labelled_without_map": true`. A traveller abroad gets
"that was a train" even though nothing can be snapped.

## Trains outside Great Britain

The engine ships British timetable shapes (`data/rail_shapes.json.gz`). Anywhere
else a train is matched on a network built from an OpenStreetMap extract:

```sh
# in an image that has pyosmium, e.g. the portal image
python -m mapmatch.tools.railways france-latest.osm.pbf --out /out --name france
# -> /out/railways-france.json.gz
```

Put the file in a directory and point `MAPMATCH_RAIL_DIRS` at it (comma
separated for several); networks are also read from `RAIL_DATA_DIR`. Nothing
else changes: `near_rail` consults every loaded network, so trains in that
country are labelled and matched on its rails.

A country-sized file is small - Monaco's whole network is 1.4 KB, Great
Britain's timetable shapes are 3.5 MB compressed - while the source extract is
the large part (Monaco 689 KB, France about 4.5 GB).

Driving, walking and cycling outside the map's tiles need Valhalla tiles for
that country; without them the trip is recognised as unmapped and left exactly
as recorded, which is the safe answer rather than a guessed line.

## `GET /api/v1/health`

```json
{"data": {"status": "ok", "capabilities": {"routing": "up", "valhalla": "3.9.3-abbd278e7"},
          "engine": "2.13.0"},
 "meta": {"timestamp": "2026-12-01T23:00:00Z", "engine": "2.13.0"}}
```

Always 200. `status` is `ok` when the map server answers and `degraded` when it
does not, with `capabilities.routing` `up` or `down`. The client wants a word in
both fields, so it gets one; an admin page can show "configured but unreachable"
without treating it as a connection error. The probe times out after two seconds.

## `GET /api/v1/version`

```json
{"data": {"version": "2.13.0",
          "capabilities": ["engine_options", "rail", "trip_level"],
          "atlas_compatible": true},
 "meta": {"timestamp": "2026-12-01T23:00:00Z", "engine": "2.13.0"}}
```

| capability | meaning |
| --- | --- |
| `engine_options` | the `engine` request key is read, not ignored |
| `rail` | train segments are matched on the railway network |
| `trip_level` | a whole track can be sent in one request rather than one transportation segment at a time |

## Errors

Every error has the same body, and never carries a coordinate, timestamp or
trace:

```json
{"error": {"code": "unmatchable_trace", "message": "the trace could not be placed on the map"}}
```

| status | code | when | the client retries |
| --- | --- | --- | --- |
| 400 | `invalid_request` | not a valid map-match request | no |
| 400 | `unknown_mode` | `mode` is not one we know | no |
| 400 | `invalid_request` | body is not JSON, or has no `Content-Length` | no |
| 413 | `payload_too_large` | body over 8 MB | no |
| 422 | `too_many_points` | more than `MAP_MATCH_MAX_POINTS` | no |
| 422 | `unmatchable_trace` | valid trace, but no line can be drawn for it | no |
| 429 | `MAP_MATCH_BUSY` | every worker is matching; honour `Retry-After` | yes |
| 502 | `upstream_error` | the map server answered with an error or garbage | yes |
| 503 | `upstream_unavailable` | the map server did not answer | yes |
| 500 | `internal_error` | a bug here | yes |

`Retry-After: 1` accompanies a 429.

A map server that fails **every** match in a request is reported as 502 or 503
rather than as a matched line. Some matches failing is normal — a tunnel, a
trace the server cannot snap, a hole with no route — and the engine handles
those itself; that is not an error to the client.

## Where this is not Atlas

- No directions (`include_directions` is accepted and does not produce any).
- No Atlas tuning: `search_radius`, `gps_accuracy` and `breakage_distance` are
  accepted and ignored; the engine has its own per-mode profiles.
- Trains are matched on railway alignments, which Atlas has no mode for.
- The stats are the engine's own measurements, not Valhalla's per-point
  correlation, so `matched` and friends are counts of fixes rather than of
  Valhalla `matched_points` types.
- A single request can carry a whole track (`trip_level`) instead of one
  transportation segment. Sending one segment at a time also works: the mode is
  forced over the whole shape either way, which is what makes the engine skip its
  own mode arbitration and use the mode Dawarich already decided.

## Tests

```sh
pytest tests/test_service.py        # the service: contract, adapter, errors
pytest tests/                       # everything, including the engine
```

The unit tests use the fake Valhalla in `tests/conftest.py` and touch no network.
The last test in `tests/test_service.py` matches a real trace against a running
Valhalla (`MAPMATCH_TEST_VALHALLA`, default `http://192.168.0.76:8002`) and skips
itself when there is none.
