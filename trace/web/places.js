/* Trace UI: the Places panel (step 4, read-only). Own code; the dots, labels and selection halo on the map are
   Dawarich's PlacesLayer (see dw/adapter/extra_layers.js). Data: /places = [{name, type: home|place|street, visits, minutes, first, last, lat, lon}]. */
import { ExtraLayers } from './dw/adapter/extra_layers.js';
import { TZ } from '/shell/config.js';
const h = (tag, cls, text) => { const e = document.createElement(tag); if (cls) e.className = cls; if (text != null) e.textContent = text; return e; };
const fmtMin = m => { m = Math.round(m); if (m < 60) return m + ' min'; const hh = Math.floor(m / 60), r = m % 60; if (hh >= 48) return Math.round(hh / 24 * 10) / 10 + ' days'; return r ? hh + ' h ' + r + ' min' : hh + ' h'; };
const fmtC = m => { m = Math.round(m); if (m < 60) return m + 'm'; const hh = Math.floor(m / 60), r = m % 60; if (hh >= 48) return Math.round(hh / 24 * 10) / 10 + 'd'; return r ? hh + 'h ' + r + 'm' : hh + 'h'; };
const fmtDay = (iso, year = true) => iso ? new Date(iso).toLocaleDateString('en-GB', { weekday: 'short', day: 'numeric', month: 'short', ...(year ? { year: 'numeric' } : {}), timeZone: TZ }) : '–';
const fmtAgo = iso => { if (!iso) return ''; const d = Math.floor((Date.now() - Date.parse(iso)) / 864e5); return d <= 0 ? 'today' : d === 1 ? 'yesterday' : d < 60 ? d + ' days ago' : fmtDay(iso); };
const cap = n => n ? n.charAt(0).toUpperCase() + n.slice(1) : 'Unnamed place';
const ICON = { home: '<path d="M3 11l9-7 9 7"/><path d="M5 9.5V20h14V9.5"/><path d="M10 20v-6h4v6"/>', pin: '<path d="M12 21s-6.5-5.6-6.5-11a6.5 6.5 0 0 1 13 0c0 5.4-6.5 11-6.5 11z"/><circle cx="12" cy="10" r="2.2"/>',
  street: '<path d="M5 19L9 5M19 19L15 5M12 6v2M12 11v2M12 16v2"/>', search: '<circle cx="11" cy="11" r="6"/><path d="M20 20l-4.2-4.2"/>', x: '<path d="M6 6l12 12M18 6L6 18"/>' };
const svg = n => '<svg viewBox="0 0 24 24" aria-hidden="true">' + ICON[n] + '</svg>';
const SORTS = { visits: ['Most visited', (a, b) => b.visits - a.visits || b.minutes - a.minutes], time: ['Most time', (a, b) => b.minutes - a.minutes],
  recent: ['Recent', (a, b) => Date.parse(b.last || 0) - Date.parse(a.last || 0)] };

