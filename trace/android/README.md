# Trace (Android logger)

Battery-first location logger for Android 12+ (minSdk 31). Java, no Google libraries, no analytics, works without
Google Play services. It records where you are and uploads it to your own Trace server. The only network host is the
server address you enter.

## What it does
- One foreground service (type `location`, low-importance ongoing notification showing state and last upload).
  Started on app open, after boot and after an app update, in every Android user/profile it is installed in.
- State machine (`TraceMachine`, pure Java): STILL (GPS off) -> CHECK (1 Hz for up to 45 s, MOVING only if far enough from
  the anchor) -> MOVING (2 s fixes when fast, 5 s walking, 10 s slow; after 3 minutes without real movement one last
  30 s fix, then STILL). Fixes with poor accuracy are recorded but never decide a state change.
- STILL wake sources: significant motion, the batched step detector, charger and network callbacks, and a heartbeat row
  every 15 minutes (inexact alarm, no exact-alarm permission). Repeated checks that find nothing back off.
- Queue: SQLite, one increasing `seq` for fixes and heartbeats. Rows are marked sent after the server's `acked_seq`
  and are never deleted. Uploads at 100 rows, on an interval (longer while still, shorter while moving), on charger or
  a validated network, and at once when leaving or arriving. Failed uploads retry with back-off.
- Only the foreground Android user can get location, so an install in another user/work profile stays STILL with GPS off
  until its profile comes to the front. Each install pairs on its own.
- Viewer tab: a WebView on your server root (`<server>/`). JavaScript runs only on that origin; any other host is opened
  in the browser and never loaded inside.
- Self-test (sensors, wake-up flags, GNSS batch size, permissions) on the Status tab and in every upload's `status`.

## Permissions to grant (the first run walks through them)
Precise location, "Allow all the time" location, physical activity (step sensors), notifications, and battery
"Unrestricted". Also INTERNET, ACCESS_NETWORK_STATE, FOREGROUND_SERVICE(_LOCATION), RECEIVE_BOOT_COMPLETED.

## First run
1. Open the app and enter your server address (`https://...`; `http://` is accepted for a server on your local network).
   It is saved in the app and can be changed on the Status tab ("Change server"), which starts pairing again.
2. The app sends a pairing request. Open your Trace server in a browser, go to Settings > Devices and approve this phone.
   The app polls every 30 s and shows "paired" with the device name the server assigned.
3. Grant the permissions as the app asks.

## Server protocol
- `POST /api/app/hello` with `{token_sha256, profile, model, app_version, app: "trace"}` (the 32-byte random token never
  leaves the phone except as `Authorization: Bearer` and its SHA-256).
- `GET /api/app/status` (Bearer) -> `{"status": "pending" | "approved" | "denied" | "replaced", "device": "<name>"}`.
- `POST /api/app/batch` (Bearer) with `fixes`, `heartbeats`, `status` -> `{"acked_seq": N}`. 401 = start pairing again,
  403 = not approved yet.

## Build
Needs JDK 17 and the Android SDK (platform 35, build-tools). Set `ANDROID_HOME` or `sdk.dir` in `local.properties`.

    ./gradlew :app:testDebugUnitTest :app:assembleDebug

The debug APK is `app/build/outputs/apk/debug/app-debug.apk`.

### Signed release
Make a keystore (keep it and its passwords private):

    keytool -genkeypair -v -keystore my-release.jks -alias my-key -keyalg RSA -keysize 4096 -validity 10000

Create `keystore.properties` in this folder:

    storeFile=my-release.jks
    storePassword=CHANGE_ME
    keyAlias=my-key
    keyPassword=CHANGE_ME

Then `./gradlew :app:assembleRelease`. Without `keystore.properties` the release APK is unsigned.
`keystore.properties`, `*.jks` and `*.keystore` are in `.gitignore`.

## Tests
`app/src/test`: state machine, interval choice, protocol JSON and pairing, queue/ack, flush policy, viewer URL rules.
Pure JUnit, no device needed.
