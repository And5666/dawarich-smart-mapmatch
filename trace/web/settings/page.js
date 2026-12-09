/* Trace Settings: nine sections, one at a time, each a statement of what the server is doing now followed by the
   few things you can change. Left rail at >=1000px, a select on phones, the section in the hash (/settings/#jobs).

   Everything shown comes from an endpoint; when an endpoint does not answer (yet) the section says so in place.
   Account and household endpoints are the account build's contract (see auth.py); every call is wrapped so a 404
   reads as "not available yet" and a 401 as "nobody is signed in", never as a broken page.

   Map settings are the same keys the map page's Settings tab uses (fields.js renderRows, store.js); everything
   else is read from /api/jobs, /api/matching, /api/integrations, /api/data/summary and /api/about. */
import { mountNav } from '../shell/nav.js';
import { settings } from './store.js';
import { renderRows, keysOf } from './fields.js';
import { TZ, CFG } from '/shell/config.js';

const $ = s => document.querySelector(s);
const h = (tag, cls, text) => { const e = document.createElement(tag); if (cls) e.className = cls; if (text != null) e.textContent = text; return e; };
const svg = (inner, cls = 'ico') => { const s = document.createElementNS('http://www.w3.org/2000/svg', 'svg'); s.setAttribute('viewBox', '0 0 24 24'); s.setAttribute('fill', 'none'); s.setAttribute('stroke', 'currentColor'); s.setAttribute('stroke-width', '1.7'); s.setAttribute('stroke-linecap', 'round'); s.setAttribute('stroke-linejoin', 'round'); s.setAttribute('aria-hidden', 'true'); s.setAttribute('class', cls); s.innerHTML = inner; return s; };

/* ------------------------------------------------------------------ api */
async function api(path, { method = 'GET', body } = {}) {
  const opts = { method, headers: { Accept: 'application/json' }, cache: 'no-store' };
  if (body !== undefined) {
    opts.headers['Content-Type'] = 'application/json';
    opts.headers['X-Trace'] = '1';
    opts.body = JSON.stringify(body);
  } else if (method !== 'GET') {
    opts.headers['X-Trace'] = '1';
  }
  let r;
  try { r = await fetch('/api/' + path, opts); }
  catch (e) { return { ok: false, status: 0, error: 'Could not reach the server.' }; }
  let data = null;
  if (r.status !== 204) data = await r.json().catch(() => null);
  if (!r.ok) return { ok: false, status: r.status, data, error: (data && (data.error || data.detail)) || 'The server answered HTTP ' + r.status + '.' };
  return { ok: true, status: r.status, data };
}
const post = (p, b) => api(p, { method: 'POST', body: b === undefined ? {} : b });
const del = p => api(p, { method: 'DELETE' });

/* ------------------------------------------------------------------ formatting (the server's values, only) */
const num = n => n == null || Number.isNaN(Number(n)) ? '–' : Number(n).toLocaleString('en-GB');
const fmtWhen = iso => iso ? new Date(iso).toLocaleString('en-GB', { timeZone: TZ, weekday: 'short', day: 'numeric', month: 'short', year: 'numeric', hour: '2-digit', minute: '2-digit' }) : '–';
const fmtDate = iso => iso ? new Date(iso).toLocaleDateString('en-GB', { timeZone: TZ, day: 'numeric', month: 'long', year: 'numeric' }) : '–';
const fmtTime = iso => iso ? new Date(iso).toLocaleTimeString('en-GB', { timeZone: TZ, hour: '2-digit', minute: '2-digit' }) : '–';
const fmtBytes = b => {
  if (b == null || Number.isNaN(Number(b))) return '–';
  const n = Number(b), u = ['bytes', 'KB', 'MB', 'GB', 'TB'];
  let i = 0, v = n;
  while (v >= 1024 && i < u.length - 1) { v /= 1024; i++; }
  return (i === 0 ? v : v.toLocaleString('en-GB', { maximumFractionDigits: v >= 100 ? 0 : 1 })) + ' ' + u[i];
};
const fmtDur = s => s == null ? '–' : s < 60 ? Math.round(s) + ' s' : s < 3600 ? Math.floor(s / 60) + ' min ' + Math.round(s % 60) + ' s' : Math.floor(s / 3600) + ' h ' + Math.round(s % 3600 / 60) + ' min';
function ago(iso) {
  if (!iso) return 'never';
  const s = (Date.now() - Date.parse(iso)) / 1000;
  if (!Number.isFinite(s)) return 'unknown';
  if (s < 45) return 'just now';
  if (s < 3600) return Math.round(s / 60) + ' min ago';
  if (s < 86400 * 2) return Math.round(s / 3600) + ' h ago';
  return Math.round(s / 86400) + ' days ago';
}
const untilIn = iso => {
  const s = (Date.parse(iso) - Date.now()) / 1000;
  if (!Number.isFinite(s)) return null;
  if (s <= 0) return 'in the past';
  if (s < 3600) return 'in ' + Math.round(s / 60) + ' min';
  if (s < 86400) return 'in ' + Math.round(s / 3600) + ' h';
  return 'in ' + Math.round(s / 86400) + ' days';
};
const sentence = (parts) => parts.filter(Boolean).join(' ');
const plural = (n, one, many) => Number(n) === 1 ? (one || '') : (many || '');

/* ------------------------------------------------------------------ small parts */
function group(rows, cls = '') {
  const g = h('div', 'set-group ' + cls);
  for (const r of rows) if (r) g.append(r);
  return g;
}
function row(label, help, ctl, cls = '') {
  const r = h('div', 'set-row ' + cls);
  const t = h('div', 'set-row__text');
  t.append(h('span', 'set-row__label', label));
  if (help) t.append(h('span', 'set-row__help', help));
  const c = h('div', 'set-row__ctl');
  if (ctl instanceof Node) c.append(ctl); else if (ctl != null) c.append(document.createTextNode(String(ctl)));
  r.append(t, c);
  return r;
}
function valueRow(label, help, value, extra) {
  const v = h('span', 'set-val num');
  v.append(document.createTextNode(value == null ? '–' : String(value)));
  if (extra) v.append(h('span', 'set-val__sub', extra));
  return row(label, help, v);
}
function btn(label, cls = '') { const b = h('button', 'btn ' + cls, label); b.type = 'button'; return b; }
function linkBtn(label, href, cls = '') { const a = h('a', 'btn ' + cls, label); a.href = href; return a; }
function st(kind, text) {
  const e = h('span', 'st ' + (kind || ''));
  e.append(h('span', 'dot'), document.createTextNode(text));
  return e;
}
function chip(text, on = false) { return h('span', 'chip' + (on ? ' is-on' : ''), text); }
function roleChip(role) { return chip(role || 'unknown'); }
function note(text, cls = '') { return h('p', 'set-note ' + cls, text); }
function empty(text) { return h('p', 'empty', text); }
function sub(text) { return h('h3', 'set-sub', text); }
function msg(host, text, kind = 'ok') { const m = h('p', 'set-msg ' + kind, text); host.append(m); return m; }
function loading(what = 'Loading…') { return h('p', 'empty set-loading', what); }
function missing(host, what) {
  host.append(empty(what + ' is not available on this server yet. The page will show it once the server has it.'));
}
function failed(host, r, what) {
  if (r && r.status === 404) return missing(host, what);
  host.append(note((r && r.error) || 'The server did not answer.', 'set-msg bad'));
}
function section(title, context) {
  const s = h('section', 'sec');
  const head = h('h2');
  head.append(document.createTextNode(title));
  s.append(head);
  if (context) s.append(h('p', 'sec-sub', context));
  return s;
}
function sourceRow() {
  const b = h('div');
  const v = h('span', 'set-val');
  const paint = () => {
    const srv = settings.source === 'server';
    v.textContent = srv ? 'On this server' : 'In this browser';
    v.title = srv ? 'The same on every device and browser.' : 'The server has not stored these; this browser’s copy is in use and is sent to the server when it answers.';
  };
  paint(); settings.on(paint); settings.ready.then(paint);
  b.append(v);
  return row('Map settings saved', 'Where the map’s own settings (Map section) are kept.', b);
}

