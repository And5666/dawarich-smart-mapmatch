/* Trace adapter: the bare specifier "maplibre-gl" (import map in index.html) points here, so the vendored
   Dawarich modules use the same MapLibre build as the rest of the page (/maps/lib, v5 ES module; tests use v4 UMD). */
const m = await import('/lib/maplibre-gl.js').catch(() => null);
const L = (m && m.Map) ? m : (m && m.default && m.default.Map ? m.default : globalThis.maplibregl);
if (!L) throw new Error('maplibre-gl not available');
export const Marker = L.Marker;
export const Popup = L.Popup;
export const LngLatBounds = L.LngLatBounds;
export const NavigationControl = L.NavigationControl;
export const ScaleControl = L.ScaleControl;
export { L as default, L as lib };
export const MapGL = L.Map;
