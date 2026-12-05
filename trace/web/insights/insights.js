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
function render() {
  const d = S.data;
  // header actions (insights/_header: Map + ...)
  const ha = $('#head-actions'); ha.innerHTML = '';
  if (S.years.length) {
    const a = h('a', 'btn sm', icon('map') + ' Map'); a.href = mapRange(d.year + '-01-01', d.year === +todayKey().slice(0, 4) ? todayKey() : d.year + '-12-31');
    a.title = 'Open ' + d.year + ' on the map'; ha.append(a);
    const t = h('a', 'btn sm', icon('route') + ' Trips'); t.href = '/trips/'; ha.append(t);
  }
  // period nav
  const yn = $('#years'); yn.innerHTML = '';
  for (const y of S.years.slice().reverse()) {
    const a = h('a', 'btn sm tabnum', String(y)); a.href = '?year=' + y;
    if (y === d.year) a.setAttribute('aria-current', 'page');
    a.addEventListener('click', ev => { if (ev.metaKey || ev.ctrlKey || ev.shiftKey) return; ev.preventDefault(); if (y !== S.year) load(y, true); });
    yn.append(a);
  }
  yn.hidden = S.years.length < 1;
  content.innerHTML = '';
  if (!S.years.length) return content.append(emptyState());
  const has = (d.days || []).some(x => x.km > 0) || d.km > 0;
  if (!has) {
    content.append(h('div', 'dw-alert mb6', icon('info', 'ic20') + '<p>No stats for ' + d.year + ' yet. Stats are calculated from your tracked points.</p>'));
    return;
  }
  content.append(h('div', 'ins-stats', ''), months(), calendar(), timeKinds(), details());
  renderStats();
  drawChart();
  centreCalendar();
}

function emptyState() {
  return h('section', 'dw-empty', '<h2>No insights yet</h2><p>Insights appear once Trace has recorded some days. Import a history file or start tracking, and the year fills in by itself.</p>' +
    '<div class="acts"><a class="btn primary" href="/data/">Import data</a><a class="btn" href="/">Open the map</a></div>');
}

/* ---------------------------------------------------------------- top stats (insights/_stats_row) */
function pct(a, b) { return b > 0 ? Math.round((a - b) / b * 100) : null; }
function statCard(ic, label, value, unit, sub, change) {
  const c = h('div', 'dw-card ins-stat');
  c.innerHTML = '<div class="ins-stat__b"><div class="ins-stat__top"><span class="ins-stat__l">' + icon(ic) + esc(label) + '</span>' +
    (change ? '<span class="ins-stat__ch ' + (change.startsWith('+') ? 'up' : '') + '">' + esc(change) + '</span>' : '') + '</div>' +
    '<div class="ins-stat__v">' + value + (unit ? ' <small>' + esc(unit) + '</small>' : '') + '</div><div class="ins-stat__s">' + sub + '</div></div>';
  return c;
}
function renderStats() {
  const row = $('.ins-stats', content); if (!row) return;
  const d = S.data, p = S.prev, py = d.year - 1;
  const signed = (n, suf = '%') => n == null || n === 0 ? '' : (n > 0 ? '+' : '') + n + suf;
  const tracked = (d.days || []).filter(x => x.km > 0 || x.heat > 0).length;
  const flying = (d.by_mode || {}).flight || 0;
  row.innerHTML = '';
  row.append(
    statCard('chart-bar', 'Distance', int(d.km), 'km',
      p && p.km > 0 ? 'vs ' + int(p.km) + ' km in ' + py : (flying > 0 ? int(d.km - flying) + ' km on the ground' : 'this year'),
      p ? signed(pct(d.km, p.km)) : ''),
    statCard('clock', 'Moving time', int((d.moving_min || 0) / 60), 'h',
      p && p.moving_min > 0 ? 'vs ' + int(p.moving_min / 60) + ' h in ' + py : (d.days_out ? dur((d.moving_min || 0) / d.days_out) + ' a day out' : 'this year'),
      p ? signed(pct(d.moving_min, p.moving_min)) : ''),
    statCard('route', 'Journeys', int(d.trips), '',
      p && p.trips > 0 ? 'vs ' + int(p.trips) + ' in ' + py : 'this year', p ? signed(pct(d.trips, p.trips)) : ''),
    statCard('calendar', 'Days out', int(d.days_out), '',
      p && p.days_out > 0 ? 'vs ' + int(p.days_out) + ' in ' + py : 'of ' + plural(tracked, 'day') + ' tracked', p ? signed(pct(d.days_out, p.days_out)) : ''),
    statCard('globe', 'Countries', int((d.countries || []).length), '',
      countriesSub(d, p), p ? signed((d.countries || []).length - (p.countries || []).length, '') : ''),
    statCard('building', 'Cities', int((d.cities || []).length), '',
      p && (p.cities || []).length ? 'vs ' + (p.cities || []).length + ' in ' + py : esc((d.cities || []).slice(0, 3).map(c => c.name).join(', ') || 'this year'),
      p ? signed((d.cities || []).length - (p.cities || []).length, '') : ''));
}
function countriesSub(d, p) {
  const names = (d.countries || []).map(c => c.name || countryName(c.code));
  if (p) {
    const before = new Set((p.countries || []).map(c => c.code));
    const fresh = (d.countries || []).filter(c => !before.has(c.code)).length;
    if (fresh) return fresh + ' new vs ' + (d.year - 1);
    return 'vs ' + (p.countries || []).length + ' in ' + (d.year - 1);
  }
  return esc(names.slice(0, 3).join(', ') || 'this year');
}

