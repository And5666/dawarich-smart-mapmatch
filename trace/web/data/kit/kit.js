/* Trace kit: small helpers shared by the Places, Points, Notes and Import / export pages.
   Own code. Layout and wording follow Dawarich 1.23.0 (AGPL-3.0-or-later, https://github.com/Freika/dawarich):
   views/shared/_page_header, _flash, daisyUI modal / table / pagination patterns. Theme tokens only (/theme.css).
   Every time is shown in the server's time zone explicitly (a browser may report UTC). */
import { TZ } from '/shell/config.js';
export { TZ };
export const API = '/api/';

/* ---------- DOM ---------- */
/* h('div', 'cls' | {attrs}, ...kids); a plain object among the kids is applied as more attributes (h('p', 'cls', {html}) works) */
export function h(tag, attrs, ...kids) {
  const e = document.createElement(tag);
  const apply = a => { for (const [k, v] of Object.entries(a)) {
    if (v == null || v === false) continue;
    if (k === 'class') e.className = (e.className ? e.className + ' ' : '') + v;
    else if (k === 'text') e.textContent = v;
    else if (k === 'html') e.innerHTML = v;
    else if (k.startsWith('on') && typeof v === 'function') e.addEventListener(k.slice(2), v);
    else if (k === 'dataset') Object.assign(e.dataset, v);
    else e.setAttribute(k, v === true ? '' : v);
  } };
  if (typeof attrs === 'string') e.className = attrs; else if (attrs) apply(attrs);
  for (const k of kids.flat()) {
    if (k == null || k === false) continue;
    if (k instanceof Node) e.append(k); else if (typeof k === 'object') apply(k); else e.append(String(k));
  }
  return e;
}
export const $ = (s, r = document) => r.querySelector(s);
export const $$ = (s, r = document) => [...r.querySelectorAll(s)];
export const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));

