# Integrating mapmatch into a Dawarich fork

Status: proposed · target: Dawarich `dev` · engine: mapmatch 2.12.1
Written 2026-12-01. Facts below were read from source, not from the docs.

---

## 1. The finding that changes the plan

You don't need to invent the Dawarich side of this, and you shouldn't.

Freika opened **PR #3680, "feat: add Atlas map matching"** on 2026-09-21: 82 files,
+3314/−47, base `dev`, by the maintainer himself, shipping a 453-line RFC at
`docs/map-matching-implementation-rfc.md` and ADRs 0013–0019. It is
**open, unreviewed (a bot declined to review it), and `mergeable_state: dirty`** —
71 days old. So:

> **Upstream has never shipped map matching.** `CHANGELOG.md` at 1.24.0 contains zero
> occurrences of `atlas`, `valhalla` or "map match" across 86 releases. The only
> implementation anywhere is this unmerged PR, and no fork of Dawarich does map
> matching either.

And **Atlas is genuinely open source** — `github.com/dawarich-app/atlas`, AGPL-3.0,
172★, v0.7.0 released 2026-11-29. It is a Phoenix app on port 8484 that wraps Valhalla
`/trace_attributes`, exposes `POST /api/v1/map-match`, and is self-hostable.

That gives the fork a free blueprint and a free client, and it makes the real question
narrow: **whose matcher sits behind the contract.** Atlas re-sends your points to
Valhalla with one mode and returns what Valhalla said. Your engine decides what the
route *is* — trains on rails, stops as one dot, detailed watch GPS kept point for point,
holes routed only when the clock allows it, water and buildings from the basemap. On
your data that is not a marginal difference, and it is the reason the fork exists.

So: **take Freika's architecture, keep it byte-compatible with upstream, and put your
engine behind it.** The only upstream code we change on the hot path is one default
argument.

---

## 2. The shape of it

```
  phone ──POST──► Points::Intake ──► Tracks::RealtimeDebouncer (45 s)
                                            │
                                            ▼
                              Tracks::RealtimeGenerationJob
                                ├─ IncrementalGenerator → TrackBuilder ← ** hook 1 **
                                └─ enqueue_reverse_geocoding   ← geocoding, the pattern to copy
                                            │
                     Tracks::MapMatching::Enqueuer  (7 one-line hooks)
                          enabled? · demo? · digest · dedupe · claim
                                            │
                                            ▼
                              Tracks::MapMatchJob  (Sidekiq, queue `map_matching`)
                                            │
                              MapMatching::Input   (points + mode portions + digest)
                                            │
                              MapMatching::Processor
                                            │  provider client
                     ┌──────────────────────┴───────────────────────┐
                     ▼                                              ▼
        MapMatching::Atlas::Client                    MapMatching::Engine::Client
        (upstream, kept for compat)                   (new, speaks same contract)
                     │                                              │
                     ▼                                              ▼
              Atlas :8484                              mapmatch-engine :8480
                     │                                              │
                     └────────────► Valhalla /trace_attributes ◄────┘
                                                     + optional PMTiles basemap
                                            │
                              MapMatching::QualityPolicy
                                            │
                              MapMatching::Composer → MultiLineString
                                            │
                          tracks.matched_path + status + digest + data
                                            │
                    Tracks::DisplayPath ──► GeoJSON `geometry=display` / MVT / badges
```

Matched geometry is **display-only**. `points` and `tracks.original_path` stay
canonical; distance, speed, visits, stats, exports and the public API keep using the
recorded line. Nothing is rewritten, so the portal's archive/push/undo machinery stops
being part of the story.

---

## 3. Why a sidecar, not a Ruby port

The engine is ~17k lines of Python and it is good. Porting it is out of the question.
Calling it in-process is impossible. So it is a service — and that is exactly how
Photon already works in Dawarich: `config/initializers/geocoder.rb` reads
`PHOTON_API_HOST`, and if it's unset, geocoding is simply off.

The engine is also cheap to host: `pyproject.toml` says *"The engine
(`mapmatch.engine`) uses only the standard library"*. The FastAPI dependency belongs to
the portal, not the engine. So the sidecar is a ~50 MB image with no Python packages at
runtime — an order of magnitude lighter than Photon's JVM + index.

The alternative — patching `Tracks::TrackBuilder` directly — is what PR #3680
deliberately avoided, and it's why that PR is 82 files of careful indirection. We
inherit that indirection for free.

