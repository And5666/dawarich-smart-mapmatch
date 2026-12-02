/* Trace UI: the timeline feed, ported from Dawarich 1.23.0's markup (AGPL-3.0, see dw/NOTICE):
   app/views/map/timeline_feeds/_feed, _day, _day_nav, _visit_entry, _journey_entry, _gap_entry, _track_info.
   Same class names and structure, so the vendored stylesheet dw/css/timeline_feed.css styles it unchanged.
   Day view = one open .timeline-day; Week / Month / Custom = Dawarich's range "diary": one <details> per day.
   Trace's own meanings are kept: journeys are Trace L2 legs (with activity tags), stays keep their real start/end
   across midnight, flights are journeys, untracked stretches are Trace gap segments. Every time is local.
   Icons are Lucide (ISC), the same set Dawarich draws (mode_icon_name in tracks/segments_helper.rb). */
import { TZ } from '/shell/config.js';
export { TZ };
const h = (tag, cls, text) => { const e = document.createElement(tag); if (cls) e.className = cls; if (text != null) e.textContent = text; return e; };

/* ---- Lucide icons (paths as shipped in Dawarich's app/assets/svg/icons/lucide/outline) ---- */
const LUCIDE = {
  footprints: '<path d="M4 16v-2.38C4 11.5 2.97 10.5 3 8c.03-2.72 1.49-6 4.5-6C9.37 2 10 3.8 10 5.5c0 3.11-2 5.66-2 8.68V16a2 2 0 1 1-4 0Z"/><path d="M20 20v-2.38c0-2.12 1.03-3.12 1-5.62-.03-2.72-1.49-6-4.5-6C14.63 6 14 7.8 14 9.5c0 3.11 2 5.66 2 8.68V20a2 2 0 1 0 4 0Z"/><path d="M16 17h4"/><path d="M4 13h4"/>',
  bike: '<circle cx="18.5" cy="17.5" r="3.5"/><circle cx="5.5" cy="17.5" r="3.5"/><circle cx="15" cy="5" r="1"/><path d="M12 17.5V14l-3-3 4-3 2 3h2"/>',
  car: '<path d="M19 17h2c.6 0 1-.4 1-1v-3c0-.9-.7-1.7-1.5-1.9C18.7 10.6 16 10 16 10s-1.3-1.4-2.2-2.3c-.5-.4-1.1-.7-1.8-.7H5c-.6 0-1.1.4-1.4.9l-1.4 2.9A3.7 3.7 0 0 0 2 12v4c0 .6.4 1 1 1h2"/><circle cx="7" cy="17" r="2"/><path d="M9 17h6"/><circle cx="17" cy="17" r="2"/>',
  'train-front': '<path d="M8 3.1V7a4 4 0 0 0 8 0V3.1"/><path d="m9 15-1-1"/><path d="m15 15 1-1"/><path d="M9 19c-2.8 0-5-2.2-5-5v-4a8 8 0 0 1 16 0v4c0 2.8-2.2 5-5 5Z"/><path d="m8 19-2 3"/><path d="m16 19 2 3"/>',
  plane: '<path d="M17.8 19.2 16 11l3.5-3.5C21 6 21.5 4 21 3c-1-.5-3 0-4.5 1.5L13 8 4.8 6.2c-.5-.1-.9.1-1.1.5l-.3.5c-.2.5-.1 1 .3 1.3L9 12l-2 3H4l-1 1 3 2 2 3 1-1v-3l3-2 3.5 5.3c.3.4.8.5 1.3.3l.5-.2c.4-.3.6-.7.5-1.2z"/>',
  route: '<circle cx="6" cy="19" r="3"/><path d="M9 19h8.5a3.5 3.5 0 0 0 0-7h-11a3.5 3.5 0 0 1 0-7H15"/><circle cx="18" cy="5" r="3"/>',
  'chevron-down': '<path d="m6 9 6 6 6-6"/>', 'chevron-left': '<path d="m15 18-6-6 6-6"/>', 'chevron-right': '<path d="m9 18 6-6-6-6"/>',
  'calendar-clock': '<path d="M16 14v2.2l1.6 1"/><path d="M16 2v4"/><path d="M21 7.5V6a2 2 0 0 0-2-2H5a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h3.5"/><path d="M3 10h5"/><path d="M8 2v4"/><circle cx="16" cy="16" r="6"/>',
  play: '<polygon points="6 3 20 12 6 21 6 3"/>',
  activity: '<path d="M22 12h-2.48a2 2 0 0 0-1.93 1.46l-2.35 8.36a.25.25 0 0 1-.48 0L9.24 2.18a.25.25 0 0 0-.48 0l-2.35 8.36A2 2 0 0 1 4.49 12H2"/>',
};
export function icon(name, cls) {
  return '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"' +
    (cls ? ' class="' + cls + '"' : '') + ' aria-hidden="true">' + (LUCIDE[name] || LUCIDE.route) + '</svg>';
}
const iconEl = (name, cls) => { const t = document.createElement('template'); t.innerHTML = icon(name, cls); return t.content.firstChild; };

