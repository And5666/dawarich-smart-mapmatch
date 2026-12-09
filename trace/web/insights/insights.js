/* Trace Insights: Dawarich 1.23.0's insights page on Trace's data.
   Ported from Dawarich (AGPL-3.0): app/views/insights/index, _header (period nav), _stats_row (top cards), _months +
   stats/_stat (month tiles with share bars), _year_calendar + year_calendar_controller.js + insights_calendar.css
   (one cell per day, Dawarich's alpha levels from the year's distance quartiles, Both / Distance / Countries modes,
   country focus list, tooltip), _activity_breakdown (mode rows with progress bars), _top_visited_locations.
   Trace additions: a month-by-month distance chart by mode (plain SVG; Dawarich draws its charts as server SVG too),
   countries + cities lists, records. Left out on purpose: streaks, goals, achievements, digests.
   Data: GET /api/insights?year= (APP-SPEC). Every date is a local day; times format in the server's time zone. */
import { mountNav } from '/shell/nav.js';
import { $, h, esc, icon, getJSON, int, km, dur, plural, fmtKey, todayKey, countryName, tip, store,
  MODES, MODE_LABEL, MODE_ICON, normMode, fmtDate, fmtTime, TZ } from './common.js';

try { mountNav('insights', $('#main')); } catch (e) { console.warn('nav', e); }

const S = { year: null, data: null, prev: null, years: [], ground: store.get('trace.ins.ground') !== '0', calMode: null, focus: null, active: null };
const content = $('#content');
const MONTHS = Array.from({ length: 12 }, (_, i) => new Date(Date.UTC(2026, i, 15)).toLocaleDateString('en-GB', { month: 'long', timeZone: 'UTC' }));
const MON3 = MONTHS.map(m => m.slice(0, 3));
/* Dawarich month_icon: seasons; colours from the theme's categorical set (Dawarich's literal month hues are not
   readable on both themes) */
const SEASON = m => m === 12 || m <= 2 ? ['snowflake', 'var(--c1)'] : m <= 5 ? ['flower', 'var(--c6)'] : m <= 8 ? ['tree-palm', 'var(--c2)'] : ['leaf', 'var(--c4)'];
const COUNTRY_COLORS = ['var(--c1)', 'var(--c2)', 'var(--c3)', 'var(--c7)', 'var(--c5)', 'var(--c4)', 'var(--c6)', 'var(--c8)'];
const mapRange = (a, b) => `/?start=${a}&end=${b}&view=custom`;

/* ---------------------------------------------------------------- load */
function yearFromUrl() { const y = +new URLSearchParams(location.search).get('year'); return y >= 1990 && y <= 2100 ? y : null; }
async function load(year, push) {
  content.setAttribute('aria-busy', 'true');
  if (push) history.pushState({ year }, '', '?year=' + year);
  let d;
  try { d = await getJSON('insights' + (year ? '?year=' + year : '')); }
  catch (e) { return failed(e, year); }
  S.data = d; S.year = d.year; S.years = (d.years || []).slice().sort((a, b) => a - b); S.prev = null;
  if (!year) history.replaceState({ year: d.year }, '', '?year=' + d.year);
  render();
  content.setAttribute('aria-busy', 'false');
  // the previous year, for Dawarich's "vs ... in 2025" lines
  if (S.years.includes(d.year - 1)) {
    getJSON('insights?year=' + (d.year - 1)).then(p => { if (S.year === d.year) { S.prev = p; renderStats(); } }).catch(() => {});
  }
}
function failed(e, year) {
  content.setAttribute('aria-busy', 'false');
  content.innerHTML = '';
  const c = h('section', 'dw-alert', icon('info', 'ic20') + '<div><p><b>Insights could not load.</b></p><p class="muted">' +
    esc(e.status === 404 ? 'The insights service is not available yet.' : 'The server did not answer (' + esc(e.message) + ').') + '</p></div>');
  const b = h('button', 'btn sm', 'Try again'); b.type = 'button'; b.onclick = () => load(year); c.append(b);
  content.append(c);
}
addEventListener('popstate', () => load(yearFromUrl()));

/* ---------------------------------------------------------------- page */
const raw = html => ({ raw: html });
/* build an element: el(tag, class|attrs, ...children). A string child is text; raw(html) is markup. */
function el(tag, attrs, ...kids) {
  const e = document.createElement(tag);
  if (typeof attrs === 'string') e.className = attrs;
  else if (attrs) for (const [k, v] of Object.entries(attrs)) {
    if (v == null || v === false) continue;
    if (k === 'class') e.className = v;
    else if (v === true) e.setAttribute(k, '');
    else e.setAttribute(k, v);
  }
  for (const k of kids.flat()) {
    if (k == null || k === false) continue;
    if (k instanceof Node) e.append(k);
    else if (k && k.raw != null) e.insertAdjacentHTML('beforeend', k.raw);
    else if (typeof k === 'object') for (const [a, v] of Object.entries(k)) {
      if (v == null || v === false) continue;
      if (a === 'class') e.className = (e.className ? e.className + ' ' : '') + v;
      else if (v === true) e.setAttribute(a, '');
      else e.setAttribute(a, v);
    }
    else e.append(String(k));
  }
  return e;
}
function render() {
  const d = S.data;
  // header actions: open the year on the map, or the trips list
  const ha = $('#head-actions'); ha.innerHTML = '';
  if (S.years.length) {
    const a = el('a', 'btn sm', raw(icon('map') + ' Map')); a.href = mapRange(d.year + '-01-01', d.year === +todayKey().slice(0, 4) ? todayKey() : d.year + '-12-31');
    a.title = 'Open ' + d.year + ' on the map'; ha.append(a);
    const t = el('a', 'btn sm', raw(icon('route') + ' Trips')); t.href = '/trips/'; ha.append(t);
  }
  // the year switch, as links: ?year= stays the page's state
  const yn = $('#years'); yn.innerHTML = '';
  for (const y of S.years.slice().reverse()) {
    const a = el('a', 'ins-year', String(y)); a.href = '?year=' + y;
    if (y === d.year) a.setAttribute('aria-current', 'true');
    a.addEventListener('click', ev => { if (ev.metaKey || ev.ctrlKey || ev.shiftKey) return; ev.preventDefault(); if (y !== S.year) load(y, true); });
    yn.append(a);
  }
  yn.hidden = S.years.length < 1;
  content.innerHTML = '';
  if (!S.years.length) return content.append(emptyState());
  const has = (d.days || []).some(x => x.km > 0) || d.km > 0;
  if (!has) {
    content.append(el('div', 'dw-alert', raw(icon('info', 'ic20') + '<p>No stats for ' + d.year + ' yet. They are counted from the points Trace has, so they appear as soon as there is a day of fixes.</p>')));
    return;
  }
  content.append(kpis(), months(), calendar(), timeKinds(), moveSection(), placesSection(), topSection(), recordsSection());
  renderStats();
  drawChart();
  centreCalendar();
}