/* A dialog: title, body nodes, footer buttons. theme.css has the parts. */
function dialog(title, kids, actions) {
  const d = h('dialog');
  const head = h('div', 'dlg__head');
  head.append(h('h2', null, title));
  const x = h('button', 'icon-btn'); x.type = 'button'; x.setAttribute('aria-label', 'Close');
  x.append(svg('<path d="M18 6 6 18M6 6l12 12"/>')); x.addEventListener('click', () => d.close());
  head.append(x);
  const body = h('div', 'dlg__body'); body.append(...kids);
  const foot = h('div', 'dlg__foot'); foot.append(...actions);
  d.append(head, body, foot);
  d.addEventListener('close', () => d.remove());
  document.body.append(d);
  return d;
}
function field(label, input, help) {
  const wrap = h('label', 'set-field');
  wrap.append(h('span', 'set-field__label', label), input);
  if (help) wrap.append(h('span', 'set-field__help', help));
  return wrap;
}
function input(type = 'text', value = '') {
  const i = h('input'); i.type = type; if (value != null) i.value = value; return i;
}
function select(options, value) {
  const s = h('select');
  for (const [v, t] of options) { const o = h('option', null, t); o.value = v; s.append(o); }
  if (value != null) s.value = value;
  return s;
}
async function copyText(text) {
  try { await navigator.clipboard.writeText(text); return true; } catch (e) { /* not a secure context */ }
  try {
    const t = h('textarea'); t.value = text; t.setAttribute('aria-hidden', 'true');
    t.style.cssText = 'position:fixed;top:0;left:0;opacity:0;pointer-events:none';
    document.body.append(t); t.select();
    const ok = document.execCommand('copy'); t.remove();
    return ok;
  } catch (e) { return false; }
}

/* ================================================================== ACCOUNT */
async function buildAccount(host) {
  const [r, aboutR] = await Promise.all([api('auth/me'), api('about')]);
  const minLen = aboutR.ok && aboutR.data && aboutR.data.password_min;
  if (!r.ok) {
    if (r.status === 401) {
      host.append(empty('Nobody is signed in on this server. Sign in at /login/ and come back.'));
      return;
    }
    return failed(host, r, 'The account');
  }
  const me = r.data || {};
  if (me.mode === 'off') {
    host.append(group([
      valueRow('Sign-in', 'The server runs with TRACE_AUTH=off, so every page is open behind whatever sign-in your proxy or VPN provides.', 'Off (TRACE_AUTH=off)'),
      valueRow('Accounts', 'No account is signed in, so there is nothing to edit here.', 'Not in use'),
    ]));
    host.append(note('Accounts, sessions and the household appear here when the server runs with sign-in on.'));
    return;
  }
  if (me.legacy || (me.needs_setup && !me.account)) return setupForm(host, me, minLen);
  const acct = me.account;
  if (!acct) { host.append(empty('The server has no account to show.')); return; }

  const who = group([
    nameRow(host, acct),
    valueRow('Email', 'The address you sign in with. It cannot be changed here.', acct.email || '–'),
    row('Role', 'Owner can do everything; a member can write and match; a viewer can only read.', roleChip(acct.role)),
    valueRow('Account made', null, fmtDate(acct.created_at)),
    valueRow('Last sign-in', 'The last sign-in the server recorded.', acct.last_login ? fmtWhen(acct.last_login) : 'None recorded'),
  ]);
  host.append(who);

  const manage = btn('Manage sessions');
  manage.addEventListener('click', () => sessionsDialog(host));
  const change = btn('Change password');
  change.addEventListener('click', () => passwordDialog(host, minLen));

  host.append(sub('Sessions and password'));
  host.append(group([
    row('Password', 'Changing it signs out every other device. ' + minLenText(minLen), change),
    row('Signed-in devices', 'Each browser or phone with a session; revoke one you do not recognise.', manage),
  ]));
  if (me.family) {
    host.append(note('In the household “' + (me.family.name || 'Household') + '” as ' + (me.family.role || 'member') + '. Its members are under Household.'));
  }
}

function nameRow(host, acct) {
  const wrap = h('div', 'set-inline set-inline--nowrap');
  const i = input('text', acct.name || '');
  i.setAttribute('aria-label', 'Your name');
  i.placeholder = 'Your name';
  const save = btn('Save');
  const status = h('span', 'set-inline__msg');
  save.addEventListener('click', async () => {
    save.disabled = true; status.textContent = '';
    const r = await post('auth/me', { name: i.value.trim() });
    save.disabled = false;
    if (!r.ok) { status.textContent = r.error; status.className = 'set-inline__msg bad'; return; }
    acct.name = (r.data && r.data.account && r.data.account.name) || i.value.trim();
    status.textContent = 'Saved'; status.className = 'set-inline__msg ok';
  });
  i.addEventListener('keydown', e => { if (e.key === 'Enter') { e.preventDefault(); save.click(); } });
  wrap.append(i, save, status);
  return row('Name', 'What the household sees next to your history.', wrap);
}

function minLenText(n) {
  return n ? 'The password needs at least ' + n + ' characters.' : 'The server checks the password and refuses a short one with its reason.';
}
function setupForm(host, me, minLen) {
  host.append(note('This server still uses its single password. Turn it into the owner account: you get a name, an email to sign in with, sessions and a household.', 'set-lead'));
  const name = input('text', ''); name.placeholder = 'Your name'; name.setAttribute('aria-label', 'Your name');
  const email = input('email', ''); email.placeholder = 'you@example.com'; email.setAttribute('aria-label', 'Email');
  const pw = input('password', ''); pw.autocomplete = 'new-password'; pw.setAttribute('aria-label', 'New password');
  const household = input('text', ''); household.placeholder = 'Household name (optional)'; household.setAttribute('aria-label', 'Household name, optional');
  const out = h('p', 'set-msg');
  const go = btn('Create the owner account', 'primary');
  go.addEventListener('click', async () => {
    out.className = 'set-msg'; out.textContent = '';
    go.disabled = true;
    const r = await post('auth/setup', { name: name.value.trim(), email: email.value.trim(), password: pw.value, household: household.value.trim() });
    go.disabled = false;
    if (!r.ok) { out.className = 'set-msg bad'; out.textContent = r.error; return; }
    location.reload();
  });
  host.append(group([
    row('Your name', null, name),
    row('Email', 'The address you will sign in with.', email),
    row('New password', minLenText(minLen) + ' Stored as a scrypt hash, never in clear.', pw),
    row('Household', 'Optional. You can invite people afterwards.', household),
  ]));
  const acts = h('div', 'set-acts'); acts.append(go, out);
  host.append(acts);
}

function passwordDialog(host, minLen) {
  const current = input('password'); current.autocomplete = 'current-password';
  const next = input('password'); next.autocomplete = 'new-password';
  const again = input('password'); again.autocomplete = 'new-password';
  const out = h('p', 'set-msg');
  const cancel = btn('Cancel');
  const save = btn('Change password', 'primary');
  const d = dialog('Change password', [
    field('Current password', current),
    field('New password', next, minLenText(minLen)),
    field('New password again', again),
    out,
  ], [cancel, save]);
  cancel.addEventListener('click', () => d.close());
  save.addEventListener('click', async () => {
    out.className = 'set-msg'; out.textContent = '';
    if (next.value !== again.value) { out.className = 'set-msg bad'; out.textContent = 'The two new passwords are not the same.'; return; }
    save.disabled = true;
    const r = await post('auth/password', { current: current.value, new: next.value });
    save.disabled = false;
    if (!r.ok) { out.className = 'set-msg bad'; out.textContent = r.error; return; }
    d.close();
    const n = r.data && r.data.revoked;
    const m = msg(host, 'Password changed.' + (n ? ' ' + num(n) + ' other ' + plural(n, 'session', 'sessions') + ' signed out.' : ''), 'ok');
    setTimeout(() => m.remove(), 8000);
  });
  d.showModal();
  current.focus();
}

async function sessionsDialog(host) {
  const list = h('div', 'set-sessions');
  list.append(loading('Loading sessions…'));
  const signout = btn('Sign out everywhere', 'danger');
  const close = btn('Close');
  const d = dialog('Signed-in devices', [list], [signout, close]);
  close.addEventListener('click', () => d.close());
  const load = async () => {
    const r = await api('auth/sessions');
    if (!r.ok) { list.replaceChildren(note(r.status === 404 ? 'The server does not list sessions yet.' : r.error, r.status === 404 ? '' : 'set-msg bad')); return; }
    const rows = (r.data && r.data.sessions) || [];
    if (!rows.length) { list.replaceChildren(empty('No sessions are listed.')); return; }
    list.replaceChildren(...rows.map(s => {
      const line = h('div', 'set-session');
      const who = h('div', 'set-session__text');
      who.append(h('span', 'set-row__label', describeAgent(s.user_agent) || 'Unknown browser'));
      who.append(h('span', 'set-row__help', sentence([
        s.current ? 'This device' : null,
        'signed in ' + ago(s.created_at),
        s.seen_at ? 'last seen ' + ago(s.seen_at) : null,
        s.ip ? 'from ' + s.ip : null,
        s.expired ? 'expired' : null,
      ])));
      line.append(who);
      if (!s.current) {
        const revoke = btn('Revoke', 'sm');
        revoke.addEventListener('click', async () => {
          revoke.disabled = true;
          const rr = await del('auth/sessions/' + s.id);
          if (!rr.ok) { revoke.disabled = false; revoke.textContent = rr.error; return; }
          load();
        });
        line.append(revoke);
      } else line.append(st('good', 'This session'));
      return line;
    }));
  };
  signout.addEventListener('click', async () => {
    signout.disabled = true;
    const r = await del('auth/sessions');
    if (!r.ok && r.status !== 401) { signout.disabled = false; return; }
    location.assign('/login/');
  });
  d.showModal();
  load();
}

