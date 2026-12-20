# Changes

## 2.14.1

The map matcher catches up with the engine fixes made while using it every day, and a hike is one route.

- **Engine 2.13.9.** A ride keeps the walking join at its stop, and a car's road join is held to the same 2x + 50 m, so
  stop links stop going round the block. A short drive gap takes the walking or bike route only when every way under it
  is one a car may use (`valhalla.car_ways`); otherwise the recorded fix stays. Routes are judged at the pace of the
  mode they were asked for, so a slow stretch of motorway traffic with a silent phone is a car, not a ride.
  New tests cover each.
- **A hike is one route.** In Trace, a stop wholly inside one Garmin hiking activity, with at least 20 min of the
  activity before and after it, is a pause on the way, not a visit (layers v14). A silence inside a pause (the watch
  paused at the summit) no longer splits the trip. Stops inside rides and walks stay visits.

## 2.14.0

A redesign of the Trace app, and accounts in place of the shared password.

- **Design.** One language across every page: warm paper surfaces, ink as the interactive colour, a hairline between
  rows instead of nested cards and shadows, and colour kept for meaning. The travel palette is the one the old
  mapmatch portal used, defined once as `--m-*` in `web/theme.css`: walking orange, cycling green, driving blue, train
  violet, stopped grey, kept-GPS red. A line, a chip and a chart bar that both mean "cycling" are now the same green.
- **Navigation.** Map, Trips, Insights, Places, then Matching, set apart because it is a work surface. Points, notes and
  import / export moved into the account menu. A drawer on phones, a help dialog, and `?theme=light|dark` for links.
- **Accounts and a household.** `server/trace/accounts.py` (new) holds scrypt password hashes, server-side sessions
  (the cookie carries a random token, the database only its SHA-256), per-device revoke, sign out everywhere, roles
  (owner, member, viewer), and a household with single-use invite codes and a per-member sharing preference
  (everything, stays and trips only, nothing) with an optional expiry. `auth.py` is rewritten around it and keeps the
  old path: with `TRACE_PASSWORD` and no account, sign in with the password and the page offers to claim the server as
  the owner account. Sessions for other devices, and every account route, are under `/api/auth`.
- **Sign-in page.** One page that shapes itself: first-run setup, email and password, the legacy password then the
  claim, or join a household from an `?invite=` link.
- **Map.** All time is a switch inside the period panel rather than a button beside the date. The floating legend is
  gone: the colour key lives in the panel and the day's mode chips carry the colour. The Layers tab is a list of
  switches, each with a sentence saying what it draws. On a phone the period control is one bar across the top and
  the tools are one row under it, so nothing overlaps the map anymore.
- **Map matcher.** Clicking a journey opens an inspector built around the part that is wrong: a route ribbon of the
  recorded fixes and the matched pieces (coloured by mode, holes hatched) that you drag across to select a stretch or
  click to select a piece, on the ribbon or on the map. What you can do depends on what is selected, the deep
  controls sit behind one disclosure, and undo is always one click. The map draws the recording first: a solid ink
  line through the kept fixes with the fixes as the loud points, and the engine's route as a thin line under it, so
  the two can be compared. A fix can be dragged to where it really was (an append-only `fix_move` edit the engine
  applies; the raw row is untouched). Every edit matches that journey in the request and redraws immediately; the
  background pass is only the fallback when the engine fails or is slow.
- **Settings.** Nine sections instead of five thin tabs, each reporting what the server is doing: Account, Household,
  Devices, Integrations (Valhalla and Photon with a live reachability check, basemap, time zone, public URL), Matching
  (engine version and the defaults that decide how journeys are matched), Jobs (background pass, last result, next run,
  and the long actions with progress), Data, Map and About. Values set by the environment say so rather than offering
  an input that would do nothing.
## 2.13.8

A straight line through buildings is not drawn, for a drive as well as for a walk or a ride, and the Trace
deployment now gives the engine the basemap, so the building, water and bridge checks are on.

- **`assemble.unlink`.** With a basemap, a two-point straight or join piece of a drive that runs through buildings is
  marked `unlinked` like the walk and cycle ones, so the map shows a gap instead of a line through a house. A kept GPS
  line is cut at a step the basemap blocks for every mode; before, only walk and cycle were.
- **Deployment.** `MAPMATCH_GROUND_PMTILES=/data/basemap.pmtiles` in stack 47: the engine knows water, buildings and
  bridges. Without it every answer is "no".
- Tests: 1 new (a drive straight through a building is not drawn).

## 2.13.7

