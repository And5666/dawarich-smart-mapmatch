/* Trace top navigation: Dawarich's navbar (app/views/shared/_navbar.html.erb) for Trace's sections. Every Trace page:
     import { mountNav } from '/shell/nav.js'; mountNav('insights');
   It inserts a <nav class="trace-nav"> as the first child of the page's <main> (or <body>). Layout as Dawarich: start = brand + theme toggle, centre = Map, Trips, Insights,
   "My data" menu (Points, Places, Notes, Import / export), Map matcher (a tab right of My data), end = help menu + Settings. Below 1024 px the centre folds into
   Dawarich's mobile menu (hamburger dropdown on the left). Menus are <details> that close each other (Dawarich gives them
   one name="navbar-menu"), close on Escape and on a click outside. Own code; the stylesheet is nav.css (loaded here). */
export const SECTIONS = [
  ['map', 'Map', '/'],
  ['trips', 'Trips', '/trips/'],
  ['insights', 'Insights', '/insights/'],
  ['places', 'Places', '/places/'],
  ['points', 'Points', '/points/'],
  ['notes', 'Notes', '/notes/'],
  ['matcher', 'Map matcher', '/matcher/'],
  ['data', 'Import / export', '/data/'],
  ['settings', 'Settings', '/settings/'],
];
const TOP = ['map', 'trips', 'insights'];
const AFTER = ['matcher'];   // top-level tabs to the right of "My data"
const MY_DATA = ['points', 'places', 'notes', 'data'];
const ICON = {   // Lucide outlines, as Dawarich's icon helper draws them
  menu: '<path d="M4 6h16M4 12h8m-8 6h16"/>',
  logo: '<circle cx="6" cy="19" r="3"/><path d="M9 19h8.5a3.5 3.5 0 0 0 0-7h-11a3.5 3.5 0 0 1 0-7H15"/><circle cx="18" cy="5" r="3"/>',
  sun: '<circle cx="12" cy="12" r="4"/><path d="M12 2v2M12 20v2M4.93 4.93l1.41 1.41M17.66 17.66l1.41 1.41M2 12h2M20 12h2M6.34 17.66l-1.41 1.41M19.07 4.93l-1.41 1.41"/>',
  moon: '<path d="M12 3a6 6 0 0 0 9 9 9 9 0 1 1-9-9Z"/>',
  auto: '<circle cx="12" cy="12" r="9"/><path d="M12 3a9 9 0 0 1 0 18z" fill="currentColor"/>',
  help: '<path d="M7.9 20A9 9 0 1 0 4 16.1L2 22Z"/><path d="M9.09 9a3 3 0 0 1 5.83 1c0 2-3 3-3 3"/><path d="M12 17h.01"/>',
  settings: '<path d="M9.671 4.136a2.34 2.34 0 0 1 4.659 0 2.34 2.34 0 0 0 3.319 1.915 2.34 2.34 0 0 1 2.33 4.033 2.34 2.34 0 0 0 0 3.831 2.34 2.34 0 0 1-2.33 4.033 2.34 2.34 0 0 0-3.319 1.915 2.34 2.34 0 0 1-4.659 0 2.34 2.34 0 0 0-3.32-1.915 2.34 2.34 0 0 1-2.33-4.033 2.34 2.34 0 0 0 0-3.831A2.34 2.34 0 0 1 6.35 6.051a2.34 2.34 0 0 0 3.319-1.915"/><circle cx="12" cy="12" r="3"/>',
  chevron: '<path d="m6 9 6 6 6-6"/>',
  keyboard: '<path d="M10 8h.01M12 12h.01M14 8h.01M16 12h.01M18 8h.01M6 8h.01M7 16h10M8 12h.01"/><rect width="20" height="16" x="2" y="4" rx="2"/>',
  info: '<circle cx="12" cy="12" r="10"/><path d="M12 16v-4M12 8h.01"/>',
  logout: '<path d="M9 21H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h4"/><path d="m16 17 5-5-5-5"/><path d="M21 12H9"/>',
};
const svg = (n, cls = 'trace-nav__icon') => `<svg class="${cls}" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${ICON[n]}</svg>`;
const BY = Object.fromEntries(SECTIONS.map(s => [s[0], s]));
const el = (tag, cls, html) => { const e = document.createElement(tag); if (cls) e.className = cls; if (html != null) e.innerHTML = html; return e; };
const esc = s => String(s).replace(/[&<>"]/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' })[c]);

let shortcuts = null;   // [[keys, what], ...] set by the page that has keys (the map)
export function setShortcuts(list) { shortcuts = list; document.querySelectorAll('.trace-nav [data-act=keys]').forEach(b => { b.closest('li').hidden = !list; }); }

function ensureCss() {
  if (document.querySelector('link[data-trace-nav]')) return;
  const href = new URL('./nav.css', import.meta.url).href;
  if ([...document.querySelectorAll('link[rel=stylesheet]')].some(l => l.href === href)) return;
  const l = document.createElement('link'); l.rel = 'stylesheet'; l.href = href; l.dataset.traceNav = ''; document.head.append(l);
}
function link(key, active, cls = '') {
  const [, label, href] = BY[key];
  return `<a href="${href}" data-section="${key}" class="${cls}${key === active ? ' is-active' : ''}"${key === active ? ' aria-current="page"' : ''}>${esc(label)}</a>`;
}
function themeInfo() {
  const mode = window.Shell && Shell.mode ? Shell.mode() : 'auto';
  return { mode, icon: mode === 'dark' ? 'moon' : mode === 'light' ? 'sun' : 'auto', label: 'Theme: ' + mode.charAt(0).toUpperCase() + mode.slice(1) };
}

export function mountNav(active, root = document.querySelector('main') || document.body) {
  ensureCss();
  const old = document.querySelector('nav.trace-nav'); if (old) old.remove();
  const nav = el('nav', 'trace-nav');
  nav.setAttribute('aria-label', 'Trace sections');
  const inData = MY_DATA.includes(active);
  const th = themeInfo();
  nav.innerHTML = `
  <div class="trace-nav__start">
    <details class="trace-nav__menu trace-nav__mobile" data-menu>
      <summary class="trace-nav__btn" aria-label="Open the navigation menu" aria-expanded="false">${svg('menu')}</summary>
      <ul class="trace-nav__dropdown trace-nav__dropdown--left" role="list">
        ${TOP.map(k => `<li>${link(k, active)}</li>`).join('')}
        <li class="trace-nav__label">My data</li>
        ${MY_DATA.map(k => `<li>${link(k, active, 'trace-nav__sub')}</li>`).join('')}
        ${AFTER.map(k => `<li>${link(k, active)}</li>`).join('')}
        <li class="trace-nav__divider" role="separator"></li>
        <li>${link('settings', active)}</li>
        <li><button type="button" data-act="theme">${svg(th.icon)}<span data-theme-text>${th.label}</span></button></li>
        <li ${shortcuts ? '' : 'hidden'}><button type="button" data-act="keys">${svg('keyboard')}<span>Keyboard shortcuts</span></button></li>
      </ul>
    </details>
    <a class="trace-nav__brand" href="/" aria-label="Trace: map">${svg('logo', 'trace-nav__logo')}<span>Trace</span></a>
    <button type="button" class="trace-nav__btn trace-nav__theme" data-act="theme" aria-label="${th.label}" title="${th.label}">${svg(th.icon)}</button>
  </div>
  <div class="trace-nav__center">
    <ul class="trace-nav__links" role="list">
      ${TOP.map(k => `<li>${link(k, active)}</li>`).join('')}
      <li>
        <details class="trace-nav__menu" data-menu>
          <summary class="${inData ? 'is-active' : ''}" aria-expanded="false">My data${svg('chevron', 'trace-nav__chev')}</summary>
          <ul class="trace-nav__dropdown" role="list">${MY_DATA.map(k => `<li>${link(k, active)}</li>`).join('')}</ul>
        </details>
      </li>
      ${AFTER.map(k => `<li>${link(k, active)}</li>`).join('')}
    </ul>
  </div>
  <div class="trace-nav__end">
    <details class="trace-nav__menu" data-menu>
      <summary class="trace-nav__btn" aria-label="Help" title="Help" aria-expanded="false">${svg('help')}</summary>
      <ul class="trace-nav__dropdown trace-nav__dropdown--right" role="list">
        <li ${shortcuts ? '' : 'hidden'}><button type="button" data-act="keys">${svg('keyboard')}<span>Keyboard shortcuts</span></button></li>
        <li><a href="/settings/#about">${svg('info')}<span>About Trace</span></a></li>
        <li><button type="button" data-act="signout">${svg('logout')}<span>Sign out</span></button></li>
      </ul>
    </details>
    <a href="/settings/" data-section="settings" class="trace-nav__btn${active === 'settings' ? ' is-active' : ''}" aria-label="Settings" title="Settings"${active === 'settings' ? ' aria-current="page"' : ''}>${svg('settings')}</a>
  </div>`;
  // a page's <main> is a centred column with side gutters: the bar goes above it, full width, as on the map and Settings
  if (root.tagName === 'MAIN' && root.classList.contains('dwp') && root.parentElement === document.body) root.before(nav); else root.prepend(nav);
  wire(nav);
  return nav;
}

function closeAll(except) { document.querySelectorAll('.trace-nav details[data-menu][open]').forEach(d => { if (d !== except && !d.contains(except)) d.open = false; }); }
function wire(nav) {
  nav.querySelectorAll('details[data-menu]').forEach(d => d.addEventListener('toggle', () => {
    d.querySelector(':scope > summary').setAttribute('aria-expanded', String(d.open));
    if (d.open) closeAll(d);
  }));
  nav.addEventListener('click', e => {
    const b = e.target.closest('[data-act]'); if (!b) return;
    if (b.dataset.act === 'theme' && window.Shell && Shell.cycle) { Shell.cycle(); }
    if (b.dataset.act === 'keys') { closeAll(); openKeys(); }
    if (b.dataset.act === 'signout') {
      fetch('/api/auth/logout', { method: 'POST', headers: { 'X-Trace': '1', 'Content-Type': 'application/json' }, body: '{}' })
        .finally(() => { location.href = '/login/'; });
    }
  });
  document.addEventListener('pointerdown', e => { if (!e.target.closest('.trace-nav details[data-menu]')) closeAll(); });
  document.addEventListener('keydown', e => {
    if (e.key !== 'Escape') return;
    const o = nav.querySelector('details[data-menu][open]'); if (!o) return;
    e.stopImmediatePropagation(); o.open = false; o.querySelector('summary').focus();
  }, true);
  document.addEventListener('themechange', () => {
    const th = themeInfo();
    nav.querySelectorAll('[data-act=theme]').forEach(b => {
      const s = b.querySelector('svg'); if (s) s.outerHTML = svg(th.icon);
      if (b.classList.contains('trace-nav__theme')) { b.setAttribute('aria-label', th.label); b.title = th.label; }
    });
    nav.querySelectorAll('[data-theme-text]').forEach(n => { n.textContent = th.label; });
  });
}

/* Dawarich's keyboard shortcuts dialog (app/views/map/_keyboard_shortcuts), filled by the page */
function openKeys() {
  if (!shortcuts) return;
  let d = document.getElementById('trace-keys');
  if (!d) {
    d = el('dialog', 'trace-keys'); d.id = 'trace-keys'; d.setAttribute('aria-labelledby', 'trace-keys-t');
    d.addEventListener('click', e => { if (e.target === d || e.target.closest('[data-close]')) d.close(); });
    document.body.append(d);
  }
  d.innerHTML = `<div class="trace-keys__box"><div class="trace-keys__head"><h2 id="trace-keys-t">Keyboard shortcuts</h2>
    <button type="button" class="trace-nav__btn" data-close aria-label="Close"><svg class="trace-nav__icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" aria-hidden="true"><path d="M18 6 6 18M6 6l12 12"/></svg></button></div>
    <dl>${shortcuts.map(([k, t]) => `<div><dt>${k.split(' ').map(x => `<kbd>${esc(x)}</kbd>`).join(' ')}</dt><dd>${esc(t)}</dd></div>`).join('')}</dl></div>`;
  d.showModal();
}