/* Lucide-style icons (the set Dawarich uses), drawn inline: no icon font, nothing fetched */
const IC = {
  'map-pin': '<path d="M20 10c0 5-8 12-8 12s-8-7-8-12a8 8 0 0 1 16 0Z"/><circle cx="12" cy="10" r="3"/>',
  home: '<path d="M3 10.5 12 3l9 7.5"/><path d="M5 9v12h14V9"/><path d="M10 21v-6h4v6"/>',
  street: '<path d="M4 20 9 4M20 20 15 4M12 5v2M12 11v2M12 17v2"/>',
  star: '<path d="m12 3 2.8 5.7 6.2.9-4.5 4.4 1 6.2L12 17.3 6.5 20.2l1-6.2L3 9.6l6.2-.9Z"/>',
  user: '<circle cx="12" cy="8" r="4"/><path d="M4 21a8 8 0 0 1 16 0"/>',
  search: '<circle cx="11" cy="11" r="7"/><path d="m21 21-4.3-4.3"/>',
  x: '<path d="M18 6 6 18M6 6l12 12"/>',
  check: '<path d="M20 6 9 17l-5-5"/>',
  'arrow-left': '<path d="m12 19-7-7 7-7"/><path d="M19 12H5"/>',
  'chevron-down': '<path d="m6 9 6 6 6-6"/>', 'chevron-up': '<path d="m18 15-6-6-6 6"/>',
  'chevron-left': '<path d="m15 18-6-6 6-6"/>', 'chevron-right': '<path d="m9 18 6-6-6-6"/>',
  'square-pen': '<path d="M12 3H5a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h14a2 2 0 0 0 2-2v-7"/><path d="M18.4 2.6a2.1 2.1 0 0 1 3 3L12 15l-4 1 1-4Z"/>',
  archive: '<rect x="2" y="3" width="20" height="5" rx="1"/><path d="M4 8v11a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8M10 12h4"/>',
  merge: '<path d="m8 6 4-4 4 4"/><path d="M12 2v10.3a4 4 0 0 1-1.2 2.8L4 22"/><path d="m20 22-5-5"/>',
  'circle-plus': '<circle cx="12" cy="12" r="10"/><path d="M8 12h8M12 8v8"/>',
  plus: '<path d="M5 12h14M12 5v14"/>',
  'file-up': '<path d="M15 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V7Z"/><path d="M14 2v4a2 2 0 0 0 2 2h4"/><path d="M12 12v6M15 15l-3-3-3 3"/>',
  'arrow-big-down': '<path d="M15 6v6h4l-7 7-7-7h4V6h6Z"/>',
  download: '<path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"/><path d="m7 10 5 5 5-5M12 15V3"/>',
  info: '<circle cx="12" cy="12" r="10"/><path d="M12 16v-4M12 8h.01"/>',
  'circle-check': '<circle cx="12" cy="12" r="10"/><path d="m9 12 2 2 4-4"/>',
  'alert': '<path d="m21.7 18-8-14a2 2 0 0 0-3.4 0l-8 14A2 2 0 0 0 4 21h16a2 2 0 0 0 1.7-3Z"/><path d="M12 9v4M12 17h.01"/>',
  'eye-off': '<path d="M10.7 5.1A10.7 10.7 0 0 1 22 12a14 14 0 0 1-1.7 2.7M6.6 6.6A13.5 13.5 0 0 0 2 12s3.6 7 10 7a9.7 9.7 0 0 0 5.4-1.6M2 2l20 20M9.9 9.9a3 3 0 0 0 4.2 4.2"/>',
  eye: '<path d="M2 12s3.6-7 10-7 10 7 10 7-3.6 7-10 7S2 12 2 12Z"/><circle cx="12" cy="12" r="3"/>',
  map: '<path d="M14.1 4.6 9.9 2.4a2 2 0 0 0-1.8 0L3.6 4.7A1 1 0 0 0 3 5.6v14.8a.5.5 0 0 0 .7.4l4.4-2.2a2 2 0 0 1 1.8 0l4.2 2.1a2 2 0 0 0 1.8 0l4.5-2.2a1 1 0 0 0 .6-.9V3.6a.5.5 0 0 0-.7-.4l-4.4 2.2a2 2 0 0 1-1.8 0Z"/><path d="M15 5.8v15M9 3.2v15"/>',
  'grid-3x3': '<rect x="3" y="3" width="18" height="18" rx="2"/><path d="M3 9h18M3 15h18M9 3v18M15 3v18"/>',
  route: '<circle cx="6" cy="19" r="3"/><path d="M9 19h8.5a3.5 3.5 0 0 0 0-7h-11a3.5 3.5 0 0 1 0-7H15"/><circle cx="18" cy="5" r="3"/>',
  earth: '<circle cx="12" cy="12" r="10"/><path d="M2 12h20M12 2a15 15 0 0 1 0 20 15 15 0 0 1 0-20"/>',
  table: '<rect x="3" y="3" width="18" height="18" rx="2"/><path d="M3 9h18M3 15h18M12 3v18"/>',
  'sticky-note': '<path d="M16 3H5a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h14a2 2 0 0 0 2-2V8Z"/><path d="M15 3v4a2 2 0 0 0 2 2h4"/>',
  calendar: '<rect x="3" y="4" width="18" height="18" rx="2"/><path d="M16 2v4M8 2v4M3 10h18"/>',
  undo: '<path d="M9 14 4 9l5-5"/><path d="M4 9h10.5a5.5 5.5 0 0 1 0 11H11"/>',
  loader: '<path d="M21 12a9 9 0 1 1-6.2-8.6"/>',
  google: '<circle cx="12" cy="10" r="3"/><path d="M12 21s-7-6-7-11a7 7 0 0 1 14 0c0 5-7 11-7 11Z"/>',
  file: '<path d="M15 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V7Z"/><path d="M14 2v4a2 2 0 0 0 2 2h4"/>',
};
export function icon(name, cls = 'dwi') {
  return `<svg class="${cls}" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${IC[name] || ''}</svg>`;
}
export const iconEl = (name, cls) => { const s = document.createElement('span'); s.className = 'ic-wrap'; s.innerHTML = icon(name, cls); return s.firstChild; };

