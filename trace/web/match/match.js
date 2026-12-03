/* Trace Match: what map matching does, and fixing a journey when it guessed wrong.

   This is the Trace home of the old mapmatch portal's editor: pick a stretch on the timeline and say what it
   was (or "leave these fixes as recorded"), keep or route each hole in the GPS, choose per-journey gap and
   detailed-GPS rules, undo the last edit or reset the journey, and compare the earlier matches. The top of the
   page is the portal's Match settings — which modes get snapped at all, and the defaults for gaps and detailed
   GPS — saved in Trace's settings and read by the matcher, plus buttons to re-match everything or only what is
   new. Every change is a match_edit row: the background job re-matches the journeys it touches, the map and
   the row here update when it has. */
import { mountNav } from '/shell/nav.js';
import { $, h, esc, icon, getJSON, postJSON, int, km, dur, plural, fmtDate, fmtTime, dayKeyOf, toast, MODE_LABEL, MODE_ICON, normMode } from '/insights/common.js';
import { EditorMap } from './map.js';

try { mountNav('match', $('#main')); } catch (e) { console.warn('nav', e); }

const MOVING = ['walk', 'cycle', 'drive', 'train'];
const MODE_COLOR = m => `var(--m-${m === 'stay' ? 'unknown' : m})`;
const CHOICES = [['walk', 'Walk'], ['cycle', 'Cycle'], ['drive', 'Drive'], ['train', 'Train'], ['stay', 'Stopped'], ['raw', 'Keep GPS']];
const STATUS = { ok: 'Matched', raw: 'As recorded', failed: 'Failed', pending: 'Not matched' };
const api = p => getJSON(p);
const view = $('#view');
const busy = b => view.setAttribute('aria-busy', String(b));
const sleep = ms => new Promise(r => setTimeout(r, ms));
const iso = ms => new Date(ms).toISOString();

const S = {
  saved: null, form: null, list: [], total: 0, offset: 0, loading: false,
  filter: { start: daysAgo(30), end: today(), status: 'all' },
  rematchTimer: null,
};

function today() { return dayKeyOf(Date.now()); }
function daysAgo(n) { return dayKeyOf(Date.now() - n * 86400000); }
function settingsOf(s) {
  return {
    match_modes: Array.isArray(s && s.match_modes) ? s.match_modes.filter(m => MOVING.includes(m)) : MOVING.slice(),
    detailed: s && s.match_detailed === 'snap' ? 'snap' : 'keep',
    strength: s && s.match_strength === 'strict' ? 'strict' : 'fill',
  };
}
const same = (a, b) => JSON.stringify(a) === JSON.stringify(b);
const dirty = () => S.saved && !same(S.form, S.saved);
const modeChips = (modes, cls = '') => {
  const m = Object.entries(modes || {}).map(([k, v]) => [normMode(k), +v || 0]).filter(([k, v]) => k !== 'unknown' && v >= .05).sort((a, b) => b[1] - a[1]);
  return m.length ? '<div class="dw-chips ' + cls + '">' + m.map(([k, v]) => '<span class="dw-chip" style="--mc:var(--m-' + k + ')" title="' + MODE_LABEL[k] + '">' + icon(MODE_ICON[k]) + '<b>' + km(v) + '</b> km</span>').join('') + '</div>' : '';
};

/* ---------------------------------------------------------------- settings card */
function summary(f) {
  if (!f.match_modes.length) return 'Nothing is matched: every journey keeps its GPS exactly as recorded.';
  if (f.match_modes.length === MOVING.length) return 'Every walk, ride, drive and train journey is snapped to the map.';
  return 'Only ' + f.match_modes.map(m => MODE_LABEL[m].toLowerCase()).join(', ') + ' is snapped to the map; everything else keeps its GPS.';
}

