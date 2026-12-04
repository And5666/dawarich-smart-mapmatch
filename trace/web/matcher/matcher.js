/* Trace Map matcher: the Map page's look (full-screen map, tool rail, period pill, side panel) for checking
   how Trace drew every journey and correcting it. Works on /api/matcher/* (server/trace/matcher.py) and, for the lines of every
   journey in a period, on the same route tiles the Map page draws ranges from (/api/tiles, /api/routes/bounds; a tile line
   carries match_id = the journey id).
   Every edit is a new row (nothing is changed or deleted): Undo withdraws the latest one. The engine is never run from here:
   an edit queues the journey, the next match run draws it again ("Waiting for the next match run" until then).
   Two screens in one page, the map stays alive between them:
     all journeys   /matcher/?p=30&show=look&sort=worst&mode=cycle        (p = days, or start=&end= dates)
     one journey    /matcher/?id=N[&rv=1]    rv = stepping through the ones that need a look
   Keys: j later journey, k earlier journey, Esc back (clears a selection first), F fit, L list. Every time is in the server's time zone. */
import { mountNav, setShortcuts } from '/shell/nav.js';
import { $, h, esc, icon, getJSON, postJSON, km, int, plural, fmtDate, fmtTime, fmtDateTime, dayKeyOf, todayKey, shiftKey,
  MODE_LABEL, MODE_ICON, normMode, toast, store, TZ } from '/insights/common.js';
import { MatchMap, KINDS, kindColor, modeColor } from './matchmap.js';

const root = $('#trace');
try { mountNav('matcher', root); } catch (e) { console.warn('nav', e); }
const phone = () => matchMedia('(max-width:760px)').matches;

/* a few Lucide outlines the shared set does not have */
const X = {
  pen: '<path d="M12 20h9"/><path d="M16.376 3.622a1 1 0 0 1 3.002 3.002L7.368 18.635a2 2 0 0 1-.855.506l-2.872.838a.5.5 0 0 1-.62-.62l.838-2.872a2 2 0 0 1 .506-.854z"/>',
  lock: '<rect width="18" height="11" x="3" y="11" rx="2"/><path d="M7 11V7a5 5 0 0 1 10 0v4"/>',
  check: '<path d="M20 6 9 17l-5-5"/>', undo: '<path d="M3 7v6h6"/><path d="M21 17a9 9 0 0 0-9-9 9 9 0 0 0-6 2.3L3 13"/>',
  scissors: '<circle cx="6" cy="6" r="3"/><path d="M8.12 8.12 12 12"/><path d="M20 4 8.12 15.88"/><circle cx="6" cy="18" r="3"/><path d="M14.8 14.8 20 20"/>',
  refresh: '<path d="M3 12a9 9 0 0 1 9-9 9.75 9.75 0 0 1 6.74 2.74L21 8"/><path d="M21 3v5h-5"/><path d="M21 12a9 9 0 0 1-9 9 9.75 9.75 0 0 1-6.74-2.74L3 16"/><path d="M8 16H3v5"/>',
  triangle: '<path d="m21.73 18-8-14a2 2 0 0 0-3.48 0l-8 14A2 2 0 0 0 4 21h16a2 2 0 0 0 1.73-3"/><path d="M12 9v4"/><path d="M12 17h.01"/>',
  history: '<path d="M3 12a9 9 0 1 0 9-9 9.75 9.75 0 0 0-6.74 2.74L3 8"/><path d="M3 3v5h5"/><path d="M12 7v5l4 2"/>',
  list: '<path d="M8 6h13M8 12h13M8 18h13M3 6h.01M3 12h.01M3 18h.01"/>',
  sliders: '<path d="M21 4h-7M10 4H3M21 12h-9M8 12H3M21 20h-5M12 20H3M14 2v4M8 10v4M16 18v4"/>',
  fit: '<path d="M8 3H5a2 2 0 0 0-2 2v3M21 8V5a2 2 0 0 0-2-2h-3M3 16v3a2 2 0 0 0 2 2h3M16 21h3a2 2 0 0 0 2-2v-3"/>',
  help: '<circle cx="12" cy="12" r="10"/><path d="M9.09 9a3 3 0 0 1 5.83 1c0 2-3 3-3 3M12 17h.01"/>',
  cal: '<path d="M8 2v4M16 2v4"/><rect width="18" height="18" x="3" y="4" rx="2"/><path d="M3 10h18"/>',
  left: '<path d="m15 18-6-6 6-6"/>', right: '<path d="m9 18 6-6-6-6"/>', up: '<path d="m18 15-6-6-6 6"/>', down: '<path d="m6 9 6 6 6-6"/>',
  more: '<circle cx="12" cy="12" r="1"/><circle cx="19" cy="12" r="1"/><circle cx="5" cy="12" r="1"/>',
  map: '<path d="M14.106 5.553a2 2 0 0 0 1.788 0l3.659-1.83A1 1 0 0 1 21 4.619v12.764a1 1 0 0 1-.553.894l-4.553 2.277a2 2 0 0 1-1.788 0l-4.212-2.106a2 2 0 0 0-1.788 0l-3.659 1.83A1 1 0 0 1 3 19.381V6.618a1 1 0 0 1 .553-.894l4.553-2.277a2 2 0 0 1 1.788 0z"/><path d="M15 5.764v15M9 3.236v15"/>',
};
const ic = (n, c = 'ic16') => X[n] ? '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" class="' + c + '" aria-hidden="true">' + X[n] + '</svg>' : icon(n, c);
const svgBtn = n => '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">' + X[n] + '</svg>';

const EDIT_MODES = ['walk', 'cycle', 'drive', 'train', 'raw'];
const FLAG_LABEL = { straight: 'Straight pieces', unlinked: 'No route found', dropped: 'Fixes dropped', low: 'Low quality', unchecked: 'Not checked', edited: 'Edited', locked: 'Locked', queued: 'Waiting for a run', nomap: 'No map here' };
const KIND_HELP = { matched: 'Snapped to the map', filled: 'Routed across a hole (dashed)', straight: 'Straight join (dotted)', recorded: 'Kept as recorded by the phone',
  raw: 'Raw GPS', join: 'Join between pieces', unlinked: 'No route found (red dashed)' };
const REASON_HELP = { acc: 'Position too inaccurate', dubious: 'Flagged by the app as a GPS restart artefact', dup: 'Another fix or source covers the same minute / second', still: 'Claimed to be standing still while moving fast',
  jump: 'A spike: out and straight back', jitter: 'Standing-still scatter', excluded: 'Excluded by hand', dropped: 'Left out' };
const clock = ms => new Date(ms).toLocaleTimeString('en-GB', { hour: '2-digit', minute: '2-digit', second: '2-digit', timeZone: TZ });
const span = (a, b) => fmtTime(a) + '–' + fmtTime(b);
const mins = m => m < 60 ? int(m) + ' min' : Math.floor(m / 60) + ' h ' + String(Math.round(m % 60)).padStart(2, '0') + ' min';
const pct = f => Math.round(f * 100) + '%';

/* ---------------------------------------------------------------- what the list can show and sort by */
const SHOW = [['all', 'All journeys'], ['look', 'Need a look'], ['unchecked', 'Not checked yet'], ['recorded', 'Kept as recorded'], ['nomap', 'No map here'], ['failed', 'Could not be matched'],
  ['straight', 'Straight pieces'], ['unlinked', 'No route found'], ['dropped', 'Fixes dropped'], ['low', 'Low quality'], ['edited', 'Edited by me'], ['locked', 'Locked'], ['queued', 'Waiting for a run']];
const SORTS = [['newest', 'Newest first'], ['oldest', 'Oldest first'], ['longest', 'Longest distance'], ['duration', 'Longest time'], ['worst', 'Needs a look most'], ['apart', 'Furthest from the GPS'], ['points', 'Most GPS points']];
const PERIODS = [['7', 'Last 7 days'], ['30', 'Last 30 days'], ['90', 'Last 90 days'], ['365', 'Last 12 months']];
const doubt = q => (q && q.unsure_frac != null ? q.unsure_frac : (q && q.raw_frac) || 0);
const badness = j => j.status === 'failed' ? 99 : doubt(j.q) + ((j.q && j.q.p95) || 0) / 100 + j.unlinked * .2 + j.straight * .05;
const apart = j => (j.q && j.q.gap_m != null ? j.q.gap_m : -1);
const needsLook = j => !j.locked && j.flags.includes('unchecked');
const T0 = j => Date.parse(j.t0), T1 = j => Date.parse(j.t1);
const SORT_BY = { newest: (a, b) => T0(b) - T0(a), oldest: (a, b) => T0(a) - T0(b), longest: (a, b) => (b.km || 0) - (a.km || 0), duration: (a, b) => (T1(b) - T0(b)) - (T1(a) - T0(a)),
  worst: (a, b) => badness(b) - badness(a), apart: (a, b) => apart(b) - apart(a), points: (a, b) => (b.n_in || 0) - (a.n_in || 0) };
const SHOW_BY = { all: () => true, look: needsLook, unchecked: j => j.flags.includes('unchecked'), recorded: j => j.status === 'raw', nomap: j => j.flags.includes('nomap'), failed: j => j.status === 'failed',
  straight: j => j.flags.includes('straight'), unlinked: j => j.flags.includes('unlinked'), dropped: j => j.flags.includes('dropped'), low: j => j.flags.includes('low'),
  edited: j => j.flags.includes('edited'), locked: j => j.locked, queued: j => j.queued };
/* why a journey is flagged, in a few words (the old portal's whyLook) */
function whyLook(j) {
  const q = j.q || {}, out = [];
  if (doubt(q) > .15) out.push(pct(doubt(q)) + (q.unsure_frac != null ? ' straight across gaps' : ' left as GPS'));
  if ((q.detour_line_m || 0) - (q.detour_hop_m || 0) >= 300 && q.detour_line_m >= 2.5 * Math.max(q.detour_hop_m || 0, 30)) out.push('long way round');
  if ((q.p95 || 0) > 60) out.push('points far from the line');
  if (j.unlinked) out.push('no route found');
  else if (j.straight && !out.length) out.push(plural(j.straight, 'straight piece'));
  return out;
}
const modesOf = bm => { const m = {}; for (const [k, v] of Object.entries(bm || {})) { const n = normMode(k); if (n !== 'unknown') m[n] = (m[n] || 0) + (+v || 0); } return m; };
const modeList = bm => { const m = modesOf(bm); return Object.keys(m).filter(k => m[k] >= .05).sort((a, b) => m[b] - m[a]); };
function ribbon(j) {
  const m = modesOf(j.modes), tot = Object.values(m).reduce((a, b) => a + b, 0);
  if (!tot) return '<div class="mm-ribbon"><i style="flex:1;background:var(--m-unknown)"></i></div>';
  return '<div class="mm-ribbon">' + Object.keys(m).sort((a, b) => m[b] - m[a]).map(k => '<i style="flex:' + m[k].toFixed(3) + ';background:var(--m-' + k + ')" title="' + MODE_LABEL[k] + ' ' + km(m[k]) + ' km"></i>').join('') + '</div>';
}

