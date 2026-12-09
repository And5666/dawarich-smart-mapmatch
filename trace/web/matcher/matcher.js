/* Trace Matching: click a journey, fix the part that is wrong.
   Two screens in one page, the map stays alive between them:
     all journeys   /matcher/?p=30&show=look&sort=worst&mode=cycle        (p = days, or start=&end= dates)
     one journey    /matcher/?id=N[&rv=1][&sel=piece:2|range:T0-T1|fix:ID]
   The inspector is built around a route ribbon: fixes are ticks, matched pieces are blocks in the
   travel colour, holes are hatched and straight joins dotted. Drag across it to select a stretch,
   click a block (or a piece on the map) to select that piece. Nothing selected: one sentence, the
   verdict and the journey actions. Something selected: what that stretch is now, the few actions
   that make sense, and a line saying what saving will change.
   Every edit appends a match_edit row and the server matches that journey again in the same request,
   so the page redraws at once. Only when the match fails or takes too long does the page keep the old
   line and say "waiting for the next match run": the background pass is the safety net.
   Keys: j later journey, k earlier journey, Esc back (clears a selection first), F fit, L list,
   arrows on the ribbon move the selection. Every time is in the server's time zone. */
import { mountNav, setShortcuts } from '/shell/nav.js';
import { $, esc, icon, getJSON, postJSON, km, int, plural, fmtDate, fmtTime, fmtDateTime, dayKeyOf, todayKey,
  shiftKey, MODE_LABEL, MODE_ICON, normMode, toast, store, TZ } from '/insights/common.js';
import { MatchMap, kindColor } from './matchmap.js';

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
  left: '<path d="m15 18-6-6 6-6"/>', right: '<path d="m9 18 6-6-6-6"/>',
  more: '<circle cx="12" cy="12" r="1"/><circle cx="19" cy="12" r="1"/><circle cx="5" cy="12" r="1"/>',
  chevron: '<path d="m6 9 6 6 6-6"/>',
  map: '<path d="M14.106 5.553a2 2 0 0 0 1.788 0l3.659-1.83A1 1 0 0 1 21 4.619v12.764a1 1 0 0 1-.553.894l-4.553 2.277a2 2 0 0 1-1.788 0l-4.212-2.106a2 2 0 0 0-1.788 0l-3.659 1.83A1 1 0 0 1 3 19.381V6.618a1 1 0 0 1 .553-.894l4.553-2.277a2 2 0 0 1 1.788 0z"/><path d="M15 5.764v15M9 3.236v15"/>',
};
const ic = (n, c = 'ic16') => X[n] ? '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" class="' + c + '" aria-hidden="true">' + X[n] + '</svg>' : icon(n, c);
const svgBtn = n => '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">' + X[n] + '</svg>';
const chev = '<svg class="mm-chev" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">' + X.chevron + '</svg>';

const EDIT_MODES = ['walk', 'cycle', 'drive', 'train', 'raw'];
const FLAG_LABEL = { straight: 'Straight pieces', unlinked: 'No route found', dropped: 'Fixes dropped', low: 'Low quality', unchecked: 'Not checked', edited: 'Edited', locked: 'Locked', queued: 'Waiting for a run', nomap: 'No map here' };
const KIND_LABEL = { matched: 'Matched', filled: 'Routed gap', straight: 'Straight gap', unlinked: 'No route', recorded: 'Recorded', raw: 'Raw GPS', join: 'Join', stay: 'Stay' };
const KIND_HELP = { matched: 'Snapped to the map', filled: 'Routed across a hole (dashed on the map)', straight: 'Straight line across a hole (dotted on the map)',
  recorded: 'Kept exactly as the phone recorded it', raw: 'Raw GPS, nothing snapped', join: 'A thin join between two pieces', unlinked: 'No route was found (red dashed on the map)' };
const KIND_NOW = { matched: 'Matched to the map', filled: 'Routed across a hole', straight: 'A straight line across a hole',
  unlinked: 'No route found', recorded: 'Kept as recorded', raw: 'Raw GPS, nothing snapped', join: 'A join between two pieces' };
const HOLE = new Set(['filled', 'straight', 'unlinked']);
const QUALITY = { matched: 'good', filled: 'warn', straight: 'warn', unlinked: 'crit', recorded: 'neutral', raw: 'neutral', join: 'neutral', stay: 'neutral' };
const REASON_HELP = { acc: 'Position too inaccurate', dubious: 'Flagged by the app as a GPS restart artefact', dup: 'Another fix or source covers the same minute / second',
  still: 'Claimed to be standing still while moving fast', jump: 'A spike: out and straight back', jitter: 'Standing-still scatter', excluded: 'Excluded by hand', dropped: 'Left out' };
const MODE_TEXT = m => m === 'raw' ? 'As recorded' : (MODE_LABEL[normMode(m)] || m || 'Unknown');
const MODE_VAR = m => '--m-' + (['walk', 'cycle', 'drive', 'train', 'flight', 'raw', 'unknown'].includes(m) ? m : 'unknown');
const clock = ms => new Date(ms).toLocaleTimeString('en-GB', { hour: '2-digit', minute: '2-digit', second: '2-digit', timeZone: TZ });
const span = (a, b) => fmtTime(a) + '–' + fmtTime(b);
const mins = m => m < 60 ? int(m) + ' min' : Math.floor(m / 60) + ' h ' + String(Math.round(m % 60)).padStart(2, '0') + ' min';
const pct = f => Math.round(f * 100) + '%';
const clamp = (v, a, b) => Math.max(a, Math.min(b, v));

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

/* ---------------------------------------------------------------- state */
const G = { list: [], listKey: '', loading: false, err: null, id: null, rv: false, fitKey: '', sel: false, picked: new Set(), hot: null,
  armed: false, stale: false, selParam: null, selDone: false, matchNote: null };
const P = { start: '', end: '', p: '30', mode: '', show: 'all', sort: 'newest' };
const OPT = Object.assign({ width: 'normal', halo: true, fixes: true }, (() => { try { return JSON.parse(store.get('mm-opts') || '{}'); } catch { return {}; } })());
const WIDTH = { thin: .7, normal: 1, bold: 1.5 };
let MAP = null, D = null;                                  // the map; the open journey as the server sent it
const S = { piece: null, range: null, fix: null, draw: null, only: false, hide: new Set(), open: { pieces: false, more: false }, saving: false };
const el = {};

/* ---------------------------------------------------------------- url */
function readUrl() {
  const q = new URLSearchParams(location.search), today = todayKey();
  G.id = q.get('id') ? +q.get('id') : null; G.rv = q.get('rv') === '1';
  G.selParam = q.get('sel') || null; G.selDone = false;
  P.mode = q.get('mode') || '';
  P.show = q.get('show') || (q.get('flag') === 'unchecked' ? 'unchecked' : q.get('flag') || (q.get('status') === 'raw' ? 'recorded' : q.get('status') === 'failed' ? 'failed' : 'all'));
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
function go(over, replace) {
  Object.assign(P, over); if ('id' in over) { G.id = over.id; delete P.id; } if ('rv' in over) { G.rv = over.rv; delete P.rv; }
  const u = urlOf(); (replace ? history.replaceState : history.pushState).call(history, null, '', u);
}
addEventListener('popstate', () => route());

/* ---------------------------------------------------------------- shell of the page */
root.insertAdjacentHTML('beforeend', `
<div class="trace-body" id="tbody">
  <aside class="panel s-half mm-panel" id="panel" aria-labelledby="panel-title">
    <button class="grab" id="grab" type="button" aria-label="Resize the panel"><span></span></button>
    <div class="panel-content" id="panel-content">
      <div class="mm-head" id="panel-head"></div>
      <div class="mm-scroll" id="panel-body"></div>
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
    <div class="legend" id="legend" aria-hidden="true"></div>
  </div>
</div>`);
el.panel = $('#panel'); el.body = $('#panel-body'); el.head = $('#panel-head'); el.tbody = $('#tbody');
document.title = 'Matching · Trace';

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
  el.tbody.classList.toggle('panel-closed', !on); el.panel.toggleAttribute('inert', !on);
  $('#btn-list').setAttribute('aria-expanded', String(on)); $('#btn-list').setAttribute('aria-label', on ? 'Hide the list and tools' : 'Show the list and tools');
  setTimeout(() => MAP && MAP.map && MAP.map.resize(), 320);
}
$('#btn-list').onclick = () => { if (phone()) window.mmSheet.set(window.mmSheet.cur() === 's-peek' ? 's-half' : 's-peek'); else panelOpen(el.tbody.classList.contains('panel-closed')); };
$('#btn-fit').onclick = () => fit();
$('#btn-help').onclick = () => { if (G.id != null) { go({ id: null, rv: false }); route().then(() => openHow()); } else openHow(); };
setShortcuts([['j', 'Later journey'], ['k', 'Earlier journey'], ['Esc', 'Back to all journeys'], ['F', 'Fit the view'], ['L', 'Show or hide the list'], ['← →', 'Move the selection on the ribbon']]);