function settingsCard() {
  const c = h('section', 'mm-card');
  c.innerHTML = '<header class="mm-card__hd"><h2>What gets snapped to the map</h2><p id="mm-sum">' + esc(summary(S.form)) + '</p></header>' +
    '<div class="mm-modes" role="group" aria-label="Modes to snap to the map">' + MOVING.map(m =>
      '<label class="mm-mode" style="--mc:' + MODE_COLOR(m) + '"><input type="checkbox" value="' + m + '"' + (S.form.match_modes.includes(m) ? ' checked' : '') + '>' +
      icon(MODE_ICON[m]) + '<span>' + MODE_LABEL[m] + '</span><em>' + (S.form.match_modes.includes(m) ? 'Snapped' : 'GPS kept') + '</em></label>').join('') + '</div>' +
    '<div class="mm-presets"><span class="mm-hint">Quick picks</span>' + [['Everything', MOVING], ['Bikes only', ['cycle']], ['Cars only', ['drive']], ['Walks only', ['walk']], ['Nothing', []]]
      .map(([label, ms]) => '<button type="button" class="btn sm" data-preset="' + label + '">' + label + '</button>').join('') + '</div>' +
    '<div class="mm-fields">' +
      '<label>Detailed GPS<select id="mm-detailed"><option value="keep">Leave it as recorded</option><option value="snap">Snap it to the map too</option></select></label>' +
      '<label>Gaps in the GPS<select id="mm-strength"><option value="fill">Route across the gap</option><option value="strict">Draw a straight line</option></select></label>' +
    '</div>' +
    '<p class="mm-help">A mode left off keeps its GPS point for point. A stretch you set by hand is matched anyway. Detailed GPS is a watch or bike computer recording: usually better than any map.</p>' +
    '<div class="mm-actions"><button type="button" class="btn primary" id="mm-save">Save</button><span class="mm-dirty" id="mm-dirty" role="status"></span></div>' +
    '<hr class="mm-rule">' +
    '<div class="mm-actions"><button type="button" class="btn sm" id="mm-rematch">Match every journey again</button>' +
      '<button type="button" class="btn sm" id="mm-dirty-match">Match new journeys</button></div>' +
    '<p class="mm-progress" id="mm-progress" role="status"></p>';
  const f = S.form;
  c.querySelector('#mm-detailed').value = f.detailed;
  c.querySelector('#mm-strength').value = f.strength;
  c.querySelectorAll('.mm-mode input').forEach(i => i.onchange = () => {
    const m = i.value; const on = i.checked;
    S.form.match_modes = MOVING.filter(x => x === m ? on : S.form.match_modes.includes(x));
    i.closest('.mm-mode').querySelector('em').textContent = on ? 'Snapped' : 'GPS kept';
    c.querySelector('#mm-sum').textContent = summary(S.form);
    syncDirty();
  });
  c.querySelectorAll('[data-preset]').forEach(b => b.onclick = () => {
    S.form.match_modes = MOVING.filter(m => ({ 'Everything': MOVING, 'Bikes only': ['cycle'], 'Cars only': ['drive'], 'Walks only': ['walk'], 'Nothing': [] })[b.dataset.preset].includes(m));
    c.querySelectorAll('.mm-mode input').forEach(i => {
      const on = S.form.match_modes.includes(i.value);
      i.checked = on; i.closest('.mm-mode').querySelector('em').textContent = on ? 'Snapped' : 'GPS kept';
    });
    c.querySelector('#mm-sum').textContent = summary(S.form);
    syncDirty();
  });
  c.querySelector('#mm-detailed').onchange = e => { S.form.detailed = e.target.value; syncDirty(); };
  c.querySelector('#mm-strength').onchange = e => { S.form.strength = e.target.value; syncDirty(); };
  c.querySelector('#mm-save').onclick = saveSettings;
  c.querySelector('#mm-rematch').onclick = () => startRematch('all');
  c.querySelector('#mm-dirty-match').onclick = () => startRematch('dirty');
  setTimeout(syncDirty, 0);
  return c;
}

function syncDirty() {
  const on = dirty();
  const b = $('#mm-save'); if (!b) return;
  b.disabled = !on;
  $('#mm-dirty').textContent = on ? 'Unsaved changes' : '';
}

