# Trace API

JSON over HTTP. Times are ISO 8601 UTC; `date`s are days in the server's time zone (`TRACE_TZ`, see `GET /api/config`).
Every `/api/` path needs the sign-in session cookie, except `/api/auth/*`, `/api/app/*` (phone token) and `/api/v1/*`
(upload key). Writes are `POST` with header `X-Trace: 1`, `Content-Type: application/json` (uploads: multipart) and, when
the browser sends one, a same-origin `Origin`; anything else is 403. Errors are `{"error": "...", "detail": "..."}`.

## Sign-in and server
- `POST /api/auth/login {password}`, `POST /api/auth/logout`, `GET /api/auth/status` -> `{mode: password|off|unset, signed_in}`
- `GET /api/config` -> `{tz, basemap, matching, photon, public_url, background}`; `GET /healthz`

## Uploads from loggers (upload key: `?api_key=` or `Authorization: Bearer`)
- `POST /api/v1/overland/batches`, `POST /api/v1/points` (Overland / Dawarich body `{"locations": [GeoJSON features]}`)
- `POST /api/v1/owntracks/points` (OwnTracks HTTP message or list; answers `[]`)
- Phone app: see `app-protocol.md`.

## Days and ranges
- `GET /api/day?date=` raw fixes of a day; `GET /api/range?start&end` (<= 31 days); `GET /api/now` latest per phone;
  `GET /api/counts?start&end` fixes per device per hour
- `GET /api/track?date=` L1 cleaned track; `GET /api/timeline?date=` L2 stays / trips / gaps with L4 names;
  `GET /api/match?date=` L3 journeys `{id, t0, t1, status, km, modes, pieces: [{mode, kind, km, c: [[lat, lon, t]]}]}`
- `GET /api/stats?start&end` distance by mode, moving time, trips, stays, places, heat per day
- `GET /api/tiles/{z}/{x}/{y}.pbf[?start&end]` route vector tiles (layer `routes`); `GET /api/routes/bounds`
- `GET /api/places` named stays grouped; `GET /api/heat[?start&end]` minutes per ~50 m cell

## The app's pages
- `GET /api/insights?year=` year in numbers: km, modes, days out, countries, cities, months, records
- `GET /api/trips`, `GET /api/trips/{id}`; `POST /api/trips {name, t0, t1, note}`, `POST /api/trips/{id} {name?, t0?, t1?, note?, deleted?}`
  (suggested trips = nights more than 50 km from home and from any second home)
- `GET /api/places/list`, `GET /api/visits?start&end`; `POST /api/places {name, lat, lon, radius_m, note, type?}`,
  `POST /api/places/{id} {name?, note?, radius_m?, merge_into?, archived?}`, `POST /api/visits/{seg_id} {status?, place_id?}`
- `GET /api/points?start&end&device&source&limit&offset&order`, `POST /api/points/exclude {ids, excluded}` (the fixes stay
  in raw; the layers leave them out)
- `GET /api/devices`; pairing and upload keys: `GET /api/devices/pending`, `POST /api/devices/pair/{id}`,
  `POST /api/devices/{name}/unpair`, `GET|POST /api/devices/keys {label, device}`, `POST /api/devices/keys/{id}/revoke`
- `GET /api/notes?start&end`; `POST /api/notes {noted_at, title, body, lat?, lon?}`, `POST /api/notes/{id}`
- `GET /api/imports`; `POST /api/imports` (multipart `file`: GPX, GeoJSON, Google Takeout, CSV; <= 50 MB)
- `GET /api/export?start&end&format=gpx|geojson|csv&layer=raw|track`
- `GET /api/settings`; `POST /api/settings {key: value, ...}`

## Matching and the journey editor
- `GET /api/match/journeys?start&end&status=ok|raw|failed|pending&limit&offset` -> the journeys newest first:
  `{journeys: [{t0, t1, status, km, modes, quality, engine, n_in, edits}], total, limit, offset}` (`status=pending`
  = a journey that has not been matched yet)
- `GET /api/match/journey?t0&t1` -> one journey for the editor: `{t0, t1, status, km, modes, quality, engine, error,
  pieces, fixes, gaps, edits, defaults, history}`; `gaps` carry `{t0, t1, km, outcome: routed|straight|kept|recorded|
  matched|pending|unknown, kept, forced, choice: keep|route|force|null}` and `history` includes superseded versions
- `POST /api/match/edit {t0, t1, kind, value?}` -> 201; `kind` is `mode {mode: walk|cycle|drive|train|stay|raw}`,
  `keep_gap` / `route_gap` / `force_gap` (t0/t1 are the gap's own times), `strength {strength: fill|strict}`,
  `snap {snap: bool}` or `recorded`. It replaces the conflicting live edits over the span (a part of one outside it
  is kept), then the background job re-matches the journeys it touches
- `POST /api/match/edit/revoke {id}` withdraws one edit; `POST /api/match/edit/clear {t0, t1, kinds?}` withdraws
  every edit over a span, or only those of the given kinds
- `GET /api/match/rematch` -> `{running, scope, done, total, result, error}`; `POST /api/match/rematch
  {scope: all|dirty|journey, t0?, t1?}` -> 202 (409 while one is running)
- Match settings are ordinary settings: `match_modes` (`["walk","cycle","drive","train"]`), `match_detailed`
  (`keep`|`snap`) and `match_strength` (`fill`|`strict`); they default to all modes, keep and fill
