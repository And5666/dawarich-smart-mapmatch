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
- `GET /api/places` named stays grouped; `GET /api/heat[?start&end]` minutes per ~50 m cell;
  `GET /api/heat/explored` every ~50 m cell ever visited, fixes plus drawn route lines (the Fog of war layer)

## The app's pages
- `GET /api/insights?year=` year in numbers: km, modes, days out, countries, cities, months, records, and `place_kinds`
  {kinds: [{kind, label, minutes, visits, places: [{place_id, name, minutes, visits}]}] (`unsorted` last), changes:
  [{type: kind|new_place|stopped, ...}], period: weeks|year, kind_list};
  `GET /api/insights/countries[?start&end]` countries visited with their outlines (the Scratch map layer)
- Map matcher: `GET /api/matcher/journeys?start&end`, `GET /api/matcher/journeys/{id}`, `GET /api/matcher/journeys/{id}/edits`,
  `GET /api/matcher/journeys/{id}/export.gpx|geojson`; `POST /api/matcher/journeys/{id}/mode|split|gap|strict|snap|fixes|
  checked|lock|draw|undo|revert|recalculate` (each an append-only edit; the next background pass matches the journey again)
- `GET /api/trips`, `GET /api/trips/{id}`; `POST /api/trips {name, t0, t1, note}`, `POST /api/trips/{id} {name?, t0?, t1?, note?, deleted?}`
  (suggested trips = nights more than 50 km from home and from any second home)
- `GET /api/places/list` (each place with `kind`, `kind_by` you|home|map, `kind_auto`; plus `kinds`), `GET /api/visits?start&end`;
  `POST /api/places {name, lat, lon, radius_m, note, type?, kind?}`,
  `POST /api/places/{id} {name?, note?, radius_m?, merge_into?, archived?, kind?}` (`kind: ""` = back to automatic), `POST /api/visits/{seg_id} {status?, place_id?}`
- `GET /api/points?start&end&device&source&limit&offset&order`, `POST /api/points/exclude {ids, excluded}` (the fixes stay
  in raw; the layers leave them out)
- `GET /api/devices`; pairing and upload keys: `GET /api/devices/pending`, `POST /api/devices/pair/{id}`,
  `POST /api/devices/{name}/unpair`, `GET|POST /api/devices/keys {label, device}`, `POST /api/devices/keys/{id}/revoke`
- `GET /api/notes?start&end`; `POST /api/notes {noted_at, title, body, lat?, lon?}`, `POST /api/notes/{id}`
- `GET /api/imports`; `POST /api/imports` (multipart `file`: GPX, GeoJSON, Google Takeout, CSV; <= 50 MB)
- `GET /api/export?start&end&format=gpx|geojson|csv&layer=raw|track`
- `GET /api/settings`; `POST /api/settings {key: value, ...}`
