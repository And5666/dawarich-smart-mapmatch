/* Trace top navigation. Every page calls mountNav('<section>') once; it inserts one <nav class="trace-nav">.
   Order is the order of the work, not of the code: the four places you look at your own history (Map, Trips,
   Insights, Places), then the one place you fix it (Matching). Housekeeping (points, notes, import and export)
   lives in the account menu, because it is not somewhere you browse.

   Right side: People (only when a household has more than one member), Help, then the account menu. The account
   menu carries Settings, Data, Appear and Sign out.

   Menus are <details>, close each other, close on Escape and on a click outside. The stylesheet is nav.css. */
export const SECTIONS = [
  ['map', 'Map', '/'],
  ['trips', 'Trips', '/trips/'],
  ['insights', 'Insights', '/insights/'],
  ['places', 'Places', '/places/'],
  ['matcher', 'Matching', '/matcher/'],
  ['points', 'Points', '/points/'],
  ['notes', 'Notes', '/notes/'],
  ['data', 'Import and export', '/data/'],
  ['settings', 'Settings', '/settings/'],
];
const TOP = ['map', 'trips', 'insights', 'places'];
const WORK = ['matcher'];
const HOUSE = ['points', 'notes', 'data'];
const BY = Object.fromEntries(SECTIONS.map(s => [s[0], s]));

const ICON = {   // Lucide outlines, 24x24, stroke
  menu: '<path d="M4 6h16M4 12h16M4 18h16"/>',
  logo: '<circle cx="6" cy="19" r="2.6"/><path d="M9 19h8.5a3.5 3.5 0 0 0 0-7h-11a3.5 3.5 0 0 1 0-7H15"/><circle cx="18" cy="5" r="2.6"/>',
  sun: '<circle cx="12" cy="12" r="4"/><path d="M12 2v2M12 20v2M4.93 4.93l1.41 1.41M17.66 17.66l1.41 1.41M2 12h2M20 12h2M6.34 17.66l-1.41 1.41M19.07 4.93l-1.41 1.41"/>',
  moon: '<path d="M12 3a6 6 0 0 0 9 9 9 9 0 1 1-9-9Z"/>',
  auto: '<circle cx="12" cy="12" r="9"/><path d="M12 3a9 9 0 0 1 0 18z" fill="currentColor" stroke="none"/>',
  help: '<circle cx="12" cy="12" r="10"/><path d="M9.09 9a3 3 0 0 1 5.83 1c0 2-3 3-3 3"/><path d="M12 17h.01"/>',
  close: '<path d="M18 6 6 18M6 6l12 12"/>',
  settings: '<path d="M9.671 4.136a2.34 2.34 0 0 1 4.659 0 2.34 2.34 0 0 0 3.319 1.915 2.34 2.34 0 0 1 2.33 4.033 2.34 2.34 0 0 0 0 3.831 2.34 2.34 0 0 1-2.33 4.033 2.34 2.34 0 0 0-3.319 1.915 2.34 2.34 0 0 1-4.659 0 2.34 2.34 0 0 0-3.32-1.915 2.34 2.34 0 0 1-2.33-4.033 2.34 2.34 0 0 0 0-3.831A2.34 2.34 0 0 1 6.35 6.051a2.34 2.34 0 0 0 3.319-1.915"/><circle cx="12" cy="12" r="3"/>',
  chevron: '<path d="m6 9 6 6 6-6"/>',
  keyboard: '<rect width="20" height="16" x="2" y="4" rx="2"/><path d="M6 8h.01M10 8h.01M14 8h.01M18 8h.01M8 12h.01M12 12h.01M16 12h.01M7 16h10"/>',
  info: '<circle cx="12" cy="12" r="10"/><path d="M12 16v-4M12 8h.01"/>',
  logout: '<path d="M9 21H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h4"/><path d="m16 17 5-5-5-5"/><path d="M21 12H9"/>',
  people: '<path d="M16 21v-2a4 4 0 0 0-4-4H6a4 4 0 0 0-4 4v2"/><circle cx="9" cy="7" r="4"/><path d="M22 21v-2a4 4 0 0 0-3-3.87"/><path d="M16 3.13a4 4 0 0 1 0 7.75"/>',
  points: '<circle cx="5" cy="17" r="2"/><circle cx="10" cy="8" r="2"/><circle cx="15" cy="14" r="2"/><circle cx="20" cy="6" r="2"/>',
  notes: '<path d="M15.5 3H5a2 2 0 0 0-2 2v14c0 1.1.9 2 2 2h14a2 2 0 0 0 2-2V8.5L15.5 3Z"/><path d="M15 3v6h6"/>',
  data: '<ellipse cx="12" cy="5" rx="9" ry="3"/><path d="M3 5v14a9 3 0 0 0 18 0V5"/><path d="M3 12a9 3 0 0 0 18 0"/>',
  check: '<path d="M20 6 9 17l-5-5"/>',
};
const svg = (n, cls = 'trace-nav__icon') => `<svg class="${cls}" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${ICON[n] || ''}</svg>`;
const el = (tag, cls, html) => { const e = document.createElement(tag); if (cls) e.className = cls; if (html != null) e.innerHTML = html; return e; };
const esc = s => String(s == null ? '' : s).replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[c]);
const ini = s => { const p = String(s || '?').trim().split(/\s+/); return ((p[0] || '?')[0] + (p.length > 1 ? p[p.length - 1][0] : '')).toUpperCase(); };