function describeAgent(ua) {
  const s = String(ua || '');
  if (!s) return '';
  const browser = /Firefox\//.test(s) ? 'Firefox' : /Edg\//.test(s) ? 'Edge' : /Chrome\//.test(s) ? 'Chrome' : /Safari\//.test(s) ? 'Safari' : 'Browser';
  const os = /Android/.test(s) ? 'Android' : /iPhone|iPad/.test(s) ? 'iOS' : /Linux/.test(s) ? 'Linux' : /Mac OS X/.test(s) ? 'macOS' : /Windows/.test(s) ? 'Windows' : '';
  return os ? browser + ' on ' + os : browser;
}

/* ================================================================== HOUSEHOLD */
async function buildHousehold(host) {
  const meR = await api('auth/me');
  if (!meR.ok) { failed(host, meR, 'The household'); return; }
  const me = meR.data || {};
  if (me.mode === 'off') {
    host.append(group([
      valueRow('Sign-in', 'The server runs with TRACE_AUTH=off, so every page is open and no account is signed in.', 'Off (TRACE_AUTH=off)'),
      valueRow('Household', 'A household needs accounts: people join with an invite code and choose what the others see.', 'Not in use'),
    ]));
    host.append(note('Members, invite codes and sharing appear here when the server runs with sign-in on.'));
    return;
  }
  if (!me.account) {
    host.append(group([valueRow('Signed in', 'A household belongs to an account, so sign in first.', 'Nobody')]));
    host.append(note('Sign in at /login/ to see or start a household.'));
    return;
  }
  const acct = me.account;

  const r = await api('family');
  if (!r.ok) return failed(host, r, 'The household');
  const fam = r.data && r.data.family;
  if (!fam) return noHousehold(host, acct);
  return householdBody(host, acct, fam, me.family);
}

function noHousehold(host, acct) {
  host.append(note('You are not in a household yet. A household is one family on this server: people join with an invite code, and nothing is shared until each member turns it on.', 'set-lead'));
  const name = input('text', ''); name.placeholder = 'Household name'; name.setAttribute('aria-label', 'Household name');
  const create = btn('Create the household', 'primary');
  const createMsg = h('p', 'set-msg');
  create.addEventListener('click', async () => {
    create.disabled = true; createMsg.textContent = '';
    const r = await post('family', { name: name.value.trim() });
    create.disabled = false;
    if (!r.ok) { createMsg.className = 'set-msg bad'; createMsg.textContent = r.error; return; }
    location.reload();
  });
  const code = input('text', ''); code.placeholder = 'Invite code'; code.setAttribute('aria-label', 'Invite code');
  const join = btn('Join with a code');
  const joinMsg = h('p', 'set-msg');
  join.addEventListener('click', async () => {
    join.disabled = true; joinMsg.textContent = '';
    const r = await post('family/join', { code: code.value.trim() });
    join.disabled = false;
    if (!r.ok) { joinMsg.className = 'set-msg bad'; joinMsg.textContent = r.error; return; }
    location.reload();
  });
  const startCtl = h('div', 'set-inline');
  startCtl.append(name, acct.role === 'owner' ? create : emptyInline('Owner only'));
  const joinCtl = h('div', 'set-inline');
  joinCtl.append(code, join);
  host.append(group([
    row('Start a household', acct.role === 'owner' ? 'Only the owner can start it. You can invite people afterwards.' : 'Only the owner of this server can start a household.', startCtl),
    row('Join with an invite code', 'The person already in the household sends you a code; it works once and expires.', joinCtl),
  ]));
  host.append(createMsg, joinMsg);
}

function emptyInline(text) { return h('span', 'set-val', text); }

function householdBody(host, acct, fam, brief) {
  const isOwner = (fam.role || brief && brief.role) === 'owner';
  const members = Array.isArray(fam.members) ? fam.members : [];
  const count = members.length || fam.member_count || fam.members || 0;
  host.dataset.household = fam.id;
  host.append(note('“' + (fam.name || 'Household') + '” · ' + count + ' ' + plural(count, 'member', 'members') + ' · you are the ' + (fam.role || 'member') + '.', 'set-lead'));
  host.append(note('Nothing is shared until each member turns it on. The owner never sees a member’s raw fixes unless that member shares them.', 'set-lead'));

  /* who is in it, and what the household sees of each person */
  host.append(sub('Members'));
  host.append(group(members.map(m => memberRow(host, acct, fam, m, isOwner))));

  /* what this member shares */
  host.append(sub('What the household sees of you'));
  const share = select([['everything', 'Everything'], ['stays_trips', 'Stays and trips only'], ['nothing', 'Nothing']], fam.sharing || 'nothing');
  share.setAttribute('aria-label', 'What the household sees of you');
  share.addEventListener('change', async () => {
    share.disabled = true;
    const r = await post('family/sharing', { sharing: share.value, until: fam.share_until || null });
    share.disabled = false;
    if (!r.ok) { msg(host, r.error, 'bad'); return; }
    fam.sharing = r.data.sharing; fam.share_until = r.data.share_until; fam.sharing_active = r.data.sharing_active;
    rebuild('household');
  });
  const shareRows = [row('Share', 'Nothing is shared until you turn it on. You can change this at any time.', share)];
  if (fam.share_until) shareRows.push(valueRow('Sharing ends', 'After this time the household sees nothing again.', fmtWhen(fam.share_until), untilIn(fam.share_until)));
  host.append(group(shareRows));

  /* invite codes, owner only */
  host.append(sub('Invites'));
  if (!isOwner) {
    host.append(group([valueRow('Invite codes', 'Only the owner can make invite codes.', 'Owner only')]));
  } else {
    const inviteHost = h('div', 'stack');
    host.append(inviteHost);
    loadInvites(inviteHost);
  }

  /* leaving */
  host.append(sub('Leaving'));
  const leave = btn('Leave household', 'danger');
  leave.addEventListener('click', () => {
    const out = h('p', 'set-msg');
    const go = btn('Leave', 'danger');
    const cancel = btn('Cancel');
    const d = dialog('Leave the household?', [
      h('p', 'set-text', isOwner ? 'The household is handed to the earliest-joined other member. Your history stays yours.' : 'Your account and history stay; you simply stop seeing the household.')
    , out], [cancel, go]);
    cancel.addEventListener('click', () => d.close());
    go.addEventListener('click', async () => {
      go.disabled = true;
      const r = await post('family/leave', {});
      go.disabled = false;
      if (!r.ok) { out.className = 'set-msg bad'; out.textContent = r.error; return; }
      d.close();
      rebuild('household');
    });
    d.showModal();
  });
  host.append(group([row('Leave the household', 'Your account and history are not deleted.', leave)]));
}

function memberRow(host, acct, fam, m, isOwner) {
  const isMe = m.id === acct.id;
  const sharing = m.sharing_label || (m.sharing === 'everything' ? 'Everything' : m.sharing === 'stays_trips' ? 'Stays and trips only' : m.sharing === 'nothing' ? 'Nothing' : m.sharing) || 'Nothing';
  const help = [
    m.email || null,
    m.role || 'member',
    isMe ? 'you share ' + (m.sharing_active ? sharing.toLowerCase() : 'nothing')
         : 'shares ' + (m.sharing_active ? sharing.toLowerCase() : 'nothing'),
    m.share_until ? 'until ' + fmtDate(m.share_until) : null,
  ].filter(Boolean).join(' · ');
  const ctl = h('div', 'set-inline set-inline--right');
  if (isMe) {
    ctl.append(h('span', 'set-val', isMe ? 'This is you' : ''));
  } else if (isOwner) {
    const role = select([['member', 'Member'], ['viewer', 'Viewer']], m.role === 'viewer' ? 'viewer' : 'member');
    role.setAttribute('aria-label', 'Role of ' + (m.name || m.email));
    if (m.role === 'owner') role.disabled = true;
    role.addEventListener('change', async () => {
      const r = await post('family/members/' + m.id + '/role', { role: role.value });
      if (!r.ok) { msg(host, r.error, 'bad'); role.value = m.role; return; }
      m.role = role.value;
      rebuild('household');
    });
    ctl.append(role);
    const remove = btn('Remove', 'danger sm');
    remove.addEventListener('click', () => {
      const out = h('p', 'set-msg');
      const go = btn('Remove', 'danger');
      const cancel = btn('Cancel');
      const d = dialog('Remove ' + (m.name || m.email) + '?', [h('p', 'set-text', 'Their account and history stay. They can ask to join again with a new invite.'), out], [cancel, go]);
      cancel.addEventListener('click', () => d.close());
      go.addEventListener('click', async () => {
        go.disabled = true;
        const r = await del('family/members/' + m.id);
        go.disabled = false;
        if (!r.ok) { out.className = 'set-msg bad'; out.textContent = r.error; return; }
        d.close(); rebuild('household');
      });
      d.showModal();
    });
    ctl.append(remove);
  } else {
    ctl.append(h('span', 'set-val', m.role || 'member'));
  }
  return row(m.name || m.email || 'Member', help, ctl);
}

