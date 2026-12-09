-- Trace schema. Raw tables are append-only: the triggers refuse UPDATE, DELETE and TRUNCATE.
CREATE EXTENSION IF NOT EXISTS postgis;

CREATE TABLE IF NOT EXISTS device(
  id         serial PRIMARY KEY,
  slug       text UNIQUE NOT NULL,          -- phone, phone-10, watch, import, ...
  kind       text NOT NULL CHECK (kind IN ('phone','watch','import','unknown')),
  label      text,
  token_hash text,                          -- sha256 of the paired app's token
  created_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS fix(
  id            bigserial PRIMARY KEY,
  device_id     int NOT NULL REFERENCES device(id),
  stream        text NOT NULL DEFAULT '',   -- track/file/profile inside a device (e.g. an upload, a tracker id)
  ts            timestamptz NOT NULL,
  lat           double precision NOT NULL CHECK (lat BETWEEN -90 AND 90),
  lon           double precision NOT NULL CHECK (lon BETWEEN -180 AND 180),
  geom          geography(Point,4326) GENERATED ALWAYS AS (ST_SetSRID(ST_MakePoint(lon, lat), 4326)::geography) STORED,
  acc           real, alt real, vacc real,
  speed         real,                       -- m/s
  course        real,
  battery       real,                       -- 0..1
  battery_state text,
  source        text NOT NULL,              -- overland | owntracks | app | upload ...
  origin_ref    text,                       -- id in the system it came from, when it has one
  extra         jsonb,                      -- everything as received
  received_at   timestamptz NOT NULL DEFAULT now()
);
CREATE UNIQUE INDEX IF NOT EXISTS fix_dedupe ON fix(device_id, stream, ts, lat, lon);
CREATE UNIQUE INDEX IF NOT EXISTS fix_origin ON fix(origin_ref) WHERE origin_ref IS NOT NULL;
CREATE INDEX IF NOT EXISTS fix_ts ON fix(ts);
CREATE INDEX IF NOT EXISTS fix_dev_ts ON fix(device_id, ts);
CREATE INDEX IF NOT EXISTS fix_geom ON fix USING gist(geom);

-- What each stream really is (GPX file from a phone, a sports watch export, ...). Not raw: an editable
-- label table, so a wrong guess is fixed here without touching a single fix.
CREATE TABLE IF NOT EXISTS stream_info(
  device_id   int NOT NULL REFERENCES device(id),
  stream      text NOT NULL,
  kind        text,                         -- phone-gpx | watch | strava | csv | unknown
  label       text,
  source_name text,                         -- original import file name
  updated_at  timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (device_id, stream)
);

-- "Still alive" rows from the app while it is stationary (no position).
CREATE TABLE IF NOT EXISTS heartbeat(
  id          bigserial PRIMARY KEY,
  device_id   int NOT NULL REFERENCES device(id),
  ts          timestamptz NOT NULL,
  battery     real,
  state       text,
  extra       jsonb,
  received_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE (device_id, ts)
);

-- Time ranges whose derived layers must be rebuilt (the background job reads this).
CREATE TABLE IF NOT EXISTS dirty(
  id         bigserial PRIMARY KEY,
  t0         timestamptz NOT NULL,
  t1         timestamptz NOT NULL,
  reason     text NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now(),
  done_at    timestamptz
);

-- Upload keys for Overland / OwnTracks / Dawarich-style clients (Settings > Devices). Only the sha256 is stored;
-- the key is shown once when it is made. Revoking sets revoked_at.
CREATE TABLE IF NOT EXISTS upload_key(
  key_hash   text PRIMARY KEY,
  label      text NOT NULL,
  device     text NOT NULL,                 -- device slug its points are stored under
  created_at timestamptz NOT NULL DEFAULT now(),
  last_used  timestamptz,
  revoked_at timestamptz
);


-- Phone app pairing, approved in Settings > Devices. The token itself is never stored, only its sha256.
CREATE TABLE IF NOT EXISTS pair_request(
  id           text PRIMARY KEY,
  token_hash   text UNIQUE NOT NULL,
  profile      int NOT NULL,
  model        text,
  app_version  text,
  app          text NOT NULL DEFAULT 'trace',
  created_at   timestamptz NOT NULL DEFAULT now(),
  asked_at     timestamptz,
  decided_at   timestamptz,
  decision     text CHECK (decision IN ('approved','denied')),
  device_id    int REFERENCES device(id)
);

-- What each app install reported about itself (sensors, permissions, version): appended when it changes.
CREATE TABLE IF NOT EXISTS app_status(
  id        bigserial PRIMARY KEY,
  device_id int NOT NULL REFERENCES device(id),
  ts        timestamptz NOT NULL DEFAULT now(),
  status    jsonb NOT NULL
);

-- L2 stays / trips / gaps (trace/layers.py). Derived from raw; a rebuild never deletes a row:
-- rows it no longer produces get superseded_at, so every earlier answer stays readable.
CREATE TABLE IF NOT EXISTS layer_seg(
  id            bigserial PRIMARY KEY,
  kind          text NOT NULL CHECK (kind IN ('stay','trip','gap')),
  t0            timestamptz NOT NULL,
  t1            timestamptz NOT NULL,
  lat           double precision,           -- stay centre (median)
  lon           double precision,
  km            real,
  mode          text,                       -- trip: walk | bike | vehicle | short | unknown
  kmh           real,
  max_kmh       real,
  n             int,                        -- L1 fixes in it
  info          jsonb,
  ver           int NOT NULL,
  built_at      timestamptz NOT NULL DEFAULT now(),
  superseded_at timestamptz
);
CREATE INDEX IF NOT EXISTS layer_seg_live ON layer_seg(t0) WHERE superseded_at IS NULL;

-- L4 names for stays (trace/naming.py, after each layers run: home / your places / street or town).
-- Append-only: a new row when your places change (places_ver); the latest row per stay wins.
CREATE TABLE IF NOT EXISTS seg_name(
  id         bigserial PRIMARY KEY,
  seg_id     bigint NOT NULL REFERENCES layer_seg(id),
  name       text NOT NULL,
  type       text,                          -- home | place | street
  places_ver text NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS seg_name_seg ON seg_name(seg_id, id);

-- Activities from a sports watch or app (what you were doing over a span: a ride forces bike, a hike walk). Raw:
-- append-only. Nothing fills it by default; any importer can add rows (source + ext_id unique).
CREATE TABLE IF NOT EXISTS activity(
  id         bigserial PRIMARY KEY,
  source     text NOT NULL,
  ext_id     text NOT NULL,                 -- the activity's id in its source
  t0         timestamptz NOT NULL,
  t1         timestamptz NOT NULL,          -- start + elapsed duration
  type       text NOT NULL,                 -- cycling | hiking | bouldering | ...
  km         real,
  has_gps    boolean,
  created_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE(source, ext_id)
);
CREATE INDEX IF NOT EXISTS activity_t ON activity(t0);

-- L3 matched journeys (trace/match.py): the mapmatch engine run on each move between two stays.
-- Never deleted: a newer result (new fixes, edits, engine version) supersedes the old row.
CREATE TABLE IF NOT EXISTS layer_match(
  id            bigserial PRIMARY KEY,
  t0            timestamptz NOT NULL,       -- first fix of the journey (a stay's last fix)
  t1            timestamptz NOT NULL,
  seg_ids       bigint[] NOT NULL,          -- the layer_seg trips/gaps it covers
  input_hash    text NOT NULL,              -- fixes + edits + activities + engine + L3 version
  engine        text NOT NULL,
  ver           int NOT NULL,
  status        text NOT NULL CHECK (status IN ('ok','raw','failed')),  -- failed: matcher down, retried next run
  n_in          int,
  km            real,
  modes         jsonb,                      -- {mode: km}
  quality       jsonb,
  error         text,
  result        jsonb,                      -- {pieces: [{mode, kind, km, c: [[lat, lon, t], ...]}], dropped: n}
  secs          real,
  built_at      timestamptz NOT NULL DEFAULT now(),
  superseded_at timestamptz
);
CREATE INDEX IF NOT EXISTS layer_match_live ON layer_match(t0) WHERE superseded_at IS NULL;

-- Corrections on top of L3. Append-only:
-- an edit is withdrawn by a later row with kind 'revoke' and value {"id": n}.
CREATE TABLE IF NOT EXISTS match_edit(
  id         bigserial PRIMARY KEY,
  t0         timestamptz NOT NULL,
  t1         timestamptz NOT NULL,
  kind       text NOT NULL CHECK (kind IN ('mode','keep_gap','force_gap','route_gap','strength','snap','revoke',
                                           'split','fix_flag','checked','lock','recalc','revert_gps','drawn','fix_move')),
  value      jsonb,
  source     text NOT NULL,                 -- 'portal:<trip id>' | 'ui' | ...
  created_at timestamptz NOT NULL DEFAULT now()
);

-- Map matcher: more edit kinds. A CHECK can't be extended in place, so swap it once, when the newest kind it allows is
-- missing (migrate() runs on every start, so the guard is the constraint's own text: no lock when it already agrees).
DO $$
BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conrelid = 'match_edit'::regclass AND contype = 'c'
                 AND pg_get_constraintdef(oid) LIKE '%fix_move%') THEN
    ALTER TABLE match_edit DROP CONSTRAINT IF EXISTS match_edit_kind_check;
    ALTER TABLE match_edit ADD CONSTRAINT match_edit_kind_check CHECK (kind IN ('mode','keep_gap','force_gap','route_gap','strength',
      'snap','revoke','split','fix_flag','checked','lock','recalc','revert_gps','drawn','fix_move'));
  END IF;
END $$;

-- Edits made in the web app. Every edit is a new row, the latest row wins, nothing is updated or deleted.
CREATE SEQUENCE IF NOT EXISTS place_seq;
CREATE SEQUENCE IF NOT EXISTS trip_seq;
CREATE SEQUENCE IF NOT EXISTS note_seq;
CREATE SEQUENCE IF NOT EXISTS upload_seq;

CREATE TABLE IF NOT EXISTS place_rev(
  id          bigserial PRIMARY KEY,
  place_id    text NOT NULL,                -- 'u<n>' = made in the app; 'a-<hash>' = an auto place (L4 stay name)
  name        text,
  type        text,
  lat         double precision,
  lon         double precision,
  radius_m    real,
  note        text,
  merge_into  text,
  archived    boolean NOT NULL DEFAULT false,
  source      text NOT NULL DEFAULT 'ui',
  created_at  timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS place_rev_pid ON place_rev(place_id, id);

CREATE TABLE IF NOT EXISTS visit_rev(
  id          bigserial PRIMARY KEY,
  seg_t0      timestamptz NOT NULL,         -- the stay's times, so it survives L2 rebuilds
  seg_t1      timestamptz NOT NULL,
  status      text NOT NULL CHECK (status IN ('suggested','confirmed','declined')),
  place_id    text,
  created_at  timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS visit_rev_t ON visit_rev(seg_t0, id);

-- kinds of place (kinds.py): yours on place_rev.kind; what the map says, looked up once per name, in place_kind
ALTER TABLE place_rev ADD COLUMN IF NOT EXISTS kind text;
CREATE TABLE IF NOT EXISTS place_kind(
  id          bigserial PRIMARY KEY,
  place_id    text NOT NULL,
  key         text NOT NULL,                -- rule version + the name looked up: a rename looks again
  kind        text,                         -- NULL = the map does not say
  osm         text,                         -- the tag it came from, e.g. amenity=pub
  created_at  timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS place_kind_pid ON place_kind(place_id, id);

CREATE TABLE IF NOT EXISTS trip_rev(
  id          bigserial PRIMARY KEY,
  trip_id     int NOT NULL,
  name        text NOT NULL,
  t0          timestamptz NOT NULL,
  t1          timestamptz NOT NULL,
  note        text,
  deleted     boolean NOT NULL DEFAULT false,
  created_at  timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS trip_rev_tid ON trip_rev(trip_id, id);

CREATE TABLE IF NOT EXISTS note_rev(
  id          bigserial PRIMARY KEY,
  note_id     int NOT NULL,
  noted_at    timestamptz NOT NULL,
  title       text,
  body        text,
  lat         double precision,
  lon         double precision,
  deleted     boolean NOT NULL DEFAULT false,
  created_at  timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS note_rev_nid ON note_rev(note_id, id);

-- "Exclude this point": L1 (layers.load) leaves a fix out when its latest flag says excluded. The fix stays in raw.
CREATE TABLE IF NOT EXISTS point_flag(
  id          bigserial PRIMARY KEY,
  fix_id      bigint NOT NULL,              -- no FK: it would stop TRUNCATE on fix reporting the append-only error
  excluded    boolean NOT NULL,
  created_at  timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS point_flag_fix ON point_flag(fix_id, id);
CREATE OR REPLACE VIEW excluded_fix AS
  SELECT fix_id FROM (SELECT DISTINCT ON (fix_id) fix_id, excluded FROM point_flag ORDER BY fix_id, id DESC) x WHERE excluded;

-- Uploaded files (the bytes are kept in $TRACE_UPLOADS/<sha256>). One row per attempt; a failed one may be tried again.
CREATE TABLE IF NOT EXISTS upload(
  id          int PRIMARY KEY,
  filename    text NOT NULL,
  kind        text NOT NULL,
  sha256      text NOT NULL,
  bytes       bigint NOT NULL,
  fixes       int NOT NULL DEFAULT 0,
  new         int NOT NULL DEFAULT 0,
  status      text NOT NULL,                -- ok | failed
  error       text,
  first_ts    timestamptz,
  last_ts     timestamptz,
  created_at  timestamptz NOT NULL DEFAULT now()
);
CREATE UNIQUE INDEX IF NOT EXISTS upload_sha_ok ON upload(sha256) WHERE status = 'ok';

CREATE TABLE IF NOT EXISTS setting(
  id          bigserial PRIMARY KEY,
  k           text NOT NULL,
  v           jsonb NOT NULL,
  created_at  timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS setting_k ON setting(k, id);

-- Small mutable job state (cursors). Not history.
CREATE TABLE IF NOT EXISTS job_state(k text PRIMARY KEY, v jsonb NOT NULL, updated_at timestamptz NOT NULL DEFAULT now());

-- Route vector tiles (tiles.py): every live L3 piece as a web-mercator line. Derived cache, filled by the match job;
-- rows of superseded matches stay and are filtered out by joining layer_match (never deleted).
CREATE TABLE IF NOT EXISTS route_line(
  id       bigserial PRIMARY KEY,
  match_id bigint NOT NULL REFERENCES layer_match(id),
  idx      int NOT NULL,
  mode     text,
  kind     text,
  t0       timestamptz,
  t1       timestamptz,
  km       real,
  geom     geometry(LineString, 3857) NOT NULL,
  ver      int NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS route_line_geom ON route_line USING gist(geom);
CREATE INDEX IF NOT EXISTS route_line_match ON route_line(match_id);
CREATE INDEX IF NOT EXISTS route_line_t ON route_line(t0, t1);
-- A new line rule adds a new generation of rows (ver) beside the old ones; tiles read TILE_VER only.
-- Flights that are only an L2 gap (no L3 piece) get their own two-point line.
CREATE UNIQUE INDEX IF NOT EXISTS route_line_uq ON route_line(match_id, idx, ver);
CREATE TABLE IF NOT EXISTS route_flight(
  id       bigserial PRIMARY KEY,
  seg_id   bigint NOT NULL REFERENCES layer_seg(id),
  t0       timestamptz,
  t1       timestamptz,
  km       real,
  geom     geometry(LineString, 3857) NOT NULL,
  UNIQUE(seg_id)
);
CREATE INDEX IF NOT EXISTS route_flight_geom ON route_flight USING gist(geom);

CREATE OR REPLACE FUNCTION trace_refuse() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  RAISE EXCEPTION 'trace: % on % refused: raw data is append-only', TG_OP, TG_TABLE_NAME;
END $$;

DO $$
DECLARE t text;
BEGIN
  FOREACH t IN ARRAY ARRAY['fix','heartbeat','app_status','activity','match_edit','place_rev','visit_rev','trip_rev','note_rev','point_flag','upload','setting'] LOOP
    IF NOT EXISTS (SELECT 1 FROM pg_trigger WHERE tgname = t || '_append_only') THEN
      EXECUTE format('CREATE TRIGGER %I BEFORE UPDATE OR DELETE ON %I FOR EACH ROW EXECUTE FUNCTION trace_refuse()', t || '_append_only', t);
      EXECUTE format('CREATE TRIGGER %I BEFORE TRUNCATE ON %I FOR EACH STATEMENT EXECUTE FUNCTION trace_refuse()', t || '_no_truncate', t);
    END IF;
  END LOOP;
END $$;

-- Speed: fix rows are wide (the extra jsonb), so the time-range scans of Insights and the heat map read the whole
-- heap; this index answers them alone.
CREATE INDEX IF NOT EXISTS fix_ts_cov ON fix(ts) INCLUDE (lat, lon, acc, id);
CREATE INDEX IF NOT EXISTS layer_seg_live_t1 ON layer_seg(t1) WHERE superseded_at IS NULL;

-- People (accounts.py). One row per person; the password is an scrypt hash with its own salt, never clear text.
-- owner = everything, member = own history and may write, viewer = read only. One owner per install, as the
-- partial unique index enforces; deleting an account takes its sessions and membership with it.
CREATE TABLE IF NOT EXISTS account(
  id          bigserial PRIMARY KEY,
  email       text UNIQUE NOT NULL,         -- stored lower-cased
  name        text,
  pw_hash     text NOT NULL,                -- scrypt$n$r$p$salt$hash
  role        text NOT NULL DEFAULT 'member' CHECK (role IN ('owner','member','viewer')),
  created_at  timestamptz NOT NULL DEFAULT now(),
  updated_at  timestamptz NOT NULL DEFAULT now(),
  last_login  timestamptz
);
CREATE UNIQUE INDEX IF NOT EXISTS account_single_owner ON account(role) WHERE role = 'owner';

-- Sign-in sessions. The cookie holds 32 random bytes; only their sha256 is stored, so a copy of this table cannot
-- be replayed. Revoking sets revoked_at (the row stays for the device list's history).
CREATE TABLE IF NOT EXISTS session(
  id          bigserial PRIMARY KEY,
  account_id  bigint NOT NULL REFERENCES account(id) ON DELETE CASCADE,
  token_hash  text UNIQUE NOT NULL,         -- sha256 of the token in the browser cookie
  created_at  timestamptz NOT NULL DEFAULT now(),
  seen_at     timestamptz,                  -- last request that used it (updated at most every 5 minutes)
  expires_at  timestamptz NOT NULL,
  revoked_at  timestamptz,
  user_agent  text,
  ip          text
);
CREATE INDEX IF NOT EXISTS session_account ON session(account_id, created_at DESC);

-- The household: one family per install, made by the owner. Membership says what the household may see of that
-- person (`sharing`: everything | stays_trips (stays and trips only, no raw fixes) | nothing), optionally until a
-- time. An account is in at most one family.
CREATE TABLE IF NOT EXISTS family(
  id          bigserial PRIMARY KEY,
  name        text NOT NULL DEFAULT 'Household',
  created_at  timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS family_member(
  family_id   bigint NOT NULL REFERENCES family(id) ON DELETE CASCADE,
  account_id  bigint NOT NULL REFERENCES account(id) ON DELETE CASCADE,
  sharing     text NOT NULL DEFAULT 'nothing' CHECK (sharing IN ('everything','stays_trips','nothing')),
  share_until timestamptz,                 -- when the sharing preference lapses (NULL = until changed)
  joined_at   timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (family_id, account_id)
);
CREATE UNIQUE INDEX IF NOT EXISTS family_member_one ON family_member(account_id);

-- Invite codes: single use, they expire (used_at is set when somebody joins). Only a member or a viewer can be
-- invited; `created_by` states who made it, `used_by` who took it.
CREATE TABLE IF NOT EXISTS invite(
  code        text PRIMARY KEY,
  family_id   bigint NOT NULL REFERENCES family(id) ON DELETE CASCADE,
  created_by  bigint NOT NULL REFERENCES account(id) ON DELETE CASCADE,
  role        text NOT NULL DEFAULT 'member' CHECK (role IN ('member','viewer')),
  created_at  timestamptz NOT NULL DEFAULT now(),
  expires_at  timestamptz NOT NULL,
  used_at     timestamptz,
  used_by     bigint REFERENCES account(id) ON DELETE SET NULL
);
CREATE INDEX IF NOT EXISTS invite_family ON invite(family_id, created_at DESC);


-- Whose history each fix and device is (accounts, household sharing). NULL = not attributed yet: an install from
-- before accounts has no owner until the first owner account claims it (the one-time backfill below, and
-- accounts.claim_unowned at setup). Deleting an account leaves its history in place, unattributed.
ALTER TABLE fix ADD COLUMN IF NOT EXISTS owner_id bigint REFERENCES account(id) ON DELETE SET NULL;
ALTER TABLE device ADD COLUMN IF NOT EXISTS owner_id bigint REFERENCES account(id) ON DELETE SET NULL;
ALTER TABLE upload_key ADD COLUMN IF NOT EXISTS owner_id bigint REFERENCES account(id) ON DELETE SET NULL;
CREATE INDEX IF NOT EXISTS fix_owner_ts ON fix(owner_id, ts);
CREATE INDEX IF NOT EXISTS device_owner ON device(owner_id);

-- The one UPDATE raw fixes accept: changing their owner (filling it in when an owner account claims an older
-- install, clearing it when that account is deleted), with every recorded column staying identical. DELETE and
-- TRUNCATE are still refused. `geom` is a stored generated column: a BEFORE trigger sees it as NULL on NEW (it is
-- computed after the trigger) and set on OLD, so it is left out of the row comparison.
CREATE OR REPLACE FUNCTION trace_owner_once() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF NEW.owner_id IS DISTINCT FROM OLD.owner_id
     AND (to_jsonb(NEW) - 'owner_id' - 'geom') = (to_jsonb(OLD) - 'owner_id' - 'geom') THEN
    RETURN NEW;
  END IF;
  RAISE EXCEPTION 'trace: % on % refused: raw data is append-only', TG_OP, TG_TABLE_NAME;
END $$;

DROP TRIGGER IF EXISTS fix_append_only ON fix;
CREATE TRIGGER fix_append_only BEFORE UPDATE ON fix FOR EACH ROW EXECUTE FUNCTION trace_owner_once();
DROP TRIGGER IF EXISTS fix_no_delete ON fix;
CREATE TRIGGER fix_no_delete BEFORE DELETE ON fix FOR EACH ROW EXECUTE FUNCTION trace_refuse();

-- One-time claim of history that predates accounts: with exactly one owner, every unattributed fix, device and upload
-- key becomes theirs. The marker means a later schema change never claims a newly NULL row by surprise.
DO $$
DECLARE o bigint;
BEGIN
  IF NOT EXISTS (SELECT 1 FROM job_state WHERE k = 'owner_claim_done') THEN
    SELECT id INTO o FROM account WHERE role = 'owner';
    IF o IS NOT NULL THEN
      UPDATE fix SET owner_id = o WHERE owner_id IS NULL;
      UPDATE device SET owner_id = o WHERE owner_id IS NULL;
      UPDATE upload_key SET owner_id = o WHERE owner_id IS NULL;
      INSERT INTO job_state(k, v) VALUES ('owner_claim_done', to_jsonb(true));
    END IF;
  END IF;
END $$;