/* ---- modes: Trace names -> Dawarich icon + verb (transportation_verbs in locales/en.yml) ---- */
export const MODES = ['walk', 'cycle', 'drive', 'train', 'flight'];
export const MODE_ICON = { walk: 'footprints', cycle: 'bike', drive: 'car', train: 'train-front', flight: 'plane' };
export const MODE_LABEL = { walk: 'Walking', cycle: 'Cycling', drive: 'Driving', train: 'Train', flight: 'Flying' };
const VERB = { walk: 'Walked', cycle: 'Cycled', drive: 'Drove', train: 'Took the train', flight: 'Flew' };

/* ---- local formatting (Dawarich formats: hour_minute, weekday_month_day, month_year; en-GB order) ---- */
export const fmtT = ms => new Date(ms).toLocaleTimeString('en-GB', { hour: '2-digit', minute: '2-digit', timeZone: TZ });
const fmtShortDay = ms => new Date(ms).toLocaleDateString('en-GB', { day: 'numeric', month: 'short', timeZone: TZ });
const noon = key => { const [y, m, d] = key.split('-').map(Number); return new Date(Date.UTC(y, m - 1, d, 12)); };
export const weekdayMonthDay = key => noon(key).toLocaleDateString('en-GB', { weekday: 'long', day: 'numeric', month: 'long', timeZone: 'UTC' });
/* format_duration_short / format_dwell_minutes: "9h 34m", "50m", "1d 2h" */
export function durShort(ms) {
  const m = Math.max(0, Math.round(ms / 60000));
  if (m >= 1440) { const d = Math.floor(m / 1440), hh = Math.floor((m % 1440) / 60); return hh ? d + 'd ' + hh + 'h' : d + 'd'; }
  if (m >= 60) { const hh = Math.floor(m / 60), r = m % 60; return r ? hh + 'h ' + r + 'm' : hh + 'h'; }
  return m + 'm';
}
/* Settings > Units: the map page sets UNITS.mi; distances then read in miles / yards, speeds in mph */
export const UNITS = { mi: false };
const fmtKmMetric = km => km == null ? '' : km < 1 ? Math.round(km * 100) * 10 + ' m' : km >= 100 ? Math.round(km).toLocaleString('en-GB') + ' km' : km.toFixed(1) + ' km';
const fmtMiles = km => { if (km == null) return ''; const mi = km / 1.609344; return mi < .25 ? Math.round(mi * 1760 / 10) * 10 + ' yd' : mi >= 100 ? Math.round(mi).toLocaleString('en-GB') + ' mi' : mi.toFixed(1) + ' mi'; };
export const fmtKm = km => UNITS.mi ? fmtMiles(km) : fmtKmMetric(km);
export const fmtSpeed = kmh => UNITS.mi ? (kmh / 1.609344).toFixed(1) + ' mph' : kmh.toFixed(1) + ' km/h';
/* journey_leg_extra_height: the rail lengthens with the square root of the minutes, up to 80 px */
const legExtra = ms => { const m = Math.floor(ms / 60000); return m <= 0 ? 0 : Math.min(80, Math.round(Math.sqrt(m) * 3.2)); };
const plural = (n, one, many) => n + ' ' + (n === 1 ? one : many);
export const stayName = seg => { const n = (seg && seg.name) || ''; return n ? n.charAt(0).toUpperCase() + n.slice(1) : 'Unnamed place'; };