async function loadInvites(host) {
  host.replaceChildren(loading('Loading invites…'));
  const r = await api('family/invites');
  if (!r.ok) {
    host.replaceChildren(note(r.status === 404 ? 'The server does not make invite codes yet.' : r.error, r.status === 404 ? '' : 'set-msg bad'));
    return;
  }
  const invites = (r.data && r.data.invites) || [];
  const rows = [];
  for (const inv of invites) {
    const wrap = h('div', 'set-inline');
    const code = h('code', 'set-code', inv.code);
    const copy = btn('Copy', 'sm');
    copy.addEventListener('click', async () => { copy.textContent = await copyText(inv.code) ? 'Copied' : inv.code; });
    const stop = btn('Cancel', 'sm ghost');
    stop.addEventListener('click', async () => {
      stop.disabled = true;
      const rr = await del('family/invites/' + encodeURIComponent(inv.code));
      if (!rr.ok) { stop.textContent = rr.error; stop.disabled = false; return; }
      rebuild('household');
    });
    wrap.append(code, copy, stop);
    rows.push(row('Invite for a ' + (inv.role || 'member'),
      'Works once' + (inv.expires_at ? ', expires ' + untilIn(inv.expires_at) : '') + '. Send it to the person you want to add.', wrap));
  }
  const role = select([['member', 'Member'], ['viewer', 'Viewer']], 'member');
  role.setAttribute('aria-label', 'Invite role');
  const ttl = select([['24', '1 day'], ['168', '7 days'], ['720', '30 days']], '168');
  ttl.setAttribute('aria-label', 'Invite lasts');
  const make = btn('Make an invite', 'primary');
  const out = h('p', 'set-msg');
  const wrap = h('div', 'set-inline');
  wrap.append(role, ttl, make);
  make.addEventListener('click', async () => {
    make.disabled = true; out.textContent = '';
    const rr = await post('family/invites', { role: role.value, ttl_hours: Number(ttl.value) });
    make.disabled = false;
    if (!rr.ok) { out.className = 'set-msg bad'; out.textContent = rr.error; return; }
    rebuild('household');
  });
  rows.push(row('New invite', 'A member can write and match; a viewer can only read.', wrap));
  host.replaceChildren(group(rows), out);
}

/* ================================================================== DEVICES */
async function buildDevices(host) {
  const pendingHost = h('div', 'stack'); pendingHost.append(loading('Loading pair requests…'));
  const phonesHost = h('div', 'stack'); phonesHost.append(loading('Loading devices…'));
  const allHost = h('div', 'stack'); allHost.append(loading('Loading devices…'));
  const keysHost = h('div', 'stack'); keysHost.append(loading('Loading upload keys…'));
  host.append(sub('Phones waiting to pair'), pendingHost, sub('Paired phones'), phonesHost,
    sub('All devices'), allHost, sub('Upload keys'), keysHost);

  const nowP = api('now');
  const devP = api('devices');

  async function drawPending() {
    const r = await api('devices/pending');
    if (!r.ok) { pendingHost.replaceChildren(h('p', 'empty', r.status === 404 ? 'Pairing requests are not available on this server yet.' : r.error)); return; }
    const reqs = (r.data && r.data.requests) || [];
    if (!reqs.length) { pendingHost.replaceChildren(empty('No phone is waiting. Install the Trace app, enter this server’s address, and the request appears here.')); return; }
    pendingHost.replaceChildren(...reqs.map(req => {
      const name = input('text', req.suggested_device || 'phone');
      name.setAttribute('aria-label', 'Device name'); name.maxLength = 40;
      const ok = btn('Approve', 'primary sm'); const no = btn('Deny', 'sm');
      const out = h('p', 'set-msg');
      ok.addEventListener('click', async () => {
        ok.disabled = no.disabled = true;
        const rr = await post('devices/pair/' + encodeURIComponent(req.id), { decision: 'approved', device: name.value.trim() });
        if (!rr.ok) { out.className = 'set-msg bad'; out.textContent = rr.error; ok.disabled = no.disabled = false; return; }
        drawPending(); drawPhones();
      });
      no.addEventListener('click', async () => {
        ok.disabled = no.disabled = true;
        const rr = await post('devices/pair/' + encodeURIComponent(req.id), { decision: 'denied' });
        if (!rr.ok) { out.className = 'set-msg bad'; out.textContent = rr.error; ok.disabled = no.disabled = false; return; }
        drawPending();
      });
      const ctl = h('div', 'set-inline');
      ctl.append(name, ok, no);
      return row(req.model || 'A phone', sentence(['asked ' + ago(req.asked_at), req.app_version ? 'app ' + req.app_version : null, req.profile ? 'Android user ' + req.profile : null]), ctl);
    }));
  }

  async function drawPhones() {
    const [dv, now] = await Promise.all([devP, nowP]);
    const list = dv.ok && dv.data && Array.isArray(dv.data.devices) ? dv.data.devices : null;
    const live = new Map((((now.ok && now.data && now.data.devices) || [])).map(d => [d.slug, d]));
    if (!list) {
      if (!live.size) { phonesHost.replaceChildren(h('p', 'empty', dv.error || 'The server did not list devices.')); return; }
      const rows = [...live.values()].map(d => row(d.slug, 'Last fix ' + ago(d.fix_ts), h('span', 'set-val', d.state || 'phone')));
      phonesHost.replaceChildren(group(rows));
      return;
    }
    /* every device that has ever sent fixes, including imports */
    if (!list.length) allHost.replaceChildren(empty('No device has sent a fix yet.'));
    else allHost.replaceChildren(group([...list].sort((a, b) => Date.parse(b.last || 0) - Date.parse(a.last || 0)).map(d => {
      const n = live.get(d.slug) || {};
      return row(d.slug || 'device', sentence([
        d.kind || 'device',
        d.last || n.fix_ts ? 'last fix ' + ago(d.last || n.fix_ts) : 'no fixes yet',
        d.first ? 'first ' + fmtDate(d.first) : null,
        d.paired ? 'paired' : 'not paired',
      ]), h('span', 'set-val num', d.fixes == null ? 'counting…' : num(d.fixes) + ' fixes'));
    })));
    const paired = list.filter(d => d.paired);
    if (!paired.length) {
      phonesHost.replaceChildren(empty('No phone is paired yet. Approve a waiting phone above.'));
      return;
    }
    phonesHost.replaceChildren(group(paired.map(d => {
      const n = live.get(d.slug) || {};
      const beat = n.heartbeat_ts || n.fix_ts || d.last;
      const help = sentence([
        d.kind || 'phone',
        beat ? 'last heard ' + ago(beat) : 'not heard from yet',
        n.battery != null ? 'battery ' + Math.round(n.battery * 100) + '%' : null,
        d.fixes == null ? 'counting fixes…' : num(d.fixes) + ' fixes',
        d.first ? 'first ' + fmtDate(d.first) : null,
      ]);
      const un = btn('Unpair', 'danger sm');
      un.addEventListener('click', async () => {
        const out = h('p', 'set-msg');
        const go = btn('Unpair', 'danger'); const cancel = btn('Cancel');
        const dlg = dialog('Stop uploads from ' + d.slug + '?', [h('p', 'set-text', 'Its token stops working; its history stays.'), out], [cancel, go]);
        cancel.addEventListener('click', () => dlg.close());
        go.addEventListener('click', async () => {
          go.disabled = true;
          const rr = await post('devices/' + encodeURIComponent(d.slug) + '/unpair');
          if (!rr.ok) { out.className = 'set-msg bad'; out.textContent = rr.error; go.disabled = false; return; }
          dlg.close(); drawPhones();
        });
        dlg.showModal();
      });
      return row(d.slug || 'phone', help, un);
    })));
  }

  async function drawKeys(fresh) {
    const r = await api('devices/keys');
    if (!r.ok) { keysHost.replaceChildren(h('p', 'empty', r.error || 'The server did not list upload keys.')); return; }
    const keys = (r.data && r.data.keys) || [];
    const rows = [];
    let freshBox = null;
    if (fresh) {
      freshBox = h('p', 'set-key');
      freshBox.append(h('b', null, 'New key for ' + fresh.device + ': '), h('code', null, fresh.key), document.createTextNode(' '));
      freshBox.append(h('span', 'set-key__hint', 'Shown once. Copy it now.'));
    }
    for (const k of keys) {
      const help = sentence([
        'for ' + k.device,
        k.revoked_at ? 'revoked ' + fmtDate(k.revoked_at) : 'made ' + fmtDate(k.created_at),
        k.last_used ? 'used ' + ago(k.last_used) : 'not used yet',
      ]);
      const ctl = h('span', 'set-inline');
      ctl.append(h('span', 'set-val', k.label + ' → ' + k.device));
      if (!k.revoked_at) {
        const rv = btn('Revoke', 'sm danger');
        rv.addEventListener('click', async () => {
          rv.disabled = true;
          const rr = await post('devices/keys/' + encodeURIComponent(k.id) + '/revoke');
          if (!rr.ok) { rv.textContent = rr.error; rv.disabled = false; return; }
          drawKeys();
        });
        ctl.append(rv);
      }
      rows.push(row(k.label || 'Upload key', help, ctl));
    }
    const label = input('text', ''); label.placeholder = 'Label, e.g. Overland'; label.setAttribute('aria-label', 'Key label');
    const device = input('text', 'phone'); device.placeholder = 'Device'; device.setAttribute('aria-label', 'Device name for this key');
    const make = btn('New key', 'primary sm');
    const out = h('p', 'set-msg');
    make.addEventListener('click', async () => {
      make.disabled = true; out.textContent = '';
      const rr = await post('devices/keys', { label: label.value.trim(), device: device.value.trim().toLowerCase() });
      make.disabled = false;
      if (!rr.ok) { out.className = 'set-msg bad'; out.textContent = rr.error; return; }
      drawKeys(rr.data);
    });
    const wrap = h('div', 'set-inline set-inline--wide'); wrap.append(label, device, make);
    rows.push(row('Make a key', 'For loggers that post to a Dawarich-style URL (Overland, OwnTracks, the points API).', wrap, 'set-row--stack'));
    const kids = [];
    if (fresh) kids.push(freshBox);
    kids.push(group(rows), out);
    const urls = h('p', 'set-note');
    const base = CFG.public_url || location.origin;
    urls.append(document.createTextNode('Point a logger at ' + base + '/api/v1/overland/batches?api_key=KEY (Overland), ' +
      '/api/v1/owntracks/points?api_key=KEY (OwnTracks) or /api/v1/points?api_key=KEY (points API).'));
    kids.push(urls);
    keysHost.replaceChildren(...kids);
  }

  drawPending(); drawPhones(); drawKeys();
}