let shortcuts = null;   // [[keys, what], ...] set by the page that has keys

export function setShortcuts(list) {
  shortcuts = list;
  document.querySelectorAll('.trace-nav [data-act=keys]').forEach(b => { const li = b.closest('li'); if (li) li.hidden = !list; });
}

function ensureCss() {
  if (document.querySelector('link[data-trace-nav]')) return;
  const href = new URL('./nav.css', import.meta.url).href;
  if ([...document.querySelectorAll('link[rel=stylesheet]')].some(l => l.href === href)) return;
  const l = document.createElement('link'); l.rel = 'stylesheet'; l.href = href; l.dataset.traceNav = ''; document.head.append(l);
}
function link(key, active, cls = '') {
  const [, label, href] = BY[key];
  const on = key === active;
  return `<a href="${href}" data-section="${key}" class="${cls}${on ? ' is-active' : ''}"${on ? ' aria-current="page"' : ''}>${esc(label)}</a>`;
}
function themeInfo() {
  const mode = window.Shell && Shell.mode ? Shell.mode() : 'auto';
  return { mode, icon: mode === 'dark' ? 'moon' : mode === 'light' ? 'sun' : 'auto', label: mode.charAt(0).toUpperCase() + mode.slice(1) };
}

/* Who the map can show. The household exists and enforces sharing on the raw-fix endpoints (points, day, range,
   track, counts, now, devices, heat, export), but the derived layers are still install-wide, so switching person
   would filter half the page and not the other half. Until the layers carry an owner, the switcher stays off and
   the household is managed in Settings > Household. Flip this when the layers filter. */
const PEOPLE_FILTERING = false;

/* who is looking, and who the map is showing. Both are best effort: an install with no accounts (or a server
   that has not been upgraded yet) simply gets a plain bar. */
const VIEWER_KEY = 'trace.who';   // '' = everyone in the household, otherwise the account id
export const who = () => { try { return localStorage.getItem(VIEWER_KEY) || ''; } catch (e) { return ''; } };
async function identity() {
  const out = { me: null, people: [], family: null, household: null, mode: '' };
  try {
    const r = await fetch('/api/auth/me', { headers: { Accept: 'application/json' } });
    if (r.ok) { const j = await r.json(); out.me = (j && j.account) || null; out.family = (j && j.family) || null; out.mode = (j && j.mode) || ''; }
  } catch (e) {}
  try {
    const r = await fetch('/api/people', { headers: { Accept: 'application/json' } });
    if (r.ok) { const j = await r.json(); out.people = (j && j.people) || []; out.household = (j && j.household) || null; }
  } catch (e) {}
  return out;
}

