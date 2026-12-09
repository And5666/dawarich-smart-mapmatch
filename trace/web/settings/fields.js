/* The settings both the map's Settings tab and the Settings page show, from one list, so the two can never disagree.
   Layout follows Dawarich's map settings panel (app/views/map/maplibre/_settings_panel.html.erb): a section heading,
   then form-control rows (label-text font-medium, a short text-sm description, toggle / select / radio). Own code. */
import { settings, DEFAULTS } from './store.js';
import { hasWebGL } from '/shell/maplib.js';

const h = (tag, cls, text) => { const e = document.createElement(tag); if (cls) e.className = cls; if (text != null) e.textContent = text; return e; };
let uid = 0;

export const SECTIONS = {
  appearance: { title: 'Appearance', fields: [
    { key: 'map_style', type: 'select', label: 'Map style', options: [['auto', 'Auto (follows the app theme)'], ['light', 'Light'], ['dark', 'Dark'], ['white', 'White'], ['grayscale', 'Grayscale'], ['black', 'Black']],
      help: 'The basemap style. Auto switches with the light or dark theme.' },
    { key: 'globe_projection', type: 'toggle', label: 'Globe view', help: 'Draw the world as a globe when zoomed out (trips abroad, flights).', gl: true },
  ] },
  routes: { title: 'Routes', fields: [
    { key: 'route_color_mode', type: 'routecolor', label: 'Route colour' },
    { key: 'route_width', type: 'range', label: 'Line width', min: 1, max: 8, step: .5, fmt: v => v + ' px' },
    { key: 'route_opacity', type: 'range', label: 'Route opacity', min: .1, max: 1, step: .05, fmt: v => Math.round(v * 100) + '%' },
    { key: 'mark_guessed_routes', type: 'toggle', label: 'Mark guessed routes', help: 'Draw the parts Trace filled in where there were no GPS points thinner and fainter. Off: they look like every other route.' },
  ] },
  points: { title: 'Points', fields: [
    { key: 'layer_points', type: 'toggle', label: 'Show raw GPS points', help: 'The cleaned fixes the lines were made from (R). Day view only.' },
    { key: 'point_size', type: 'segmented', label: 'Point size', options: [['small', 'Small'], ['medium', 'Medium'], ['large', 'Large']] },
  ] },
  units: { title: 'Units', fields: [
    { key: 'distance_unit', type: 'segmented', label: 'Distance unit', options: [['km', 'Kilometres'], ['mi', 'Miles']], help: 'Used for distances and speeds on the map and in the timeline.' },
  ] },
  start: { title: 'Start view', fields: [
    { key: 'start_view', type: 'select', label: 'When the map opens, show', options: [['last_active', 'The last day with trips'], ['today', 'Today'], ['week', 'This week'], ['month', 'This month']],
      help: 'Links with a date in them always open that date.' },
  ] },
  live: { title: 'Live mode', fields: [
    { key: 'live_map_enabled', type: 'toggle', label: 'Live position', help: 'Show where the phone is now (today only), refreshed every minute.' },
  ] },
  layers: { title: 'Layers shown by default', fields: [
    { key: 'layer_routes', type: 'toggle', label: 'Routes' }, { key: 'layer_flights', type: 'toggle', label: 'Flights', help: 'Flights as great-circle arcs.' },
    { key: 'layer_visits', type: 'toggle', label: 'Visits' }, { key: 'layer_places', type: 'toggle', label: 'Places' },
    { key: 'layer_heatmap', type: 'toggle', label: 'Heatmap' },
    { key: 'layer_notes', type: 'toggle', label: 'Notes' },
    { key: 'layer_hexagons', type: 'toggle', label: 'Hexagons', help: 'Time recorded per hexagon; hexagons shrink as you zoom in.' },
    { key: 'layer_fog', type: 'toggle', label: 'Fog of war', help: 'Darkens everywhere you have never been (all time).' },
    { key: 'layer_scratch', type: 'toggle', label: 'Scratch map', help: 'Countries you have been to (all time).' },
    { key: 'heatmap_scope', type: 'segmented', label: 'Heatmap covers', options: [['all', 'All time'], ['view', 'The period shown']] },
  ] },
  basemap: { title: 'Base map layers', note: 'Changes apply immediately.', fields: [
    { key: 'base_road_labels', type: 'toggle', label: 'Road labels', help: 'Street names and route shields' },
    { key: 'base_buildings', type: 'toggle', label: 'Buildings', help: 'Building footprints' },
    { key: 'base_address_labels', type: 'toggle', label: 'Address labels', help: 'House numbers at high zoom' },
    { key: 'base_pois', type: 'toggle', label: 'Points of interest', help: 'Shops, stations, schools and the like' },
    { key: 'base_place_labels', type: 'toggle', label: 'Place names', help: 'Cities, neighbourhoods, regions' },
    { key: 'base_water_labels', type: 'toggle', label: 'Water labels', help: 'River, lake and sea names' },
  ] },
};
export const SPEED_TICKS = s => s.split('|').map(x => x.split(':')[0]);
export const speedGradient = s => 'linear-gradient(90deg,' + s.split('|').map(x => { const [v, c] = x.split(':'); return c + ' ' + Math.min(100, +v) + '%'; }).join(',') + ')';