A drive gap is never drawn as a walk or cycle way, and a drive gap with no car way is not drawn at all. Engine 2.13.0
stopped a drive being matched on footpaths, but the gap filler still tried the pedestrian route for a short drive gap
(a car route sent round the block by a one-way made the walk the only one that fitted) and then drew it as a drive.
At Southway to Beckingham Road, Guildford, 2026-09-22 a 50 s, 106 m drive gap went down the footway; a lot of the
first-point gaps did the same.

- **`fill.fill`.** A drive's short gap no longer gets the pedestrian fallback; only a ride keeps it. The car route is
  tried first and judged on its own.
- **`fill._any_route`.** A long drive gap is routed by the car profile only. When the car way does not fit, the gap
  is left unconnected instead of borrowing a footway or cycleway.
- **`assemble._filled`.** A drive gap that comes back `straight` (no car way at all) is marked `unlinked`, so the map
  shows a gap instead of a straight line through houses. It still counts in the distance.
- Tests: 2 new (a slow drive gap asks only for `auto`; a drive straight gap is not drawn).
- Tests: 1 new (a slow drive gap asks only for `auto`).

## 2.13.4

Stop links follow the trip's own roads. A trip's line was joined to the dot of the stay either side by a walking
route whatever the trip was (2.13.3). On a drive that could be a footpath between two roads: at Beckingham Road to
Southway, Guildford, 2026-12-07, a 350 m stop link went along an informal `highway=footway` crossing that a car
cannot use, so the line cut through what is not a walkway on the ground.

- **`api._to_stops`.** A drive's stop link is now joined by an auto route and a ride's by a bicycle one, at any
  distance, with a road detour's ratio (3x the straight distance + 100 m). Only a walk uses the footpaths. This is
  engine 2.13.0's rule ("a car is never routed on footpaths") applied to the stop links, which had gone around it
  since 2.13.3. The straight step remains when no road route fits. The join is still `kind: "join"`, `link: "stop"`.
- Tests: 2 new (a long drive stop link is routed on the road; a short one is still on foot).

## 2.13.3

Walks drawn where the GPS says they went, lines that reach the places they start and end at, and open ground crossed
instead of gone round. Every rule below was checked on a real history (every journey re-matched on a copy, before and
after); the tests are synthetic.

- **Heading check (`clean._sideways`).** A phone's speed and heading come from Doppler and are not thrown by
  reflections the way its position is. Between two good fixes 12-75 s either side, the way walked is reckoned from
  speed x heading (the closure error spread over the time); a fix more than max(15 m, 2x accuracy) to the side of
  that, at right angles to its own heading, is left out (`_drop: "course"`). Walking pace only (2.5 m/s and under,
  steps 22 s and under): on rides a watch's own track put the fixes it would have dropped within 3-7 m of the watch.
  Needs a heading on the fix (`course`); without one nothing changes.
- **Detour check (`api._undetour`, walks).** After matching, a stretch of 20-120 s whose line is longer than the walk
  could cover (1.5x the usual pace, 8.5 km/h at least) and more than 1.25x the straight hop + 20 m is matched again
  with 1-3 of its fixes left out; the fewest that give a line that fits go (`_drop: "detour"`). Only loops that
  would be drawn; the fixes kept must stay as close to the new line as before.
- **Arriving is not "inside" (`clean._settle`).** Fixes up to the last 3 moving fixes that walk the way they point
  are kept; only what comes after is the stop. A fix whose own heading agrees with the step it made, at 0.5 m/s or
  more, counts as walking even when the phone's speed reads low (`clean._last_moving`).
- **One step through a building (`assemble._filled`).** A blocked step drops the fix that causes it, not the whole
  stretch; failing that, the fixes are drawn as recorded instead of a straight line.
- **A stop where the walk turns back stays a stop (`modes._turns_back`).** When the walk leaves a pause back the way
  it came, the map has no U-turn there and the line went round the block; now it is kept as a stop.
- **Stops (`options["stops"]`, `api._to_stops`).** The caller can give the dots of the stays a trip leaves and reaches
  (`{"start": [lat, lon], "end": [lat, lon]}`). When the line starts or ends 15-400 m from one, it is joined to it by
  a walking route (at most 2x the straight distance + 50 m, round water as the dry pass does), else a straight step
  when nothing is in the way, else nothing. Kind "join", `link: "stop"`. The dot's own building does not block the
  way out of it (`api._out_of`). Not for trains or flights.
- **Fixes that could not have been reached from the stop (`api._reachable`, `_drop: "across"`).** In the first (last)
  5 min of a trip, a fix whose straight line from the stop crosses water, and whose dry way is more than a walk could
  cover since leaving and more than 4x the straight line + 100 m, is set aside, but only when a later fix can be
  reached and 10 are left to draw.
