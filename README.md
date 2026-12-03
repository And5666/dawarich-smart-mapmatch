# Trace

Your own location history, on your own server. Trace keeps every GPS fix your
phone records, works out where you stayed and how you moved between places, and
shows it as a map with a day timeline, week, month and all-time views, trips,
places and visits, insights, points, notes, imports and exports. With a routing
server it snaps each journey to the road, path or railway you actually took,
using the map-matching engine in this repository.

It replaces Dawarich rather than sitting beside it: Trace stores the raw history
itself. If you already run Dawarich, export it once, import it here and switch
over. The `mapmatch` portal still exists for people who would rather keep
Dawarich and push matched routes into it.

![The same trips through Guildford town centre: the recorded GPS on the left, the matched routes on the right](docs/img/guildford-before-after.png)

*Drives and rides through Guildford. Left: what the phone recorded. Right: after
matching, coloured by mode (blue driving, green cycling).*

## What it does

- **Keeps the raw record.** Fixes and every edit are append-only rows; the
  database refuses `UPDATE`, `DELETE` and `TRUNCATE`. Excluding a point or
  renaming a place adds a row, and the latest row wins.
- **Works the layers out from raw.** A cleaned track (spikes, drift and
  duplicate loggers left out), then stays, trips and gaps, then matched
  journeys, then names for stays. Rebuilding marks old rows superseded, never
  deletes them.
- **Matches how you moved.** Each stretch is walk, cycle, drive, train or
  stopped. Cars follow one-way streets and bikes don't; walks only snap to a
  path when the GPS follows one; trains follow the railway. A watch or bike
  computer recording every second or two is kept exactly as recorded unless you
  ask for it to be snapped, and a gap in the signal is routed only when the time
  it took makes the route plausible.
- **Fixes the guesses.** The **Match** page sets what gets snapped at all, and
  any journey can be corrected: drag across its timeline and say what a stretch
  was, keep, route or force each hole in the GPS, override the gap and
  detailed-GPS rules for that journey, or leave it exactly as recorded. Every
  change is a new row, so undo and earlier versions are always there.
- **Names places without a geocoder.** Home is worked out from where you spend
  most nights, your own places by radius, the street from your Photon if you run
  one, otherwise the nearest town from the bundled GeoNames list.
- **Shows it all in one web app.** A map with a day timeline, week, month and
  all-time views, trips, places and visits, insights, points, notes, imports
  and exports.
- **Stays private.** The server and the pages make no requests to anywhere else:
  the basemap is a PMTiles file you choose (or none), matching is your Valhalla,
  names are your Photon. Sign-in is one password, phones get their own approved
  token, and other loggers an upload key.
- **Takes your history with you.** Import GPX, GeoJSON (including a Dawarich
  export), Google Takeout (`Records.json`, Semantic Location History and the
  on-device Timeline export), or CSV/TSV. Export GPX, GeoJSON or CSV for any
  range, raw or cleaned.

Trace is early software. It is append-only and keeps the originals, but keep a
backup of the database and the uploaded files until you trust it with the only
copy of your history.

## Quick start

Needs Docker (or Podman) with compose.

```bash
git clone https://github.com/And5666/dawarich-smart-mapmatch.git
cd dawarich-smart-mapmatch/trace
cp env.example .env      # set TRACE_PASSWORD, TRACE_DB_PASSWORD and TRACE_TZ
docker compose up -d --build
```

Open <http://localhost:8095> and sign in with `TRACE_PASSWORD`. The app listens
on 127.0.0.1 only. To reach it from your phone, put a reverse proxy with TLS in
front of it or use a VPN, and set `TRACE_PUBLIC_URL` to that address.

The database lives in `./db`, uploaded files and the optional basemap in
`./data`. Back up both.

To try it with made-up data: `python3 tools/sample_gpx.py sample.gpx` writes a
few days around a sample home in Amsterdam; import it from **My data**.

## Recording

**The Trace app** (Android, in `android/`) is a battery-first logger: GPS is off
while you are still and on only while you move, and it queues everything until
it can upload. Enter your server address on first start, then approve the phone
under **Settings > Devices**. There is no prebuilt APK; build it with your own
signing key (`trace/android/README.md`).

Loggers that speak Dawarich-style uploads work too. Make an upload key under
**Settings > Devices** and point the logger at your server:

| Logger | URL |
|---|---|
| Overland (iOS/Android) | `https://your-server/api/v1/overland/batches?api_key=KEY` |
| OwnTracks (HTTP mode) | `https://your-server/api/v1/owntracks/points?api_key=KEY` |
| Dawarich points API clients | `https://your-server/api/v1/points?api_key=KEY` |

## Coming from Dawarich

Trace is the replacement, not a companion. Your history moves across in one
file:

1. In Dawarich, open **Export data** and download everything as GPX or
   GeoJSON.
2. In Trace, open **My data**, import the file and wait for the background job
   to build stays and trips. A 60,000-point history takes a few minutes, not
   seconds.
3. Add the basemap and router below, then check a few trips before you rely on
   it.

Dawarich's database is untouched by the import, so it stays your rollback. The
web app's devices, notes and settings do not come across; those are new.

## Matching

Matching is optional and off without a router. Without one, journeys are split
into walk, cycle and drive legs by speed and drawn as recorded.

With a Valhalla server, each journey goes through the engine:

1. **Clean.** Duplicates, broken clocks, very inaccurate fixes, spikes and short
   teleports are set aside; they aren't deleted.
2. **Stays.** Places you stayed become a single point. A pause in the middle of
   a walk still counts as walking.
3. **Modes.** Speed, plus how close you were to a railway, gives each stretch a
   mode. Changing mode is made expensive, so a short blip doesn't split a trip
   into pieces.