async function saveSettings() {
  const b = $('#mm-save'); b.disabled = true;
  try {
    await postJSON('settings', { match_modes: S.form.match_modes, match_detailed: S.form.detailed, match_strength: S.form.strength });
    S.saved = { ...S.form, match_modes: S.form.match_modes.slice() };
    toast('Match settings saved. Match every journey again to apply them to old matches.');
    syncDirty();
  } catch (e) { toast(e.message); b.disabled = !dirty(); }
}

async function startRematch(scope) {
  try {
    await postJSON('match/rematch', { scope });
    pollRematch();
  } catch (e) { toast(e.message); }
}

function showRematch(st) {
  const p = $('#mm-progress'); if (!p) return;
  if (st && st.running) {
    const n = (st.done || 0) + (st.total ? ' of ' + st.total : '');
    p.innerHTML = '<span class="mm-spin" aria-hidden="true"></span> Matching ' + esc(String(n)) + ' journeys with the saved settings…';
  } else if (st && st.result) {
    const r = st.result;
    p.textContent = 'Finished: ' + int(r.matched) + ' matched, ' + int(r.same) + ' already up to date' + (r.failed ? ', ' + int(r.failed) + ' failed' : '') + (r.secs ? ' in ' + r.secs + 's' : '') + '.';
  } else if (st && st.error) p.textContent = 'The last run failed: ' + st.error;
}

async function pollRematch() {
  clearTimeout(S.rematchTimer);
  const tick = async () => {
    let st;
    try { st = await api('match/rematch'); } catch { st = null; }
    showRematch(st);
    if (st && st.running) { S.rematchTimer = setTimeout(tick, 1400); return; }
    if (st && st.result) { await loadList(true); }
  };
  tick();
}

/* ---------------------------------------------------------------- journey list */
function listCard() {
  const c = h('section', 'mm-card');
  c.innerHTML = '<header class="mm-card__hd"><h2>Journeys</h2><p>Every move Trace has matched, newest first. Open one to change how it was matched.</p></header>' +
    '<form class="mm-filters" role="search"><label>From<input type="date" id="f-start"></label><label>To<input type="date" id="f-end"></label>' +
    '<label>Show<select id="f-status"><option value="all">Everything</option><option value="pending">Not matched</option><option value="ok">Matched</option><option value="raw">As recorded</option><option value="failed">Failed</option></select></label>' +
    '<button type="submit" class="btn sm">Show</button></form>' +
    '<ul class="mm-rows" id="mm-rows"><li class="mm-empty">Loading…</li></ul>' +
    '<div class="mm-more"><button type="button" class="btn sm" id="mm-more" hidden>Load more</button><span class="mm-count" id="mm-count"></span></div>';
  const form = c.querySelector('form');
  form.querySelector('#f-start').value = S.filter.start;
  form.querySelector('#f-end').value = S.filter.end;
  form.querySelector('#f-status').value = S.filter.status;
  form.onsubmit = e => {
    e.preventDefault();
    S.filter = { start: form.querySelector('#f-start').value, end: form.querySelector('#f-end').value, status: form.querySelector('#f-status').value };
    loadList(true);
  };
  c.querySelector('#mm-more').onclick = () => loadList(false);
  return c;
}

function row(j) {
  const t0 = Date.parse(j.t0), t1 = Date.parse(j.t1);
  const li = h('li', 'mm-row');
  const st = j.status || 'pending';
  li.innerHTML = '<div class="mm-row__when"><b>' + esc(fmtDate(t0, { weekday: 'short', day: 'numeric', month: 'short' })) + '</b>' +
      '<span>' + esc(fmtTime(t0)) + ' – ' + esc(fmtTime(t1)) + ' · ' + dur((t1 - t0) / 60000) + '</span></div>' +
    '<div class="mm-row__modes">' + (modeChips(j.modes) || '<span class="mm-hint">' + (j.km != null ? km(j.km) + ' km' : (st === 'pending' ? 'no match yet' : 'no modes')) + '</span>') + '</div>' +
    '<span class="mm-badge mm-badge--' + st + '">' + (STATUS[st] || st) + '</span>' +
    '<button type="button" class="btn sm">' + (st === 'pending' ? 'Match' : 'Edit') + '</button>';
  const open = () => openEditor(j.t0, j.t1);
  li.querySelector('button').onclick = open;
  li.addEventListener('click', e => { if (!e.target.closest('button')) open(); });
  return li;
}