- **Fixes on water by a quay are moved onto it (`clean._afloat`).** A fix the basemap puts on water within 30 m of dry
  ground is moved to the nearest dry point on the walk's side (`_shore` keeps where it was); only fixes further out
  are dropped.
- **Round water on the recorded fixes (`dry._walkable`).** When no mapped way gets round water (a plaza with a
  fountain pool) and the recorded fixes go round it on dry ground, through no building, the line is those fixes
  (`water: "recorded"`), not a straight line over the water left unconnected.
- **Open ground is crossed (`fill._open_step`).** Squares, plazas and quay yards have no mapped way across, so every
  route went round them. For a hop up to 300 m: the router's way with one straight step across open ground cutting
  out its loop, or the straight hop (up to 150 m); never through a building or over water; a straight metre costs
  1.5 mapped ones. On the real history: straight pieces 42 -> 4, breaks 148 -> 130, none worse.
- Tests: 15 new, synthetic.

Trace in this release: the **Map matcher** page (replaces the Match page), stop and visit rules (a short stop on the
way is part of the trip; a new spot needs 20 min to be a visit; inside an activity only a still stop is a stay; a
stay's dot is where the time was spent), GPS-restart junk left out of the track, leg distance and top speed on good
fixes, phone-only journeys matched, and the Notes, Hexagons, Fog of war and Scratch map layers on the map; slow
results (Insights, all-time heat and countries) are kept per data version.

## 2.13.2

Nothing the engine draws runs over water, except on a bridge or through a tunnel. OpenStreetMap maps floating
pontoons as footways and steps, so a walk round the head of a dock could be matched or routed straight across it.

- **New pass, `engine/dry.py`, after the trip is assembled.** Every line the engine made up (matched, routed, or a
  plain line between two fixes; walk, cycle and drive; not train lines, not GPS kept as recorded, not a gap the user
  keeps) is measured against the basemap's water. A crossing is a stretch more than 3 m out from the bank
  (`ground.EDGE_M`: paths along a river bank are drawn a metre or two inside it) and more than 8 m long in all
  (`dry.WET_ALLOW_M`; on a real history of about 600 trips, bank paths reached 4 m beyond the edge and every pontoon
  crossing 11.6 m or more). Near crossings (40 m) count as one. Bridges and tunnels are not water (`ground.wet`).
- **What happens to a crossing:** the stretch from 15 m before it to 15 m after it is routed again with the ways under
  the wet stretch ruled out (`exclude_polygons`, a 6 m strip, up to three tries), through the dry fixes in between,
  and judged like any other route (`fill._plausible`). A dry route that fits replaces the stretch (`water:
  "rerouted"`). Failing that, a short hop with dry ground straight across is drawn as a plain line (`water:
  "joined"`); otherwise the stretch is left unconnected (`unlinked`, `water: "unlinked"`): not drawn, still counted
  as distance. Only the stretch goes: the dry line either side stays.
- `ground.wet_runs()`, `ground.afloat()`; `valhalla.route(avoid=)`.
- Checked on that history (before/after, nightly sweep): 6 trips change, sweep verdicts the same, no errors;
  engine-drawn line over water (more than 3 m out) went from 114 m in 7 trips to 8 m in 1 (a bank path).
- Tests: 5 new, synthetic (a made-up dock and bridge).

## 2.13.1

2.13.0 merged onto 2.12.11 (2.12.1 + 2.12.2 to 2.12.11). Each 2.13.0 rule was checked on a real history: every
trip re-matched on a copy, before and after, judged by the sweep and by the device activities recorded alongside.

- **Kept as ours: a trip runs from the stay it leaves to the stay it reaches** (2.12.7). 2.13.0 does the same thing
  in its own way; its three tests pass on 2.12.7's code. Its 300 s / 500 m bound on the edge fix is not taken:
  on a logger writing a fix a minute, many first and last steps are over 500 m (up to several hundred metres more).
  2.12.7 added those edges so that Dawarich would stop drawing them as straight lines.
- **Taken: a car's route that goes round the block is kept.** "Way round" now marks a bad anchor only on foot or by
  bike. A car's stop is no longer reached by cutting through buildings (sweep FAIL -> ok), and an off-road stretch
  of tens of metres disappears.
- **Taken: when two profiles fit equally, the roads decide** (road-class tie-break). Neutral on this data.
- **Not taken: no walking-profile fallback.** 2.13.0 removed it for every mode, bikes included. Without it a short
  gap with no car or bike route is drawn straight through the houses: on a real history many trips lost routed
  stretches (one lost 1.5 km of route, another newly failed the sweep). The fallback stays, after the mode's own
  route. A car going round the block keeps its own route (above).
- **Not taken: an over-speed interval relabels to the next mode up** (`modes._impossible_steps`, kept but not
  called). On 1 Hz tracks single GPS intervals pass 16 / 50 km/h all the time: many trips were cut into dozens of
  2-fix cycle/drive bits, rides and hikes with a device record gained drive, and some trips newly failed the sweep.
- **Not taken: a road speed held for a minute, or one Doppler reading backed by the ground, proves a car**
  (`modes.holds_driving_speed`, `device_peak_kmh`, kept but not used). On a real history the only trip it changed
  was a mountain-bike ride whose 2.8 km descent became a drive.
- **Not taken: the side-step rule bounded at 300 m.** On a real history it changed one trip: one stray fix
  near a stop was kept, and the stop became a 0.7 km walk out to it.
- Tests: 2.13.0's tests are kept, except the two for rules not taken. Those two are now tests of what happens
  instead, plus two new ones (a fast descent stays a ride; a short car gap takes the walking route).

## 2.13.0

Found by looking at one week of real trips on the map: a corner the line never
reached, a drive drawn as a ride, a gap that cut through a housing estate, and a
turn-round up a side road thrown away as a bad fix.

- **A trip ends where you stopped.** The last stretch of a trip is usually a
  stop, and a stop's fixes were cut out of the trip entirely: the line ended at
  the last fix while still moving and the recorded points on the corner belonged
  to no trip, so they read as ones the matcher had missed — before matching as
  well as after. The first fix of the stop that closes a trip is now its last
  position, and the next trip leaves from the last fix of that same stop, so the
  two lines meet at the corner. Taken only when the stop began within 300
  seconds and 500 m of the trip's end; a trip still has to qualify on its moving
  fixes, so a boundary fix cannot turn jitter into a trip.
- **A stretch no walk could cover is not a walk.** A 507 m step in 42 seconds
  inside a walk segment was refused as a walking route, then hidden: a trip with
  a hole in it and a note that it could not be routed, when a car had simply
  driven it. Any interval that beats its mode's own speed limit relabels that
  stretch to the next mode up, so the gap is filled by something that could have
  covered it.
- **A drive is never routed on footpaths.** When a car's route went round the
  block, the walking profile was tried as a substitute, on the assumption that
  it follows the same streets. It does not: it cut through a housing estate on
  footpaths, which is no route a car can take. A car is now only ever given a
  car route.
- **A car's detour round the block is kept.** Rejecting a route several times
  the hop is right on foot and by bike — the anchor is usually wrong — but a car
  sent round by a one-way or a dual carriageway is being sent the legal way.
  Rejecting it only bought a straight line through the houses.
- **A long excursion is a journey, not a bad fix.** A receiver's excursion is
  bounded: tens of metres, and back to where it was. The side-step rule had no
  upper bound, so a genuine 564 m turn-round up a side road and back in 77
  seconds was thrown away as a spike, and the corner was cut instead of
  following the road. Excursions adding more than 300 m of path are now kept.
- **A hold road speed proves a car, at any sampling rate.** Speed shares are
  computed from a smoothed series, and a fix every 34 seconds smears an
  ordinary town drive down to cycling speed. Sustained speed (60 s above
  40 km/h) and one Doppler reading backed by the ground covered either side
  (50 km/h, ignoring the first and last fix, which often carry the speed of
  whatever came before) both settle it — a bike cannot fake either.
- **When two profiles fit equally, the roads decide.** A line through a
  cycleway or a footpath is not the car's. On ordinary streets both land on the
  same roads, so this only breaks near-ties.

## 2.12.11

A trip's first fix (the stay's last fix, since 2.12.7) was labelled train when the walk to the station was short.