---

## 4. The contract

The engine must implement Atlas's `POST /api/v1/map-match` exactly, so that
`ATLAS_URL` can point at either service and the Ruby side never knows.

**Request** (superset of Atlas's schema):

```json
{
  "shape": [{"lat": 51.24, "lon": -0.57, "time": 1764547200, "accuracy": 8}],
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
    "keep_gaps": [[t0, t1]],
    "force_route": false
  }
}
```

`engine` is ignored by Atlas and honoured by us. The fork only sends it when the
configured provider advertises the capability (see `/version`), so pointing
`ATLAS_URL` at a real Atlas instance still works unmodified.

**Response** (Atlas-compatible, extra keys namespaced under `engine`):

```json
{
  "data": {
    "geometry": {"type": "MultiLineString", "coordinates": [[[lon, lat], ...]]},
    "summary": {"length": 4210.5, "elapsed": 612},
    "stats": {
      "matched": 182, "interpolated": 41, "unmatched": 3,
      "mean_distance_from_trace_point": 3.4,
      "p95_distance_from_trace_point": 11.2,
      "max_distance_from_trace_point": 44.0,
      "confidence_score": 0.93, "raw_score": 81.5
    },
    "engine": {
      "version": "2.12.1",
      "segments": [{"mode": "drive", "km": 4.21, "provenance": {"matched": 0.96, "filled": 0.04}}],
      "quality": {"gap_m": 2.1, "unsure_frac": 0.04, "unlinked_km": 0.0, "matched_frac": 0.96}
    }
  },
  "meta": {"timestamp": "2026-12-01T22:40:00Z", "upstream": {"valhalla": "3.x"}}
}
```

The `stats` mapping is honest, not decorative — it maps the engine's own
`quality()` onto Atlas's field names so upstream's `QualityPolicy` runs unchanged:

| Atlas stat | Engine source |
| --- | --- |
| `matched` | fixes landing on a snapped piece |
| `interpolated` | inserted vertices along snapped pieces |
| `unmatched` | `dropped` + fixes on `raw`/`straight` pieces |
| `mean_distance_from_trace_point` | `quality.p50` (distance from fix to line, ±90 s window) |
| `p95_distance_from_trace_point` | `quality.p95` |
| `max_distance_from_trace_point` | max of the same deviation list |
| `confidence_score` | `1 − quality.unsure_frac` |
| `raw_score` | `quality.gap_m` (area between recorded and drawn line ÷ length) |

`confidence_score` and `raw_score` are the only invented numbers, and `QualityPolicy`
v1 doesn't read them — it checks "geometry parses" and "matched > 0". That means **the
pipeline works before calibration**, and v2 can use `gap_m` / `unsure_frac` / a
deviation threshold straight away, because the engine reports real displacement rather
than Atlas's opaque `confidence_score`.

**No engine changes are required.** The adapter calls the existing entry point:

```python
match_trip(points, overrides=[{"t0": t0, "t1": t1, "mode": engine_mode}], options=engine_options)
```

Forcing the mode is right here: Dawarich already decided the mode per segment, and
`is_forced` makes the engine skip its own mode arbitration (`_choose_road`,
`_rail_wins`) while keeping everything else — costing profiles, unhooking, gap
handling, basemap checks, detail detection. The returned `segments[].pieces` become the
`MultiLineString` parts, preserving genuine discontinuities (unlinked stretches) with no
synthetic connectors.

---

## 5. Phase plan

### P0 — Fork and plumbing (1–2 days)

- Fork `Freika/dawarich` from **`dev`**, not `master` (dev is 44 ahead; the PR targets
  it, so merging it later means no rebase against a moved base). Branch
  `feat/mapmatch-engine`.
- `docker/docker-compose.yml`: add `mapmatch-engine` and a `valhalla` service; wire
  `MAPMATCH_URL`, `VALHALLA_URL`, `MAP_MATCHING_ENABLED=false`. You already have GB
  Valhalla tiles in the `dawarich_cleaner_valhalla` volume — reuse it, don't rebuild.
- Health-check both from the admin Instance settings page.

### P1 — The sidecar (3–5 days)

New repo layout in `dawarich-smart-mapmatch` (the engine repo stays the source of
truth):

```
mapmatch/service/
  __init__.py
  app.py        # stdlib http.server or FastAPI, single-worker uvicorn
  contract.py   # request/response validation, Atlas field names
  adapter.py    # portion -> match_trip -> geometry + stats   <-- the whole trick
  health.py     # /api/v1/health, /api/v1/version (capabilities: engine options)
Dockerfile.engine
```

- Endpoint `POST /api/v1/map-match`, plus `/api/v1/health` and `/api/v1/version`.
- Errors exactly as Atlas: 400 missing shape, 422 unmatchable, 429 busy
  (`Retry-After`), 502/503 upstream. Honour `MAP_MATCH_MAX_POINTS` (10,000) and
  `MAP_MATCH_CONCURRENCY` (4) with a semaphore, so upstream's client semantics hold.
- Capabilities in `/version` so the fork can decide whether to send `engine`.

### P2 — Port PR #3680 onto `dev` (3–5 days)

Take the PR branch (`feat/map-matching`, head `f641cbba73ab`) and resolve it onto
current `dev`. Most of it is **added** files; the conflicts are the small ones:
`app/models/track.rb`, `app/serializers/tracks/geojson_serializer.rb`,
`app/queries/tracks/vector_tile_query.rb`, `db/schema.rb`, `config/locales/*`.

Two migrations:
`add_map_matching_to_tracks` (`matched_path` MultiLineString/4326,
`map_matching_status` int, `map_matching_input_digest` string,
`map_matching_data` jsonb default `{}`, `map_matched_at`), and
`add_matched_path_index_to_tracks` (partial GiST, `algorithm: :concurrently`,
`disable_ddl_transaction!` — the PR gets this right, keep it).

Keep the PR's own specs — there are ~20 spec files and they encode the invariants
(stale digest can't publish, feature-off makes jobs no-op, default API stays original).

### P3 — Provider switch and render (2–3 days)

The entire divergence on the hot path:

```ruby
# app/services/map_matching/processor.rb  (upstream, one line changed)
def initialize(input, client: Provider.client)   # was: Atlas::Client.new
```

New files only:

```ruby
app/services/map_matching/provider.rb          # :atlas or :engine from InstanceSettings
app/services/map_matching/engine/client.rb     # .version, .map_match(shape:, mode:, engine:)
app/services/map_matching/engine/endpoint.rb   # URL validation, pinned resolution
app/services/map_matching/engine/connection_test.rb
```

`Engine::Client` mirrors `Atlas::Client`'s interface and error classes
(`InvalidRequest` terminal, 429 retryable with `Retry-After`, 502/503/connection
transient). `Processor` never learns which one it has.

Rendering comes free from the PR: `Tracks::DisplayPath` with
`VARIANTS = %w[original display matched compare]`, `geometry=` on the tracks API,
MVT branching between indexed `matched_path` and `original_path` predicates (never a
`COALESCE`), tile-epoch bumps on publication change, and the selected-track badges.

### P4 — Live on ingest (1–2 days)

Add the seven one-line hooks (PR already has them):

`track_builder.rb` `create_track_from_points`, `recalculator.rb`, `reprocessor.rb`,
`merger.rb`, `boundary_detector.rb`, `segment_editor.rb`,
`transportation_modes/reclassify_track_job.rb`.

Each is `Tracks::MapMatching::Enqueuer.call(track)`. That is the whole "built into the
track-building algorithm" requirement — every path that produces or changes a track
re-requests a match.

### P5 — Per-route settings (4–6 days)

This is the part the RFC calls a non-goal, and the part you actually want.

**Schema** (two columns):

```ruby
add_column :tracks, :map_matching_settings, :jsonb, null: false, default: {}
add_column :track_segments, :match_override, :integer   # 0 auto, 1 force-match, 2 keep-as-recorded
```

**Four levels of settings, each one overriding the last:**

| Level | Where | Examples |
| --- | --- | --- |
| Instance | `InstanceSettings` + env (`MAPMATCH_URL`, `MAP_MATCHING_ENABLED`) | provider, global on/off, concurrency |
| User | `users.settings` jsonb via `Users::SafeSettings` | default strength, whether detailed GPS is kept, which modes get matched |
| Track | new `tracks.map_matching_settings` | per-route strength, route/keep each gap, snap this recorded route anyway |
| Segment | existing `track_segments.transportation_mode` + `corrected_at` + new `match_override` | "this leg was a train", "leave this bit alone" |

`track_segments` already gives you per-route mode editing — `Tracks::SegmentEditor`
with `apply_override`/`reset_to_auto`, and the existing legs UI. Your engine's mode set
maps onto it: `walk→pedestrian`, `cycle→bicycle`, `drive→auto`, `train→rail`,
`stay→stationary (kept as recorded)`.

**Digest discipline:** `map_matching_settings` and segment modes/settings must be part
of the fingerprint payload, so changing a setting re-matches and changing nothing
doesn't. That is what makes the UI feel instant and keeps the queue empty.

**UI** (Turbo + Stimulus + daisyUI, matching Dawarich): extend
`app/views/map/timeline_feeds/_track_info.html.erb` with a "Route matching" block —
status badge, `Original / Matched / Compare` switch, and a collapsed panel with the
three settings that matter (detail level, gaps, modes) plus **Re-match**. Reuse
`app/views/tracks/segments/_leg_mode.html.erb` for per-leg mode. No new page, no
parallel app.

### P6 — Backfill (2–3 days)

`Tracks::MapMatching::BackfillJob` — per-day, resumable, low concurrency, reusing
`Tracks::BackfillScheduler` conventions, plus an admin "Match my history" button with a
progress counter. Required: you have years of tracks and the RFC explicitly skips this.

### P7 — Shadow then live (2–4 days)

Flipper `map_matching_shadow_mode`: store `matched_path` and diagnostics, keep drawing
`original_path`. Precisely what shadow mode is for — compare your engine against the
recorded line on real tracks before anyone sees it. Then set the first calibrated
`QualityPolicy` thresholds and flip.

**Total: ~3–4 focused weeks.** P0–P4 is a working, useful system (~2 weeks).

---

## 6. What "immediately" actually means

Track building is debounced 45 s after a burst of points settles
(`Tracks::RealtimeDebouncer`, Redis key `track_realtime:user:<id>`). So the sequence on
each burst is: points land → 45 s quiet → track created/extended → enqueuer → match job
→ `matched_path` written → map broadcast. **The line is matched within a minute or two
of you stopping**, and it updates again as the track grows. That is the same
"immediate" as Photon: geocoding runs in the same job, on the same rhythm.

Two things to get right so it doesn't become a storm:

1. **The digest guard already coalesces for free.** If a track grows while a match is
   in flight, the new digest wins and the older job exits without publishing. So
   enqueue on every change and let that mechanism do the work. Upstream's
   `live_claim?` / `STALE_CLAIM_AFTER` handle the in-flight case.
2. **Delay matches for tracks that are probably still growing.** Enqueue with
   `set(wait: 3.minutes)` when `track.end_at > 10.minutes.ago`. Growth changes the
   digest, so the delayed job exits and the newest claim schedules the next attempt —
   the last burst is the one that matches. No new invariants, no new state.

Cost check: a three-hour drive at one fix per 30 s is 360 points; `/trace_attributes`
over 360 points is a few hundred milliseconds. Re-matching a growing track per burst is
fine. The 10,000-point `MAX_POINTS` cap is the real ceiling (≈2.8 h of 1 Hz watch data);
those tracks are usually left as recorded anyway. Chunking is P8+, not now.

---

## 7. Failure behaviour

Every failure is invisible and non-destructive:

| Condition | Result |
| --- | --- |
| `MAP_MATCHING_ENABLED=false` or no URL | no enqueue, no columns touched, original drawn |
| Engine down / timeout | job retries (5 attempts, exponential), track shows original meanwhile |
| 400/422 for a portion | that portion keeps its recorded geometry; track becomes `partial` |
| No eligible portions (walk-free, all stationary) | `skipped`, nothing drawn twice |
| Digest moved mid-request | result discarded, newer job wins |
| User edits a leg | `SegmentEditor` re-enqueues, digest changes, re-match |
| Feature switched off | whole map returns to original immediately; stored paths stay for later |

Nothing here can stop a track from displaying, which is the property that matters.

---

## 8. Where the fork deliberately leaves the RFC behind

Upstream's RFC lists these as non-goals. Each one is something your engine already
does, so they become the fork's feature list — and each is additive, never a rewrite:

| RFC non-goal | Fork position | Why |
| --- | --- | --- |
| Match rail segments | **Yes** — `train → rail`, engine's railway network for GB | trains drawn as straight spokes are the worst artefact in the data |
| User/per-route preferences | **Yes** — four-level settings + per-segment overrides | your explicit requirement |
| Automatic backfill | **Yes** — admin-triggered resumable job | years of history |
| Bundle the matcher in Compose | **Yes** — `mapmatch-engine` + Valhalla | self-hosting is the point |
| No advanced Valhalla tuning | **Partly** — expose three settings, not the full Valhalla surface | "strength / gaps / detail" is understandable; costing options are not |

Everything else in the RFC — original-canonical, display-only, async, digest-guarded,
shadow mode, versioned quality policy, original-only surfaces — the fork keeps exactly
as written. That is what keeps it feeling like Dawarich rather than a bolted-on app.

**Keep `ATLAS_URL` working.** A self-hoster who wants real Atlas, or who wants to A/B
the two, should only have to change a URL. That costs us one factory class.

---

## 9. Risks

| Risk | Impact | Mitigation |
| --- | --- | --- |
| PR #3680 never merges / is rewritten | fork carries 82 files of drift | our divergence is one line + new files; rebasing is cheap. If it merges, we drop our copy |
| Upstream `dev` churn in `track.rb` / tile query | conflict pain on rebase | all hook sites are one-liners; keep them in a `git rerere`-friendly block |
| GB Valhalla tile build (2.06 GiB PBF, ~35–40 GB with the rest of an Atlas stack; budget 8–16 GB RAM, 30–60 min) | a heavy first install | you already have tiles in `dawarich_cleaner_valhalla`; document the build, don't automate it |
| Engine and Dawarich disagree on mode | two labels for one leg | Dawarich stays authoritative; the engine may only *suggest* a mode change (P8), never silently relabel |
| 10,000-point cap | very long detailed tracks unmatched | `partial` fallback to recorded (correct anyway) + chunking later |
| AGPL-3.0 on the fork | if you publish the instance | self-hosting is fine; the engine repo has **no licence** — add AGPL-3.0 to it if you ever distribute the bundle, since you own both sides |
| Portal and fork both writing | points rewritten by the portal, matched_path by the fork — they'll disagree | after P7, set the portal to `PUSH_DRY_RUN=1` and keep it read-only; the fork makes its push/undo redundant |
| Matching on every merge/recalculate | queue spikes on a big recalculate | dedicated `map_matching` queue + `MAP_MATCHING_CONCURRENCY` (default 2), already in the PR |

---

## 10. Tests

- **Contract tests are the load-bearing ones.** A shared fixture set (GPX in → expected
  geometry + stats out) run twice: as Python `pytest` against `mapmatch/service`, and as
  RSpec against `Engine::Client` with the response stubbed. That is what stops the two
  halves drifting.
- Keep the PR's ~20 spec files green as the invariant suite (stale digest, feature off,
  original-canonical, tile branch).
- Add: per-track settings change → digest changes → job runs; setting unchanged → no
  job; `match_override` honoured; backfill resumable; engine 429 → retry with
  `Retry-After`; engine 422 → `partial` not `failed`.
- System test: points in → track → matched geometry visible in the map within a minute
  (with a fake engine on a fixed response).
- Engine side: `tests/test_engine.py` already covers matching quality; add
  `test_service.py` for the contract, not the matcher.

---

## 11. Decisions I'd like from you

1. **Fork base: `dev` or a release tag?** I recommend `dev` (that's where #3680 lives,
   and it's the branch the maintainer integrates into). Release-tag base is more stable
   but guarantees a rebase later.
2. **Atlas as a switchable second provider, or engine-only?** ~1 day of work to keep
   both. I'd keep both: it makes the fork upstream-shaped and gives you a comparison
   baseline.
3. **Does the portal stay?** My view: keep it as the historical review/diagnostics tool
   during P0–P6, then retire its push UI and keep only the engine. Two UIs on one
   dataset is the "clunky" you want to avoid.
4. **Rail matching in v1 or v2?** It needs the GB railway network bundled in the
   engine image (already built, `data/rail_shapes.json.gz`). Cheap to add, but it's the
   first thing that makes the engine diverge from Valhalla's answer, so I'd ship it
   behind its own setting.

---

## 12. Not in this plan

Trips, Replay, Posters, shared maps, speed-coloured tiles and imports stay on recorded
geometry — the RFC is right about that, and changing it later is a separate decision.
Per-segment matched geometry (so the editor can show which leg was snapped where) is a
nice v2 addition: `track_segments.matched_path`, nullable, driven by the per-segment
diagnostics the engine already returns.