/* ---------------------------------------------------------------- state */
const G = { list: [], listKey: '', loading: false, err: null, id: null, rv: false, fitKey: '', left: 0, sel: false, picked: new Set(), hot: null, armed: false, introOpen: store.get('mm-intro') !== 'done' };
const P = { start: '', end: '', p: '30', mode: '', show: 'all', sort: 'newest' };
const OPT = Object.assign({ width: 'normal', halo: true, fixes: true }, (() => { try { return JSON.parse(store.get('mm-opts') || '{}'); } catch { return {}; } })());
const WIDTH = { thin: .7, normal: 1, bold: 1.5 };
let MAP = null, D = null;                                  // the map; the open journey as the server sent it
const S = { piece: null, range: null, fix: null, pick: null, draw: null, hide: new Set(), only: false };
const $p = s => $(s, $('#panel'));

/* ---------------------------------------------------------------- url */
function readUrl() {
  const q = new URLSearchParams(location.search), today = todayKey();
  G.id = q.get('id') ? +q.get('id') : null; G.rv = q.get('rv') === '1';
  P.mode = q.get('mode') || ''; P.show = q.get('show') || (q.get('flag') === 'unchecked' ? 'unchecked' : q.get('flag') || (q.get('status') === 'raw' ? 'recorded' : q.get('status') === 'failed' ? 'failed' : 'all'));
  if (!SHOW_BY[P.show]) P.show = 'all';
  P.sort = SORT_BY[q.get('sort')] ? q.get('sort') : (store.get('mm-sort') && SORT_BY[store.get('mm-sort')] ? store.get('mm-sort') : 'newest');
  if (q.get('start') || q.get('end')) { P.end = q.get('end') || today; P.start = q.get('start') || shiftKey(P.end, -29); P.p = 'custom'; }
  else { const d = PERIODS.some(x => x[0] === q.get('p')) ? q.get('p') : (G.id && !q.get('p') ? '' : '30'); P.p = d; if (d) { P.end = today; P.start = shiftKey(today, -(+d - 1)); } }
}
function urlOf(over = {}) {
  const v = { ...P, id: G.id, rv: G.rv, ...over }, q = new URLSearchParams();
  if (v.id) q.set('id', v.id); if (v.id && v.rv) q.set('rv', '1');
  if (v.p === 'custom' || !v.p) { q.set('start', v.start); q.set('end', v.end); } else if (v.p !== '30') q.set('p', v.p);
  if (v.mode) q.set('mode', v.mode); if (v.show !== 'all') q.set('show', v.show); if (v.sort !== 'newest') q.set('sort', v.sort);
  const s = q.toString(); return location.pathname + (s ? '?' + s : '');
}
function go(over, replace) { Object.assign(P, over); if ('id' in over) { G.id = over.id; delete P.id; } if ('rv' in over) { G.rv = over.rv; delete P.rv; }
  const u = urlOf(); (replace ? history.replaceState : history.pushState).call(history, null, '', u); }
addEventListener('popstate', () => route());

/* ---------------------------------------------------------------- shell of the page */
root.insertAdjacentHTML('beforeend', `
<div class="trace-body" id="tbody">
  <aside class="panel s-half" id="panel" aria-labelledby="panel-title">
    <button class="grab" id="grab" type="button" aria-label="Resize the side panel"><span></span></button>
    <div class="panel-content">
      <div class="panel-header">
        <button type="button" class="tl-btn tl-btn--ghost tl-btn--sm tl-btn--circle" id="panel-close" aria-label="Close the panel" title="Close the panel">${svgBtn('left')}</button>
        <button type="button" class="tl-btn tl-btn--ghost tl-btn--sm tl-btn--circle" id="panel-back" aria-label="Back to all journeys" title="All journeys (Esc)" hidden>${svgBtn('left')}</button>
        <h2 class="panel-title" id="panel-title">Map matcher</h2>
        <span class="mm-head-actions" id="panel-actions"></span>
      </div>
      <div class="panel-body" id="panel-body"></div>
    </div>
  </aside>
  <div class="mapwrap" id="mapwrap">
    <div id="map" aria-label="Map"></div>
    <div class="map-button-cluster" role="toolbar" aria-label="Map controls"><div class="map-button-cluster__scroll">
      <button type="button" class="map-button-cluster__btn" id="btn-list" aria-controls="panel" aria-expanded="true" aria-label="List and tools" title="List and tools (L)">${svgBtn('list')}</button>
      <button type="button" class="map-button-cluster__btn" id="btn-opts" aria-haspopup="dialog" aria-expanded="false" aria-label="Map options" title="Map options">${svgBtn('sliders')}</button>
      <button type="button" class="map-button-cluster__btn" id="btn-help" aria-label="How this works" title="How this works">${svgBtn('help')}</button>
      <div class="map-button-cluster__divider" aria-hidden="true"></div>
      <button type="button" class="map-button-cluster__btn map-button-cluster__btn--muted" id="btn-fit" aria-label="Fit the view" aria-keyshortcuts="F" title="Fit the view (F)">${svgBtn('fit')}</button>
    </div></div>
    <div class="map-period" id="period">
      <button type="button" class="map-period__button map-period__button--square map-period__step" id="period-prev" aria-label="Earlier period" title="Earlier period">${svgBtn('left')}</button>
      <div class="period-picker" id="period-picker">
        <button type="button" class="map-period__button" id="period-btn" aria-haspopup="dialog" aria-expanded="false" aria-controls="period-panel">${svgBtn('cal')}<span class="truncate" id="period-label">Last 30 days</span></button>
        <div class="period-picker__panel" id="period-panel" role="dialog" aria-label="Choose the period" hidden></div>
      </div>
      <button type="button" class="map-period__button map-period__button--square map-period__step" id="period-next" aria-label="Later period" title="Later period">${svgBtn('right')}</button>
    </div>
    <div class="mm-optpop" id="optpop" role="dialog" aria-label="Map options" hidden></div>
    <div class="mm-drawbar" id="drawbar" hidden></div>
    <div class="mm-trackwrap" id="trackwrap" hidden></div>
    <div class="legend" id="legend" aria-hidden="true"></div>
    <div class="map-empty-state mm-empty" id="empty" hidden></div>
  </div>
</div>`);
const el = { panel: $('#panel'), body: $('#panel-body'), tbody: $('#tbody') };
document.title = 'Map matcher · Trace';

/* ---- the bottom sheet on a phone (as the Map page) ---- */
(() => {
  const grab = $('#grab'), order = ['s-peek', 's-half', 's-full'];
  const cur = () => order.find(c => el.panel.classList.contains(c)) || 's-half';
  const set = c => { order.forEach(o => el.panel.classList.toggle(o, o === c)); };
  window.mmSheet = { set, cur };
  let id = null, sy = 0, sh = 0, moved = false;
  grab.addEventListener('pointerdown', e => { id = e.pointerId; sy = e.clientY; sh = el.panel.offsetHeight; moved = false; grab.setPointerCapture(id); el.panel.classList.add('drag'); });
  grab.addEventListener('pointermove', e => { if (id == null) return; const dy = sy - e.clientY; if (Math.abs(dy) > 6) moved = true; el.panel.style.height = Math.max(110, Math.min(innerHeight - 90, sh + dy)) + 'px'; });
  const end = () => { if (id == null) return; id = null; el.panel.classList.remove('drag'); const f = el.panel.offsetHeight / (el.tbody.offsetHeight || 1); el.panel.style.height = '';
    set(!moved ? (cur() === 's-peek' ? 's-half' : cur() === 's-half' ? 's-full' : 's-half') : f < .3 ? 's-peek' : f < .72 ? 's-half' : 's-full'); };
  grab.addEventListener('pointerup', end); grab.addEventListener('pointercancel', end);
  grab.addEventListener('keydown', e => { if (e.key === 'ArrowUp') set(order[Math.min(2, order.indexOf(cur()) + 1)]); if (e.key === 'ArrowDown') set(order[Math.max(0, order.indexOf(cur()) - 1)]); });
})();
function panelOpen(on) {
  if (phone()) { window.mmSheet.set(on ? 's-half' : 's-peek'); return; }
  el.tbody.classList.toggle('panel-closed', !on); el.panel.toggleAttribute('inert', !on); $('#btn-list').setAttribute('aria-expanded', String(on));
  setTimeout(() => MAP && MAP.map && MAP.map.resize(), 320);
}
$('#panel-close').onclick = () => panelOpen(false);
$('#btn-list').onclick = () => { if (phone()) window.mmSheet.set(window.mmSheet.cur() === 's-peek' ? 's-half' : 's-peek'); else panelOpen(el.tbody.classList.contains('panel-closed')); };
$('#panel-back').onclick = () => back();
$('#btn-fit').onclick = () => fit();
$('#btn-help').onclick = () => { G.introOpen = true; store.set('mm-intro', 'show'); if (!G.id) { panelOpen(true); drawList(); const i = $('.mm-intro'); if (i) i.scrollIntoView({ block: 'nearest' }); } else go({ id: null, rv: false }), route(); };
setShortcuts([['j', 'Later journey'], ['k', 'Earlier journey'], ['Esc', 'Back to all journeys'], ['F', 'Fit the view'], ['L', 'Show or hide the list']]);

/* ---------------------------------------------------------------- map options + period pill */
function optPop() {
  const pop = $('#optpop'), seg = (k, opts) => '<div class="mm-seg" role="group">' + opts.map(([v, t]) => '<button type="button" data-o="' + k + '" data-v="' + v + '" aria-pressed="' + (OPT[k] === v) + '">' + t + '</button>').join('') + '</div>';
  pop.innerHTML = '<div class="mm-opt"><b>Route lines</b>' + seg('width', [['thin', 'Thin'], ['normal', 'Normal'], ['bold', 'Bold']]) + '</div>' +
    '<label class="mm-check"><input type="checkbox" data-o="halo"' + (OPT.halo ? ' checked' : '') + '> Highlight journeys that need a look</label>' +
    '<label class="mm-check"><input type="checkbox" data-o="fixes"' + (OPT.fixes ? ' checked' : '') + '> Show the GPS fixes on one journey</label>' +
    '<a class="mm-optlink" href="/?date=' + (G.id && D ? dayKeyOf(D.t0ms) : P.end) + '">' + icon('map') + 'Open this day on the Map</a>';
}
$('#btn-opts').onclick = e => { const pop = $('#optpop'); optPop(); pop.hidden = !pop.hidden; $('#btn-opts').setAttribute('aria-expanded', String(!pop.hidden)); e.stopPropagation(); };
$('#optpop').addEventListener('click', e => { const b = e.target.closest('[data-o]'); if (!b || b.tagName === 'INPUT') return; OPT[b.dataset.o] = b.dataset.v; saveOpts(); optPop(); });
$('#optpop').addEventListener('change', e => { const b = e.target.closest('input[data-o]'); if (!b) return; OPT[b.dataset.o] = b.checked; saveOpts(); });
function saveOpts() { store.set('mm-opts', JSON.stringify(OPT)); applyOpts(); }
function applyOpts() { if (!MAP) return; MAP.ov.width = WIDTH[OPT.width] || 1; MAP.ov.halo = OPT.halo; MAP.showFixes = OPT.fixes; MAP.apply(); }
document.addEventListener('pointerdown', e => {
  if (!e.target.closest('#optpop,#btn-opts')) { $('#optpop').hidden = true; $('#btn-opts').setAttribute('aria-expanded', 'false'); }
  if (!e.target.closest('#period-picker')) closePeriod();
});

