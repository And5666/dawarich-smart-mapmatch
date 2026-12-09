/* Sign-in for Trace, in three shapes decided by what the server has:
     first run   no account yet            -> make the owner account (name, email, password twice)
     accounts    accounts exist            -> email and password
     legacy      TRACE_PASSWORD, no account -> the old single password, then offer to make a real account
   Everything is one page; the fields show or hide rather than loading another document. */
const $ = s => document.querySelector(s);
const msg = $('#msg');
let mode = 'loading';

const next = (() => {
  const n = new URLSearchParams(location.search).get('next') || '/';
  return n.startsWith('/') && !n.startsWith('//') ? n : '/';
})();
const go = () => location.replace(next);

function say(text, ok) { msg.textContent = text || ''; msg.classList.toggle('ok', !!ok); }
function show(id, on) { $(id).hidden = !on; }
function label(text, sub) { $('#title').textContent = text; $('#sub').textContent = sub; document.title = text + ' · Trace'; }

function paint() {
  const first = mode === 'setup';
  const legacy = mode === 'legacy';
  show('#name-row', first);
  show('#email-row', first || mode === 'accounts');
  show('#pw2-row', first);
  show('#pw-hint', first);
  $('#email').autocomplete = first ? 'email' : 'username';
  $('#pw').autocomplete = first ? 'new-password' : 'current-password';
  $('#submit').textContent = first ? 'Create the account' : 'Sign in';
  if (first) {
    label('Set up Trace', 'One account owns this server. You can add the rest of the household after.');
    $('#foot').textContent = 'The password is stored hashed (scrypt). It is never sent anywhere but this server.';
  } else if (legacy) {
    label('Sign in', 'This server still uses its single password.');
    $('#foot').textContent = 'Once you are in, Settings > Account turns this password into a real account with people and sessions.';
  } else if (mode === 'accounts') {
    label('Sign in', 'Welcome back.');
    $('#foot').textContent = 'Trace has no password reset over the network: the server owner can run it from the command line.';
  } else if (mode === 'off') {
    label('Sign-in is off', 'This server runs behind its own sign-in (TRACE_AUTH=off).');
    $('#f').hidden = true;
    $('#foot').textContent = 'Open the map; your reverse proxy or VPN is doing the sign-in.';
  } else if (mode === 'unset') {
    label('Not set up yet', 'This server has no password and no account.');
    $('#f').hidden = true;
    $('#foot').textContent = 'Set TRACE_PASSWORD, or start Trace and open this page again to create the owner account.';
  }
  document.body.dataset.mode = mode;
}

(async () => {
  let st = {};
  try { st = await (await fetch('/api/auth/status', { headers: { Accept: 'application/json' } })).json(); } catch (e) { say('Could not reach the server.'); }
  if (st.signed_in) return go();
  if (st.needs_setup) mode = 'setup';
  else if (st.account || st.mode === 'password' || st.mode === 'accounts') mode = 'accounts';
  else if (st.mode === 'off') mode = 'off';
  else if (st.mode === 'unset') mode = 'unset';
  else mode = 'legacy';
  paint();
  const firstField = mode === 'setup' ? $('#name') : mode === 'accounts' ? $('#email') : $('#pw');
  if (firstField && mode !== 'off' && mode !== 'unset') requestAnimationFrame(() => firstField.focus());
})();

$('#eye').addEventListener('click', () => {
  const p = $('#pw'), on = p.type === 'password';
  p.type = on ? 'text' : 'password';
  $('#eye').setAttribute('aria-pressed', String(on));
  $('#eye').setAttribute('aria-label', on ? 'Hide the password' : 'Show the password');
});

$('#f').addEventListener('submit', async e => {
  e.preventDefault(); say('');
  const body = { password: $('#pw').value };
  if (mode === 'setup') {
    body.name = $('#name').value.trim();
    body.email = $('#email').value.trim();
    if (!body.name) return say('Say what to call you.');
    if (!/^[^@\s]+@[^@\s]+\.[^@\s]+$/.test(body.email)) return say('That does not look like an email address.');
    if (body.password.length < 10) return say('Use at least 10 characters.');
    if (body.password !== $('#pw2').value) return say('The two passwords are different.');
  }
  if (mode === 'accounts') {
    const email = $('#email').value.trim();
    if (!email) return say('Enter your email address.');
    body.email = email;
  }
  const url = mode === 'setup' ? '/api/auth/setup' : '/api/auth/login';
  const btn = $('#submit'); btn.disabled = true;
  let r = null;
  try {
    r = await fetch(url, { method: 'POST', headers: { 'X-Trace': '1', 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
  } catch (err) { btn.disabled = false; return say('Could not reach the server.'); }
  btn.disabled = false;
  if (r.ok) return go();
  const j = await r.json().catch(() => ({}));
  say(j.error || (r.status === 401 ? 'Wrong email or password.' : r.status === 429 ? 'Too many tries. Wait a few minutes.' : 'Could not sign in (' + r.status + ').'));
});
