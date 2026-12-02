/* Trace UI: week / month / custom periods and the calendar (step 2). Own code, built around Dawarich's modules:
   monthGridStart (utils/month_grid.js, unchanged) lays out the calendar grid, firstDayOfWeek comes from Dawarich's i18n.js.
   The period's diary itself is in feed.js (Dawarich's range feed); its totals use RangeStatistics (trace.js).
   The calendar's day tooltip follows the logic of Dawarich's year_calendar_controller.js (show/hide above the hovered cell,
   clamped to its box), without Stimulus. All times and days are local (the server's time zone). */
import { monthGridStart } from 'maps_maplibre/utils/month_grid';
import { firstDayOfWeek } from 'i18n';

const MODES = ['walk', 'cycle', 'drive', 'train', 'flight'];
const MODE_LABEL = { walk: 'Walk', cycle: 'Cycle', drive: 'Drive', train: 'Train', flight: 'Flight' };
const h = (tag, cls, text) => { const e = document.createElement(tag); if (cls) e.className = cls; if (text != null) e.textContent = text; return e; };
const pad2 = n => String(n).padStart(2, '0');
export const ymd = d => d.getFullYear() + '-' + pad2(d.getMonth() + 1) + '-' + pad2(d.getDate());       // local fields: the grid dates are plain calendar dates
const parse = k => { const [y, m, d] = k.split('-').map(Number); return new Date(y, m - 1, d); };
export const addDays = (k, n) => { const d = parse(k); d.setDate(d.getDate() + n); return ymd(d); };
export const daysBetween = (a, b) => Math.round((parse(b) - parse(a)) / 864e5);
const long = k => parse(k).toLocaleDateString('en-GB', { weekday: 'long', day: 'numeric', month: 'long' });
const short = (k, year) => parse(k).toLocaleDateString('en-GB', { day: 'numeric', month: 'short', ...(year ? { year: 'numeric' } : {}) });
import { fmtKm } from './feed.js';   // follows Settings > Units
export const fmtMin = m => { m = Math.round(m); if (m < 60) return m + 'm'; const hh = Math.floor(m / 60), r = m % 60; return r ? hh + 'h ' + r + 'm' : hh + 'h'; };

/* ---- periods ---- */
export function periodOf(view, anchor) {
  if (view === 'week') { const fd = firstDayOfWeek(), wd = parse(anchor).getDay(); const back = (wd - fd + 7) % 7; const s = addDays(anchor, -back); return { start: s, end: addDays(s, 6) }; }
  if (view === 'month') { const d = parse(anchor); return { start: ymd(new Date(d.getFullYear(), d.getMonth(), 1)), end: ymd(new Date(d.getFullYear(), d.getMonth() + 1, 0)) }; }
  return { start: anchor, end: anchor };
}
export function shiftPeriod(view, r, dir) {
  if (view === 'week') return periodOf('week', addDays(r.start, 7 * dir));
  if (view === 'month') { const d = parse(r.start); return periodOf('month', ymd(new Date(d.getFullYear(), d.getMonth() + dir, 1))); }
  const n = daysBetween(r.start, r.end) + 1; return { start: addDays(r.start, n * dir), end: addDays(r.end, n * dir) };
}
export function periodLabel(view, r) {
  if (view === 'month') return parse(r.start).toLocaleDateString('en-GB', { month: 'long', year: 'numeric' });
  const a = parse(r.start), b = parse(r.end), sameY = a.getFullYear() === b.getFullYear(), sameM = sameY && a.getMonth() === b.getMonth();
  if (sameM) return a.getDate() + '–' + b.toLocaleDateString('en-GB', { day: 'numeric', month: 'short' });
  return short(r.start, !sameY) + ' – ' + short(r.end, true);
}