const dLabel = k => fmtDate(Date.parse(k + 'T12:00:00Z'), { day: 'numeric', month: 'short', year: 'numeric' });
function periodLabel() {
  const pr = PERIODS.find(x => x[0] === P.p); if (pr) return pr[1];
  return P.start === P.end ? dLabel(P.start) : fmtDate(Date.parse(P.start + 'T12:00:00Z'), { day: 'numeric', month: 'short' }) + ' – ' + dLabel(P.end);
}
function closePeriod() { $('#period-panel').hidden = true; $('#period-btn').setAttribute('aria-expanded', 'false'); }
$('#period-btn').onclick = () => {
  const pp = $('#period-panel'); if (!pp.hidden) return closePeriod();
  const today = todayKey();
  pp.innerHTML = '<div class="period-picker__presets">' + PERIODS.map(([v, t]) => '<button type="button" class="tl-btn tl-btn--xs tl-preset' + (P.p === v ? ' is-on' : '') + '" data-p="' + v + '">' + t + '</button>').join('') + '</div>' +
    '<div class="mm-dates"><label><span>From</span><input type="date" id="pd-start" value="' + P.start + '" max="' + today + '"></label><label><span>To</span><input type="date" id="pd-end" value="' + P.end + '" max="' + today + '"></label>' +
    '<button type="button" class="btn sm primary" id="pd-go">Show</button></div><p class="muted mm-dates__note">At most 400 days at a time.</p>';
  pp.hidden = false; $('#period-btn').setAttribute('aria-expanded', 'true');
};
$('#period-panel').addEventListener('click', e => {
  const b = e.target.closest('[data-p]'); if (b) { closePeriod(); const t = todayKey(); go({ p: b.dataset.p, end: t, start: shiftKey(t, -(+b.dataset.p - 1)) }); return route(); }
  if (e.target.id === 'pd-go') { let a = $('#pd-start').value, z = $('#pd-end').value; if (!a || !z) return; if (z < a) [a, z] = [z, a];
    if ((Date.parse(z) - Date.parse(a)) / 864e5 > 399) a = shiftKey(z, -399);
    closePeriod(); go({ p: 'custom', start: a, end: z }); route(); }
});
function stepPeriod(dir) {
  const n = Math.round((Date.parse(P.end) - Date.parse(P.start)) / 864e5) + 1, today = todayKey();
  let a = shiftKey(P.start, dir * n), z = shiftKey(P.end, dir * n); if (z > today) { z = today; a = shiftKey(z, -(n - 1)); }
  if (a === P.start && z === P.end) return;
  go({ p: 'custom', start: a, end: z }); route();
}
$('#period-prev').onclick = () => stepPeriod(-1); $('#period-next').onclick = () => stepPeriod(1);

/* ---------------------------------------------------------------- the list (all journeys) */
async function loadList() {
  const key = P.start + '|' + P.end;
  if (G.listKey === key && !G.stale) return;
  G.loading = true; G.err = null; if (G.id == null) drawList();
  try {
    const d = await getJSON('matcher/journeys?' + new URLSearchParams({ start: P.start, end: P.end, limit: '1000' }));
    G.list = d.journeys || []; G.truncated = d.truncated; G.listKey = key; G.stale = false;
  } catch (e) { G.err = e; G.list = []; G.listKey = ''; }
  G.loading = false;
}
const view = () => G.list.filter(j => SHOW_BY[P.show](j) && (!P.mode || modesOf(j.modes)[P.mode] > 0)).sort(SORT_BY[P.sort] || SORT_BY.newest);
const byTime = list => list.slice().sort(SORT_BY.oldest);

function chips(j) {
  const c = [];
  if (j.status === 'failed') c.push('<span class="mm-flag mm-flag--unlinked">could not match</span>');
  else if (needsLook(j)) c.push('<span class="mm-flag mm-flag--low" title="' + esc(whyLook(j).join(', ')) + '">' + esc(whyLook(j)[0] || 'needs a look') + '</span>');
  if (j.checked) c.push('<span class="mm-flag mm-flag--ok" title="You looked at this match and passed it">' + ic('check') + 'checked</span>');
  if (j.flags.includes('nomap')) c.push('<span class="mm-flag" title="The map server has no map data here">no map here</span>');
  else if (j.status === 'raw') c.push('<span class="mm-flag">as recorded</span>');
  if (j.locked) c.push('<span class="mm-flag mm-flag--locked">locked</span>');
  if (j.edits) c.push('<span class="mm-flag mm-flag--edited">edited</span>');
  if (j.queued) c.push('<span class="mm-flag mm-flag--queued">waiting</span>');
  return c.join('');
}
function rowHtml(j, byDay) {
  const t0 = T0(j), t1 = T1(j), sub = byDay ? mins((t1 - t0) / 60000) : fmtDate(t0, { day: 'numeric', month: 'short' }) + ' · ' + mins((t1 - t0) / 60000);
  const ml = modeList(j.modes), tip = P.sort === 'apart' && apart(j) >= 0 ? 'Average distance between your GPS and the drawn line' : '';
  return '<div class="mm-row2' + (G.hot === j.id ? ' is-hot' : '') + (G.picked.has(j.id) ? ' is-picked' : '') + (j.status === 'failed' ? ' is-failed' : '') + '" data-id="' + j.id + '" role="' + (G.sel ? 'checkbox' : 'link') + '" tabindex="0"' + (G.sel ? ' aria-checked="' + G.picked.has(j.id) + '"' : '') + '>' +
    '<span class="mm-pick"><input type="checkbox" tabindex="-1"' + (G.picked.has(j.id) ? ' checked' : '') + '></span>' +
    '<div class="when">' + (byDay ? fmtTime(t0) : fmtTime(t0)) + '<span>' + esc(sub) + '</span></div>' +
    '<div class="what">' + ribbon(j) + '<div class="modes"><span class="ell">' + (ml.length ? ml.map(k => MODE_LABEL[k]).join(' → ') : '<span class="muted">' + (j.status === 'failed' ? 'failed' : 'no distance') + '</span>') + '</span>' + chips(j) + '</div></div>' +
    '<div class="dist" title="' + tip + '">' + (P.sort === 'apart' && apart(j) >= 0 ? Math.round(apart(j)) + ' m apart' : (j.km != null ? km(j.km) : '–')) + '</div></div>';
}
function drawList() {
  if (G.id != null) return;
  const body = el.body; $('#panel-title').textContent = 'Map matcher'; $('#panel-back').hidden = true; $('#panel-close').hidden = false; $('#panel-actions').innerHTML = '';
  const keep = $('.listwrap', body) ? $('.listwrap', body).scrollTop : 0;
  const all = G.list, vw = view(), tot = vw.reduce((a, j) => a + (j.km || 0), 0);
  const look = all.filter(needsLook), queued = all.filter(j => j.queued);
  const totals = {}; for (const j of all) for (const [k, v] of Object.entries(modesOf(j.modes))) totals[k] = (totals[k] || 0) + v;
  const sel = (id, label, opts, val) => '<select id="' + id + '" aria-label="' + label + '">' + opts.map(([v, t]) => '<option value="' + v + '"' + (v === val ? ' selected' : '') + '>' + esc(t) + '</option>').join('') + '</select>';
  let top = '<div class="mm-top"><div class="mm-sum">' + (G.loading ? 'Loading…' : '<b>' + plural(vw.length, 'journey') + '</b> · ' + km(tot) + ' km' + (vw.length !== all.length ? ' <span class="muted">of ' + int(all.length) + ' in ' + esc(periodLabel().toLowerCase()) + '</span>' : '')) + '</div>';
  if (all.length && (look.length || queued.length)) top += '<div class="mm-todo" role="group" aria-label="What needs doing">' +
    (look.length ? '<div class="mm-todo__row warn' + (P.show === 'look' ? ' on' : '') + '"><button type="button" class="mm-todo__main" data-a="show" data-v="look" aria-pressed="' + (P.show === 'look') + '" title="Show only these in the list"><b>' + int(look.length) + '</b><span><strong>' + (look.length === 1 ? 'needs' : 'need') + ' a look</strong><small>The line may be wrong somewhere</small></span></button><button type="button" class="btn sm primary" data-a="review">Review</button></div>' : '') +
    (queued.length ? '<div class="mm-todo__row' + (P.show === 'queued' ? ' on' : '') + '"><button type="button" class="mm-todo__main" data-a="show" data-v="queued" aria-pressed="' + (P.show === 'queued') + '" title="Show only these in the list"><b>' + int(queued.length) + '</b><span><strong>waiting for a run</strong><small>Changed, redrawn at the next match run</small></span></button></div>' : '') + '</div>';
  const tk = Object.keys(totals).sort((a, b) => totals[b] - totals[a]);
  if (tk.length) top += '<div class="mm-modes" role="group" aria-label="Show journeys with"><button type="button" class="' + (!P.mode ? 'on' : '') + '" data-a="mode" data-v="" aria-pressed="' + !P.mode + '">All</button>' +
    tk.map(k => '<button type="button" class="' + (P.mode === k ? 'on' : '') + '" data-a="mode" data-v="' + k + '" style="--mc:var(--m-' + k + ')" aria-pressed="' + (P.mode === k) + '" title="Only journeys with ' + MODE_LABEL[k].toLowerCase() + '"><i></i>' + MODE_LABEL[k] + '<span>' + km(totals[k]) + ' km</span></button>').join('') + '</div>';
  top += '<div class="mm-filters2">' + sel('f-show', 'Show', SHOW, P.show) + sel('f-sort', 'Sort', SORTS, P.sort) +
    '<details class="mm-more" id="mm-more"><summary class="map-period__button map-period__button--square" aria-label="More" title="More">' + svgBtn('more') + '</summary><div class="mm-more__pop">' +
    '<div class="muted mm-more__l">Matching uses the engine as it is: a change is redrawn at the next match run</div>' +
    '<button type="button" data-a="matchall"' + (vw.length ? '' : ' disabled') + '>' + ic('refresh') + (G.armed ? 'Sure? Match ' + plural(Math.min(vw.length, 100), 'journey') + ' again' : 'Match the journeys in this list again…') + '</button>' +
    '<button type="button" data-a="select">' + ic('check') + 'Choose journeys to match again…</button>' +
    '<button type="button" data-a="howto">' + ic('help') + 'How this works</button></div></details></div></div>';
  let list = '<div class="listwrap mm-list2" id="mm-list"><div class="feed">';
  if (G.err) list += '<div class="dw-alert">' + icon('info', 'ic20') + '<div><p><b>The Map matcher could not load.</b></p><p class="muted">' + (G.err.status === 404 ? 'The matcher service is not available yet.' : 'The server did not answer (' + esc(G.err.message) + ').') + '</p></div><button class="btn sm" data-a="retry" type="button">Try again</button></div>';
  else if (G.loading) list += '<div class="tl-skeleton"><div class="skel"></div><div class="skel"></div><div class="skel"></div><div class="skel"></div></div>';
  else {
    if (G.introOpen && all.length) list += '<div class="mm-intro"><div class="row"><b>How this works</b><button type="button" class="btn sm" data-a="gotit">Got it</button></div>' +
      '<p>Every line on the map is a journey Trace has drawn from your GPS. Lines are coloured by how you travelled; a glow means it may be wrong somewhere.</p>' +
      '<p>Click a line or a row to open it. Pick the right way of travelling for a stretch, say what to do with a gap, leave out a stray point, or put the points you recorded back. Nothing is deleted: every change is an entry you can undo, and the line is redrawn at the next match run.</p></div>';
    if (!vw.length) list += '<div class="mm-none">' + (all.length ? 'Nothing here with these filters.' : 'No journeys in this period.') + '</div>';
    const byDay = P.sort === 'newest' || P.sort === 'oldest';
    if (G.truncated) list += '<p class="muted mm-trunc">The list is cut at 1,000: pick a shorter period.</p>';
    if (byDay) { let day = '', run = [], out = '';
      const flush = () => { if (run.length) out += '<div class="mm-day"><span>' + esc(fmtDate(T0(run[0]), { weekday: 'short', day: 'numeric', month: 'short', year: 'numeric' })) + '</span><span class="num">' + km(run.reduce((a, j) => a + (j.km || 0), 0)) + ' km</span></div>' + run.map(j => rowHtml(j, true)).join(''); run = []; };
      for (const j of vw) { const dk = dayKeyOf(T0(j)); if (dk !== day) { flush(); day = dk; } run.push(j); } flush(); list += out;
    } else if (vw.length) list += '<div class="mm-day"><span>' + esc(SORTS.find(x => x[0] === P.sort)[1]) + '</span><span class="num">' + km(tot) + ' km</span></div>' + vw.map(j => rowHtml(j, false)).join('');
  }
  list += '</div></div>';
  let bar = '';
  if (G.sel) bar = '<div class="mm-selbar"><span>' + (G.picked.size ? plural(G.picked.size, 'journey') + ' selected' : 'Tap journeys to select them') + '</span><button type="button" class="btn sm primary" data-a="matchpicked"' + (G.picked.size ? '' : ' disabled') + '>Match again</button><button type="button" class="btn sm" data-a="unselect">Cancel</button></div>';
  body.innerHTML = '<div class="tab-content active">' + top + list + bar + '</div>';
  const lw = $('.listwrap', body); if (lw) lw.scrollTop = keep;
  drawLegend(); drawEmpty();
}
function drawLegend() {
  const lg = $('#legend'); if (!lg) return;
  if (G.id == null) {
    const ms = [...new Set(view().flatMap(j => modeList(j.modes)))].sort((a, b) => MODE_LABEL[a].localeCompare(MODE_LABEL[b]));
    lg.innerHTML = ms.map(k => '<span style="--mc:var(--m-' + k + ')"><i></i>' + MODE_LABEL[k] + '</span>').join('') + (OPT.halo && view().some(needsLook) ? '<span><i class="mm-glow"></i>needs a look</span>' : '');
  } else lg.innerHTML = '<span><i class="mm-dot mm-dot--kept"></i>kept fix</span><span><i class="mm-dot mm-dot--dropped"></i>left out</span><span><i class="mm-dot mm-dot--excl"></i>excluded by hand</span>';
}
function drawEmpty() {
  const e = $('#empty'); if (!e) return;
  if (G.id == null && !G.loading && !G.err && !G.list.length) { e.hidden = false; e.innerHTML = '<span>No journeys in ' + esc(periodLabel().toLowerCase()) + '</span>'; } else e.hidden = true;
}
/* what the map draws follows the list's filters */
function pushToMap() {
  if (!MAP) return;
  const vw = view(), q = new URLSearchParams({ start: P.start, end: P.end });
  MAP.setOverview({ url: location.origin + '/api/tiles/{z}/{x}/{y}.pbf?' + q, ids: vw.map(j => j.id), flagged: vw.filter(needsLook).map(j => j.id), hot: G.hot });
}
function setHot(id) { if (G.hot === id) return; G.hot = id; if (MAP) { MAP.ov.hot = id; MAP.apply(); } document.querySelectorAll('.mm-row2').forEach(r => r.classList.toggle('is-hot', +r.dataset.id === id)); }