/* ---------------------------------------------------------------- months (insights/_months + stats/_stat + chart) */
function months() {
  const d = S.data, ms = d.months || [];
  const sec = h('section', 'dw-card mb6'); sec.setAttribute('aria-labelledby', 'm-t');
  // the tiles follow the "On the ground / Everything" switch like the chart (August said 18,124 km beside a 2.4k bar)
  const shown = m => Math.max(0, (m.km || 0) - (S.ground ? modeKm(m.by_mode).flight || 0 : 0));
  const longest = Math.max(0, ...ms.map(shown));
  const byMonthCountry = {}, mainCountry = ((d.countries || []).slice().sort((a, b) => b.days - a.days)[0] || {}).code;
  for (const x of d.days || []) if (x.country) (byMonthCountry[x.date.slice(0, 7)] ||= new Set()).add(x.country);
  const tilesHTML = () => ms.map((m, i) => {
    const n = +m.month.slice(5, 7), [ic, col] = SEASON(n), key = m.month, mk = shown(m);
    if (!(m.km > 0)) return '<div class="ins-tile ins-tile--empty"><div class="ins-tile__n">' + MONTHS[n - 1] + '</div><div class="ins-tile__v">—</div><div class="ins-tile__s">&nbsp;</div><div class="ins-tile__bar"></div></div>';
    const where = [...(byMonthCountry[key] || [])].filter(c => c !== mainCountry).map(countryName).join(', ');
    const sub = [m.days_out ? plural(m.days_out, 'day') + ' out' : '', where].filter(Boolean).join(' · ');
    const last = new Date(Date.UTC(+key.slice(0, 4), n, 0)).getUTCDate();
    return '<a class="ins-tile" href="' + mapRange(key + '-01', key + '-' + String(last).padStart(2, '0')).replace('custom', 'month') + '" style="--mc:' + col + '" title="Open ' + MONTHS[n - 1] + ' on the map">' +
      '<div class="ins-tile__n">' + icon(ic, 'ic16') + '<span>' + MONTHS[n - 1] + '</span></div>' +
      '<div class="ins-tile__v">' + km(mk) + ' <small>km</small></div><div class="ins-tile__s" title="' + esc(sub) + '">' + esc(sub || ' ') + '</div>' +
      '<div class="ins-tile__bar"><i style="width:' + Math.max(3, Math.min(100, mk / (longest || 1) * 100)).toFixed(1) + '%"></i></div></a>';
  }).join('');
  sec.innerHTML = '<div class="dw-card__b"><div class="dw-card__hd"><h2 class="dw-card__t" id="m-t">' + icon('chart-column') + 'Months</h2>' +
    '<div class="seg-ctl" role="group" aria-label="Distance shown"><button type="button" data-g="1" aria-pressed="' + S.ground + '">On the ground</button><button type="button" data-g="0" aria-pressed="' + !S.ground + '">Everything</button></div></div>' +
    '<div class="ins-chart" id="chart"></div><div class="ins-legend" id="legend"></div><div class="ins-tiles">' + tilesHTML() + '</div></div>';
  for (const b of sec.querySelectorAll('[data-g]')) b.addEventListener('click', () => {
    S.ground = b.dataset.g === '1'; store.set('trace.ins.ground', S.ground ? '1' : '0');
    for (const x of sec.querySelectorAll('[data-g]')) x.setAttribute('aria-pressed', String(x === b)); drawChart();
    sec.querySelector('.ins-tiles').innerHTML = tilesHTML();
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
  const W = Math.max(280, box.clientWidth), H = W < 500 ? 180 : 220, L = 40, R = 6, T = 10, B = 24;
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
    s += '<text x="' + (x(i) + bw / 2).toFixed(1) + '" y="' + (H - 7) + '" text-anchor="middle" class="t">' + (W < 500 ? MON3[i].slice(0, 1) : MON3[i]) + '</text>';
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

/* ---------------------------------------------------------------- year calendar (insights/_year_calendar) */
function levelsOf(days) {
  const v = days.map(d => d.km).filter(x => x > 0).sort((a, b) => a - b);
  const q = p => v.length ? v[Math.min(v.length - 1, Math.floor(p * (v.length - 1)))] : 0;
  return { p25: q(.25), p50: q(.5), p75: q(.75), p90: q(.9) };
}
const ALPHA = { 1: .32, 2: .5, 3: .72, 4: 1 };
function level(kmv, L) { if (kmv >= L.p90) return 4; if (kmv >= L.p75) return 3; if (kmv >= L.p50) return 2; return 1; }
function calendar() {
  const d = S.data, year = d.year, days = d.days || [];
  const byDate = Object.fromEntries(days.map(x => [x.date, x]));
  const L = levelsOf(days), today = todayKey();
  // countries: Dawarich colours them by days, most first
  const cs = (d.countries || []).slice().sort((a, b) => b.days - a.days);
  const withCountries = cs.length > 0 && days.some(x => x.country);
  const colour = Object.fromEntries(cs.map((c, i) => [c.code, COUNTRY_COLORS[i % COUNTRY_COLORS.length]]));
  if (!withCountries) S.calMode = 'distance'; else if (!S.calMode) S.calMode = 'both';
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
      const a = x.km > 0 ? ALPHA[level(x.km, L)] : .32;
      const label = fmtKey(key, { weekday: 'short', day: 'numeric', month: 'short' });
      const detail = [x.country ? countryName(x.country) : '', x.km > 0 ? (x.km < 1 ? Math.round(x.km * 1000) + ' m' : km(x.km) + ' km') : ''].filter(Boolean).join(' · ');
      cells += '<i class="year-calendar__cell" id="c' + key + '" role="option" aria-selected="false" data-date="' + key + '" data-label="' + esc(label) + '"' +
        (x.km > 0 ? ' data-distance="1"' : '') + (x.country ? ' data-country="' + esc(x.country) + '"' : '') +
        ' data-detail="' + esc(detail) + '" aria-label="' + esc(label + ': ' + (detail || 'no data')) + '" style="--c:' + (colour[x.country] || 'var(--accent)') + ';--a:' + a + '"></i>';
    }
  }
  const out = days.filter(x => x.km > 0).length, tracked = days.filter(x => x.km > 0 || x.heat > 0 || x.country).length;
  const sec = h('section', 'dw-card mb6'); sec.setAttribute('aria-labelledby', 'cal-t');
  sec.innerHTML = '<div class="dw-card__b">' +
    '<div class="dw-card__hd"><h2 class="dw-card__t" id="cal-t">' + icon('calendar', 'ic20') + 'Activity overview</h2>' +
    '<p class="ins-cal__meta"><span><b>' + int(out) + '</b> days moving</span><span><b>' + int(tracked) + '</b> days tracked</span><span><b>' + km(d.km) + '</b> km</span></p>' +
    (withCountries ? '<div class="seg-ctl" role="group" aria-label="Colour the days by">' + [['both', 'Both'], ['distance', 'Distance'], ['countries', 'Countries']]
      .map(([m, l]) => '<button type="button" data-mode="' + m + '" aria-pressed="' + (S.calMode === m) + '">' + l + '</button>').join('') + '</div>' : '') + '</div>' +
    '<div class="ins-cal' + (withCountries ? ' ins-cal--countries' : '') + '">' +
      '<div class="ins-cal__main"><div class="ins-cal__scroll" id="cal-scroll">' +
        '<div class="year-calendar" id="cal-grid" style="--weeks:' + weeks + '" data-mode="' + S.calMode + '">' +
          '<div class="year-calendar__months" aria-hidden="true">' + monthsRow + '</div>' +
          '<div class="year-calendar__body" id="cal-body" role="listbox" tabindex="0" aria-label="Days of ' + year + '. Arrow keys move, Enter opens the day on the map.">' +
            ['Mon', '', 'Wed', '', 'Fri', '', ''].map(l => '<span class="year-calendar__day" aria-hidden="true">' + l + '</span>').join('') + cells +
          '</div></div></div>' +
        '<div class="ins-cal__legend" aria-hidden="true"><span>Less</span>' + [.32, .5, .72, 1].map(a => '<i class="year-calendar__swatch" style="--a:' + a + '"></i>').join('') + '<span>More</span></div>' +
        '<div class="ins-cal__tip" id="cal-tip" hidden><div class="d"></div><div class="x"></div></div>' +
      '</div>' +
      (withCountries ? '<div class="ins-cal__side"><div class="ins-cal__clist">' + cs.map(c => '<button type="button" class="ins-cal__c" aria-pressed="false" data-country="' + esc(c.code) + '">' +
        '<span class="sw" style="background:' + colour[c.code] + '"></span><span class="n">' + esc(c.name || countryName(c.code)) + '</span><span class="v">' + int(c.days) + '</span></button>').join('') + '</div></div>' : '') +
    '</div>' +
    (withCountries ? '<p class="dw-note">Each day takes the country where most of it was spent. Days are local days.</p>' : '') +
    '</div>';
  wireCalendar(sec);
  return sec;
}
function wireCalendar(sec) {
  const grid = $('#cal-grid', sec), body = $('#cal-body', sec), tipEl = $('#cal-tip', sec);
  const cells = [...body.querySelectorAll('[data-date]')];
  const showTip = cell => {
    if (!cell) { tipEl.hidden = true; return; }
    tipEl.querySelector('.d').textContent = cell.dataset.label;
    tipEl.querySelector('.x').textContent = cell.dataset.detail || 'No data';
    tipEl.hidden = false;
    const box = tipEl.parentElement.getBoundingClientRect(), r = cell.getBoundingClientRect();
    let left = r.left - box.left + r.width / 2 - tipEl.offsetWidth / 2;
    left = Math.max(0, Math.min(left, box.width - tipEl.offsetWidth));
    tipEl.style.left = left + 'px'; tipEl.style.top = (r.top - box.top - tipEl.offsetHeight - 6) + 'px';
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
  for (const b of sec.querySelectorAll('[data-mode]')) b.addEventListener('click', () => {
    S.calMode = b.dataset.mode; grid.dataset.mode = S.calMode;
    for (const x of sec.querySelectorAll('[data-mode]')) x.setAttribute('aria-pressed', String(x === b));
  });
  for (const b of sec.querySelectorAll('[data-country]:not(i)')) b.addEventListener('click', () => {
    const c = b.dataset.country, f = grid.dataset.focus === c ? null : c;
    if (f) grid.dataset.focus = f; else delete grid.dataset.focus;
    for (const x of cells) x.classList.toggle('is-focused', !!f && x.dataset.country === f);
    for (const x of sec.querySelectorAll('button[data-country]')) x.setAttribute('aria-pressed', String(x.dataset.country === f));
  });
}
/* Dawarich centerOnTargetDate: scroll the (phone-width) grid to the most recent active day */
function centreCalendar() {
  const sc = $('#cal-scroll'); if (!sc || sc.scrollWidth <= sc.clientWidth) return;
  const days = (S.data.days || []).filter(x => x.km > 0); const last = days.length && days[days.length - 1].date;
  const c = last && $('#c' + last); if (!c) return;
  sc.scrollLeft += c.getBoundingClientRect().left - sc.getBoundingClientRect().left - sc.clientWidth / 2;
}

/* ---------------------------------------------------------------- details: two columns (insights/details) */
function details() {
  const g = h('div', 'ins-two');
  const l = h('div', 'ins-col'), r = h('div', 'ins-col');
  l.append(breakdown(), places());
  r.append(topPlaces(), records());
  g.append(l, r);
  return g;
}
/* insights/_activity_breakdown, by distance (Trace has km per mode for the year) */
function breakdown() {
  const d = S.data, bm = modeKm(d.by_mode);
  const ground = MODES.filter(m => m !== 'flight' && bm[m] > 0).sort((a, b) => bm[b] - bm[a]);
  const gsum = ground.reduce((s, m) => s + bm[m], 0);
  const sec = h('section', 'dw-card'); sec.setAttribute('aria-labelledby', 'ab-t');
  let rows = ground.map(m => {
    const p = gsum ? bm[m] / gsum * 100 : 0;
    return '<li class="ins-ab" style="--mc:var(--m-' + m + ')"><span class="ins-ab__i">' + icon(MODE_ICON[m]) + '</span><span class="ins-ab__l">' + MODE_LABEL[m] + '</span>' +
      '<span class="dw-progress" role="img" aria-label="' + Math.round(p) + '%"><i style="width:' + p.toFixed(1) + '%"></i></span>' +
      '<span class="ins-ab__k">' + km(bm[m]) + ' km</span><span class="ins-ab__p">' + (p < 1 ? '<1' : Math.round(p)) + '%</span></li>';
  }).join('');
  if (!rows) rows = '<li class="faint">No activity data for this year.</li>';
  sec.innerHTML = '<div class="dw-card__b"><h2 class="dw-card__t" id="ab-t">' + icon('activity') + 'How you moved</h2><ul class="ins-ablist">' + rows + '</ul>' +
    (bm.flight > 0 ? '<p class="ins-ab__fly" style="--mc:var(--m-flight)">' + icon('plane') + '<span>Plus <b>' + km(bm.flight) + ' km</b> flying, ' + Math.round(bm.flight / (gsum + bm.flight) * 100) + '% of all distance. Shares above are of distance on the ground.</span></p>' : '') +
    '</div>';
  return sec;
}
function range(a, b) { return a === b ? fmtKey(a, { day: 'numeric', month: 'short' }) : fmtKey(a, { day: 'numeric', month: 'short' }) + ' – ' + fmtKey(b, { day: 'numeric', month: 'short' }); }
function places() {
  const d = S.data, cs = d.countries || [], ci = d.cities || [];
  const sec = h('section', 'dw-card'); sec.setAttribute('aria-labelledby', 'cc-t');
  const list = (items, fn) => '<ul class="ins-list">' + items.map(fn).join('') + '</ul>';
  sec.innerHTML = '<div class="dw-card__b"><h2 class="dw-card__t" id="cc-t">' + icon('globe') + 'Countries and cities</h2>' +
    (cs.length ? '<div><h3 class="ins-sub">' + plural(cs.length, 'country', 'countries') + '</h3>' + list(cs, c => '<li><span class="dw-cc">' + esc(c.code) + '</span><span class="n">' + esc(c.name || countryName(c.code)) +
      '</span><span class="m">' + esc(range(c.first, c.last)) + '</span><span class="v">' + plural(c.days, 'day') + '</span></li>') + '</div>' : '') +
    (ci.length ? '<div><h3 class="ins-sub">' + plural(ci.length, 'city', 'cities') + '</h3>' + list(ci.slice(0, 12), c => '<li><span class="dw-cc">' + esc(c.country || '') + '</span><span class="n">' + esc(c.name) +
      '</span><span class="m">' + esc(range(c.first, c.last)) + '</span><span class="v">' + plural(c.days, 'day') + '</span></li>') +
      (ci.length > 12 ? '<p class="dw-note">And ' + (ci.length - 12) + ' more.</p>' : '') + '</div>' : '') +
    (!cs.length && !ci.length ? '<p class="faint">No places named for this year yet.</p>' : '') + '</div>';
  return sec;
}
/* insights/_top_visited_locations */
function topPlaces() {
  const tp = (S.data.top_places || []).slice(0, 6);
  const sec = h('section', 'dw-card'); sec.setAttribute('aria-labelledby', 'tp-t');
  sec.innerHTML = '<div class="dw-card__b"><h2 class="dw-card__t" id="tp-t">' + icon('map-pin', 'ic20 accent') + 'Top visited places</h2>' +
    (tp.length ? '<ol class="ins-top">' + tp.map((p, i) => '<li><a class="ins-top__r" href="/places/' + (p.place_id != null ? '?place=' + encodeURIComponent(p.place_id) : '') + '">' +
      '<span class="ins-top__n">' + (i + 1) + '</span><span class="ins-top__name">' + esc(prettyPlace(p.name)) + '</span>' +
      '<span class="ins-top__s"><b>' + int(p.visits) + '</b> ' + (p.visits === 1 ? 'visit' : 'visits') + '</span><span class="ins-top__s"><b>' + dur(p.minutes) + '</b> total</span></a></li>').join('') + '</ol>'
      : '<div class="ins-none">' + icon('map-pin', 'ic24') + '<p>No visits recorded for this year.</p></div>') + '</div>';
  return sec;
}
const prettyPlace = n => n === 'home' ? 'Home' : n;

/* ---------------------------------------------------------------- where your time goes (Trace: kinds.py)
   One card: the share of the year's time at home / at places with a kind / not sorted (one stacked bar), the kinds
   (bars scaled to the biggest kind, so small ones stay readable), and what changed: the last 4 weeks against the 4
   before (this year) or the year against the one before. A place's kind comes from the map or the Places page. */
const KIND_COLOR = { home: 'var(--c1)', shopping: 'var(--c2)', pub: 'var(--c3)', food: 'var(--c4)', sport: 'var(--c5)', study: 'var(--c6)',
  work: 'var(--c7)', culture: 'var(--c8)', outdoors: 'var(--m-walk)', travel: 'var(--m-train)', health: 'var(--m-cycle)',
  people: 'var(--m-drive)', other: 'var(--text-2)', unsorted: 'var(--text-3)' };
/* hours read better than days for time at places: "45 min", "2.5 h", "120 h" */
function hrs(min) { min = Math.round(min || 0); if (min < 60) return min + ' min'; const x = min / 60; return (x < 10 ? (Math.round(x * 10) / 10).toLocaleString('en-GB') : int(x)) + ' h'; }
const share = (a, t) => { const p = t ? a / t * 100 : 0; return p > 0 && p < 1 ? '<1%' : Math.round(p) + '%'; };
const placeLink = (id, name) => '<a href="/places/?place=' + encodeURIComponent(id || '') + '">' + esc(prettyPlace(name)) + '</a>';
function changeRows(pk) {
  return pk.changes.filter(c => c.type === 'kind').map(c => {
    const chip = !c.before_min ? ['new', 'New'] : !c.now_min ? ['down', 'None'] :
      [c.now_min > c.before_min ? 'up' : 'down', (c.now_min > c.before_min ? '+' : '−') + int(Math.abs(c.now_min - c.before_min) / c.before_min * 100) + '%'];
    return '<li class="ins-tk__chr" style="--mc:' + (KIND_COLOR[c.kind] || 'var(--text-3)') + '"><span class="ins-tk__dot"></span>' +
      '<span class="ins-tk__chl">' + esc(c.label) + '</span><span class="ins-tk__chv tabnum">' + hrs(c.now_min) + '</span>' +
      '<span class="ins-tk__chip ' + chip[0] + '" title="' + (c.before_min ? 'from ' + hrs(c.before_min) : 'none before') + '">' + chip[1] + '</span></li>';
  }).join('');
}
function placeRows(pk, type, label) {
  const xs = pk.changes.filter(c => c.type === type);
  if (!xs.length) return '';
  return '<div class="ins-tk__pl"><h4>' + label + '</h4><ul>' + xs.map(c => '<li>' + placeLink(c.place_id, c.name) +
    '<span class="tabnum">' + plural(c.visits, 'visit') + (type === 'stopped' ? ' before' : '') + '</span></li>').join('') + '</ul></div>';
}
function timeKinds() {
  const d = S.data, pk = d.place_kinds || { kinds: [], changes: [] }, rows = pk.kinds || [];
  const home = rows.find(r => r.kind === 'home'), un = rows.find(r => r.kind === 'unsorted');
  const kinds = rows.filter(r => r.kind !== 'home' && r.kind !== 'unsorted');
  const hm = home ? home.minutes : 0, um = un ? un.minutes : 0, om = kinds.reduce((s, r) => s + r.minutes, 0), total = hm + om + um;
  const sec = h('section', 'dw-card mb6 ins-tk'); sec.setAttribute('aria-labelledby', 'tk-t');
  if (!total) {
    sec.innerHTML = '<div class="dw-card__b"><h2 class="dw-card__t" id="tk-t">' + icon('clock') + 'Where your time goes</h2><p class="faint">No visits recorded for this year.</p></div>';
    return sec;
  }
  /* the bar: home, then every kind in its own colour, then not sorted; the legend groups the kinds into one entry */
  const segs = [[hm, KIND_COLOR.home, 'Home'], ...kinds.map(r => [r.minutes, KIND_COLOR[r.kind] || 'var(--text-3)', r.label]), [um, KIND_COLOR.unsorted, 'Not sorted']].filter(p => p[0] > 0);
  const swatch = kinds.length ? '<span class="ins-tk__sw">' + kinds.slice(0, 3).map(r => '<i style="background:' + (KIND_COLOR[r.kind] || 'var(--text-3)') + '"></i>').join('') + '</span>' : '';
  const legend = [[hm, '<span class="ins-tk__dot" style="--mc:' + KIND_COLOR.home + '"></span>', 'Home'], [om, swatch, 'Kinds of place'],
    [um, '<span class="ins-tk__dot" style="--mc:' + KIND_COLOR.unsorted + '"></span>', 'Not sorted']].filter(p => p[0] > 0);
  const bar = '<div class="ins-tk__share" role="img" aria-label="' + legend.map(p => p[2] + ' ' + share(p[0], total)).join(', ') + '">' +
    segs.map(p => '<i style="flex:' + p[0] + ' 1 0;background:' + p[1] + '" title="' + esc(p[2]) + ' ' + hrs(p[0]) + '"></i>').join('') + '</div>' +
    '<ul class="ins-tk__legend">' + legend.map(p => '<li>' + p[1] + p[2] + ' <b class="tabnum">' + hrs(p[0]) + '</b><span class="tabnum">' + share(p[0], total) + '</span></li>').join('') + '</ul>';
  const max = Math.max(1, ...kinds.map(r => r.minutes));
  const list = kinds.length ? '<ul class="ins-tk__list">' + kinds.map(r => '<li class="ins-tk__row" style="--mc:' + (KIND_COLOR[r.kind] || 'var(--text-3)') + '">' +
      '<span class="ins-tk__dot"></span><span class="ins-tk__name"><b>' + esc(r.label) + '</b><span>' + (r.places || []).map(x => esc(prettyPlace(x.name))).join(', ') + '</span></span>' +
      '<span class="ins-tk__bar"><i style="width:' + Math.max(2, r.minutes / max * 100).toFixed(1) + '%"></i></span>' +
      '<span class="ins-tk__h tabnum">' + hrs(r.minutes) + '</span></li>').join('') + '</ul>'
    : '<p class="faint ins-tk__empty">No places with a kind yet. Pick one for a place on the Places page.</p>';
  const per = pk.period === 'year' ? [String(d.year), 'against ' + (d.year - 1)] : ['Last 4 weeks', 'against the 4 before'];
  const ch = changeRows(pk), pl = placeRows(pk, 'new_place', 'New places') + placeRows(pk, 'stopped', 'Not visited since');
  const side = '<aside class="ins-tk__side" aria-labelledby="tk-ch"><h3 class="ins-tk__st" id="tk-ch">' + per[0] + ' <span>' + per[1] + '</span></h3>' +
    (ch || pl ? (ch ? '<ul class="ins-tk__chl-list">' + ch + '</ul>' : '') + pl : '<p class="faint">No big changes.</p>') + '</aside>';
  const tops = un && (un.places || []).length ? ' Biggest: ' + un.places.map(x => placeLink(x.place_id, x.name)).join(', ') + '.' : '';
  const foot = un ? '<div class="ins-tk__foot"><p><b class="tabnum">' + hrs(um) + '</b> is at places without a kind yet.' + tops + '</p><a class="ins-tk__go" href="/places/">Sort places →</a></div>' : '';
  sec.innerHTML = '<div class="dw-card__b"><div class="ins-tk__head"><h2 class="dw-card__t" id="tk-t">' + icon('clock') + 'Where your time goes</h2>' +
    '<span class="ins-tk__tot tabnum">' + hrs(total) + ' at places in ' + d.year + '</span></div>' + bar +
    '<div class="ins-tk__grid"><div><h3 class="ins-tk__st">By kind of place</h3>' + list + '</div>' + side + '</div>' + foot + '</div>';
  return sec;
}
function records() {
  const r = S.data.records || {};
  const sec = h('section', 'dw-card'); sec.setAttribute('aria-labelledby', 'rc-t');
  const row = (ic, label, value, sub, href) => '<li><a class="ins-rec" href="' + href + '"><span class="ins-rec__i">' + icon(ic, 'ic20') + '</span><span class="ins-rec__t"><span class="l">' + label +
    '</span><span class="s">' + sub + '</span></span><span class="ins-rec__v">' + value + '</span></a></li>';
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
  sec.innerHTML = '<div class="dw-card__b"><h2 class="dw-card__t" id="rc-t">' + icon('trophy') + 'Records</h2>' + (items.length ? '<ul class="ins-recs">' + items.join('') + '</ul>' : '<p class="faint">No records yet.</p>') + '</div>';
  return sec;
}

/* theme flips repaint nothing here (all colours are CSS tokens) */
load(yearFromUrl());