function emptyState() {
  const sec = el('section', 'sec');
  const act = el('a', 'btn primary', 'Import data'); act.href = '/data/';
  const map = el('a', 'btn', 'Open the map'); map.href = '/';
  sec.append(el('h2', null, 'No insights yet'),
    el('p', 'empty', 'Insights appear once Trace has recorded some days. Import a history file or start tracking, and the year fills in by itself.'),
    el('div', 'dw-row', act, map));
  return sec;
}

/* ---------------------------------------------------------------- the year at a glance (one hairline strip) */
function pct(a, b) { return b > 0 ? Math.round((a - b) / b * 100) : null; }
function kpis() { return el('div', 'kpis ins-kpis'); }
function renderStats() {
  const row = $('.ins-kpis', content); if (!row) return;
  const d = S.data, p = S.prev, py = d.year - 1;
  const signed = (n, suf = '%') => n == null || n === 0 ? '' : (n > 0 ? '+' : '') + n + suf;
  const tracked = (d.days || []).filter(x => x.km > 0 || x.heat > 0).length;
  const flying = (d.by_mode || {}).flight || 0;
  const cell = (label, value, unit, sub) => el('div', 'kpi', el('span', 'lab', label),
    el('b', null, value, unit ? el('small', null, unit) : null), el('span', 'sub', sub));
  row.innerHTML = '';
  row.append(
    cell('Distance', int(d.km), 'km', joinSub(p && p.km > 0 ? 'vs ' + int(p.km) + ' km in ' + py : (flying > 0 ? int(d.km - flying) + ' km on the ground' : 'this year'), p ? signed(pct(d.km, p.km)) : '')),
    cell('Moving time', int((d.moving_min || 0) / 60), 'h', joinSub(p && p.moving_min > 0 ? 'vs ' + int(p.moving_min / 60) + ' h in ' + py : (d.days_out ? dur((d.moving_min || 0) / d.days_out) + ' a day out' : 'this year'), p ? signed(pct(d.moving_min, p.moving_min)) : '')),
    cell('Journeys', int(d.trips), '', joinSub(p && p.trips > 0 ? 'vs ' + int(p.trips) + ' in ' + py : 'this year', p ? signed(pct(d.trips, p.trips)) : '')),
    cell('Days out', int(d.days_out), '', joinSub(p && p.days_out > 0 ? 'vs ' + int(p.days_out) + ' in ' + py : 'of ' + plural(tracked, 'day') + ' tracked', p ? signed(pct(d.days_out, p.days_out)) : '')),
    cell('Countries', int((d.countries || []).length), '', countriesSub(d, p)),
    cell('Cities', int((d.cities || []).length), '', p && (p.cities || []).length ? 'vs ' + (p.cities || []).length + ' in ' + py : ((d.cities || []).slice(0, 3).map(c => c.name).join(', ') || 'this year')));
}
const joinSub = (a, b) => [a, b].filter(Boolean).join(' · ');
function countriesSub(d, p) {
  const names = (d.countries || []).map(c => c.name || countryName(c.code));
  if (p) {
    const before = new Set((p.countries || []).map(c => c.code));
    const fresh = (d.countries || []).filter(c => !before.has(c.code)).length;
    if (fresh) return fresh + ' new vs ' + (d.year - 1);
    return 'vs ' + (p.countries || []).length + ' in ' + (d.year - 1);
  }
  return names.slice(0, 3).join(', ') || 'this year';
}