/* where most journeys are (one holiday abroad must not shrink every other journey to a dot) */
async function fitAll(force) {
  const key = P.start + '|' + P.end + '|' + G.list.length;
  if (!MAP || !MAP.map || (!force && G.fitKey === key)) return;
  G.fitKey = key; G.left = 0; $('#btn-fit').classList.remove('is-wide');
  const bnd = async (a, z) => { try { const r = await getJSON('routes/bounds?' + new URLSearchParams({ start: a, end: z })); return r.bounds; } catch { return null; } };
  const full = await bnd(P.start, P.end);
  if (G.fitKey !== key || G.id != null) return;
  if (!full) return;
  let b = full;
  if (!force && (full[1][0] - full[0][0] > 1.2 || full[1][1] - full[0][1] > 1.8)) {
    const days = [...new Set(G.list.map(j => dayKeyOf(T0(j))))], pick = days.length > 24 ? days.filter((_, i) => i % Math.ceil(days.length / 24) === 0) : days;
    const bs = (await Promise.all(pick.map(d => bnd(d, d).then(x => x && { d, b: x })))).filter(Boolean);
    const mid = k => { const v = bs.map(x => (x.b[0][k] + x.b[1][k]) / 2).sort((p, q) => p - q); return v[Math.floor(v.length / 2)]; };
    if (bs.length >= 4) {
      const la = mid(0), lo = mid(1), near = bs.filter(x => Math.abs((x.b[0][0] + x.b[1][0]) / 2 - la) < 1.2 && Math.abs((x.b[0][1] + x.b[1][1]) / 2 - lo) < 1.8);
      if (near.length >= .6 * bs.length && near.length < bs.length) {
        b = [[Math.min(...near.map(x => x.b[0][0])), Math.min(...near.map(x => x.b[0][1]))], [Math.max(...near.map(x => x.b[1][0])), Math.max(...near.map(x => x.b[1][1]))]];
        const nd = new Set(near.map(x => x.d)); G.left = G.list.filter(j => !nd.has(dayKeyOf(T0(j)))).length;
      }
    }
  }
  if (G.fitKey !== key || G.id != null) return;
  MAP.fitTo([[b[0][1], b[0][0]], [b[1][1], b[1][0]]]); MAP.wide = [[full[0][1], full[0][0]], [full[1][1], full[1][0]]];
  drawFar();
}
function drawFar() {
  let b = $('#farbtn'); if (!G.left || G.id != null) { if (b) b.remove(); return; }
  if (!b) { b = h('button', 'btn sm mm-far'); b.id = 'farbtn'; b.type = 'button'; b.onclick = () => { MAP.fitTo(MAP.wide); G.left = 0; drawFar(); }; $('#mapwrap').append(b); }
  b.title = 'The map opened on where most of your journeys are'; b.textContent = 'Show ' + plural(G.left, 'journey') + ' further away';
}
function fit() { if (G.id != null) { if (MAP) MAP.fit(); } else { fitAll(true); } }

/* list interactions */
el.body.addEventListener('click', async e => {
  const row = e.target.closest('.mm-row2');
  if (row && G.id == null) { const id = +row.dataset.id; if (G.sel) { G.picked.has(id) ? G.picked.delete(id) : G.picked.add(id); return drawList(); } return openJourney(id); }
  const b = e.target.closest('[data-a]'); if (!b) return;
  const a = b.dataset.a;
  if (G.id == null) {
    if (a === 'show') { go({ show: P.show === b.dataset.v ? 'all' : b.dataset.v }, true); return afterFilter(); }
    if (a === 'mode') { go({ mode: P.mode === b.dataset.v ? '' : b.dataset.v }, true); return afterFilter(); }
    if (a === 'review') { const q = view().filter(needsLook); const l = (P.show === 'look' ? q : G.list.filter(needsLook)).sort(SORT_BY.newest); if (l.length) openJourney(l[0].id, true); return; }
    if (a === 'retry') { await loadList(); drawList(); pushToMap(); return fitAll(); }
    if (a === 'gotit') { G.introOpen = false; store.set('mm-intro', 'done'); return drawList(); }
    if (a === 'howto') { G.introOpen = true; store.set('mm-intro', 'show'); return drawList(); }
    if (a === 'select') { G.sel = true; G.picked = new Set(); return drawList(); }
    if (a === 'unselect') { G.sel = false; G.picked = new Set(); return drawList(); }
    if (a === 'matchall') { if (!G.armed) { G.armed = true; drawList(); $('#mm-more').open = true; return; } G.armed = false; return rematch(view().filter(j => !j.locked).slice(0, 100).map(j => j.id)); }
    if (a === 'matchpicked') { const ids = [...G.picked]; G.sel = false; G.picked = new Set(); return rematch(ids); }
  }
});
el.body.addEventListener('keydown', e => { const row = e.target.closest('.mm-row2'); if (row && (e.key === 'Enter' || e.key === ' ')) { e.preventDefault(); row.click(); } });
el.body.addEventListener('change', e => {
  if (e.target.id === 'f-show') { go({ show: e.target.value }, true); afterFilter(); }
  if (e.target.id === 'f-sort') { go({ sort: e.target.value }, true); store.set('mm-sort', e.target.value); drawList(); }
});
el.body.addEventListener('mouseover', e => { const r = e.target.closest('.mm-row2'); if (r && G.id == null) setHot(+r.dataset.id); });
el.body.addEventListener('mouseleave', () => { if (G.id == null) setHot(null); });
function afterFilter() { G.armed = false; drawList(); pushToMap(); }
async function rematch(ids) {
  if (!ids.length) return;
  let ok = 0; for (const id of ids) { try { await postJSON('matcher/journeys/' + id + '/recalculate', {}); ok++; } catch (e) { toast(e.message || 'Could not queue'); break; } }
  if (ok) { toast(plural(ok, 'journey') + ' queued for the next match run'); G.stale = true; await loadList(); drawList(); pushToMap(); }
}

