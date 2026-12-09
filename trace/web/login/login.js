/* Sign-in for Trace, in the shapes the server can be in:
     off       TRACE_AUTH=off                -> nothing to do, go to the map
     setup     no account yet, no password   -> make the owner account
     password  old TRACE_PASSWORD, no account-> sign in with it, then claim the server as the owner account
     legacy    the old cookie is already set -> go straight to claiming it
     accounts  an account exists             -> email and password
     join      ?invite=CODE                  -> join somebody's household with the code
   One page: fields show and hide rather than loading another document. */
const $ = s => document.querySelector(s);
const msg = $('#msg');
let mode = 'loading';

const params = new URLSearchParams(location.search);
const next = (() => { const n = params.get('next') || '/'; return n.startsWith('/') && !n.startsWith('//') ? n : '/'; })();
const invite = (params.get('invite') || params.get('join') || '').trim().toUpperCase();
const go = () => location.replace(next);

function say(text, ok) { msg.textContent = text || ''; msg.classList.toggle('ok', !!ok); }
function show(id, on) { $(id).hidden = !on; }
function title(text, sub) { $('#title').textContent = text; $('#sub').textContent = sub; document.title = text + ' · Trace'; }

function paint() {
  const first = mode === 'setup' || mode === 'join';
  const usable = mode === 'setup' || mode === 'join' || mode === 'accounts' || mode === 'legacy' || mode === 'legacy-password';
  $('#f').hidden = !usable;                 // the form stays out of the way until the server has said what it wants
  show('#name-row', first);
  show('#email-row', first || mode === 'accounts');
  show('#pw2-row', first);
  show('#pw-hint', first);
  show('#house-row', mode === 'setup');
  $('#email').autocomplete = first ? 'email' : 'username';
  $('#pw').autocomplete = first ? 'new-password' : 'current-password';
  $('#submit').textContent = mode === 'setup' ? 'Create the account' : mode === 'join' ? 'Join the household' : 'Sign in';

  if (mode === 'setup') {
    title('Set up Trace', 'This server has no account yet. Yours becomes the owner: it manages the household and the server.');
    $('#foot').textContent = 'The password is held as a scrypt hash on this server. There is no reset over the network; the server owner can reset it from the command line.';
  } else if (mode === 'join') {
    title('Join the household', 'You were invited. Make your account, or sign in first if you already have one.');
    $('#foot').textContent = 'The household sees the history you choose to share, and nothing else.';
  } else if (mode === 'legacy-password') {
    title('Sign in', 'This server still uses its single password.');
    $('#foot').textContent = 'After signing in you will turn it into a real owner account. The old password stops working at that point.';
  } else if (mode === 'accounts') {
    title('Sign in', 'Welcome back.');
    $('#foot').textContent = 'Signed in sessions last 30 days. You can end any of them in Settings, Account.';
  } else if (mode === 'legacy') {
    title('Claim this server', 'You are signed in with the old password. Give Trace a real account.');
    $('#foot').textContent = 'The old single password stops working once this account exists.';
  } else if (mode === 'off') {
    title('Sign-in is off', 'This server runs behind its own sign-in.');
    $('#foot').textContent = 'Your reverse proxy or VPN does the signing in. Open the map.';
  } else if (mode === 'unset') {
    title('Not set up yet', 'This server has neither a password nor an account.');
    $('#foot').textContent = 'Start Trace with TRACE_PASSWORD set, or create the owner account from here.';
  } else if (mode === 'accounts') { /* handled above */ }
  document.body.dataset.mode = mode;
  const alt = $('#alt');
  alt.hidden = true;
  if (mode === 'accounts' && !invite) {
    alt.hidden = false;
    alt.textContent = '';
    alt.append(document.createTextNode('Invited to a household? '));
    const b = document.createElement('button'); b.type = 'button'; b.textContent = 'Use an invite code';
    b.addEventListener('click', () => { mode = 'join'; paint(); show('#email', true); show('#name', true); show('#pw2', true); show('#pw-hint', true); $('#f').hidden = false; title('Join the household', 'Enter the code you were given, and make your account.'); });
    alt.append(b);
  }
  if (mode === 'accounts' || mode === 'legacy-password') { /* nothing else */ } else if (mode === 'legacy') { mode = 'setup'; paint(); }
}