/* facts_line (Timeline::NoteEntries): "Home → Office → Home · 8.5 km", repeated places folded, six names at most */
export function factsLine(items, km) {
  const names = [];
  for (const it of items) if (it.type === 'stay') {
    let n = stayName(it.seg).split(',')[0].trim();
    // Trace names unnamed stays far away "1560.7 km from home": fold the ones a few hundred metres apart into one
    const far = /^([\d.]+) km from home$/i.exec(n); if (far) n = 'Away, ' + (Math.round(+far[1] / 10) * 10).toLocaleString('en-GB') + ' km from home';
    if (n && names[names.length - 1] !== n) names.push(n);
  }
  if (!names.length) return km > 0.005 ? fmtKm(km) : '';
  let route = names.slice(0, 6).join(' → ');
  if (names.length > 6) route += ' → …';
  return km > 0.005 ? route + ' · ' + fmtKm(km) : route;
}

/* ---- small pieces ---- */
function iconBtn(cls, iconName, label, onClick) {
  const b = h('button', cls); b.type = 'button'; b.title = label; b.setAttribute('aria-label', label);
  b.append(iconEl(iconName, 'w-4 h-4')); if (onClick) b.addEventListener('click', onClick); return b;
}
/* _day_nav: "< Monday, 30 November >"; the label opens the calendar */
function dayNav(label, ctx, nouns) {
  const nav = h('div', 'timeline-day-header__nav');
  const prev = iconBtn('tl-btn tl-btn--ghost tl-btn--xs tl-btn--square', 'chevron-left', 'Previous ' + nouns + ' (Left arrow)', ctx.onPrev);
  const next = iconBtn('tl-btn tl-btn--ghost tl-btn--xs tl-btn--square', 'chevron-right', 'Next ' + nouns + ' (Right arrow)', ctx.onNext);
  next.disabled = !!ctx.atEnd;
  const lab = h('button', 'font-semibold text-sm text-center flex-1 tl-datebtn', label); lab.type = 'button';
  lab.setAttribute('aria-haspopup', 'dialog'); lab.setAttribute('aria-expanded', 'false'); lab.setAttribute('aria-controls', 'cal'); lab.dataset.calbtn = '';
  lab.title = 'Pick a date'; lab.addEventListener('click', ctx.onCalendar);
  nav.append(prev, lab, next);
  return nav;
}
function todayAction(ctx) {
  const wrap = h('div', 'timeline-day-header__actions');
  const b = h('button', 'timeline-day-action timeline-day-action--text', 'Today'); b.type = 'button'; b.title = 'Jump to today (T)';
  b.disabled = !!ctx.isToday; b.addEventListener('click', ctx.onToday); wrap.append(b);
  return wrap;
}
/* .timeline-day-modes: one chip per mode with its distance, then the muted "1h 41m moving" */
export function modeChips(byMode, movingMs, cls = 'timeline-day-modes') {
  const box = h('div', cls);
  for (const m of MODES) if ((byMode[m] || 0) > 0.005) {
    const c = h('span', 'mode-chip'); c.dataset.mode = m;
    c.append(iconEl(MODE_ICON[m], 'mode-chip__icon'), h('span', 'sr-only', MODE_LABEL[m]), document.createTextNode(fmtKm(byMode[m])));
    box.append(c);
  }
  if (movingMs > 0) box.append(h('span', 'mode-chip mode-chip--muted', durShort(movingMs) + ' moving'));
  return box.childNodes.length ? box : null;
}