async function loadList(reset) {
  if (S.loading) return;
  S.loading = true;
  if (reset) { S.offset = 0; S.list = []; }
  const q = new URLSearchParams({ start: S.filter.start, end: S.filter.end, status: S.filter.status, limit: 100, offset: S.offset });
  try {
    const r = await api('match/journeys?' + q);
    S.total = r.total;
    S.list = reset ? r.journeys : S.list.concat(r.journeys);
    S.offset = S.list.length;
    const ul = $('#mm-rows'); if (!ul) return;
    ul.innerHTML = '';
    if (!S.list.length) ul.innerHTML = '<li class="mm-empty">No journeys in this range.</li>';
    for (const j of S.list) ul.append(row(j));
    $('#mm-more').hidden = S.offset >= S.total;
    $('#mm-count').textContent = S.total ? int(S.list.length) + ' of ' + int(S.total) : '';
  } catch (e) {
    const ul = $('#mm-rows'); if (ul) ul.innerHTML = '<li class="mm-empty">Could not load journeys (' + esc(e.message) + ').</li>';
  } finally { S.loading = false; }
}

/* ---------------------------------------------------------------- editor */
let EMAP = null, CUR = null, BEFORE = null;

async function openEditor(t0, t1) {
  const dlg = $('#editor');
  $('#ed-title').textContent = fmtDate(Date.parse(t0), { weekday: 'long', day: 'numeric', month: 'long' });
  $('#ed-sub').textContent = fmtTime(Date.parse(t0)) + ' – ' + fmtTime(Date.parse(t1)) + ' · ' + dur((Date.parse(t1) - Date.parse(t0)) / 60000);
  $('#ed-side').innerHTML = '<p class="mm-help">Loading…</p>';
  dlg.showModal();
  try {
    if (!EMAP) { EMAP = new EditorMap($('#emap')); await EMAP.init(); }
    $('#efit').onclick = () => { if (EMAP) EMAP.fit(); };
    await loadJourney(t0, t1, true);
  } catch (e) {
    $('#ed-side').innerHTML = '<p class="mm-empty">Could not open this journey: ' + esc(e.message) + '</p>';
  }
}

async function loadJourney(t0, t1, first) {
  const d = await api('match/journey?' + new URLSearchParams({ t0, t1 }));
  CUR = d; BEFORE = (d.history[0] || {}).id;
  renderJourney(d, first);
  EMAP.setData(d);
  if (first) setTimeout(() => EMAP.resize(), 60);
  return d;
}

