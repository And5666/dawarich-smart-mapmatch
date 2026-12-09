# Trace

Your own location history, on your own server. Trace keeps every GPS fix your phone records, works out where you stayed
and how you moved between places, and shows it as a map with a day timeline, week / month / all-time views, trips,
places, insights, and a matcher for fixing the journeys the engine got wrong. With a routing server it also snaps each
journey to the roads, paths and rails you actually took, using the map-matching engine in this repository
(`../mapmatch/engine`).

It is the two halves of this repository joined up: the matching engine, and a Dawarich-like app around it that stores
the raw history itself instead of pushing results into a separate Dawarich.

- **Raw is never changed.** Fixes, heartbeats and every edit you make are append-only rows; the database refuses
  `UPDATE`, `DELETE` and `TRUNCATE` on them. "Excluding" a point or renaming a place adds a row; the latest row wins.
- **Layers are worked out from raw.** L1 a cleaned track (spikes, drift and duplicate loggers left out), L2 stays,
  trips and gaps, L3 matched journeys, L4 names for stays. Rebuilding a layer marks old rows superseded, never deletes.
- **Nothing is fetched from anywhere else** by the server or the pages: no CDN, no tile service, no analytics. Map
  tiles come from a PMTiles file you choose; place names from data shipped here or your own Photon.
- **Accounts, not a shared password.** One owner account and a household around it: people join with an invite code,
  and each member decides what the household sees. Sessions live on the server (the cookie holds only a random
  token), can be revoked one by one, and carry a role: owner, member or viewer.

## The web app

Five sections, in the order of the work:

| | |
|---|---|
| **Map** | the day, week, month or all time on one map, with a timeline beside it |
| **Trips** | saved trips and the ones Trace suggests from your history |
| **Insights** | what a year adds up to: distance, days out, months, places, countries |
| **Places** | everywhere you have been, most visited first, with the kind of place each one is |
| **Matching** | every journey the engine drew, worst first, and the editor for fixing one |

Points, notes and import / export are housekeeping and live in the account menu. Settings has a section for each thing
the server actually does: Account, Household, Devices, Integrations, Matching, Jobs, Data, Map and About, and each one
reports what the server is doing now rather than only offering a box.

The design is one vocabulary throughout: warm paper surfaces, ink for anything you can press, a hairline between rows,
and colour kept for meaning. The travel colours are the ones the map has always used, defined once and shared by the
lines, the chips and the charts: walking orange, cycling green, driving blue, train violet, stopped grey.

## Quick start

Needs Docker (or Podman) with compose.

    cd trace
    cp env.example .env          # set TRACE_DB_PASSWORD and your TRACE_TZ
    docker compose up -d --build

Open <http://localhost:8095> and create the owner account (email + password) on first run; other people join the
household with an invite code from Settings. On an upgrade from the old version, sign in with `TRACE_PASSWORD` and the
page offers to turn that into the owner account. The app listens on 127.0.0.1 only; to reach it from your phone, put a
reverse proxy with TLS in front of it (Caddy, nginx, Traefik) or use a VPN, and set `TRACE_PUBLIC_URL` to that address.

The database lives in `./db`, uploaded files in `./data/uploads`. Back up both.

To try it with made-up data: `python3 tools/sample_gpx.py sample.gpx` writes a few days around a sample home in
Amsterdam; import it as below.

## Settings (`.env`)

| Variable | What it does |
|---|---|
| `TRACE_PASSWORD` | Old shared password. Only used while no account exists, e.g. to sign in and convert an existing install to the owner account. `TRACE_AUTH=off` instead if your proxy already does the sign-in. |
| `TRACE_DB_PASSWORD` | Database password (compose passes it to both containers). |
| `TRACE_TZ` | Time zone for days, nights and "today" (IANA name). Default: `TZ`, then UTC. |
| `TRACE_PUBLIC_URL` | The address your phone uses; shown in Settings > Devices, and writes from it are allowed. |
| `TRACE_PMTILES_URL` / `TRACE_PMTILES_FILE` | Basemap, see below. Without one the map shows your lines on a plain background and says so. |
| `TRACE_VALHALLA_URL` | Your Valhalla, for map matching. Without it journeys are drawn as recorded. |
| `TRACE_PHOTON_URL` | Your Photon, for street names of stays. Without it stays are named after the nearest town. |
| `TRACE_BACKGROUND_MINUTES`, `TRACE_MATCH_LIMIT` | How often new points are processed, and how many journeys per run. |
| `TRACE_SECRET_KEY` | Optional key for the legacy password cookie (otherwise a random key is kept in the database); account sessions do not use it. |
| `TRACE_SESSION_DAYS` | How long a signed-in device stays signed in. Default 30. |
| `TRACE_INVITE_HOURS` | Default lifetime of a household invite code, 1-720. Default 168 (7 days). |