/* ---- entries ---- */
/* ctx: {date, isSelected(item), onSelect(item), onReplay(item), routeStatus(item) -> text, dayStart, dayEnd, today} */
function visitRow(it, ctx) {
  const ds = ctx.dayStart, de = ctx.dayEnd;
  const li = h('li', 'visit-row'); li.tabIndex = 0; li.setAttribute('role', 'button');
  li.dataset.key = it.key; li.dataset.entryType = 'visit'; it._el = li;
  const allDay = it.ct1 - it.ct0 >= 23 * 3600000;
  const t = h('div', 'visit-row__time');
  if (allDay) t.append(h('span', 'visit-row__all-day', 'All day')); else t.textContent = fmtT(it.ct0);
  const rail = h('div', 'visit-row__rail'); rail.append(h('span', 'visit-status-dot'));
  const content = h('div', 'visit-row__content');
  const title = h('div', 'visit-row__title'); title.append(h('span', null, stayName(it.seg)));
  const meta = h('div', 'visit-row__meta');
  // the real start and end (a stay that began yesterday says so), then the fix count, as Dawarich's "N pts"
  const open = it.seg.info && it.seg.info.open && ctx.date === ctx.today;
  const a = it.t0 < ds ? fmtShortDay(it.t0) + ' ' + fmtT(it.t0) : fmtT(it.t0);
  const b = open && it.t1 >= de - 1 ? 'now' : it.t1 > de ? fmtShortDay(it.t1) + ' ' + fmtT(it.t1) : fmtT(it.t1);
  meta.append(h('span', 'visit-row__address', a + ' – ' + b));
  if (it.seg.n) meta.append(h('span', 'visit-row__points', it.seg.n + ' pts'));
  const info = it.seg.info || {};
  if (info.silent_min >= 10) { const tg = h('span', 'visit-tag'); const dot = h('span', 'visit-tag__dot'); dot.style.background = 'var(--warn)'; tg.append(dot, document.createTextNode('signal quiet ' + durShort(info.silent_min * 60000))); meta.append(tg); }
  content.append(title, meta);
  const actions = h('div', 'visit-row__actions');
  if (!allDay) actions.append(h('span', 'visit-row__duration', durShort(it.ct1 - it.ct0)));
  li.append(t, rail, content, actions);
  li.setAttribute('aria-label', stayName(it.seg) + ' · ' + a + ' – ' + b + ' · ' + durShort(it.ct1 - it.ct0));
  const act = e => { if (e.type === 'keydown') { if (e.key !== 'Enter' && e.key !== ' ') return; e.preventDefault(); } ctx.onSelect(ctx.isSelected(it) ? null : it); };
  li.addEventListener('click', act); li.addEventListener('keydown', act);
  return li;
}