/* ?invite=CODE (or ?join=CODE) can arrive at any time: it wins over the plain sign-in form */
if (invite) mode = 'join';

async function boot() {
  let st = {};
  try { st = await (await fetch('/api/auth/status', { headers: { Accept: 'application/json' } })).json(); } catch (e) { say('Could not reach the server.'); }
  if (st.signed_in && !invite) return go();
  if (invite) { mode = 'join'; }
  else if (st.signed_in && st.mode === 'accounts') return go();
  else if (st.legacy) mode = 'legacy';
  else if (st.mode === 'accounts') mode = 'accounts';
  else if (st.mode === 'off') mode = 'off';
  else if (st.mode === 'password') mode = 'legacy-password';
  else mode = 'setup';
  paint();
  const firstField = mode === 'join' ? $('#code') : (mode === 'setup' || mode === 'legacy') ? $('#name') : mode === 'accounts' ? $('#email') : mode === 'legacy-password' ? $('#pw') : null;
  if (firstField && !firstField.closest('[hidden]')) requestAnimationFrame(() => firstField.focus());
  if (mode === 'join' && invite) $('#code').value = invite;
}
boot();

const CODE_ROW = document.getElementById('code-row');
if (CODE_ROW) { CODE_ROW.hidden = true; }
function paintCode(on) { if (CODE_ROW) CODE_ROW.hidden = !on; }

$('#eye').addEventListener('click', () => {
  const p = $('#pw'), on = p.type === 'password';
  p.type = on ? 'text' : 'password';
  $('#eye').setAttribute('aria-pressed', String(on));
  $('#eye').setAttribute('aria-label', on ? 'Hide the password' : 'Show the password');
});

$('#f').addEventListener('submit', async e => {
  e.preventDefault(); say('');
  const pw = $('#pw').value;
  const body = { password: pw };
  if (mode === 'setup' || mode === 'join') {
    const name = $('#name').value.trim(), email = $('#email').value.trim();
    if (!name) return say('Say what to call you.');
    if (!/^[^@\s]+@[^@\s]+\.[^@\s]+$/.test(email)) return say('That does not look like an email address.');
    if (mode === 'setup' && pw.length < 10) return say('Use at least 10 characters.');
    if (pw !== $('#pw2').value) return say('The two passwords are different.');
    body.name = name; body.email = email;
    if (mode === 'setup') { const h = $('#house'); if (h && h.value.trim()) body.household = h.value.trim(); }
    if (mode === 'join') { body.code = ($('#code') ? $('#code').value : invite).trim().toUpperCase(); if (!body.code) return say('Enter the invite code.'); }
  }
  if (mode === 'accounts') {
    const email = $('#email').value.trim();
    if (!email) return say('Enter your email address.');
    body.email = email;
  }
  const url = mode === 'setup' ? '/api/auth/setup' : mode === 'join' ? '/api/auth/join' : '/api/auth/login';
  const btn = $('#submit'); btn.disabled = true;
  let r = null;
  try {
    r = await fetch(url, { method: 'POST', headers: { 'X-Trace': '1', 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
  } catch (err) { btn.disabled = false; return say('Could not reach the server.'); }
  btn.disabled = false;
  const j = await r.json().catch(() => ({}));
  if (r.ok) {
    /* the old password signed us in but there is no account yet: claim the server next */
    if (j.legacy && !invite) {
      mode = 'setup'; $('#pw').value = ''; $('#pw2').value = '';   // the old password is not the new one
      paint(); say('Signed in with the old password. Now make it a real account.', true); $('#name').focus(); return;
    }
    return go();
  }
  say(j.error || (r.status === 401 ? 'Wrong email or password.' : r.status === 429 ? 'Too many tries. Wait a few minutes.' : r.status === 410 ? 'That invite code has been used or has expired.' : 'Could not sign in (' + r.status + ').'));
});