/* ---- calendar with a heat per day ---- */
function readable(bg) {   // '#fff' or '#111' for text on this fill
  const m = /^#([0-9a-f]{6})$/i.exec(bg.trim()); if (!m) return '';
  const n = parseInt(m[1], 16), f = c => { c /= 255; return c <= .03928 ? c / 12.92 : ((c + .055) / 1.055) ** 2.4; };
  const L = .2126 * f(n >> 16) + .7152 * f((n >> 8) & 255) + .0722 * f(n & 255);
  return L > .3 ? '#111418' : '#ffffff';
}
export class Calendar {
  /* o: {root, client, todayKey(), getView(), getRange(), onPickDay(date), onPickRange(start, end)} */
  constructor(o) {
    Object.assign(this, o); this.month = null; this.cache = new Map(); this.pend = null; this.token = 0;
    this.root.addEventListener('click', e => {
      const b = e.target.closest('button'); if (!b) return;
      if (b.dataset.nav) { this.month = new Date(this.month.getFullYear(), this.month.getMonth() + +b.dataset.nav, 1); this.render(); }
      else if (b.dataset.date) this.pick(b.dataset.date);
      else if (b.dataset.act === 'today') { this.month = null; this.pend = null; this.onPickDay(this.todayKey()); }
    });
    this.root.addEventListener('pointerover', e => { const c = e.target.closest('[data-date]'); c ? this.tip(c) : this.untip(); });
    this.root.addEventListener('pointerleave', () => this.untip());
    this.root.addEventListener('focusin', e => { const c = e.target.closest('[data-date]'); if (c) this.tip(c); });
    this.root.addEventListener('focusout', () => this.untip());
  }
  get open() { return !this.root.hidden; }
  show() { const r = this.getRange(); const t = this.todayKey(); const d = parse(r.end > t ? t : r.end); this.month = new Date(d.getFullYear(), d.getMonth(), 1); this.pend = null; this.root.hidden = false; this.render(); }
  hide() { this.root.hidden = true; this.pend = null; this.untip(); }
  toggle() { this.open ? this.hide() : this.show(); }
  pick(date) {
    if (date > this.todayKey()) return;
    if (this.getView() === 'custom') {
      if (!this.pend) { this.pend = date; this.render(); return; }
      const a = this.pend < date ? this.pend : date, b = this.pend < date ? date : this.pend; this.pend = null; this.onPickRange(a, b);
    } else this.onPickDay(date);
  }
  async stats(gs, ge) {
    const key = gs + '|' + ge, hit = this.cache.get(key);
    if (hit && Date.now() - hit.at < 60000) return hit.map;
    const end = ge > this.todayKey() ? this.todayKey() : ge, map = new Map();
    try { const d = await this.client.fetchStats(gs, end); for (const x of d.days || []) map.set(x.date, x); } catch (e) { /* the grid still works without heat */ }
    this.cache.set(key, { at: Date.now(), map }); return map;
  }
  render() {
    const m = this.month, fd = firstDayOfWeek(), start = monthGridStart(m.getFullYear(), m.getMonth(), fd), gs = ymd(start), ge = addDays(gs, 41);
    const tok = ++this.token, today = this.todayKey(), view = this.getView(), r = this.getRange();
    const head = h('div', 'cal-head');
    const nav = (n, label, d) => { const b = h('button', 'ib sm'); b.type = 'button'; b.dataset.nav = n; b.setAttribute('aria-label', label); b.innerHTML = '<svg viewBox="0 0 24 24"><path d="' + d + '"/></svg>'; return b; };
    const t = h('b', null, m.toLocaleDateString('en-GB', { month: 'long', year: 'numeric' }));
    const tb = h('button', 'chip-btn sm', 'Today'); tb.type = 'button'; tb.dataset.act = 'today';
    head.append(nav(-1, 'Previous month', 'M15 5l-7 7 7 7'), t, nav(1, 'Next month', 'M9 5l7 7-7 7'), tb);
    const wk = h('div', 'cal-wk'); for (let i = 0; i < 7; i++) wk.append(h('span', null, new Date(2024, 0, 7 + fd + i).toLocaleDateString('en-GB', { weekday: 'narrow' })));
    const grid = h('div', 'cal-grid'); grid.setAttribute('role', 'grid');
    const hint = h('p', 'cal-hint', view === 'custom' ? (this.pend ? 'Now pick the last day.' : 'Pick the first day, then the last.') : view === 'week' ? 'Pick any day to open its week.' : view === 'month' ? 'Pick any day to open its month.' : 'Pick a day.');
    this.root.replaceChildren(head, wk, grid, hint);
    const seq = [1, 2, 3, 4, 5].map(i => getComputedStyle(document.documentElement).getPropertyValue('--seq' + i).trim());
    const cells = [];
    for (let i = 0; i < 42; i++) {
      const k = addDays(gs, i), d = parse(k), b = h('button', 'cd', String(d.getDate())); b.type = 'button'; b.dataset.date = k;
      if (d.getMonth() !== m.getMonth()) b.classList.add('out');
      if (k === today) b.classList.add('today');
      if (k > today) { b.disabled = true; b.classList.add('future'); }
      const lo = this.pend ? this.pend : r.start, hi = this.pend ? this.pend : r.end;
      if (k >= lo && k <= hi) b.classList.add('sel'); if (k === lo) b.classList.add('s0'); if (k === hi) b.classList.add('s1');
      b.setAttribute('aria-label', long(k)); cells.push(b); grid.append(b);
    }
    this.stats(gs, ge).then(map => {
      if (tok !== this.token) return;
      for (const b of cells) {
        const s = map.get(b.dataset.date); b.dataset.km = s ? s.km : ''; b.dataset.info = s ? (s.km > 0 ? fmtKm(s.km) + (s.trips ? ' · ' + s.trips + (s.trips === 1 ? ' trip' : ' trips') : '') : (s.points > 0 ? 'No trips' : '')) : '';
        if (s && s.heat > 0) { const bg = seq[Math.min(5, s.heat) - 1]; b.style.setProperty('--hb', bg); b.style.setProperty('--hf', readable(bg) || 'var(--text)'); b.classList.add('hot'); }
      }
    });
  }
  tip(c) {
    let t = this.root.querySelector('.cal-tip'); if (!t) { t = h('div', 'cal-tip'); t.append(h('b'), h('span')); this.root.append(t); }
    t.children[0].textContent = long(c.dataset.date); t.children[1].textContent = c.dataset.info || (c.dataset.date > this.todayKey() ? '' : 'No data');
    t.hidden = false;
    const box = this.root.getBoundingClientRect(), r = c.getBoundingClientRect();   // same placement rule as year_calendar_controller#show
    let left = r.left - box.left + r.width / 2 - t.offsetWidth / 2; left = Math.max(0, Math.min(left, box.width - t.offsetWidth));
    t.style.left = left + 'px'; t.style.top = (r.top - box.top - t.offsetHeight - 6) + 'px';
  }
  untip() { const t = this.root.querySelector('.cal-tip'); if (t) t.hidden = true; }
}