function renderJourney(d, first) {
  const side = $('#ed-side');
  const t0 = Date.parse(d.t0), t1 = Date.parse(d.t1);
  side.innerHTML = '';
  $('#ed-sub').textContent = fmtTime(t0) + ' – ' + fmtTime(t1) + ' · ' + dur((t1 - t0) / 60000) +
    (d.km != null ? ' · ' + km(d.km) + ' km' : '') + (d.engine ? ' · ' + d.engine : '');
  const note = h('div', 'mm-note');
  note.id = 'ed-note';
  note.innerHTML = noteText(d);
  side.append(note);

  const tl = h('section', 'mm-block');
  tl.innerHTML = '<h3>Timeline</h3><p class="mm-help">Drag across a stretch, then say what it was. Click a coloured part to pick it whole.</p>' +
    '<div class="mm-tl" id="tl"><div class="mm-tl__pieces"></div><div class="mm-tl__sel" hidden></div></div>' +
    '<div class="mm-tl__read"><b id="tl-range">Whole journey</b><span id="tl-len">' + esc(dur((t1 - t0) / 60000)) + '</span><span class="grow"></span>' +
      '<button type="button" class="btn sm ghost" id="tl-all">Whole journey</button><button type="button" class="btn sm ghost" id="tl-clear">Clear</button></div>' +
    '<div class="mm-mode-pick" id="modes">' + CHOICES.map(([m, label]) =>
      '<button type="button" class="mm-pick" data-mode="' + m + '" style="--mc:' + MODE_COLOR(m) + '" title="Set the selected stretch to ' + esc(label) + '">' + icon(MODE_ICON[m]) + '<span>' + esc(label) + '</span></button>').join('') +
      '<button type="button" class="mm-pick mm-pick--auto" data-mode="" title="Let the matcher decide the selected stretch again">' + icon('sparkles') + '<span>Auto</span></button></div>';
  side.append(tl);

  const setblock = h('section', 'mm-block');
  setblock.innerHTML = '<h3>This journey</h3><div class="mm-fields">' +
    '<label>Gaps<select id="ed-gaps"><option value="">My match settings</option><option value="fill">Route when it fits</option><option value="strict">Straight line</option></select></label>' +
    '<label>Detailed GPS<select id="ed-det"><option value="">My match settings</option><option value="keep">Leave as recorded</option><option value="snap">Snap to the map</option></select></label></div>' +
    '<label class="mm-check"><input type="checkbox" id="ed-rec"> Leave this journey exactly as recorded</label>';
  side.append(setblock);

  const gaps = h('section', 'mm-block');
  gaps.innerHTML = '<h3>Gaps <span class="mm-hint" id="gap-n">' + (d.gaps.length ? plural(d.gaps.length, 'hole') : 'none') + '</span></h3>';
  const ul = h('ul', 'mm-gaps');
  for (const g of d.gaps) ul.append(gapRow(d, g));
  if (!d.gaps.length) ul.innerHTML = '<li class="mm-hint">No holes in the GPS on this journey.</li>';
  gaps.append(ul);
  side.append(gaps);

  const acts = h('section', 'mm-block mm-block--acts');
  acts.innerHTML = '<div class="mm-actions"><button type="button" class="btn sm" id="ed-rematch">Match again</button>' +
    '<button type="button" class="btn sm" id="ed-undo">Undo last edit</button>' +
    '<button type="button" class="btn sm danger" id="ed-reset">Reset this journey</button></div>' +
    '<p class="mm-progress" id="ed-progress" role="status"></p>';
  side.append(acts);

  const hist = h('details', 'mm-block mm-history');
  hist.innerHTML = '<summary>Earlier versions (' + d.history.length + ')</summary><ul></ul>';
  const hul = hist.querySelector('ul');
  d.history.forEach((v, i) => {
    const li = h('li');
    li.innerHTML = '<span>' + esc(fmtDate(Date.parse(v.built_at), { day: 'numeric', month: 'short' }) + ' ' + fmtTime(Date.parse(v.built_at))) + '</span>' +
      '<span>' + esc(v.status) + (v.km != null ? ' · ' + km(v.km) + ' km' : '') + '</span><span class="mm-hint">' + esc(v.engine || '') + '</span>' +
      (i === 0 ? '<em>current</em>' : '');
    hul.append(li);
  });
  side.append(hist);

  /* interactions */
  const sel = { a: null, b: null };
  const bar = tl.querySelector('#tl');
  const selEl = tl.querySelector('.mm-tl__sel');
  const pcs = tl.querySelector('.mm-tl__pieces');
  const pieces = (d.pieces || []).filter(p => p.c && p.c.length > 1 && p.mode !== 'stay' && p.kind !== 'stay');
  if (!pieces.length) pcs.innerHTML = '<span class="mm-tl__plain"></span>';
  for (const p of pieces) {
    const a = p.c[0][2] * 1000, b = p.c[p.c.length - 1][2] * 1000;
    const el = h('span', 'mm-tl__piece' + (p.kind === 'straight' || p.kind === 'filled' ? ' is-thin' : ''));
    el.style.left = (100 * (a - t0) / (t1 - t0)) + '%';
    el.style.width = Math.max(.4, 100 * (b - a) / (t1 - t0)) + '%';
    el.style.setProperty('--mc', MODE_COLOR(normMode(p.mode)));
    pcs.append(el);
  }
  const whole = { a: t0, b: t1 };
  const timeAt = clientX => {
    const r = bar.getBoundingClientRect();
    return t0 + Math.min(1, Math.max(0, (clientX - r.left) / Math.max(1, r.width))) * (t1 - t0);
  };
  let drag = null;
  const paintSel = (r, live) => {
    if (!r) { selEl.hidden = true; tl.querySelector('#tl-range').textContent = 'Whole journey'; tl.querySelector('#tl-len').textContent = dur((t1 - t0) / 60000); return; }
    const a = Math.min(r.a, r.b), b = Math.max(r.a, r.b);
    selEl.hidden = false;
    selEl.style.left = (100 * (a - t0) / (t1 - t0)) + '%';
    selEl.style.width = Math.max(.3, 100 * (b - a) / (t1 - t0)) + '%';
    selEl.classList.toggle('is-live', !!live);
    tl.querySelector('#tl-range').textContent = fmtTime(a) + ' – ' + fmtTime(b);
    tl.querySelector('#tl-len').textContent = dur((b - a) / 60000);
  };
  const setSel = r => { sel.a = r ? Math.min(r.a, r.b) : null; sel.b = r ? Math.max(r.a, r.b) : null; paintSel(r); };
  bar.addEventListener('pointerdown', e => {
    e.preventDefault();
    bar.setPointerCapture(e.pointerId);
    const t = timeAt(e.clientX);
    drag = { t0: t, moved: false, piece: pieceAt(e.clientX) };
    setSel({ a: t, b: t });
  });
  bar.addEventListener('pointermove', e => {
    if (!drag) return;
    const t = timeAt(e.clientX);
    if (Math.abs(t - drag.t0) > 800) drag.moved = true;
    if (drag.moved) setSel({ a: drag.t0, b: t });
  });
  const end = e => {
    if (!drag) return;
    if (!drag.moved && drag.piece) setSel(drag.piece);
    else if (!drag.moved) setSel(null);
    drag = null;
  };
  bar.addEventListener('pointerup', end);
  bar.addEventListener('pointercancel', () => { drag = null; });
  function pieceAt(clientX) {
    const r = bar.getBoundingClientRect();
    const x = (clientX - r.left) / Math.max(1, r.width);
    for (const p of pieces) {
      const a = p.c[0][2] * 1000, b = p.c[p.c.length - 1][2] * 1000;
      if (x >= (a - t0) / (t1 - t0) - .004 && x <= (b - t0) / (t1 - t0) + .004) return { a, b };
    }
    return null;
  }
  tl.querySelector('#tl-all').onclick = () => setSel(whole);
  tl.querySelector('#tl-clear').onclick = () => setSel(null);

  const chosen = () => (sel.a != null && sel.b != null && sel.b - sel.a > 1000) ? { t0: iso(sel.a), t1: iso(sel.b) } : { t0: d.t0, t1: d.t1 };
  tl.querySelectorAll('[data-mode]').forEach(b => b.onclick = async () => {
    const span = chosen();
    if (b.dataset.mode) await write('match/edit', { ...span, kind: 'mode', value: { mode: b.dataset.mode } });
    else await write('match/edit/clear', { ...span, kinds: ['mode'] });
  });

  /* per-journey settings */
  const strength = d.edits.filter(e => e.kind === 'strength').pop();
  const snap = d.edits.filter(e => e.kind === 'snap').pop();
  const rec = d.edits.some(e => e.kind === 'recorded');
  setblock.querySelector('#ed-gaps').value = strength ? (strength.value && strength.value.strength) || '' : '';
  setblock.querySelector('#ed-det').value = snap ? (snap.value && snap.value.snap ? 'snap' : 'keep') : '';
  setblock.querySelector('#ed-rec').checked = rec;
  setblock.querySelector('#ed-gaps').onchange = async e => {
    const v = e.target.value;
    if (v) await write('match/edit', { t0: d.t0, t1: d.t1, kind: 'strength', value: { strength: v } });
    else await write('match/edit/clear', { t0: d.t0, t1: d.t1, kinds: ['strength'] });
  };
  setblock.querySelector('#ed-det').onchange = async e => {
    const v = e.target.value;
    if (v) await write('match/edit', { t0: d.t0, t1: d.t1, kind: 'snap', value: { snap: v === 'snap' } });
    else await write('match/edit/clear', { t0: d.t0, t1: d.t1, kinds: ['snap'] });
  };
  setblock.querySelector('#ed-rec').onchange = async e => {
    if (e.target.checked) await write('match/edit', { t0: d.t0, t1: d.t1, kind: 'recorded' });
    else await write('match/edit/clear', { t0: d.t0, t1: d.t1, kinds: ['recorded'] });
  };

  acts.querySelector('#ed-rematch').onclick = async () => {
    try {
      await postJSON('match/rematch', { scope: 'journey', t0: d.t0, t1: d.t1 });
      progress('Matching this journey…');
      await waitJob();
      await refresh();
    } catch (e) { toast(e.message); progress(''); }
  };
  acts.querySelector('#ed-undo').onclick = async () => {
    const last = (d.edits || []).slice().sort((a, b) => b.id - a.id)[0];
    if (!last) { toast('No edits on this journey to undo.'); return; }
    await write('match/edit/revoke', { id: last.id }, 'Undoing…');
  };
  acts.querySelector('#ed-reset').onclick = () => confirmReset(d);

  async function write(path, body, message) {
    progress(message || 'Saving…');
    try {
      await postJSON(path, body);
      await waitForMatch();
      await refresh();
    } catch (e) { toast(e.message); progress(''); }
  }
  function progress(text) { const p = $('#ed-progress'); if (p) p.innerHTML = text ? '<span class="mm-spin" aria-hidden="true"></span> ' + esc(text) : ''; }
  async function refresh() {
    const nd = await loadJourney(d.t0, d.t1, false);
    if (EMAP) { EMAP.setData(nd); EMAP.resize(); }
    loadList(true);
  }
  async function waitJob(limit = 60000) {
    const started = Date.now();
    while (Date.now() - started < limit) {
      await sleep(800);
      const st = await api('match/rematch').catch(() => null);
      if (!st || !st.running) { progress(''); return; }
    }
    progress('');
  }
  async function waitForMatch() {
    const started = Date.now();
    let last = null, stable = 0;
    while (Date.now() - started < 30000) {
      await sleep(600);
      const nd = await api('match/journey?' + new URLSearchParams({ t0: d.t0, t1: d.t1 })).catch(() => null);
      if (!nd) continue;
      const id = (nd.history[0] || {}).id;
      const st = await api('match/rematch').catch(() => null);
      if (id !== BEFORE && (!st || !st.running)) {
        if (id === last) stable++; else { stable = 0; last = id; }
        if (stable >= 2) { progress(''); return; }
      } else { last = id; stable = 0; }
    }
    progress('');
  }
}