- **A window cut short by the end of the fixes cannot pull a fix onto the rail.** `modes.near_rail` smooths over 5
  fixes; at the start or end of a trip the window is only 3, so one fix off the rail followed by two on it counted as
  on the rail. Only a full window now decides (a 3-fix walk from the stay to the platform was drawn as
  hundreds of metres of train off the line).
- **A slow walk is not merged into an adjacent train.** A walk run shorter than a run may be (under 4 fixes or 90 s)
  was folded into the neighbouring train. A run that is a walk below 10 km/h now stays a walk: it is the way to or
  from the platform.

## 2.12.10

Two more straight lines Dawarich drew inside pushed trips.

- **A move between two stops is a move.** The way from one stop to the next was kept in the second stop's segment
  and went out as part of the stop, so the push left the recorded fixes along it and Dawarich joined them straight
  (280 m in one case). The seam now carries its own mode (walk, or drive when long) and is written like any moving line.
- **No step inside a stop is longer than a jump.** A stop's fixes were tested only against its centre, so two fixes
  76 m one side and 119 m the other each passed and Dawarich drew the 192 m between them (192 m in one case). Of two fixes of
  one stop a jump apart, the one further out is now written at the centre too.

## 2.12.9

Two kinds of straight line still drawn in Dawarich where the portal shows none.