/* ---------------------------------------------------------------- months: chart, one sentence, then the months that have journeys */
const SEASON_ICON = m => m === 12 || m <= 2 ? 'snowflake' : m <= 5 ? 'flower' : m <= 8 ? 'tree-palm' : 'leaf';
function monthsSentence(d) {
  const ms = (d.months || []).filter(m => m.km > 0);
  if (!ms.length) return 'No journeys in ' + d.year + ' yet.';
  const best = ms.slice().sort((a, b) => b.km - a.km)[0];
  const n = +best.month.slice(5, 7);
  const missing = MONTHS.filter((_, i) => !ms.some(m => +m.month.slice(5, 7) === i + 1));
  return MONTHS[n - 1] + ' was the biggest month at ' + km(best.km) + ' km.' +
    (ms.length < 12 ? ' Nothing was recorded in ' + missing.join(', ') + '.' : ' Every month has journeys.');
}
function months() {
  const d = S.data, ms = (d.months || []).filter(m => m.km > 0);
  const sec = el('section', 'sec ins-months'); sec.setAttribute('aria-labelledby', 'm-t');
  const h2 = el('h2', { id: 'm-t' }, 'Months ', el('span', 'num', km(d.km) + ' km in ' + d.year));
  const ctl = el('div', 'seg-ctl', { role: 'group', 'aria-label': 'Distance shown' },
    el('button', { type: 'button', 'data-g': '1', 'aria-pressed': String(S.ground) }, 'On the ground'),
    el('button', { type: 'button', 'data-g': '0', 'aria-pressed': String(!S.ground) }, 'Everything'));
  h2.append(ctl);
  const say = el('p', 'ins-say'); say.textContent = monthsSentence(d);
  sec.append(h2, say, el('div', 'ins-chart', { id: 'chart' }), el('div', 'ins-legend', { id: 'legend' }));
  const list = el('ol', 'ins-mlist');
  for (const m of ms) {
    const n = +m.month.slice(5, 7);
    const last = new Date(Date.UTC(d.year, n, 0)).getUTCDate();
    const a = el('a', 'ins-mrow', { href: mapRange(m.month + '-01', m.month + '-' + String(last).padStart(2, '0')).replace('custom', 'month'), title: 'Open ' + MONTHS[n - 1] + ' on the map' },
      el('span', 'ins-mrow__n', MONTHS[n - 1]),
      el('span', 'ins-mrow__k num', km(m.km) + ' km'),
      el('span', 'ins-mrow__d num', m.days_out ? plural(m.days_out, 'day') + ' out' : ''),
      el('span', 'ins-mrow__go', raw(icon('chevron-right'))));
    list.append(a);
  }
  sec.append(list);
  for (const b of sec.querySelectorAll('[data-g]')) b.addEventListener('click', () => {
    S.ground = b.dataset.g === '1'; store.set('trace.ins.ground', S.ground ? '1' : '0');
    for (const x of sec.querySelectorAll('[data-g]')) x.setAttribute('aria-pressed', String(x === b)); drawChart();
  });
  return sec;
}
/* Dawarich nice_ceiling (insights_charts_helper.rb) */
function niceStep(v) { if (!(v > 0)) return 1; const mag = 10 ** Math.floor(Math.log10(v)); return [1, 2, 2.5, 5, 10].find(s => v <= s * mag) * mag; }
function niceCeil(v) { if (!(v > 0)) return 1; const mag = 10 ** Math.floor(Math.log10(v)); return [1, 2, 2.5, 5, 10].find(s => v <= s * mag) * mag; }
const compact = v => v >= 1000 ? (Math.round(v / 100) / 10).toString().replace(/\.0$/, '') + 'k' : String(Math.round(v));
function drawChart() {
  const box = $('#chart'); if (!box) return;
  const ms = S.data.months || [];
  const modes = MODES.filter(m => !(S.ground && m === 'flight'));
  const val = m => modes.reduce((s, k) => s + (modeKm(m.by_mode)[k] || 0), 0);
  const W = Math.max(280, box.clientWidth), H = W < 500 ? 170 : 210, L = 40, R = 6, T = 10, B = 24;
  const max = Math.max(...ms.map(val), 0), step = niceStep(max / 4), top = Math.max(step, Math.ceil(max / step) * step);
  const ticks = []; for (let v = 0; v <= top + 1e-9; v += step) ticks.push(v);
  const x = i => L + i * (W - L - R) / 12, bw = (W - L - R) / 12, gap = Math.max(3, bw * .22);
  const y = v => T + (1 - v / top) * (H - T - B);
  let s = '<svg width="' + W + '" height="' + H + '" viewBox="0 0 ' + W + ' ' + H + '" role="img" aria-label="Distance per month' + (S.ground ? ', on the ground' : '') + '">';
  for (const v of ticks) s += '<line x1="' + L + '" x2="' + (W - R) + '" y1="' + y(v).toFixed(1) + '" y2="' + y(v).toFixed(1) + '" class="g"/><text x="' + (L - 6) + '" y="' + (y(v) + 4).toFixed(1) + '" text-anchor="end" class="t">' + compact(v) + '</text>';
  ms.forEach((m, i) => {
    const bm = modeKm(m.by_mode); let acc = 0;
    const segs = modes.filter(k => bm[k] > 0);
    segs.forEach((k, j) => {
      const y0 = y(acc), y1 = y(acc + bm[k]); acc += bm[k];
      const hgt = Math.max(0, y0 - y1 - (j < segs.length - 1 ? 1 : 0));
      if (hgt > 0) s += '<rect x="' + (x(i) + gap / 2).toFixed(1) + '" y="' + y1.toFixed(1) + '" width="' + (bw - gap).toFixed(1) + '" height="' + hgt.toFixed(1) + '" rx="' + (j === segs.length - 1 ? 3 : 0) + '" fill="var(--m-' + k + ')"/>';
    });
    s += '<text x="' + (x(i) + bw / 2).toFixed(1) + '" y="' + (H - 7) + '" text-anchor="middle" class="t">' + (W < 500 ? MONTHS[i].slice(0, 1) : MON3[i]) + '</text>';
    s += '<rect class="hit" data-i="' + i + '" x="' + x(i).toFixed(1) + '" y="' + T + '" width="' + bw.toFixed(1) + '" height="' + (H - T - B) + '" tabindex="0" role="img" aria-label="' + esc(monthLabel(m, modes)) + '"/>';
  });
  box.innerHTML = s + '</svg>';
  const show = (r, i) => { const m = ms[i]; const bm = modeKm(m.by_mode);
    tip('<b>' + MONTHS[i] + ' ' + S.data.year + ': ' + km(val(m)) + ' km</b>' + modes.filter(k => bm[k] > 0).map(k => '<span>' + MODE_LABEL[k] + ' ' + km(bm[k]) + ' km</span>').join('<br>') +
      (m.moving_min ? '<br><span>' + dur(m.moving_min) + ' moving · ' + plural(m.trips || 0, 'journey') + '</span>' : ''), r.left + r.width / 2, r.top + 8); };
  for (const r of box.querySelectorAll('.hit')) {
    r.addEventListener('mouseenter', () => show(r.getBoundingClientRect(), +r.dataset.i));
    r.addEventListener('focus', () => show(r.getBoundingClientRect(), +r.dataset.i));
    r.addEventListener('mouseleave', () => tip(null)); r.addEventListener('blur', () => tip(null));
  }
  const present = new Set(); for (const m of ms) for (const [k, v] of Object.entries(modeKm(m.by_mode))) if (v > 0) present.add(k);
  $('#legend').innerHTML = modes.filter(k => present.has(k)).map(k => '<span><i style="background:var(--m-' + k + ')"></i>' + MODE_LABEL[k] + '</span>').join('') +
    (S.ground && present.has('flight') ? '<span class="faint">Flights hidden (' + km((S.data.by_mode || {}).flight) + ' km)</span>' : '');
}
function monthLabel(m, modes) { const bm = modeKm(m.by_mode); const n = +m.month.slice(5, 7); return MONTHS[n - 1] + ': ' + km(modes.reduce((s, k) => s + (bm[k] || 0), 0)) + ' km'; }
function modeKm(bm) { const o = {}; for (const [k, v] of Object.entries(bm || {})) { const m = normMode(k); o[m] = (o[m] || 0) + (+v || 0); } return o; }
let rz; addEventListener('resize', () => { clearTimeout(rz); rz = setTimeout(drawChart, 120); });