export class PlacesPanel {
  /* o: {head, list, client, onSelect(place|null), onList(list)} */
  constructor(o) {
    Object.assign(this, o); this.all = null; this.q = ''; this.sort = 'visits'; this.selKey = null; this.card = null; this.failed = false;
    const sw = h('label', 'psearch'); sw.innerHTML = svg('search'); this.inp = h('input'); this.inp.type = 'search'; this.inp.placeholder = 'Search places'; this.inp.setAttribute('aria-label', 'Search places'); this.inp.autocomplete = 'off';
    sw.append(this.inp);
    this.sortRow = h('div', 'psort'); this.sortRow.setAttribute('role', 'group'); this.sortRow.setAttribute('aria-label', 'Sort places');
    for (const [k, [lab]] of Object.entries(SORTS)) { const b = h('button', 'chip-btn tog sm', lab); b.type = 'button'; b.dataset.sort = k; b.setAttribute('aria-pressed', String(k === this.sort)); this.sortRow.append(b); }
    this.count = h('div', 'pcount');
    this.head.replaceChildren(sw, this.sortRow, this.count);
    this.inp.addEventListener('input', () => { this.q = this.inp.value.trim().toLowerCase(); this.render(); });
    this.sortRow.addEventListener('click', e => { const b = e.target.closest('button'); if (!b) return; this.sort = b.dataset.sort; this.sortRow.querySelectorAll('button').forEach(x => x.setAttribute('aria-pressed', String(x === b))); this.render(); });
  }
  async load() {
    if (this.all) return this.render();
    this.list.replaceChildren(); const s = h('div', 'skel'); s.style.cssText = 'height:58px;margin:6px 0'; this.list.append(s);
    const d = await this.client.fetchPlaces();
    this.failed = !d || !Array.isArray(d.places);
    this.all = this.failed ? [] : d.places.filter(p => isFinite(p.lat) && isFinite(p.lon)).map(p => ({ ...p, key: ExtraLayers.key(p) }));
    this.onList && this.onList(this.all);
    this.render();
  }
  find(key) { return (this.all || []).find(p => p.key === key) || null; }
  filtered() {
    const q = this.q; let l = this.all || [];
    if (q) l = l.filter(p => (p.name || '').toLowerCase().includes(q));
    return [...l].sort(SORTS[this.sort][1]);
  }
  select(p, { fly = true } = {}) {
    this.selKey = p ? p.key : null; this.card = p;
    this.render();
    this.onSelect && this.onSelect(p, { fly });
    if (this.list.parentElement) this.list.parentElement.scrollTop = 0;   // the card sits at the top of the list
  }
  render() {
    const l = this.filtered();
    this.count.textContent = this.failed ? 'Places are not available right now.' : (l.length + (l.length === 1 ? ' place' : ' places')) + (this.q ? ' match' + (l.length === 1 ? 'es' : '') : '');
    this.list.replaceChildren();
    if (this.card) this.list.append(this.cardEl(this.card));
    if (!l.length) { const m = h('li', 'dayempty', this.failed ? 'Try again in a moment.' : this.q ? 'No place has that name.' : 'No places yet.'); this.list.append(m); return; }
    for (const p of l) {
      const li = h('li', 'it place' + (p.key === this.selKey ? ' sel' : '')); li.dataset.key = p.key;
      const b = h('button', 'row'); b.type = 'button';
      const ico = h('span', 'ico'); ico.innerHTML = svg(p.type === 'home' ? 'home' : p.type === 'street' ? 'street' : 'pin');
      const body = h('span', 'body'), t1 = h('span', 't1'), nm = h('span', 'nm', cap(p.name)), dur = h('span', 'dur', p.visits + (p.visits === 1 ? ' visit' : ' visits'));
      t1.append(nm, dur); body.append(t1, h('span', 't2', fmtMin(p.minutes) + ' · last ' + fmtAgo(p.last)));
      b.append(ico, body); b.setAttribute('aria-label', cap(p.name) + ', ' + p.visits + ' visits, ' + fmtMin(p.minutes));
      b.addEventListener('click', () => this.select(p.key === this.selKey ? null : p));
      li.append(b); this.list.append(li);
    }
  }
  /* the visit card: visits, total time, first and last visit */
  cardEl(p) {
    const li = h('li', 'pcard'); li.setAttribute('role', 'group'); li.setAttribute('aria-label', 'Place details');
    const top = h('div', 'pc-top'); const ico = h('span', 'ico'); ico.innerHTML = svg(p.type === 'home' ? 'home' : p.type === 'street' ? 'street' : 'pin');
    const tt = h('div', 'pc-title'); tt.append(h('b', null, cap(p.name)), h('span', null, p.type === 'home' ? 'Home' : p.type === 'street' ? 'Unnamed stop, named after its street' : 'Saved place'));
    const x = h('button', 'ib sm'); x.type = 'button'; x.innerHTML = svg('x'); x.setAttribute('aria-label', 'Close place details'); x.addEventListener('click', () => this.select(null));
    top.append(ico, tt, x);
    const st = h('div', 'pc-stats');
    const mk = (v, l) => { const d = h('div', 'stat'); d.append(h('b', null, v), h('span', null, l)); return d; };
    st.append(mk(String(p.visits), p.visits === 1 ? 'Visit' : 'Visits'), mk(fmtC(p.minutes), 'Total time'), mk(p.visits ? fmtC(p.minutes / p.visits) : '–', 'Per visit'));
    const dl = h('dl', 'pc-dates'); for (const [k, v] of [['First visit', fmtDay(p.first)], ['Last visit', fmtDay(p.last)]]) { const r = h('div'); r.append(h('dt', null, k), h('dd', null, v)); dl.append(r); }
    li.append(top, st, dl); return li;
  }
}