## Importing your data

Import / export (top menu, My data) takes one file at a time, up to 50 MB:

- **GPX** (any logger, Strava, Komoot, sports watches' GPX exports)
- **GeoJSON** (points or lines with times, e.g. a Dawarich export)
- **Google Takeout**: `Records.json`, the Semantic Location History month files, and the newer on-device Timeline export
- **CSV / TSV** with latitude, longitude and time columns (common column names are recognised)

The same file twice is refused; points before 1990 or in the future are skipped and counted. Exports: GPX, GeoJSON or
CSV for any range, raw or cleaned.

From the command line (after signing in once in the browser, or with `TRACE_AUTH=off`):

    curl -b cookies.txt -H 'X-Trace: 1' -F file=@sample.gpx http://localhost:8095/api/imports

## Recording: the phone app or the logger you already use

**The Trace app** (Android, `android/`): a battery-first logger. GPS is off while you are still and on only while you
move; it queues everything and uploads to your server. On first start enter your server address; the phone then
appears under **Settings > Devices** in the web app, where you approve it and give it a name. Build instructions are in
`android/README.md` (no prebuilt APK is published; you sign it with your own key).

**Other loggers** that speak Dawarich-style uploads work too. In Settings > Devices make an upload key (shown once) and
point the logger at:

| Logger | URL |
|---|---|
| Overland (iOS/Android) | `https://your-server/api/v1/overland/batches?api_key=KEY` |
| OwnTracks (HTTP mode) | `https://your-server/api/v1/owntracks/points?api_key=KEY` |
| Dawarich points API clients | `https://your-server/api/v1/points?api_key=KEY` (or `Authorization: Bearer KEY`) |

## Basemap

Trace draws a Protomaps vector basemap from a single PMTiles file, so no tile service ever sees where you look.

1. Get the `pmtiles` command-line tool (<https://github.com/protomaps/go-pmtiles/releases>).
2. Cut your region out of a daily planet build (<https://maps.protomaps.com/builds/>), for example:

       pmtiles extract https://build.protomaps.com/20260101.pmtiles data/basemap.pmtiles \
           --bbox=3.2,50.7,7.3,53.6 --maxzoom=15

   A country is typically a few hundred MB to a few GB; `--maxzoom=13` makes it much smaller.
3. Set `TRACE_PMTILES_FILE=/data/basemap.pmtiles` (the `data/` folder is mounted at `/data`), or host the file anywhere
   that serves HTTP Range requests with CORS and set `TRACE_PMTILES_URL` instead. Restart.

Labels are drawn with the Noto Sans glyphs in `web/lib/fonts` (Latin, Greek, Cyrillic); see `web/lib/NOTICE` to add
other scripts. Outside the area of your file the map is plain, your lines are still drawn.

## Matching (optional)

Without a router, Trace splits each journey into walk / cycle / drive legs by speed and draws them as recorded. With a
Valhalla server it runs the map-matching engine: legs are snapped to the road, path or rail network, train journeys are
recognised from the rail data in `../data`, gaps are routed or left as straight joins, and every result keeps a quality
score. Results are stored per journey and redone only when its fixes, your edits or the engine change.

Valhalla needs a routing graph for your region; the commented `valhalla` service in `compose.yml` builds one from a
Geofabrik extract. See `../docs/deploying.md` for memory and disk needs. Then set `TRACE_VALHALLA_URL=http://valhalla:8002`.
The bundled rail data covers Great Britain; elsewhere trains are recognised by speed only (`../mapmatch/tools/railways.py`
builds rail data for other regions).

## Place names (optional)

Stays are named in this order: **Home** (worked out from the data: where you spend most nights; or a place you
create named Home), **your places** (Places page, by radius), the **street** from your own Photon
(`TRACE_PHOTON_URL`), else the nearest **town** from the bundled GeoNames list plus the spot, e.g.
"Utrecht · 52.091, 5.122". Rename any place on the Places page; nearby stays share one name.

## Kinds of place (Insights: Where your time goes)

Insights adds up your time per kind of place (Home, Shopping, Pubs and bars, Cafés and food, Sport and fitness,
Study, Work, ...) and writes a few short notes on what changed: the last 4 weeks against the 4 before, or a past year
against the one before ("More time on sport and fitness: 20 h in the last 4 weeks, up from 10 h"; "New place: ...").
A place's kind is the one you pick on the Places page, else Home, else what your Photon says a place **with that name**
next to it is (a pub, a supermarket, a cinema; looked up once per name). Places named after their street are never
guessed: pick a kind for them, and anything without one shows as "Not sorted".

## Privacy

- Your history stays in your database. The server makes no outgoing requests except to the Valhalla and Photon you
  configure; the pages load nothing from other hosts.
- Every data endpoint needs the sign-in session. Phones use their own token (approved by you; only its SHA-256 is
  stored), other loggers an upload key (only its SHA-256 is stored, revocable).
- Writes need an `X-Trace: 1` header, a JSON (or multipart) body and a same-origin `Origin`, so another site cannot
  post to your server from your browser.
- Serve it over HTTPS (a reverse proxy) before your phone talks to it from the internet.

## Development

    pip install -r server/requirements.txt pytest httpx
    podman run -d --name trace-testdb -e POSTGRES_USER=trace -e POSTGRES_DB=trace -e POSTGRES_HOST_AUTH_METHOD=trust \
        -p 127.0.0.1:55432:5432 docker.io/postgis/postgis:17-3.5-alpine
    TRACE_TEST_DSN=postgresql://trace@127.0.0.1:55432/trace python -m pytest tests

Tests that need a database are skipped without `TRACE_TEST_DSN`; they drop and recreate its schema, so never point it
at real data. Every test uses synthetic tracks around a sample city.

Layout: `server/trace/` the FastAPI server (`app.py` routes and background job, `layers.py` L1/L2, `match.py` L3,
`naming.py` L4, `webapi.py` the app API, `matcher.py` the Map matcher's API, `cache.py` slow results kept per data
version, `schema.sql`), `server/geo/` offline place data, `web/` the pages,
`android/` the logger, `docs/` the API and the app protocol, `tools/` helpers.

Command-line jobs inside the container: `python -m trace.layers --rebuild` (after changing layer rules),
`python -m trace.match --all` (after changing the engine), `--day YYYY-MM-DD` on either prints a day.

## Licence and credits

Trace (this `trace/` folder) is licensed under the **GNU AGPL v3.0 or later** (`LICENSE`), because its web app uses
code and styles from **Dawarich** 1.23.0 (<https://github.com/Freika/dawarich>, AGPL-3.0); `web/dw/NOTICE` lists what was
copied, changed and left out. If you run a modified Trace for others, offer them its source.

- Place data: **GeoNames** cities15000 (CC-BY 4.0, <https://www.geonames.org/>) and **Natural Earth** admin-0
  countries (public domain, <https://www.naturalearthdata.com/>), see `server/geo/README`.
- Maps: **MapLibre GL JS** (BSD-3-Clause), **PMTiles** and **Protomaps basemaps** (BSD-3-Clause), Noto Sans glyphs
  (SIL OFL 1.1), sprites (CC0); without WebGL **Leaflet** (BSD-2-Clause) and **protomaps-leaflet** (BSD-3-Clause);
  details in `web/lib/NOTICE`. Map data © OpenStreetMap contributors (ODbL).
- Icons: Lucide (ISC).
- Map matching: the engine in this repository (see the repository root), with Valhalla (MIT) as the router.