/* ---------------------------------------------------------------- every day of the year: a distance heatmap, ink only */
function levelsOf(days) {
  const v = days.map(d => d.km).filter(x => x > 0).sort((a, b) => a - b);
  const q = p => v.length ? v[Math.min(v.length - 1, Math.floor(p * (v.length - 1)))] : 0;
  return { p25: q(.25), p50: q(.5), p75: q(.75), p90: q(.9) };
}
const ALPHA = { 1: .22, 2: .4, 3: .62, 4: .9 };
function level(kmv, L) { if (kmv >= L.p90) return 4; if (kmv >= L.p75) return 3; if (kmv >= L.p50) return 2; return 1; }
function daysSentence(d) {
  const out = (d.days || []).filter(x => x.km > 0).length;
  const cs = (d.countries || []).slice().sort((a, b) => b.days - a.days);
  return 'You moved on ' + plural(out, 'day') + ' of ' + d.year + '. The darker the square, the further you went.';
}
function calendar() {
  const d = S.data, year = d.year, days = d.days || [];
  const byDate = Object.fromEntries(days.map(x => [x.date, x]));
  const L = levelsOf(days), today = todayKey();
  const cs = (d.countries || []).slice().sort((a, b) => b.days - a.days);
  const withCountries = cs.length > 1 && days.some(x => x.country);   // one country: the list would be a single dead row
  // weeks (Monday first), Dawarich heatmap_week_columns
  const jan1 = new Date(Date.UTC(year, 0, 1)), start = new Date(jan1); start.setUTCDate(1 - ((jan1.getUTCDay() + 6) % 7));
  const dec31 = new Date(Date.UTC(year, 11, 31)), end = new Date(dec31); end.setUTCDate(31 + (6 - (dec31.getUTCDay() + 6) % 7));
  const weeks = Math.round((end - start) / 864e5 + 1) / 7;
  let monthsRow = '', cells = '', lastMonth = -1;
  for (let w = 0; w < weeks; w++) {
    for (let k = 0; k < 7; k++) {
      const dt = new Date(start); dt.setUTCDate(start.getUTCDate() + w * 7 + k);
      const key = dt.toISOString().slice(0, 10);
      if (dt.getUTCFullYear() !== year) { cells += '<i class="year-calendar__cell year-calendar__cell--pad"></i>'; continue; }
      if (dt.getUTCMonth() !== lastMonth && dt.getUTCDate() <= 7) { lastMonth = dt.getUTCMonth(); monthsRow += '<span style="grid-column:' + (w + 2) + ' / span 4">' + MON3[lastMonth] + '</span>'; }
      if (key > today) { cells += '<i class="year-calendar__cell year-calendar__cell--future"></i>'; continue; }
      const x = byDate[key] || { km: 0 };
      const a = x.km > 0 ? ALPHA[level(x.km, L)] : .1;
      const label = fmtKey(key, { weekday: 'short', day: 'numeric', month: 'short' });
      const detail = [x.country ? countryName(x.country) : '', x.km > 0 ? (x.km < 1 ? Math.round(x.km * 1000) + ' m' : km(x.km) + ' km') : ''].filter(Boolean).join(' · ');
      cells += '<i class="year-calendar__cell" id="c' + key + '" role="option" aria-selected="false" data-date="' + key + '" data-label="' + esc(label) + '"' +
        (x.km > 0 ? ' data-distance="1"' : '') + (x.country ? ' data-country="' + esc(x.country) + '"' : '') +
        ' data-detail="' + esc(detail) + '" aria-label="' + esc(label + ': ' + (detail || 'no data')) + '" style="--a:' + a + '"></i>';
    }
  }
  const sec = el('section', 'sec ins-cal-sec'); sec.setAttribute('aria-labelledby', 'cal-t');
  sec.append(el('h2', { id: 'cal-t' }, 'Every day of the year ',
    el('span', 'num', plural(days.filter(x => x.km > 0).length, 'day') + ' moving')));
  const say = el('p', 'ins-say'); say.textContent = daysSentence(d); sec.append(say);
  const wrap = el('div', 'ins-cal' + (withCountries ? ' ins-cal--countries' : ''));
  const main = el('div', 'ins-cal__main');
  const scroll = el('div', 'ins-cal__scroll', { id: 'cal-scroll' });
  scroll.innerHTML = '<div class="year-calendar" id="cal-grid" style="--weeks:' + weeks + '" data-mode="distance">' +
      '<div class="year-calendar__months" aria-hidden="true">' + monthsRow + '</div>' +
      '<div class="year-calendar__body" id="cal-body" role="listbox" tabindex="0" aria-label="Days of ' + year + '. Arrow keys move, Enter opens the day on the map.">' +
        ['Mon', '', 'Wed', '', 'Fri', '', ''].map(l => '<span class="year-calendar__day" aria-hidden="true">' + l + '</span>').join('') + cells +
      '</div></div>';
  main.append(scroll, el('div', 'ins-cal__legend', { 'aria-hidden': 'true' }, el('span', null, 'Less'), ...[.22, .4, .62, .9].map(a => el('i', { class: 'year-calendar__swatch', style: '--a:' + a })), el('span', null, 'More')));
  wrap.append(main);
  if (withCountries) {
    const side = el('div', 'ins-cal__side');
    const list = el('div', 'ins-cal__clist', { role: 'group', 'aria-label': 'Focus a country' });
    for (const c of cs) {
      const b = el('button', 'ins-cal__c', { type: 'button', 'aria-pressed': 'false', 'data-country': c.code },
        el('span', 'ins-cal__cname', c.name || countryName(c.code)), el('span', 'ins-cal__cv num', plural(c.days, 'day')));
      list.append(b);
    }
    side.append(list); wrap.append(side);
  }
  sec.append(wrap, el('p', 'aside', 'Each day takes the country where most of it was spent. Days are local days.' +
    (withCountries ? ' Pick a country to dim the others.' : '')));
  wireCalendar(sec);
  return sec;
}
function wireCalendar(sec) {
  const grid = $('#cal-grid', sec), body = $('#cal-body', sec), tipEl = $('#cal-tip', sec);
  const cells = [...body.querySelectorAll('[data-date]')];
  const tipBox = el('div', 'ins-cal__tip', { id: 'cal-tip', hidden: true }, el('div', 'd'), el('div', 'x'));
  $('#cal-scroll', sec) ? null : sec.querySelector('.ins-cal__main').append(tipBox);
  const showTip = cell => {
    const t = sec.querySelector('.ins-cal__tip');
    if (!cell || !t) { if (t) t.hidden = true; return; }
    t.querySelector('.d').textContent = cell.dataset.label;
    t.querySelector('.x').textContent = cell.dataset.detail || 'No data';
    t.hidden = false;
    const box = t.parentElement.getBoundingClientRect(), r = cell.getBoundingClientRect();
    let left = r.left - box.left + r.width / 2 - t.offsetWidth / 2;
    left = Math.max(0, Math.min(left, box.width - t.offsetWidth));
    t.style.left = left + 'px'; t.style.top = (r.top - box.top - t.offsetHeight - 6) + 'px';
  };
  grid.addEventListener('mouseover', e => showTip(e.target.closest('[data-date]')));
  grid.addEventListener('mouseleave', () => showTip(S.active && document.activeElement === body ? $('#c' + S.active) : null));
  body.addEventListener('click', e => { const c = e.target.closest('[data-date]'); if (c) location.href = '/?date=' + c.dataset.date; });
  const setActive = key => {
    const prev = S.active && $('#c' + S.active); if (prev) { prev.classList.remove('is-active'); prev.setAttribute('aria-selected', 'false'); }
    const c = $('#c' + key); if (!c) return;
    S.active = key; c.classList.add('is-active'); c.setAttribute('aria-selected', 'true'); body.setAttribute('aria-activedescendant', c.id);
    const sc = $('#cal-scroll'), r = c.getBoundingClientRect(), b = sc.getBoundingClientRect();
    if (r.left < b.left + 30 || r.right > b.right - 30) sc.scrollLeft += r.left - b.left - b.width / 2;
    showTip(c);
  };
  const start = () => { const last = cells.filter(c => c.dataset.distance).pop() || cells[cells.length - 1]; setActive(S.active && $('#c' + S.active) ? S.active : last && last.dataset.date); };
  body.addEventListener('focus', start);
  body.addEventListener('blur', () => showTip(null));
  body.addEventListener('keydown', e => {
    const step = { ArrowUp: -1, ArrowDown: 1, ArrowLeft: -7, ArrowRight: 7, Home: -400, End: 400 }[e.key];
    if (e.key === 'Enter' && S.active) { location.href = '/?date=' + S.active; return; }
    if (step == null) return;
    if (!S.active || !$('#c' + S.active)) start();
    e.preventDefault();
    const i = cells.findIndex(c => c.dataset.date === S.active);
    const [y, m, dd] = S.active.split('-').map(Number);
    const target = new Date(Date.UTC(y, m - 1, dd + step)).toISOString().slice(0, 10);
    const next = $('#c' + target) ? target : (step < 0 ? cells[0] : cells[cells.length - 1]).dataset.date;
    if (i >= 0) setActive(next);
  });
  for (const b of sec.querySelectorAll('button[data-country]')) b.addEventListener('click', () => {
    const c = b.dataset.country, f = grid.dataset.focus === c ? null : c;
    if (f) grid.dataset.focus = f; else delete grid.dataset.focus;
    for (const x of cells) x.classList.toggle('is-focused', !!f && x.dataset.country === f);
    for (const x of sec.querySelectorAll('button[data-country]')) x.setAttribute('aria-pressed', String(x.dataset.country === f));
  });
}
function centreCalendar() {
  const sc = $('#cal-scroll'); if (!sc || sc.scrollWidth <= sc.clientWidth) return;
  const days = (S.data.days || []).filter(x => x.km > 0); const last = days.length && days[days.length - 1].date;
  const c = last && $('#c' + last); if (!c) return;
  sc.scrollLeft += c.getBoundingClientRect().left - sc.getBoundingClientRect().left - sc.clientWidth / 2;
}