- **A wide stop starts where you stood, not on the way in.** The finders for wide stops (a dwell, milling round a shop)
  grow a stop from its first fix, and their running centre follows you in: riding into a stop, the stop began 150 to
  200 m short of it, the last half-minute of the ride went into the stop, and the line jumped straight to the stop's
  dot and back (seen on two trips). A wide stop's edges are now judged like any stay's (50 m of its centre, more for a
  fix the phone was unsure of); the fixes inside keep their wider wander.
- **A stretch of written points is one line, on the device that recorded it.** Point by point, a fix with no device fell
  back to the trip's commonest device, so a phone walk between two bike-computer rides went on the GPX line and was drawn
  straight across beside the phone's own; and where two loggers wrote a fix a minute side by side, the points alternated
  between them and each line jumped 1 to 3 km. Each stretch between fixes that stay as recorded is now one line, split
  only where another device has 3 or more fixes of its own; no device is a device like any other.

## 2.12.8

Valhalla was killed for running out of memory in the middle of a re-match, and the trips matched while it restarted came
back as raw GPS with straight seams; six of them were pushed.

- **Valhalla not answering is an outage, not an answer.** Refused, reset or timed-out requests raise `ValhallaDown`,
  which no "no road fits, keep the GPS" fallback catches. The trip's match fails, its last result stays (nothing new to
  push), and it stays due so the next run matches it again. The API answers 503.

## 2.12.7

Where a trip met a long stop, the step between the last moving fix and the stop was in no trip, so it was never matched
and Dawarich drew it as a straight line. With a phone logging every second that step is a few metres; with a logger
writing a fix a minute it was 170 to 640 m (several pushed trips).

- **A trip runs from the stay it leaves to the stay it reaches.** It takes the stay's last fix at its start and the next
  stay's first fix at its end, under the same gap and jump limits as any other step, so the way out of the door is
  matched like the rest. Only a trip that is one by its own moving fixes gets them; they never make a trip alone.
- **Settled trips are context when the portal splits what follows them**, so a stay that starts at a settled trip's
  last fix is still seen whole (left out, a stay just over the limit fell under it and became the start of a trip).
- **`trips.extend_edges`** brings trips settled before 2.12.7 to the same rule, once: only where the split of a trip's
  surroundings is the same trip with one fix more at either end, never across a neighbouring trip, never a locked trip.

## 2.12.6

An hour spent wandering about a park was drawn as a made-up route between its two ends.

- **Ambling is kept, not judged as scatter.** Where no path fits the fixes, the GPS is kept, unless it zigzags: a line
  far longer than the way it went is taken for scatter and replaced by the route a walker had time for. An hour on the
  grass is that long too, but slow even at its full length. Kept GPS that works out at under 0.6 of the stretch's usual
  pace is now the record. A zigzag at walking pace is still scatter.
- **A pause counts as one point** when the kept line's length is judged: the phone's jitter while you sat still is not
  distance walked.

Measured on a real history: a few holes were long enough to be judged as zigzags. The two in a park walk are now kept as
recorded; the third, a real zigzag at walking pace, is unchanged.

## 2.12.5

Dawarich drew lines the portal does not show ("so many random lines all over that aren't in mapmatcher").

- **Written points take the device of the fixes around them.** Dawarich draws one line per device, and every imported GPX
  file is a device of its own. The matched points all went on the trip's commonest device, so in many pushed trips they
  made a second line joining the few matched points of the other stretches straight across the trip.
- **The line wins where it says where you were.** A run of recorded fixes the line passes far from at their moment was kept
  beside the line, and Dawarich zigzagged between the two. They are now replaced, like every other fix the line covers.
  (A stretch the line crosses in one step, coarser than the recording, still keeps the recording.)
- **A stop's jumps are written at the stop.** A phone left still can report positions hundreds of metres out and back every
  few seconds; kept as recorded, Dawarich drew a fan of straight lines from one place. A stop's fix more than 150 m from its
  centre is written at the centre at the same second, so no moment is left empty.

Measured on the pushed trips of a real history, drawn per device the way Dawarich draws: straight joins over 150 m
under 5 min apart fell to a fifth; the guard passes every trip.

## 2.12.4

Found from the trips the push refused for speeds nobody could travel.