function noteText(d) {
  if (d.status === 'pending') return '<b>Not matched yet.</b> Press “Match again”, or let the background job pick it up.';
  if (d.status === 'failed') return '<b>The matcher failed on this journey.</b> ' + esc(d.error || '') + ' Try “Match again”.';
  if (d.status === 'raw') return '<b>Drawn as recorded.</b> Nothing in this journey was snapped to the map.';
  const q = d.quality || {};
  const bits = [];
  if (q.matched_frac != null) bits.push(Math.round(q.matched_frac * 100) + '% on the map');
  if (q.p50 != null) bits.push('p50 ' + Math.round(q.p50) + ' m');
  if (q.p95 != null) bits.push('p95 ' + Math.round(q.p95) + ' m');
  return '<b>' + esc(STATUS[d.status] || d.status) + '</b>' + (bits.length ? ' · ' + esc(bits.join(' · ')) : '');
}

function gapRow(d, g) {
  const li = h('li', 'mm-gap');
  const t0 = Date.parse(g.t0), t1 = Date.parse(g.t1);
  const out = { routed: 'Routed', straight: 'Straight line', kept: 'Kept', recorded: 'As recorded', matched: 'Matched', pending: 'Not matched yet', unknown: '—' }[g.outcome] || g.outcome;
  li.innerHTML = '<div class="mm-gap__what"><b>' + esc(fmtTime(t0)) + ' – ' + esc(fmtTime(t1)) + '</b><span>' + dur((t1 - t0) / 60000) +
      (g.km != null && g.km >= .05 ? ' · ' + km(g.km) + ' km' : '') + '</span></div>' +
    '<div class="mm-gap__out">' + esc(out) + (g.forced ? ' <em>(forced)</em>' : '') + '</div>' +
    '<div class="mm-gap__acts">' +
      '<button type="button" class="btn sm' + (g.choice === 'keep' ? ' primary' : '') + '" data-gap="keep">Keep</button>' +
      '<button type="button" class="btn sm' + (g.choice === 'route' ? ' primary' : '') + '" data-gap="route">Route</button>' +
      '<button type="button" class="btn sm' + (g.choice === 'force' ? ' primary' : '') + '" data-gap="force" title="Route it even though the time or distance looks wrong">Route anyway</button>' +
      (g.choice ? '<button type="button" class="btn sm ghost" data-gap="">Default</button>' : '') +
    '</div>';
  li.querySelectorAll('[data-gap]').forEach(b => b.onclick = async () => {
    const span = { t0: g.t0, t1: g.t1 };
    if (!b.dataset.gap) await gapWrite('match/edit/clear', { ...span, kinds: ['keep_gap', 'force_gap', 'route_gap'] });
    else await gapWrite('match/edit', { ...span, kind: { keep: 'keep_gap', route: 'route_gap', force: 'force_gap' }[b.dataset.gap] });
  });
  return li;
}