/* ---------------------------------------------------------------- map options + period pill */
function optPop() {
  const pop = $('#optpop'), seg = (k, opts) => '<div class="seg-ctl" role="group" aria-label="Route line width">' + opts.map(([v, t]) =>
    '<button type="button" data-o="' + k + '" data-v="' + v + '" aria-pressed="' + (OPT[k] === v) + '">' + t + '</button>').join('') + '</div>';
  pop.innerHTML = '<p class="lab">Route lines</p>' + seg('width', [['thin', 'Thin'], ['normal', 'Normal'], ['bold', 'Bold']]) +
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
    '<button type="button" class="btn sm primary" id="pd-go">Show</button></div><p class="cap mm-dates__note">At most 400 days at a time.</p>';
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

function listRibbon(j) {
  const m = modesOf(j.modes), tot = Object.values(m).reduce((a, b) => a + b, 0);
  const keys = Object.keys(m).sort((a, b) => m[b] - m[a]);
  if (!tot) return '<span class="mm-row__ribbon"><i style="flex:1;background:var(--m-unknown)"></i></span>';
  return '<span class="mm-row__ribbon" aria-hidden="true">' + keys.map(k => '<i style="flex:' + m[k].toFixed(3) + ';background:var(--' + MODE_VAR(k).slice(2) + ')" title="' + MODE_TEXT(k) + ' ' + km(m[k]) + ' km"></i>').join('') + '</span>';
}
function listChips(j) {
  const c = [];
  if (j.status === 'failed') c.push('<span class="st crit"><i class="dot"></i>could not match</span>');
  else if (needsLook(j)) c.push('<span class="st warn" title="' + esc(whyLook(j).join(', ')) + '"><i class="dot"></i>' + esc(whyLook(j)[0] || 'needs a look') + '</span>');
  if (j.checked) c.push('<span class="st good"><i class="dot"></i>checked</span>');
  if (j.locked) c.push('<span class="st"><i class="dot"></i>locked</span>');
  if (j.flags.includes('nomap')) c.push('<span class="st"><i class="dot"></i>no map here</span>');
  else if (j.status === 'raw') c.push('<span class="st"><i class="dot"></i>as recorded</span>');
  if (j.edits) c.push('<span class="st"><i class="dot"></i>edited</span>');
  if (j.queued) c.push('<span class="st warn"><i class="dot"></i>waiting for a run</span>');
  return c.join('');
}
function rowHtml(j, byDay) {
  const t0 = T0(j), t1 = T1(j), ml = modeList(j.modes);
  return '<button type="button" class="mm-row' + (G.hot === j.id ? ' is-hot' : '') + (j.status === 'failed' ? ' is-failed' : '') + '" data-id="' + j.id + '">' +
    '<span class="mm-row__time num">' + fmtTime(t0) + '<small>' + mins((t1 - t0) / 60000) + '</small></span>' +
    '<span class="mm-row__mid">' + listRibbon(j) +
      '<span class="mm-row__meta"><span class="mm-row__modes">' + (ml.length ? ml.map(MODE_TEXT).join(' → ') : '<span class="muted">' + (j.status === 'failed' ? 'failed' : 'no distance') + '</span>') + '</span>' + listChips(j) + '</span>' +
    '</span>' +
    '<span class="mm-row__km num">' + (j.km != null ? km(j.km) + ' km' : '–') + '</span></button>';
}
function selectHtml(id, label, opts, val) {
  return '<select id="' + id + '" aria-label="' + label + '">' + opts.map(([v, t]) => '<option value="' + v + '"' + (v === val ? ' selected' : '') + '>' + esc(t) + '</option>').join('') + '</select>';
}
function listTop(all, vw, tot) {
  const look = all.filter(needsLook), queued = all.filter(j => j.queued);
  const totals = {}; for (const j of all) for (const [k, v] of Object.entries(modesOf(j.modes))) totals[k] = (totals[k] || 0) + v;
  let out = '<div class="mm-sumrow"><p class="mm-total"><b>' + (G.loading ? 'Loading…' : plural(vw.length, 'journey')) + '</b>' +
    (G.loading ? '' : ' · ' + km(tot) + ' km' + (vw.length !== all.length ? ' <span class="muted">of ' + int(all.length) + ' in ' + esc(periodLabel().toLowerCase()) + '</span>' : '')) + '</p></div>';
  if (all.length && (look.length || queued.length)) {
    out += '<div class="mm-needs">';
    if (look.length) out += '<div class="mm-needrow"><button type="button" class="mm-need" data-a="show" data-v="look" aria-pressed="' + (P.show === 'look') + '" title="Show only these in the list">' +
      '<b class="num">' + int(look.length) + '</b><span><strong>' + (look.length === 1 ? 'needs' : 'need') + ' a look</strong><small>The line may be wrong somewhere</small></span></button>' +
      '<button type="button" class="btn primary" data-a="review">Review</button></div>';
    if (queued.length) out += '<div class="mm-needrow"><button type="button" class="mm-need" data-a="show" data-v="queued" aria-pressed="' + (P.show === 'queued') + '" title="Show only these in the list">' +
      '<b class="num">' + int(queued.length) + '</b><span><strong>waiting for the next run</strong><small>Saved while the engine was busy; the next run draws it</small></span></button></div>';
    out += '</div>';
  }
  const tk = Object.keys(totals).sort((a, b) => totals[b] - totals[a]);
  if (tk.length) out += '<div class="mm-modechips" role="group" aria-label="Show journeys with">' +
    '<button type="button" class="chip' + (!P.mode ? ' is-on' : '') + '" data-a="mode" data-v="" aria-pressed="' + !P.mode + '">All</button>' +
    tk.map(k => '<button type="button" class="chip' + (P.mode === k ? ' is-on' : '') + '" data-a="mode" data-v="' + k + '" aria-pressed="' + (P.mode === k) + '" style="--mc:var(--' + MODE_VAR(k).slice(2) + ')" title="Only journeys with ' + MODE_TEXT(k).toLowerCase() + '">' +
      '<i class="dot" style="background:var(--' + MODE_VAR(k).slice(2) + ')"></i>' + MODE_TEXT(k) + ' <span class="num">' + km(totals[k]) + ' km</span></button>').join('') + '</div>';
  out += '<div class="mm-filters">' + selectHtml('f-show', 'Show', SHOW, P.show) + selectHtml('f-sort', 'Sort', SORTS, P.sort) +
    '<details class="mm-morelist" id="mm-more"><summary class="mm-morelist__sum icon-btn" aria-label="More list actions" title="More list actions">' + svgBtn('more') + '</summary>' +
    '<div class="mm-morelist__pop">' +
      '<p class="cap">Matching uses the engine as it is. Your edits are matched when you save; anything the engine could not finish is left to the next run.</p>' +
      '<button type="button" data-a="matchall"' + (vw.length ? '' : ' disabled') + '>' + ic('refresh') + (G.armed ? 'Sure? Match ' + plural(Math.min(vw.length, 100), 'journey') + ' again' : 'Match the journeys in this list again…') + '</button>' +
      '<button type="button" data-a="select">' + ic('check') + 'Choose journeys to match again…</button>' +
      '<button type="button" data-a="howto">' + ic('help') + 'How this works</button>' +
    '</div></details></div>';
  out += '<details class="mm-how" id="mm-how"><summary>How this works' + chev + '</summary><div class="mm-how__body">' +
    '<p>Every line on the map is a journey Trace has drawn from your GPS. Lines are coloured by how you travelled; a warning colour means it may be wrong somewhere.</p>' +
    '<p>Open a journey and drag across the ribbon, or click a piece on the map. Pick the right way of travelling for a stretch, say what to do with a hole, leave out a stray fix, or draw the way you really went. Nothing is deleted: every change is an entry you can undo, and the journey is matched again as soon as you save (if the engine cannot finish, it waits for the next run).</p></div></details>';
  return out;
}
function drawList() {
  if (G.id != null) return;
  renderHead();
  const body = el.body, keep = body.scrollTop;
  const all = G.list, vw = view(), tot = vw.reduce((a, j) => a + (j.km || 0), 0);
  let html = '<div class="mm-listtop">' + listTop(all, vw, tot) + '</div>';
  if (G.err) html += '<div class="mm-state">' + icon('info', 'ic20') + '<div><p><b>The journeys could not load.</b></p><p class="muted">' +
    (G.err.status === 404 ? 'The matcher service is not available yet.' : 'The server did not answer (' + esc(G.err.message) + ').') + '</p></div><button class="btn sm" data-a="retry" type="button">Try again</button></div>';
  else if (G.loading) html += '<div class="mm-load" aria-hidden="true"><div class="ld"></div><div class="ld"></div><div class="ld"></div></div>';
  else if (!vw.length) html += '<div class="mm-state mm-state--empty"><p>' + (all.length ? 'Nothing here with these filters.' : 'No journeys in ' + esc(periodLabel().toLowerCase()) + '.') + '</p>' +
    '<p class="muted">' + (all.length ? '' : 'Journeys appear here after the next match run has drawn them.') + '</p></div>';
  else {
    let list = '<div class="mm-days" id="mm-days">';
    if (G.truncated) list += '<p class="cap mm-trunc">The list is cut at 1,000: pick a shorter period.</p>';
    const byDay = P.sort === 'newest' || P.sort === 'oldest';
    if (byDay) {
      let day = '', run = [], out = '';
      const flush = () => {
        if (!run.length) return;
        out += '<div class="mm-day"><span>' + esc(fmtDate(T0(run[0]), { weekday: 'short', day: 'numeric', month: 'short', year: 'numeric' })) + '</span>' +
          '<span class="num">' + km(run.reduce((a, j) => a + (j.km || 0), 0)) + ' km</span></div>' + run.map(j => rowHtml(j, true)).join('');
        run = [];
      };
      for (const j of vw) { const dk = dayKeyOf(T0(j)); if (dk !== day) { flush(); day = dk; } run.push(j); } flush(); list += out;
    } else if (vw.length) list += '<div class="mm-day"><span>' + esc((SORTS.find(x => x[0] === P.sort) || ['', ''])[1]) + '</span><span class="num">' + km(tot) + ' km</span></div>' + vw.map(j => rowHtml(j, false)).join('');
    list += '</div>';
    html += list;
  }
  html += '<div class="mm-live" id="mm-live" role="status" aria-live="polite"></div>';
  if (G.sel) html += '<div class="mm-selbar"><span>' + (G.picked.size ? plural(G.picked.size, 'journey') + ' selected' : 'Open journeys to select them') + '</span>' +
    '<button type="button" class="btn sm primary" data-a="matchpicked"' + (G.picked.size ? '' : ' disabled') + '>Match again</button><button type="button" class="btn sm" data-a="unselect">Cancel</button></div>';
  const back = document.activeElement && document.activeElement.id;
  body.innerHTML = html;
  body.scrollTop = keep;
  if (back && /^(f-show|f-sort)$/.test(back)) { const n = $('#' + back); if (n) n.focus({ preventScroll: true }); }
  drawLegend();
}
function drawLegend() {
  const lg = $('#legend'); if (!lg) return;
  if (G.id == null || !D) { lg.innerHTML = ''; return; }
  const top = modeList(D.modes)[0] || 'unknown', colour = kindColor('matched', top);
  lg.innerHTML = '<span><i class="mm-lg-raw"></i>Raw GPS</span>' +
    '<span><i class="mm-lg-matched" style="--mc:' + colour + '"></i>Matched route</span>' +
    '<span><i class="mm-dot mm-dot--dropped"></i>left out</span>' +
    '<span><i class="mm-dot mm-dot--excl"></i>excluded</span>' +
    '<span><i class="mm-dot mm-dot--moved"></i>moved</span>';
}
function renderHead() {
  if (G.id == null) {
    el.head.innerHTML = '<header class="ph mm-ph"><h1 id="panel-title">Matching</h1>' +
      '<p class="sub">Every journey Trace has drawn from your GPS. Open one to fix the part that is wrong.</p></header>';
    document.title = 'Matching · Trace';
    return;
  }
  if (!D) {
    el.head.innerHTML = '<div class="mm-jhead"><div class="mm-jrow"><button type="button" class="icon-btn" data-a="back" aria-label="All journeys" title="All journeys">' + svgBtn('left') + '</button>' +
      '<p class="mm-when" id="panel-title"><span>Journey</span><b>Loading…</b></p></div></div>';
    return;
  }
  const v = verdict(D), last = lastLive(), nv = nav();
  const undoWhat = last ? describe(last) : 'Nothing to undo yet';
  el.head.innerHTML = '<div class="mm-jhead">' +
    '<div class="mm-jrow">' +
      '<button type="button" class="icon-btn" data-a="back" aria-label="All journeys" title="All journeys (Esc)">' + svgBtn('left') + '</button>' +
      '<p class="mm-when" id="panel-title"><span>' + esc(fmtDate(D.t0ms, { weekday: 'short', day: 'numeric', month: 'short', year: 'numeric' })) + '</span><b class="num">' + span(D.t0ms, D.t1ms) + '</b></p>' +
      '<button type="button" class="mm-undo" data-a="undo"' + (last ? '' : ' disabled') + ' aria-label="' + esc(last ? 'Undo the last change: ' + undoWhat : 'Nothing to undo yet') + '" title="' + esc(last ? 'Undo the last change: ' + undoWhat : 'Nothing to undo yet') + '">' +
        ic('undo') + '<span class="mm-undo__lb">Undo</span><small class="mm-undo__w">' + esc(last ? short(last) : 'nothing yet') + '</small></button>' +
    '</div>' +
    '<div class="mm-jstats">' +
      '<span class="num"><b>' + km(D.km) + '</b> km</span>' +
      '<span class="num">' + mins((D.t1ms - D.t0ms) / 60000) + '</span>' +
      '<span class="num"><b>' + int(D.n_in || 0) + '</b> fixes</span>' +
      '<span class="st ' + v.tone + '"><i class="dot"></i>' + esc(v.short) + '</span>' +
      (D.locked ? '<span class="chip">' + ic('lock') + 'locked</span>' : '') +
    '</div>' +
    (nv.prev || nv.next ? '<div class="mm-jnav"><button type="button" class="btn sm ghost" data-a="prev"' + (nv.prev ? '' : ' disabled') + ' title="Earlier journey (k)">' + svgBtn('left') + 'Earlier</button>' +
      '<button type="button" class="btn sm ghost" data-a="next"' + (nv.next ? '' : ' disabled') + ' title="Later journey (j)">Later' + svgBtn('right') + '</button></div>' : '') +
    '</div>';
}
function pushToMap() {
  if (!MAP) return;
  const vw = view(), q = new URLSearchParams({ start: P.start, end: P.end });
  MAP.setOverview({ url: location.origin + '/api/tiles/{z}/{x}/{y}.pbf?' + q, ids: vw.map(j => j.id), flagged: vw.filter(needsLook).map(j => j.id), hot: G.hot });
}
function setHot(id) { if (G.hot === id) return; G.hot = id; if (MAP) { MAP.ov.hot = id; MAP.apply(); } document.querySelectorAll('.mm-row').forEach(r => r.classList.toggle('is-hot', +r.dataset.id === id)); }
async function fitAll(force) {
  const key = P.start + '|' + P.end + '|' + G.list.length;
  if (!MAP || !MAP.map || (!force && G.fitKey === key)) return;
  G.fitKey = key;
  try {
    const r = await getJSON('routes/bounds?' + new URLSearchParams({ start: P.start, end: P.end }));
    if (G.fitKey !== key || G.id != null || !r.bounds) return;
    MAP.fitTo([[r.bounds[0][1], r.bounds[0][0]], [r.bounds[1][1], r.bounds[1][0]]]);
  } catch (e) { /* no routes in the period: the map keeps its view */ }
}
function fit() { if (G.id != null) { if (MAP) MAP.fit(); } else fitAll(true); }

/* list interactions */
el.body.addEventListener('click', async e => {
  const row = e.target.closest('.mm-row');
  if (row && G.id == null) { const id = +row.dataset.id; if (G.sel) { G.picked.has(id) ? G.picked.delete(id) : G.picked.add(id); return drawList(); } return openJourney(id); }
  const b = e.target.closest('[data-a]'); if (!b) return;
  const a = b.dataset.a;
  if (G.id == null) {
    if (a === 'show') { go({ show: P.show === b.dataset.v ? 'all' : b.dataset.v }, true); return afterFilter(); }
    if (a === 'mode') { go({ mode: P.mode === b.dataset.v ? '' : b.dataset.v }, true); return afterFilter(); }
    if (a === 'review') { const q = G.list.filter(needsLook).sort(SORT_BY.newest); if (q.length) openJourney(q[0].id, true); return; }
    if (a === 'retry') { await loadList(); drawList(); pushToMap(); return fitAll(); }
    if (a === 'howto') return openHow();
    if (a === 'select') { G.sel = true; G.picked = new Set(); return drawList(); }
    if (a === 'unselect') { G.sel = false; G.picked = new Set(); return drawList(); }
    if (a === 'matchall') { if (!G.armed) { G.armed = true; drawList(); $('#mm-more').open = true; return; } G.armed = false; return rematch(view().filter(j => !j.locked).slice(0, 100).map(j => j.id)); }
    if (a === 'matchpicked') { const ids = [...G.picked]; G.sel = false; G.picked = new Set(); return rematch(ids); }
  }
});
el.body.addEventListener('keydown', e => { const row = e.target.closest('.mm-row'); if (row && (e.key === 'Enter' || e.key === ' ')) { e.preventDefault(); row.click(); } });
el.body.addEventListener('change', e => {
  if (e.target.id === 'f-show') { go({ show: e.target.value }, true); afterFilter(); }
  if (e.target.id === 'f-sort') { go({ sort: e.target.value }, true); store.set('mm-sort', e.target.value); drawList(); }
});
el.body.addEventListener('mouseover', e => { const r = e.target.closest('.mm-row'); if (r && G.id == null) setHot(+r.dataset.id); });
el.body.addEventListener('mouseleave', () => { if (G.id == null) setHot(null); });
el.body.addEventListener('toggle', e => {
  if (e.target.id === 'mm-pieces') S.open.pieces = e.target.open;
  if (e.target.id === 'mm-more') S.open.more = e.target.open;
}, true);
function afterFilter() { G.armed = false; drawList(); pushToMap(); }
function openHow() {
  if (G.id != null) { go({ id: null, rv: false }); return route().then(() => openHow()); }
  panelOpen(true);
  const d = $('#mm-how'); if (d) { d.open = true; d.scrollIntoView({ block: 'nearest' }); }
}
async function rematch(ids) {
  if (!ids.length) return;
  let ok = 0;
  for (const id of ids) { try { await postJSON('matcher/journeys/' + id + '/recalculate', { queue: true }); ok++; } catch (e) { toast(e.message || 'Could not queue'); break; } }
  if (ok) { toast(plural(ok, 'journey') + ' queued for the next match run'); G.stale = true; await loadList(); drawList(); pushToMap(); }
}

/* ---------------------------------------------------------------- one journey */
function applyDetail(d) {
  D = d; D.t0ms = Date.parse(d.t0); D.t1ms = Date.parse(d.t1);
  if (G.id !== d.id) { G.id = d.id; history.replaceState(null, '', urlOf()); }      // a newer run replaced the journey: follow it
  return d;
}
async function fetchJourney(id, keep) {
  const d = await getJSON('matcher/journeys/' + encodeURIComponent(id));
  applyDetail(d);
  if (!keep) { S.piece = null; S.range = null; S.fix = null; }
  return d;
}
function openJourney(id, rv) { endDraw(); go({ id, rv: !!rv }); route(); }
function back() { endDraw(); go({ id: null, rv: false }); route(); }
async function showJourney() {
  const id = G.id;
  G.matchNote = null;
  document.title = 'Journey · Matching · Trace';
  renderHead();
  el.body.innerHTML = '<div class="mm-load" aria-hidden="true"><div class="ld"></div><div class="ld"></div><div class="ld"></div></div>';
  $('#period').classList.add('is-hidden');
  try { await fetchJourney(id); } catch (e) {
    if (G.id !== id) return;
    el.body.innerHTML = '<div class="mm-state">' + icon('info', 'ic20') + '<div><p><b>' + (e.status === 404 ? 'That journey is gone.' : 'The journey could not load.') + '</b></p>' +
      '<p class="muted">' + esc(e.status === 404 ? 'It was matched again as something else, or is not in the history.' : e.message) + '</p></div>' +
      '<button class="btn sm" data-a="back" type="button">All journeys</button></div>';
    return;
  }
  if (G.id !== D.id) return;
  if (!P.start || !P.p && !new URLSearchParams(location.search).get('start')) { P.p = 'custom'; P.end = shiftKey(dayKeyOf(D.t0ms), 14) > todayKey() ? todayKey() : shiftKey(dayKeyOf(D.t0ms), 14); P.start = shiftKey(dayKeyOf(D.t0ms), -15); }
  if (!G.list.length || G.listKey !== P.start + '|' + P.end) await loadList();
  if (MAP) { MAP.setView('one'); MAP.setData(D); MAP.sel = null; MAP.range = null; MAP.fix = null; applyOpts(); }
  const fromUrl = !!(G.selParam && !G.selDone);
  applySelParam();
  if (phone()) window.mmSheet.set('s-half');
  render();
  if (fromUrl && (S.piece != null || S.range || S.fix != null)) setTimeout(focusSel, 60);
}
function focusSel() {
  if (!MAP || !MAP.map) return;
  const tg = target();
  if (tg) MAP.focusSpan(tg.t0, tg.t1);
  else if (S.fix != null) { const f = fixById(S.fix); if (f) MAP.flyTo(f[3], f[2]); }
}
function applySelParam() {
  S.piece = null; S.range = null; S.fix = null;
  const p = G.selParam; if (!p || G.selDone) return; G.selDone = true;
  let m = /^piece:(\d+)$/.exec(p); if (m) { const i = +m[1]; if (D.pieces[i]) S.piece = i; return; }
  m = /^range:(-?\d+)-(-?\d+)$/.exec(p); if (m) { const a = +m[1], b = +m[2]; if (a < b) S.range = [a, b]; return; }
  m = /^fix:(\d+)$/.exec(p); if (m && fixById(+m[1])) S.fix = +m[1];
}

/* ---- what a stretch is now, and what the few actions will do ---- */
const pieceSpan = i => { const c = (D.pieces[i] || {}).c || []; return c.length > 1 ? [c[0][2], c[c.length - 1][2]] : null; };
const fixById = id => (D.fixes || []).find(f => f[0] === id);
function target() {
  if (S.range) return { kind: 'range', t0: S.range[0], t1: S.range[1], piece: null };
  if (S.piece != null && D.pieces[S.piece]) { const sp = pieceSpan(S.piece); if (sp) return { kind: 'piece', t0: sp[0], t1: sp[1], piece: S.piece }; }
  return null;
}
function rangeInfo(t0, t1) {
  let km2 = 0; const kinds = new Set(), modes = {};
  for (const p of D.pieces) {
    const c = p.c || []; if (c.length < 2) continue;
    const a = c[0][2], z = c[c.length - 1][2], ov = Math.min(z, t1) - Math.max(a, t0);
    if (ov <= 0) continue;
    const frac = z > a ? ov / (z - a) : 1;
    km2 += (p.km || 0) * frac; kinds.add(p.kind); modes[p.mode] = (modes[p.mode] || 0) + frac;
  }
  const mode = Object.keys(modes).sort((a, b) => modes[b] - modes[a])[0] || null;
  return { km: km2, kinds: [...kinds], mode, holes: kinds.has('filled') || kinds.has('straight') || kinds.has('unlinked') };
}
function keptInRange(t0, t1) { return (D.fixes || []).filter(f => f[6] && f[1] >= t0 && f[1] <= t1).length; }
function verdict(d) {
  const q = d.quality || {};
  if (d.status === 'failed') return { tone: 'crit', short: 'could not match', text: 'The engine could not match this journey: ' + esc(d.error || 'no reason given') + '.' };
  if (q.no_map_frac >= .25) return { tone: 'warn', short: 'no map here', text: 'There is no map data here, so the GPS was kept as recorded.' };
  if (d.status === 'raw') return { tone: 'warn', short: 'kept as recorded', text: 'Nothing was matched to the map: the journey is kept exactly as the phone recorded it.' };
  const why = [], dt = doubt(q);
  if (dt > .15) why.push(pct(dt) + (q.unsure_frac != null ? ' is a straight line across gaps' : ' was left as plain GPS'));
  if ((q.bulge_max_m || 0) > 100) why.push('the line bends up to ' + int(q.bulge_max_m) + ' m away from your GPS');
  else if ((q.p95 || 0) > 60) why.push('some fixes are ' + int(q.p95) + ' m from the line');
  const nu = d.pieces.filter(p => p.kind === 'unlinked').length, ns = d.pieces.filter(p => p.kind === 'straight').length;
  if (nu) why.push(nu === 1 ? 'one stretch has no route at all' : int(nu) + ' stretches have no route at all');
  else if (ns) why.push(ns === 1 ? 'one straight stretch' : int(ns) + ' straight stretches');
  if (d.checked) return { tone: 'good', short: 'checked', text: 'Checked: you looked at this match and passed it.' };
  if (d.locked) return { tone: 'neutral', short: 'locked', text: 'Locked: this journey is never matched again until you unlock it.' };
  if (why.length) return { tone: 'warn', short: 'needs a look', text: 'Needs a look: ' + why.slice(0, 2).join('; ') + '.' };
  return { tone: 'good', short: 'looks right', text: 'Looks right: the line follows the road and path you recorded.' };
}
function nowInfo(tg) {
  if (tg.kind === 'piece') {
    const p = D.pieces[tg.piece], kind = p.kind, m = MODE_TEXT(p.mode);
    const detail = kind === 'matched' ? 'the engine found this on the map · ' + m.toLowerCase()
      : kind === 'filled' ? 'the engine guessed a way across the gap · ' + m.toLowerCase()
      : kind === 'straight' ? 'the two ends were joined point to point · ' + m.toLowerCase()
      : kind === 'unlinked' ? 'nothing on the map joins these points · ' + m.toLowerCase()
      : kind === 'recorded' ? 'the phone’s own points, unsnapped · ' + m.toLowerCase()
      : kind === 'raw' ? 'nothing snapped · raw GPS'
      : 'a thin connector between two pieces';
    return { title: KIND_NOW[kind] || KIND_LABEL[kind] || kind, detail, quality: QUALITY[kind] || 'neutral', color: kindColor(kind, p.mode), hole: HOLE.has(kind) };
  }
  const ri = rangeInfo(tg.t0, tg.t1), count = D.pieces.filter(p => { const c = p.c || []; return c.length > 1 && c[c.length - 1][2] > tg.t0 && c[0][2] < tg.t1; }).length;
  const kinds = ri.kinds.filter(k => k !== 'join').map(k => KIND_LABEL[k].toLowerCase());
  return { title: count + ' piece' + (count === 1 ? '' : 's') + (kinds.length ? ': ' + kinds.join(', ') : ''),
    detail: ri.mode ? MODE_TEXT(ri.mode).toLowerCase() + (ri.holes ? ' · includes a hole' : '') : 'nothing drawn here',
    quality: ri.holes ? 'warn' : 'good', color: ri.holes ? kindColor('filled', ri.mode) : kindColor('matched', ri.mode), hole: ri.holes };
}
function restHtml() {
  const v = verdict(D);
  return '<section class="mm-ctx" aria-label="This journey">' +
    '<p class="mm-lead">Drag a stretch on the ribbon, click a piece on the map, or click a fix and drag it to where you really were.</p>' +
    '<p class="mm-verdict"><i class="mm-vdot ' + v.tone + '" aria-hidden="true"></i><span>' + v.text + '</span></p>' +
    '<div class="mm-actions">' +
      '<button type="button" class="btn primary" data-a="looksright" aria-pressed="' + D.checked + '">' + ic('check') + (D.checked ? 'Checked' : 'Looks right') + '</button>' +
      '<button type="button" class="btn" data-a="recalc">' + ic('refresh') + 'Match again</button>' +
    '</div></section>';
}
function selHtml() {
  const tg = target(); if (!tg) return restHtml();
  const info = nowInfo(tg);
  const mode = tg.kind === 'piece' ? (D.pieces[tg.piece].mode || null) : rangeInfo(tg.t0, tg.t1).mode;
  const kmSel = tg.kind === 'piece' ? (D.pieces[tg.piece].km || 0) : rangeInfo(tg.t0, tg.t1).km;
  const keepN = keptInRange(tg.t0, tg.t1);
  const splitOk = tg.t0 > D.t0ms / 1000 + 30 && tg.t0 < D.t1ms / 1000 - 30;
  const def = info.hole
    ? 'Keeping or routing this hole matches the journey again as soon as you save.'
    : 'Changing this stretch matches the journey again as soon as you save.';
  const gapText = { keep: 'Leaving this hole as it is: the journey is matched again as soon as you save, and stays a hole.',
    route: 'Routing across this hole: the journey is matched again as soon as you save.',
    force: 'Forcing a route across this hole: the journey is matched again as soon as you save.' };
  return '<section class="mm-ctx mm-ctx--sel" aria-label="Selected stretch">' +
    '<div class="mm-selhead">' +
      '<p class="mm-selwhen"><b>' + clock(tg.t0 * 1000) + '–' + clock(tg.t1 * 1000) + '</b><span class="num">' + (kmSel != null ? km(kmSel) + ' km' : '') + '</span></p>' +
      '<button type="button" class="icon-btn" data-a="clear" aria-label="Clear the selection" title="Clear the selection (Esc)">' + icon('x') + '</button>' +
    '</div>' +
    '<p class="mm-selnow"><i class="mm-kdot ' + info.quality + '" style="--kc:' + info.color + '" aria-hidden="true"></i><span><b>' + esc(info.title) + '</b> <span class="muted">' + esc(info.detail) + '</span></span></p>' +
    '<div class="mm-modrow" role="group" aria-label="How you travelled on this stretch">' +
      EDIT_MODES.map(m => '<button type="button" class="mode" data-a="mode" data-m="' + m + '" style="--mc:var(--' + MODE_VAR(m).slice(2) + ')" aria-pressed="' + (mode === m) + '" data-pv="' +
        esc((m === 'raw' ? 'As recorded' : MODE_TEXT(m)) + ' for ' + clock(tg.t0 * 1000) + '–' + clock(tg.t1 * 1000) + ': matched again as soon as you save.') + '">' + MODE_TEXT(m) + '</button>').join('') +
    '</div>' +
    (info.hole ? '<div class="mm-gaprow" role="group" aria-label="How to handle the hole">' +
      '<button type="button" class="btn sm" data-a="gap" data-g="keep" data-pv="' + esc(gapText.keep) + '">Keep the gap</button>' +
      '<button type="button" class="btn sm" data-a="gap" data-g="route" data-pv="' + esc(gapText.route) + '">Route it</button>' +
      '<button type="button" class="btn sm" data-a="gap" data-g="force" data-pv="' + esc(gapText.force) + '">Force a route</button>' +
    '</div>' : '') +
    '<div class="mm-actions">' +
      '<button type="button" class="btn sm" data-a="draw" data-pv="Drawing this stretch by hand: the clicked line replaces the recorded points and the journey is matched again as soon as you save.">' + ic('pen') + 'Draw this stretch</button>' +
      '<button type="button" class="btn sm" data-a="split"' + (splitOk ? '' : ' disabled') + ' title="' + (splitOk ? 'Split the journey at the start of this stretch' : 'Select a stretch away from the start of the journey') + '" data-pv="Splitting the journey here: it is matched again as two journeys as soon as you save.">' + ic('scissors') + 'Split here</button>' +
      (keepN ? '<button type="button" class="btn sm danger" data-a="exclude" data-pv="Leaving out ' + plural(keepN, 'fix', 'fixes') + ': the journey is matched again without them as soon as you save.">Leave out ' + plural(keepN, 'fix', 'fixes') + '</button>' : '') +
    '</div>' +
    '<p class="mm-preview" id="mm-preview" data-def="' + esc(def) + '">' + esc(def) + '</p>' +
  '</section>';
}
function fixHtml() {
  const f = fixById(S.fix); if (!f) return restHtml();
  const [, t, , , acc, speed, kept, why] = f;
  const moved = f[8] === 1;
  const splitOk = t > D.t0ms / 1000 + 30 && t < D.t1ms / 1000 - 30;
  const state = kept ? 'Kept' : (why === 'excluded' ? 'Left out by hand' : 'Left out automatically');
  const detail = kept ? 'used to draw this journey' : (REASON_HELP[why] || why || 'left out');
  const def = kept ? 'Drag this fix on the map to where you really were; letting go moves it and matches the journey again.'
    : 'This fix is already left out, so the engine does not use it. You can still move it and bring it back below.';
  return '<section class="mm-ctx mm-ctx--fix" aria-label="Selected fix">' +
    '<div class="mm-selhead"><p class="mm-selwhen"><b>Fix ' + f[0] + '</b><span class="num">' + clock(t * 1000) + '</span></p>' +
      '<button type="button" class="icon-btn" data-a="clear" aria-label="Clear the selection" title="Clear the selection (Esc)">' + icon('x') + '</button></div>' +
    '<p class="mm-selnow"><i class="mm-kdot ' + (kept ? 'good' : 'crit') + '" aria-hidden="true"></i><span><b>' + state + '</b> <span class="muted">' + esc(detail) + '</span></span></p>' +
    '<p class="mm-fixmeta num">Accuracy ' + (acc != null ? int(acc) + ' m' : 'unknown') + (speed != null ? ' · ' + (speed * 3.6).toFixed(1) + ' km/h' : '') +
      (moved ? ' <span class="st warn"><i class="dot"></i>moved by you</span>' : '') + '</p>' +
    '<div class="mm-actions">' +
      (kept ? '<button type="button" class="btn sm danger" data-a="fix" data-ex="true" data-pv="Leaving this fix out: the journey is matched again as soon as you save.">Leave this fix out</button>'
        : why === 'excluded' ? '<button type="button" class="btn sm" data-a="fix" data-ex="false" data-pv="Bringing this fix back: the journey is matched again as soon as you save.">Bring this fix back</button>' : '') +
      '<button type="button" class="btn sm" data-a="split"' + (splitOk ? '' : ' disabled') + ' data-pv="Splitting the journey here: it is matched again as two journeys as soon as you save.">' + ic('scissors') + 'Split the journey here</button>' +
      '<button type="button" class="btn sm" data-a="center">' + icon('map') + 'Centre on the map</button>' +
    '</div><p class="mm-preview" id="mm-preview" data-def="' + esc(def) + '">' + esc(def) + '</p></section>';
}
function ribbonHtml() {
  const a = D.t0ms / 1000, z = D.t1ms / 1000, L = Math.max(1, z - a);
  const pos = t => clamp((t - a) / L * 100, 0, 100);
  const blocks = D.pieces.map((p, i) => {
    const c = p.c || []; if (c.length < 2) return '';
    const t0 = c[0][2], t1 = c[c.length - 1][2], left = pos(t0), right = pos(t1);
    const w = Math.max(right - left, .5);
    const on = S.piece === i ? ' is-sel' : '';
    return '<i class="mm-rblock mm-rblock--' + p.kind + on + '" data-i="' + i + '" style="left:' + left.toFixed(3) + '%;width:' + w.toFixed(3) + '%;--mc:' + kindColor(p.kind, p.mode) + '" title="' +
      esc(KIND_LABEL[p.kind] + ' · ' + MODE_TEXT(p.mode) + ' · ' + span(t0 * 1000, t1 * 1000) + ' · ' + km(p.km || 0) + ' km') + '"></i>';
  }).join('');
  let ticks = '', last = -10;
  for (const f of D.fixes || []) {
    if (!f || f[1] < a || f[1] > z) continue; const left = pos(f[1]); if (left - last < .3) continue; last = left;
    ticks += '<i class="mm-rtick" style="left:' + left.toFixed(2) + '%"></i>';
  }
  let sel = '';
  const selSpan = S.range || (S.piece != null ? pieceSpan(S.piece) : null);
  if (selSpan) sel = '<b class="mm-rsel" style="left:' + pos(selSpan[0]).toFixed(3) + '%;width:' + Math.max(.6, pos(selSpan[1]) - pos(selSpan[0])).toFixed(3) + '%"></b>';
  if (S.fix != null) { const f = fixById(S.fix); if (f) sel += '<b class="mm-rfix" style="left:' + pos(f[1]).toFixed(3) + '%"></b>'; }
  const mid = selSpan ? (selSpan[0] + selSpan[1]) / 2 : (a + z) / 2;
  const vt = selSpan ? 'Selected stretch, ' + clock(selSpan[0] * 1000) + ' to ' + clock(selSpan[1] * 1000) : 'Whole journey, ' + clock(a * 1000) + ' to ' + clock(z * 1000) + '. Nothing selected.';
  return '<div class="mm-ribbonblock">' +
    '<div class="mm-ribbon" id="mm-ribbon" tabindex="0" role="slider" aria-label="Journey timeline" aria-orientation="horizontal" aria-valuemin="' + Math.round(a) + '" aria-valuemax="' + Math.round(z) + '" aria-valuenow="' + Math.round(mid) + '" aria-valuetext="' + esc(vt) + '" aria-describedby="mm-ribbon-hint">' +
      '<span class="mm-ribbon__track" aria-hidden="true">' + blocks + ticks + sel + '</span></div>' +
    '<div class="mm-rtimes"><span class="num">' + fmtTime(a * 1000) + '</span><span class="mm-rhint" id="mm-ribbon-hint">Drag across to select · ← → to move</span><span class="num">' + fmtTime(z * 1000) + '</span></div></div>';
}
function piecesHtml() {
  const holes = D.pieces.filter(p => HOLE.has(p.kind)).length;
  return '<details class="mm-det mm-pieces" id="mm-pieces"' + (S.open.pieces ? ' open' : '') + '>' +
    '<summary class="mm-det__sum"><span>Pieces</span><span class="mm-det__count num">' + D.pieces.length + '</span>' +
      (holes ? '<span class="mm-det__hint">' + plural(holes, 'hole') + '</span>' : '') + chev + '</summary>' +
    '<ol class="mm-prowlist">' + D.pieces.map((p, i) => {
      const c = p.c || [], t0 = c.length ? c[0][2] : null;
      const hole = HOLE.has(p.kind);
      return '<li class="mm-prow' + (S.piece === i ? ' is-sel' : '') + '">' +
        '<button type="button" class="mm-prow__main" data-a="piece" data-i="' + i + '" aria-pressed="' + (S.piece === i) + '">' +
          '<span class="mm-prow__t num">' + (t0 != null ? fmtTime(t0 * 1000) : '–') + '</span>' +
          '<i class="mm-kdot ' + (QUALITY[p.kind] || 'neutral') + '" style="--kc:' + kindColor(p.kind, p.mode) + '" aria-hidden="true"></i>' +
          '<span class="mm-prow__mode">' + MODE_TEXT(p.mode) + '</span>' +
          '<span class="mm-prow__kind" title="' + esc(KIND_HELP[p.kind] || '') + '">' + (KIND_LABEL[p.kind] || p.kind) + '</span>' +
          '<span class="mm-prow__km num">' + (p.km != null ? km(p.km) + ' km' : '') + '</span>' +
        '</button>' +
        (hole ? '<span class="mm-prow__acts"><button type="button" class="btn sm" data-a="gappiece" data-g="keep" data-i="' + i + '" data-pv="Leaving this hole as it is: matched again as soon as you save.">Keep</button>' +
          '<button type="button" class="btn sm" data-a="gappiece" data-g="' + (p.kind === 'unlinked' ? 'force' : 'route') + '" data-i="' + i + '" data-pv="Routing this hole: matched again with a route as soon as you save.">Route</button></span>' : '') +
      '</li>';
    }).join('') + '</ol></details>';
}
function switchRow(action, on, label, help) {
  return '<div class="set-row"><div class="set-row__text"><span class="set-row__label">' + label + '</span><span class="set-row__help">' + help + '</span></div>' +
    '<div class="set-row__ctl"><label class="switch"><input type="checkbox" data-a="' + action + '" aria-label="' + esc(label) + '"' + (on ? ' checked' : '') + '></label></div></div>';
}
function whyReasons() {
  const q = D.quality || {}, out = [];
  if (doubt(q) > .15) out.push([pct(doubt(q)) + (q.unsure_frac != null ? ' of the journey is a straight line across gaps' : ' was left as plain GPS')]);
  if ((q.detour_line_m || 0) - (q.detour_hop_m || 0) >= 300 && q.detour_line_m >= 2.5 * Math.max(q.detour_hop_m || 0, 30)) out.push(['A long way round between two points', q.detour_t0, q.detour_t1]);
  if ((q.bulge_max_m || 0) > 100 && q.bulge_t0) out.push(['The line bends up to <b>' + int(q.bulge_max_m) + ' m</b> away from the GPS', q.bulge_t0, q.bulge_t1]);
  if ((q.p95 || 0) > 60) out.push(['Some fixes are far from the line (95% within ' + int(q.p95) + ' m)']);
  for (const p of D.pieces) if (HOLE.has(p.kind) && p.c && p.c.length > 1) out.push([(p.kind === 'unlinked' ? 'No route found' : p.kind === 'filled' ? 'Routed across a hole' : 'Straight line across a hole') + ' · ' + km(p.km || 0) + ' km', p.c[0][2], p.c[p.c.length - 1][2]]);
  return out;
}
function moreHtml() {
  const nv = nav();
  const hist = (D.history || []).slice().reverse();
  const why = whyReasons();
  return '<details class="mm-det mm-more" id="mm-more"' + (S.open.more ? ' open' : '') + '>' +
    '<summary class="mm-det__sum"><span>More controls</span>' + chev + '</summary>' +
    '<div class="mm-more__body">' +
      '<h3 class="mm-h3">Matching</h3><div class="set-group">' +
        switchRow('strict', D.strict, 'Strict matching', 'Never route across a gap: draw a straight line instead.') +
        switchRow('snap', D.snap, 'Snap detailed tracks', 'Match watch and bike-computer tracks to the map too.') +
        switchRow('checked', D.checked, 'Marked checked', 'Take this journey off the list of ones that need a look.') +
        switchRow('lock', D.locked, 'Locked', 'Skip this journey in automatic match runs.') +
      '</div>' +
      '<div class="mm-actions mm-actions--tight">' +
        '<button type="button" class="btn sm" data-a="revert" aria-pressed="' + D.reverted + '">' + ic('history') + 'Put my recorded points back</button>' +
        '<button type="button" class="btn sm" data-a="prev"' + (nv.prev ? '' : ' disabled') + '>Earlier journey</button>' +
        '<button type="button" class="btn sm" data-a="next"' + (nv.next ? '' : ' disabled') + '>Later journey</button>' +
      '</div>' +
      '<h3 class="mm-h3">Map</h3><div class="set-group">' +
        switchRow('showfixes', OPT.fixes, 'Show the GPS fixes', 'Draw the kept, left-out and excluded fixes on the map.') +
        switchRow('onlydrop', S.only, 'Only the ones left out', 'Hide the kept fixes and show what the engine did not use.') +
      '</div>' +
      '<p class="mm-hint">On the map the ink line and the round points are the raw recorded track; the thinner coloured line is the matched route. A fix the engine left out is red, one you excluded by hand is hollow, and one you moved has an amber ring.</p>' +
      (why.length ? '<h3 class="mm-h3">Why it was flagged</h3><ul class="mm-whylist">' + why.slice(0, 6).map(([t, a, b]) =>
        '<li><span>' + t + '</span>' + (a != null ? '<button type="button" class="btn sm" data-a="span" data-t0="' + a + '" data-t1="' + b + '">Show</button>' : '') + '</li>').join('') + '</ul>' : '') +
      '<h3 class="mm-h3">Export</h3><div class="mm-actions mm-actions--tight">' +
        '<a class="btn sm" href="/api/matcher/journeys/' + D.id + '/export.gpx" download>' + icon('download') + 'GPX</a>' +
        '<a class="btn sm" href="/api/matcher/journeys/' + D.id + '/export.geojson" download>' + icon('download') + 'GeoJSON</a>' +
      '</div>' +
      '<h3 class="mm-h3">History</h3>' +
      (hist.length ? '<ol class="mm-hist">' + hist.map(e => '<li class="' + (e.revoked_by ? 'is-undone' : '') + '">' +
        '<span>' + esc(describe(e)) + (e.revoked_by ? ' <span class="mm-hist__u">undone</span>' : '') + '</span>' +
        '<time class="num">' + esc(fmtDate(Date.parse(e.created_at), { day: 'numeric', month: 'short' })) + ' ' + esc(fmtTime(Date.parse(e.created_at))) + '</time></li>').join('') +
        '</ol><p class="mm-hint">Every change is a new entry. Undo withdraws the latest one still in force.</p>' : '<p class="mm-hint">Nothing changed yet.</p>') +
    '</div></details>';
}
function waitHtml() {
  if (!D.queued) return '';
  const why = G.matchNote ? 'Could not match it now: ' + G.matchNote + '. ' : '';
  return '<div class="mm-wait" role="status"><span class="mm-wait__dot" aria-hidden="true"></span><div><b>Waiting for the next match run</b>' +
    '<span>' + esc(why) + 'Your change is saved. The map and ribbon still show the last drawn line; it is redrawn after the next run.</span></div>' +
    '<button type="button" class="btn sm" data-a="reload">Reload</button></div>';
}
function reviewHtml() {
  if (!G.rv) return '';
  const l = G.list.filter(j => needsLook(j) || j.id === D.id).sort(SORT_BY.newest), k = l.findIndex(j => j.id === D.id);
  return '<div class="mm-review"><span class="lab">Review</span><span class="num">' + (k >= 0 ? (k + 1) + ' of ' + l.length : l.length + ' left') + '</span>' +
    '<button type="button" class="btn sm" data-a="endreview">Stop</button></div>';
}
function bodyHtml() {
  return '<div class="mm-body">' + ribbonHtml() + waitHtml() + reviewHtml() +
    (S.fix != null ? fixHtml() : (S.piece != null || S.range) ? selHtml() : restHtml()) +
    piecesHtml() + moreHtml() +
    '<div class="mm-live" id="mm-live" role="status" aria-live="polite"></div></div>';
}
function focusSelector() {
  const a = document.activeElement; if (!a || !a.dataset) return null;
  if (a.dataset.a) {
    let sel = '[data-a="' + a.dataset.a + '"]';
    for (const k of ['m', 'g', 'i']) if (a.dataset[k] != null) sel += '[data-' + k + '="' + a.dataset[k] + '"]';
    return sel;
  }
  return null;
}
function render() {
  if (G.id == null) { drawList(); return; }
  if (!D) { renderHead(); return; }
  const body = el.body, keep = body.scrollTop;
  const ribbonFocused = document.activeElement && document.activeElement.id === 'mm-ribbon';
  const fs = ribbonFocused ? null : focusSelector();
  renderHead();
  body.innerHTML = bodyHtml();
  body.scrollTop = keep;
  if (ribbonFocused) { const r = $('#mm-ribbon'); if (r) r.focus({ preventScroll: true }); }
  else if (fs) { const n = body.querySelector(fs); if (n) n.focus({ preventScroll: true }); }
  announce();
  drawLegend();
}
function announce() {
  const live = $('#mm-live'); if (!live || !D) return;
  const tg = target();
  if (tg) live.textContent = 'Selected ' + clock(tg.t0 * 1000) + ' to ' + clock(tg.t1 * 1000) + ', ' + km(tg.kind === 'piece' ? (D.pieces[tg.piece].km || 0) : rangeInfo(tg.t0, tg.t1).km) + ' km.';
  else if (S.fix != null) { const f = fixById(S.fix); live.textContent = f ? 'Selected fix ' + f[0] + ' at ' + clock(f[1] * 1000) + ', on the stretch around it.' : ''; }
  else live.textContent = '';
}
const liveEdits = () => (D.history || []).filter(e => e.kind !== 'revoke' && !e.revoked_by);
const lastLive = () => { const l = liveEdits(); return l[l.length - 1] || null; };
const nav = () => {
  const l = byTime(G.rv ? G.list.filter(j => needsLook(j) || j.id === G.id).sort(SORT_BY.newest) : view().some(j => j.id === G.id) ? view() : G.list);
  const i = l.findIndex(j => j.id === G.id);
  return { l, i, prev: i > 0 ? l[i - 1].id : null, next: i >= 0 && i < l.length - 1 ? l[i + 1].id : null };
};
function describe(e) {
  const v = e.value || {}, t = e.t0 && e.t1 ? span(Date.parse(e.t0), Date.parse(e.t1)) : '';
  switch (e.kind) {
    case 'mode': return 'Mode set to ' + (v.mode === 'raw' ? 'as recorded' : MODE_TEXT(v.mode).toLowerCase()) + ' · ' + t;
    case 'keep_gap': return 'Gap kept as recorded · ' + t;
    case 'force_gap': return 'Route forced across a gap · ' + t;
    case 'route_gap': return 'Gap routed (usual checks) · ' + t;
    case 'strength': return v.strength === 'strict' ? 'Strict matching' : 'Normal matching';
    case 'snap': return v.snap ? 'Detailed tracks snap to the map' : 'Detailed tracks kept as recorded';
    case 'split': return 'Journey split · ' + clock(Date.parse(e.t0));
    case 'fix_flag': return (v.excluded ? 'Left out ' : 'Brought back ') + plural((v.ids || []).length, 'fix', 'fixes');
    case 'fix_move': return 'Fix ' + (v.fix_id != null ? v.fix_id : '?') + ' moved · ' + clock(Date.parse(e.t0));
    case 'checked': return v.checked === false ? 'Flagged again' : 'Marked checked (looks right)';
    case 'lock': return v.locked === false ? 'Unlocked' : 'Locked: never matched again';
    case 'recalc': return 'Match again requested';
    case 'revert_gps': return 'Recorded points put back';
    case 'drawn': return 'Drawn by you · ' + plural((v.points || []).length, 'point', 'points');
    case 'revoke': return 'Undo';
    default: return e.kind;
  }
}
const short = e => describe(e).split(' · ')[0];
function setPreview(txt) { const p = $('#mm-preview'); if (p) p.textContent = txt || p.dataset.def || ''; }

/* ---- selection ---- */
const timedPiece = i => { const sp = pieceSpan(i); return !!sp && sp[1] - sp[0] >= 1; };
const firstTimed = () => { for (let i = 0; i < D.pieces.length; i++) if (timedPiece(i)) return i; return 0; };
const lastTimed = () => { for (let i = D.pieces.length - 1; i >= 0; i--) if (timedPiece(i)) return i; return D.pieces.length - 1; };
const nextTimed = (from, dir) => { let j = from + dir; while (j >= 0 && j < D.pieces.length) { if (timedPiece(j)) return j; j += dir; } return from; };
function selectPiece(i, { pan = false, focus = false } = {}) {
  S.piece = i; S.range = null; S.fix = null;
  if (MAP) { MAP.sel = i; MAP.range = null; MAP.fix = null; MAP.apply(); }
  if (pan && MAP && i != null) MAP.focusPiece(i);
  render();
  if (focus) { const r = $('#mm-ribbon'); if (r) r.focus({ preventScroll: true }); }
}
function selectRange(t0, t1) {
  if (!(t1 > t0)) return;
  S.range = [t0, t1]; S.piece = null; S.fix = null;
  if (MAP) { MAP.sel = null; MAP.range = [t0, t1]; MAP.fix = null; MAP.apply(); }
  render();
}
function selectFix(id) {
  const f = fixById(id); if (!f) return;
  const i = pieceAtTime(f[1]), sp = i != null ? pieceSpan(i) : [f[1], f[1] + 1];
  S.fix = id; S.piece = null; S.range = sp;
  if (MAP) { MAP.fix = id; MAP.sel = null; MAP.range = S.range; MAP.apply(); }
  render();
}
function clearSel() {
  S.piece = null; S.range = null; S.fix = null;
  if (MAP) { MAP.sel = null; MAP.range = null; MAP.fix = null; MAP.apply(); }
  render();
}
function sync() {
  if (MAP) { MAP.sel = S.piece; MAP.range = S.range; MAP.fix = S.fix; MAP.showFixes = OPT.fixes; MAP.only = S.only; MAP.hide = S.hide; MAP.apply(); }
  render();
}
async function act(name, body, msg, { queues = true, then, queue = false } = {}) {
  if (S.saving) return;
  S.saving = true;
  const keep = target(), keepFix = S.fix;
  try {
    const r = await postJSON('matcher/journeys/' + D.id + '/' + name, { ...(body || {}), ...(queue ? { queue: true } : {}) });
    if (r && r.detail) applyDetail(r.detail); else await fetchJourney(D.id, true);
    if (MAP) MAP.setData(D, { fit: false });
    G.stale = true;
    // point the inspector at the same stretch (or fix) after the line was drawn again
    if (S.fix != null) { if (!fixById(S.fix)) { S.fix = null; S.range = null; } }
    else if (name === 'split') { S.range = null; S.piece = null; }
    else if (keep) { S.range = [keep.t0, keep.t1]; S.piece = null; }
    const matched = (r && r.matched) || null;
    // the reason must be set before the body renders, so the waiting notice can carry it
    G.matchNote = matched && matched.attempted && !matched.ok ? (matched.error || 'the engine did not answer') : null;
    sync();
    if (queue || !matched || !matched.attempted) {
      toast((msg || 'Saved') + (queues ? ' · queued for the next match run' : ''));
    } else if (matched.ok) {
      toast((msg ? msg + ' · ' : '') + 'matched and redrawn' + (matched.secs ? ' in ' + matched.secs + 's' : ''));
    } else {
      toast('Could not match it now; queued for the next match run');
    }
    if (then) then();
  } catch (e) { toast(e.message || 'Could not save'); }
  finally { S.saving = false; }
}
function nextReview() {
  const l = G.list.filter(j => needsLook(j) && j.id !== D.id).sort(SORT_BY.newest);
  const i = l.findIndex(j => T0(j) < D.t0ms);
  return i >= 0 ? l[i] : l[0] || null;
}

/* ---- the ribbon: pointer drag to select a stretch, click to select a piece ---- */
function timeAt(clientX, tr) {
  const r = tr.getBoundingClientRect(), a = D.t0ms / 1000, z = D.t1ms / 1000;
  return a + clamp((clientX - r.left) / Math.max(1, r.width), 0, 1) * (z - a);
}
function pieceAtTime(t) {
  let best = null, bestD = Infinity;
  D.pieces.forEach((p, i) => {
    const c = p.c || []; if (c.length < 2) return;
    const a = c[0][2], z = c[c.length - 1][2];
    if (t >= a && t <= z) { best = i; bestD = 0; return; }
    const d = Math.min(Math.abs(t - a), Math.abs(t - z));
    if (d < bestD) { bestD = d; best = i; }
  });
  return bestD <= 120 ? best : null;
}
function paintRange(t0, t1) {
  const r = $('#mm-ribbon'); if (!r) return;
  const a = D.t0ms / 1000, z = D.t1ms / 1000, pos = t => clamp((t - a) / Math.max(1, z - a) * 100, 0, 100);
  let b = $('.mm-rsel', r);
  if (!b) { b = document.createElement('b'); b.className = 'mm-rsel'; r.querySelector('.mm-ribbon__track').append(b); }
  b.style.left = pos(t0).toFixed(3) + '%'; b.style.width = Math.max(.6, pos(t1) - pos(t0)).toFixed(3) + '%';
  r.setAttribute('aria-valuenow', String(Math.round((t0 + t1) / 2)));
  r.setAttribute('aria-valuetext', 'Selected stretch, ' + clock(t0 * 1000) + ' to ' + clock(t1 * 1000));
  if (MAP) { MAP.range = [t0, t1]; MAP.apply(); }
}
let ribDrag = null;
el.body.addEventListener('pointerdown', e => {
  const tr = e.target.closest('#mm-ribbon'); if (!tr || !D || S.draw) return;
  tr.focus({ preventScroll: true });
  ribDrag = { tr, x0: e.clientX, t0: timeAt(e.clientX, tr), moved: false, id: e.pointerId };
  try { tr.setPointerCapture(e.pointerId); } catch {}
});
el.body.addEventListener('pointermove', e => {
  if (!ribDrag) return;
  if (Math.abs(e.clientX - ribDrag.x0) > 5) ribDrag.moved = true;
  if (!ribDrag.moved) return;
  const t = timeAt(e.clientX, ribDrag.tr);
  ribDrag.t0 > t ? paintRange(t, ribDrag.t0) : paintRange(ribDrag.t0, t);
});
el.body.addEventListener('pointerup', e => {
  if (!ribDrag) return;
  const d = ribDrag; ribDrag = null;
  const moved = d.moved, t = timeAt(e.clientX, d.tr);
  const a = Math.min(d.t0, t), z = Math.max(d.t0, t);
  if (moved && z - a >= 2) return selectRange(a, z);
  const hit = e.target.closest('.mm-rblock');
  const i = hit ? +hit.dataset.i : pieceAtTime(d.t0);
  if (i == null) clearSel(); else selectPiece(i);
});
el.body.addEventListener('pointercancel', () => { ribDrag = null; });
el.body.addEventListener('keydown', e => {
  if (e.target.id !== 'mm-ribbon' || !D) return;
  const a = D.t0ms / 1000, z = D.t1ms / 1000, step = clamp(Math.round((z - a) / 80), 15, 300);
  const tg = target();
  if (e.key === 'ArrowLeft' || e.key === 'ArrowRight') {
    e.preventDefault();
    const dir = e.key === 'ArrowRight' ? 1 : -1;
    if (S.piece != null) {
      if (e.shiftKey) { const sp = pieceSpan(S.piece); if (!sp) return; if (dir > 0) selectRange(sp[0], clamp(sp[1] + step, a, z)); else selectRange(clamp(sp[0] - step, a, z), sp[1]); }
      else { const i = nextTimed(S.piece, dir); selectPiece(i, { focus: true }); }
    } else if (S.range) {
      if (e.shiftKey) selectRange(S.range[0], clamp(S.range[1] + dir * step, S.range[0] + 2, z));
      else { const w = S.range[1] - S.range[0], s = clamp(S.range[0] + dir * step, a, z - w); selectRange(s, s + w); }
      const r = $('#mm-ribbon'); if (r) r.focus({ preventScroll: true });
    } else selectPiece(dir > 0 ? firstTimed() : lastTimed(), { focus: true });
  } else if (e.key === 'Home' || e.key === 'End') {
    e.preventDefault(); selectPiece(e.key === 'Home' ? firstTimed() : lastTimed(), { focus: true });
  } else if (e.key === 'Enter' && !tg) {
    e.preventDefault(); selectPiece(firstTimed(), { focus: true });
  }
});

/* ---- map piece selection and hints ---- */
function mapPiece(i) { if (G.id == null) return; if (i == null) clearSel(); else selectPiece(i); }
let piecePop = null;
function hoverPiece(i, ll) {
  document.querySelectorAll('.mm-rblock').forEach(b => b.classList.toggle('is-hover', i != null && +b.dataset.i === i));
  if (i == null || !D || !MAP || !MAP.map) { if (piecePop) piecePop.remove(); return; }
  const p = D.pieces[i], c = p.c || []; if (!c.length) return;
  if (!piecePop) piecePop = new MAP.L.Popup({ closeButton: false, closeOnClick: false, offset: 10, className: 'mm-pop' });
  piecePop.setLngLat(ll).setHTML('<b>' + esc(KIND_LABEL[p.kind] || p.kind) + ' · ' + esc(MODE_TEXT(p.mode)) + '</b><br>' +
    esc(span(c[0][2] * 1000, c[c.length - 1][2] * 1000) + ' · ' + km(p.km || 0) + ' km')).addTo(MAP.map);
}

/* ---- contextual actions ---- */
async function onJourneyClick(e) {
  const b = e.target.closest('[data-a]'); if (!b) return;
  const a = b.dataset.a;
  if (a === 'back') return back();
  if (!D || G.id == null) return;
  const tg = target();
  const t = a === 'gappiece' ? (D.pieces[+b.dataset.i] ? pieceSpan(+b.dataset.i) : null) : null;
  if (a === 'undo') return act('undo', {}, 'Undone');
  if (a === 'reload') { await fetchJourney(D.id, true); if (MAP) MAP.setData(D, { fit: false }); return sync(); }
  if (a === 'endreview') { go({ rv: false }, true); return render(); }
  if (a === 'piece') { const i = +b.dataset.i, sel = S.piece === i ? null : i; return selectPiece(sel, { pan: sel != null && !!b.closest('.mm-prowlist') }); }
  if (a === 'span') return selectRange(+b.dataset.t0, +b.dataset.t1);
  if (a === 'clear') return clearSel();
  if (a === 'center') { const f = fixById(S.fix); if (f && MAP) MAP.flyTo(f[3], f[2]); return; }
  if (a === 'mode' && tg) return act('mode', tg.piece != null ? { mode: b.dataset.m, piece: tg.piece } : { mode: b.dataset.m, t0: tg.t0, t1: tg.t1 }, 'Mode set');
  if (a === 'gap' && tg) return act('gap', tg.piece != null ? { action: b.dataset.g, piece: tg.piece } : { action: b.dataset.g, t0: tg.t0, t1: tg.t1 }, 'Hole set');
  if (a === 'gappiece' && t) return act('gap', { action: b.dataset.g, piece: +b.dataset.i }, 'Hole set');
  if (a === 'split') { if (!tg) { const f = fixById(S.fix); if (f) return act('split', { at: f[1] }, 'Journey split'); return; } return act('split', { at: tg.t0 }, 'Journey split'); }
  if (a === 'exclude' && tg) { const ids = (D.fixes || []).filter(f => f[6] && f[1] >= tg.t0 && f[1] <= tg.t1).map(f => f[0]); if (ids.length) return act('fixes', { ids, excluded: true }, plural(ids.length, 'fix', 'fixes') + ' left out'); return; }
  if (a === 'draw' && tg && !S.draw) return startDraw(tg);
  if (a === 'fix' && S.fix != null) return act('fixes', { ids: [S.fix], excluded: b.dataset.ex === 'true' }, b.dataset.ex === 'true' ? 'Fix left out' : 'Fix brought back');
  if (a === 'looksright') { const nxt = G.rv ? nextReview() : null; return act('checked', { checked: true }, 'Marked checked', { queues: false, then: () => { if (nxt) openJourney(nxt.id, true); } }); }
  if (a === 'recalc') return act('recalculate', {}, 'Matched again');
  if (a === 'revert') return act('revert', {}, 'Putting your recorded points back');
  if (a === 'prev') { const id = nav().prev; if (id) openJourney(id, G.rv); return; }
  if (a === 'next') { const id = nav().next; if (id) openJourney(id, G.rv); return; }
}
el.body.addEventListener('click', onJourneyClick);
el.head.addEventListener('click', onJourneyClick);   // back, undo and the earlier/later buttons live in the header
el.body.addEventListener('change', e => {
  const b = e.target.closest('[data-a]'); if (!b || !D || G.id == null) return;
  if (b.dataset.a === 'strict') return act('strict', { strict: b.checked }, b.checked ? 'Strict matching on' : 'Back to normal matching', { queues: false });
  if (b.dataset.a === 'snap') return act('snap', { snap: b.checked }, b.checked ? 'Detailed tracks will be snapped' : 'Detailed tracks kept as recorded', { queues: false });
  if (b.dataset.a === 'checked') return act('checked', { checked: b.checked }, b.checked ? 'Marked checked' : 'Flagged again', { queues: false });
  if (b.dataset.a === 'lock') return act('lock', { locked: b.checked }, b.checked ? 'Locked' : 'Unlocked', { queues: false });
  if (b.dataset.a === 'showfixes') { OPT.fixes = b.checked; saveOpts(); sync(); }
  if (b.dataset.a === 'onlydrop') { S.only = b.checked; sync(); }
});
el.body.addEventListener('mouseover', e => { const b = e.target.closest('[data-pv]'); if (b) setPreview(b.dataset.pv); });
el.body.addEventListener('mouseout', e => { const b = e.target.closest('[data-pv]'); if (b && !b.contains(e.relatedTarget)) setPreview(null); });
el.body.addEventListener('focusin', e => { const b = e.target.closest('[data-pv]'); if (b) setPreview(b.dataset.pv); });
el.body.addEventListener('focusout', e => { const b = e.target.closest('[data-pv]'); if (b && !b.contains(e.relatedTarget)) setPreview(null); });

/* ---------------------------------------------------------------- Draw this stretch */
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
  S.draw = { t0: tg.t0, t1: tg.t1 }; MAP.startDraw();
  if (phone()) window.mmSheet.set('s-peek');
  MAP.focusSpan(tg.t0, tg.t1, phone() ? { top: 150, left: 40, right: 40, bottom: Math.round(innerHeight * .3) } : { top: 90, left: 110, right: 110, bottom: 150 });
  drawBar();
}
function endDraw() { if (!S.draw) return; S.draw = null; if (MAP) MAP.endDraw(); if (phone()) window.mmSheet.set('s-half'); drawBar(); render(); }
async function saveDraw() {
  if (!S.draw || S.saving || !MAP || !MAP.draw || MAP.draw.pts.length < 2) return;
  const d = S.draw, pts = MAP.draw.pts.slice();
  S.saving = true;
  let r = null;
  try { r = await postJSON('matcher/journeys/' + D.id + '/draw', { t0: d.t0, t1: d.t1, points: pts }); }
  catch (e) { S.saving = false; return toast(e.message || 'Could not save the drawing'); }
  S.saving = false; S.draw = null; MAP.endDraw(); if (phone()) window.mmSheet.set('s-half'); drawBar();
  S.range = null; S.piece = null;
  if (r && r.detail) applyDetail(r.detail); else await fetchJourney(D.id, true);
  MAP.setData(D, { fit: false }); G.stale = true;
  G.matchNote = r && r.matched && r.matched.ok ? null : ((r && r.matched && r.matched.error) || 'the engine did not answer');
  sync();
  if (r && r.matched && r.matched.ok) toast('Drawing saved · matched and redrawn');
  else toast('Drawing saved · queued for the next match run');
}
$('#drawbar').addEventListener('click', e => {
  const b = e.target.closest('[data-d]'); if (!b) return;
  if (b.dataset.d === 'undo') { MAP.undoPoint(); drawBar(); }
  else if (b.dataset.d === 'cancel') endDraw();
  else saveDraw();
});