/* ---------------------------------------------------------------- where your time goes (kinds.py) */
function hrs(min) { min = Math.round(min || 0); if (min < 60) return min + ' min'; const x = min / 60; return (x < 10 ? (Math.round(x * 10) / 10).toLocaleString('en-GB') : int(x)) + ' h'; }
const share = (a, t) => { const p = t ? a / t * 100 : 0; return p > 0 && p < 1 ? '<1%' : Math.round(p) + '%'; };
const prettyPlace = n => n === 'home' ? 'Home' : n;
const placeLink = (id, name) => '<a href="/places/?place=' + encodeURIComponent(id || '') + '">' + esc(prettyPlace(name)) + '</a>';
/* kinds get one hue: their order is the message, so the bar goes from ink to lighter ink, never chart hues */
const KIND_TONES = ['var(--seq4)', 'var(--seq3)', 'var(--seq2)', 'var(--line-strong)', 'var(--text-3)'];
function changeRows(pk) {
  return pk.changes.filter(c => c.type === 'kind').map((c, i) => {
    const chip = !c.before_min ? ['new', 'New'] : !c.now_min ? ['down', 'None'] :
      [c.now_min > c.before_min ? 'up' : 'down', (c.now_min > c.before_min ? '+' : '−') + int(Math.abs(c.now_min - c.before_min) / c.before_min * 100) + '%'];
    return '<li class="ins-tk__chr"><span class="ins-tk__dot" style="background:' + KIND_TONES[i % KIND_TONES.length] + '"></span>' +
      '<span class="ins-tk__chl">' + esc(c.label) + '</span><span class="ins-tk__chv num">' + hrs(c.now_min) + '</span>' +
      '<span class="ins-tk__chip ' + chip[0] + '" title="' + (c.before_min ? 'from ' + hrs(c.before_min) : 'none before') + '">' + chip[1] + '</span></li>';
  }).join('');
}
function placeRows(pk, type, label) {
  const xs = pk.changes.filter(c => c.type === type);
  if (!xs.length) return '';
  return '<div class="ins-tk__pl"><h3>' + label + '</h3><ul>' + xs.map(c => '<li>' + placeLink(c.place_id, c.name) +
    '<span class="num">' + plural(c.visits, 'visit') + (type === 'stopped' ? ' before' : '') + '</span></li>').join('') + '</ul></div>';
}
function timeKinds() {
  const d = S.data, pk = d.place_kinds || { kinds: [], changes: [] }, rows = pk.kinds || [];
  const home = rows.find(r => r.kind === 'home'), un = rows.find(r => r.kind === 'unsorted');
  const kinds = rows.filter(r => r.kind !== 'home' && r.kind !== 'unsorted');
  const hm = home ? home.minutes : 0, um = un ? un.minutes : 0, om = kinds.reduce((s, r) => s + r.minutes, 0), total = hm + om + um;
  const sec = el('section', 'sec ins-tk'); sec.setAttribute('aria-labelledby', 'tk-t');
  sec.append(el('h2', { id: 'tk-t' }, 'Where your time goes ', el('span', 'num', 'at places in ' + d.year)));
  if (!total) {
    sec.append(el('p', 'empty', 'No visits recorded for this year.'));
    return sec;
  }
  const segs = [[hm, 'var(--seq5)', 'Home'], ...kinds.map((r, i) => [r.minutes, KIND_TONES[i % KIND_TONES.length], r.label]), [um, 'var(--line)', 'Not sorted']].filter(p => p[0] > 0);
  const swatch = kinds.length ? '<span class="ins-tk__sw">' + kinds.slice(0, 3).map((r, i) => '<i style="background:' + KIND_TONES[i % KIND_TONES.length] + '"></i>').join('') + '</span>' : '';
  const legend = [[hm, '<span class="ins-tk__dot" style="background:var(--seq5)"></span>', 'Home'], [om, swatch, 'Kinds of place'],
    [um, '<span class="ins-tk__dot" style="background:var(--line)"></span>', 'Not sorted']].filter(p => p[0] > 0);
  const biggest = kinds.slice().sort((a, b) => b.minutes - a.minutes)[0];
  const say = el('p', 'ins-say');
  say.textContent = hrs(total) + ' at places in ' + d.year + (hm ? ', ' + share(hm, total) + ' of it at Home' : '') +
    (biggest ? '; ' + biggest.label.toLowerCase() + ' is the biggest other kind at ' + hrs(biggest.minutes) : '') +
    (um ? '. ' + hrs(um) + ' is still at places without a kind.' : '.');
  const bar = el('div', 'ins-tk__share', { role: 'img', 'aria-label': legend.map(p => typeof p[2] === 'string' ? p[2] + ' ' + share(p[0], total) : '').join(', ') });
  for (const p of segs) { const i = el('i', { style: 'flex:' + p[0] + ' 1 0;background:' + p[1] }); i.title = String(p[2]) + ' ' + hrs(p[0]); bar.append(i); }
  const leg = el('ul', 'ins-tk__legend');
  for (const p of legend) { const li = el('li'); li.insertAdjacentHTML('beforeend', p[1] + p[2] + ' <b class="num">' + hrs(p[0]) + '</b><span class="num">' + share(p[0], total) + '</span>'); leg.append(li); }
  const max = Math.max(1, ...kinds.map(r => r.minutes));
  const list = kinds.length ? el('ul', 'ins-tk__list') : null;
  if (list) for (const [i, r] of kinds.entries()) {
    const li = el('li', 'ins-tk__row', { style: '--mc:' + KIND_TONES[i % KIND_TONES.length] });
    li.innerHTML = '<span class="ins-tk__dot"></span><span class="ins-tk__name"><b>' + esc(r.label) + '</b><span>' + (r.places || []).map(x => esc(prettyPlace(x.name))).join(', ') + '</span></span>' +
      '<span class="ins-tk__bar"><i style="width:' + Math.max(2, r.minutes / max * 100).toFixed(1) + '%"></i></span><span class="ins-tk__h num">' + hrs(r.minutes) + '</span>';
    list.append(li);
  }
  const per = pk.period === 'year' ? [String(d.year), 'against ' + (d.year - 1)] : ['Last 4 weeks', 'against the 4 before'];
  const ch = changeRows(pk), pl = placeRows(pk, 'new_place', 'New places') + placeRows(pk, 'stopped', 'Not visited since');
  const side = el('aside', 'ins-tk__side', el('h3', null, per[0] + ' ', el('span', null, per[1])));
  if (ch || pl) { side.insertAdjacentHTML('beforeend', (ch ? '<ul class="ins-tk__chl-list">' + ch + '</ul>' : '') + pl); }
  else side.append(el('p', 'aside', 'No big changes.'));
  const grid = el('div', 'ins-tk__grid');
  const byKind = el('div');
  byKind.append(el('h3', null, 'By kind of place'), list || el('p', 'aside', 'No places with a kind yet. Pick one for a place on the Places page.'));
  grid.append(byKind, side);
  sec.append(say, bar, leg, grid);
  if (un) {
    const foot = el('p', 'ins-tk__foot');
    foot.innerHTML = '<b class="num">' + hrs(um) + '</b> is at places without a kind yet.' + ((un.places || []).length ? ' Biggest: ' + un.places.map(x => placeLink(x.place_id, x.name)).join(', ') + '.' : '');
    sec.append(foot, (() => { const a = el('a', 'ins-tk__go', 'Sort places →'); a.href = '/places/'; return a; })());
  }
  return sec;
}