/* ---------------------------------------------------------------- one journey */
async function fetchJourney(id, keep) {
  const d = await getJSON('matcher/journeys/' + encodeURIComponent(id));
  D = d; D.t0ms = Date.parse(d.t0); D.t1ms = Date.parse(d.t1);
  if (d.id !== +id) { G.id = d.id; history.replaceState(null, '', urlOf()); }      // a newer run replaced the journey: follow it
  if (!keep) { S.piece = null; S.range = null; S.fix = null; S.pick = null; }
  return d;
}
function openJourney(id, rv) { endDraw(); go({ id, rv: !!rv }); route(); }
function back() { endDraw(); go({ id: null, rv: false }); route(); }
async function showJourney() {
  const id = G.id;
  document.title = 'Journey · Map matcher · Trace';
  el.body.innerHTML = '<div class="tab-content active"><div class="tl-skeleton"><div class="skel"></div><div class="skel"></div><div class="skel"></div></div></div>';
  $('#panel-back').hidden = false; $('#panel-close').hidden = true; $('#period').classList.add('is-hidden'); $('#farbtn') && $('#farbtn').remove();
  try { await fetchJourney(id); } catch (e) {
    if (G.id !== id) return;
    el.body.innerHTML = '<div class="tab-content active mm-pad">' + (e.status === 404 ? '<div class="dw-empty"><h3>That journey is gone</h3><p>It was matched again as something else, or is not in the history.</p></div>' : '<div class="dw-alert">' + icon('info', 'ic20') + '<div><p><b>The journey could not load.</b></p><p class="muted">' + esc(e.message) + '</p></div></div>') + '<button class="btn sm" data-a="toall" type="button">All journeys</button></div>';
    return;
  }
  if (G.id !== D.id) return;
  if (!P.start || !P.p && !new URLSearchParams(location.search).get('start')) { P.p = 'custom'; P.end = shiftKey(dayKeyOf(D.t0ms), 14) > todayKey() ? todayKey() : shiftKey(dayKeyOf(D.t0ms), 14); P.start = shiftKey(dayKeyOf(D.t0ms), -15); }
  if (!G.list.length || G.listKey !== P.start + '|' + P.end) await loadList();
  if (MAP) { MAP.setView('one'); MAP.setData(D); MAP.sel = null; MAP.range = null; MAP.fix = null; applyOpts(); }
  if (phone()) window.mmSheet.set('s-half');
  render(); drawTrack(); drawLegend(); drawEmpty();
}
el.body.addEventListener('click', e => { if (e.target.dataset && e.target.dataset.a === 'toall') back(); });