function journeySummary(it) {
  const sum = h('div', 'journey-leg__summary');
  const sep = () => h('span', 'journey-leg__sep', '·');
  if (it.flight) {
    sum.append(iconEl('plane', 'journey-leg__icon'), h('span', 'journey-leg__verb', 'Flew'), sep(), h('span', null, fmtKm(it.km)), sep(), h('span', null, durShort(it.ct1 - it.ct0)));
    return sum;
  }
  if (it.t0 < it.dayStart) sum.append(h('span', 'journey-leg__verb', 'Continued from ' + fmtShortDay(it.t0)), sep());
  if (it.legs.length === 1) {
    const l = it.legs[0];
    sum.append(iconEl(MODE_ICON[l.mode] || 'route', 'journey-leg__icon'), h('span', 'journey-leg__verb', l.short ? 'Short walk' : VERB[l.mode] || 'Travelled'));
    if (it.km > 0) sum.append(sep(), h('span', null, fmtKm(it.km)));
  } else {
    // several modes in one journey: each mode's icon with its distance
    it.legs.forEach((l, i) => {
      if (i) sum.append(h('span', 'journey-leg__sep journey-leg__then', '›'));
      const s = h('span', 'journey-leg__part'); s.append(iconEl(MODE_ICON[l.mode] || 'route', 'journey-leg__icon'), h('span', 'sr-only', MODE_LABEL[l.mode] + ' '), document.createTextNode(fmtKm(l.seg.km || 0)));
      sum.append(s);
    });
  }
  sum.append(sep(), h('span', null, durShort(it.dur)));
  if (it.activity) { const g = h('span', 'journey-leg__tag', 'Activity'); g.title = 'Activity: ' + (it.activity.type || 'recorded') + (it.activity.cover != null ? ' · ' + Math.round(it.activity.cover * 100) + '% of the trip' : ''); sum.append(g); }
  else if (it.watch) sum.append(h('span', 'journey-leg__tag', 'Watch'));
  return sum;
}
/* _track_info: Dist / Avg / Max, the mode, the parts of the journey, how the line was drawn, Replay */
function trackInfo(it, ctx) {
  const card = h('div', 'track-info-card');
  const stats = h('div', 'track-info-stats');
  const stat = (lab, val) => { const s = h('span'); s.append(h('span', 'track-info-stats__label', lab), document.createTextNode(' '), h('strong', null, val)); return s; };
  stats.append(stat('Dist', fmtKm(it.km)));
  const dur = it.flight ? it.ct1 - it.ct0 : it.dur;
  if (dur > 0 && it.km > 0) stats.append(stat('Avg', fmtSpeed(it.km / (dur / 3600000))));
  const mx = it.flight ? null : Math.max(0, ...it.legs.map(l => l.seg.max_kmh || 0));
  if (mx) stats.append(stat('Max', fmtSpeed(mx)));
  const modeLab = it.flight ? 'Flying' : it.legs.length === 1 ? MODE_LABEL[it.legs[0].mode] : plural(it.legs.length, 'part', 'parts');
  stats.append(h('span', 'track-info-mode', modeLab));
  card.append(stats);
  if (!it.flight && it.legs.length > 1) {
    const segs = h('div', 'track-info-segments');
    for (const lt of it._legItems) {
      const l = lt.legs[0];
      const row = h('div', 'segment-leg'); row.tabIndex = 0; row.setAttribute('role', 'button'); lt._el = row; row.dataset.key = lt.key;
      row.append(iconEl(MODE_ICON[l.mode] || 'route', 'segment-leg__icon'), h('span', 'segment-leg__mode', l.short ? 'Short walk' : MODE_LABEL[l.mode]));
      const nums = h('span', 'segment-leg__nums');
      nums.append(document.createTextNode(fmtKm(l.seg.km || 0)), h('span', 'segment-leg__mid', '·'), document.createTextNode(durShort(l.ct1 - l.ct0)), h('span', 'segment-leg__mid', '·'), document.createTextNode(fmtT(l.t0) + '–' + fmtT(l.t1)));
      row.append(nums);
      row.setAttribute('aria-label', 'Part: ' + MODE_LABEL[l.mode] + ' ' + fmtKm(l.seg.km || 0) + ', ' + fmtT(l.t0) + ' to ' + fmtT(l.t1));
      const act = e => { if (e.type === 'keydown') { if (e.key !== 'Enter' && e.key !== ' ') return; e.preventDefault(); } e.stopPropagation(); ctx.onSelect(ctx.isSelected(lt) ? it : lt); };
      row.addEventListener('click', act); row.addEventListener('keydown', act);
      segs.append(row);
    }
    card.append(segs);
  }
  const actions = h('div', 'track-info-actions');
  const note = h('span', 'track-info-note');
  const bits = [];
  if (it.activity) bits.push('Activity: ' + (it.activity.type || 'recorded') + (it.activity.cover != null ? ' · ' + Math.round(it.activity.cover * 100) + '%' : ''));
  const st = ctx.routeStatus ? ctx.routeStatus(it) : ''; if (st) bits.push(st);
  note.textContent = bits.join(' · ');
  actions.append(note);
  if (ctx.onReplay) {
    const rb = h('button', 'tl-btn tl-btn--ghost tl-btn--xs track-info-replay'); rb.type = 'button';
    rb.append(iconEl('play', 'w-3 h-3'), h('span', null, 'Replay'));
    rb.addEventListener('click', e => { e.stopPropagation(); ctx.onReplay(it); });
    actions.append(rb);
  }
  card.append(actions);
  return card;
}
function journeyRow(it, ctx) {
  const li = h('li', 'timeline-entry timeline-entry--journey'); li.dataset.key = it.key; li.dataset.entryType = 'journey'; it._el = li;
  li.style.setProperty('--tl-leg-extra', legExtra(it.flight ? it.ct1 - it.ct0 : it.dur) + 'px');
  const leg = h('div', 'journey-leg cursor-pointer'); leg.tabIndex = 0; leg.setAttribute('role', 'button'); leg.setAttribute('aria-expanded', 'false');
  leg.append(h('div', 'journey-leg__time', fmtT(Math.max(it.t0, ctx.dayStart))), h('div', 'journey-leg__rail-col'), journeySummary(it), iconEl('chevron-down', 'journey-leg__chevron track-info-chevron'));
  const panel = h('div', 'track-info-panel'); panel.hidden = true;
  li.append(leg, panel);
  const act = e => {
    if (e.type === 'keydown') { if (e.key !== 'Enter' && e.key !== ' ') return; e.preventDefault(); }
    const sel = ctx.isSelected(it) || (it._legItems || []).some(x => ctx.isSelected(x));
    ctx.onSelect(sel ? null : it);
  };
  leg.addEventListener('click', act); leg.addEventListener('keydown', act);
  it._expand = on => {   // the track-info card opens with the selection (Dawarich: toggleTrackInfo + entry-click)
    if (on && !panel.firstChild) panel.append(trackInfo(it, ctx));
    panel.hidden = !on; leg.setAttribute('aria-expanded', String(on));
    leg.querySelector('.track-info-chevron').classList.toggle('expanded', on);
  };
  const lbl = it.flight ? 'Flight, ' + fmtKm(it.km) : it.legs.map(l => MODE_LABEL[l.mode] + ' ' + fmtKm(l.seg.km || 0)).join(', ');
  leg.setAttribute('aria-label', lbl + ', ' + durShort(it.flight ? it.ct1 - it.ct0 : it.dur) + ', from ' + fmtT(it.t0));
  return li;
}
function gapRow(it) {
  const li = h('li', 'timeline-entry timeline-entry--gap'); li.dataset.key = it.key; li.dataset.entryType = 'gap'; it._el = li;
  li.style.setProperty('--tl-leg-extra', legExtra(it.ct1 - it.ct0) + 'px');
  const g = h('div', 'gap-leg');
  g.append(h('div', 'gap-leg__time', fmtT(it.ct0)), h('div', 'gap-leg__rail-col'), h('div', 'gap-leg__summary', durShort(it.ct1 - it.ct0) + ' untracked'), h('span'));
  li.append(g);
  return li;
}
/* the day's rows: visits, journeys, gaps (flights are journeys) */
export function entryList(items, ctx) {
  const ol = h('ol', 'timeline-entries');
  for (const it of items) {
    it.dayStart = ctx.dayStart;
    if (it.type === 'stay') ol.append(visitRow(it, ctx));
    else if (it.type === 'journey' || it.flight) ol.append(journeyRow(it, ctx));
    else ol.append(gapRow(it));
  }
  return ol;
}