/* ---------------------------------------------------------------- how you moved (by distance) */
function moveSection() {
  const d = S.data, bm = modeKm(d.by_mode);
  const ground = MODES.filter(m => m !== 'flight' && bm[m] > 0).sort((a, b) => bm[b] - bm[a]);
  const gsum = ground.reduce((s, m) => s + bm[m], 0);
  const sec = el('section', 'sec ins-move'); sec.setAttribute('aria-labelledby', 'ab-t');
  sec.append(el('h2', { id: 'ab-t' }, 'How you moved ', el('span', 'num', 'by distance')));
  if (!ground.length) { sec.append(el('p', 'empty', 'No activity data for this year.')); return sec; }
  const say = el('p', 'ins-say');
  const top = ground[0];
  say.textContent = MODE_LABEL[top] + ' is ' + Math.round(bm[top] / gsum * 100) + '% of the ' + km(gsum) + ' km you covered on the ground' +
    (ground[1] ? '; ' + MODE_LABEL[ground[1]].toLowerCase() + ' adds ' + km(bm[ground[1]]) + ' km.' : '.');
  sec.append(say);
  const list = el('ul', 'ins-ablist');
  for (const m of ground) {
    const p = gsum ? bm[m] / gsum * 100 : 0;
    const li = el('li', 'ins-ab', { style: '--mc:var(--m-' + m + ')' });
    li.innerHTML = '<span class="ins-ab__i">' + icon(MODE_ICON[m]) + '</span><span class="ins-ab__l">' + MODE_LABEL[m] + '</span>' +
      '<span class="meter"><i style="width:' + p.toFixed(1) + '%"></i></span>' +
      '<span class="ins-ab__k num">' + km(bm[m]) + ' km</span><span class="ins-ab__p num">' + (p < 1 ? '<1' : Math.round(p)) + '%</span>';
    list.append(li);
  }
  sec.append(list);
  if (bm.flight > 0) sec.append(el('p', 'ins-ab__fly', { style: '--mc:var(--m-flight)' }, raw(icon('plane') + '<span>Plus <b>' + km(bm.flight) + ' km</b> flying, ' + Math.round(bm.flight / (gsum + bm.flight) * 100) + '% of all distance. The shares above are of distance on the ground.</span>')));
  return sec;
}

