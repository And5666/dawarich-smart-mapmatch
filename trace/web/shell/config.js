/* Server settings every page needs before it renders (time zone, basemap). Imported by the page modules; the top-level
   await means nothing renders before it is known. A 401 means "sign in first": go to the sign-in page and come back. */
async function load() {
  let r;
  try { r = await fetch('/api/config', { headers: { Accept: 'application/json' } }); } catch (e) { return {}; }
  if (r.status === 401 || r.status === 503) {
    /* signed out, or no account on this server yet: both are settled on the sign-in page */
    if (!location.pathname.startsWith('/login')) {
      location.replace('/login/?next=' + encodeURIComponent(location.pathname + location.search + location.hash));
      await new Promise(() => {});          // never resolves: the page is leaving
    }
    const j = await r.json().catch(() => ({}));
    document.addEventListener('DOMContentLoaded', () => {
      if (document.querySelector('.setup-note')) return;
      document.body.insertAdjacentHTML('afterbegin', '<p class="setup-note" role="alert">' +
        (j.error || 'This server has no account yet') + '.</p>');
    });
    return {};
  }
  return r.ok ? r.json() : {};
}
export const CFG = await load();
export const TZ = CFG.tz || Intl.DateTimeFormat().resolvedOptions().timeZone || 'UTC';
/* the basemap URL (PMTiles), absolute; '' when this server has none configured */
export const BASEMAP = CFG.basemap ? new URL(CFG.basemap, location.href).href : '';
window.TRACE_CONFIG = CFG;