/* ================================================================== INTEGRATIONS */
async function buildIntegrations(host) {
  const state = await api('integrations');
  if (!state.ok) { failed(host, state, 'The integration check'); return; }
  const cfg = state.data;
  const checked = h('span', 'aside set-checked', cfg.checked ? 'Checked ' + ago(new Date(cfg.checked_at * 1000).toISOString()) : 'Not checked yet');
  const checkBtn = btn('Check now', 'sm');
  const head = host.parentElement.querySelector('h2');
  const side = h('span', 'sec-act'); side.append(checked, checkBtn); head.append(side);

  const rows = {};
  function statusFor(kind) {
    const c = cfg.checked && cfg.checked[kind];
    if (!c) return st('', 'Not checked yet');
    if (kind === 'valhalla' && !c.url) return st('', 'not configured');
    if (kind === 'photon' && !c.url) return st('', 'not configured');
    if (kind === 'basemap' && c.mode === 'none') return st('', 'not configured');
    if (kind === 'basemap') {
      return c.reachable ? st('good', c.mode === 'file' ? 'readable' : 'reachable' + (c.ms != null ? ' · ' + c.ms + ' ms' : ''))
        : st('crit', c.error || 'not readable');
    }
    if (c.reachable) return st('good', 'reachable' + (c.ms != null ? ' · ' + c.ms + ' ms' : '') + (c.version ? ' · ' + c.version : ''));
    return st('crit', c.error || 'no answer');
  }
  function known(kind) { return cfg.checked && cfg.checked[kind]; }

  /* Valhalla and Photon: address from the environment, last check */
  const val = cfg.valhalla || {};
  const valCtl = h('div', 'set-valwrap');
  valCtl.append(h('span', 'set-val', val.url || 'Not set'), st('', 'waiting'));
  rows.valhalla = row('Valhalla', 'Routing and map matching. Set by ' + (val.source || 'TRACE_VALHALLA_URL') + '; matching is off without it.', valCtl);
  valCtl.lastChild.replaceWith(known('valhalla') ? statusFor('valhalla') : st('', val.url ? 'not checked yet' : 'not configured'));

  const pho = cfg.photon || {};
  const phoCtl = h('div', 'set-valwrap');
  phoCtl.append(h('span', 'set-val', pho.url || 'Not set'), st('', 'waiting'));
  rows.photon = row('Photon', 'Place names for stays. Set by ' + (pho.source || 'TRACE_PHOTON_URL') + '; without it, stays are named after the nearest town.', phoCtl);
  phoCtl.lastChild.replaceWith(known('photon') ? statusFor('photon') : st('', pho.url ? 'not checked yet' : 'not configured'));

  const bm = cfg.basemap || {};
  const bmVal = bm.mode === 'file' ? (bm.bytes != null ? fmtBytes(bm.bytes) : 'file') : bm.mode === 'url' ? bm.url : 'Not set';
  const bmHelp = bm.mode === 'file' ? 'Locally served at /basemap.pmtiles, from ' + (bm.source || 'TRACE_PMTILES_FILE') + '.'
    : bm.mode === 'url' ? 'Fetched from ' + (bm.source || 'TRACE_PMTILES_URL') + '.'
      : 'Without a basemap the map shows a hint instead of streets. Set TRACE_PMTILES_FILE or TRACE_PMTILES_URL.';
  const bmCtl = h('div', 'set-valwrap');
  bmCtl.append(h('span', 'set-val', bmVal));
  bmCtl.append(bm.reachable === true ? st('good', 'readable') : bm.reachable === false ? st('crit', bm.error || 'not readable') : st('', 'not configured'));
  rows.basemap = row('Base map', bmHelp, bmCtl);

  const tz = valueRow('Time zone', 'Days, nights and “today” are counted in this zone. Set by TRACE_TZ.', cfg.tz || '–');
  const pub = valueRow('Public URL', 'The address phones are told to upload to. Set by TRACE_PUBLIC_URL; empty means the address you opened the page with is used.', cfg.public_url || 'Not set');

  function paint() { host.querySelectorAll('.set-status-slot').forEach(() => {}); }
  const rest = group([rows.valhalla, rows.photon, rows.basemap, tz, pub]);
  host.append(rest);
  host.append(note('These addresses come from the server’s environment and cannot be changed here. Change them in the stack’s environment and restart Trace.'));

  const msgLine = h('p', 'set-msg warn'); host.append(msgLine);
  async function check() {
    checkBtn.disabled = true;
    checkBtn.textContent = 'Checking…';
    msgLine.className = 'set-msg'; msgLine.textContent = '';
    const r = await post('integrations/check', {});
    checkBtn.disabled = false; checkBtn.textContent = 'Check now';
    if (!r.ok) { msgLine.className = 'set-msg bad'; msgLine.textContent = r.error; return; }
    const c = r.data;
    cfg.checked = c;
    const now = new Date(c.checked_at * 1000).toISOString();
    checked.textContent = 'Checked ' + ago(now);
    for (const [kind, rowEl] of Object.entries(rows)) {
      const wrap = rowEl.querySelector('.set-valwrap');
      if (!wrap) continue;
      const old = wrap.querySelector('.st');
      if (old) old.replaceWith(statusFor(kind));
    }
    if (!c.valhalla.reachable && c.valhalla.url) { msgLine.className = 'set-msg warn'; msgLine.textContent = 'Valhalla did not answer; journeys will be kept as recorded until it does.'; }
  }
  checkBtn.addEventListener('click', check);
  if (cfg.checked) {
    /* already checked a moment ago (another tab, or a reload) */
  } else {
    check();
  }
}