- **The steps into and out of a stop take their time from the stop.** The phone records little while you stand still, so the
  first fix away from a stop is often 100 m from its dot a second or two after the stop's last fix. The seam between them ran
  at 30 to 80 km/h on foot. It now takes the time it needs at the mode's usual pace, and the stop ends (or starts) that much
  earlier (or later), never by more than half the stop.
- **A fast seam beside a train is more of the train.** Over 300 m (was 1.5 km) and faster than 12 km/h, the seam between a
  train part and the walk after it is the train arriving, drawn along the rails and labelled as the train.
- **Recorded fixes left unjoined do not stop a push.** A straight piece is two recorded fixes the matcher did not join (a GPS
  jump, a hole); they are in Dawarich as recorded already, so the speed check judges only what the matcher made up.

## 2.12.2

Found by sweeping every trip against the rules and by auditing what a push had written to Dawarich.

- **GPS jumps are not drawn.** Kept GPS is cut where two fixes are 1 km or more apart and the speed between them is more than
  twice what the mode can do (a 28 km jump in 80 s abroad, where there is no map to catch it, was drawn as a straight line).
  The cut goes to the gap filler like any other; if nothing fits it is left unconnected.
- **One-fix spikes are dropped.** A kept fix that goes out and back (neighbours near each other, the two legs 20 m or more)
  faster than 1.5 times the mode's top speed is not a place anyone was.
- **A train never leaves the rails.** The first kilometre out of a station was drawn along a road inside a train part: the rails
  found nothing, and the gap filler tried every other mode. A hole in a train part, and the seam beside one, is now left as a gap
  (or kept GPS), never routed by foot, bike or car.
- **Pinned times cannot make a stretch impossibly fast.** A fix that pins a time on a routed line is dropped when it would
  make the stretch up to the next pin faster than the mode can go; time is spread by distance over the real gap.
- **A push never replaces a trip's original points when nothing changed** (trips kept as recorded are skipped by the push itself,
  not only by the list of what is waiting).
- **Pushed points carry altitude, speed and battery.** A kept point takes them from the recorded fix of that moment; a matched
  or filled point gets altitude interpolated in time between the fixes either side, the speed of its step, and the battery of the
  nearest fix. The archive keeps `battery` (schema 12).
- **A line nobody could travel is not pushed.** Measured over at least 10 s, a stretch faster than 25 km/h on foot, 80 by bike,
  250 by car or 312 by train stops the push of that trip with a plain message; nothing is written.
- **Automatic pushes leave nearly-unchanged trips alone.** A trip whose match is 95% or more its own recorded GPS and was never pushed
  is not in the list auto push and Push all work from; Push pressed on that trip itself still works.
- Points the portal writes carry the Wi-Fi name `mapmatch` (the `ssid`). That is a contract other tools may rely on to tell the
  portal's points from recorded ones; it is unchanged.

## 2.12.1

Six trips flagged "need a look" after 2.12.0, each traced to a rule:

- **The last steps to a stop.** A stop is a dot in the middle of where you
  stood about, so the seam to it (up to 150 m) is not judged by the clock:
  the path there when it is about as long as the seam, else the plain line.
  It was a "too fast" straight line, counted as doubt.
- **The router may start from any way within 30 m** of a hole's ends when the
  nearest one gives a route that is too long or goes round: the nearest can be
  a pontoon, or the far carriageway.
- **A hole that cannot go straight** (the basemap shows water or buildings in
  the way) may take a longer path when there was time to walk it.
- **"Points far from the line"** counts the fixes the line claims to follow:
  not those set aside as scatter, nor those inside a stretch left unconnected
  or drawn as a plain line (that doubt is counted once, as unsure).

## 2.12.0

- **The engine can read the basemap** (`MAPMATCH_GROUND_PMTILES`, the same
  Protomaps PMTiles file the portal can draw offline; `mapmatch/engine/ground.py`,
  pure Python). It answers three questions the road network cannot: is this
  point on water, is it under a roof, and does a straight line between two
  points cross water or run through buildings. Without the file nothing changes.
- With it: fixes on water are dropped unless a run of them travels (a ferry);
  positions matched to a "footway" that is on water (a floating pontoon) are
  not trusted; a trip that ends under a roof stops at the first fix inside when
  nothing after it gets further than a room away; kept GPS that stays under one
  roof for twenty seconds is taken out; a straight step of 25 m or more across
  water or through buildings is routed if a path fits the time, else left
  unconnected; and across open ground (a car park, a square) a short hop goes
  straight instead of round the aisles.
- "Points far from the line" no longer counts the fixes of a stop: a stop is
  one dot, and the scatter round it is not something the route missed.

## 2.11.0