/* ---------------------------------------------------------------- keys */
addEventListener('keydown', e => {
  if (e.metaKey || e.ctrlKey || e.altKey || /^(INPUT|SELECT|TEXTAREA)$/.test(e.target.tagName) || e.target.isContentEditable) return;
  if (S.draw) {
    if (e.key === 'Backspace') { e.preventDefault(); MAP.undoPoint(); drawBar(); }
    else if (e.key === 'Escape') endDraw();
    else if (e.key === 'Enter') saveDraw();
    return;
  }
  if (e.key === 'Escape') {
    if (!$('#period-panel').hidden) return closePeriod();
    if (!$('#optpop').hidden) { $('#optpop').hidden = true; return; }
    if (G.id != null) {
      if (S.range || S.piece != null || S.fix != null) return clearSel();
      if (document.activeElement && document.activeElement.closest && document.activeElement.closest('.mm-det[open]')) { document.activeElement.closest('.mm-det[open]').open = false; return; }
      return back();
    }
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
    document.title = 'Matching · Trace'; D = null; S.piece = S.range = S.fix = null;
    if (MAP) MAP.setView('all');
    $('#period').classList.remove('is-hidden');
    drawList(); await loadList(); if (my !== routing) return;
    drawList(); pushToMap(); fitAll();
  } else {
    if (!P.start) { P.end = todayKey(); P.start = shiftKey(P.end, -29); }
    await showJourney();
    $('#period-label').textContent = periodLabel(); pushToMap();
  }
}
(async () => {
  MAP = new MatchMap($('#map'), {
    onPiece: i => mapPiece(i),
    onPieceHover: (i, ll) => hoverPiece(i, ll),
    onFix: fid => selectFix(fid),
    onFixMove: (id, lat, lon) => act('move', { fix_id: id, lat, lon }, 'Fix moved'),
    onRoute: id => openJourney(id),
    onDraw: () => drawBar(),
    onHover: (id, ll) => { setHot(id); if (id == null) { hover(null); return; } const j = G.list.find(x => x.id === id); if (j) hover(j, ll); },
  });
  let pop = null;
  const hover = (j, ll) => {
    if (!MAP.map) return;
    if (!j) { if (pop) pop.remove(); return; }
    if (!pop) pop = new MAP.L.Popup({ closeButton: false, closeOnClick: false, offset: 10, className: 'mm-pop' });
    pop.setLngLat(ll).setHTML('<b>' + esc(fmtDate(T0(j), { weekday: 'short', day: 'numeric', month: 'short' }) + ', ' + span(T0(j), T1(j))) + '</b><br>' +
      esc(modeList(j.modes).map(k => MODE_TEXT(k) + ' ' + km(modesOf(j.modes)[k])).join(' · ') || (j.km != null ? km(j.km) + ' km' : ''))).addTo(MAP.map);
  };
  try { await MAP.init(); applyOpts(); } catch (e) { $('#map').innerHTML = '<div class="mm-map__err">The map could not start (' + esc(e.message) + '). The list and inspector still work.</div>'; MAP = null; }
  if (phone()) window.mmSheet.set('s-half');
  /* small pointer for tests and for anyone poking at the page: only with ?debug=1 */
  if (new URLSearchParams(location.search).has('debug')) window.traceMatcher = { map: () => MAP, detail: () => D, selectFix: id => selectFix(id), selectPiece: i => selectPiece(i), act: (n, b, m) => act(n, b, m) };
  route();
})();