4. **Match.** Everything but a detailed recording goes to Valhalla with the
   profile for its mode; trains are matched on the railway.
5. **Fill.** Every break goes through one filler, whether it is a lost signal,
   an unmatched run or a change of mode. It tries a route, then a route through
   the recorded points, and otherwise keeps the GPS.
6. **Store.** The result is a timed line stored per journey with a quality
   score, and redone only when its fixes, your edits or the engine change.

Measured on one real account: 280 journeys (15,197 GPS points) over three months
of driving, cycling, walking, hiking and commuting by train, all logged by a
phone.

| | before | now |
|---|---|---|
| straight-line jumps between matched parts | 720 | 120 |
| lone GPS points left unmatched | 297 | 5 |
| journeys with more than 20% unmatched | 32 | 8 |
| distance left unmatched | 101 km | 56 km |
| typical worst-case distance from GPS to the line (95th percentile, mean) | 1,094 m | 29 m |

Most of what is still unmatched is bad data, like fixes that would mean
travelling at 300–700 km/h, or walks off-trail where there is no path to snap
to. A second account, logged mostly on a Garmin watch, was used to tune the
detailed-GPS handling; over 99.9% of its watch-logged points come through
untouched.

Valhalla needs a routing graph for your region. The commented `valhalla` service
in `trace/compose.yml` builds one from a Geofabrik extract, or point
`TRACE_VALHALLA_URL` at an existing server. The bundled rail data covers Great
Britain; elsewhere trains are recognised by speed, and
`mapmatch/tools/railways.py` builds rail data for other regions.

## Changing how a journey was matched

The top of the **Match** page is the same choice the matcher uses everywhere:
which modes are snapped to the map (a mode left off keeps its GPS point for
point), whether a detailed watch or bike-computer recording is snapped or kept,
and whether gaps are routed when the clock fits. Save those as your settings,
then **Match every journey again** to apply them to the history; **Match new
journeys** only does the ones that need it.

The list below is every journey Trace knows about, with its state. Opening one
gives the map with the matched line solid and the recorded fixes dashed, and:

- a timeline you drag across to pick any stretch, then **Walk**, **Cycle**,
  **Drive**, **Train**, **Stopped** or **Keep GPS** for it (or **Auto** to hand
  that stretch back to the matcher);
- each hole in the GPS with three choices: **Keep** it as recorded, **Route** it
  with the usual time and distance checks, or **Route anyway** past those checks;
- per-journey overrides for gaps and detailed GPS, a switch to leave the whole
  journey exactly as recorded, **Undo last edit**, **Reset this journey** and a
  list of the earlier versions of the result.

Every edit is an append-only row, and the background job re-matches only the
journeys a change touches (usually within a second or two), so the original GPS
is never lost and the map, totals and tiles follow the match.

![The Match page: what gets snapped to the map, then every journey with its state](docs/img/match.png)

![One journey being corrected: drag on the timeline to pick a stretch, then say what it was; each gap has Keep, Route and Route anyway](docs/img/match-editor.png)

## Basemap and place names

Trace draws a Protomaps vector basemap from a single PMTiles file, so no tile
service ever sees where you look. Without one the map shows your lines on a
plain background and says so.

```bash
pmtiles extract https://build.protomaps.com/20261202.pmtiles data/basemap.pmtiles \
    --bbox=-8.8,49.8,2.1,61.1 --maxzoom=14
```

Then set `TRACE_PMTILES_FILE=/data/basemap.pmtiles` and restart. Street names
for stays come from your own Photon (`TRACE_PHOTON_URL`); without it stays are
named after the nearest town.

`trace/README.md` has the full settings table, the import formats and the
development commands.

## Development

```bash
uv venv .venv && uv pip install -e '.[dev,rail]'
.venv/bin/pytest                      # engine and portal tests, no network needed
VALHALLA_URL=http://host:8002 .venv/bin/python -m mapmatch.tools.bench \
    --csv your-export.csv --trips auto
PORTAL_DATA=./portal-data .venv/bin/uvicorn mapmatch.portal.app:app --reload --port 8080
```

Trace's own tests need a PostGIS database (see `trace/README.md`):

```bash
cd trace
pip install -r server/requirements.txt pytest httpx
TRACE_TEST_DSN=postgresql://trace@127.0.0.1:55432/trace python -m pytest tests
```

- `trace/`: the standalone app (server, web pages, Android logger, docs)
- `mapmatch/engine/`: the matcher, standard library only (`api.py` is the entry point)
- `mapmatch/portal/`: the push-into-Dawarich web app (`push.py` holds the rules)
- `mapmatch/service/`: the small HTTP service that lets a Dawarich fork call the engine
- `mapmatch/tools/bench.py`: benchmark against a CSV export
- `mapmatch/tools/railways.py`: build a railway network from an OpenStreetMap extract
- `tests/`: tests with a fake Valhalla and a fake Dawarich
- `docs/deploying.md`: running the portal for yourself or for several people

## Still running Dawarich?

The `mapmatch/` portal matches trips and pushes the results back into an
existing Dawarich account, with a review page before anything changes. See
[docs/deploying.md](docs/deploying.md) and the environment table there. It keeps
a copy of every original point and can put them back, but pushing rewrites
Dawarich's data, so **export your points first** and start with
`PUSH_DRY_RUN: "1"`.

## Licence

Trace (the `trace/` folder) is AGPL-3.0 or later, because its web app reuses
Dawarich's map code; `trace/web/dw/NOTICE` lists what was copied and changed.
Map data © OpenStreetMap contributors (ODbL). Place data from GeoNames
(CC-BY 4.0) and Natural Earth (public domain). MapLibre, PMTiles, Protomaps and
the Noto fonts keep their own licences, listed in `trace/web/lib/NOTICE`.