function desc(text) { return h('p', 'text-sm set-help', text); }
function toggleRow(f, sync) {
  const lab = h('label', 'set-toggle cursor-pointer');
  const t = h('span', 'set-toggle__text'); t.append(h('span', 'label-text font-medium', f.label)); if (f.help) t.append(desc(f.help));
  const inp = h('input', 'tl-toggle'); inp.type = 'checkbox'; inp.dataset.key = f.key;
  if (f.gl && !hasWebGL()) { inp.disabled = true; lab.classList.remove('cursor-pointer'); t.append(desc('Needs WebGL, which this browser does not have (the map is drawn in 2D).')); }   // shell/map2d.js
  inp.addEventListener('change', () => settings.set({ [f.key]: inp.checked }));
  sync.push(v => { inp.checked = !!v[f.key]; });
  lab.append(t, inp); return lab;
}
function selectRow(f, sync) {
  const wrap = h('div', 'form-control'); const id = 'set-' + f.key + '-' + (++uid);
  const l = h('label', 'label-text font-medium', f.label); l.htmlFor = id;
  const s = h('select', 'tl-select'); s.id = id; s.dataset.key = f.key;
  for (const [v, t] of f.options) { const o = h('option', null, t); o.value = v; s.append(o); }
  s.addEventListener('change', () => settings.set({ [f.key]: s.value }));
  sync.push(v => { s.value = v[f.key]; });
  wrap.append(l, s); if (f.help) wrap.append(desc(f.help)); return wrap;
}
function segmentedRow(f, sync) {
  const wrap = h('div', 'form-control'); const lab = h('span', 'label-text font-medium', f.label); lab.id = 'set-' + f.key + '-' + (++uid);
  const g = h('div', 'set-seg'); g.setAttribute('role', 'radiogroup'); g.setAttribute('aria-labelledby', lab.id);
  const name = 'r-' + f.key + '-' + uid;
  for (const [v, t] of f.options) {
    const l = h('label', 'set-seg__opt'); const r = h('input'); r.type = 'radio'; r.name = name; r.value = v; r.dataset.key = f.key;
    r.addEventListener('change', () => { if (r.checked) settings.set({ [f.key]: v }); });
    l.append(r, h('span', null, t)); g.append(l);
    sync.push(x => { r.checked = x[f.key] === v; });
  }
  wrap.append(lab, g); if (f.help) wrap.append(desc(f.help)); return wrap;
}
function rangeRow(f, sync) {
  const wrap = h('div', 'form-control'); const id = 'set-' + f.key + '-' + (++uid);
  const l = h('label', 'label-text font-medium set-range__label'); l.htmlFor = id; const val = h('span', 'set-range__val tabular-nums');
  l.append(document.createTextNode(f.label), val);
  const r = h('input', 'tl-range'); r.type = 'range'; r.id = id; r.min = f.min; r.max = f.max; r.step = f.step; r.dataset.key = f.key;
  r.addEventListener('input', () => { val.textContent = f.fmt(+r.value); settings.set({ [f.key]: +r.value }); });
  sync.push(v => { r.value = v[f.key]; val.textContent = f.fmt(+v[f.key]); });
  wrap.append(l, r); return wrap;
}
/* Dawarich: Layer colours (track colour picker) + "Speed-colored tracks"; Trace adds colour by transport mode */
function routeColorRow(f, sync) {
  const wrap = h('div', 'form-control'); const head = h('span', 'label-text font-medium', f.label); head.id = 'set-rc-' + (++uid);
  const g = h('div', 'set-radios'); g.setAttribute('role', 'radiogroup'); g.setAttribute('aria-labelledby', head.id);
  const name = 'rc-' + uid;
  const opt = (v, text, extra) => {
    const l = h('label', 'tl-radio'); const r = h('input'); r.type = 'radio'; r.name = name; r.value = v; r.dataset.key = f.key;
    r.addEventListener('change', () => { if (r.checked) settings.set({ route_color_mode: v }); });
    sync.push(x => { r.checked = x.route_color_mode === v; });
    l.append(r, h('span', 'label-text text-sm flex-1', text)); if (extra) l.append(...extra); g.append(l);
  };
  const col = h('input', 'tl-color'); col.type = 'color'; col.setAttribute('aria-label', 'Route colour'); col.dataset.key = 'track_color';
  const hex = h('span', 'text-xs tabular-nums tl-muted');
  col.addEventListener('input', () => settings.set({ track_color: col.value, route_color_mode: 'single' }));
  sync.push(x => { col.value = x.track_color; hex.textContent = String(x.track_color).toUpperCase(); });
  opt('single', 'Single colour', [col, hex]);
  opt('mode', 'By transport mode');
  opt('speed', 'By speed');
  const sc = h('div', 'tl-speedscale'); const bar = h('div', 'tl-speedscale__bar'); const ticks = h('div', 'tl-speedscale__ticks');
  sync.push(x => { bar.style.background = speedGradient(x.speed_color_scale); const u = x.distance_unit === 'mi';
    ticks.replaceChildren(...SPEED_TICKS(x.speed_color_scale).map((t, i, a) => h('span', null, (u ? Math.round(t * .621371) : t) + (i === a.length - 1 ? (u ? ' mph' : ' km/h') : '')))); });
  sc.append(bar, ticks); g.append(sc);
  wrap.append(head, g); return wrap;
}
const BUILD = { toggle: toggleRow, select: selectRow, segmented: segmentedRow, range: rangeRow, routecolor: routeColorRow };

