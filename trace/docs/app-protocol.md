# Phone app <-> server protocol

Base URL: whatever the user enters in the app (`https://...`, or `http://` on a local network). JSON, UTF-8. Times are
ISO 8601 UTC with `Z`.

## Pairing (no typing of keys, nothing secret in the APK)
1. First start: the app makes a random 32-byte token (base64url) and keeps it in its private storage (never logged).
2. `POST /api/app/hello`
   `{"token_sha256": "<hex>", "profile": <Android user id, 0 = main user>, "model": "<phone model>", "app_version": "1.0", "app": "trace"}`
   -> `200 {"request_id": "<id>", "status": "pending"}`. Repeating hello with the same token returns the same request.
3. The owner sees the request in the web app, **Settings > Devices**, and approves it under a device name (suggested:
   `phone`, or `phone-<n>` for another Android user / work profile) or denies it. Approving onto an existing device name
   replaces that device's older token (a reinstall); the old token then gets `replaced` / 401.
4. The app polls `GET /api/app/status` with `Authorization: Bearer <token>` every 30 s while pending (and on app open):
   `{"status": "pending" | "approved" | "denied" | "replaced", "device": "<name>"}`. 401 = unknown token: start again
   from step 1 with a new token.

Web app side (session cookie + `X-Trace: 1`): `GET /api/devices/pending`, `POST /api/devices/pair/<request_id>`
`{"decision": "approved" | "denied", "device": "<name>"}`, `POST /api/devices/<name>/unpair`.

## Upload
`POST /api/app/batch`, `Authorization: Bearer <token>`:
```json
{
  "fixes": [{"seq": 101, "ts": "2026-01-05T09:00:00.000Z", "lat": 52.37, "lon": 4.89, "acc": 6.0,
             "alt": 4.1, "vacc": 3.0, "speed": 4.2, "course": 181.0, "provider": "gps", "state": "MOVING",
             "battery": 0.81, "charging": false}],
  "heartbeats": [{"seq": 102, "ts": "2026-01-05T09:15:00.000Z", "state": "STILL", "battery": 0.80, "charging": false}],
  "status": {"app_version": "1.0", "started": "boot@...", "queue": 2,
             "sensors": {"significant_motion": true, "step_detector": true, "gnss_batch_size": 0},
             "permissions": {"background_location": true, "activity_recognition": true, "battery_unrestricted": true}}
}
```
-> `200 {"acked_seq": 102}`: every row with `seq <= acked_seq` is stored (duplicates are skipped by the server). The app
marks those rows sent and keeps them. 401 = token unknown, replaced or unpaired; 403 = not approved yet; 5xx or a
timeout = try again later, nothing marked.

`seq` is one counter per install shared by fixes and heartbeats, strictly increasing. Optional fields may be omitted or
null. `speed` m/s, `course` degrees, `battery` 0..1. The status object is stored only when it changes.

## When the app uploads
At 100 rows waiting, on an interval (longer while still, shorter while moving), on charger connect, on a validated
network, and at once when leaving or arriving, so the map's live dot stays current.
