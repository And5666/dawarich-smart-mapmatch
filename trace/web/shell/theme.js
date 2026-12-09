/* Light / dark: follows the device unless the viewer picks one (kept in localStorage 'theme'). Load in <head>, not
   deferred, so the theme is set before the first paint. Pages use window.Shell.{mode, dark, cycle, set, token} and
   listen for the 'themechange' event. `?theme=light|dark|auto` sets it too, so a link can carry its own theme
   (screenshots and shared links use this); it is remembered like a click. */
(function () {
  var root = document.documentElement, KEY = 'theme';
  function saved() { try { var v = localStorage.getItem(KEY); return v === 'light' || v === 'dark' ? v : 'auto'; } catch (e) { return 'auto'; } }
  try {
    var q = new URLSearchParams(location.search).get('theme');
    if (q === 'light' || q === 'dark' || q === 'auto') localStorage.setItem(KEY, q);
  } catch (e) {}
  function isDark() { var a = root.getAttribute('data-theme'); return a ? a === 'dark' : matchMedia('(prefers-color-scheme: dark)').matches; }
  function apply(mode, quiet) {
    if (mode === 'auto') root.removeAttribute('data-theme'); else root.setAttribute('data-theme', mode);
    var m = document.querySelector('meta[name="theme-color"]');
    if (!m && document.head) { m = document.createElement('meta'); m.name = 'theme-color'; document.head.appendChild(m); }
    if (m) m.content = isDark() ? '#101214' : '#f5f7fa';
    if (!quiet) document.dispatchEvent(new CustomEvent('themechange', { detail: { mode: mode, dark: isDark() } }));
  }
  function set(next) {
    try { if (next === 'auto') localStorage.removeItem(KEY); else localStorage.setItem(KEY, next); } catch (e) {}
    apply(next);
  }
  function cycle() { set({ auto: 'light', light: 'dark', dark: 'auto' }[saved()]); }
  apply(saved(), true);
  matchMedia('(prefers-color-scheme: dark)').addEventListener('change', function () { if (saved() === 'auto') apply('auto'); });
  window.Shell = { mode: saved, dark: isDark, cycle: cycle, set: set,
    token: function (name) { return getComputedStyle(root).getPropertyValue(name).trim(); } };
})();
