/* Trace adapter: runs Dawarich's ReplayPanel (vendored, unchanged except the photos stub) on Trace's own panel markup.
   Upstream binds the panel to Stimulus "targets" (this.c.hasReplayScrubberTarget / replayScrubberTarget ...). A Proxy
   answers those from elements marked data-target="..." inside #replay, so replay_panel.js and its mixins stay as upstream.
   The day's points come from TraceClient.replayPoints (matched line + L1 fixes), not from /api/v1/points. */
import { ReplayPanel } from 'maps_maplibre/managers/replay_panel';
import { TZ } from './trace_client.js';

export class DayReplay {
  /* opts: map, root (#replay), toggleBtn, getMarkerLayer(), getPoints() -> points[], getDay() -> 'YYYY-MM-DD',
     onPlayhead(point|null), onPlayState(bool), onOpenChange(bool) */
  constructor(opts) {
    this.o = opts; this.root = opts.root; this.panel = null; this.open = false; this.wired = false;
    const find = name => { const k = name[0].toLowerCase() + name.slice(1); return this.root.dataset.target === k ? this.root : this.root.querySelector(`[data-target="${k}"]`); };
    this.ctl = new Proxy({}, { get: (_, key) => {
      if (typeof key !== 'string') return undefined;
      let m = /^has(.+)Target$/.exec(key); if (m) return !!find(m[1]);
      m = /^(.+)Target$/.exec(key); if (m) return find(m[1]);
      return undefined; } });
    this.wire();
  }
  make() {
    return new ReplayPanel({
      controller: this.ctl, map: this.o.map, timezone: TZ,
      markerLayer: () => this.o.getMarkerLayer(),
      loadPoints: async () => this.o.getPoints(),
      initialDay: () => this.o.getDay(),
      onDaySync: () => {},
      highlightPoint: p => this.o.onPlayhead && this.o.onPlayhead(p),
      clearHighlight: () => this.o.onPlayhead && this.o.onPlayhead(null),
      onPlayStateChange: on => this.o.onPlayState && this.o.onPlayState(on),
      distanceUnit: () => (this.o.unit ? this.o.unit() : 'km'),   // Settings > Units
    });
  }
  get hasPoints() { return this.o.getPoints().length > 0; }
  get playing() { return !!(this.panel && this.panel.isPlaying); }
  wire() {
    if (this.wired) return; this.wired = true;
    const on = (name, ev, fn) => { const e = this.root.querySelector(`[data-target="${name}"]`); if (e) e.addEventListener(ev, fn); };
    on('replayPlayButton', 'click', () => this.panel && this.panel.togglePlayback());
    on('replayFollowButton', 'click', () => this.panel && this.panel.recenterFollow());
    on('replaySpeedSlider', 'input', e => this.panel && this.panel.speedChange(e));
    on('replayScrubber', 'input', e => this.panel && this.panel.scrubberHover(e));
    on('replayClose', 'click', () => this.close());
  }
  setOpen(v) {
    this.open = v; this.root.classList.toggle('hidden', !v);
    if (this.o.toggleBtn) this.o.toggleBtn.setAttribute('aria-pressed', String(v));
    this.o.onOpenChange && this.o.onOpenChange(v);
  }
  /* open the panel; atMs puts the playhead at that moment (inside the day) */
  async show(atMs) {
    if (!this.hasPoints) return false;
    if (!this.panel) this.panel = this.make();
    await this.panel.ensureOpen();
    if (!this.panel.manager || !this.panel.manager.hasData()) return false;
    this.setOpen(true);
    if (!this.speedSet) { this.speedSet = true; const s = this.root.querySelector('[data-target="replaySpeedSlider"]'); if (s) { s.value = 3; this.panel.speedChange({ target: s }); } }
    if (atMs != null) this.panel.setMinute(this.panel.manager.minuteOfDay(new Date(atMs)));
    return true;
  }
  close() {
    if (this.panel) { this.panel.stopPlayback(); this.panel.clearMarker(); this.panel.clearHighlight(); }
    this.setOpen(false);
  }
  async toggle(atMs) { if (this.open) this.close(); else await this.show(atMs); }
  setMinuteAt(ms) { if (this.open && this.panel && this.panel.manager) { this.panel.stopPlayback(); this.panel.setMinute(this.panel.manager.minuteOfDay(new Date(ms))); } }
  togglePlay() { if (this.open && this.panel) this.panel.togglePlayback(); }
  /* a different day (or fresh data) arrived: drop the old panel state, keep the panel open if it was */
  async refresh() {
    const was = this.open;
    if (this.panel) { this.panel.destroy(); this.panel = null; }
    if (this.o.onPlayhead) this.o.onPlayhead(null);
    this.speedSet = false;
    if (!was) return;
    if (!(await this.show())) this.setOpen(false);
  }
  /* the map style was rebuilt (theme change): upstream marker layer instance is new */
  remount() { if (this.panel) this.panel.clearMarker(); }
}