Found by looking at the overview map of a whole city with every trip drawn:
lines over water, tangles inside shops, loops round car parks, straight lines
through blocks. Each is a rule, measured over 580 trips (`line drawn while
stopped` 135 km to 5 km; straight jumps of 150 m+ in kept GPS 42 to 4; fixes
dropped as end-of-trip scatter 24 to 1,150; watch-ride truth 97.0% to 97.5%).

- **A stop is one dot, however it was logged.** A watch left running in a shop
  drew a tangle a hundred metres wide; so did a "wide stop". Five minutes of
  milling about on one spot anywhere in a walk or a ride is a stop too.
- **A trip logged in fine detail is no longer exempt.** Its holes are routed or
  left unconnected and its stops are dots, like any other trip. It is reported
  as "kept as recorded" only when nothing in it needed tidying; otherwise it
  can be pushed like any corrected trip. The same goes for a trip abroad.
- **Where a trip ends indoors**, the last fixes (and the first of the trip out)
  scatter over the building. Such a tangle is the way in and one position.
- **Kept GPS is pruned and judged.** Fixes that could not have been walked to
  at the stretch's own pace go. What is still a zigzag is scatter, not a walk
  off the paths: it becomes the path there was time for, else a plain line.
- **Holes from 200 m** (was 1 km) are tried every way and otherwise left
  unconnected; kept GPS is cut where a step is 150 m and eight times the
  usual step of its track (a watch that lost signal for 700 m).
- **No ferry lines for walks and rides.** A ferry route is the only "path" out
  on a harbour and a walk along the quay snapped to it.
- **Car parks.** Nobody on foot or a bike follows the parking aisles: positions
  matched to an aisle are not trusted, and no route is tried across them. A
  matched or routed stretch may be 1.3 times the GPS it replaces (was 1.4 to 2).
- **A straight line of 60 m or more is drawn only where a path runs under it**
  (`valhalla.off_paths`); otherwise the two ends are left unconnected.
- Known limit: floating pontoons are footways on the map, so a line can still
  follow one along a quay. Telling them from land needs a water layer.

## 2.10.1

### Safety: nothing reaches Dawarich that the portal doesn't show or the GPS doesn't back

- **Days with no data got points.** With the phone off from 13 October to
  26 November, the stop either side was stamped every half hour through all
  six weeks (48 points a day). Stop points now never bridge more than 12 hours
  with nothing recorded.
- **Made-up routes between trips.** An hour with nothing recorded between a
  stop and the next trip, 4.6 km away, was drawn as a walk the portal never
  showed. A link between a stop and a trip is now only the short step between
  them: at most 15 minutes and 1.5 km.
- **A last check before every write** (`mapmatch/portal/guard.py`), separate
  from the code that builds the points. A matched point must lie on the line
  the portal draws; a stop point must sit where fixes were, between two fixes
  at most 12 hours apart; a link must be a short step between them; a point
  put back must be in the archive. Anything else and the span is refused: the
  trip shows the reason and Dawarich is left exactly as it was, for a push by
  hand and for automatic runs alike.
- **`PUSH_TRIPS_ONLY=1`** for those who want Dawarich changed as little as
  possible: a push swaps each pushed trip's fixes for its matched line and
  touches nothing else. Stops keep their recorded fixes (no half-hourly stop
  points, which sit on one spot and read as duplicates in Dawarich), no links
  are drawn, and trips that are not pushed are not deleted and written again.
- After updating, **Settings → Repair tracks** rewrites what earlier pushes
  wrote, removing the points above.

### Matching: trains on the real rails, long gaps, unreliable fixes (engine 2.10.1)

- **Trains follow the real rails.** The shipped timetable shapes are coarse
  (often one point per station, a straight line between), so a train was
  drawn as chords across the country. Where an OpenStreetMap railway network
  is installed, trains are matched on its rails, by a matcher that follows
  one track (snapping fix by fix ran to a crossover and back whenever two
  fixes fell on different tracks of a double line). A watch-logged trip with
  a train ride in the middle keeps its detailed parts and gets the ride on
  the railway.
- **Holes.** Two fixes a kilometre or more apart with nothing between them
  are tried every way the ground could have been covered in the time (train
  between stations, on foot, by bike, by car). If nothing fits they are left
  unconnected: no line is drawn, the gap can still be routed by hand, and
  its length still counts as distance. Kept GPS is cut at such holes too.
- **Unreliable fixes on a walk.** A fix the phone itself rates at 25 m or
  worse, that a walker would have had to run to, is dropped; and GPS that is
  kept because no path fits is drawn only through the fixes the phone was
  sure of. Walks between tall buildings were being drawn out over water.

## 2.10.0