/* Render the named sections into root. opts.heading: 'h3' | 'h2'; opts.box: wrap each section's rows in a box (Settings page).
   Returns {sync()} that repaints every control from the store (also called on every change). */
export function renderSections(root, names, { heading = 'h3', box = false } = {}) {
  const sync = [];
  for (const n of names) {
    const sec = SECTIONS[n]; if (!sec) continue;
    const s = h('section', 'set-section'); s.dataset.section = n;
    const t = h(heading, 'set-section__title', sec.title); s.append(t);
    if (sec.note) s.append(h('p', 'text-xs set-help set-section__note', sec.note));
    const body = h('div', box ? 'set-box' : 'set-rows');
    for (const f of sec.fields) body.append(BUILD[f.type](f, sync));
    s.append(body); root.append(s);
  }
  const paint = () => { const v = settings.all(); for (const fn of sync) fn(v); };
  paint(); settings.on(paint);
  return { sync: paint };
}
export function resetButton(keys, label = 'Reset to defaults') {
  const b = h('button', 'tl-btn tl-btn--ghost tl-btn--sm set-reset', label); b.type = 'button';
  b.addEventListener('click', () => settings.reset(keys));
  return b;
}
export const ALL_KEYS = Object.keys(DEFAULTS);
export function keysOf(names) { const out = []; for (const n of names) for (const f of SECTIONS[n].fields) { out.push(f.key); if (f.type === 'routecolor') out.push('track_color', 'speed_color_scale'); } return out; }

/* =====================================================================
   The Settings page's renderer: the same SECTIONS and key names as the map's Settings tab (which keeps using
   renderSections above), drawn as theme.css .set-group / .set-row rows: label and one line of help on the left,
   one control on the right, one hairline between rows. Not used by the map page.
   ===================================================================== */