/* ================================================================== MATCHING */
async function buildMatching(host) {
  const r = await api('matching');
  if (!r.ok) { failed(host, r, 'The matching settings'); return; }
  const state = r.data;
  const engine = state.engine || {};
  const head = host.parentElement.querySelector('h2');
  const side = h('span', 'sec-act');
  side.append(st(engine.error ? 'crit' : engine.matching_on ? 'good' : 'warn',
    engine.error ? 'engine not available' : engine.matching_on ? 'matching on' : 'matching off (no Valhalla)'));
  head.append(side);
  host.append(note(engine.error ? 'The engine could not be loaded: ' + engine.error : engine.matching_on
    ? 'Engine ' + (engine.version || 'unknown') + '. Journeys are matched when the background pass reaches them.'
    : 'No Valhalla is configured, so journeys are stored as recorded. The defaults below apply when it is turned on.', 'set-lead'));

  const settingsNow = { ...state.settings };
  const saved = h('p', 'set-msg'); saved.id = 'match-saved';

  function save(key, value, control) {
    return async () => {
      saved.className = 'set-msg'; saved.textContent = '';
      const rr = await post('matching', { [key]: value });
      if (!rr.ok) {
        saved.className = 'set-msg bad'; saved.textContent = rr.error;
        if (control && control.revert) control.revert();
        return;
      }
      Object.assign(settingsNow, rr.data);
      saved.className = 'set-msg ok';
      saved.textContent = 'Saved. New journeys use this straight away; run Match everything again for the ones already matched.';
    };
  }

  const gap = input('number', String(settingsNow.match_gap_min ?? 180));
  gap.min = 5; gap.max = 1440; gap.step = 5; gap.className = 'set-num';
  gap.setAttribute('aria-label', 'Journey gap in minutes');
  const gapUnit = h('span', 'set-unit', 'min');
  gap.addEventListener('change', save('match_gap_min', Number(gap.value)));
  const strength = h('div', 'seg-ctl');
  for (const [v, t] of [['fill', 'Fill gaps'], ['strict', 'Strict']]) {
    const b = btn(t, 'sm'); b.classList.remove('btn'); b.dataset.value = v;
    b.setAttribute('aria-pressed', String(settingsNow.match_strength === v));
    b.title = v === 'fill' ? 'Route the holes the map can plausibly cover.' : 'Only draw what the map clearly fits.';
    b.addEventListener('click', async () => {
      const rr = await post('matching', { match_strength: v });
      if (!rr.ok) { msg(host, rr.error, 'bad'); return; }
      settingsNow.match_strength = v;
      strength.querySelectorAll('button').forEach(x => x.setAttribute('aria-pressed', String(x.dataset.value === v)));
      saved.className = 'set-msg ok'; saved.textContent = 'Saved.';
    });
    strength.append(b);
  }
  const snap = switchFor('match_snap_detailed', settingsNow.match_snap_detailed, save('match_snap_detailed', undefined));
  const minKm = input('number', String(settingsNow.match_min_km ?? 0));
  minKm.min = 0; minKm.max = 50; minKm.step = 0.5; minKm.className = 'set-num';
  minKm.setAttribute('aria-label', 'Shortest journey matched, in kilometres');
  minKm.addEventListener('change', save('match_min_km', Number(minKm.value)));
  const minUnit = h('span', 'set-unit', 'km');
  const modes = h('div', 'set-modes');
  for (const [m, label, colour] of [['walk', 'Walk', '--m-walk'], ['cycle', 'Cycle', '--m-cycle'], ['drive', 'Drive', '--m-drive'], ['train', 'Train', '--m-train']]) {
    const b = btn(label, 'mode sm');
    b.classList.remove('btn');
    b.style.setProperty('--mc', 'var(' + colour + ')');
    b.setAttribute('aria-pressed', String((settingsNow.match_modes || []).includes(m)));
    b.dataset.mode = m;
    b.addEventListener('click', async () => {
      const cur = new Set(settingsNow.match_modes || []);
      if (cur.has(m)) { if (cur.size === 1) return; cur.delete(m); } else cur.add(m);
      const rr = await post('matching', { match_modes: [...cur] });
      if (!rr.ok) { msg(host, rr.error, 'bad'); return; }
      settingsNow.match_modes = rr.data.match_modes;
      modes.querySelectorAll('.mode').forEach(x => x.setAttribute('aria-pressed', String(settingsNow.match_modes.includes(x.dataset.mode))));
      saved.className = 'set-msg ok'; saved.textContent = 'Saved.';
    });
    modes.append(b);
  }
  const train = switchFor('match_train', settingsNow.match_train, save('match_train', undefined));

  host.append(group([
    row('Silence ends a journey', 'A silence longer than this splits one journey into two.', nums(gap, gapUnit)),
    row('Matching strength', MATCH_STRENGTH_HELP, strength),
    row('Detailed tracks', 'Watch and bike-computer tracks are kept as recorded by default. On: put them on the map too.', snap),
    row('Shortest journey matched', 'Shorter journeys are drawn exactly as recorded. 0 turns this off.', nums(minKm, minUnit)),
    row('Modes on the map', 'The modes put onto the map. The rest keep their GPS exactly as recorded.', modes, 'set-row--stack'),
    row('Detect trains', 'Put a train ride on the railway. Off: it stays as recorded.', train),
  ]));
  host.append(saved);

  /* now */
  const c = state.counts || {};
  const stored = state.stored || {};
  const nowRows = [
    valueRow('Journeys', 'Every move between two stays that the engine sees.', num(c.journeys)),
    valueRow('Matched', null, num(c.matched)),
    row('Needs a look', 'Journeys the engine was unsure about. Open them in the matcher to fix the parts that are wrong.', linkBtn(num(c.needs_look) + ' to review', '/matcher/')),
    valueRow('Failed', c.failed ? 'The engine could not match these; the next pass tries again.' : null, num(c.failed)),
    valueRow('Last matched', null, c.last_built ? ago(c.last_built) : 'never', c.last_built ? fmtWhen(c.last_built) : null),
    valueRow('Engine in the database', 'The engine version the stored journeys were matched with.', stored.engine || '–'),
  ];
  if (stored.engine && engine.version && stored.engine !== engine.version) {
    nowRows.push(note('The stored journeys were matched with engine ' + stored.engine + ' and this server has ' + engine.version + '. Match everything again rebuilds them.', 'set-msg warn'));
  }
  host.append(sub('Now'));
  host.append(group(nowRows));

  /* the long action */
  host.append(sub('Actions'));
  const runHost = h('div', 'set-inline');
  const run = btn('Match everything again', 'primary');
  const runMsg = h('p', 'set-msg');
  run.addEventListener('click', async () => {
    run.disabled = true;
    const rr = await post('jobs/rematch', {});
    if (!rr.ok) { runMsg.className = 'set-msg bad'; runMsg.textContent = rr.error; run.disabled = false; return; }
    runMsg.className = 'set-msg ok';
    runMsg.textContent = 'Started. It runs in the background; the progress is under Jobs.';
    runMsg.append(document.createTextNode(' '));
    const a = h('a', null, 'Jobs'); a.href = '#jobs'; runMsg.append(a);
    pollJob(rr.data.job.id, runMsg, () => { run.disabled = false; });
  });
  host.append(group([row('Match everything again', 'Checks every journey and re-runs the ones whose inputs changed, then redraws the map lines. Does not change the fixes.', run)]));
  host.append(runMsg);
}

const MATCH_STRENGTH_HELP = 'Fill routes gaps the map can plausibly cover; strict only draws what the map clearly fits.';