/* ---------- local time ---------- */
const fmt0 = (opts) => new Intl.DateTimeFormat('en-GB', { timeZone: TZ, ...opts });
/* a bad timestamp from the server shows as "–" instead of breaking the page */
const fmt = (opts) => { const f = fmt0(opts); return { format: d => isNaN(d) ? '–' : f.format(d) }; };
const F = {
  time: fmt({ hour: '2-digit', minute: '2-digit', hourCycle: 'h23' }),
  timeS: fmt({ hour: '2-digit', minute: '2-digit', second: '2-digit', hourCycle: 'h23' }),
  day: fmt({ weekday: 'short', day: 'numeric', month: 'short' }),
  dayY: fmt({ weekday: 'short', day: 'numeric', month: 'short', year: 'numeric' }),
  dateY: fmt({ day: 'numeric', month: 'short', year: 'numeric' }),
  long: fmt({ weekday: 'long', day: 'numeric', month: 'long', year: 'numeric' }),
};
export const dayKey = ms => isNaN(ms) ? '' : new Date(ms).toLocaleDateString('en-CA', { timeZone: TZ });
export const todayKey = () => dayKey(Date.now());
export const fTime = iso => iso ? F.time.format(new Date(iso)) : '–';
export const fTimeS = iso => iso ? F.timeS.format(new Date(iso)) : '–';
export const fDay = iso => iso ? (dayKey(Date.parse(iso)).slice(0, 4) === todayKey().slice(0, 4) ? F.day : F.dayY).format(new Date(iso)) : '–';
export const fDateY = iso => iso ? F.dateY.format(new Date(iso)) : '–';
export const fLong = iso => iso ? F.long.format(new Date(iso)) : '–';
/* Dawarich human_datetime: ", 14:05" */
export const fDateTime = iso => iso ? F.dateY.format(new Date(iso)) + ', ' + F.time.format(new Date(iso)) : '–';
export const fDateTimeS = iso => iso ? F.dateY.format(new Date(iso)) + ', ' + F.timeS.format(new Date(iso)) : '–';
export function shiftDay(key, n) { const [y, m, d] = key.split('-').map(Number); return new Date(Date.UTC(y, m - 1, d + n)).toISOString().slice(0, 10); }
export const validKey = k => /^\d{4}-\d{2}-\d{2}$/.test(k || '') && !isNaN(Date.parse(k));
function offsetMs(utc) {
  const p = Object.fromEntries(new Intl.DateTimeFormat('en-GB', { timeZone: TZ, hourCycle: 'h23', year: 'numeric', month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', second: '2-digit' })
    .formatToParts(new Date(utc)).map(x => [x.type, x.value]));
  return Date.UTC(+p.year, +p.month - 1, +p.day, +p.hour, +p.minute, +p.second) - Math.floor(utc / 1000) * 1000;
}
/* "2026-11-30T14:05" read as local wall time -> UTC ms (datetime-local inputs) */
export function localToMs(v) {
  const m = /^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2})/.exec(v || ''); if (!m) return NaN;
  const g = Date.UTC(+m[1], +m[2] - 1, +m[3], +m[4], +m[5]);
  return g - offsetMs(g - offsetMs(g));
}
/* UTC iso -> "2026-11-30T14:05" in local time (for datetime-local inputs) */
export function msToLocalInput(ms) {
  const p = Object.fromEntries(new Intl.DateTimeFormat('en-GB', { timeZone: TZ, hourCycle: 'h23', year: 'numeric', month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit' })
    .formatToParts(new Date(ms)).map(x => [x.type, x.value]));
  return `${p.year}-${p.month}-${p.day}T${p.hour}:${p.minute}`;
}
/* Dawarich format_dwell_minutes: "45m", "3h 20m", "2d 4h" */
export function fDur(min) {
  min = Math.max(0, Math.round(min || 0));
  if (min < 60) return min + 'm';
  const hh = Math.floor(min / 60), mm = min % 60;
  if (hh >= 48) { const d = Math.floor(hh / 24), r = hh % 24; return r ? `${d}d ${r}h` : `${d}d`; }
  return mm ? `${hh}h ${mm}m` : `${hh}h`;
}
export const fNum = n => n == null ? '–' : Number(n).toLocaleString('en-GB');
export function fBytes(b) { if (b == null) return 'N/A'; const u = ['B', 'KB', 'MB', 'GB']; let i = 0; while (b >= 1024 && i < 3) { b /= 1024; i++; } return (i ? b.toFixed(b < 10 ? 1 : 0) : b) + ' ' + u[i]; }
export function distM(a, b) {
  const R = 6371000, r = Math.PI / 180, dLa = (b.lat - a.lat) * r, dLo = (b.lon - a.lon) * r;
  const x = Math.sin(dLa / 2) ** 2 + Math.cos(a.lat * r) * Math.cos(b.lat * r) * Math.sin(dLo / 2) ** 2;
  return 2 * R * Math.asin(Math.sqrt(x));
}
export const fDist = m => m < 1000 ? Math.round(m) + ' m' : (m < 10000 ? (m / 1000).toFixed(1) : Math.round(m / 1000).toLocaleString('en-GB')) + ' km';

/* ---------- API ---------- */
export class ApiError extends Error { constructor(msg, status, body) { super(msg); this.status = status; this.body = body; } }
export async function get(ep, params) {
  const q = params ? '?' + new URLSearchParams(Object.entries(params).filter(([, v]) => v !== '' && v != null)).toString() : '';
  let r;
  try { r = await fetch(API + ep + q, { headers: { Accept: 'application/json' } }); } catch (e) { throw new ApiError('Trace could not be reached. Check the connection and try again.', 0); }
  let body = null; try { body = await r.json(); } catch {}
  if (!r.ok) throw new ApiError((body && (body.message || body.error)) || (r.status === 404 ? 'This part of Trace is not on the server yet.' : 'The server answered ' + r.status + '.'), r.status, body);
  return body;
}
export async function post(ep, data) {
  let r;
  try { r = await fetch(API + ep, { method: 'POST', headers: { 'Content-Type': 'application/json', 'X-Trace': '1', Accept: 'application/json' }, body: JSON.stringify(data) }); }
  catch (e) { throw new ApiError('Not saved: Trace could not be reached.', 0); }
  let body = null; try { body = await r.json(); } catch {}
  if (!r.ok) throw new ApiError((body && (body.message || body.error)) || 'Not saved: the server answered ' + r.status + '.', r.status, body);
  return body;
}

/* ---------- page frame ---------- */
/* The one page header (theme.css .ph): title, one sentence, actions on the right.
   The sentence needs its own full-width line: theme.css's `.ph .sub` has flex-basis 100% but a 64ch max-width, and the
   cap shrinks its hypothetical size, so it would sit beside the h1. The wrapper takes the flex row instead. */
export function pageHeader(title, actions = [], sub) {
  return h('header', 'ph', h('h1', null, title), actions.length ? h('div', 'ph-act', ...actions) : null,
    sub ? h('div', 'ph-sub', h('p', 'sub', sub)) : null);
}
/* Buttons are the theme's .btn; the old dw-* modifier names still come in from callers, so map them. */
export function btn(label, { cls = '', ic, onclick, type = 'button', title, attrs } = {}) {
  const names = String(cls).split(/\s+/).filter(Boolean);
  const iconOnly = names.includes('icon') && !label;
  const set = new Set();
  for (const n of names) {
    if (n === 'primary') set.add('primary');
    else if (n === 'ghost') set.add('ghost');
    else if (n === 'error') set.add('danger');
    else if (n === 'text-error') { set.add('ghost'); set.add('danger'); }
    else if (n === 'sm' || n === 'xs') set.add('sm');
  }
  const b = h('button', { type, class: (iconOnly ? 'icon-btn ' : 'btn ') + [...set].join(' '), title, onclick, ...(attrs || {}) });
  if (ic) b.insertAdjacentHTML('beforeend', icon(ic));
  if (label) b.append(h('span', null, label));
  if (!label && title) b.setAttribute('aria-label', title);
  return b;
}
/* Empty states are prose: what will appear here and how it gets there, never a dashed placeholder. */
export function emptyBox(title, text, action) { return h('div', 'dw-empty', h('h3', null, title), text ? h('p', null, text) : null, action ? h('div', 'dw-empty__act', action) : null); }
export function errorBox(text, retry) {
  return h('div', { class: 'dw-alert dw-alert--error', role: 'alert' }, h('span', { html: icon('alert') }), h('span', null, text), retry ? btn('Try again', { cls: 'sm', onclick: retry }) : null);
}
export function skeleton(rows = 6) { const w = h('div', { class: 'dw-skel', 'aria-busy': 'true', 'aria-label': 'Loading' }); for (let i = 0; i < rows; i++) w.append(h('span', 'ld')); return w; }

/* daisyUI "join" pagination: « 1 … 4 5 6 … 20 » */
export function pager(page, pages, go) {
  if (pages <= 1) return h('div', 'dw-pager is-empty');
  const nav = h('nav', { class: 'dw-pager', 'aria-label': 'Pages' });
  const add = (label, p, { cur = false, dis = false, aria } = {}) => {
    const b = h('button', { type: 'button', class: 'dw-pager__b' + (cur ? ' is-active' : ''), disabled: dis || cur, 'aria-label': aria || ('Page ' + label), 'aria-current': cur ? 'page' : null }, label);
    if (!dis && !cur) b.addEventListener('click', () => go(p));
    nav.append(b);
  };
  add('«', page - 1, { dis: page <= 1, aria: 'Previous page' });
  const set = new Set([1, pages, page - 1, page, page + 1].filter(p => p >= 1 && p <= pages));
  let last = 0;
  for (const p of [...set].sort((a, b) => a - b)) { if (p - last > 1) nav.append(h('span', 'dw-pager__gap', '…')); add(String(p), p, { cur: p === page }); last = p; }
  add('»', page + 1, { dis: page >= pages, aria: 'Next page' });
  return nav;
}

/* ---------- flash (Dawarich _flash: top right, fades) ---------- */
let flashBox;
export function flash(text, kind = 'notice', ms = 4200, action) {
  if (!flashBox) { flashBox = h('div', { class: 'dw-flash', role: 'status', 'aria-live': 'polite' }); document.body.append(flashBox); }
  const n = h('div', 'dw-flash__i dw-flash__i--' + kind, h('span', { html: icon(kind === 'error' ? 'alert' : 'circle-check') }), h('span', null, text));
  if (action) { const b = h('button', { type: 'button', class: 'dw-btn ghost sm dw-flash__act' }, action.label); b.onclick = () => { n.remove(); action.fn(); }; n.append(b); }
  const x = h('button', { type: 'button', class: 'dw-flash__x', 'aria-label': 'Dismiss', html: icon('x') }); x.onclick = () => n.remove(); n.append(x);
  flashBox.append(n);
  setTimeout(() => n.classList.add('is-out'), ms); setTimeout(() => n.remove(), ms + 400);
  return n;
}

/* ---------- modal (the theme's dialog: head, body, foot) ---------- */
export function modal({ title, body, actions = [], wide = false, onclose }) {
  const d = h('dialog', { class: 'dw-modal' + (wide ? ' dw-modal--wide' : ''), 'aria-labelledby': 'dwm-t' });
  const x = h('button', { type: 'button', class: 'icon-btn dw-modal__x', 'aria-label': 'Close', html: icon('x') });
  d.append(h('div', 'dlg__head', h('h2', { id: 'dwm-t' }, title), x));
  if (body) d.append(h('div', 'dlg__body', body));
  if (actions.length) d.append(h('div', 'dlg__foot', ...actions));
  document.body.append(d);
  const close = v => { if (!d.open) return; d.close(v); };
  x.onclick = () => close('cancel');
  d.addEventListener('click', e => { if (e.target === d) close('cancel'); });
  d.addEventListener('close', () => { onclose && onclose(d.returnValue); setTimeout(() => d.remove(), 0); });
  d.showModal();
  return { el: d, close, act: d.querySelector('.dlg__foot') };
}
/* Dawarich turbo_confirm, as a modal: resolves true / false */
export function confirmDialog({ title, text, ok = 'Confirm', danger = false, extra }) {
  return new Promise(res => {
    let val = false;
    const yes = btn(ok, { cls: danger ? 'error' : 'primary' });
    const no = btn('Cancel', { cls: 'ghost' });
    const m = modal({ title, body: h('div', 'dw-modal__body', text ? h('p', null, text) : null, extra || null), actions: [no, yes], onclose: () => res(val) });
    yes.onclick = () => { val = true; m.close('ok'); };
    no.onclick = () => m.close('cancel');
    setTimeout(() => yes.focus(), 0);
  });
}

/* query string state */
export function qget(k) { return new URLSearchParams(location.search).get(k); }
export function qset(obj, replace = true) {
  const u = new URL(location.href);
  for (const [k, v] of Object.entries(obj)) { if (v == null || v === '') u.searchParams.delete(k); else u.searchParams.set(k, v); }
  history[replace ? 'replaceState' : 'pushState'](null, '', u);
}
export const debounce = (fn, ms = 200) => { let t; return (...a) => { clearTimeout(t); t = setTimeout(() => fn(...a), ms); }; };