/* ---------------------------------------------------------------- countries and cities */
function range(a, b) { return a === b ? fmtKey(a, { day: 'numeric', month: 'short' }) : fmtKey(a, { day: 'numeric', month: 'short' }) + ' – ' + fmtKey(b, { day: 'numeric', month: 'short' }); }
function placesSection() {
  const d = S.data, cs = d.countries || [], ci = d.cities || [];
  const sec = el('section', 'sec ins-places'); sec.setAttribute('aria-labelledby', 'cc-t');
  sec.append(el('h2', { id: 'cc-t' }, 'Countries and cities'));
  const say = el('p', 'ins-say');
  say.textContent = cs.length ? 'All ' + km(d.km) + ' km were in ' + cs.map(c => c.name || countryName(c.code)).join(', ') + '.' : 'No countries recorded for this year.';
  sec.append(say);
  const list = (items, fn) => { const ul = el('ul', 'ins-list'); for (const x of items) ul.insertAdjacentHTML('beforeend', fn(x)); return ul; };
  if (cs.length) {
    sec.append(el('h3', 'ins-sub', plural(cs.length, 'country', 'countries')),
      list(cs, c => '<li><span class="dw-cc">' + esc(c.code) + '</span><span class="n">' + esc(c.name || countryName(c.code)) +
        '</span><span class="m num">' + esc(range(c.first, c.last)) + '</span><span class="v num">' + plural(c.days, 'day') + '</span></li>'));
  }
  if (ci.length) {
    sec.append(el('h3', 'ins-sub', plural(ci.length, 'city', 'cities')),
      list(ci.slice(0, 12), c => '<li><span class="dw-cc">' + esc(c.country || '') + '</span><span class="n">' + esc(c.name) +
        '</span><span class="m num">' + esc(range(c.first, c.last)) + '</span><span class="v num">' + plural(c.days, 'day') + '</span></li>'));
    if (ci.length > 12) sec.append(el('p', 'aside', 'And ' + (ci.length - 12) + ' more.'));
  }
  if (!cs.length && !ci.length) sec.append(el('p', 'empty', 'No places named for this year yet.'));
  return sec;
}

