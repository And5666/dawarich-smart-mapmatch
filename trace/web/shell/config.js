/* Server settings every page needs before it renders (time zone, basemap). Imported by the page modules; the top-level
   await means nothing renders before it is known. A 401 means "sign in first": go to the sign-in page and come back. */
async function load() {
  let r;
  try { r = await fetch('/api/config', { headers: { Accept: 'application/json' } }); } catch (e) { return {}; }
  if (r.status === 401) {
    location.replace('/login/?next=' + encodeURIComponent(location.pathname + location.search + location.hash));
    await new Promise(() => {});            // never resolves: the page is leaving
  }
  if (r.status === 503) {                   // auth not configured: say so instead of a blank app
    const j = await r.json().catch(() => ({}));
    document.addEventListener('DOMContentLoaded', () => {
      document.body.insertAdjacentHTML('afterbegin', '<p class="setup-note" role="alert">' +
        (j.error || 'Server not configured') + '. See the README.</p>');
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
