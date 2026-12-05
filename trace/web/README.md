# Trace web app

Static pages served by the Trace server at `/` (no build step). ES modules, no framework.

- `index.html`, `trace.js`, `feed.js`, `range.js`, `places.js`, `trace.css`: the map page (Day / Week / Month / Custom /
  All time, timeline feed, range diary, places panel, replay, layers and settings panels). Keys: Left/Right step,
  T today, R raw GPS, F fit, H heatmap, L places, S settings, P replay, A all time.
- `trips/`, `insights/`, `places/`, `points/`, `notes/`, `data/` (import / export), `settings/`, `login/`: the other pages.
- `shell/`: the top navigation (`nav.js`, Dawarich's navbar), light / dark (`theme.js`) and the server settings every
  page waits for (`config.js`: time zone, basemap; sends you to `/login/` when signed out).
- `theme.css`: the design tokens (colours, type, spacing) for light and dark; pages use tokens only.
- `dw/`: Dawarich 1.23.0 map modules and styles (AGPL-3.0, `dw/LICENSE`), with Trace's adapter; `dw/NOTICE` lists every
  file and change. `dw/gen_importmap.py` prints the import map in `index.html`; `dw/gen_css.py` regenerates `dw/css/`.
- `lib/`: PMTiles, Protomaps basemap styles, sprites and glyphs (`lib/NOTICE`). MapLibre is copied in by the image build.
- Browsers without WebGL: every page makes its map through `shell/maplib.js` (a real WebGL check; also used when
  MapLibre fails to start), which then loads `shell/map2d.js`: the same PMTiles basemap drawn in 2D by Leaflet +
  protomaps-leaflet (`lib/`), and the page's own layers drawn from the same MapLibre layer definitions, with the same
  clicks, popups and panels. Slower on big days; the globe view needs WebGL; basemap labels sit under the lines.

All times are shown in the server's time zone, whatever the browser reports. The basemap is the PMTiles file the server
is configured with; without one the map shows a plain background and a note.