function srow(f, ctl) {
  const row = h('div', 'set-row');
  const text = h('div', 'set-row__text');
  text.append(h('span', 'set-row__label', f.label));
  if (f.help) text.append(h('span', 'set-row__help', f.help));
  const box = h('div', 'set-row__ctl');
  box.append(ctl);
  row.append(text, box);
  return row;
}
function sctlToggle(f, sync) {
  const lab = h('label', 'switch');
  const inp = h('input'); inp.type = 'checkbox'; inp.setAttribute('aria-label', f.label); inp.dataset.key = f.key;
  if (f.gl && !hasWebGL()) {
    inp.disabled = true;
    lab.title = 'Needs WebGL, which this browser does not have (the map is drawn in 2D).';
  }
  inp.addEventListener('change', () => settings.set({ [f.key]: inp.checked }));
  sync.push(v => { inp.checked = !!v[f.key]; });
  lab.append(inp);
  return lab;
}
function sctlSelect(f, sync) {
  const s = h('select', 'set-select'); s.setAttribute('aria-label', f.label); s.dataset.key = f.key;
  for (const [v, t] of f.options) { const o = h('option', null, t); o.value = v; s.append(o); }
  s.addEventListener('change', () => settings.set({ [f.key]: s.value }));
  sync.push(x => { s.value = x[f.key]; });
  return s;
}
function sctlSegmented(f, sync) {
  const g = h('div', 'seg-ctl'); g.setAttribute('role', 'group'); g.setAttribute('aria-label', f.label);
  for (const [v, t] of f.options) {
    const b = h('button', null, t); b.type = 'button'; b.dataset.value = v;
    b.addEventListener('click', () => settings.set({ [f.key]: v }));
    sync.push(x => { b.setAttribute('aria-pressed', String(x[f.key] === v)); });
    g.append(b);
  }
  return g;
}
function sctlRange(f, sync) {
  const wrap = h('div', 'set-range');
  const inp = h('input'); inp.type = 'range'; inp.min = f.min; inp.max = f.max; inp.step = f.step;
  inp.setAttribute('aria-label', f.label); inp.dataset.key = f.key;
  const val = h('span', 'set-range__val num');
  inp.addEventListener('input', () => { val.textContent = f.fmt(+inp.value); settings.set({ [f.key]: +inp.value }); });
  sync.push(v => { inp.value = v[f.key]; val.textContent = f.fmt(+v[f.key]); });
  wrap.append(inp, val);
  return wrap;
}
/* Dawarich's track colour picker, plus Trace's colour by travel mode or by speed. One stack: the choice and its
   preview cannot be read apart. */
function sctlRouteColor(f, sync) {
  const wrap = h('div', 'set-radios');
  const g = h('div', 'set-radios__group'); g.setAttribute('role', 'radiogroup'); g.setAttribute('aria-label', f.label);
  const name = 'rc-' + (++uid);
  const opt = (v, text, extra) => {
    const l = h('label', 'set-radio');
    const r = h('input'); r.type = 'radio'; r.name = name; r.value = v;
    r.addEventListener('change', () => { if (r.checked) settings.set({ route_color_mode: v }); });
    sync.push(x => { r.checked = x.route_color_mode === v; });
    l.append(r, h('span', 'set-radio__text', text));
    if (extra) l.append(extra);
    g.append(l);
  };
  const col = h('input', 'set-color'); col.type = 'color'; col.setAttribute('aria-label', 'Route colour');
  const hex = h('span', 'set-color__hex num');
  col.addEventListener('input', () => settings.set({ track_color: col.value, route_color_mode: 'single' }));
  sync.push(x => { col.value = x.track_color; hex.textContent = String(x.track_color).toUpperCase(); });
  const colorWrap = h('span', 'set-color-wrap'); colorWrap.append(col, hex);
  opt('single', 'Single colour', colorWrap);
  opt('mode', 'By travel mode');
  opt('speed', 'By speed');
  const sc = h('div', 'set-speed');
  const bar = h('div', 'set-speed__bar');
  const ticks = h('div', 'set-speed__ticks');
  sync.push(x => {
    bar.style.background = speedGradient(x.speed_color_scale);
    const u = x.distance_unit === 'mi';
    ticks.replaceChildren(...SPEED_TICKS(x.speed_color_scale).map((t, i, a) =>
      h('span', null, (u ? Math.round(t * .621371) : t) + (i === a.length - 1 ? (u ? ' mph' : ' km/h') : ''))));
  });
  sc.append(bar, ticks);
  wrap.append(g, sc);
  return wrap;
}
const SCTL = { toggle: sctlToggle, select: sctlSelect, segmented: sctlSegmented, range: sctlRange, routecolor: sctlRouteColor };

/* Render SECTIONS names into host as captions + one bordered group of rows each (the Settings page's Map section).
   Returns { sync() } that repaints every control from the store. */
export function renderRows(host, names) {
  const sync = [];
  for (const n of names) {
    const sec = SECTIONS[n]; if (!sec) continue;
    host.append(h('h3', 'set-sub', sec.title));
    const group = h('div', 'set-group'); group.dataset.section = n;
    if (sec.note) group.append(h('p', 'set-note', sec.note));
    for (const f of sec.fields) {
      const ctl = SCTL[f.type](f, sync);
      const row = srow(f, ctl);
      if (f.type === 'routecolor') row.classList.add('set-row--stack');
      group.append(row);
    }
    host.append(group);
  }
  const paint = () => { const v = settings.all(); for (const fn of sync) fn(v); };
  paint(); settings.on(paint);
  return { sync: paint };
}