/* ---- one day (Day view): _day.html.erb without `range` ---- */
/* day: {date, items, visits, facts, byMode, movingMs, status, empty: 'none'|'points'|null}; ctx as entryList + nav handlers */
export function renderDay(root, day, ctx) {
  const wrap = h('div', 'timeline-day'); wrap.dataset.day = day.date;
  const head = h('div', 'timeline-day-header');
  const top = h('div', 'timeline-day-header__top');
  top.append(dayNav(weekdayMonthDay(day.date), ctx, 'day'), todayAction(ctx));
  head.append(top);
  if (day.loading) {
    head.append(h('p', 'timeline-day-header__summary', 'Loading…'));
    wrap.append(head);
    const sk = h('div', 'tl-skeleton'); for (let i = 0; i < 6; i++) sk.append(h('div', 'skel')); wrap.append(sk);
    root.replaceChildren(wrap); return wrap;
  }
  if (day.error) {
    head.append(h('p', 'timeline-day-header__summary', 'Could not load this day.'));
    wrap.append(head);
    const box = h('div', 'text-center text-base-content-60 py-8');
    box.append(h('p', 'text-sm', 'The location service did not answer. The map still works.'));
    const b = h('button', 'tl-btn tl-btn--ghost tl-btn--xs', 'Try again'); b.type = 'button'; b.addEventListener('click', ctx.onRetry); box.append(b);
    wrap.append(box); root.replaceChildren(wrap); return wrap;
  }
  const sumP = h('p', 'timeline-day-header__summary');
  const vc = h('span', null, plural(day.visits, 'visit', 'visits')); vc.setAttribute('aria-live', 'polite'); sumP.append(vc);
  if (day.facts) { sumP.append(document.createTextNode(' · ')); sumP.append(h('span', 'timeline-day-facts', day.facts)); }
  head.append(sumP);
  wrap.append(head);
  const chips = modeChips(day.byMode, day.movingMs); if (chips) wrap.append(chips);
  if (day.items.length) wrap.append(entryList(day.items, ctx));
  if (day.empty === 'none' || (!day.items.length && day.empty !== 'points')) {
    const box = h('div', 'text-center text-base-content-60 py-8');
    box.append(h('p', 'text-sm', 'No data recorded this day.'), h('p', 'text-xs mt-1', day.items.length ? 'No GPS points reached Trace for this date; the stay above is inferred from the days around it.' : 'No GPS points reached Trace for this date.'));
    wrap.append(box);
  } else if (day.empty === 'points') {
    const box = h('p', 'text-center text-sm text-base-content-60 py-6', (day.points ? plural(day.points, 'GPS point', 'GPS points') : 'GPS points') + ' recorded, no trips this day.');
    wrap.append(box);
  }
  const foot = h('footer', 'timeline-day-footer');
  foot.append(iconBtn('tl-btn tl-btn--ghost tl-btn--xs tl-btn--square', 'chevron-left', 'Previous day', ctx.onPrev));
  foot.append(h('span', 'timeline-day-footer__note', day.status || ''));
  const nx = iconBtn('tl-btn tl-btn--ghost tl-btn--xs tl-btn--square', 'chevron-right', 'Next day', ctx.onNext); nx.disabled = !!ctx.atEnd; foot.append(nx);
  wrap.append(foot);
  root.replaceChildren(wrap);
  return wrap;
}

