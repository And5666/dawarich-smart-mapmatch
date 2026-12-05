/* Trace adapter: the bare specifier "maplibre-gl" (import map in index.html) points here, so the vendored
   Dawarich modules use the same MapLibre build as the rest of the page (/maps/lib, v5 ES module; tests use v4 UMD).
   Without WebGL it is the 2D stand-in instead (/shell/maplib.js); useLib() switches to it when MapLibre loaded but
   could not start (the exports are live bindings, so the modules that imported Marker / Popup follow). */
import { hasWebGL, load2D } from '/shell/maplib.js';
let L;
if (hasWebGL()) {
  const m = await import('/lib/maplibre-gl.js').catch(() => null);
  L = (m && m.Map) ? m : (m && m.default && m.default.Map ? m.default : globalThis.maplibregl);
} else L = await load2D();
if (!L) throw new Error('maplibre-gl not available');
export let Marker = L.Marker;
export let Popup = L.Popup;
export let LngLatBounds = L.LngLatBounds;
export let NavigationControl = L.NavigationControl;
export let ScaleControl = L.ScaleControl;
export { L as default, L as lib };
export let MapGL = L.Map;
export function useLib(x) { L = x; Marker = x.Marker; Popup = x.Popup; LngLatBounds = x.LngLatBounds; NavigationControl = x.NavigationControl; ScaleControl = x.ScaleControl; MapGL = x.Map; }