const nav = () => {                                                       // earlier / later journey among the ones the list shows, in time order
  const l = byTime(G.rv ? G.list.filter(j => needsLook(j) || j.id === G.id).sort(SORT_BY.newest) : view().some(j => j.id === G.id) ? view() : G.list), i = l.findIndex(j => j.id === G.id);
  return { l, i, prev: i > 0 ? l[i - 1].id : null, next: i >= 0 && i < l.length - 1 ? l[i + 1].id : null };
};
function target() {
  if (S.range) return { t0: S.range[0], t1: S.range[1], label: 'Range ' + clock(S.range[0] * 1000) + '–' + clock(S.range[1] * 1000) };
  if (S.piece != null && D.pieces[S.piece]) { const p = D.pieces[S.piece], c = p.c;
    return { piece: S.piece, t0: c[0][2], t1: c[c.length - 1][2], label: 'Piece ' + (S.piece + 1) + ' (' + p.kind + ', ' + (MODE_LABEL[normMode(p.mode)] || p.mode).toLowerCase() + ', ' + span(c[0][2] * 1000, c[c.length - 1][2] * 1000) + ')' }; }
  return null;
}
const fixById = id => D.fixes.find(f => f[0] === id);
function selectPiece(i) { S.piece = i; if (i != null) S.range = null; closeChooser(); sync(); if (i != null && MAP) MAP.focusPiece(i); }
function selectFix(id) {
  const f = fixById(id); if (!f) return;
  if (S.pick) {                                       // picking a range: first click = start, second = end
    if (S.pick === 'start') { S.range = [f[1], f[1] + 1]; S.pick = 'end'; S.piece = null; }
    else { const a = Math.min(S.range[0], f[1]), b = Math.max(S.range[0], f[1]); S.range = b - a >= 1 ? [a, b] : null; S.pick = null; }
  } else S.fix = id;
  sync();
}
function showSpan(t0, t1) { S.range = [t0, t1]; S.piece = null; S.pick = null; sync(); if (MAP) MAP.focusSpan(t0, t1); }
function sync() {
  if (MAP) { MAP.sel = S.piece; MAP.range = S.range; MAP.fix = S.fix; MAP.showFixes = OPT.fixes; MAP.only = S.only; MAP.hide = S.hide; MAP.apply(); }
  render(); drawTrack(); drawBar();
}
async function act(name, body, msg, { undo = true, then } = {}) {
  try {
    const r = await postJSON('matcher/journeys/' + D.id + '/' + name, body || {});
    await fetchJourney(D.id, true);
    if (MAP) MAP.setData(D, { fit: false });
    sync(); G.stale = true;
    toast(msg, undo && name !== 'undo' ? { label: 'Undo', run: () => act('undo', {}, 'Undone', { undo: false }) } : null);
    if (then) then();
    return r;
  } catch (e) { toast(e.message || 'Could not save'); }
}
function describe(e) {
  const v = e.value || {}, t = e.t0 ? span(Date.parse(e.t0), Date.parse(e.t1)) : '';
  switch (e.kind) {
    case 'mode': return 'Mode set to ' + (v.mode === 'raw' ? 'as recorded' : (MODE_LABEL[normMode(v.mode)] || v.mode).toLowerCase()) + ' · ' + t;
    case 'keep_gap': return 'Keep the gap as recorded · ' + t;
    case 'force_gap': return 'Force a route across the gap · ' + t;
    case 'route_gap': return 'Route the gap (usual checks) · ' + t;
    case 'strength': return v.strength === 'strict' ? 'Strict matching' : 'Normal matching';
    case 'snap': return v.snap ? 'Snap detailed tracks to the map' : 'Keep detailed tracks as recorded';
    case 'split': return 'Split here · ' + clock(Date.parse(e.t0));
    case 'fix_flag': return (v.excluded ? 'Excluded ' : 'Brought back ') + plural((v.ids || []).length, 'fix', 'fixes');
    case 'checked': return v.checked === false ? 'Flagged again' : 'Marked checked (looks right)';
    case 'lock': return v.locked === false ? 'Unlocked' : 'Locked: never matched again';
    case 'recalc': return 'Match again requested';
    case 'revert_gps': return 'Put the points you recorded back';
    case 'drawn': return 'Drawn by you · ' + t + ' · ' + plural((v.points || []).length, 'point', 'points');
    case 'revoke': return 'Undo of edit ' + (v.id ?? '?');
    default: return e.kind;
  }
}
/* how the line was drawn: km by kind */
function drawnBar(d) {
  const by = {}; for (const p of d.pieces) { if (p.kind === 'unlinked') continue; const k = p.kind === 'matched' ? 'matched' : p.kind === 'filled' ? 'filled' : p.kind === 'straight' ? 'straight' : 'kept'; by[k] = (by[k] || 0) + (p.km || 0); }
  const tot = Object.values(by).reduce((a, b) => a + b, 0); if (!tot) return '';
  const L = { matched: 'on the map', filled: 'routed across a gap', straight: 'straight across a gap', kept: 'GPS kept as recorded' };
  return '<div class="mm-drawn" title="' + Object.keys(L).map(k => L[k]).join(' · ') + '">' + Object.keys(L).filter(k => by[k]).map(k => '<i class="mm-drawn--' + k + '" style="flex:' + by[k].toFixed(3) + '"></i>').join('') + '</div><ul class="mm-drawn__l">' +
    Object.keys(L).filter(k => by[k]).map(k => '<li><i class="mm-drawn--' + k + '"></i>' + km(by[k]) + ' km ' + L[k] + '</li>').join('') + '</ul>';
}
function render() {
  const d = D, body = el.body; if (!d || G.id == null) return;
  const t0 = d.t0ms, t1 = d.t1ms, nv = nav();
  $('#panel-title').textContent = fmtDate(t0, { weekday: 'short', day: 'numeric', month: 'short' }) + ', ' + span(t0, t1);
  $('#panel-actions').innerHTML = (d.checked ? '<span class="mm-flag mm-flag--ok" title="You looked at this match and passed it">' + ic('check') + 'Checked</span>' : '') +
    '<button type="button" class="tl-btn tl-btn--ghost tl-btn--sm tl-btn--circle" data-nv="' + (nv.prev || '') + '" ' + (nv.prev ? '' : 'disabled') + ' title="Earlier journey (k)" aria-label="Earlier journey">' + svgBtn('left') + '</button>' +
    '<button type="button" class="tl-btn tl-btn--ghost tl-btn--sm tl-btn--circle" data-nv="' + (nv.next || '') + '" ' + (nv.next ? '' : 'disabled') + ' title="Later journey (j)" aria-label="Later journey">' + svgBtn('right') + '</button>';
  const tg = target(), q = d.quality || {};
  const flags = [];
  if (d.status === 'failed') flags.push(['bad', 'The engine failed: ' + esc(d.error || 'no reason given')]);
  if (q.no_map_frac >= .25) flags.push(['warn', 'No map data here: Trace has no map for this area, so the GPS is kept as recorded.']);
  else if (d.status === 'raw') flags.push(['warn', 'Only the recorded GPS was drawn (nothing matched to the map).']);
  if (d.low_quality && d.status === 'ok') flags.push(['warn', 'Low quality: the line may not follow the real route.']);
  const nStr = d.pieces.filter(p => p.kind === 'straight').length, nUnl = d.pieces.filter(p => p.kind === 'unlinked').length;
  if (nStr) flags.push(['warn', plural(nStr, 'straight piece') + ' drawn where nothing was found.']);
  if (nUnl) flags.push(['bad', 'No route found for ' + plural(nUnl, 'piece') + ': counted in the distance but not drawn as a route.']);
  if (d.dropped) flags.push(['warn', plural(d.dropped, 'fix', 'fixes') + ' dropped by the engine itself (not listed: it keeps only the count).']);
  let html = '<div class="tab-content active mm-pad" id="mm-scroll">';
  html += '<p class="mm-sub">' + (d.km != null ? km(d.km) + ' km · ' : '') + int(d.n_in || 0) + ' fixes in · engine ' + esc(d.engine || '?') + ' · drawn ' + fmtDateTime(Date.parse(d.built_at)) + '</p>';
  if (G.rv) { const rq = nv.l.length ? G.list.filter(j => needsLook(j) || j.id === G.id).sort(SORT_BY.newest) : [], k = rq.findIndex(j => j.id === G.id);
    html += '<div class="mm-reviewbar"><b>Review</b><span>' + (k >= 0 ? (k + 1) + ' of ' + rq.length : rq.length + ' left') + '</span><button class="btn sm" data-a="endreview" type="button">Stop</button></div>'; }
  if (d.queued) html += '<div class="dw-alert mm-queued">' + icon('info', 'ic20') + '<div><p><b>Waiting for the next match run.</b></p><p class="muted">Your change is saved. The map redraws this journey after the next run (a few minutes after new data is processed).</p></div><button class="btn sm" data-a="reload" type="button">Reload</button></div>';
  if (d.locked) html += '<div class="dw-alert mm-locked">' + ic('lock', 'ic20') + '<div><p><b>Locked.</b> This journey is never matched again until you unlock it.</p></div></div>';
  html += flags.map(([k, t]) => '<div class="mm-note mm-note--' + k + '">' + ic('triangle') + '<span>' + t + '</span></div>').join('');

  /* needs a look: why, and the way out */
  const why = [];
  if (doubt(q) > .15) why.push(['<b>' + pct(doubt(q)) + '</b> ' + (q.unsure_frac != null ? 'of the journey is a straight line across gaps' : 'was left as plain GPS')]);
  if ((q.detour_line_m || 0) - (q.detour_hop_m || 0) >= 300 && q.detour_line_m >= 2.5 * Math.max(q.detour_hop_m || 0, 30)) why.push(['A long way round between two points', q.detour_t0, q.detour_t1]);
  if ((q.bulge_max_m || 0) > 100 && q.bulge_t0) why.push(['The line bends up to <b>' + int(q.bulge_max_m) + ' m</b> away from the GPS', q.bulge_t0, q.bulge_t1]);
  if ((q.p95 || 0) > 60) why.push(['Some fixes are far from the line (95% within ' + int(q.p95) + ' m)']);
  for (const [i, p] of d.pieces.entries()) if ((p.kind === 'straight' || p.kind === 'unlinked') && p.c && p.c.length > 1) why.push([(p.kind === 'unlinked' ? 'No route found' : 'Straight line across a gap') + ' · ' + km(p.km || 0) + ' km', p.c[0][2], p.c[p.c.length - 1][2]]);
  if (!d.locked && (d.low_quality || why.length) && !d.checked) {
    const nxt = G.rv ? nv.l.filter(j => needsLook(j) && j.id !== G.id).sort(SORT_BY.newest)[0] : null;
    html += '<section class="mm-card mm-look"><h2>' + ic('triangle') + 'Why this needs a look</h2>' + (why.length ? '<ul class="mm-why">' + why.slice(0, 6).map(([t, a, b]) => '<li><span>' + t + '</span>' + (a ? '<button class="btn sm" type="button" data-a="span" data-t0="' + a + '" data-t1="' + b + '">Show</button>' : '') + '</li>').join('') + '</ul>' : '') +
      '<p class="muted mm-hint">Often that is simply a path the map does not have. If the line is wrong, set how you travelled for that part (drag across the bar under the map), or leave out a stray fix.</p>' +
      '<div class="mm-btns"><button class="btn sm primary" type="button" data-a="looksright" title="Takes it off the list of journeys to look at. A new match is checked again.">' + ic('check') + 'Looks right</button>' +
      (nxt ? '<button class="btn sm" type="button" data-a="skip">Skip to the next</button>' : '') + '</div></section>';
  }
  if (d.checked) html += '<p class="mm-sub">You looked at this match and passed it. <button class="mm-link" type="button" data-a="checked">Flag it again</button></p>';

  /* tools */
  html += '<section class="mm-card"><h2>Fix it</h2><p class="mm-target ' + (tg ? '' : 'muted') + '">' + (tg ? '<b>' + esc(tg.label) + '</b>' : 'Drag across the bar under the map, click a line or a piece below, or pick a range of fixes.') +
    (S.pick ? ' <span class="mm-pickhint">Click the ' + S.pick + ' fix' + (S.pick === 'start' ? '' : ' of the range') + ' on the map…</span>' : '') + '</p>' +
    '<div class="mm-btns"><button class="btn sm' + (S.pick ? ' on' : '') + '" data-a="pick" type="button">' + icon('maximize') + (S.pick ? 'Cancel picking' : 'Pick a range of fixes') + '</button>' +
    '<button class="btn sm" data-a="draw" type="button"' + (tg && !S.draw ? '' : ' disabled') + ' title="' + (tg ? 'Click along where you really went; that stretch is drawn through your clicks and stays that way' : 'Pick a stretch first (drag across the bar under the map)') + '">' + ic('pen') + (S.draw ? 'Drawing…' : 'Draw this stretch') + '</button>' +
    (S.range || S.piece != null ? '<button class="btn sm" data-a="clear" type="button">' + icon('x') + 'Clear selection</button>' : '') + '</div>' +
    '<h3>Set mode for the selection</h3><div class="mm-btns">' + EDIT_MODES.map(m => '<button class="btn sm" data-a="mode" data-m="' + m + '" type="button"' + (tg ? '' : ' disabled') + ' style="--mc:var(--m-' + m + ')">' + (m === 'raw' ? icon('activity') : icon(MODE_ICON[m])) + (m === 'raw' ? 'As recorded' : MODE_LABEL[m]) + '</button>').join('') + '</div>' +
    '<h3>Gap in the selection</h3><div class="mm-btns"><button class="btn sm" data-a="gap" data-g="keep" type="button"' + (tg ? '' : ' disabled') + ' title="Leave the hole as the phone recorded it">Keep gap</button>' +
    '<button class="btn sm" data-a="gap" data-g="force" type="button"' + (tg ? '' : ' disabled') + ' title="Route across it even where the engine thinks that is not plausible">Force a route</button>' +
    '<button class="btn sm" data-a="gap" data-g="route" type="button"' + (tg ? '' : ' disabled') + ' title="Route it with the usual plausibility checks">Route it</button></div>' +
    '<h3>Whole journey</h3><div class="mm-btns">' +
    '<button class="btn sm" data-a="split" type="button"' + (S.fix != null ? '' : ' disabled') + ' title="Select a fix on the map first">' + ic('scissors') + 'Split at selected fix</button>' +
    '<button class="btn sm" data-a="strict" type="button" aria-pressed="' + d.strict + '" title="Gaps are never routed: a straight line across them">Strict matching</button>' +
    '<button class="btn sm" data-a="snap" type="button" aria-pressed="' + d.snap + '" title="Snap detailed tracks (watch, bike computer) to the map too">Snap detailed tracks</button>' +
    '<button class="btn sm" data-a="revert" type="button"' + (d.reverted ? ' aria-pressed="true"' : '') + ' title="Draw the plain GPS: nothing snapped, modes dropped. Undo brings the match back.">' + ic('history') + 'Put the points you recorded back</button>' +
    '<button class="btn sm" data-a="recalc" type="button" title="Match this journey again at the next run">' + ic('refresh') + 'Match again</button></div>' +
    '<div class="mm-btns mm-btns--end"><button class="btn sm" data-a="checked" type="button" aria-pressed="' + d.checked + '">' + ic('check') + (d.checked ? 'Checked' : 'Mark checked') + '</button>' +
    '<button class="btn sm" data-a="lock" type="button" aria-pressed="' + d.locked + '" title="Skip this journey in automatic runs">' + ic('lock') + (d.locked ? 'Unlock' : 'Lock') + '</button>' +
    '<button class="btn sm" data-a="undo" type="button"' + (d.history.some(e => e.kind !== 'revoke' && !e.revoked_by) ? '' : ' disabled') + '>' + ic('undo') + 'Undo last edit</button>' +
    '<a class="btn sm" href="/api/matcher/journeys/' + d.id + '/export.gpx" download>' + icon('download') + 'GPX</a><a class="btn sm" href="/api/matcher/journeys/' + d.id + '/export.geojson" download>' + icon('download') + 'GeoJSON</a></div></section>';

  /* how it was drawn */
  const bar = drawnBar(d);
  html += '<section class="mm-card"><h2>How it was drawn</h2>' + (bar || '<p class="muted">Nothing was drawn as a route.</p>') + (q.gap_m != null ? '<p class="muted mm-hint" title="The area between your GPS joined up and the drawn line, per metre of line. Large is not always wrong: a road logged once a minute bends away from the straight line.">On average the line is ' + (q.gap_m < 10 ? q.gap_m.toFixed(1) : int(q.gap_m)) + ' m from your GPS.</p>' : '') + '</section>';

  /* gaps */
  const gaps = d.pieces.map((p, i) => [p, i]).filter(([p]) => ['filled', 'straight', 'unlinked'].includes(p.kind) && p.c && p.c.length > 1);
  html += '<section class="mm-card"><h2>Gaps <span class="muted">' + gaps.length + '</span></h2>' + (gaps.length ? '<div class="mm-gaps">' + gaps.map(([p, i]) => {
    const c = p.c, a = c[0][2], z = c[c.length - 1][2];
    const what = p.kind === 'filled' ? 'Routed across the gap' : p.kind === 'unlinked' ? 'No route found: nothing joins these two points on the map' : 'Straight line across the gap';
    return '<div class="mm-gap' + (S.piece === i ? ' is-on' : '') + '"><div class="mm-gap__t"><b>' + esc(what) + '</b><span class="muted">' + span(a * 1000, z * 1000) + ' · ' + km(p.km || 0) + ' km</span></div>' +
      '<div class="mm-btns"><button class="btn sm" type="button" data-a="piece" data-i="' + i + '">Show on map</button>' +
      '<button class="btn sm" type="button" data-a="gappiece" data-g="keep" data-i="' + i + '">Keep gap</button>' + (p.kind !== 'filled' ? '<button class="btn sm" type="button" data-a="gappiece" data-g="force" data-i="' + i + '">Force a route</button>' : '') + '</div></div>';
  }).join('') + '</div>' : '<p class="muted">No gaps: the signal never dropped out for long.</p>') +
    '<p class="muted mm-hint">On the map a routed gap is dashed and a straight line is dotted. Strict matching (above) draws every gap as a straight line.</p></section>';

  /* pieces */
  html += '<section class="mm-card"><h2>Drawn line <span class="muted">' + d.pieces.length + ' pieces</span></h2><ol class="mm-pieces">' + d.pieces.map((p, i) => {
    const c = p.c || [], on = S.piece === i;
    return '<li><button type="button" class="mm-piece' + (on ? ' is-on' : '') + '" data-a="piece" data-i="' + i + '"><i style="--kc:' + kindColor(p.kind, p.mode) + '" class="mm-sw mm-sw--' + p.kind + '"></i>' +
      '<span class="mm-piece__k">' + esc(p.kind) + '</span><span class="muted">' + esc((MODE_LABEL[normMode(p.mode)] || p.mode).toLowerCase()) + '</span>' +
      '<span class="mm-piece__km">' + (p.km != null ? km(p.km) + ' km' : '') + '</span><span class="muted mm-piece__t">' + (c.length > 1 ? span(c[0][2] * 1000, c[c.length - 1][2] * 1000) : '') + '</span></button></li>';
  }).join('') + '</ol><div class="mm-kinds">' + KINDS.filter(k => d.pieces.some(p => p.kind === k)).map(k => '<label title="' + esc(KIND_HELP[k]) + '"><input type="checkbox" data-a="kind" data-k="' + k + '"' + (S.hide.has(k) ? '' : ' checked') + '><i class="mm-sw mm-sw--' + k + '" style="--kc:' + kindColor(k, k === 'matched' ? 'cycle' : 'unknown') + '"></i>' + k + '</label>').join('') + '</div></section>';

  /* fixes */
  const lo = d.left_out || {}, reasons = Object.entries(lo), sf = S.fix != null ? fixById(S.fix) : null;
  html += '<section class="mm-card"><h2>GPS fixes <span class="muted">' + int(d.kept) + ' kept' + (reasons.length ? ', ' + int(reasons.reduce((a, [, n]) => a + n, 0)) + ' left out' : '') + '</span></h2>' +
    '<p class="muted mm-hint">Duplicates, jumps and fixes too inaccurate to use. They stay in your archive.</p>' +
    '<div class="mm-btns"><label class="mm-check"><input type="checkbox" data-a="showfixes"' + (OPT.fixes ? ' checked' : '') + '> Show fixes</label><label class="mm-check"><input type="checkbox" data-a="onlydrop"' + (S.only ? ' checked' : '') + '> Only the ones left out</label></div>' +
    '<div class="mm-reasons">' + reasons.map(([r, n]) => '<span class="mm-flag mm-flag--' + (r === 'excluded' ? 'excl' : 'dropped') + '" title="' + esc(REASON_HELP[r] || r) + '">' + esc(r) + ' · ' + n + '</span>').join('') +
    (reasons.length ? '' : '<span class="muted">Every fix was used.</span>') + '</div>' + (d.truncated ? '<p class="muted">Only the first 20,000 fixes are shown.</p>' : '') +
    (sf ? '<div class="mm-fix"><b>Fix ' + sf[0] + '</b> · ' + clock(sf[1] * 1000) + ' · accuracy ' + (sf[4] != null ? int(sf[4]) + ' m' : 'unknown') + (sf[5] != null ? ' · ' + (sf[5] * 3.6).toFixed(1) + ' km/h' : '') + '<br>' +
      (sf[6] ? '<span class="mm-flag mm-flag--ok">kept</span>' : '<span class="mm-flag mm-flag--' + (sf[7] === 'excluded' ? 'excl' : 'dropped') + '">' + esc(sf[7]) + '</span> <span class="muted">' + esc(REASON_HELP[sf[7]] || '') + '</span>') +
      '<div class="mm-btns">' + (sf[7] === 'excluded' ? '<button class="btn sm" data-a="fix" data-ex="false" type="button">Bring this fix back</button>' : sf[6] ? '<button class="btn sm danger" data-a="fix" data-ex="true" type="button">Exclude this fix</button>' : '<span class="muted">Dropped automatically; the engine will not see it.</span>') +
      '<button class="btn sm" data-a="center" type="button">Centre on map</button></div></div>' : '<p class="muted mm-hint">Click a fix on the map to look at it, exclude it or split the journey there.</p>') +
    (S.range ? '<div class="mm-btns"><button class="btn sm danger" data-a="exrange" type="button">Exclude all kept fixes in the range</button></div>' : '') + '</section>';

  /* history */
  html += '<section class="mm-card"><h2>' + ic('history', 'ic16') + ' Edit history <span class="muted">' + d.history.length + '</span></h2>' + (d.history.length ? '<ol class="mm-hist">' + d.history.slice().reverse().map(e =>
    '<li class="' + (e.revoked_by ? 'is-revoked' : '') + (e.kind === 'revoke' ? ' is-revoke' : '') + '"><span>' + esc(describe(e)) + '</span><span class="muted">' + fmtDateTime(Date.parse(e.created_at)) + (e.revoked_by ? ' · undone' : '') + (e.source && e.source !== 'matcher' ? ' · ' + esc(e.source) : '') + '</span></li>').join('') + '</ol><p class="muted mm-hint">Every change is a new entry. Undo withdraws the latest one that is still in force.</p>'
    : '<p class="muted">No edits yet.</p>') + '</section></div>';
  const sc = $('#mm-scroll'), keep = sc ? sc.scrollTop : 0;
  body.innerHTML = html; const sc2 = $('#mm-scroll'); if (sc2) sc2.scrollTop = keep;
}
$('#panel-actions').addEventListener('click', e => { const b = e.target.closest('[data-nv]'); if (b && b.dataset.nv) openJourney(+b.dataset.nv, G.rv); });

