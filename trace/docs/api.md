# Trace API

JSON over HTTP. Times are ISO 8601 UTC; `date`s are days in the server's time zone (`TRACE_TZ`, see `GET /api/config`).
Every `/api/` path needs the sign-in session cookie, except `/api/auth/*`, `/api/app/*` (phone token) and `/api/v1/*`
(upload key). Writes are `POST` with header `X-Trace: 1`, `Content-Type: application/json` (uploads: multipart) and, when
the browser sends one, a same-origin `Origin`; a `DELETE` needs only `X-Trace: 1`. Anything else is 403. Errors are
`{"error": "...", "detail": "..."}`. The cookie is `trace_session`; the server keeps only its SHA-256.

## Sign-in and server
- `GET /api/auth/status` -> `{mode: accounts|password|off|unset, signed_in, needs_setup, legacy, account, family}`;
  `password` and `unset` mean no account exists yet (create one), `accounts` means email + password sign-in.
- First run: `POST /api/auth/setup {email, password, name?, household?}` -> 201 owner account and household, signed in.
  Only while no account exists (409 after); with `TRACE_PASSWORD` set, sign in with the old password first (401).
- `POST /api/auth/login {email, password}` -> account, family, session cookie. On an install with `TRACE_PASSWORD` and no
  account, `{password}` still works and answers `{legacy: true, needs_setup: true}` (the pages then offer setup).
- `POST /api/auth/logout {}`; `POST /api/auth/logout-all {}` (every device)
- `GET /api/auth/me` -> `{account, family, session}`; `POST /api/auth/me {name}`; `POST /api/auth/password {current, new}`
  (other devices are signed out); `DELETE /api/auth/me` with body `{password}`
- Devices: `GET /api/auth/sessions` -> `{sessions: [{id, created_at, seen_at, expires_at, user_agent, ip, current}]}`;
  `DELETE /api/auth/sessions/{id}`; `DELETE /api/auth/sessions` (sign out everywhere)
- Household (one family per install): `GET /api/people`, `GET /api/family`, `POST /api/family {name?}` (owner),
  `GET|POST /api/family/invites` (owner; single-use code, default 7 days), `DELETE /api/family/invites/{code}`,
  `POST /api/auth/join {code, email, password, name?}` (a new person, no session needed),
  `POST /api/family/join {code}` (an existing account), `POST /api/family/leave`,
  `POST /api/family/sharing {sharing: everything|stays_trips|nothing, until?}`,
  `DELETE /api/family/members/{account_id}`, `POST /api/family/members/{account_id}/role {role: member|viewer}` (owner).
  Roles: `owner` (everything), `member` (may write), `viewer` (read only); one owner.
- `GET /api/config` -> `{tz, basemap, matching, photon, public_url, background}`; `GET /healthz`
- Passwords are at least 10 characters (`/api/about.password_min` reports the server's number).

## Whose history (household)
- `fix.owner_id` / `device.owner_id` say whose a point is; every ingest path records the signed-in account (upload key,
  phone app pairing, import). An install from before accounts claims its whole history when the first owner account is
  made (`POST /api/auth/setup`); the claim is one-way and happens once.
- Reads that return raw fixes accept `?owner=<account id>` or `?owner=all`. The default is you plus every household
  member who shares that kind with you; asking for somebody outside that set is 403 (400 for a malformed value, 404 for
  an id you are not in a household with). Sharing is `everything` (raw fixes and derived), `stays_trips` (stays and
  trips only, no raw fixes) or `nothing`, checked against the server clock on every request. The owner does not bypass a
  member's choice. Implemented on `/api/day`, `/api/range`, `/api/track`, `/api/counts`, `/api/now`, `/api/points`,
  `/api/devices`, `/api/heat`, `/api/heat/explored` (fix part) and `/api/export`. Without an account (legacy password
  install or `TRACE_AUTH=off`) nothing is filtered, exactly as before.
- Derived data is not partitioned by owner yet: `/api/timeline`, `/api/match`, `/api/stats`, `/api/places`, `/api/trips`,
  `/api/insights`, `/api/tiles`, `/api/routes/bounds` and the matcher still return the install-wide history, so a
  member's stays and trips are visible there whatever their sharing says. Filtering those needs an owner key on
  `layer_seg` / `layer_match` and is a follow-up (the single-owner path is unaffected).
- `GET /api/people` -> `{household, me, everyone, people: [{id, name, email, role, initial, colour, sharing,
  share_until, sharing_active, shares_raw, shares_derived, has_fixes, fix_count, last_fix}]}`. `last_fix` is null unless
  you may see that person's raw fixes. Signed out (or `TRACE_AUTH=off`): 200 with an empty list.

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