async function gapWrite(path, body) {
  const p = $('#ed-progress');
  const at = CUR;
  if (p) p.innerHTML = '<span class="mm-spin" aria-hidden="true"></span> Saving…';
  try {
    await postJSON(path, body);
    const started = Date.now();
    while (Date.now() - started < 20000) {
      await sleep(700);
      const st = await api('match/rematch').catch(() => null);
      if (!st || !st.running) break;
    }
    const d = await api('match/journey?' + new URLSearchParams({ t0: at.t0, t1: at.t1 }));
    CUR = d;
    renderJourney(d, false);
    if (EMAP) EMAP.setData(d);
    loadList(true);
  } catch (e) { toast(e.message); if (p) p.textContent = ''; }
}

function confirmReset(d) {
  const dlg = $('#confirm');
  if (typeof dlg.showModal !== 'function') { if (confirm('Reset this journey?')) doReset(d); return; }
  dlg.returnValue = '';
  dlg.showModal();
  dlg.onclose = () => { if (dlg.returnValue === 'ok') doReset(d); };
}
async function doReset(d) {
  try {
    await postJSON('match/edit/clear', { t0: d.t0, t1: d.t1 });
    const started = Date.now();
    while (Date.now() - started < 20000) {
      await sleep(700);
      const st = await api('match/rematch').catch(() => null);
      if (!st || !st.running) break;
    }
    const nd = await api('match/journey?' + new URLSearchParams({ t0: d.t0, t1: d.t1 }));
    CUR = nd; BEFORE = (nd.history[0] || {}).id;
    renderJourney(nd, false);
    if (EMAP) EMAP.setData(nd);
    loadList(true);
    toast('This journey is back to the matcher’s own choices.');
  } catch (e) { toast(e.message); }
}

/* ---------------------------------------------------------------- boot */
async function boot() {
  const dlg = $('#editor');
  dlg.addEventListener('click', e => { if (e.target === dlg) dlg.close(); });
  $('#ed-close').onclick = () => dlg.close();
  dlg.addEventListener('close', () => {
    if (EMAP) { EMAP.destroy(); EMAP = null; }
    CUR = null;
  });
  document.addEventListener('keydown', e => { if (e.key === 'Escape' && dlg.open) dlg.close(); });
  let settings = {};
  try { settings = await api('settings'); } catch {}
  S.saved = settingsOf(settings);
  S.form = { ...S.saved, match_modes: S.saved.match_modes.slice() };
  view.innerHTML = '';
  view.append(h('header', 'dwp-head', '<div class="dwp-head__t"><h1>Match</h1><p class="sub">Choose what gets snapped to the map, and fix a journey when it guessed wrong.</p></div>'));
  view.append(settingsCard(), listCard());
  busy(false);
  await loadList(true);
  const st = await api('match/rematch').catch(() => null);
  if (st && st.running) pollRematch();
}
boot();