el.body.addEventListener('click', async e => {
  const b = e.target.closest('[data-a]'); if (!b || !D || G.id == null) return;
  const a = b.dataset.a, tg = target();
  if (a === 'reload') { await fetchJourney(D.id, true); if (MAP) MAP.setData(D, { fit: false }); return sync(); }
  if (a === 'endreview') { go({ rv: false }, true); return render(); }
  if (a === 'piece') return selectPiece(+b.dataset.i === S.piece && b.closest('.mm-pieces') ? null : +b.dataset.i);
  if (a === 'span') return showSpan(+b.dataset.t0, +b.dataset.t1);
  if (a === 'pick') { S.pick = S.pick ? null : 'start'; if (S.pick) { S.range = null; S.piece = null; } return sync(); }
  if (a === 'draw' && tg && !S.draw) return startDraw(tg);
  if (a === 'clear') { S.range = null; S.piece = null; S.pick = null; return sync(); }
  if (a === 'center') { const f = fixById(S.fix); if (f && MAP) MAP.flyTo(f[3], f[2]); return; }
  if (a === 'mode' && tg) return act('mode', tg.piece != null ? { mode: b.dataset.m, piece: tg.piece } : { mode: b.dataset.m, t0: tg.t0, t1: tg.t1 }, 'Mode set');
  if (a === 'gap' && tg) return act('gap', tg.piece != null ? { action: b.dataset.g, piece: tg.piece } : { action: b.dataset.g, t0: tg.t0, t1: tg.t1 }, 'Gap setting saved');
  if (a === 'gappiece') return act('gap', { action: b.dataset.g, piece: +b.dataset.i }, 'Gap setting saved');
  if (a === 'split' && S.fix != null) { const f = fixById(S.fix); return act('split', { at: f[1] }, 'Split saved'); }
  if (a === 'strict') return act('strict', { strict: !D.strict }, D.strict ? 'Back to normal matching' : 'Strict matching on');
  if (a === 'snap') return act('snap', { snap: !D.snap }, D.snap ? 'Detailed tracks kept as recorded' : 'Detailed tracks will be snapped');
  if (a === 'revert') return act('revert', {}, 'Putting the points you recorded back');
  if (a === 'recalc') return act('recalculate', {}, 'Queued for the next match run', { undo: false });
  if (a === 'checked') return act('checked', { checked: !D.checked }, D.checked ? 'Flagged again' : 'Marked as checked');
  if (a === 'looksright') { const nxt = G.rv ? nav().l.filter(j => needsLook(j) && j.id !== D.id).sort(SORT_BY.newest)[0] : null;
    const cur = D.id; return act('checked', { checked: true }, 'Marked as checked', { then: () => { const j = G.list.find(x => x.id === cur); if (j) { j.checked = true; j.flags = j.flags.filter(f => f !== 'unchecked'); } if (nxt) openJourney(nxt.id, true); } }); }
  if (a === 'skip') { const l = G.list.filter(j => needsLook(j) && j.id !== D.id).sort(SORT_BY.newest); const i = l.findIndex(j => T0(j) < D.t0ms); const n = i >= 0 ? l[i] : l[0]; if (n) openJourney(n.id, true); return; }
  if (a === 'lock') return act('lock', { locked: !D.locked }, D.locked ? 'Unlocked' : 'Locked');
  if (a === 'undo') return act('undo', {}, 'Undone', { undo: false });
  if (a === 'fix' && S.fix != null) return act('fixes', { ids: [S.fix], excluded: b.dataset.ex === 'true' }, b.dataset.ex === 'true' ? 'Fix excluded' : 'Fix brought back');
  if (a === 'exrange' && S.range) { const ids = D.fixes.filter(f => f[6] && f[1] >= S.range[0] && f[1] <= S.range[1]).map(f => f[0]); if (ids.length) return act('fixes', { ids, excluded: true }, plural(ids.length, 'fix', 'fixes') + ' excluded'); }
});
el.body.addEventListener('change', e => {
  const b = e.target.closest('[data-a]'); if (!b || G.id == null) return;
  if (b.dataset.a === 'kind') { b.checked ? S.hide.delete(b.dataset.k) : S.hide.add(b.dataset.k); sync(); }
  if (b.dataset.a === 'showfixes') { OPT.fixes = b.checked; saveOpts(); sync(); }
  if (b.dataset.a === 'onlydrop') { S.only = b.checked; sync(); }
});