/* ---- All time: Dawarich's all-time summary (insights _stats_row + _year_cards + _months), in the side panel ----
   state: {days: /stats days (first day with data .. today), totals: /stats, countries: [{code, name, days}] | null (loading),
           statsEl (RangeStatistics "points · km"), today, openYears: [YYYY] | null, loading, error}
   ctx: {onMonth('YYYY-MM'), onYears([YYYY open]), onCalendar()}. Flights are counted apart from the ground distance. */
import { modeChips, icon } from './feed.js';
/* two Lucide icons feed.js does not carry (map-pin, globe; ISC) */
const EXTRA_ICON = { pin: '<path d="M20 10c0 4.993-5.539 10.193-7.399 11.799a1 1 0 0 1-1.202 0C9.539 20.193 4 14.993 4 10a8 8 0 0 1 16 0"/><circle cx="12" cy="10" r="3"/>',
  globe: '<circle cx="12" cy="12" r="10"/><path d="M12 2a14.5 14.5 0 0 0 0 20 14.5 14.5 0 0 0 0-20"/><path d="M2 12h20"/>' };
const iconHTML = (name, cls) => EXTRA_ICON[name] ? '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" class="' + cls + '" aria-hidden="true">' + EXTRA_ICON[name] + '</svg>' : icon(name, cls);
const MONTH = ['January', 'February', 'March', 'April', 'May', 'June', 'July', 'August', 'September', 'October', 'November', 'December'];
const longDate = k => parse(k).toLocaleDateString('en-GB', { day: 'numeric', month: 'long', year: 'numeric' });
const num = n => Math.round(n || 0).toLocaleString('en-GB');
const ground = bm => Object.fromEntries(Object.entries(bm || {}).filter(([m]) => m !== 'flight'));
const sumKm = bm => Object.values(bm).reduce((a, k) => a + (+k || 0), 0);
const plural = (n, one, many) => num(n) + ' ' + (n === 1 ? one : many);
function addModes(into, bm) { for (const [m, k] of Object.entries(bm || {})) into[m] = (into[m] || 0) + (+k || 0); }
export function allTimeYears(days, today) {
  const years = new Map();
  for (const d of days) {
    const y = d.date.slice(0, 4), ym = d.date.slice(0, 7);
    let Y = years.get(y); if (!Y) { Y = { year: y, by_mode: {}, days_out: 0, trips: 0, moving_min: 0, tracked: 0, months: new Map() }; years.set(y, Y); }
    let M = Y.months.get(ym); if (!M) { M = { month: ym, by_mode: {}, days_out: 0, trips: 0, moving_min: 0, tracked: 0 }; Y.months.set(ym, M); }
    for (const o of [Y, M]) { addModes(o.by_mode, d.by_mode); o.trips += d.trips || 0; o.moving_min += d.moving_min || 0; if (d.trips > 0) o.days_out++; if (d.points > 0 || d.km > 0) o.tracked++; }
  }
  // every month from the first one to this one, so a gap reads as a gap
  const out = [];
  for (const Y of years.values()) {
    const first = [...Y.months.keys()].sort()[0], last = Y.year === today.slice(0, 4) ? today.slice(0, 7) : Y.year + '-12';
    for (let m = +first.slice(5); m <= +last.slice(5); m++) { const ym = Y.year + '-' + pad2(m); if (!Y.months.has(ym)) Y.months.set(ym, { month: ym, by_mode: {}, days_out: 0, trips: 0, moving_min: 0, tracked: 0 }); }
    Y.monthList = [...Y.months.values()].sort((a, b) => b.month.localeCompare(a.month));
    out.push(Y);
  }
  return out.sort((a, b) => b.year.localeCompare(a.year));
}
export function renderAllTime(root, st, ctx) {
  const box = h('div', 'timeline-range alltime');
  const head = h('div', 'timeline-range-head');
  const left = h('div', 'min-w-0 flex-1');
  const t = h('button', 'font-semibold text-sm tl-datebtn alltime-title', 'All time'); t.type = 'button'; t.dataset.calbtn = ''; t.title = 'Pick a date';
  t.setAttribute('aria-haspopup', 'dialog'); t.setAttribute('aria-expanded', 'false'); t.setAttribute('aria-controls', 'cal'); t.addEventListener('click', ctx.onCalendar);
  left.append(t);
  const days = st.days || [], first = days.length ? days[0].date : null;
  const meta = h('div', 'timeline-range-head__meta');
  meta.textContent = st.loading ? 'Loading…' : first ? 'Since ' + longDate(first) + ' · ' + plural(daysBetween(first, st.today) + 1, 'day', 'days') : 'Nothing recorded yet';
  left.append(meta);
  if (st.statsEl) { st.statsEl.classList.add('timeline-range-head__meta'); left.append(st.statsEl); }
  head.append(left); box.append(head);
  if (st.loading) { const sk = h('div', 'tl-skeleton'); for (let i = 0; i < 8; i++) sk.append(h('div', 'skel')); box.append(sk); root.replaceChildren(box); return box; }
  if (st.error) { box.append(h('p', 'text-center text-sm text-base-content-60 py-6', 'Could not load the history.')); root.replaceChildren(box); return box; }
  const T = st.totals || {}, gm = ground(T.by_mode), flown = +(T.by_mode || {}).flight || 0;
  const tracked = days.filter(d => d.points > 0 || d.km > 0).length;
  // totals (Dawarich insights _stats_row): distance on the ground, flown, days out, trips, places, countries
  const grid = h('div', 'alltime-stats');
  const stat = (ic, label, value, sub, title) => {
    const c = h('div', 'alltime-stat'); if (title) c.title = title;
    const l = h('div', 'alltime-stat__label'); l.innerHTML = iconHTML(ic, 'w-3 h-3'); l.append(document.createTextNode(label));
    c.append(l, h('div', 'alltime-stat__value tabular-nums', value)); if (sub) c.append(h('div', 'alltime-stat__sub', sub)); grid.append(c);
  };
  stat('route', 'Distance', fmtKm(sumKm(gm)), 'on the ground');
  stat('plane', 'Flown', flown > 0 ? fmtKm(flown) : '—', flown > 0 ? 'kept apart' : 'no flights');
  stat('calendar-clock', 'Days out', num(T.days_out), 'of ' + plural(tracked, 'day', 'days') + ' tracked');
  stat('activity', 'Trips', num(T.trips), T.moving_min ? fmtMin(T.moving_min) + ' moving' : '');
  stat('pin', 'Places', num(T.places), 'stayed at');
  const cs = st.countries;
  stat('globe', 'Countries', cs == null ? '…' : cs.length ? String(cs.length) : '—', cs == null ? 'Loading…' : cs.slice(0, 3).map(c => c.name).join(', ') + (cs.length > 3 ? ' +' + (cs.length - 3) : ''),
    cs && cs.length ? cs.map(c => c.name + ' · ' + plural(c.days, 'day', 'days')).join('\n') : '');
  box.append(grid);
  const chips = modeChips(gm, 0, 'timeline-day-modes alltime-modes'); if (chips) box.append(chips);
  // years, newest first, each with its months (Dawarich _year_cards + _months); a month opens the Month view
  const years = allTimeYears(days, st.today);
  const open = new Set(st.openYears || (years[0] ? [years[0].year] : []));
  const list = h('div', 'alltime-years');
  list.append(h('h3', 'alltime-years__title', 'Years'));
  for (const Y of years) {
    const det = h('details', 'alltime-year'); det.dataset.year = Y.year; det.open = open.has(Y.year);
    const sum = h('summary', 'alltime-year__head');
    const yg = ground(Y.by_mode), yf = +Y.by_mode.flight || 0;
    const top = h('div', 'alltime-year__top');
    top.append(h('span', 'alltime-year__name tabular-nums', Y.year), h('span', 'alltime-year__km tabular-nums', fmtKm(sumKm(yg))));
    const chev = document.createElement('template'); chev.innerHTML = icon('chevron-down', 'alltime-year__chev'); top.append(chev.content.firstChild);
    sum.append(top);
    sum.append(h('div', 'alltime-year__meta', plural(Y.days_out, 'day out', 'days out') + ' · ' + plural(Y.trips, 'trip', 'trips') + (yf > 0 ? ' · ' + fmtKm(yf) + ' flown' : '')));
    // the month strip: one bar per month, stronger with more ground distance
    const strip = h('div', 'alltime-strip'); strip.setAttribute('role', 'img');
    const longest = Math.max(0, ...Y.monthList.map(M => sumKm(ground(M.by_mode))));
    strip.setAttribute('aria-label', 'Distance per month in ' + Y.year);
    for (let m = 1; m <= 12; m++) {
      const M = Y.months.get(Y.year + '-' + pad2(m)), k = M ? sumKm(ground(M.by_mode)) : 0;
      const b = h('span', 'alltime-strip__bar'); b.title = MONTH[m - 1] + ': ' + (M ? fmtKm(k) : 'no data');
      b.style.setProperty('--w', longest > 0 && k > 0 ? Math.round(20 + k / longest * 80) + '%' : '0%'); strip.append(b);
    }
    sum.append(strip);
    det.append(sum);
    const months = h('div', 'alltime-months');
    for (const M of Y.monthList) {
      const b = h('button', 'alltime-month' + (M.tracked ? '' : ' alltime-month--empty')); b.type = 'button'; b.dataset.month = M.month;
      b.title = 'Open ' + MONTH[+M.month.slice(5) - 1] + ' ' + Y.year;
      const row = h('span', 'alltime-month__row');
      const mg = ground(M.by_mode), mf = +M.by_mode.flight || 0;
      row.append(h('span', 'alltime-month__name', MONTH[+M.month.slice(5) - 1]), h('span', 'alltime-month__km tabular-nums', M.tracked ? (sumKm(mg) >= .05 ? fmtKm(sumKm(mg)) : 'No trips') : 'No data'));
      b.append(row);
      if (M.tracked) {
        b.append(h('span', 'alltime-month__meta', plural(M.days_out, 'day out', 'days out') + (M.trips ? ' · ' + plural(M.trips, 'trip', 'trips') : '') + (mf > 0 ? ' · ' + fmtKm(mf) + ' flown' : '')));
        const ch = modeChips(mg, 0, 'timeline-day-modes timeline-diary-head__modes alltime-month__modes'); if (ch) b.append(ch);
      }
      if (M.tracked) b.addEventListener('click', () => ctx.onMonth(M.month)); else { b.disabled = true; b.title = 'Nothing recorded in ' + MONTH[+M.month.slice(5) - 1] + ' ' + Y.year; }
      months.append(b);
    }
    det.append(months);
    det.addEventListener('toggle', () => ctx.onYears([...list.querySelectorAll('details.alltime-year[open]')].map(d => d.dataset.year)));
    list.append(det);
  }
  box.append(list);
  root.replaceChildren(box);
  return box;
}