export function mountNav(active, root = document.querySelector('main') || document.body) {
  ensureCss();
  const old = document.querySelector('nav.trace-nav'); if (old) old.remove();
  const nav = el('nav', 'trace-nav');
  nav.setAttribute('aria-label', 'Trace sections');
  const th = themeInfo();
  nav.innerHTML = `
  <div class="trace-nav__start">
    <button type="button" class="trace-nav__btn trace-nav__burger" data-act="menu" aria-label="Open the navigation menu" aria-expanded="false">${svg('menu')}</button>
    <a class="trace-nav__brand" href="/" aria-label="Trace, map home">${svg('logo', 'trace-nav__logo')}<span>Trace</span></a>
  </div>
  <div class="trace-nav__center">
    <ul class="trace-nav__links" role="list">
      ${TOP.map(k => `<li>${link(k, active)}</li>`).join('')}
    </ul>
    <ul class="trace-nav__links trace-nav__work" role="list">
      ${WORK.map(k => `<li>${link(k, active)}</li>`).join('')}
    </ul>
  </div>
  <div class="trace-nav__end">
    <div class="trace-nav__people" id="tn-people" hidden></div>
    <button type="button" class="trace-nav__btn" data-act="help" aria-label="Help and keyboard shortcuts" title="Help" aria-expanded="false">${svg('help')}</button>
    <div class="trace-nav__account" id="tn-account">
      <button type="button" class="trace-nav__avatar" data-act="account" aria-label="Your account" aria-expanded="false"><span class="trace-nav__ini">T</span></button>
    </div>
  </div>`;
  if (root.tagName === 'MAIN' && root.classList.contains('dwp') && root.parentElement === document.body) root.before(nav); else root.prepend(nav);
  wire(nav);
  hydrate(nav, active);
  return nav;
}

/* fill the two menus that need the server; the bar is already usable before this resolves */
async function hydrate(nav, active) {
  const { me, people } = await identity();
  const acct = nav.querySelector('#tn-account');
  const named = !!(me && (me.name || me.email));
  const name = named ? (me.name || me.email) : 'Your account';
  acct.innerHTML = `
    <button type="button" class="trace-nav__avatar" data-act="account" aria-label="${esc(name)}: account menu" aria-expanded="false" title="${esc(name)}">
      <span class="trace-nav__ini">${esc(named ? ini(me.name || me.email) : 'T')}</span>
    </button>
    <div class="trace-nav__panel" id="tn-account-panel" hidden role="menu" aria-label="Account">
      <p class="trace-nav__who"><b>${esc(name)}</b><span>${esc(me && me.email ? me.email : 'Signed in to Trace')}</span></p>
      <a role="menuitem" href="/settings/">${svg('settings')}<span>Settings</span></a>
      <p class="trace-nav__label">Your data</p>
      ${HOUSE.map(k => `<a role="menuitem" href="${BY[k][2]}" class="${active === k ? 'is-active' : ''}">${svg(k === 'points' ? 'points' : k === 'notes' ? 'notes' : 'data')}<span>${esc(BY[k][1])}</span></a>`).join('')}
      <p class="trace-nav__label">Appear</p>
      <button role="menuitem" type="button" data-act="theme">${svg(themeInfo().icon)}<span data-theme-text>Theme: ${themeInfo().label}</span></button>
      <div class="trace-nav__divider" role="separator"></div>
      <button role="menuitem" type="button" data-act="signout">${svg('logout')}<span>Sign out</span></button>
    </div>`;

  if (PEOPLE_FILTERING && people.length > 1) {
    const cur = who();
    const box = nav.querySelector('#tn-people');
    box.hidden = false;
    box.innerHTML = `
      <button type="button" class="trace-nav__person" data-act="people" aria-expanded="false" aria-label="Whose history to show">
        <span class="trace-nav__face" aria-hidden="true">${cur ? esc(ini((people.find(p => String(p.id) === cur) || {}).name)) : svg('people', 'trace-nav__faceicon')}</span>
        <span class="trace-nav__pname">${esc(cur ? ((people.find(p => String(p.id) === cur) || {}).name || 'Everyone') : 'Everyone')}</span>
        ${svg('chevron', 'trace-nav__chev')}
      </button>
      <div class="trace-nav__panel trace-nav__panel--right" hidden role="menu" aria-label="Whose history">
        <button role="menuitemradio" type="button" data-who="" aria-checked="${cur === ''}">${svg('people')}<span>Everyone</span></button>
        ${people.map(p => `<button role="menuitemradio" type="button" data-who="${esc(p.id)}" aria-checked="${cur === String(p.id)}">
          <span class="trace-nav__face trace-nav__face--sm" aria-hidden="true">${esc(ini(p.name))}</span><span>${esc(p.name)}</span></button>`).join('')}
      </div>`;
  }
}

