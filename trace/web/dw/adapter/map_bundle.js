/* Trace adapter: everything that needs MapLibre, in one module so trace.js can load it in one try/catch.
   (trace.js still lists, navigates and summarises the day if this fails to load.) */
export { default as maplibregl, useLib } from './maplibre-gl.js';
export { DayLayers } from './layers.js';
export { ExtraLayers, withAlpha } from './extra_layers.js';
export { MoreLayers } from './more_layers.js';
export { DayReplay } from './replay.js';
export { autoDeclutter, byStay } from './declutter.js';
export { VisitPopup } from './visit_popup.js';
export { RangeStatistics } from 'maps_maplibre/components/range_statistics';