function nums(...kids) {
  const wrap = h('div', 'set-inline set-inline--tight');
  for (const k of kids) if (k) wrap.append(typeof k === 'string' ? h('span', 'set-unit', k) : k);
  return wrap;
}
function switchFor(key, value) {
  const lab = h('label', 'switch');
  const inp = h('input'); inp.type = 'checkbox'; inp.checked = !!value; inp.setAttribute('aria-label', key);
  inp.addEventListener('change', async () => {
    inp.disabled = true;
    const r = await post('matching', { [key]: inp.checked });
    inp.disabled = false;
    if (!r.ok) { inp.checked = !inp.checked; return; }
    const line = document.getElementById('match-saved');
    if (line) { line.className = 'set-msg ok'; line.textContent = 'Saved.'; }
  });
  lab.append(inp);
  return lab;
}
/* poll one job and say what it is doing, in the place the action was started */
async function pollJob(id, line, done) {
  const tick = async () => {
    const r = await api('jobs/' + id);
    if (!r.ok) { line.className = 'set-msg bad'; line.textContent = r.error || 'The job disappeared.'; if (done) done(); return; }
    const job = r.data.job;
    if (job.state === 'running') {
      line.className = 'set-msg ok';
      const secs = job.started_at ? (Date.now() - Date.parse(job.started_at)) / 1000 : 0;
      line.textContent = 'Running for ' + fmtDur(secs) + '. You can leave this page; the job carries on and its result appears under Jobs.';
      setTimeout(tick, 2000);
      return;
    }
    line.className = 'set-msg ' + (job.state === 'ok' ? 'ok' : 'bad');
    line.textContent = job.state === 'ok' ? summariseJob(job) : (job.error || 'The job failed.');
    if (done) done();
  };
  tick();
}
function summariseJob(job) {
  const s = job.summary || {};
  const m = s.match || (s.journeys != null ? s : null);
  const parts = [];
  if (m) {
    const seen = m.checked != null ? m.checked : m.journeys;
    const rest = m.journeys != null && m.checked != null ? ' of ' + num(m.journeys) : '';
    parts.push('Checked ' + num(seen) + rest + ' ' + plural(m.journeys, 'journey', 'journeys') + ': ' +
      num(m.matched) + ' matched' + (m.same ? ', ' + num(m.same) + ' already up to date' : '') +
      (m.failed ? ', ' + num(m.failed) + ' failed' : '') + '.' +
      (m.limited && (m.journeys == null || m.checked < m.journeys) ? ' The pass hit its per-run limit, so more are waiting.' : ''));
  }
  if (s.lines_added != null) parts.push(num(s.lines_added) + ' map ' + plural(s.lines_added, 'line', 'lines') + ' rebuilt.');
  if (s.layers && s.layers.new != null) parts.push('Layers: ' + num(s.layers.new) + ' new segments, ' + num(s.layers.superseded) + ' superseded.');
  if (job.secs != null) parts.push('Took ' + fmtDur(job.secs) + '.');
  return parts.join(' ') || 'Finished.';
}

/* ================================================================== JOBS */
let jobsTimer = null;
async function buildJobs(host) {
  host.replaceChildren();
  const r = await api('jobs');
  if (!r.ok) { failed(host, r, 'The job list'); return; }
  const data = r.data;
  const bg = data.background || {};
  const head = host.parentElement.querySelector('h2');
  if (head && !head.querySelector('.sec-act')) {
    const side = h('span', 'sec-act');
    side.append(bg.enabled ? st('good', 'running every ' + bg.interval_min + ' min') : st('warn', 'background pass off'));
    head.append(side);
  }

  /* background pass */
  const last = bg.last;
  const bgRows = [
    valueRow('Runs every', 'Set by TRACE_BACKGROUND_MINUTES on the server.', bg.interval_min + ' minutes'),
  ];
  if (!bg.enabled) {
    bgRows.push(valueRow('Background pass', 'The server was started with TRACE_BACKGROUND=off. New fixes are only processed when you run a pass here.', 'Off'));
  } else if (bg.last_run) {
    bgRows.push(valueRow('Last pass', bg.last ? summariseProcess(last) : null, ago(bg.last_run) + ' (' + fmtWhen(bg.last_run) + ')'));
    bgRows.push(valueRow('Next pass', 'The loop sleeps this long between passes.', bg.next_run ? 'about ' + fmtTime(bg.next_run) : '–'));
  } else {
    bgRows.push(valueRow('Last pass', 'No pass has run since the server started.', 'Not yet'));
  }
  if (bg.last_error) bgRows.push(row('Last error', 'The pass failed; it retries on the next run.', h('span', 'set-msg bad', bg.last_error)));
  host.append(sub('Background pass'));
  host.append(group(bgRows));

  /* actions */
  const running = new Map((data.running || []).map(j => [j.action, j]));
  host.append(sub('Run a job'));
  host.append(group((data.actions || []).map(a => {
    const job = running.get(a.action);
    if (job) return row(a.label, a.what, jobLine(job));
    const run = btn(jobVerb(a.action), a.action === 'rematch' ? 'primary' : '');
    run.addEventListener('click', async () => {
      run.disabled = true;
      const rr = await post('jobs/' + a.action, {});
      run.disabled = false;
      if (!rr.ok) { msg(host, rr.error, 'bad'); return; }
      loadJobs(host);
    });
    return row(a.label, a.what, run);
  })));

  /* running */
  if ((data.running || []).length) {
    host.append(sub('Running now'));
    host.append(group((data.running || []).map(j => row(j.label, 'Started ' + fmtTime(j.started_at), jobProgress(j)))));
  }

  /* recent */
  const recent = (data.recent || []).slice(0, 6);
  host.append(sub('Finished'));
  if (!recent.length) host.append(empty('No jobs have run in this session. A job started here appears above while it runs and below when it finishes.'));
  else host.append(group(recent.map(j => row(j.label,
    sentence([j.finished_at ? 'finished ' + ago(j.finished_at) : null, j.secs != null ? 'took ' + fmtDur(j.secs) : null]),
    j.state === 'ok' ? h('span', 'set-val set-val--wide', summariseJob(j)) : h('span', 'set-msg bad', j.error || 'Failed')))));
  host.append(note('The background pass and its result come from the running server process; jobs listed here are from this session.'));

  if ((data.running || []).length) scheduleJobs(host); else clearJobsTimer();
}
function jobVerb(action) { return action === 'process' ? 'Run a pass now' : action === 'layers' ? 'Rebuild' : action === 'rematch' ? 'Match everything again' : 'Rebuild lines'; }
function jobLine(job) {
  const wrap = h('span', 'st good');
  wrap.append(h('span', 'dot'), document.createTextNode('Running' + (job.started_at ? ' since ' + fmtTime(job.started_at) : '')));
  return wrap;
}
function jobProgress(job) {
  const wrap = h('div', 'set-progress');
  const label = h('span', 'set-progress__text');
  const elapsed = 'running for ' + fmtDur(Math.max(0, (Date.now() - Date.parse(job.started_at)) / 1000));
  const text = job.action === 'rematch' && job.total
    ? 'checking ' + num(job.total) + ' journeys · ' + elapsed
    : elapsed.charAt(0).toUpperCase() + elapsed.slice(1);
  label.textContent = text;
  wrap.append(label);
  return wrap;
}
function summariseProcess(last) {
  if (!last) return null;
  const m = last.match;
  const parts = [];
  if (m) {
    const seen = m.checked != null ? m.checked : m.journeys;
    const rest = m.journeys != null && m.checked != null ? ' of ' + num(m.journeys) : '';
    parts.push('checked ' + num(seen) + rest + ' journeys: ' + num(m.matched) + ' matched' +
      (m.same ? ', ' + num(m.same) + ' already up to date' : '') + (m.failed ? ', ' + num(m.failed) + ' failed' : ''));
  }
  if (last.lines_added != null) parts.push(num(last.lines_added) + ' map lines added');
  if (last.layers && last.layers.new != null) parts.push(num(last.layers.new) + ' new segments');
  return parts.length ? parts.join(' · ') : 'finished with nothing new';
}
function scheduleJobs(host) {
  clearJobsTimer();
  jobsTimer = setTimeout(() => { if (current === 'jobs') loadJobs(host); }, 2000);
}
function clearJobsTimer() { if (jobsTimer) { clearTimeout(jobsTimer); jobsTimer = null; } }
function loadJobs(host) {
  const timer = jobsTimer;
  return buildJobs(host);
}

