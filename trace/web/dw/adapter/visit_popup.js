/* Trace adapter: shows Dawarich's VisitCard (adapted: name, date, time, duration) in a map popup for a stay. */
import { Popup } from 'maplibre-gl';
import { VisitCard } from 'maps_maplibre/components/visit_card';
import { formatTime } from 'i18n';
import { TZ } from './trace_client.js';

export class VisitPopup {
  constructor(map, { onClose } = {}) { this.map = map; this.popup = null; this.onClose = onClose; }
  /* group: {lat, lon, visits:[visit]}; visit: the selected one (Dawarich visit shape) */
  show(group, visit) {
    this.hide(true);
    const wrap = document.createElement('div');
    wrap.innerHTML = VisitCard.create(visit, { isSelected: true });
    const others = group.visits.filter(v => v !== visit);
    if (others.length) {
      const p = document.createElement('p'); p.className = 'vc-more';
      p.textContent = 'Also here: ' + others.map(v => formatTime(new Date(v.started_at), { timeZone: TZ })).join(', ');
      wrap.firstElementChild.append(p);
    }
    this.popup = new Popup({ closeButton: true, closeOnClick: false, offset: 16, maxWidth: '280px', className: 'trace-popup' })
      .setLngLat([group.lon, group.lat]).setDOMContent(wrap).addTo(this.map);
    this.popup.on('close', () => { if (!this._quiet && this.onClose) this.onClose(); });
  }
  hide(quiet = false) {
    if (!this.popup) return;
    this._quiet = quiet; const p = this.popup; this.popup = null; p.remove(); this._quiet = false;
  }
}