function closeAll(except) {
  document.querySelectorAll('.trace-nav__panel').forEach(n => {
    if (n === except || n.hidden) return;
    n.hidden = true;
    const b = n.previousElementSibling; if (b) b.setAttribute('aria-expanded', 'false');
  });
}
function toggle(panel, btn) {
  const open = panel.hidden; closeAll(panel);
  panel.hidden = !open; btn.setAttribute('aria-expanded', String(open));
}
function wire(nav) {
  nav.addEventListener('click', e => {
    const b = e.target.closest('[data-act]'); if (!b) return;
    const act = b.dataset.act;
    if (act === 'theme' && window.Shell && Shell.cycle) Shell.cycle();
    if (act === 'help') { const p = nav.querySelector('#tn-help-panel'); if (p) toggle(p, b); else openHelp(b); }
    if (act === 'menu') { openDrawer(nav); }
    if (act === 'account') { const p = nav.querySelector('#tn-account-panel'); if (p) toggle(p, b); }
    if (act === 'people') { const p = b.parentElement.querySelector('.trace-nav__panel'); if (p) toggle(p, b); }
    if (act === 'signout') {
      fetch('/api/auth/logout', { method: 'POST', headers: { 'X-Trace': '1', 'Content-Type': 'application/json' }, body: '{}' })
        .finally(() => { location.href = '/login/'; });
    }
    const w = e.target.closest('[data-who]'); if (w) {
      try { const v = w.dataset.who; if (v) localStorage.setItem(VIEWER_KEY, v); else localStorage.removeItem(VIEWER_KEY); } catch (err) {}
      location.reload();
    }
  });
  nav.addEventListener('keydown', e => {
    if (e.key !== 'Escape') return;
    const p = nav.querySelector('.trace-nav__panel:not([hidden])'); if (!p) return;
    const b = p.previousElementSibling; p.hidden = true; if (b) { b.setAttribute('aria-expanded', 'false'); b.focus(); }
    e.stopPropagation();
  });
  document.addEventListener('pointerdown', e => { if (!e.target.closest('.trace-nav')) closeAll(); });
  document.addEventListener('themechange', () => {
    const th = themeInfo();
    nav.querySelectorAll('[data-act=theme]').forEach(b => {
      const s = b.querySelector('svg'); if (s) s.outerHTML = svg(th.icon);
      const t = b.querySelector('[data-theme-text]'); if (t) t.textContent = 'Theme: ' + th.label;
    });
  });
  addEventListener('keydown', e => {
    if (e.key === '?' && !/^(INPUT|TEXTAREA|SELECT)$/.test(document.activeElement.tagName)) { e.preventDefault(); openHelp(); }
  });
}