Found by running the matcher over a real account (a few hundred trips, two
years, phone and watch), looking at every flagged trip and at the trips whose
drawn line strayed furthest from the GPS, and then using the portal as five
kinds of user. Every item below started as a wrong or doubtful trip; each is a rule
with a test, not a correction to that trip.

### Matching

- **No map here.** A trip abroad was reported as unmatched instead of
  "no map, kept as recorded" when a ferry line reached into its port: the
  coverage check now needs a road within 1 km.
- **Trains with nothing recorded on the way.** Two fixes at two stations, a
  railway between them and a pace no walker keeps: a train, drawn along the
  line (timetable shapes first, then an OpenStreetMap network, which adds the
  Underground). Before, these were walks along the road at 20 km/h, or
  straight lines. A walking route across a gap of more than 1 km is refused
  above 9 km/h.
- **A timetable shape that doubles back** (out, back and out again along the
  same track) no longer pins several fixes to one spot.
- **Stray fixes.** A phone hopping hundreds of metres to and fro while parked
  indoors is recognised and the hops dropped; so is one fix that jumps off a
  walk and straight back. A fix that pulls the matched line round the block
  is left out when the line is better without it (reported as dropped,
  "hook"), also at the first and last hop of a segment.
- **Routed gaps.** A route several times longer than the short hop it fills
  is tried on foot, then drawn straight. Legs of a longer route that go a
  long way round between two fixes are cut out. Times along a routed gap are
  pinned to the fixes it passes, so its speed is the speed travelled.
- **Arrived and stayed.** Twenty minutes within 100 m at the start or end of
  a trip is a stop that keeps its points, not a walk with a guessed route.

### Speed and travel mode

- **Speed.** With a fix every half minute or more, the phone's own reading is
  one instant (a junction, a bend) and made drives look like rides. The speed
  is now never less than the ground covered allows, judged on the hop before
  and the hop after so one GPS jump cannot fake it. The portal's speed chart
  uses the same reading.
- **Ride or drive.** After the speed-based label the segment was matched as
  the other mode too and the better fit won by a hair, so a ride that never
  passed 30 km/h became a drive (any ride on ordinary streets fits the car
  network). Fit now only decides when it is clearly better.
- **One vehicle between stops.** A "ride" that touches a drive with no stop
  between them is the car slowing down; a short quick hop next to a car
  journey is the car too.

### Knowing what to look at

- **Area between the GPS and the drawn line**, per trip: the average distance
  apart, the widest part and the longest way round, each with a Show button.
  A new sort, "Furthest from the GPS".
- **Needs a look** no longer counts GPS kept point for point along a path the
  map does not have; it counts straight lines across holes, and a line that
  goes a long way round. Each flagged trip lists why, stretch by stretch, and
  can be passed with "Looks right" (a later match is judged again).

### Portal

- Trips: a to-do list in order of urgency, a review queue, route thumbnails,
  the reason on each flagged row, a map that opens on where most trips are.
- "In Dawarich" card: how much is pushed, with **Push** and **Undo all** side
  by side; **Undo push** on a trip. Every push and undo asks first and says
  whether test mode (`PUSH_DRY_RUN`) is on; test mode shows in the top bar.
- Map button on both maps: matched routes, every original GPS point, line
  thickness, map style. The original track is drawn above the matched line
  (it was hidden under it), points are large enough to see.
- Moving points: the press takes the nearest point within reach instead of
  needing to land on a 5 px dot, and it works on touch screens.
- Phones: tabs at the bottom, 44 px targets, a shorter map.
- Plain-language errors, a three-step "How this works", "Sync" is
  "Get new points".
- Settings for running as part of another site: `PORTAL_HOME_URL`,
  `PORTAL_EXTRA_CSS`, `PORTAL_THEME_KEY`, and an offline basemap
  (`PORTAL_PMTILES_URL`, `PORTAL_PMTILES_ASSETS`) so viewed areas are not sent
  to a map host. `REQUIRE_ADMIN=1` refuses to start without an admin account.

### Safety

- A push checks that Dawarich returned only points inside the span it asked
  for before deleting any, and notes the span before deleting so an
  interrupted write always shows as needing "Put them back".
- `PUSH_DRY_RUN` set to anything but 0/false/no/off means dry run.

### Tools

- `mapmatch.tools.railways` reads the extract in two passes: a whole country
  in about 200 MB instead of several GB.

### Known limits

- The app's own undo puts every point back at the same second and place, but
  as new rows: Dawarich columns the portal never read (battery, raw data,
  import and tracker ids) are not restored. Keep a database backup if those
  matter to you.
- A push rewrites everything in its span from the portal's archive, so points
  deleted in Dawarich after they were fetched would come back (from reading
  the code; not tested).
- Sparse phone logging cannot always tell a fast ride from a slow drive.