/* ---------------------------------------------------------------- Draw this stretch: click along where you really went; saved as one edit */
function drawBar() {
  const w = $('#drawbar'); if (!w) return;
  if (!S.draw) { w.hidden = true; w.innerHTML = ''; return; }
  const n = MAP && MAP.draw ? MAP.draw.pts.length : 0;
  w.hidden = false;
  w.innerHTML = '<div class="mm-drawbar__t"><b>Drawing ' + esc(span(S.draw.t0 * 1000, S.draw.t1 * 1000)) + '</b><span class="muted">' + (n ? plural(n, 'point', 'points') + ' · ' : '') +
    (phone() ? 'Tap' : 'Click') + ' along the way you went' + (n < 2 ? ', at least 2 points' : '') + '</span></div><div class="mm-drawbar__b">' +
    '<button class="btn sm" type="button" data-d="undo"' + (n ? '' : ' disabled') + ' title="Take the last point back (Backspace)">' + ic('undo') + 'Undo point</button>' +
    '<button class="btn sm" type="button" data-d="cancel" title="Leave without saving (Esc)">Cancel</button>' +
    '<button class="btn sm primary" type="button" data-d="save"' + (n >= 2 ? '' : ' disabled') + '>' + ic('check') + 'Save drawing</button></div>';
}
function startDraw(tg) {
  if (!MAP || !MAP.map) return toast('The map is not available, so there is nothing to draw on');
  closeChooser();
  S.draw = { t0: tg.t0, t1: tg.t1 }; S.pick = null; MAP.startDraw();
  if (phone()) window.mmSheet.set('s-peek');
  MAP.focusSpan(tg.t0, tg.t1, phone() ? { top: 150, left: 40, right: 40, bottom: Math.round(innerHeight * .3) } : { top: 90, left: 110, right: 110, bottom: 150 });
  sync();
}
function endDraw() { if (!S.draw) return; S.draw = null; if (MAP) MAP.endDraw(); if (phone()) window.mmSheet.set('s-half'); sync(); }
async function saveDraw() {
  if (!S.draw || S.saving || !MAP || !MAP.draw || MAP.draw.pts.length < 2) return;   // one save at a time (Enter + click)
  const d = S.draw, pts = MAP.draw.pts.slice();
  S.saving = true;
  try {
    await postJSON('matcher/journeys/' + D.id + '/draw', { t0: d.t0, t1: d.t1, points: pts });
  } catch (e) { return toast(e.message || 'Could not save the drawing'); }       // stay in draw mode: nothing is lost
  finally { S.saving = false; }
  S.draw = null; MAP.endDraw(); if (phone()) window.mmSheet.set('s-half');
  S.range = null; S.piece = null;
  await fetchJourney(D.id, true); MAP.setData(D, { fit: false }); sync(); G.stale = true;
  toast('Drawing saved', { label: 'Undo', run: () => act('undo', {}, 'Undone', { undo: false }) });
}
$('#drawbar').addEventListener('click', e => { const b = e.target.closest('[data-d]'); if (!b) return;
  if (b.dataset.d === 'undo') { MAP.undoPoint(); drawBar(); } else if (b.dataset.d === 'cancel') endDraw(); else saveDraw(); });

/* ---------------------------------------------------------------- the bar under the map: parts of the journey in time; drag across a stretch to set its mode */
function drawTrack() {
  const w = $('#trackwrap'); if (!w) return;
  if (G.id == null || !D) { w.hidden = true; closeChooser(); return; }
  const a = D.t0ms / 1000, z = D.t1ms / 1000, L = z - a || 1, pos = t => Math.max(0, Math.min(100, (t - a) / L * 100));
  const seg = D.pieces.map((p, i) => { const c = p.c || []; if (c.length < 2) return ''; const x0 = pos(c[0][2]), x1 = pos(c[c.length - 1][2]);
    return '<i class="mm-trk mm-trk--' + p.kind + (S.piece === i ? ' is-on' : '') + '" style="left:' + x0.toFixed(2) + '%;width:' + Math.max(.4, x1 - x0).toFixed(2) + '%;--kc:' + kindColor(p.kind, p.mode) + '" data-i="' + i + '" title="' + esc(p.kind + ' · ' + (MODE_LABEL[normMode(p.mode)] || p.mode) + ' ' + span(c[0][2] * 1000, c[c.length - 1][2] * 1000) + ' · ' + km(p.km || 0) + ' km') + '"></i>'; }).join('');
  const sel = S.range ? '<b class="mm-trk__sel" style="left:' + pos(S.range[0]).toFixed(2) + '%;width:' + Math.max(.4, pos(S.range[1]) - pos(S.range[0])).toFixed(2) + '%"></b>' : '';
  w.hidden = false;
  w.innerHTML = '<div class="mm-track" id="mm-track" role="group" aria-label="Journey timeline: click a part, or drag across a stretch, to change its mode">' + seg + sel + '</div><div class="mm-track__t"><span>' + fmtTime(D.t0ms) + '</span><span class="muted">drag across a stretch to set how you travelled</span><span>' + fmtTime(D.t1ms) + '</span></div><div class="mm-chooser" id="mm-chooser" hidden></div>';
}
(() => {
  let drag = null;
  const wrap = $('#trackwrap');
  const tAt = (x, tr) => { const r = tr.getBoundingClientRect(); return D.t0ms / 1000 + Math.max(0, Math.min(1, (x - r.left) / r.width)) * (D.t1ms - D.t0ms) / 1000; };
  wrap.addEventListener('pointerdown', e => { const tr = e.target.closest('#mm-track'); if (!tr || !D) return; drag = { tr, x0: e.clientX, t0: tAt(e.clientX, tr), id: e.pointerId, moved: false, hit: e.target.closest('.mm-trk') }; tr.setPointerCapture(e.pointerId); closeChooser(); });
  wrap.addEventListener('pointermove', e => { if (!drag) return; if (Math.abs(e.clientX - drag.x0) > 6) drag.moved = true;
    if (drag.moved) { const t = tAt(e.clientX, drag.tr); S.range = [Math.min(drag.t0, t), Math.max(drag.t0, t)]; S.piece = null; const s = $('.mm-trk__sel', wrap), a = D.t0ms / 1000, L = (D.t1ms - D.t0ms) / 1000;
      if (s) { s.style.left = ((S.range[0] - a) / L * 100) + '%'; s.style.width = Math.max(.4, (S.range[1] - S.range[0]) / L * 100) + '%'; } else { drawTrack(); } if (MAP) { MAP.range = S.range; MAP.apply(); } } });
  const end = e => { if (!drag) return; const d = drag; drag = null;
    if (d.moved && S.range && S.range[1] - S.range[0] >= 1) { sync(); openChooser(e.clientX); }
    else if (d.hit) selectPiece(+d.hit.dataset.i); else { S.range = null; sync(); } };
  wrap.addEventListener('pointerup', end); wrap.addEventListener('pointercancel', () => { drag = null; });
})();
function openChooser(x) {
  const c = $('#mm-chooser'); if (!c || !S.range) return;
  c.innerHTML = '<div class="mm-chooser__h"><b>Set mode</b><span class="muted">' + clock(S.range[0] * 1000) + '–' + clock(S.range[1] * 1000) + '</span><button type="button" class="tl-btn tl-btn--ghost tl-btn--xs" data-c="x" title="Cancel (Esc)" aria-label="Cancel">' + svgBtn('left').replace('m15 18-6-6 6-6', 'M18 6 6 18M6 6l12 12') + '</button></div><div class="mm-chooser__m">' +
    EDIT_MODES.map(m => '<button type="button" class="btn sm" data-c="' + m + '" style="--mc:var(--m-' + m + ')">' + (m === 'raw' ? icon('activity') : icon(MODE_ICON[m])) + (m === 'raw' ? 'As recorded' : MODE_LABEL[m]) + '</button>').join('') + '</div>';
  c.hidden = false; const wr = $('#trackwrap').getBoundingClientRect(); c.style.left = Math.max(8, Math.min(wr.width - c.offsetWidth - 8, x - wr.left - c.offsetWidth / 2)) + 'px';
}
function closeChooser() { const c = $('#mm-chooser'); if (c) c.hidden = true; }
$('#trackwrap').addEventListener('click', e => { const b = e.target.closest('[data-c]'); if (!b || !S.range) return; if (b.dataset.c === 'x') { closeChooser(); return; }
  const r = S.range; closeChooser(); act('mode', { mode: b.dataset.c, t0: r[0], t1: r[1] }, 'Mode set'); });

/* ---------------------------------------------------------------- keys */
addEventListener('keydown', e => {
  if (e.metaKey || e.ctrlKey || e.altKey || /^(INPUT|SELECT|TEXTAREA)$/.test(e.target.tagName) || e.target.isContentEditable) return;
  if (S.draw) {                                    // drawing a stretch: Backspace takes the last point back, Esc leaves, Enter saves
    if (e.key === 'Backspace') { e.preventDefault(); MAP.undoPoint(); drawBar(); }
    else if (e.key === 'Escape') endDraw();
    else if (e.key === 'Enter') saveDraw();
    return;
  }
  if (e.key === 'Escape') {
    if (!$('#period-panel').hidden) return closePeriod();
    if (!$('#optpop').hidden) { $('#optpop').hidden = true; return; }
    const c = $('#mm-chooser'); if (c && !c.hidden) { closeChooser(); return; }
    if (G.id != null) { if (S.pick || S.range || S.piece != null || S.fix != null) { S.pick = null; S.range = null; S.piece = null; S.fix = null; return sync(); } return back(); }
    if (G.sel) { G.sel = false; G.picked = new Set(); drawList(); }
    return;
  }
  if (e.key === 'f' || e.key === 'F') fit();
  if (e.key === 'l' || e.key === 'L') $('#btn-list').click();
  if (G.id != null && D && (e.key === 'j' || e.key === 'k')) { const n = nav(); const id = e.key === 'j' ? n.next : n.prev; if (id) openJourney(id, G.rv); }
});

/* ---------------------------------------------------------------- routing */
let routing = 0;
async function route() {
  if (S.draw) endDraw();
  const my = ++routing;
  readUrl();
  $('#period-label').textContent = periodLabel();
  if (G.id == null) {
    document.title = 'Map matcher · Trace'; D = null; $('#period').classList.remove('is-hidden'); $('#panel-back').hidden = true; $('#panel-close').hidden = false;
    if (MAP) { MAP.setView('all'); MAP.sel = null; }
    drawTrack(); G.armed = false;
    if (P.p === 'custom' || P.p) { G.stale = G.stale || false; }
    await loadList(); if (my !== routing) return;
    drawList(); pushToMap(); fitAll();
  } else {
    if (D && D.id !== G.id) { /* a different journey: rendered by showJourney */ }
    if (!P.start) { P.end = todayKey(); P.start = shiftKey(P.end, -29); }
    await showJourney();
    $('#period-label').textContent = periodLabel(); pushToMap();
  }
}
(async () => {
  MAP = new MatchMap($('#map'), { onPiece: i => selectPiece(i), onFix: fid => selectFix(fid), onRoute: id => openJourney(id), onDraw: () => drawBar(),
    onHover: (id, ll) => { setHot(id); if (id == null) { hover(null); return; } const j = G.list.find(x => x.id === id); if (j) hover(j, ll); } });
  let pop = null;
  const hover = (j, ll) => { if (!MAP.map) return; if (!j) { if (pop) pop.remove(); return; } if (!pop) pop = new MAP.L.Popup({ closeButton: false, closeOnClick: false, offset: 10, className: 'mm-pop' });
    pop.setLngLat(ll).setHTML('<b>' + esc(fmtDate(T0(j), { weekday: 'short', day: 'numeric', month: 'short' }) + ', ' + span(T0(j), T1(j))) + '</b><br>' + esc(modeList(j.modes).map(k => MODE_LABEL[k] + ' ' + km(modesOf(j.modes)[k])).join(' · ') || (j.km != null ? km(j.km) + ' km' : ''))).addTo(MAP.map); };
  try { await MAP.init(); applyOpts(); } catch (e) { $('#map').innerHTML = '<div class="mm-map__err">The map could not start (' + esc(e.message) + '). The list and tools still work.</div>'; MAP = null; }
  if (phone()) window.mmSheet.set('s-half');
  route();
})();