/* the phone menu: a sheet with the same links, grouped */
function openDrawer(nav) {
  let d = document.getElementById('trace-drawer');
  if (!d) {
    d = el('div', 'trace-drawer'); d.id = 'trace-drawer';
    d.innerHTML = `<div class="trace-drawer__scrim" data-close></div>
      <div class="trace-drawer__sheet" role="dialog" aria-modal="true" aria-label="Trace sections">
        <div class="trace-drawer__head"><a class="trace-nav__brand" href="/">${svg('logo', 'trace-nav__logo')}<span>Trace</span></a>
          <button type="button" class="trace-nav__btn" data-close aria-label="Close">${svg('close')}</button></div>
        <p class="trace-nav__label">Look</p>
        ${TOP.map(k => `<a class="trace-drawer__link" href="${BY[k][2]}">${esc(BY[k][1])}</a>`).join('')}
        <p class="trace-nav__label">Fix</p>
        ${WORK.map(k => `<a class="trace-drawer__link" href="${BY[k][2]}">${esc(BY[k][1])}</a>`).join('')}
        <p class="trace-nav__label">Your data</p>
        ${HOUSE.map(k => `<a class="trace-drawer__link" href="${BY[k][2]}">${esc(BY[k][1])}</a>`).join('')}
        <div class="trace-nav__divider"></div>
        <a class="trace-drawer__link" href="/settings/">Settings</a>
        <button type="button" class="trace-drawer__link" data-act="theme">${svg('auto')}<span data-theme-text>Theme: ${themeInfo().label}</span></button>
        <button type="button" class="trace-drawer__link" data-act="signout">Sign out</button>
      </div>`;
    document.body.append(d);
    d.addEventListener('click', e => {
      const b = e.target.closest('[data-act]');
      if (b && b.dataset.act === 'theme') { Shell && Shell.cycle && Shell.cycle(); return; }
      if (b && b.dataset.act === 'signout') { document.querySelector('.trace-nav [data-act=signout]').click(); return; }
      if (e.target.closest('[data-close]') || e.target.matches('.trace-drawer__link[href]')) close();
    });
    addEventListener('keydown', e => { if (e.key === 'Escape') close(); });
    function close() { d.classList.remove('is-open'); }
  }
  requestAnimationFrame(() => d.classList.add('is-open'));
  const b = nav.querySelector('[data-act=menu]'); if (b) b.setAttribute('aria-expanded', 'true');
  d.classList.add('is-open');
}

/* help: what the app is for, then the page's keys */
function openHelp() {
  let d = document.getElementById('trace-help');
  if (!d) {
    d = el('dialog', 'trace-help'); d.id = 'trace-help'; d.setAttribute('aria-labelledby', 'trace-help-t');
    document.body.append(d);
    d.addEventListener('click', e => { if (e.target === d || e.target.closest('[data-close]')) d.close(); });
  }
  d.innerHTML = `<div class="dlg__head"><h2 id="trace-help-t">Help</h2>
      <button type="button" class="icon-btn" data-close aria-label="Close"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round"><path d="M18 6 6 18M6 6l12 12"/></svg></button></div>
    <div class="dlg__body">
      <p class="trace-help__lede">Trace keeps the location history your phone records, works out where you stayed and how you got about, and draws it on your own map. Nothing leaves this server.</p>
      ${shortcuts ? `<div class="trace-help__keys"><h3>Keys on this page</h3>
        <dl>${shortcuts.map(([k, t]) => `<div><dt>${k.split(' ').map(x => `<kbd>${esc(x)}</kbd>`).join(' ')}</dt><dd>${esc(t)}</dd></div>`).join('')}</dl></div>` : ''}
      <p class="cap">Press <kbd>?</kbd> anywhere for this.</p>
    </div>`;
  d.showModal();
}
