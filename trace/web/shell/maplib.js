/* Which map library a page draws with. Browsers with WebGL get MapLibre GL exactly as before; a browser without WebGL
   (or one where MapLibre fails to start) gets the 2D stand-in in /shell/map2d.js: the same offline PMTiles basemap drawn
   on a 2D canvas (Leaflet + protomaps-leaflet, loaded only then) and the page's own layers drawn from the same
   MapLibre-style layer definitions. Every page that makes a map goes through here (tests/test_nogl.py checks it).
     hasWebGL()          a real canvas getContext('webgl2' | 'webgl') check, once per page
     load2D()            the 2D library (a MapLibre-shaped object: Map, Marker, Popup, NavigationControl, ...)
     newMap(lib, opts)   new lib.Map(opts); when that throws (WebGL there but unusable) the same map in 2D
     libOf(map, lib)     the library that made the map (use its Marker / Popup / controls with it) */
let gl = null, p2d = null;

export function hasWebGL() {
  if (gl !== null) return gl;
  try {
    const c = document.createElement('canvas');
    const ctx = window.WebGLRenderingContext ? (c.getContext('webgl2') || c.getContext('webgl') || c.getContext('experimental-webgl')) : null;
    gl = !!ctx;
    if (ctx) { const x = ctx.getExtension('WEBGL_lose_context'); if (x) x.loseContext(); }   // the probe's context is not kept
  } catch (e) { gl = false; }
  return gl;
}

function script(src) {
  return new Promise((ok, fail) => {
    const s = document.createElement('script'); s.src = src; s.async = false;
    s.onload = () => ok(); s.onerror = () => fail(new Error('could not load ' + src));
    document.head.append(s);
  });
}

export function load2D() {
  if (!p2d) p2d = (async () => {
    if (!window.L || !window.L.GridLayer) await script('/lib/leaflet.js');
    if (!window.protomapsL) await script('/lib/protomaps-leaflet.js');
    const m = await import('/shell/map2d.js');
    return m.default;
  })();
  return p2d;
}

export async function newMap(lib, opts) {
  if (lib && !lib.is2D) {
    try { return new lib.Map(opts); }
    catch (e) { console.warn('WebGL map failed to start, drawing the map in 2D', e && e.message ? e.message : e); gl = false; }
  }
  const L2 = await load2D();
  return new L2.Map(opts);
}

export const libOf = (map, lib) => (map && map.is2D ? map.lib : lib);
