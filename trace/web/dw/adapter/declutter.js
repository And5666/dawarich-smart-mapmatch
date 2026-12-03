/* Trace's own code (not Dawarich): keep HTML map labels from piling on top of each other.

   Dawarich's HtmlLabelManager draws one HTML label per visit/place with no collision handling, so at fit zoom
   one stay label sat on top of another and labels ran off the map edge. After every
   map move this shows labels in priority order (longest stay first, then most visits) and hides any label whose box
   would overlap one already shown, or that falls outside the visible map. It only touches `visibility`, so the
   manager's own `display` filter (layer on/off, dimming) keeps working; a hidden label comes back as soon as there is
   room again. The visit dots themselves are never hidden. */

const PAD = 3;   // px of air between two labels

function boxes(managers) {
  const out = [];
  for (const { mgr, prio } of managers) {
    if (!mgr || !mgr.markers) continue;
    for (const marker of mgr.markers.values()) {
      const el = marker.getElement();
      if (!el || el.style.display === 'none') continue;
      out.push({ el, p: prio(marker._feature || {}) });
    }
  }
  return out.sort((a, b) => b.p - a.p);
}

/* covered: elements on top of the map (the phone's bottom sheet, the button cluster, the zoom buttons): a label under
   them can't be read, so it counts as off the map and doesn't block one that can. */
export function declutter(map, managers, covered = []) {
  const view = map.getContainer().getBoundingClientRect();
  const under = covered.map(e => e && e.getBoundingClientRect()).filter(r => r && r.width && r.height);
  const shown = [];
  const list = boxes(managers);
  for (const b of list) b.el.style.visibility = '';            // measure everything in its real place first
  for (const b of list) {
    const r = b.el.getBoundingClientRect();
    if (!r.width) continue;
    const off = r.left < view.left || r.right > view.right || r.top < view.top || r.bottom > view.bottom ||
      under.some(u => r.left < u.right && r.right > u.left && r.top < u.bottom && r.bottom > u.top);
    const hit = shown.some(s => r.left < s.right + PAD && r.right + PAD > s.left && r.top < s.bottom + PAD && r.bottom + PAD > s.top);
    if (off || hit) b.el.style.visibility = 'hidden';
    else shown.push(r);
  }
  return { shown: shown.length, hidden: list.length - shown.length };
}

/* Re-run after every move/zoom (one pass per animation frame) and whenever the labels are re-synced. */
export function autoDeclutter(map, getManagers, getCovered = () => []) {
  let queued = false;
  const run = () => { queued = false; declutter(map, getManagers(), getCovered()); };
  const queue = () => { if (!queued) { queued = true; requestAnimationFrame(run); } };
  map.on('move', queue);
  map.on('resize', queue);
  map.on('idle', queue);           // new data, labels re-synced, layers toggled
  queue();
  return { queue, off() { map.off('move', queue); map.off('resize', queue); map.off('idle', queue); } };
}

export const byStay = f => {
  const p = f.properties || f;
  return (+p.minutes || 0) * 1000 + (+p.count || +p.visits || 0);
};