/* ================================================================== DATA */
async function buildData(host) {
  const r = await api('data/summary');
  if (!r.ok) { failed(host, r, 'The data summary'); return; }
  const d = r.data;
  const f = d.fixes || {};
  const l = d.layers || {};
  const imp = d.imports || {};
  const db = d.database || {};
  host.append(sub('What is here'));
  const rows = [
    valueRow('Raw fixes', 'Every fix exactly as a phone or an import sent it. Never changed, never deleted.', num(f.count)),
    valueRow('First fix', null, fmtDate(f.first)),
    valueRow('Latest fix', null, f.last ? ago(f.last) : '–', f.last ? fmtWhen(f.last) : null),
    valueRow('Devices', 'Each phone app install and each import source.', num(d.devices)),
    valueRow('Stays', 'Time spent in one place, from the cleaned fixes.', num(l.stays)),
    valueRow('Trips', 'Moves between stays.', num(l.trips)),
    valueRow('Matched journeys', 'Journeys the engine has put on the map.', num(l.matched)),
    valueRow('Failed matches', l.failed ? 'The next pass tries these again.' : null, num(l.failed)),
    valueRow('Notes', null, num(d.notes)),
    valueRow('Database', 'Everything above, in Postgres. Includes indexes and older layer versions.', fmtBytes(db.bytes)),
  ];
  host.append(group(rows));

  host.append(sub('Layers'));
  const layerRows = [
    valueRow('L1 cleaned fixes', 'Raw fixes with duplicates, jumps and poor positions left out.', 'v' + l.l1_ver),
    valueRow('L2 stays and trips', 'The stays and trips the timeline and map are drawn from.', 'v' + l.l2_ver),
    valueRow('L3 matched routes', 'Journeys put onto the map by the matching engine.', 'v' + l.l3_ver, l.engine ? 'engine ' + l.engine : null),
    valueRow('Waiting to be processed', l.pending_dirty ? 'New fixes are waiting for the next pass.' : 'Nothing is waiting.', num(l.pending_dirty)),
  ];
  host.append(group(layerRows));
  host.append(jobRow('Rebuild stays and trips', 'Recompute L2 from every raw fix, match the journeys that changed, then redraw the map lines.', 'layers', 'Rebuild'));
  host.append(jobRow('Rebuild map lines', 'Add the map lines of every matched journey and flight that has none yet.', 'tiles', 'Rebuild lines'));

  host.append(sub('Import and export'));
  const impRows = [];
  if (imp.count) {
    impRows.push(valueRow('Imported files', null, num(imp.count), num(imp.bytes) + ' of files'));
    impRows.push(valueRow('New fixes from imports', null, num(imp.new_fixes)));
    if (imp.last) impRows.push(valueRow('Last import', null, imp.last.filename, fmtWhen(imp.last.created_at) + ' · ' + num(imp.last.new) + ' new fixes'));
  } else {
    impRows.push(row('Imported files', 'Nothing has been imported on this server yet. GPX, GeoJSON and Google Takeout files are read on the Import and export page.', linkBtn('Import a file', '/data/')));
  }
  impRows.push(row('Exports', 'Exports are generated when you ask for one, so there is no export history to show here.', linkBtn('Import and export', '/data/')));
  impRows.push(row('Raw points', 'Browse, filter and exclude individual fixes.', linkBtn('Points', '/points/')));
  host.append(group(impRows));

  host.append(sub('Retention'));
  host.append(group([
    valueRow('Raw fixes', 'Trace has no retention job: fixes are kept until you delete the database yourself.', 'Kept'),
    valueRow('Excluded fixes', 'Excluding a fix leaves it out of the track; the row stays and can be included again.', 'Kept'),
    valueRow('Older layer versions', 'When a layer is rebuilt, the old rows are marked superseded, not removed.', 'Kept'),
  ]));
}
function jobRow(label, help, action, verb) {
  const wrap = h('div', 'set-inline');
  const run = btn(verb, action === 'layers' ? '' : 'sm');
  const line = h('p', 'set-msg'); line.hidden = true;
  run.addEventListener('click', async () => {
    run.disabled = true;
    const r = await post('jobs/' + action, {});
    if (!r.ok) { line.hidden = false; line.className = 'set-msg bad'; line.textContent = r.error; run.disabled = false; return; }
    line.hidden = false; line.className = 'set-msg ok'; line.textContent = 'Started. Progress is under Jobs.';
    const a = h('a', null, ' Jobs'); a.href = '#jobs'; line.append(a);
    pollJob(r.data.job.id, line, () => { run.disabled = false; });
  });
  wrap.append(run);
  const holder = h('div', 'stack');
  holder.append(group([row(label, help, wrap)]), line);
  return holder;
}

/* ================================================================== MAP */
async function buildMap(host) {
  const intro = h('div', 'stack');
  renderRows(intro, ['appearance', 'routes', 'points', 'layers', 'basemap']);
  host.append(intro);
  const reset = btn('Reset map settings', 'ghost');
  reset.addEventListener('click', () => settings.reset(keysOf(['appearance', 'routes', 'points', 'layers', 'basemap'])));
  const ctl = h('div', 'set-inline');
  ctl.append(reset, linkBtn('Open the map', '/'));
  host.append(sub('This page’s map settings'));
  host.append(group([sourceRow(), row('Reset every map setting', 'Back to the defaults for appearance, routes, points, layers and base map.', ctl)]));
}

/* ================================================================== ABOUT */
async function buildAbout(host) {
  const r = await api('about');
  if (!r.ok) { failed(host, r, 'The version information'); return; }
  const a = r.data || {};
  const engine = a.engine || {};
  const layers = a.layers || {};
  host.append(sub('This server'));
  host.append(group([
    valueRow('Trace', a.version ? null : 'This deployment does not set TRACE_VERSION, so it does not report a release number.', a.version || 'Not reported'),
    valueRow('Matching engine', engine.error ? 'The engine could not be loaded: ' + engine.error : engine.matching_on ? 'The engine that puts journeys on the map.' : 'No Valhalla is configured; journeys are kept as recorded.', engine.version || 'Not available'),
    valueRow('Layer versions', 'L1 cleaned fixes, L2 stays and trips, L3 matched routes.', 'L1 v' + layers.l1_ver + ' · L2 v' + layers.l2_ver + ' · L3 v' + layers.l3_ver),
    valueRow('Time zone', 'Days, nights and “today” are counted in this zone.', a.tz || '–'),
    valueRow('Python', null, a.python || '–'),
  ]));

  host.append(sub('Licences and credits'));
  const licenceLinks = h('div', 'set-inline');
  licenceLinks.append(linkBtn('What was used', '/dw/NOTICE', 'sm'), linkBtn('Dawarich licence', '/dw/LICENSE', 'sm'));
  const mapLinks = h('div', 'set-inline');
  mapLinks.append(linkBtn('Map library notices', '/lib/NOTICE', 'sm'));
  host.append(group([
    row('Dawarich 1.23.0', 'The map page, side panel, timeline and replay use code and styles from Dawarich, under AGPL-3.0-or-later.', licenceLinks),
    row('Maps and place data', 'MapLibre, PMTiles and Protomaps basemaps; map data © OpenStreetMap contributors. Place names from GeoNames (CC-BY 4.0) and Natural Earth (public domain).', mapLinks),
    row('Icons', 'Lucide (ISC).', h('span', 'set-val', 'Lucide')),
    row('Trace itself', 'Distributed under the GNU Affero General Public License v3.0 or later.', linkBtn('Licence', '/dw/LICENSE', 'sm')),
  ]));
  host.append(note('If you run a modified Trace for other people, the licence asks you to offer them its source.'));
}

/* ================================================================== the page */
const DEFS = {
  account: { label: 'Account', build: buildAccount },
  household: { label: 'Household', build: buildHousehold },
  devices: { label: 'Devices', build: buildDevices },
  integrations: { label: 'Integrations', build: buildIntegrations },
  matching: { label: 'Matching', build: buildMatching },
  jobs: { label: 'Jobs', build: buildJobs },
  data: { label: 'Data', build: buildData },
  map: { label: 'Map', build: buildMap },
  about: { label: 'About', build: buildAbout },
};
const ORDER = Object.keys(DEFS);
const built = {};
let current = null;

const rail = $('#set-rail');
const pick = $('#set-section');
const panels = $('#set-panels');

for (const key of ORDER) {
  const a = h('a', 'set-rail__link', DEFS[key].label);
  a.href = '#' + key; a.dataset.section = key;
  rail.append(a);
  const o = h('option', null, DEFS[key].label); o.value = key; pick.append(o);
}
rail.addEventListener('click', e => {
  const a = e.target.closest('a'); if (!a) return;
});
pick.addEventListener('change', () => setSection(pick.value, true));

function fromHash() {
  const k = location.hash.slice(1);
  return ORDER.includes(k) ? k : 'account';
}
function setSection(key, push = false) {
  if (!DEFS[key]) key = 'account';
  current = key;
  for (const a of rail.querySelectorAll('a')) {
    const on = a.dataset.section === key;
    a.classList.toggle('is-active', on);
    if (on) a.setAttribute('aria-current', 'true'); else a.removeAttribute('aria-current');
  }
  pick.value = key;
  for (const k of ORDER) {
    const p = document.getElementById('panel-' + k);
    if (p) p.hidden = k !== key;
  }
  let panel = document.getElementById('panel-' + key);
  if (!panel) {
    panel = h('section', 'sec set-page');
    panel.id = 'panel-' + key;
    panel.setAttribute('aria-labelledby', 'set-h-' + key);
    const head = h('h2', null, DEFS[key].label);
    head.id = 'set-h-' + key;
    const body = h('div', 'set-body');
    panel.append(head, body);
    panels.append(panel);
    built[key] = true;
    Promise.resolve(DEFS[key].build(body)).catch(e => {
      console.error('settings section', key, e);
      body.append(note('Something went wrong drawing this section: ' + e.message, 'set-msg bad'));
    });
  }
  if (push && location.hash !== '#' + key) history.replaceState(null, '', '#' + key);
  document.title = DEFS[key].label + ' · Settings · Trace';
  if (key !== 'jobs') clearJobsTimer();
}
function rebuild(key) {
  const old = document.getElementById('panel-' + key);
  if (old) { old.remove(); delete built[key]; if (current === key) setSection(key); }
}
addEventListener('hashchange', () => setSection(fromHash()));
setSection(fromHash());

mountNav('settings', $('#tset'));