/* ---------------------------------------------------------------- top visited places */
function topSection() {
  const tp = (S.data.top_places || []).slice(0, 6);
  const sec = el('section', 'sec ins-top'); sec.setAttribute('aria-labelledby', 'tp-t');
  sec.append(el('h2', { id: 'tp-t' }, 'Most visited places '));
  if (tp.length) {
    const ol = el('ol', 'ins-toplist');
    tp.forEach((p, i) => {
      const li = el('li');
      li.innerHTML = '<a class="ins-top__r" href="/places/' + (p.place_id != null ? '?place=' + encodeURIComponent(p.place_id) : '') + '">' +
        '<span class="ins-top__n num">' + (i + 1) + '</span><span class="ins-top__name">' + esc(prettyPlace(p.name)) + '</span>' +
        '<span class="ins-top__s num"><b>' + int(p.visits) + '</b> ' + (p.visits === 1 ? 'visit' : 'visits') + '</span><span class="ins-top__s num"><b>' + dur(p.minutes) + '</b> total</span></a>';
      ol.append(li);
    });
    sec.append(ol);
  } else sec.append(el('p', 'empty', 'No visits recorded for this year.'));
  return sec;
}

/* ---------------------------------------------------------------- records */
function recordsSection() {
  const r = S.data.records || {};
  const sec = el('section', 'sec ins-recs'); sec.setAttribute('aria-labelledby', 'rc-t');
  sec.append(el('h2', { id: 'rc-t' }, 'Records'));
  const row = (ic, label, value, sub, href) => '<li><a class="ins-rec" href="' + href + '"><span class="ins-rec__i">' + icon(ic, 'ic16') + '</span><span class="ins-rec__t"><span class="l">' + label +
    '</span><span class="s">' + sub + '</span></span><span class="ins-rec__v num">' + value + '</span></a></li>';
  const items = [];
  if (r.longest_day && r.longest_day.km > 0) items.push(row('calendar', 'Longest day', km(r.longest_day.km) + ' <small>km</small>', fmtKey(r.longest_day.date, { weekday: 'short', day: 'numeric', month: 'long' }), '/?date=' + r.longest_day.date));
  if (r.longest_journey && r.longest_journey.km > 0) {
    const t = Date.parse(r.longest_journey.t0), m = normMode(r.longest_journey.mode);
    items.push(row(MODE_ICON[m] || 'route', 'Longest journey', km(r.longest_journey.km) + ' <small>km</small>',
      (MODE_LABEL[m] ? MODE_LABEL[m] + ', ' : '') + fmtDate(t, { weekday: 'short', day: 'numeric', month: 'long' }) + ' at ' + fmtTime(t), '/?date=' + new Date(t).toLocaleDateString('en-CA', { timeZone: TZ })));
  }
  if (r.most_places_day && r.most_places_day.n > 0) items.push(row('map-pin', 'Most places in a day', int(r.most_places_day.n) + ' <small>places</small>', fmtKey(r.most_places_day.date, { weekday: 'short', day: 'numeric', month: 'long' }), '/?date=' + r.most_places_day.date));
  const best = (S.data.months || []).reduce((a, m) => (m.km > (a ? a.km : 0) ? m : a), null);
  if (best) { const n = +best.month.slice(5, 7); items.push(row('chart-column', 'Biggest month', km(best.km) + ' <small>km</small>', MONTHS[n - 1] + ' · ' + plural(best.days_out || 0, 'day') + ' out', mapRange(best.month + '-01', best.month + '-' + String(new Date(Date.UTC(S.data.year, n, 0)).getUTCDate()).padStart(2, '0')).replace('custom', 'month'))); }
  sec.append(items.length ? (() => { const ul = el('ul', 'ins-reclist'); ul.innerHTML = items.join(''); return ul; })() : el('p', 'empty', 'No records yet.'));
  return sec;
}

/* theme flips repaint nothing here (all colours are CSS tokens) */
load(yearFromUrl());