/* ---- a period (Week / Month / Custom): _feed.html.erb with `range`, each day a <details> diary entry ---- */
const monthYear = key => noon(key).toLocaleDateString('en-GB', { month: 'long', year: 'numeric', timeZone: 'UTC' });
const weekday = key => noon(key).toLocaleDateString('en-GB', { weekday: 'long', timeZone: 'UTC' });
/* period_label, en-GB order: "1 – 30 November 2026", "28 November – 4 December 2026" */
export function periodLabel(a, b) {
  const A = noon(a), B = noon(b), o = { timeZone: 'UTC' };
  if (a === b) return A.toLocaleDateString('en-GB', { day: 'numeric', month: 'long', year: 'numeric', ...o });
  const sameY = A.getUTCFullYear() === B.getUTCFullYear(), sameM = sameY && A.getUTCMonth() === B.getUTCMonth();
  // across months the names are short ("3 Sep –"): the long form did not fit the panel head (truncated)
  const month = sameM ? 'long' : 'short';
  const from = sameM ? String(A.getUTCDate()) : A.toLocaleDateString('en-GB', { day: 'numeric', month, ...(sameY ? {} : { year: 'numeric' }), ...o });
  return from + ' – ' + B.toLocaleDateString('en-GB', { day: 'numeric', month, year: 'numeric', ...o });
}
/* range: {start, end, label, days:[{date, km, by_mode, moving_min, trips, stays, points}], totals (/stats), statsEl}
   ctx: nav handlers + onDayOpen(date|null), renderDayBody(date, container) -> Promise */
export function renderRange(root, range, ctx) {
  const box = h('div', 'timeline-range');
  const head = h('div', 'timeline-range-head');
  const left = h('div', 'min-w-0 flex-1');
  left.append(dayNav(range.label, ctx, ctx.noun));
  const metaRow = h('div', 'timeline-range-head__row');
  const meta = h('div', 'timeline-range-head__meta');
  const days = range.days || [];
  const visits = days.reduce((a, d) => a + (d.visits ?? d.stays ?? 0), 0);
  meta.textContent = range.loading ? 'Loading…' : plural(days.length, 'day', 'days') + ' · ' + plural(visits, 'visit', 'visits');
  // "All days" closes the open day (Dawarich: allDaysButton in the range head)
  const all = h('button', 'tl-btn tl-btn--ghost tl-btn--xs', 'All days'); all.type = 'button'; all.hidden = true; all.title = 'Close the open day (Esc)';
  metaRow.append(meta, all);
  left.append(metaRow);
  if (range.statsEl) { range.statsEl.classList.add('timeline-range-head__meta'); left.append(range.statsEl); }
  const right = h('div', 'timeline-range-head__actions');
  right.append(todayAction(ctx).firstChild);
  head.append(left, right);
  box.append(head);
  const t = range.totals;
  if (t) { const chips = modeChips(t.by_mode || {}, (t.moving_min || 0) * 60000, 'timeline-day-modes timeline-range-modes'); if (chips) box.append(chips); }
  if (range.loading) { const sk = h('div', 'tl-skeleton'); for (let i = 0; i < 8; i++) sk.append(h('div', 'skel')); box.append(sk); root.replaceChildren(box); return box; }
  if (range.error) { box.append(h('p', 'text-center text-sm text-base-content-60 py-6', 'Could not load this period.')); root.replaceChildren(box); return box; }
  if (!days.some(d => d.points > 0 || d.km > 0)) box.append(h('p', 'text-center text-sm text-base-content-60 py-6', 'Nothing recorded in this period.'));
  const list = h('div', 'timeline-diary');
  const sections = [];
  for (const d of days.slice().reverse()) {   // a period reads like a diary, from its latest day back
    const sec = h('section', 'timeline-diary-day'); sec.dataset.day = d.date;
    const none = !(d.points > 0) && !(d.km > 0);
    const det = h(none ? 'div' : 'details', 'timeline-day' + (none ? ' timeline-day--nodata' : ''));
    if (!none) det.setAttribute('name', 'timeline-range-day');
    det.dataset.day = d.date;
    const sum = h(none ? 'div' : 'summary', 'timeline-day-header timeline-day-header--range timeline-diary-head');
    sum.append(h('span', 'timeline-diary-head__number', String(+d.date.slice(8))));
    const names = h('span', 'min-w-0');
    names.append(h('span', 'timeline-diary-head__weekday', weekday(d.date)), h('span', 'timeline-diary-head__month', monthYear(d.date)));
    sum.append(names);
    const m = h('span', 'timeline-day-header__meta ml-auto');
    const vc = h('span', 'tl-visit-count', none ? 'No data' : plural(d.visits ?? d.stays ?? 0, 'visit', 'visits')); vc.setAttribute('aria-live', 'polite');
    m.append(vc); if (!none) m.append(iconEl('chevron-down', 'timeline-day-chevron'));
    sum.append(m);
    const facts = h('span', 'timeline-diary-head__facts');
    facts.textContent = none ? 'No GPS points this day.' : d.facts != null ? d.facts : d.trips > 0 ? plural(d.trips, 'trip', 'trips') + ' · ' + fmtKm(d.km) : 'GPS points recorded, no trips.';
    sum.append(facts);
    if (!none) { const ch = modeChips(d.by_mode || {}, (d.moving_min || 0) * 60000, 'timeline-day-modes timeline-diary-head__modes'); if (ch) sum.append(ch); }
    det.append(sum);
    if (!none) {
      const body = h('div', 'timeline-diary-body');
      det.append(body);
      det.addEventListener('toggle', () => {
        if (det.open) {
          // one open day at a time (the shared `name` does this where the browser supports it)
          for (const o of list.querySelectorAll('details.timeline-day[open]')) if (o !== det) o.open = false;
          if (!body.dataset.done) { body.dataset.done = '1'; body.append(h('p', 'text-center text-sm text-base-content-60 py-6', 'Loading…')); ctx.renderDayBody(d.date, body); }
        }
        const open = list.querySelector('details.timeline-day[open]');
        all.hidden = !open;
        ctx.onDayOpen(open ? open.dataset.day : null);
      });
    }
    sec.append(det); list.append(sec); sections.push(sec);
  }
  all.addEventListener('click', () => { const o = list.querySelector('details.timeline-day[open]'); if (o) o.open = false; });
  box.append(list);
  root.replaceChildren(box);
  return box;
}
/* update a diary row once that day's timeline is in (visit count, facts) */
export function updateDiaryDay(root, date, { visits, facts }) {
  const sec = root.querySelector('.timeline-diary-day[data-day="' + date + '"]'); if (!sec) return;
  const vc = sec.querySelector('.tl-visit-count'); if (vc && visits != null && !sec.querySelector('.timeline-day--nodata')) vc.textContent = plural(visits, 'visit', 'visits');
  const f = sec.querySelector('.timeline-diary-head__facts'); if (f && facts) f.textContent = facts;
}
